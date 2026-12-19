"""공개 원문을 대조하고 확인한 정보만 기존 공고에 덧붙인다."""
from datetime import datetime, timedelta
import json
import re
import sqlite3
from collections import Counter
import time
from urllib.parse import urlsplit

import requests
import notice_queue
import notice_quality
from notice_titles import candidate, verified_title, with_title

from crawlers.base_crawler import listing_session
from crawlers.official_notices import compare_official, official_status
from notice_agencies import HrdAttachment, hrd_attachment, hrd_detail, kwater_detail, jeju_detail, jejutp_detail
from deduplication import _ALIO
from notice_alio import _DETAIL as _ALIO_DETAIL, alio_detail, alio_numbers, with_alio_deadline
from notice_documents import (review_evidence, corroborated_receipt, attachment_text, match_document_number,
                              has_overprinted_title, scanned_text, board_number_conflict, board_numbers,
                              document_mismatch, specification_matches)
from notice_grants import grant_comparison
from notice_incubator import match_incubator
from notice_kinds import classify_notice
from notice_relocations import gb_relocated, is_old_gb, is_new_gb_url, gbtp_header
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
            or re.search(r'선정(?:변경)?결과공고$', normalized(row['title']))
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
    # 목록의 접수 마감 표기가 본문 제목에서 빠진 경우 사업 연도·제목·마감을 함께 대조한다.
    dated = re.fullmatch(r'(20\d\d년)\s+(.+모집\s*공고)\(~(\d\d\.\d\d\.\d\d)\(([월화수목금토일])\) (\d\d:\d\d)\)', title)
    if dated:
        heading = normalized(text[:240])
        name = normalized(dated[2])
        if len(name) < 10 or name not in heading or dated[1] not in heading:
            return False
        evidence, ambiguous = review_evidence(text)
        when = evidence.get('deadline')
        return bool(when and not ambiguous and not evidence['date_only']
                    and when.strftime('%y.%m.%d') == dated[3]
                    and '월화수목금토일'[when.weekday()] == dated[4]
                    and when.strftime('%H:%M:%S') == dated[5] + ':00')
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
        return bool(_ALIO_DETAIL.fullmatch(url))
    return (host not in ('fanfandaero.kr', 'ebid.ex.co.kr', 'ebid.lh.or.kr',
                         'ebid.korail.com') and not url.endswith((
                             'bsnsPblanc', 'BD_CODE=gosi_notice', 'BBSMSTR_000000000003', '/SHNTS005M0.do')))


