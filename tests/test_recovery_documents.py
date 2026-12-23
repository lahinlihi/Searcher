"""보관된 원문에서 재현한 교차 첨부, 사전규격, 기관별 분리 번호 형식."""
import pytest

import notice_documents as nd


@pytest.mark.parametrize('label', ['자료(2026학년도).hwpx', '신청안내(2차).pdf', '공고문(재공고).hwp'])
def test_file_list_rejects_unlisted_document_not_display_count(label):
    page = '첨부파일\n설명서.hwp\n모집 공고문.hwpx\n(3회)\n목록'
    assert nd.document_mismatch('모집 공고', page, '모집 공고', label)
    assert not nd.document_mismatch('모집 공고', page, '모집 공고', '모집 공고문.hwpx ( 21회 )')
    assert not nd.document_mismatch('모집 공고', '모집 공고', '모집 공고', label)


def test_lone_board_serial_beats_subject_mentioned_in_a_different_document():
    name = '2027년도 제조혁신 지원사업 공고'
    page = f'{name}\n공고번호\n제2026-662호\n신청기간\n2026-12-11 ~ 2027-01-21'
    correct = f'[중소벤처기업부 공고 제2026-662호] {name}'
    wrong = f'[중소벤처기업부 공고 제2026-663호] 2027년 공정자동화 지원사업 공고 참고 {name}'
    assert nd.document_mismatch(name, page, wrong, '내려받기')
    assert nd.document_mismatch(name, page + '\n공고번호\n제2026-662호', wrong, '내려받기')
    assert not nd.document_mismatch(name, page, correct, '내려받기')
    assert not nd.document_mismatch(name, page, name + ' 참고 ' + wrong, '내려받기')


def test_unidentified_reissue_cannot_use_an_undated_original():
    page = '고시공고번호\n테스트군 공고 제2026-182호\n등록일\n2026-12-07'
    title = '2027년 학습센터 1분기 프로그램 모집 재공고'
    doc = '테스트 공고 2026-호 학습센터 1분기 프로그램 모집'
    assert nd.document_mismatch(title, page, doc, '학습센터 1분기 프로그램 모집 공고문.hwpx')
    assert not nd.document_mismatch(title, page, doc.replace('호 학습', '호 2027년 학습')+' 재공고', '학습센터 재공고문.hwpx')


def test_cover_without_agency_suffix_serial_or_program_year_cannot_identify_original():
    page = '고시공고번호\n테스트군 공고 제2026-1454호\n등록일\n2026-12-07'
    title = '2027년 학습센터 1분기 프로그램 모집 공고'
    label = title+'문.hwpx'
    doc = '테스트 공고 2026-호 학습센터 1분기 프로그램 모집'
    assert nd.document_mismatch(title, page, doc, label)
    assert not nd.document_mismatch(title, page, doc.replace('테스트', '테스트군'), label)
    assert not nd.document_mismatch(title, page, doc.replace('2026-호', '2026-1454호'), label)
    assert not nd.document_mismatch(title, page, doc.replace('호 학습', '호 2027년 학습'), label)


@pytest.mark.parametrize('round_name', ['공고', '재공고'])
def test_project_with_connector_requires_same_round_cost_place_and_receipt(round_name):
    job = '테스트동 10-25 외 1필지 근린생활시설 신축공사'
    role = '안전점검 수행기관 지정 '+round_name
    title = job+'에 대한 '+role
    label = 'hwpx파일 붙임1 '+role+'문（테스트동 10-25 외 1필지）.hwpx'
    page = (f'{title}\n담당부서\n건축과\n첨부파일\n{label}\n서울특별시 테스트구에서 "{job}"에 대한 안전점검 수행기관을 지정합니다.\n'
            '가. 공고기간(접수기간): 2026. 10. 21.(수) ~ 2026. 10. 27.(화)\n나. 안전점검 계상금액: 18,000,000원(VAT 별도)')
    doc = (f'서울특별시 테스트구 공고 제2026-1436호 “{job}” {role} 건설기술진흥법 제62조에 따라 '
           f'2026. 10. 21. 테스트구청장 1. 공고명: “{job}” {role} 2. 공고기간 : 2026.10.21.~2026.10.27. '
           '4. 안전점검 계상금액: 18,000,000원(VAT 별도) 가. 접수기간: 2026.10.21.~2026.10.27.')
    assert nd.match_document_number(None, page, doc, title=title, filename=label) is True
    for changed in (doc.replace('10-25', '10-26'), doc.replace('18,000', '22,000'), doc.replace('10.27.', '10.28.'),
                    doc.replace('테스트구청장', '다른구청장'), doc.replace(role, '안전점검 수행기관 지정 취소 공고')):
        assert nd.match_document_number(None, page, changed, title=title, filename=label) is not True
    assert nd.match_document_number(None, page, doc, title=title, filename='제출서류.hwpx') is not True


