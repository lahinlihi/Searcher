"""공공조달 분류와 기관 분류의 출처를 잃지 않는지 검증한다."""
import pytest

from market.fields import classify


G2B = '나라장터 API (용역)'


def test_field_options_include_supported_labels_without_duplicates():
    from market.fields import FIELD_NAMES
    assert len(FIELD_NAMES) == len(set(FIELD_NAMES))
    assert {'미분류', '정보화·디지털', '창업·기업지원', '시설관리·청소', '폐기물·재활용'} <= set(FIELD_NAMES)


def test_official_overrides_agency_and_title_without_mutating_metadata():
    info = {
        'pubPrcrmntLrgClsfcNm': 'ICT 서비스 ',
        'pubPrcrmntMidClsfcNm': 'DB구축 및 자료입력',
        'pubPrcrmntClsfcNm': '데이터서비스',
        'category': '보건복지',
    }
    before = info.copy()
    result = classify(G2B, '의료기기 교육훈련 지원사업', info)
    assert result['field'] == '정보화·디지털'
    assert result['basis'] == 'official'
    assert result['original'] == 'ICT 서비스 → DB구축 및 자료입력 → 데이터서비스'
    assert result['evidence']
    assert before == info


@pytest.mark.parametrize(('large', 'field'), [
    ('기술용역', '기술용역'),
    ('ICT 서비스', '정보화·디지털'),
    ('시설물관리 및 청소서비스', '시설관리·청소'),
    ('폐기물 처리 및 재활용서비스', '폐기물·재활용'),
    ('행사관리 및 기타 사업 지원서비스  ', '행사·사업지원'),
    ('여행*숙박*음식*운송 및 보험서비스', '여행·숙박·음식·운송·보험'),
    ('교육 및 전문직종/기술서비스', '교육·전문서비스'),
    ('연구조사서비스', '연구·조사'),
    ('임대*위탁 및 수리서비스', '임대·위탁·수리'),
    ('매체제작, 디자인, 홍보/마케팅 서비스', '홍보·디자인·마케팅'),
    ('정보통신방송서비스', '통신·방송'),
])
def test_official_fields_cover_existing_large_categories(large, field):
    result = classify(G2B, '행정처분 공고', {'pubPrcrmntLrgClsfcNm': large})
    assert result['basis'] == 'official'
    assert result['field'] == field and result['original'] == large.strip()


@pytest.mark.parametrize('key', ['category', 'agency_category', '사업분야', 'categoryName'])
def test_agency_field_precedes_title_and_never_uses_official_label(key):
    result = classify('광진구', '방역 용역', {key: '정보화', 'pubPrcrmntLrgClsfcNm': '기술용역'})
    assert result['field'] == '정보화·디지털'
    assert result['original'] == '정보화' and result['basis'] == 'agency'


@pytest.mark.parametrize(('title', 'expected'), [
    ('경남 마산 디지털 통합관제센터 구축사업 공동참여기관 모집 공고', '정보화·디지털'),
    ('내수면관상어비즈니스센터 창업임대사무실 입주자(기업, 예비창업자) 모집 공고(3차)', '창업·기업지원'),
    ('청년창업이룸터 2인실 신규 입주자 모집', '창업·기업지원'),
    ('종합건설사업자 행정처분(영업정지) 공고', '행정·채용'),
    ('통합관제센터 운영 제안서 평가위원(후보자) 모집', '행정·채용'),
    ('벌말초 교사동 내진보강 건설재해예방 기술지도용역', '기술용역'),
    ('도시가스 공급선 신설공사 폐기물 운반·처리 용역', '폐기물·재활용'),
    ('2027년 위탁운영 수행기관 모집', '지원사업·참여기관 모집'),
    ('2027년도 방과후 학교 프로그램 위탁운영', '교육·전문서비스'),
    ('공공청사 청소용역', '시설관리·청소'),
    ('전산 시스템 구축', '정보화·디지털'),
    ('육아지원센터 신축공사', '건설·시설공사'),
    ('용역 견적제출 안내공고[대동화명대교 정밀안전점검용역]', '기술용역'),
])
def test_title_inference_supplies_explanation(title, expected):
    result = classify('지역기관', title, {'notice_number': '제2026-1호', 'category': '일반'})
    assert result['field'] == expected and result['basis'] == 'inferred'
    assert result['original'] == '' and result['evidence']


