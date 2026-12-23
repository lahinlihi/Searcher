"""실제 전자조달 목록의 열·차수·게시일·페이지 경계에 대한 오프라인 회귀 검사."""
from datetime import date, datetime
import json
import os
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
import requests

from crawlers.notice_feed import NoticeCrawler


def _crawler(key, serve):
    from crawlers.enterprise_sources import FEEDS

    crawler = NoticeCrawler(key, FEEDS[key])

    def send(request, **kwargs):
        payload = serve(request)
        response = requests.Response()
        response.status_code = 200
        response.encoding = 'utf-8'
        response.url = request.url
        if not isinstance(payload, str):
            payload = json.dumps(payload, ensure_ascii=False)
        response._content = payload.encode()
        return response

    crawler.session.send = send
    return crawler


def test_cleaneye_detail_uses_num_not_row_or_attachment_and_checks_page():
    def listing(request):
        assert parse_qs(urlsplit(request.url).query) == {'pageIndex': ['2']}
        return """
        <form name="bidInfoForm"><input name="pageIndex" value="2"></form>
        <table><tbody>
        <tr><td headers="a">85947</td><td headers="b">안성시시설관리공단</td>
        <td headers="c"><form name="subForm"><input name="num" value="98734">
        <a href="javascript:fn_egov_inqire_notice('0');">셔틀차량 용역 입찰공고</a></form>
        <span>안성시시설관리공단</span><span>2026/12/14</span></td>
        <td headers="d">2026/12/14</td><td headers="e"><a href="#file">첨부</a></td></tr>
        <tr><td headers="a">85946</td><td headers="b">도시공사</td>
        <td headers="c"><a href="#">누락</a></td><td headers="d">2026/12/14</td></tr>
        </tbody></table>
        <div class="paginate_simple"><strong>2</strong><a href="?pageIndex=3">3</a></div>"""

    crawler = _crawler('cleaneye_bid', listing)
    page = crawler.feed.fetch(crawler, 2)
    assert page.skipped == 1 and not page.last
    row, = page.rows
    assert row.uid == '98734'
    assert row.agency == '안성시시설관리공단'
    assert row.title == '셔틀차량 용역 입찰공고'
    assert row.posted == datetime(2026, 12, 14)
    assert row.deadline is None
    assert row.url == 'https://www.cleaneye.go.kr/user/bidInfoDetail.do?num=98734'


def test_kwater_distinguishes_application_deadline_from_bid_and_links_real_detail():
    def listing(request):
        assert request.method == 'POST'
        assert urlsplit(request.url).path == '/bidpblanc/bidpblancsttus/retrievePaginatedBidPblancList.do'
        params = json.loads(request.body)['dmaSearchData']
        assert params['pageIndex'] == 2 and params['recordCountPerPage'] == 50
        assert not params.get('imtPblancYn')
        return {'message': {'code': 'success'}, 'data': {
            'pagination': {'pageIndex': 2, 'pageSize': 2, 'recordCountPerPage': 50, 'totalCount': 52},
            'list': [
                {'tndrPbanno': 'B5202604369', 'tndrPblancDe': '20261211',
                 'tndrPblancNm': '성능평가 용역', 'tndrStat': '참가신청',
                 'tndrPblancEnddt': '20270211', 'cntrctDeptNm': '재무관리처',
                 'ctrmthdCdNm': '일반경쟁', 'cntrctDivNm': '용역', 'rqestAmt': 2250000000},
                {'tndrPbanno': 'B5202604368', 'tndrPblancDe': '2026121', 'tndrPblancNm': '오류'},
            ]}}

    crawler = _crawler('kwater_bid', listing)
    page = crawler.feed.fetch(crawler, 2)
    assert page.skipped == 1 and page.last
    row, = page.rows
    assert row.agency == '한국수자원공사'
    assert row.posted == datetime(2026, 12, 11)
    assert row.deadline is None
    assert row.bid_method == '일반경쟁'
    assert row.url == ('https://ebid.kwater.or.kr/wq/index.do?w2xPath=/ui/index.xml'
                       '&view=/bidpblanc/bidpblancsttus/BIDBD32000002.xml&tndrPbanno=B5202604369')