def test_divided_number_with_date_signature_and_unique_project():
    name = '도로관리청이 아닌 자의 도로공사 시행허가 공고[하천 복구사업(구)교량]'
    label = '도로공사 시행 허가내용 공고문.hwpx'
    page = f'고시/공고 번호\n2026-1596\n구분\n공고\n제목\n{name}\n내 용\n{name}\n게재 일자\n2026-10-19\n첨부파일\n{label}'
    doc = ('◉경상남도 공고 제2026-1596호 도로공사 시행 허가내용 공고 「도로법」제36조에 따라 공고합니다. '
           '2026년 10월 19일 경상남도지사 도로의 종류 지방도 공사의 종류 하천 복구사업(구)교량 사업시행자 시험군수')
    assert nd.match_document_number(None, page, doc, title=name, filename=label) is True
    for changed in (doc.replace('1596', '1597'), doc.replace('10월', '11월'), doc.replace('경상남도지사', '강원도지사'),
                    doc.replace('교량', '교량2'), doc+' 경상남도 공고 제2026-999호'):
        assert nd.match_document_number(None, page, changed, title=name, filename=label) is not True


def test_divided_number_with_reproduced_registration_table():
    name = '통신사업 신규등록 공고(가상기업)'
    label = '공고문(가상기업).hwpx'
    table = '등록번호 상호 영업소소재지 등록일 000001 가상기업 경상남도 가상시 가상대로 11번길 2026.10.19.'
    page = f'고시/공고 번호\n2026-1612\n구분\n공고\n제목\n{name}\n내 용\n{table}\n게재 일자\n2026-10-19\n첨부파일\n{label}'
    doc = f'◉경상남도 공고 제2026-1612호 통신사업 등록 공고 등록사항을 다음과 같이 공고합니다. 2026년 10월 19일 경상남도지사 {table}'
    assert nd.match_document_number('2026-1612', page, doc, title=name, filename=label) is True
    for changed in (doc.replace('000001', '000002'), doc.replace('가상기업', '다른기업')):
        assert nd.match_document_number('2026-1612', page, changed, title=name, filename=label) is not True


def test_preliminary_request_for_proposals_requires_complete_subject_and_role():
    project = '운수종사자관리시스템 데이터 개방체계 구축'
    work = '위탁감리 및 개인정보영향평가'
    title = f'[사전규격공개] {project} {work}'
    label = f'{work} 제안요청서({project}).hwpx'.replace(' ', '_')
    page = (f'{title}\n{label}\n제안요청서 사전공개\n[사전규격공개 대상사업]\n'
            f'o 사 업 명 : {project} {work}\no 공개기간 : 2026년 8월 21일 ~ 8월 26일\n'
            '본 사전규격공개는 정식 공고가 아니므로 별도로 입찰공고를 확인하세요.')
    doc = f'2026년 공공데이터 활용사업 {work} 제안요청서 ({project}) 2026. 8. 과업 개요'
    assert nd.specification_matches(title, page, doc, label)
    assert not nd.specification_matches(title, page, doc.replace('영향평가', '컨설팅'), label)
    assert not nd.specification_matches(title, page, doc.replace('구축)', '구축 2차)'), label)
    assert not nd.specification_matches(title, page, doc, '신청서.hwpx')
    assert not nd.specification_matches(title.replace('사전규격공개', '입찰공고'), page, doc, label)
    assert not nd.specification_matches(title, page.replace('사 업 명', '참고자료'), doc, label)


