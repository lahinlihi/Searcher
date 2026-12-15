"""지자체의 목록·상세·첨부 문서 사이에서 공고번호 전체를 대조한다."""
import json

import pytest

import notice_audit as audit
import notice_documents as docs


NUMBER = '수원시 공고 제2026-2802호'
PAGE = '목록\n고시공고번호\n수원시 공고 제2026-2802호\n제목\n건설공사 안전점검 수행기관 모집 공고[이목지구]'
DOC = '수원시 공고 제 2026 – 2802호 건설공사 안전점검 수행기관 모집 공고\n접수기간 2026.12.16. ~ 12.17. 18:00'


@pytest.mark.parametrize('field', ['고시공고번호', '고시번호 :', '관리번호', '공고번호'])
def test_municipal_notice_identity_ignores_typesetting_of_official_number(field):
    assert docs.match_document_number(NUMBER, PAGE.replace('고시공고번호', field), DOC) is True


@pytest.mark.parametrize('change', [
    ('수원시', '다른시'), ('공고', '고시'), ('2026', '2027'), ('2802', '28021'),
])
def test_same_title_with_different_issuer_type_year_or_number_cannot_supply_deadline(change):
    assert docs.match_document_number(NUMBER, PAGE, DOC.replace(*change)) is False
    assert docs.match_document_number(NUMBER, PAGE.replace(NUMBER, NUMBER.replace(*change)), DOC) is False


@pytest.mark.parametrize('number, page, doc', [
    ('2026-2802', PAGE, DOC), (None, PAGE, DOC), (NUMBER, '', DOC), (NUMBER, '본문에 참조한 '+NUMBER, DOC),
    (NUMBER, PAGE, '다른 자료에서 인용한 사항\n'+DOC),
    (NUMBER, PAGE, '신청서\n접수기간 2026.12.16. ~ 12.17. 18:00'),
    (NUMBER, PAGE, ''), ('지자체 공고 제2026-2호', '공고번호\n지자체 공고 제2026-2호', '지자체 공고 제2026-2호'),
])
def test_partial_numbers_and_references_are_inconclusive(number, page, doc):
    assert docs.match_document_number(number, page, doc) is None


def test_mixed_headings_reject_reused_attachments():
    assert docs.match_document_number(NUMBER, PAGE, DOC+'\n수원시 공고 제2025-2802호') is False
    assert docs.match_document_number(NUMBER, PAGE+'\n공고번호\n수원시 공고 제2025-2802호', DOC) is False


@pytest.mark.parametrize('heading', [
    '【별지 제1호서식 ',
    '■ 서울특별시 서초구 통·반 설치 조례 시행규칙 [별지 제1호서식] ',
    '■ 도로법 시행규칙 [별지 제36호서식] ',
])
def test_number_can_follow_an_official_form_heading_only(heading):
    assert docs.match_document_number(NUMBER, PAGE, heading+DOC) is True
    assert docs.match_document_number(NUMBER, PAGE, heading+DOC.replace('2802', '2801')) is False
    assert docs.match_document_number(NUMBER, PAGE, heading+'신청서\n대상 공고 '+DOC) is None
    assert docs.match_document_number(NUMBER, PAGE, '참고자료 '+heading+DOC) is not True


def test_same_number_on_each_sheet_is_not_a_conflict():
    assert docs.match_document_number(NUMBER, PAGE, DOC+'\n'+DOC) is True
    assert docs.match_document_number(NUMBER, PAGE, DOC+'\n'+DOC+'\n'+DOC.replace('2802', '2803')) is False


def test_split_number_needs_matching_type_and_explicit_issuing_officer_line():
    code = '2026-3457'
    page = '고시/공고 번호\n2026-3457\n구분\n공고\n작성일자\n2026.12.11.\n인천광역시 경제자유구역청장'
    doc = '인천광역시 경제자유구역청 공고 제2026-3457호 건설공사 안전점검 수행기관 지정 공고'
    assert docs.match_document_number(code, page, doc) is True
    assert docs.match_document_number(code, page, doc.replace('3457', '3456')) is False
    assert docs.match_document_number(code, page.replace('3457', '2457'), doc) is False
    assert docs.match_document_number(code, page.replace('구분\n공고', '구분\n고시'), doc) is False
    assert docs.match_document_number(code, page.replace('구분', '날짜'), doc) is None
    assert docs.match_document_number(code, page.replace('인천광역시', '전남광주통합특별시'), doc) is not True
    assert docs.match_document_number(code, page+'에게 제출', doc) is None
    assert docs.match_document_number(code, page, '일반 소개자료\n'+doc) is None


