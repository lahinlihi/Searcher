"""회사 스키마와 회사 이관 전의 기존 앱 호환성."""
import sqlite3
from contextlib import closing
from datetime import date

import pytest
from flask import Flask
from sqlalchemy.exc import IntegrityError

from database import User, db, init_db


def test_cli_and_orm_create_equivalent_tables(app):
    from company_schema import create_company_tables, ensure_user_columns

    def schema(conn, table):
        columns = {r[1]: r[2:] for r in conn.execute(f'PRAGMA table_info({table})')}
        fks = {tuple(r[2:5]) for r in conn.execute(f'PRAGMA foreign_key_list({table})')}
        unique = {tuple(c[2] for c in conn.execute(f'PRAGMA index_info("{r[1]}")'))
                  for r in conn.execute(f'PRAGMA index_list({table})') if r[2]}
        return columns, fks, unique

    with closing(sqlite3.connect(':memory:')) as cli, db.engine.connect() as orm:
        cli.execute('CREATE TABLE users(id INTEGER PRIMARY KEY)')
        create_company_tables(cli)
        ensure_user_columns(cli)
        raw = orm.connection.driver_connection
        for table in ('companies', 'company_payments'):
            assert schema(cli, table) == schema(raw, table)
        for field in ('company_id', 'is_operator'):
            assert schema(cli, 'users')[0][field] == schema(raw, 'users')[0][field]
        assert schema(cli, 'users')[1] == schema(raw, 'users')[1] == {('companies', 'company_id', 'id')}


def test_legacy_startup_is_additive_and_repeatable(tmp_path):
    path = tmp_path / 'legacy.db'
    with closing(sqlite3.connect(path)) as conn:
        conn.executescript("""
            CREATE TABLE users (
                id INTEGER PRIMARY KEY, username TEXT UNIQUE NOT NULL, password_hash TEXT,
                role TEXT, created_at DATETIME, email TEXT, status TEXT, last_login_at DATETIME,
                kakao_id TEXT, google_id TEXT, naver_id TEXT, email_verify_code TEXT, email_verify_expiry DATETIME
            );
            INSERT INTO users (id, username, role, status) VALUES (42, 'old', 'admin', 'active');
        """)
    for _ in range(2):
        app = Flask(__name__)
        app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///' + path.as_posix()
        init_db(app)
        with app.app_context():
            old = db.session.get(User, 42)
            assert old.role == 'admin' and old.can_view_trends
            assert old.company_id is None and old.is_operator is False
            assert {'is_operator', 'company_id'}.isdisjoint(old.to_dict())
            assert db.session.execute(db.text('SELECT count(*) FROM companies')).scalar_one() == 0
            if User.query.count() == 1:
                db.session.add(User(username='new'))
                db.session.commit()
            assert User.query.count() == 2
            db.session.remove()
            db.engine.dispose()


@pytest.mark.parametrize('bad', [
    {'name': 'First'}, {'slug': 'first'}, {'slug': 'BAD'}, {'slug': 'a.b'}, {'slug': ''},
    {'slug': '회사'}, {'status': 'expired'}, {'seat_limit': -1}, {'seat_limit': 1.5},
    {'period_start': date(2027, 2, 1), 'period_end': date(2027, 1, 31)},
])
def test_company_constraints(app, bad):
    from database import Company
    db.session.add(Company(name='First', slug='first', plan_code='basic', seat_limit=2))
    db.session.commit()
    fields = dict(name='Second', slug='second-2', plan_code='pro', seat_limit=3)
    db.session.add(Company(**(fields | bad)))
    with pytest.raises(IntegrityError):
        db.session.commit()
    db.session.rollback()


def test_plan_code_is_validated_on_creation_and_change(app, monkeypatch):
    from company_schema import PLAN_CATALOG
    from database import Company

    with pytest.raises(ValueError, match='plan_code'):
        Company(plan_code='unknown')
    company = Company(name='First', slug='first', plan_code='basic', seat_limit=2)
    db.session.add(company)
    db.session.commit()
    with pytest.raises(ValueError, match='plan_code'):
        company.plan_code = 'unknown'
    assert company.plan_code == 'basic'

    # 표를 다시 만들지 않고도 새 요금제 코드를 쓸 수 있어야 한다.
    monkeypatch.setitem(PLAN_CATALOG, 'future', PLAN_CATALOG['basic'])
    company.plan_code = 'future'
    db.session.commit()
    assert company.plan_code == 'future'


@pytest.mark.parametrize('bad', [
    {'request_key': 'key'}, {'request_key': ''}, {'method': 'cash'}, {'amount': 1.25},
    {'amount': -1}, {'period_end': date(2026, 12, 1)}, {'recorded_by': None},
])
def test_payment_constraints(app, make_user, bad):
    from database import Company, CompanyPayment
    actor = make_user()
    company = Company(name='First', slug='first', plan_code='basic', seat_limit=2)
    db.session.add(company)
    db.session.flush()
    fields = dict(company_id=company.id, recorded_by=actor.id, paid_on=date(2026, 12, 25),
                  period_start=date(2027, 1, 1), period_end=date(2027, 1, 31), method='transfer', amount=100)
    db.session.add(CompanyPayment(**fields, request_key='key'))
    db.session.commit()
    db.session.add(CompanyPayment(**(fields | {'request_key': 'other'} | bad)))
    with pytest.raises(IntegrityError):
        db.session.commit()
    db.session.rollback()
