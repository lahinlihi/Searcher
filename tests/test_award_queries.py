import unittest
from itertools import permutations
from tempfile import TemporaryDirectory
from pathlib import Path

import award_db as db
import award_queries as queries
from tests.award_fixtures import BASE, BIZ, CORP, DEMAND, AGENCY, MIXED, PARTNER, URL, award, contract


class QueryTests(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(TemporaryDirectory())
        self.c = self.enterContext(db.connect(Path(tmp) / 'awards.db'))
        db.save(self.c, 'contract', contract())
        db.save(self.c, 'contract', contract(
            'C2', cntrctCnclsDate='20251101', totCntrctAmt='2000',
            corpList=CORP.replace('(주)부린', '옛 상호') * 2,
            dminsttList=DEMAND * 2, cntrctDtlInfoUrl='javascript:alert(1)'))
        db.save(self.c, 'award', award())
        db.save(self.c, 'award', award('N2', bidwinnrNm='낙찰만', bidwinnrBizno='1234567891'))

    def test_search_old_alias_returns_whole_company_including_new_name(self):
        for term in ('옛 상호', '부린', '108-81-97749', '주식회사'):
            result = queries.companies(self.c, term, 1, 10)
            self.assertEqual(result['total'], 1)
            row = result['items'][0]
            self.assertEqual((row['bizno'], row['name'], row['contract_count'], row['total_amount'],
                              row['last_contract_date']), (BIZ, '(주)부린', 2, 1920, '2026-12-16'))
        self.assertEqual(queries.companies(self.c, '낙찰만', 1, 10)['items'][0]['contract_count'], 0)
        self.assertEqual(queries.companies(self.c, '123-45', 2, 1)['items'][0]['name'], '낙찰만')
        self.assertEqual(queries.companies(self.c, '%', 1, 10)['total'], 0)

    def test_paging_summary_links_and_separate_awards(self):
        result = queries.company(self.c, BIZ, 1, 1)
        self.assertEqual((result['total'], result['summary']['contract_count']), (3, 2))
        self.assertEqual(result['summary']['total_amount'], 1920)
        self.assertEqual([(x['year'], x['amount']) for x in result['by_year']], [('2026', 720), ('2025', 1200)])
        self.assertEqual(result['top_agencies'][0], {'name': AGENCY, 'count': 3})
        self.assertEqual(result['top_classifications'], [{'name': '관측', 'count': 2}])
        first = result['items'][0]
        self.assertEqual((first['amount'], first['share'], first['joint_flag'], first['detail_url']), (1200, 60, 'Y', URL))
        self.assertIn('서울시', first['agency'])
        self.assertEqual(queries.company(self.c, BIZ, 2, 1)['items'][0]['kind'], 'award')
        self.assertFalse(queries.company(self.c, BIZ, 3, 1)['items'][0]['detail_url'])
        self.assertEqual(queries.company(self.c, BIZ, 4, 1)['items'], [])

    def test_nonpositive_total_uses_term_and_joint_zero_and_missing_are_unknown(self):
        for no, total, share in [('C3', '-10', ''), ('C4', None, '0'), ('C5', '800', '12.5')]:
            db.save(self.c, 'contract', contract(no, totCntrctAmt=total, thtmCntrctAmt='300',
                                                 corpList=CORP.replace('^60^', f'^{share}^')))
        detail = queries.company(self.c, BIZ, 1, 10)
        self.assertEqual({x['ref']: x['amount'] for x in detail['items'] if x['kind'] == 'contract'},
                         {'C1': 1200, 'C2': 2000, 'C3': 300, 'C4': 300, 'C5': 800})
        self.assertEqual(detail['by_year'][0]['amount'], 820)
        agency = queries.agency(self.c, '1482034', '', 1, 20)
        for summary in (detail['summary'], agency['companies'][0], queries.companies(self.c, BIZ, 1, 10)['items'][0]):
            self.assertEqual((summary['total_amount'], summary['unknown_count'], summary['unknown_amount']),
                             (2020, 2, 600))
        self.assertEqual(detail['by_year'][0]['unknown_amount'], 600)

    def test_agency_filters_by_demand_and_does_not_join_unknown_companies(self):
        for no in ('C3', 'C4'):
            db.save(self.c, 'contract', contract(no, corpList=CORP.replace(BIZ, '')))
        for code, name in [('1482034', ''), ('', AGENCY)]:
            result = queries.agency(self.c, code, name, 1, 20)
            # 번호 두 곳과 번호 미상 두 건, 계약 없이 낙찰만 있는 N2도 같은 수요기관이다.
            self.assertEqual(len(result['companies']), 5)
            self.assertEqual(result['total'], 6)
            self.assertEqual(sum(not x['bizno'] for x in result['companies']), 2)
            self.assertEqual(result['companies'][-1]['name'], '낙찰만')
            self.assertEqual(result['companies'][0]['total_amount'], 1920)
            self.assertEqual(result['companies'][0]['award_count'], 1)
        self.assertEqual(queries.agency(self.c, 'K1', '', 1, 10)['total'], 0)
        self.assertEqual(queries.companies(self.c, '부린', 1, 20)['total'], 3)

    def test_masked_biznos_do_not_group_unrelated_companies(self):
        for no in ('C3', 'C4'):
            db.save(self.c, 'contract', contract(no, corpList=CORP.replace(BIZ, '**********')))
        result = queries.companies(self.c, '부린', 1, 20)
        self.assertEqual([x['bizno'] for x in result['items']], [BIZ, '', ''])

    def test_coverage_includes_saved_partial_not_empty_windows_and_preserves_gaps(self):
        for begin, end, status, error in [
                ('01', '07', 'done', None), ('07', '13', 'done', None),
                ('14', '20', 'partial', 'HTTP 429'), ('21', '27', 'partial', 'drift'),
                ('28', '31', 'done', None)]:
            self.c.execute("""INSERT INTO award_fetch_windows
                         (api,window_start,window_end,status,error,started_at,rows_saved)
                         VALUES ('award',?,?,?,?,?,?)""",
                         ('2026-12-' + begin, '2026-12-' + end, status, error, begin,
                          0 if begin in ('14', '28') else 1))
        data = queries.coverage(self.c)
        self.assertEqual(data['award']['ranges'], [['2026-12-01', '2026-12-13'], ['2026-12-21', '2026-12-27']])
        self.assertEqual(data['award']['last_error'], 'drift')
        self.assertEqual(data['award']['done'], 3)
        self.assertEqual(data['award']['partial'], 2)
        self.assertEqual(data['contract']['ranges'], [])
        self.assertTrue(data['contract']['has_data'])


class LogicalContractTests(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(TemporaryDirectory())
        self.c = self.enterContext(db.connect(Path(tmp) / 'history.db'))

    def test_name_candidates_are_distinct_and_old_only_names_do_not_leak(self):
        for i in range(20):
            db.save(self.c, 'contract', contract(str(i), dcsnCntrctNo=BASE+f'{i:02d}'))
        self.assertEqual(self.c.execute('SELECT count(*) FROM award_search_names').fetchone()[0], 4)
        db.save(self.c, 'award', award(bidwinnrNm='Old winner', dminsttNm='Old office'))
        db.save(self.c, 'award', award(bidwinnrNm='New winner', dminsttNm='New office', rgstDt='20261223'))
        self.assertEqual(queries.companies(self.c, 'old', 1, 20)['total'], 0)
        self.assertEqual(queries.agencies(self.c, 'old', 1, 20)['total'], 0)
        self.assertEqual(queries.companies(self.c, 'NEW', 1, 20)['total'], 1)
        self.assertEqual(queries.agencies(self.c, 'NEW', 1, 20)['items'], [{'name':'New office', 'contract_count':0, 'award_count':1}])

    def test_all_window_orders_and_later_registration_only_count_current_parties(self):
        for order in permutations(('00', '01', '02')):
            with self.subTest(order=order):
                self.c.execute('DELETE FROM contracts')
                for version in order:
                    with self.c:
                        db.save(self.c, 'contract', contract(
                            version, dcsnCntrctNo=BASE+version,
                            cntrctCnclsDate={'00':'20241231', '01':'20230101', '02':'20261216'}[version],
                            rgstDt='2026-12-17 20:58', totCntrctAmt='111',
                            corpList=CORP.replace(BIZ, '1000000000').replace('부린', '이전업체'),
                            dminsttList=DEMAND.replace(AGENCY, '이전기관'), pubPrcrmntClsfcNm='이전분류'))
                # 같은 02차 재등록, 더 늦게 접수된 00차는 현재 버전을 대체하지 않는다.
                db.save(self.c, 'contract', contract('latest', dcsnCntrctNo=BASE+'02',
                        rgstDt='2026-12-21 13:10', totCntrctAmt='3800000000', corpList=MIXED))
                db.save(self.c, 'contract', contract('late00', dcsnCntrctNo=BASE+'00',
                        rgstDt='2026-12-22', cntrctCnclsDate='20251230'))
                self.assertEqual(self.c.execute('SELECT count(*) FROM contracts').fetchone()[0], 5)
                detail = queries.company(self.c, BIZ, 1, 10)
                self.assertEqual(detail['total'], 1)
                self.assertEqual(detail['summary']['total_amount'], 2056940000)
                self.assertEqual(detail['by_year'][0]['year'], '2024')
                self.assertEqual(detail['top_classifications'], [{'name':'관측','count':1}])
                self.assertEqual(detail['top_agencies'][0]['count'], 1)
                self.assertEqual(queries.companies(self.c, '이전업체', 1, 10)['total'], 0)
                self.assertEqual(queries.agency(self.c, '', '이전기관', 1, 10)['total'], 0)
                row, = detail['items']
                self.assertEqual((row['ref'], row['base_no'], row['change_order'], row['share']),
                                 ('latest', BASE, 2, 54.13))
                agency = queries.agency(self.c, '', AGENCY, 1, 10)
                self.assertEqual((agency['total'], agency['company_total']), (1, 4))
                self.assertEqual([p['share'] for p in agency['items'][0]['parties']], [54.13, 11, None, 34.87])
                unknown = next(x for x in agency['companies'] if x['bizno']=='3333333333')
                self.assertEqual((unknown['unknown_count'], unknown['unknown_amount']), (1, 3800000000))
                self.assertIsNone(unknown['total_amount'])

    def test_no_original_then_original_and_duplicate_order_zero(self):
        for no, order, day in [('2','02','20261216'), ('1','01','20250501')]:
            db.save(self.c, 'contract', contract(no, dcsnCntrctNo=BASE+order, cntrctCnclsDate=day))
        self.assertEqual(queries.company(self.c, BIZ, 1, 10)['by_year'][0]['year'], '2025')
        for no, stamp in [('second','20261221131000'), ('first','20261217205800')]:
            db.save(self.c, 'contract', contract(no, dcsnCntrctNo='R26TA0255919200', rgstDt=stamp))
        self.assertEqual([r['ref'] for r in queries.company(self.c, BIZ, 1, 10)['items']], ['second','2'])

    def test_single_and_round_once_per_summary_and_year(self):
        for i, share in enumerate(('0', '', '25')):
            db.save(self.c, 'contract', contract(str(i), corpList=CORP.replace('공동', '단독').replace('^60^', f'^{share}^')))
        for i in ('A','B'):
            db.save(self.c, 'contract', contract(i, totCntrctAmt='101', corpList=CORP.replace('60', '25')))
        detail = queries.company(self.c, BIZ, 1, 10)
        self.assertEqual(detail['summary']['total_amount'], 3651)
        self.assertIsInstance(detail['summary']['total_amount'], int)
        self.assertEqual(detail['by_year'][0]['amount'], 3651)
        self.assertEqual(detail['summary']['unknown_count'], 0)
        self.assertEqual([r['share'] for r in detail['items'] if r['participation']=='단독'], [100]*3)

    def test_exact_half_won_and_unknown_contract_without_amount(self):
        db.save(self.c, 'contract', contract('known', totCntrctAmt='3800005000', corpList=MIXED))
        db.save(self.c, 'contract', contract('missing', totCntrctAmt='', thtmCntrctAmt='',
                corpList=CORP.replace(BIZ, '4444444444').replace('^60^', '^0^')))
        db.save(self.c, 'award', award(bidwinnrBizno='4444444444'))
        info = queries.company(self.c, '4444444444', 1, 10)
        # 3,800,005,000 × 34.87% = 1,325,061,743.50
        self.assertEqual(info['summary']['total_amount'], 1325061744)
        self.assertEqual(info['by_year'][0]['amount'], 1325061744)
        self.assertEqual(info['summary']['unknown_count'], 1)
        self.assertIsNone(info['summary']['unknown_amount'])
        self.assertIsNone(info['by_year'][0]['unknown_amount'])

    def test_agency_search_and_independent_pages_preserve_names_with_commas(self):
        name = '서울시 [본청], 별관'
        db.save(self.c, 'contract', contract('old', dcsnCntrctNo=BASE+'00'))
        db.save(self.c, 'contract', contract('new', dcsnCntrctNo=BASE+'01', corpList=MIXED,
                                           dminsttList=DEMAND.replace(AGENCY, name)*2))
        self.assertEqual(queries.agencies(self.c, '한강', 1, 10)['total'], 0)
        self.assertEqual(queries.agencies(self.c, '  ', 1, 10)['total'], 0)
        self.assertEqual(queries.agencies(self.c, '서울', 1, 10)['items'][0]['name'], name)
        result = queries.agency(self.c, '', name, 1, 1, company_page=4)
        self.assertEqual(result['items'][0]['agencies'], [name])
        self.assertEqual((result['total'], result['company_total'], len(result['companies'])), (1, 4, 1))
        self.assertEqual(result['companies'][0]['bizno'], '1234567890')

    def test_only_latest_positive_share_for_same_number_and_base_is_used(self):
        for ver, share in [('02', '0'), ('01', '60'), ('00', '20')]:
            db.save(self.c, 'contract', contract(ver, dcsnCntrctNo=BASE + ver,
                    corpList=CORP.replace('^60^', f'^{share}^') + PARTNER.replace('^40^', '^^')))
        db.save(self.c, 'contract', contract('other', corpList=PARTNER, dminsttList=''))
        result = queries.company(self.c, BIZ, 1, 10)
        self.assertEqual(result['summary']['total_amount'], 720)
        self.assertEqual(result['by_year'][0]['amount'], 720)
        self.assertEqual(queries.companies(self.c, BIZ, 1, 10)['items'][0]['total_amount'], 720)
        row, = result['items']
        self.assertEqual((row['share'], row['share_inferred']), (60, True))
        self.assertEqual([(p['name'], p['bizno']) for p in row['partners']], [('동료사', '1234567890')])
        result = queries.agency(self.c, '', AGENCY, 1, 20)
        self.assertEqual([(p['share'], p['share_inferred']) for p in result['items'][0]['parties']],
                         [(60, True), (None, False)])
        self.assertEqual([p['bizno'] for p in result['companies']], ['1234567890', BIZ])
        self.assertEqual(result['companies'][1]['total_amount'], 720)
        db.save(self.c, 'contract', contract('03', dcsnCntrctNo=BASE+'03',
                corpList=CORP.replace('^60^', '^15^') + PARTNER))
        row, = queries.company(self.c, BIZ, 1, 1)['items']
        self.assertEqual((row['share'], row['share_inferred']), (15, False))

    def test_zero_share_without_bizno_cannot_match_prior_unnumbered_party(self):
        for ver, share in [('00', '60'), ('01', '0')]:
            db.save(self.c, 'contract', contract(ver, dcsnCntrctNo=BASE+ver,
                    corpList=CORP.replace(BIZ, '').replace('^60^', f'^{share}^')))
        result = queries.agency(self.c, '', AGENCY, 1, 20)
        self.assertIsNone(result['items'][0]['parties'][0]['share'])
        self.assertEqual(result['companies'][0]['unknown_amount'], 1200)

    def test_agency_search_exact_prefix_counts_replacements_and_filtered_matches(self):
        for name, count in [('서울', 1), ('서울가', 1), ('서울나', 2), ('가서울', 3)]:
            for i in range(count):
                db.save(self.c, 'contract', contract(name + str(i), dminsttList=DEMAND.replace(AGENCY, name)*2,
                        totCntrctAmt='500000000' if i else '100000000'))
        db.save(self.c, 'award', award(dminsttNm='서울다', fnlSucsfDate='20250101'))

        def names(**filters):
            return [(r['name'], r['contract_count']) for r in
                    queries.agencies(self.c, '서울', 1, 10, **filters)['items']]
        self.assertEqual(names(), [('가서울',3), ('서울나',2), ('서울',1), ('서울가',1), ('서울다',0)])
        self.assertEqual(names(year=2025), [('서울다', 0)])
        self.assertEqual(names(min_amount=5), [('가서울',2), ('서울나',1)])
        db.save(self.c, 'contract', contract('서울0', chgDt='20261223', dminsttList=''))
        self.assertNotIn(('서울', 1), names())
        db.save(self.c, 'award', award(dminsttNm='새 기관', rgstDt='20261224'))
        self.assertNotIn(('서울다', 0), names())

    def test_multi_winner_is_notice_specific_across_pages_and_excludes_same_winner(self):
        db.save(self.c, 'award', award(bidClsfcNo='1'))
        db.save(self.c, 'award', award(bidClsfcNo='2', bidwinnrNm='같은 번호'))
        db.save(self.c, 'award', award('N2', bidwinnrBizno='777'))
        self.assertFalse(queries.company(self.c, BIZ, 1, 1)['items'][0]['multi_winner'])
        db.save(self.c, 'award', award(bidClsfcNo='3', bidwinnrBizno='999', bidwinnrNm='다른 업체'))
        for page in (1, 2):
            self.assertTrue(queries.company(self.c, BIZ, page, 1)['items'][0]['multi_winner'])
        data = queries.agency(self.c, '', AGENCY, 1, 20)
        self.assertEqual(sum(r['multi_winner'] for r in data['items']), 3)
        self.assertEqual(queries.company(self.c, '999', 1, 1)['top_agencies'], [{'name':AGENCY, 'count':1}])

    def test_agency_summary_and_filters_use_full_amount_and_displayed_event_date(self):
        db.save(self.c, 'contract', contract('0', dcsnCntrctNo=BASE+'00', cntrctCnclsDate='20241202'))
        db.save(self.c, 'contract', contract('1', dcsnCntrctNo=BASE+'01', totCntrctAmt='500000000'))
        db.save(self.c, 'contract', contract('2', totCntrctAmt='499999999', cntrctCnclsDate='20250101'))
        db.save(self.c, 'award', award(sucsfbidAmt='800000000', fnlSucsfDate='', rlOpengDt='20261223'))
        filters = dict(year=2026, min_amount=5)
        result = queries.agency(self.c, '1482034', '', 1, 1, **filters)
        self.assertEqual(result['summary'], dict(contract_count=1, award_count=1, total_amount=500000000,
                                                award_amount=800000000,
                                                start_date='2026-12-16', end_date='2026-12-23',
                                                contract_start='2026-12-16', contract_end='2026-12-16',
                                                award_start='2026-12-23', award_end='2026-12-23'))
        self.assertEqual((result['total'], result['company_total']), (1, 2))
        self.assertEqual(result['companies'][0]['total_amount'], 300000000)
        self.assertEqual(queries.companies(self.c, BIZ, 1, 10, **filters)['items'][0]['contract_count'], 1)
        detail = queries.company(self.c, BIZ, 1, 10, **filters)
        self.assertEqual([r['ref'] for r in detail['items']], ['1'])
        self.assertEqual(detail['items'][0]['award']['notice_no'], 'N1')
        self.assertEqual(detail['summary']['award_count'], 1)
        self.assertEqual(detail['by_year'][0]['year'], '2024')
        self.assertEqual(queries.company(self.c, BIZ, 1, 10, min_amount=10)['total'], 0)
        self.assertEqual(queries.agency(self.c, '', AGENCY, 1, 10, year=2024)['total'], 0)

    def test_event_ranges_skip_blanks_and_shrink_on_replacement(self):
        db.save(self.c, 'contract', contract(cntrctCnclsDate=''))
        db.save(self.c, 'contract', contract('2', cntrctCnclsDate='20251230'))
        db.save(self.c, 'award', award(fnlSucsfDate='20261223'))
        db.save(self.c, 'award', award('N2', fnlSucsfDate='', rlOpengDt='20261202'))
        self.assertEqual(queries.event_ranges(self.c), {'award': ('2026-12-02', '2026-12-23'),
                                                        'contract': ('2025-12-30', '2025-12-30')})
        db.save(self.c, 'award', award(fnlSucsfDate='20261208', rgstDt='20261224'))
        self.assertEqual(queries.event_ranges(self.c)['award'][1], '2026-12-08')

    def test_admin_counts_legacy_short_windows_separately_from_skips_and_failures(self):
        db.save(self.c, 'award', award(fnlSucsfDate='20261223'))
        for day, status, total, saved, skipped in [('01', 'done', 3, 2, 0), ('08', 'partial', 2, 1, 0),
                                                   ('15', 'done', 100, 99, 1), ('22', 'done', 0, 0, 0)]:
            stamp = '2026-12-' + day
            self.c.execute("""INSERT INTO award_fetch_windows
                (api,window_start,window_end,status,total_count,rows_saved,skipped_rows)
                VALUES ('award',?,?,?,?,?,?)""", (stamp, stamp, status, total, saved, skipped))
        report = queries.coverage(self.c)['award']
        self.assertEqual((report['settled_short'], report['done'], report['partial']), (1, 3, 1))
        self.assertNotIn('settlement_key', report['last_run'])
        self.assertEqual(report['event_range'], ('2026-12-23', '2026-12-23'))

    def test_filtered_counts_use_same_thresholds_as_details_and_rollback_with_source(self):
        for i, amount in enumerate([None, 99999999, 100000000, 500000000, 1000000000, 5000000000]):
            db.save(self.c, 'contract', contract(str(i), totCntrctAmt=amount, thtmCntrctAmt=''))
        self.c.commit()
        for minimum, count in [(0, 6), (1, 4), (5, 3), (10, 2), (50, 1)]:
            filters = dict(year=2026, min_amount=minimum)
            match, = queries.agencies(self.c, '한강', 1, 1, **filters)['items']
            self.assertEqual(match['contract_count'], count)
            self.assertEqual(queries.agency(self.c, '', AGENCY, 1, 10, **filters)['total'], count)
            self.assertEqual(queries.company(self.c, BIZ, 1, 10, **filters)['total'], count)
        db.save(self.c, 'contract', contract('5', chgDt='20261225', dminsttList=''))
        self.c.rollback()
        self.assertEqual(queries.agencies(self.c, '한강', 1, 1, min_amount=50)['items'][0]['contract_count'], 1)

    def test_search_does_not_reread_contracts_or_drop_secondary_aliases(self):
        import sqlite3
        db.save(self.c, 'contract', contract('original', dcsnCntrctNo=BASE+'00'))
        db.save(self.c, 'contract', contract('latest', dcsnCntrctNo=BASE+'01',
                corpList=CORP.replace('^60^', '^0^') + CORP.replace('부린', '다른역할')))
        self.c.commit()
        reads = set()

        def trace(action, table, *args):
            if action == sqlite3.SQLITE_READ:
                reads.add(table)
            return sqlite3.SQLITE_OK

        self.c.set_authorizer(trace)
        row, = queries.companies(self.c, '다른역할', 1, 20)['items']
        self.assertEqual((row['name'], row['contract_count'], row['total_amount']), ('(주)부린', 1, 720))
        self.assertFalse({'contracts', 'contract_parties'} & reads, reads)
        self.c.set_authorizer(None)
        db.save(self.c, 'contract', contract('new', dcsnCntrctNo=BASE+'02', corpList=PARTNER))
        self.assertEqual(queries.companies(self.c, '부린', 1, 1)['total'], 0)
        self.c.rollback()
        self.assertEqual(queries.companies(self.c, '부린', 1, 1)['items'], [row])

    def test_search_keeps_global_order_filters_aliases_and_late_share_updates(self):
        db.save(self.c, 'contract', contract('latest', dcsnCntrctNo=BASE+'01',
                corpList=CORP.replace('^60^', '^0^').replace('부린', '과거')))
        db.save(self.c, 'award', award(bidwinnrNm='신규', fnlSucsfDate='20270101'))
        db.save(self.c, 'contract', contract('other', corpList=PARTNER.replace('동료사', '과거'),
                                            totCntrctAmt='100000000'))
        self.assertEqual(queries.companies(self.c, '과거', 1, 1)['items'][0]['name'], '신규')
        db.save(self.c, 'contract', contract('old', dcsnCntrctNo=BASE+'00', corpList=CORP))
        self.assertEqual(queries.companies(self.c, '과거', 2, 1, year=2026)['items'][0]['total_amount'], 720)
        self.assertEqual(queries.companies(self.c, '과거', 1, 1, year=2027)['total'], 1)
        self.assertEqual(queries.companies(self.c, '부린', 1, 1)['total'], 0)

    def test_progress_clips_overlaps_and_counts_only_completed_days(self):
        from datetime import date
        self.c.executemany("""INSERT INTO award_fetch_windows(api,window_start,window_end,status)
                           VALUES (?,?,?,?)""", [
            ('award','2021-12-20','2026-12-22','done'),
            ('contract','2021-12-16','2021-12-22','done'),
            ('contract','2026-12-10','2026-12-16','done'),
            ('contract','2026-12-11','2026-12-17','done'),
            ('contract','2026-12-18','2026-12-24','partial'),
            ('contract','2026-12-03','2026-12-09','running')])
        def progress():
            return queries.coverage(self.c, today=date(2026,12,23))['progress']
        data = progress()
        self.assertEqual((data['award'], data['contract'], data['target_weeks']), (261, 1, 261))
        self.assertEqual((data['per_day'], data['eta']), (20, '2027-01-05'))
        self.c.execute("""INSERT INTO award_fetch_windows(api,window_start,window_end,status)
                          VALUES ('contract','2021-12-23','2026-12-23','done')""")
        self.assertEqual(progress()['contract'], 261)
        self.assertTrue(progress()['complete'])
        self.assertIsNone(progress()['eta'])

    def test_amount_sort_uses_same_disclosed_and_unknown_totals_as_count_tiebreaker(self):
        db.save(self.c, 'contract', contract('1', corpList=CORP))
        db.save(self.c, 'contract', contract('2', corpList=CORP))
        db.save(self.c, 'contract', contract('3', corpList=PARTNER.replace('^40^','^^'), totCntrctAmt='5000'))
        def ranking(sort, page=1):
            return queries.agency(self.c, '', AGENCY, 1, 1, sort=sort, company_page=page)
        self.assertEqual(ranking('count')['companies'][0]['bizno'], BIZ)
        self.assertEqual(ranking('amount')['companies'][0]['unknown_amount'], 5000)
        self.assertEqual(ranking('amount', 2)['companies'][0]['bizno'], BIZ)
        self.assertEqual(ranking('count')['items'], ranking('amount')['items'])


class AdministratorTests(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(TemporaryDirectory())
        self.c = self.enterContext(db.connect(Path(tmp) / 'awards.db'))

    def test_exact_pair_is_merged_before_paging_counts_and_filters_are_independent(self):
        db.save(self.c, 'contract', contract(totCntrctAmt='99672228'))
        db.save(self.c, 'award', award(sucsfbidAmt='99672220', bidNtceOrd='001'))
        db.save(self.c, 'award', award('N3', fnlSucsfDate='20261215'))
        for fn, args in [(queries.company, (BIZ,)), (queries.agency, ('', AGENCY))]:
            first = fn(self.c, *args, 1, 1)
            self.assertEqual(first['total'], 2)
            self.assertEqual((first['summary']['award_count'], first['summary']['contract_count']), (2, 1))
            item, = first['items']
            self.assertEqual((item['amount'], item['award']['amount'], item['award']['notice_order']),
                             (99672228, 99672220, '001'))
            self.assertEqual(fn(self.c, *args, 2, 1)['items'][0]['ref'], 'N3')
            self.assertEqual(fn(self.c, *args, 3, 1)['total'], 2)
        db.save(self.c, 'award', award(bidNtceOrd='001', fnlSucsfDate='20250101', rgstDt='20261225'))
        self.assertNotIn('award', queries.company(self.c, BIZ, 1, 1, year=2026)['items'][0])

    def test_missing_or_different_identifiers_and_ambiguous_links_do_not_collapse(self):
        db.save(self.c, 'contract', contract())
        db.save(self.c, 'award', award(bidwinnrBizno='1234'))
        db.save(self.c, 'contract', contract('no-id', ntceNo='N2', corpList=CORP.replace(BIZ, '')))
        db.save(self.c, 'award', award('N2', bidwinnrBizno=''))
        db.save(self.c, 'contract', contract('no-number', ntceNo=''))
        db.save(self.c, 'award', award('N3'))
        self.assertEqual(queries.agency(self.c, '', AGENCY, 1, 10)['total'], 6)
        db.save(self.c, 'contract', contract('a', ntceNo='N3'))
        db.save(self.c, 'contract', contract('b', ntceNo='N3'))
        self.assertEqual(queries.agency(self.c, '', AGENCY, 1, 10)['total'], 8)

    def test_coverage_reports_saved_kinds_until_all_five_years_are_done(self):
        from datetime import date
        self.c.executemany("""INSERT INTO award_fetch_windows(api,window_start,window_end,status,rows_saved)
                            VALUES(?,?,?,?,?)""", [
            ('award','2021-12-23','2026-12-22','done',6),
            ('contract','2026-06-10','2026-12-22','partial',4),
            ('contract','2022-01-01','2022-01-07','running',0)])
        period = lambda: queries.list_coverage(self.c, today=date(2026,12,23))
        self.assertEqual(period(), {'contract':'2026-06', 'award':'2021-12'})
        self.c.execute("""INSERT INTO award_fetch_windows(api,window_start,window_end,status)
                           VALUES ('contract','2021-12-23','2026-12-22','done')""")
        self.assertIsNone(period())

    def test_agencies_rank_by_combined_filtered_activity(self):
        db.save(self.c, 'contract', contract(dminsttList=DEMAND.replace(AGENCY,'서울')))
        for i in range(2):
            db.save(self.c, 'award', award(str(i), dminsttNm='동서울'))
        self.assertEqual(queries.agencies(self.c, '서울', 1, 1)['items'],
                         [dict(name='동서울', award_count=2, contract_count=0)])

    def test_suggestions_strip_forms_and_punctuation_and_check_current_names(self):
        for i in range(8):
            db.save(self.c, 'award', award(str(i), bidwinnrNm=f'(주)사람 {i}', dminsttNm=f'가{i} 경제일자리진흥원'))
        name = '재단법인 광주정보.문화산업진흥원'
        db.save(self.c, 'award', award('first', bidwinnrNm='(사)미래.연구소', dminsttNm=name))
        db.save(self.c, 'award', award('old', dminsttNm='(재)광주정보문화산업진흥원'))
        db.save(self.c, 'award', award('old', dminsttNm='이전과 다름', rgstDt='20261228'))
        self.assertEqual(queries.suggestions(self.c, 'agency', '(재)광주정보문화산업진흥원'), [name])
        self.assertEqual(queries.suggestions(self.c, 'company', '사단법인 미래연구소'), ['(사)미래.연구소'])
        self.assertEqual(queries.suggestions(self.c, 'company', '미래연구소주식회사'), ['(사)미래.연구소'])
        self.assertEqual(len(queries.suggestions(self.c, 'agency', '경제정책실 경제일자리과')), 5)
        self.assertEqual(len(queries.suggestions(self.c, 'company', '주식회사 사람')), 5)
        for q in ('(재)', '주식회사', '123-45', '%_'):
            self.assertFalse(queries.suggestions(self.c, 'company', q))
