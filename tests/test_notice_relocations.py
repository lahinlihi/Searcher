"""경북 고시공고 개편, 공단 빈 글과 공공기관의 실제 원문 형식을 재현한다."""
from urllib.parse import parse_qs, urlsplit

import pytest

from notice_origin import inspect_html


_OLD = 'https://www.gb.go.kr/Main/page.do?mnu_uid=6789&BD_CODE=gosi_notice&cmd=2&B_NUM=514973101'
_NEW = 'https://www.gb.go.kr/page/10109/67.do?pageDtlOrdrNo=1&importUrl=/board/view.do&boardMngNo=71&boardNo=1356849'
_ROW = dict(url=_OLD, source_site='경상북도', title='지역성별영향평가기관 공모 공고',
            announced_date='2026-09-09 00:00:00.000000')
_LIST = """<form id="boardListForm"><div class="search_form_wrap">
    <p>총 게시글: <em>1</em>건</p></div>
    <table class="notice"><tbody><tr><td>1</td>
    <td><a class="board_title" onclick="boardList.view('1356849');">
    <p class="except">지역성별영향평가기관 공모 공고</p></a></td>
    <td>여성가족과</td><td></td><td>123</td><td>2026-09-09</td></tr></tbody></table></form>"""
_DETAIL = """<input name="boardNo" value="1356849"/><input name="boardMngNo" value="71"/>
    <div class="table_shape_tit"><p>지역성별영향평가기관 공모 공고</p></div>
    <ul class="board_view"><li>
    <div class="th_shape"><section>등록일시</section></div>
    <div class="td_shape"><section>2026-09-09 17:12:10</section></div>
    <div class="th_shape"><section>부서명</section></div>
    <div class="td_shape"><section>여성가족과</section></div></li></ul>
    <div class="fileWrap fileId" data-vl="gosi_notice514973101"></div>
    <div class="board_view">지역성별영향평가기관 공모를 진행합니다.</div>"""


def _verify(monkeypatch, listing=_LIST, detail=_DETAIL):
    import notice_relocations as recovery
    calls = []

    def read(url, client, **kwargs):
        calls.append(url)
        body = listing if len(calls) == 1 else detail
        return (body.encode(), url) if kwargs.get('with_location') else body.encode()

    monkeypatch.setattr(recovery, 'read_public', read)
    monkeypatch.setattr(recovery.time, 'sleep', lambda seconds: None)
    return recovery.gb_relocated(_ROW, None), calls


def test_historical_record_requires_both_numbers_title_date_and_department(monkeypatch):
    result, calls = _verify(monkeypatch)
    assert len(calls) == 2
    params = parse_qs(urlsplit(calls[0]).query)
    assert params['searchStrtDt'] == params['searchEndDt'] == ['2026-09-09']
    assert params['searchKeyword'] == [_ROW['title']]
    assert result['match'] and result['verified_url'] == calls[-1] == _NEW
    assert '공모를 진행합니다' in result['text']


@pytest.mark.parametrize('row', [
    dict(_ROW, url=_OLD + '&B_NUM=12'), dict(_ROW, url=_OLD.replace('6789', '6790')),
    dict(_ROW, url=_NEW), dict(_ROW, url=_OLD.replace('www.gb.go.kr', 'example.org')),
    dict(_ROW, source_site='경북테크노파크'), dict(_ROW, url=_OLD.replace('514973101', 'abc')),
])
def test_other_boards_and_malformed_addresses_are_not_looked_up(row):
    from notice_relocations import is_old_gb
    assert not is_old_gb(row)


@pytest.mark.parametrize('before,after', [('1</em>', '2</em>'), ('공모', '추가 공모'), ('09-09', '09-10')])
def test_ambiguous_list_stops_before_detail(monkeypatch, before, after):
    result, calls = _verify(monkeypatch, listing=_LIST.replace(before, after))
    assert not result['match'] and 'verified_url' not in result and len(calls) == 1


