"""회사 접근 범위와 좌석·입금 처리. HTTP 요청이나 로그인 세션에 의존하지 않는다."""
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date

from sqlalchemy import func, inspect, select, text
from sqlalchemy.orm import Session

from database import Company, CompanyPayment, User, db


@dataclass(frozen=True)
class Scope:
    user_id: int
    company_id: int
    role: str
    is_operator: bool
    company_status: str


def _user_id(user):
    # 만료된 ORM 객체를 읽어 재조회하거나 저장 전 객체의 임의 id를 신뢰하지 않는다.
    identity = inspect(user).identity if isinstance(user, User) else None
    return identity[0] if identity else None


def _resolve(session, user_id):
    if user_id is None:
        return None, 'missing_user'
    # 캐시된 역할·소속 대신 같은 SELECT에서 현재 계정과 회사 상태를 읽는다.
    row = session.execute(
        select(User.status, User.role, User.is_operator, Company.id, Company.status)
        .select_from(User).outerjoin(Company, User.company_id == Company.id)
        .where(User.id == user_id).execution_options(autoflush=False)
    ).one_or_none()
    if row is None:
        return None, 'missing_user'
    status, role, operator, company_id, company_status = row
    if status != 'active':
        return None, 'inactive_user'
    if company_id is None:
        return None, 'missing_company'
    if company_status not in ('active', 'readonly'):
        return None, 'suspended_company'
    return Scope(user_id, company_id, role, operator, company_status), None


def resolve_scope_with_reason(user: User | None) -> tuple[Scope | None, str | None]:
    """거절 사유를 표시할 호출자는 안정적인 사유 코드도 함께 받는다."""
    return _resolve(db.session, _user_id(user))


def resolve_scope(user: User | None) -> Scope | None:
    return resolve_scope_with_reason(user)[0]


def can_write(scope: Scope | None) -> bool:
    return scope is not None and scope.company_status == 'active'


def _seats(session, company_id):
    row = session.execute(
        select(Company.seat_limit, func.count(User.id)).select_from(Company)
        .outerjoin(User, (User.company_id == Company.id) & (User.status == 'active'))
        .where(Company.id == company_id).group_by(Company.id)
    ).one_or_none()
    if row is None:
        raise LookupError('Company not found')
    return row


def seats_used(company_id: int) -> int:
    return _seats(db.session, company_id)[1]


def seats_left(company_id: int) -> int:
    limit, used = _seats(db.session, company_id)
    return max(0, limit - used)


@contextmanager
def _writer():
    # SQLite의 SELECT FOR UPDATE는 잠금을 제공하지 않는다. 첫 조회 전에 쓰기 권한을
    # 확보하고, 호출자의 미저장 변경이 함께 커밋되지 않도록 별도 ORM 세션을 쓴다.
    with Session(db.engine, expire_on_commit=False) as session, session.begin():
        session.execute(text('BEGIN IMMEDIATE'))
        yield session


def _expire_cached(model, key, fields):
    """별도 트랜잭션이 바꾼 필드만 다음 조회 때 다시 읽는다."""
    cached = db.session.identity_map.get(Session.identity_key(model, key))
    if cached is not None:
        db.session.expire(cached, fields)


def activate_member(company_id: int, user: User) -> bool:
    """배정된 계정이 실제로 한 자리를 새로 사용한 경우에만 True."""
    uid = _user_id(user)
    if uid is None:
        return False
    with _writer() as session:
        company = session.get(Company, company_id)
        if company is None or company.status != 'active':
            return False
        member = session.get(User, uid)
        if member is None or member.company_id != company_id or member.status not in ('pending', 'suspended'):
            return False
        limit, used = _seats(session, company_id)
        if used >= limit:
            return False
        member.status = 'active'
    _expire_cached(User, uid, ['status'])
    return True


def record_payment(company_id: int, *, amount: int, paid_on: date, period_start: date,
                   period_end: date, method: str, recorded_by: int, request_key: str,
                   reference: str | None = None, note: str | None = None) -> CompanyPayment:
    """명시된 연장 기간을 기록한다. 같은 키의 동일 요청은 기존 입금 내역을 반환한다."""
    if not isinstance(request_key, str) or not request_key.strip():
        raise ValueError('A payment request key is required')
    if type(amount) is not int or amount <= 0:
        raise ValueError('Expected a positive integer amount in KRW')
    if any(type(value) is not date for value in (paid_on, period_start, period_end)) or period_start > period_end:
        raise ValueError('Invalid payment dates')
    fields = dict(company_id=company_id, amount=amount, paid_on=paid_on, period_start=period_start,
                  period_end=period_end, method=method, recorded_by=recorded_by, reference=reference, note=note)
    with _writer() as session:
        actor, _ = _resolve(session, recorded_by)
        if not can_write(actor) or not actor.is_operator:
            raise PermissionError('An active platform operator is required')
        previous = session.scalar(select(CompanyPayment).where(CompanyPayment.request_key == request_key))
        if previous is not None:
            if any(getattr(previous, key) != value for key, value in fields.items()):
                raise ValueError('Payment request key already used with different details')
            return previous
        company = session.get(Company, company_id)
        if company is None:
            raise LookupError('Company not found')
        if company.period_end is not None and period_end <= company.period_end:
            raise ValueError('Payment must extend the current period')
        payment = CompanyPayment(request_key=request_key, **fields)
        session.add(payment)
        session.flush()
        if company.period_start is None:
            company.period_start = period_start
        company.period_end = period_end
    _expire_cached(Company, company_id, ['period_start', 'period_end', 'updated_at'])
    return payment
