from database import UserPreference
from goods_rules import DEFAULT_RULES, title_subject
from notice_kinds import PROJECT_CALL, classify_notice, is_staff_hiring_service
from datetime import datetime, timedelta
from functools import lru_cache
import json
import re

# ── 임베딩 모델 (thread-safe lazy load) ─────────────────────────────────────
import threading as _threading
_embed_model = None
_embed_model_lock = _threading.Lock()
_embed_model_ready = False       # 로딩 완료 후 True — 폴백 판단에 사용
# 모델의 encode() 를 한 번에 한 스레드만 부르게 한다. waitress 는 여러 스레드로 요청을 처리하고,
# HuggingFace fast tokenizer 는 동시에 쓰면 'Already borrowed' 오류가 날 수 있다.
embed_encode_lock = _threading.Lock()
_profile_cache: dict = {}        # kw_hash → np.ndarray (사용자 프로필 벡터)


def _get_embed_model(block=False):
    """스레드 안전 lazy 로딩. 로딩 중이면 블록 없이 None 반환 → 폴백.
    block=True 면 다른 스레드의 로딩이 끝나기를 기다린다 (벡터 저장용). 로딩 실패 시 None."""
    global _embed_model, _embed_model_ready
    if _embed_model_ready:
        return _embed_model
    acquired = _embed_model_lock.acquire(blocking=block)
    if not acquired:
        return None   # 다른 스레드가 로딩 중 → 호출자가 폴백 처리
    try:
        if not _embed_model_ready:
            try:
                from sentence_transformers import SentenceTransformer
                print('[임베딩] 모델 로딩 중 (jhgan/ko-sroberta-multitask)...')
                _embed_model = SentenceTransformer('jhgan/ko-sroberta-multitask')
                _embed_model_ready = True
                print('[임베딩] 완료')
            except Exception as e:
                if not block:
                    raise          # 기존 호출자의 동작 그대로
                print(f'[임베딩] 모델 로딩 실패: {e}')
                return None
        return _embed_model
    finally:
        _embed_model_lock.release()


def _get_profile_vec(kws: list):
    """관심 키워드 → 프로필 벡터 (키워드 목록이 같으면 캐시 재사용)"""
    key = '\x00'.join(sorted(kws))
    if key not in _profile_cache:
        model = _get_embed_model()
        if model is None:
            return None
        with embed_encode_lock:
            _profile_cache[key] = model.encode(
                [' '.join(kws)], show_progress_bar=False
            )[0]
    return _profile_cache.get(key)


def compute_embed_sims(tenders, kws, ck=None):
    """
    tenders 리스트 제목을 배치 인코딩 → {tender.id: similarity(0~1)} 반환
    - 한 번의 model.encode() 호출로 전체 처리 (요청당 1회)
    - 핵심 키워드 포함 시 유사도 +0.10 보정
    - 모델 미준비 시 빈 dict 반환 → 규칙 점수만 사용
    """
    if not tenders or not kws:
        return {}
    from sklearn.metrics.pairwise import cosine_similarity as _cos
    import numpy as np

    model = _get_embed_model()
    if model is None:
        return {}   # 모델 로딩 중 또는 미준비 → 규칙 점수 폴백

    pv = _get_profile_vec(kws)
    titles = [t.title for t in tenders]
    with embed_encode_lock:
        title_vecs = model.encode(titles, batch_size=64, show_progress_bar=False)
    sims = _cos(title_vecs, [pv]).flatten()

    ck_lower = set(c.lower() for c in (ck or []))
    result = {}
    for tender, sim in zip(tenders, sims):
        s = float(sim)
        if ck_lower and any(c in tender.title.lower() for c in ck_lower):
            s = min(1.0, s + 0.10)
        result[tender.id] = s
    return result

# ── 채용/참여모집 제외 패턴 ──────────────────────────────────────────────────
# 이 패턴이 제목에 포함되면 우리가 수행할 용역이 아님 → 점수 0 처리
_EXCLUDE_PATTERNS = [
    # 채용 공고 — 우리가 수행할 용역이 아닌 인력 채용 공고
    '채용 공고', '채용공고', '채용 모집', '채용안내',
    # ※ '참여기업 모집', '참여업소 모집' 등은 제거
    #    → 콘텐츠 제작·교육 지원사업 등 정당한 용역 공고도 포함되므로
    #      '지원사업 신청' 유형(5점)으로 분류하여 점수로 판단
]

