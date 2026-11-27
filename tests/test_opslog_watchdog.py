"""감시와 알림 (계획 Task 8, 첫 묶음 — 서버 생사·재기동·알림).

2026-11-26 서버가 꺼진 뒤 27시간 동안 아무도 몰랐다. 서버 밖에서 5분마다 보고, 꺼졌으면 다시 띄우고 알린다.
"""
import json
import logging
from datetime import datetime, timedelta

import pytest

from opslog import alerts, setup, store
from tools import watchdog

NOW = datetime(2026, 11, 27, 16, 0, tzinfo=setup.KST)


@pytest.fixture
def ops(tmp_path, monkeypatch):
    monkeypatch.setattr(store, 'DB_PATH', str(tmp_path / 'ops.db'))
    return tmp_path


class Fake:
    """감시가 바깥 세상에 하는 일을 받아 적는다."""

    def __init__(self, running=True, started_ago=None, hb_age=None):
        self.running, self.started_ago, self.hb_age = running, started_ago, hb_age
        self.starts, self.notes, self.log = 0, [], []

    def kw(self):
        return dict(is_running=lambda: self.running,
                    process_age=lambda: self.started_ago,
                    heartbeat_age=self.hb_age,
                    start=self._start,
                    notify=lambda kind, key, subject, body: self.notes.append((kind, key, subject)) or True,
                    note=self.log.append)

    def _start(self):
        self.starts += 1


def test_dead_server_is_restarted_and_notified(ops):
    f = Fake(running=False)
    assert watchdog.check(NOW, **f.kw()) == 'restarted'
    assert f.starts == 1 and f.notes == [('server', 'down', f.notes[0][2])]
    assert '꺼져' in f.notes[0][2] and f.notes[0][2].startswith('[High-Search 운영]')
    assert any('down' in line or '꺼져' in line for line in f.log)                 # logs/watchdog.log 에 사실이 남는다


def test_healthy_server_is_left_alone(ops):
    f = Fake(running=True, started_ago=3600, hb_age=40)
    assert watchdog.check(NOW, **f.kw()) == 'ok'
    assert f.starts == 0 and f.notes == []


def test_server_still_booting_is_left_alone(ops):
    """막 뜬 서버는 아직 신호가 없을 수 있다(임베딩 로딩). 또 띄우지 않는다."""
    for hb in (None, 99999):
        f = Fake(running=True, started_ago=120, hb_age=hb)
        assert watchdog.check(NOW, **f.kw()) == 'starting'
        assert f.starts == 0 and f.notes == []


def test_stale_heartbeat_alerts_but_does_not_restart(ops):
    """프로세스는 있는데 신호가 10분 넘게 끊겼다 — 크롤 중일 수 있으니 죽이지 않고 알리기만 한다."""
    for hb in (700, None):
        f = Fake(running=True, started_ago=3600, hb_age=hb)
        assert watchdog.check(NOW, **f.kw()) == 'hung'
        assert f.starts == 0 and [n[:2] for n in f.notes] == [('server', 'hung')]


def test_short_gap_in_heartbeat_is_ok(ops):
    f = Fake(running=True, started_ago=3600, hb_age=400)                          # 10분 미만
    assert watchdog.check(NOW, **f.kw()) == 'ok'


def test_start_failure_is_reported_not_raised(ops):
    f = Fake(running=False)
    kw = f.kw()
    kw['start'] = lambda: (_ for _ in ()).throw(OSError('wscript 없음'))
    assert watchdog.check(NOW, **kw) == 'restart_failed'
    assert [n[:2] for n in f.notes] == [('server', 'restart_failed')]


# ── 알림 ─────────────────────────────────────────────────────────────────────

@pytest.fixture
def mail(ops, monkeypatch):
    sent = []
    monkeypatch.setattr(alerts, '_recipient', lambda: 'admin@example.com')
    monkeypatch.setattr(alerts, '_send', lambda to, subject, body: sent.append((to, subject, body)))
    return sent


def test_notify_sends_once_per_day_per_key(mail):
    assert alerts.notify('server', 'down', '[High-Search 운영] 서버가 꺼져 있어 다시 띄웠습니다', '본문', now=NOW) is True
    assert alerts.notify('server', 'down', '같은 날 또', '본문', now=NOW + timedelta(hours=3)) is False
    assert alerts.notify('server', 'hung', '다른 일', '본문', now=NOW) is True
    assert alerts.notify('server', 'down', '다음 날', '본문', now=NOW + timedelta(days=1)) is True
    assert [m[1] for m in mail] == ['[High-Search 운영] 서버가 꺼져 있어 다시 띄웠습니다', '다른 일', '다음 날']
    assert all(m[0] == 'admin@example.com' for m in mail)


def test_notify_survives_smtp_failure_and_retries_later(mail, monkeypatch):
    def boom(to, subject, body):
        raise OSError('SMTP 연결 실패')
    monkeypatch.setattr(alerts, '_send', boom)
    assert alerts.notify('server', 'down', 's', 'b', now=NOW) is False              # 예외 없음
    monkeypatch.setattr(alerts, '_send', lambda to, subject, body: mail.append((to, subject, body)))
    assert alerts.notify('server', 'down', 's', 'b', now=NOW) is True               # 못 보낸 것은 보낸 것으로 치지 않는다


def test_no_recipient_configured_logs_warning(ops, monkeypatch, tmp_path):
    setup.configure(str(tmp_path / 'logs'))
    try:
        monkeypatch.setattr(alerts, '_recipient', lambda: None)
        monkeypatch.setattr(alerts, '_send', lambda *a: pytest.fail('보내면 안 된다'))
        assert alerts.notify('server', 'down', 's', 'b', now=NOW) is False
        for h in logging.getLogger('hs').handlers:
            h.flush()
        recs = [json.loads(l) for l in (tmp_path / 'logs' / 'app.jsonl').read_text('utf-8').splitlines()]
        assert [r['event'] for r in recs] == ['alert.no_recipient'] and recs[0]['level'] == 'WARNING'
    finally:
        setup.shutdown()


def test_alert_body_never_contains_the_recipient_or_secrets(mail):
    alerts.notify('server', 'down', 's', '본문 password=hunter2', now=NOW)
    assert 'hunter2' not in mail[0][2]
