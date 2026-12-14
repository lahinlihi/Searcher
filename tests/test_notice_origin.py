from unittest.mock import Mock
from urllib.parse import quote

import pytest

from notice_origin import OriginError, read_public, is_supported, inspect_html


@pytest.mark.parametrize('url', [
    'https://www.seoul.go.kr@127.0.0.1/no', 'https://www.seoul.go.kr.other.org',
    'https://127.0.0.1', 'http://www.seoul.go.kr/test', 'file:///etc/hosts',
    'https://www.seoul.go.kr:4443', 'https://www.g2b.go.kr/link/something',
])
def test_only_public_sources(url):
    assert not is_supported(url)


@pytest.mark.parametrize('url', [
    'https://www.ptp.or.kr/main/board/view.do?menu_idx=116&manage_idx=15&board_idx=8243',
    'https://www.djbea.or.kr/mps/bizTskPbnc/view?menuKey=TOfnnvp207&tsk_pbnc_id=2026-0105',
])
def test_verified_regional_detail_hosts(url):
    assert is_supported(url)
    assert not is_supported(url.replace('.or.kr/', '.or.kr.example.com/'))


def test_ministry_renamed_host_preserves_only_the_same_article():
    path='/kor/article/ATCL2826a2625/71447/view'
    client=Mock()
    redirect, detail=Mock(), Mock()
    redirect.status_code=302
    redirect.headers={'Location':'https://www.motir.go.kr'+path}
    detail.status_code=200
    detail.headers={}
    detail.iter_content.return_value=[b'ok']
    client.get.side_effect=[redirect,detail]
    assert read_public('https://www.motie.go.kr'+path,client)==b'ok'
    client.get.side_effect=[redirect,detail]
    html, final_url = read_public('https://www.motie.go.kr'+path,client,with_location=True)
    assert html==b'ok' and final_url=='https://www.motir.go.kr'+path
    page=inspect_html('공고제목',final_url,'<h1>공고제목</h1><a href="/attach/down/test">공고문.hwp</a>')
    assert page['files'][0][0]=='https://www.motir.go.kr/attach/down/test'
    redirect.headers={'Location':'https://www.motir.go.kr'+path.replace('71447','300')}
    client.get.side_effect=[redirect]
    with pytest.raises(OriginError):
        read_public('https://www.motie.go.kr'+path,client)


def test_reject_redirect_or_too_big():
    client = Mock()
    r = client.get.return_value
    r.status_code = 302
    r.headers = {'Location':'http://127.0.0.1/'}
    with pytest.raises(OriginError):
        read_public('https://www.seoul.go.kr/notice', client)
    assert client.get.call_count == 1
    r.status_code = 200
    r.headers = {}
    r.iter_content.return_value = [b'abc', b'xyz']
    with pytest.raises(OriginError):
        read_public('https://www.seoul.go.kr/notice', client, limit=4)


def test_only_article_not_other_posts_or_wrong_title():
    text = '<h1>사업자 지원 모집</h1><p>접수기간 2026.12.22. 18시</p><a href="/file.pdf">공고문.pdf</a><div>다음글</div><p>다른 공고 마감 2026.12.24.</p>'
    page = inspect_html('사업자 지원 모집','https://www.seoul.go.kr/notice', text)
    assert page['match'] and '2026.12.22' in page['text'] and '2026.12.24' not in page['text']
    assert page['files'][0][0] == 'https://www.seoul.go.kr/file.pdf'
    assert not inspect_html('사업자 지원 모집','https://www.seoul.go.kr/notice','<p>페이지를 찾을 수 없습니다.</p>')['match']
    assert not inspect_html('연구용역 모집', 'https://www.seoul.go.kr/notice', '<h2>다른 공고 제목</h2><p>이전글</p><a href="/other">연구용역 모집</a>')['match']


