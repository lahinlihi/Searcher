"""기관이 제공한 안내, 서로 다른 공고번호, 다운로드 단추를 구별한다."""
import json
from unittest.mock import Mock
from urllib.parse import quote

import pytest

import notice_alio as alio
from notice_documents import match_document_number
from notice_origin import inspect_html, read_public
from notice_relocations import _verified_article


_TS_TITLE = '구동축전지 내구성능 기준 제도화 및 고저온 성능 시험 실증 연구 용역'
_TS_URL = 'https://www.alio.go.kr/occasional/bidDtl.do?seq=3607628'
_BID = 'https://www.g2b.go.kr/link/PNPE027_01/single/?bidPbancNo=R26BK01892159&bidPbancOrd=001'


def _ts_page(monkeypatch, **fields):
    item = dict(seq='3607628', boardNo=3607628, pname='한국교통안전공단',
                bidType='0', rtitle=_TS_TITLE, refrUrl=_BID)
    item.update(fields)
    files = [dict(fileNo='3093983', fileNm='01. 입찰공고 등.hwp')]
    payload = dict(status='success', data=dict(bidDtl=item, fileList=files))
    monkeypatch.setattr(alio, 'read_public', lambda *_: json.dumps(payload).encode())
    return alio.alio_detail(_TS_URL, '(수정) ' + _TS_TITLE, None)


def test_alio_g2b_reference_checks_file_number_and_revision_without_fetching_g2b(monkeypatch):
    page = _ts_page(monkeypatch)
    assert page['match'] and len(page['files']) == 1 and 'g2b_ref' not in page
    assert page['attachment_bid_ref'] == ('R26BK01892159', '001')
    cover = '용 역 입찰 설명서\nㆍ입찰공고번호 : R26BK01892159-000\nㆍ공 고 명 : ' + _TS_TITLE
    from notice_audit import _compare_numbers
    def check(page, doc):
        return _compare_numbers(page, doc, None)[1]
    assert check(page, cover)[:2] == ['R26BK01892159-001', 'R26BK01892159-000']
    assert check(page, cover.replace('-000', '-001')) is None
    assert _compare_numbers(page, cover.replace('-000', '-001'), None) == (True, None)
    assert _compare_numbers(page, '표지에 번호 없음', None) == (False, None)
    assert check(page, cover.replace('2159', '5859'))[1] == 'R26BK01895859-000'
    assert check(page, cover.replace('입찰공고번호', '관련 사업')) is None
    assert check(page, cover + '\n' + cover.replace('2159', '5859')) is None
    assert check({}, cover) is None


@pytest.mark.parametrize('change', [dict(seq='3607613'), dict(boardNo=None), dict(pname='다른 기관'),
                                    dict(bidType='1'), dict(rtitle=_TS_TITLE + ' 취소'),
                                    dict(refrUrl=_BID + '&extra=1')])
def test_alio_revision_needs_identity_and_official_reference(monkeypatch, change):
    assert not _ts_page(monkeypatch, **change)['match']


def test_sd_redirect_restricted_access_requires_explicit_message():
    url = 'https://www.sd.go.kr/common/neoAuthMsgBack.do'
    html = ('<title>안내메시지(1)</title><body><script>'
            f'msg = decodeURIComponent("{quote("권한이 없습니다.1")}");'
            'window.history.back();</script></body>')
    assert inspect_html('테스트 공고', url, html)['unavailable'] == '열람 권한 필요'
    assert 'unavailable' not in inspect_html('테스트 공고', url + '?nttNo=2', html)
    assert 'unavailable' not in inspect_html('테스트 공고', url, html.replace('history.back', 'forward'))


def test_mohw_requires_explicit_missing_page_in_place_of_article():
    url = 'https://www.mohw.go.kr/board.es?mid=a10501010100&bid=0003&act=view&list_no=1492247'
    html = ('<div id="contents_body"><div style="background:url(/error/img/icon_error.gif)">'
            '<div>원하시는 페이지를 찾을 수가 없습니다.</div>'
            '<div>페이지 주소의 변경 혹은 삭제로 인해 현재 사용할 수 없습니다.</div></div></div>')
    assert inspect_html('테스트 공고', url, html)['unavailable'] == '원문 주소 변경 또는 삭제 안내'
    assert 'unavailable' not in inspect_html('테스트 공고', url + '&list_no=123', html)
    assert 'unavailable' not in inspect_html('테스트 공고', url, html.replace('삭제', '중단'))
    assert 'unavailable' not in inspect_html('테스트 공고', url, html + '<form><input name="list_no"></form>')


