"""알림 — 사람이 들어가 보기 전에 알게 한다.

관리자 메일 한 통. 같은 일(kind, key)은 하루에 한 번만 보낸다 — 같은 오류가 수백 번 나도 한 통이다.
받을 주소는 data/settings.json 의 ops.alert_email. 없으면 보내지 않고 경고 한 줄을 남긴다.
보내지 못한 알림은 보낸 것으로 치지 않는다(다음 기회에 다시 시도한다).
"""
import logging
from datetime import datetime
from html import escape

from . import event, get_logger, redact, store
from .setup import KST

_log = get_logger('alert')
_SCHEMA = """
CREATE TABLE IF NOT EXISTS alerts_sent (
    kind    TEXT NOT NULL,      -- server / job / error
    key     TEXT NOT NULL,      -- down, hung, 작업 이름, 오류 지문 …
    day     TEXT NOT NULL,      -- YYYY-MM-DD
    sent_at TEXT NOT NULL,
    subject TEXT,
    PRIMARY KEY (kind, key, day)
);
"""


def _recipient():
    import newsletter
    return newsletter._cfg('ops.alert_email')


def _send(to, subject, body):
    import newsletter
    html = ('<div style="font-family:\'Malgun Gothic\',sans-serif;font-size:14px;line-height:1.7;color:#1C1D21;">'
            f'<div style="border-top:5px solid #FF5B14;padding-top:14px;white-space:pre-wrap;">{escape(body)}</div></div>')
    newsletter._send_one(newsletter.smtp_config(), to, subject, html)


def notify(kind, key, subject, body, now=None):
    """알림을 보낸다. 보냈으면 True. 오늘 이미 보냈거나, 받을 주소가 없거나, 발송이 실패하면 False.

    어떤 경우에도 예외를 내지 않는다.
    """
    try:
        now = now or datetime.now(KST)
        day = now.strftime('%Y-%m-%d')
        conn = store.connect()
        try:
            conn.executescript(_SCHEMA)
            if conn.execute('SELECT 1 FROM alerts_sent WHERE kind=? AND key=? AND day=?', (kind, key, day)).fetchone():
                return False
            to = _recipient()
            if not to:
                event(_log, logging.WARNING, 'alert.no_recipient',
                      f'알림을 보낼 주소(ops.alert_email)가 없어 보내지 못했습니다: {subject}', kind=kind, key=key)
                return False
            _send(to, subject, redact.scrub_text(body))
            conn.execute('INSERT OR IGNORE INTO alerts_sent (kind, key, day, sent_at, subject) VALUES (?,?,?,?,?)',
                         (kind, key, day, now.isoformat(timespec='seconds'), subject[:200]))
            conn.commit()
            event(_log, logging.INFO, 'alert.sent', f'알림 발송: {subject}', kind=kind, key=key)
            return True
        finally:
            conn.close()
    except Exception as e:
        try:
            event(_log, logging.ERROR, 'alert.failed', f'알림 발송 실패: {type(e).__name__}: {e}', kind=kind, key=key)
        except Exception:
            pass
        return False
