"""격리한 SQLite에서 정기 회차, 수집 안내와 신규 저장 통계를 검증한다."""
from datetime import datetime, timedelta
import json
import sqlite3
import unittest
from unittest.mock import patch

import notice_health as health


class LogTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 23, 14, 0, 0)
        self.c = sqlite3.connect(':memory:')
        self.addCleanup(self.c.close)
        self.c.executescript("""
            CREATE TABLE crawl_logs(id INTEGER PRIMARY KEY, started_at, status, site_results);
            CREATE TABLE tenders(source_site,created_at);
        """)

    def run_row(self, stamp, state='running'):
        return self.c.execute('INSERT INTO crawl_logs(started_at,status) VALUES (?,?)',
                              (stamp, state)).lastrowid

    def test_late_batch_manual_run_and_older_interruption_are_distinct(self):
        self.c.execute('CREATE TABLE digest_batches(day,slot,crawl_id)')
        self.run_row('2026-12-22 23:59:00')
        self.run_row('2026-12-23 09:00:02')
        self.run_row('2026-12-23 11:30:00', 'completed')
        key = self.run_row('2026-12-23 13:25:00', 'partial')
        self.c.execute("INSERT INTO digest_batches VALUES ('2026-12-23','13:00',?)", (key,))
        self.c.execute('PRAGMA query_only=ON')
        report = health.run_summary(self.c, ['09:00', '13:00', '15:00'], self.now)
        self.assertEqual([s['status'] for s in report['slots']], ['interrupted', 'partial', 'planned'])
        self.assertEqual((report['ran'], report['finished'], report['last']['minutes_ago']), (2, 1, 35))
        self.assertEqual(len(report['interrupted']), 2)
        self.assertEqual(self.c.execute("SELECT count(*) FROM crawl_logs WHERE status='running'").fetchone()[0], 2)

    def test_overdue_and_exact_hour_boundary_and_no_history(self):
        slots = ['13:00','09:00','09:00','bad']
        empty = health.run_summary(self.c, slots, self.now)
        self.assertIsNone(empty['last'])
        self.assertEqual([s['status'] for s in empty['slots']], ['overdue', 'overdue'])
        self.run_row('2026-12-23 10:30:00', 'completed')
        self.run_row('2026-12-23 13:00:00')
        report = health.run_summary(self.c, slots, self.now)
        self.assertEqual([s['status'] for s in report['slots']], ['overdue', 'running'])
        self.assertEqual(report['ran'], 1)
        self.assertEqual(report['interrupted'], [])
        self.assertTrue(report['slots'][1]['estimated'])
        self.assertEqual(health.run_summary(self.c, slots, self.now+timedelta(seconds=1))['last']['status'],
                         'interrupted')

    def test_scheduled_completion_wins_over_manual_and_never_reused(self):
        self.c.execute('CREATE TABLE digest_batches(day,slot,crawl_id)')
        self.run_row('2026-12-23 09:00:09','completed')
        self.run_row('2026-12-23 13:01:00','completed')
        self.c.execute("INSERT INTO digest_batches VALUES ('2026-12-23','09:00',2)")
        report = health.run_summary(self.c, ['09:00','13:00'], self.now)
        self.assertEqual([s['status'] for s in report['slots']], ['completed','overdue'])

    def test_guidance_raw_details_and_no_secret_in_latest_source(self):
        cases = [('목록 1쪽 판독 중단 (TypeError)', '구조'),
                 ('요청 실패 (ConnectionError)', '응답'),
                 ('선택자 불일치 가능 (item: table.tablelist tbody tr)', '구조'),
                 ('Stacktrace: chromedriver!GetHandleVerifier [0x7ff6]', '브라우저'),
                 ('상한 도달', '이전 공고'), ('<script>secret</script>', '확인'),
                 ('HTTP 429', '한도'), ('목록 2쪽 반복', '2쪽')]
        for raw, expected in cases:
            msg = health.collection_reason(raw, 0)
            self.assertIn(expected, msg)
            self.assertIn(' · ', msg)
            self.assertNotIn(raw, msg)
        raw = 'https://site.invalid/path?serviceKey=SECRET Read timed out'
        results = {'key': dict(success=False,count=2,errors=[raw])}
        self.c.execute("INSERT INTO crawl_logs VALUES(1,?,'partial',?)", (str(self.now),json.dumps(results)))
        row, = health.collection_health(self.c, {'key': {}}, self.now)['rows']
        self.assertIn('시간', row['reason'])
        self.assertIn('timed out', row['detail'])
        self.assertNotIn('SECRET', str(row))
        log = health.display_log(dict(started_at='2026-12-23T09:00:00', status='running',
                                      site_results=results, error_message='browser dump'), self.now)
        self.assertEqual(log['status'], 'interrupted')
        self.assertEqual(log['site_results']['key']['reason'], row['reason'])
        self.assertNotIn('SECRET', str(log))
        self.assertNotIn('browser dump', log['reason'])

    def test_legacy_error_details_do_not_leak_and_retry_uses_unredacted_status(self):
        errors = ['{"serviceKey":"SECRET"}', "{'Authorization': 'Bearer SECRET'}", 'token=SECRET HTTP 429']
        report = health.display_log(dict(started_at=str(self.now),status='partial',
            site_results={'a':dict(success=False,count=0,errors=errors), 'b':None}), self.now)
        self.assertNotIn('SECRET', str(report))
        self.assertFalse(report['site_results']['a']['retry'])
        self.assertNotIn('b', report['site_results'])

    def test_storage_korean_midnight_cache_and_single_group_query(self):
        self.c.executemany('INSERT INTO tenders VALUES(?,?)', [
            ('서울', '2026-12-16 14:59:59'), ('서울', '2026-12-16 15:00:00'),
            ('서울', '2026-12-22 15:01:00'), ('old', '2026-12-15 20:00:00')])
        cache = health.StorageStats()
        trace = []
        self.c.set_trace_callback(trace.append)
        with patch('notice_health.monotonic', side_effect=[10, 10, 69, 71, 71, 72, 72]):
            stats = cache.get(self.c, self.now.date())
            self.assertEqual(stats['서울'], dict(last_new='2026-12-23', new_7d=2, days_without_new=0))
            self.assertEqual(stats['old']['days_without_new'], 7)
            self.assertIs(cache.get(self.c, self.now.date()), stats)
            self.assertEqual(sum('GROUP BY' in s for s in trace), 1)
            self.assertIsNot(cache.get(self.c, self.now.date()), stats)
            self.assertEqual(cache.get(self.c, self.now.date()+timedelta(days=1))['서울']['new_7d'], 1)
            self.assertEqual(sum('GROUP BY' in s for s in trace), 3)


def test_overview_is_admin_only_uses_scheduler_and_leaves_original_row(app, client, login, make_user, make_tender):
    from types import SimpleNamespace
    from database import db, CrawlLog
    from routes.filters import bp
    app.register_blueprint(bp)
    app.crawler_scheduler = SimpleNamespace(_get_crawl_times=lambda: ['07:30', '11:45'])
    url = '/api/logs?overview=1'
    assert client.get(url).status_code == 401
    login(make_user())
    assert client.get(url).status_code == 403
    login(make_user('admin'))
    make_tender(source_site='기관', created_at=datetime(2026, 12, 22, 15, 15))
    now = datetime(2026, 12, 23, 12, 0)
    log = CrawlLog(started_at=now.replace(hour=7, minute=30), status='running')
    db.session.add(log)
    db.session.commit()
    with patch('routes.filters.datetime') as clock:
        clock.now.return_value = now
        response = client.get(url).get_json()
    assert response['storage']['기관']['last_new'] == '2026-12-23'
    assert [s['time'] for s in response['today']['slots']] == ['07:30','11:45']
    assert response['logs'][0]['status'] == 'interrupted'
    db.session.expire_all()
    assert log.status == 'running' and client.get('/api/logs').get_json()[0]['status'] == 'running'
