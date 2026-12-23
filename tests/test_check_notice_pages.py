"""목록 이동 점검은 가짜 페이지로만 검증한다."""
from datetime import datetime
from unittest.mock import Mock

import pytest

from crawlers.notice_feed import Feed, Notice, Page
from tools import check_notice_pages as check


def make_page(*ids, last=False, skipped=0):
    return Page([Notice(str(uid), '공고명', f'https://www.example.kr/detail?id={uid}',
                        datetime(2026, 12, 14)) for uid in ids], last, skipped)


@pytest.mark.parametrize('second,expected,novel', [
    (make_page(3, 4), 'distinct', 2),
    (make_page(1, 4), 'overlap', 1),
    (make_page(2, 1), 'repeat', 0),
    (make_page(1), 'repeat', 0),
    (make_page(), 'empty', 0),
    (make_page(3, 4, skipped=1), 'partial', 2),
])
def test_direct_comparison_counts_unique_ids_only(second, expected, novel):
    result = check.compare(make_page(1, 1, 2), second)
    assert result['verdict'] == expected
    assert result['first'] == 2 and result['new_ids'] == novel


def test_history_never_invents_counts_not_logged():
    item = dict(success=True, count=16, pages_read=3, errors=[])
    info = check.history_result('bizinfo', (478, item))
    assert info['verdict'] == 'advanced_log' and '478' in info['note']
    assert info['second'] is None and info['new_ids'] is None
    assert check.history_result('bizinfo', (479, dict(item, success=False)))['verdict'] == 'unverified'
    assert check.history_result('bizinfo', (480, dict(item, pages_read=1)))['first'] == 16


def test_recorded_counts_distinguish_overlaps_and_incomplete_pages():
    first = dict(page=1, rows=3, new=3, repeated=0, skipped=0)
    second = dict(page=2, rows=3, new=2, repeated=1, skipped=0)
    entry = dict(success=True, count=4, pages_read=2, page_checks=[first, second])
    result = check.history_result('bizinfo', (1, entry))
    assert result['method'] == 'log' and result['new_ids'] == 2
    assert result['first'] == result['second'] == 3 and result['verdict'] == 'overlap'
    same = dict(entry, page_checks=[first, dict(second, within_page=1)])
    assert check.history_result('bizinfo', (1, same))['second'] == 2
    assert check.history_result('bizinfo', (1, same))['verdict'] == 'distinct'
    for change in [dict(warning='기간 부족'), dict(page_checks=[first]),
                   dict(page_checks=[first, dict(second, new=0, repeated=3)]),
                   dict(page_checks=[first, dict(second, skipped=1, new=1)]),
                   dict(page_checks=[first, dict(second, rows=55)])]:
        assert check.history_result('bizinfo', (1, {**entry, **change}))['verdict'] == 'unverified'


def test_explicit_recheck_verifies_logged_boards_without_touching_restricted_hosts(monkeypatch):
    logs = {key: (1, dict(success=True, count=20, pages_read=2, errors=[]))
            for key in ('bizinfo', 'cleaneye_bid', 'lh_service')}
    visits = Mock(return_value={'bizinfo': check.compare(make_page(1), make_page(2))})
    monkeypatch.setattr(check, 'check_domain', visits)
    assert check.audit(logs, logs, live=True)['bizinfo']['second'] is None
    assert check.audit(logs, logs, live=True, recheck=True)['bizinfo']['new_ids'] == 1
    visits.assert_called_once_with(['bizinfo'])


def test_known_single_response_is_not_a_failed_second_page():
    item = dict(success=True, count=169, pages_read=1, errors=[])
    info = check.history_result('korail_bid', (478, item))
    assert info['verdict'] == 'single_response' and info['second'] is None


def test_logged_advance_and_restricted_hosts_need_no_request(monkeypatch):
    probe = Mock()
    monkeypatch.setattr(check, 'check_domain', probe)
    logs = {'bizinfo': (478, dict(count=17, success=True, pages_read=2, errors=[]))}
    keys = ['bizinfo', 'cleaneye_bid', 'jeonbuk_notice', 'lh_service', 'ex_service', 'korail_bid']
    report = check.audit(logs, keys, live=True)
    assert set(report) == set(keys)
    assert report['cleaneye_bid']['verdict'] == 'unverified'
    probe.assert_not_called()


def test_no_requests_without_explicit_opt_in(monkeypatch):
    probe = Mock()
    monkeypatch.setattr(check, 'check_domain', probe)
    report = check.audit({}, check.FEEDS, live=False)
    assert set(report) == set(check.FEEDS)
    probe.assert_not_called()


def test_terminal_first_page_and_blocked_domain(monkeypatch):
    calls = []
    def fetch(crawler, page):
        calls.append((crawler.key, page))
        if crawler.key == 'snip':
            return make_page(1, last=True)
        crawler.fetch()
    for key in ('snip', 'snip_bid', 'another'):
        monkeypatch.setitem(check.FEEDS, key, Feed('공고', 'https://www.example.kr/list', fetch))
    mock = Mock()
    mock.return_value.status_code = 429
    monkeypatch.setattr('requests.Session.request', mock)
    result = check.check_domain(['snip', 'snip_bid', 'another'])
    assert calls == [('snip', 1), ('snip_bid', 1)]
    assert result['snip']['verdict'] == 'last_page' and result['snip']['second'] is None
    assert result['snip_bid']['verdict'] == 'blocked'
    assert result['another']['verdict'] == 'blocked'
    assert mock.call_count == 1 and not mock.call_args.kwargs['allow_redirects']


def test_throttle_between_two_boards_on_one_host(monkeypatch):
    def fetch(crawler, page):
        crawler.fetch(params={'page': page})
        return make_page(page)

    for key in ('snip', 'snip_bid'):
        monkeypatch.setitem(check.FEEDS, key, Feed('공고', 'https://www.example.kr/list', fetch))
    mock = Mock()
    mock.return_value.status_code = 200
    monkeypatch.setattr('requests.Session.request', mock)
    pause = Mock()
    monkeypatch.setattr(check.time, 'sleep', pause)
    monkeypatch.setattr(check.time, 'monotonic', lambda: 2.0)
    result = check.check_domain(['snip', 'snip_bid'])
    assert mock.call_count == 4
    assert pause.call_count == 3 and all(c.args[0] >= 2 for c in pause.call_args_list)
    assert all(v['verdict'] == 'distinct' for v in result.values())


def test_second_call_within_page_and_external_url_are_blocked(monkeypatch):
    def fetch(crawler, page):
        crawler.fetch()
        crawler.fetch()

    monkeypatch.setitem(check.FEEDS, 'snip', Feed('공고', 'https://www.example.kr/list', fetch))
    mock = Mock()
    mock.return_value.status_code = 200
    monkeypatch.setattr('requests.Session.request', mock)
    assert check.check_domain(['snip'])['snip']['verdict'] == 'unverified'
    assert mock.call_count == 1
    monkeypatch.setitem(check.FEEDS, 'snip', Feed('공고', 'https://www.example.kr/list',
                                                lambda c, p: c.fetch('https://apis.data.go.kr/detail')))
    assert check.check_domain(['snip'])['snip']['verdict'] == 'unverified'
    assert mock.call_count == 1
