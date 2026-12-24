"""나라장터 용역 낙찰·계약 전용 저장소. Flask와 공고 DB에 의존하지 않는다."""
import calendar
from contextlib import closing, contextmanager, nullcontext
from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
import re
import sqlite3
import time
from urllib.parse import parse_qs, urlsplit

DB_PATH = Path(__file__).resolve().parent / 'data' / 'awards.db'

CONTRACT_WINDOWS = 20
HISTORY_MONTHS = 60


def history_floor(today, months=HISTORY_MONTHS):
    year, month = divmod(today.year * 12 + today.month - 1 - months, 12)
    return date(year, month + 1, min(today.day, calendar.monthrange(year, month + 1)[1]))


_SCHEMA = """
CREATE TABLE IF NOT EXISTS award_results (
    notice_no TEXT NOT NULL, notice_order TEXT NOT NULL, classification_no TEXT NOT NULL,
    rebid_no TEXT NOT NULL, name TEXT, winner_name TEXT, winner_bizno TEXT,
    amount INTEGER, rate REAL, participants INTEGER, opening_at TEXT,
    agency_code TEXT, agency_name TEXT, final_date TEXT, registered_at TEXT,
    PRIMARY KEY(notice_no, notice_order, classification_no, rebid_no)
);
CREATE INDEX IF NOT EXISTS award_biz ON award_results(winner_bizno);
CREATE INDEX IF NOT EXISTS award_winner ON award_results(winner_name COLLATE NOCASE, winner_bizno);
CREATE INDEX IF NOT EXISTS award_agency ON award_results(agency_code);
CREATE INDEX IF NOT EXISTS award_agency_name ON award_results(agency_name);
CREATE INDEX IF NOT EXISTS award_date ON award_results(final_date);
CREATE INDEX IF NOT EXISTS award_event_date
    ON award_results(coalesce(nullif(final_date,''),substr(opening_at,1,10)));
CREATE TABLE IF NOT EXISTS contracts (
    contract_no TEXT PRIMARY KEY NOT NULL, name TEXT, business_division TEXT, method TEXT,
    conclusion_date TEXT, period TEXT, total_amount INTEGER, this_term_amount INTEGER,
    notice_no TEXT, request_no TEXT, agency_code TEXT, agency_name TEXT, jurisdiction TEXT,
    classification_no TEXT, classification_name TEXT, middle_name TEXT, large_name TEXT,
    joint_flag TEXT, long_term TEXT, detail_url TEXT, registered_at TEXT, changed_at TEXT,
    corp_list_raw TEXT, demand_list_raw TEXT, unparsed INTEGER NOT NULL DEFAULT 0,
    decided_no TEXT NOT NULL DEFAULT '', base_no TEXT NOT NULL DEFAULT '',
    change_order INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS contract_notice ON contracts(notice_no);
CREATE INDEX IF NOT EXISTS contract_date ON contracts(conclusion_date);
CREATE TABLE IF NOT EXISTS contract_parties (
    contract_no TEXT NOT NULL REFERENCES contracts ON DELETE CASCADE,
    position INTEGER NOT NULL, bizno TEXT, name TEXT, role TEXT, participation TEXT, share REAL,
    PRIMARY KEY(contract_no, position)
);
CREATE INDEX IF NOT EXISTS party_biz ON contract_parties(bizno, contract_no);
CREATE INDEX IF NOT EXISTS party_name ON contract_parties(name COLLATE NOCASE, bizno);
CREATE TABLE IF NOT EXISTS contract_demand_agencies (
    contract_no TEXT NOT NULL REFERENCES contracts ON DELETE CASCADE,
    position INTEGER NOT NULL, code TEXT, name TEXT, agency_type TEXT,
    PRIMARY KEY(contract_no, position)
);
CREATE INDEX IF NOT EXISTS demand_code ON contract_demand_agencies(code, contract_no);
CREATE INDEX IF NOT EXISTS demand_name ON contract_demand_agencies(name, contract_no);
CREATE TABLE IF NOT EXISTS award_fetch_windows (
    api TEXT NOT NULL, window_start TEXT NOT NULL, window_end TEXT NOT NULL,
    status TEXT NOT NULL, total_count INTEGER, rows_saved INTEGER DEFAULT 0,
    new_rows INTEGER DEFAULT 0, pages INTEGER DEFAULT 0, started_at TEXT,
    finished_at TEXT, error TEXT, skipped_rows INTEGER NOT NULL DEFAULT 0,
    has_saved INTEGER NOT NULL DEFAULT 0, settlement_key TEXT,
    PRIMARY KEY(api, window_start, window_end)
);
"""


