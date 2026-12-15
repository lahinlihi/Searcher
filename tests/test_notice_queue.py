"""운영 사이트에 요청하지 않고 실제 SQLite 점검 저장과 작업 배분을 시험한다."""
import sqlite3
import threading
import time
from datetime import datetime, timedelta

import pytest
import notice_audit as audit


@pytest.fixture
def conn(monkeypatch):
    db = sqlite3.connect(':memory:')
    db.row_factory = sqlite3.Row
    db.execute('CREATE TABLE tenders (id INTEGER PRIMARY KEY,source_site,title,tender_number,url,'
               'status,announced_date,deadline_date,extra_data)')
    audit.ensure_schema(db)
    monkeypatch.setattr(audit, 'official_status', lambda: {})
    yield db
    db.close()


def add(conn, n, host='www.gg.go.kr', age=0, site=None):
    posted = datetime.now() - timedelta(days=age)
    conn.execute('INSERT INTO tenders VALUES (?,?,?,?,?,?,?,?,?)',
                 (n, site or host, f'지원사업 공모 {n}', f'공고-{n}', f'https://{host}/view?idx={n}',
                  '일반', str(posted.date()), None, None))
    conn.commit()


def confirmed(row):
    return audit.assess(row, dict(match=True, files=[], text='지원사업 참여자 모집'))


def test_old_reader_results_are_checked_once_in_idle_slots(monkeypatch, conn):
    old = (datetime.now() - timedelta(hours=2)).isoformat(' ', timespec='seconds')
    for n, host in enumerate(['www.gg.go.kr', 'www.seoul.go.kr', 'www.busan.go.kr', 'www.ulsan.go.kr'], 1):
        add(conn, n, host)
    audit.register_queue(conn)
    for n, error in enumerate(['첨부 판독 불가', '첨부와 공고명 대조 필요', '첨부 HTTP 403', '첨부 판독 불가'], 1):
        row = audit._load(conn, n)
        item = audit.assess(row, dict(match=True, text='지원사업'), file_error=error)
        audit.store(conn, [(row, dict(item, checked_at=old))])
    before = audit._stamp()
    assert not audit.pick(conn, None)
    assert audit.notice_queue.queue_files(conn, before) == 3
    assert audit.notice_queue.queue_files(conn, before) == 0
    assert {r['id'] for r in audit.pick(conn, None)} == {1, 2, 4}
    assert not audit.pick(conn, set())
    add(conn, 5)  # 경기도의 첫 확인이 먼저다.
    audit.notice_queue.pause(conn, 'www.ulsan.go.kr', 45)
    assert [r['id'] for r in audit.pick(conn, None)] == [5, 2]
    seen = []
    def unchanged(row):
        seen.append(row['id'])
        return audit.assess(row, dict(match=True, text='지원사업'), file_error='첨부 판독 불가')
    monkeypatch.setattr(audit, 'verify', unchanged)
    audit.run_batch(conn, None, threading.Lock(), interval=0)
    audit.ensure_schema(conn)
    assert audit.notice_queue.queue_files(conn, before) == 0
    assert [r['id'] for r in audit.pick(conn, None)] == [1]
    audit.run_batch(conn, None, threading.Lock(), interval=0)
    assert sorted(seen) == [1, 2, 5]
    assert not audit.pick(conn, None)
    assert audit.summary(conn)['queue']['last_hour']['processed'] == 1
    conn.execute("UPDATE tenders SET title='변경된 공고' WHERE id=2")
    assert audit.pick(conn, None)[0]['title'] == '변경된 공고'


def test_bounded_rechecks_separate_hosts_and_backlog():
    from notice_queue import rotation
    options = [(2, False, '', -n, host, 'old') for n in (1,2,3) for host in ('a','b')]
    files = [(h, n) for n,h in enumerate(('a','b','c','c','d','e','f','g'), 20)]
    result = rotation(options, files, share_backlog=True)
    assert list(result['a']) == [3,2,20] and list(result['b']) == [3,2,1]
    assert [list(result[k]) for k in ('c','d','e')] == [[22],[24],[25]]
    assert 'f' not in result and 'g' not in result
    assert list(rotation(options, files)['a']) == [3,2,1]
    for urgent in ('new','fresh','retry'):
        more = options+[(1, False, '', -8, 'a', urgent)]
        plan = rotation(more, files, share_backlog=True)
        assert 8 in plan['a'] and 20 not in plan['a']
        assert max(map(len,plan.values())) <= 3


def test_new_reader_cutoff_can_revisit_previous_unchanged_failure_only_once(conn):
    add(conn,1)
    row = audit._load(conn,1)
    issue = audit.assess(row,dict(match=True,text='지원'),file_error='첨부와 공고명 대조 필요')
    queue = audit.notice_queue.queue_files
    for i in range(3):
        audit.store(conn,[(row,dict(issue,checked_at=f'2026-01-01 03:0{i}:00'))])
        assert queue(conn,'2026-01-01 03:01:30',updated_sites={'www.gg.go.kr'}) == (1 if i<2 else 0)
        assert queue(conn,'2026-01-01 03:01:30',updated_sites={'www.gg.go.kr'}) == 0


