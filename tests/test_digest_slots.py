"""정기 수집 회차별 이관·재시작·경합을 SMTP 없이 확인한다."""
from datetime import datetime, timedelta
import json
import smtplib
import sqlite3

import pytest

import digest_delivery as delivery
import digest_store as store

NOW = datetime(2026, 12, 21, 9, 12)
CFG = {'base_url': 'https://example.org', 'user': 'dummy', 'password': 'fake'}
PREFS = dict(store.defaults(), tender_keywords=['교육'], time='08:00')


@pytest.fixture
def conn(tmp_path):
    c = sqlite3.connect(tmp_path / 'slots.db')
    c.row_factory = sqlite3.Row
    c.execute('CREATE TABLE users(id INTEGER PRIMARY KEY,username TEXT,nickname TEXT,email TEXT,status TEXT)')
    c.execute("INSERT INTO users VALUES(1,'test','회원','one@example.org','active')")
    c.execute("CREATE TABLE tenders(id INTEGER PRIMARY KEY,title TEXT)")
    store.ensure_schema(c)
    c.execute("""INSERT INTO digest_subscriptions VALUES
        (1,'one@example.org',1,'2026-12-20 12:00:00',?,'stop','2026-12-20 12:00:00')""",
        (json.dumps(PREFS),))
    c.commit()
    yield c
    c.close()


def complete(c, slot, minute=0, *, partial=False):
    finished = NOW + timedelta(minutes=minute)
    c.execute("""INSERT INTO digest_batches(day,slot,crawl_id,completed_at,partial,new_numbers)
                 VALUES(?,?,?,?,?,?)""",
              (str(finished.date()), slot, int(slot.replace(':', '')), str(finished),
               int(partial), json.dumps(['T1', 'T2'])))
    c.commit()


def tick(c, sent, minute=0, ids=(1,), **kwargs):
    def select(c, prefs, now):
        return {'news': [], 'tenders': [
            dict(id=i, key=f't:{i}', title=f'교육 사업 {i}', reason='교육', date='2026-12-21',
                 agency='기관', deadline='미확인') for i in ids]}
    return delivery.run_due(c, NOW + timedelta(minutes=minute), config=CFG,
                            send=kwargs.pop('send', lambda *a: sent.append(a[-1])),
                            selector=kwargs.pop('selector', select), **kwargs)


def test_new_defaults_and_legacy_times_no_longer_drive_schedule(conn):
    assert store.defaults()['weekdays'] == list(range(7))
    expected = dict(store.defaults(), tender_keywords=['교육'])
    assert store.settings(conn, 1)['prefs'] == expected
    assert store.validate(PREFS) == expected
    assert store.validate(dict(PREFS, times=['13:00', '07:30'])) == expected
    assert store.validate(dict(PREFS, weekdays=[2, 4])) == dict(expected, weekdays=[2, 4])
    sent = []
    tick(conn, sent)
    assert not sent


def test_migrate_legacy_deliveries_twice(conn):
    # 구버전에서 이미 만들어진 식별자·수신 확인·공고 열람 기록과 후속 시도를 보존한다.
    conn.execute('DROP TABLE digest_deliveries')
    conn.execute("""CREATE TABLE digest_deliveries (
        id INTEGER PRIMARY KEY AUTOINCREMENT,user_id INTEGER,day TEXT,token TEXT UNIQUE,status TEXT,
        attempts INTEGER,created_at TEXT,updated_at TEXT,accepted_at TEXT,next_attempt TEXT,
        error TEXT,received_at TEXT,tracking INTEGER,UNIQUE(user_id, day))""")
    conn.execute("""INSERT INTO digest_deliveries VALUES
      (12,1,'2026-12-20','previous','accepted',1,'2026-12-20 08:03:00','2026-12-20 08:03:00',
       '2026-12-20 08:03:00',NULL,'','2026-12-20 09:05:00',1),
      (21,1,'2026-12-21','attempt','retry',1,'2026-12-21 08:03:00','2026-12-21 08:03:00',
       NULL,'2026-12-21 08:13:00','temporary',NULL,1)""")
    conn.execute("INSERT INTO digest_items VALUES(12,'tenders',83,'t:83','열어본 공고','2026-12-20 09:03:00')")
    conn.commit()
    before = [tuple(r) for r in conn.execute('SELECT * FROM digest_deliveries ORDER BY id')]
    # 복사 중 쓰기 실패를 재현한다. 저장된 주소와 이력·트리거가 계속 구버전과 맞아야 한다.
    def deny_copy(action, name, column, database, trigger):
        if action == sqlite3.SQLITE_INSERT and name == 'digest_deliveries':
            return sqlite3.SQLITE_DENY
        return sqlite3.SQLITE_OK
    conn.set_authorizer(deny_copy)
    try:
        with pytest.raises(sqlite3.DatabaseError):
            store.ensure_schema(conn)
    finally:
        conn.set_authorizer(None)
    assert [tuple(r) for r in conn.execute('SELECT * FROM digest_deliveries ORDER BY id')] == before
    assert conn.execute("""SELECT count(*) FROM sqlite_master WHERE type='trigger' AND
                      name IN ('digest_end_tracking','digest_forget_user')""").fetchone()[0] == 2
    store.ensure_schema(conn)
    store.ensure_schema(conn)
    after = [tuple(r) for r in conn.execute('SELECT * FROM digest_deliveries ORDER BY id')]
    assert [r[:-1] for r in after] == before and [r[-1] for r in after] == ['08:00']*2
    sent = []
    # 이전 시각 08:00은 재시도 시간이 지났더라도 새 정기 수집을 대신할 수 없다.
    tick(conn, sent)
    assert not sent
    complete(conn, '09:00')
    tick(conn, sent, minute=1)
    assert len(sent) == 1
    assert conn.execute("SELECT attempts FROM digest_deliveries WHERE id=21").fetchone()[0] == 1
    assert conn.execute("SELECT count(*) FROM digest_deliveries WHERE slot='09:00'").fetchone()[0] == 1
    from access import sharing_scope
    from company_schema import create_company_tables, ensure_user_columns
    create_company_tables(conn)
    ensure_user_columns(conn)
    report = store.report(conn, 1, end=NOW.date() - timedelta(days=1), scope=sharing_scope(1, conn=conn))
    assert len(report['deliveries']) == 1 and report['deliveries'][0]['slot'] == '08:00'
    assert report['members'][0]['received'] == report['members'][0]['opened'] == 1
    store.stop(conn, uid=1)
    assert conn.execute('SELECT SUM(tracking) FROM digest_deliveries').fetchone()[0] == 0
    conn.execute('DELETE FROM users WHERE id=1')
    assert conn.execute('SELECT count(*) FROM digest_items').fetchone()[0] == 0
    assert conn.execute('SELECT count(*) FROM digest_deliveries').fetchone()[0] == 0


