"""정기 수집이 끝난 뒤 개인 메일 발송 경계. 임시 DB와 모의 SMTP만 사용한다."""
from datetime import datetime, timedelta
import json
import smtplib
import sqlite3

import pytest

import digest_delivery as mail
from digest_store import ensure_schema


NOW = datetime(2026, 12, 21, 9, 12)
CFG = dict(base_url="https://search.example", user="test", password="probe")
PREFS = dict(weekdays=[0, 1], time="08:00", news_keywords=["교육"],
             news_exclude=[], tender_keywords=["교육"], tender_exclude=[])


def subscribe(c, uid=1):
    address = f"user{uid}@example.org"
    c.execute("INSERT INTO users(id,status,email) VALUES (?, 'active',?)", (uid, address))
    c.execute("""INSERT INTO digest_subscriptions
        (user_id,verified_email,enabled,consent_at,prefs,stop_token,updated_at)
        VALUES (?,?,1,'2026-12-20 11:00:00',?,?,'2026-12-20 11:00:00')""",
              (uid, address, json.dumps(PREFS), f"stop{uid}"))
    c.commit()


@pytest.fixture
def c(tmp_path):
    conn = sqlite3.connect(tmp_path / "test.db")
    conn.row_factory = sqlite3.Row
    conn.execute("""CREATE TABLE users (
        id INTEGER PRIMARY KEY, email TEXT, status TEXT, created_at TEXT, username TEXT,
        nickname TEXT, role TEXT)""")
    ensure_schema(conn)
    subscribe(conn)
    # 월·화 9시 회차는 각각 09:12에 저장이 끝났다. 수집 전에는 발송이 없어야 한다.
    for index in (0, 1):
        completed = NOW + timedelta(days=index)
        conn.execute("""INSERT INTO digest_batches
                        (day,slot,crawl_id,completed_at,partial,new_numbers)
                        VALUES(?,'09:00',?,?,0,?)""",
                     (str(completed.date()), index+1, str(completed), json.dumps(['T1'])))
    conn.commit()
    yield conn
    conn.close()


def picks(conn, prefs, now):
    row = dict(id=1, key="story", title="<test> 교육", date="2026-12-20", reason="교육")
    return {"news": [dict(row, source="news", url="https://example.org/a?x=1&y=2")],
            "tenders": [dict(row, agency="연구원", deadline="2026-12-24")]}


def tick(c, send, now=NOW, selector=picks, config=CFG):
    return mail.run_due(c, now, send=send, selector=selector, config=config)


def latest(c):
    return c.execute("SELECT * FROM digest_deliveries ORDER BY id DESC LIMIT 1").fetchone()


def test_schedule_one_per_person_new_only_with_private_links(c):
    sent = []
    def send(*args):
        sent.append(args)
    tick(c, send, NOW - timedelta(minutes=1))
    tick(c, send, NOW - timedelta(days=1))
    assert not sent and latest(c) is None
    tick(c, send)
    tick(c, send, NOW + timedelta(hours=1))
    d = latest(c)
    assert d["status"] == "accepted" and d["attempts"] == 1
    assert d["accepted_at"] == str(NOW) and d["slot"] == "09:00"
    assert len(sent) == 1
    _, to, subject, body = sent[0]
    assert to == "user1@example.org" and "뉴스" in subject and "공고" in subject
    url = f"https://search.example/digest/read/{d['token']}"
    assert f'"{url}"' in body and f'"{url}/tender/1"' in body
    assert "https://search.example/digest/stop/stop1" in body
    assert "&lt;test&gt;" in body and "<test>" not in body
    assert "https://example.org/a?x=1&amp;y=2" in body
    tick(c, send, NOW + timedelta(days=1))
    assert len(sent) == 1 and latest(c)["status"] == "empty"
    assert c.execute("SELECT count(*) FROM digest_items").fetchone()[0] == 2