def test_binary_hwp_control_codes_are_only_removed_before_a_heading():
    prefix = '捤獥      汤捯     漠杳    '
    assert docs.match_document_number(NUMBER, PAGE, prefix+DOC) is True
    assert docs.match_document_number(NUMBER, PAGE, prefix+DOC.replace('2802', '2082')) is False
    assert docs.match_document_number(NUMBER, PAGE, prefix+'인용문\n'+DOC) is None
    assert docs.match_document_number(NUMBER, PAGE, '참고\n'+prefix+DOC) is None


def test_local_public_corporation_needs_all_fields_and_exact_page_title():
    code = '안산도시공사 공고 제2026년-용역-30호'
    title = code+'(2027년 안산화랑오토캠핑장 세탁물 처리 위탁 용역)'
    page = '제목\n'+title+'\n공고일자'
    doc = code+' 소액 수의 견적제출 안내 공고'
    assert docs.match_document_number(None, page, doc, title=title) is True
    for before, after in [('안산', '안양'), ('2026', '2025'), ('용역', '물품'), ('30호', '301호')]:
        assert docs.match_document_number(None, page, doc.replace(before, after), title=title) is False
    assert docs.match_document_number(None, page.replace('2027', '2026'), doc, title=title) is None
    assert docs.match_document_number(None, page, '이전 공고 참조\n'+doc, title=title) is None


@pytest.mark.parametrize('preface,urgent', [
    ('', '(긴급)'),
    ('공고문 상 명시된 금액은 2027년도 예산안 의결 전 산정된 금액입니다. '
     '예산배정 이후에 계약의 효력이 발생함을 알려드립니다.', ''),
])
def test_electronic_quotation_uses_same_exact_subject_on_all_surfaces(preface, urgent):
    subject = '2027년 1분기 경로식당 식자재 구입'
    title = subject+' 전자수의견적 제출안내'+urgent
    identity = '화천군 공고 제2026-1627호'
    page = title+'\n고시공고번호\n'+identity+'\n가. 입찰건명 : '+subject
    doc = ('물품 전자수의견적 제출안내'+urgent+' '+preface+' '+identity+
           ' 아래 사업을 발주합니다. 가. 입찰건명: '+subject+' 나. 위 치: 경로식당')
    def compare(text, listing=title, details=page):
        return docs.match_document_number(identity, details, text, title=listing)

    assert compare(doc) is True
    assert compare(doc, subject+' 전자수의견적 ...') is True
    assert compare(doc.replace('1627', '1628')) is False
    assert compare(doc.replace('1분기', '2분기')) is not True
    assert compare(doc.replace('구입', '구입 2차')) is not True
    assert compare(doc, title.replace('1분기', '2분기')) is not True
    assert compare(doc, details=page.replace('1분기', '2분기')) is not True
    changed = doc.replace('(긴급)', '') if urgent else doc.replace('제출안내', '제출안내(긴급)')
    assert compare(changed) is not True
    assert compare(doc+' 화천군 공고 제2025-1627호') is not True


def test_quote_in_brackets_needs_number_issuer_subject_and_label():
    subject = '2027년 경상남도 축산연구소 물품 구입 단가계약'
    title = '소액수의 견적제출 안내 공고['+subject+']'
    page = ('고시/공고 번호\n2026-4\n구분\n공고\n'+title+'\n○ 건 명 : '+subject+
            '\n[공고 제2026-4호] '+subject+'.hwpx')
    doc = ('경상남도 축산연구소 입찰공고 제2026 - 4호 소액수의 견적제출 안내공고 '
           '가. 건 명: '+subject+' 나. 소요예산')
    assert docs.match_document_number(None, page, doc, title=title) is True
    for wrong in (doc.replace('4호', '5호'), doc.replace('2027년', '2026년'),
                  doc.replace('축산연구소', '다른연구소', 1), doc.replace('단가계약', '단가계약 2차')):
        assert docs.match_document_number(None, page, wrong, title=title) is not True
    for bad in (page.rsplit('\n', 1)[0], page.replace('공고 제2026-4호', '공고 제2026-3호')):
        assert docs.match_document_number(None, bad, doc, title=title) is not True
    mixed = doc+'\n경상남도 축산연구소 입찰공고 제2025-4호'
    assert docs.match_document_number(None, page, mixed, title=title) is not True


