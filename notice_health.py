"""활성 수집 경로별 최근 30일 기록을 한 번만 읽는다. 수집과 원문 점검을 구분한다."""
from datetime import datetime, timedelta
import json
import re
from threading import Lock
from time import monotonic


WINDOW_DAYS = 30
STALE_HOURS = 72
_ORDER = ('failed', 'partial', 'stale', 'untried', 'ok')


def collection_reason(message, count):
    """회차·기관 공통 안내. 원문의 임의 문자열은 안내에 끼워 넣지 않는다."""
    if not count and (not message.strip() or message.startswith('읽은 공고가 없습니다')):
        return '목록에서 공고를 읽지 못했습니다 · 다음 회차에도 같으면 알려 주세요'
    if '사용자 강제 중지' in message or '사용자 중지' in message:
        return '사용자가 수집을 멈췄습니다 · 필요한 기관만 다시 수집해 주세요'
    if re.search(r'\b429\b|호출 제한|호출 한도', message):
        return '사이트의 요청 한도에 도달했습니다 · 다음 정기 수집까지 기다려 주세요'
    if re.search(r'\b40[13]\b|접근 제한|권한', message):
        return '사이트에서 접근을 제한했습니다 · 개발 담당자에게 이용 권한 확인을 요청해 주세요'
    if re.search(r'chromedriver|GetHandleVerifier|WebDriver|Stacktrace:', message, re.I):
        return '수집용 브라우저에 문제가 생겼습니다 · 개발 담당자에게 알려 주세요'
    if re.search(r'timed?\s*out|시간 초과|타임아웃', message, re.I):
        return '응답 시간이 너무 길었습니다 · 다음 회차에 자동으로 다시 시도합니다'
    if re.search(r'ConnectionError|연결 실패|접속 실패|요청 실패|\b5\d\d\b', message, re.I):
        return '사이트가 응답하지 않았습니다 · 다음 회차에 자동으로 다시 시도합니다'
    if re.search(r'미확인 기간|공백|상한|최대.*(?:쪽|페이지)|이전 공고|과거 미확인', message):
        return '목록이 많아 이전 공고까지 다 읽지 못했습니다 · 며칠 뒤에도 계속되면 알려 주세요'
    page = re.search(r'(\d{1,4})(?:쪽|페이지)', message)
    if page and '반복' in message:
        return f'{page[1]}쪽에서 같은 목록이 반복됐습니다 · 개발 담당자에게 알려 주세요'
    if re.search(r'선택자|판독|공고 행|읽지 못함|이동 주소|구조 변경|NoSuchElement', message, re.I):
        return '사이트 구조가 바뀐 것으로 보입니다 · 개발 담당자에게 알려 주세요'
    if '게시일' in message:
        return '최근 게시일이 오래됐습니다 · 기관 게시판에 새 공고가 있는지 확인해 주세요'
    return '수집 중 확인이 필요한 문제가 생겼습니다 · 개발 담당자에게 알려 주세요'


def _detail(message):
    # 이전 기록에 포함된 요청 URL과 인증값은 관리자 상세에서도 내보내지 않는다.
    message = re.sub(r'https?://\S+', '[주소 숨김]', str(message or ''), flags=re.I)
    return re.sub(r"""(?i)\b(service[_-]?key|api[_-]?key|(?:access[_-]?)?token|passw(?:or)?d|secret|cookie|authorization)["']?\s*[:=]\s*[^\n]+""",
                  r'\1=[숨김]', message)


def _message(info):
    errors = info.get('errors') or []
    if not isinstance(errors, list):
        errors = [errors]
    return '\n'.join(str(s) for s in [*errors, info.get('warning')] if s)


def _status(status, start, now):
    return 'interrupted' if status == 'running' and now - start > timedelta(hours=1) else status


