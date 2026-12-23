"""활성 수집 경로별 최근 30일 기록을 한 번만 읽는다. 수집과 원문 점검을 구분한다."""
from datetime import datetime, timedelta
import json
import re
from threading import Lock
from time import monotonic


WINDOW_DAYS = 30
STALE_HOURS = 72
_ORDER = ('failed', 'partial', 'stale', 'untried', 'ok')


ALARM_HOURS = 48
_SEVERITY = ('오류', '주의', '참고')
_STOP = r'사용자 (?:강제 )?중지|수집 중지'
_LIMIT = r'\b429\b|호출 제한|호출 한도|조달청 응답 오류 22\b'
_DENIED = r'\b40[13]\b|접근 제한|권한'
_DISTINCT = re.compile(r'(?:\d+쪽 )?전체 (\d{1,10})건 중 서로 다른 공고 (\d{1,10})건 확인')
_EMPTY = '목록에서 공고를 읽지 못했습니다 · 다음 회차에도 같으면 알려 주세요'
_UNKNOWN = '수집 중 확인이 필요한 문제가 생겼습니다 · 개발 담당자에게 알려 주세요'
# 한 원인 안에서는 구체적인 진단을 먼저 적용한다. 서로 다른 원인 사이에는 우선순위가 없다.
_RULES = (
    (_STOP, '참고', '사용자가 수집을 멈췄습니다.'),
    (r'이전 수집이 끝나지', '주의', '앞선 수집이 진행 중이라 이번 수집은 건너뛰었습니다 · 다음 정기 수집 때 다시 확인합니다'),
    (r'읽은 공고가 없습니다', '오류', _EMPTY),
    (r'상한|페이지 조회 한도|최대.*(?:쪽|페이지)|이전 공고|과거 미확인', '주의',
     '목록이 많아 이전 공고까지 다 읽지 못했습니다 · 며칠 뒤에도 계속되면 알려 주세요'),
    (r'미확인 기간|공백|조회 기간 제한', '주의', '조회할 수 있는 기간보다 오래된 공고는 빠질 수 있습니다 · 해당 기간은 기관 게시판에서 확인해 주세요'),
    (r'가장 최근 게시일|최근 게시일', '주의', '최근 게시일이 오래됐습니다 · 기관 게시판에 새 공고가 있는지 확인해 주세요'),
    (r'서비스 키|api_items_key|api_field_map|crawl_type|셀렉터|RSS URL|페이지 크기|한 쪽당 공고 수', '오류',
     '기관별 수집 설정을 확인하지 못했습니다 · 개발 담당자에게 설정 확인을 요청해 주세요'),
    (r'필수 정보가 없는|데이터 변환 오류|식별번호·제목·기관명 오류', '오류',
     '필수 정보를 읽지 못한 공고가 있습니다 · 개발 담당자에게 알려 주세요'),
    (r'날짜 파싱|등록일 (?:확인 불가|누락)|공고일 확인 불가', '오류', '공고 날짜를 읽지 못했습니다 · 개발 담당자에게 알려 주세요'),
    (r'가격 파싱', '오류', '공고 금액을 읽지 못했습니다 · 개발 담당자에게 알려 주세요'),
    (r'상세 주소 확인 불가|이동 주소', '오류', '목록이나 공고 원문으로 가는 주소를 찾지 못했습니다 · 개발 담당자에게 알려 주세요'),
    (r'전체 건수가 줄어|전체 건수 확인 불가', '주의', '조회 중 전체 공고 수를 확인하지 못했습니다 · 다음 수집 때 다시 확인합니다'),
    (r'일부 누락|건만 수신|건 중 .*건(?:만)? 확인|공고번호 중복', '주의',
     '공고 수가 기관의 목록과 맞지 않습니다 · 다음 수집 때 다시 확인합니다'),
    (r'빈 (?:목록|응답|결과)|비어 있습니다|목록 누락|공고 행 없음', '오류',
     '공고 목록이 비어 있어 끝까지 읽었는지 확인할 수 없습니다 · 다음 회차에도 같으면 알려 주세요'),
    (r'반복', '오류', '{page}같은 목록이 반복됐습니다 · 개발 담당자에게 알려 주세요'),
    (r'선택자|판독|공고 행|읽지 못함|구조 변경|NoSuchElement|공고번호 또는 목록 형식', '오류',
     '사이트 구조가 바뀐 것으로 보입니다 · 개발 담당자에게 알려 주세요'),
    (r'인증서|SSLError', '오류', '사이트의 보안 인증서를 확인하지 못했습니다 · 개발 담당자에게 알려 주세요'),
    (r'타임아웃|통신 지연|시간 초과|timed?\s*out', '주의', '응답 시간이 너무 길었습니다 · 다음 회차에 자동으로 다시 시도합니다'),
    (r'Selenium|chromedriver|GetHandleVerifier|WebDriver|Stacktrace:', '오류',
     '수집용 브라우저에 문제가 생겼습니다 · 개발 담당자에게 알려 주세요'),
    (_LIMIT, '주의', '사이트의 요청 한도에 도달했습니다 · 다음 정기 수집까지 기다려 주세요'),
    (_DENIED, '오류', '사이트에서 접근을 제한했습니다 · 개발 담당자에게 이용 권한 확인을 요청해 주세요'),
    (r'입력범위값 초과|조달청 응답 오류 07\b', '오류', '나라장터 조회 기간이 허용 범위를 넘었습니다 · 개발 담당자에게 알려 주세요'),
    (r'잘못된 응답 형식|응답 (?:처리 실패|형식 오류|또는 페이지)|페이지 (?:정보 누락|번호 불일치)|목록 응답 오류|(?:JSON|XML) 파싱', '오류',
     '기관에서 보낸 목록 형식을 읽지 못했습니다 · 개발 담당자에게 알려 주세요'),
    (r'조달청 응답 오류|API (?:오류|result=false)', '오류', '기관이 조회 요청을 거절했습니다 · 개발 담당자에게 요청 조건 확인을 부탁해 주세요'),
    (r'LH 용역 상세 요청 실패', '주의', '일부 공고의 상세 정보를 받지 못했습니다 · 다음 수집 때 다시 확인합니다'),
    (r'ConnectionError|연결 실패|접속 실패|요청 실패|응답 확인 불가|페이지 로드 실패|페이지를 가져올 수 없습니다|'
     r'HTTP|가져오기 실패|API 호출 실패|\b5\d\d\b', '주의', '사이트가 응답하지 않았습니다 · 다음 회차에 자동으로 다시 시도합니다'),
    (r'알리오 .*페이지 수집 중단|크롤링 오류|기관별 수집 결과를 읽지 못했습니다|수집에 성공한 경로가 없습니다', '오류',
     '수집 결과를 확인하지 못했습니다 · 개발 담당자에게 알려 주세요'),
)