def test_file_from_public_eminwon_download_without_executing_js():
    t = '위원 공개모집'
    url = 'https://eminwon.mapo.go.kr/notice'
    html = '''<h2>위원 공개모집</h2><a href="javascript:goDownLoad('공고문.hwp','abc.hwp','/ntishome/file/upload/ofr/ofr/20261211')">공고문.hwp</a>'''
    files = inspect_html(t, url, html)['files']
    assert len(files) == 1 and files[0][0].startswith('https://eminwon.mapo.go.kr/emwp/jsp/ofr/FileDown.jsp?')
    assert not inspect_html(t,url,html.replace('abc.hwp','../abc.hwp'))['files']
    assert not inspect_html(t,url,html.replace('위원 공개모집','다른 내용'))['files']


@pytest.mark.parametrize('url,article', [
    ('https://www.gwep.or.kr/bbs/board.php?bo_table=gw_sub21&wr_id=3881',
     '<article id="bo_v"><header><h2 id="bo_v_title"><span class="bo_v_tit">기업 모집 공고</span>'
     '</h2></header>신청기간 2026.12.22<div id="bo_v_top">옆 사업 안내<a href="/next.pdf">옆.pdf</a>'
     '</div></article>'),
    ('https://dgtp.or.kr/bbs/BoardControllView.do?bbsId=BBSMSTR_000000000003&nttId=15908',
     '<form id="board"><table class="tableview"><tr><th>제목</th><td>기업 모집 공고</td></tr>'
     '<tr><th>신청기간</th><td>2026.12.22</td></tr></table></form>'),
    ('https://www.bizinfo.go.kr/sii/siia/selectSIIA200Detail.do?pblancId=PBLN_000000000127946',
     '<div class="support_project_detail"><div class="title_area"><h2 class="title">기업 모집 공고</h2>'
     '</div><div class="view_cont">신청기간 2026.12.22</div></div>'),
])
def test_specific_detail_only_even_with_extra_body_or_navigation(url, article):
    html = ('<body>이전글<div>옆 사업 안내</div></body><body>' + article +
            '<div>다음글</div>옆 사업 안내<a href="/other.pdf">기타.pdf</a></body>')
    page = inspect_html('기업 모집 공고', url, html)
    assert page['match'] and '2026.12.22' in page['text']
    assert '옆 사업' not in page['text'] and page['files'] == []
    assert not inspect_html('옆 사업 안내', url, html)['match']
    assert not inspect_html('기업 모집 공고', url, '<a href="/list">기업 모집 공고</a>')['match']
    assert not inspect_html('기업 모집 공고', url, article + article)['match']


def test_moel_category_must_match_separate_badge_on_current_notice():
    url = 'https://www.moel.go.kr/news/notice/noticeView.do?bbs_seq=20261100490'
    html = ('<div class="board_view_wrap"><div class="b_info">'
            '<dl><dt>제목</dt><dd>&amp;lt;장소변경&amp;gt; 창업 설명회 공고</dd></dl>'
            '<dl><dt>구분</dt><dd>공고</dd></dl><p>일정 안내</p></div>'
            '<ul class="prevnext">다른 공고 제목</ul></div>')
    assert inspect_html('[공고] <장소변경> 창업 설명회 공고', url, html)['match']
    assert not inspect_html('[기타] <장소변경> 창업 설명회 공고', url, html)['match']
    assert not inspect_html('다른 공고 제목', url, html)['match']


@pytest.mark.parametrize('other', [
    '<aside><a href="?idx=101">참여기업 모집 공고</a></aside>',
    '<div class="sidebar">참여기업 모집 공고</div>',
    '<p><a href="?idx=101">참여기업 <strong>모집</strong> 공고</a></p>',
])
def test_never_confirm_title_only_in_sidebar_or_another_link(other):
    url = 'https://www.gg.go.kr/board?idx=200'
    html = '<h2>다른 기관의 정기 시설 임대 공고</h2><p>접수 마감 2026.12.30. 12:00</p>' + other
    page = inspect_html('참여기업 모집 공고', url, html)
    assert not page['match'] and not page['files']
    assert inspect_html('다른 기관의 정기 시설 임대 공고', url, html)['match']


