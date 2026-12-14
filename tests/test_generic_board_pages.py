"""기관 페이지 번호 링크를 축약한 표본이다. 외부 호출 없이 실제 요청 주소를 확인한다."""
from unittest.mock import Mock

from bs4 import BeautifulSoup
import pytest
import requests

from crawlers.generic_crawler import GenericCrawler


_HRD = 'https://www.hrdkorea.or.kr/3/1/1'
_NIPA = 'https://www.nipa.kr/home/2-2/'
_KHIDI = 'https://www.khidi.or.kr/board?menuId=MENU01108'
_KHIDI_NEXT = ('?pageNum=2&rowCnt=10&menuId=MENU01108&maxIndex=00489536359998'
               '&minIndex=00489510459998&schType=0&schText=&schStartDate=&schEndDate='
               '&boardStyle=&categoryId=&continent=')


@pytest.mark.parametrize('code, recover', [(400, True), (401, False), (403, False), (429, False)])
def test_hrd_public_list_uses_browser_only_for_empty_400(monkeypatch, code, recover):
    crawler = GenericCrawler('한국산업인력공단', dict(
        crawl_url=_HRD, url=_HRD, crawl_type='list', selectors={'item':'li','title':'a'}))
    response = requests.Response()
    response.status_code, response.url, response._content = code, _HRD, b''
    crawler.session.get = Mock(return_value=response)
    monkeypatch.setattr('time.sleep', lambda n: None)
    driver = Mock()
    def open_page(url):
        number = 2 if 'pageNo=2' in url else 1
        driver.page_source = f'<li><a href="?k={number}">공고{number}</a></li>'
        if number == 1:
            driver.page_source += '<a href="?pageNo=2&searchType=&searchText=">2</a>'
    driver.get.side_effect = open_page
    crawler.driver = driver
    result = crawler.crawl()
    assert result['success'] is recover
    assert crawler.session.get.call_count == 1 and not crawler.use_selenium
    assert crawler.page_retries == int(recover)
    assert driver.get.call_count == result['count'] == (2 if recover else 0)


def _run(monkeypatch, base, pages, **settings):
    config = dict(crawl_url=base, url=base, crawl_type='list', max_items=settings.pop('max_items', 10),
                  selectors={'item': 'tbody tr', 'link': 'a', 'title': 'td:nth-child(2)'}, **settings)
    crawler = GenericCrawler('시험기관', config)
    docs = []
    for num, pager in enumerate(pages, 1):
        html = (f'<table><tbody><tr><td>{num}</td><td><a href="/view?id={num}">'
                f'{num}차 채용 안내</a></td><td>2026-12-14</td></tr></tbody></table>'
                f'<div class="page">{pager}</div>')
        docs.append(BeautifulSoup(html, 'html.parser'))
    fetch = Mock(side_effect=docs)
    monkeypatch.setattr(crawler, 'fetch_page', fetch)
    result = crawler.crawl()
    return [call.args[0] for call in fetch.call_args_list], result


@pytest.mark.parametrize('url,options,href', [
    (_KHIDI, {}, _KHIDI_NEXT),
    (_KHIDI, {'pagination': None}, _KHIDI_NEXT),
    (_HRD, {'pagination': {'param': 'pageIndex', 'start': 1}}, '?pageNo=2&searchType=&searchText='),
    (_NIPA, {'pagination': {'param': 'page', 'start': 1}}, '?curPage=2'),
    (_NIPA, {}, '?curPage=2'),
])
def test_board_uses_its_own_numbered_link(monkeypatch, url, options, href):
    link = f'<a href="{href.replace("&", "&amp;")}\n">2</a>'
    calls, result = _run(monkeypatch, url, [link + link, ''], **options)
    assert calls == [url, url.partition('?')[0] + href]
    assert result['success'] and result['count'] == 2


def test_khidi_uses_new_bounds_for_each_page(monkeypatch):
    third = _KHIDI_NEXT.replace('pageNum=2', 'pageNum=3').replace('48953635', '48951045')
    calls, result = _run(monkeypatch, _KHIDI, [
        f'<a href="{_KHIDI_NEXT}">2</a>', f'<a href="{third}">3</a>', ''])
    assert calls == [_KHIDI, _KHIDI.partition('?')[0] + _KHIDI_NEXT, _KHIDI.partition('?')[0] + third]
    assert result['count'] == 3


def test_khidi_both_empty_bounds_in_numbered_link_are_valid(monkeypatch):
    # 실제 4쪽에서 5쪽으로 갈 때 두 인덱스가 함께 빈 값으로 바뀐다.
    href = _KHIDI_NEXT.replace('00489536359998', '').replace('00489510459998', '')
    calls, result = _run(monkeypatch, _KHIDI, [f'<a href="{href}">2</a>', ''])
    assert calls == [_KHIDI, _KHIDI.partition('?')[0] + href]
    assert result['success'] and result['count'] == 2


@pytest.mark.parametrize('url,link', [
    (_KHIDI, _KHIDI_NEXT.replace('MENU01108', 'MENU01109')),
    (_KHIDI, '?pageNum=2&menuId=MENU01108'),
    (_KHIDI, _KHIDI_NEXT.replace('00489510459998', '')),
    (_KHIDI, _KHIDI_NEXT.replace('00489510459998', 'invalid')),
    (_NIPA, 'https://example.org/?curPage=2'),
    (_NIPA, '?curPage=2&curPage=1'),
    (_NIPA, '?curPage=3'),
    (_HRD, '?pageNo=2&k=56236'),
    (_HRD, 'javascript:go(2)'),
])
def test_missing_wrong_or_external_link_does_not_guess_an_address(monkeypatch, url, link):
    calls, _ = _run(monkeypatch, url, [f'<a href="{link}">2</a>'])
    assert calls == [url]


def test_other_board_keeps_configured_page_offset(monkeypatch):
    url = 'https://www.khidi.or.kr/board?menuId=MENU99999'
    calls, result = _run(monkeypatch, url, ['<a href="?pageNum=2">2</a>', ''], max_items=2,
                         pagination={'param': 'start', 'start': 0, 'step': 10})
    assert calls == [url, url + '&start=10']
    assert result['count'] == 2