def test_province_expansion_needs_issuer_in_title_and_full_subject_in_heading():
    title = '제주시 도로명주소 고시'
    number = '제주시 고시 제2026-497호'
    page = title+'\n고시공고번호\n'+number
    doc = '제주특별자치도 제주시 고시 제2026-497호 도로명주소 고시 『도로명주소법』'
    assert docs.match_document_number(number, page, doc, title=title) is True
    for old, new in [('497호', '493호'), ('도로명주소 고시', '도로명주소 고시 정정'),
                     ('제주시', '서귀포시'), ('제주특별자치도', '강원특별자치도')]:
        assert docs.match_document_number(number, page, doc.replace(old, new), title=title) is not True
    assert docs.match_document_number(number, page, doc, title='제주시 도로명주소 고시 변경') is not True


def test_historical_reference_needs_identical_title_date_and_text_on_both_surfaces():
    title = '서초구 주택 공급촉진지구 공사완료 공고'
    number = '서울특별시 서초구 공고 제2026-2472호'
    history = ('서울특별시 고시 제2022-449호(2022.11.17.)로 공공지원민간임대주택 공급촉진지구 지정 및 '
               '지구계획 승인을 받은 지역의 주택 공사 완료 사실을 공고합니다.')
    page = title+'\n고시공고번호\n'+number+'\n'+history
    doc = number+' '+title+' '+history
    assert docs.match_document_number(number, page, doc, title=title) is True
    for wrong in (doc.replace('2022', '2026'), doc.replace('449호', '448호'),
                  doc+'\n인천광역시 공고 제2026-101호', doc.replace('완료', '변경')):
        assert docs.match_document_number(number, page, wrong, title=title) is False


def test_matching_bid_number_does_not_override_conflicting_submission_times():
    subject = '2027년 1분기 경로식당 식자재 구입'
    title = subject+' 전자수의견적 제출안내'
    number = '화천군 공고 제2026-1627호'
    row = dict(title=title, status='일반', announced_date='2026-12-10', deadline_date=None,
               extra_data=json.dumps({'notice_number': number}))
    page = dict(match=True, text=title+'\n고시공고번호\n'+number+'\n가. 입찰건명 : '+subject+
                '\n입찰기간: 2026.12.11. 10:00 ~ 2026.12.17. 16:00')
    doc = ('물품 전자수의견적 제출안내 '+number+' 가. 입찰건명: '+subject+
           ' 나. 위치: 군청\n입찰기간: 2026.12.11. 10:00 ~ 2026.12.17. 15:00')
    result = audit.assess(row, page, doc)
    assert not result['file_error'] and 'deadline' not in result
    assert result['reason'] == '복수 일정 또는 조건부 접수'


def test_construction_lots_match_on_page_file_cover_and_subject_even_with_blank_pdf_number():
    job = '상수관로 이설공사(1공구)'
    title = '건설공사 안전점검 수행기관 지정공고['+job+']'
    file = '건설공사 안전점검 수행기관 지정 공고문(1공구).pdf (용량 : 408 KB)'
    agency = '부산광역시 상수도사업본부 시설관리사업소'
    topic = '1. 공 고 명 :『'+job+'』 안전점검 수행기관 지정공고'
    data = '가. 사업명: '+job+'\n나. 발주처 : '+agency
    page = '\n'.join([title, '고시공고번호', '2026-3516', file, topic, data])
    doc = agency+' 공고 제 호 - '+job+' - 안전점검 수행기관 지정공고 '+topic+' 2. 공고기간 '+data
    def verify(text=doc, source=page, label=file):
        return docs.match_document_number(None, source, text, title=title, filename=label)

    assert verify() is True
    assert verify(doc.replace('제 호', '제2026-3516호')) is True
    for wrong in (doc.replace('1공구', '2공구'), doc.replace('1공구', '11공구', 1),
                  doc.replace('제 호', '제2026-3517호'), doc.replace('발주처 : 부산', '발주처 : 대구'),
                  doc.replace('사업명: 상수관로', '사업명: 하수관로'), doc+' (2공구)'):
        assert verify(wrong) is False
    assert verify(source=page.replace('1공구', '2공구', 1)) is False
    assert verify(label=file.replace('1공구', '2공구')) is False
    assert verify(doc+'\n부산광역시 공고 제2026-3517호') is False