def _compare_numbers(page, doc, number, site=''):
    """같은 번호를 확인한 경우만 과거 충돌을 닫는다. 표지에 번호가 없으면 판단하지 않는다."""
    if page.get('attachment_bid_ref'):
        codes = alio_numbers(page, doc)
        if codes and codes[0] != codes[1]:
            kind = '차수' if codes[0].split('-')[0] == codes[1].split('-')[0] else '공고번호'
            return False, [*codes, f'알리오 상세와 첨부 표지의 입찰 {kind}가 다릅니다.']
    else:
        codes = board_numbers(page.get('text', ''), doc, number, site)
        if board_number_conflict(codes):
            return False, [*codes, '같은 발급처의 공고번호가 서로 다릅니다.']
    return bool(codes), None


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
    mismatch = False
    if doc:
        extra = _extra(row['extra_data']) or {}
        number_match = match_document_number(extra.get('notice_number'), page['text'], doc,
                                             title=row['title'], filename=filename)
        if number_match is None and page.get('hrd_detail'):
            from notice_agencies import hrd_revised_notice
            number_match = hrd_revised_notice(row, page, doc, filename)
        same_number, different = _compare_numbers(page, doc, extra.get('notice_number'),
                                                  row['source_site'] if 'source_site' in row.keys() else '')
        mismatch_reason = document_mismatch(row['title'], page['text'], doc, filename)
        if not different and not mismatch_reason and number_match is None:
            grant, different = grant_comparison(row, page['text'], doc, filename)
            if grant is not None:
                number_match = grant
            if grant:
                result['comparison_detail'] = '지원사업 공고번호·사업명 또는 정정 사업명·마감 일치'
            elif grant is None and match_incubator(row, page['text'], doc, filename):
                number_match = True
                result.update(incubator_verified=True, comparison_detail='입주기업 모집 공고의 서명일·모집 규모·접수 기간 일치')
        spec = row['title'].lstrip().startswith('[사전규격공개]')
        if spec and not different and not mismatch_reason:
            if specification_matches(row['title'],page['text'],doc,filename):
                # 사전규격서에는 향후 본입찰용 예시 일정과 금액이 들어갈 수 있다.
                result.update(state='empty',reason='사전규격 문서 일치 · 본입찰 마감 별도 확인',
                              checked_filename=filename, comparison_detail='사전규격서 표지와 공개 사업명 일치')
                return result
            mismatch_reason = '사전규격 공개 사업과 제안요청서 표지 대조 필요'
        mismatch = bool(different or mismatch_reason) or number_match is False or (
            number_match is None and not _related(row['title'], doc) and not has_overprinted_title(row['title'], doc))
        if mismatch:
            result['file_error'] = file_error = ('본문과 첨부의 공고번호 불일치' if different else '첨부와 공고명 대조 필요')
            if different:
                result['conflicts'] = {'number': different}
                if page.get('attachment_bid_ref'):
                    result.update(invalidate_alio=True, state='empty', reason=file_error)
            elif mismatch_reason:
                result['comparison_detail'] = mismatch_reason
            elif number_match is False:
                result['comparison_detail'] = '공고번호·사업명·발급기관 일치 근거 부족'
            else:
                result['comparison_detail'] = '문서에서 같은 공고 제목을 확인하지 못함'
        else:
            sources.append(('첨부 공고문', doc))
        result['checked_filename'] = filename
    # 게시일보다 오래된 첨부도 서로 다른 연도를 명시하면 충돌이다. 날짜 필터는 대조 후 적용한다.
    parts, conflicting = [], False
    for source, text in sources:
        evidence, ambiguous = review_evidence(text)
        parts.append((source, evidence))
        conflicting = conflicting or ambiguous
    comparable_amounts = True
    if len(parts) == 2:
        main, attachment = parts[0][1],parts[1][1]
        if conflicting and same_number and not file_error:
            receipt = corroborated_receipt(page['text'], attachment)
            if receipt:
                main.update(receipt)
                conflicting = False
        if main.get('budget') and attachment.get('budget'):
            comparable_amounts = notice_quality.same_amount_type(main, attachment)
        gaps = notice_quality.differences(main,attachment)
        if gaps:
            result['conflicts'] = gaps
        result['agreed'] = [kind for kind in ('budget','deadline')
                            if kind not in gaps and main.get(kind) and main[kind] == attachment.get(kind)
                            and (kind != 'budget' or comparable_amounts)
                            and (kind != 'deadline' or (not conflicting and main['date_only']==attachment['date_only']))]
        if same_number:
            result['agreed'].append('number')
    dates = [(s, p) for s, p in parts if p.get('deadline')]
    conflicting = (conflicting or len({p['deadline'].date() for _, p in dates}) > 1
                   or len({p['deadline'] for _, p in dates if not p['date_only']}) > 1)
    if not row['deadline_date'] or _supplemented(row):
        if mismatch or file_error == '첨부와 공고명 대조 필요':
            # 원문만 보면 단일 시각이어도, 연결된 공고문의 다른 시각을 배제할 수 없다.
            result.update(state='empty', reason=file_error)
        elif conflicting:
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
        if comparable_amounts and len(amounts) == 1 and part.get('budget') and 'budget' not in result:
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


_REFERENCE_FILE = re.compile(
    r'긴급\s*입찰\s*공고\s*사유서|상생결제제도\s*안내자료|\[참고\s*\d*\].*FAQ', re.I)


def _document_choices(row, files):
    """공고와 무관한 공통 배너를 거르고 같은 문서의 다른 형식 하나만 예비로 둔다."""
    eligible = []
    for url, label in files:
        if _REFERENCE_FILE.search(label):
            continue
        if '전세' not in row['title'] and re.search(r'전세.*체크리스트', label):
            continue
        if _file_order((url, label))[0]:
            # 별지 자체가 기관 공고문인 경우만 허용한다. 같은 별지의 지원서 등은 제외한다.
            body = re.sub(r'^\s*[【\[]별지\s*제\s*[0-9]{1,3}\s*호\s*서식[】\]]\s*', '', label)
            if (body == label or not re.search(r'공고|고시문', body) or _file_order((url, body))[0]
                    or re.search(r'신청|지원서|후보자|자기소개서|제출서류', body)):
                continue
        eligible.append((url, label))
    if not eligible:
        return []

    def priority(pair):
        label = pair[1]
        supplement = (re.search(r'공고\s*승인|제안\s*요청서|과업\s*지시서|제출서류|자기소개서|구매\s*확인서|학교경영계획서', label)
                      and not re.search(r'공고문|고시문', label))
        return not bool(re.search('공고|고시문|모집|공모', label)), bool(supplement), _file_order(pair)

    first = min(eligible, key=priority)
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