def test_jeonbuk_attachment_must_reference_the_current_article():
    query = 'boardId=BBS_0000129&menuCd=DOM_000000102002003001&dataSid=674496'
    url = 'https://www.jeonbuk.go.kr/board/view.jeonbuk?' + query
    path = '/board/download.jeonbuk?' + query + '&command=update&fileSid=411762'
    html = f'<h2>테스트 공고</h2><a class="ico_file" href="{path}" title="폐지 인가.hwpx">다운로드</a>'
    assert inspect_html('테스트 공고', url, html)['files'] == [
        ('https://www.jeonbuk.go.kr' + path, '폐지 인가.hwpx')]
    for other in [path.replace('674496', '674497'), path + '&fileSid=2',
                  path.replace('update', 'other'), path.replace('download', 'preview')]:
        assert not inspect_html('테스트 공고', url, html.replace(path, other))['files']


def test_jeonbuk_discontinued_facility_checks_issuer_region_law_and_notice_number():
    title = '소규모 공공하수처리시설 폐지 인가 고시(남원시 서만)'
    subject = '남원시 주생면 서만 소규모 공공하수처리시설'
    law = '하수도법」 제11조 제4항에 의거 '
    page = (f'{title}\n고시/공고 번호\n2026-401\n구분\n고시\n전북특별자치도 고시 2026- 401호\n'
            f'「{law}{subject}에 대해 아래와 같이 폐지 인가하고\n전북특별자치도지사')
    doc = (f'전북특별자치도 고시 제2026 - 401호 {subject} 폐지 인가 고시 '
           f'｢{law.replace("」","｣")}{subject}에 대해 아래와 같이 폐지 인가하고 전북특별자치도지사')
    assert match_document_number('2026-401', page, doc, title=title) is True
    for wrong in ['서만', '401', '전북특별자치도', '남원시', '주생면', '폐지', '제4항']:
        assert not match_document_number('2026-401', page, doc.replace(wrong, '다른값'), title=title)
    assert not match_document_number('2026-401', page.replace('401', '411'), doc, title=title)


def test_nia_encoded_quotes_require_same_headline_and_attachment_id():
    url = 'https://www.nia.or.kr/site/nia_kor/ex/bbs/View.do?cbIdx=78336&bcIdx=29868&parentSeq=29868'
    title = '[입찰공고] 플랫폼 &apos;AI 실습&apos; 개발'
    html = ('<div id="sub_contentsArea2"><div class="tit_area">[입찰공고] 플랫폼 \'AI 실습\' 개발</div>'
            '<a href="/common/board/Download.do?bcIdx=29868&cbIdx=78336&fileNo=1">공고문.pdf</a></div>')
    assert inspect_html(title, url, html)['match']
    assert not inspect_html(title, url, html.replace('29868', '29904'))['match']
    assert not inspect_html(title, url, html.replace('입찰공고', '입찰공고(정정)'))['match']


def test_nia_rebid_must_match_cover_and_all_bid_numbers():
    title = "[입찰공고_재공고] 플랫폼 &apos;AI 실습&apos; 개발"
    head = '한국지능정보사회진흥원 NIA2026-108호\nG2B공고번호 R26BK01683366-000(1차), R26BK01709515-000'
    subject = "플랫폼 'AI 실습' 개발"
    page = f"[입찰공고_재공고] {subject}\n{head}\n○ 입 찰 명\n: {subject}"
    doc = f"{head}\n입 찰 공 고 문(재공고)\n○ 입 찰 명 : {subject}"
    def verify(text):
        return match_document_number(None, page, text, title=title)

    assert verify(doc)
    for old, new in [('재공고', '공고'), ('-108호', '-109호'), ('9515-000', '9515-001'),
                     ('3366-000', '3365-000'), ('개발', '개발 및 운영')]:
        assert not verify(doc.replace(old, new))


