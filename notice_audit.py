"""공개 원문을 대조하고 확인한 정보만 기존 공고에 덧붙인다."""
from datetime import datetime, timedelta
import json
import re
import sqlite3
from collections import Counter
import time
from urllib.parse import urlsplit

import requests

from crawlers.official_notices import compare_official, official_status
from notice_agencies import kwater_detail, jeju_detail, jejutp_detail
from notice_alio import alio_detail, with_alio_deadline
from notice_documents import review_evidence, attachment_text, match_document_number
from notice_kinds import classify_notice
from notice_relocations import gb_relocated, is_old_gb, is_new_gb_url
from notice_origin import (OriginError, as_html, digest, inspect_html, is_supported,
                           normalized, read_public, _file_order)


def _stamp():
    return datetime.now().isoformat(' ', timespec='seconds')


def _transient(error):
    return error.startswith(('접속 실패 ReadTimeout', '접속 실패 ConnectTimeout',
                             '접속 실패 ConnectionError', 'HTTP 5', 'HTTP 408', '기관 일시 장애'))


def _extra(value):
    try:
        data = json.loads(value or '{}')
        return data if isinstance(data, dict) else None
    except (ValueError, TypeError):
        return None


def _ineligible(row):
    return (row['status'] in ('취소공고', '취소')
            or re.search('기부금품모집등록|평가자료공개및의견수렴|응시수수료환불', normalized(row['title']))
            or classify_notice(row['title'], row['status']) in ('결과', '행정처분·통지'))


def _related(title, text):
    # 연도·기관의 공통 머리말만으로 연결하지 않는다. 같은 게시판에 잘못 올린 다른 공고문도 있다.
    body = normalized(text)
    bid = re.match(r'^(?:\(수정\)\s*)?\[(E\d{9})\]\s*', title)
    if bid:
        if '공고번호' + bid[1].lower() not in body:
            return False
        title = title[bid.end():]
    name = re.sub(r'^20\d\d(?:학년도|년도|년)?', '', normalized(title))
    if len(name) < 4:
        return False
    if name in body:
        return True
    core = re.sub(r'^(?:공사|용역|물품)?(?:전자)?입찰공고', '', name)
    core = re.sub(r'(?:입찰공고긴(?:급)?|모집공고|입찰공고|재공고|공고|안내|공모)$', '', core)
    return len(core) >= 5 and core in body


def _identity(row):
    # 차수 및 기관도 포함한다. 자정 뒤에도 같은 게시일 표현을 쓴다.
    return digest(json.dumps([row[k] for k in ('source_site', 'tender_number', 'title', 'url', 'status')]
                             + [str(row['announced_date'])[:10]], ensure_ascii=False))


def _supplemented(row):
    data = _extra(row['extra_data'])
    proof = data and data.get('notice_verification')
    return (isinstance(proof, dict) and bool(proof.get('deadline'))
            and str(row['deadline_date'])[:19] == proof['deadline'])


def _screen_only(url):
    return (bool(re.fullmatch(r'https://www\.smes\.go\.kr/sanhakin/websquare/wq_smesDtlBsns\.do'
                              r'(?:\?BSNSCLCODESE=[A-Za-z0-9]+)?', url or ''))
            or (url or '').startswith(('https://www.sbiz24.kr/#/pbanc/', 'https://www.bojo.go.kr/bojo.do?',
                                      'https://www.smart-factory.kr/usr/bg/ba/ma/bsnsPbancDtl?')))


def _address_ok(url):
    # 기관 목록 또는 별도 프로그램만 내려오는 주소에는 개별 공고의 근거를 귀속할 수 없다.
    if not is_supported(url) or _screen_only(url):
        return False
    host = urlsplit(url).hostname
    if host == 'www.alio.go.kr':
        return bool(re.fullmatch(r'https://www\.alio\.go\.kr/occasional/bidDtl\.do\?seq=[0-9]{1,20}', url))
    return (host not in ('fanfandaero.kr', 'ebid.ex.co.kr', 'ebid.lh.or.kr',
                         'ebid.korail.com') and not url.endswith((
                             'bsnsPblanc', 'BD_CODE=gosi_notice', 'BBSMSTR_000000000003', '/SHNTS005M0.do')))