def test_send_only_completed_batches_and_deduplicate(conn):
    complete(conn, '09:00', partial=True)
    complete(conn, '13:00', minute=240)
    sent = []
    tick(conn, sent, minute=-1)   # 09:11에는 09:00 회차도 아직 저장 전이다.
    assert not sent
    tick(conn, sent)
    assert len(sent) == 1 and '일부' in sent[0] and '교육 사업 1' in sent[0]
    tick(conn, sent, minute=239, ids=(1, 2))
    assert len(sent) == 1
    tick(conn, sent, minute=240, ids=(1, 2))
    tick(conn, sent, minute=241, ids=(1, 2))
    assert len(sent) == 2
    assert '교육 사업 2' in sent[1] and '교육 사업 1' not in sent[1]
    assert [tuple(r) for r in conn.execute('SELECT slot,status FROM digest_deliveries ORDER BY slot')] == [
        ('09:00', 'accepted'), ('13:00', 'accepted')]


def test_empty_then_new_items_and_duplicate_slot_race(conn):
    complete(conn, '09:00')
    complete(conn, '13:00', minute=240)
    sent = []
    tick(conn, sent, ids=())
    assert not sent
    other = sqlite3.connect(conn.execute('PRAGMA database_list').fetchone()[2])
    other.row_factory = sqlite3.Row
    try:
        def overlap(c, prefs, now):
            tick(other, sent, 240)
            return {'news': [], 'tenders': []}
        tick(conn, sent, 240, selector=overlap)
    finally:
        other.close()
    assert len(sent) == 1
    assert [tuple(r) for r in conn.execute('SELECT slot,status FROM digest_deliveries ORDER BY slot')] == [
        ('09:00', 'empty'), ('13:00', 'accepted')]


def test_restart_keeps_only_latest_completed_batch(conn):
    complete(conn, '09:00')
    complete(conn, '13:00', minute=240)
    sent = []
    for minute in range(460, 465):
        tick(conn, sent, minute, ids=(minute,))
    assert len(sent) == 1
    assert conn.execute('SELECT slot FROM digest_deliveries').fetchone()[0] == '13:00'


def test_late_edit_does_not_trigger_retroactive_slots(conn, monkeypatch):
    complete(conn, '09:00')
    sent = []
    monkeypatch.setattr(store, 'now_kst', lambda: NOW + timedelta(hours=2))
    store.save(conn, 1, store.validate(dict(PREFS, times=['08:00', '09:00', '12:00'])),
               True, True, start=False)
    conn.commit()
    tick(conn, sent, minute=180)
    assert not sent
    complete(conn, '13:00', minute=240)
    tick(conn, sent, minute=240, ids=(2,))
    assert len(sent) == 1 and '교육 사업 2' in sent[0]


def test_new_slot_supersedes_old_retry_and_respects_daily_limit(conn, monkeypatch):
    complete(conn, '09:00')
    complete(conn, '13:00', minute=240)
    sent = []
    monkeypatch.setattr(delivery, 'DAILY_LIMIT', 2)

    def refuse(*args):
        raise smtplib.SMTPDataError(451, b'temporary')

    tick(conn, sent, send=refuse)
    # 재시도 대기 중 서버가 꺼져서 오후 수집이 끝난 뒤 재기동한 상황이다.
    tick(conn, sent, minute=240)
    tick(conn, sent, minute=241, ids=(2,))
    complete(conn, '15:00', minute=360)
    tick(conn, sent, minute=360, ids=(3,))
    assert len(sent) == 1
    assert [r[0] for r in conn.execute('SELECT status FROM digest_deliveries ORDER BY slot')] == [
        'failed', 'accepted']
