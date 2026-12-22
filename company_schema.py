"""회사 이관과 앱 시작이 공유하는 SQLite 스키마. 서버나 Flask 앱을 불러오지 않는다."""

# 제품 계약서 63절의 미확정 초안. None은 협의 대상이다.
PLAN_CATALOG = {
    'basic': dict(seat_limit=5, monthly_ai_quota=5, monthly_krw=39000, annual_krw=390000),
    'pro': dict(seat_limit=10, monthly_ai_quota=50, monthly_krw=129000, annual_krw=1290000),
    'enterprise': dict(seat_limit=30, monthly_ai_quota=None, monthly_krw=None, annual_krw=None),
}

COMPANY_CHECKS = (
    "length(trim(name)) > 0",
    "length(slug) > 0 AND slug NOT GLOB '*[^a-z0-9-]*' AND instr(slug, char(0)) = 0",
    "status IN ('active', 'readonly', 'suspended')",
    "typeof(seat_limit) = 'integer' AND seat_limit >= 0",
    "period_start <= period_end",
)
PAYMENT_CHECKS = (
    "typeof(amount) = 'integer' AND amount > 0",
    "method IN ('transfer', 'card', 'other')",
    "length(trim(request_key)) > 0",
    "period_start <= period_end",
)


def ensure_user_columns(conn):
    """원시 SQLite 연결로 호출한다. 기존 열의 오류를 '이미 있음'으로 간주하지 않는다."""
    columns = {row[1] for row in conn.execute('PRAGMA table_info(users)')}
    if 'company_id' not in columns:
        conn.execute('ALTER TABLE users ADD COLUMN company_id INTEGER REFERENCES companies(id)')
    if 'is_operator' not in columns:
        conn.execute('ALTER TABLE users ADD COLUMN is_operator BOOLEAN NOT NULL DEFAULT 0 '
                     'CHECK (is_operator IN (0, 1))')


def create_company_tables(conn):
    """앱 시작 전에 이관할 때 필요한 두 표만 만든다. SQLAlchemy 모델과의 일치는 테스트한다."""
    company_checks = ', '.join(f'CHECK ({expr})' for expr in COMPANY_CHECKS)
    payment_checks = ', '.join(f'CHECK ({expr})' for expr in PAYMENT_CHECKS)
    conn.execute(f"""
        CREATE TABLE IF NOT EXISTS companies (
            id INTEGER PRIMARY KEY NOT NULL, name VARCHAR(200) NOT NULL UNIQUE, slug VARCHAR(100) NOT NULL UNIQUE,
            status VARCHAR(20) NOT NULL DEFAULT 'active', plan_code VARCHAR(30) NOT NULL, seat_limit INTEGER NOT NULL,
            period_start DATE, period_end DATE, created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP, {company_checks})
    """)
    conn.execute(f"""
        CREATE TABLE IF NOT EXISTS company_payments (
            id INTEGER PRIMARY KEY NOT NULL, company_id INTEGER NOT NULL REFERENCES companies(id),
            amount INTEGER NOT NULL, paid_on DATE NOT NULL, period_start DATE NOT NULL, period_end DATE NOT NULL,
            method VARCHAR(20) NOT NULL, reference TEXT, note TEXT, recorded_by INTEGER NOT NULL REFERENCES users(id),
            request_key TEXT NOT NULL UNIQUE, created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP, {payment_checks})
    """)
