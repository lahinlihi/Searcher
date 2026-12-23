import sqlite3
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier

import award_db as db
from tests.award_fixtures import BASE, DETAIL, CORP, PARTNER, DEMAND, BIZ, AGENCY, contract, award


class AwardDatabaseTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / 'awards.db'

    def test_joint_groups_ignore_malformed_and_preserve_missing_numbers(self):
        assert db.parse_corps(None) == []
        companies = db.parse_corps('[broken]' + CORP + ', ' + PARTNER + '[3^oops]')
        assert companies == [(BIZ, '(주)부린', '주계약업체', '공동', 60),
                             ('1234567890', '동료사', '공동계약업체', '공동', 40)]
        assert db.parse_corps(CORP.replace(BIZ, '').replace('60', '?'))[0] == (
            '', '(주)부린', '주계약업체', '공동', None)
        assert db.parse_agencies('[x]' + DEMAND + '[2^B^서울시^지자체^^^]') == [
            ('1482034', AGENCY, '국가기관'), ('B', '서울시', '지자체')]

    def test_identity_priority_url_and_invalid_fallback(self):
        with db.connect(self.path) as c:
            for no, decided, url in [('A', BASE+'07', DETAIL), ('B', 'bad', DETAIL),
                                     ('C', BASE+'7X', DETAIL+'0'), ('D', '', 'not a URL'),
                                     ('E', None, DETAIL.replace('ctrtChgOrd=02', 'ctrtChgOrd=00'))]:
                db.save(c, 'contract', contract(no, dcsnCntrctNo=decided, cntrctDtlInfoUrl=url))
            rows = c.execute('SELECT contract_no, decided_no, base_no, change_order FROM contracts ORDER BY 1')
            self.assertEqual([tuple(r) for r in rows], [
                ('A', BASE+'07', BASE, 7), ('B', BASE+'02', BASE, 2), ('C', '', 'C', 0),
                ('D', '', 'D', 0), ('E', BASE+'00', BASE, 0)])

    def test_legacy_identity_backfill_is_repeatable_and_keeps_parties(self):
        with db.connect(self.path) as c:
            db.save(c, 'contract', contract('old', cntrctDtlInfoUrl=DETAIL))
            db.save(c, 'contract', contract('fallback'))
            c.execute('DROP VIEW IF EXISTS current_contracts')
            c.execute('DROP INDEX IF EXISTS contract_versions')
            for name, in c.execute("SELECT name FROM sqlite_master WHERE type='trigger'").fetchall():
                c.execute(f'DROP TRIGGER {name}')
            c.execute('DROP TABLE IF EXISTS award_search_names')
            c.execute('ALTER TABLE award_fetch_windows DROP COLUMN has_saved')
            for key in ('decided_no', 'base_no', 'change_order'):
                c.execute(f'ALTER TABLE contracts DROP COLUMN {key}')
        for _ in range(2):
            with db.connect(self.path) as c:
                self.assertEqual([tuple(x) for x in c.execute(
                    'SELECT decided_no, base_no, change_order FROM contracts ORDER BY contract_no')],
                    [('', 'fallback', 0), (BASE+'02', BASE, 2)])
                self.assertEqual(c.execute('SELECT count(*) FROM contract_parties').fetchone()[0], 4)
                self.assertEqual(c.execute("SELECT count(*) FROM award_search_names WHERE kind='company'").fetchone()[0], 2)
                self.assertFalse(c.execute('PRAGMA foreign_key_check').fetchall())
        with db.connect(self.path) as c:
            # 구버전에는 결정번호가 없었다. 같은 등록 시각으로 재수집해도 식별자를 복구한다.
            self.assertEqual(db.save(c, 'contract', contract('fallback', dcsnCntrctNo=BASE+'00')), 0)
            self.assertEqual([r[0] for r in c.execute('SELECT contract_no FROM current_contracts')], ['old'])

    def test_page_nine_bracketed_company_saves_and_redacts_both_names(self):
        corp = '[1^주계약업체^단독^톤 메이커스 [전남]^신OO^대한민국^100^톤 메이커스 [전남]^^6471702687]'
        demand = '[1^5790000^전남광주통합특별시 순천시^지방자치단체^^^]'
        with db.connect(self.path) as c:
            self.assertEqual(db.save(c, 'contract', contract(corpList=corp, dminsttList=demand)), 1)
            self.assertEqual(tuple(c.execute('SELECT name, bizno, share FROM contract_parties').fetchone()),
                             ('톤 메이커스 [전남]', '6471702687', 100))
            self.assertEqual(c.execute('SELECT name FROM contract_demand_agencies').fetchone()[0],
                             '전남광주통합특별시 순천시')
            self.assertEqual(c.execute('SELECT corp_list_raw FROM contracts').fetchone()[0],
                             corp.replace('신OO', ''))

    def test_joint_names_and_separators_survive_redaction(self):
        first = CORP.replace('(주)부린', '(주)부린 [본사], 연구소')
        second = PARTNER.replace('동료사', '동료사(유) [지점]')
        with db.connect(self.path) as c:
            for i, sep in enumerate(('', ', ', ' \n', ' ,\t')):
                raw = first + sep + second
                db.save(c, 'contract', contract(str(i), corpList=raw))
                saved = c.execute('SELECT corp_list_raw FROM contracts WHERE contract_no=?', (str(i),)).fetchone()[0]
                self.assertEqual(saved, raw.replace('비공개대표', '').replace('비공개전화', '').replace('다른대표', ''))
                self.assertEqual([(p[0], p[1]) for p in db.parse_corps(saved)],
                                 [(BIZ, '(주)부린 [본사], 연구소'), ('1234567890', '동료사(유) [지점]')])

    def test_closing_bracket_at_end_of_name_is_not_a_group_boundary(self):
        self.assertEqual(db.parse_corps(CORP.replace('(주)부린', '회사]'))[0][1], '회사]')

    def test_agency_brackets_and_commas(self):
        demand = DEMAND.replace(AGENCY, '서울시 [본청], (별관)') + '[2^B^순천시 [전남]^지자체^^^]'
        with db.connect(self.path) as c:
            db.save(c, 'contract', contract(dminsttList=demand))
            self.assertEqual([r[0] for r in c.execute('SELECT name FROM contract_demand_agencies ORDER BY position')],
                             ['서울시 [본청], (별관)', '순천시 [전남]'])
            self.assertNotIn('담당자', c.execute('SELECT demand_list_raw FROM contracts').fetchone()[0])

    def test_wal_repeat_and_privacy(self):
        with db.connect(self.path) as c:
            assert c.execute('pragma journal_mode').fetchone()[0] == 'wal'
            for api, row in [('contract', contract()), ('award', award())]:
                assert db.save(c, api, row) == 1
                assert db.save(c, api, row) == 0
        with db.connect(self.path) as c:
            assert c.execute('select count(*) from contract_parties').fetchone()[0] == 2
            assert c.execute('select count(*) from contract_demand_agencies').fetchone()[0] == 2
            assert c.execute('select this_term_amount from contracts').fetchone()[0] == 1200
            assert c.execute('select participants from award_results').fetchone()[0] == 5
            dump = ''.join(c.iterdump())
            assert all(s not in dump for s in ['비공개대표', '다른대표', '담당자', '전화', '팩스'])
            assert '공동^(주)부린^^대한민국^60' in dump and '^1482034^' in dump


    def test_safe_raw_lists_retain_original_group_separators(self):
        with db.connect(self.path) as c:
            db.save(c, 'contract', contract(corpList=CORP + ', ' + PARTNER))
            raw, demand = c.execute('select corp_list_raw, demand_list_raw from contracts').fetchone()
            self.assertIn('1088197749], [2^공동계약업체', raw)
            self.assertIn('^국가기관^^^]', demand)
            self.assertNotIn('비공개', raw)

    def test_incomplete_lists_keep_redacted_text_but_neither_set_of_children(self):
        bad_corp = CORP + ', [2^공동계약업체^공동^하나 [서울]^다른대표^대한민국^40^하나^^123^추가]'
        bad_demand = DEMAND + '[2^B^서울시^지자체^담당자^전화]'
        with db.connect(self.path) as c:
            for no, fields in [('A', dict(corpList=bad_corp)), ('B', dict(dminsttList=bad_demand)),
                               ('C', dict(corpList={'unexpected': '비공개'})),
                               ('D', dict(dminsttList='담당자' + DEMAND)),
                               ('E', dict(corpList=CORP[:-1] + '^비공개]'))]:
                self.assertEqual(db.save(c, 'contract', contract(no, **fields)), 1)
            self.assertEqual(c.execute('SELECT count(*) FROM contracts WHERE unparsed=1').fetchone()[0], 5)
            self.assertEqual(c.execute('SELECT count(*) FROM contract_parties').fetchone()[0], 0)
            self.assertEqual(c.execute('SELECT count(*) FROM contract_demand_agencies').fetchone()[0], 0)
            raw = c.execute("SELECT corp_list_raw FROM contracts WHERE contract_no='A'").fetchone()[0]
            self.assertIn('하나 [서울]^', raw)
            self.assertIn('^1088197749], [2^', raw)
            self.assertIn('서울시^', c.execute(
                "SELECT demand_list_raw FROM contracts WHERE contract_no='B'").fetchone()[0])
            self.assertEqual(db.reparse(c), 0)
            dump = ''.join(c.iterdump())
            for private in ('비공개', '다른대표', '담당자', '전화', '팩스'):
                self.assertNotIn(private, dump)

    def test_misplaced_delimiters_do_not_expose_shifted_private_fields(self):
        with db.connect(self.path) as c:
            db.save(c, 'contract', contract('long', corpList=CORP.replace('^비공개대표', '^지점^비공개대표')))
            db.save(c, 'contract', contract('short', corpList=CORP.replace('^공동^', '^')))
            db.save(c, 'contract', contract('agency', dminsttList=DEMAND.replace('^국가기관^', '^')))
            dump = ''.join(c.iterdump())
            for private in ('비공개대표', '비공개전화', '담당자', '전화', '팩스'):
                self.assertNotIn(private, dump)
            self.assertEqual(c.execute('SELECT sum(unparsed) FROM contracts').fetchone()[0], 3)

    def test_malformed_suffix_is_not_a_business_number_or_redacted_away_on_retry(self):
        with db.connect(self.path) as c:
            db.save(c, 'contract', contract('corp', corpList=CORP + '[broken]'))
            db.save(c, 'contract', contract('agency', dminsttList=DEMAND + '[broken]'))
            db.save(c, 'contract', contract('trailing', corpList=CORP + '비공개'))
            self.assertEqual(c.execute('SELECT sum(unparsed) FROM contracts').fetchone()[0], 3)
            self.assertNotIn('비공개', ''.join(c.iterdump()))
            self.assertEqual(db.reparse(c), 0)
            self.assertEqual(c.execute('SELECT count(*) FROM contract_parties').fetchone()[0], 0)
            self.assertEqual(c.execute('SELECT count(*) FROM contract_demand_agencies').fetchone()[0], 0)

    def test_reparse_recovers_only_flagged_contracts_once_without_changing_versions(self):
        with db.connect(self.path) as c:
            db.save(c, 'contract', contract('fixed', corpList=CORP.replace('(주)부린', '회사 [서울]')))
            db.save(c, 'contract', contract('bad', dminsttList='[1^누락]'))
            db.save(c, 'contract', contract('other', corpList='', dminsttList=None))
            # 이전 판독기가 거절했지만 가린 원문은 온전한 계약을 재현한다.
            c.execute("UPDATE contracts SET unparsed=1 WHERE contract_no='fixed'")
            c.execute('DELETE FROM contract_parties')
            c.execute('DELETE FROM contract_demand_agencies')
            c.execute("UPDATE contracts SET corp_list_raw='[1^누락]' WHERE contract_no='other'")
        with db.connect(self.path) as c:
            self.assertEqual(db.reparse(c), 1)
            self.assertEqual(db.reparse(c), 0)
            self.assertEqual([tuple(r) for r in c.execute('SELECT contract_no, name FROM contract_parties')],
                             [('fixed', '회사 [서울]')])
            self.assertEqual([tuple(r) for r in c.execute(
                'SELECT contract_no, code FROM contract_demand_agencies ORDER BY position')],
                [('fixed', '1482034'), ('fixed', 'A2')])
            self.assertEqual([tuple(r) for r in c.execute('SELECT contract_no, unparsed FROM contracts ORDER BY 1')],
                             [('bad', 1), ('fixed', 0), ('other', 0)])
            self.assertEqual(c.execute("SELECT registered_at FROM contracts WHERE contract_no='fixed'").fetchone()[0],
                             '2026-12-22 10:00:00')

    def test_opening_old_database_adds_flags_and_counters_without_losing_rows(self):
        with db.connect(self.path) as c:
            db.save(c, 'contract', contract())
            c.execute("""INSERT INTO award_fetch_windows(api,window_start,window_end,status)
                         VALUES ('contract','2026-12-16','2026-12-22','done')""")
            c.execute('DROP INDEX IF EXISTS contract_unparsed')
            c.execute('ALTER TABLE contracts DROP COLUMN unparsed')
            c.execute('ALTER TABLE award_fetch_windows DROP COLUMN skipped_rows')
        ready = Barrier(4)

        def read_after_upgrade():
            ready.wait(timeout=10)
            with db.connect(self.path) as c:
                self.assertEqual(tuple(c.execute('SELECT contract_no, unparsed FROM contracts').fetchone()), ('C1', 0))
                self.assertEqual(tuple(c.execute('SELECT status, skipped_rows FROM award_fetch_windows').fetchone()),
                                 ('done', 0))
                self.assertEqual(c.execute('SELECT count(*) FROM contract_parties').fetchone()[0], 2)

        with ThreadPoolExecutor(4) as pool:
            reads = [pool.submit(read_after_upgrade) for _ in range(4)]
            for read in reads:
                read.result()

    def test_newer_change_replaces_children_together_and_older_data_cannot_revert(self):
        with db.connect(self.path) as c:
            db.save(c, 'contract', contract())
            db.save(c, 'contract', contract(chgDt='20261223100000', corpList=PARTNER, dminsttList=''))
            db.save(c, 'contract', contract())
            assert [r[0] for r in c.execute('select name from contract_parties')] == ['동료사']
            assert not c.execute('select * from contract_demand_agencies').fetchall()
            db.save(c, 'award', award())
            db.save(c, 'award', award(rgstDt='2026-12-19', sucsfbidAmt='1300'))
            db.save(c, 'award', award())
            for key in ('bidNtceOrd', 'bidClsfcNo', 'rbidNo'):
                assert db.save(c, 'award', award(**{key: '2'})) == 1
            assert sorted(r[0] for r in c.execute('select amount from award_results')) == [1100]*3 + [1300]

    def test_agency_counts_migration_and_reopen_with_replacements_and_identity_repair(self):
        from award_queries import agencies

        def counts(c):
            return {r['name']: r['contract_count'] for r in agencies(c, '기관', 1, 20)['items']}

        with db.connect(self.path) as c:
            db.save(c, 'contract', contract('old', dminsttList=DEMAND.replace(AGENCY, '옛기관') * 2))
            db.save(c, 'contract', contract('new', dcsnCntrctNo=BASE+'02',
                                            dminsttList=DEMAND.replace(AGENCY, '새기관') * 2))
            db.save(c, 'award', award(dminsttNm='낙찰기관'))
            c.execute('DROP TABLE agency_activity')
            c.execute('ALTER TABLE award_fetch_windows DROP COLUMN settlement_key')
        for _ in range(2):
            with db.connect(self.path) as c:
                self.assertEqual(counts(c), {'옛기관': 1, '새기관': 1, '낙찰기관': 0})
        with db.connect(self.path) as c:
            db.save(c, 'contract', contract('old', dcsnCntrctNo=BASE+'00'))
            self.assertEqual(counts(c), {'새기관': 1, '낙찰기관': 0})
            db.save(c, 'contract', contract('new', chgDt='20261224', dcsnCntrctNo=BASE+'02',
                                           dminsttList=DEMAND.replace(AGENCY, '복구기관'), corpList='[1^미판독]'))
            self.assertEqual(counts(c), {'낙찰기관': 0})
            c.execute("UPDATE contracts SET corp_list_raw='' WHERE contract_no='new'")
            self.assertEqual(db.reparse(c), 1)
            self.assertEqual(counts(c), {'복구기관': 1, '낙찰기관': 0})

    def test_parallel_first_open_of_non_wal_copy_populates_counts_once(self):
        with db.connect(self.path) as c:
            db.save(c, 'contract', contract())
            c.execute('DROP TABLE agency_activity')
            c.execute('DROP TABLE company_contracts')
            c.execute('DROP INDEX award_search_biz')
        raw = sqlite3.connect(self.path)
        try:
            raw.execute('PRAGMA journal_mode=DELETE')
            cache_size = raw.execute('PRAGMA cache_size').fetchone()[0]
        finally:
            raw.close()
        gate = Barrier(4)

        def open_copy():
            gate.wait(timeout=10)
            with db.connect(self.path) as c:
                self.assertEqual(c.execute('SELECT count(*) FROM company_contracts').fetchone()[0], 2)
                self.assertEqual(c.execute('PRAGMA cache_size').fetchone()[0], cache_size)
                return (c.execute('PRAGMA journal_mode').fetchone()[0],
                        c.execute('SELECT sum(entries) FROM agency_activity').fetchone()[0])

        with ThreadPoolExecutor(4) as pool:
            opens = [pool.submit(open_copy) for _ in range(4)]
            self.assertEqual([f.result() for f in opens], [('wal', 2)] * 4)

    def test_company_search_backfill_skips_legacy_null_keys_like_original_search(self):
        from award_queries import companies
        with db.connect(self.path) as c:
            db.save(c, 'contract', contract())
            c.execute("UPDATE contract_parties SET bizno=NULL WHERE position=0")
            c.execute('DROP TABLE company_contracts')
        with db.connect(self.path) as c:
            self.assertEqual(companies(c, '부린', 1, 20)['total'], 0)
            self.assertEqual(companies(c, '동료사', 1, 20)['total'], 1)
            self.assertEqual(c.execute('SELECT count(*) FROM contract_parties').fetchone()[0], 2)
