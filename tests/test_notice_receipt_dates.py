"""실제 접수일시 표기와 유사한 다른 절차를 구분한다. 외부 요청 없음."""
from datetime import datetime

import pytest

from notice_documents import review_evidence


@pytest.mark.parametrize('text, expected', [
    ('공모기간 : 2026. 12. 10.(목) ~ 15.(화) 18시', '2026-12-15 18:00:00'),
    ('접수기간: 2026. 12. 9.(수) ~ 17.(목) 다. 접수방법', '2026-12-17 23:59:59'),
    ('접수기간 : 2026.12.11.~12.17.\n4. 접수방법', '2026-12-17 23:59:59'),
    ('접수기간 : 2026. 12. 11. ~ 12. 17. 6. 접 수 처', '2026-12-17 23:59:59'),
    ('공고 및 신청기간\nㅇ 2026.12.9.(수)~2027.1.27.(수) 18:00시까지', '2027-01-27 18:00:00'),
    ('접수일시 : 2026. 12. 15.(화) 10:00~17:00', '2026-12-15 17:00:00'),
    ('접수기간 : 2026. 12. 17.(목) 09:00~18:00 [1일간]', '2026-12-17 18:00:00'),
    ('제안서 제출일시: 2026. 12. 15.(화) 10:00 ~ 17:00', '2026-12-15 17:00:00'),
    ('신청기간 : 2026. 12. 14.(월) ~ 16.(수) /3일간 09:00 ~ 16:00', '2026-12-16 16:00:00'),
    ('접수기간 : 2026. 12. 17.(목) ~ 12. 21.(월) / 3일간\n3. 제출방법', '2026-12-21 23:59:59'),
    ('접수일정: 2026. 12. 16.~12.18. 18:00까지 접수분에 한함', '2026-12-18 18:00:00'),
    ('접수(공고)기간 : 2026. 12. 8.(화) ~ 2026. 12. 16.(수) 09:00~18:00', '2026-12-16 18:00:00'),
    ('신청접수 ○ 기간 : 2026. 12. 9.(수) 09:00 ~ 2026. 12. 22.(화) 18:00', '2026-12-22 18:00:00'),
    ('다음과 같이 공개 모집합니다. 1. 기 간 : 2026년 12월 14일 ~ 2026년 12월 24일 '
     '09:00~18:00 (토,일, 공휴일 제외) 2. 접수장소 : 행정복지센터', '2026-12-24 18:00:00'),
    ('다음과 같이 공개 모집합니다. 1. 기 간 : 2026년 12월 11일 ~ 2026년 12월 21일'
     '(근무시간 중에 한정함) 2. 접수장소 : 행정복지센터', '2026-12-21 23:59:59'),
])
def test_explicit_receipt_windows(text, expected):
    result, ambiguous = review_evidence(text)
    assert not ambiguous and result['deadline'] == datetime.fromisoformat(expected)
    assert result['date_only'] is expected.endswith('23:59:59')
    assert '접수방법' not in result['deadline_evidence']


@pytest.mark.parametrize('text', [
    '신청기간 : 2026.12.17.(목) 09:00',
    '신청기간 : 2026.12.17.(목) 18:00~09:00',
    '접수일시 : 2026.12.17.(목) 09:00~09:00',
    '신청기간 : 2026.12.17.(목) 09:00~18:00 (선착순)',
    '신청기간 : 2026.12.17.(목) 09:00~18:00부터',
    '질의 접수일시 : 2026.12.17.(목) 09:00~18:00',
    '서면질의 답변서 □ 접수기간: 2026.12.17.(목) 10:00~16:00',
    '의견 접수기간 : 2026.12.17.(목) 09:00~18:00',
    '신청기간 : 2026. 12. 10.(목) ~ 15.(수) 18시',
    '신청기간 : 2026. 12. 10.(목) ~ 15. 일반조항',
    '신청기간 : 2026. 12. 14.(월) ~ 16.(수) /4일간 09:00 ~ 16:00',
    '공개 모집합니다. 1. 기 간 : 2026년 12월 14일 ~ 2026년 12월 24일 2. 근무장소',
    '근로기간 1. 기 간 : 2026년 12월 14일 ~ 2026년 12월 24일 2. 접수장소',
])
def test_not_an_application_deadline(text):
    assert 'deadline' not in review_evidence(text)[0]


