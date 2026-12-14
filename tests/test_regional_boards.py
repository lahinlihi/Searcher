"""공식 고시공고 목록의 발췌 구조를 사용한다. 외부 요청과 운영 DB 접근은 없다."""
import json
import threading
from datetime import date, datetime
from urllib.parse import parse_qs, urlsplit

import pytest
import requests
from bs4 import BeautifulSoup

from crawlers.generic_crawler import GenericCrawler


@pytest.mark.parametrize("cell", ["<td>빈 행</td>", "<td><a> </a></td>"])
def test_generic_list_without_readable_titles_reports_failure(monkeypatch, cell):
    crawler = GenericCrawler('목록', {
        'crawl_type': 'list', 'selectors': {'item': 'tr', 'title': 'a'},
    })
    soup = BeautifulSoup(f'<table><tr>{cell}</tr></table>', 'html.parser')
    monkeypatch.setattr(crawler, 'fetch_page', lambda url: soup)
    result = crawler.crawl()
    assert not result['success']
    assert result['count'] == 0
    assert '제목' in result['errors'][0]


def test_generic_list_skips_spacer_without_losing_notice(monkeypatch):
    crawler = GenericCrawler('목록', {
        'crawl_type': 'list', 'selectors': {'item': 'tr', 'title': 'a'},
    })
    soup = BeautifulSoup('<table><tr><td></td></tr><tr><td><a>공고</a></td></tr></table>', 'html.parser')
    monkeypatch.setattr(crawler, 'fetch_page', lambda url: soup)
    result = crawler.crawl()
    assert result['success']
    assert [r['title'] for r in result['data']] == ['공고']


def board(monkeypatch, key, *pages, **config):
    """실제 HTTP 전송만 대체하고 인코딩·상태·쿼리 처리는 그대로 실행한다."""
    from crawlers.regional_boards import SITE_CONFIGS, RegionalBoardCrawler
    options = {**SITE_CONFIGS[key], **config}
    crawler = RegionalBoardCrawler(options['name'], options)
    requests_sent = []

    def respond(request, **kwargs):
        if len(requests_sent) >= len(pages):
            pytest.fail(f'불필요한 추가 요청 {request.url}')
        payload = pages[len(requests_sent)]
        requests_sent.append(request.url)
        if isinstance(payload, Exception):
            raise payload
        response = requests.Response()
        response.url = request.url
        response.status_code = payload if isinstance(payload, int) else 200
        response.encoding = 'utf-8'
        text = payload if isinstance(payload, str) else json.dumps(payload)
        response._content = text.encode()
        return response

    monkeypatch.setattr(crawler.session, 'send', respond)
    return crawler, requests_sent


def test_gb_extracts_individual_links_and_keeps_equal_titles(monkeypatch):
    row = """<tr><td>1479</td><td><a class="board_title" onclick="boardList.view('1658076');">
        <p class="except">입주자 모집 공고(3차) <span class="new_label">NEW</span></p></a></td>
        <td>내수면관상어비즈니스센터</td><td></td><td>6</td><td>2026-12-14</td></tr>"""
    html = '<table class="notice"><tbody>' + row + row.replace('1658076', '1658053') + '</tbody></table>'
    crawler, _ = board(monkeypatch, 'gb', html)
    result = crawler.crawl(since=date(2026, 11, 27))
    assert result['success'], result['errors']
    assert [r['tender_number'] for r in result['data']] == ['경상북도-1658076', '경상북도-1658053']
    first = result['data'][0]
    assert first['title'] == '입주자 모집 공고(3차)'
    assert first['agency'] == '내수면관상어비즈니스센터'
    assert first['url'] == ('https://www.gb.go.kr/page/10109/67.do?pageDtlOrdrNo=1'
                            '&importUrl=/board/view.do&boardMngNo=71&boardNo=1658076')
    assert first['announced_date'] == datetime(2026, 12, 14)
    assert first['deadline_date'] is None
    assert first['bid_method'] == '미확인'