def test_gb_department_omission_needs_full_agency_and_both_numbers():
    from bs4 import BeautifulSoup
    html = ('<input name="boardNo" value="11"><input name="boardMngNo" value="71">'
            '<div class="fileWrap fileId" data-vl="gosi_notice27"></div>'
            '<div class="table_shape_tit"><p>교량 공고</p></div>'
            '<ul class="board_view"><div class="th_shape">등록일시</div><div class="td_shape">2026-08-11</div>'
            '<div class="th_shape">부서명</div><div class="td_shape">북부건설사업소 시설과</div></ul>'
            '<div class="board_view">본문</div>')
    soup = BeautifulSoup(html, 'html.parser')

    def verify(old_number, department):
        return _verified_article(soup, '11', old_number, '교량 공고', '시설과', '2026-08-11', department)

    assert verify('27', '북부건설사업소 시설과') == '본문'
    assert not verify('28', '북부건설사업소 시설과')
    assert not verify('27', '남부건설사업소 시설과')
    assert not verify('27', '')


def test_daegu_download_only_accepts_verified_format():
    url = 'https://www.daegu.go.kr/front/daeguSidoGosi/daeguSidoGosiView.do?sno=47302'
    html = ('<h2>사업자 모집공고</h2><a class="link_button txt download" '
            'href="javascript:fn_egov_downFile(\'gF26111515220833129 \',\'0\')">모집공고.hwpx</a>')
    files = inspect_html('사업자 모집공고', url, html)['files']
    assert files[0][0].endswith('/icms/cmm/fms/FileDown.do?atchFileId=gF26111515220833129%20&fileSn=0')
    for invalid in ('../', '0&fileSn=1', 'a b'):
        assert not inspect_html('사업자 모집공고', url, html.replace('33129', invalid))['files']


def test_seocho_single_connection_setting_is_local():
    client = Mock()
    client.get.return_value = Mock(status_code=200, headers={}, iter_content=lambda _: [b'doc'])
    assert read_public('https://eminwon.seocho.go.kr/document', client) == b'doc'
    assert client.get.call_args.kwargs['headers'] == {'Connection': 'close'}
    assert read_public('https://eminwon.jungnang.go.kr/document', client) == b'doc'
    assert 'headers' not in client.get.call_args.kwargs
    assert client.get.call_count == 2


def test_nia_single_number_hwp_rebid_requires_same_intro_and_budget():
    title = '[입찰공고] (재공고) 대규모 정보화사업 실태분석 및 개선방안'
    cover = ('한국지능정보사회진흥원 NIA2026-128호 G2B공고번호 R26BK01807679-000 입 찰 공 고 문(재공고) '
             '1.입찰에부치는사항○입찰명:대규모정보화사업실태분석및개선방안○계약기간:2026-12-22'
             '○사업예산:89,535,781원○입찰방법:제한경쟁')
    page = title + '\n' + cover.replace(' G2B공고번호 ', '\nG2B공고번호\n')
    assert match_document_number(None, page, cover, title=title)
    for wrong in ['R26BK01807679-000', 'NIA2026-128호', '대규모', '89,535,781원', '2026-12-22']:
        assert not match_document_number(None, page, cover.replace(wrong, ''), title=title)


def test_gb_search_collapses_only_spaces_in_listing():
    from bs4 import BeautifulSoup
    from notice_relocations import _candidate

    listing = BeautifulSoup("""
        <form id="boardListForm"><div class="search_form_wrap"><p>총게시글:1건</p></div>
        <table class="notice"><tbody><tr><td>1</td>
        <td><a class="board_title" onclick="boardList.view('19');"><p class="except">특구  계획 변경</p></a></td>
        <td>사업소</td><td></td><td>2</td><td>2026-08-21</td></tr></tbody></table></form>
    """, 'html.parser')
    assert _candidate(listing, '특구 계획 변경', '2026-08-21') == ('19', '사업소', '특구  계획 변경')
    assert not _candidate(listing, '특구 계획 취소', '2026-08-21')
    assert not _candidate(listing, '특구계획 변경', '2026-08-21')
