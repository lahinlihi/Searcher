import threading
from types import SimpleNamespace
from unittest.mock import Mock

import award_store
import scheduler


def test_awards_follow_morning_only_and_hold_the_crawl_lock(monkeypatch):
    runner = scheduler.CrawlScheduler.__new__(scheduler.CrawlScheduler)
    runner.scheduler = SimpleNamespace(running=True)
    runner._crawl_lock = threading.Lock()
    runner._stop_event = threading.Event()
    calls = []
    runner._run_crawl_job_locked = lambda slot: calls.append(slot)
    monkeypatch.setattr(scheduler.git_sync, 'pull', lambda: None)
    monkeypatch.setattr(scheduler.git_sync, 'push', lambda: None)
    monkeypatch.setattr(award_store, 'daily', lambda: calls.append(('daily', runner._crawl_lock.locked())))
    monkeypatch.setattr(award_store, 'backfill', lambda: calls.append(('night', runner._crawl_lock.locked())))
    monkeypatch.setattr(scheduler.settings_manager, 'get', lambda key, default: True)
    runner.run_crawl_job('09:00')
    runner.run_crawl_job('13:00')
    with runner._crawl_lock:
        runner.run_award_backfill()
    assert calls == ['09:00', ('daily', True), '13:00']
    runner.run_award_backfill()
    assert calls[-1] == ('night', True)
    monkeypatch.setattr(scheduler.settings_manager, 'get', lambda key, default: False)
    runner.run_award_backfill()
    assert len(calls) == 4 and not runner._crawl_lock.locked()


def test_award_failure_does_not_interrupt_crawl_cleanup(monkeypatch):
    runner = scheduler.CrawlScheduler.__new__(scheduler.CrawlScheduler)
    runner.scheduler = SimpleNamespace(running=True)
    runner._crawl_lock = threading.Lock()
    runner._stop_event = threading.Event()
    runner._run_crawl_job_locked = Mock()
    monkeypatch.setattr(scheduler.git_sync, 'pull', lambda: None)
    push = Mock()
    monkeypatch.setattr(scheduler.git_sync, 'push', push)
    monkeypatch.setattr(award_store, 'daily', Mock(side_effect=RuntimeError('external failure')))
    runner.run_crawl_job('09:00')
    assert not runner._crawl_lock.locked()
    push.assert_called_once()