# ── 사업 유형 분류 (복합 키워드 기반, 높은 우선순위 순) ──────────────────────
# 단일 키워드 대신 의미 있는 복합 구문만 사용 → 오분류 방지
# (유형명, 점수, 복합_패턴_목록)
_BUSINESS_TYPE_CATEGORIES = [
    ('교육운영', 50, [
        # 교육/연수/훈련 + 운영/위탁/수탁 조합
        '교육 운영', '교육운영', '교육 위탁', '교육위탁',
        '연수 운영', '연수운영', '훈련 운영', '훈련운영',
        # 프로그램·과정 운영
        '교육프로그램', '교육 프로그램', '교육과정 운영',
        '강의 운영', '강좌 운영', '직무교육 운영', '직무 교육 운영',
        '아카데미 운영', '캠프 운영', '캠퍼스 운영',
        # 역량강화 운영
        '역량강화 프로그램', '역량강화교육', '역량강화 교육',
        '역량강화 사업', '역량강화사업', '역량강화 지원사업',
        # 교육 지원·수행 용역
        '교육 지원 용역', '교육지원 용역', '교육지원용역',
        '교육 용역', '교육용역', '연수 용역', '연수용역',
        '교육 수행', '훈련 수행', '연수 수행',
        '위탁교육', '교육 위탁운영',
        # 국외·해외 연수 운영
        '국외연수', '해외연수', '해외교육',
        # 교육 운영기관/수행기관 선정 (우리가 운영기관으로 참여하는 경우)
        '교육 운영기관', '교육 위탁기관', '교육 수행기관',
        '연수 기관 선정', '교육운영 위탁',
        # 평생학습·러닝 그라운드·학습공간 운영
        '평생학습 운영', '평생학습운영', '평생교육 운영', '평생교육운영',
        '평생학습',
        '러닝 그라운드', '러닝그라운드', '학습 공간 운영', '학습공간 운영',
        '학습센터 운영', '학습지원 운영',
        # 인력양성·인재육성 (기타채널: 과기정통부·NIA·정보통신산업진흥원 등)
        '인력양성', '인력 양성', '양성 교육', '교육 사업',
        '연수사업', '인력교류사업', '훈련사업',
        '인재양성', '인재 양성', '전문인력 양성',
        # 양성 운영 (창업가·전문가 등 대상 양성 과정 운영)
        '양성 운영', '양성운영', '양성 과정 운영', '양성과정 운영',
        # 강사·튜터 관련
        '강사 양성', '강사양성', '튜터 양성', '교강사',
        '강사 풀', '강사풀', '강사 Pool',
        # 교육 성과 행사 (발표대회·성과공유회 등 교육 프로그램 결과 행사)
        '성과공유회', '성과 공유회', '성과발표회', '성과 발표회',
        '발표대회 심사', '발표대회 운영', '진로연계교육',
        '교육 성과', '학습 성과 공유',
        # 교육 파트너(위탁기관/운영기관과 동일 개념, 표현만 다른 경우)
        '교육파트너', '교육 파트너', '교육파트너사', '교육 파트너사',
        '연수파트너', '연수 파트너', '훈련파트너', '훈련 파트너',
    ]),
    ('시설운영', 40, [
        # 센터/시설/공간 + 운영/위탁
        '센터 운영', '센터운영', '시설 운영', '시설운영',
        '공간 운영', '공간운영', '거점 운영', '거점운영',
        '시설물 관리', '시설물관리',
        '센터 위탁', '시설 위탁', '공간 위탁',
        '센터 수탁', '시설 수탁', '센터 위탁운영',
    ]),
    ('콘텐츠개발', 35, [
        # 콘텐츠/교재/커리큘럼 개발·제작 (콘텐츠/컨텐츠 두 표기 모두 지원)
        '콘텐츠 개발', '콘텐츠개발', '컨텐츠 개발', '컨텐츠개발',
        '교재 개발', '교재개발',
        '교육 콘텐츠', '교육콘텐츠', '교육 컨텐츠', '교육컨텐츠',
        '커리큘럼 개발', '커리큘럼개발',
        '교육과정 개발', '훈련과정 개발',
        '학습 콘텐츠', '학습콘텐츠', '학습 컨텐츠', '학습컨텐츠',
        '영상 제작', '영상제작',
        '강의 콘텐츠', '이러닝 콘텐츠', '온라인 콘텐츠',
        '강의 컨텐츠', '이러닝 컨텐츠', '온라인 컨텐츠',
        '교육자료 개발', '교육 자료 개발',
        '동영상 강의 제작',
        # 콘텐츠 제작지원 (기타채널: 한국콘텐츠진흥원·정보통신산업진흥원 등)
        '콘텐츠 제작', '콘텐츠제작', '콘텐츠 제작지원', '콘텐츠제작지원',
        '컨텐츠 제작', '컨텐츠제작', '컨텐츠 제작지원', '컨텐츠제작지원',
        '디지털콘텐츠', '디지털 콘텐츠', '디지털컨텐츠', '디지털 컨텐츠',
        '제작 지원사업', '제작지원사업',
        # 시스템·서비스 개발·구축 (SW/IT 분야 콘텐츠 유형)
        '시스템 개발', '시스템개발', '플랫폼 개발', '플랫폼개발',
        '서비스 개발', '서비스개발', '앱 개발', '앱개발',
        'SW 개발', '소프트웨어 개발',
        # IT 시스템·서비스 구축 (NIA·과기정통부·정보통신산업진흥원 스타일)
        '시스템 구축', '시스템구축', '플랫폼 구축', '플랫폼구축',
        '서비스 구축', '서비스개선', '서비스 개선', '서비스 확대',
        '데이터셋 구축', '데이터 구축', 'ISP 사업',
        '디지털 서비스', '디지털서비스',
    ]),
    ('행사운영', 30, [
        # 행사/이벤트 + 운영/개최/진행
        '행사 운영', '행사운영', '행사 기획', '행사기획',
        '행사 진행', '행사진행', '행사 개최', '행사개최', '행사 주관',
        # 행사 대행·위탁 (컨설팅·교육 등 내용과 무관하게 행사 수행 형태)
        '행사 대행', '행사대행', '행사 운영 대행', '행사 위탁',
        '이벤트 대행', '이벤트대행', '이벤트 운영',
        '박람회 운영', '박람회 개최',
        '포럼 운영', '포럼 개최',
        '세미나 운영', '세미나 개최',
        '설명회 운영', '설명회 개최',
        '발표회 운영', '컨퍼런스 운영', '컨퍼런스 개최',
        '심포지엄 운영', '심포지엄 개최',
        '워크숍 운영', '워크샵 운영',
        '토론회 운영', '토론회 개최',
        '경진대회 운영', '대회 운영', '대회 개최',
        # 스타트업·투자 관련 행사 (기타채널: 정보통신산업진흥원·콘텐츠진흥원 등)
        '쇼케이스 운영', '쇼케이스 개최', '쇼케이스 참가',
        '투자유치 쇼케이스', '투자 유치 행사', '비즈매칭',
        '데모데이 운영', '해커톤 운영', '해커톤 개최',
        '공모전 운영', '공모전 개최', '경연대회 운영',
        '피칭 행사', '피칭 대회',
        '페스티벌 운영', '페스티벌 개최',
        # 행사·이벤트 성격 운영 용역 (러닝 그라운드·축전·챌린지 등)
        '축전 운영', '페어 운영', '어워드 운영', '챌린지 운영',
        '랠리 운영', '마라톤 운영', '올림피아드 운영',
    ]),
    ('사업운영', 35, [
        # 수행기관·운영기관 선정/모집 (교육·행사·시설 특정이 아닌 일반 사업)
        '수행기관 선정', '수행기관 모집', '운영기관 선정', '운영기관 모집',
        '전담기관 선정', '전담기관 모집', '전담기관 운영',
        '사업단 운영', '사업단운영',
        '사업수행기관 선정', '주관기관 선정',
        # 총괄·지원기관 선정/모집 (우리가 총괄·지원 역할로 참여하는 사업)
        '총괄지원기관', '총괄운영기관', '총괄기관 선정', '총괄기관 모집',
        '지원기관 선정', '지원기관 모집',
        '수탁기관 선정', '수탁기관 모집',
        '위탁기관 선정', '위탁기관 모집',
        '운영단체 선정', '운영단체 모집',
        '수행단체 선정', '수행단체 모집',
        # 프로그램·서비스·프로젝트 운영 (일반)
        '프로그램 운영', '프로그램운영',
        '서비스 운영', '서비스운영',
        '플랫폼 운영', '플랫폼운영',
        '프로젝트 운영', '프로젝트운영',
        '홈페이지 운영', '시스템 운영위탁',
        # 사업 수탁·위탁 (교육·시설·행사 아닌 일반)
        '지원사업 운영', '사업 수탁', '사업수탁', '수탁사업',
        '사업 운영기관', '사업 운영 위탁',
        # 사업자 선정 (운영·수행 사업자 공모)
        '운영 사업자 선정', '수행 사업자 선정', '운영사업자 선정',
        # 거점·허브·센터 운영지원
        '허브 운영', '허브운영',
        '운영지원기관', '운영 지원 기관',
        # 사업지원단·추진단 운영
        '사업지원단', '추진단 운영', '사업 추진단',
        '운영 위탁', '위탁 운영', '사업 위탁', '프로그램 위탁',
    ]),
    ('지원사업 신청', 5, [
        # 교육생·수강생 모집 (우리가 수혜 대상인 경우)
        '교육생 모집', '수강생 모집', '훈련생 모집', '참가자 모집', '수강자 모집',
        # 기업·단체 지원/모집 공고 (우리가 수혜 대상인 경우)
        '지원기업 모집', '참여기업 모집', '신청기업 모집',
        '입주기업 모집', '입주기업 선정', '입주기업',
        '수혜기업', '지원대상 기업',
        # 바우처·보조금·지원금 신청
        '바우처 신청', '바우처 공고', '디지털바우처',
        '지원금 신청', '보조금 신청', '지원금 모집',
        # 창업·사업화 지원 신청
        '사업화 지원사업', '창업지원사업 신청',
        '스타트업 지원사업', '벤처 지원사업',
        '창업 보육', '입주 신청',
        # 투자·융자 신청
        '융자 신청', '정책자금 신청', '융자사업 신청',
        '투자 유치 지원사업',
        # 인증·포상 신청
        '우수기업 신청', '인증 신청 공고', '포상 신청',
    ]),
    ('컨설팅', 20, [
        # 복합 패턴 우선
        '컨설팅 용역', '컨설팅용역', '컨설팅 지원', '컨설팅지원',
        '자문 용역', '자문용역',
        '진단 컨설팅', '진단컨설팅',
        '멘토링 지원', '멘토링지원', '코칭 프로그램',
        # 단독 용어 (충분히 구체적)
        '컨설팅', '자문', '멘토링', '코칭',
    ]),
    ('연구용역', 10, [
        # 연구 관련 복합 패턴
        '연구용역', '연구 용역',
        '학술연구', '학술 연구',
        '조사연구', '조사 연구',
        '실태조사', '실태 조사',
        '타당성 조사', '타당성조사',
        '수요조사', '수요 조사',
        '기초연구', '정책연구', '기획연구',
        '학술 용역', '연구 보고서',
        # 연구개발·기술개발 과제 공모 (기타채널: 과기정통부·NIA 등)
        '연구개발사업', '연구개발 사업', '기술개발사업', '기술개발 사업',
        '원천기술개발', '원천기술 개발',
        '신규과제 공모', '신규 과제 공모', '과제 공모',
        '위탁연구', '위탁 연구',
        'R&D 사업', 'R&D사업',
        # 방안 수립·분석·평가 연구 (NIA 스타일)
        '방안 수립', '방안 연구', '방안수립',
        '연구 수행', '연구 추진',
        '분석 연구', '연구 분석',
        # 용역·실증·과제 사업 (NIA/과기정통부 공모 스타일)
        '용역사업', '용역 사업',
        '실증사업', '실증 사업', '개발·실증', '개발 실증',
        '신규 공모', '사업 공모', '사업 참여 공고',
        '과제 모집', '신규과제 모집',
        '장학금 사업',
    ]),
    ('유지관리', 10, [
        # 시스템·장비·시설 유지보수·유지관리 (교육기업 수행 범위 밖)
        '유지보수', '유지 보수', '유지관리', '유지 관리',
        '유지보수 용역', '유지관리 용역',
        '운영 유지보수', '운영유지보수',
        '유지보수·운영', '유지관리·운영',
        # 장비·설비·인프라 유지
        '장비 유지', '설비 유지', '장비유지보수',
        '통신망 유지', '네트워크 유지',
        '시스템 유지보수', '시스템유지보수',
        '서버 유지보수', '서버유지보수',
        # 시설물 관련 (유지보수 명시)
        '시설물 유지', '건물 유지보수',
        # 고도화·교체·구축 (단순 기술 사업)
        '고도화 사업', '노후 교체', '장비 교체',
        '통신서비스', '통신 서비스',
        '전산화 사업', '지하시설물',
    ]),
]

