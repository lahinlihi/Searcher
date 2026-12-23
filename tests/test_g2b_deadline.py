"""나라장터 형식 변환만 검사한다. 실제 요청은 하지 않는다."""
from datetime import datetime
import json

import pytest

from crawlers.g2b_api_crawler import G2BApiCrawler


@pytest.fixture
def crawler(monkeypatch):
    monkeypatch.setattr('crawlers.base_crawler.get_ca_bundle', lambda: True)
    monkeypatch.delattr('requests.sessions.Session.request')
    return G2BApiCrawler('나라장터 API (용역)', {})


@pytest.mark.parametrize('missing', [{}, {'bidClseDt': ''}, {'bidClseDate': None, 'bidClseDt': None}])
def test_empty_submission_deadline_does_not_use_opening(crawler, missing):
    item = dict(bidNtceNo='R26BK00001234', bidNtceNm='시험 용역', opengDt='2026-12-22 11:00:00',
                bidQlfctRgstDt='2026-12-21 18:00:00', **missing)
    row = crawler._convert_to_tender(item)
    assert row['opening_date'] == datetime(2026, 12, 22, 11)
    assert row['deadline_date'] is None
    assert not json.loads(row['extra_data'])['bidClseDt']


@pytest.mark.parametrize('field,raw', [
    ('bidClseDt', '2026-12-22 10:30:00'),
    ('bidClseDate', '202612221030'),
])
def test_both_deadline_fields_preserve_the_api_value(crawler, field, raw):
    item = {'bidNtceNo': 'R26BK00001234', 'bidNtceNm': '시험 용역',
            'opengDt': '2026-12-22 11:00:00', field: raw}
    row = crawler._convert_to_tender(item)
    assert row['deadline_date'] == datetime(2026, 12, 22, 10, 30)
    assert row['opening_date'] == datetime(2026, 12, 22, 11)
    assert json.loads(row['extra_data'])['bidClseDt'] == raw


def test_verified_deadline_can_equal_opening(crawler):
    raw = '2026-12-22 11:00:00'
    row = crawler._convert_to_tender({'bidNtceNm': '용역 공고', 'opengDt': raw, 'bidClseDt': raw})
    assert row['deadline_date'] == row['opening_date'] == datetime(2026, 12, 22, 11)
    assert json.loads(row['extra_data'])['bidClseDt'] == raw