def test_kwater_rejects_wrong_page_even_with_valid_notice():
    crawler = _crawler('kwater_bid', lambda _: {'message': {'code': 'success'}, 'data': {
        'pagination': {'pageIndex': 2, 'pageSize': 2, 'recordCountPerPage': 50, 'totalCount': 51},
        'list': [{'tndrPbanno': 'B5202604368', 'tndrPblancDe': '20261211', 'tndrPblancNm': '용역'}]}})
    result = crawler.crawl()
    assert not result['success'] and not result['data']


def test_korail_service_single_query_preserves_revisions_and_explicit_cancel():
    def listing(request):
        assert request.method == 'POST' and request.url == 'https://ebid.korail.com/comnRfc.do'
        params = parse_qs(request.body)
        assert json.loads(params['fn'][0]) == {'ZFUNCNM': 'ZMME_EBID_INFO_0009F'}
        fields = {item['name']: item['value_string'] for item in json.loads(params['p'][0])}
        assert fields['I_ZZBIDTYPECODE'] == '5'
        assert fields['I_ERDAT_TO'] == date.today().strftime('%Y%m%d')
        bid = dict(zzbidinv='9260236-00', zzstnum='00', zzbid_erdat='20261210',
                   zzbid_edat='20261218', zzbid_etim='10:00:00', description='철도 용역',
                   zzbidinfo='1', zzbidinfo_new_t='변경공고', zzctrmethod_t='제한경쟁')
        return {'data': json.dumps({'itab': [
            {'name': 'E_SUBRC', 'value': 'S'},
            {'name': 'ET_ZSMMEEBID0083', 'value': [
                bid, dict(bid, zzstnum='01', zzbidinfo='3', zzbid_etim=''),
                dict(bid, zzstnum='02', zzbid_erdat=''),
            ]}]})}

    crawler = _crawler('korail_bid', listing)
    result = crawler.crawl()
    assert crawler.pages_read == 1 and not result['success']
    current, cancelled = result['data']
    assert current['tender_number'] != cancelled['tender_number']
    assert current['announced_date'] == datetime(2026, 12, 10)
    assert current['deadline_date'] == datetime(2026, 12, 18, 10)
    assert cancelled['deadline_date'] == datetime(2026, 12, 18, 23, 59, 59)
    assert current['status'] == '변경공고' and cancelled['status'] == '취소공고'
    assert current['bid_method'] == '제한경쟁'
    assert current['agency'] == '한국철도공사'
    assert current['url'] == ('https://ebid.korail.com/goods/inDetail.do?gubun=5'
                              '&zzbidinv=9260236-00&zzstnum=00&erdat=20261210')


def _lh_list(start, count, state='입찰진행중', revision='00'):
    html = f"""<form name="pform"><input name="targetRow" value="{start}">
    <input name="s_cstrtnJobGbCd" value="20"><table summary="목록정보"><tbody>"""
    for index in range(start, count + 1):
        number = 2604520 - index
        html += f"""<tr onclick="fn_dds_open('{number}', '{revision}', '20', 'Y');">
        <td>{number}</td><td>용역</td><td>일반공고</td>
        <td><b>[지문]</b> 기본조사 용역 {number}</td><td>협상계약</td>
        <td>2026/12/22 10:00</td><td>서울지역본부</td><td>{state}</td></tr>"""
    return html + """</tbody></table><select onchange="changePage(this)">
        <option value="1">1</option><option value="11">2</option></select></form>"""


def _lh_detail(number, revision='00'):
    return f"""<table summary="공고일반정보"><tbody><tr>
    <th><label for="bidnum">입찰공고번호</label></th><td>{number} - {revision}</td></tr>
    <tr><th><label for="bidnmkor">입찰공고건명</label></th>
    <td>기본조사 용역 {number}<br><font>지문인식 안내</font></td></tr>
    <tr><th><label for="tndrbidregdt">입찰공고일</label></th>
    <td>2026/12/11</td></tr></tbody></table>"""


@pytest.fixture
def lh_cache(tmp_path, monkeypatch):
    path = tmp_path / 'cache' / 'lh_posted.json'
    monkeypatch.setattr('crawlers.enterprise_sources._LH_CACHE_PATH', path)
    return path