# ── 핵심 키워드 (2배 가중치) ─────────────────────────────────────────────────
# 등장만 해도 강한 관련성을 시사하는 키워드 → 일반 키워드(1배) 대비 2배
_CORE_KEYWORDS = {
    'AI', '인공지능',
}

# 한국 행정구역명 (점수 계산 시 제목에서 제거)
_KOREAN_LOCATIONS = sorted([
    '서울특별시', '부산광역시', '대구광역시', '인천광역시', '광주광역시',
    '대전광역시', '울산광역시', '세종특별자치시', '경기도', '강원특별자치도',
    '강원도', '충청북도', '충청남도', '전라북도', '전북특별자치도',
    '전라남도', '경상북도', '경상남도', '제주특별자치도', '제주도',
    '서울', '부산', '대구', '인천', '광주', '대전', '울산', '세종',
    '경기', '강원', '충북', '충남', '전북', '전남', '경북', '경남', '제주',
], key=len, reverse=True)

# 공휴일 데이터 (2026년 기준)
HOLIDAYS_2026 = [
    datetime(2026, 1, 1).date(),   # 신정
    datetime(2026, 1, 28).date(),  # 설날 연휴
    datetime(2026, 1, 29).date(),  # 설날
    datetime(2026, 1, 30).date(),  # 설날 연휴
    datetime(2026, 3, 1).date(),   # 삼일절
    datetime(2026, 4, 5).date(),   # 식목일
    datetime(2026, 5, 5).date(),   # 어린이날
    datetime(2026, 5, 24).date(),  # 부처님오신날
    datetime(2026, 6, 6).date(),   # 현충일
    datetime(2026, 8, 15).date(),  # 광복절
    datetime(2026, 9, 26).date(),  # 추석 연휴
    datetime(2026, 9, 27).date(),  # 추석
    datetime(2026, 9, 28).date(),  # 추석 연휴
    datetime(2026, 10, 3).date(),  # 개천절
    datetime(2026, 10, 9).date(),  # 한글날
    datetime(2026, 12, 25).date(),  # 크리스마스
]


