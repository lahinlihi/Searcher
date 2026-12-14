"""서울 계약마당·콘텐츠진흥원 목록의 날짜 의미를 보존한다."""
from datetime import datetime
from unittest.mock import Mock

import pytest
from bs4 import BeautifulSoup

from crawlers.generic_crawler import GenericCrawler


def test_old_kocca_posts_with_valid_application_windows_are_informational():
    from datetime import timedelta
    from scheduler import _site_report
    crawler = GenericCrawler('한국콘텐츠진흥원', {
        'crawl_url':'https://www.kocca.kr/kocca/pims/list.do?menuNo=204104'})
    now = datetime.now()
    data = [{'announced_date':now-timedelta(days=50), 'deadline_date':now+timedelta(days=1)}]
    result = {'data':data, 'success':True}
    report = _site_report(crawler, result, 1)
    assert 'activity_note' in report and 'warning' not in report
    data[0]['deadline_date'] = now-timedelta(days=1)
    assert 'warning' in _site_report(crawler, result, 1)


@pytest.mark.parametrize('first,ending,ok', [
    (True, '데이터가 없습니다.', True),
    (False, '데이터가 없습니다.', False),
    (True, '서비스 오류', False),
])
def test_kocca_explicit_end_only_after_valid_items(first, ending, ok):
    crawler = GenericCrawler('한국콘텐츠진흥원', {
        'crawl_type': 'list',
        'url': 'https://www.kocca.kr',
        'crawl_url': 'https://www.kocca.kr/kocca/pims/list.do?menuNo=204104',
        'pagination': {'param': 'pageIndex', 'start': 1},
        'selectors': {'item': 'table tbody tr', 'title': 'td a', 'link': 'td a'},
    })
    good = """<td data-label="공고일">26.04.23</td><td data-label="접수기간">26.04.27 ~ 26.12.31</td>
              <td><a href="/view.do?intcNo=326D00034004">입주기업 모집</a></td>"""
    pages = ([good] if first else []) + [f'<td colspan="5">{ending}</td>']
    crawler.fetch_page = Mock(side_effect=[
        BeautifulSoup(f'<table><tbody><tr>{cells}</tr></tbody></table>', 'html.parser') for cells in pages])
    result = crawler.crawl()
    assert result['success'] is ok and result['count'] == int(first)
    assert crawler.fetch_page.call_count == len(pages)


def _seoul(dates):
    crawler = GenericCrawler('서울특별시 입찰공고', {
        'url': 'https://contract.seoul.go.kr',
        'crawl_url': 'https://contract.seoul.go.kr/new1/views/pubBidInfo.do',
        'selectors': {'title': 'a', 'link': 'a', 'date_next_row': 'td.daily',
                      'deadline_next_row': 'td.daily.t_right', 'agency_prev_row': 'td.settxt'},
        'text_after_split': '|',
    })
    html = f"""<table><tbody>
    <tr><td class="settxt" colspan="3">자치구 | 송파구</td></tr>
    <tr><td class="setst" colspan="3"><a href="/view">2026-12-01 설명회 관련 용역</a></td></tr>
    <tr>{dates}</tr></tbody></table>"""
    crawler._process_item(BeautifulSoup(html, 'html.parser').select_one('td.setst'), 0)
    return crawler


def test_seoul_opening_is_never_a_bid_deadline():
    crawler = _seoul("""
        <td class="daily">공고일자 | 2026-12-14</td>
        <td class="daily t_center">입찰게시일 | --</td>
        <td class="daily t_right">개찰일시 | 2026-12-28</td>""")
    row, = crawler.results
    assert row['agency'] == '송파구'
    assert row['announced_date'] == datetime(2026, 12, 14)
    assert row['opening_date'] == datetime(2026, 12, 28)
    assert row['deadline_date'] is None
    assert not crawler.errors


def test_seoul_reads_labels_instead_of_column_order_and_keeps_missing_dates_unknown():
    crawler = _seoul("""
        <td class="daily">개찰일시 | 2026-12-29 11:00</td>
        <td class="daily t_center">입찰게시일 | 2026-12-24</td>
        <td class="daily t_right">공고일자 | --</td>""")
    row, = crawler.results
    assert row['announced_date'] is None
    assert row['deadline_date'] is None
    assert row['opening_date'] == datetime(2026, 12, 29, 11)
    assert crawler.errors


def _kocca(announced, period, url='https://www.kocca.kr/kocca/pims/list.do?menuNo=204104'):
    crawler = GenericCrawler('한국콘텐츠진흥원', {
        'url': 'https://www.kocca.kr', 'crawl_url': url,
        'selectors': {'title': 'td a', 'date': 'td:nth-child(4)', 'link': 'td a'},
    })
    html = f"""<tr><td data-label="구분">모집공모</td>
    <td data-label="제목"><a href="/kocca/pims/view.do?intcNo=326D00034004">입주기업 추가모집</a></td>
    <td data-label="공고일">{announced}</td>
    <td data-label="접수기간">{period}</td><td data-label="조회">800</td></tr>"""
    crawler._process_item(BeautifulSoup(html, 'html.parser').tr, 0)
    return crawler


def test_kocca_publication_precedes_application_and_closing_time_is_unknown():
    crawler = _kocca('26.04.23', '26.04.27 ~ 26.12.31')
    row, = crawler.results
    assert row['announced_date'] == datetime(2026, 4, 23)
    assert row['deadline_date'] == datetime(2026, 12, 31, 23, 59, 59)
    assert row['opening_date'] is None
    assert not crawler.errors


def test_kocca_rejects_implausible_years_and_preserves_exact_deadline():
    crawler = _kocca('2226.05.22', '26.05.22 ~ 26.06.05 17:00')
    row, = crawler.results
    assert row['announced_date'] is None
    assert row['deadline_date'] == datetime(2026, 6, 5, 17)
    assert crawler.errors


def test_kocca_same_row_boundaries_do_not_change_unrelated_boards():
    crawler = _kocca('26.04.23', '26.04.27 ~ 26.12.31', url='https://example.org/open/list')
    row, = crawler.results
    assert row['announced_date'] == datetime(2026, 4, 27)
    assert row['deadline_date'] == datetime(2026, 12, 31)