def display_log(log, now=None):
    """CrawlLog.to_dict()가 만든 표시용 사본만 변경한다."""
    if now is not None:
        log['status'] = _status(log['status'], datetime.fromisoformat(log['started_at']), now)
    sites = log['site_results']
    log['site_results'] = {k: v for k, v in sites.items() if isinstance(v, dict)} if isinstance(sites, dict) else {}
    if log.get('error_message'):
        log['reason'] = collection_reason(log['error_message'], None)
        log['error_message'] = _detail(log['error_message'])
    for info in log['site_results'].values():
        message = _message(info)
        if message or not info.get('success') or not info.get('count'):
            info['retry'] = not re.search(r'429|40[13]|호출 제한|호출 한도|사용자 (?:강제 )?중지', message)
            info['reason'] = collection_reason(message, info.get('count'))
            info['detail'] = _detail(message)
            errors = info.get('errors') or []
            info['errors'] = [_detail(s) for s in errors] if isinstance(errors, list) else [_detail(errors)]
            if info.get('warning'):
                info['warning'] = _detail(info['warning'])
    return log


def run_summary(conn, times, now):
    """완료한 정기 수집은 발송 준비 기록과 연결한다. 진행 중인 행에는 예약 시각이 없다."""
    day = now.date().isoformat()
    batches = {}
    has_batches = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='digest_batches'").fetchone()
    if has_batches:
        batches = dict(conn.execute('SELECT slot,crawl_id FROM digest_batches WHERE day=?', (day,)))
    rows = conn.execute("""
        SELECT id, started_at, status FROM crawl_logs
        WHERE started_at >= ? OR status='running' OR id=(
            SELECT id FROM crawl_logs ORDER BY started_at DESC, id DESC LIMIT 1)
        ORDER BY started_at DESC,id DESC
    """, (day,))
    runs, interrupted, last = {}, [], None
    for key, stamp, state in rows:
        start = datetime.fromisoformat(str(stamp))
        if start > now:
            continue
        status = _status(state, start, now)
        at = start.isoformat(' ', timespec='seconds')
        if not last:
            last = dict(started_at=at, status=status, minutes_ago=int((now - start).total_seconds() // 60))
        if status == 'interrupted':
            interrupted.append(at)
        if start.date() == now.date():
            runs[key] = (start, status)

    slots = []
    used = set(batches.values())
    for slot in sorted(set(times)):
        if not re.fullmatch(r'(?:[01]\d|2[0-3]):[0-5]\d', slot):
            continue
        due = datetime.fromisoformat(day + ' ' + slot)
        match = runs.get(batches.get(slot))
        estimated = False
        if not match and now >= due:
            # 예약 시각이 없는 행은 이후 수동 수집과 섞이지 않게 처음 10분만 추정한다.
            candidates = [(start, key, state) for key, (start, state) in runs.items()
                          if key not in used and due <= start < due + timedelta(minutes=10)
                          and (not has_batches or state not in ('completed', 'partial'))]
            if candidates:
                start, key, state = min(candidates)
                used.add(key)
                match, estimated = (start, state), True
        status = 'overdue' if now >= due + timedelta(minutes=1) else 'planned'
        if match:
            status = match[1]
        slots.append(dict(time=slot, status=status, estimated=estimated))
    return dict(last=last, slots=slots, interrupted=interrupted,
                ran=sum(s['status'] not in ('planned', 'overdue') for s in slots),
                finished=sum(s['status'] in ('completed', 'partial') for s in slots))


# 기존 (source_site, deadline_date) 색인은 created_at을 포함하지 않아 대용량에서 행마다 다시 읽는다.
_STORAGE_SQL = """
    SELECT source_site, max(created_at), count(*) FILTER (WHERE created_at>=?)
    FROM tenders NOT INDEXED WHERE created_at<? GROUP BY source_site
"""


class StorageStats:
    """한 앱에서 새로고침이 겹쳐도 60초에 한 번만 집계한다. 자정에는 바로 만료한다."""
    def __init__(self):
        self.lock = Lock()
        self.day = self.stats = None
        self.until = 0

    def get(self, conn, today):
        with self.lock:
            if monotonic() < self.until and self.day == today:
                return self.stats
            # Tender.created_at은 UTC, 수집 현황은 한국 시간으로 오늘 포함 7일이다.
            utc_midnight = datetime.combine(today, datetime.min.time()) - timedelta(hours=9)
            bounds = (str(utc_midnight - timedelta(days=6)), str(utc_midnight + timedelta(days=1)))
            stats = {}
            for name, stamp, count in conn.execute(_STORAGE_SQL, bounds):
                last = (datetime.fromisoformat(str(stamp)) + timedelta(hours=9)).date()
                stats[name] = dict(last_new=str(last), new_7d=count, days_without_new=(today - last).days)
            self.day, self.stats, self.until = today, stats, monotonic() + 60
            return stats


def collection_health(conn, sites, now=None, *, days=WINDOW_DAYS):
    """오늘 포함 지정 기간의 경로별 실제 결과만 집계한다. 모든 시각은 서버 현지 시각이다.

    수집 0건은 실패, 일부 수집이나 경고도 실패 횟수에 포함한다.
    마지막 정상 실행 후 72시간이 지나면 별도 표시하되 실패 횟수는 늘리지 않는다.
    사용자 중지·진행 중·선택하지 않은 기관은 결과가 없으므로 실패로 추정하지 않는다.
    """
    now = now or datetime.now()
    start = now.date() - timedelta(days=days - 1)
    by_key = {
        key: dict(key=key, name=config.get('name') or key, state='untried', last_at=None,
                  count=0, attempts=0, failures=0, streak=0, last_success=None,
                  reason=f'최근 {days}일간 수집 기록 없음')
        for key, config in sites.items() if config.get('enabled', True)
    }
    results = conn.execute("""
        SELECT started_at, site_results FROM crawl_logs
         WHERE started_at >= ? AND started_at < ? AND site_results IS NOT NULL
           AND status IN ('completed', 'partial', 'failed', 'stopped')
         ORDER BY started_at, id
    """, (start.isoformat(), (now.date() + timedelta(days=1)).isoformat()))
    for started, raw in results:
        try:
            stamp = datetime.fromisoformat(str(started))
            data = json.loads(raw)
        except (TypeError, ValueError):
            continue
        if stamp > now or not isinstance(data, dict):
            continue
        at = stamp.isoformat(' ', timespec='seconds')
        for key, info in data.items():
            row = by_key.get(key)
            if not row or not isinstance(info, dict) or not isinstance(info.get('success'), bool):
                continue
            count = info.get('count')
            if type(count) is not int or count < 0:
                continue
            errors = info.get('errors') or []
            warning = info.get('warning') or ''
            row_state = 'ok'
            reason = ''
            if not info['success'] or not count or errors or warning:
                message = _message(info)
                if '사용자 강제 중지' in message or '사용자 중지' in message:
                    continue
                row_state = 'partial' if count else 'failed'
                reason = collection_reason(message, count)
                row['detail'] = _detail(message)
                row['failures'] += 1
                row['streak'] += 1
            else:
                row.pop('detail', None)
                row['last_success'] = at
                row['streak'] = 0
            row['attempts'] += 1
            if type(info.get('pages_read')) is int:
                row['pages_read'] = info['pages_read']
            else:
                row.pop('pages_read', None)
            row.update(last_at=at, state=row_state, count=count, reason=reason)

    stale_before = (now - timedelta(hours=STALE_HOURS)).isoformat(' ', timespec='seconds')
    rows = list(by_key.values())
    for row in rows:
        if row['state'] == 'ok' and row['last_at'] < stale_before:
            row.update(state='stale', reason=f'마지막 정상 수집 후 {STALE_HOURS}시간 초과')
    rows.sort(key=lambda r: (_ORDER.index(r['state']), -r['streak'], -r['failures'], r['name']))
    states = [r['state'] for r in rows]
    return dict(total=len(rows), normal=states.count('ok'), stopped=states.count('failed'),
                partial=states.count('partial'), stale=states.count('stale'), untried=states.count('untried'),
                once=sum(r['attempts'] == 1 for r in rows), rows=rows)