def is_workday(date):
    """영업일인지 확인 (주말 및 공휴일 제외)"""
    if date.weekday() >= 5:  # 토요일(5), 일요일(6)
        return False
    if date.date() in HOLIDAYS_2026:
        return False
    return True


def get_last_workday(from_date=None):
    """
    마지막 영업일 가져오기
    from_date 기준으로 바로 이전 영업일을 반환
    """
    if from_date is None:
        from_date = datetime.now()

    # 전날부터 시작하여 영업일 찾기
    current = from_date - timedelta(days=1)

    # 최대 10일 전까지만 검색 (긴 연휴 대비)
    for _ in range(10):
        if is_workday(current):
            return current.replace(hour=0, minute=0, second=0, microsecond=0)
        current -= timedelta(days=1)

    # 찾지 못한 경우 7일 전 반환 (fallback)
    return (
        from_date -
        timedelta(
            days=7)).replace(
        hour=0,
        minute=0,
        second=0,
        microsecond=0)


# 관심 키워드 로드 함수
def _get_user_pref(user_id):
    """user_id에 해당하는 UserPreference 반환. 없으면 None 반환"""
    if user_id is None:
        return None
    return UserPreference.query.filter_by(user_id=user_id).first()


def load_user_prefs(user_id=None):
    """개인 설정이 없을 때만 최초 회사의 기존 설정 상속 여부를 확인한다.

    Returns:
        dict with keys: interest_keywords, exclude_keywords, budget_range,
                        type_weights, pref (raw UserPreference object or None)
    """
    pref = _get_user_pref(user_id) if user_id is not None else None

    if pref:
        return {
            'interest_keywords': pref.get_interest_keywords(),
            'exclude_keywords': pref.get_exclude_keywords(),
            'budget_range': pref.get_budget_range(),
            'type_weights': pref.get_type_weights(),
            'core_keywords': pref.get_core_keywords(),
            'pref': pref,
        }

    from access import sharing_scope
    empty = dict(interest_keywords=[], exclude_keywords=[], budget_range={},
                 type_weights={}, core_keywords=[], pref=None)
    if not sharing_scope(user_id).legacy_owner:
        return empty

    # 이관 전 또는 최초 회사에 한해서만 파일을 읽는다.
    try:
        with open('data/settings.json', 'r', encoding='utf-8') as f:
            settings = json.load(f)
            up = settings.get('user_preferences', {})
            raw = up.get('interest_keywords', [])
            keywords = []
            for item in raw:
                for kw in str(item).split(','):
                    kw = kw.strip()
                    if kw:
                        keywords.append(kw)
            return {
                'interest_keywords': keywords,
                'exclude_keywords': up.get('exclude_keywords', []),
                'budget_range': up.get('budget_range', {}),
                'type_weights': {},
                'core_keywords': [],
                'pref': None,
            }
    except BaseException:
        return empty


def load_interest_keywords(user_id=None):
    """사용자별 관심 키워드 로드 (단일 조회 helper 사용)"""
    return load_user_prefs(user_id)['interest_keywords']


def load_exclude_keywords(user_id=None):
    """사용자별 제외 키워드 로드 (단일 조회 helper 사용)"""
    return load_user_prefs(user_id)['exclude_keywords']


def load_budget_range(user_id=None):
    """사용자별 금액 범위 로드 (단일 조회 helper 사용)"""
    return load_user_prefs(user_id)['budget_range']


@lru_cache(maxsize=16_384)
def _clean_title_for_scoring(title, agency=None):
    """
    점수 계산용 제목 정제
    - 연도·공고유형 등 밀도 계산에 불필요한 노이즈 제거
    - 발주처명 구성 단어 제거
    - 한국 행정구역명 제거 (OO시/구/군/읍/면 패턴 포함)
    """
    cleaned = title

    # 연도 표기 제거 (2026년, '25년 등 — 의미 단어 아님)
    cleaned = re.sub(r'\d{4}년도?', '', cleaned)
    cleaned = re.sub(r"'\d{2}년도?", '', cleaned)

    # 차수·회차 표기 제거 (제3회, 2차년도 등)
    cleaned = re.sub(r'제\s*\d+\s*회차?', '', cleaned)
    cleaned = re.sub(r'\d+\s*차년도', '', cleaned)
    cleaned = re.sub(r'\d+\s*차\b', '', cleaned)

    # 공고 유형 접미사 제거 (밀도 계산용 노이즈 — 키워드 매칭엔 영향 없음)
    cleaned = re.sub(
        r'(모집공고|입찰공고|사전규격공개|사전규격|재공고|긴급공고|정정공고|공모공고|추가공고|수정공고)\s*$',
        '', cleaned.strip()
    )

    # 발주처명 단어 제거 (괄호 제거 후 2글자 이상 단어)
    if agency:
        agency_words = re.sub(r'[()（）\[\]【】]', ' ', agency).split()
        for word in agency_words:
            if len(word) >= 2:
                cleaned = cleaned.replace(word, ' ')

    # 광역시도/약칭 제거 — 단어 경계 기준 (다른 한글 단어 안에 포함된 경우 제외)
    for loc in _KOREAN_LOCATIONS:
        # 앞뒤가 한글이면 다른 단어의 일부 → 제거하지 않음
        cleaned = re.sub(r'(?<![가-힣])' + re.escape(loc) + r'(?![가-힣])', ' ', cleaned)

    # OO시/구/군/읍/면 패턴 제거 (2~4글자 한글 + 행정구역 단위)
    cleaned = re.sub(r'[가-힣]{1,4}[시구군읍면](?=[\s\W]|$)', ' ', cleaned)

    cleaned = re.sub(r'\s+', ' ', cleaned).strip()
    return cleaned if cleaned else title