_UPGRADES = {
    'contracts': {'unparsed': 'INTEGER NOT NULL DEFAULT 0', 'decided_no': "TEXT NOT NULL DEFAULT ''",
                  'base_no': "TEXT NOT NULL DEFAULT ''", 'change_order': 'INTEGER NOT NULL DEFAULT 0'},
    'award_fetch_windows': {'skipped_rows': 'INTEGER NOT NULL DEFAULT 0', 'has_saved': 'INTEGER NOT NULL DEFAULT 0',
                            'settlement_key': 'TEXT'},
}

# 업체·수요기관 후보에서 시작해 해당 기본번호 안에서만 찾는다. 전체 이력에 순위를 매기지 않는다.
_CURRENT = """
CREATE INDEX IF NOT EXISTS contract_unparsed ON contracts(contract_no) WHERE unparsed=1;
CREATE INDEX IF NOT EXISTS contract_versions
    ON contracts(base_no, change_order DESC, registered_at DESC, contract_no DESC, conclusion_date);
CREATE VIEW IF NOT EXISTS current_contracts AS
SELECT c.*, (
    SELECT coalesce(min(CASE WHEN v.change_order=0 THEN nullif(v.conclusion_date,'') END),
                    min(nullif(v.conclusion_date,'')))
    FROM contracts v WHERE v.base_no=c.base_no
) AS origin_date
FROM contracts c WHERE c.contract_no=(
    SELECT v.contract_no FROM contracts v WHERE v.base_no=c.base_no
    ORDER BY v.change_order DESC, v.registered_at DESC, v.contract_no DESC LIMIT 1
);
"""


def _identity(no, decided, url):
    if not re.fullmatch('[A-Za-z0-9]{13}[0-9]{2}', decided):
        try:
            params = parse_qs(urlsplit(url).query)
        except ValueError:
            params = {}
        base = params.get('ctrtNo', [''])[0]
        order = params.get('ctrtChgOrd', [''])[0]
        if not re.fullmatch('[A-Za-z0-9]{13}', base) or not re.fullmatch('[0-9]{2}', order):
            return '', no, 0
        decided = base + order
    return decided, decided[:13], int(decided[13:])


def _missing_columns(c):
    for table, columns in _UPGRADES.items():
        existing = {r['name'] for r in c.execute(f'PRAGMA table_info({table})')}
        for key, definition in columns.items():
            if key not in existing:
                yield table, key, definition


def _has_names(c):
    return c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='award_search_names'").fetchone()


def _index_names(c):
    # 부분 문자열 검사는 고유한 이름에만 한다. 실제 조회 때 최신 계약·낙찰과 다시 대조한다.
    c.execute("""CREATE TABLE award_search_names (
                 kind TEXT NOT NULL, name TEXT NOT NULL, PRIMARY KEY(kind,name)) WITHOUT ROWID""")
    for table, field, kind in (
        ('contract_parties', 'name', 'company'), ('contract_demand_agencies', 'name', 'agency'),
        ('award_results', 'winner_name', 'company'), ('award_results', 'agency_name', 'agency'),
    ):
        c.execute(f"""INSERT OR IGNORE INTO award_search_names
                      SELECT DISTINCT ?, {field} FROM {table} WHERE {field}<>''""", (kind,))
        for action, event in [('add', 'INSERT'), ('edit', f'UPDATE OF {field}')]:
            c.execute(f"""CREATE TRIGGER IF NOT EXISTS {table}_{field}_{action}
                          AFTER {event} ON {table} WHEN new.{field}<>''
                          BEGIN
                              INSERT INTO award_search_names VALUES ('{kind}',new.{field}) ON CONFLICT DO NOTHING;
                          END""")


