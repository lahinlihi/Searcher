"""범용 JSON 목록의 종료 조건을 유한한 모의 응답으로 확인한다."""
from threading import Event
from unittest.mock import Mock

import pytest
import requests

from crawlers.generic_crawler import GenericCrawler
from bs4 import BeautifulSoup


def board(monkeypatch, *pages, limit=4):
    crawler = GenericCrawler('성동구', dict(
        crawl_url='https://www.sd.go.kr/list', url='https://www.sd.go.kr',
        crawl_type='list', max_items=limit, pagination={'param': 'pageIndex'},
        selectors={'item': 'li', 'title': 'a'}))
    html = [BeautifulSoup(''.join(
        f'<li><a href="/view?nttNo={n}&pageIndex={p}">같은 제목</a></li>'
        for n in numbers), 'html.parser') if numbers is not None else None
        for p, numbers in enumerate(pages, 1)]
    fetch = Mock(side_effect=html)
    monkeypatch.setattr(crawler, 'fetch_page', fetch)
    return crawler, fetch


def test_different_article_numbers_same_title_with_pinned_posts(monkeypatch):
    crawler, fetch = board(monkeypatch, [1, 2], [1, 3], [1, 4])
    result = crawler.crawl()
    assert result['success'] and result['count'] == 4
    assert fetch.call_count == crawler.pages_read == 3
    assert 'nttNo=4' in result['data'][-1]['url']


def test_missing_title_link_is_not_counted_as_a_blank_spacer(monkeypatch):
    crawler, fetch = board(monkeypatch, [1])
    crawler.pagination = {}
    fetch.side_effect = [BeautifulSoup(
        '<li></li><li><a href="/view?nttNo=1">공고</a></li><li><a href="/view?nttNo=2"></a></li>',
        'html.parser')]
    result = crawler.crawl()
    assert result['count'] == 1 and not result['success']
    assert crawler.page_checks[0]['skipped'] == 1


@pytest.mark.parametrize('next_page,why', [([2, 1], '반복'), (None, '응답'), ([], '공고 행')])
def test_incomplete_html_board_keeps_first_page_and_reports_it(monkeypatch, next_page, why):
    crawler, fetch = board(monkeypatch, [1, 2], next_page)
    result = crawler.crawl()
    assert not result['success'] and result['count'] == 2
    assert why in str(result['errors']) and '2쪽' in str(result['errors'])
    assert fetch.call_count == 2 and crawler.pages_read == 1


def api(monkeypatch, *pages, **options):
    crawler = GenericCrawler('기관', {
        'crawl_type': 'api_json', 'api_items_key': 'rows', 'api_total_key': 'total',
        'api_page_size': 2, 'max_items': 8, 'api_field_map': {'title': 'name', 'tender_number': 'id'},
        **options,
    })
    crawler.cancel_event = Event()
    post = Mock(side_effect=[Mock(**{'json.return_value': page}) for page in pages])
    monkeypatch.setattr(requests, 'post', post)
    return crawler, post


def page(*ids, total=6):
    return {'rows': [{'name': '같은 제목', 'id': number} for number in ids], 'total': total}


def test_repeated_page_reports_error_and_keeps_unique_rows(monkeypatch):
    crawler, post = api(monkeypatch, page(1, 2), page(2, 1))
    result = crawler.crawl()
    assert post.call_count == 2
    assert not result['success'] and '반복' in str(result['errors'])
    assert [t['tender_number'] for t in result['data']] == ['1', '2']
    assert crawler.page_checks[-1]['new'] == 0 and crawler.page_checks[-1]['repeated'] == 2


def test_partial_last_page_does_not_claim_unprocessed_rows(monkeypatch):
    crawler, post = api(monkeypatch, page(1, 2), page(3, 4), max_items=3)
    assert crawler.crawl()['count'] == 3 and post.call_count == 2
    assert crawler.page_checks[1]['new'] == 1 and crawler.page_checks[1]['unread'] == 1


def test_unreadable_full_page_cannot_cause_unbounded_requests(monkeypatch):
    crawler, post = api(monkeypatch, {'rows': [{}, {'name': None, 'id': 1}]})
    result = crawler.crawl()
    assert post.call_count == 1
    assert result['count'] == 0 and not result['success']


@pytest.mark.parametrize('number', ['', None, '   ', 'null', 'None'])
def test_missing_configured_id_cannot_reach_unique_index(monkeypatch, number):
    crawler, post = api(monkeypatch, page(number, '123', total=2))
    result = crawler.crawl()
    assert post.call_count == 1
    assert [t['tender_number'] for t in result['data']] == ['123']
    assert not result['success']


def test_cancelled_before_start(monkeypatch):
    crawler, post = api(monkeypatch, page(1, 2))
    crawler.cancel_event.set()
    assert not crawler.crawl()['success']
    post.assert_not_called()


def test_cancelled_between_pages(monkeypatch):
    crawler, post = api(monkeypatch)
    def respond(*args, **kwargs):
        crawler.cancel_event.set()
        return Mock(**{'json.return_value': page(1, 2)})
    post.side_effect = respond
    result = crawler.crawl()
    assert post.call_count == 1
    assert result['count'] == 2 and not result['success']


def test_numeric_string_total_and_no_id_mapping(monkeypatch):
    crawler, post = api(monkeypatch, page(1, 2, total='3'), page(3, total='3'))
    assert crawler.crawl()['count'] == 3 and post.call_count == 2
    crawler, _ = api(monkeypatch, page(None, total=1), api_field_map={'title': 'name'})
    assert crawler.crawl()['data'][0]['tender_number'].startswith('기관-')


def test_partially_overlapping_pages_are_bounded_and_reported(monkeypatch):
    crawler, post = api(monkeypatch, page(1, 2), page(2, 3), max_items=4)
    result = crawler.crawl()
    assert post.call_count == 2
    assert result['count'] == 3 and not result['success']


def test_malformed_total_preserves_valid_rows(monkeypatch):
    crawler, _ = api(monkeypatch, page(1, total='미정'))
    result = crawler.crawl()
    assert result['count'] == 1 and not result['success']