# 여행사·대행사(주관대행사·운영대행사 포함)·시행사·발행사·통행사·은행사.
_KEYWORD_EXCEPTIONS = {'행사': re.compile(r'(?<![여대시발통은])행사')}


@lru_cache(maxsize=1024)
def keyword_pattern(keyword):
    """원제목의 경계가 필요한 관심어만 별도 판정한다. 한글·밑줄도 영숫자의 경계다."""
    if keyword.isascii() and keyword.isalnum():
        return re.compile(r'(?<![a-z0-9])' + keyword + r'(?![a-z0-9])', re.ASCII | re.I)
    return _KEYWORD_EXCEPTIONS.get(keyword)


def keyword_matches(keyword, title):
    pattern = keyword_pattern(keyword)
    if pattern:
        return bool(pattern.search(title))
    return keyword.lower() in title.lower()


def _keyword_match_weight(keyword, title):
    """
    키워드가 제목 내 어느 위치에 등장하는지에 따른 경계 가중치

    1.0  = 완전 독립 단어  (예: "AI", "교육")
    0.75 = 단어 앞부분    (예: "교육운영" → 교육, "AI기반" → AI)
    0.6  = 단어 뒷부분    (예: "중장년" → 장년, "취업지원센터" → 센터)
    0.5  = 단어 중간 포함 (예: "취업지원센터" → 지원)
    → 복합어 내 포함된 키워드는 낮은 가중치로 오분류 방지
    """
    kw = keyword.lower()
    pattern = keyword_pattern(keyword)
    for token in re.split(r'[\s/·\-]+', title.lower()):
        if token == kw:
            return 1.0
        if token.startswith(kw) and (not pattern or pattern.match(token)):
            return 0.75
        if token.endswith(kw) and (not pattern or pattern.match(token, len(token) - len(kw))):
            return 0.75
    return 0.5  # 복합어 중간 (예: 취업지원센터 → 지원)


_TYPE_POINTS = {name: score for name, score, _ in _BUSINESS_TYPE_CATEGORIES}
_COMPACT = re.compile(r'[\s·ㆍ,()\[\]「」『』<>/~\-]+')
_COMPACT_TYPES = tuple((name, tuple(dict.fromkeys(_COMPACT.sub('', p) for p in patterns)))
                       for name, _, patterns in _BUSINESS_TYPE_CATEGORIES)
_FACILITY = re.compile(
    r'센터|시설|공간|거점|회관|도서관|체육관|수영장|복지관|어린이집|주차장|청사|박물관|미술관|'
    r'휴양림|캠핑장|기숙사|식당|매점|카페|쉼터|놀이터|공원|수련관|경기장|문화관|전시관|야영장|휴게소')
_ENTRUST = re.compile(r'운영위탁|위탁운영|사업위탁|프로그램위탁|민간위탁|수탁(?:자|기관|단체|법인)(?:모집|선정|공모)')
_EDUCATION = re.compile(
    r'교육(?!전산망|정책|행정|청|지원청|부|원|대학교|시설|환경|정보|감|재정|통계|과정평가원|용품|장비|문화회관|'
    r'관|센터|지원센터|신문|플랫폼)|'
    r'연수(?!구|원|행정|휴양시설)|훈련|아카데미|강좌|강의|캠프|워크숍|워크샵|역량강화|역량개발|리더십|(?<!다)양성|'
    r'(?<!제조)(?<!처리)과정(?!평가원)')
# 시스템명·약어가 중간에 들어가도 구축·유지 과업은 ‘평생학습’, ‘인재양성’보다 우선한다.
_INFRASTRUCTURE_WORK = re.compile(
    r'(?:시스템|플랫폼|포털|홈페이지|전산장비).{0,16}(?:구축|유지보수|유지관리|고도화)|시설유지(?:보수|관리)')
# 통신·장비가 교육 주제인 명시적 ‘실습교육 위탁’ 등은 보존하고 보완 판정만 제한한다.
_IT_WORK = re.compile(r'전산망|통신|회선|통화|전산사무기기|정보화전략계획|플랫폼.{0,16}운영')
_TRAINING_IT = re.compile(_IT_WORK.pattern + r'|소프트웨어')
_CONTENT_WORK = re.compile(
    r'(?:콘텐츠|컨텐츠|교재|영상(?:기록)?|이러닝(?:과정)?|커리큘럼|강의보조자료|전자저작물)'
    r'(?:기획(?:및)?)?(?:개발|제작)|'
    r'(?<!제조)(?<!처리)과정개발(?!지원사업)')
_EVALUATION = re.compile(r'(?:평가용역|(?:성과분석|실태조사)(?:용역)?)(?:긴급|입찰|재?공고)*$')
_DELIVERY = re.compile(r'운영|위탁|용역|대행|수행')
_COURSE_PROJECT = re.compile(r'전문\s*교육\s*(?:\([^()（）]+과정\s*\)|（[^()（）]+과정\s*）)\s*사업$')
_TRAINING_END = re.compile(r'(?:교육(?:\s*과정)?|연수|아카데미)$')
_TRAINING_NOTICE = re.compile(r'모집|신청|안내|일정공고')
_PHYSICAL = re.compile(
    r'청소(?!년)|폐기물|시설관리|시설물|감리|실시설계|설계용역|공사|구매|구입|납품|임차|임대|렌탈|'
    r'(?<!메타)버스|차량|급식|식재료|세탁|보험|방역|소독|통학|통근|인쇄|관제|유지보수|유지관리|'
    r'수학여행|교육여행|위탁여행|수련활동|체험학습|졸업앨범|교복|기자재|물품|장비|설치|정비|점검|측량|조경|숙박|'
    r'항공권|운송|운반|배송|수질검사|관로|전지훈련|동계훈련|하계훈련|소방훈련|제조과정|처리과정|'
    r'시스템(?:위탁|운영|고도화|구축)|플랫폼(?:구축|고도화)|(?:소식지|뉴스)제작|홈페이지|보안관제|서버|네트워크|라이선스|'
    r'지장물|현지조사|정밀조사|지반조사|안전진단|검진|경비용역|건설사업관리|관급자재')