def test_distinct_hosts_in_parallel_no_sqlite_in_workers(monkeypatch, conn):
    for i, host in enumerate(['www.gg.go.kr', 'www.busan.go.kr', 'www.ulsan.go.kr', 'www.seoul.go.kr']):
        add(conn, i+1, host)
    barrier = threading.Barrier(4, timeout=1)
    def check(row):
        barrier.wait()
        return confirmed(row)
    monkeypatch.setattr(audit, 'verify', check)
    assert audit.run_batch(conn, None, threading.Lock()) == 4
    s = audit.summary(conn)
    assert s['matched'] == 4 and s['queue']['initial'] == 4
    assert s['pending'] == s['queue']['remaining'] == 0
    assert s['queue']['last_hour'] == dict(arrived=0, processed=4, matched=4, deadlines=0)


def test_old_and_new_progress_together_with_host_spacing(monkeypatch, conn):
    add(conn, 1, age=90)
    add(conn, 2, age=80)
    audit.register_queue(conn)
    add(conn, 3)
    add(conn, 4)
    calls = []
    def check(row):
        calls.append((row['id'], time.monotonic()))
        return confirmed(row)
    monkeypatch.setattr(audit, 'verify', check)
    assert audit.run_batch(conn, None, threading.Lock(), interval=.03, limit=2) == 2
    assert len({n <= 2 for n, _ in calls}) == 2 and calls[1][1]-calls[0][1] >= .028
    s = audit.summary(conn)['queue']
    assert (s['initial'], s['remaining'], s['incoming']) == (2, 1, 1)
    assert s['last_hour']['arrived'] == s['last_hour']['processed'] == 2
    assert s['top'][0]['count'] == 2
    assert audit.run_batch(conn, None, threading.Lock(), interval=0) == 2
    assert audit.summary(conn)['queue']['remaining'] == 0


def test_blocked_domain_stops_waiting_work_and_survives_restart(monkeypatch, conn):
    for n in range(1, 6):
        add(conn, n)
    add(conn, 6, 'www.seoul.go.kr')
    def check(row):
        if row['id'] == 6:
            return confirmed(row)
        return audit.assess(row, None, error='HTTP 429')
    monkeypatch.setattr(audit, 'verify', check)
    assert audit.run_batch(conn, None, threading.Lock(), interval=0) == 2
    audit.ensure_schema(conn)
    assert audit.run_batch(conn, None, threading.Lock(), interval=0) == 0
    info = audit.summary(conn)['queue']
    assert info['initial'] == 6 and info['remaining'] == info['held'] == 4
    assert info['last_hour']['processed'] == 2 and info['last_hour']['matched'] == 1


def test_disabled_site_and_interruption_leave_queue_intact(monkeypatch, conn):
    add(conn, 1)
    add(conn, 2, 'www.seoul.go.kr')
    lock = threading.Lock()
    def interrupt(row):
        lock.acquire()
        return confirmed(row)
    monkeypatch.setattr(audit, 'verify', interrupt)
    assert audit.run_batch(conn, {'www.gg.go.kr'}, lock) == 0
    lock.release()
    assert audit.summary(conn, {'www.gg.go.kr'})['queue']['held'] == 1
    monkeypatch.setattr(audit, 'verify', confirmed)
    assert audit.run_batch(conn, None, lock) == 2
    assert audit.summary(conn)['queue']['last_hour']['processed'] == 2


def test_changed_article_rejects_outdated_result_and_does_not_count_as_processed(conn):
    add(conn, 1)
    audit.register_queue(conn)
    row = audit.pick(conn, None)[0]
    conn.execute("UPDATE tenders SET title='공고 정정' WHERE id=1")
    audit.store(conn, [(row, confirmed(row))])
    audit.register_queue(conn)
    s = audit.summary(conn)['queue']
    assert s['last_hour']['processed'] == 0 and s['incoming'] == 1
    assert s['remaining'] == 0 and s['initial'] == 1 and s['completed'] == 0


def test_keep_restriction_when_a_regular_crawl_interrupts(monkeypatch, conn):
    add(conn, 1)
    add(conn, 2)
    lock = threading.Lock()
    calls = []
    def limited(row):
        calls.append(row['id'])
        lock.acquire()
        return audit.assess(row, None, error='HTTP 429')
    monkeypatch.setattr(audit, 'verify', limited)
    assert audit.run_batch(conn, None, lock, interval=0) == 0
    lock.release()
    assert audit.run_batch(conn, None, lock, interval=0) == 0
    s = audit.summary(conn)['queue']
    assert len(calls) == 1 and s['held'] == 2 and s['completed'] == 0
    conn.execute("UPDATE notice_queue_pauses SET until_at='2025-01-01'")
    assert len(audit.pick(conn, None)) == 1


