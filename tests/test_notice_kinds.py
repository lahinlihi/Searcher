"""공고 유형은 사업 분야·관심 설정·공고 상태를 바꾸지 않는 조회용 분류다."""
from datetime import datetime

import pytest


@pytest.mark.parametrize('title,status,expected', [
    ('2027년 병원형위센터 운영 수탁기관 공모', '일반', '위탁'),
    ('유아교육센터 운영 민간위탁 용역 입찰공고', '', '위탁'),
    ('구미시종합자원봉사센터 운영 민간위탁 수탁기관 선정 결과', '', '결과'),
    ('관세청 체납처분 위탁 통지서 반송분 공시송달 공고', '', '행정처분·통지'),
    ('주민등록 무단전출자 직권조치 결과 공고', '', '행정처분·통지'),
    ('병원형위센터 기간제근로자 채용', '일반', '채용'),
    ('위탁운영센터 직원 채용', '', '채용'),
    ('기간제근로자 채용시험 서류전형 합격자 발표', '', '결과'),
    ('직원 채용 대행 용역 입찰', '', '입찰·용역'),
    ('청년 채용 장려금 지원사업 참여기업 모집공고', '', '지원사업'),
    ('[취소공고 후 신규공고] 홍보영상 제작 용역 입찰공고', '', '입찰·용역'),
    ('[취소공고 후 신규공고] 홍보영상 제작 용역 제안서 평가 결과', '', '결과'),
    ('스마트공장 구축지원사업 선정결과 발표 및 추가 모집', '', '지원사업'),
    ('2027년 인터넷 불편광고 금지행위 모니터링 사업 수행기관 공모', '', '모집·공모'),
    ('고용지원센터 운영 용역 제안서 평가위원 모집', '', '모집·공모'),
    ('2027년 ICT 학점연계 인턴십', '기술지원', '지원사업'),
    ('2027년 교육 운영', '등록공고', '입찰·용역'),
    ('2026년 정신건강실태조사 결과 발표회', '등록공고', '입찰·용역'),
    ('수시모집 합격자 대상 안내 패키지 제작 및 배송 용역 계약', '사전규격', '입찰·용역'),
    ('합격자 발표 및 통합충원관리시스템 임차 용역', '재공고', '입찰·용역'),
    ('학생모집 합격자 통보시스템 관리 위탁 용역', '등록공고', '위탁'),
    ('결과발표회 개최 용역', '재공고', '입찰·용역'),
    ('정책연구 용역 우선협상대상자 선정을 위한 안내', '일반', '입찰·용역'),
    ('정책연구 용역 우선협상대상자 선정 공고', '일반', '결과'),
    ('[긴급] 사업수행능력평가서 제출 안내', '일반', '입찰·용역'),
    ('하수처리시설 증설사업 공법선정을 위한 기술제안서 제출', '일반', '입찰·용역'),
    ('영재교육원 신규강사 선발 계획', '일반', '채용'),
    ('현황조사 결과보고서 제작 용역', '', '입찰·용역'),
    ('결과를 활용한 인재육성', '일반', '기타'),
    ('교육생 모집', '결과공고', '결과'),
    ('', None, '기타'),
])
def test_kind(title, status, expected):
    from notice_kinds import classify_notice
    assert classify_notice(title, status) == expected


def test_kind_filtered_before_pagination_and_result_rules(tenders_app, client, login, make_user, make_tender):
    login(make_user())
    make_tender(title='지원사업 신청', deadline_date=None)
    first = make_tender(title='민간위탁 운영자 모집')
    make_tender(title='위탁관리 용역')
    make_tender(title='기간제근로자 채용')
    make_tender(title='입찰 낙찰 결과 공고', deadline_date=None)
    make_tender(title='용역 결과 발표', status='결과공고', deadline_date=datetime(2020,1,1))
    make_tender(title='공모 결과 안내', status='결과공고', bid_method='수의계약')
    make_tender(title='용역 심사 결과 공고', is_duplicate=True)
    make_tender(title='공모 선정 결과 발표')

    def get(**kw):
        r = client.get('/api/tenders', query_string=kw)
        assert r.status_code == 200, r.json
        return r.json

    assert get()['total'] == 3
    assert get(include_expired=1)['total'] == 4
    assert get(include_expired=1, show_result=1)['total'] == 7
    assert get(notice_kind='지원사업', unknown_deadline=1)['total'] == 1
    assert get(notice_kind='위탁', per_page=1, page=2)['pages'] == 2
    assert get(notice_kind='위탁', include_keywords='민간')['tenders'][0]['id'] == first.id
    assert first.to_dict()['notice_kind'] == '위탁' and first.status == '일반'
    assert get(notice_kind='결과')['total'] == 3
    assert get(notice_kind='결과', unknown_deadline=1)['total'] == 1
    assert get(notice_kind='결과', deadline_date_to='2021-01-01')['total'] == 1
    assert client.get('/api/tenders?notice_kind=invalid').status_code == 400


@pytest.mark.parametrize('format_name', ['csv','excel'])
def test_kinds_export(app, client, login, make_user, make_tender, format_name):
    from routes.data import bp
    app.register_blueprint(bp)
    login(make_user())
    make_tender(title='상반기 청년 예방교육 모집공고')
    make_tender(title='시설구축 대행 용역')
    make_tender(title='공유재산 정비 용역', bid_method='수의계약')
    r = client.get('/api/export/'+format_name, query_string={'notice_kind':'입찰·용역'})
    assert r.status_code == 200
    assert '시설구축' in r.text and '예방교육' not in r.text and '공유재산' not in r.text