def assess(row, page, doc='', filename='', error='', file_error=''):
    """같은 공고의 본문·첨부에서 독립적으로 찾은 기한을 대조한다."""
    result = dict(checked_at=_stamp(), matched=False, state='failed', reason=error, file_error=file_error)
    if error or page is None:
        if _transient(error):
            result['state'] = 'retry'
        elif error == 'HTTP 429':
            result['state'] = 'deferred'
        return result
    if not page['match']:
        if page.get('unavailable'):
            result.update(state='unavailable', reason=page['unavailable'])
        else:
            result['reason'] = '원문 제목 대조 필요'
        return result
    result.update(matched=True, state='ok')
    if page.get('verified_url') and is_old_gb(row) and is_new_gb_url(page['verified_url']):
        result['verified_url'] = page['verified_url']
    if page.get('cancellation_hint'):
        result.update(state='manual', reason='취소공고 첨부 확인 필요', invalidate_alio=True)
        return result
    if page.get('g2b_ref'):
        result['g2b_ref'] = page['g2b_ref']
    if _ineligible(row):
        result.update(state='skip', reason='취소·결과·행정 통지')
        return result
    if not page['text'].strip() and not doc and not file_error:
        result.update(state='empty', reason='상세 본문 또는 제출 일정 확인 필요')
        return result
    if not row['announced_date']:
        result.update(state='empty', reason='게시일 대조 필요')
        return result
    posted = datetime.fromisoformat(str(row['announced_date']))
    sources = [('본문', page['text'])]
    if doc:
        extra = _extra(row['extra_data']) or {}
        number_match = match_document_number(extra.get('notice_number'), page['text'], doc)
        if number_match is False or (number_match is None and not _related(row['title'], doc)):
            result['file_error'] = file_error = '첨부와 공고명 대조 필요'
        else:
            sources.append(('첨부 공고문', doc))
    # 게시일보다 오래된 첨부도 서로 다른 연도를 명시하면 충돌이다. 날짜 필터는 대조 후 적용한다.
    parts, conflicting = [], False
    for source, text in sources:
        evidence, ambiguous = review_evidence(text)
        parts.append((source, evidence))
        conflicting = conflicting or ambiguous
    dates = [(s, p) for s, p in parts if p.get('deadline')]
    conflicting = (conflicting or len({p['deadline'].date() for _, p in dates}) > 1
                   or len({p['deadline'] for _, p in dates if not p['date_only']}) > 1)
    if not row['deadline_date'] or _supplemented(row):
        if conflicting:
            result.update(state='empty', reason='복수 일정 또는 조건부 접수')
        elif dates:
            source, best = min(dates, key=lambda pair: pair[1]['date_only'])
            if posted.date() <= best['deadline'].date() <= posted.date() + timedelta(days=366):
                result.update(deadline=best['deadline'].isoformat(' '), deadline_source=source,
                              date_only=best['date_only'], deadline_evidence=best['deadline_evidence'])
            elif best['deadline'].date() < posted.date():
                result.update(state='empty', reason='원문 마감이 게시일보다 앞섬')
        if not result.get('deadline') and not result['reason']:
            result.update(state='empty', reason=file_error or '명확한 접수 마감 근거 없음')
    amounts = {p['budget'] for _, p in parts if p.get('budget')}
    for source, part in parts:
        # 출처의 사업비·기초금액은 조달 추정가격과 구분하여 근거만 보관한다.
        if len(amounts) == 1 and part.get('budget') and 'budget' not in result:
            result.update(budget=part['budget'], budget_source=source, budget_evidence=part['budget_evidence'])
        if part.get('eligibility') and 'eligibility' not in result:
            result.update(eligibility=part['eligibility'], eligibility_source=source)
    if filename and '첨부 공고문' in result.values():
        result['filename'] = filename[:150]
    if _transient(file_error.removeprefix('첨부 ')):
        result.update(state='retry', reason=file_error)
    elif file_error in ('첨부 HTTP 401', '첨부 HTTP 403'):
        result.update(state='failed', reason=file_error)
    elif file_error in ('첨부 도메인 제한', '첨부 응답 지연 대기', '첨부 HTTP 429'):
        result.update(state='deferred', reason=file_error)
    return result


