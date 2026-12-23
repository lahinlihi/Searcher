"""개편 전 잘린 제목은 목록에 없는 내용을 추측하지 않고 이관 번호로 검증한다."""
from unittest.mock import MagicMock, Mock
from urllib.parse import parse_qs, urlsplit

import pytest

import notice_relocations as recovery


_TITLE = '용역사업 집행계획 및 사업수행능력평가자료 제출 안내 공고(대'
_ROW = {
    'source_site': '경상북도', 'title': _TITLE + '...', 'agency': '수자원관리과',
    'announced_date': '2026-09-07 00:00:00.000000',
    'url': 'https://www.gb.go.kr/Main/page.do?mnu_uid=6789&BD_CODE=gosi_notice&cmd=2&B_NUM=514924401',
}
_CURRENT = 'https://www.gb.go.kr/page/10109/67.do?pageDtlOrdrNo=1&importUrl=/board/view.do&boardMngNo=71&boardNo=1356692'
_FULL = _TITLE + '가천권역외 3개권역 하천기본계획수립 전략환경영향평가)'


def _listing(*entries):
    rows = ''.join(f"""<tr><td>{idx}</td>
        <td><a class="board_title" onclick="boardList.view('{number}');">
        <p class="except">{title}</p></a></td>
        <td>수자원관리과</td><td></td><td>3</td><td>2026-09-07</td></tr>"""
                   for idx, (number, title) in enumerate(entries))
    return f"""<form id="boardListForm"><div class="search_form_wrap">
        <p>총 게시글: {len(entries)}건</p></div>
        <table class="notice"><tbody>{rows}</tbody></table></form>"""


_ONE = _listing((1356692, _FULL))
_TWO = _listing((1356692, _FULL), (1356691, _TITLE + '상 사업)'))
_DETAIL = f"""<input name="boardNo" value="1356692"><input name="boardMngNo" value="71">
    <div class="table_shape_tit"><p>{_FULL}</p></div>
    <ul class="board_view"><li>
    <div class="th_shape">등록일시</div><div class="td_shape">2026-09-07 17:12:10</div>
    <div class="th_shape">부서명</div><div class="td_shape">수자원관리과</div></li></ul>
    <div class="fileWrap fileId" data-vl="gosi_notice514924401"></div>
    <div class="board_view">용역사업 집행 공고입니다.</div>"""


def _lookup(monkeypatch, *, row=_ROW, listing=_ONE, article=_DETAIL):
    read = Mock(side_effect=(listing.encode(), article.encode()))
    monkeypatch.setattr(recovery, 'read_public', read)
    monkeypatch.setattr(recovery.time, 'sleep', lambda _: None)
    return recovery.gb_relocated(row, None), read


def test_search_prefix_is_not_itself_a_title_match(monkeypatch):
    result, read = _lookup(monkeypatch)
    assert result['match'] and result['verified_url'] == _CURRENT
    assert parse_qs(urlsplit(read.call_args_list[0].args[0]).query)['searchKeyword'] == [_TITLE]
    assert read.call_count == 2
    assert all(call.kwargs == {'allow_redirects': False} for call in read.call_args_list)


@pytest.mark.parametrize('row, listing', [
    (_ROW, _TWO),
    (dict(_ROW, agency='다른 부서'), _ONE),
    (dict(_ROW, title=_TITLE), _ONE),
    (dict(_ROW, title='용역사업...'), _ONE),
    (_ROW, _ONE.replace('대가천', '백천')),
    (_ROW, _ONE.replace('09-07', '09-06')),
])
def test_unverified_listing_does_not_trigger_followups(monkeypatch, row, listing):
    result, read = _lookup(monkeypatch, row=row, listing=listing)
    assert not result['match'] and read.call_count <= 1