def _upgrade(c):
    if not any(_missing_columns(c)) and _has_names(c):
        return
    # 수집기와 화면이 동시에 열 수 있어 쓰기 잠금 후 다시 확인한다.
    with c:
        c.execute('BEGIN IMMEDIATE')
        missing = list(_missing_columns(c))
        for table, key, definition in missing:
            c.execute(f'ALTER TABLE {table} ADD COLUMN {key} {definition}')
        if any(key in ('decided_no', 'base_no', 'change_order') for _, key, _ in missing):
            c.execute('DROP TABLE IF EXISTS agency_activity')
            c.execute('DROP TABLE IF EXISTS company_contracts')
            rows = c.execute('SELECT contract_no, decided_no, detail_url FROM contracts ORDER BY rowid')
            while batch := rows.fetchmany(1000):
                c.executemany('UPDATE contracts SET decided_no=?, base_no=?, change_order=? WHERE contract_no=?',
                              [(*_identity(no, decided, url or ''), no) for no, decided, url in batch])
        if not _has_names(c):
            _index_names(c)


# 목록에 표시하는 날짜·금액을 필터와 기관 검색 집계에서도 그대로 쓴다.
CONTRACT_AMOUNT = 'CASE WHEN c.total_amount>0 THEN c.total_amount ELSE c.this_term_amount END'
AWARD_DATE = "coalesce(nullif(a.final_date,''),substr(a.opening_at,1,10))"
AMOUNT_LEVELS = (1, 5, 10, 50)


# 현재 차수를 먼저 정한 뒤 같은 기본번호의 다른 버전만 역순으로 확인한다.
# CROSS JOIN으로 사업자번호 전체 대신 해당 기본번호의 짧은 차수 목록부터 읽는다.
_SHARE = """CASE WHEN p.participation='단독' THEN 100 WHEN p.share>0 THEN p.share
    WHEN p.bizno<>'' AND c.base_no<>'' THEN (
        SELECT x.share FROM contracts v CROSS JOIN contract_parties x ON x.contract_no=v.contract_no
        WHERE v.base_no=c.base_no AND v.contract_no<>c.contract_no AND x.bizno=p.bizno AND x.share>0
        ORDER BY v.change_order DESC,v.registered_at DESC,v.contract_no DESC LIMIT 1
    ) END"""
_ONE_PARTY = """(p.bizno='' OR p.position=(SELECT min(x.position) FROM contract_parties x
                 WHERE x.contract_no=p.contract_no AND x.bizno=p.bizno))"""


_COMPANY_CONTRACTS = f"""
    SELECT p.bizno, p.contract_no, p.position, p.rowid, p.name, c.conclusion_date,
           {CONTRACT_AMOUNT}, {_SHARE}, {_ONE_PARTY}
    FROM current_contracts c CROSS JOIN contract_parties p USING(contract_no)
    WHERE p.bizno IS NOT NULL
"""