def _classify(raw):
    match = _DISTINCT.fullmatch(raw)
    if match and int(match[1]) - int(match[2]) == 1 and int(match[2]) > 0:
        return '참고', '서로 다른 공고가 전체 건수보다 1건 적습니다. 중복 공고는 한 번만 셉니다.'
    for pattern, severity, sentence in _RULES:
        if re.search(pattern, raw, re.I):
            if '{page}' in sentence:
                page = re.search(r'(\d{1,4})(?:쪽|페이지)', raw)
                sentence = sentence.format(page=f'{page[1]}쪽에서 ' if page else '')
            return severity, sentence
    return '오류', _UNKNOWN


def guidance(messages, count):
    reasons = [_classify(str(raw).strip()) for raw in messages if str(raw).strip()]
    # 같은 원문이 마지막 쪽의 응답 부족으로도 발생한다. 수신량이 부족하면 별도 주의로 올린다.
    if type(count) is int and count > 0 and any(
            (match := _DISTINCT.fullmatch(str(raw).strip())) and int(match[1]) - int(match[2]) == 1
            and count < int(match[1]) for raw in messages):
        reasons.append(('주의', '기관이 표시한 건수만큼 공고를 받지 못했습니다 · 다음 수집 때 다시 확인합니다'))
    if not reasons or (count == 0 and all(s == '참고' for s, _ in reasons)
                       and not all(re.search(_STOP, str(m)) for m in messages)):
        reasons.append(('오류', _EMPTY if not count else _UNKNOWN))
    return [dict(severity=s, text=t) for s, t in sorted(reasons, key=lambda pair: _SEVERITY.index(pair[0]))]


def collection_reason(message, count):
    return guidance([message], count)[0]['text']


def _detail(message):
    # 이전 기록에 포함된 요청 URL과 인증값은 관리자 상세에서도 내보내지 않는다.
    message = re.sub(r'https?://\S+', '[주소 숨김]', str(message or ''), flags=re.I)
    return re.sub(r"""(?i)\b(service[_-]?key|api[_-]?key|(?:access[_-]?)?token|passw(?:or)?d|secret|cookie|authorization)["']?\s*[:=]\s*[^\n]+""",
                  r'\1=[숨김]', message)


def _messages(info):
    messages = []
    for value in (info.get('errors'), info.get('warning')):
        messages.extend(str(s) for s in (value if isinstance(value, list) else [value]) if s)
    return messages


def _explain(row, messages, count):
    reasons = guidance(messages, count)
    row.update(reasons=reasons, reason=reasons[0]['text'], detail=_detail('\n'.join(messages)))
    return reasons[0]['severity'] == '참고'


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
        messages = _messages(info)
        if messages or not info.get('success') or not info.get('count'):
            info_only = _explain(info, messages, info.get('count') or 0)
            info['retry'] = not info_only and not any(re.search(
                f'{_STOP}|{_LIMIT}|{_DENIED}', m) for m in messages)
            for field in ('errors', 'warning'):
                raw = info.get(field)
                if raw:
                    info[field] = [_detail(s) for s in raw] if isinstance(raw, list) else _detail(raw)
    return log


