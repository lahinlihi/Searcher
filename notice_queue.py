"""원문 첫 점검 이력과 기관별 실행 순서. 작업 스레드는 DB를 열지 않는다."""
from collections import Counter, deque
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from datetime import datetime, timedelta
import time


SCHEMA = """
CREATE TABLE IF NOT EXISTS notice_queue_epoch(
    id INTEGER PRIMARY KEY CHECK(id=1), started_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS notice_queue_items(
    tender_id INTEGER NOT NULL, identity TEXT NOT NULL, is_initial INTEGER NOT NULL,
    enqueued_at TEXT NOT NULL, checked_at TEXT, matched INTEGER DEFAULT 0,
    has_deadline INTEGER DEFAULT 0, PRIMARY KEY(tender_id, identity)
);
CREATE INDEX IF NOT EXISTS idx_notice_queue_checked ON notice_queue_items(checked_at);
CREATE INDEX IF NOT EXISTS idx_notice_queue_entered ON notice_queue_items(enqueued_at);
CREATE TABLE IF NOT EXISTS notice_queue_pauses(
    host TEXT PRIMARY KEY, until_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS notice_file_rechecks(
    tender_id INTEGER PRIMARY KEY, identity TEXT NOT NULL, checked_at TEXT NOT NULL
);
"""


def queue_files(conn, before, *, updated_sites=()):
    """배포 시점 이전의 실패만 예약한다. 판독 규칙이 바뀐 곳만 지난 예약을 갱신한다."""
    sites = sorted(set(updated_sites))
    renew = ''
    if sites:
        # 배포 이후의 결과는 WHERE에서 제외한다. 같은 판독기를 계속 재실행하지 않는다.
        renew = f"""ON CONFLICT(tender_id) DO UPDATE SET
                identity=excluded.identity, checked_at=excluded.checked_at
            WHERE notice_file_rechecks.checked_at < excluded.checked_at
              AND EXISTS (SELECT 1 FROM tenders WHERE id=excluded.tender_id
                AND source_site IN ({','.join('?' for _ in sites)}))"""
    with conn:
        return conn.execute("""INSERT OR IGNORE INTO notice_file_rechecks
            SELECT c.tender_id,c.identity,c.checked_at FROM notice_checks c
            JOIN tenders t ON t.id=c.tender_id
            WHERE c.checked_at<? AND c.matched=1 AND c.state='empty' AND t.deadline_date IS NULL
              AND c.file_error IN ('첨부 판독 불가','첨부와 공고명 대조 필요') """ + renew, (before,*sites)).rowcount


def pending_files(conn):
    # 원문 변경·정기 재검사·재판독 후에는 예약 당시의 점검 시각 또는 식별자가 달라진다.
    return {row[0] for row in conn.execute("""SELECT r.tender_id FROM notice_file_rechecks r
        JOIN notice_checks c ON c.tender_id=r.tender_id AND c.identity=r.identity
            AND c.checked_at=r.checked_at WHERE c.matched=1 AND c.state='empty'""")}


def register(conn, keys, at):
    """최초 묶음은 한 번 고정한다. 수정 공고는 내용이 달라진 시점부터 별도 관리한다."""
    with conn:
        initial = conn.execute('INSERT OR IGNORE INTO notice_queue_epoch VALUES(1,?)', (at,)).rowcount
        existing = set(map(tuple, conn.execute(
            'SELECT tender_id, identity FROM notice_queue_items WHERE checked_at IS NULL')))
        conn.executemany("""INSERT OR IGNORE INTO notice_queue_items
                (tender_id,identity,is_initial,enqueued_at) VALUES(?,?,?,?)""",
                         ((n, ident, initial, at) for n, ident in keys if (n, ident) not in existing))


def finish(conn, key, checked_at, matched, deadline):
    if checked_at:
        conn.execute("""UPDATE notice_queue_items SET checked_at=?,matched=?,has_deadline=?
                     WHERE tender_id=? AND identity=? AND checked_at IS NULL""",
                     (checked_at, int(matched), int(deadline), *key))


def originals(conn):
    return set(map(tuple, conn.execute(
        'SELECT tender_id, identity FROM notice_queue_items WHERE is_initial=1')))


def pause(conn, host, minutes):
    until = (datetime.now() + timedelta(minutes=minutes)).isoformat(' ', timespec='seconds')
    with conn:
        conn.execute("""INSERT INTO notice_queue_pauses VALUES(?,?)
            ON CONFLICT(host) DO UPDATE SET until_at=max(until_at,excluded.until_at)""", (host, until))


def paused(conn, now):
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='notice_queue_pauses'").fetchone():
        return set()
    return {row[0] for row in conn.execute('SELECT host FROM notice_queue_pauses WHERE until_at>?',
                                           (now.isoformat(' ', timespec='seconds'),))}