def _upgrade_companies(c):
    """검색용으로 현재 차수의 참여 내역만 보관한다. 같은 번호의 다른 역할도 상호 검색에는 쓴다."""
    def exists():
        return c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='company_contracts'").fetchone()

    if exists():
        return
    with c:
        c.execute('PRAGMA busy_timeout=120000')
        c.execute('BEGIN IMMEDIATE')
        c.execute('PRAGMA busy_timeout=10000')
        if exists():
            return
        # 최초 한 번만 페이지 캐시 한도를 64MiB로 늘려 계약별 무작위 읽기를 줄인다.
        previous_cache = c.execute('PRAGMA cache_size').fetchone()[0]
        c.execute('PRAGMA cache_size=-65536')
        c.execute("""CREATE TABLE company_contracts (
            bizno TEXT NOT NULL, contract_no TEXT NOT NULL REFERENCES contracts ON DELETE CASCADE,
            position INTEGER NOT NULL, item_id INTEGER NOT NULL, name TEXT, date TEXT,
            amount INTEGER, share REAL, counted INTEGER NOT NULL,
            PRIMARY KEY(bizno,contract_no,position)) WITHOUT ROWID""")
        c.execute('INSERT INTO company_contracts ' + _COMPANY_CONTRACTS)
        c.execute('CREATE INDEX company_name ON company_contracts(name COLLATE NOCASE,bizno)')
        c.execute('CREATE INDEX company_contract ON company_contracts(contract_no)')
        c.execute(f"""CREATE INDEX IF NOT EXISTS award_search_biz ON award_results(
            winner_bizno, winner_name, {AWARD_DATE.replace('a.', '')}, amount)""")
    c.execute(f'PRAGMA cache_size={previous_cache}')


class _LatestName:
    """기존 이름 우선순위를 한 번에 비교해 전체 이력의 정렬을 생략한다."""
    def __init__(self):
        self.best = ()

    def step(self, name, day, kind, item_id):
        candidate = (bool(name), day or '', kind, item_id, name)
        if candidate > self.best:
            self.best = candidate

    def finalize(self):
        return self.best[-1]


def _band(amount):
    return 'CASE ' + ' '.join(f'WHEN {amount}>={n * 100_000_000} THEN {n}'
                              for n in reversed(AMOUNT_LEVELS)) + ' ELSE 0 END'


# 같은 계약에 같은 수요기관이 두 번 나와도 한 건이다. 낙찰은 분류·재입찰별로 한 건이다.
_ACTIVITY = {
    'contract': f"""SELECT c.contract_no, d.name, coalesce(substr(c.conclusion_date,1,4),''),
                           {_band(CONTRACT_AMOUNT)}
                    FROM current_contracts c CROSS JOIN contract_demand_agencies d USING(contract_no)
                    WHERE d.name<>'' AND NOT EXISTS (
                        SELECT 1 FROM contract_demand_agencies x WHERE x.contract_no=d.contract_no
                        AND x.position<d.position AND x.name=d.name)""",
    'award': f"""SELECT a.rowid, a.agency_name, coalesce(substr({AWARD_DATE},1,4),''), {_band('a.amount')}
                 FROM award_results a WHERE a.agency_name<>''""",
}


def _upgrade_activity(c):
    def exists():
        return c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='agency_activity'").fetchone()

    if exists():
        return
    # 500만 행의 최초 집계는 일반 잠금 대기(10초)보다 길 수 있다.
    with c:
        c.execute('PRAGMA busy_timeout=120000')
        c.execute('BEGIN IMMEDIATE')
        c.execute('PRAGMA busy_timeout=10000')
        if exists():
            return
        c.execute("""CREATE TABLE agency_activity (
            name TEXT NOT NULL, year TEXT NOT NULL, band INTEGER NOT NULL, kind TEXT NOT NULL,
            entries INTEGER NOT NULL, PRIMARY KEY(name,year,band,kind)) WITHOUT ROWID""")
        for api, sql in _ACTIVITY.items():
            c.execute(f"""WITH events(id,name,year,band) AS ({sql})
                          INSERT INTO agency_activity SELECT name,year,band,?,count(*)
                          FROM events GROUP BY name,year,band""", (api,))


