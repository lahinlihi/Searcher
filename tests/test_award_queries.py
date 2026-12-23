import unittest
from itertools import permutations
from tempfile import TemporaryDirectory
from pathlib import Path

import award_db as db
import award_queries as queries
from tests.award_fixtures import BASE, BIZ, CORP, DEMAND, AGENCY, MIXED, URL, award, contract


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
        self.assertEqual(result['top_agencies'][0], {'name': AGENCY, 'count': 2})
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
        self.assertEqual(queries.agencies(self.c, 'NEW', 1, 20)['items'], [{'name':'New office'}])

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
        self.assertEqual(result['companies'][0]['bizno'], '3333333333')
