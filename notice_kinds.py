"""공고 목적을 제목과 공고 상태로 추정한다. 분야 분류·점수·저장 상태와 독립이다."""
import re
import unicodedata


NOTICE_KINDS = ('입찰·용역', '위탁', '지원사업', '모집·공모', '채용', '행정처분·통지', '결과', '기타')

_ADMIN = re.compile(
    r'공시송달|송달불능|반송분|체납처분|행정처분|행정대집행|과태료|행정예고|입법예고|'
    r'직권조치|거주불명|전입신고|무단전출|주민등록(?:사실|신고|직권|장기|최고)|청문실시|'
    r'행정상관리주소|압류통지|처분사전통지|불법주정차|공람공고|열람공고|보상계획공고')
_RESULT = re.compile(
    r'(?:선정|선발|심사|지정|개찰|낙찰|평가|심의|전형|추첨|공모|모집|시험|입찰)결과(?!보고서|분석|활용|반영|에따른|에대한|발표회)|'
    r'합격자|당선작발표|당첨자발표|낙찰자결정|우선협상대상자(?:선정(?!을위)|발표|공고)|결과발표(?!회|대회)')
_REOPEN = re.compile(r'추가모집|재모집|추가공모|재공모|추가채용')
_RESULT_SERVICE = re.compile(r'합격자.{0,40}(?:임차|관리|제작|발송|배송|운영)용역')
# 직종과 뽑는 절차가 함께 있어야 한다. '직원 교육 수강생 모집'은 해당하지 않는다.
_STAFF_HIRING = re.compile(
    r'(?:기간제(?:노동자)?|공무직|계약직|임기제(?:공무원)?|인턴|강사|근로자|직원)'
    r'(?:\([^()]{1,24}\)|\[[^\]]{1,24}\]|공개|경쟁|추가|수시|상시|재|\d+차)*'
    r'(?P<action>채용|모집|합격자|면접(?!관)|서류(?:전형|심사))')
# 직종 어미는 채용 절차가 명시된 경우에만 쓴다. '전문위원 모집' 등은 남긴다.
_ROLE_HIRING = re.compile(
    r'(?:공무직노동자|청원경찰|[가-힣][직원사장])(?P<action>채용)(?=계획|시험|재?공고)')
# 사업명과 세부 일자리명만으로도 직접 모집임을 알 수 있는 경우.
_INDIVIDUAL_CALL = re.compile(
    r'(?:공공근로|디딤돌일자리|노인일자리|지역공동체일자리|희망일자리|대학생.{0,6}일자리|'
    r'행정인턴|아르바이트|계절근로자)(?:사업)?[」』]?(?:\((?:[^()]|\([^()]*\))*\)[」』]?)?'
    r'(?:참여자|근로희망자|근로자)?(?:공개|추가|재)?모집|'
    r'(?:평가위원(?:\(후보자\)|후보자)|(?<!전문)위원|통장|이장|반장|'
    r'명예.{0,6}(?:감시원|기자|홍보대사)|서포터즈|기자단|자원봉사자|봉사단)'
    r'(?:공개)?(?:모집|공모(?!전)|위촉(?!식))')
_RECRUIT = re.compile(
    r'채용|공개경쟁임용|임용시험|경력경쟁임용|기간제근로자|임기제공무원|공무직근로자|'
    r'(?:직원|강사|근로자|교사|교원|공무원|청년인턴|연구원|조사원|상담원|행정인턴|인력)'
    r'(?:공개|추가|수시|상시|재|\d+차|[()])*(?:모집|선발)')
_CONTRACT = re.compile(
    r'입찰|용역|구매|물품납품|공사계약|견적서?제출|제안서(?:접수|제출)|사업수행능력평가서제출|'
    r'제안요청|사전규격|사업자선정|운영대행|채용(?:솔루션|시스템|플랫폼)(?:제공|운영|구축)|'
    r'지원사업만족도조사(?:재?공고)?$')
_TRUST = re.compile(r'위탁|수탁(?:기관|자|단체|법인|업체|사업자)')
PROJECT_CALL = re.compile(r'과제모집(?:재?공고)?[」』”’]*$')
_SUPPORT = re.compile(r'지원사업|지원금|보조금|바우처|융자지원|지원대상|지원계획|창업지원|사업화지원|장려금|참여기업모집|수혜기업모집')
_GENERAL = re.compile(r'모집|공모|공모전|신청접수|참가신청|참여신청|대상자신청|기관선정|신청안내')
_PANEL = re.compile(r'(?:평가|선정|심사|심의)위원.{0,12}(?:공모|모집|후보자등록)')
_AGENCY = re.compile(
    r'채용(?:촉진|지원|연계).*?(?:수행기관|참여기업|기관)(?:공개)?모집|'
    r'채용(?:지원사업|지원금|장려금|박람회)|기업(?:및|과|&|·)근로자모집')
_DELIVERY = r'대행|위탁|용역|입찰|솔루션|시스템|플랫폼|컨설팅'
_HIRING_SERVICE = re.compile(
    r'채용.{0,30}(?:박람회|지원사업|장려금)|'
    rf'(?:채용|모집|면접|서류전형|서류심사|합격자).{{0,30}}(?:{_DELIVERY})')