@contextmanager
def _track_activity(c, api, data):
    """원본 저장과 같은 트랜잭션에서 바뀐 기본번호(이전 번호 포함)나 낙찰 한 건만 대조한다."""
    if not c.in_transaction:
        c.execute('BEGIN IMMEDIATE')
    if api == 'contract':
        old = c.execute('SELECT base_no FROM contracts WHERE contract_no=:contract_no', data).fetchone()
        params = dict(data, old_base=old[0] if old else data['base_no'])
        condition = 'c.base_no IN (:base_no,:old_base)'
    else:
        params = data
        condition = ('a.notice_no=:notice_no AND a.notice_order=:notice_order AND '
                     'a.classification_no=:classification_no AND a.rebid_no=:rebid_no')

    def snapshot():
        return set(map(tuple, c.execute(_ACTIVITY[api] + ' AND ' + condition, params)))

    before = snapshot()
    changes = c.total_changes
    yield
    if api == 'contract' and c.total_changes != changes:
        # 이전 차수의 지분이 나중에 들어오거나 기본번호가 보완되어도 같은 트랜잭션에서 다시 계산한다.
        c.execute("""DELETE FROM company_contracts WHERE contract_no IN
                     (SELECT contract_no FROM contracts c WHERE """ + condition + ')', params)
        c.execute('INSERT INTO company_contracts ' + _COMPANY_CONTRACTS + ' AND ' + condition, params)
    after = snapshot()
    for _, name, year, band in before - after:
        key = (name, year, band, api)
        where = 'WHERE name=? AND year=? AND band=? AND kind=?'
        c.execute('UPDATE agency_activity SET entries=entries-1 ' + where, key)
        c.execute('DELETE FROM agency_activity ' + where + ' AND entries=0', key)
    for _, name, year, band in after - before:
        c.execute("""INSERT INTO agency_activity VALUES(?,?,?,?,1)
                     ON CONFLICT DO UPDATE SET entries=entries+1""", (name, year, band, api))


class _ShareTotal:
    """REAL 지분을 십진수로 복원해 0.5원 경계에서 합산 오차를 피한다."""
    def __init__(self):
        self.total = None

    def step(self, amount, share):
        if amount is not None and share is not None:
            self.total = (self.total or 0) + amount * Decimal(str(share))

    def finalize(self):
        if self.total is not None:
            return int((self.total / 100).to_integral_value(rounding=ROUND_HALF_UP))


def title_text(name):
    """한 글자 양옆에도 공백을 두어 두 글자 검색과 한 글자씩 띄어 쓴 AND도 trigram으로 찾는다."""
    return ' ' + ' '.join(name or '') + ' '


def _upgrade_titles(c, path, collector_locked):
    def ready():
        return c.execute("""SELECT count(*) FROM sqlite_master WHERE type='table'
                            AND name IN ('contract_titles','award_titles')""").fetchone()[0] == 2

    if ready():
        return
    # 최초 구축만 수집기의 실행 잠금과 직렬화한다. 수집기 자체는 첫 요청 전 이미 이 잠금을 잡았다.
    guard = nullcontext() if collector_locked else closing(sqlite3.connect(str(path) + '.lock', timeout=0.25))
    with guard as lock, c:
        if lock is not None:
            # 다른 수집기가 최초 구축 후에도 실행 잠금을 유지한다. 색인이 준비되면 바로 읽는다.
            deadline = time.monotonic() + 120
            while True:
                try:
                    lock.execute('BEGIN IMMEDIATE')
                    break
                except sqlite3.OperationalError as exc:
                    if exc.sqlite_errorcode != sqlite3.SQLITE_BUSY:
                        raise
                    if ready():
                        return
                    if time.monotonic() >= deadline:
                        raise
        c.execute('BEGIN IMMEDIATE')
        if ready():
            return
        for table, index in [('contracts', 'contract_titles'), ('award_results', 'award_titles')]:
            c.execute(f"""CREATE VIRTUAL TABLE {index} USING fts5(
                          title, tokenize='trigram', content='')""")
            c.execute(f"""INSERT INTO {index}(rowid,title)
                          SELECT rowid,title_text(name) FROM {table}""")
            add = f'INSERT INTO {index}(rowid,title) VALUES(new.rowid,title_text(new.name));'
            remove = (f"INSERT INTO {index}({index},rowid,title) "
                      f"VALUES('delete',old.rowid,title_text(old.name));")
            for suffix, event, action in (
                ('add', 'INSERT', add), ('remove', 'DELETE', remove),
                ('edit', 'UPDATE OF name', remove + add),
            ):
                condition = 'WHEN old.name IS NOT new.name' if suffix == 'edit' else ''
                c.execute(f"""CREATE TRIGGER {index}_{suffix} AFTER {event} ON {table}
                              {condition} BEGIN {action} END""")