@pytest.mark.parametrize('fire', [False, True])
def test_service_bid_needs_full_number_subject_issuer_and_amount(fire):
    project = '2027년 금정소방서 청사 청소 용역' if fire else '2027년 수도요금 출력 및 접지 용역'
    title = ('소액수의 전자견적 제출 안내 공고' if fire else '용역(소액수의) 견적제출 안내공고')+'['+project+']'
    agency = '금정소방서' if fire else '부산광역시 상수도사업본부'
    filename = '공고문('+project+').hwpx'
    amount = '기초금액 : 금66,634,000원'
    subject = project.replace('청사', '현업부서 청사')
    item = '가. 입찰명 : '+subject.replace('2027년', '2027년도')+' 위탁업체 선정' if fire else '1. 용역명 : '+subject
    page = '\n'.join([title, '고시공고번호', '2026-3545', '부서명', agency+' 재무팀', filename, item, amount])
    doc = agency+' 공고 제2026-3545'+(' '+subject if fire else '호')+' 가. 공고명 : '+subject+' 나. 용역기간 '+amount
    def verify(text):
        return docs.match_document_number(None, page, text, title=title, filename=filename)

    assert verify(doc) is True
    for original, wrong in [('3545','35451'), ('2027년','2026년'), (agency,'다른기관'), ('66,634','66,643')]:
        assert verify(doc.replace(original, wrong)) is False


def test_padded_serial_only_matches_when_year_department_job_and_amount_all_agree():
    project = '2027년 사하소방서 현업부서 청사 청소용역'
    title = '소액수의 전자견적 제출 안내 공고['+project+']'
    file = '[공고문]'+project+'.hwpx'
    page = '\n'.join([title, '고시공고번호', '2026-1', '부서명', '부산광역시 사하소방서 소방행정과', file,
                      '가. 용역명 : '+project.replace('년', '년도'), '마. 기초금액 : 금66,635,000원'])
    doc = '부산광역시 사하소방서 공고 제2026-01호 가. 용역명: '+project+' 나. 과업 기초금액 : 금66,635,000원'
    assert docs.match_document_number(None, page, doc, title=title, filename=file) is True
    for old, new in [('01호','10호'), ('2026-01','2027-01'), ('사하소방서','동래소방서'), ('현업부서','')]:
        assert docs.match_document_number(None, page, doc.replace(old, new), title=title, filename=file) is False


def test_quote_table_ignores_publication_and_opening_and_requires_double_title():
    job = '2027년 부산진소방서 현업부서 청사 청소용역'
    title = '수의계약 안내공고[' + job + ']'
    page = '\n'.join([title, '고시공고번호', '2026-14', '부서명', '부산광역시 부산진소방서 소방행정과',
                      '공고문.hwpx', '1) 사업명: ' + job, '6) 기초금액: 금88,078,092원'])
    doc = ('2인 이상 견적제출 안내 공고 [' + job + '] 안내 부산광역시 부산진소방서 공고 제2026-14호 '
           + job + ' 2인 이상 견적제출 안내 공고 마. 기초금액: 금88,078,092원 '
           '바. 수요기관: 부산광역시 부산진소방서 사. 현장설명 ')
    dates = ('공고일 입찰등록(투찰) 개찰일시 개시일시 마감일시 2026. 12. 7.(월) '
             '2026. 12. 8.(화) 10:00 2026. 12. 11.(금) 10:00 2026. 12. 11.(금) 11:00')
    row = dict(title=title, status='일반', announced_date='2026-12-07', deadline_date=None, extra_data=None)
    def verify(source, table):
        return audit.assess(row, dict(match=True, text=page), source + table, '공고문.hwpx')
    assert verify(doc, dates)['deadline'] == '2026-12-11 10:00:00'
    for original, wrong in [('2026-14','2026-143'), ('88,078','88,071'), ('부산진', '중부'),
                            ('수요기관: 부산광역시','수요기관: 대구광역시'), ('2027년', '2028년')]:
        assert 'deadline' not in verify(doc.replace(original, wrong), dates)
    for wrong in (dates.replace('11:00', '09:00'), dates.replace('7.(월)', '9.(수)'),
                  dates.replace('마감일시','참가일시'), dates + ' 2026.12.15. 15:00'):
        assert 'deadline' not in verify(doc, wrong)


