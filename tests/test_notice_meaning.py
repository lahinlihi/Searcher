from datetime import datetime

import pytest

from crawlers.notice_feed import Feed, Notice, NoticeCrawler


@pytest.mark.parametrize('title, expected', [
    ('[취소공고 후 신규공고] 용역 제안서 평가 결과', '결과공고'),
    ('2026 기업지원 5차 선정결과 공고', '결과공고'),
    ('제안서 평가위원회 평가결과 공개', '결과공고'),
    ('기술 평가위원 후보자 모집', '일반'),
    ('지원 선정결과 발표 및 추가모집', '일반'),
    ('[취소공고] 위탁운영 용역', '취소공고'),
    ('연구결과 활용 용역', '일반'),
])
def test_notice_result_marker(title, expected):
    crawler = NoticeCrawler('test', Feed('시험', 'https://example.com', lambda c, p: None))
    row = crawler._row(Notice('1', title, 'https://example.com/view/1', datetime(2026, 12, 14)))
    assert row['status'] == expected


def test_real_kosmes_list_and_smart_factory_relative_path():
    from crawlers.kosmes_crawler import KosmesCrawler
    from crawlers.smb24_api_crawler import SMB24ApiCrawler
    from database import Tender
    row = KosmesCrawler({})._parse_item(dict(BUBD_BID_PUAN_SLNO=3559, TITL_NM='사업',
        BIDPRICE_STIME='2026-12-09 10:00', BIDPRICE_TTIME='2026-12-11 10:00'))
    assert row['url'].startswith('https://www.kosmes.or.kr/nsh/SH/NTS/SHNTS005M0.do')
    assert Tender(**row).source_list_only
    path = '/usr/bg/ba/ma/bsnsPbancDtl?pbancId=2026-N-0061&pbancSn=3'
    row = SMB24ApiCrawler({})._parse_item(dict(pblancSeq='1', pblancNm='공고', pblancDtlUrl=path))
    assert row['url'] == 'https://www.smart-factory.kr' + path


def test_confirmed_hour_preserved_when_only_date_is_listed():
    from scheduler import _refresh_notice
    from database import Tender
    exact = datetime(2027, 1, 18, 11)
    t = Tender(source_site='한국콘텐츠진흥원', deadline_date=exact)
    row = dict(_site_key='kocca', deadline_date=exact.replace(hour=23,minute=59,second=59))
    _refresh_notice(t, row)
    assert t.deadline_date == exact
    row['deadline_date'] = row['deadline_date'].replace(day=21)
    assert _refresh_notice(t, row) and t.deadline_date == row['deadline_date']
    assert not _refresh_notice(t, row)


@pytest.mark.parametrize('key,code,calls', [
    ('jungnang_eminwon',400,2), ('seocho_eminwon',400,2), ('board',400,1),
    ('seocho_eminwon',429,1), ('jungnang_eminwon',403,1),
])
def test_only_transient_board_400_gets_one_retry(key, code, calls, monkeypatch):
    import requests
    from unittest.mock import Mock
    c = NoticeCrawler(key, Feed('시험', 'https://example.com', lambda c, p: None))
    c.cancel_event = Mock()
    c.cancel_event.is_set.return_value = False
    r = requests.Response()
    r.status_code = code
    monkeypatch.setattr(c.session, 'get', Mock(return_value=r))
    with pytest.raises(requests.HTTPError):
        c.fetch()
    assert c.session.get.call_count == calls


def test_lh_restart_reuses_only_verified_posting_and_exact_revision(app, make_tender):
    from scheduler import _restore_lh_dates
    from crawlers.enterprise_sources import FEEDS
    c = NoticeCrawler('lh_service', FEEDS['lh_service'])
    a = make_tender(source_site=c.site_name, tender_number='FEED:lh_service:2604501-00', title='위탁 용역')
    make_tender(source_site=c.site_name, tender_number='FEED:lh_service:2604502-00', announced_date=None)
    _restore_lh_dates(c)
    assert c._lh_dates == {('2604501-00', a.title, a.deadline_date, ''): a.announced_date}
