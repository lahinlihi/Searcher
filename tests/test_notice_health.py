"""기관별 상태는 전체 회차 표시와 다른 경로의 선별 실행에 영향을 받지 않는다."""
from datetime import datetime, timedelta
import json
import sqlite3

import pytest


NOW = datetime(2026, 12, 14, 12, 30)
OK = {'success': True, 'count': 12, 'new_count': 0}
FAIL = {'success': False, 'count': 0, 'errors': ['HTTP 503']}


@pytest.fixture
def conn():
    connection = sqlite3.connect(':memory:')
    connection.execute('CREATE TABLE crawl_logs (id INTEGER PRIMARY KEY, started_at, status, site_results)')
    yield connection
    connection.close()


def record(conn, when, results, status='completed'):
    raw = results if isinstance(results, str) else json.dumps(results)
    conn.execute('INSERT INTO crawl_logs(started_at,status,site_results) VALUES (?,?,?)',
                 (when.isoformat(' '), status, raw))


def health(conn, sites):
    from notice_health import collection_health
    totals = collection_health(conn, sites, now=NOW)
    assert totals['total'] == sum(totals[k] for k in ('normal', 'stopped', 'partial', 'stale', 'untried'))
    return totals, {r['key']: r for r in totals['rows']}


def test_selective_runs_and_recovery(conn):
    sites = {'a': {'name': '경상북도'}, 'b': {}, 'c': {}, 'off': {'enabled': False}}
    record(conn, NOW - timedelta(hours=4), {'a': FAIL, 'b': OK, 'off': OK})
    record(conn, NOW - timedelta(hours=3), {'b': FAIL}, 'failed')
    record(conn, NOW - timedelta(hours=2), {'a': OK, 'other': OK}, 'partial')
    record(conn, NOW - timedelta(hours=1), {'b': FAIL})
    record(conn, NOW, {'a': FAIL}, 'running')
    conn.execute('PRAGMA query_only=ON')
    totals, rows = health(conn, sites)
    assert set(rows) == {'a', 'b', 'c'}
    assert (totals['normal'], totals['stopped'], totals['untried']) == (1, 1, 1)
    assert rows['a'] == dict(key='a', name='경상북도', state='ok', attempts=2, failures=1, streak=0,
                             last_at='2026-12-14 10:30:00', last_success='2026-12-14 10:30:00',
                             count=12, reason='')
    assert rows['b']['last_success'] == '2026-12-14 08:30:00'
    assert rows['b']['streak'] == rows['b']['failures'] == 2
    assert rows['b']['attempts'] == 3
    assert rows['c']['attempts'] == 0 and rows['c']['last_at'] is None


def test_window_stale_and_once_are_distinct(conn):
    sites = {k: {} for k in ['start', 'old', 'fresh', 'future']}
    record(conn, datetime(2026, 11, 15), {'start': OK})
    record(conn, datetime(2026, 11, 14, 23, 59, 59), {'old': FAIL})
    record(conn, NOW - timedelta(hours=72), {'fresh': OK})
    record(conn, NOW + timedelta(minutes=1), {'future': OK})
    totals, rows = health(conn, sites)
    assert totals['once'] == 2
    assert rows['old']['state'] == rows['future']['state'] == 'untried'
    assert rows['start']['state'] == 'stale' and rows['start']['failures'] == 0
    assert rows['fresh']['state'] == 'ok'


def test_page_error_shows_number_of_completed_pages_and_stopped_page(conn):
    record(conn, NOW, {'a': dict(OK, success=False, pages_read=2, errors=['목록 3쪽 반복'])})
    totals, rows = health(conn, {'a': {}})
    assert totals['partial'] == 1
    assert rows['a']['pages_read'] == 2 and '3쪽' in rows['a']['reason']
    assert '반복' in rows['a']['reason']


def test_errors_empty_partial_and_warning(conn):
    record(conn, NOW, {
        'empty': {'success': True, 'count': 0},
        'warning': {**OK, 'warning': '조회 한도 이전의 미확인 기간이 있습니다.'},
        'partial': {'success': False, 'count': 999,
                    'errors': ['https://example.com/?serviceKey=SECRET Read timed out']},
    })
    totals, rows = health(conn, {'empty': {}, 'warning': {}, 'partial': {}})
    assert totals['partial'] == 2 and totals['stopped'] == 1
    assert rows['empty']['state'] == 'failed'
    assert rows['partial']['count'] == 999 and '시간' in rows['partial']['reason']
    assert 'SECRET' not in str(totals)
    assert all(x['failures'] == x['streak'] == 1 and x['last_success'] is None for x in rows.values())


def test_malformed_and_user_stopped_logs_do_not_hide_last_result(conn):
    conn.row_factory = sqlite3.Row
    record(conn, NOW - timedelta(hours=1), {'a': OK})
    record(conn, NOW, {'a': {'success': False, 'count': 0, 'errors': ['사용자 강제 중지']},
                       'b': OK}, 'stopped')
    for malformed in ('{', '[]', None, {'a': None}, {'a': {}}, {'a': {'count': '오류', 'success': True}}):
        record(conn, NOW, malformed)
    totals, rows = health(conn, {'a': {}, 'b': {}})
    assert totals['normal'] == totals['once'] == 2
    assert rows['a']['attempts'] == rows['b']['attempts'] == 1