def test_conditional_budget_title_must_match_header_project_and_budget_condition():
    project = '인제군 개별기업 해외 특판행사 참가 지원사업'
    title = '2026년 '+project+' 참가기업 모집 공고(~예산소진시까지)'
    file = '2026년 인제군 개별기업 해외 특판행사 지원사업 참가기업 모집 공고.hwp'
    page = title+'\n첨부\n'+file
    doc = ('강원특별자치도경제진흥원 제2026-448호 '+project+' 참가기업 모집 공고 '
           '강원특별자치도경제진흥원장 □ 사업개요 ○ 사업명: 2026년 '+project+' ○ 모집기간: 2026.11.23. ~ 예산 소진시까지')
    assert docs.match_document_number(None, page, doc, title=title, filename=file) is True
    for wrong in (doc.replace('2026년', '2025년'), doc.replace('소진시까지', '종료'), doc.replace('인제군', '정선군')):
        assert docs.match_document_number(None, page, wrong, title=title, filename=file) is not True
    assert docs.match_document_number(None, page+'\n다른공고.hwp', doc, title=title, filename='다른공고.hwp') is False
    row = dict(title=title, status='일반', announced_date='2026-11-23', deadline_date=None, extra_data='{}')
    result = audit.assess(row, dict(text=page, match=True), doc, file)
    assert not result['file_error'] and 'deadline' not in result


def _overprint(text, copies):
    return ''.join(ch if ch.isspace() else ch * copies for ch in text)


def test_only_the_full_repeated_title_can_verify_a_pdf():
    title = '2027년 서울시 마을기업 모집'
    heading = '서울특별시 공고 제2026-3400호\n'
    body = _overprint(title+' 공고', 2)
    assert docs.has_overprinted_title(title, heading+body+'\n일반 본문')
    assert not docs.has_overprinted_title(title, heading+body.replace('77년', '66년'))
    assert not docs.has_overprinted_title(title, heading+body.replace('업업', '업'))
    assert not docs.has_overprinted_title(title, heading+_overprint(title+' 재공고', 2))
    assert not docs.has_overprinted_title(title, '다른 공고의 참고 자료\n'+body)
    assert not docs.has_overprinted_title('서울시 모집', _overprint('서울시 모집', 2))
    assert not docs.has_overprinted_title('[E123456789] '+title, _overprint('[E123456789] '+title, 2))


def test_overprinted_title_can_span_lines_but_cannot_discard_cancellation_flag():
    title = '『AI시대 고용노동정책, 국민이 질문한다』 녹서 국민참여창구 운영 안내'
    body = _overprint(title.replace(' 녹서', '\n녹서'), 15)+'\n일반 본문'
    assert docs.has_overprinted_title('[기타] '+title, body)
    assert not docs.has_overprinted_title('[취소] '+title, body)


def test_official_notice_on_a_statutory_form_takes_priority_over_application_documents():
    files = [('a', '(공통)제출서류.hwpx'), ('b', '[별지 제1호서식] 통장모집공고_지동 제17통장.hwpx'),
             ('c', '[별지 제1호서식] 통장모집공고_지동 제17통장.pdf')]
    row = dict(title='지동 제17통장 공개모집 공고')
    assert audit._document_choices(row, files) == files[1:]
    assert audit._document_choices(row, files[:1]) == files[:1]
    assert audit._document_choices(row, [('d', '공고문 및 제출서류.hwpx'), ('e', '선발심사기준표.hwpx')])[0][0] == 'd'


@pytest.mark.parametrize('label', ['통장모집공고 신청서', '공고 후보자 지원서', '공고 동의서', '모집공고 자기소개서',
                                   '통장모집공고 제출서류', '공고문 작성법', '공고 안내 양식', '후보자 지원신청서'])
def test_form_exceptions_do_not_disclose_or_parse_applicant_files(label):
    assert not audit._document_choices(dict(title='지동 제17통장 공개모집 공고'),
                                       [('u', '[별지 제3호서식] '+label+'.hwpx')])


def test_distinct_ward_and_dong_are_not_stripped():
    number = '서울특별시 서초구 방배3동 공고 제2026-50호'
    page = '고시공고번호\n'+number+'\n등록일'
    assert docs.match_document_number(number, page, number.replace('방배3동', '방배2동')) is False
    assert docs.match_document_number(number, page, number.replace('서초구 방배3동', '서초구방배3동')) is True


@pytest.mark.parametrize('full,short', [
    ('부산광역시 기장군', '기장군'),
    ('화천군 상하수도사업소', '화천군'),
    ('서울특별시 서초구 방배3동', '방배3동'),
])
def test_abbreviated_issuer_with_identical_code_still_requires_title_match(full, short):
    number = full+' 공고 제2026-10호'
    page = '고시공고번호\n'+number+'\n담당자'
    assert docs.match_document_number(number, page, number.replace(full, short)) is None
    assert docs.match_document_number(number, page, number.replace(full, short).replace('10호', '11호')) is False


