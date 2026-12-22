"""회사 접근 범위, 좌석과 입금의 원자성. 같은 임시 파일에 독립 연결을 경합시킨다."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import FrozenInstanceError
from datetime import date
from threading import Barrier

import pytest
from sqlalchemy.exc import IntegrityError

import access
from database import Company, CompanyPayment, User, db


def company(name='one', seats=2, **kw):
    row = Company(name=name, slug=name, plan_code='basic', seat_limit=seats, **kw)
    db.session.add(row)
    db.session.commit()
    return row


def member(org, name, **kw):
    user = User(username=name, company_id=org.id if org else None, **kw)
    db.session.add(user)
    db.session.commit()
    return user


def test_scope_is_frozen_and_refreshes_authority_from_database(app):
    org = company()
    user = member(org, 'someone', role='admin')
    scope = access.resolve_scope(user)
    assert scope == access.Scope(user.id, org.id, 'admin', False, 'active')
    assert access.can_write(scope)
    with pytest.raises(FrozenInstanceError):
        scope.role = 'user'
    with db.engine.begin() as conn:
        conn.execute(db.text("UPDATE users SET role='moderator', is_operator=1"))
        conn.execute(db.text("UPDATE companies SET status='readonly'"))
    scope = access.resolve_scope(user)
    assert scope == access.Scope(user.id, org.id, 'moderator', True, 'readonly')
    assert not access.can_write(scope)


@pytest.mark.parametrize('status,org_status,reason', [
    ('pending', 'active', 'inactive_user'), ('suspended', 'active', 'inactive_user'),
    ('active', None, 'missing_company'), ('active', 'suspended', 'suspended_company'),
])
def test_scope_denial_has_reason_even_for_operator(app, status, org_status, reason):
    org = company(status=org_status) if org_status else None
    user = member(org, 'someone', status=status, is_operator=True)
    assert access.resolve_scope(user) is None
    assert access.resolve_scope_with_reason(user) == (None, reason)
    assert not access.can_write(None)


def test_deleted_user_and_unsaved_identity_are_denied(app):
    user = member(company(), 'old')
    uid = user.id
    with db.engine.begin() as conn:
        conn.execute(db.text('DELETE FROM users'))
    assert access.resolve_scope(user) is None
    assert access.resolve_scope(None) is None
    assert access.resolve_scope(User(id=uid)) is None


def test_seats_count_only_active_members_of_target_company(app):
    a, b = company(), company('two')
    first = member(a, 'first', role='admin', is_operator=True)
    pending = member(a, 'pending', status='pending')
    suspended = member(a, 'suspended', status='suspended')
    outsider = member(b, 'other', status='pending')
    member(b, 'active-elsewhere')
    assert (access.seats_used(a.id), access.seats_left(a.id)) == (1, 1)
    assert not access.activate_member(a.id, outsider)
    assert access.activate_member(a.id, pending)
    assert not access.activate_member(a.id, suspended)
    assert (access.seats_used(a.id), access.seats_left(a.id)) == (2, 0)
    first.status = 'suspended'
    db.session.commit()
    assert access.activate_member(a.id, suspended)
    assert outsider.status == 'pending'
    assert suspended.status == 'active'


@pytest.mark.parametrize('status', ['suspended', 'readonly'])
def test_inactive_company_cannot_activate_members(app, status):
    org = company(status=status)
    user = member(org, 'candidate', status='pending')
    assert not access.activate_member(org.id, user)
    assert user.status == 'pending'


def race(app, operation):
    gate = Barrier(2, timeout=10)

    def worker(i):
        with app.app_context():
            gate.wait()
            return operation(i)

    with ThreadPoolExecutor(max_workers=2) as pool:
        return list(pool.map(worker, (0, 1)))


def test_concurrent_last_seat_has_one_winner(app):
    org = company(seats=1)
    cid = org.id
    ids = [member(org, name, status='pending').id for name in ('alice', 'bob')]
    result = race(app, lambda i: access.activate_member(cid, db.session.get(User, ids[i])))
    assert sorted(result) == [False, True]
    assert access.seats_used(cid) == 1
    assert User.query.filter_by(status='pending').count() == 1


@pytest.fixture
def payment(app):
    operator = member(company('platform'), 'operator', is_operator=True)
    target = company('customer', period_start=date(2026, 12, 1), period_end=date(2026, 12, 31))
    return dict(company_id=target.id, amount=12345, paid_on=date(2026, 12, 22), method='transfer',
                period_start=date(2027, 1, 1), period_end=date(2027, 1, 31),
                recorded_by=operator.id, request_key='payment-1', reference='invoice', note='note')


def test_payment_replay_is_exact_and_cannot_reverse_a_later_extension(payment):
    first = access.record_payment(**payment)
    assert access.record_payment(**payment).id == first.id
    assert CompanyPayment.query.count() == 1
    assert (first.period_start, first.period_end) == (date(2027, 1, 1), date(2027, 1, 31))
    assert (first.reference, first.note, first.recorded_by) == ('invoice', 'note', payment['recorded_by'])
    target = db.session.get(Company, payment['company_id'])
    assert target.period_end == date(2027, 1, 31)
    access.record_payment(**(payment | dict(request_key='payment-2', period_start=date(2027, 2, 1),
                                            period_end=date(2027, 2, 28))))
    assert access.record_payment(**payment).id == first.id
    assert target.period_end == date(2027, 2, 28)
    assert CompanyPayment.query.count() == 2


def test_duplicate_payment_key_cannot_be_reused_for_another_payload(payment):
    access.record_payment(**payment)
    with pytest.raises(ValueError):
        access.record_payment(**(payment | dict(amount=12346)))
    with pytest.raises(ValueError):
        access.record_payment(**(payment | dict(company_id=company('third').id)))
    assert CompanyPayment.query.count() == 1


def test_payment_needs_current_operator_and_an_extension(payment):
    other = member(company('third'), 'admin', role='admin')
    with pytest.raises(PermissionError):
        access.record_payment(**(payment | dict(recorded_by=other.id)))
    with pytest.raises(ValueError):
        access.record_payment(**(payment | dict(period_start=date(2026, 12, 1), period_end=date(2026, 12, 31))))
    assert CompanyPayment.query.count() == 0


def test_company_update_failure_rolls_back_payment(payment):
    db.session.execute(db.text("""CREATE TRIGGER fail_extension BEFORE UPDATE OF period_end ON companies
                                   BEGIN SELECT RAISE(ABORT, 'extension failed'); END"""))
    db.session.commit()
    with pytest.raises(IntegrityError):
        access.record_payment(**payment)
    assert CompanyPayment.query.count() == 0
    assert db.session.get(Company, payment['company_id']).period_end == date(2026, 12, 31)


def test_simultaneous_payment_retries_share_one_receipt(app, payment):
    ids = race(app, lambda _: access.record_payment(**payment).id)
    assert ids[0] == ids[1]
    assert CompanyPayment.query.count() == 1
    assert db.session.get(Company, payment['company_id']).period_end == date(2027, 1, 31)