def _sd_message(message):
    return ('<title>안내메시지(1)</title><body><script>var msg = "";'
            f'msg = decodeURIComponent("{quote(message)}");'
            'if(msg != "") { alert(msg); } window.history.back();</script></body>')


_SD = 'https://www.sd.go.kr/main/selectBbsNttView.do?bbsNo=184&nttNo=363095'
_SEOUL = 'https://www.seoul.go.kr/news/news_notice.do?bbsNo=277&nttNo=470417'
_GNTP = 'https://www.gntp.or.kr/biz/applyInfo/3865'
_MOEL = 'https://www.moel.go.kr/news/notice/noticeView.do?bbs_seq=20261100761'
_MOEL_ERROR = ('<div class="error_wrap"><div class="error_page">'
               '<strong class="tit">죄송합니다. 기술적인 문제로 서비스에 접속이 되지 않았습니다.</strong>'
               '<p class="txt1">일시적인 현상으로, 잠시 후 다시 이용해주세요.</p></div></div>')


@pytest.mark.parametrize('url,html,reason', [
    (_SD, _sd_message('게시물 정보가 없습니다.'), '원문 없음'),
    (_SD, _sd_message('권한이 없습니다.1'), '열람 권한 필요'),
    (_SEOUL, '<script>alert("존재하지 않는 게시글입니다."); try { const url = new URL(window.location.href);'
             'window.location.href = url.origin + url.pathname;} catch(e) {}</script>', '원문 없음'),
    (_GNTP, "<script>alert('이미 공고 일자가 만료된 게시글 입니다.');"
            "location.href='https://www.gntp.or.kr/biz/apply';</script>", '게시 종료'),
    (_GNTP.replace('applyInfo/', 'applyInfoN/'),
     "<script>alert('이미 공고 일자가 만료된 게시글 입니다.');location.href='/biz/applyN';</script>", '게시 종료'),
])
def test_explicit_unavailable_notices_only(url, html, reason):
    assert inspect_html('공개 모집 공고', url, html) == {
        'match': False, 'text': '', 'files': [], 'unavailable': reason}
    assert 'unavailable' not in inspect_html('공개 모집 공고', 'https://www.gg.go.kr/page', html)


def test_missing_or_similar_notice_is_not_marked_expired():
    for url, html in [
        (_SD, _sd_message('일시적 오류')),
        (_SEOUL, '<p>존재하지 않는 게시글입니다.</p>'),
        (_GNTP, '<div>이미 공고 일자가 만료된 게시글 입니다.</div>'),
        (_SD.replace('nttNo', 'other'), _sd_message('권한이 없습니다.1')),
    ]:
        assert 'unavailable' not in inspect_html('전문가 모집', url, html)


def test_ministry_explicit_temporary_error_is_recoverable_only_on_correct_agency():
    with pytest.raises(OriginError, match='기관 일시 장애'):
        inspect_html('사업설명회 안내', _MOEL, _MOEL_ERROR)
    assert not inspect_html('사업설명회 안내', _SD, _MOEL_ERROR)['match']


def test_hrdkorea_blank_notice_is_not_a_verified_deletion():
    blank = ('<div class="boardGrid"><div class="title common item1">제목</div>'
             '<div class="title_ item3"></div><div class="content"></div></div>')
    result = inspect_html('청년미래플러스 사업 공모전 선정 결과',
                          'https://www.hrdkorea.or.kr/3/1/1?k=56229', blank)
    assert not result['match'] and not result.get('unavailable')


def test_jeonbuk_unverified_redirect_is_not_followed():
    url = 'https://www.jeonbuk.go.kr/board/view.jeonbuk?boardId=BBS_0000129&dataSid=674683'
    client = Mock()
    client.get.return_value.status_code = 302
    client.get.return_value.headers = {'Location': 'https://www.jeju.go.kr/board/view?dataSid=674683'}
    with pytest.raises(OriginError, match='다른 주소로 이동'):
        read_public(url, client)
    assert client.get.call_count == 1