def gb_page(start, count=10, day='2026-12-11'):
    rows = ''.join(f"""<tr><td>1</td><td><a class="board_title" onclick="boardList.view('{i}');">
                  <p class="except">공고 {i}</p></a></td><td>건축디자인과</td>
                  <td></td><td>5</td><td>{day}</td></tr>"""
                   for i in range(start, start + count))
    return f'<table class="notice"><tbody>{rows}</tbody></table>'


def test_gb_reads_next_page_through_inclusive_boundary(monkeypatch):
    crawler, requests_sent = board(monkeypatch, 'gb', gb_page(1658067), gb_page(1658066, 1))
    result = crawler.crawl(since=date(2026, 12, 11))
    assert result['success'] and result['count'] == 11
    assert parse_qs(urlsplit(requests_sent[1]).query)['pageIndex'] == ['2']
    last = result['data'][-1]
    assert last['url'].endswith('&boardNo=1658066')
    assert last['tender_number'] == '경상북도-1658066'


def test_gb_stops_at_date_boundary_without_an_extra_request(monkeypatch):
    mixed = '2026-11-26'.join(gb_page(30).rsplit('2026-12-11', 1))
    crawler, _ = board(monkeypatch, 'gb', mixed)
    result = crawler.crawl(since=date(2026, 11, 27))
    assert result['success'] and result['count'] == 9


def test_private_contract_is_explicit_in_title(monkeypatch):
    rows = gb_page(1, 2).replace("공고 1", "수의계약 안내 공고").replace("공고 2", "수의사 채용")
    crawler, _ = board(monkeypatch, 'gb', rows)
    result = crawler.crawl(since=date(2026, 11, 27))
    assert [r['bid_method'] for r in result['data']] == ['수의계약', '미확인']


def gn_page(start, count=10, day='2026-12-11'):
    rows = ''.join(f"""<tr onclick="viewData('{i}','A')"><td>2026-12</td><td>공고 {i}</td>
                       <td>기획행정과</td><td>{day}</td><td>5</td></tr>"""
                   for i in range(start, start + count))
    return f'<table class="toolBoardList"><tbody>{rows}</tbody></table>'


def test_gn_reads_second_page_and_keeps_original_url(monkeypatch):
    crawler, requests_sent = board(monkeypatch, 'gn', gn_page(56364), gn_page(56363, 1))
    result = crawler.crawl(since=date(2026, 12, 11))
    assert result['success'] and result['count'] == 11
    assert parse_qs(urlsplit(requests_sent[1]).query)['currPageNo'] == ['2']
    last = result['data'][-1]
    assert last['url'].endswith('?command=searchDetail&flag=gosiGL&svp=Y&sido=&sno=56363&gosiGbn=A')
    assert last['tender_number'] == '경상남도-56363'
    assert last['deadline_date'] is None
    assert last['bid_method'] == '미확인'
    assert crawler.page_checks[1]['sample_id'] == '경상남도-56363'


def test_gn_rechecks_only_the_failed_list_page_after_400(monkeypatch):
    monkeypatch.setattr('time.sleep', lambda _: None)
    crawler, sent = board(monkeypatch, 'gn', gn_page(56364), 400, gn_page(56363, 1))
    result = crawler.crawl(since=date(2026, 12, 11))
    assert result['success'] and result['count'] == 11
    assert sent[1] == sent[2] != sent[0] and crawler.page_retries == 1
    assert [p['new'] for p in crawler.page_checks] == [10, 1]


@pytest.mark.parametrize('key,errors', [('gn', [400, 400]), ('gn', [403]), ('gn', [429]), ('gb', [400])])
def test_regional_400_recovery_is_bounded_and_scoped(monkeypatch, key, errors):
    monkeypatch.setattr('time.sleep', lambda _: None)
    crawler, sent = board(monkeypatch, key, *errors)
    result = crawler.crawl(since=date(2026, 12, 11))
    assert not result['success'] and len(sent) == len(errors)
    assert crawler.page_retries == len(errors) - 1