def stats(cursor, pending, blocked, enabled_sites):
    # 이전 데이터베이스를 읽는 화면에서는 점검 작업이나 스키마 변경을 시작하지 않는다.
    if not cursor.execute("SELECT 1 FROM sqlite_master WHERE name='notice_queue_epoch'").fetchone():
        return
    epoch = cursor.execute('SELECT started_at FROM notice_queue_epoch').fetchone()
    if not epoch:
        return
    initial = originals(cursor)
    completed = cursor.execute("""SELECT count(*) FROM notice_queue_items
        WHERE is_initial=1 AND checked_at IS NOT NULL""").fetchone()[0]
    since = (datetime.now() - timedelta(hours=1)).isoformat(' ', timespec='seconds')
    arrived = cursor.execute("""SELECT count(*) FROM notice_queue_items
        WHERE is_initial=0 AND enqueued_at>=?""", (since,)).fetchone()[0]
    processed, matched, deadlines = cursor.execute("""SELECT count(*), coalesce(sum(matched),0),
        coalesce(sum(has_deadline),0) FROM notice_queue_items WHERE checked_at>=?""", (since,)).fetchone()
    held = remaining = 0
    totals = Counter()
    for key, site, host in pending:
        totals[site] += 1
        remaining += key in initial
        held += host in blocked or (enabled_sites is not None and site not in enabled_sites)
    return dict(started_at=epoch[0], initial=len(initial), remaining=remaining, completed=completed,
                incoming=len(pending)-remaining, held=held,
                last_hour=dict(arrived=arrived, processed=processed, matched=matched, deadlines=deadlines),
                top=[dict(site=name, count=n) for name, n in totals.most_common(3)])


MAX_FILE_HOSTS = 4


def rotation(options, files=(), *, share_backlog=False):
    """한 서버의 세 자리 중 재시도는 한 자리, 나머지는 신규와 오래된 순서로 교대한다."""
    groups = {}
    for _, _, _, neg_id, host, lane in sorted(options):
        lanes = groups.setdefault(host, {})
        lanes.setdefault(lane, deque()).append(-neg_id)
    plan, backlog = {}, set()
    for host, lanes in groups.items():
        ids = deque()
        if lanes.get('old') and not any(lanes.get(k) for k in ('new','retry','fresh')):
            backlog.add(host)
        # 예전 첨부 재시도가 실패해도 새 공고가 매번 뒤로 밀리지 않게 한다.
        for lane in ('new', 'retry', 'old'):
            if lanes.get(lane):
                ids.append(lanes[lane].popleft())
        for lane in ('new', 'fresh', 'old'):
            while lanes.get(lane) and len(ids) < 3:
                ids.append(lanes[lane].popleft())
        if not ids:
            # 목록에 마감일이 있는 공고의 추가 확인은 한 기관에 한 건으로 제한한다.
            ids.append(lanes['sample'].popleft())
        plan[host] = ids
    # 신규·최근 글이 없는 장기 대기 기관도 하루 종일 재검사가 막히지 않게 한다.
    slots = MAX_FILE_HOSTS
    if share_backlog:
        for host, tender_id in files:
            if host in backlog:
                ids = plan[host]
                if len(ids) == 3:
                    ids.pop()
                ids.append(tender_id)
                slots -= 1
                break
    # 새 요청 수와 기관별 간격은 그대로 두고 서로 다른 유휴 기관만 뒤에 붙인다.
    for host, tender_id in files:
        if host not in plan:
            plan[host] = deque([tender_id])
            slots -= 1
            if slots == 0:
                break
    return plan


def dispatch(plan, load, verify, save, busy, *, interval, limit, seconds=82):
    """한 기관의 대기 시간은 다른 기관의 확인에 사용한다. 저장은 호출 스레드에서만 한다."""
    until = time.monotonic() + seconds
    ready = deque(plan)
    after, running = {}, {}
    started = saved = 0
    with ThreadPoolExecutor(max_workers=4, thread_name_prefix='notice') as pool:
        while running or ready:
            if busy():
                # 이미 요청한 기관의 429·권한 응답은 회수한다.
                ready.clear()
                if not running:
                    break
            for _ in range(len(ready)):
                if len(running) >= 4 or started >= limit or time.monotonic() >= until or busy():
                    break
                host = ready.popleft()
                if after.get(host, 0) > time.monotonic():
                    ready.append(host)
                    continue
                row = load(plan[host].popleft())
                if row is not None:
                    running[pool.submit(verify, row)] = host, row
                    started += 1
            if started >= limit or time.monotonic() >= until:
                ready.clear()
            if not running:
                if ready:
                    time.sleep(.1)
                continue
            done, _ = wait(running, timeout=.25, return_when=FIRST_COMPLETED)
            for job in done:
                host, row = running.pop(job)
                result = job.result()
                saved += save(row, result)
                if (plan[host] and result.get('matched')
                        and result['state'] not in ('failed', 'deferred', 'retry')):
                    after[host] = time.monotonic() + interval
                    ready.append(host)
    return saved
