"""개인별 예약 메일. 회원별 예약 회차를 먼저 DB에 확보하고 SMTP는 잠금 밖에서 호출한다."""
from collections import Counter
from datetime import datetime, timedelta
from html import escape
import json
import logging
import secrets
import smtplib

import newsletter
from database import User
from digest_selection import safe_link, select_items
import digest_freshness


# 개인 메일의 운영 안전선이다. 메일 서비스 제공자의 한도나 총 발송 실적이 아니다.
DAILY_LIMIT = 100
RETRY_MINUTES = (10, 30)
ITEM_LIMIT = 10
KINDS = ("news", "tenders")

ELIGIBLE = """
    SELECT s.user_id, s.verified_email, s.updated_at, s.prefs, s.stop_token, s.consent_at
      FROM digest_subscriptions s JOIN users u ON u.id=s.user_id
     WHERE u.status='active' AND s.enabled=1 AND s.consent_at <> ''
       AND s.verified_email <> '' AND s.verified_email=u.email AND s.stop_token <> ''
"""

DAY_HISTORY = """
    SELECT id,user_id,slot,status,attempts,next_attempt,updated_at
    FROM digest_deliveries WHERE day=?
"""


def _stamp(now):
    return now.isoformat(' ', timespec='seconds')


def _blocked(conn, day, now):
    row = conn.execute("""SELECT coalesce(sum(attempts),0), max(updated_at)
                            FROM digest_deliveries WHERE day=? AND attempts>0""",
                       (day,)).fetchone()
    return (row[0] >= DAILY_LIMIT or (row[1] and row[1] > _stamp(now - timedelta(minutes=1)))
            or conn.execute("SELECT 1 FROM digest_deliveries WHERE status='sending' LIMIT 1").fetchone())


def due_slot(row, prefs, now, history, batch):
    """완료 기록이 있는 정기 수집만 처리한다. 과거 개인 시각과 수동 점검은 무관하다."""
    if not batch or now.weekday() not in prefs['weekdays']:
        return None
    if max(row['consent_at'], row['updated_at']) > batch['completed_at']:
        return None
    slot = batch['slot']
    previous = history.get(slot)
    if previous is None or (previous['status']=='retry' and previous['next_attempt'] <= _stamp(now)):
        return slot
    return None


def _new_items(conn, uid, candidates, prefs):
    """한 번 접수됐거나 결과 불명인 항목은 다음 날에도 자동 재발송하지 않는다."""
    result = {kind: [] for kind in KINDS}
    for kind in KINDS:
        rows = candidates[kind]
        if not rows or not prefs['news_keywords' if kind == 'news' else 'tender_keywords']:
            continue
        placeholders = ','.join('?' for _ in rows)
        seen = {r[0] for r in conn.execute(f"""
            SELECT i.item_key FROM digest_deliveries d
            JOIN digest_items i ON i.delivery_id=d.id
            WHERE d.user_id=? AND d.status IN ('sending','accepted','unknown')
              AND i.kind=? AND i.item_key IN ({placeholders})""",
            (uid, kind, *(r['key'] for r in rows)))}
        seen_ids = set()
        for item in rows:
            if item['key'] in seen or item['id'] in seen_ids:
                continue
            if kind == 'news' and not safe_link(item['url']):
                continue
            seen.add(item['key'])
            seen_ids.add(item['id'])
            result[kind].append(item)
            if kind == 'news' and len(result[kind]) >= ITEM_LIMIT:
                break
    return result


