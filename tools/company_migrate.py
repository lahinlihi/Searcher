"""기존 회원을 최초 회사에 연결한다. 기본 동작은 임시 사본에 대한 예행연습이다.

8단계 전까지 서비스는 company_id를 읽지 않으므로 신규 가입자의 NULL 소속은 문제없다.
최초 회사만 있을 때 재실행하면 미배정 회원을 연결한다. 다음 단계부터 가입 시 소속을 명시한다.
"""
import argparse
from contextlib import closing
from pathlib import Path
import sqlite3
import sys

if __package__ in (None, ''):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from company_schema import PLAN_CATALOG, create_company_tables, ensure_user_columns


def _quote(name):
    return '"' + name.replace('"', '""') + '"'


def _counts(conn):
    tables = conn.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")
    return {name: conn.execute(f'SELECT count(*) FROM {_quote(name)}').fetchone()[0] for name, in tables}


def _report_orphans(conn, tables):
    # 개인 메일 등 ORM 밖에서 만든 표도 포함한다. 본문·이메일·토큰은 출력하지 않는다.
    print('Table | NULL user_id | Missing user')
    without_rowid = {r[1] for r in conn.execute('PRAGMA table_list') if r[4]}
    for name in tables:
        table = _quote(name)
        columns = {r[1].lower() for r in conn.execute(f'PRAGMA table_info({table})')}
        if 'user_id' not in columns:
            continue
        nulls, missing = conn.execute(f"""
            SELECT count(*) - count(t.user_id), count(t.user_id) - count(u.id)
            FROM {table} AS t LEFT JOIN users AS u ON u.id = t.user_id
        """).fetchone()
        print(f'{name} | {nulls} | {missing}')
        if nulls or missing:
            rowid = 'NULL' if name in without_rowid else 't.rowid'
            for rid, uid in conn.execute(f"""
                    SELECT {rowid}, t.user_id FROM {table} AS t
                    LEFT JOIN users AS u ON u.id = t.user_id WHERE u.id IS NULL"""):
                print(f"  {name} rowid={rid if rid is not None else '-'} user_id={uid if uid is not None else 'NULL'}")


def _check_counts(before, after, created):
    print('Table | Before | After')
    errors = []
    for table in sorted(before.keys() | after.keys()):
        old, new = before.get(table, 0), after.get(table, 0)
        print(f'{table} | {old} | {new}')
        expected = old + (1 if table == 'companies' and created else 0)
        if new != expected or table not in after:
            errors.append(table)
    if errors:
        raise ValueError('Unexpected row count change: ' + ', '.join(errors))


def _print_users(rows, company_id):
    print('User | Role | Status | Company | Operator')
    for uid, role, status, operator in rows:
        print(f'{uid} | {role} | {status} | {company_id} | {operator}')


