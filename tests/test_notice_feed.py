from datetime import date, datetime, timedelta
from dataclasses import replace
from threading import Event
from unittest.mock import Mock

import pytest
import requests

from crawlers.notice_feed import Feed, Notice, NoticeCrawler, Page


def item(n=1, age=0, title="사업 모집"):
    return Notice(str(n), title, "https://example.org/view/" + str(n),
                  datetime.now() - timedelta(days=age))


def worker(*pages, limit=8, ordered=True):
    return NoticeCrawler("board", Feed("시청", "https://example.org", Mock(side_effect=pages),
                                       limit, ordered))


def test_overlap_pinned_and_distinct_ids():
    c = worker(Page([item(3, 40), item(1)]), Page([item(3, 40), item(2)]),
               Page([item(4, 9)]))
    r = c.crawl()
    assert r['success'] and r['count'] == 3
    assert len({t['tender_number'] for t in r['data']}) == 3
    assert c.feed.fetch.call_count == 3
    assert c.page_checks[1] == dict(page=2, rows=2, new=1, repeated=1, skipped=0,
                                   sample_id='FEED:board:2')


def test_undated_count_is_local_to_the_affected_page():
    c = worker(Page([item(1)]), Page([item(2)], last=True, undated=1))
    result = c.crawl()
    assert result['success'] and result['count'] == 2
    assert 'undated' not in c.page_checks[0]
    assert c.page_checks[1]['undated'] == 1 and c.page_checks[1]['skipped'] == 0


def test_open_deadline_survives_old_posting_date_and_stops_after_closed_page():
    opened = datetime.now() + timedelta(days=4)
    c = worker(Page([replace(item(1, 8), deadline=opened)]),
               Page([replace(item(2, 9), deadline=opened)]),
               Page([replace(item(3, 10), deadline=opened - timedelta(days=5))]))
    c.feed = replace(c.feed, follow_active=True)
    r = c.crawl()
    assert r['success'] and c.pages_read == 3
    assert [row['tender_number'] for row in r['data']] == ['FEED:board:1', 'FEED:board:2']
    assert c.page_checks[-1]['new'] == 1


def test_repeat_is_logged_without_a_new_sample_and_next_run_resets():
    c = worker(Page([item()]), Page([item()]), Page([item(2)], last=True))
    assert not c.crawl()['success']
    assert c.page_checks[-1]['new'] == 0 and 'sample_id' not in c.page_checks[-1]
    assert c.crawl()['success'] and len(c.page_checks) == 1


def test_second_page_uses_a_saved_sample_after_date_filter():
    c = worker(Page([item(1)]), Page([item(2, 30), item(3)], last=True))
    assert c.crawl()['success']
    assert c.page_checks[1]['sample_id'] == 'FEED:board:3'
    assert c.page_checks[1]['outside_range'] == 1


def test_first_page_out_of_order_is_not_a_safe_cutoff():
    # 날짜가 역전된 공모 게시판 순서를 두 행 단위로 재현한다.
    def notice(n, day):
        return Notice(str(n), '공모 안내', f'https://example.org/view/{n}',
                      datetime.fromisoformat(day))

    c = worker(Page([notice(1, '2026-11-25'), notice(2, '2026-12-04')]),
               Page([notice(3, '2026-12-11'), notice(4, '2026-01-26')], last=True))
    result = c.crawl(since=date(2026, 12, 11))
    assert c.pages_read == 2
    assert [row['tender_number'] for row in result['data']] == [
        'FEED:board:1', 'FEED:board:2', 'FEED:board:3']


def test_old_pinned_rows_allow_at_most_one_extra_page():
    pinned = item(9, 120)
    c = worker(Page([pinned, item(1, 20)]), Page([pinned, item(2, 25)]))
    result = c.crawl()
    assert result['success'] and c.pages_read == 2 and result['count'] == 2


@pytest.mark.parametrize('first', [
    Page([item(1, 20), item(2, 21)]), Page([item(1, 21), item(2, 20)], last=True)])
def test_no_extra_request_for_ordered_or_final_old_first_page(first):
    c = worker(first)
    result = c.crawl()
    assert result['success'] and c.pages_read == 1


@pytest.mark.parametrize('page', [Page([]), Page([item()]), Page([item(2)], last=True, skipped=1),
                                  requests.Timeout(), Page([item(2, title="")])])
def test_partial_is_visible(page):
    r = worker(Page([item()]), page).crawl()
    assert not r['success'] and r['data'][0]['title'] == '사업 모집'


def test_limit_and_stop():
    c = worker(Page([item()]), limit=1)
    c.cancel_event = Event()
    c.cancel_event.set()
    assert not c.crawl()['success'] and not c.feed.fetch.called
    c.cancel_event.clear()
    assert '상한' in str(c.crawl()['errors'])


def test_unordered_and_cancellation():
    c = worker(Page([item(1, 31)]), Page([item(2, 33, '[취소] 지역 지원')], last=True), ordered=False)
    result = c.crawl(since=date.today())
    assert result['count'] == 2 and result['data'][1]['status'] == '취소공고'


def test_read_only_post_no_retry_on_limit():
    c = worker()
    response = requests.Response()
    response.status_code = 429
    c.session.post = Mock(return_value=response)
    with pytest.raises(requests.HTTPError):
        c.fetch(method='POST', data={'page': 1})
    assert c.session.post.call_count == 1


def test_registry_disabled_and_roundtrip(app, monkeypatch):
    from dataclasses import replace
    import scheduler
    from database import Tender
    notice = replace(item(), bid_method="수의계약")
    crawler = worker(Page([notice], True), Page([replace(notice, title='[취소] 사업 모집')], True))
    monkeypatch.setitem(scheduler.NOTICE_FEEDS, 'board', crawler.feed)
    config = scheduler.collection_sites({'sites_config': {'board': {'enabled': False}}})
    assert not config['board']['enabled'] and config['board']['crawler_type'] == 'notice_feed'
    monkeypatch.setattr(scheduler, '_store_new_vectors', lambda: None)
    monkeypatch.setattr(scheduler.CrawlScheduler, '_load_crawlers', lambda self: None)
    runner = scheduler.CrawlScheduler(app)
    runner.crawlers = {'board': crawler}
    assert runner._enabled_crawlers(config) == {}
    assert runner.run_manual_crawl(['board'])['new_tenders'] == 1
    assert runner.run_manual_crawl(['board'])['new_tenders'] == 0
    row = Tender.query.one()
    assert (row.title, row.status, row.bid_method) == ('[취소] 사업 모집', '취소공고', '수의계약')


def test_old_verified_feed_reports_last_date_without_permanent_partial():
    from scheduler import _site_report
    c = worker(Page([item(age=60)], True))
    info = _site_report(c, c.crawl(), 1)
    assert info['success'] and info['pages_read'] == 1
    assert '45일' in info['activity_note'] and not info.get('warning')
    assert _site_report(c, dict(success=True, data=[]), 1)['warning']


def test_notice_groups_keep_one_request_per_host_and_old_jobs_separate():
    from scheduler import _source_groups
    old = object()
    one, two, three, four = (worker() for i in range(4))
    three.base_url = 'https://example.net'
    four.base_url = 'https://example.edu'
    groups = list(_source_groups(dict(first=old, a=one, b=two, c=three, d=four)))
    assert groups[0] == [('first', old)]
    assert max(map(len, groups)) == 3
    assert sorted(key for group in groups for key, _ in group) == ['a', 'b', 'c', 'd', 'first']
    for group in groups[1:]:
        hosts = [c.base_url for _, c in group]
        assert len(set(hosts)) == len(hosts)
