"""공개 지원사업 게시판에서 확인한 구조를 줄인 고정 응답."""
import json
from datetime import date, datetime
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
from requests import Response

from crawlers.notice_feed import NoticeCrawler


GWEP_LIST = Path(__file__).parent / 'fixtures' / 'collectors_20261222' / 'gwep_pms_p1.html'


def read(key, body, number=1, **expected):
    from crawlers.grant_sources import FEEDS

    crawler = NoticeCrawler(key, FEEDS[key])

    def fetch(url=None, *, params):
        assert params.items() >= expected.items()
        response = Response()
        response.encoding = 'utf-8'
        response._content = body.encode()
        return response

    crawler.fetch = fetch
    return crawler.feed.fetch(crawler, number)


def test_bizinfo_uses_registration_date_and_preserves_smb24_canonical_id():
    body = """
        <table><tbody>
          <tr><td>5</td><td>금융</td><td class="txt_l">
          <a href="/sii/siia/selectSIIA200Detail.do?rows=15&amp;pblancId=PBLN_000000000128345">
          양산시 농어촌진흥기금 일반융자</a></td>
          <td>2026-12-04 ~ 2026-12-18</td><td>경상남도</td><td>기초자치단체</td>
          <td>2026-12-11</td><td>200</td></tr>
          <tr><td>4</td><td>인력</td><td class="txt_l">
          <a href="/sii/siia/selectSIIA200Detail.do?pblancId=PBLN_000000000128344">
          채용 지원</a></td><td>예산 소진시까지</td><td>경상남도</td>
          <td>경남테크노파크</td><td>2026-12-10</td><td>1</td></tr>
          <tr><td>3</td><td>금융</td><td class="txt_l">유실</td></tr>
        </tbody></table><div class="page_wrap"><a href="?cpage=3">3</a></div>
    """
    batch = read('bizinfo', body, 2, cpage=2)
    first, second = batch.rows
    assert first.url == ('https://www.bizinfo.go.kr/sii/siia/selectSIIA200Detail.do'
                         '?pblancId=PBLN_000000000128345')
    assert first.extra['pblancId'] == 'PBLN_000000000128345'
    assert first.posted == datetime(2026, 12, 11)
    assert first.deadline == datetime(2026, 12, 18, 23, 59, 59)
    assert first.extra['deadline_date_only'] is True
    assert first.agency == '경상남도'
    assert second.agency == '경남테크노파크' and second.deadline is None
    assert batch.skipped == 1 and not batch.last


def test_kstartup_ignores_banner_and_badge_uses_registration_not_start_date():
    body = """
        <a href="javascript:go_view(555);">상단 배너</a>
        <div id="bizPbancList"><ul><li class="notice"><div class="inner"><div class="right">
        <div class="middle"><a href="javascript:go_view(179986);">
        <p class="tit">전문 분야 컨설팅</p><span class="new">새로운게시글</span></a></div>
        <div class="bottom"><span class="list">센터 운영사업</span><span class="list">창업진흥원</span>
        <span class="list">등록일자 2026-12-11</span><span class="list">시작일자 2026-12-10</span>
        <span class="list">마감일자 2026-12-16</span></div></div></div></li></ul></div>
        <div class="paginate"><a class="active">2</a></div>
    """
    batch = read('kstartup', body, 2, page=2)
    item, = batch.rows
    assert item.title == '전문 분야 컨설팅'
    assert item.agency == '창업진흥원'
    assert 'application_status' not in item.extra
    assert item.posted == datetime(2026, 12, 11) and item.deadline == datetime(2026, 12, 16, 23, 59, 59)
    assert item.extra['deadline_date_only'] is True
    assert item.url == 'https://www.k-startup.go.kr/web/contents/bizpbanc-ongoing.do?schM=view&pbancSn=179986'
    assert batch.last


def test_iris_uses_combined_announcement_posted_date_and_retains_leading_zero():
    body = """
        <span class="current_page">현재 페이지 <strong>2</strong>/3</span>
        <div class="biz_announce"><ul class="dbody"><li>
        <span class="inst_title">과학기술정보통신부 &gt; 한국연구재단</span>
        <strong class="title"><a onclick="f_bsnsAncmBtinSituListForm_view('025237','ancmIng'); return false;">연구 공모</a></strong>
        <div class="etc_info"><span><em>공고번호 :</em>NR_2026_096</span>
        <span class="ancmDe"><em>공고일자 :</em>2026-12-10</span></div>
        <span class="d_day end">접수중</span></li></ul></div>
    """
    batch = read('iris', body, 2, pageIndex=2)
    item, = batch.rows
    assert item.uid == '025237' and item.agency == '한국연구재단'
    assert item.url.endswith('/contents/retrieveBsnsAncmView.do?ancmId=025237&ancmPrg=ancmIng')
    assert item.posted == datetime(2026, 12, 10) and item.deadline is None
    assert item.extra == {'application_status': '접수중'}
    assert not batch.last


