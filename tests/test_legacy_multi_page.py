"""공개 목록의 페이지 이동·동명 공고·반복 응답을 외부 접속 없이 재현한다."""
from datetime import date
from unittest.mock import Mock

import pytest
import requests

from crawlers.kosmes_crawler import KosmesCrawler
from crawlers.regional_boards import RegionalBoardCrawler, SITE_CONFIGS
from crawlers.sbiz24_crawler import Sbiz24Crawler


def response(payload, status=200):
    result = Mock(status_code=status)
    result.json.return_value = payload
    return result


def kosmes_page(page, numbers, posted='20261210'):
    rows = [{'BUBD_BID_PUAN_SLNO': n, 'TITL_NM': '같은 이름 용역 공고',
             "TO_CHAR(REG_DTM,'YYYYMMDD')": posted} for n in numbers]
    return response({'pageInfo': {'nowPage': str(page)}, 'ds_infoList': rows})


def kosmes(*pages, limit=5, size=2):
    board = KosmesCrawler({'max_items': size, 'max_pages': limit})
    board.cancel_event = Mock()
    board.cancel_event.is_set.return_value = board.cancel_event.wait.return_value = False
    board.session.post = Mock(side_effect=pages)
    return board


def test_kosmes_same_titles_continue_through_since_and_stop_at_older_rows():
    board = kosmes(kosmes_page(1, [30, 29]), kosmes_page(2, [29, 28]), kosmes_page(3, [27, 26], '20261209'))
    got = board.crawl(since=date(2026, 12, 10))
    assert got['success'] and board.pages_read == 3
    assert [r['tender_number'] for r in got['data']] == ['KOSMES-30', 'KOSMES-29', 'KOSMES-28']
    assert [c.kwargs['data']['nowPage'] for c in board.session.post.call_args_list] == ['1', '2', '3']


def test_kosmes_keeps_existing_first_100_including_older_items():
    board = kosmes(kosmes_page(1, range(1, 101), '20261101'), size=100)
    got = board.crawl(since=date(2026, 12, 10))
    assert got['success'] and got['count'] == 100
    board.session.post.assert_called_once()
    assert board.session.post.call_args.kwargs['data']['rowCount'] == '100'


@pytest.mark.parametrize('next_page, reason', [
    (kosmes_page(2, [30, 29]), '반복'),
    (kosmes_page(1, [28, 27]), '페이지'),
    (response({}, 429), '429'),
    (requests.Timeout('sensitive'), 'Timeout'),
    (response({'ds_infoList': []}), '빈'),
    (response({'ds_infoList': ['invalid', {}]}), '판독'),
])
def test_kosmes_failed_second_page_keeps_first_and_stops(next_page, reason):
    board = kosmes(kosmes_page(1, [30, 29]), next_page)
    got = board.crawl(since=date(2026, 12, 10))
    assert not got['success'] and got['count'] == 2
    assert reason in str(got['errors']) and 'sensitive' not in str(got['errors'])
    assert board.session.post.call_count == 2


def test_kosmes_limit_and_cancellation():
    board = kosmes(kosmes_page(1, [30, 29]), limit=1)
    got = board.crawl(since=date(2026, 12, 10))
    assert got['count'] == 2 and '상한' in str(got['errors'])
    board.cancel_event.is_set.return_value = True
    got = board.crawl()
    assert not got['success'] and board.pages_read == 0
    board.session.post.assert_called_once()


def test_kosmes_cancellation_during_interval_does_not_request_next_page():
    board = kosmes(kosmes_page(1, [30, 29]))
    board.cancel_event.wait.return_value = True
    got = board.crawl(since=date(2026, 12, 10))
    assert got['count'] == 2 and '중지' in str(got['errors'])
    board.session.post.assert_called_once()


def sbiz_page(numbers, total=100):
    rows = [{'pbancSn': n, 'pbancNm': '소상공인 지원사업'} for n in numbers]
    return response({'result': True, 'data': {'default': {'list': rows, 'total': total}}})


@pytest.mark.parametrize('numbers, count, error', [
    (range(1, 51), 50, '반복'), (range(51, 101), 100, ''), (range(50, 100), 99, '중복'),
    ([], 50, '빈'), ([None] + list(range(52, 101)), 99, '판독'),
])
def test_sbiz_same_titles_use_real_number_and_detect_missing_rows(numbers, count, error):
    board = Sbiz24Crawler()
    board._init_session = Mock()
    board.session.post = Mock(side_effect=[sbiz_page(range(1, 51)), sbiz_page(numbers)])
    got = board.crawl()
    assert got['count'] == len({r['tender_number'] for r in got['data']}) == count
    assert got['success'] == (not error) and error in str(got['errors'])
    assert [c.kwargs['json']['startRow'] for c in board.session.post.call_args_list] == [0, 50]


def test_sbiz_unknown_total_reports_gap_without_discarding_received_rows():
    board = Sbiz24Crawler()
    board._init_session = Mock()
    page = sbiz_page([11, 12])
    del page.json.return_value['data']['default']['total']
    board.session.post = Mock(return_value=page)
    got = board.crawl()
    assert got['count'] == 2 and '전체 건수' in str(got['errors'])
    board.session.post.assert_called_once()


def test_regional_whole_page_of_equal_titles_keeps_unique_numbers():
    cfg = SITE_CONFIGS['gntp']
    board = RegionalBoardCrawler(cfg['name'], cfg)

    def listing(url, **kw):
        page = kw['params']['pageIndex']
        rows = [{'BUSINESS_NOTI_SEQ': number, 'BUSINESS_NOTI_NM': '지원 공고',
                 'BUSINESS_NOTI_START': '2026-12-10'} for number in (page * 2, page * 2 + 1)]
        return response({'bizNotiList': rows, 'pagination': {
            'lastPageNo': 2, 'currentPageNo': page, 'totalRecordCount': 4}})

    board._get_listing = listing
    got = board.crawl(since=date(2026, 12, 10))
    assert board.pages_read == 2
    assert got['success'] and got['count'] == 4
    assert len({r['url'] for r in got['data']}) == 4
