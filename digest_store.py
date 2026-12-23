"""개인 메일 전용 저장소. 사용자 원본과 동일한 SQLite, 표시·예약 시각은 한국 시각."""
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import json
import re
import secrets
import sqlite3

from database import db

KST = timezone(timedelta(hours=9))
FIELDS = ('news_keywords', 'news_exclude', 'tender_keywords', 'tender_exclude')


def now_kst():
    return datetime.now(KST).replace(tzinfo=None, microsecond=0)


@contextmanager
def connect():
    # 운영 경로를 하드코딩하면 테스트·별도 설치 환경에서 다른 회원에게 발송할 수 있다.
    path = db.engine.url.database
    if not path or path == ':memory:':
        raise RuntimeError('개인 메일에는 설치별 SQLite 파일이 필요합니다.')
    conn = sqlite3.connect(path, timeout=10)
    conn.row_factory = sqlite3.Row
    try:
        with conn:
            yield conn
    finally:
        conn.close()


def _delivery_schema(conn):
    """하루 한 건 제약을 회차별로 이관한다. 중단되면 표·인덱스·트리거 모두 롤백한다."""
    with conn:
        conn.execute('BEGIN IMMEDIATE')
        columns = {r[1] for r in conn.execute('PRAGMA table_info(digest_deliveries)')}
        if 'slot' in columns:
            return
        if columns:
            # 이전 표를 참조하는 트리거는 이름 변경 전에 해제하고 같은 트랜잭션에서 복원한다.
            conn.execute('DROP TRIGGER IF EXISTS digest_end_tracking')
            conn.execute('DROP TRIGGER IF EXISTS digest_forget_user')
            conn.execute('ALTER TABLE digest_deliveries RENAME TO digest_deliveries_legacy')
        conn.execute("""CREATE TABLE IF NOT EXISTS digest_deliveries (
            id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, day TEXT NOT NULL,
            token TEXT NOT NULL UNIQUE, status TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL, updated_at TEXT NOT NULL, accepted_at TEXT, next_attempt TEXT,
            error TEXT, received_at TEXT, tracking INTEGER NOT NULL DEFAULT 1,
            slot TEXT NOT NULL DEFAULT '', UNIQUE(user_id,day,slot)
        );""")
        if columns:
            # 구버전은 발송한 예약 시각을 따로 저장하지 않았다. 구독 설정이 없으면 기록 시각을 쓴다.
            conn.execute("""INSERT INTO digest_deliveries
                (id,user_id,day,token,status,attempts,created_at,updated_at,accepted_at,
                 next_attempt,error,received_at,tracking,slot)
                SELECT d.id,d.user_id,d.day,d.token,d.status,d.attempts,d.created_at,d.updated_at,
                       d.accepted_at,d.next_attempt,d.error,d.received_at,d.tracking,
                       coalesce(CASE WHEN json_valid(s.prefs) THEN json_extract(s.prefs,'$.time') END,
                                substr(d.created_at,12,5))
                FROM digest_deliveries_legacy d LEFT JOIN digest_subscriptions s ON s.user_id=d.user_id""")
            conn.execute("""UPDATE sqlite_sequence SET seq=max(seq,
                coalesce((SELECT seq FROM sqlite_sequence WHERE name='digest_deliveries_legacy'),0))
                WHERE name='digest_deliveries'""")
            conn.execute('DROP TABLE digest_deliveries_legacy')
        conn.execute("CREATE INDEX IF NOT EXISTS idx_digest_day ON digest_deliveries(day)")
        conn.execute("""CREATE TRIGGER IF NOT EXISTS digest_end_tracking AFTER UPDATE OF enabled ON digest_subscriptions
            WHEN OLD.enabled=1 AND NEW.enabled=0 BEGIN
                UPDATE digest_deliveries SET tracking=0 WHERE user_id=OLD.user_id;
            END;""")
        conn.execute("""CREATE TRIGGER IF NOT EXISTS digest_forget_user AFTER DELETE ON users BEGIN
                DELETE FROM digest_items WHERE delivery_id IN
                    (SELECT id FROM digest_deliveries WHERE user_id=OLD.id);
                DELETE FROM digest_deliveries WHERE user_id=OLD.id;
                DELETE FROM digest_requests WHERE user_id=OLD.id;
                DELETE FROM digest_codes WHERE user_id=OLD.id;
                DELETE FROM digest_subscriptions WHERE user_id=OLD.id;
            END;""")


