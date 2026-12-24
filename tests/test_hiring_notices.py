"""기관의 직접 채용과 외부 업체가 수행할 채용 관련 사업을 구분한다."""
import pytest

from notice_kinds import classify_notice, is_staff_hiring


HIRING = [
    '○○ 기간제근로자 채용 재공고',
    '공무직 채용 공고',
    '2027년 보건소 기간제 근로자 채용',
    '공원관리 기간제 노동자 모집 공고',
    '문화재단 계약직 모집 재공고',
    '환경미화 공무직 공개모집',
    '도서관 무기계약직 채용 재공고',
    '수련관 무기계약직 추가 모집 공고',
    '시립박물관 임기제 모집 공고',
    '시간선택제 임기제공무원 채용시험 공고',
    '청소년재단 인턴 모집',
    '2027년도 동계 대학생 인턴 공개 모집 공고',
    '청년 인턴 채용 재공고',
    '강사 모집 공고',
    '주민자치센터 서양화 강사 모집 재공고',
    '평생학습관 프로그램 강사 (추가) 모집',
    '체육센터 시간강사 공개채용',
    '산림관리 근로자 추가 모집',
    '지역문화원 직원 공개 채용 공고',
    '관광공사 신규직원(경력직) 공개채용 재공고',
    '위탁운영센터 직원 채용',
    '채용지원센터 계약직 직원 모집',
    '채용시스템 운영 담당 기간제 근로자 채용 재공고',
    '환경연구소 기간제노동자(조리원) 채용 재공고',
    '복지관 기간제 근로자 면접시험 일정 안내',
    '공무직 근로자 채용 면접일 공고',
    '제2회 계약직 직원 서류전형 및 면접 계획',
    '구청 행정인턴 모집 면접 대상자 안내',
    '2027년 창원시 수산업경영인 사무장 채용 재공고',
    '2026년 창원시 공무직노동자 채용계획 재공고',
    '공무직 근로자 채용시험 공고',
    '환경미화원 채용계획 공고',
    '통학차량 운전원 채용 공고',
    '급식실 조리원 채용 재공고',
    '요양보호사 채용시험 시행계획',
    '복지관 사회복지사 채용공고',
    '보건소 간호사 채용 계획',
    '청소년 상담원 채용 시험',
    '정책연구원 채용 재공고',
    '연구직 채용계획',
    '일반 행정직 채용 공고',
    '시의회 전문위원 채용 시험 공고',
    '촉탁직 채용재공고',
    '청원경찰 채용계획 공고',
    '도서관 사서직 채용 공고',
    '수목원 관리원 채용시험',
    '회계사 채용 계획 재공고',
    '체육회 사무국장 채용공고',
    '위탁운영센터 센터장 채용 재공고',
    '채용시스템 담당 전산직 채용계획',
    '공무직 노동자 채용 시험 재공고',
    '청원 경찰 채용 재공고',
]
HIRING_RESULTS = [
    '기간제 노동자 서류 심사 합격자 및 면접일',
    '문화재단 직원 공개채용 서류전형 결과',
    '공무직 채용시험 최종 합격자 발표',
    '구립도서관 기간제근로자 서류심사 결과 및 면접 안내',
    '체험형 인턴 모집 서류전형 합격자 공고',
    '시청 어린이집 보육교직원(기간제) 공개채용 1차 서류전형 합격자 및 2차 면접 시험 공고',
]
OPPORTUNITIES = [
    '직원 채용 대행 용역',
    '채용대행 위탁',
    '채용솔루션 제공 및 운영',
    '채용 대행 용역 재공고',
    '채용박람회 운영 용역',
    '채용 신체검사 위탁',
    '신규직원 채용 위탁',
    '공무직 채용 업무 대행',
    '계약직 채용 면접시험 대행 용역',
    '직원 채용 공고 게시 대행 용역',
    '공무직 채용 서류전형 위탁',
    '무기계약직 공개채용 필기시험 용역',
    '기간제근로자 채용 온라인 시스템 구축',
    '시간선택제 임기제공무원 채용 대행 입찰',
    '인턴 채용 플랫폼 운영',
    '체험형 인턴 모집 대행',
    '문화예술 강사 모집 위탁',
    '직원 모집 온라인 접수 솔루션 제공',
    '근로자 채용 절차 개선 컨설팅',
    '재단 직원 공개채용 전형 컨설팅',
    '신입직원 채용 인적성검사 용역',
    '신규 직원 채용 합격자 통보 시스템 운영 용역',
    '계약직 직원 채용 면접장 임차 대행',
    '기간제 근로자 모집 시스템 구축 용역',
    '강사 모집 플랫폼 구축 및 운영',
    '청년 채용 장려금 지원사업 참여기업 모집공고',
    '신규직원 채용지원금 신청 공고',
    '직원 면접관 교육',
    '채용촉진 지원사업 사업수행기관 모집 공고',
    '직원 역량강화 교육 수강생 모집 공고',
    '경북 기업 & 근로자 모집 공고',
    '청년 인턴십 참여기업 모집',
    '직원 채용 대행',
    '채용박람회',
    '청년 채용 지원사업',
    '채용연계형 교육과정 운영 용역',
    '공무직노동자 채용시험 대행',
    '청원경찰 채용시험 위탁',
    '환경미화원 채용시험 출제 용역',
    '운전원 채용 공고 게시 솔루션 제공',
    '조리원 채용시험 관리 시스템 구축',
    '요양보호사 채용공고 플랫폼 운영',
    '사회복지사 채용계획 수립 컨설팅',
    '간호사 채용박람회',
    '상담원 채용 지원사업',
    '연구원 채용 장려금',
    '행정직 채용 공고 게시 대행',
    '전문위원 채용시험 서류심사 위탁 용역',
    '촉탁직 채용시험 전산시스템',
    '사무장 채용 재공고 게시 용역',
    '전산직 채용계획 컨설팅',
    '신입직원 채용박람회 운영',
    '직원 채용공고 등록 지원사업',
    '전문직 채용시험 지원사업',
    '연구직 채용계획 연계 장려금',
    '상담원 채용공고 연계 박람회',
]