def _render(base, token, stop_token, items, day, slot, freshness):
    read = f'{base}/digest/read/{token}'
    subject = f'[HIGH-SEARCH] {day} {slot} ' + ' · '.join(
        f'{label} {len(items[kind])}건' for kind, label in
        [('news', '뉴스'), ('tenders', '공고')] if items[kind])
    labels = '와 '.join(label for kind, label in [('news', '뉴스'), ('tenders', '공고')] if items[kind])
    parts = ['<div lang="ko" style="max-width:620px;margin:auto;color:#142743;line-height:1.6">',
             f'<h2>내가 신청한 {labels}</h2><p>HIGH-SEARCH · {day} {slot} 정기 수집</p>']
    for kind, label in [('tenders', '공고'), ('news', '뉴스')]:
        if not items[kind]:
            continue
        parts.append(f'<h3>{label} {len(items[kind])}건</h3>')
        if kind == 'tenders' and freshness:
            parts.append(f'<p><small>{escape(freshness)}</small></p>')
        for item in items[kind][:ITEM_LIMIT]:
            if kind == 'tenders':
                link = f"{read}/tender/{int(item['id'])}"
                meta = [item['agency'], item['date'], '마감 ' + (item['deadline'] or '미확인')]
            else:
                link = item['url']
                meta = [item['source'], item['date']]
            details = ' · '.join(str(v) for v in meta if v)
            parts.append(f'<p><a href="{escape(link)}">{escape(item["title"])}</a><br>'
                         f'<small>{escape(details)} · 일치한 말 {escape(item["reason"])}</small></p>')
        if kind == 'tenders' and len(items[kind]) > ITEM_LIMIT:
            parts.append(f'<p><a href="{escape(read)}">공고 {len(items[kind])}건 모두 보기</a></p>')
    parts.append(f'<hr><p><a href="{escape(read)}">메일 수신 확인하기</a></p>'
                 '<p>로그인 후 수신 확인을 남기거나 이 메일에서 공고를 열면 '
                 f'{User.ROLE_NAMES["admin"]}가 해당 내역을 확인할 수 있습니다.</p>'
                 f'<p><a href="{escape(base)}/digest">받을 내용 변경</a> · '
                 f'<a href="{escape(base)}/digest/stop/{escape(stop_token)}">수신 거부</a></p></div>')
    return subject, ''.join(parts)


def _claim(conn, day, now, row, history, slot, items, token, error):
    """조회 중 다른 실행이 먼저 가져갔거나 구독 조건이 바뀌었으면 포기한다."""
    stamp = _stamp(now)
    uid = row['user_id']
    status = 'sending' if any(items.values()) else 'empty'
    if error:
        status = 'failed'
    with conn:
        conn.execute('BEGIN IMMEDIATE')
        fresh = conn.execute(ELIGIBLE + ' AND s.user_id=?', (uid,)).fetchone()
        # 후보 조회 중 같은 회차 또는 다른 회차에서 먼저 발송한 항목도 다시 보내지 않는다.
        latest = {d['slot']: d for d in conn.execute(DAY_HISTORY + ' AND user_id=?', (day, uid))}
        current = digest_freshness.latest(conn, now)
        if (not current or current['slot'] != slot or fresh != row
                or latest != history or _blocked(conn, day, now)):
            return None
        # 다음 정기 회차가 완료된 뒤에는 이전 회차의 메일을 다시 시도하지 않는다.
        conn.execute("""UPDATE digest_deliveries SET status='failed', updated_at=?, next_attempt=NULL,
                     error='다음 예약 시각이 되어 이전 회차 재시도 종료'
                     WHERE user_id=? AND day=? AND slot<? AND status='retry'""", (stamp, uid, day, slot))
        previous = latest.get(slot)
        if previous is None:
            delivery_id = conn.execute("""INSERT INTO digest_deliveries
                (user_id,day,slot,token,status,attempts,created_at,updated_at,error)
                VALUES (?,?,?,?,?,?,?,?,?)""", (uid, day, slot, token, status, int(status == 'sending'),
                                                 stamp, stamp, error)).lastrowid
        else:
            delivery_id = previous['id']
            conn.execute("""UPDATE digest_deliveries SET token=?, status=?, tracking=1, attempts=attempts+?,
                            updated_at=?, next_attempt=NULL, error=? WHERE id=?""",
                         (token, status, int(status == 'sending'), stamp, error, delivery_id))
            conn.execute('DELETE FROM digest_items WHERE delivery_id=?', (delivery_id,))
        conn.executemany("""INSERT INTO digest_items(delivery_id,kind,item_id,item_key,title)
                            VALUES (?,?,?,?,?)""",
                         ((delivery_id, kind, i['id'], i['key'], i['title'])
                          for kind, rows in items.items() for i in rows))
    return status


def _failure(exc, attempt, now):
    """접수 거절이 확정된 4xx만 재시도한다. DATA 후 응답 유실·QUIT 실패는 불명이다."""
    recipient = isinstance(exc, smtplib.SMTPRecipientsRefused)
    if recipient and len(exc.recipients) == 1:
        code = next(iter(exc.recipients.values()))[0]
    elif isinstance(exc, (smtplib.SMTPDataError, smtplib.SMTPConnectError,
                          smtplib.SMTPSenderRefused, smtplib.SMTPHeloError,
                          smtplib.SMTPAuthenticationError)):
        code = exc.smtp_code
    else:
        return 'unknown', '메일 접수 결과를 확인할 수 없어 재발송하지 않았습니다.', None, False
    if 400 <= code < 500 and attempt <= len(RETRY_MINUTES):
        retry = now + timedelta(minutes=RETRY_MINUTES[attempt - 1])
        if retry.date() == now.date():
            return 'retry', f'일시 거절 (SMTP {code})', _stamp(retry), False
    pause = recipient and code in (550, 551, 553)
    reason = '수신 주소 거절로 구독 중지' if pause else '메일 발송 거절'
    return 'failed', f'{reason} (SMTP {code})', None, pause


