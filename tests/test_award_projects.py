"""사업명 조회, 기존 저장소 보완과 업체 요약. 네트워크나 운영 DB를 쓰지 않는다."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import patch
import sqlite3
import unittest

import award_db as db
import award_queries as queries
from tests.award_fixtures import AGENCY, BASE, BIZ, PARTNER, award, contract


class ProjectTests(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(TemporaryDirectory())) / 'test.db'
        self.c = self.enterContext(db.connect(self.path))
        db.save(self.c, 'contract', contract(cntrctNm='ABC 리더십 역량교육'))
        db.save(self.c, 'award', award(bidNtceNm='교육 리더십 ABC'))
        db.save(self.c, 'contract', contract('C2', cntrctNm='기초교육', ntceNo='N2',
                                             corpList=PARTNER, cntrctCnclsDate='20250101'))
        db.save(self.c, 'award', award('N3', bidNtceNm='100%_"리더십 교육', sucsfbidAmt='700'))

    def test_substrings_and_terms_merge_before_paging(self):
        page = queries.projects(self.c, '  교육   더십 ', 1, 1)
        self.assertEqual(page['total'], 2)
        self.assertEqual(page['items'][0]['award']['amount'], 1100)
        self.assertEqual(len(page['items'][0]['parties']), 2)
        self.assertEqual(queries.projects(self.c, '교육 더십', 2, 1)['items'][0]['ref'], 'N3')
        self.assertEqual(queries.projects(self.c, '교육 더십', 3, 1), dict(total=2, items=[]))
        for term, count in [('교육', 3), ('aBc', 1), ('리 육', 2), ('%_"', 1), ('**', 0)]:
            self.assertEqual(queries.projects(self.c, term, 1, 20)['total'], count, term)
        self.assertEqual(queries.projects(self.c, '교육', 1, 20, year='2025')['total'], 1)
        self.assertEqual(queries.projects(self.c, '교육', 1, 20, min_amount=1)['total'], 0)

    def test_agency_scope_matches_summary_events_and_companies(self):
        scope = queries.agency(self.c, '', AGENCY, 1, 20, title='리더십 교육')
        self.assertEqual((scope['summary']['contract_count'], scope['summary']['award_count']), (1, 2))
        self.assertEqual(scope['total'], 2)
        self.assertEqual([r['contract_count'] for r in scope['companies']], [1, 1])
        other = queries.agency(self.c, 'A2', '', 1, 20, title='교육 abc')
        self.assertEqual((other['total'], other['summary']['award_count']), (1, 0))
        self.assertEqual(queries.agency(self.c, '', AGENCY, 1, 20, title='없는말')['company_total'], 0)

    def test_awards_only_agency_total_uses_filtered_rows_before_pagination(self):
        for i in range(4):
            db.save(self.c, 'award', award(f'Z{i}', bidNtceNm='별도사업', sucsfbidAmt=str(1000+i)))
        summary = queries.agency(self.c, '', AGENCY, 1, 1, title='별도사업')['summary']
        self.assertEqual((summary['contract_count'], summary['award_count'], summary['award_amount']), (0, 4, 4006))

    def test_separate_sums_across_pages_including_paired_award(self):
        page = queries.company(self.c, BIZ, 1, 1)
        summary = page['summary']
        self.assertEqual((summary['award_amount'], summary['award_count']), (1800, 2))
        self.assertEqual((summary['total_amount'], summary['contract_count']), (720, 1))
        self.assertEqual(page['total'], 2)

    def test_updates_deletes_and_latest_contract_version(self):
        db.save(self.c, 'contract', contract('V0', dcsnCntrctNo=BASE+'00', cntrctNm='폐기대상'))
        db.save(self.c, 'contract', contract('V1', dcsnCntrctNo=BASE+'01', cntrctNm='변경대상'))
        db.save(self.c, 'award', award('N3', rgstDt='20261224', bidNtceNm='수정공고'))
        self.assertEqual(queries.projects(self.c, '폐기', 1, 20)['total'], 0)
        self.assertEqual(queries.projects(self.c, '변경', 1, 20)['total'], 1)
        self.assertEqual(queries.projects(self.c, '100%', 1, 20)['total'], 0)
        self.assertEqual(queries.projects(self.c, '수정', 1, 20)['total'], 1)
        self.c.execute("DELETE FROM award_results WHERE notice_no='N3'")
        db.save(self.c, 'award', award('N4', bidNtceNm='신규공고'))
        self.assertEqual(queries.projects(self.c, '수정', 1, 20)['total'], 0)
        self.assertEqual(queries.projects(self.c, '신규', 1, 20)['total'], 1)

    def test_first_reader_resumes_after_index_commit_while_collector_keeps_lock(self):
        old = self.path.with_name('busy.db')
        lock_path = str(old) + '.lock'
        opened = Event()
        connect = sqlite3.connect

        def track_open(path, *args, **kwargs):
            connection = connect(path, *args, **kwargs)
            if str(path) == lock_path:
                opened.set()
            return connection

        def read():
            with db.connect(old) as c:
                return queries.projects(c, '교육', 1, 10)['total']

        with ThreadPoolExecutor(1) as pool, closing(connect(lock_path)) as lock:
            lock.execute('BEGIN IMMEDIATE')
            with patch.object(db.sqlite3, 'connect', track_open):
                reader = pool.submit(read)
                self.assertTrue(opened.wait(timeout=3))
                with db.connect(old, collector_locked=True) as c:
                    self.assertTrue(c.execute("SELECT 1 FROM sqlite_master WHERE name='award_titles'").fetchone())
                self.assertEqual(reader.result(timeout=3), 0)

    def test_existing_store_backfilled_once_without_touching_originals(self):
        old = self.path.with_name('old.db')
        with sqlite3.connect(old) as c:
            c.executescript(db._SCHEMA)
            c.execute("INSERT INTO contracts(contract_no,base_no,name) VALUES('K','K','현장실습')")
            c.execute("""INSERT INTO award_results(notice_no,notice_order,classification_no,rebid_no,name)
                         VALUES('A','0','0','0','실습생 지원')""")
        c.close()
        for _ in range(2):
            with db.connect(old) as c:
                self.assertEqual(queries.projects(c, '실습', 1, 20)['total'], 2)
                self.assertEqual(c.execute('SELECT name FROM contracts').fetchone()[0], '현장실습')
