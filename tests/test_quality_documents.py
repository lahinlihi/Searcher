"""실제 보류 양식의 공고 식별과 오인 방지 시험."""
from zipfile import ZipFile

import pytest

import notice_documents as nd


def test_hwpx_r_and_d_escapes_decoded_once(tmp_path):
    file = tmp_path / 'example.hwpx'
    with ZipFile(file, 'w') as archive:
        archive.writestr('Contents/section0.xml', '<text>한계돌파 R&amp;D 신규과제 공모 &amp;amp;</text>')
    assert nd.attachment_text(file.read_bytes()) == '한계돌파 R&D 신규과제 공모 &amp;'


def test_revised_grant_requires_same_cover_serial_signed_text_and_revised_file():
    name = '2026년 원료 수급 안정화 지원사업 공고(수정)'
    label = name.replace('공고', '모집 공고') + '.hwpx [125 KB]'
    intro = ('산업통상부 공고 제2026–382호 2026년 원료 수급 안정화 지원사업 공고 '
             '원료의 긴급 수입을 촉진하기 위한 「2026년 원료 수급 안정화 지원사업」을 아래와 같이 '
             '공고하오니 많은 참여 바랍니다. 2026. 5. 22 산업통상부장관')
    page = f'{name}\n공고번호\n2026-382\n등록일\n2026-05-22\n첨부파일\n{label}\n바로보기\n{intro}\n목록'
    doc = intro + ' 1. 사업개요'
    assert nd.match_document_number(None, page, doc, title=name, filename=label) is True
    for altered in (doc.replace('382', '381'), doc.replace('촉진', '지원'), doc.replace('장관', '차관')):
        assert nd.match_document_number(None, page, altered, title=name, filename=label) is not True
    assert nd.match_document_number(None, page.replace('2026-382', '2026-001'), doc, title=name, filename=label) is not True
    assert nd.match_document_number(None, page, doc, title=name, filename=label.replace('(수정)', '')) is not True


def test_institute_grant_requires_shared_intro_and_matching_deadline_weekday():
    name = '2026년 전문 투자기관 연계형 투자유치 지원사업 참여기업 모집 공고(~4.14(화))'
    label = name.partition('(~')[0]+'.hwpx(103.8KB) 내려받기'
    intro = ('한국보건산업진흥원 공고 제2026-083호 2026년도 「전문 투자기관 연계형 투자유치 지원사업」 '
             '지원기업 모집 공고 투자유치 활성화를 위한 「전문 투자기관 연계형 투자유치 지원사업」의 '
             '지원기업을 다음과 같이 모집 공고합니다.')
    page = f'{name}\n작성일\n2026-03-25\n첨부파일\n{label}\n{intro}'
    doc = intro + ' 2026년 3월 25일 한국보건산업진흥원장 접수기간 : 2026. 3. 25(수) ~ 2026. 4. 14.(화), 16:30'
    assert nd.match_document_number(None, page, doc, title=name, filename=label) is True
    for altered in (doc.replace('083', '084'), doc.replace('14.(화)', '15.(수)'), doc.replace('진흥원장', '담당자')):
        assert nd.match_document_number(None, page, altered, title=name, filename=label) is not True
    wrong = name.replace('(화)', '(수)')
    assert nd.match_document_number(None, page.replace(name, wrong), doc, title=wrong, filename=label) is not True


def test_numbered_round_requires_same_serial_turn_signed_intro_and_time():
    topic = '2026년 바이오헬스 특허 및 인허가 컨설팅 지원사업 창업기업 모집공고(1차)'
    title = topic+'(~4.15.(수))'
    label = '[2026-86]'+topic+'.pdf(497.68KB) 내려받기'
    intro = (topic.replace(' 및 ', '·')+' 우리 원에서는 바이오헬스 분야 창업기업의 기술경쟁력 강화 및 시장진출을 '
             '촉진하기 위하여 본 사업을 아래와 같이 모집 공고합니다. 2026년 3월 26일 한국보건산업진흥원장')
    schedule = '신청 및 접수 기간: 2026년 3월 26일(목) ~ 4월 15일(수), 11:00까지'
    page = f'{title}\n첨부파일\n{label}\n{intro}\n{schedule}'
    doc = f'한국보건산업진흥원 공고 제2026-086호\n{intro}\n{schedule}'
    assert nd.match_document_number(None, page, doc, title=title, filename=label) is True
    for altered in (doc.replace('086', '087'), doc.replace('1차', '2차'), doc.replace('11:00', '12:00'),
                    doc.replace('및 시장진출', '및 해외진출'), doc.replace('진흥원장', '이사장')):
        assert nd.match_document_number(None, page, altered, title=title, filename=label) is not True
    wrong = title.replace('15.', '22.')
    assert nd.match_document_number(None, page.replace(title, wrong), doc, title=wrong, filename=label) is not True