_CALL_DELIVERY = re.compile(rf'{_DELIVERY}|및운영')
# 참여자 등은 기업도 신청할 수 있다. 개인을 가리키는 대상명과 문맥이 필요한 대상명을 구분한다.
_DIRECT_PERSON = r'수강생|원아|이용아동|이용자|입소자|근로희망자|단시간근로자'
_GENERIC_PERSON = r'참여자|참가자|교육생|입주자|신입생|인력풀'
_PERSON_CALL = re.compile(
    rf'(?:(?P<direct>{_DIRECT_PERSON})|{_GENERIC_PERSON})(?:\((?:[^()]|\([^()]*\))*\))?'
    r'(?:공개|추가|수시|상시|재|\d+차)*(?:모집|선발)|참여자(?:최종)?합격자')
_PERSON_CONTEXT = re.compile(
    r'일자리|근로|근무|기간제|산림사업|주민자치|수강|돌봄|아동|어르신|노인|쉐어하우스|기숙사입사|인재원|'
    r'스마트팜인적자원육성교육생')
_BUSINESS_CONTEXT = re.compile(
    r'기업|창업|스타트업|소공인|소상공인|중소|벤처|지원사업|바우처|프로젝트|사업단|전문가|오피스|계약학과|패키지')
_PERSON_CONTRACT = re.compile(r'용역|위탁|대행|입찰|사업자선정')
_ORGANIZATION_CALL = re.compile(
    r'(?:기업|기관|업체|법인|단체|창업팀|참가팀|창업자)(?:등)?\)?'
    rf'(?:(?:및|[·,/과와])(?:{_DIRECT_PERSON}|{_GENERIC_PERSON}))?'
    r'(?:공개|추가|재)?(?:모집|공모|선정|선발)')
# '제안서 평가위원 모집 공고(… 용역)'의 괄호 안은 평가 대상이다. 게시·접수 대행은 남긴다.
_PANEL_PROJECT = re.compile(r'재?공고(?!.(?:게시|접수|대행))(?:\([^()]+\)|\[[^\]]+\]|[_:-].+)')


def _compact(title):
    return ''.join(unicodedata.normalize('NFKC', title or '').split())


def _staff_subject(text):
    # '채용시스템 담당 직원 채용'은 직접 채용이고 '직원 채용시스템 구축'은 발주다.
    match = _STAFF_HIRING.search(text) or _ROLE_HIRING.search(text)
    return text[match.start('action'):] if match else ''


def is_staff_hiring(title, status=''):
    """추천에서만 직접 채용·전형 결과와 개인 모집을 뺀다."""
    text = _compact(title)
    for person in _PERSON_CALL.finditer(text):
        if (_BUSINESS_CONTEXT.search(text) or _PERSON_CONTRACT.search(text)
                or _ORGANIZATION_CALL.search(text) or _CALL_DELIVERY.search(text, person.end())):
            return False
        if person['direct'] or _PERSON_CONTEXT.search(text):
            return True
    # 일반 대상명만으로는 제외하지 않는다. 행정인턴 등 직접 모집은 기존 규칙으로 확인한다.
    # '용역 제안서 평가위원 모집'은 개인 모집, '평가위원 모집 대행 용역'은 발주다.
    call = _INDIVIDUAL_CALL.search(text)
    if call:
        if '제안서평가위원' in text and _PANEL_PROJECT.fullmatch(text, call.end()):
            return True
        return not (_ORGANIZATION_CALL.search(text, call.start()) or _CALL_DELIVERY.search(text, call.end()))
    subject = _staff_subject(text)
    return bool(subject and not _HIRING_SERVICE.search(subject)
                and classify_notice(text, status) in ('채용', '결과'))


def is_staff_hiring_service(title):
    """'직원 채용 공고 게시 대행'처럼 채용 공고 자체가 과업인 경우."""
    return bool(_HIRING_SERVICE.search(_staff_subject(_compact(title))))


def classify_notice(title, status=''):
    """변경·취소는 원래 목적을 유지한다. 결과 발표와 새 신청을 구분한다."""
    if status == '결과공고':
        return '결과'
    text = _compact(title)
    # 조달 등록·사전규격에는 합격자 관리 시스템이나 결과 발표회 운영 발주도 있다.
    if status in ('등록공고', '사전규격'):
        return '위탁' if _TRUST.search(text) else '입찰·용역'
    if _ADMIN.search(text):
        return '행정처분·통지'
    if _RESULT.search(text) and not (_REOPEN.search(text) or _RESULT_SERVICE.search(text)):
        return '결과'
    if _PANEL.search(text):
        return '모집·공모'
    subject = _staff_subject(text)
    if ((subject or _RECRUIT.search(text)) and not _AGENCY.search(text)
            and not _HIRING_SERVICE.search(subject or text)):
        return '채용'
    if _TRUST.search(text):
        return '위탁'
    if _CONTRACT.search(text):
        return '입찰·용역'
    if status in ('기술지원', '창업지원') or _SUPPORT.search(text) or PROJECT_CALL.search(text):
        return '지원사업'
    if _GENERAL.search(text):
        return '모집·공모'
    return '기타'


def filter_by_kind(query, kind):
    """크기가 큰 부가 정보는 선택된 행만 가져온다. 화면과 같은 함수를 SQLite에서 사용한다."""
    from database import Tender, db

    if kind not in NOTICE_KINDS:
        raise ValueError('공고 유형을 확인하세요.')
    connection = db.session.connection().connection.driver_connection
    connection.create_function('notice_kind', 2, classify_notice, deterministic=True)
    return query.filter(db.func.notice_kind(Tender.title, Tender.status) == kind)