def _check_scan(row, page, scan, file_error=''):
    """문자 인식의 숫자 오독을 막는다. 일치해도 금액·자격·날짜는 본문의 근거만 사용한다."""
    number = (_extra(row['extra_data']) or {}).get('notice_number')
    same = match_document_number(number, page['text'], scan) is True
    evidence, ambiguous = review_evidence(scan)
    body = assess(row, page, file_error=file_error)
    official, conflict = review_evidence(page['text'])
    if same and not ambiguous and not conflict:
        differences = notice_quality.differences(official,evidence,scan=True)
        if differences:
            body['conflicts'] = differences
    if (same and not ambiguous and not conflict and evidence.get('deadline')
            and official.get('deadline') == evidence['deadline']
            and official['date_only'] == evidence['date_only']):
        return dict(body, file_checked=True, agreed=['deadline'] if not file_error else [])
    issue = '첨부 스캔본 · 일정 대조 필요' if same else '첨부 스캔본 · 공고번호 대조 필요'
    for key in ('deadline', 'deadline_source', 'deadline_evidence', 'date_only'):
        body.pop(key, None)
    if conflict:
        body['invalidate_schedule'] = True
        issue_reason = '복수 일정 또는 조건부 접수'
    else:
        issue_reason = issue
        if official.get('deadline') and _supplemented(row):
            # 스캔 오독만으로 기존 값을 지우지 않는다. 본문이 명확히 바뀐 경우만 보류한다.
            prior = _extra(row['extra_data'])['notice_verification']
            precision = 10 if official['date_only'] or prior.get('date_only', True) else 19
            if prior['deadline'][:precision] != str(official['deadline'])[:precision]:
                body['invalidate_schedule'] = True
    if file_error:
        # 예비 파일의 접속 제한은 유지하되 일치하지 않는 날짜를 복원하지 않는다.
        if body['state'] == 'ok' and not row['deadline_date']:
            body.update(state='empty', reason=issue_reason)
        return dict(body, file_checked=True)
    return dict(body, file_checked=True, file_error=issue, state='empty', reason=issue_reason)


def assess_page(row, page, client):
    if not page['match'] or page.get('cancellation_hint') or _ineligible(row):
        return assess(row, page)
    choices = _document_choices(row, page['files'])
    if not choices:
        error = page.get('file_error', '')
        if not error and any(_REFERENCE_FILE.search(label) for _, label in page['files']):
            error = '보조자료 외에 대조할 공고문 미확인'
        return dict(assess(row, page, file_error=error), no_document=True)
    doc = ''
    scan = ''
    error = '첨부 판독 불가'
    for link, label in choices:
        time.sleep(1.5)
        try:
            content = (hrd_attachment(link, client) if isinstance(link, HrdAttachment)
                       else read_public(link, client, 8 << 20))
            if re.match(br'\s*(?:\xef\xbb\xbf)?\s*<(?:!doctype\s+html|html\b)', content[:200], re.I):
                error = '첨부 대신 기관 안내 화면 수신'
                break
            doc = attachment_text(content)
            if not doc and not scan:
                scan = scanned_text(content)
                scan_label = label
        except OriginError as exc:
            error = '첨부 ' + str(exc)
            break
        if doc:
            error = ''
            break
    if scan and not doc:
        return dict(_check_scan(row, page, scan, '' if error == '첨부 판독 불가' else error),
                    checked_filename=scan_label)
    return dict(assess(row, page, doc, label, file_error=error), file_checked=True, checked_filename=label)


