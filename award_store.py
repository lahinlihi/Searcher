"""나라장터 용역 수주 이력. 모든 진입점이 하나의 잠금과 실행별 호출 예산을 쓴다."""
import argparse
import calendar
from contextlib import contextmanager
from datetime import date, datetime, timedelta
import hashlib
import json
import logging
from pathlib import Path
import re
import sqlite3
import tempfile
import time
from urllib.parse import unquote

import requests

import award_db as db
import opslog
from g2b_history import API_MAX_DAYS, CNTRCT_BASE, RESULT_BASE, parse_items

PAGE_SIZE = 999
SPACING = 1.5
MAX_CALLS = 700
CONTRACT_WINDOWS = 20
HISTORY_MONTHS = 60
DAY = timedelta(days=1)
SPAN = (API_MAX_DAYS - 1) * DAY
URLS = {
    'award': RESULT_BASE + '/getScsbidListSttusServcPPSSrch',
    'contract': CNTRCT_BASE + '/getCntrctInfoListServcPPSSrch',
}
log = opslog.get_logger('award_store')


SETTLED = ('drift', '7일간 0건, 확인 필요', '0건, 확인 필요')
SETTLE_DAYS = 30


class Busy(Exception):
    """다른 프로세스/스레드가 이미 수집 중이다."""


class StopRun(Exception):
    """키·요청·응답 원문을 포함하지 않는 중단 사유만 담는다."""


def _service_key():
    from settings_manager import settings_manager
    return unquote(settings_manager.get('crawl.sites.g2b_api.service_key', '') or '')


@contextmanager
def run_lock():
    # 전용 파일에 SQLite 쓰기 잠금만 잡는다. 프로세스 종료 시 OS가 해제한다.
    path = Path(db.DB_PATH)
    path.parent.mkdir(parents=True, exist_ok=True)
    lock = sqlite3.connect(str(path) + '.lock', timeout=0)
    try:
        try:
            lock.execute('BEGIN IMMEDIATE')
        except sqlite3.OperationalError as exc:
            if exc.sqlite_errorcode == sqlite3.SQLITE_BUSY:
                raise Busy('수주 이력 수집 중') from None
            raise
        yield
    finally:
        lock.close()


def _decode(response, page):
    if response.status_code != 200:
        raise StopRun(f'HTTP {response.status_code}')
    try:
        data = response.json()
    except ValueError:
        raise StopRun('JSON 판독 실패') from None
    if not isinstance(data, dict):
        raise StopRun('응답 형식 오류')
    error_key = 'nkoneps.com.response.ResponseError'
    envelope = data.get(error_key, data.get('response'))
    if not isinstance(envelope, dict) or not isinstance(envelope.get('header'), dict):
        raise StopRun('응답 형식 오류')
    code = str(envelope['header'].get('resultCode', ''))
    if error_key in data or code != '00':
        raise StopRun('결과 코드 ' + code if re.fullmatch(r'[0-9]{2,3}', code) else '오류 응답 형식')
    body = envelope.get('body')
    if not isinstance(body, dict) or not re.fullmatch(r'[0-9]{1,12}', str(body.get('totalCount'))):
        raise StopRun('totalCount 형식 오류')
    total = int(body['totalCount'])
    if 'pageNo' in body and str(body['pageNo']) != str(page):
        raise StopRun('쪽 번호 불일치')
    if 'items' not in body:
        # 한 건도 없는 기간(예: 2025-10-01~07 추석 연휴)은 items 키 없이 totalCount 0만 온다.
        if total == 0:
            return 0, []
        raise StopRun('항목 형식 오류')
    raw = body['items']
    if isinstance(raw, dict) and 'item' in raw:
        raw = raw['item']
        if isinstance(raw, dict):
            raw = [raw]
    if not isinstance(raw, list) and raw not in ('', None):
        raise StopRun('항목 형식 오류')
    return total, parse_items(data)


