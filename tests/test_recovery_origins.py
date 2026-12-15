"""실패 후 복구 대상의 공고·첨부 대조. 기관에는 접속하지 않는다."""
import pytest

import notice_agencies as agencies
import notice_relocations as relocation


_TITLE = '2025년도 산업전환 공동훈련센터 신규모집 추가공고(수정)'
_FILE = '2025년도 산업전환 공동훈련센터 신규모집 공고(수정).hwp'
_HRD = dict(source_site='한국산업인력공단', title=_TITLE, status='일반',
            url='https://www.hrdkorea.or.kr/3/1/1?k=54708&pageNo=8&searchType=&searchText=',
            announced_date='2025-07-08 00:00:00')
_PAGE = dict(match=True, hrd_detail=True, text=_TITLE + '\n공고번호 제2025-089호 '
             '국가인적자원개발컨소시엄 ' + _TITLE + ' ㅇ 수정사항 3. 접수마감일 : "25. 7. 10.(목) → '
             '"25. 7. 31.(목) 2025년 7월 7일 한국산업인력공단 이사장')
_DOC = ('捤獥  汤捯  湰灧  제2025-089호\n국가인적자원개발컨소시엄\n'
        '2025년도「산업전환 공동훈련센터」신규모집 수정공고\n안내\n2025년 7월 7일\n'
        '한국산업인력공단 이사장\n□ (접수기간) 공고일 ~ 2025. 7. 31.(목) 18:00까지')


def test_verified_revision_requires_same_hwp_number_signer_date_and_revised_schedule():
    assert agencies.hrd_revised_notice(_HRD, _PAGE, _DOC, _FILE) is True
    assert not agencies.hrd_revised_notice(_HRD, dict(_PAGE, hrd_detail=False), _DOC, _FILE)
    assert not agencies.hrd_revised_notice(_HRD, _PAGE, _DOC, '참고자료.hwp')
    assert not agencies.hrd_revised_notice(dict(_HRD, status='취소공고'), _PAGE, _DOC, _FILE)
    assert not agencies.hrd_revised_notice(dict(_HRD, url=_HRD['url'] + '&k=1'), _PAGE, _DOC, _FILE)


@pytest.mark.parametrize('before,after', [
    ('2025-089호', '2025-090호'), ('산업전환', '산업구조전환'), ('수정공고', '취소공고'),
    ('7월 7일', '7월 8일'), ('7. 31.', '7. 10.'), ('(목)', '(수)'),
    ('한국산업인력공단', '다른 기관'), ('18:00까지', '일정 미정'),
    ('18:00까지', '18:00까지\n□ (접수기간) 공고일 ~ 2025. 8. 1.(금) 18:00까지')])
def test_revised_hwp_must_not_reuse_a_similar_announcement(before, after):
    assert not agencies.hrd_revised_notice(_HRD, _PAGE, _DOC.replace(before, after), _FILE)


def test_audit_only_extracts_revised_date_after_cross_check():
    from notice_audit import assess

    row = dict(_HRD, deadline_date=None, extra_data=None)
    result = assess(row, _PAGE, _DOC, _FILE)
    assert result['state'] == 'ok'
    assert result['deadline'] == '2025-07-31 18:00:00'
    assert result['deadline_source'] == '첨부 공고문'
    for doc in (_DOC.replace('31.(목)', '10.(목)'), _DOC.replace('089호', '099호')):
        mismatch = assess(row, _PAGE, doc, _FILE)
        assert mismatch['file_error'] and not mismatch.get('deadline')


_TP = dict(source_site='경북테크노파크', status='일반', title='지역 참여기업 모집(연장)',
           announced_date='2026-09-02',
           url='https://www.gbtp.or.kr/user/boardDetail.do?bbsId=BBSMSTR_000000000021&nttNo=11645&rnum=1')
_TP_PART = """<script>function fn_egov_downFile(atchFileId, fileSn){
    window.open("/cmm/fms/FileDown.do?atchFileId="+atchFileId+"&fileSn="+fileSn+"");
    }</script>
    <form name="frm"><input type="hidden" name="bbsId" value="BBSMSTR_000000000021">
    <input type="hidden" name="nttNo" value="11645">
    <input type="hidden" name="dateTerm2" value="2026-09-02~2026-09-18"></form>
    <table class="tablelist tableview"><tr><th>공고번호</th><td>2026-541</td></tr>
    <tr><th>공고명</th><td>지역 참여기업 모집(연장)</td><th>공고일</th><td>2026-09-02</td></tr>
    <tr><th>접수기간/상태</th><td id="dateTerm">2026-09-02(<span id="week"></span>) 09:00 ~
    2026-09-18(<span id="week2"></span>) 18:00</td></tr>
    <tr><th>첨부파일</th><td>
    <a class="view_file_download" href="javascript:;" onclick="javascript:fn_egov_downFile('FILE_000000000028672','0')">[공고] 신청 안내(연장).pdf</a>
    <a class="view_file_download" href="javascript:;" onclick="javascript:fn_egov_downFile('FILE_000000000028672','1')">[붙임1] 양식.hwp</a>
    </td></tr><tr><th>내용</th><td class="viewcon"><figure><img src="data:image/bmp;base64,Qk228lQAAAAAADYAAAAoAAAA4AMAAHsFAAABACAAAAAAAAAAAAB0EgAAdBIAAAAAAAAAAAAA"""


def test_extension_candidate_is_never_an_automatic_deadline_or_success():
    data = _TP_PART.encode()
    candidate = relocation.gbtp_extension_candidate(_TP, data)
    assert candidate['posting_id'] == '11645' and candidate['number'] == '2026-541'
    assert candidate['receipt_text'] == '2026-09-02 09:00 ~ 2026-09-18 18:00'
    assert candidate['public_pdf_url'].endswith('/cmm/fms/FileDown.do?atchFileId=FILE_000000000028672&fileSn=0')
    assert not {'matched', 'match', 'deadline', 'budget', 'eligibility', 'files'} & candidate.keys()
    assert relocation.gbtp_header(_TP, data) is None


@pytest.mark.parametrize('before,after', [
    ('2026-09-02~2026', '2026-09-03~2026'), ('18:00', '26:00'), ('11645', '11646'),
    ('(연장).pdf', '(연장).exe'), ('(연장).pdf', '(수정).pdf'),
    ('FileDown.do', 'Other.do'), ('[붙임1]', '[공고]'), ('[붙임1]', '취소'),
    ("28672','1'", "28673','1'"), ("28672','1'", "28672','0'"),
    ('</td></tr><tr><th>내용', '<tr><th>내용'), ('<figure>', '<p>일정 변경</p><figure>')])
def test_reject_ambiguous_or_incomplete_file_table(before, after):
    changed = _TP_PART.replace(before, after)
    assert changed != _TP_PART
    assert relocation.gbtp_extension_candidate(_TP, changed.encode()) is None
