from contextlib import redirect_stdout
from datetime import date
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

import requests

import award_db as db
import award_queries as queries
import award_store as store
from tests.award_fixtures import BASE, BIZ, MIXED, award, contract

START, END = date(2026, 12, 16), date(2026, 12, 22)
TODAY = date(2026, 12, 23)


def response(items, total=1, **extra):
    body = dict(items=items, totalCount=str(total), **extra)
    return Mock(status_code=200, **{'json.return_value': {
        'response': {'header': {'resultCode': '00'}, 'body': body}}})


class CollectorTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / 'awards.db'
        self.enterContext(patch.object(db, 'DB_PATH', self.path))
        self.enterContext(patch.object(store, '_service_key', return_value='dummy-credential'))
        self.get = self.enterContext(patch.object(store.requests, 'get'))
        self.sleep = self.enterContext(patch.object(store.time, 'sleep'))

    @patch.object(store, 'PAGE_SIZE', 1)
    def test_single_item_pages_and_repeated_window(self):
        self.get.side_effect = [response({'item': award()}, 2), response([award('N2')], 2)] * 2
        for expected in (2, 0):
            result = store.fetch_window('award', START, END)
            self.assertEqual((result['status'], result['rows_saved'], result['new_rows'], result['pages']),
                             ('done', 2, expected, 2))
        self.assertEqual(self.get.call_count, 4)
        self.assertEqual(self.sleep.call_count, 2)
        p = self.get.call_args.kwargs['params']
        self.assertEqual((p['inqryBgnDt'], p['inqryEndDt'], int(p['pageNo'])),
                         ('202612160000', '202612222359', 2))
        self.assertNotIn('bidNtceNm', p)
        with db.connect(self.path) as c:
            self.assertEqual(c.execute('select rows_saved from award_fetch_windows').fetchone()[0], 2)

    def test_empty_week_without_items_key_does_not_stop_the_run(self):
        # 실제 응답(2025-10-01~07 낙찰결과): body 에 items 키가 없고 totalCount 0
        empty = Mock(status_code=200, **{'json.return_value': {'response': {
            'header': {'resultCode': '00'}, 'body': {'numOfRows': 999, 'pageNo': 1, 'totalCount': 0}}}})
        old_start, old_end = date(2025, 10, 1), date(2025, 10, 7)
        self.get.side_effect = [empty, empty]
        first = store.fetch_window('award', old_start, old_end)
        self.assertEqual((first['status'], first['error']), ('partial', '7일간 0건, 확인 필요'))
        second = store.fetch_window('award', old_start, old_end)   # 다시 읽어도 같으면 확정
        self.assertEqual((second['status'], second['error']), ('done', None))

    @patch.object(store, 'PAGE_SIZE', 2)
    def test_old_window_with_same_shortfall_twice_is_settled_recent_one_is_not(self):
        short = lambda: [response([award('N1'), award('N2')], 3, pageNo=1), response([award('N2')], 3, pageNo=2)]
        old_start, old_end = date(2025, 11, 26), date(2025, 12, 2)
        self.get.side_effect = short() + short() + short() + short()
        self.assertEqual(store.fetch_window('award', old_start, old_end)['error'], 'drift')
        self.assertEqual(store.fetch_window('award', old_start, old_end)['status'], 'done')
        recent = date.today() - store.DAY
        for _ in range(2):
            self.assertEqual(store.fetch_window('award', recent - store.SPAN, recent)['error'], 'drift')

    def test_daily_covers_seven_complete_days_and_both_apis(self):
        self.get.side_effect = [response([award()]), response([contract()])]
        self.assertEqual([r['api'] for r in store.daily(today=TODAY)], ['award', 'contract'])
        p = self.get.call_args.kwargs['params']
        self.assertEqual((p['inqryBgnDate'], p['inqryEndDate']), ('20261216', '20261222'))
        self.assertNotIn('cntrctNm', p)
        self.sleep.assert_called_once_with(1.5)
        for start, end in [(date(2026, 12, 15), END), (END, START)]:
            with self.assertRaises(ValueError):
                store.fetch_window('contract', start, end)
        self.assertEqual(self.get.call_count, 2)

    @patch.object(store, 'PAGE_SIZE', 2)
    def test_growing_count_extends_contract_paging(self):
        self.get.side_effect = [
            response([contract('C1'), contract('C2')], 4, pageNo=1),
            response([contract('C3'), contract('C4')], 5, pageNo=2),
            response([contract('C5')], 5, pageNo=3),
        ]
        result = store.fetch_window('contract', START, END)
        self.assertEqual((result['status'], result['total_count'], result['rows_saved'],
                          result['new_rows'], result['pages']), ('done', 5, 5, 5, 3))
        with db.connect(self.path) as c:
            self.assertEqual(c.execute('SELECT count(*) FROM contracts').fetchone()[0], 5)

    def test_failed_retry_preserves_coverage_of_saved_window(self):
        self.get.side_effect = [response([contract()], 2), Mock(status_code=429)]
        self.assertEqual(store.fetch_window('contract', START, END)['error'], 'drift')
        self.assertEqual(store.fetch_window('contract', START, END)['rows_saved'], 0)
        with db.connect(self.path) as c:
            info = queries.coverage(c)['contract']
            self.assertEqual(info['ranges'], [['2026-12-16', '2026-12-22']])
            self.assertEqual(info['last_run']['rows_saved'], 0)

    def test_backfilled_windows_do_not_revert_or_duplicate_latest_contract(self):
        latest = contract('02', dcsnCntrctNo=BASE+'02', corpList=MIXED, rgstDt='20261217')
        self.get.side_effect = [
            response([latest]),
            response([contract('00', dcsnCntrctNo=BASE+'00', cntrctCnclsDate='20251217', rgstDt='20251217')]),
            response([contract('01', dcsnCntrctNo=BASE+'01', rgstDt='20261210')]),
            response([latest]),
        ]
        windows = [(START, END), (date(2025, 12, 16), date(2025, 12, 22)),
                   (date(2026, 12, 9), date(2026, 12, 15)), (START, END)]
        self.assertEqual([store.fetch_window('contract', *dates)['new_rows'] for dates in windows], [1, 1, 1, 0])
        with db.connect(self.path) as c:
            detail = queries.company(c, BIZ, 1, 10)
            self.assertEqual((detail['total'], detail['items'][0]['change_order'], detail['by_year'][0]['year']),
                             (1, 2, '2025'))
            self.assertEqual(queries.coverage(c)['contract']['ranges'],
                             [['2025-12-16', '2025-12-22'], ['2026-12-09', '2026-12-22']])

    @patch.object(store, 'PAGE_SIZE', 2)
    def test_shifted_rows_drift_then_retry_same_window_before_older_dates(self):
        a, b, c, d, e = [award(f'N{i}') for i in range(5)]
        self.get.side_effect = [
            response([a, b], 4), response([b, c], 5), response([d], 5),
            response([contract()]),
        ]
        first, other = store.daily(today=TODAY)
        self.assertEqual((first['status'], first['error'], first['total_count'], first['rows_saved'],
                          first['new_rows'], first['pages']), ('partial', 'drift', 5, 4, 4, 3))
        self.assertEqual(other['status'], 'done')
        self.get.side_effect = [
            response([e, a], 5, pageNo=1), response([b, c], 5, pageNo=2), response([d], 5, pageNo=3),
            response([award('older')]),
        ]
        with patch.object(store, 'MAX_CALLS', 4):
            retry, older = store.backfill(today=date(2026, 12, 24))
        self.assertEqual((retry['window_start'], retry['window_end'], retry['status'], retry['error'],
                          retry['rows_saved'], retry['new_rows']), ('2026-12-16', '2026-12-22', 'done', None, 5, 1))
        self.assertEqual(older['window_end'], '2026-12-15')
        with db.connect(self.path) as conn:
            pending = conn.execute("SELECT count(*) FROM award_fetch_windows WHERE status='partial'").fetchone()[0]
            self.assertEqual(pending, 0)

    @patch.object(store, 'PAGE_SIZE', 2)
    def test_shrinking_count_wrong_page_and_repeated_page_stop_entire_run(self):
        a, b, c, d = [award(f'N{i}') for i in range(4)]
        for second, reason in [(response([c, d], 4), 'totalCount'),
                               (response([c, d], 5, pageNo=1), '쪽 번호'),
                               (response([a, b], 6), '반복')]:
            with self.subTest(reason=reason):
                self.get.side_effect = [response([a, b], 5), second]
                result, = store.daily(today=TODAY)
                self.assertEqual((result['status'], result['rows_saved'], result['pages']), ('partial', 2, 1))
                self.assertIn(reason, result['error'])

    @patch.object(store, 'PAGE_SIZE', 2)
    def test_empty_page_or_short_final_page_records_drift_without_extra_request(self):
        for last, total in (([], 6), ('', 6), (None, 6), ([award('N3')], 4)):
            self.get.side_effect = [response([award(), award('N2')], total), response(last, total)]
            result = store.fetch_window('award', START, END)
            self.assertEqual((result['status'], result['error'], result['pages']), ('partial', 'drift', 2))

    def test_empty_week_and_bad_record_are_not_done(self):
        for pages in ([response([], 0)], [response([award(), {}], 2)], [response([award()], 0)]):
            self.get.side_effect = pages
            result = store.fetch_window('award', START, END)
            self.assertEqual(result['status'], 'partial')
            self.assertTrue(result['error'])
            with db.connect(self.path) as c:
                self.assertEqual(c.execute('select status from award_fetch_windows').fetchone()[0], 'partial')

    @patch.object(store, 'PAGE_SIZE', 2)
    def test_repeated_source_version_does_not_mask_missing_rows(self):
        for pages in ([response([award(), award()], 2)],
                      [response([award(), award('N2')], 4), response([award('N2'), award('N3')], 4)]):
            self.get.side_effect = pages
            result = store.fetch_window('award', START, END)
            self.assertEqual((result['status'], result['error']), ('partial', 'drift'))
        # 같은 계약의 변경분은 독립적인 원천 행이다.
        self.get.side_effect = [response([contract(), contract(chgDt='2026-12-23')], 2)]
        result = store.fetch_window('contract', START, END)
        self.assertEqual((result['status'], result['new_rows'], result['rows_saved']), ('done', 1, 2))

    def test_unparsed_contract_does_not_stop_page_or_keep_stale_children(self):
        with db.connect(self.path) as c:
            db.save(c, 'contract', contract())
        broken = contract(chgDt='2026-12-24', corpList=contract()['corpList'] + '[3^누락]')
        self.get.return_value = response([contract('before'), broken, contract('after')], 3)
        for new in (2, 0):
            r = store.fetch_window('contract', START, END)
            self.assertEqual((r['status'], r['rows_saved'], r['new_rows'], r['skipped_rows']), ('done', 3, new, 0))
        with db.connect(self.path) as c:
            db.save(c, 'contract', contract())  # 구버전으로 잘못 복구하지 않는다.
            for table in ('contract_parties', 'contract_demand_agencies'):
                self.assertEqual(c.execute(f"SELECT count(*) FROM {table} WHERE contract_no='C1'").fetchone()[0], 0)
                self.assertEqual(c.execute(f'SELECT count(*) FROM {table}').fetchone()[0], 4)
            report = queries.coverage(c)['contract']
            self.assertEqual((report['done'], report['unparsed_rows']), (1, 1))
            db.save(c, 'contract', contract(chgDt='2026-12-25'))
            self.assertEqual(queries.coverage(c)['contract']['unparsed_rows'], 0)
            self.assertEqual(c.execute('SELECT count(*) FROM contract_parties').fetchone()[0], 6)

    @patch.object(store, 'PAGE_SIZE', 100)
    def test_one_percent_unusable_items_are_counted_and_paging_continues(self):
        good = [contract(str(i)) for i in range(99)]
        for missing in ({}, contract('  '), contract(None), None, {'untyCntrctNo': 'no-title'},
                        contract('bad-title', cntrctNm={'unknown': True})):
            with self.subTest(item=missing):
                self.get.side_effect = [response([missing, *good], 101), response([contract('last')], 101)]
                r = store.fetch_window('contract', START, END)
                self.assertEqual((r['status'], r['pages'], r['rows_saved'], r['skipped_rows']),
                                 ('done', 2, 100, 1))
                with db.connect(self.path) as c:
                    self.assertEqual(c.execute('SELECT count(*) FROM contracts').fetchone()[0], 100)
                    self.assertEqual(queries.coverage(c)['contract']['last_run']['skipped_rows'], 1)

    def test_storage_failure_is_not_a_skippable_record(self):
        with db.connect(self.path) as c:
            c.execute("""CREATE TRIGGER simulate_error BEFORE INSERT ON contracts WHEN NEW.contract_no='90'
                         BEGIN SELECT RAISE(ABORT, 'private error'); END""")
        self.get.return_value = response([contract(str(i)) for i in range(100)], 100)
        r, = store._execute(lambda c: [('contract', START, END), ('award', START, END)])
        self.assertEqual((r['status'], r['pages'], r['skipped_rows']), ('partial', 0, 0))
        self.assertNotIn('private error', r['error'])
        with db.connect(self.path) as c:
            self.assertEqual(c.execute('SELECT count(*) FROM contracts').fetchone()[0], 0)

    @patch.object(store, 'PAGE_SIZE', 100)
    def test_over_one_percent_on_short_page_stops_run_and_retains_previous_page(self):
        first = [contract(str(i)) for i in range(100)]
        last = [contract(str(i)) for i in range(100, 198)] + [contract('')]
        self.get.side_effect = [response(first, 199), response(last, 199)]
        r, = store._execute(lambda c: [('contract', START, END), ('award', START, END)])
        self.assertEqual((r['status'], r['pages'], r['rows_saved'], r['skipped_rows']), ('partial', 1, 100, 1))
        self.assertIn('1%', r['error'])
        self.assertEqual(self.get.call_count, 2)
        with db.connect(self.path) as c:
            self.assertEqual(c.execute('SELECT count(*) FROM contracts').fetchone()[0], 100)
            self.assertEqual(queries.coverage(c)['contract']['last_run']['skipped_rows'], 1)

    @patch.object(store, 'PAGE_SIZE', 100)
    def test_skips_do_not_mask_duplicates_or_change_repeated_page_identity(self):
        first = [contract(str(i)) for i in range(99)] + [contract('', rgstDt='2026-12-16')]
        self.get.return_value = response(first[:-2] + [first[0], first[-1]], 100)
        r = store.fetch_window('contract', START, END)
        self.assertEqual((r['error'], r['rows_saved'], r['skipped_rows']), ('drift', 98, 1))
        self.get.side_effect = [response(first, 200), response(first[:-1] + [contract(None)], 200)]
        r = store.fetch_window('contract', START, END)
        self.assertIn('반복', r['error'])
        self.assertEqual((r['pages'], r['rows_saved']), (1, 99))

    def test_unsafe_error_details_are_never_recorded_and_stop_both_apis(self):
        for error, reason in [
            (Mock(status_code=429), '429'),
            (Mock(status_code=200, **{'json.return_value': {'nkoneps.com.response.ResponseError':
                 {'header': {'resultCode': '07', 'resultMsg': 'dummy-credential'}}}}), '07'),
            (Mock(status_code=200, **{'json.return_value': {'response': {'header': {'resultCode': '99'}}}}), '99'),
            (Mock(status_code=200, **{'json.side_effect': ValueError('dummy-credential')}), 'JSON'),
            (Mock(status_code=200, **{'json.return_value': {'unrecognized': 0}}), '형식'),
            (response({'other': []}, 0), '형식'),
            (response([{'bidNtceNo': 'N1', 'unexpected': 'new format'}]), '형식'),
        ]:
            self.get.reset_mock()
            self.get.return_value = error
            with self.assertLogs(store.log) as logs:
                results = store.daily(today=TODAY)
            self.assertEqual(self.get.call_count, 1)
            self.assertEqual(results[0]['status'], 'partial')
            self.assertIn(reason, results[0]['error'])
            self.assertNotIn('dummy-credential', str(logs.output) + str(results))

    def test_network_failures_do_not_retry_or_expose_url(self):
        self.get.side_effect = requests.Timeout('dummy-credential')
        with self.assertLogs(store.log) as logs:
            result = store.backfill(today=TODAY)
        self.assertEqual(self.get.call_count, 2)
        self.assertNotEqual(result[0]['window_start'], result[1]['window_start'])
        self.assertNotIn('dummy-credential', str(result) + str(logs.output))
        self.assertTrue(all(r['status'] == 'partial' for r in result))

    @patch.object(store, 'PAGE_SIZE', 1)
    def test_call_cap_in_middle_of_window_and_lock(self):
        self.get.return_value = response([award()], 2)
        with patch.object(store, 'MAX_CALLS', 1):
            result = store.daily(today=TODAY)
        self.assertEqual(self.get.call_count, 1)
        self.assertEqual((result[0]['rows_saved'], result[0]['status']), (1, 'partial'))
        self.assertIn('호출 상한', result[0]['error'])
        with store.run_lock():
            with self.assertRaises(store.Busy):
                store.daily(today=TODAY)
        self.assertEqual(self.get.call_count, 1)

    def test_backfill_awards_first_contract_budget_resume_and_gap(self):
        self.get.side_effect = lambda url, **kw: response([award() if 'Scsbid' in url else contract()])
        with patch.object(store, 'HISTORY_MONTHS', 1):
            first = store.backfill(max_windows=2, today=TODAY)
            self.assertEqual([r['api'] for r in first], ['award'] * 5 + ['contract'] * 2)
            self.assertEqual(first[0]['window_start'], '2026-12-16')
            self.assertEqual(first[1]['window_end'], '2026-12-15')
            self.assertEqual(first[4]['window_start'], '2026-11-23')
            with db.connect(self.path) as c:
                c.execute("update award_fetch_windows set status='partial' where api='award' and window_end='2026-12-15'")
            second = store.backfill(max_windows=1, today=TODAY)
            self.assertEqual([(r['api'], r['window_end']) for r in second],
                             [('award', '2026-12-15'), ('contract', '2026-12-08')])
            self.assertTrue(all(0 <= (date.fromisoformat(r['window_end']) -
                                      date.fromisoformat(r['window_start'])).days <= 6 for r in first + second))

    def test_default_night_covers_five_years_and_only_twenty_contract_windows(self):
        self.get.side_effect = lambda url, **kw: response([award() if 'Scsbid' in url else contract()])
        first = store.backfill(today=TODAY)
        self.assertEqual([r['api'] for r in first], ['award'] * 261 + ['contract'] * 20)
        self.assertEqual(first[260]['window_start'], '2021-12-23')
        self.assertEqual(first[261]['window_end'], '2026-12-22')
        following = store.backfill(max_windows=1, today=date(2026, 12, 24))
        self.assertEqual([(r['api'], r['window_end']) for r in following], [('contract', '2026-08-04')])

    def test_dry_run_keeps_ledger_and_data_out_of_the_real_db(self):
        self.get.return_value = response([award()])
        out = StringIO()
        with redirect_stdout(out):
            code = store.main(['--api', 'award', '--start', '20261216', '--end', '20261222'])
        self.assertEqual(code, 0)
        self.assertIn('done', out.getvalue())
        self.assertNotIn('dummy-credential', out.getvalue())
        self.assertFalse(self.path.exists())
        self.assertEqual(self.get.call_count, 1)

    def test_settlement_needs_two_complete_reads_with_the_same_source_identities(self):
        end = date.today() - 31 * store.DAY
        counts = []
        for rows in (['A', 'B', 'B'], ['A', 'C', 'C'], ['A', 'C', 'C'], ['A', 'C', 'C']):
            self.get.return_value = response([award(k) for k in rows], 3)
            counts.append(store.fetch_window('award', end - store.SPAN, end)['status'])
        self.assertEqual(counts, ['partial', 'partial', 'done', 'done'])
        with db.connect(self.path) as c:
            self.assertEqual(queries.coverage(c)['award']['settled_short'], 1)
        self.get.return_value = response([award(k) for k in 'ABC'], 3)
        store.fetch_window('award', end - store.SPAN, end)
        with db.connect(self.path) as c:
            self.assertEqual(queries.coverage(c)['award']['settled_short'], 0)

    def test_old_truncated_or_empty_positive_pages_never_settle(self):
        end = date.today() - 31 * store.DAY
        for items in ([], [award()]):
            self.get.return_value = response(items, 2)
            for _ in range(2):
                result = store.fetch_window('award', end - store.SPAN, end)
                self.assertEqual((result['status'], result['error']), ('partial', 'drift'))

    def test_missing_items_is_only_valid_for_zero_on_the_requested_page(self):
        for total, page, reason in [(1, 1, '항목 형식'), (0, 2, '쪽 번호')]:
            reply = response([], total, pageNo=page)
            del reply.json()['response']['body']['items']
            with self.assertRaisesRegex(store.StopRun, reason):
                store._decode(reply, 1)

    def test_zero_cannot_override_saved_rows_and_30_days_is_still_recent(self):
        end = date.today() - 31 * store.DAY
        self.get.side_effect = [response([award()])] + [response([], 0)] * 4
        store.fetch_window('award', end - store.SPAN, end)
        for last in (end, end + store.DAY):
            for _ in range(2):
                self.assertEqual(store.fetch_window('award', last - store.SPAN, last)['status'], 'partial')
