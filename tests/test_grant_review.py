"""실제 보류 자료를 축약한 표지·공고번호·참고문서 대조 시험."""
import pytest
import notice_audit as audit


def check(title, page, cover, *, filename="내려받기", site="중소벤처기업부", host="www.mss.go.kr"):
    row = dict(title=title, source_site=site, url=f'https://{host}/view', status="",
               announced_date="2026-01-02", deadline_date=None, extra_data=None)
    return audit.assess(row, dict(match=True, text=title+'\n'+page), cover, filename)


@pytest.mark.parametrize("name", ["긴급입찰공고 사유서.hwpx [84480 byte]",
                                  "상생결제제도 안내자료(공고문첨부).pdf",
                                  "[참고1] 사업 등록신청 관련 FAQv1.4.hwp"])
def test_skip_supplements(name):
    row = dict(title="산업단지 운영 입찰 공고")
    notice = ("b", "산업단지 운영 입찰 공고.hwpx")
    assert audit._document_choices(row, [("a", name), notice]) == [notice]
    assert not audit._document_choices(row, [("a", name)])


def test_serial_and_round_in_heading():
    title = '2026년 제4차 기술개발제품 시범구매 지원계획 공고'
    page = '공고번호\n2026-597\n신청기간\n~\n'
    doc = '중소벤처기업부 공고 제 2026–597호 2026년 기술개발제품 시범구매 지원계획 (4차) 공고'
    assert not check(title, page*2, doc)['file_error']
    for bad in (doc.replace('4차','5차'), doc.replace('제품','품목'), doc.replace('597','598'),
                doc.replace('중소벤처기업부','산업통상부')):
        assert check(title, page, bad)['file_error']
    assert check(title, page+page.replace('597','596'), doc)['file_error']
    assert check(title, page, doc, host='other.test')['file_error']


def test_conflict_is_not_a_recovery():
    title = 'AI 응용제품 신속 상용화 참여기업 모집 공고(~4.24.)'
    site = '한국보건산업진흥원'
    page = f'{site} 공고 제2026-85호'
    doc = f'[{site}] 공고 제2026-86호 AI 응용제품 신속 상용화 참여기업 모집 공고'
    r = check(title,page,doc,site=site,host='www.khidi.or.kr',filename='공고문.hwp')
    assert r['conflicts']['number'][:2] == ['2026-85','2026-86']
    assert 'deadline' not in r


def test_funding_title_date_must_match():
    title = '2026년 투자유치 기술설명회 「신규사업」 창업기업 모집 공고(~4/24, 금)'
    site = '한국보건산업진흥원'
    page = f'{site} 공고 제 2026-105호'
    doc = f'{page} 2026년 투자유치 기술설명회(신규사업) 창업기업 모집공고\n접수기간 : 2026.4.1. ~ 2026.4.24. 17:00'
    def run(d):
        return check(title, page, d, site=site, host='www.khidi.or.kr',filename='공고문.hwp')
    assert run(doc).get('deadline') == '2026-04-24 17:00:00'
    assert run(doc.replace('4.24','4.25'))['file_error']



@pytest.mark.parametrize("suffix",["(취소)", "(제2차)", " 정정 공고", "(변경)", " 연장", "(추가 모집)"])
def test_cover_has_later_version(suffix):
    title = '소기업 해외진출 지원사업 모집 공고'
    page = '공고번호\n2026-234\n신청기간\n~\n'
    doc = f'중소벤처기업부 공고 제2026-234호 {title}{suffix}\n접수기간 2026.12.01 ~ 2026.12.24 18:00'
    result = check(title,page,doc)
    assert result['file_error'] and 'deadline' not in result


def test_revised_notice_cannot_fall_back_to_title_only():
    title = '소기업 해외진출 지원사업 모집 공고'
    page = '공고번호\n2026-234\n신청기간\n~\n'
    doc = f'중소벤처기업부 공고 제2026-234호 (수정공고){title}\n접수기간 2026.12.01 ~ 2026.12.24 18:00'
    result = check('(수정공고)'+title,page,doc,filename='공고.pdf')
    assert result['file_error'] and 'deadline' not in result
