"""생존 신호와 정리 작업 (계획 Task 7).

서버가 1분마다 logs/heartbeat 에 시각을 쓴다. 서버 밖의 감시가 이 신호가 끊겼는지 본다.
"""
import sqlite3
from datetime import datetime, timedelta

import pytest

import opslog
from opslog import heartbeat, setup, store


@pytest.fixture
def ops(tmp_path, monkeypatch):
    monkeypatch.setattr(store, 'DB_PATH', str(tmp_path / 'ops.db'))
    return tmp_path


def test_beat_then_age_is_small(tmp_path):
    heartbeat.beat(str(tmp_path))
    got = heartbeat.read(str(tmp_path))
    assert got['pid'] > 0 and got['ts']
    assert 0 <= heartbeat.age_seconds(str(tmp_path)) < 2
    later = datetime.now(setup.KST) + timedelta(minutes=10)
    assert 590 < heartbeat.age_seconds(str(tmp_path), now=later) < 610


def test_missing_or_broken_heartbeat_is_none(tmp_path):
    assert heartbeat.read(str(tmp_path)) is None and heartbeat.age_seconds(str(tmp_path)) is None
    (tmp_path / 'heartbeat').write_text('{깨진', 'utf-8')
    assert heartbeat.read(str(tmp_path)) is None and heartbeat.age_seconds(str(tmp_path)) is None


def test_beat_never_raises(tmp_path):
    heartbeat.beat(str(tmp_path / 'no' / 'such'))             # 폴더가 없어도 예외 없음


def test_store_connect_creates_db_apart_from_tenders(ops):
    c = store.connect()
    try:
        assert c.execute('pragma journal_mode').fetchone()[0].lower() == 'wal'
        c.execute('create table if not exists t (x)')
        c.commit()
    finally:
        c.close()
    assert (ops / 'ops.db').exists() and 'tenders' not in store.DB_PATH


def test_maintenance_purges_files_and_old_rows_but_keeps_open_errors(ops):
    now = datetime(2026, 11, 27, 3, 30, tzinfo=setup.KST)
    old = (now - timedelta(days=181)).isoformat(timespec='seconds')
    new = (now - timedelta(days=10)).isoformat(timespec='seconds')
    (ops / 'app.log.2026-10-01').write_text('x', 'utf-8')
    c = store.connect()
    c.executescript("""
        create table error_events (id integer primary key, status text, last_seen text);
        create table audit_log (id integer primary key, ts text);
    """)
    c.executemany('insert into error_events (status, last_seen) values (?,?)',
                  [('resolved', old), ('new', old), ('resolved', new)])
    c.executemany('insert into audit_log (ts) values (?)', [(old,), (new,)])
    c.commit()
    c.close()
    out = opslog.maintenance(now=now, log_dir=str(ops))
    assert out == {'files': 1, 'errors': 1, 'audit': 1, 'jobs': 0}       # job_runs_all 표는 아직 없다 — 건너뛴다
    c = sqlite3.connect(store.DB_PATH)
    assert sorted(r[0] for r in c.execute('select status from error_events')) == ['new', 'resolved']   # 해결 안 된 것은 남긴다
    assert c.execute('select count(*) from audit_log').fetchone()[0] == 1
    c.close()