@pytest.mark.parametrize('corrupt', [None, b'{', b'[[1,2,3,4,5]]', b'\xff'])
def test_lh_loads_verified_date_after_restart_and_does_not_rewrite_hits(lh_cache, corrupt):
    fixtures = Path(__file__).parent / 'fixtures' / 'collectors_20261222'
    listing = (fixtures / 'lh_service_1.html').read_text(encoding='utf-8')
    detail = (fixtures / 'lh_service_2604715.html').read_text(encoding='utf-8')
    if corrupt is not None:
        lh_cache.parent.mkdir()
        lh_cache.write_bytes(corrupt)

    def serve(request):
        if 'BidMasterListCmd' in request.url:
            return listing
        assert request.url.endswith('bidNum=2604715&bidDegree=00')
        return detail

    first = _crawler('lh_service', serve)
    item, = first.feed.fetch(first, 1).rows
    assert item.posted == datetime(2026, 12, 22) and lh_cache.is_file()
    os.utime(lh_cache, (1, 1))
    modified = lh_cache.stat().st_mtime_ns

    def listing_only(request):
        assert 'BidMasterListCmd' in request.url
        return listing

    restarted = _crawler('lh_service', listing_only)
    # 스케줄러가 저장된 공고만으로 딕셔너리를 먼저 채운 경우에도 파일을 읽는다.
    restarted._lh_dates = {}
    assert restarted.feed.fetch(restarted, 1).rows == [item]
    assert lh_cache.stat().st_mtime_ns == modified


def test_lh_cache_keeps_last_128_and_preserves_old_file_if_replace_fails(lh_cache, monkeypatch):
    def serve(request):
        if 'BidMasterListCmd' in request.url:
            return _lh_list(1, 1)
        return _lh_detail('2604519')

    crawler = _crawler('lh_service', serve)
    crawler._lh_dates = {
        (f'{i}-00', '용역', datetime(2026, 12, 22), ''): datetime(2026, 12, 11)
        for i in range(128)
    }
    assert len(crawler.feed.fetch(crawler, 1).rows) == 1
    saved = lh_cache.read_bytes()
    assert len(json.loads(saved)) == 128
    restarted = _crawler('lh_service', serve)
    assert len(restarted.feed.fetch(restarted, 1).rows) == 1
    assert len(restarted._lh_dates) == 128 and next(iter(restarted._lh_dates))[0] == '1-00'

    def fail_replace(src, dst):
        assert Path(src).parent == lh_cache.parent and Path(dst) == lh_cache
        raise PermissionError

    def cancelled(request):
        if 'BidMasterListCmd' in request.url:
            return _lh_list(1, 1, '취소처리')
        return _lh_detail('2604519')

    monkeypatch.setattr(os, 'replace', fail_replace)
    changed = _crawler('lh_service', cancelled)
    row, = changed.feed.fetch(changed, 1).rows
    assert row.status == '취소공고' and changed._lh_remaining == 9
    assert lh_cache.read_bytes() == saved and list(lh_cache.parent.iterdir()) == [lh_cache]


@pytest.mark.parametrize('restart', [False, True])
def test_lh_stops_after_ten_details_then_resumes_using_only_confirmed_post_dates(lh_cache, restart):
    details = []

    def serve(request):
        url = urlsplit(request.url)
        params = parse_qs(url.query)
        if url.path.endswith('BidMasterListCmd.dev'):
            assert params['s_cstrtnJobGbCd'] == ['20']
            if params['targetRow'] == ['1']:
                return _lh_list(1, 10)
            assert params['targetRow'] == ['11']
            return _lh_list(11, 11)
        assert url.path.endswith('BidsrvcsDetailListCmd.dev')
        details.append(params['bidNum'][0])
        return _lh_detail(params['bidNum'][0])

    crawler = _crawler('lh_service', serve)
    first = crawler.crawl(since=date(2026, 12, 10))
    assert first['count'] == 10 and len(details) == 10
    assert not first['success'] and 'LH 상세 조회 10건 상한, 다음 쪽 미확인' in first['errors']
    if restart:
        crawler = _crawler('lh_service', serve)
    second = crawler.crawl(since=date(2026, 12, 10))
    assert second['success'] and second['count'] == 11
    assert len(details) == 11 and len(set(details)) == 11
    item = second['data'][0]
    assert item['title'] == '기본조사 용역 2604519'
    assert item['agency'] == '한국토지주택공사'
    assert item['announced_date'] == datetime(2026, 12, 11)
    assert item['deadline_date'] == datetime(2026, 12, 22, 10)
    assert item['url'] == ('https://ebid.lh.or.kr/ebid.et.tp.cmd.BidsrvcsDetailListCmd.dev'
                           '?bidNum=2604519&bidDegree=00')