@pytest.mark.parametrize("disable", [
    "UPDATE users SET status='suspended'",
    "UPDATE digest_subscriptions SET verified_email='different@example.org'",
    "UPDATE digest_subscriptions SET enabled=0",
    "UPDATE digest_subscriptions SET consent_at=NULL",
])
def test_skip_before_selection_and_during_selection(c, disable):
    def never(*args):
        pytest.fail("unexpected call")
    def stop(conn, prefs, now):
        conn.execute(disable)
        conn.commit()
        return picks(conn, prefs, now)
    tick(c, never, selector=stop)
    tick(c, never, selector=never)
    assert latest(c) is None


def test_two_connections_cannot_send_twice(c):
    other = sqlite3.connect(c.execute("PRAGMA database_list").fetchone()[2])
    other.row_factory = sqlite3.Row
    sent = []
    def send(*args):
        assert not c.in_transaction and not other.in_transaction
        sent.append(args[1])
    def overlaps(conn, prefs, now):
        tick(other, send)
        return picks(conn, prefs, now)
    tick(c, send, selector=overlaps)
    other.close()
    assert sent == ["user1@example.org"] and latest(c)["status"] == "accepted"


def test_ambiguous_outcome_is_never_resent(c):
    def disconnect(*args):
        raise smtplib.SMTPServerDisconnected("private@example.org secret")
    tick(c, disconnect)
    assert latest(c)["status"] == "unknown"
    assert "private" not in latest(c)["error"]
    tick(c, pytest.fail, NOW + timedelta(minutes=30))
    tick(c, pytest.fail, NOW + timedelta(days=1))
    assert latest(c)["status"] == "empty"


def test_crash_after_claim_recovers_as_unknown(c):
    def crash(*args):
        raise SystemExit
    with pytest.raises(SystemExit):
        tick(c, crash)
    assert latest(c)["status"] == "sending"
    tick(c, pytest.fail, NOW + timedelta(hours=1))
    assert latest(c)["status"] == "unknown"


def test_explicit_temporary_reject_retries_are_bounded(c):
    attempts = []
    def reject(*args):
        attempts.append(1)
        raise smtplib.SMTPDataError(451, b"private")
    tick(c, reject)
    assert latest(c)["status"] == "retry"
    for minute in (1, 10, 15, 40, 55, 100):
        tick(c, reject, NOW + timedelta(minutes=minute))
    assert len(attempts) == 3
    assert latest(c)["attempts"] == 3 and latest(c)["status"] == "failed"
    assert "private" not in latest(c)["error"]


def test_permanent_recipient_rejection_pauses_subscription(c):
    def reject(cfg, email, *args):
        raise smtplib.SMTPRecipientsRefused({email: (550, b"private")})
    tick(c, reject)
    assert latest(c)["status"] == "failed"
    assert not c.execute("SELECT enabled FROM digest_subscriptions").fetchone()[0]
    tick(c, pytest.fail, NOW + timedelta(days=1))


def test_account_throttle_and_daily_limit(c, monkeypatch):
    monkeypatch.setattr(mail, "DAILY_LIMIT", 2)
    subscribe(c, 2)
    subscribe(c, 3)
    sent = []
    def send(*args):
        sent.append(args[1])
    for minute in (0, 0, 1, 2):
        tick(c, send, NOW + timedelta(minutes=minute))
    assert sent == ["user1@example.org", "user2@example.org"]
    tick(c, send, NOW + timedelta(days=1))
    assert sent[-1] == "user3@example.org"


def test_filter_unsafe_news_and_link_complete_tender_list(c):
    def many(conn, prefs, now):
        rows = picks(conn, prefs, now)
        news = rows["news"][0]
        rows["news"].extend([dict(news, id=2, key="unsafe", url="javascript:alert(1)"),
                             dict(news, id=3)])
        rows["tenders"] = [dict(rows["tenders"][0], id=i, key=str(i)) for i in range(1, 17)]
        return rows
    sent = []
    tick(c, lambda *args: sent.append(args[-1]), selector=many)
    assert "javascript:" not in sent[0]
    assert sent[0].count('/tender/') == 10
    assert '공고 16건 모두 보기' in sent[0]
    assert c.execute("SELECT count(*) FROM digest_items").fetchone()[0] == 17


