"""회사별 물품·공사 제외 규칙. 제목 원문과 키워드 점수용 문자열은 변경하지 않는다."""
from functools import lru_cache
import json
import re


DEFAULT_WORDS = tuple(
    '구매 구입 납품 제조 공사 감리 청소 폐기물 임차 렌탈 급식 버스 경비 방역 수질검사 보험 관급자재 '
    '세탁 소독 운반 수거 시설관리 측량 지장물 배송 안전점검 안전진단 제설 예초 미화 건설사업관리 '
    '건강검진 슬러지 분뇨 운송 준설 단가계약 기자재 물품 장비 부품 교구 교구재 품목'.split()) + (
        '제작 및 설치', '서버 도입', '서버 구축', '종', '매각', '대부', '사용수익허가', '사용허가',
        '임대 입찰', '임대사업자 모집')
DEFAULT_EXCEPTIONS = ('교육', '컨설팅', '연구')
_NON_CONTRACT = re.compile(
    r'기간제근로자|채용(?:공고|시험|서류|최종)|합격자|지원사업가입희망자|(?:평가|심사)위원.{0,14}(?:모집|공모)')
_IT_AUDIT = re.compile(r'(?:정보화|시스템|소프트웨어|홈페이지|전산망|플랫폼).{0,30}감리')
_AGENCY_PART = re.compile(r'[\s()（）\[\]【】]+')
# 붙임 표기에서도 '교육부문', '교육 원격과정', '연구소재'를 기관명으로 자르지 않는다.
_INSTITUTION = (
    r'교육학술정보원|교육지원청|교육청|교육대학교|교육연수원|교육진흥원|교육개발원|'
    r'교육부(?!문)|교육원(?!격)|연수원|연구원|연구소(?!재)|연수구|보험공단|시설관리공단')
# 조달청 대리 발주 등에서 제목에만 남은 기관. '신축공사' 같은 공종은 지우지 않는다.
_ORGANIZATION = re.compile(
    r'(?:한국[가-힣]{0,15}|[가-힣]{1,8}(?:도시|교통|관광|개발|시설관리|항만)|[○〇O]{2,})공사'
    rf'|[가-힣]*(?:{_INSTITUTION})(?![가-힣])'
)
# 예외 판정에만 적용한다. '교육원환경미화용역'도 기관명 뒤의 과업은 남긴다.
_EXCEPTION_FACILITY = re.compile(
    rf'(?<![\w·․])[\w·․]*(?:(?:(?:교육|연구|컨설팅)\s+)?(?:{_INSTITUTION})|'
    r'(?:교육|연구|컨설팅)\s*(?:(?:거점|지원)\s*)?센터)')