def _now():
    return datetime.now().isoformat(' ', timespec='seconds')


def _record(c, result):
    # 같은 기간을 다시 읽다가 첫 쪽에서 중단돼도 기존 저장분은 여전히 조회할 수 있다.
    c.execute("""INSERT OR REPLACE INTO award_fetch_windows
                 (api,window_start,window_end,status,total_count,rows_saved,new_rows,skipped_rows,
                  pages,started_at,finished_at,error,settlement_key,has_saved)
                 VALUES (:api,:window_start,:window_end,:status,:total_count,:rows_saved,:new_rows,
                         :skipped_rows,:pages,:started_at,:finished_at,:error,:settlement_key,
                         :rows_saved>0 OR EXISTS (
                            SELECT 1 FROM award_fetch_windows WHERE api=:api AND window_start=:window_start
                            AND window_end=:window_end AND (rows_saved>0 OR has_saved=1)))""", result)


def _save_items(c, api, items):
    """쪽 트랜잭션 안에서만 호출한다. SQL 오류는 해당 쪽 전체를 되돌린다."""
    title_key = 'cntrctNm' if api == 'contract' else 'bidNtceNm'
    keys = (('untyCntrctNo', 'rgstDt', 'chgDt') if api == 'contract' else
            ('bidNtceNo', 'bidNtceOrd', 'bidClsfcNo', 'rbidNo', 'rgstDt'))
    identities = []
    added = skipped = 0
    for item in items:
        try:
            if not isinstance(item, dict) or title_key not in item:
                raise db.InvalidItem('missing item or title field')
            added += db.save(c, api, item)
        except db.InvalidItem:
            if api != 'contract':
                raise StopRun('항목 형식 오류') from None
            skipped += 1
            continue
        identities.append(tuple(str(item.get(k, '')) for k in keys))
    return identities, added, skipped