def test_two_receipt_windows_are_not_one_deadline():
    text = ('1차 접수기간 : 2026.12.17.(목) 09:00~18:00\n'
            '2차 접수기간 : 2026.12.18.(금) 09:00~16:00')
    result, ambiguous = review_evidence(text)
    assert ambiguous and 'deadline' not in result


_HEADER = '입찰서 접수개시일 입찰서 접수마감 개찰일시 개찰장소 '
_TIMES = '2026. 12. 15.(화) 10:00 2026. 12. 18.(금) 10:00 2026. 12. 18.(금) 11:00'


@pytest.mark.parametrize('header', [
    _HEADER, '견적서 접수 개시일시 견적서 접수 마감일시 개찰일시 비 고 (개찰장소) ',
    '견적서접수개시 견적서접수마감 개찰일시 개찰장소 ',
])
def test_bid_table_separates_submission_deadline_from_opening(header):
    result, ambiguous = review_evidence((header + _TIMES).replace(' ', '\n'))
    assert not ambiguous and result['deadline'] == datetime(2026, 12, 18, 10)
    assert '개찰일시' in result['deadline_evidence']


@pytest.mark.parametrize('text', [
    _HEADER.replace('입찰서 접수마감', '견적서 접수마감') + _TIMES,
    _HEADER.replace('입찰서 접수마감 개찰일시', '개찰일시 입찰서 접수마감') + _TIMES,
    _HEADER + _TIMES.rsplit(' ', 1)[0],
    _HEADER + _TIMES.replace('11:00', '10:00'),
    _HEADER + _TIMES.replace('11:00', '09:00'),
    _HEADER + _TIMES.replace('15.(화)', '19.(토)'),
    _HEADER + _TIMES.replace('15.(화)', '15.(금)'),
    '변경 전 ' + _HEADER + _TIMES,
    '모의' + _HEADER + _TIMES,
    _HEADER + _TIMES + ' 2026. 12. 19.(토) 11:00',
])
def test_no_deduction_from_a_misaligned_or_inconsistent_table(text):
    assert 'deadline' not in review_evidence(text)[0]


@pytest.mark.parametrize('prefix', ['입찰기간', '입찰 기간'])
def test_bid_period_has_precise_times_before_the_opening(prefix):
    period = prefix + ': 2026. 12. 11.(금) 10:00 ~ 12. 16.(수) 10:00'
    opening = '\n마. 개찰일시 및 장소: 2026. 12. 16.(수) 11:00'
    assert review_evidence(period + opening)[0]['deadline'] == datetime(2026, 12, 16, 10)
    for wrong in ('재' + period, '모의' + period, '연습' + period, period.replace('10:00', '')):
        assert 'deadline' not in review_evidence(wrong + opening)[0]
    assert 'deadline' not in review_evidence(period + opening.replace('11:00', '10:00'))[0]


def test_title_date_suffix_matches_only_same_deadline_and_same_heading():
    from notice_audit import _related
    title = '2027년 국산의료기기 임상평가 지원사업 모집 공고(~27.01.27(수) 18:00)'
    doc = ('[공고 제2026-310호]\n국산의료기기 임상평가 지원 사업 모집 공고\n'
           '2027년 국산의료기기 임상평가 지원사업을 공모합니다.\n'
           '공고 및 신청기간\nㅇ 2026.12.9.(수)~2027.1.27.(수) 18:00시까지')
    assert _related(title, doc)
    for change in ('18:00', '국산의료기기', '(수)', '2027년'):
        assert not _related(title.replace(change, '변경'), doc)
    assert not _related(title.replace('18:00', '17:00'), doc)
    assert not _related(title.replace('(수)', '(목)'), doc)
    assert not _related(title, doc.replace('국산의료기기', '의료장비', 1))
    assert not _related(title, doc + '\n신청마감 2027.01.28. 18:00')


def test_notice_receipt_period_supplies_explicit_time_only():
    text = '공고(접수)기간 : 2026. 12. 11.(금) ~ 12. 21.(월) 18:00까지'
    assert review_evidence(text)[0]['deadline'] == datetime(2026, 12, 21, 18)
    assert 'deadline' not in review_evidence('이의신청 ' + text)[0]
    assert 'deadline' not in review_evidence(text.replace('(월)', '(화)'))[0]