def _document_choices(row, files):
    """공고와 무관한 공통 배너를 거르고 같은 문서의 다른 형식 하나만 예비로 둔다."""
    eligible = [(url, label) for url, label in files if not _file_order((url, label))[0]
                and ('전세' in row['title'] or not re.search(r'전세.*체크리스트', label))]
    if not eligible:
        return []
    first = min(eligible, key=lambda f: (not bool(re.search('공고|고시문|모집|공모', f[1])), _file_order(f)))
    choices = [first]
    ext = re.compile(r'^(.+)\.(hwpx?|pdf)(?:\s*\([^)]*\))?$', re.I)
    base = ext.fullmatch(first[1].strip())
    if base:
        for url, label in eligible:
            alt = ext.fullmatch(label.strip())
            if (url != first[0] and alt and base[1].casefold() == alt[1].casefold()
                    and base[2].lower() != alt[2].lower()):
                choices.append((url, label))
                break
    return choices


def assess_page(row, page, client):
    if not page['match'] or page.get('cancellation_hint') or _ineligible(row):
        return assess(row, page)
    choices = _document_choices(row, page['files'])
    if not choices:
        return assess(row, page)
    doc = ''
    error = '첨부 판독 불가'
    for link, label in choices:
        time.sleep(1.5)
        try:
            doc = attachment_text(read_public(link, client, 8 << 20))
        except OriginError as exc:
            error = '첨부 ' + str(exc)
            break
        if doc:
            error = ''
            break
    return dict(assess(row, page, doc, label, file_error=error), file_checked=True)


def verify(row):
    url = row['url']
    if not _address_ok(url):
        return assess(row, None, error='개별 원문 자동 확인 대상 외')
    try:
        with requests.Session() as client:
            client.headers['User-Agent'] = 'Mozilla/5.0 (compatible; HighSearch notice monitor; +https://ht-search.com)'
            host = urlsplit(url).hostname
            if is_old_gb(row):
                page = gb_relocated(row, client)
            elif host == 'ebid.kwater.or.kr':
                page = kwater_detail(url, row['title'], client)
            elif host == 'www.alio.go.kr':
                page = alio_detail(url, row['title'], client)
            elif host == 'www.jejutp.or.kr' and urlsplit(url).path.startswith('/board/business/detail/'):
                page = jejutp_detail(url, row['title'], client)
            elif host == 'www.jeju.go.kr':
                number = (_extra(row['extra_data']) or {}).get('notice_number')
                page = jeju_detail(url, row['title'], client, notice_number=number)
            else:
                # 기관 이전 뒤에는 상대 첨부 경로도 최종 상세 주소에서 해석한다.
                if host == 'www.gbtp.or.kr' and urlsplit(url).path == '/user/boardDetail.do':
                    content, location = read_public(url, client, 6_000_000, with_location=True)
                else:
                    content, location = read_public(url, client, with_location=True)
                page = inspect_html(row['title'], location, as_html(content))
            return assess_page(row, page, client)
    except OriginError as exc:
        return assess(row, None, error=str(exc))


