"""독립 이관 명령을 실제 임시 파일에 실행한다. pytest와 표준 unittest 모두에서 수집 가능."""
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path


class CompanyMigrationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.db = self.root / 'legacy #1.db'
        self.backup = self.root / 'backup.db'
        with closing(sqlite3.connect(self.db)) as conn:
            conn.executescript("""
                CREATE TABLE users (id INTEGER PRIMARY KEY, role TEXT, status TEXT);
                INSERT INTO users VALUES (1,'admin','active'),(2,'admin','suspended'),
                  (3,'moderator','active'),(4,'admin','pending'),(5,'user','active');
                CREATE TABLE filters (id INTEGER PRIMARY KEY, user_id INTEGER);
                INSERT INTO filters VALUES (11,NULL),(12,1),(13,91);
                CREATE TABLE bookmarks (id INTEGER PRIMARY KEY, user_id INTEGER);
                INSERT INTO bookmarks VALUES (21,NULL),(22,92);
                CREATE TABLE digest_requests (user_id INTEGER, recipient TEXT);
                INSERT INTO digest_requests VALUES (93,'private@example.com');
                CREATE TABLE "other table" (x TEXT);
                INSERT INTO "other table" VALUES ('unchanged');
            """)

    def invoke(self, *args, success=True, slug='example-1'):
        script = Path(__file__).resolve().parents[1] / 'tools' / 'company_migrate.py'
        result = subprocess.run(
            [sys.executable, '-B', str(script), '--db', str(self.db), '--name', 'Example',
             '--slug', slug, '--plan-code', 'basic', *map(str, args)],
            cwd=self.root, capture_output=True, encoding='utf-8', timeout=20,
        )
        output = result.stdout + result.stderr
        self.assertEqual(result.returncode == 0, success, output)
        return output

    def rows(self, sql, path=None):
        with closing(sqlite3.connect(path or self.db)) as conn:
            return conn.execute(sql).fetchall()

    def test_dry_run_projects_all_counts_and_reports_orphans_without_writes(self):
        before = self.db.read_bytes()
        out = self.invoke('--backup', self.backup)
        for entry in ('DRY RUN', 'companies | 0 | 1', 'company_payments | 0 | 0', 'users | 5 | 5',
                      'other table | 1 | 1', 'filters | 1 | 1', 'bookmarks | 1 | 1',
                      'digest_requests | 0 | 1', 'assigned=5', 'operators=1', 'plan=basic',
                      '1 | admin | active | 1 | 1', '2 | admin | suspended | 1 | 0'):
            self.assertIn(entry, out)
        self.assertNotIn('private@example.com', out)
        self.assertEqual(before, self.db.read_bytes())
        self.assertFalse(self.backup.exists())

    def test_apply_preserves_accounts_and_orphans_and_backup_restores_old_schema(self):
        originals = {t: self.rows(f'SELECT * FROM {t}') for t in ('users', 'bookmarks', 'filters', 'digest_requests')}
        out = self.invoke('--apply', '--backup', self.backup)
        self.assertIn('companies | 0 | 1', out)
        self.assertEqual(self.rows('SELECT name,slug,period_start,period_end FROM companies'),
                         [('Example', 'example-1', None, None)])
        self.assertEqual(self.rows('SELECT id,role,status FROM users'), originals['users'])
        self.assertEqual(self.rows('SELECT company_id,is_operator FROM users ORDER BY id'),
                         [(1, 1), (1, 0), (1, 0), (1, 0), (1, 0)])
        for table in ('filters', 'bookmarks', 'digest_requests'):
            self.assertEqual(self.rows(f'SELECT * FROM {table}'), originals[table])
        with closing(sqlite3.connect(self.backup)) as source, closing(sqlite3.connect(':memory:')) as restored:
            source.backup(restored)
            self.assertEqual(restored.execute('PRAGMA integrity_check').fetchone(), ('ok',))
            for table, rows in originals.items():
                self.assertEqual(restored.execute(f'SELECT * FROM {table}').fetchall(), rows)
            self.assertFalse(restored.execute("SELECT 1 FROM sqlite_master WHERE name='companies'").fetchall())

    def test_replay_is_a_noop_and_does_not_regrant_revoked_privileges(self):
        self.invoke('--apply', '--backup', self.backup)
        with closing(sqlite3.connect(self.db)) as conn:
            conn.executescript("UPDATE users SET is_operator=0 WHERE id=1; UPDATE users SET role='admin' WHERE id=5;")
        before = self.db.read_bytes()
        out = self.invoke('--apply', '--backup', self.root / 'second.db')
        self.assertIn('assigned=0', out)
        self.assertIn('No changes.', out)
        self.assertIn('companies | 1 | 1', out)
        self.assertEqual(self.db.read_bytes(), before)
        self.invoke('--apply', '--backup', self.root / 'wrong.db', slug='other', success=False)
        self.assertEqual(self.db.read_bytes(), before)

    def test_apply_requires_fresh_backup_and_existing_source(self):
        before = self.db.read_bytes()
        self.backup.write_bytes(b'existing')
        self.invoke('--apply', success=False)
        for path in (self.db, self.backup, self.root / 'missing' / 'backup.db'):
            self.invoke('--apply', '--backup', path, success=False)
        self.assertEqual(self.backup.read_bytes(), b'existing')
        self.assertEqual(self.db.read_bytes(), before)
        self.db = self.root / 'typo.db'
        self.invoke(success=False)
        self.assertFalse(self.db.exists())

    def test_backup_must_not_use_source_journal_names(self):
        before = self.db.read_bytes()
        for suffix in ('-journal', '-wal', '-shm', '-JOURNAL.', '-wal '):
            with self.subTest(suffix=suffix):
                sidecar = Path(str(self.db) + suffix)
                self.invoke('--apply', '--backup', sidecar, success=False)
                self.assertFalse(sidecar.exists())
                self.assertEqual(self.db.read_bytes(), before)

    def test_wrong_operator_mapping_aborts_even_if_counts_are_unchanged(self):
        with closing(sqlite3.connect(self.db)) as conn:
            conn.executescript("""CREATE TRIGGER unexpected AFTER UPDATE ON users WHEN NEW.id=3
                                  BEGIN UPDATE users SET is_operator=1 WHERE id=3; END;""")
        out = self.invoke('--apply', '--backup', self.backup, success=False)
        self.assertIn('operator', out)
        self.assertEqual(len(self.rows('PRAGMA table_info(users)')), 3)

    def test_rerun_assigns_only_unassigned_users_without_granting_operator(self):
        self.invoke('--apply', '--backup', self.backup)
        with closing(sqlite3.connect(self.db)) as conn:
            conn.executescript("""
                UPDATE users SET is_operator=0 WHERE id=1;
                INSERT INTO users (id,role,status) VALUES (20,'admin','active'),(21,'moderator','pending');
            """)
        self.assertEqual(self.rows('SELECT id FROM users WHERE company_id IS NULL ORDER BY id'), [(20,), (21,)])
        before = self.rows('SELECT id,role,status,is_operator FROM users ORDER BY id')
        self.assertIn('assigned=2', self.invoke())
        self.assertEqual(self.rows('SELECT count(*) FROM users WHERE company_id IS NULL'), [(2,)])
        out = self.invoke('--apply', '--backup', self.root / 'rerun.db')
        self.assertIn('assigned=2 | operators=0 | seats=4/5', out)
        self.assertIn('20 | admin | active | 1 | 0', out)
        self.assertIn('21 | moderator | pending | 1 | 0', out)
        self.assertNotIn('1 | admin | active |', out)
        self.assertNotIn('No changes.', out)
        self.assertEqual(self.rows('SELECT id,role,status,is_operator FROM users ORDER BY id'), before)
        self.assertEqual(self.rows('SELECT count(*) FROM users WHERE company_id=1'), [(7,)])

    def test_multiple_companies_refuse_migration_and_list_only_unassigned_users(self):
        self.invoke('--apply', '--backup', self.backup)
        with closing(sqlite3.connect(self.db)) as conn:
            conn.execute("INSERT INTO companies(name,slug,plan_code,seat_limit) VALUES ('Other','other','pro',3)")
            conn.commit()
            self.invoke(success=False)
            conn.executescript("""
                INSERT INTO users (id,role,status) VALUES (20,'admin','pending');
                INSERT INTO users (id,role,status,company_id) VALUES (21,'user','active',2);
                UPDATE users SET company_id=NULL WHERE id=3;
            """)
        before = self.db.read_bytes()
        out = self.invoke('--apply', '--backup', self.root / 'multiple.db', success=False)
        self.assertIn('Multiple companies', out)
        self.assertIn('3 | moderator | active | NULL | 0', out)
        self.assertIn('20 | admin | pending | NULL | 0', out)
        self.assertNotIn('21 | user | active |', out)
        self.assertEqual(self.db.read_bytes(), before)

    def test_rerun_over_stored_seat_limit_rolls_back_assignments(self):
        self.invoke('--apply', '--backup', self.backup, '--seat-limit', 3)
        with closing(sqlite3.connect(self.db)) as conn:
            conn.executescript("INSERT INTO users (id,role,status) VALUES (20,'user','active'),(21,'user','pending');")
        out = self.invoke('--apply', '--backup', self.root / 'full.db', '--seat-limit', 10, success=False)
        self.assertIn('Active members (4) exceed seat limit (3)', out)
        self.assertEqual(self.rows('SELECT id FROM users WHERE company_id IS NULL ORDER BY id'), [(20,), (21,)])

    def test_counts_for_twelve_accounts_and_orphan_row_numbers(self):
        with closing(sqlite3.connect(self.db)) as conn:
            conn.executemany("INSERT INTO users(id,role,status) VALUES (?,'user','active')",
                             [(i,) for i in range(6, 13)])
            conn.commit()
        out = self.invoke('--apply', '--backup', self.backup, '--seat-limit', 12)
        self.assertIn('assigned=12', out)
        self.assertIn('filters rowid=11 user_id=NULL', out)
        self.assertIn('bookmarks rowid=22 user_id=92', out)
        self.assertEqual(self.rows('SELECT count(*) FROM users WHERE company_id IS NULL'), [(0,)])
        out = self.invoke('--apply', '--backup', self.root / 'rerun.db', '--seat-limit', 12)
        self.assertIn('assigned=0', out)
        self.assertIn('users | 12 | 12', out)

    def test_cli_installs_foreign_keys_and_payment_constraints_before_app_startup(self):
        self.invoke('--apply', '--backup', self.backup)
        with closing(sqlite3.connect(self.db)) as conn:
            conn.execute('PRAGMA foreign_keys=ON')
            self.assertEqual(conn.execute('PRAGMA foreign_key_check').fetchall(), [])
            sql = """INSERT INTO company_payments
                     (company_id,amount,paid_on,period_start,period_end,method,recorded_by,request_key)
                     VALUES (?,?,'2026-12-01','2027-01-01','2027-01-31',?,?,?)"""
            conn.execute(sql, (1, 101, 'transfer', 1, 'one'))
            for values in [(2, 101, 'card', 1, 'two'), (1, 101, 'card', 9, 'two'),
                           (1, 101, 'transfer', 1, 'one'), (1, 101, 'cash', 1, 'two'),
                           (1, 3.5, 'card', 1, 'two')]:
                with self.assertRaises(sqlite3.IntegrityError):
                    conn.execute(sql, values)
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute('UPDATE users SET company_id=99 WHERE id=1')
            self.assertEqual(conn.execute('SELECT count(*) FROM company_payments').fetchone(), (1,))

    def test_plan_catalog_restricts_cli_but_does_not_freeze_sqlite_schema(self):
        self.invoke('--plan-code', 'future', success=False)
        self.invoke('--apply', '--backup', self.backup)
        with closing(sqlite3.connect(self.db)) as conn:
            conn.execute("UPDATE companies SET plan_code='future'")
            self.assertEqual(conn.execute('SELECT plan_code FROM companies').fetchone(), ('future',))

    def test_partial_schema_without_membership_fk_is_not_silently_accepted(self):
        with closing(sqlite3.connect(self.db)) as conn:
            conn.execute('ALTER TABLE users ADD COLUMN company_id INTEGER')
        out = self.invoke('--apply', '--backup', self.backup, success=False)
        self.assertIn('company_id', out)
        self.assertFalse(self.rows("SELECT 1 FROM sqlite_master WHERE name='companies'"))

    def test_count_guard_rolls_back_schema_and_trigger_side_effects(self):
        with closing(sqlite3.connect(self.db)) as conn:
            conn.executescript('''CREATE TRIGGER unexpected AFTER UPDATE ON users
                                  BEGIN DELETE FROM "other table"; END;''')
        out = self.invoke('--apply', '--backup', self.backup, success=False)
        self.assertIn('other table | 1 | 0', out)
        self.assertEqual(self.rows('SELECT * FROM "other table"'), [('unchanged',)])
        self.assertFalse(self.rows("SELECT 1 FROM sqlite_master WHERE name='companies'"))
        self.assertEqual(len(self.rows('PRAGMA table_info(users)')), 3)

    def test_invalid_slug_and_insufficient_seats_cannot_partially_migrate(self):
        before = self.db.read_bytes()
        self.invoke('--apply', '--backup', self.backup, slug='INVALID', success=False)
        self.invoke('--apply', '--backup', self.root / 'small.db', '--seat-limit', 2, success=False)
        self.assertEqual(self.db.read_bytes(), before)

    def test_already_initialized_schema_and_wal_are_supported(self):
        from company_schema import create_company_tables, ensure_user_columns
        with closing(sqlite3.connect(self.db)) as conn:
            conn.execute('PRAGMA journal_mode=WAL')
            create_company_tables(conn)
            ensure_user_columns(conn)
            conn.execute("INSERT INTO users (role,status) VALUES ('admin','active')")
            conn.commit()
            self.invoke('--apply', '--backup', self.backup)
            self.assertEqual(self.rows('SELECT count(*) FROM users', self.backup), [(6,)])
            self.assertEqual(self.rows('SELECT sum(is_operator) FROM users'), [(2,)])
            self.assertEqual(self.rows('PRAGMA foreign_key_check(users)'), [])