@pytest.mark.parametrize('before,after', [
    ('514924401', '514924101'), ('대가천', '대상'), ('09-07', '09-08'),
    ('1356692', '1356691'), ('수자원관리과', '다른 부서'),
])
def test_archived_candidate_requires_original_number_and_exact_full_heading(before, after):
    valid = recovery.verify_gb_candidate(_ROW, _CURRENT, _TWO, _DETAIL)
    assert valid['match'] and valid['verified_url'] == _CURRENT
    invalid = recovery.verify_gb_candidate(_ROW, _CURRENT, _TWO, _DETAIL.replace(before, after))
    assert not invalid['match'] and 'verified_url' not in invalid


_TP = dict(source_site='경북테크노파크', status='일반', title='경북 기업 & 근로자 모집 공고',
           announced_date='2026-09-09 00:00:00.000000',
           url='https://www.gbtp.or.kr/user/boardDetail.do?bbsId=BBSMSTR_000000000021&nttNo=11781&rnum=34')
_LARGE = """<form name="frm">
    <input type="hidden" name="bbsId" value="BBSMSTR_000000000021"/>
    <input type="hidden" name="nttNo" value="11781"/>
    <input type="hidden" name="dateTerm2" value="2026-09-09~2026-10-15"/>
    <input type="hidden" name="_csrf" value="omit"/>
    </form><table class="tablelist tableview"><tbody>
    <tr><th>공고번호</th><td>2026-532</td><th>조회수</th><td>2590</td></tr>
    <tr><th>공고명</th><td>경북 기업 &amp; 근로자 모집 공고</td></tr>
    <tr><th>공고일</th><td>2026-09-09</td><th>접수기간/상태</th>
    <td id="dateTerm">2026-09-09(<span id="week"></span>) 09:00 ~
    2026-10-15(<span id="week2"></span>) 18:00</td></tr>
    <tr><th>담당자/연락처</th><td>omit</td></tr>
    <tr><th>첨부파일</th><td>omit</td></tr>
    <tr><th>내용</th><td class="viewcon">
    <figure><img alt="" data-file-size="5567158" src="data:image/bmp;base64,Qk228lQAAAAAADYAAAAoAAAA4AMAAHsFAAABACAAAAAAAAAAAAB0EgAAdBIAAAAAAAAAAAAA"""


def test_bmp_size_without_editor_attribute_accounts_for_html_before_poster():
    prefix = _LARGE.split('<img alt=')[0]
    img = '<img src="data:image/bmp;base64,Qk0Wtj8AAAAAADYAAAAoAAAA4AMAAHsFAAABABgAAAAAAAAAAAB0EgAAdBIAAAAAAAAAAAAA'
    assert recovery.gbtp_header(_TP, (prefix + img).encode()) is None
    source = (' ' * 520000 + prefix + img).encode()
    assert recovery.gbtp_header(_TP, source)
    assert recovery.gbtp_header(_TP, source[:-1]) is None
    assert recovery.gbtp_header(_TP, source.replace(b'Qk0Wtj8', b'Qk0Wtj9')) is None


def test_large_poster_preserves_only_explicit_complete_metadata():
    from notice_origin import inspect_html
    from notice_audit import assess
    data = recovery.gbtp_header(_TP, bytearray(_LARGE.encode()))
    assert data.startswith(b'<table data-highsearch-gbtp="header-only">')
    assert data.endswith(b'</table>') and b'omit' not in data and b'base64' not in data
    page = inspect_html(_TP['title'], _TP['url'], data.decode())
    result = assess(dict(_TP, deadline_date=None, extra_data=None), page)
    assert page['match'] and not page['files']
    assert result['deadline'] == '2026-10-15 18:00:00' and not result['date_only']