def _migrate(conn, args):
    before = _counts(conn)
    if 'users' not in before:
        raise ValueError('Expected an existing users table')
    _report_orphans(conn, before)
    create_company_tables(conn)
    ensure_user_columns(conn)
    user_keys = {row[2:5] for row in conn.execute('PRAGMA foreign_key_list(users)')}
    if ('companies', 'company_id', 'id') not in user_keys:
        raise ValueError('users.company_id must reference companies.id')
    companies = conn.execute('SELECT id, name, slug, plan_code, seat_limit FROM companies').fetchall()
    created = not companies
    assigned = operators = 0
    if created:
        accounts = conn.execute('SELECT id, role, status FROM users ORDER BY id').fetchall()
        plan = args.plan_code
        limit = args.seat_limit
        if limit is None:
            limit = PLAN_CATALOG[plan]['seat_limit']
        if conn.execute('SELECT 1 FROM users WHERE company_id IS NOT NULL LIMIT 1').fetchone():
            raise ValueError('Existing company references without a company')
        company_id = conn.execute(
            'INSERT INTO companies(name, slug, plan_code, seat_limit) VALUES (?, ?, ?, ?)',
            (args.name, args.slug, plan, limit),
        ).lastrowid
        assigned = conn.execute("""
            UPDATE users SET company_id = ?,
                is_operator = CASE WHEN role = 'admin' AND status = 'active' THEN 1 ELSE 0 END
        """, (company_id,)).rowcount
    else:
        members = conn.execute("""
            SELECT id, role, status, is_operator FROM users WHERE company_id IS NULL ORDER BY id
        """).fetchall()
        if len(companies) > 1:
            print(f'Unassigned users: {len(members)}')
            _print_users(members, 'NULL')
            raise ValueError('Multiple companies exist. Cannot infer company membership.')
        if companies[0][1:3] != (args.name, args.slug):
            raise ValueError('Existing companies do not match the single founding company')
        company_id, _, _, plan, limit = companies[0]
        # 재실행은 소속만 채운다. 신규 관리자에게도 운영 권한을 부여하지 않는다.
        if members:
            assigned = conn.execute('UPDATE users SET company_id = ? WHERE company_id IS NULL',
                                    (company_id,)).rowcount

    _check_counts(before, _counts(conn), created)
    if created:
        expected = [(uid, role, status, int(role == 'admin' and status == 'active'))
                    for uid, role, status in accounts]
        members = conn.execute('SELECT id, role, status, is_operator FROM users ORDER BY id').fetchall()
        if members != expected:
            raise ValueError('Unexpected change to users or operator mapping')
        operators = sum(row[3] for row in members)
    if conn.execute('SELECT 1 FROM users WHERE company_id IS NOT ? LIMIT 1', (company_id,)).fetchone():
        raise ValueError('Unassigned or mismatched company membership')
    if conn.execute('PRAGMA foreign_key_check(company_payments)').fetchone():
        raise ValueError('Invalid company payment reference')
    active = conn.execute("SELECT count(*) FROM users WHERE status = 'active'").fetchone()[0]
    if active > limit:
        raise ValueError(f'Active members ({active}) exceed seat limit ({limit})')
    if created or assigned:
        _print_users(members, company_id)
    print(f'{args.name} ({args.slug}) | plan={plan} | assigned={assigned} | '
          f'operators={operators} | seats={active}/{limit}')
    if not created and not assigned:
        print('No changes.')


def _backup(uri, path):
    # 쓰기 잠금을 잡은 연결 자체에서 backup()을 호출하면 완료되지 않는다.
    # 두 번째 읽기 전용 연결은 같은 시점의 커밋된 WAL 내용까지 읽는다.
    path = path.absolute()
    suffixes = ('-journal', '-wal', '-shm')
    # Windows는 파일명 끝의 공백과 마침표를 무시한다.
    if path.name.rstrip(' .').lower().endswith(suffixes) or any(Path(str(path) + s).exists() for s in suffixes):
        raise ValueError('Backup path conflicts with SQLite journal files')
    with path.open('xb'):
        pass
    with closing(sqlite3.connect(uri + '?mode=ro', uri=True)) as source, \
            closing(sqlite3.connect(path)) as dest:
        source.backup(dest)
        if dest.execute('PRAGMA quick_check').fetchall() != [('ok',)]:
            raise ValueError('Backup integrity check failed')
    print(f'Backup verified: {path}')


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--db', type=Path, required=True)
    parser.add_argument('--name', required=True)
    parser.add_argument('--slug', required=True)
    parser.add_argument('--plan-code', choices=PLAN_CATALOG, required=True)
    parser.add_argument('--seat-limit', type=int, help='Override the draft plan seat limit')
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--backup', type=Path, help='New backup file, required for --apply')
    args = parser.parse_args(argv)
    if args.apply and not args.backup:
        parser.error('--apply requires --backup with a new path')
    try:
        uri = args.db.resolve(strict=True).as_uri()
        target = uri + '?mode=rw' if args.apply else ''
        with closing(sqlite3.connect(target, uri=True, timeout=30)) as conn, conn:
            if not args.apply:
                print('DRY RUN | projected changes on a temporary copy')
                with closing(sqlite3.connect(uri + '?mode=ro', uri=True)) as source:
                    source.backup(conn)
            conn.execute('PRAGMA foreign_keys=ON')
            conn.execute('BEGIN IMMEDIATE')
            if args.apply:
                _backup(uri, args.backup)
            _migrate(conn, args)
        print('Committed.' if args.apply else 'Source unchanged.')
        return 0
    except (OSError, sqlite3.Error, ValueError) as exc:
        print(f'Migration failed: {exc}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    sys.stderr.reconfigure(encoding='utf-8')
    sys.exit(main())