@pytest.mark.parametrize('before,after', [
    ('514973101', '514973102'), ('1356849', '1356848'), ('여성가족과', '기획실'),
    ('09-09', '09-08'), ('공모 공고', '공모 취소 공고'), ('"71"', '"72"'),
])
def test_similar_detail_is_not_proof(monkeypatch, before, after):
    result, calls = _verify(monkeypatch, detail=_DETAIL.replace(before, after))
    assert len(calls) == 2 and not result['match'] and 'verified_url' not in result


def test_hrd_empty_frame_is_distinct_from_title_mismatch():
    url = 'https://www.hrdkorea.or.kr/3/1/1?k=56222&pageNo=&searchType=&searchText='
    html = """<div class="boardGrid"><div class="title_"></div><div class="content"></div>
              <div class="file_"></div><div class="date_"></div></div>
              <input type="hidden" name="relationSeq" value=""/>"""
    page = inspect_html('산업별 인적자원개발위원회 공고', url, html)
    assert not page['match'] and page['unavailable'] == '원문 빈 화면'
    for change in (html.replace('value=""', 'value="56222"'),
                   html.replace('class="title_">', 'class="title_">다른 제목')):
        assert 'unavailable' not in inspect_html('산업별 인적자원개발위원회 공고', url, change)


def test_nia_notice_explicit_back_message_only_for_missing_specific_view():
    url = 'https://www.nia.or.kr/site/nia_kor/ex/bbs/View.do?cbIdx=78336&bcIdx=30185&parentSeq=30185'
    html = """<html><script type="text/javascript">//<![CDATA[
        alert("보여 줄 항목이 없습니다.");
        if ('' != null && '' != ""){ location.href = "".replace(/&amp;/gi,'&'); }
        else { history.back(); }
        //]]></script></html>"""
    page = inspect_html('유튜브 콘텐츠 제작', url, html)
    assert not page['match'] and page['unavailable'] == '원문 없음'
    for link, body in ((url, html.replace('history.back();', '')),
                       (url, html.replace('보여 줄 항목', '접수 일정')),
                       (url, html.replace('alert(', 'function unused(){alert(')),
                       (url.replace('parentSeq=30185', 'parentSeq=30100'), html),
                       (url.replace('View.do', 'List.do'), html)):
        assert 'unavailable' not in inspect_html('유튜브 콘텐츠 제작', link, body)


def test_gbtp_empty_weekday_elements_do_not_hide_receipt_deadline():
    from notice_documents import extract_evidence
    url = 'https://www.gbtp.or.kr/user/boardDetail.do?bbsId=BBSMSTR_000000000021&nttNo=11808&rnum=1'
    html = """<input name="nttNo" value="11808"/><table><tr><th>공고명</th>
              <td>기술닥터제 활성화 지원사업</td></tr><tr><th>접수기간/상태</th>
              <td id="dateTerm">2026-10-29(<span id="week"></span>) 09:00 ~
              2026-11-03(<span id="week2"></span>) 18:00</td></tr></table>"""
    result = inspect_html('기술닥터제 활성화 지원사업', url, html)
    assert extract_evidence(result['text'])['deadline'].isoformat() == '2026-11-03T18:00:00'
    different = inspect_html('기술닥터제 활성화 지원사업', url, html.replace('11808', '11801'))
    assert not different['match']


def test_moel_title_expansion_requires_registration_number_and_same_business():
    url = 'https://www.moel.go.kr/news/notice/noticeView.do?bbs_seq=20261100740'
    title = '[공고] 2027년 미래유망분야 고졸인력양성 신규 트랙 선정계획 공고(제2026？535호)'
    html = """<div class="board_view_wrap"><div class="b_info">
              <dl><dt>구분</dt><dd>공고</dd></dl>
              <dl><dt>제목</dt><dd>2027년도 「미래유망분야고졸인력양성사업」 신규 트랙 선정계획 공고(제2026-535호)</dd></dl>
              </div></div>"""
    assert inspect_html(title, url, html)['match']
    for wrong in (html.replace('535', '536'), html.replace('신규', '연장'), html.replace('2027', '2028'),
                  html.replace('사업', '사업취소'), html.replace('고졸', '대졸')):
        assert not inspect_html(title, url, wrong)['match']