class _Run:
    def __init__(self, conn):
        self.conn = conn
        self.key = _service_key()
        self.calls = self.network_errors = 0
        self.stopped = False

    def request(self, api, start, end, page):
        if not self.key:
            raise StopRun('나라장터 인증키 미설정')
        if self.calls >= MAX_CALLS:
            raise StopRun('실행당 호출 상한 도달')
        if self.calls:
            time.sleep(SPACING)
        params = dict(ServiceKey=self.key, type='json', inqryDiv='1', pageNo=page, numOfRows=PAGE_SIZE)
        if api == 'award':
            params.update(inqryBgnDt=f'{start:%Y%m%d}0000', inqryEndDt=f'{end:%Y%m%d}2359')
        else:
            params.update(inqryBgnDate=f'{start:%Y%m%d}', inqryEndDate=f'{end:%Y%m%d}')
        # safe_get은 재시도하고 totalCount를 버린다. 여기서는 GET 한 번만 허용한다.
        self.calls += 1
        response = requests.get(URLS[api], params=params, timeout=25, allow_redirects=False)
        self.network_errors = 0
        return _decode(response, page)

    def collect(self, api, start, end):
        r = dict(api=api, window_start=start.isoformat(), window_end=end.isoformat(),
                 status='running', total_count=None, rows_saved=0, new_rows=0, skipped_rows=0, pages=0,
                 started_at=_now(), finished_at=None, error=None, settlement_key=None)
        previous = self.conn.execute("""SELECT settlement_key,has_saved,rows_saved FROM award_fetch_windows
                                        WHERE api=? AND window_start=? AND window_end=?""",
                                     (api, r['window_start'], r['window_end'])).fetchone()
        with self.conn:
            _record(self.conn, r)
        try:
            self._pages(r, api, start, end)
        except requests.RequestException:
            # URL에 인증키가 있으므로 예외 본문을 저장하거나 출력하지 않는다.
            self.network_errors += 1
            r['error'] = f'통신 오류 연속 {self.network_errors}회'
            self.stopped = self.network_errors >= 2
        except StopRun as exc:
            r['error'] = str(exc)
            self.stopped = True
        except (ValueError, TypeError, OverflowError, sqlite3.Error):
            r['error'] = '항목 형식 또는 저장 오류'
            self.stopped = True
        # 같은 건수라도 다른 번호가 들어오거나 응답이 잘렸으면 확정하지 않는다.
        # 재조회가 실패해도 has_saved가 남으므로 이전 적재분과 모순되는 0건도 걸러낸다.
        if (r['settlement_key'] and previous and previous['settlement_key'] == r['settlement_key']
                and (r['total_count'] or not (previous['has_saved'] or previous['rows_saved']))
                and (date.today() - end).days > SETTLE_DAYS):
            log.info('수주 이력 %s %s~%s 재조회 결과 동일(%s), 확정', api, start, end, r['error'])
            r['error'] = None
        r['status'] = 'partial' if r['error'] else 'done'
        r['finished_at'] = _now()
        with self.conn:
            _record(self.conn, r)
        log.log(logging.WARNING if r['error'] else logging.INFO,
                '수주 이력 %s %s~%s %s 저장 %s/%s 신규 %s %s쪽 %s', api, start, end,
                r['status'], r['rows_saved'], r['total_count'], r['new_rows'], r['pages'], r['error'] or '')
        return r

    def _pages(self, r, api, start, end):
        seen = set()
        seen_pages = set()
        received = []
        while True:
            total, items = self.request(api, start, end, r['pages'] + 1)
            if r['total_count'] is not None and total < r['total_count']:
                raise StopRun('totalCount 불일치')
            r['total_count'] = total
            if not total and items:
                raise StopRun('totalCount 불일치')
            if not items:
                r['pages'] += 1
                if not total:
                    r['error'] = '7일간 0건, 확인 필요' if end - start == SPAN else '0건, 확인 필요'
                break
            with self.conn:
                identities, added, skipped = _save_items(self.conn, api, items)
                # 마지막 쪽도 실제 응답 건수로 판정한다. 미판독 계약은 저장한 행에 포함한다.
                if skipped * 100 > len(items):
                    r['skipped_rows'] += skipped
                    raise StopRun('저장 불가 계약 1% 초과, 항목 형식 변경 확인 필요')
                # 지연 등록으로 쪽 경계가 밀릴 수 있다. 같은 버전은 한 번 세고 쪽 전체가 반복되면 중단한다.
                page_ids = frozenset(identities)
                if page_ids in seen_pages:
                    raise StopRun('같은 번호와 등록·변경 시각 반복')
                seen_pages.add(page_ids)
                received.extend(identities)
                seen.update(identities)
                saved = dict(r, pages=r['pages'] + 1, rows_saved=len(seen),
                             new_rows=r['new_rows'] + added, skipped_rows=r['skipped_rows'] + skipped)
                _record(self.conn, saved)
            r.update(saved)
            if r['pages'] * PAGE_SIZE >= total:
                break
        if r['rows_saved'] + r['skipped_rows'] < total:
            r['error'] = 'drift'
        # 원천 행을 모두 받았고 중복만 있는 경우 또는 실제 0건만 후보로 남긴다.
        # 순서와 무관하게 번호·등록/변경 시각 및 중복 횟수를 대조한다.
        if r['error'] in SETTLED and len(received) == total and not r['skipped_rows']:
            r['settlement_key'] = hashlib.sha256(json.dumps(sorted(received)).encode()).hexdigest()


def _execute(windows, path=None):
    results = []
    with run_lock(), db.connect(path) as c:
        with c:
            c.execute("""UPDATE award_fetch_windows SET status='partial', error='이전 실행 중단', finished_at=?
                         WHERE status='running'""", (_now(),))
        run = _Run(c)
        for api, start, end in windows(c):
            if api not in URLS or not timedelta(0) <= end - start <= SPAN:
                raise ValueError('조회 기간은 시작일과 종료일을 포함해 1~7일입니다.')
            results.append(run.collect(api, start, end))
            if run.stopped or run.calls >= MAX_CALLS:
                break
    return results


