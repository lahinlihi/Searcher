"""공개 목록·공고문에서 가져온 날짜 형식을 축약한 오프라인 시험."""
from datetime import datetime
from io import BytesIO
from zipfile import ZipFile, ZIP_DEFLATED

import pytest

from notice_documents import attachment_text, extract_evidence


@pytest.mark.parametrize('text,expected', [
    ('신청기간 2026-12-11 09:00 ~ 2026-12-17 18:30:00', '2026-12-17 18:30:00'),
    ('접수기간 : 2026. 12. 14.(월) ~ 12. 18.(금) 09:00~18:00', '2026-12-18 18:00:00'),
    ('제안서 접수일 : 2026. 12. 22.(화) ※ 공고일 : 2026.12.11.', '2026-12-22 23:59:59'),
    ('견적서 접수개시일시: 2026.12.15. 10:00\n견적서 접수마감일시: 2026.12.21. 14:00', '2026-12-21 14:00:00'),
    ('1. 모집기간: 2026. 12. 10.(목) ~ 12. 18.(금) 17:00\n2. 평가일: 2027. 1. 5.', '2026-12-18 17:00:00'),
    ('모 집 기 간 : 2026. 12. 14.(월)~28일(월)', '2026-12-28 23:59:59'),
    ('접수기간: 2026. 12. 17.（목） ~ 2026. 12. 23.（수） 18:00까지', '2026-12-23 18:00:00'),
    ('제안서 제출기한 : 2026년 12월 18일(금) 오후 3시 30분까지', '2026-12-18 15:30:00'),
    ('신청기간 : 공고일로부터 ~ 2026. 12. 23.까지', '2026-12-23 23:59:59'),
    ('모집마감 : ~ 2026-12-30 (17시 마감)', '2026-12-30 17:00:00'),
    ('공고 및 접수기간 : 2026.12.14.(월)~2026.12.22.(화) (8일간)', '2026-12-22 23:59:59'),
    ('입찰서제출 전자입찰 2026/12/14 15:00:00 2026/12/22 10:00:00', '2026-12-22 10:00:00'),
    ('입찰서 제출기한 : 2026/12/21 09:00\n개찰일시: 2026/12/22 17:00', '2026-12-21 09:00:00'),
    ('신청기간 2026-12-10~2026-12-17\n신청마감 2026-12-17 16:30', '2026-12-17 16:30:00'),
    ("원서접수 기간: ’26. 12. 14. ~ ’27. 1. 8.", '2027-01-08 23:59:59'),
])
def test_confirmed_deadline(text, expected):
    d = extract_evidence(text, datetime(2026, 12, 10, 13, 30))
    assert d['deadline'] == datetime.fromisoformat(expected)
    assert d['date_only'] == expected.endswith('23:59:59')
    assert 8 <= len(d['deadline_evidence']) <= 180


@pytest.mark.parametrize('text', [
    '이의신청기간 : 2026.12.15~2027.01.23',
    '이의 신청 접수기간 : 2026.12.14~2026.12.31',
    '의견 제출기한 : 2026.12.23.',
    '공람기간 : 2026.12.12.~2027.1.10.',
    '상담신청기간 2026-12-10 ~ 2026-12-30',
    '입찰참가자격등록 마감일 2026/12/17 18:00:00',
    '입찰참가신청서 제출기간 2026/12/15~2026/12/18',
    '사업기간 2026.12.12. ~ 2027.12.30. / 개찰일 2026.12.14.',
    '접수시작일 2026.12.21.',
    '신청기간 2026-12-20 ~ 예산 소진 시까지',
    '모집기간 2026.12.14.(월)부터 모집 완료시까지',
    '신청기간 2026. 12. 14.',
    '공고기간 2026-12-10 ~ 2026-12-25',
    '신청기간 2026-12-10 ~ 2026-13-01',
    '신청기간 2026-12-10 ~ 2026-12-01',
    '접수마감 2026.12.29 28:72',
    '접수마감 2026. 12. 10.',
    '접수마감 2026.12.30. 18:00 / 신청마감 2026.12.30. 14:00',
    '1차 신청마감 2026-12-18, 2차 신청마감 2027-01-18',
    '제안서 제출마감 2026-12-18 17시 (예정)',
    '등록일 2026.12.11. 게재기간 2026.12.12.~2027.01.10.',
    '접수기간 2026-12-12 ~ 2026-12-19\n모집기간 2026-12-12 ~ 2026-12-21',
])
def test_not_an_unambiguous_application_deadline(text):
    assert 'deadline' not in extract_evidence(text, datetime(2026, 12, 11))


@pytest.mark.parametrize('text,amount', [
    ('사업비 : 금 123,000,000원(부가세 포함)', 123_000_000),
    ('사 업 예 산 : 120,300천원', 120_300_000),
    ('용역금액: 1.5억원', 150_000_000),
    ('기초금액 4,500만원', 45_000_000),
    ('총사업비: 620백만원', 620_000_000),
])
def test_budget(text, amount):
    d = extract_evidence(text)
    assert d['budget'] == amount and d['budget_evidence']