def test_board_numbers_check_publication_source_for_split_number():
    page = '고시/공고 번호\n2026-1796\n구분\n공고\n제목\n외국인력 지원사업'
    other = '다른군 공고 제2027-1796호 외국인력 지원사업'
    assert nd.board_numbers(page, other, site='경상남도') is None
    assert not nd.document_mismatch('외국인력 지원사업', page, other, '다른군 공고문.hwpx')
    assert nd.board_numbers(page, other.replace('다른군', '경상남도'), site='경상남도') == ('2026-1796', '2027-1796')


@pytest.mark.parametrize(('suffix', 'form', 'end'), [
    ('사업', '위탁과제명', '과제관리실무자'), ('제공 사업', '사업명', '주관기관')])
def test_specification_named_field_allows_only_administrative_suffix(suffix, form, end):
    project = '디지털 기반 정보교류 체계 구축 연구'
    title = '[사전규격공개] ' + project + ' ' + suffix
    label = '연구용역 제안요청서.hwpx'
    page = f'{title}\n{label}\no 사업명 : {project}\no 공개기간: 2026년 8월 25일부터\n정식 공고가 아니므로 참고하세요'
    doc = f'위탁연구과제 제안요청서 {form} {project} {end} 정보원'
    assert nd.specification_matches(title, page, doc, label)
    assert not nd.specification_matches(title, page, doc.replace('체계', '지원'), label)
    assert not nd.specification_matches(title, page, doc.replace('연구 ', '연구 2차 '), label)


def test_missing_listing_number_requires_whole_original_including_issuer():
    title = '공유수면 사용 변경승인 고시[신청기업]'
    intro = '◉경상남도 고시 제2026-533호 공유수면 사용 변경허가 고시 '
    doc = intro + '「공유수면 관리 및 매립에 관한 법률」제8조에 따라 변경허가하였기에 이를 고시합니다. 2026년 11월 26일 경상남도지사 사업자명 신청기업 허가번호 제2026-18호'
    label = '고시문[신청기업].hwpx'
    page = f'고시/공고 번호\n2026-533\n구분\n고시\n제목\n{title}\n내 용\n{doc}\n게재 일자\n2026-11-26\n첨부파일\n{label}'
    assert nd.match_document_number(None, page, doc, title=title, filename=label) is True
    for altered in (doc.replace('533', '534'), doc.replace('18호', '19호'), doc.replace('기업', '기업2')):
        assert nd.match_document_number(None, page, altered, title=title, filename=label) is not True


def test_signed_contract_job_verifies_number_department_round_role_and_precise_deadline():
    title = '2027년 제1회 환경연구소 북부지소 기간제노동자(조리원) 채용 재공고'
    label = '경상남도 환경연구소 북부지소 기간제노동자 채용 계획 재공고(안).hwpx'
    period = '접수기간 : 2026. 12. 9.(수) ~ 12. 15.(화) 18:00'
    page = (f'고시/공고 번호\n2026-7\n구분\n공고\n담당부서\n환경연구소 북부지소\n제목\n{title}\n내 용\n'
            f'○ 채용분야 : 조리원\n○ 근무장소 : 경상남도 환경연구소 북부지소\n○ {period}\n게재 일자\n2026-12-02\n첨부파일\n{label}')
    doc = (f'경상남도 환경연구소 북부지소 공고 제2026-7호 2027년 제1회 경상남도 환경연구소 북부지소 기간제노동자 채용 공고 '
           f'2026년 12월 2일 경상남도 환경연구소 북부지소장 1. 채용분야 및 인원 근무기간 조리원 1명 2. {period}')
    assert nd.match_document_number(None, page, doc, title=title, filename=label) is True
    for altered in (doc.replace('1회', '2회'), doc.replace('조리원', '경비원'), doc.replace('북부', '서부'),
                    doc.replace('18:00', '19:00'), doc.replace('7호', '8호')):
        assert nd.match_document_number(None, page, altered, title=title, filename=label) is not True