def test_lh_rechecks_bad_detail_then_cancel_and_revision(lh_cache):
    editions = iter([('입찰진행중', '00'), ('입찰진행중', '00'), ('취소처리', '00'), ('정정처리', '01')])
    details = iter([_lh_detail('9999999'), _lh_detail('2604519'),
                    _lh_detail('2604519'), _lh_detail('2604519', '01')])

    def serve(request):
        if 'BidMasterListCmd' in request.url:
            return _lh_list(1, 1, *next(editions)).replace('<option value="11">2</option>', '')
        return next(details)

    crawler = _crawler('lh_service', serve)
    first = crawler.crawl()
    assert not first['success'] and not first['data']
    original, = crawler.crawl()['data']
    cancel, = crawler.crawl()['data']
    correction, = crawler.crawl()['data']
    assert cancel['status'] == '취소공고'
    assert correction['status'] == '변경공고'
    assert correction['tender_number'] != original['tender_number']
    assert correction['url'].endswith('bidDegree=01')


def test_lh_direct_page_read_reports_full_budget_without_crawl_state(lh_cache):
    def serve(request):
        if 'BidMasterListCmd' in request.url:
            return _lh_list(1, 10)
        return _lh_detail(parse_qs(urlsplit(request.url).query)['bidNum'][0])

    crawler = _crawler('lh_service', serve)
    page = crawler.feed.fetch(crawler, 1)
    assert page.last and len(page.rows) == 10
    assert any('상한' in message for message in crawler.errors)


def test_expressway_service_posts_full_status_filter_and_uses_end_not_opening():
    def serve(request):
        if request.method == 'GET':
            assert request.url == 'https://ebid.ex.co.kr/default.do'
            return '<meta name="_csrf" content="public-session">'
        assert request.headers['X-CSRF-TOKEN'] == 'public-session'
        assert request.headers['menucode'] == 'NPRO12001'
        assert request.url == 'https://ebid.ex.co.kr/ui/sp/expro/bidnoti/findListBidNoti.do'
        body = json.loads(request.body)
        assert body['noti_cls'] == 'SV'
        assert set(body['arr_status']) == {'EY', 'GY', 'CB', 'FY'}
        bid = dict(noti_no='202612072', noti_cls='SV', noti_date='20261214',
                   noti_nm='주유 관리용역', bid_no=1, bid_rev=1, prog_sts='EY',
                   noti_cont_id='4bab98a7-4904-4791-961c-07af9b6e1dd5',
                   noti_id='af350a4c-fe24-4872-b248-45706e8b0fe4',
                   bid_end_dt='202612220900', open_dt='202612221000', cpt_terms='CTA')
        return [bid, dict(bid, bid_rev=2, prog_sts='CB', bid_end_dt='20261222'),
                dict(bid, bid_rev=3, prog_sts='FY'),
                dict(bid, bid_rev=4, prog_sts='GY'), dict(bid, noti_id=None)]

    crawler = _crawler('ex_service', serve)
    page = crawler.feed.fetch(crawler, 1)
    assert page.last and page.skipped == 1
    assert len({row.uid for row in page.rows}) == 4
    original, cancelled, revised, rebid = page.rows
    assert (cancelled.status, revised.status, rebid.status) == ('취소공고', '변경공고', '재공고')
    assert original.agency == '한국도로공사'
    assert original.posted == datetime(2026, 12, 14)
    assert original.deadline == datetime(2026, 12, 22, 9)
    assert cancelled.deadline == datetime(2026, 12, 22, 23, 59, 59)
    assert original.bid_method == '일반경쟁'
    assert original.url == ('https://ebid.ex.co.kr/default.do?menuId=NPRO12001&portal_yn=Y'
                            '&noti_cont_id=4bab98a7-4904-4791-961c-07af9b6e1dd5'
                            '&noti_id=af350a4c-fe24-4872-b248-45706e8b0fe4'
                            '&noti_no=202612072&bid_no=1&bid_rev=1')
