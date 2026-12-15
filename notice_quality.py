"""기관별 점검 품질과 검토 근거. 원문·파일 내용, 인증값은 저장하지 않는다."""
from collections import defaultdict
from datetime import datetime, timedelta
from hashlib import sha256
import json
import re
import sqlite3

from notice_health import collection_health
from notice_origin import is_supported
from notice_queue import pending_files


SCHEMA = """
CREATE TABLE IF NOT EXISTS notice_recovery_attempts (
    tender_id INTEGER NOT NULL, identity TEXT NOT NULL, kind TEXT NOT NULL, checked_at TEXT NOT NULL,
    recovered INTEGER NOT NULL, new_deadline INTEGER NOT NULL,
    PRIMARY KEY (tender_id, identity, kind, checked_at)
);
CREATE INDEX IF NOT EXISTS idx_notice_recovery_checked ON notice_recovery_attempts(checked_at);
CREATE TABLE IF NOT EXISTS notice_quality_events (
    tender_id INTEGER NOT NULL, identity TEXT NOT NULL, checked_at TEXT NOT NULL,
    category TEXT NOT NULL, reason TEXT NOT NULL, first_at TEXT NOT NULL,
    file_state TEXT NOT NULL, filename TEXT NOT NULL, detail TEXT NOT NULL,
    PRIMARY KEY (tender_id, identity, checked_at)
);
CREATE TABLE IF NOT EXISTS notice_conflicts (
    tender_id INTEGER NOT NULL, kind TEXT NOT NULL, identity TEXT NOT NULL,
    body TEXT NOT NULL, attachment TEXT NOT NULL, filename TEXT NOT NULL, reason TEXT NOT NULL,
    first_at TEXT NOT NULL, checked_at TEXT NOT NULL, revision TEXT NOT NULL,
    PRIMARY KEY (tender_id, kind)
);
CREATE TABLE IF NOT EXISTS notice_decisions (
    id INTEGER PRIMARY KEY, tender_id INTEGER NOT NULL, kind TEXT NOT NULL,
    revision TEXT NOT NULL, status TEXT NOT NULL, note TEXT NOT NULL,
    reviewed_at TEXT NOT NULL, reviewer TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_notice_decision ON notice_decisions(tender_id,kind,revision,id);
"""
ISSUES = {'원문 오류': 'origin', '첨부 확인': 'file', '제한·대기': 'held'}
KINDS = ('number','budget','deadline')
STATES = ('open','hold','reviewed')
METRICS = ('collection','origin','file','deadline')
COUNTS = ('pending','errors','files','held','conflicts','unknown_files','queued_files','separate')


def _cursor(conn):
    cur = conn.cursor()
    cur.row_factory = sqlite3.Row
    return cur


def _exists(cur, name):
    return cur.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone()


def _hash(*values):
    return sha256(json.dumps(values, ensure_ascii=False).encode('utf8')).hexdigest()


def _display_day(evidence):
    return evidence['deadline'].strftime('%Y-%m-%d' if evidence['date_only'] else '%Y-%m-%d %H:%M')


def same_amount_type(body, file):
    """기초금액과 추정금액처럼 산정 기준이 다른 값은 일치·충돌 어느 쪽도 아니다."""
    def label(item):
        line = ''.join(item.get('budget_evidence', '').split())
        match = re.match(r'(?:총)?(?:사업예산|예산액?|사업비|사업금액|용역금액|용역비|기초금액|추정금액|배정예산)', line)
        return match[0] if match else None
    first = label(body)
    return bool(first and first == label(file))


def differences(body, file, *, scan=False):
    """양쪽이 각각 단일값인 같은 항목만 비교한다. 날짜만 있는 날의 자정은 시각이 아니다."""
    result = {}
    a, b = body.get('deadline'), file.get('deadline')
    if a and b and (a.date() != b.date() or (not body['date_only'] and not file['date_only'] and a != b)):
        reason = '스캔본의 인식 결과가 달라 원문 확인이 필요합니다.' if scan else '접수 마감 일정이 다릅니다.'
        result['deadline'] = [_display_day(body), _display_day(file), reason]
    if scan:
        return result
    a, b = body.get('budget'), file.get('budget')
    if a and b and a != b and same_amount_type(body, file):
        result['budget'] = [f'{a:,}원', f'{b:,}원', '본문과 첨부에 적힌 금액이 다릅니다.']
    return result