def ensure_schema(conn):
    conn.executescript("""
    CREATE TABLE IF NOT EXISTS digest_subscriptions (
        user_id INTEGER PRIMARY KEY, verified_email TEXT, enabled INTEGER NOT NULL DEFAULT 0,
        consent_at TEXT, prefs TEXT NOT NULL, stop_token TEXT UNIQUE NOT NULL, updated_at TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS digest_codes (
        user_id INTEGER PRIMARY KEY, email TEXT NOT NULL, proof TEXT NOT NULL,
        expires TEXT NOT NULL, failures INTEGER NOT NULL DEFAULT 0
    );
    CREATE TABLE IF NOT EXISTS digest_requests (
        user_id INTEGER NOT NULL, recipient TEXT NOT NULL, requested TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS digest_lookups (
      day TEXT, fingerprint TEXT, attempts INTEGER NOT NULL, updated TEXT NOT NULL,
      status TEXT NOT NULL, PRIMARY KEY(day,fingerprint)
    );
    CREATE TABLE IF NOT EXISTS digest_batches (
        day TEXT NOT NULL, slot TEXT NOT NULL, crawl_id INTEGER NOT NULL, completed_at TEXT NOT NULL,
        partial INTEGER NOT NULL, new_numbers TEXT NOT NULL, PRIMARY KEY(day,slot)
    );
    CREATE TABLE IF NOT EXISTS digest_items (
        delivery_id INTEGER NOT NULL, kind TEXT NOT NULL, item_id INTEGER NOT NULL,
        item_key TEXT NOT NULL, title TEXT NOT NULL, opened_at TEXT,
        PRIMARY KEY(delivery_id,kind,item_id)
    );
    CREATE INDEX IF NOT EXISTS idx_digest_item_key ON digest_items(kind,item_key);
    CREATE TRIGGER IF NOT EXISTS digest_address_change AFTER UPDATE OF email ON users
    WHEN OLD.email IS NOT NEW.email BEGIN
        UPDATE digest_subscriptions SET verified_email=NULL, enabled=0,
            consent_at=NULL, stop_token=lower(hex(randomblob(32))) WHERE user_id=OLD.id;
        DELETE FROM digest_codes WHERE user_id=OLD.id;
    END;
    CREATE TRIGGER IF NOT EXISTS digest_suspend AFTER UPDATE OF status ON users
    WHEN NEW.status IS NOT 'active' BEGIN
        UPDATE digest_subscriptions SET enabled=0,consent_at=NULL WHERE user_id=OLD.id;
        DELETE FROM digest_codes WHERE user_id=OLD.id;
    END;
    """)
    _delivery_schema(conn)


def defaults():
    return {**{key: [] for key in FIELDS}, 'weekdays': list(range(7))}


def validate(raw, require_keywords=True):
    if not isinstance(raw, dict):
        raise ValueError('메일 조건을 확인해 주세요.')
    days = raw.get('weekdays')
    if (not isinstance(days, list) or not 1 <= len(days) <= 7
            or any(type(d) is not int or not 0 <= d <= 6 for d in days)):
        raise ValueError('받을 요일을 하나 이상 선택해 주세요.')
    # 이전 화면에서 넘긴 time/times 값은 개인 발송 예약으로 쓰지 않는다.
    prefs = {'weekdays': sorted(set(days))}
    for field in FIELDS:
        values = raw.get(field)
        if not isinstance(values, list) or len(values) > 10:
            raise ValueError('각 칸에 키워드를 10개까지 입력해 주세요.')
        clean = []
        for text in values:
            if (not isinstance(text, str) or len(text) > 40 or not text.isprintable()
                    or any(not re.search(r'[^\W_]', part) for part in text.split('+'))):
                raise ValueError('키워드는 40자 이내로 입력하고 + 앞뒤에는 검색어를 넣어 주세요.')
            word = ' + '.join(' '.join(p.split()) for p in text.split('+'))
            if len(word) > 40:
                raise ValueError('키워드는 40자 이내로 입력해 주세요.')
            if word.casefold() not in [x.casefold() for x in clean]:
                clean.append(word)
        prefs[field] = clean
    if require_keywords and not (prefs['news_keywords'] or prefs['tender_keywords']):
        raise ValueError('뉴스나 공고에 포함할 키워드를 하나 이상 입력해 주세요.')
    return prefs


def settings(conn, uid):
    row = conn.execute("""SELECT u.email, s.* FROM users u LEFT JOIN digest_subscriptions s
                          ON u.id=s.user_id WHERE u.id=? AND u.status='active'""", (uid,)).fetchone()
    if not row:
        raise ValueError('활성 회원만 이용할 수 있습니다.')
    verified = bool(row['email'] and row['verified_email'] == row['email'])
    prefs = json.loads(row['prefs']) if row['prefs'] else defaults()
    prefs.pop('times', None)
    prefs.pop('time', None)
    return dict(email=row['email'] or '', verified=verified,
                enabled=bool(verified and row['enabled'] and row['consent_at']),
                prefs=prefs)


