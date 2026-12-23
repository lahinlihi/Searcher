"""중랑구의 번호가 비어 있는 창업지원센터 공고문과 전자민원 원문 대조."""
import json

import pytest

from notice_audit import assess
from notice_incubator import match_incubator


TITLE = '2027년 상반기 중랑창업지원센터 입주기업 모집 공고'
NUMBER = '서울특별시 중랑구 공고 제2026-1691호'
FILE = '입주기업 모집 공고문.hwpx'
ROW = dict(source_site='서울 중랑구', title=TITLE, status='일반', announced_date='2026-12-04',
           tender_number='FEED:jungnang_eminwon:123', deadline_date=None,
           url='https://eminwon.jungnang.go.kr/OfrAction.do?not_ancmt_mgt_no=123',
           extra_data=json.dumps({'notice_number': NUMBER}))
PAGE = f"""고시공고번호
{NUMBER}
등록일
2026-12-04
제목
{TITLE}
담당부서
기업지원과
가. 공 고 명 : 2027년 상반기 중랑창업지원센터 입주기업 모집
나. 모집규모 : 10개사(독립형(4인) 7개사, 공유형(1인) 3개사)
다. 공고기간 : 2026. 12. 4.(금) ~ 12. 18.(금) (15일간)
붙임 1. 중랑창업지원센터 입주기업 모집 공고 1부.
첨부파일 :
{FILE}
입주신청서 및 관련 서식.hwpx"""
DOC = ('서울특별시 중랑구 공고 제 호 중랑창업지원센터 신규 입주기업 모집 공고 '
       '중랑구에서 운영하는 중랑창업지원센터 입주자를 모집합니다. 2026년 12월 4일 중랑구청장 '
       '모집규모 : 10개사 [독립형 (4인) 7 개사, 공유형 (1인) 3개사] '
       '’27.2.1.부터 센터 입주 '
       '접수기간 : 2026. 12. 04.(금) ∼ 2026. 12. 18.(금) 18:00 접수 마감')


def test_signed_blank_cover_uses_timed_receipt_period_only():
    result = assess(ROW, dict(match=True, text=PAGE), DOC, FILE)
    assert result['incubator_verified']
    assert result.get('deadline') == '2026-12-18 18:00:00'
    assert result['deadline_source'] == '첨부 공고문'
    assert not result['date_only'] and not result['file_error']
    assert 'number' not in result['agreed']


@pytest.mark.parametrize('before,after', [
    ('제 호', '제2026-1692호'), ('제 호', '제 호 중랑구 공고 제2026-1692호'),
    ('중랑창업지원센터 신규', '다른창업지원센터 신규'), ('입주기업 모집 공고', '입주기업 모집 공고(수정)'),
    ('중랑구청장', '중구청장'), ('12월 4일', '12월 3일'),
    ('10개사', '11개사'), ('7 개사', '6 개사'), ('공유형', '독립형'),
    ('27.2.1.', '28.2.1.'), ('27.2.1.', '27.8.1.'),
    ('04.(금)', '03.(목)'), ('18.(금)', '17.(목)'), ('18:00', '25:00'),
    ('18:00', ''), ('접수 마감', '접수 마감. 신청기간 2026. 12. 19. 18:00'),
])
def test_cover_must_independently_confirm_each_detail(before, after):
    assert match_incubator(ROW, PAGE, DOC.replace(before, after), FILE) is None


@pytest.mark.parametrize('before,after', [
    ('1691', '1692'), ('등록일\n2026-12-04', '등록일\n2026-12-05'),
    ('공 고 명 : 2027년 상반기', '공 고 명 : 2027년 하반기'),
    ('10개사', '11개사'), ('공유형(1인)', '공유형(2인)'),
    ('4.(금)', '3.(목)'), ('18.(금)', '17.(목)'), ('18.(금)', '18.(금) 17:00'),
    (FILE, '변경 '+FILE), (FILE, FILE+'\n중랑구 공고 제2026-1692호'),
    (FILE, FILE+'\n중랑구 공고 제1692호'), (FILE, FILE+'\n공고번호 2026-1692'),
    (FILE, FILE+'\n접수 마감 2026.12.18. 17:00'),
])
def test_board_must_confirm_notice_and_file(before, after):
    assert match_incubator(ROW, PAGE.replace(before, after), DOC, FILE) is None


def test_match_is_limited_to_original_post_and_official_board():
    assert match_incubator(dict(ROW, source_site='중랑구'), PAGE, DOC, FILE) is True
    for changes in (dict(source_site='서울 중구'), dict(url='https://example.org/'),
                    dict(extra_data=None), dict(title=TITLE.replace('상반기', '하반기')),
                    dict(announced_date='2026-12-03'), dict(url=ROW['url']+'4')):
        assert match_incubator(dict(ROW, **changes), PAGE, DOC, FILE) is None
    assert match_incubator(ROW, PAGE, DOC, '입주신청서 및 관련 서식.hwpx') is None


def test_different_capacity_and_timed_deadline_can_also_agree():
    page = PAGE.replace('10개사', '9개사').replace('7개사', '6개사')
    doc = DOC.replace('10개사', '9개사').replace('7 개사', '6 개사').replace('18:00', '17:30')
    assert match_incubator(ROW, page, doc, FILE) is True
    assert match_incubator(ROW, page.replace('6개사', '5개사'), doc.replace('6 개사', '5 개사'), FILE) is None