@pytest.mark.parametrize('metadata', [
    {}, None, [], {'agency': '한국전력공사', 'notice_number': '제 123호'},
    {'category': '일반공고'}, {'category': '기타'}, {'category': '입찰공고'},
    {'category': ['교육']}, {'category': {'key': '교육'}}, {'category': '2026-021'},
    {'pubPrcrmntLrgClsfcNm': '미상', 'pubPrcrmntClsfcNm': '데이터서비스'},
])
def test_no_category_without_evidence(metadata):
    result = classify('교육부', '2026년 제191호 공고', metadata)
    assert result['field'] == '미분류' and result['basis'] == 'unknown'
    assert result['original'] == ''
    assert set(result) == {'basis', 'original', 'evidence', 'field'}
    assert all(isinstance(s, str) for s in result.values())


@pytest.mark.parametrize('title', [
    None, '', '교육부', '한국전력공사', '정보통신산업진흥원', '[조달입찰공고] 2026-018호',
])
def test_agency_name_is_not_an_industry(title):
    assert classify(title or '서울시', title, {})['basis'] == 'unknown'


def test_invalid_large_value_falls_back_to_title():
    result = classify(G2B, '연구 용역', {'pubPrcrmntLrgClsfcNm': '   ', 'category': '공고'})
    assert result['field'] == '연구·조사' and result['basis'] == 'inferred'


@pytest.mark.parametrize('category', ['-', '공고', '미정', '해당 없음', '구분 없음', 'R26BK01891575'])
def test_unknown_official_value_does_not_create_an_official_field(category):
    assert classify(G2B, '수요조사', {'pubPrcrmntLrgClsfcNm': category})['basis'] == 'inferred'


def test_official_and_agency_fields_can_share_a_display_name():
    result = classify('업무기관', '진행 안내', {'category': 'ICT 서비스'})
    assert result['field'] == '정보화·디지털' and result['basis'] == 'agency'


def test_official_middle_category_can_be_other_when_large_is_known():
    result = classify(G2B, '기술지도용역', {
        'pubPrcrmntLrgClsfcNm': '기술용역', 'pubPrcrmntMidClsfcNm': '기타',
        'pubPrcrmntClsfcNm': '기타기술용역',
    })
    assert result['original'] == '기술용역 → 기타 → 기타기술용역'


@pytest.mark.parametrize(('biz_type', 'expected'), [('창업지원', '창업·기업지원'), ('기술지원', '산업·기술개발')])
def test_sme_business_type_is_provided_by_agency(biz_type, expected):
    result = classify('중소벤처 24', '디지털 전환 참여기업 모집', {'bizType': biz_type})
    assert result['field'] == expected and result['basis'] == 'agency'
    assert result['original'] == biz_type
    assert classify('중소벤처 24', '공고', {'bizType': '일반'})['basis'] == 'unknown'


@pytest.mark.parametrize(('title', 'expected'), [
    ('2027년도 LH 건설현장 안전컨설팅(서울강원권)', '기술용역'),
    ('2027년 창의발전소시스템 유지관리 및 운영(재공고)', '정보화·디지털'),
    ('건설업 등록말소 고시', '행정·채용'),
    ('서울 반려동물 테마파크 조성 기계공사', '건설·시설공사'),
    ('운영 지원 위원 공개모집 공고', '행정·채용'),
    ('공공도서관 민간위탁 수탁기관 모집', '지원사업·참여기관 모집'),
    ('2027년 대구 사회연대경제 기본계획 수립 용역 입찰 공고', '연구·조사'),
    ('2027년 부산광역시의회 SNS 운영 용역', '홍보·디자인·마케팅'),
    ('2027년 중랑구 소식지 제작 용역', '홍보·디자인·마케팅'),
    ('2027년 달성공원 동물사료 구입', '물품 구매'),
    ('포장도로 정비 공사', '건설·시설공사'),
    ('2027년 불용물품 매각', '매각·분양'),
])
def test_other_agency_samples(title, expected):
    assert classify('기관', title, {})['field'] == expected