def test_no_deadline_guess_or_double_count_on_retry(conn):
    add(conn, 1)
    audit.register_queue(conn)
    row = audit.pick(conn, None)[0]
    first = audit.assess(row, None, error='HTTP 503')
    audit.store(conn, [(row, first)])
    second = confirmed(row)
    second.update(checked_at=(datetime.now()+timedelta(seconds=1)).isoformat(' ', timespec='seconds'))
    audit.store(conn, [(row, second)])
    assert audit.summary(conn)['queue']['last_hour']['processed'] == 1
    assert conn.execute('SELECT deadline_date FROM tenders').fetchone()[0] is None


def test_unavailable_retry_keeps_previous_attachment_problem_separate(conn):
    add(conn, 1)
    row = audit.pick(conn, None)[0]
    result = audit.assess(row, dict(match=True, text='지원 신청'), file_error='첨부 접속 실패 ReadTimeout')
    result['checked_at'] = '2026-01-01 10:00:00'
    audit.store(conn, [(row, result)])
    audit.store(conn, [(row, audit.assess(row, None, error='접속 실패 ConnectionError'))])
    s = audit.summary(conn)
    assert s['matched'] == 0 and s['issues'][0]['category'] == '원문 오류'
    assert '이전 원문 일치' in s['issues'][0]['reason'] and '첨부 접속 실패' in s['issues'][0]['reason']
    conn.execute("UPDATE tenders SET title='수정 공고' WHERE id=1")
    assert audit.summary(conn)['issues'] == []


def test_persistent_bad_request_holds_only_affected_host(conn):
    for i in range(1, 5):
        add(conn, i)
        row = audit._load(conn, i)
        if i < 4:
            audit.store(conn, [(row, audit.assess(row, None, error='HTTP 400'))])
    add(conn, 5, 'www.seoul.go.kr')
    assert [r['id'] for r in audit.pick(conn, None)] == [5]


def test_report_is_one_snapshot_while_results_arrive(conn, tmp_path, monkeypatch):
    add(conn, 1)
    audit.register_queue(conn)
    with sqlite3.connect(tmp_path / 'queue.db') as reader, sqlite3.connect(tmp_path / 'queue.db') as writer:
        conn.backup(reader)
        reader.execute('PRAGMA journal_mode=WAL')
        reader.execute('PRAGMA query_only=ON')
        writer.row_factory = sqlite3.Row
        original = audit._current_checks
        def finish_after_read(cursor, output):
            pending = original(cursor, output)
            row = audit._load(writer, 1)
            audit.store(writer, [(row, confirmed(row))])
            return pending
        monkeypatch.setattr(audit, '_current_checks', finish_after_read)
        s = audit.summary(reader)['queue']
        assert s['remaining'] + s['completed'] == s['initial'] == 1
        assert not reader.in_transaction
        assert audit.summary(reader)['queue']['completed'] == 1


@pytest.mark.parametrize('file', [True, False])
def test_one_bad_request_recheck_needs_later_healthy_result_on_same_site(conn, file):
    add(conn, 1)
    row = audit._load(conn, 1)
    at = datetime.now()-timedelta(minutes=65)
    def fail():
        if file:
            return audit.assess(row, dict(match=True, text='지원 공고'), file_error='첨부 HTTP 400')
        return audit.assess(row, None, error='HTTP 400')
    audit.store(conn, [(row, dict(fail(), checked_at=at.isoformat(' ', timespec='seconds')))])
    assert audit.pick(conn, None) == []
    add(conn, 2)
    other = audit._load(conn, 2)
    audit.store(conn, [(other, confirmed(other))])
    assert [r['id'] for r in audit.pick(conn, None)] == [1]
    audit.store(conn, [(row, fail())])
    assert audit.pick(conn, None) == []
    conn.execute("UPDATE notice_checks SET checked_at=? WHERE tender_id=1", (at.isoformat(' '),))
    assert audit.pick(conn, None) == []
    assert conn.execute('SELECT retries FROM notice_checks WHERE tender_id=1').fetchone()[0] == 1


def test_new_arrival_gets_a_turn_even_if_old_retry_would_stop_host(monkeypatch, conn):
    add(conn, 1, age=30)
    add(conn, 2, age=30)
    audit.register_queue(conn)
    old = audit._load(conn, 1)
    earlier = (datetime.now()-timedelta(hours=2)).isoformat(' ', timespec='seconds')
    audit.store(conn, [(old, dict(audit.assess(old, None, error='HTTP 503'), checked_at=earlier))])
    add(conn, 3)
    seen = []
    def check(item):
        seen.append(item['id'])
        if item['id'] == 1:
            return audit.assess(item, None, error='HTTP 503')
        return confirmed(item)
    monkeypatch.setattr(audit, 'verify', check)
    audit.run_batch(conn, None, threading.Lock(), interval=0)
    assert seen[0] == 3 and 1 in seen
