"""ALIO 공개 입찰 목록을 축약한 응답으로 검증한다. HTTP 전송은 하지 않는다."""
from datetime import date, datetime, timedelta
import json
import threading

import pytest
import requests


def notice(seq, **override):
    return {
        'seq': seq, 'pname': '한국철도공사', 'rtitle': '매장유산 조사 용역',
        'bdate': date.today().isoformat(), 'bidInfoEndDt': '2026.12.24',
        'cdNo': 'B1030', **override,
    }


def page(*items, number=1, total=1):
    return {'status': 'success', 'data': {
        'result': list(items), 'page': {'currPage': number, 'totalPage': total},
    }}


@pytest.fixture
def alio(monkeypatch):
    from crawlers.public_enterprise import SITE_CONFIGS, PublicEnterpriseCrawler

    def setup(*responses, **settings):
        config = {**SITE_CONFIGS['alio_bid'], **settings}
        crawler = PublicEnterpriseCrawler(config['name'], config)
        replies = iter(responses)
        requested = []

        def get(url, *, params, timeout, verify, **kwargs):
            assert url == 'https://www.alio.go.kr/occasional/findBidList.json'
            assert timeout and verify and not params.get('word') and not params.get('area')
            assert kwargs['allow_redirects'] is False and params['countPerPage'] == 100
            requested.append(params['pageNo'])
            reply = next(replies)
            if isinstance(reply, Exception):
                raise reply
            response = requests.Response()
            response.status_code = reply if isinstance(reply, int) else 200
            response._content = json.dumps(reply).encode('utf-8')
            return response

        monkeypatch.setattr(crawler.session, 'get', get)
        return crawler, requested

    return setup


def test_all_fields_keep_real_agencies_numbers_and_detail_links(alio):
    crawler, requests_made = alio(page(
        notice(3608084),
        notice(3608081, pname='한국전력공사', rtitle='[E012608717]154kV 박촌S/S 소방시설공사',
               bidInfoEndDt='2026.12.30 11:00'),
        notice(3608083, pname='전북대학교병원', rtitle='채혈자동화시스템 1SET', bidInfoEndDt=None),
    ))
    result = crawler.crawl()
    assert result['success'] and result['count'] == 3
    railway, power, hospital = result['data']
    assert railway['source_site'] == '알리오 공공기관 입찰공고'
    assert railway['agency'] == '한국철도공사'
    assert railway['bid_method'] == '미확인'
    assert railway['estimated_price'] is None
    assert railway['tender_number'] == 'ALIO-3608084'
    assert railway['url'] == 'https://www.alio.go.kr/occasional/bidDtl.do?seq=3608084'
    assert railway['announced_date'].date() == date.today()
    assert railway['deadline_date'] == datetime(2026, 12, 24, 23, 59, 59)
    assert power['title'] == '[E012608717]154kV 박촌S/S 소방시설공사'
    assert power['deadline_date'] == datetime(2026, 12, 30, 11)
    assert hospital['deadline_date'] is None
    assert requests_made == [1]


@pytest.mark.parametrize(('title', 'status'), [
    ('[취소공고Y26S222000]한빛1,2호기 설치공사', '취소공고'),
    ('(취소)[재공고] 인터넷 유지관리', '취소공고'),
    ('용인시산업진흥원 홍보 영상 제작 용역 입찰 취소 공고', '취소공고'),
    ('[취소공고 후 신규공고] 용인시산업진흥원 홍보 영상 제작 용역 입찰공고', '일반'),
    ('[취소공고 후 신규공고] 용인시산업진흥원 홍보 영상 제작 용역 제안서 평가 결과', '일반'),
    ('[취소공고 후 신규공고] 용역 입찰 변경공고', '변경공고'),
    ('[취소공고 후 신규공고] 용역 입찰 재공고', '재공고'),
    ('[취소공고 후 신규공고] 용역 입찰 취소공고', '취소공고'),
    ('[재공고] 한전 ERP 연결결산분야 유지운영 인력지원', '재공고'),
    ('의료용품 구매 입찰 재공고', '재공고'),
    ('(변경)00개발사업 잔여부지 매장유산 조사 용역', '변경공고'),
    ('(수정) 2027년 상반기 급식재료 단가계약', '변경공고'),
    ('통신망 구성 변경 및 예약 취소 시스템 고도화', '일반'),
])
def test_stage_uses_explicit_title_markers_only(alio, title, status):
    crawler, _ = alio(page(notice(1, rtitle=title)))
    item = crawler.crawl()['data'][0]
    assert (item['title'], item['status']) == (title, status)


