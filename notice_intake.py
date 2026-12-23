"""목록에서 잘린 신규 글만 첫 저장 전에 제한적으로 확인한다."""
from collections import defaultdict, deque, OrderedDict
from contextlib import closing
from datetime import datetime
import logging
from threading import Lock
from time import monotonic
from urllib.parse import urlsplit

import requests

import notice_queue
from notice_titles import candidate, verified_title, with_title

# 방금 읽은 공개 게시글만 첫 원문 점검에서 1회 재사용한다. 첨부와 로그인 정보는 보관하지 않는다.
_pages = OrderedDict()
_lock = Lock()


def _key(row):
    return row['url'], row['tender_number'], row['title'], str(row['announced_date'])[:10]


def consume(row):
    if not _pages or not row['url'] or 'tender_number' not in row.keys() or 'announced_date' not in row.keys():
        return None
    with _lock:
        result = _pages.pop(_key(row), None)
    if result and result[0] > monotonic():
        return result[1]


def _remember(row, content):
    if len(content) <= 256_000:
        with _lock:
            _pages[_key(row)] = monotonic() + 1200, (content, row['url'])
            if len(_pages) > 64:
                _pages.popitem(last=False)


def _read(row):
    import notice_audit as audit
    try:
        with requests.Session() as client:
            client.headers['User-Agent'] = 'Mozilla/5.0 (compatible; HighSearch notice monitor; +https://ht-search.com)'
            content, location = audit.read_public(row['url'], client, with_location=True, allow_redirects=False)
        title = verified_title(row, location, audit.as_html(content))
        if title:
            return dict(matched=True, state='ok', title=title, content=content)
        reason = '상세 제목 확인 보류'
    except audit.OriginError as exc:
        reason = str(exc)
    except Exception as exc:
        reason = '상세 제목 판독 실패 ' + type(exc).__name__
    return dict(matched=False, state='failed', reason=reason)


def prepare(conn, rows, stats, stopped):
    """기존 분산 점검의 호스트별 간격과 정지 상태를 공유한다. 미확인은 원문 점검에 맡긴다."""
    import notice_audit as audit
    plan = defaultdict(deque)
    for row in rows:
        if candidate(row):
            plan[urlsplit(row['url']).hostname].append(row)
    if not plan or stopped():
        return
    for host in audit._blocked(conn, datetime.now(), 25):
        plan.pop(host, None)

    def record(row, result):
        host = urlsplit(row['url']).hostname
        info = stats[row['_site_key']]
        info['title_checked'] = info.get('title_checked', 0) + 1
        if result['matched']:
            row.update(with_title(row, result['title']))
            _remember(row, result['content'])
            info['title_verified'] = info.get('title_verified', 0) + 1
            notice_queue.pause(conn, host, 1)
            return 1
        reason = result['reason']
        info['title_check_note'] = reason
        if reason in ('HTTP 401', 'HTTP 403', 'HTTP 429', '도메인 제한'):
            notice_queue.pause(conn, host, 1440)
        elif audit._transient(reason) or '응답 지연' in reason:
            notice_queue.pause(conn, host, 45)
        else:
            notice_queue.pause(conn, host, 1)
        return 0

    notice_queue.dispatch(plan, lambda row: row, _read, record, stopped, interval=25, limit=36, seconds=35)


def prepare_new_titles(engine, rows, stats, stopped):
    # 별도의 짧은 일시 중지 기록만 쓴다. 기존 ORM 트랜잭션에서 네트워크 요청을 하지 않는다.
    try:
        candidates = [r for r in rows if (r.get('title') or '').endswith(('...', '…')) and candidate(r)]
        if not candidates or stopped():
            return
        with closing(engine.raw_connection()) as raw:
            conn = raw.driver_connection
            if conn.in_transaction:
                return
            if conn.execute("SELECT count(*) FROM sqlite_master WHERE type='table' "
                            "AND name IN ('notice_checks','notice_queue_pauses')").fetchone()[0] != 2:
                return
            prepare(conn, candidates, stats, stopped)
    except Exception:
        logging.getLogger(__name__).exception('신규 제목 확인 중단, 기존 목록으로 저장')