def file_status(result):
    """예전 점검은 파일이 없었는지 정상 판독했는지 알 수 없는 경우가 있다."""
    if result.get('conflicts') or (result.get('file_error') and not result['file_error'].startswith('공식 접수표만')):
        return 'failed'
    if result.get('file_checked'):
        return 'verified'
    if result.get('no_document'):
        return 'none'
    return 'unknown'


def record(conn, n, identity, result, category, old=None):
    """원문 점검과 한 트랜잭션에서 기록한다. 임시 접속 실패로 기존 충돌을 닫지 않는다."""
    at = result.get('checked_at')
    if not at:
        return
    reason = result.get('file_error') or result.get('reason') or ''
    prior = conn.execute("""SELECT category,first_at FROM notice_quality_events
        WHERE tender_id=? AND identity=? ORDER BY checked_at DESC LIMIT 1""", (n,identity)).fetchone()
    first = at
    if category in ISSUES:
        if prior and prior[0] == category:
            first = prior[1]
        elif not prior and old and old['checked_at'] and (old['file_error'] or old['reason']) == reason:
            first = old['checked_at']
    filename = (result.get('checked_filename') or result.get('filename') or '')[:150]
    conn.execute("""INSERT OR IGNORE INTO notice_quality_events VALUES(?,?,?,?,?,?,?,?,?)""",
                 (n,identity,at,category or '',reason,first,file_status(result),filename,
                  result.get('comparison_detail','')[:150]))
    if not result.get('matched'):
        return
    clashes = result.get('conflicts') or {}
    for kind in set(result.get('agreed', ())) - set(clashes):
        if filename:
            conn.execute('DELETE FROM notice_conflicts WHERE tender_id=? AND kind=? AND identity=? AND filename=?',
                         (n,kind,identity,filename))
    for kind, values in clashes.items():
        if kind not in KINDS:
            continue
        body, attachment, message = values
        prev = conn.execute("""SELECT identity, body, attachment, filename, first_at, revision FROM notice_conflicts
            WHERE tender_id=? AND kind=?""", (n,kind)).fetchone()
        same = prev and tuple(prev[:4]) == (identity, body, attachment, filename)
        started = prev[4] if same else at
        revision = prev[5] if same else _hash(n, identity, kind, body, attachment, filename, at)
        conn.execute('INSERT OR REPLACE INTO notice_conflicts VALUES(?,?,?,?,?,?,?,?,?,?)',
                     (n,kind,identity,body,attachment,filename,message,started,at,revision))


def record_recovery(conn, row, identity, result, prior, proof):
    """자동 재검사 도중 원문 오류나 제한을 만나도 기존 미해결 단계를 이어 간다."""
    kind = ISSUES.get(prior)
    at = result.get('checked_at')
    if not at or not kind:
        return
    stages = {kind} if kind != 'held' else set()
    if kind in ('origin', 'held'):
        # 직전 *전체* 점검과 같은 시각인 자동 기록만 인정한다. 중간에 수동 검토가
        # 있었다면 그 이전의 실패를 다음 표본 점검의 복구 실적으로 넘기지 않는다.
        pending = conn.execute("""
            SELECT kind FROM notice_recovery_attempts
            WHERE tender_id=? AND identity=? AND recovered=0 AND checked_at=(
                SELECT max(checked_at) FROM notice_quality_events
                WHERE tender_id=? AND identity=? AND checked_at<?
            )""", (row['id'],identity,row['id'],identity,at))
        stages.update(r[0] for r in pending)
    # 첨부 접속만 제한된 경우 이미 대조한 원문은 인정한다. 자료 저장 실패는 제외한다.
    file_error = result.get('file_error')
    checked = result.get('state') in ('ok', 'empty')
    failed_at_file = (result.get('state') in ('failed', 'deferred', 'retry')
                      and file_error and file_error == result.get('reason'))
    matched = bool(result.get('matched') and (checked or failed_at_file))
    for stage in sorted(stages):
        success = matched
        if stage == 'file':
            success = (matched and checked and not result.get('no_document')
                       and not file_error and file_status(result) == 'verified')
        new_date = success and not row['deadline_date'] and bool(result.get('deadline') and proof.get('deadline'))
        conn.execute('INSERT OR IGNORE INTO notice_recovery_attempts VALUES(?,?,?,?,?,?)',
                     (row['id'],identity,stage,at,int(success),int(new_date)))