def test_inclusive_since_handles_overlap_and_stops_at_older_page(alio):
    since = date.today() - timedelta(days=1)
    boundary = notice(2, bdate=since.strftime('%Y.%m.%d'))
    old = notice(1, bdate=(since - timedelta(days=1)).isoformat())
    crawler, pages = alio(page(notice(4), notice(3), total=9),
                          page(notice(3), boundary, old, number=2, total=9))
    result = crawler.crawl(since=since)
    assert result['success'] and pages == [1, 2]
    assert [r['tender_number'] for r in result['data']] == ['ALIO-4', 'ALIO-3', 'ALIO-2']


def test_transient_retry_only_replays_failed_page(alio):
    crawler, pages = alio(page(notice(2), total=2), requests.Timeout(),
                          page(notice(1), number=2, total=2))
    result = crawler.crawl()
    assert result['success'] and result['count'] == 2 and pages == [1, 2, 2]
    assert crawler.page_retries == 1


def test_redirect_is_not_followed_or_retried(alio):
    crawler, pages = alio(302)
    result = crawler.crawl()
    assert not result['success'] and '302' in str(result['errors']) and pages == [1]


def test_late_edit_does_not_hide_further_current_notices(alio):
    old = notice(3, bdate=(date.today() - timedelta(days=20)).isoformat())
    crawler, pages = alio(page(old, notice(2), total=2), page(notice(1), number=2, total=2))
    result = crawler.crawl()
    assert result['success'] and result['count'] == 2 and pages == [1, 2]


@pytest.mark.parametrize('failure', [
    429, 403, {'status': 'error'}, page(notice(1), number=2, total=3),
    page(number=2, total=3), page(notice(2), number=1, total=3),
])
def test_rate_limit_or_invalid_page_preserves_previous_rows_without_retry(alio, failure):
    crawler, pages = alio(page(notice(1), total=3), failure)
    result = crawler.crawl()
    assert not result['success'] and result['count'] == 1
    assert result['errors'] and pages == [1, 2]


def test_malformed_row_preserves_other_rows_and_reports_partial(alio):
    crawler, _ = alio(page(notice(9), notice(None), notice(8, pname='   '), None))
    result = crawler.crawl()
    assert not result['success'] and result['count'] == 1
    assert result['data'][0]['tender_number'] == 'ALIO-9'


def test_limit_returns_partial_and_next_run_starts_clean(alio):
    crawler, pages = alio(page(notice(1), total=7), page(notice(2)), max_pages=1)
    result = crawler.crawl()
    assert not result['success'] and result['count'] == 1 and pages == [1]
    result = crawler.crawl()
    assert result['success'] and [r['tender_number'] for r in result['data']] == ['ALIO-2']


def test_cancel_before_start_makes_no_request(alio):
    crawler, pages = alio()
    crawler.cancel_event = threading.Event()
    crawler.cancel_event.set()
    result = crawler.crawl()
    assert not result['success'] and pages == []


def test_long_gap_reports_unchecked_dates_and_warning_resets(alio):
    old = date.today() - timedelta(days=9)
    crawler, _ = alio(page(notice(1), notice(2, bdate=old.isoformat())), page(notice(1)))
    crawler.since = old
    result = crawler.crawl()
    assert result['success'] and result['count'] == 1
    assert old.isoformat() in result['warning']
    crawler.since = date.today()
    assert not crawler.crawl().get('warning')


def test_second_attempt_403_ends_crawl_without_retrying_blocked_page(alio):
    crawler, pages = alio(page(notice(1), total=3), 503, 403)
    result = crawler.crawl()
    assert not result['success'] and result['count'] == 1
    assert '403' in str(result['errors']) and pages == [1, 2, 2]


def test_elapsed_budget_stops_before_another_request(alio, monkeypatch):
    clock = iter([0, 1, 146])
    monkeypatch.setattr('crawlers.public_enterprise.monotonic', lambda: next(clock))
    monkeypatch.setattr('crawlers.base_crawler.monotonic', lambda: next(clock))
    crawler, pages = alio(page(notice(1), total=2))
    result = crawler.crawl()
    assert not result['success'] and result['count'] == 1 and pages == [1]
    assert '시간' in str(result['errors'])


def test_short_page_before_last_is_partial_when_total_confirms_omissions(alio):
    partial = page(notice(1), total=2)
    partial['data']['page'].update(totalCount=185)
    crawler, pages = alio(partial, page(notice(2), number=2, total=2))
    result = crawler.crawl()
    assert not result['success'] and result['count'] >= 1
    assert result['errors'] and pages[0] == 1
