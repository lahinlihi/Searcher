"""활성 수집 경로별 최근 30일 기록을 한 번만 읽는다. 수집과 원문 점검을 구분한다."""
from datetime import datetime, timedelta
import json
import re


WINDOW_DAYS = 30
STALE_HOURS = 72
_ORDER = ('failed', 'partial', 'stale', 'untried', 'ok')


def _reason(message, count):
    # 예전 오류 본문에는 요청 주소·인증키가 있을 수 있다. 요약에는 유형만 제공한다.
    page = re.search(r'(\d{1,4})(?:쪽|페이지)', message)
    if page and '반복' in message:
        return f'{page[1]}쪽 목록 반복 또는 판독 오류'
    if page and '이동 주소' in message:
        return f'{page[1]}쪽 이동 주소 확인 필요'
    if re.search(r'timed?\s*out|시간 초과|타임아웃', message, re.I):
        return '응답 시간 초과'
    if re.search(r'\b429\b|호출 제한', message):
        return '호출 한도 초과'
    if re.search(r'\b40[13]\b|접근 제한', message):
        return '접근 권한 확인 필요'
    http = re.search(r'HTTP\s+([45]\d{2})\b', message, re.I) or re.search(
        r'\b([45]\d{2}) (?:Client|Server) Error\b', message, re.I)
    if http:
        return '요청 실패 (HTTP ' + http[1] + ')'
    if '게시일' in message:
        return '최근 게시일 확인 필요'
    if '미확인 기간' in message or '공백' in message or '상한' in message:
        return '조회 범위 확인 필요'
    if '공고 행' in message or '판독' in message or '읽지 못함' in message:
        return '공고 목록 판독 오류'
    return '수집 기록에서 상세 사유 확인 필요' if count else '읽은 공고 없음'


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
                message = f'{errors} {warning}'
                if '사용자 강제 중지' in message or '사용자 중지' in message:
                    continue
                row_state = 'partial' if count else 'failed'
                reason = _reason(message, count)
                row['failures'] += 1
                row['streak'] += 1
            else:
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