def recovery_counts(cur, aliases, since, until, queued):
    from notice_audit import _identity
    out = {kind:dict(attempted=0, recovered=0, unresolved=0, deadlines=0) for kind in ('file','origin')}
    out.update(since=None, pending_files=queued)
    if not _exists(cur,'notice_recovery_attempts'):
        return out
    out['since'] = cur.execute('SELECT min(checked_at) FROM notice_recovery_attempts').fetchone()[0]
    for row in cur.execute("""
        WITH latest AS (
          SELECT tender_id,identity,kind,max(checked_at) checked_at FROM notice_recovery_attempts
          WHERE checked_at BETWEEN ? AND ? GROUP BY tender_id,identity,kind
        )
        SELECT t.id,t.source_site,t.tender_number,t.status,t.title,t.announced_date,t.url,a.*
        FROM latest l JOIN notice_recovery_attempts a USING(tender_id,identity,kind,checked_at)
        JOIN tenders t ON t.id=a.tender_id""", (since,until)):
        if row['source_site'] not in aliases or row['identity'] != _identity(row):
            continue
        group = out[row['kind']]
        group['attempted'] += 1
        group['recovered'] += row['recovered']
        group['unresolved'] += 1-row['recovered']
        group['deadlines'] += row['new_deadline']
    return out


def _aliases(sites):
    return {alias: cfg.get('name') or key for key,cfg in sites.items() if cfg.get('enabled', True)
            for alias in (key,cfg.get('name')) if alias}


def _token(revision, last):
    return _hash(revision,last)


def _valid_conflicts(cur, tender_id=None):
    from notice_audit import _identity
    if not _exists(cur, 'notice_conflicts'):
        return
    sql = """SELECT t.id,t.source_site,t.title,t.announced_date,t.url,t.status,t.tender_number,c.*,
             (SELECT status FROM notice_decisions d WHERE d.tender_id=c.tender_id AND d.kind=c.kind
              AND d.revision=c.revision ORDER BY d.id DESC LIMIT 1) review_status
             FROM notice_conflicts c JOIN tenders t ON t.id=c.tender_id"""
    rows = cur.execute(sql + (' WHERE c.tender_id=?' if tender_id is not None else ''),
                       (tender_id,) if tender_id is not None else ())
    for r in rows:
        if r['identity'] == _identity(r):
            yield r


def conflicts(conn, sites):
    cur, aliases = _cursor(conn), _aliases(sites)
    now = datetime.now().isoformat(' ', timespec='seconds')
    groups = defaultdict(list)
    items = []
    if _exists(cur, 'notice_decisions'):
        for d in cur.execute("""SELECT d.* FROM notice_decisions d JOIN notice_conflicts c
              ON c.tender_id=d.tender_id AND c.kind=d.kind AND c.revision=d.revision ORDER BY d.id DESC"""):
            groups[d['revision']].append(dict(id=d['id'],status=d['status'],note=d['note'],
                                              at=d['reviewed_at'],by=d['reviewer']))
    for row in _valid_conflicts(cur):
        history = groups[row['revision']]
        status = history[0]['status'] if history else 'open'
        token = _token(row['revision'], history[0]['id'] if history else 0)
        item = {k: row[k] for k in ('id','title','kind','body','attachment','filename','reason','checked_at','first_at')}
        items.append(dict(item, url=row['url'] if is_supported(row['url']) else '',
                          site=aliases.get(row['source_site'],row['source_site']),
                          status=status,token=token,history=history))
    items.sort(key=lambda r:(STATES.index(r['status']),r['first_at'],r['id']))
    return dict(at=now,items=items)


class StaleReview(Exception):
    pass