def preserve_review(ex, updates):
    """목록에 기한이 없는 재수집은 보완 값을 유지하고, 정정·취소 시 이전 근거를 제거한다."""
    if not ex.extra_data or '"notice_verification"' not in ex.extra_data:
        return
    prior = _extra(ex.extra_data)
    proof = prior and prior.get('notice_verification')
    if not isinstance(proof, dict):
        return
    data = _extra(updates.get('extra_data', ex.extra_data))
    changed = any(field in updates and updates[field] != getattr(ex, field)
                  for field in ('title', 'url', 'status', 'announced_date'))
    if changed or data is None:
        if proof.get('deadline') and ex.deadline_date == datetime.fromisoformat(proof['deadline']):
            updates.setdefault('deadline_date', None)
        if data is not None:
            data.pop('notice_verification', None)
    else:
        incoming = updates.get('deadline_date')
        if (incoming and ex.deadline_date and proof.get('deadline') and not proof.get('date_only')
                and incoming.date() == ex.deadline_date.date() and incoming.strftime('%H%M%S') == '235959'):
            updates.pop('deadline_date', None)
        if updates.get('deadline_date') and proof.get('deadline'):
            for key in ('deadline', 'deadline_evidence', 'deadline_source', 'date_only'):
                proof.pop(key, None)
        elif proof.get('deadline'):
            updates.pop('deadline_date', None)
        if any(key in proof for key in ('budget', 'eligibility', 'deadline')):
            data['notice_verification'] = proof
        else:
            data.pop('notice_verification', None)
    if data is not None:
        updates['extra_data'] = json.dumps(data, ensure_ascii=False) if data else None


_CHECKS = """
CREATE TABLE IF NOT EXISTS notice_checks(
    tender_id INTEGER PRIMARY KEY, site TEXT NOT NULL, identity TEXT NOT NULL,
    state TEXT NOT NULL, reason TEXT NOT NULL, checked_at TEXT, matched INTEGER NOT NULL,
    attempts INTEGER NOT NULL, retries INTEGER NOT NULL, file_error TEXT NOT NULL,
    has_deadline INTEGER NOT NULL, has_budget INTEGER NOT NULL, has_eligibility INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_notice_checks_site ON notice_checks(site,checked_at);
CREATE TABLE IF NOT EXISTS notice_rounds(
    round_at TEXT NOT NULL, site TEXT NOT NULL, stage TEXT NOT NULL, reason TEXT NOT NULL,
    PRIMARY KEY(round_at, site, stage)
);
CREATE TABLE IF NOT EXISTS notice_official(site TEXT PRIMARY KEY, checked_at TEXT NOT NULL, report TEXT NOT NULL);
"""
_COLUMNS = 'id,source_site,title,tender_number,url,status,announced_date,deadline_date,extra_data'
_EVIDENCE = ('checked_at', 'deadline', 'date_only', 'deadline_source', 'deadline_evidence',
             'budget', 'budget_evidence', 'budget_source', 'eligibility', 'eligibility_source', 'filename')


def ensure_schema(conn):
    conn.executescript(_CHECKS)


def _save_proof(conn, row, result):
    data = _extra(row['extra_data'])
    if data is None:
        result.update(state='failed', reason='기존 자료 형식 확인 필요')
        return {}
    prior = data.get('notice_verification') or {}
    if not isinstance(prior, dict):
        return {}
    if not result.get('matched') or result['state'] == 'skip':
        return prior
    proof = {k: result[k] for k in _EVIDENCE if k in result}
    deadline = row['deadline_date']
    if deadline and not _supplemented(row):
        for k in ('deadline', 'deadline_source', 'deadline_evidence', 'date_only'):
            proof.pop(k, None)
    elif 'deadline' in proof:
        deadline = datetime.fromisoformat(proof['deadline']).isoformat(' ', timespec='microseconds')
    elif deadline and (result.get('reason') == '복수 일정 또는 조건부 접수'
                       or (result.get('invalidate_alio') and prior.get('deadline_source') == '나라장터 대조')):
        deadline = None
        for k in ('deadline', 'deadline_source', 'deadline_evidence', 'date_only'):
            prior.pop(k, None)
    if deadline == row['deadline_date'] and not any(k in proof for k in ('deadline', 'budget', 'eligibility')):
        return prior
    # 재확인 때 파일 판독이 실패하더라도 이미 확인한 근거는 사라지지 않는다.
    merged = {**prior, **proof}
    if any(k in merged for k in ('deadline','budget','eligibility')):
        data['notice_verification'] = merged
    else:
        data.pop('notice_verification', None)
    conn.execute('UPDATE tenders SET deadline_date=?,extra_data=? WHERE id=?',
                 (deadline, json.dumps(data, ensure_ascii=False), row['id']))
    return merged