@pytest.mark.parametrize('before,after', [
    ('11781', '11685'), ('000000000021', '000000000022'),
    ('2026-532', ''), ('근로자', '관리자'), ('접수기간/상태', '공고기간'),
    ('09-09</td>', '09-10</td>'), ('09-09~2026', '09-08~2026'),
    ('18:00</td>', '18:00 취소</td>'), ('18:00</td>', '18:00</td><th>공고명</th><td>추가</td>'),
    ('18:00</td>', '18:00</td><td>취소</td>'), ('18:00</td>', '18:00()</td>'),
    ('18:00</td>', '18:00'), ('18:00</td></tr>', '18:00</td>'),
    ('18:00</td>', '18:00</td><th>상태</th><td>취소</td>'),
    ('공고명</th><td>', '공고명</th><td></td><td>'),
    ('name="nttNo" value="11781"', 'name="nttNo" value="11781"><input name="nttNo" value="11781"'),
    ('18:00', '99:99'), ('18:00', ''), ('5567158', '500'),
    ('data:image/bmp;base64,Qk', 'data:image/png;base64,x'),
    ('alt=""', 'alt="취소 공고"'), ('alt=""', 'alt="" data-file-name="접수기간 연장 안내.bmp"'),
    ('<th>내용</th>', '<th>첨부</th>'),
])
def test_large_poster_with_missing_or_contradictory_metadata_is_not_verified(before, after):
    assert recovery.gbtp_header(_TP, _LARGE.replace(before, after).encode()) is None


def test_poster_never_applies_to_redirects_different_sources_or_incomplete_data():
    for row in (dict(_TP, url=_TP['url'] + '&nttNo=11781'), dict(_TP, source_site='다른 기관'),
                dict(_TP, status='취소공고'), dict(_TP, url='https://www.gbtp.or.kr/main.do')):
        assert recovery.gbtp_header(row, _LARGE.encode()) is None
    assert recovery.gbtp_header(_TP, _LARGE[:300].encode()) is None


@pytest.mark.parametrize('marker', [
    '<p>본 공고는 취소되었습니다.</p>',
    '<p>정정 공고 접수마감 2026.10.12. 17:00</p>',
    '<p>공고 세부사항은 이미지 참조</p>',
    '<p>2026-10-11 12:00</p>',
    '<strong>마감 기한</strong><img alt="추가 안내" src="notice.jpg">',
])
def test_any_text_before_large_image_requires_complete_review(marker):
    assert recovery.gbtp_header(_TP, _LARGE.replace('<figure>', marker + '<figure>').encode()) is None


@pytest.mark.parametrize('marker', ['정 정 공 고', '접수기간 연장', '게시 취소', '접수 마감 10.12.', '공고 변경'])
def test_conflicting_notice_outside_poster_block_is_not_ignored(marker):
    source = _LARGE.replace('<th>첨부파일</th><td>omit', f'<th>첨부파일</th><td>{marker}')
    assert recovery.gbtp_header(_TP, source.encode()) is None


@pytest.mark.parametrize('headers', [{}, {'Content-Length': '7500000'}])
def test_real_audit_stops_after_header_and_discloses_omissions(monkeypatch, headers):
    import notice_audit

    def chunks(size):
        marker = _LARGE.index('src="data:image/bmp') + len('src="data:image/bmp')
        yield _LARGE[:marker].encode()
        yield _LARGE[marker:].encode()
        pytest.fail('공식 접수표가 완결된 뒤 이미지 본문을 더 읽음')

    session = MagicMock()
    response = Mock(status_code=200, headers=headers, iter_content=chunks)
    session.__enter__.return_value.get.return_value = response
    monkeypatch.setattr(notice_audit.requests, 'Session', lambda: session)
    result = notice_audit.verify(dict(_TP, deadline_date=None, extra_data=None))
    assert result['matched'] and result['deadline'] == '2026-10-15 18:00:00'
    assert result['file_error'] == '공식 접수표만 확인 · 이미지 본문과 첨부 미확인'
    session.__enter__.return_value.get.assert_called_once()
    response.close.assert_called_once()


def test_archived_board_number_must_belong_to_the_title_itself():
    listing = _listing((1356691, _FULL)).replace(
        '<td>수자원관리과', """<td><a class="board_title" onclick="boardList.view('1356692');"></a>수자원관리과""")
    detail = _DETAIL.replace('1356692', '1356691')
    assert not recovery.verify_gb_candidate(_ROW, _CURRENT, listing, detail)['match']