def decide(conn, tender_id, data, reviewer):
    """현재 근거와 검토 이력이 그대로일 때만 메모 한 건을 추가한다."""
    if not isinstance(data, dict):
        raise ValueError('검토 내용을 확인해 주세요.')
    kind, token, status, note = (data.get(k) for k in ('kind','token','status','note'))
    if (kind not in KINDS or status not in STATES or not isinstance(token,str)
            or not isinstance(note,str) or len(note)>500 or (status!='open' and not note.strip())):
        raise ValueError('검토 상태와 500자 이내의 메모를 확인해 주세요.')
    with conn:
        if not conn.in_transaction:
            conn.execute('BEGIN IMMEDIATE')
        cur = _cursor(conn)
        record = next((r for r in _valid_conflicts(cur,tender_id) if r['kind']==kind),None)
        if not record:
            raise StaleReview
        revision = record['revision']
        last = cur.execute("""SELECT coalesce(max(id),0) FROM notice_decisions
             WHERE tender_id=? AND kind=? AND revision=?""",(tender_id,kind,revision)).fetchone()[0]
        if token != _token(revision,last):
            raise StaleReview
        cur.execute("""INSERT INTO notice_decisions
            (tender_id,kind,revision,status,note,reviewed_at,reviewer) VALUES(?,?,?,?,?,?,?)""",
                    (tender_id,kind,revision,status,note.strip(),datetime.now().isoformat(' ',timespec='seconds'),reviewer))


def _empty_counts():
    return {**{k:[0,0] for k in METRICS}, **dict.fromkeys(COUNTS,0), 'oldest':None}


def _earlier(a, b):
    return min(a,b) if a and b else a or b


def _count(target, key, success):
    target[key][0] += int(bool(success))
    target[key][1] += 1


def _checks(cur, since, until, names):
    from notice_audit import _identity, _issue_category, waiting
    if not _exists(cur,'notice_checks'):
        return
    annotated = _exists(cur,'notice_quality_events')
    evidence = ('e.first_at,e.file_state,e.detail,e.filename' if annotated else
                'NULL first_at,NULL file_state,NULL detail,NULL filename')
    join = ("""LEFT JOIN notice_quality_events e ON e.tender_id=c.tender_id
                 AND e.identity=c.identity AND e.checked_at=c.checked_at""" if annotated else '')
    where, params = '', []
    if names:
        where = ' AND t.source_site IN (' + ','.join('?' for _ in names) + ')'
        params = names
    sql = f"""SELECT t.id,t.tender_number,t.source_site,t.title,t.status,t.announced_date,t.deadline_date,
              t.url,t.extra_data,c.identity,c.state,c.reason,c.file_error,c.checked_at,c.matched,{evidence}
              FROM tenders t LEFT JOIN notice_checks c ON c.tender_id=t.id {join}
              WHERE (t.deadline_date IS NULL OR c.checked_at>=?) {where}"""
    for row in cur.execute(sql,(since,*params)):
        if not row['identity'] or row['identity']!=_identity(row) or row['state']=='pending' or not row['checked_at']:
            if not row['deadline_date'] and waiting(row)['state']=='pending':
                yield row,'pending','첫 점검 대기','순차 점검 예정',None
            continue
        if row['state']=='skip' or not (since <= row['checked_at'] <= until):
            continue
        category = _issue_category(row['state'],row['reason'],row['file_error']) or '원문 확인'
        reason = row['file_error'] or row['reason'] or '확인 완료'
        if row['detail'] and row['detail'] != reason:
            reason += ' · ' + row['detail']
        if row['filename'] and row['file_error']:
            reason += ' · ' + row['filename']
        bucket = 'separate' if category in ('별도 확인','게시 종료·권한') else ISSUES.get(category,'other')
        yield row,bucket,category,reason,row['first_at'] or row['checked_at']


def _count_notice(target, row, bucket, first):
    if bucket == 'pending':
        target['pending'] += 1
        return
    _count(target,'origin',row['matched'])
    _count(target,'deadline',row['deadline_date'])
    state = row['file_state']
    if state in ('verified','failed'):
        _count(target,'file',state=='verified')
    elif not state or state=='unknown':
        if row['file_error'] and not row['file_error'].startswith('공식 접수표만'):
            _count(target,'file',False)
        elif row['matched']:
            try:
                proof = json.loads(row['extra_data'] or '{}').get('notice_verification') or {}
                from_file = any(proof.get(k+'_source') == '첨부 공고문' for k in ('deadline','budget','eligibility'))
                if from_file and proof.get('filename') and proof.get('checked_at') == row['checked_at']:
                    _count(target,'file',True)
                else:
                    target['unknown_files'] += 1
            except (ValueError,TypeError,AttributeError):
                target['unknown_files'] += 1
    if bucket in ISSUES.values():
        target[{'origin':'errors','file':'files','held':'held'}[bucket]] += 1
        target['oldest'] = _earlier(target['oldest'],first)
    elif bucket == 'separate':
        target['separate'] += 1