def save(conn, uid, prefs, enabled, consent, *, start):
    conn.execute('BEGIN IMMEDIATE')
    current = settings(conn, uid)
    if enabled and not current['enabled'] and (not start or not current['verified'] or consent is not True):
        raise ValueError('본인 이메일을 인증하고 수신 및 확인 기록에 동의해 주세요.')
    now = str(now_kst())
    conn.execute("""INSERT INTO digest_subscriptions(user_id,prefs,enabled,consent_at,stop_token,updated_at)
                    VALUES(?,?,?,?,?,?) ON CONFLICT(user_id) DO UPDATE SET
                    prefs=excluded.prefs, enabled=excluded.enabled, updated_at=excluded.updated_at,
                    consent_at=CASE WHEN digest_subscriptions.enabled=1 AND excluded.enabled=1
                    THEN digest_subscriptions.consent_at ELSE excluded.consent_at END,
                    stop_token=CASE WHEN digest_subscriptions.enabled=1 AND excluded.enabled=1
                    THEN digest_subscriptions.stop_token ELSE excluded.stop_token END""",
                 (uid, json.dumps(prefs, ensure_ascii=False), enabled, now if enabled else None,
                  secrets.token_urlsafe(32), now))


def stop(conn, *, uid=None, token=None):
    return conn.execute("""UPDATE digest_subscriptions SET enabled=0,consent_at=NULL,updated_at=?
        WHERE user_id=? OR stop_token=?""", (str(now_kst()), uid, token)).rowcount


def member_totals(conn, start, end, *, scope):
    """요청 기간 전체의 회원별 메일 통계. 시작·종료일은 한국 날짜 문자열이다."""
    return [dict(row) for row in conn.execute(f"""
        WITH per_mail AS (
          SELECT d.id,d.user_id,d.status,d.received_at,
                 count(i.item_id) total,count(i.opened_at) opened
          FROM digest_deliveries d LEFT JOIN digest_items i
            ON i.delivery_id=d.id AND i.kind='tenders' AND d.status IN ('accepted','unknown')
          WHERE d.day BETWEEN :start AND :end AND {scope.sql('d.user_id')} GROUP BY d.id
        )
        SELECT u.id user_id,coalesce(nullif(u.nickname,''),u.username) name,coalesce(u.email,'') email,
          (u.email IS NOT NULL AND u.email IS s.verified_email) verified,coalesce(s.enabled,0) enabled,
          count(CASE WHEN d.status='accepted' THEN 1 END) accepted, count(d.received_at) received,
          count(CASE WHEN d.status='failed' THEN 1 END) failed,
          coalesce(sum(d.total),0) total,coalesce(sum(d.opened),0) opened
        FROM users u LEFT JOIN digest_subscriptions s ON u.id=s.user_id
        LEFT JOIN per_mail d ON u.id=d.user_id
        WHERE (u.status='active' OR d.id IS NOT NULL) AND {scope.sql('u.id')}
        GROUP BY u.id ORDER BY name, u.id""", dict(scope.params, start=start, end=end))]


def report(conn, days, end=None, *, scope):
    """전체 기간의 인원별 집계와 최근 500통의 상세를 분리한다."""
    end = end or now_kst().date()
    start = str(end - timedelta(days=days - 1))
    members = member_totals(conn, start, str(end), scope=scope)
    mails = [dict(row, news_count=0, tenders=[]) for row in conn.execute(f"""
        SELECT d.id,u.id user_id,coalesce(nullif(u.nickname,''),u.username) name,d.day,
               d.slot,d.status,d.accepted_at,d.received_at,d.error
        FROM digest_deliveries d JOIN users u ON d.user_id=u.id
        WHERE d.day BETWEEN :start AND :end AND {scope.sql('d.user_id')}
        ORDER BY d.day DESC,d.slot DESC,d.id DESC LIMIT 501""", dict(scope.params, start=start, end=str(end)))]
    by_id = {r.pop('id'): r for r in mails[:500]}
    if by_id:
        marks = ','.join('?' for _ in by_id)
        for item in conn.execute(f"""SELECT i.delivery_id,i.kind,i.item_id,i.title,i.opened_at,t.id target
            FROM digest_items i LEFT JOIN tenders t
              ON i.kind='tenders' AND t.id=i.item_id AND t.title=i.title
            WHERE i.delivery_id IN ({marks})""", list(by_id)):
            row = by_id[item['delivery_id']]
            if item['kind'] == 'tenders':
                row['tenders'].append(dict(id=item['target'],title=item['title'],opened_at=item['opened_at']))
            else:
                row['news_count'] += 1
    today = str(now_kst().date())
    attempts = conn.execute(f"""SELECT coalesce(sum(attempts),0) FROM digest_deliveries
                                WHERE day=:today AND {scope.sql('user_id')}""",
                            dict(scope.params, today=today)).fetchone()[0]
    # 공용 뉴스 조회는 검색어별로 합쳐져 소유자가 없다. 회사별 실패 수로 표시할 수 없다.
    errors = None
    if scope.covers_site(conn):
        errors = conn.execute("SELECT count(*) FROM digest_lookups WHERE day=? AND status='error'",
                              (today,)).fetchone()[0]
    return dict(members=members, deliveries=mails[:500], truncated=len(mails)>500,
                attempts_today=attempts, news_errors=errors)
