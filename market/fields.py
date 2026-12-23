"""동향 화면의 대표 분야와 판단 근거. 수집 원문과 적합도 점수는 변경하지 않는다."""
import re
import unicodedata


def preserve_word_boundaries(title):
    """'소방청 소셜미디어'처럼 기관명 끝과 다음 낱말이 합쳐지지 않게 한다."""
    return re.sub(r'(?<=[가-힣]청)[\s·/()-]+(?=소)', '|', title)


def _compact(value):
    return ''.join(unicodedata.normalize('NFKC', value).upper().split())


# 대분류는 그대로 보존하고 표와 그래프에서 사용할 짧은 명칭만 연결한다.
_OFFICIAL = {
    '기술용역': '기술용역',
    'ICT서비스': '정보화·디지털',
    '시설물관리및청소서비스': '시설관리·청소',
    '폐기물처리및재활용서비스': '폐기물·재활용',
    '행사관리및기타사업지원서비스': '행사·사업지원',
    '여행*숙박*음식*운송및보험서비스': '여행·숙박·음식·운송·보험',
    '교육및전문직종/기술서비스': '교육·전문서비스',
    '연구조사서비스': '연구·조사',
    '임대*위탁및수리서비스': '임대·위탁·수리',
    '매체제작,디자인,홍보/마케팅서비스': '홍보·디자인·마케팅',
    '정보통신방송서비스': '통신·방송',
}
_AGENCY_KEYS = ('bizType', 'agency_category', 'business_field', '사업분야', '지원분야', '분야', '분류',
                'category_name', 'categoryName', 'category')
_NO_CATEGORY = {'일반', '기타', '공고', '일반공고', '입찰공고', '공지사항', '공통', '용역',
                '없음', '미상', '미확인', '미분류', '전체', '기타공고', 'NONE', 'NULL', 'N/A',
                '미정', '해당없음', '구분없음'}

# 첫 일치만 대표 분야가 된다. 행정 절차는 사업명보다 앞에, 모집 방식은 구체적 주제 뒤에 둔다.
_RULES = [
    ('행정·채용', r'행정예고|행정처분|공시송달|입법예고|과태료|평가위원|합격자|채용(?!대행)|강사모집|'
                r'공모직위|개정안|이의신청|보상계획|건설업등록|선정결과|심의위원회결과|임기제공무원|'
                r'위원(?:회)?(?:공개)?모집|등록말소|심의결과|폐업공고|지형도면|승인고시|허가고시|공람및'),
    ('매각·분양', r'매각|용지분양|토지분양|분양공고'),
    ('폐기물·재활용', r'폐기물|재활용|자원순환|폐수처리'),
    ('연구·조사', r'연구용역|정책연구|학술연구|실태조사|만족도조사|수요조사|타당성조사|연구조사|기본계획수립용역|방안연구'),
    ('기술용역', r'기술용역|기술지도|안전점검|안전진단|정밀진단|감리용역|설계용역|실시설계|측량|건설사업관리|'
              r'전기안전관리|안전컨설팅|산업안전관리|작업환경측정'),
    ('건설·시설공사', r'공사입찰|(?:신축|보수|설치|개선|교체|전기|건축|통신|소방|기계|철거|해체|개량|'
               r'정비|조성|준설|포장|리모델링|토목|건설|인테리어)공사'),
    ('시설관리·청소', r'시설물?관리|청소(?!년)|방역소독|경비용역|승강기유지|소방시설점검'),
    ('교육·전문서비스', r'교육(?!부|청|지원청|대학교)|연수과정|직업훈련|평생학습|방과후|돌봄교실|인력양성|진로체험'),
    ('홍보·디자인·마케팅', r'홍보|마케팅|영상제작|디자인|광고대행|SNS운영|소식지제작'),
    ('정보화·디지털', r'정보화|정보시스템|전산|통합관제|정보보호|사이버보안|소프트웨어|플랫폼|네트워크|홈페이지|'
                   r'데이터|클라우드|인공지능|디지털|CCTV|정보자원|관리시스템|시스템(?:구축|유지|개발|고도화)|'
                   r'(?<![A-Z])(?:AI|ICT|IT|S/?W|AX)(?![A-Z])'),
    ('창업·기업지원', r'창업|입주기업|기업지원|소상공인|중소기업|수출지원|사업화지원|선도기업|참가기업'),
    ('산업·기술개발', r'기술개발|연구개발|반도체|로봇|스마트공장|모빌리티|자율주행|실증사업|드론|R&D'),
    ('통신·방송', r'통신회선|방송서비스|통신서비스|인터넷회선|정보통신유지'),
    ('여행·숙박·음식·운송·보험', r'운송|통학버스|통근버스|여행|숙박|보험가입|단체보험|구내식당|급식'),
    ('임대·위탁·수리', r'임대|임차|장비수리'),
    ('행사·사업지원', r'행사|축제|전시회|박람회|세미나|채용대행|운영대행'),
    ('보건·복지', r'의료|보건|의약|건강검진|돌봄|요양|복지|장애인|치매|청소년'),
    ('에너지·환경', r'탄소|에너지|태양광|전기차|해상풍력|환경개선|수질|하수처리'),
    ('문화·관광·체육', r'관광|문화예술|콘텐츠|체육|스포츠|공연'),
    ('농림·수산', r'산림|조림사업|숲가꾸기|농업|농산물|어촌|수산물|스마트팜|수산자원보호'),
    ('지원사업·참여기관 모집', r'지원사업|신규지원|(?:참여|수행|수탁|주관|전문)(?:기관|기업|단체|업체)(?:모집|지정|선정)|'
                    r'공모사업|지원대상자모집|민간위탁'),
    ('물품 구매', r'구매|물품제조|납품|구입|관급자재|소모품|품목'),
]
_PATTERNS = [(name, re.compile(pattern)) for name, pattern in _RULES]
_AGENCY_FIELDS = {_compact(field): field for field, _ in _RULES}
_AGENCY_FIELDS.update({
    '보건복지': '보건·복지', '문화관광': '문화·관광·체육', '환경': '에너지·환경',
    '교육': '교육·전문서비스', '연구': '연구·조사', '고용': '교육·일자리',
    '일자리': '교육·일자리', '건설': '건설·시설공사', '공사': '건설·시설공사',
    '창업지원': '창업·기업지원', '기술지원': '산업·기술개발',
})
FIELD_NAMES = tuple(sorted(set(_OFFICIAL.values()) | set(_AGENCY_FIELDS.values()) | {'미분류'}))