def test_initial_subscription_does_not_replay_earlier_schedule(c):
    c.execute("UPDATE digest_subscriptions SET consent_at='2026-12-21 09:12:10'")
    c.commit()
    sent = []
    def send(*args):
        sent.append(args[1])
    tick(c, send, NOW + timedelta(hours=3))
    assert sent == [] and latest(c) is None
    tick(c, send, NOW + timedelta(days=1, hours=3))
    assert sent == ["user1@example.org"]


def test_consent_before_completion_then_edits_cannot_repeat_batch(c):
    c.execute("UPDATE digest_subscriptions SET consent_at='2026-12-21 09:11:25'")
    c.commit()
    sent = []
    def send(*args):
        sent.append(args[1])
    tick(c, send, NOW + timedelta(seconds=30))
    c.execute("UPDATE digest_subscriptions SET prefs=?, updated_at='2026-12-21 10:00:00'",
              (json.dumps(dict(PREFS, time='10:00', tender_keywords=['new'])),))
    c.commit()
    tick(c, send, NOW + timedelta(hours=1))
    assert sent == ["user1@example.org"] and latest(c)["attempts"] == 1


def test_quit_response_error_is_ambiguous_and_not_retried(c):
    def quit_error(*args):
        raise smtplib.SMTPResponseException(421, b"unconfirmed")
    tick(c, quit_error)
    assert latest(c)["status"] == "unknown" and latest(c)["next_attempt"] is None


def test_explicit_decline_then_cancel_before_retry(c):
    def reject(*args):
        raise smtplib.SMTPDataError(451, b"refused")
    tick(c, reject)
    assert latest(c)["status"] == "retry"
    c.execute("UPDATE digest_subscriptions SET enabled=0, consent_at=NULL")
    c.commit()
    tick(c, pytest.fail, NOW + timedelta(minutes=10))
    assert latest(c)["attempts"] == 1


def test_missing_config_is_safe(c):
    tick(c, pytest.fail, config=dict(CFG, password=None))
    assert latest(c)["status"] == "failed" and latest(c)["attempts"] == 0


def test_personal_times_do_not_trigger_without_completed_collection(c):
    c.execute("DELETE FROM digest_batches")
    c.execute("UPDATE digest_subscriptions SET prefs=?",
              (json.dumps(dict(PREFS, times=['09:00','13:00'])),))
    c.commit()
    for hour in (8, 9, 13, 23):
        tick(c, pytest.fail, NOW.replace(hour=hour), selector=pytest.fail)
    assert latest(c) is None


def test_member_weekdays_still_gate_completed_collection(c):
    c.execute("UPDATE digest_subscriptions SET prefs=?",
              (json.dumps(dict(PREFS, weekdays=[1])),))
    c.commit()
    tick(c, pytest.fail, selector=pytest.fail)
    assert latest(c) is None
    sent = []
    tick(c, lambda *args: sent.append(args[1]), NOW+timedelta(days=1))
    assert sent == ['user1@example.org']


def test_consent_after_actual_completion_cannot_replay_same_minute(c):
    c.execute("UPDATE digest_subscriptions SET consent_at='2026-12-21 09:12:01'")
    c.commit()
    tick(c, pytest.fail, NOW+timedelta(seconds=30), selector=pytest.fail)
    assert latest(c) is None


def test_completed_mailing_does_not_replay_from_previous_day(c):
    c.execute("DELETE FROM digest_batches WHERE day='2026-12-22'")
    c.commit()
    tick(c, pytest.fail, NOW+timedelta(days=1), selector=pytest.fail)
    assert latest(c) is None