@contextmanager
def connect(path=None, *, collector_locked=False):
    path = Path(path or DB_PATH)
    path.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(path, timeout=10)
    try:
        c.row_factory = sqlite3.Row
        c.create_function('title_text', 1, title_text, deterministic=True)
        c.create_aggregate('share_total', 2, _ShareTotal)
        c.create_aggregate('latest_name', 4, _LatestName)
        c.execute('PRAGMA foreign_keys=ON')
        # WAL이 아닌 사본을 동시에 열면 모드 전환에서 busy_timeout 없이 즉시 실패할 수 있다.
        for attempt in range(4):
            try:
                c.execute('PRAGMA journal_mode=WAL')
                break
            except sqlite3.OperationalError as exc:
                if exc.sqlite_errorcode != sqlite3.SQLITE_BUSY or attempt == 3:
                    raise
                time.sleep(0.05)
        c.executescript(_SCHEMA)
        _upgrade(c)
        c.executescript(_CURRENT)
        _upgrade_activity(c)
        _upgrade_companies(c)
        _upgrade_titles(c, path, collector_locked)
        with c:
            yield c
    finally:
        c.close()


class InvalidItem(ValueError):
    """SQL 실행 전에 발견한 항목 형식 오류."""


def _text(value):
    if isinstance(value, (dict, list)):
        raise InvalidItem('unexpected nested field')
    return '' if value is None else str(value).strip()


def bizno(value):
    number = re.sub(r'[-\s]', '', _text(value))
    return number if number.isascii() and number.isdigit() else ''


def _number(value, *, percent=False):
    try:
        n = Decimal(_text(value).replace(',', '').removesuffix('%'))
        if n.is_finite():
            if percent:
                return float(n) if 0 <= n <= 100 else None
            if -(2**63) <= n < 2**63 and n == n.to_integral_value():
                return int(n)
    except InvalidOperation:
        pass
    return None


def _day(value):
    digits = re.sub('[^0-9]', '', _text(value))[:8]
    try:
        return date.fromisoformat(digits).isoformat()
    except ValueError:
        return ''


def _stamp(value):
    digits = re.sub('[^0-9]', '', _text(value))
    day = _day(digits)
    if not day:
        return ''
    clock = digits[8:14].ljust(6, '0')
    return f'{day} {clock[:2]}:{clock[2:4]}:{clock[4:]}'


# 이름 안의 대괄호는 그대로 둔다. 다음 순번 앞에서만 나누고 원래 구분자도 보관한다.
_BOUNDARY = re.compile(r'(?<=\])(\s*(?:,\s*)?)(?=\[[0-9]+\^)')
_START = re.compile(r'\[[0-9]+\^')
_CORP_PUBLIC = {0, 1, 2, 3, 5, 6, 7, 9}
_AGENCY_PUBLIC = {0, 1, 2, 3}


