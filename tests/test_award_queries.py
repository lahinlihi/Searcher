import unittest
from tempfile import TemporaryDirectory
from pathlib import Path

import award_db as db
import award_queries as queries
from tests.award_fixtures import BIZ, CORP, DEMAND, AGENCY, URL, award, contract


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

    def test_nonpositive_total_uses_term_and_missing_share_differs_from_zero(self):
        for no, total, share in [('C3', '-10', ''), ('C4', None, '0'), ('C5', '800', '12.5')]:
            db.save(self.c, 'contract', contract(no, totCntrctAmt=total, thtmCntrctAmt='300',
                                                 corpList=CORP.replace('^60^', f'^{share}^')))
        detail = queries.company(self.c, BIZ, 1, 10)
        self.assertEqual({x['ref']: x['amount'] for x in detail['items'] if x['kind'] == 'contract'},
                         {'C1': 1200, 'C2': 2000, 'C3': 300, 'C4': 300, 'C5': 800})
        self.assertEqual(detail['summary']['total_amount'], 2320)
        self.assertEqual(detail['by_year'][0]['amount'], 1120)
        self.assertEqual(queries.agency(self.c, '1482034', '', 1, 20)['companies'][0]['total_amount'], 2320)

    def test_agency_filters_by_demand_and_does_not_join_unknown_companies(self):
        for no in ('C3', 'C4'):
            db.save(self.c, 'contract', contract(no, corpList=CORP.replace(BIZ, '')))
        for code, name in [('1482034', ''), ('', AGENCY)]:
            result = queries.agency(self.c, code, name, 1, 20)
            # 번호 두 곳과 번호 미상 두 건, 계약 없이 낙찰만 있는 N2도 같은 수요기관이다.
            self.assertEqual(len(result['companies']), 5)
            self.assertEqual(result['total'], 7)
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

    def test_coverage_reports_gaps_and_no_partial_dates(self):
        for begin, end, status, error in [
                ('01', '07', 'done', None), ('07', '13', 'done', None),
                ('14', '20', 'partial', 'HTTP 429'), ('21', '27', 'done', None)]:
            self.c.execute("""INSERT INTO award_fetch_windows
                         (api,window_start,window_end,status,error,started_at)
                         VALUES ('award',?,?,?,?,?)""",
                         ('2026-12-' + begin, '2026-12-' + end, status, error, begin))
        data = queries.coverage(self.c)
        self.assertEqual(data['award']['ranges'], [['2026-12-01', '2026-12-13'], ['2026-12-21', '2026-12-27']])
        self.assertEqual(data['award']['last_error'], 'HTTP 429')
        self.assertEqual(data['award']['done'], 3)
        self.assertEqual(data['award']['partial'], 1)
        self.assertEqual(data['contract']['ranges'], [])