def verify(row):
    url = row['url']
    if not _address_ok(url):
        return assess(row, None, error='개별 원문 자동 확인 대상 외')
    try:
        address = urlsplit(url)
        host = address.hostname
        busan = host == 'www.busan.go.kr' and address.path == '/nbgosi/view'
        # 부산은 정상 동작하는 고시공고 목록과 같은 세션 설정을 상세·첨부까지 유지한다.
        with (listing_session() if busan else requests.Session()) as client:
            if not busan:
                client.headers['User-Agent'] = 'Mozilla/5.0 (compatible; HighSearch notice monitor; +https://ht-search.com)'
            if is_old_gb(row):
                page = gb_relocated(row, client)
            elif host == 'www.hrdkorea.or.kr' and address.path == '/3/1/1':
                page = hrd_detail(url, row['title'], client, announced_date=row['announced_date'])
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
                tp = host == 'www.gbtp.or.kr' and address.path == '/user/boardDetail.do'
                if tp:
                    content, location = read_public(url, client, 6_000_000, with_location=True,
                                                    prefix_reader=lambda data: gbtp_header(row, data))
                else:
                    from notice_intake import consume
                    content, location = consume(row) or read_public(url, client, with_location=True)
                html = as_html(content)
                page = inspect_html(row['title'], location, html)
                if page['match'] and (title := verified_title(row, location, html)):
                    checked = with_title(row, title)
                    return dict(assess_page(checked, page, client), verified_title=title)
                if tp and content.startswith(b'<table data-highsearch-gbtp="header-only">'):
                    page['file_error'] = '공식 접수표만 확인 · 이미지 본문과 첨부 미확인'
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
        if 'g2b_ref' in proof and any(field in updates and updates[field] != getattr(ex, field)
                                      for field in ('agency', 'source_site', 'tender_number')):
            proof.pop('g2b_ref')
        if any(key in proof for key in _PROOF_FIELDS):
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
CREATE TABLE IF NOT EXISTS notice_previous_matches(
    tender_id INTEGER PRIMARY KEY, identity TEXT NOT NULL, checked_at TEXT NOT NULL, file_error TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS notice_followups(
    tender_id INTEGER PRIMARY KEY, identity TEXT NOT NULL, other_id INTEGER NOT NULL,
    other_identity TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS notice_rounds(
    round_at TEXT NOT NULL, site TEXT NOT NULL, stage TEXT NOT NULL, reason TEXT NOT NULL,
    PRIMARY KEY(round_at, site, stage)
);
CREATE TABLE IF NOT EXISTS notice_official(site TEXT PRIMARY KEY, checked_at TEXT NOT NULL, report TEXT NOT NULL);
"""
_COLUMNS = 'id,source_site,title,tender_number,url,status,announced_date,deadline_date,extra_data'
_PROOF_FIELDS = ('deadline', 'budget', 'eligibility', 'g2b_ref')
_EVIDENCE = ('checked_at', 'incubator_verified', 'deadline', 'date_only', 'deadline_source', 'deadline_evidence',
             'budget', 'budget_evidence', 'budget_source', 'eligibility', 'eligibility_source', 'filename')


def ensure_schema(conn):
    conn.executescript(_CHECKS + notice_queue.SCHEMA + notice_quality.SCHEMA)


def _alio_reference(row, result, prior, proof):
    """마감 보완과 독립적으로 확인한 알리오 연결을 갱신한다. 반환값은 기존 연결의 철회 여부다."""
    if row['source_site'] != _ALIO or result['state'] not in ('ok', 'empty', 'manual'):
        return False
    seq = _ALIO_DETAIL.fullmatch(row['url'] or '')
    if not seq or row['tender_number'] != 'ALIO-' + seq[1]:
        return False
    if 'g2b_ref' not in result:
        return prior.pop('g2b_ref', None) is not None
    ref = result['g2b_ref']
    if (isinstance(ref, (tuple, list)) and len(ref) == 2 and all(isinstance(v, str) for v in ref)
            and re.fullmatch(r'R[0-9]{2}BK[0-9]{8}', ref[0]) and re.fullmatch(r'[0-9]{3}', ref[1])
            and list(ref) != prior.get('g2b_ref')):
        proof['g2b_ref'] = list(ref)
    return False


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
    retracted = False
    if ('number' in result.get('conflicts', {}) and prior.get('filename')
            and prior['filename'] == (result.get('checked_filename') or '')[:150]):
        # 번호가 틀린 바로 그 파일로 채운 항목만 철회한다. 목록 자체의 값은 건드리지 않는다.
        for field in ('deadline', 'budget', 'eligibility'):
            if prior.get(field+'_source') != '첨부 공고문':
                continue
            if field == 'deadline' and _supplemented(row):
                deadline = None
            for key in (field, field+'_source', field+'_evidence'):
                prior.pop(key, None)
            if field == 'deadline':
                prior.pop('date_only', None)
            retracted = True
        if retracted:
            prior.pop('filename', None)
    if 'budget' in result.get('conflicts', {}):
        proof.update(budget=None,budget_evidence='본문과 첨부의 금액이 달라 발주기관 확인이 필요합니다.',
                     budget_source='본문·첨부')
    if deadline and not _supplemented(row):
        for k in ('deadline', 'deadline_source', 'deadline_evidence', 'date_only'):
            proof.pop(k, None)
    elif 'deadline' in proof:
        deadline = datetime.fromisoformat(proof['deadline']).isoformat(' ', timespec='microseconds')
    elif deadline and (result.get('reason') == '복수 일정 또는 조건부 접수' or result.get('invalidate_schedule')
                       or (result.get('invalidate_alio') and prior.get('deadline_source') == '나라장터 대조')):
        deadline = None
        for k in ('deadline', 'deadline_source', 'deadline_evidence', 'date_only'):
            prior.pop(k, None)
    if 'g2b_ref' in prior or 'g2b_ref' in result:
        retracted = _alio_reference(row, result, prior, proof) or retracted
    if not retracted and deadline == row['deadline_date'] and not any(k in proof for k in _PROOF_FIELDS):
        return prior
    # 재확인 때 파일 판독이 실패하더라도 이미 확인한 근거는 사라지지 않는다.
    merged = {**prior, **proof}
    if any(k in merged for k in _PROOF_FIELDS):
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


def _bad_request(check):
    return (check['retries'] == 0 and check['state'] in ('failed', 'empty', 'ok')
            and (check['reason'] == 'HTTP 400' or check['file_error'] == '첨부 HTTP 400'))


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


def _save_followup(conn, row, review):
    """공식 목록과 상세에서 별도로 대조한 글만 연결한다. 제목으로 자동 병합하지 않는다."""
    other_id = review.get('followup_id')
    if review.get('matched') or other_id:
        conn.execute('DELETE FROM notice_followups WHERE tender_id=?', (row['id'],))
    if (not other_id or other_id == row['id'] or review.get('matched')
            or review['state'] not in ('manual', 'unavailable')):
        return
    other = _load(conn, other_id)
    if not other or other['source_site'] != row['source_site'] or other['title'] != review.get('followup_title'):
        return
    verified = conn.execute('SELECT identity FROM notice_checks WHERE tender_id=? AND matched=1',
                            (other_id,)).fetchone()
    if verified and verified[0] == _identity(other):
        conn.execute('INSERT OR REPLACE INTO notice_followups VALUES(?,?,?,?)',
                     (row['id'], _identity(row), other_id, verified[0]))


def followup_notice(conn, tender_id):
    """수정·삭제된 공고에는 이전 연결을 표시하지 않는다. 화면 조회로 원문을 재요청하지 않는다."""
    cur = conn.cursor()
    cur.row_factory = sqlite3.Row
    if not cur.execute("SELECT 1 FROM sqlite_master WHERE name='notice_followups'").fetchone():
        return
    link = cur.execute("""SELECT f.*, a.reason FROM notice_followups f
        JOIN notice_checks a ON a.tender_id=f.tender_id AND a.identity=f.identity AND a.matched=0
        JOIN notice_checks b ON b.tender_id=f.other_id AND b.identity=f.other_identity AND b.matched=1
        WHERE f.tender_id=? AND a.state IN ('manual','unavailable')""", (tender_id,)).fetchone()
    if link:
        former, other = _load(cur, tender_id), _load(cur, link['other_id'])
        if (former and other and _identity(former) == link['identity']
                and _identity(other) == link['other_identity'] and former['source_site'] == other['source_site']):
            return dict(id=other['id'], title=other['title'], reason=link['reason'])


# 사업동향은 원문 보완이 실제로 공고를 바꾼 회차만 다시 읽는다.
tender_revision = 0


def _trend_values(row):
    """재확인 시각이나 예산 근거만 바뀌면 통계를 다시 계산할 필요가 없다."""
    proof = (_extra(row['extra_data']) or {}).get('notice_verification')
    keys = ('g2b_ref', 'incubator_verified', 'deadline_source', 'date_only', 'deadline')
    linkage = tuple(proof.get(key) for key in keys) if isinstance(proof, dict) else ()
    return row['title'], row['status'], row['deadline_date'], row['url'], linkage


def store(conn, reviews, *, round_at=None):
    """네트워크 대기가 모두 끝난 후에만 쓰기 잠금을 잡고 식별 정보를 재대조한다."""
    global tender_revision
    changed = False
    accepted, followups = 0, []
    with conn:
        if not conn.in_transaction:
            conn.execute('BEGIN IMMEDIATE')
        for original, review in reviews:
            row = conn.execute(f'SELECT {_COLUMNS} FROM tenders WHERE id=?', (original['id'],)).fetchone()
            if row is None or _identity(row) != _identity(original):
                continue
            result = dict(review)
            if result.get('conflicts') and result.get('file_error') in (None,'','첨부와 공고명 대조 필요'):
                labels = {'number':'공고번호', 'budget':'금액', 'deadline':'마감'}
                fields = '·'.join(v for k,v in labels.items() if k in result['conflicts'])
                result['file_error'] = f'본문과 첨부의 {fields} 불일치'
            old = conn.execute('SELECT * FROM notice_checks WHERE tender_id=?', (row['id'],)).fetchone()
            if old and old['identity'] != _identity(row):
                old = None
            if old and old['checked_at'] and (not result.get('checked_at')
                                             or result['checked_at'] <= old['checked_at']):
                continue
            if result.get('g2b_ref'):
                result = with_alio_deadline(conn, row, result)
            if result.get('verified_url') and 'agency' in original.keys() and is_old_gb(row):
                current = _load(conn, row['id'])
                if original['agency'] != current.get('agency'):
                    continue
            saved, before = row, conn.total_changes
            row = _restore_verified_url(conn, row, result)
            if result.get('matched') and result.get('verified_title'):
                row = with_title(row, result['verified_title'])
                conn.execute('UPDATE tenders SET title=?,status=?,extra_data=? WHERE id=?',
                             (row['title'], row['status'], row['extra_data'], row['id']))
            proof = _save_proof(conn, row, result) if result.get('matched') else {}
            if not changed and conn.total_changes != before:
                current = conn.execute(f'SELECT {_COLUMNS} FROM tenders WHERE id=?', (row['id'],)).fetchone()
                changed = _trend_values(saved) != _trend_values(current)
            retry = bool(old and (old['state'] == 'retry' or _temporary_failure(old) or _bad_request(old) or (old['state'] == 'deferred'
                                  and old['reason'] in ('HTTP 429','첨부 HTTP 429'))))
            if retry and result['state'] in ('retry', 'deferred'):
                result['state'] = 'failed'
            if round_at:
                _record_round(conn, round_at, row['source_site'], result)
            if not proof and old and not result.get('matched'):
                proof = (_extra(row['extra_data']) or {}).get('notice_verification') or {}
            if old and old['matched'] and old['checked_at'] and not result.get('matched'):
                conn.execute("""INSERT OR REPLACE INTO notice_previous_matches VALUES(?,?,?,?)""",
                             (row['id'], old['identity'], old['checked_at'], old['file_error']))
            elif result.get('matched') or not old:
                conn.execute('DELETE FROM notice_previous_matches WHERE tender_id=?', (row['id'],))
            conn.execute("""INSERT OR REPLACE INTO notice_checks
                (tender_id,site,identity,state,reason,checked_at,matched,attempts,retries,file_error,
                 has_deadline,has_budget,has_eligibility) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (row['id'], row['source_site'], _identity(row), result['state'], result.get('reason', ''),
                 result.get('checked_at'), int(result.get('matched', False)),
                 (old['attempts'] if old else 0) + int(bool(result.get('checked_at'))),
                 (old['retries'] if old else 0) + int(retry), result.get('file_error', ''),
                 int(bool(proof.get('deadline'))), int(bool(proof.get('budget'))),
                 int(bool(proof.get('eligibility')))))
            category = _issue_category(result['state'], result.get('reason',''), result.get('file_error',''))
            notice_quality.record(conn, row['id'], _identity(row), result, category, old)
            if round_at and old and old['checked_at']:
                prior = _issue_category(old['state'], old['reason'], old['file_error'])
                notice_quality.record_recovery(conn, row, _identity(row), result, prior, proof)
            if result.get('followup_id') or (old and not old['matched'] and result.get('matched')):
                followups.append((row, result))
            notice_queue.finish(conn, (original['id'], _identity(original)), result.get('checked_at'),
                                bool(result.get('matched')), not row['deadline_date'] and bool(proof.get('deadline')))
            accepted += 1
        # 같은 묶음에서 후속 공고의 점검 결과가 먼저 오든 나중에 오든 같은 기준으로 대조한다.
        for row, result in followups:
            _save_followup(conn, row, result)
    if changed:
        tender_revision += 1
    return accepted


def waiting(row):
    if _ineligible(row) and not candidate(row):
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
    issues, pending = Counter(), []
    previous = {}
    if cursor.execute("SELECT 1 FROM sqlite_master WHERE name='notice_previous_matches'").fetchone():
        previous = {(r[0], r[1]): r[2] for r in cursor.execute(
            'SELECT tender_id,identity,file_error FROM notice_previous_matches')}
    for row in cursor.execute("""
        SELECT t.id,t.source_site,t.tender_number,t.title,t.url,t.status,t.announced_date,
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
            pending.append(((row['id'], _identity(row)), row['source_site'], urlsplit(row['url']).hostname))
        category = _issue_category(state, reason, file_error)
        if category:
            key = row['id'], row['identity']
            if category == '원문 오류' and key in previous:
                reason += ' · 이전 원문 일치' + (' / ' + previous[key] if previous[key] else '')
            issues[row['source_site'], file_error or reason, category] += 1
    output['issues'] = [dict(site=s, reason=r, category=c, count=count)
                        for (s, r, c), count in issues.most_common()]
    return pending


def summary(conn, enabled_sites=None):
    """첫 점검을 저장하는 중에도 대기·완료 수의 기준 시점을 일치시킨다."""
    conn.execute('SAVEPOINT notice_summary')
    try:
        return _summary(conn.cursor(), enabled_sites)
    finally:
        conn.execute('RELEASE notice_summary')


def _summary(conn, enabled_sites):
    conn.row_factory = sqlite3.Row
    exists = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='notice_checks'").fetchone()
    output = dict(checked=0, matched=0, deadlines=0, budgets=0, eligibility=0, pending=0,
                  retries=0, last_checked=None, issues=[], official={}, history=_history(conn))
    if exists:
        pending = _current_checks(conn, output)
        output['queue'] = notice_queue.stats(conn, pending, _blocked(conn, datetime.now()), enabled_sites)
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


def _blocked(conn, now, spacing=0):
    yesterday = (now - timedelta(days=1)).isoformat(' ', timespec='seconds')
    again = (now - timedelta(minutes=45)).isoformat(' ', timespec='seconds')
    short_wait = (now - timedelta(minutes=8)).isoformat(' ', timespec='seconds')
    recent = (now - timedelta(seconds=spacing)).isoformat(' ', timespec='seconds')
    blocked, failures = notice_queue.paused(conn, now), Counter()
    for url, state, reason, checked_at in conn.execute("""
        SELECT t.url,c.state,c.reason,c.checked_at FROM notice_checks c JOIN tenders t ON t.id=c.tender_id
        WHERE checked_at>=? AND (state IN ('retry','failed','deferred') OR file_error!=''
          OR checked_at>?)""", (yesterday, recent)):
        if not is_supported(url):
            continue
        host = urlsplit(url).hostname
        if spacing and checked_at > recent:
            blocked.add(host)
        if state == 'deferred' and '응답 지연' in reason:
            if checked_at >= again:
                blocked.add(host)
        elif state == 'deferred' or reason.removeprefix('첨부 ') in ('HTTP 401','HTTP 403','HTTP 429'):
            blocked.add(host)
        elif checked_at >= again and (state == 'failed' or _transient(reason.removeprefix('첨부 '))):
            failures[host] += 1
            if failures[host] >= 3 or (checked_at >= short_wait and _transient(reason.removeprefix('첨부 '))):
                blocked.add(host)
    return blocked


def register_queue(conn):
    """등록과 화면 표시에서 같은 제외 조건을 사용한다."""
    counters = dict(checked=0, matched=0, deadlines=0, budgets=0, eligibility=0,
                    pending=0, retries=0, last_checked=None)
    pending = _current_checks(conn.cursor(), counters)
    notice_queue.register(conn, (key for key, _, _ in pending), _stamp())


def _plan(conn, enabled_sites, spacing=0):
    now = datetime.now()
    yesterday = (now - timedelta(days=1)).isoformat(' ', timespec='seconds')
    again = (now - timedelta(minutes=45)).isoformat(' ', timespec='seconds')
    last = dict(conn.execute('SELECT site,max(checked_at) FROM notice_checks GROUP BY site'))
    blocked = _blocked(conn, now, spacing)
    initial = notice_queue.originals(conn)
    # 같은 기관의 다른 원문이 실제로 회복된 경우에만 하루 뒤 한 번 더 확인한다.
    recovered = {}
    for site, url, at in conn.execute("""SELECT t.source_site,t.url,c.checked_at FROM notice_checks c
            JOIN tenders t ON t.id=c.tender_id WHERE c.checked_at>=? AND c.matched=1
            AND c.state IN ('ok','empty') AND c.file_error=''""", (yesterday,)):
        if is_supported(url):
            key = site, urlsplit(url).hostname
            recovered[key] = max(at, recovered.get(key, ''))
    taken, options = set(), []
    file_ids, files = notice_queue.pending_files(conn), []
    last_by_host = {}
    cutoff = (now - timedelta(days=30)).date().isoformat()
    fresh = (now - timedelta(days=7)).date().isoformat()
    rows = conn.execute("""SELECT t.id,t.source_site,t.title,t.tender_number,t.url,t.status,t.announced_date,
        t.deadline_date,c.state,c.checked_at,c.identity,c.reason,c.retries,c.file_error,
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
            priority, lane = 0, 'retry'
        elif state == 'retry' and row['checked_at'] < again:
            priority, lane = 0, 'retry'
        elif (state and _bad_request(row) and row['checked_at'] and row['checked_at'] < again
              and recovered.get((site, host), '') > row['checked_at']):
            # HTTP 400은 그 뒤 같은 기관의 다른 원문이 정상일 때만 한 번 확인한다.
            priority, lane = 0, 'retry'
        elif (state == 'failed' and row['checked_at'] and row['checked_at'] < yesterday
              and (site, host) in recovered and _temporary_failure(row)):
            priority, lane = 0, 'retry'
        elif state in (None, 'pending') or (state == 'manual' and not row['checked_at']):
            if row['deadline_date']:
                priority, lane = (3 if sample else 4), 'sample'
            elif (row['id'], _identity(row)) not in initial:
                priority, lane = 1, 'new'
            else:
                priority = 2
                lane = 'fresh' if (row['announced_date'] or '') >= fresh else 'old'
        elif state == 'empty' and not row['deadline_date'] and row['id'] in file_ids:
            last_by_host[host] = max(last_by_host.get(host, ''), last.get(site) or '')
            files.append((host, row['id']))
            continue
        elif sample and state in ('ok', 'empty') and (row['announced_date'] or '') >= cutoff:
            priority, lane = 3, 'sample'
        else:
            continue
        taken.add(site)
        options.append((priority, bool(row['deadline_date']), last.get(site) or '', -row['id'], host, lane))
    # 기관별 마지막 확인 시각이 오래된 곳부터 배정한다. 같은 기관에서는 최근 공고가 우선이다.
    file_hosts = {}
    for host, tender_id in files:
        file_hosts.setdefault(host, tender_id)
    ordered = sorted(file_hosts.items(), key=lambda pair: last_by_host.get(pair[0], ''))
    return notice_queue.rotation(options, ordered, share_backlog=now.minute % 10 == 0)


def _load(conn, tender_id):
    row = conn.execute(f'SELECT {_COLUMNS} FROM tenders WHERE id=?', (tender_id,)).fetchone()
    if row is None:
        return None
    item = dict(row)
    if is_old_gb(item):
        # 이전 게시판의 축약된 부서명과 잘린 제목을 상세의 정식 부서명과 대조한다.
        record = conn.execute('SELECT * FROM tenders WHERE id=?', (tender_id,)).fetchone()
        item['agency'] = dict(record).get('agency')
    return item


def pick(conn, enabled_sites, limit=24):
    """실행하지 않고 서버별 다음 한 건씩만 조회한다."""
    return [_load(conn, ids[0]) for ids in list(_plan(conn, enabled_sites).values())[:limit]]


def run_batch(conn, enabled_sites, crawl_lock, *, interval=25, limit=96):
    """정기 수집을 기다리게 하지 않는다. 제출 직전에만 수집과 같은 잠금을 사용한다."""
    if crawl_lock.locked():
        return 0
    ensure_schema(conn)
    compare_once(conn)
    register_queue(conn)
    round_at = _stamp()
    with conn:
        conn.execute('DELETE FROM notice_rounds WHERE round_at<?',
                     ((datetime.now() - timedelta(days=30)).isoformat(' ', timespec='seconds'),))
    plan = _plan(conn, enabled_sites, interval)

    def check(row):
        try:
            return verify(row)
        except Exception as error:
            return assess(row, None, error='자료 판독 실패 ' + type(error).__name__)

    def save(row, item):
        written = 0
        if crawl_lock.acquire(blocking=False):
            try:
                written = store(conn, [(row, item)], round_at=round_at)
            finally:
                crawl_lock.release()
        if not written:
            # 수집 중이거나 막 수정된 공고에 옛 결과를 쓰지는 않되, 기관의 요청 제한은 지킨다.
            reason = item.get('reason', '').removeprefix('첨부 ')
            if reason in ('HTTP 401', 'HTTP 403', 'HTTP 429', '도메인 제한'):
                notice_queue.pause(conn, urlsplit(row['url']).hostname, 1440)
            elif _transient(reason) or '응답 지연' in reason:
                notice_queue.pause(conn, urlsplit(row['url']).hostname, 45)
        return written

    return notice_queue.dispatch(plan, lambda n: _load(conn, n), check, save, crawl_lock.locked,
                                 interval=interval, limit=limit)
