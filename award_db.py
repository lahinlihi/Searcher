"""나라장터 용역 낙찰·계약 전용 저장소. Flask와 공고 DB에 의존하지 않는다."""
from contextlib import contextmanager
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path
import re
import sqlite3

DB_PATH = Path(__file__).resolve().parent / 'data' / 'awards.db'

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
CREATE TABLE IF NOT EXISTS contracts (
    contract_no TEXT PRIMARY KEY NOT NULL, name TEXT, business_division TEXT, method TEXT,
    conclusion_date TEXT, period TEXT, total_amount INTEGER, this_term_amount INTEGER,
    notice_no TEXT, request_no TEXT, agency_code TEXT, agency_name TEXT, jurisdiction TEXT,
    classification_no TEXT, classification_name TEXT, middle_name TEXT, large_name TEXT,
    joint_flag TEXT, long_term TEXT, detail_url TEXT, registered_at TEXT, changed_at TEXT,
    corp_list_raw TEXT, demand_list_raw TEXT, unparsed INTEGER NOT NULL DEFAULT 0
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
    PRIMARY KEY(api, window_start, window_end)
);
"""


def _missing_columns(c):
    return [(table, column) for table, column in (('contracts', 'unparsed'), ('award_fetch_windows', 'skipped_rows'))
            if column not in {r['name'] for r in c.execute(f'PRAGMA table_info({table})')}]


@contextmanager
def connect(path=None):
    path = Path(path or DB_PATH)
    path.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(path, timeout=10)
    try:
        c.row_factory = sqlite3.Row
        c.execute('PRAGMA foreign_keys=ON')
        c.execute('PRAGMA journal_mode=WAL')
        c.executescript(_SCHEMA)
        # 기존 DB를 수집기와 조회 화면이 동시에 열 수 있어 쓰기 잠금 후 다시 확인한다.
        if _missing_columns(c):
            with c:
                c.execute('BEGIN IMMEDIATE')
                for table, column in _missing_columns(c):
                    c.execute(f'ALTER TABLE {table} ADD COLUMN {column} INTEGER NOT NULL DEFAULT 0')
        c.execute('CREATE INDEX IF NOT EXISTS contract_unparsed ON contracts(contract_no) WHERE unparsed=1')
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

    url = field('cntrctDtlInfoUrl')
    return dict(contract_no=field('untyCntrctNo'), name=field('cntrctNm'),
                business_division=field('bsnsDivNm'), method=field('cntrctCnclsMthdNm'),
                conclusion_date=_day(field('cntrctCnclsDate')) or _day(field('cntrctDate')),
                period=field('cntrctPrd'), total_amount=_number(field('totCntrctAmt')),
                this_term_amount=_number(field('thtmCntrctAmt')), notice_no=field('ntceNo'),
                request_no=field('reqNo'), agency_code=field('cntrctInsttCd'),
                agency_name=field('cntrctInsttNm'), jurisdiction=field('cntrctInsttJrsdctnDivNm'),
                classification_no=field('pubPrcrmntClsfcNo'), classification_name=field('pubPrcrmntClsfcNm'),
                middle_name=field('pubPrcrmntMidClsfcNm'), large_name=field('pubPrcrmntLrgClsfcNm'),
                joint_flag=field('cmmnCntrctYn'), long_term=field('lngtrmCtnuDivNm'),
                detail_url=url if url.startswith('https://www.g2b.go.kr/') else '',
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
    pending = c.execute('SELECT contract_no, corp_list_raw, demand_list_raw FROM contracts WHERE unparsed=1')
    for no, corp, demand in pending.fetchall():
        parties, _, bad_corp = _parse_list(corp, corp=True)
        agencies, _, bad_demand = _parse_list(demand, corp=False)
        if bad_corp or bad_demand:
            continue
        # 판독 중 새 버전으로 교체된 계약은 덮어쓰지 않는다.
        if c.execute("""UPDATE contracts SET unparsed=0 WHERE contract_no=? AND unparsed=1
                        AND corp_list_raw=? AND demand_list_raw=?""", (no, corp, demand)).rowcount:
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
    cols = list(data)
    if not data[keys[0]]:
        raise InvalidItem('missing record id')
    # SQL 식별자는 위의 고정 매핑에서만 온다. INSERT와 UPDATE를 구분해 신규 건수를 센다.
    inserted = c.execute(
        f"INSERT INTO {table} ({','.join(cols)}) VALUES ({','.join(':'+k for k in cols)}) "
        f"ON CONFLICT({','.join(keys)}) DO NOTHING", data).rowcount
    if not inserted:
        changes = ','.join(f'{k}=:{k}' for k in cols if k not in keys)
        match = ' AND '.join(f'{k}=:{k}' for k in keys)
        data['version'] = max(data['registered_at'], data.get('changed_at', ''))
        if not c.execute(f'UPDATE {table} SET {changes} WHERE {match} AND {version}<:version', data).rowcount:
            return 0
    if api == 'contract':
        _replace_children(c, data['contract_no'], parties, agencies, inserted=inserted)
    return inserted