INDIVIDUAL_CALLS = [
    '2027년 공공근로 참여자 모집 공고',
    '공공 근로 사업 근로자 모집',
    '공공근로 모집',
    '디딤돌일자리(복지센터 민원안내) 참여자 모집 공고',
    '디딤돌 일자리（도서관 자료실 지원）참여자 모집 재공고',
    '디딤돌일자리사업(청년센터 운영 지원) 참여자 추가 모집',
    '디딤돌일자리(도서관(센터) 운영) 참여자 모집',
    '「디딤돌일자리사업」(센터 지원) 참여자 모집',
    '노인일자리 사업 참여자 모집',
    '노인 일자리 모집 공고',
    '지역공동체 일자리사업 근로희망자 모집',
    '희망일자리 사업 참여자 모집',
    '대학생주말일자리사업 참여자 모집',
    '대학생 동계 방학 일자리 모집',
    '대학생 여름방학 행정 일자리 참여자 모집',
    '행정 인턴 참여자 공개 모집',
    '청년 아르바이트 모집',
    '외국인계절근로자 근로희망자 모집',
    '농촌 계절근로자 참여자 모집',
    '금천구 일자리위원회 위원 모집',
    '문화예술교육지원협의회 위원 공개모집',
    '위원 공모',
    '복지 지원 심의위원 위촉',
    '직원 채용 대행 용역 제안서 평가위원 모집',
    '제안서 평가위원(후보자) 공개 모집 공고',
    '제안서 평가위원 모집 공고(청소년센터 운영 용역)',
    '제안서 평가위원(후보자) 공개 모집 공고 [정보시스템 구축 용역]',
    '제안서 평가위원 모집 공고_노인일자리 운영 위탁',
    '교육 운영 위탁 제안서 평가위원 후보자 모집',
    '평가위원 모집',
    '자문위원 공개 공모',
    '별양동 제40통장 공개모집 재공고',
    '마을 이장 모집 공고',
    '제3반 반장 위촉',
    '주민자치위원 공개모집',
    '명예 식품위생 감시원 모집',
    '명예 구민 기자 공개 모집',
    '명예 관광 홍보대사 위촉',
    '시민 서포터즈 모집',
    '청년 기자단 공모',
    '행사 자원봉사자 공개모집',
    '해외 봉사단 모집',
]


@pytest.mark.parametrize('title', INDIVIDUAL_CALLS)
def test_recommendations_exclude_individual_applicants(title):
    assert is_staff_hiring(title, '일반')