def test_quotation_table_in_pdf_has_two_corresponding_dates_and_explicit_column_labels():
    table = ('견적서 접수 견적서 접수\n2026. 12. 15.(화) 09:00 2026. 12. 17.(목) 10:00\n'
             '개시일시 마감일시\n개찰일시 2026. 12. 17.(목) 11:00')
    result, ambiguous = docs.review_evidence(table)
    assert not ambiguous
    assert str(result['deadline']) == '2026-12-17 10:00:00'
    assert '개시일시 마감일시' in result['deadline_evidence']
    for cols in ('마감일시 개시일시', '등록일시 개찰일시', ''):
        assert not docs.review_evidence(table.replace('개시일시 마감일시', cols))[0].get('deadline')
    assert not docs.review_evidence(table.replace('견적서 접수 견적서 접수', '설명회 접수 견적서 접수'))[0].get('deadline')


def test_number_match_supplements_title_but_never_overrides_cancellation_or_competing_deadline():
    row = dict(title='이목지구 건설공사 안전점검 수행기관 모집', status='일반', announced_date='2026-12-09',
               deadline_date=None, extra_data=json.dumps({'notice_number': NUMBER}))
    page = dict(match=True, text=PAGE)
    assert not audit._related(row['title'], DOC)
    result = audit.assess(row, page, DOC, '공고문.hwpx')
    assert result['deadline'] == '2026-12-17 18:00:00' and result['filename'] == '공고문.hwpx'
    assert audit.assess(dict(row, status='취소공고'), page, DOC)['state'] == 'skip'
    assert audit.assess(row, dict(page, match=False), DOC)['state'] == 'failed'
    assert audit.assess(row, dict(page, cancellation_hint=True), DOC)['state'] == 'manual'
    conflict = audit.assess(row, dict(page, text=PAGE+'\n접수마감 2026.12.16. 18:00'), DOC)
    assert 'deadline' not in conflict and conflict['reason'] == '복수 일정 또는 조건부 접수'
    assert 'deadline' not in audit.assess(dict(row, extra_data='{'), page, DOC)


def test_conflicting_number_blocks_even_an_identical_title():
    row = dict(title='건설공사 안전점검 수행기관 모집 공고', status='일반', announced_date='2026-12-09',
               deadline_date=None, extra_data=json.dumps({'notice_number': NUMBER}))
    page = dict(match=True, text=PAGE)
    wrong = DOC.replace('2802', '2801')
    assert audit._related(row['title'], wrong)
    result = audit.assess(row, page, wrong)
    assert 'deadline' not in result and result['file_error'] == '본문과 첨부의 공고번호 불일치'
    assert result['conflicts']['number'][:2] == ['2026-2802', '2026-2801']
    assert audit.assess(dict(row, extra_data='{}'), page, DOC)['deadline'] == '2026-12-17 18:00:00'


def test_interview_date_note_under_common_requirements_is_not_an_eligibility_condition():
    text = '응시 자격요건\n○ 공통요건 (기준일: 면접시험 시행 예정일)\n응시자격 요건: 다음의 자격 및 경력요건을 갖춘 사람'
    assert 'eligibility' not in docs.review_evidence(text)[0]


def test_job_specific_license_table_does_not_make_one_position_eligible_for_all():
    text = ('접수마감 2026.12.17. 18:00\n응시 자격\n가. 응시 나이\n'
            '연번 직종 필수자격증 및 자격요건\n1. 공무직\n자격요건: 사회복지사 자격 소지자')
    result, ambiguous = docs.review_evidence(text)
    assert not ambiguous and 'deadline' in result
    assert 'eligibility' not in result


def test_pdf_releases_each_page_before_reading_the_next_and_keeps_page_limit(monkeypatch):
    from contextlib import nullcontext
    from types import SimpleNamespace
    import document_analyzer
    import pdfplumber

    closed = []

    class Page:
        def __init__(self, index):
            self.index = index

        def extract_text(self):
            assert len(closed) == self.index
            return {0: '첫 장', 24: '마지막 장'}.get(self.index, '')

        def close(self):
            closed.append(self.index)

    pdf = SimpleNamespace(pages=[Page(i) for i in range(26)])
    monkeypatch.setattr(pdfplumber, 'open', lambda _: nullcontext(pdf))
    assert document_analyzer._extract_text_from_pdf('sample.pdf') == '첫 장\n마지막 장'
    assert closed == list(range(25))