def _parse_list(raw, *, corp):
    """읽힌 행, 개인정보를 비운 원문, 미판독 여부. 일부만 읽힌 목록도 미판독이다."""
    if raw is None or raw == '':
        return [], '', False
    if not isinstance(raw, str):
        return [], '[]', True
    width, keep = (10, _CORP_PUBLIC) if corp else (7, _AGENCY_PUBLIC)
    parts = _BOUNDARY.split(raw.strip())
    rows = []
    for i in range(0, len(parts), 2):
        group = parts[i]
        if not _START.match(group):
            # 위치를 알 수 없는 텍스트는 복사하지 않는다. 빈 목록과 구분해 재판독 때도 보류한다.
            parts[i] = '[]'
            continue
        closed = group.endswith(']')
        fields = group[1:].removesuffix(']').split('^')
        # 마지막 칸은 사업자번호 또는 기관 연락처다. 닫는 괄호 뒤의 미상 조각은 보관하지 않는다.
        tail, extra, _ = fields[-1].partition(']')
        fields[-1] = tail
        public = keep
        if len(fields) != width:
            # 칸이 밀리면 첫 비공개 값(4)도 앞당겨질 수 있다. 확실한 앞부분과 구분자만 남긴다.
            public = range(max(1, 4 - max(0, width - len(fields))))
        safe = '^'.join(v if j in public else '' for j, v in enumerate(fields))
        parts[i] = '[' + safe + ('][]' if extra else ']' if closed else '')
        if extra or not closed or len(fields) != width:
            continue
        p = [v.strip() for v in fields]
        if corp and (p[3] or p[9]):
            rows.append((bizno(p[9]), p[3], p[1], p[2], _number(p[6], percent=True)))
        elif not corp and (p[1] or p[2]):
            rows.append((p[1], p[2], p[3]))
    return rows, ''.join(parts), len(rows) != (len(parts) + 1) // 2


def parse_corps(raw):
    return _parse_list(raw, corp=True)[0]


def parse_agencies(raw):
    return _parse_list(raw, corp=False)[0]


def _award(row):
    return dict(notice_no=_text(row.get('bidNtceNo')), notice_order=_text(row.get('bidNtceOrd')),
                classification_no=_text(row.get('bidClsfcNo')), rebid_no=_text(row.get('rbidNo')),
                name=_text(row.get('bidNtceNm')), winner_name=_text(row.get('bidwinnrNm')),
                winner_bizno=bizno(row.get('bidwinnrBizno')), amount=_number(row.get('sucsfbidAmt')),
                rate=_number(row.get('sucsfbidRate'), percent=True), participants=_number(row.get('prtcptCnum')),
                opening_at=_stamp(row.get('rlOpengDt')), agency_code=_text(row.get('dminsttCd')),
                agency_name=_text(row.get('dminsttNm')), final_date=_day(row.get('fnlSucsfDate')),
                registered_at=_stamp(row.get('rgstDt')))


def _contract(row):
    def field(key):
        return _text(row.get(key))

    no, url = field('untyCntrctNo'), field('cntrctDtlInfoUrl')
    url = url if url.startswith('https://www.g2b.go.kr/') else ''
    decided, base, order = _identity(no, field('dcsnCntrctNo'), url)
    return dict(contract_no=no, decided_no=decided, base_no=base, change_order=order, name=field('cntrctNm'),
                business_division=field('bsnsDivNm'), method=field('cntrctCnclsMthdNm'),
                conclusion_date=_day(field('cntrctCnclsDate')) or _day(field('cntrctDate')),
                period=field('cntrctPrd'), total_amount=_number(field('totCntrctAmt')),
                this_term_amount=_number(field('thtmCntrctAmt')), notice_no=field('ntceNo'),
                request_no=field('reqNo'), agency_code=field('cntrctInsttCd'),
                agency_name=field('cntrctInsttNm'), jurisdiction=field('cntrctInsttJrsdctnDivNm'),
                classification_no=field('pubPrcrmntClsfcNo'), classification_name=field('pubPrcrmntClsfcNm'),
                middle_name=field('pubPrcrmntMidClsfcNm'), large_name=field('pubPrcrmntLrgClsfcNm'),
                joint_flag=field('cmmnCntrctYn'), long_term=field('lngtrmCtnuDivNm'),
                detail_url=url,
                registered_at=_stamp(field('rgstDt')), changed_at=_stamp(field('chgDt')))