# 일반적인 계약 끝맺음 외에는 각 낱말이 가리키는 작업 표현만 허용한다.
_END = r'$|[^\w가-힣]|용역|입찰|전자입찰|공고|재공고|견적|수의계약|수의견적|연간단가계약|단가계약|계약|업체선정|사업자선정|및|위탁용역'
_FOLLOW = {
    '구매': '설치|제작|조건부입찰|단가|건$|(?<=서버구매)사업',
    '구입': '설치|단가|건$',
    '납품': '설치|단가',
    '제조': '구매|납품|설치',
    '공사': '발주|실시설계|감리|폐기물|재해예방|안전점검|건설사업관리|기술지도|시공|설계용역|건설재해예방|기본및실시설계|원가물량산정',
    '감리': '자모집|자지정|원배치|업자선정|업무|대행',
    '청소': '서비스|관리|대행|위탁|업체|작업|인력|도급|경비|소독|미화|외부용역',
    '폐기물': '처리|수집|운반|위탁|재활용|소각|매립|수거|중간처리|최종처리|민간위탁|민간처리',
    '임차': '인선정|료단가|운행|사용|설치|운영|관리용역',
    '렌탈': '세척서비스',
    '급식': '위탁|일부위탁|공급|납품|운반|업체|운영|조리|제공|단가|구매|소위탁운영|부분위탁',
    '버스': '임차|운행|운송|위탁|운영|대절|대여|차량|임대',
    '경비': '위탁|시스템|서비스|인력|청소|관리|업체|도급|대행|운영용역|보안용역|경호용역|원용역',
    '방역': '소독|서비스|대행|작업|위탁|관리용역',
    '수질검사': '위탁|대행',
    '보험': '가입|사선정|계약|료입찰|용역|입찰|운영용역',
    '관급자재': '구매|제조|구입|납품|설치|제작',
    '세탁': '물위탁|물처리|물세탁|물용역|위탁|서비스|물전량|물연간위탁|물관리위탁|처리업체|업무대행',
    '소독': '방역|대행|위탁|작업|시설운영|긴급용역',
    '운반': '처리|대행|위탁|민간대행|톤당단가|사업용역',
    '수거': '운반|처리|대행|위탁',
    '시설관리': '위탁|도급|대행|서비스|운영용역',
    '측량': '조사|설계',
    '지장물': '기본조사|조사용역|철거|이설|측량|등기본조사',
    '배송': '위탁|대행|서비스|사업용역|을위한택배',
    '안전점검': '수행기관|대행|위탁|관리대행|기술용역',
    '안전진단': '기술용역|대행|건설엔지니어링',
    '제설': '작업|장비|대행',
    '미화': '관리|위탁|청소|경비|원용역',
    '건설사업관리': '업무|기술인|건설엔지니어링|엔지니어링',
    '건강검진': '위탁|기관선정',
    '슬러지': '처리|운반|위탁|수집|재활용|대행처리|이송처리|민간위탁',
    '분뇨': '처리|운반|위탁|수집|협잡물위탁|폐수처리',
    '운송': '위탁|대행|서비스|계약|업무위탁',
    '준설': '작업|공사|토운반|토처리|토위탁처리',
    '서버 도입': '사업|설치',
    '서버 구축': '사업|설치',
}


@lru_cache(maxsize=65_536)
def title_subject(title, agency=None, demand_agency=None):
    """발주·수요기관을 제거한다. 기관명밖에 없으면 빈 문자열을 유지한다."""
    text = title or ''
    for name in (agency, demand_agency):
        if name:
            text = text.replace(name, ' ')
            for part in _AGENCY_PART.split(name):
                if len(part) > 1:
                    text = text.replace(part, ' ')
    return _ORGANIZATION.sub(' ', text).strip()


def compact(word):
    return ''.join(word.split()).casefold()


# 품목명은 납품 대상일 때만 잡는다. '장비 실습교육', '장비 유지관리'는 품목 조달이 아니다.
_GOODS_NOUN = {'기자재', '물품', '장비', '부품', '교구', '교구재'}
# 공백을 없앤 뒤 숫자 바로 뒤의 '품목'만 매치해 회사 설정과 표시 사유에 같은 낱말을 쓴다.
_COUNTED_ITEM = re.compile(r'(?<=\d)품목')
# '3종 교육과정'과 달리 외·등을 붙여 발주 수량으로 끝내거나 구매 과업을 명시한 경우.
_COUNTED_KIND = re.compile(
    r'[외등]\d+종(?=$|[（(\[]재?공고[）)\]]$|(?:구매|납품|제조)(?=' + _END + r'|설치|구매|납품))')
_ASSET_WORDS = {'매각', '대부', '사용수익허가', '사용허가', '임대 입찰', '임대사업자 모집'}
_ASSET_BID = r'(?:일반경쟁|전자|공개)?입찰'
_ASSET_END = rf'(?=(?:{_ASSET_BID}|재?공고|안내|\([^()]*\)|\[[^\]]*\])*$)'
_ASSET_SERVICE = re.compile(r'용역|위탁|대행|컨설팅')
_PARKING_FEE = re.compile(r'(?:주차장.*사용료|주차요금)징수')
# 품목·과업 뒤의 규격과 계약 절차는 발주 대상이 아니다.
_CONTRACT_END = (
    r'(?:[(（][^()（）]*[)）]|[\[\]()（）·.,-]|용역|수의계약|계약|안내|전자입찰|입찰|'
    r'재?공고|수의견적|견적서?|제출|긴급|업체선정)*$')
_PHYSICAL_END = re.compile(
    r'(?:구매|구입|납품|단가계약|제작및설치|공사|청소|임차|임차인선정|기자재|물품|장비|부품|교구재?)'
    + _CONTRACT_END)