def comparison(log, key):
    site = log.get('site_results', {}).get(key)
    pages = site.get('page_checks') if isinstance(site, dict) else None
    if not isinstance(pages, list):
        return []
    return [{k: p[k] for k in ('new', 'repeated', 'outside_range', 'skipped', 'unread')
             if type(p.get(k)) is int} for p in pages if isinstance(p, dict)]


def history_entry(log, now, *, summary=False):
    """회차 목록에는 이전 기관별 원문과 쪽별 증거를 싣지 않는다."""
    display_log(log, now)
    sites = log['site_results']
    issues = 0
    for info in sites.values():
        info['has_pages'] = bool(info.pop('page_checks', None))
        info.pop('errors', None)
        info.pop('warning', None)
        if info.get('reasons') and info['reasons'][0]['severity'] != '참고':
            issues += 1
    if (log['status'] == 'partial' and not issues and not log.get('error_message')
            and any(info.get('reasons') for info in sites.values()) and all(info.get('count') for info in sites.values())):
        log['status'] = 'completed'
    if summary:
        for field in ('site_results', 'error_message', 'reason'):
            log.pop(field, None)
        log.update(site_count=len(sites), attention_count=issues)
    return log


def run_summary(conn, times, now):
    """완료한 정기 수집은 발송 준비 기록과 연결한다. 진행 중인 행에는 예약 시각이 없다."""
    day = now.date().isoformat()
    batches = {}
    has_batches = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='digest_batches'").fetchone()
    if has_batches:
        batches = dict(conn.execute('SELECT slot,crawl_id FROM digest_batches WHERE day=?', (day,)))
    rows = conn.execute("""
        SELECT id, started_at, status, CASE WHEN status='partial' THEN site_results END FROM crawl_logs
        WHERE started_at >= ? OR (status='running' AND started_at>=?) OR id=(
            SELECT id FROM crawl_logs ORDER BY started_at DESC, id DESC LIMIT 1)
        ORDER BY started_at DESC,id DESC
    """, (day, str((now - timedelta(hours=ALARM_HOURS)).date())))
    runs, interrupted, last = {}, [], None
    for key, stamp, state, raw in rows:
        start = datetime.fromisoformat(str(stamp))
        if start > now:
            continue
        status = _status(state, start, now)
        if raw:
            try:
                info = json.loads(raw)
            except (ValueError, TypeError):
                info = {}
            status = history_entry(dict(started_at=str(stamp), status=state, site_results=info), now)['status']
        at = start.isoformat(' ', timespec='seconds')
        if not last:
            last = dict(started_at=at, status=status, minutes_ago=int((now - start).total_seconds() // 60))
        if status == 'interrupted' and now - start <= timedelta(hours=ALARM_HOURS):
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

    수집 0건은 실패다. 참고만 있는 양수 결과는 실패 횟수에서 제외한다.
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
    zero_bounds, recent_saves = {}, {}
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
            messages = _messages(info)
            if messages and all(re.search(_STOP, m) for m in messages):
                continue
            # 저장일이 전혀 없을 때만 사용할 관측 하한이다. 미기록 회차를 0건으로 세지 않는다.
            if info.get('new_count') == 0:
                zero_bounds.setdefault(key, dict(before=str(stamp.date()), days=(now.date() - stamp.date()).days))
            else:
                zero_bounds.pop(key, None)
                if type(info.get('new_count')) is int and info['new_count'] > 0:
                    recent_saves[key] = (now.date() - stamp.date()).days
            row_state = 'ok'
            row.pop('detail', None)
            row.pop('reasons', None)
            row['reason'] = ''
            if not info['success'] or not count or messages:
                if not _explain(row, messages, count):
                    row_state = 'partial' if count else 'failed'
            if row_state == 'ok':
                row['last_success'] = at
                row['streak'] = 0
            else:
                row['failures'] += 1
                row['streak'] += 1
            row['attempts'] += 1
            if type(info.get('pages_read')) is int:
                row['pages_read'] = info['pages_read']
            else:
                row.pop('pages_read', None)
            row.update(last_at=at, state=row_state, count=count)

    stale_before = (now - timedelta(hours=STALE_HOURS)).isoformat(' ', timespec='seconds')
    rows = list(by_key.values())
    for row in rows:
        if row['state'] == 'ok' and row['last_at'] < stale_before:
            row.update(state='stale', reason=f'마지막 정상 수집 후 {STALE_HOURS}시간 초과')
    rows.sort(key=lambda r: (_ORDER.index(r['state']), -r['streak'], -r['failures'], r['name']))
    states = [r['state'] for r in rows]
    return dict(total=len(rows), normal=states.count('ok'), stopped=states.count('failed'),
                partial=states.count('partial'), stale=states.count('stale'), untried=states.count('untried'),
                once=sum(r['attempts'] == 1 for r in rows), rows=rows,
                zero_bounds=zero_bounds, recent_saves=recent_saves)