_EVENT = re.compile(
    r'(?:축제|행사|박람회|페스티벌|기념식|시상식|포럼|세미나|컨퍼런스|콘서트|경진대회|한마당|'
    r'발표회|설명회|토론회|심포지엄).{0,14}(?:용역|대행|운영|개최|기획)')
_RESEARCH = re.compile(
    r'연구(?:(?:용역|과제|사업)?(?:입찰|공고|$))|(?:계획|전략|방안|로드맵|비전|모델)수립(?:용역|입찰|공고|$)|'
    r'설문조사|만족도조사|실태(?:조사|분석)|타당성(?:검토|조사|분석|평가|용역)|성과(?:분석|평가)|학술용역')
# 분야 낱말보다 신청자·수행자 구분을 먼저 본다. 모집 대행과 수요조사 용역은 발주다.
_PROVIDER = re.compile(r'(?:수행기관|운영기관|위탁기관|수탁기관|용역업체)(?:공개|추가|재)?(?:모집|선정|공모)')
_GRANT_SERVICE = re.compile(r'용역|운영대행|위탁운영|(?:수행기관|운영기관|운영사)선정|대행(?:입찰|재?공고|$)')
_RECRUIT_APPLICANTS = (
    r'(?:참가팀|참가자|참여자|참여기업|수요기업|신입생|수강생|교육생|훈련생|수혜기업|지원기업)'
    r'(?:수시|추가|상시|공개|재|\d+차)*(?:모집|선발)')
_GRANT_CALL = re.compile(rf'^(?:시행|모집|신청|접수)공고|(?:{_RECRUIT_APPLICANTS}|주관기관모집)(?!대행|위탁)')
_APPLICANT = re.compile(
    rf'{_RECRUIT_APPLICANTS}|'
    r'(?:보조금|지원사업|지원금)(?:지원)?(?:사업)?(?:추가|재)?(?:공모(?!전)|신청)|'
    r'지원사업$|(?:컨설팅지원사업|교육지원사업|수요조사|안내)(?:(?:재|수정|변경)?공고)?[」』”’]*$')
_NON_TRAINING = re.compile(r'이동(?:및)?체류지원|설계도서(?:검토|검증)')
_EXCHANGE_EVENT = re.compile(r'(?:성과)?교류회.{0,16}(?:기획|운영|대행|개최)')
_OPERATIONS = re.compile(r'운영용역|운영대행|사무국운영|전문기관운영')
_OPERATION_END = re.compile(r'(평가|프로그램기획(?:및)?)운영(?:긴급|입찰|재?공고)*$')
# 공백을 지운 ‘서울시 공무원’의 ‘시공’은 공사 단서가 아니다.
_OPERATION_EXCLUDE = re.compile(
    r'시스템|하수처리|셔틀|선박|설비|기계|기기|냉난방|단말기|컴퓨터|건설|건축|시공(?!무원)|제조|부품|교구|자재')
_PROGRAM_CONTRACT = re.compile(r'프로그램(?:용역|업체위탁)')
_EXTERNAL_PROGRAM_CONTRACT = re.compile(r'프로그램외부(?:업체)?위탁')
_PROGRAM_NON_SERVICE = re.compile(r'모집|공모|선발|위촉|공급|라이센스')
_PROGRAM_SOFTWARE = re.compile(
    r'스크랩|검색|자동|전산|평가|심사|채점|관리|회계|급여|백신|보안|통계|분석|설계|CAD|ERP|SW|'
    r'소프트웨어|전형|입학|성적|출결|수강신청|예약|발권|결제', re.I)
_PROGRAM_ACTIVITY = re.compile(
    r'방과후|늘봄|돌봄|맞춤형|교육|연수|캠프|체험|교류|글로벌|액셀러레이팅|비교과|멘토링|컨설팅|역량|창업|사업화')
_RURAL_DEVELOPMENT = re.compile(r'기초생활거점조성|권역단위거점개발|마을만들기|농촌중심지활성화|어촌뉴딜|어촌신활력')
_SECURITY_OPERATIONS = re.compile(r'사이버보안관제센터운영(?:용역)?$')


def _is_grant_service(text):
    # 사업명 앞의 용역 표현이나 발주 분야의 참여기업 모집에는 적용하지 않는다.
    _, grant, work = text.rpartition('지원사업')
    return bool(grant and _GRANT_SERVICE.search(work) and not _GRANT_CALL.search(work))


def _is_operation_without_contract(title, text):
    # ‘운영 용역’에서 용역이 생략된 두 과업만 허용한다. ‘운영’ 단독은 시설 등과 구분할 수 없다.
    ending = _OPERATION_END.search(text)
    if not ending or _FACILITY.search(text) or _TRAINING_IT.search(text) or _OPERATION_EXCLUDE.search(text):
        return False
    if _PROGRAM_NON_SERVICE.search(text) or classify_notice(title) not in ('기타', '입찰·용역', '위탁'):
        return False
    return ending[1] == '평가' or not _PROGRAM_SOFTWARE.search(text[:ending.start()])


def _is_program_contract(text):
    contract = _PROGRAM_CONTRACT.search(text)
    if not contract:
        contract = _EXTERNAL_PROGRAM_CONTRACT.search(text)
        if not contract or not (_PROGRAM_ACTIVITY.search(text) or re.search(r'학교|청소년', text)):
            return False
    if _IT_WORK.search(text) or _PROGRAM_NON_SERVICE.search(text):
        return False
    # 발주 뒤의 수강신청 안내·소프트웨어는 기존대로 제외한다.
    suffix = text[contract.end():]
    if '수강신청' in suffix or '소프트웨어' in suffix:
        return False
    # ‘제안서 평가’ 등 뒷말은 도구의 단서가 아니다. _COMPACT가 S/W도 SW로 합친다.
    prefix = text[:contract.start()]
    return not _PROGRAM_SOFTWARE.search(prefix) or bool(_PROGRAM_ACTIVITY.search(text))


def _is_rural_capacity_work(text):
    if not _RURAL_DEVELOPMENT.search(text):
        return False
    # 지역·주민 역량강화 외에 별도 교육 과업이 명시되면 기존 교육 판정을 유지한다.
    rest, count = re.subn(r'(?:지역|주민)역량강화', ' ', text)
    return count > 0 and not _EDUCATION.search(rest)


