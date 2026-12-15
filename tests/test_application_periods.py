"""경상남도·화순군의 원문 발췌로 접수 마감과 부가 일정을 대조한다."""
from datetime import datetime

import pytest

from notice_audit import assess
from notice_documents import review_evidence


_TITLE = '2027년 지역산업맞춤형 일자리 지원사업 수행기관 모집 공고'
_PAGE = ('고시/공고 번호\n2026-1835\n구분\n공고\n제목\n' + _TITLE +
         '\n- 공모기간 : 2027. 11. 30.(월) ~ 12. 15.(화)'
         '\n- 접수기간 : 2026. 12. 7(월) ~ 12. 15.(화) 18:00까지')
_DOC = ('경상남도 공고 제2026-1835호 「지역산업맞춤형 일자리 지원사업」 수행기관 모집 공고 '
        '❍ 공모기간 : 2026. 11. 30.(월) ~ 2026. 12. 15.(화) (16일간) '
        '❍ 접수기간 : 2026. 12. 7.(월) ~ 12. 15.(화) , 18:00까지')


def _review(page=_PAGE, doc=_DOC):
    row = dict(title=_TITLE, source_site='경상남도', status='일반',
               announced_date='2026-11-30', deadline_date=None, extra_data='{}')
    return assess(row, dict(match=True, text=page), doc, _TITLE + '문.hwpx')


def test_agreed_receipt_deadline_survives_misdated_contest_period():
    result = _review()
    assert result.get('deadline') == '2026-12-15 18:00:00'
    assert not result['date_only'] and result['deadline_source'] == '본문'
    assert result['deadline_evidence'] == '접수기간 : 2026. 12. 7(월) ~ 12. 15.(화) 18:00'
    assert {'number', 'deadline'} <= set(result['agreed'])


@pytest.mark.parametrize('page, doc', [
    (_PAGE, ''),
    (_PAGE, _DOC.replace('1835', '1836')),
    (_PAGE, _DOC.split('❍ 접수기간')[0]),
    (_PAGE, _DOC.replace('접수기간', '공모기간')),
    (_PAGE, _DOC.replace('18:00', '17:00')),
    (_PAGE, _DOC.replace('7.(월)', '8.(화)')),
    (_PAGE, _DOC.replace('15.(화)', '16.(수)')),
    (_PAGE.replace('18:00', ''), _DOC),
    (_PAGE.replace('7(월)', '7(화)'), _DOC),
    (_PAGE.replace('15.(화)', '16.(수)', 1), _DOC),
    (_PAGE.replace('15.(화)', '15.(화) 17:00', 1), _DOC),
    (_PAGE + '\n접수마감 : 2026.12.15. 17:00', _DOC),
    (_PAGE + '\n신청기간 : 정원 마감 시까지', _DOC),
])
def test_unconfirmed_or_conflicting_period_is_not_resolved(page, doc):
    result = _review(page, doc)
    assert 'deadline' not in result and 'deadline' not in result.get('agreed', [])


_DAY = '접수기간 : 26. 12. 21.(월) ※ 평일 근무시간(9시 ~ 18시)에 한함, 18시 도착분까지 유효'


def test_one_day_receipt_uses_explicit_arrival_cutoff():
    result, ambiguous = review_evidence('3. 신청접수 ❍ ' + _DAY + ' ❍ 신청방법 : 이메일 또는 방문접수')
    assert not ambiguous and result.get('deadline') == datetime(2026, 12, 21, 18)
    assert not result['date_only'] and result['deadline_evidence'] == _DAY


@pytest.mark.parametrize('text', [
    _DAY.split(',')[0],
    _DAY.replace('18시 도착', '17시 도착'),
    _DAY.replace('9시', '19시'),
    _DAY.replace('21.(월)', '20.(일)'),
    _DAY.replace('(월)', '(화)'),
    '의견 ' + _DAY,
    '질의답변 □ ' + _DAY,
    _DAY + ' (선착순)',
    _DAY + '\n접수마감 : 2026.12.21. 17:00',
])
def test_office_hours_alone_or_mismatch_cannot_supply_deadline(text):
    assert 'deadline' not in review_evidence(text)[0]


def test_range_without_start_stays_date_only():
    assert review_evidence(_DAY.replace(': 26.', ': ~ 26.'))[0]['date_only']