def test_bojo_uses_publication_start_not_draft_date_and_share_popup():
    body = json.dumps({'ntbdList': [{
        'nttId': '202600008001428100002A', 'sjCn': '사업 공모', 'pssrpInsttNm': '보건복지부',
        'pblancBeginDt': '20261203', 'registDt': '20261130', 'rceptEndDt': '20261218',
        'rceptEndTm': '18:00', 'pageNo': 2, 'totCnt': 51, 'pblancSeCode': 'A',
        'pssrpSttusNm': '공모종료',
    }]})
    batch = read('bojo', body, 2, curPage=2, searchPblancSeCode='A', sortOdr1=1,
                 searchBsnsYear=date.today().year)
    item, = batch.rows
    assert item.posted == datetime(2026, 12, 3) and item.deadline == datetime(2026, 12, 18, 18)
    assert item.agency == '보건복지부' and batch.last
    assert item.extra == {'application_status': '공모종료'}
    assert not (item.extra or {}).get('deadline_date_only')
    params = parse_qs(urlsplit(item.url).query)
    assert params['nttId'] == ['202600008001428100002A']
    assert params['pid'] == ['POPUP'] and params['popShareUrl'] == ['/ia/getIA005100Popup.do?']


def test_ktpa_keeps_registry_ids_and_matches_direct_gntp_urls():
    body = """
        <table><tbody>
          <tr><td>3</td><td>경남</td><td class="tal"><div class="view">
          <a href="http://www.gntp.or.kr/biz/applyInfo/3871" onclick="updateRdcnt('11137')">공동참여</a>
          </div></td><td>2026-12-07</td><td>6</td></tr>
          <tr><td>2</td><td>대구</td><td class="tal"><div class="view">
          <a href="https://dgtp.or.kr/bbs/BoardControllView.do?nttId=15908" onclick="updateRdcnt('11254')">입주</a>
          </div></td><td>2026-12-09</td><td>1</td></tr>
        </tbody></table>
        <nav class="pagination"><a class="last" onclick="javascript:pagingUtil.pageSubmit('124')"></a></nav>
    """
    batch = read('ktpa', body, 2, pageNo=2)
    gn, dg = batch.rows
    assert gn.uid == '11137' and gn.agency == '경남테크노파크' and gn.posted == datetime(2026, 12, 7)
    assert gn.url == 'https://www.gntp.or.kr/biz/applyInfoN/3871'
    assert dg.url == 'https://dgtp.or.kr/bbs/BoardControllView.do?nttId=15908'
    assert dg.agency == '대구테크노파크' and not batch.last


@pytest.mark.parametrize('key,period,detail,end', [
    ('ktpa_bid', '2026-05-11 10:00 ~ 2026-05-21 10:00', '/73/555/detail.do?mid=1009', datetime(2026, 5, 21, 10)),
    ('ktpa_project', '상시', '/72/555/detail.do?mid=1008', None),
])
def test_association_bid_and_project_have_distinct_detail_pages(key, period, detail, end):
    body = f"""
        <table><tbody><tr><td>1</td><td><div class="view">
        <a href="javascript:goDetail('555', '', '', '');">연구용역</a></div></td>
        <td>{period}</td><td><span class="state">접수마감</span></td>
        <td>한국테크노파크진흥회</td><td>2026-05-10</td>
        </tr></tbody></table>
        <nav class="pagination"><a class="last" onclick="javascript:pagingUtil.pageSubmit('2')"></a></nav>
    """
    batch = read(key, body, 2, pageNo=2)
    item, = batch.rows
    assert item.url.endswith(detail) and item.deadline == end
    assert item.extra == {'application_status': '접수마감'}
    assert item.posted == datetime(2026, 5, 10) and batch.last


def test_pohang_keeps_registration_and_korean_end_time_separate():
    body = """
        <table><tbody><tr><td>15</td><td>본부</td>
        <td class="subject"><a onclick="viewBoard(8288);"><span>자문 모집</span><em class="new">새글</em></a></td>
        <td><span class="tag-d tag-off">접수마감</span></td><td>~ 2026-12-18 17시</td><td></td>
        <td class="date">2026.12.14</td><td>1</td></tr></tbody></table>
        <div id="board_paging"><a keyvalue="3">3</a></div>
    """
    batch = read('ptp', body, 2, viewPage=2)
    item, = batch.rows
    assert item.title == '자문 모집'
    assert item.url == 'https://www.ptp.or.kr/main/board/view.do?menu_idx=116&manage_idx=15&board_idx=8288'
    assert item.posted == datetime(2026, 12, 14) and item.deadline == datetime(2026, 12, 18, 17)
    assert item.extra == {'application_status': '접수마감'}
    assert not batch.last


