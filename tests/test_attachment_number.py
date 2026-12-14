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
    assert 'deadline' not in result and result['file_error'] == '첨부와 공고명 대조 필요'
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
