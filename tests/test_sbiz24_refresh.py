"""소상공인24에서 수집된 공고가 같은 번호로 수정·연장될 때의 저장 규칙."""
from datetime import datetime

import pytest

from crawlers.sbiz24_crawler import Sbiz24Crawler
from database import Tender
from scheduler import _refresh_notice


def _notice(**changes):
    item = dict(pbancSn=769, pbancNm='소상공인 모집 공고',
                rcptPd={'from': '2026-06-12 09:00', 'to': '2026-07-03 18:00'})
    return Sbiz24Crawler()._parse_item({**item, **changes})


def test_same_sbiz_notice_updates_changed_title_and_application_start_once():
    original = Tender(**_notice())
    incoming = _notice(pbancNm='소상공인 모집 공고(수정)',
                       rcptPd={'from': '2026-06-18 10:00', 'to': '2026-07-03 18:00'})
    incoming['_site_key'] = 'sbiz24'
    assert _refresh_notice(original, incoming)
    assert original.title == '소상공인 모집 공고(수정)'
    assert original.announced_date == datetime(2026, 6, 18, 10)
    assert original.deadline_date == datetime(2026, 7, 3, 18)
    assert not _refresh_notice(original, incoming)


def test_missing_application_dates_keep_known_start_and_deadline():
    original = Tender(**_notice())
    incoming = _notice(pbancNm='소상공인 모집 공고(연장)', rcptPd={})
    incoming['_site_key'] = 'sbiz24'
    assert _refresh_notice(original, incoming)
    assert original.title == '소상공인 모집 공고(연장)'
    assert original.announced_date == datetime(2026, 6, 12, 9)
    assert original.deadline_date == datetime(2026, 7, 3, 18)


@pytest.mark.parametrize('changed', [
    {'tender_number': 'SBIZ24-770'}, {'source_site': '다른 기관'},
    {'url': 'https://www.sbiz24.kr/#/pbanc/770'}, {'url': ''},
    {'url': 'https://example.org/#/pbanc/769'},
])
def test_different_number_source_or_link_cannot_overwrite_sbiz(changed):
    original = Tender(**_notice())
    incoming = _notice(pbancNm='다른 공고', rcptPd={'to': '2026-09-12 15:00'})
    incoming.update(_site_key='sbiz24', **changed)
    assert not _refresh_notice(original, incoming)
    assert original.title == '소상공인 모집 공고'
    assert original.deadline_date == datetime(2026, 7, 3, 18)