def test_chungnam_direct_smart_factory_link_is_not_a_local_article():
    url = 'https://www.smart-factory.kr/usr/bg/ba/ma/bsnsPbancDtl?pbancId=2027-U-0001&pbancSn=0'
    body = f"""
        <table><tbody><tr><td>1</td><td><a href="{url}">스마트공장</a></td>
        <td><span class="cod1">2027-01-06 17:00</span></td>
        <td></td><td>담당</td><td>2026-12-01</td><td>0</td></tr></tbody></table>
    """
    item, = read('ctp', body).rows
    assert item.url == url and item.uid == '2027-U-0001-0'


@pytest.mark.parametrize('key,path,extra', [
    ('ctp', 'datadetail.do', ''),
    ('ctp_bid', 'biddetail.do', '<td></td>'),
])
def test_chungnam_unclosed_table_rows_do_not_borrow_next_deadline(key, path, extra):
    body = f"""
        <table><tbody>
          <tr><td>2</td>{extra}<td><a href="{path}?seq=111">모집</a><ul><li>기타</li></ul></td>
            <td><span class="cod1"></span><span class="list-ing">공지</span></td>
            <td></td><td>부서</td><td>2026-12-08</td><td>3</td>
          <tr><td>1</td>{extra}<td><a href="{path}?seq=112">용역</a></td>
            <td><span class="cod1">2026-12-16 18:00</span><span class="list-end">마감</span></td>
            <td></td><td>부서</td><td>2026-12-07</td><td>2</td>
        </tbody></table>
        <ul class="pagination"><li><a href="?pn=3">3</a></li></ul>
    """
    batch = read(key, body, 2, pn=2)
    first, second = batch.rows
    assert first.title == '모집' and first.posted == datetime(2026, 12, 8) and first.deadline is None
    assert first.extra is None
    assert second.extra == {'application_status': '마감'}
    assert second.url.endswith(f'/{path}?seq=112') and second.deadline == datetime(2026, 12, 16, 18)
    assert not batch.last


def test_gwep_pms_uses_application_dates_and_stable_detail_ids():
    from crawlers.grant_sources import FEEDS

    batch = read('gwep', GWEP_LIST.read_text(encoding='utf-8'), cpage=1)
    assert batch.last and not batch.skipped
    assert [row.uid for row in batch.rows] == ['16', '15', '14', '13', '12', '11']
    first = batch.rows[0]
    assert first.url == 'https://pms.gwep.or.kr/index.php?mp=1_1&cmd=apply&subcmd=view&id=16'
    assert first.title == '2027년 인제군 캐나다 진출 지원사업 참가기업 모집 공고'
    assert first.agency == '전략사업부' and first.posted == datetime(2026, 12, 21)
    assert first.deadline == datetime(2026, 12, 28, 23, 59, 59)
    assert first.extra == {'posted_from': 'application_start', 'deadline_date_only': True}
    assert batch.rows[1].deadline == datetime(2026, 12, 23, 23, 59, 59)
    assert batch.rows[4].deadline == datetime(2026, 12, 16, 23, 59, 59)
    crawler = NoticeCrawler('gwep', FEEDS['gwep'])
    assert crawler._row(first)['tender_number'] == 'FEED:gwep:16'


def test_gwep_follows_later_page_and_rejects_nonnumeric_id():
    body = GWEP_LIST.read_text(encoding='utf-8').replace('id=16&', 'id=bad&')
    batch = read('gwep', body.replace('cpage=1" class="go_last"', 'cpage=3" class="go_last"'), cpage=1)
    assert not batch.last and batch.skipped == 1 and len(batch.rows) == 5


@pytest.mark.parametrize('key,param,record,detail', [
    ('gepa', 'board_page', """
       <td>1</td><td>용역</td><td><a href="/?page_id=51&amp;board_page=2&amp;vid=1020">창업 공고</a></td>
       <td>담당</td><td>전화</td><td>2026-12-07</td><td>1</td><td>3</td>""", '/?page_id=51&vid=1020'),
    ('gipa', 'page', """
       <td>1</td><td class="subject"><a href="/community/01_1.php?admin_mode=read&amp;no=4981&amp;page=2">
       <span class="blue">[일반]</span>창업 공고</a></td><td>2026-12-07</td><td>1</td>
       """, '/community/01_1.php?admin_mode=read&no=4981'),
])
def test_agency_board_keeps_only_stable_article_parameters(key, param, record, detail):
    body = f'<table><tbody><tr id="mb_notice01_tr_11">{record}</tr></tbody></table>'
    batch = read(key, body, 2, **{param: 2})
    item, = batch.rows
    assert item.url.endswith(detail) and item.title == '창업 공고'
    assert item.posted == datetime(2026, 12, 7) and item.deadline is None