def test_no_guessing_partial_or_conflicting_budgets():
    for text in ('입찰보증금: 500,000원', '사업비: 20,00원', '사업예산: 0원',
                 '총사업비 1억원\n사업예산 2억원', '지원금액: 1인당 30만원', '참가비 300,000원'):
        assert 'budget' not in extract_evidence(text)


def test_eligibility_is_scoped_and_must_be_concrete():
    d = extract_evidence('입찰참가자격 : 서울 소재 중소기업 및 사회적기업\n문의처: 010-0000-0000')
    assert '서울 소재 중소기업' in d['eligibility'] and '010' not in d['eligibility']
    assert 'eligibility' not in extract_evidence('신청자격: 붙임 공고문 참조')


def hwpx(data):
    content = BytesIO()
    with ZipFile(content, mode='w', compression=ZIP_DEFLATED) as z:
        z.writestr('Contents/section0.xml', data.encode('utf8'))
    return content.getvalue()


def test_real_hwpx_bytes_are_local_and_parseable():
    content = hwpx('<hs:sec><hp:p><hp:t>신청마감 2026-12-21 11:00</hp:t></hp:p></hs:sec>')
    assert extract_evidence(attachment_text(content))['deadline'] == datetime(2026,12,21,11)


def test_unsupported_or_oversized_files_are_not_read():
    for data in (b'', b'<html>error</html>', b'PK\x03\x04', b'%PDF-corrupt',
                 hwpx('too much' * 100_000), b'%PDF-1.7\n' + b'\0' * (9 << 20)):
        assert attachment_text(data) == ''


def test_application_period_demands_intro_when_label_is_missing():
    intro = '지정 기관선정을 위한 제안서 접수를 안내하오니 기한 내 제출하여 주시기 바랍니다.\n'
    schedule = '1. 기간 : 2026. 12. 14.(월) 09:00 ~ 12. 18.(금) 18:00'
    assert extract_evidence(intro + schedule)['deadline'] == datetime(2026, 12, 18, 18)
    assert 'deadline' not in extract_evidence('제안서 접수를 안내합니다. 용역개요\n' + schedule)
    assert 'deadline' not in extract_evidence('계약기간\n' + schedule)


def test_application_information_is_distinct_from_other_metadata():
    text = '신청대상 : 기업회원 작성일 : 2026-12-10 조회수 : 316\n자격요건\n• 인증을 받은 벤처기업\n'
    assert extract_evidence(text)['eligibility'].endswith('인증을 받은 벤처기업')


def test_multiple_open_ended_or_conditional_dates_require_review():
    ambiguous = '접수기간/상태 2026-12-07(월) 09:00 ~ 2027-01-31(일) 18:00 [접수중]\n모집기간 : 2026년 12월 7일(월) ~ 모집 완료 시까지 상시 모집'
    assert 'deadline' not in extract_evidence(ambiguous)



def test_winner_followup_does_not_override_bid_deadline():
    text = ('입찰서 접수 및 보증금 납부기간 : 2026. 12. 10.(목) 16:00 〜 12. 17.(목) 18:00\n'
            '개찰일시 : 2026. 12. 18.(금) 10:00\n'
            '낙찰자 신청기한 : 2026. 12. 28.(월)')
    assert extract_evidence(text)['deadline'] == datetime(2026, 12, 17, 18)
    assert 'deadline' not in extract_evidence(text.splitlines()[-1])


@pytest.mark.parametrize('text,hour', [
    ('모집기간 : ~ 2026. 12. 16. ( 수 ) 17:00 까지', 17),
    ('접수: 2026.12.10.(목) ~ 2026.12.16.(수), 16시까지', 16),
    ('접수기간 : 2026. 12. 10.(목) ~ 12. 16.(수) [09:00 ~ 18:00]', 18),
])
def test_target_hour_after_delimiter(text, hour):
    assert extract_evidence(text)['deadline'] == datetime(2026, 12, 16, hour)


def test_related_project_budget_or_other_submissions_not_inferred():
    for title in ('동의서 제출기간', '보증금 제출기한', '결과보고서 제출기간', '의견을 제출기한'):
        assert 'deadline' not in extract_evidence(title + ' : 2026.12.13 ~ 2026.12.19')
    for title in ('전년도 사업예산', '작년 사업비', '보조사업비', '자부담 사업비'):
        assert 'budget' not in extract_evidence(title + ' : 1억원')



def test_bullet_on_next_line_is_not_a_date_separator():
    text = '접수기한\n: 2026. 12. 23.(\n수\n) 18:00\n-\n제출방법\n:\n이메일 제출'
    assert extract_evidence(text)['deadline'] == datetime(2026, 12, 23, 18)