def _label(value, *, subcategory=False):
    if not isinstance(value, str) or len(value) > 100:
        return ''
    value = value.strip()
    if subcategory and value == '기타':
        return value
    if _compact(value) in _NO_CATEGORY or not re.search(r'[가-힣A-Za-z]', value) or re.search(r'\d{6}', value):
        return ''
    return value


def _match(text):
    for field, rule in _PATTERNS:
        match = rule.search(text)
        if match:
            return field, match.group()
    return None, None


def classify(source_site: str, title: str, metadata: dict) -> dict:
    """대표 분야 하나와 그 출처를 반환한다. 부서명·기관명·공고번호는 분류 근거로 쓰지 않는다."""
    data = metadata if isinstance(metadata, dict) else {}
    site = _compact(source_site or '')
    if site.startswith(('나라장터', 'G2B')):
        large = _label(data.get('pubPrcrmntLrgClsfcNm'))
        if large:
            names = [large, _label(data.get('pubPrcrmntMidClsfcNm'), subcategory=True),
                     _label(data.get('pubPrcrmntClsfcNm'), subcategory=True)]
            return dict(field=_OFFICIAL.get(_compact(large), large), basis='official',
                        middle=names[1], detail=names[2],
                        original=' → '.join(filter(None, names)), evidence='나라장터 공공조달 대분류')

    for key in _AGENCY_KEYS:
        label = _label(data.get(key))
        if not label:
            continue
        category = _compact(label)
        field = _OFFICIAL.get(category) or _AGENCY_FIELDS.get(category) or _match(category)[0]
        if field:
            evidence = '기관 사업유형을 요약한 분류' if site == '중소벤처24' and key == 'bizType' else '기관 제공 분류'
            return dict(field=field, basis='agency', original=label, evidence=evidence)

    text = _compact(preserve_word_boundaries(title or ''))
    if site:
        text = text.removeprefix(site)
    field, matched = _match(text)
    if field:
        return dict(field=field, basis='inferred', original='', evidence=f'제목에 ‘{matched}’ 포함')
    return dict(field='미분류', basis='unknown', original='', evidence='분야를 판단할 단서가 부족합니다.')