def test_gn_legacy_hash_matches_only_its_detail_page(monkeypatch, app, make_tender):
    from deduplication import mark_duplicates_in_db

    original = make_tender(
        tender_number='경상남도-E6145317', source_site='경상남도', title='공고 56342',
        url='https://minwon.gyeongnam.go.kr/citynet/jsp/sap/SAPGosiBizProcess.do'
            '?command=searchDetail&flag=gosiGL&svp=Y&sido=&sno=56342&gosiGbn=A')
    html = gn_page(56342, 2).replace('공고 56342', '수정한 공고').replace('공고 56343', '공고 56342')
    crawler, _ = board(monkeypatch, 'gn', html)
    rows = crawler.crawl(since=date(2026, 12, 11))['data']
    unique, duplicates = mark_duplicates_in_db(app, rows)
    assert duplicates == 1 and [row['tender_number'] for row in unique] == ['경상남도-56343']
    assert rows[0]['duplicate_of'] == original.tender_number


def test_gwangjin_uses_current_board_and_reads_recently_closed_group(monkeypatch):
    current = """<table><tbody><tr><td>2011</td><td>제2026-1607호</td><td>공고중</td>
      <td class="tit"><a href="/portal/bbs/B0000378/view.do?notAncmtMgtNo=17679&amp;menuNo=200192&amp;pageIndex=1">
      청년창업이룸터 신규 입주자 모집</a></td><td>청년정책과</td>
      <td>2026-12-11</td><td>2026-12-29</td></tr></tbody></table>"""
    closed = current.replace('공고중', '공고종료').replace('17679', '17600').replace('12-29', '12-12')
    crawler, requests_sent = board(monkeypatch, 'gwangjin-gu', current, closed)
    result = crawler.crawl(since=date(2026, 11, 27))
    assert result['success'] and result['count'] == 2
    assert [parse_qs(urlsplit(u).query)['noticeType'][0] for u in requests_sent] == ['Y', 'N']
    first = result['data'][0]
    assert first['url'] == 'https://www.gwangjin.go.kr/portal/bbs/B0000378/view.do?notAncmtMgtNo=17679&menuNo=200192'
    assert first['tender_number'] == '광진구-17679'
    assert first['bid_method'] == '미확인'
    assert first['deadline_date'] is None
    assert json.loads(first['extra_data']) == {'notice_number': '제2026-1607호', 'notice_end_date': '2026-12-29'}


def tp_page(page, last=2, total=2):
    return {
        'bizNotiList': [{
            'BUSINESS_NOTI_SEQ': 3872 - page, 'BUSINESS_NOTI_NM': '공동참여기관 모집',
            'BUSINESS_NOTI_START': '2026-12-07', 'BUSINESS_NOTI_START_TIME': '10:00',
            'BUSINESS_NOTI_END': '2026-12-31',
            'BUSINESS_REPT_END': '2026-12-18', 'BUSINESS_REPT_END_TIME': '16:00',
        }],
        'pagination': {'currentPageNo': page, 'lastPageNo': last, 'totalRecordCount': total},
    }


def test_gntp_respects_json_pagination_and_uses_application_deadline(monkeypatch):
    crawler, requests_sent = board(monkeypatch, 'gntp', tp_page(1), tp_page(2))
    result = crawler.crawl(since=date(2026, 11, 27))
    assert result['success'] and result['count'] == 2
    assert urlsplit(requests_sent[0]).path == '/biz/applyN/list'
    assert parse_qs(urlsplit(requests_sent[1]).query)['pageIndex'] == ['2']
    first = result['data'][0]
    assert first['url'] == 'https://www.gntp.or.kr/biz/applyInfoN/3871'
    assert first['announced_date'] == datetime(2026, 12, 7, 10)
    assert first['deadline_date'] == datetime(2026, 12, 18, 16)
    assert first['bid_method'] == '미확인'


