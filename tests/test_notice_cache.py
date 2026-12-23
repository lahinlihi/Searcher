"""Public notice evidence, using independent SQLite reader and writer connections."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from threading import Barrier, Event
import unittest
from unittest.mock import patch

from notice_cache import NoticeCache


class NoticeCacheTests(unittest.TestCase):
    def setUp(self):
        home = TemporaryDirectory()
        self.addCleanup(home.cleanup)
        path = Path(home.name) / 'notices.db'
        self.writer = sqlite3.connect(path)
        self.addCleanup(self.writer.close)
        self.writer.execute('CREATE TABLE tenders (number TEXT, status TEXT)')
        self.cache = NoticeCache(path)
        self.addCleanup(self.cache.close)
        self.reads = []

    def load(self, keys):
        self.reads.append(list(keys))
        return {k: tuple(row[0] for row in self.writer.execute(
            'SELECT status FROM tenders WHERE number=?', (k,))) for k in keys}

    def read(self, *keys):
        return self.cache.get_many(keys, self.load)

    def test_insert_update_delete_and_negative_hits(self):
        self.assertEqual(self.read('a'), {'a': ()})
        self.assertEqual(self.read('a', 'b'), {'a': (), 'b': ()})
        self.assertEqual(self.reads, [['a'], ['b']])
        for sql, expected in [
                ("INSERT INTO tenders VALUES ('a', 'open')", ('open',)),
                ("UPDATE tenders SET status='cancelled'", ('cancelled',)),
                ("DELETE FROM tenders", ())]:
            with self.writer:
                self.writer.execute(sql)
            self.assertEqual(self.read('a'), {'a': expected})

    def test_ttl_is_not_extended_by_hits(self):
        with patch('notice_cache.monotonic', return_value=10) as clock:
            self.read('a')
            clock.return_value = 39.9
            self.read('a')
            self.assertEqual(len(self.reads), 1)
            clock.return_value = 40
            self.read('a')
            self.assertEqual(len(self.reads), 2)

    def test_wal_commit_and_failed_load_do_not_leave_partial_entries(self):
        self.assertEqual(self.writer.execute('PRAGMA journal_mode=WAL').fetchone(), ('wal',))
        self.read('a')
        with self.writer:
            self.writer.execute("INSERT INTO tenders VALUES ('a', 'updated')")

        def fail(keys):
            raise RuntimeError('interrupted')

        with self.assertRaises(RuntimeError):
            self.cache.get_many(['a'], fail)
        self.assertEqual(self.read('a'), {'a': ('updated',)})

    def test_large_requests_are_not_truncated_or_retained(self):
        with patch('notice_cache._MAX_KEYS', 2):
            self.assertEqual(self.read('a', 'b', 'c'), {'a': (), 'b': (), 'c': ()})
            self.read('a')
            self.assertEqual(self.reads, [['a', 'b', 'c'], ['a']])

    def test_commit_during_load_cannot_publish_stale_evidence(self):
        def racing_load(keys):
            result = self.load(keys)
            if not result['a']:
                with self.writer:
                    self.writer.execute("INSERT INTO tenders VALUES ('a', 'changed')")
            return result

        self.assertEqual(self.cache.get_many(['a'], racing_load), {'a': ('changed',)})
        self.assertEqual(self.read('a'), {'a': ('changed',)})

    def test_concurrent_misses_build_once_and_return_complete_results(self):
        start, building, release = Barrier(9), Event(), Event()

        def load(keys):
            self.reads.append(list(keys))
            building.set()
            self.assertTrue(release.wait(5))
            return {'a': (1, 2), 'b': (3,)}

        def read():
            start.wait(5)
            return self.cache.get_many(['a', 'b'], load)

        with ThreadPoolExecutor(max_workers=8) as pool:
            futures = [pool.submit(read) for _ in range(8)]
            start.wait(5)
            self.assertTrue(building.wait(5))
            release.set()
            for future in futures:
                self.assertEqual(future.result(5), {'a': (1, 2), 'b': (3,)})
        self.assertEqual(self.reads, [['a', 'b']])