def fetch_window(api, start, end, *, path=None):
    """양 끝을 포함한 date 두 개. 독립 실행 시에도 같은 잠금을 쓴다."""
    return _execute(lambda c: [(api, start, end)], path)[0]


def daily(*, today=None):
    end = (today or date.today()) - DAY
    return _execute(lambda c: [(api, end - SPAN, end) for api in URLS])


def _floor(today):
    year, month = divmod(today.year * 12 + today.month - 1 - HISTORY_MONTHS, 12)
    return date(year, month + 1, min(today.day, calendar.monthrange(year, month + 1)[1]))


def _missing(c, api, today):
    floor, end = _floor(today), today - DAY
    windows = c.execute("""SELECT window_start, window_end, status FROM award_fetch_windows
                           WHERE api=? AND window_end BETWEEN ? AND ?
                             AND (status='done' OR (status='partial' AND window_start>=?))
                           ORDER BY window_end DESC""",
                        (api, floor.isoformat(), end.isoformat(), floor.isoformat())).fetchall()
    # 날짜가 바뀌어도 미완료 기간은 같은 경계로 먼저 재조회하고 이번 실행에서 다시 요청하지 않는다.
    for start, last, status in windows:
        if status == 'partial':
            yield api, date.fromisoformat(start), date.fromisoformat(last)
    # 새벽에는 전날 하루가 아직 아침 수집 전이다. 이미 이어진 기간의 바로 앞부터 보충한다.
    if windows and date.fromisoformat(windows[0][1]) == end - DAY:
        end -= DAY
    for start, last, _ in windows:
        start, last = date.fromisoformat(start), date.fromisoformat(last)
        while end > last:
            begin = max(floor, end - SPAN)
            yield api, begin, end
            end = begin - DAY
        if start <= end <= last:
            end = start - DAY
    while end >= floor:
        begin = max(floor, end - SPAN)
        yield api, begin, end
        end = begin - DAY


def backfill(max_windows=CONTRACT_WINDOWS, *, today=None):
    """먼저 낙찰 이력을 채운다. max_windows는 야간 계약 기간 수, 호출 상한은 양쪽 합산."""
    today = today or date.today()

    def windows(c):
        yield from _missing(c, 'award', today)
        for i, window in enumerate(_missing(c, 'contract', today)):
            if i >= max_windows:
                break
            yield window

    return _execute(windows)


def main(argv=None):
    parser = argparse.ArgumentParser(description='한 기간만 실조회하고 임시 DB에 저장해 검증')
    parser.add_argument('--api', required=True, choices=URLS)
    parser.add_argument('--start', required=True)
    parser.add_argument('--end', required=True)
    args = parser.parse_args(argv)
    try:
        if not all(re.fullmatch(r'[0-9]{8}', v) for v in (args.start, args.end)):
            raise ValueError
        start, end = [datetime.strptime(v, '%Y%m%d').date() for v in (args.start, args.end)]
        if not timedelta(0) <= end - start <= SPAN:
            raise ValueError
    except ValueError:
        parser.error('YYYYMMDD 형식의 1~7일 기간을 지정하세요.')
    print(f'{args.api} {start} ~ {end} inqryDiv=1 numOfRows={PAGE_SIZE} 검색어 없음 (임시 저장)')
    try:
        with tempfile.TemporaryDirectory() as tmp:
            result = fetch_window(args.api, start, end, path=Path(tmp) / 'awards.db')
    except Busy:
        print('이미 수주 이력을 수집하고 있습니다.')
        return 1
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result['status'] == 'done' else 1


if __name__ == '__main__':
    raise SystemExit(main())