@pytest.mark.parametrize('title,expected', [
    ('참여기업 모집', '지원사업 신청'),
    ('수행기관 모집', '사업운영'),
    ('운영기관 공모', '사업운영'),
    ('교육기관 모집', '기타'),
    ('입주기업 모집', '지원사업 신청'),
    ('협력업체 모집', '기타'),
    ('강사풀 등록', '교육운영'),
    ('전문가풀 등록', '기타'),
    ('공공근로 참여기업 모집', '지원사업 신청'),
    ('디딤돌일자리 수행기관 모집', '사업운영'),
    ('노인일자리 사업 운영기관 공모', '사업운영'),
    ('지역공동체일자리 교육기관 모집', '기타'),
    ('대학생 일자리 입주기업 모집', '지원사업 신청'),
    ('외국인계절근로자 협력업체 모집', '기타'),
    ('지원사업 참여자 모집', '지원사업 신청'),
    ('교육 프로그램 참여자 모집', '지원사업 신청'),
    ('무료교육 참여자 및 참여기업 모집', '지원사업 신청'),
    ('노인일자리 사업 운영 위탁', '사업운영'),
    ('서포터즈 운영 용역', '사업운영'),
    ('평가위원 후보자 관리시스템 구축', '콘텐츠개발'),
])
def test_application_and_delivery_types_unchanged(title, expected):
    import scoring

    assert not is_staff_hiring(title)
    assert scoring._detect_business_type(title)[0] == expected


@pytest.mark.parametrize('title', [
    '디딤돌일자리(공공시설 지원) 참여기업 모집',
    '디딤돌일자리(참여기업) 모집',
    '공공근로사업(수행기관) 모집 공고',
    '희망일자리(운영기관) 모집 공고',
    '계절근로자(협력업체) 모집',
    '공공근로 사업 참여자 모집 대행 용역',
    '대학생 일자리사업 참여자 모집 시스템 구축',
    '희망일자리 참여자 모집 홍보 위탁',
    '계절근로자 모집 대행업체 모집',
    '행정인턴 운영기관 모집',
    '아르바이트 참여기업 모집',
    '서포터즈 모집 및 운영 대행',
    '서포터즈 모집 및 운영',
    '평가위원 위촉식 행사 운영',
    '제안서 평가위원 모집 공고 게시 용역',
    '제안서 평가위원 모집 공고(긴급) 게시 대행 용역',
    '제안서 평가위원 모집 공고(게시 대행 용역)',
    '위원 공모 접수 플랫폼 구축',
    '위원 위촉 관리시스템 구축',
    '자원봉사자 모집 운영기관 공모',
    '기자단 모집 홍보 협력업체 모집',
    '명예 기자단 운영기관 공모',
    '일자리센터 상담 프로그램 참여자 모집',
    '대학생 지역기업탐방연계 일자리 참여자 모집',
    '전문가풀 참여자 모집',
    '일자리위원회 공모사업 수행기관 모집',
    '봉사단 활동 사진 공모전',
    '서포터즈 공모전 운영',
])
def test_recommendations_keep_organizers_and_other_applications(title):
    assert not is_staff_hiring(title)


def test_individual_call_is_still_searchable_under_its_original_kind(
        tenders_app, client, login, make_user, make_prefs, make_tender, add_mark):
    import missed_diagnosis

    user = make_user()
    login(user)
    make_prefs(user, interest=['일자리', '센터', '지원'])
    add_mark(user, '테스트기관', 'key')
    calls = [make_tender(title=title, source_site='지자체') for title in (
        '디딤돌일자리(센터 지원) 참여자 모집 공고', '일자리위원회 위원 모집',
        '센터 운영 용역 제안서 평가위원 모집')]
    provider = make_tender(title='노인일자리 사업 운영기관 공모', source_site='지자체')
    dashboard = client.get('/api/dashboard?limit=1').json
    assert dashboard['totals']['recent_tenders'] == 1
    assert [row['id'] for row in dashboard['recent_tenders']] == [provider.id]
    assert [row['id'] for row in client.get('/api/dashboard/key-agencies').json['items']] == [provider.id]
    rows = client.get('/api/tenders', query_string={'notice_kind': '모집·공모'}).json['tenders']
    assert {row['id'] for row in rows} == {provider.id, *(call.id for call in calls)}
    assert next(row for row in rows if row['id'] == calls[0].id)['business_type'] == '지원사업 신청'
    diagnosis = missed_diagnosis.diagnose(calls[0], user.id)
    assert diagnosis['verdict'] == '걸러짐' and any('개인 모집' in s for s in diagnosis['reasons'])


@pytest.mark.parametrize('title', HIRING)
def test_hiring_kind(title):
    assert classify_notice(title, '일반') == '채용'
    assert is_staff_hiring(title, '일반')


@pytest.mark.parametrize('title', HIRING_RESULTS)
def test_hiring_results_keep_result_kind(title):
    assert classify_notice(title, '일반') == '결과'