def _record_round(conn, at, site, result):
    # 같은 회차에서 여러 공고를 확인해도 한 번만 센다. 대기·열람 종료는 실패가 아니다.
    if not result.get('checked_at') or result['state'] in ('deferred', 'unavailable', 'skip'):
        return
    checks = [('원문', '' if result['matched'] else result['reason'])]
    if result.get('file_checked') or result.get('file_error'):
        checks.append(('첨부', result.get('file_error', '')))
    conn.executemany("""INSERT INTO notice_rounds VALUES(?,?,?,?)
        ON CONFLICT(round_at, site, stage) DO UPDATE SET reason=excluded.reason
        WHERE notice_rounds.reason=''""", [(at, site, stage, reason) for stage, reason in checks])


def _temporary_failure(check):
    return (check['state'] == 'failed' and check['retries'] == 1
            and _transient((check['reason'] or '').removeprefix('첨부 ')))


def _restore_verified_url(conn, row, result):
    url = result.get('verified_url')
    if not (url and result.get('matched') and is_old_gb(row) and is_new_gb_url(url)):
        return row
    data = _extra(row['extra_data'])
    if data is None or conn.execute('SELECT 1 FROM tenders WHERE url=? AND id!=?', (url, row['id'])).fetchone():
        result.update(state='manual', reason='이전 주소와 새 공고 대조 필요')
        return row
    data['previous_notice_url'] = row['url']
    extra = json.dumps(data, ensure_ascii=False)
    conn.execute('UPDATE tenders SET url=?, extra_data=? WHERE id=?', (url, extra, row['id']))
    return dict(row, url=url, extra_data=extra)