_SERVICE = re.compile(r'운영|위탁|과정|프로그램|용역|연수|대행|컨설팅|연구$|교육$')


def _service_exception(text, match):
    # 두 과업을 함께 발주한 경우와 기관·용도를 수식하는 '교육'을 구별한다.
    if re.search(r'(?:교육기획|컨설팅)및.+용역$', text):
        return True
    if _PHYSICAL_END.search(text):
        return False
    if match and match[0] == '공사' and text[match.end():].startswith('발주'):
        return bool(_SERVICE.search(text[match.end():]))
    return bool(_SERVICE.search(text))


def _asset_notice(word, text, match):
    if _ASSET_SERVICE.search(text):
        return False
    if word.startswith('임대'):
        return '관리' not in text and '운영' not in text
    if word == '사용허가':
        return bool(re.match(_ASSET_BID, text[match.end():]) or _PARKING_FEE.search(text[:match.start()]))
    return True


def _pattern(word):
    literal = re.escape(compact(word))
    if word not in DEFAULT_WORDS:
        return literal
    if word == '품목':
        return _COUNTED_ITEM.pattern
    # 가변 수량과 표기 변형은 그룹 이름으로 회사 설정의 기본어를 찾는다.
    if word == '종':
        return f'(?P<종>{_COUNTED_KIND.pattern})'
    if word == '사용수익허가':
        return r'(?P<사용수익허가>사용(?:[·ㆍ․]?수익|\(수익\))허가)' + _ASSET_END
    if word in _ASSET_WORDS:
        return literal + _ASSET_END
    if word in _GOODS_NOUN:
        return literal + '(?=' + _CONTRACT_END + ')'
    prefix = {'버스': '(?<!메타)', '경비': '(?<!여행)(?<!소요)'}.get(word, '')
    suffix = _FOLLOW.get(word)
    return prefix + literal + '(?=' + _END + ('|' + suffix if suffix else '') + ')'


class RemovalRules:
    """변경할 수 없는 낱말 묶음마다 한 번 컴파일한다. 캐시 키에 규칙 인스턴스가 들어간다."""

    def __init__(self, words, exceptions):
        self.words = words
        self.exceptions = exceptions
        self._exceptions = tuple(map(compact, exceptions))
        # 기본어보다 긴 사용자 낱말도 그대로 처리한다. 사용자 입력은 정규식이 아니다.
        patterns = sorted(words, key=len, reverse=True)
        self._pattern = re.compile('|'.join(_pattern(w) for w in patterns)) if words else None
        self._names = {compact(w): w for w in words}
        # 전체 보관 건수를 셀 때 후보가 아닌 제목까지 기관명 정제·캐시에 넣지 않는다.
        triggers = {'종': r'\d\s*종', '사용수익허가': r'허\s*가'}
        self._trigger = re.compile('|'.join(triggers.get(w, r'\s*'.join(map(re.escape, w))) for w in self._names),
                                   re.IGNORECASE) if words else None

    def reason(self, title, agency=None, demand_agency=None):
        if not title or not self._trigger or not self._trigger.search(title):
            return None
        return self._candidate_reason(title, agency, demand_agency)

    @lru_cache(maxsize=65_536)
    def _candidate_reason(self, title, agency, demand_agency):
        text = compact(title_subject(title, agency, demand_agency))
        match = self._pattern.search(text)
        if match:
            word = match.lastgroup or self._names[match[0]]
            # 자산 기본어의 문맥이 맞지 않아도 회사에서 직접 추가한 제외어는 유효하다.
            skip_asset = word in _ASSET_WORDS and not _asset_notice(word, text, match)
            # '구입 ... 3품목'처럼 다른 기본어가 먼저 나와도 과업 단서는 제목 전체에서 본다.
            counted_service = False
            if word in DEFAULT_WORDS and (
                    '품목' in text and '품목' in self._names and _COUNTED_ITEM.search(text)
                    or '종' in text and '종' in self._names and _COUNTED_KIND.search(text)):
                work = compact(title_subject(_EXCEPTION_FACILITY.sub(' ', title), agency, demand_agency))
                # '교육용 모형'은 물품이다. 컨설팅·연구와 회사가 추가한 예외는 그대로 적용한다.
                if any(('교육운영' if e == '교육' else e) in work for e in self._exceptions):
                    return None
                counted_service = '용역' in work or '위탁' in work
            elif any(exception in text for exception in self._exceptions):
                # '교육 연수원'처럼 기관명 일부가 이미 사라진 경우도 원문에서 다시 본다.
                work = _EXCEPTION_FACILITY.sub(' ', title)
                work = compact(title_subject(work, agency, demand_agency))
                if any(exception in work for exception in self._exceptions):
                    if word not in DEFAULT_WORDS or word in _ASSET_WORDS:
                        return None
                    # '컨설팅지원센터'가 수행 단서로 되살아나지 않도록 같은 과업에서 판정한다.
                    work_match = match if work == text else self._pattern.search(work)
                    if _service_exception(work, work_match):
                        return None
            if (counted_service or skip_asset
                    or word in DEFAULT_WORDS and _NON_CONTRACT.search(text)
                    or word == '감리' and _IT_AUDIT.search(text)):
                return next((w for w in self.words if w not in DEFAULT_WORDS and compact(w) in text), None)
            return word
        return None

    def match(self, tender):
        return self.reason(tender.title, getattr(tender, 'agency', None), getattr(tender, 'demand_agency', None))

    def as_dict(self):
        return {'words': self.words, 'exceptions': self.exceptions}