def test_local_supply_contract_checks_logo_heading_signature_and_exact_times():
    code = '서울특별시 서초구 공고 제2026-2450호'
    name = '2027년 서초구 어린이집 급식재료 안심구매(공동구매) 업체 모집 공고'
    label = '(공고문) 서초구 어린이집 급식재료 안심구매.hwpx'
    dates = '접수기간 : 2026. 12. 22.(화) ~ 2026. 12. 24.(목) 09:00 ~ 18:00 계약기간 : 2027. 2. 1. ~ 2028. 1. 31.'
    page = f'고시공고번호\n{code}\n제목\n{name}\n{dates}\n첨부파일\n{label}'
    doc = ('그림입니다. 원본 그림의 이름: 구청.bmp 원본 그림의 크기: 가로 546pixel, 세로 141pixel '
           '서초구 공고 제 2026 – 2450 호 서초구 어린이집 급식재료 안심구매에 따른 납품업체 모집 공고 '
           '2026년 12월 7일 서초구청장 1. 대상업체 ' + dates.replace('~ 2028', '∼ 2028'))
    assert nd.match_document_number(code, page, doc, title=name, filename=label) is True
    for altered in (doc.replace('2450', '2451'), doc.replace('18:00', '15:00'), doc.replace('2027.', '2026.'),
                    doc.replace('서초구청장', '송파구청장'), doc.replace('안심구매', '공동구매')):
        assert nd.match_document_number(code, page, altered, title=name, filename=label) is not True


def test_ward_agency_requires_full_name_number_job_and_matching_role():
    code = '제주시 구좌읍 공고 제2026-148호'
    name = '2027년 상반기 구좌읍 기간제근로자[상수도분야] 채용공고'
    label = '2027년 상반기 기간제근로자[상수도 분야] 채용 공고문(구좌읍).hwpx'
    page = (f'{name}\n고시공고번호\n{code}\n담당부서\n구좌읍\n첨부파일\n{label}\n'
            '접수기간: 2026. 12. 10. ~ 2026. 12. 17.')
    doc = ('구좌읍 공고 제2026-148호 2027년 상반기 기간제근로자 채용 공고 [상수도 분야] '
           '제주시 구좌읍에서 근무할 기간제근로자(상수도 분야) 채용계획을 공고합니다. 구좌읍장 '
           '접수기간: 2026. 12. 10. ~ 2026. 12. 17. 18:00')
    assert nd.match_document_number(code, page, doc, title=name, filename=label) is True
    for altered in (doc.replace('제주시', '서귀포시'), doc.replace('상수도', '하수도'), doc.replace('148', '149'),
                    doc.replace('17.', '18.'), doc.replace('구좌읍장', '서면장')):
        assert nd.match_document_number(code, page, altered, title=name, filename=label) is not True


def test_urgent_marker_requires_exact_bid_subject_budget_and_deadline():
    number = '화천군 공고 제2026-1604호'
    subject = '2027년 화천군 종량제봉투 판매 관리대행 용역'
    name = subject + ' 전자수의견적 제출안내'
    fields = (f'가. 입찰건명 : {subject}\n나. 용역기간 : 2027년\n라. 기초금액 : 금59,345,000원\n'
              '마. 입찰기간 : 2026. 12. 11.(금) 16:00 ~ 2026. 12. 17.(목) 16:00')
    page = f'고시공고번호\n{number}\n제목\n{name}\n{fields}'
    doc = f'용역 전자수의견적 제출안내(긴급) {number} {fields}'
    assert nd.match_document_number(number, page, doc, title=name) is True
    for changed in ('1604', '관리대행', '59,345', '17.(목) 16:00'):
        assert nd.match_document_number(number, page, doc.replace(changed, changed+'1'), title=name) is False
    assert nd.match_document_number(number, page.replace(name, ''), doc, title=name) is False