def test_gntp_legacy_url_identifies_same_notice_after_rename(monkeypatch, app, make_tender):
    from deduplication import mark_duplicates_in_db

    original = make_tender(tender_number='경남테크노파크-3F2DFBD2', source_site='경남테크노파크',
                           url='https://www.gntp.or.kr/biz/applyInfo/3869')
    page = tp_page(1, last=1, total=1)
    page['bizNotiList'][0]['BUSINESS_NOTI_SEQ'] = 3869
    crawler, _ = board(monkeypatch, 'gntp', page)
    rows = crawler.crawl(since=date(2026, 11, 27))['data']
    assert mark_duplicates_in_db(app, rows) == ([], 1)
    assert rows[0]['duplicate_of'] == original.tender_number


def test_gntp_incomplete_total_keeps_usable_rows(monkeypatch):
    crawler, _ = board(monkeypatch, 'gntp', tp_page(1, last=1))
    result = crawler.crawl(since=date(2026, 11, 27))
    assert not result['success'] and result['count'] == 1


def test_gntp_includes_older_notices_with_open_applications(monkeypatch):
    crawler, _ = board(monkeypatch, 'gntp', tp_page(1, last=1, total=1))
    result = crawler.crawl(since=date(2026, 12, 14))
    assert result['success']
    assert [row['tender_number'] for row in result['data']] == ['경남테크노파크-3871']


@pytest.mark.parametrize('bad_page', [
    gb_page(1), '<html>첫 화면</html>', requests.Timeout(), 429,
], ids=['repeat', 'redirect', 'timeout', 'rate-limit'])
def test_gb_partial_result_stops_after_repeat_or_failed_page(monkeypatch, bad_page):
    failures = [bad_page] * (2 if isinstance(bad_page, requests.Timeout) else 1)
    crawler, sent = board(monkeypatch, 'gb', gb_page(1), *failures)
    result = crawler.crawl(since=date(2026, 11, 27))
    assert not result['success'] and result['errors']
    assert result['count'] == 10
    assert len(sent) == 1 + len(failures)


def test_recover_just_second_page_after_timeout(monkeypatch):
    crawler, sent = board(monkeypatch, 'gntp', tp_page(1), requests.Timeout(), tp_page(2))
    result = crawler.crawl(since=date(2026, 11, 27))
    assert result['success'] and result['count'] == 2
    assert sent[1] == sent[2] and crawler.page_retries == 1


@pytest.mark.parametrize("status", [403, 429])
def test_generic_never_repeats_blocked_request(monkeypatch, status):
    from unittest.mock import Mock
    crawler = GenericCrawler('목록', {})
    response = requests.Response()
    response.status_code = status
    get = Mock(return_value=response)
    monkeypatch.setattr(crawler.session, 'get', get)
    assert crawler.fetch_page('https://example.org', retry_wait=0) is None
    assert get.call_count == 1 and crawler.page_retries == 0


def test_bad_row_is_reported_but_other_rows_survive(monkeypatch):
    crawler, _ = board(monkeypatch, 'gb', gb_page(1, 2).replace('공고 1', ''))
    result = crawler.crawl(since=date(2026, 11, 27))
    assert not result['success']
    assert [r['title'] for r in result['data']] == ['공고 2']


def test_page_limit_reports_unconfirmed_range(monkeypatch):
    crawler, _ = board(monkeypatch, 'gb', gb_page(1), max_pages=1)
    result = crawler.crawl(since=date(2026, 11, 27))
    assert not result['success'] and result['count'] == 10
    assert '상한' in result['errors'][0]


def test_cancellation_stops_before_request(monkeypatch):
    crawler, _ = board(monkeypatch, 'gb')
    crawler.cancel_event = threading.Event()
    crawler.cancel_event.set()
    result = crawler.crawl()
    assert not result['success'] and result['count'] == 0