def test_goyang_keeps_other_agency_label_on_reposted_notices():
    body = """
        <table><tbody><tr><td>1</td><td class="subject">
        <a href="/community/01_1.php?admin_mode=read&amp;no=4971&amp;page=1">
        <span class="blue">[유관기관]</span>&nbsp; 광명산업진흥원 임원(원장·이사·감사) 모집 공고</a>
        </td><td>2026-11-25</td><td>1</td></tr></tbody></table>
    """
    item, = read('gipa', body).rows
    assert item.title == '[유관기관] 광명산업진흥원 임원(원장·이사·감사) 모집 공고'
    assert item.uid == '4971'


@pytest.mark.parametrize('key,attr,expected', [
    ('snip_bid', """onclick="fn_goView('19613')\"""", '?schM=view&id=19613'),
    ('bizbc_bid', """onclick="fn_goView('13268', 'BCnotice')\"""", '?schM=view&id=13268&notice=BCnotice'),
    ('snip', 'href="?schM=view&amp;snp=1d3b"', '?schM=view&snp=1d3b'),
])
def test_industry_board_keeps_distinct_business_and_bid_detail_keys(key, attr, expected):
    body = f"""
        <table><tbody><tr><td class="state"><span class="icon-state">대기</span></td>
        <td class="subject board_tit"><a {attr}>입주 공고</a></td>
        <td class="term">~2026-12-21</td><td class="data board_write_date">2026-12-10</td>
        <td class="data">100</td></tr></tbody></table>
        <a class="sp_finish" onclick="fn_egov_link_page(30 );"></a>
    """
    page = read(key, body, 2, page=2)
    item, = page.rows
    assert item.url.endswith(expected) and not page.last
    assert item.posted == datetime(2026, 12, 10)
    if key == 'snip':
        assert item.deadline == datetime(2026, 12, 21, 23, 59, 59)
        assert item.extra == {'application_status': '대기', 'deadline_date_only': True}


@pytest.mark.parametrize('key,board', [('ypa', 'businessnotice'), ('ypa_bid', 'bidnotice')])
def test_yongin_skips_comment_count_and_badge(key, board):
    body = f"""
        <table><tbody><tr><td class="kboard-list-title">
        <a href="/information/{board}/?mod=document&amp;uid=7612">
        <div class="kboard-default-cut-strings"><span>New</span> 기업 모집 <span>3</span></div></a>
        </td><td class="kboard-list-date">2026.12.10</td></tr></tbody></table>
        <div class="kboard-pagination"><a href="?pageid=3&amp;mod=list">3</a></div>
    """
    page = read(key, body, 2, pageid=2)
    item, = page.rows
    assert item.title == '기업 모집' and not page.last
    assert item.url == f'https://ypa.or.kr/information/{board}/?mod=document&uid=7612'


def test_daejeon_uses_application_end_time_and_announcement_start():
    body = """
        <div class="board_list"><ul><li><div class="b-cont">
        <p class="label_box"><span class="label ing">진행중</span><span class="label dday_box">D-17</span></p>
        <a class="tit lnk_pbnc_view" data-id="2026-0176">추가 모집</a>
        <ul class="info"><li><strong>공고기간</strong><span>2026-12-10 ~ 2026-12-31</span></li>
        <li><strong>접수기간</strong><span>2026-12-11 09시 ~ 2026-12-30 18시</span></li></ul>
        </div></li></ul></div>
    """
    page = read('djbea', body, 2, pageNum=2, schGubun='02')
    item, = page.rows
    assert item.url.endswith('/bizTskPbnc/view?menuKey=TOfnnvp207&tsk_pbnc_id=2026-0176')
    assert item.posted == datetime(2026, 12, 10) and item.deadline == datetime(2026, 12, 30, 18)
    assert item.extra == {'application_status': '진행중'}
    assert page.last


def test_gyeongnam_uses_board_id_and_record_not_row_number():
    body = """
       <table><tbody><tr><td class="cell_num">237</td>
       <td class="cell_title"><a class="lk_title" href="javascript:BIZ.view('915');">전시회 공고</a></td>
       <td class="cell_date"><div class="lc_data">2026-10-23</div></td>
       <td class="cell_ing"><span class="ing_lkbar type2">종료</span></td></tr></tbody></table>
       <a href="javascript:BIZ.move(3);">3</a>
    """
    page = read('giba', body, 2, currentPage=2)
    item, = page.rows
    assert item.url.endswith('/NR_view.do?bbsCd=11&bizAnnoSeq=915') and not page.last
    assert item.posted == datetime(2026, 10, 23)
    assert item.extra == {'application_status': '종료'} and item.deadline is None