def test_dong_alias_must_match_department_full_title_and_serial():
    number = '서울특별시 영등포구 대림3동 공고 제2026-42호'
    name = '대림3동 자치회관 프로그램 강사 모집 공고'
    page = f'고시공고번호\n{number}\n제목\n{name}\n담당부서\n대림3동'
    doc = f'{number} {name} 『서울특별시 영등포구 조례』'.replace('3동', '제3동')
    assert nd.match_document_number(number, page, doc, title=name) is True
    for altered in (doc.replace('제3동', '제2동'), doc.replace('강사', '보조강사'),
                    doc.replace('42호', '43호'), doc + ' 서울특별시 영등포구 공고 제2026-43호'):
        assert nd.match_document_number(number, page, altered, title=name) is not True
    assert nd.match_document_number(number, page.replace('담당부서', '참고'), doc, title=name) is not True


def test_duplicated_full_notice_requires_matching_kind_number_and_complete_body():
    code = '2026-569'
    name = '공유수면 점용·사용 변경허가(기간연장) 고시(조선소, G3도크)'
    doc = ('◉경상남도 고시 제2026-569호 공유수면 점용·사용 변경허가(기간연장) 고시 '
           '「공유수면 관리 및 매립에 관한 법률」제8조제4항 규정에 따라 다음과 같이 공유수면 '
           '점용·사용 변경(기간연장) 허가를 하였기에 같은 법 제8조제6항에 따라 이를 고시합니다. '
           '2026년 12월 10일 경상남도지사 1. 승인번호 및 승인연월일 ○ 승인번호 제2026-9호 '
           '2. 점용 사용의 목적 ○ G3도크 선박계류 등')
    page = f'고시/공고 번호\n{code}\n구분\n고시\n제목\n{name}\n내 용\n{doc}\n게재 일자\n2026-12-10'
    assert nd.match_document_number(code, page, doc.replace('기간연장', '기 간연장'), title=name) is True
    assert nd.match_document_number(code, page, doc.replace('G3', 'G2'), title=name) is not True
    assert nd.match_document_number(code, page, doc[:-8], title=name) is not True
    assert nd.match_document_number(code, page.replace('구분\n고시', '구분\n공고'), doc, title=name) is not True
    assert nd.match_document_number('2026-570', page, doc, title=name) is not True
    footer = page.replace('\n게재 일자', '\n붙임 고시문 1부. 끝.\n게재 일자')
    assert nd.match_document_number(code, footer, doc, title=name) is True
    assert nd.match_document_number(code, page.replace(doc[:doc.index('「')], ''), doc, title=name) is True


def test_bracketed_issuer_still_rejects_wrong_number():
    code = '화천군 상하수도사업소 공고 제2026-20호'
    page = f'고시공고번호\n{code}\n등록일\n2026-12-09'
    doc = f'[{code} ] 「2027년 상반기 일자리」 참여자 모집 재공고'
    assert nd.match_document_number(code, page, doc) is True
    assert nd.match_document_number(code, page, doc.replace('20호', '19호')) is False
    assert nd.match_document_number(code, page, doc + ' 화천군 공고 제2026-21호') is False