@lru_cache(maxsize=64)
def rules_for_words(words, exceptions):
    return RemovalRules(words, exceptions)


DEFAULT_RULES = rules_for_words(DEFAULT_WORDS, DEFAULT_EXCEPTIONS)


def population_sql():
    """분석 사본과 동일하게 중복 표시를 제외한 마감 전 또는 최근 30일 게시분."""
    return """SELECT id, title, agency, demand_agency, status FROM tenders
              WHERE (is_duplicate IS NULL OR is_duplicate=0)
              AND (deadline_date >= ? OR announced_date >= ?) ORDER BY id"""


def scope_key(scope):
    if scope.legacy:
        return 'legacy'
    if scope.company_id is None:
        return f'user:{scope.user_id}'
    return f'company:{scope.company_id}'


def rule_delta(rules):
    delta = {}
    for key, values in rules.as_dict().items():
        defaults = DEFAULT_RULES.as_dict()[key]
        delta[key] = {'add': [v for v in values if v not in defaults],
                      'remove': [v for v in defaults if v not in values]}
    return json.dumps(delta, ensure_ascii=False)


def _effective(defaults, changes):
    # 회사가 먼저 등록한 '서버도입'도 새 기본어의 표기와 문맥 규칙을 따른다.
    words = {compact(w): w for w in defaults if w not in changes.get('remove', ())}
    for word in changes.get('add', ()):
        words.setdefault(compact(word), word)
    return tuple(words.values())


def load_rules(user_id=None, *, conn=None, newsletter=False):
    """요청 또는 예약 작업을 시작할 때 한 번 읽는다. 이전 DB 사본은 기본값으로 분석 가능하다."""
    if conn is None:
        from database import db
        conn = db.session.connection().connection.driver_connection
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='goods_rules'").fetchone():
        return DEFAULT_RULES
    from access import sharing_scope
    scope = sharing_scope(user_id, conn=conn)
    # 편집실은 최초 회사 소유다. 회원 1의 현재 소속을 발송 범위로 쓰지 않는다.
    key = (f'company:{scope.first_company_id}' if newsletter and not scope.legacy else scope_key(scope))
    row = conn.execute('SELECT delta FROM goods_rules WHERE scope_key=?', (key,)).fetchone()
    if not row and not scope.legacy and (newsletter or scope.legacy_owner):
        row = conn.execute("SELECT delta FROM goods_rules WHERE scope_key='legacy'").fetchone()
    if not row:
        return DEFAULT_RULES
    delta = json.loads(row[0])
    return rules_for_words(_effective(DEFAULT_WORDS, delta['words']),
                           _effective(DEFAULT_EXCEPTIONS, delta['exceptions']))