def _is_result_notice(title, status=None):
    # 일반 공고로 수집된 결과도 제외하되, 결과 발표회 운영이나 후속 모집은 남긴다.
    return status == '결과공고' or ''.join(title.split()).endswith(('결과공고', '성과평가결과', '선정결과'))


@lru_cache(maxsize=16_384)
def _detect_business_type(title, rules=DEFAULT_RULES, agency=None, demand_agency=None):
    """기관명을 뺀 제목에 회사 규칙을 먼저 적용한다. 키워드 점수용 정제와 분리한다."""
    if not title or _is_result_notice(title) or rules.reason(title, agency, demand_agency):
        return '기타', 0
    title = title_subject(title, agency, demand_agency)
    text = _COMPACT.sub('', title)
    name = _classify_subject(title, text)
    # ‘사업 위탁’, ‘제작지원사업’ 등 원문의 과업 단서는 보존한다.
    # 신청으로 판정된 발주만 신청 규칙을 건너뛰고, 수행 유형이 확인될 때만 바꾼다.
    if name == '지원사업 신청' and _is_grant_service(text):
        service = _classify_subject(title, text, grant_service=True)
        if service != '기타':
            name = service
    return name, _TYPE_POINTS.get(name, 0)


def _classify_subject(title, text, *, grant_service=False):
    provider = _PROVIDER.search(text)
    if not provider:
        if classify_notice(title) == '채용' or _NON_TRAINING.search(text):
            return '기타'
        if (not grant_service and (_APPLICANT.search(text) or PROJECT_CALL.search(text))
                and not re.search(r'용역|입찰|모집대행|모집위탁|사업자선정', text)):
            return '지원사업 신청'
    if _EXCHANGE_EVENT.search(text):
        return '행사운영'
    if _SECURITY_OPERATIONS.search(text):
        return '사업운영'
    # ‘전문교육 (… 과정) 사업’의 과정명은 교육 주제다. 괄호 밖의 실제 과업은 그대로 검사한다.
    if course := _COURSE_PROJECT.search(title):
        title = title[:course.start()] + '전문교육'
        text = _COMPACT.sub('', title)
    name = '기타'
    infrastructure = _INFRASTRUCTURE_WORK.search(text)
    for category, _, patterns in _BUSINESS_TYPE_CATEGORIES:
        if (category == '교육운영' and infrastructure) or (category == '지원사업 신청' and grant_service):
            continue
        if any(p in title for p in patterns):
            name = category
            break
    physical = _PHYSICAL.search(text)
    if name == '기타':
        for category, patterns in _COMPACT_TYPES:
            if (category == '교육운영' and infrastructure) or (category == '지원사업 신청' and grant_service):
                continue
            if (not physical or category == '유지관리') and any(p in text for p in patterns):
                name = category
                break
    # ‘인재양성’, ‘교육 사업’ 등 사전 일치보다 실제 납품물과 평가 과업을 우선한다.
    education = name == '교육운영' or _EDUCATION.search(text)
    if name in ('교육운영', '사업운영', '기타'):
        if education and _EVALUATION.search(text):
            name = '연구용역'
        elif _CONTENT_WORK.search(text) and classify_notice(title) != '결과':
            name = '콘텐츠개발'
        # 농어촌 개발의 역량강화는 사업 수행이다. ‘거점’과 ‘역량강화’ 보완보다 먼저 본다.
        elif education and not physical and not infrastructure and _is_rural_capacity_work(text):
            return '사업운영'
    if name in ('기타', '사업운영'):
        if _ENTRUST.search(text) and _FACILITY.search(text):
            name = '시설운영'
        elif (education and not physical and not infrastructure and not _TRAINING_IT.search(text)
              and (_DELIVERY.search(text) or (_TRAINING_END.search(title) and not _TRAINING_NOTICE.search(text)))):
            name = '교육운영'
        elif not physical and _EVENT.search(text):
            name = '행사운영'
        elif name == '기타' and _RESEARCH.search(text) and (not physical or text.endswith('연구')):
            name = '연구용역'
        elif name == '기타' and not physical and (_ENTRUST.search(text) or _OPERATIONS.search(text)):
            name = '사업운영'
        # ‘프로그램 운영 용역’에서 운영을 생략한 발주만 보완한다. 교육 등 기존 유형은 유지한다.
        elif (name == '기타' and not physical and _is_program_contract(text)
              and classify_notice(title) in ('입찰·용역', '위탁')):
            name = '사업운영'
    if provider and not infrastructure and name in ('기타', '지원사업 신청'):
        name = '사업운영'
    # 지원사업 신청을 다시 판정하는 경로에서는 기존 유형을 바꾸지 않는다.
    if name == '기타' and not grant_service and not physical and _is_operation_without_contract(title, text):
        name = '사업운영'
    return name


def business_type(tender, rules=DEFAULT_RULES):
    """검색, 점수, 내보내기, 입찰동향에서 공통 사용한다."""
    if not tender.title or getattr(tender, 'status', None) == '결과공고' or is_excluded(tender):
        return '기타', 0
    return _detect_business_type(tender.title, rules, tender.agency, getattr(tender, 'demand_agency', None))


def is_excluded(tender):
    """제목의 기존 0점 규칙. 채용 공고 게시를 맡기는 계약은 예외다."""
    if not getattr(tender, 'title', None):
        return False
    cleaned = _clean_title_for_scoring(tender.title, tender.agency)
    return ('입찰참가자격 사전심사' in cleaned or
            (any(p in cleaned for p in _EXCLUDE_PATTERNS) and not is_staff_hiring_service(tender.title)))


def _keyword_weights(title, cleaned, keywords, core_keywords):
    core = set(core_keywords) if core_keywords else _CORE_KEYWORDS
    for kw in keywords:
        if not keyword_matches(kw, cleaned):
            continue
        # 연도·차수 등을 지워서 새로 생긴 경계나 낱말은 일치로 세지 않는다.
        if title != cleaned and keyword_pattern(kw) and not keyword_matches(kw, title):
            continue
        is_core = kw in core
        yield kw, is_core, (2.0 if is_core else 1.0) * _keyword_match_weight(kw, cleaned)