def test_unnumbered_subproject_needs_matching_post_title_subproject_and_receipt():
    code = '화천군 공고 제2026-1585호'
    job = '화천군 실버복지센터 시설이용 보조'
    project = '2027년 상반기 화천형 행복일자리'
    title = f'{project}({job}) 참여자 모집공고'
    label = f'{project}사업 참여자 모집 공고({job}).hwpx'
    page = (f'고시공고번호\n{code}\n제목\n{title}\n담당부서\n복지정책과\n2. 세부사업명: {job}\n'
            f'5. 모집기간: 2026. 12. 9.(수) ~ 12. 15.(화)\n첨부파일\n{label}')
    doc = (f'「{project}」참여자 모집 공고 1. 사업명칭: {project}사업 2. 세부사업명: {job} '
           '3. 사업기간: 2027년 4. 모집기간: 2026. 12. 9.(수) ~ 12. 15.(화) 18:00까지')
    assert nd.match_document_number(code, page, doc, title=title[:-6]+'...', filename=label) is True
    for altered in (doc.replace('보조', '보조2'), doc.replace('2026.', '2027.'), doc.replace('상반기', '하반기'),
                    doc.replace('참여자 모집 공고', '참여자 모집 재공고'), '화천군 공고 제2026-200호 ' + doc):
        assert nd.match_document_number(code, page, altered, title=title, filename=label) is not True
    assert nd.match_document_number(code, page, doc, title=title, filename='공고문.hwpx') is not True


def test_interleaved_pdf_cover_requires_title_filename_and_same_time():
    name = '2026년 창업보육센터 졸업기업 육성 지원사업(전문가 자문 프로그램) 2차 참여기업 모집 공고'
    label = '붙임1. ' + name + ' 1부.pdf(271.0KB)'
    page = f'사업명\n{name}\n접수기간\n2026-12-11 ~ 2026-12-18 17시\n{label}'
    doc = ('(재)포항테크노파크 공고 제2026 - 293호\nⅡ 지원내용\n「2026년 창업보육센터 졸업기업 육성 지원사업\n'
           '□ 지원내용\n(전문가 자문 프로그램)」2차 참여기업 모집 공고\n신청기간 : 2026. 12. 11.(금) ~ 2026. 12. 18.(금) 17:00')
    assert nd.match_document_number(None, page, doc, title=name, filename=label) is True
    for changed in (doc.replace('2차', '1차'), doc.replace('17:00', '18:00'), doc.replace('2026년', '2025년')):
        assert nd.match_document_number(None, page, changed, title=name, filename=label) is not True
    assert nd.match_document_number(None, page, doc, title=name, filename='공고문.pdf') is not True


def test_ministry_notice_requires_same_numbered_intro_and_filename():
    title = '2026년 산업맞춤형 혁신바우처 지원사업 신규과제 모집공고'
    heading = title.replace('신규과제', '과제')
    label = '붙임1. ' + heading + '문.hwpx (파일크기: 171 KB )'
    doc = ('과학기술정보통신부 공고 제2026-0233호 ' + heading + ' (바우처 : AX 교육 및 실행계획 컨설팅) '
           '과학기술정보통신부와 정보통신산업진흥원은 국내 기업의 AX 역량 강화를 위해 「산업맞춤형 혁신바우처 지원사업」을 '
           '추진합니다. AX 맞춤형 교육·컨설팅 등을 희망하는 수요기업과 AX 전문 공급기관 간 컨소시엄을 다음과 같이 '
           '모집하오니 많은 신청 바랍니다. 2026년 2월 27일 과학기술정보통신부장관 정보통신산업진흥원장')
    page = f'사업공고\n{title}\n내용\n{doc}\n{label}'
    assert nd.match_document_number(None, page, doc, title=title, filename=label) is True
    for altered in (doc.replace('0233', '0234'), doc.replace('혁신바우처', '청년바우처'), doc[:100]):
        assert nd.match_document_number(None, page, altered, title=title, filename=label) is not True
    assert nd.match_document_number(None, page, doc, title=title, filename=heading+' 승인.pdf') is not True


@pytest.mark.parametrize('footer', ['도시주택과 가나 2026-12-08 16:36:25', '차량등록사업소 2026-12-11 15:17:31 (1/1)'])
def test_only_watermarks_are_not_pdf_body(monkeypatch, footer):
    pdf = b'%PDF-1.4\n%%EOF'
    monkeypatch.setattr(nd, '_run_reader', lambda *_: footer + '\n' + footer)
    assert nd.attachment_text(pdf) == ''
    monkeypatch.setattr(nd, '_run_reader', lambda *_: '접수기간\n' + footer)
    assert nd.attachment_text(pdf) == '접수기간\n' + footer