def test_ambiguous_and_unspecified_are_different():
    from notice_documents import deadline_ambiguous
    assert not deadline_ambiguous('')
    assert not deadline_ambiguous('사업기간 2026-12-01 ~ 2026-12-11')
    assert not deadline_ambiguous('신청마감 2026-12-20\n신청기한 : 2026.12.20 17:00')
    assert deadline_ambiguous('신청기간: 2026-12-10 ~ 예산 소진 시까지')
    assert deadline_ambiguous('신청마감 2026-12-20 18:00\n신청기한 : 2026.12.20 17:00')
    assert deadline_ambiguous('1차 신청마감 2026-12-18, 2차 신청마감 2027-01-18')


def test_unit_cost_is_not_a_total_and_adjacent_totals_are_uncertain():
    assert 'budget' not in extract_evidence('기초금액 : 금1,550원/kg *처리예정수량 12톤')
    assert 'budget' not in extract_evidence('기초금액 : 금7,065,915원(품목별 단가 합계, 부가가치세 포함)')
    assert 'budget' not in extract_evidence('예산 800,000천원 (운영비 600,000, 시설구축비 200,000) 900,000천원')
    t = '기초금액 금130,000원/톤 사업금액 금1,024,010,000원(부가세포함)'
    assert extract_evidence(t)['budget'] == 1_024_010_000


def test_joint_bid_steps_and_misaligned_pdf_labels():
    assert 'deadline' not in extract_evidence('공동수급협정서 제출기간 : 2026. 12. 17.(목) 18:00까지')
    t = '입찰서 제출 및 보증금 납부일시 : 2026. 12. 14.(월) 10:00 ~ 2026. 12. 21.(월)10:00'
    assert extract_evidence(t)['deadline'] == datetime(2026, 12, 21, 10)
    for bad in ('사. 전문공사 면허별 구성비율(기초금액+도급자설치관급자재)', '(추정금액) 도급자설치 관급자설치', '1.4.1 자격사항'):
        assert 'eligibility' not in extract_evidence('참가자격\n' + bad)
    assert extract_evidence('신청자격: 창원시 주민 나. 신청접수 : 2026. 12. 14.')['eligibility'] == '창원시 주민'



@pytest.mark.parametrize('prefix', [
    '○ 투찰업체는 실적 확인 서류(용역이행실적증명서)를 제출 후 투찰하여 주시기 바랍니다. ○ ',
    '나. 공동수급표준협정서 제출 - ',
    '10. 낙찰자의 제출서류 및 제출기한 ① 영업배상책임보험증권 1부. 나. ',
    '제출자료 : 과업지시서 요건 증빙자료 일체 - ',
])
def test_generic_submission_deadline_excludes_other_required_documents(prefix):
    t = prefix + '제출기한: 2026.12.28. (월) 16:00까지'
    assert 'deadline' not in extract_evidence(t)


@pytest.mark.parametrize('bad', [
    '가. 모집인원: 4명',
    '※ 아래의 자격을 모두 갖춘 업체',
    '가. 아래 입찰 참가자격 조건을 모두 만족하는 자',
    '아래의 사항을 모두 만족하는 자 이어야 합니다.',
    '※ 아래요건은 입찰일(적격심사 대상자)까지 유지하여야 함',
    '※ 전산장애 발생 문제 등으로 개찰이 다소 늦어지거나 연기될 수 있습니다.',
    '◦ 전문건설사업자가 개찰 1순위인 경우 아래에 해당합니다',
    '다음 요건을 모두 충족하는 법인',
])
def test_eligibility_excludes_boilerplate_and_displaced_content(bad):
    assert 'eligibility' not in extract_evidence('참가자격\n' + bad)



def test_broken_columns_or_template_forms_are_not_requirements():
    text = ('4. 견적서 제출 참가자격\n(추정금액) 도급자설치 관급자설치\n'
            '자격이 있는 자가 4-다.항에 따라 입찰참가자격\n전원을 등록하여야 하고, 현재 1인만 등록된 경우에는')
    assert 'eligibility' not in extract_evidence(text)
    assert 'eligibility' not in extract_evidence('지원대상 : ○○○, 목표○○명/실적○○명)')
    assert 'eligibility' not in extract_evidence('참가자격 : 다음 각 호의 조건을 모두 충족하는 자')
    text = '임기 및 자격 요건\n가. 임기: 2026. 11. 1. ~ 2028. 2. 29.\n나. 자격 요건: 관내 학교에 재학 중인 학생'
    assert extract_evidence(text)['eligibility'] == '관내 학교에 재학 중인 학생'

@pytest.mark.parametrize('heading', ['가. 공통요건','❍ 채용자격기준','경상남도교육청 공고 제 2025 -113호','□ 공통사항'])
def test_eligibility_heading_only(heading):
    assert 'eligibility' not in extract_evidence('신청자격: ' + heading)


def test_official_bid_end_label_is_not_a_publication_date():
    info = extract_evidence('입찰종료일: 2026.12.21 16:00')
    assert info['deadline'] == datetime(2026, 12, 21, 16)
    for text in ('게시종료일: 2026.12.21', '변경 전 입찰종료일: 2026.12.21', '입찰종료일: 미정'):
        assert 'deadline' not in extract_evidence(text)