@pytest.mark.parametrize('title', OPPORTUNITIES)
def test_recruitment_services_and_programs_are_not_hiring(title):
    assert classify_notice(title, '일반') not in ('채용', '결과')
    assert not is_staff_hiring(title, '일반')


@pytest.mark.parametrize('title', [
    '전문위원 모집 공고', '간호사 채용 동향', '사무장 채용', '상담원 채용연계형 교육과정',
    '연구직 전환 지원', '청원경찰 면접 안내', '청년 채용공고', '전문위원 후보자 모집',
])
def test_role_suffix_alone_does_not_hide_notices(title):
    assert not is_staff_hiring(title)


def test_recommendations_filter_before_paging_but_search_keeps_hiring(
        tenders_app, client, login, make_user, make_prefs, make_tender, add_mark):
    user = make_user()
    login(user)
    make_prefs(user, interest=['채용', '모집', '면접', '서류'], budget_min=10_000_000)
    add_mark(user, '테스트기관', 'key')
    for title in HIRING + HIRING_RESULTS + OPPORTUNITIES:
        make_tender(title=title, source_site='지자체', estimated_price=None)

    def get(path, **args):
        response = client.get(path, query_string=args)
        assert response.status_code == 200, response.json
        return response.json

    first = get('/api/dashboard', fresh=1, limit=30)
    second = get('/api/dashboard', fresh=1, limit=30, offset=30)
    rows = first['recent_tenders'] + second['recent_tenders']
    assert {t['title'] for t in rows} == set(OPPORTUNITIES)
    assert first['totals']['recent_tenders'] == len(OPPORTUNITIES)
    assert first['has_more']['recent_tenders'] and not second['has_more']['recent_tenders']
    assert all(t['headline_price'] is None for t in rows)
    by_title = {t['title']: t for t in rows}
    assert by_title['채용박람회 운영 용역']['business_type'] == '행사운영'
    assert by_title['채용 신체검사 위탁']['notice_kind'] == '위탁'
    assert by_title['채용솔루션 제공 및 운영']['notice_kind'] == '입찰·용역'
    assert by_title['직원 채용 공고 게시 대행 용역']['score_matches'][0]['keyword'] == '채용'
    for page in (get('/api/dashboard', limit=100, ignore_budget=1)['recent_tenders'],
                 get('/api/dashboard/key-agencies', limit=100)['items']):
        assert {t['title'] for t in page} == set(OPPORTUNITIES)

    jobs = get('/api/tenders', notice_kind='채용', per_page=100)['tenders']
    assert {t['title'] for t in jobs} == set(HIRING)
    assert next(t for t in jobs if t['title'] == '강사 모집 공고')['business_type'] == '기타'
    results = get('/api/tenders', notice_kind='결과')['tenders']
    assert {t['title'] for t in results} == set(HIRING_RESULTS)
    found = get('/api/tenders', include_keywords='"공무직 채용 공고"')['tenders']
    assert [t['title'] for t in found] == ['공무직 채용 공고']


def test_outsourced_job_ad_explains_keyword_and_keeps_prequalification_exclusion():
    import scoring
    from database import Tender

    ad = Tender(title='직원 채용 공고 게시 대행 용역')
    assert not scoring.is_excluded(ad)
    assert [m['keyword'] for m in scoring.explain_keywords(ad, ['채용'])] == ['채용']
    ad.title += ' 입찰참가자격 사전심사'
    assert scoring.is_excluded(ad)


def test_hiring_uses_status_not_source_and_diagnosis_agrees(
        tenders_app, client, login, make_user, make_prefs, make_tender):
    import missed_diagnosis

    user = make_user()
    login(user)
    make_prefs(user, interest=['채용'])
    job = make_tender(title='기간제근로자 채용 재공고', status='재공고')
    service = make_tender(title='직원 채용 대행 용역')
    registered = make_tender(title='직원 채용 전형 통합 관리', status='등록공고')
    spec = make_tender(title='직원 채용 전형 통합 관리', status='사전규격')
    body = client.get('/api/dashboard?limit=1').json
    assert body['totals']['urgent_tenders'] == 2
    assert body['pre_tenders'][0]['id'] == spec.id
    assert registered.to_dict()['notice_kind'] == '입찰·용역'
    diagnosis = missed_diagnosis.diagnose(job, user.id)
    assert diagnosis['verdict'] == '걸러짐' and any('채용' in s for s in diagnosis['reasons'])
    assert missed_diagnosis.diagnose(service, user.id)['pool'] == 2