def report(conn, sites, days, *, site=None, kind='issue', page=1, now=None):
    """같은 시점에서 경로별 최근 실행과 공고별 최신 점검을 구분해 센다."""
    if days not in (7,30) or kind not in ('issue','all','pending','separate',*ISSUES.values()) or page < 1:
        raise ValueError('조회 기간이나 항목을 확인해 주세요.')
    aliases = _aliases(sites)
    if site is not None and site not in aliases.values():
        raise ValueError('기관을 선택해 주세요.')
    now = now or datetime.now()
    at = now.isoformat(' ',timespec='seconds')
    since = (now.date()-timedelta(days=days-1)).isoformat()
    conn.execute('SAVEPOINT quality_view')
    try:
        cur = _cursor(conn)
        queued = pending_files(conn) if _exists(cur,'notice_file_rechecks') else set()
        if site is not None:
            names = [alias for alias,name in aliases.items() if name == site]
            entries = []
            for r,bucket,category,reason,first in _checks(cur,since,at,names):
                if not (bucket==kind or (kind=='issue' and bucket in ISSUES.values())
                        or (kind=='all' and bucket!='pending')):
                    continue
                if bucket == 'file' and r['id'] in queued and not r['deadline_date']:
                    reason += ' · 재대조 예약'
                entries.append(dict(id=r['id'], title=r['title'],site=site,
                    url=r['url'] if is_supported(r['url']) else '',
                    checked_at=r['checked_at'] if first else None,reason=reason,category=category,
                    deadline=str(r['deadline_date'])[:10] if r['deadline_date'] else None, first_at=first))
            entries.sort(key=lambda x:(x['first_at'] or '',-x['id']))
            start = (page-1)*20
            return dict(total=len(entries),page=page,pages=(len(entries)+19)//20,items=entries[start:start+20])
        health = collection_health(conn, sites, now=now, days=days)
        rows = {}
        for item in health['rows']:
            attempts = item['attempts']
            metrics = _empty_counts()
            metrics['collection'] = [attempts-item['failures'],attempts]
            rows[item['name']] = dict(metrics,site=item['name'],key=item['key'],state=item['state'],
                                     last_at=item['last_at'],reason=item['reason'])
        for r,bucket,_,_,first in _checks(cur,since,at,None):
            target = rows.get(aliases.get(r['source_site']))
            if target:
                _count_notice(target,r,bucket,first)
                if bucket == 'file' and r['id'] in queued and not r['deadline_date']:
                    target['queued_files'] += 1
        for item in _valid_conflicts(cur):
            institution = aliases.get(item['source_site'])
            if item['review_status'] != 'reviewed' and institution in rows:
                rows[institution]['conflicts'] += 1
        totals = _empty_counts()
        for row in rows.values():
            for key in METRICS:
                for index in (0,1):
                    totals[key][index] += row[key][index]
            for key in COUNTS:
                totals[key] += row[key]
            totals['oldest'] = _earlier(totals['oldest'],row['oldest'])
        active_queued = 0
        if queued:
            from notice_audit import _identity
            for item in cur.execute("""SELECT t.id,t.source_site,t.tender_number,t.status,t.title,t.url,t.announced_date,r.identity
                  FROM notice_file_rechecks r JOIN tenders t ON t.id=r.tender_id WHERE t.deadline_date IS NULL"""):
                if item['id'] in queued and item['source_site'] in aliases and item['identity'] == _identity(item):
                    active_queued += 1
        recovery = recovery_counts(cur, aliases, since, at, active_queued)
        return dict(at=at,days=days,rows=list(rows.values()),totals=totals,recovery=recovery)
    finally:
        conn.execute('RELEASE quality_view')