def store(conn, reviews, *, round_at=None):
    """네트워크 대기가 모두 끝난 후에만 쓰기 잠금을 잡고 식별 정보를 재대조한다."""
    with conn:
        if not conn.in_transaction:
            conn.execute('BEGIN IMMEDIATE')
        for original, review in reviews:
            row = conn.execute(f'SELECT {_COLUMNS} FROM tenders WHERE id=?', (original['id'],)).fetchone()
            if row is None or _identity(row) != _identity(original):
                continue
            result = dict(review)
            old = conn.execute('SELECT * FROM notice_checks WHERE tender_id=?', (row['id'],)).fetchone()
            if old and old['identity'] != _identity(row):
                old = None
            if old and old['checked_at'] and (not result.get('checked_at')
                                             or result['checked_at'] <= old['checked_at']):
                continue
            if result.get('g2b_ref'):
                result = with_alio_deadline(conn, row, result)
            row = _restore_verified_url(conn, row, result)
            proof = _save_proof(conn, row, result) if result.get('matched') else {}
            retry = bool(old and (old['state'] == 'retry' or _temporary_failure(old) or (old['state'] == 'deferred'
                                  and old['reason'] in ('HTTP 429','첨부 HTTP 429'))))
            if retry and result['state'] in ('retry', 'deferred'):
                result['state'] = 'failed'
            if round_at:
                _record_round(conn, round_at, row['source_site'], result)
            if not proof and old and not result.get('matched'):
                proof = (_extra(row['extra_data']) or {}).get('notice_verification') or {}
            conn.execute("""INSERT OR REPLACE INTO notice_checks
                (tender_id,site,identity,state,reason,checked_at,matched,attempts,retries,file_error,
                 has_deadline,has_budget,has_eligibility) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (row['id'], row['source_site'], _identity(row), result['state'], result.get('reason', ''),
                 result.get('checked_at'), int(result.get('matched', False)),
                 (old['attempts'] if old else 0) + int(bool(result.get('checked_at'))),
                 (old['retries'] if old else 0) + int(retry), result.get('file_error', ''),
                 int(bool(proof.get('deadline'))), int(bool(proof.get('budget'))),
                 int(bool(proof.get('eligibility')))))


def waiting(row):
    if _ineligible(row):
        return dict(state='skip', reason='취소·결과·행정 통지')
    if ('extra_data' in row.keys()
            and (_extra(row['extra_data']) or {}).get('deadline_note') == '예산소진시까지'):
        return dict(state='conditional', reason='예산 소진 시까지')
    if _screen_only(row['url']):
        return dict(state='manual', reason='브라우저에서 원문 확인 필요')
    if not _address_ok(row['url']):
        return dict(state='manual', reason='개별 원문 자동 확인 대상 외')
    return dict(state='pending', reason='원문 순차 점검 대기')


def compare_once(conn):
    now = _stamp()
    for key, config in official_status().items():
        if not config['configured'] or not config['enabled']:
            continue
        with conn:
            # 재기동이나 다른 작업자가 먼저 실행한 경우 같은 날 호출을 반복하지 않는다.
            acquired = conn.execute("""INSERT INTO notice_official VALUES(?,?,'{"status":"waiting"}')
                ON CONFLICT(site) DO UPDATE SET checked_at=excluded.checked_at,report=excluded.report
                WHERE substr(notice_official.checked_at,1,10)<substr(excluded.checked_at,1,10)""",
                (key, now)).rowcount
        if not acquired:
            continue
        rows = conn.execute("""SELECT tender_number,title,deadline_date FROM tenders
                            WHERE tender_number GLOB ?""", ('FEED:' + key + ':*',)).fetchall()
        try:
            result = compare_official(key, rows)
            report = {k: result[k] for k in ('status','count','matched','conflicts','deadline_conflicts',
                      'deadline_candidates','api_only','ambiguous','local_count') if k in result}
        except Exception:
            report = {'status': 'error'}
        with conn:
            conn.execute('UPDATE notice_official SET report=? WHERE site=?', (json.dumps(report), key))


def _history(cursor):
    history = dict(rounds=0, latest=None, repeat=[])
    if not cursor.execute("SELECT 1 FROM sqlite_master WHERE name='notice_rounds'").fetchone():
        return history
    cutoff = (datetime.now() - timedelta(days=30)).isoformat(' ', timespec='seconds')
    rounds, closed, streaks = set(), set(), {}
    for at, site, stage, reason in cursor.execute("""
            SELECT round_at,site,stage,reason FROM notice_rounds
            WHERE round_at>=? ORDER BY round_at DESC""", (cutoff,)):
        rounds.add(at)
        key = site, stage
        if not reason:
            closed.add(key)
        elif key not in closed:
            entry = streaks.setdefault(key, dict(site=site, stage=stage, streak=0, reason=reason))
            entry['streak'] += 1
    history.update(rounds=len(rounds), latest=max(rounds, default=None),
                   repeat=sorted((e for e in streaks.values() if e['streak'] >= 2),
                                 key=lambda e: (-e['streak'], e['site'], e['stage'])))
    return history


def _issue_category(state, reason, file_error):
    if state == 'deferred' or reason in ('HTTP 429', '첨부 HTTP 429'):
        return '제한·대기'
    if state == 'unavailable' or reason in ('HTTP 401', 'HTTP 403'):
        return '게시 종료·권한'
    if file_error:
        return '첨부 확인'
    if state in ('failed', 'retry'):
        return '원문 오류'
    if state == 'manual':
        return '별도 확인'
    if state in ('empty', 'conditional'):
        return '기한 미확정'


def _current_checks(cursor, output):
    """수정·삭제된 글의 옛 원문 점검 결과를 현재 공고에 합산하지 않는다."""
    issues = Counter()
    for row in cursor.execute("""
        SELECT t.source_site,t.tender_number,t.title,t.url,t.status,t.announced_date,
               t.deadline_date,t.extra_data,c.identity,c.state,c.reason,c.file_error,c.checked_at,
               c.matched,c.retries,c.has_deadline,c.has_budget,c.has_eligibility
        FROM tenders t LEFT JOIN notice_checks c ON c.tender_id=t.id
        WHERE t.deadline_date IS NULL OR c.tender_id IS NOT NULL"""):
        state, reason, file_error = row['state'], row['reason'], row['file_error']
        if not row['identity'] or row['identity'] != _identity(row) or state == 'pending':
            if row['deadline_date']:
                continue
            new = waiting(row)
            state, reason, file_error = new['state'], new['reason'], ''
        elif row['checked_at']:
            output['checked'] += 1
            output['matched'] += row['matched']
            output['retries'] += row['retries']
            output['last_checked'] = max(row['checked_at'], output['last_checked'] or '')
            extra = row['extra_data'] or ''
            if row['has_deadline'] and row['deadline_date'] and '"deadline_source"' in extra:
                output['deadlines'] += 1
            if row['has_budget'] and '"budget_source"' in extra:
                output['budgets'] += 1
            if row['has_eligibility'] and '"eligibility_source"' in extra:
                output['eligibility'] += 1
        elif state == 'manual' and waiting(row)['state'] == 'pending':
            state = 'pending'
        if state == 'pending':
            output['pending'] += 1
        category = _issue_category(state, reason, file_error)
        if category:
            issues[row['source_site'], file_error or reason, category] += 1
    output['issues'] = [dict(site=s, reason=r, category=c, count=count)
                        for (s, r, c), count in issues.most_common()]


def summary(conn):
    conn = conn.cursor()
    conn.row_factory = sqlite3.Row
    exists = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='notice_checks'").fetchone()
    output = dict(checked=0, matched=0, deadlines=0, budgets=0, eligibility=0, pending=0,
                  retries=0, last_checked=None, issues=[], official={}, history=_history(conn))
    if exists:
        _current_checks(conn, output)
    for key, config in official_status().items():
        current = dict(config, status='disabled', checked_at=None, count=0, matched=0,
                       deadline_conflicts=0, deadline_candidates=0)
        if config['enabled']:
            current['status'] = 'waiting' if config['configured'] else 'missing_key'
        if exists and current['status'] == 'waiting':
            saved = conn.execute('SELECT * FROM notice_official WHERE site=?', (key,)).fetchone()
            if saved:
                current.update(json.loads(saved['report']), checked_at=saved['checked_at'])
        output['official'][key] = current
    return output


def pick(conn, enabled_sites, limit=24):
    """수집처별 가장 최근 공고를 순환하고, 남은 자리에 기존 미확인 건을 배정한다."""
    now = datetime.now()
    yesterday = (now - timedelta(days=1)).isoformat(' ', timespec='seconds')
    again = (now - timedelta(minutes=45)).isoformat(' ', timespec='seconds')
    last = dict(conn.execute('SELECT site,max(checked_at) FROM notice_checks GROUP BY site'))
    blocked, failures = set(), Counter()
    for url, state, reason, checked_at in conn.execute("""
        SELECT t.url,c.state,c.reason,c.checked_at FROM notice_checks c JOIN tenders t ON t.id=c.tender_id
        WHERE checked_at>=? AND (state IN ('retry','failed','deferred') OR file_error!='')""", (yesterday,)):
        if not is_supported(url):
            continue
        host = urlsplit(url).hostname
        if state == 'deferred' and '응답 지연' in reason:
            if checked_at >= again:
                blocked.add(host)
        elif state == 'deferred' or reason in ('HTTP 401','HTTP 403','HTTP 429','첨부 HTTP 401','첨부 HTTP 403'):
            blocked.add(host)
        elif checked_at >= again and _transient(reason.removeprefix('첨부 ')):
            failures[host] += 1
            if failures[host] >= 3:
                blocked.add(host)
    # 같은 기관의 다른 원문이 실제로 회복된 경우에만 하루 뒤 한 번 더 확인한다.
    recovered = set()
    for site, url in conn.execute("""SELECT t.source_site,t.url FROM notice_checks c
            JOIN tenders t ON t.id=c.tender_id WHERE c.checked_at>=? AND c.matched=1
            AND c.state IN ('ok','empty') AND c.file_error=''""", (yesterday,)):
        if is_supported(url):
            recovered.add((site, urlsplit(url).hostname))
    taken, options = set(), []
    cutoff = (now - timedelta(days=30)).date().isoformat()
    rows = conn.execute("""SELECT t.id,t.source_site,t.title,t.tender_number,t.url,t.status,t.announced_date,
        t.deadline_date,c.state,c.checked_at,c.identity,c.reason,c.retries,
        CASE WHEN instr(t.extra_data,'"deadline_note"')>0 THEN t.extra_data END extra_data FROM tenders t
        LEFT JOIN notice_checks c ON t.id=c.tender_id WHERE
        (t.deadline_date IS NULL OR t.announced_date>=? OR c.state IN ('retry','deferred')) AND t.url LIKE 'https://%'
        AND t.url NOT LIKE '%g2b.go.kr/%' ORDER BY t.announced_date DESC,t.id DESC""", (cutoff,))
    for row in rows:
        site = row['source_site']
        if enabled_sites is not None and site not in enabled_sites:
            continue
        if waiting(row)['state'] != 'pending':
            continue
        host = urlsplit(row['url']).hostname
        if host in blocked:
            continue
        state = row['state']
        if state and row['identity'] != _identity(row):
            state = None
        sample = (last.get(site) or '') < yesterday and site not in taken
        if state in ('unavailable', 'conditional', 'skip'):
            continue
        if state == 'deferred' and row['checked_at'] < (again if '응답 지연' in row['reason'] else yesterday):
            priority = 2
        elif state == 'retry' and row['checked_at'] < again:
            priority = 0
        elif (state == 'failed' and row['checked_at'] and row['checked_at'] < yesterday
              and (site, host) in recovered and _temporary_failure(row)):
            priority = 1
        elif state in (None, 'pending') or (state == 'manual' and not row['checked_at']):
            priority = 1 if sample else (2 if not row['deadline_date'] else 3)
        elif sample and state in ('ok', 'empty') and (row['announced_date'] or '') >= cutoff:
            priority = 1
        else:
            continue
        taken.add(site)
        options.append((priority, bool(row['deadline_date']), last.get(site) or '', -row['id'], host))
    result, hosts = [], set()
    for _, _, _, neg_id, host in sorted(options):
        if host in hosts:
            continue
        hosts.add(host)
        result.append(dict(conn.execute(f'SELECT {_COLUMNS} FROM tenders WHERE id=?', (-neg_id,)).fetchone()))
        if len(result) >= limit:
            break
    return result


def run_batch(conn, enabled_sites, crawl_lock):
    """정기 수집을 기다리게 하지 않는다. 제출 직전에만 수집과 같은 잠금을 사용한다."""
    ensure_schema(conn)
    compare_once(conn)
    round_at = _stamp()
    with conn:
        conn.execute('DELETE FROM notice_rounds WHERE round_at<?',
                     ((datetime.now() - timedelta(days=30)).isoformat(' ', timespec='seconds'),))
    start = time.monotonic()
    done = 0
    for row in pick(conn, enabled_sites):
        if crawl_lock.locked() or time.monotonic() - start >= 180:
            break
        try:
            item = verify(row)
        except Exception as error:
            item = assess(row, None, error='자료 판독 실패 ' + type(error).__name__)
        if not crawl_lock.acquire(blocking=False):
            break
        try:
            store(conn, [(row, item)], round_at=round_at)
            done += 1
        finally:
            crawl_lock.release()
    return done