def _replace_children(c, no, parties, agencies, *, inserted=False):
    if not inserted:
        c.execute('DELETE FROM contract_parties WHERE contract_no=?', (no,))
        c.execute('DELETE FROM contract_demand_agencies WHERE contract_no=?', (no,))
    c.executemany('INSERT INTO contract_parties VALUES(?,?,?,?,?,?,?)',
                  [(no, i, *p) for i, p in enumerate(parties)])
    c.executemany('INSERT INTO contract_demand_agencies VALUES(?,?,?,?,?)',
                  [(no, i, *a) for i, a in enumerate(agencies)])


def reparse(c):
    """저장한 원문으로 미판독 계약만 다시 읽는다. 양쪽 모두 복구한 계약 수를 반환한다."""
    recovered = 0
    pending = c.execute('SELECT contract_no, base_no, corp_list_raw, demand_list_raw FROM contracts WHERE unparsed=1')
    for no, base, corp, demand in pending.fetchall():
        parties, _, bad_corp = _parse_list(corp, corp=True)
        agencies, _, bad_demand = _parse_list(demand, corp=False)
        if bad_corp or bad_demand:
            continue
        # 판독 중 새 버전으로 교체된 계약은 덮어쓰지 않는다.
        if c.execute("""UPDATE contracts SET unparsed=0 WHERE contract_no=? AND unparsed=1
                        AND corp_list_raw=? AND demand_list_raw=?""", (no, corp, demand)).rowcount:
            with _track_activity(c, 'contract', dict(contract_no=no, base_no=base)):
                _replace_children(c, no, parties, agencies)
            recovered += 1
    return recovered


def save(c, api, row):
    """호출자가 쪽 단위 트랜잭션을 소유한다. 신규 1, 갱신 또는 기저장 0."""
    if api == 'award':
        table, data = 'award_results', _award(row)
        keys = ('notice_no', 'notice_order', 'classification_no', 'rebid_no')
        version = 'registered_at'
    elif api == 'contract':
        table, data = 'contracts', _contract(row)
        parties, data['corp_list_raw'], bad_corp = _parse_list(row.get('corpList'), corp=True)
        agencies, data['demand_list_raw'], bad_demand = _parse_list(row.get('dminsttList'), corp=False)
        data['unparsed'] = int(bad_corp or bad_demand)
        if data['unparsed']:
            parties, agencies = [], []
        keys = ('contract_no',)
        version = 'max(registered_at,changed_at)'
    else:
        raise ValueError('unknown api')
    if not data[keys[0]]:
        raise InvalidItem('missing record id')
    with _track_activity(c, api, data):
        inserted, changed = _upsert(c, table, data, keys, version)
        if api == 'contract' and changed:
            _replace_children(c, data['contract_no'], parties, agencies, inserted=inserted)
        return inserted


def _upsert(c, table, data, keys, version):
    cols = list(data)
    # SQL 식별자는 위의 고정 매핑에서만 온다. INSERT와 UPDATE를 구분해 신규 건수를 센다.
    inserted = c.execute(
        f"INSERT INTO {table} ({','.join(cols)}) VALUES ({','.join(':'+k for k in cols)}) "
        f"ON CONFLICT({','.join(keys)}) DO NOTHING", data).rowcount
    if not inserted:
        changes = ','.join(f'{k}=:{k}' for k in cols if k not in keys)
        match = ' AND '.join(f'{k}=:{k}' for k in keys)
        data['version'] = max(data['registered_at'], data.get('changed_at', ''))
        if not c.execute(f'UPDATE {table} SET {changes} WHERE {match} AND {version}<:version', data).rowcount:
            if table == 'contracts' and data['decided_no']:
                # 구버전 DB가 상세 주소도 보관하지 못한 경우 같은 버전의 재수집으로 보완한다.
                c.execute("""UPDATE contracts SET decided_no=:decided_no, base_no=:base_no,
                             change_order=:change_order WHERE contract_no=:contract_no AND decided_no=''
                             AND max(registered_at,changed_at)=:version""", data)
            return 0, False
    return inserted, True
