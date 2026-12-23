"""판판대로 공개 목록과 해당 상세 화면의 날짜·식별자 대응 검증."""
from datetime import datetime
import json

import pytest

from crawlers.generic_crawler import GenericCrawler


LIST_URL = 'https://fanfandaero.kr/portal/v2/selectSprtBizPbancList.do'
ITEM = {
    'sprtBizCd': '202603041800', 'sprtBizNm': '2026 온라인쇼핑몰 판매 지원사업 추가모집',
    'pbancRlsBgngYmd': '20261204', 'rcritBgngYmd': '20261204', 'rcritEndYmd': '20261218',
    'rcritEndTime': '18:00:00', 'rcritEndChk': 'N', 'aplyPsblYn': 'Y', 'operInstNm': None,
}


def make_crawler(url=LIST_URL):
    return GenericCrawler('판판대로(중소벤처기업부)', {
        'url': 'https://fanfandaero.kr', 'crawl_url': url, 'crawl_type': 'api_json',
        'default_agency': '중소벤처기업부',
        'api_field_map': {'tender_number': 'sprtBizCd', 'title': 'sprtBizNm',
                          'announced_date': 'rcritBgngYmd', 'deadline_date': 'rcritEndYmd'},
        'url_template': 'https://fanfandaero.kr/portal/preSprtBizPbancDetail.do?sprtBizCd={tender_number}',
    })


def test_old_settings_resolve_to_public_v2_detail_with_exact_deadline():
    row = make_crawler()._convert_api_item(ITEM)
    assert row['url'] == 'https://fanfandaero.kr/portal/v2/preSprtBizPbancDetail.do?sprtBizCd=202603041800'
    assert row['tender_number'] == ITEM['sprtBizCd'] and row['title'] == ITEM['sprtBizNm']
    assert row['announced_date'] == datetime(2026, 12, 4)
    assert row['deadline_date'] == datetime(2026, 12, 18, 18)
    assert row['agency'] == '중소벤처기업부' and row['bid_method'] == '미확인'
    assert json.loads(row['extra_data'])['application_status'] == '모집중'


def test_publication_can_start_after_applications_and_time_may_be_missing():
    row = make_crawler()._convert_api_item(dict(
        ITEM, pbancRlsBgngYmd='20260904', rcritBgngYmd='20260407', rcritEndTime='',
        operInstNm='수행기관', aplyPsblYn='N', aplyDdlnYn='Y',
    ))
    assert row['announced_date'] == datetime(2026, 9, 4)
    assert row['deadline_date'] == datetime(2026, 12, 18, 23, 59, 59)
    assert row['agency'] == '수행기관'
    extra = json.loads(row['extra_data'])
    assert extra['deadline_date_only'] is True and extra['application_status'] == '신청마감'


def test_budget_exhaustion_supersedes_nominal_deadline_and_missing_publication_stays_unknown():
    row = make_crawler()._convert_api_item(dict(
        ITEM, pbancRlsBgngYmd=None, rcritEndChk='Y', rcritEndYmd='20261231',
    ))
    assert row['announced_date'] is None and row['deadline_date'] is None
    assert json.loads(row['extra_data'])['deadline_note'] == '예산소진시까지'


@pytest.mark.parametrize('bad_code', [None, '', '202603041800&other=1', '123'])
def test_invalid_codes_do_not_create_broken_detail_links(bad_code):
    assert make_crawler()._convert_api_item(dict(ITEM, sprtBizCd=bad_code)) is None


def test_unrelated_json_api_still_uses_its_own_template():
    other = make_crawler('https://example.org/announcements')
    other.url_template = 'https://example.org/entry/{tender_number}'
    assert other._convert_api_item(ITEM)['url'] == 'https://example.org/entry/202603041800'