def _send(conn, send, cfg, row, token, message, now, attempt):
    stamp = _stamp(now)
    try:
        send(cfg, row['verified_email'], *message)
        status, error, retry, pause = 'accepted', '', None, False
    except Exception as exc:
        status, error, retry, pause = _failure(exc, attempt, now)
    with conn:
        conn.execute("""UPDATE digest_deliveries SET status=?, updated_at=?, accepted_at=?,
                        error=?, next_attempt=? WHERE token=? AND status='sending'""",
                     (status, stamp, stamp if status == 'accepted' else None, error, retry, token))
        if pause:
            conn.execute("""UPDATE digest_subscriptions SET enabled=0, consent_at=NULL, updated_at=?
                            WHERE user_id=? AND updated_at=? AND verified_email=? AND stop_token=?""",
                         (stamp, row['user_id'], row['updated_at'], row['verified_email'], row['stop_token']))
    return status


def run_due(conn, now=None, *, send=None, selector=None, config=None, waiting=None):
    """매분 독립 sqlite3.Row 연결로 호출. 현재 한국 날짜에 해당하는 예약만 실행한다."""
    if now is None:
        now = datetime.now(newsletter.KST).replace(tzinfo=None)
    day = now.date().isoformat()
    stamp = _stamp(now)
    counts = Counter()
    with conn:
        conn.execute("""UPDATE digest_deliveries SET status='unknown', updated_at=?,
                        error='발송 중단으로 접수 결과 불명. 자동 재발송 안 함.'
                        WHERE status='sending' AND updated_at<=?""",
                     (stamp, _stamp(now - timedelta(minutes=20))))
        conn.execute("""UPDATE digest_deliveries SET status='failed', updated_at=?,
                        error='재시도 가능 기간이 지났습니다.', next_attempt=NULL
                        WHERE status='retry' AND day<?""", (stamp, day))
    if _blocked(conn, day, now):
        return counts

    batch = digest_freshness.latest(conn, now)
    if not batch:
        return counts
    histories = {}
    for d in conn.execute(DAY_HISTORY, (day,)):
        histories.setdefault(d['user_id'], {})[d['slot']] = d
    rows = conn.execute(ELIGIBLE + " ORDER BY s.user_id").fetchall()
    for row in rows:
        history = histories.get(row['user_id'], {})
        try:
            prefs = json.loads(row['prefs'])
            slot = due_slot(row, prefs, now, history, batch)
            if not slot:
                continue
            if waiting and waiting(conn, prefs, now, batch):
                continue
            info = digest_freshness.caption(batch)
        except Exception as exc:
            logging.getLogger(__name__).warning('개인 메일 회차 확인 실패 (%s)', type(exc).__name__)
            continue
        token = secrets.token_urlsafe(32)
        items, error = {}, ''
        cfg, message = None, None
        try:
            candidates = (selector(conn, prefs, now) if selector is not None else
                          select_items(conn, prefs, now, new_numbers=set(json.loads(batch['new_numbers']))))
            items = _new_items(conn, row['user_id'], candidates, prefs)
            if any(items.values()):
                cfg = newsletter.smtp_config() if config is None else config
                base = cfg['base_url'].rstrip('/')
                if not safe_link(base) or not cfg.get('user') or not cfg.get('password'):
                    error = '공용 메일 발신 설정을 확인해 주세요.'
                else:
                    message = _render(base, token, row['stop_token'], items, day, slot, info)
        except Exception:
            items, error = {}, '메일 내용을 준비하지 못했습니다.'
        status = _claim(conn, day, now, row, history, slot, items, token, error)
        if status == 'sending':
            attempt = history[slot]['attempts'] + 1 if slot in history else 1
            counts[_send(conn, send or newsletter._send_one, cfg, row, token, message, now, attempt)] += 1
            break
        if status:
            counts[status] += 1
    return counts