def explain_keywords(tender, include_keywords, core_keywords=None):
    """화면의 '왜 이 점수?' 용 — 제목에서 걸린 관심 키워드와 그 가중치.

    [{'keyword', 'core', 'weight'}], weight = 핵심 2배 × 경계 가중치. `_score_and_type` 의 키워드 점수와
    같은 규칙으로 고르되 숫자만 있는 일치는 표시하지 않는다. 점수를 못 내는 공고는 빈 목록.
    """
    if not include_keywords or not getattr(tender, 'title', None):
        return []
    if _is_result_notice(tender.title, getattr(tender, 'status', None)):
        return []
    if is_excluded(tender):
        return []
    cleaned = _clean_title_for_scoring(tender.title, tender.agency)
    out = [dict(keyword=kw, core=core, weight=round(weight, 2))
           for kw, core, weight in _keyword_weights(tender.title, cleaned, include_keywords, core_keywords)
           if not kw.isdigit()]
    out.sort(key=lambda m: -m['weight'])
    return out


def _score_and_type(tender, include_keywords, type_weights=None, agency_weights=None, core_keywords=None,
                    embed_sim=None, *, matches=None, rules=DEFAULT_RULES):
    """
    적합도 점수(소수점 1자리, 최대 100.0점) + 사업 유형 계산

    ── 키워드 점수 (최대 45점) ────────────────────────────────────────────
    A: 밀도 보정 — 연도·공고유형 제거 후 의미단어 수 기반 패널티
       density_factor = 1 / (단어수 ^ 0.25)
    B: 핵심 키워드 2배 가중치 — _CORE_KEYWORDS 또는 사용자 지정 core_keywords
    경계 가중치: 독립어=1.0 / 복합어 앞·뒤=0.75 / 복합어 중간=0.5

    ── 사업 유형 점수 (사용자 설정, 기본 25점) ────────────────────────────
    최우선(45) / 선호(35) / 보통(25, 기본값) / 낮음(15) / 제외(0)
    * type_weights에 직접 점수로 저장. 설정 없으면 25점(보통).

    ── 기관별 가중치 10점 ──────────────────────────────────────────────
    agency_weights: {기관명: 점수} dict. 기본 5점.
    등록된 기관명이 공고 agency/demand_agency에 포함되면 해당 점수 사용.
    """
    if not include_keywords or not tender.title:
        return 0, '기타', 0.0, 0.0, 0.0

    # 결과공고(선정결과·낙찰결과 등)는 기본 점수 0 — 필터에서 별도 표시 제어
    if _is_result_notice(tender.title, getattr(tender, 'status', None)):
        return 0, '결과공고', 0.0, 0.0, 0.0

    if is_excluded(tender):
        return 0, '기타', 0.0, 0.0, 0.0
    cleaned = _clean_title_for_scoring(tender.title, tender.agency)

    # 가중치를 더하는 순서와 정밀도는 유지하고, 화면에 보낼 설명만 따로 반올림한다.
    matched = False
    weighted_sum = 0.0
    for kw, is_core, weight in _keyword_weights(tender.title, cleaned, include_keywords, core_keywords):
        matched = True
        weighted_sum += weight
        # 독립된 숫자는 점수에 반영하되 화면용 목록에서만 뺀다.
        if matches is not None and not kw.isdigit():
            matches.append(dict(keyword=kw, core=is_core, weight=round(weight, 2)))
    if matches:
        matches.sort(key=lambda m: -m['weight'])

    if not matched:
        keyword_score = 0.0
    else:
        # A: 제목 길이 밀도 보정 (의미 단어 수 기준, 최소 4단어로 고정)
        word_count = max(4, len([w for w in cleaned.split() if len(w) >= 2]))
        density_factor = 1.0 / (word_count ** 0.25)
        keyword_score = min(weighted_sum * density_factor * 10, 45)

    # ── 임베딩 혼합 (규칙 60% + 임베딩 40%) ─────────────────────────────
    if embed_sim is not None:
        embed_kw = min(float(embed_sim) * 45.0, 45.0)
        keyword_score = round(keyword_score * 0.6 + embed_kw * 0.4, 1)

    # ── 사업 유형 점수 ───────────────────────────────────────────────────
    type_name, raw_type_score = business_type(tender, rules)
    if type_name == '기타':
        type_score = 0.0
    else:
        raw_user_w = (type_weights or {}).get(type_name)
        if raw_user_w is None:
            type_score = 25.0                           # 기본값: 보통 25점
        elif float(raw_user_w) > 2.0:
            type_score = float(raw_user_w)              # 신규: 직접 점수 (45/35/25/15/0)
        else:
            type_score = raw_type_score * 0.9 * float(raw_user_w)  # 레거시: 배율

    # ── 기관별 가중치 (10점) ──────────────────────────────────────────────
    agency_score = 5.0  # 기본값
    if agency_weights:
        # 공고의 수요기관 또는 발주기관 이름과 부분 매칭
        agency_names = [
            (tender.demand_agency or ''),
            (tender.agency or ''),
        ]
        for registered_name, score in agency_weights.items():
            for a in agency_names:
                if registered_name and registered_name in a:
                    agency_score = float(score)
                    break
            else:
                continue
            break

    total = min(100.0, round(keyword_score + type_score + agency_score, 1))
    return total, type_name, round(keyword_score, 1), round(type_score, 1), round(agency_score, 1)


def calculate_relevance_score(tender, include_keywords, type_weights=None, agency_weights=None, core_keywords=None, embed_sim=None):
    return _score_and_type(tender, include_keywords, type_weights, agency_weights, core_keywords, embed_sim)[0]


def smart_sort_tenders_by_keyword_count(tenders, include_keywords, type_weights=None, agency_weights=None, core_keywords=None, embed_sims=None):
    """
    관련성 점수 기반 정렬
    1순위: 관련성 점수 (높을수록)
    2순위: 공고일 (최신순)
    3순위: 금액 (높을수록)
    embed_sims: {tender.id: similarity} — compute_embed_sims() 결과를 미리 전달
    """
    def sort_key(tender):
        sim = (embed_sims or {}).get(tender.id)
        score = calculate_relevance_score(tender, include_keywords, type_weights, agency_weights, core_keywords, sim)
        if tender.announced_date:
            try:
                date_ord = tender.announced_date.toordinal()
            except Exception:
                date_ord = 0
        else:
            date_ord = 0
        price = tender.estimated_price if tender.estimated_price else 0
        return (-score, -date_ord, -price)

    return sorted(tenders, key=sort_key)
