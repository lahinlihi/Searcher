"""제목에 나온 표현과 발주처를 공고 단위로 집계한다."""
from collections import Counter, defaultdict
import re
import unicodedata

from deduplication import normalize_agency


# 붙여 쓰거나 다른 말에 붙는 표현만 보완한다. 나머지 낱말은 매번 제목에서 얻는다.
_COMPOUNDS = '''
    전기안전관리 재해예방 기술지도 공동참여기관모집 통합관제 전산장비 정보시스템
    유지관리 유지보수 방과후학교 폐기물 청소용역 전기차 건강검진 승강기 소방시설
    교육과정 통학버스 통근버스 셔틀버스 시설관리 안전점검 정밀안전진단 구내식당
    인공지능 디지털트윈 반도체 탄소중립 돌봄 로봇 드론 신재생에너지 자율주행
    모빌리티 클라우드 스마트팜 사이버보안 해상풍력 데이터센터 채용대행 홍보영상
    에너지진단 기후변화 전기공사 기계설비 수학여행 전기버스 건설사업관리
'''.split()
_COMPOUND = re.compile('|'.join(_COMPOUNDS))
_ALIAS = {'인공지능': 'AI', '공동참여기관모집': '공동참여기관 모집'}
_WASTE = re.compile('(?:건설|생활|음식물류|지정|의료|사업장)폐기물')
_HYDROGEN = re.compile(r'(?<![가-힣])수소|(?:청정|그린|액화|블루)수소|수소(?:충전|차량|연료|산업|버스)')
_WORDS = re.compile(r'[가-힣]{3,}|(?<![A-Z0-9])[A-Z]{2,12}(?![A-Z0-9])')
_CLIPPED_TAIL = re.compile(r'(?<![가-힣A-Z0-9])[가-힣A-Z0-9]+\.{3,}$')
_BOILERPLATE = re.compile(
    r'공시송달|공고|입찰|견적|계약|긴급|알림|공개모집|수의시담|소액수의|제출|제안서|접수|학년도|'
    r'초등학교|중학교|고등학교|위원회|주식회사|일반경쟁|시행계획|제한경쟁|장기계속|총액|광역시|특별시|'
    r'계속비|연간단가|사전규격|납품업체|현업부서')
_GENERIC = set('''사업자 대상자 수행기관 운영기관 참여기업 안내문 위탁운영 프로그램
    전문기관 시설물 시스템 대행용역 위탁처리 개선공사 유지용역 용역비 기술용역 실무자
    연구용역 운영대행 위탁사업 민간위탁 기술지도용역 실시설계용역 감리용역 PQ
    처리용역 설계용역 임차용역 정비공사 보수공사 설치공사 지원사업 조성사업 정비사업 위탁용역
    서비스 협상에 상반기 하반기 발주처 맞춤형 소규모 교사동 본관동 사업관리 추진계획
    구축사업 계약자 선정관련 지원센터 신관동 관리대행 프로그램운영 민간위탁처리
    방과후 관리용역 위탁처리용역 보수용역 운영용역 생성형'''.split())


def extract_terms(title: str) -> set[str]:
    """같은 제목 안의 반복과 표기 차이를 정리하고, 영문 약자는 온전한 낱말만 센다."""
    title = unicodedata.normalize('NFKC', title or '').upper()
    compact = ''.join(title.split())
    terms = {_ALIAS.get(w, w) for w in _COMPOUND.findall(compact)}
    # '도로시설물 유지보…'의 끝을 독립 낱말로 등록하면 모든 '유지보수'에 중복 집계된다.
    # 사전에 있는 온전한 복합어는 위에서 이미 확인했다. NFKC는 …을 ...으로 바꾼다.
    visible = title.rstrip()
    if visible.endswith('...'):
        visible = _CLIPPED_TAIL.sub('', visible)
    for word in _WORDS.findall(visible):
        if len(word) >= 5:
            word = word.removesuffix('용역')
        if word in _GENERIC or _BOILERPLATE.search(word) or _COMPOUND.search(word):
            continue
        if len(word) <= 15:
            terms.add(word)
    if 'AI' in terms and ('생성형AI' in compact or '생성형인공지능' in compact):
        terms.add('생성형AI')
    if '폐기물' in terms:
        terms.update(_WASTE.findall(compact))
    if '수소' in compact and _HYDROGEN.search(title):
        terms.add('수소')
    return terms


def agency_key(row):
    name = normalize_agency(row.get('agency'))
    return '' if name in ('미상', '미확인', '알수없음', '-', '기타') else name


def _candidate_prefixes(terms):
    """반복해서 독립적으로 나온 한글 표현을 양쪽 기간의 복합어에서도 확인한다."""
    counts = Counter(word for words in terms for word in words)
    prefixes = defaultdict(list)
    for word, n in counts.items():
        if n >= 3 and re.fullmatch('[가-힣]{3,}', word) and word not in _COMPOUNDS:
            prefixes[word[:3]].append(word)
    return prefixes


def _include_compounds(words, title, prefixes):
    # 세 글자 접두어 색인으로 제목마다 모든 후보를 다시 비교하는 일을 피한다.
    if not prefixes:
        return
    compact = ''.join((title or '').split())
    for i in range(len(compact) - 2):
        for word in prefixes.get(compact[i:i + 3], ()):
            if compact.startswith(word, i):
                words.add(word)


def _top_four(counts, labels=None):
    top = sorted(counts, key=lambda name: (-counts[name], name))[:4]
    return [dict(name=labels[name] if labels else name, count=counts[name]) for name in top]


def _details(name, indices, current, terms, agencies):
    issuers, related = Counter(), Counter()
    examples, labels = {}, {}
    maintenance = 0
    for i in indices:
        agency = agencies[i]
        if agency:
            issuers[agency] += 1
            labels.setdefault(agency, current[i]['agency'])
            if len(examples) < 4:
                examples.setdefault(agency, i)
        maintenance += int('유지관리' in terms[i] or '유지보수' in terms[i])
        related.update(terms[i])
    del related[name]
    chosen = list(examples.values())
    if len(chosen) < 4:
        chosen.extend([i for i in indices[:4] if i not in chosen][:4 - len(chosen)])
    return dict(issuers=_top_four(issuers, labels), related=_top_four(related),
                samples=[current[i] for i in chosen], maintenance=maintenance)


def rank_topics(current, previous, mode, *, hidden_topics=()):
    """비중 비교의 분모는 낱말이 없는 공고도 포함한 각 기간의 전체 공고 수다."""
    if mode not in ('popular', 'rising', 'new', 'legacy'):
        raise ValueError('지원하지 않는 공고명 분석 방식입니다.')
    total, before = len(current), len(previous)
    if not total or (not before and mode != 'popular'):
        return []

    terms = [extract_terms(row['title']) for row in current]
    prefixes = _candidate_prefixes(terms)
    agencies = [agency_key(row) for row in current]
    index = defaultdict(list)
    for i, words in enumerate(terms):
        _include_compounds(words, current[i]['title'], prefixes)
        # 순위와 함께 나온 표현에서만 숨긴다. 전체 공고 수와 다른 표현의 건수는 유지한다.
        words.difference_update(hidden_topics)
        for word in words:
            index[word].append(i)
    old_counts, old_agencies = Counter(), defaultdict(set)
    for row in previous:
        # 직전 기간에만 나온 낱말은 순위나 상세 정보에 필요하지 않다.
        words = extract_terms(row['title'])
        _include_compounds(words, row['title'], prefixes)
        matching = [word for word in words if word in index]
        if matching:
            old_counts.update(matching)
            agency = agency_key(row)
            if agency:
                for word in matching:
                    old_agencies[word].add(agency)

    ranked = []
    for word, indices in index.items():
        n, old = len(indices), old_counts[word]
        # 공통 분모를 곱한 차이로 비교하면 반올림에 따라 순위가 바뀌지 않는다.
        gain = n * before - old * total
        if mode != 'popular':
            if n < (3 if mode == 'legacy' else 5) or n <= old or gain <= 0:
                continue
            if (mode == 'new' and old) or (mode == 'rising' and not old):
                continue
        count = len({agencies[i] for i in indices if agencies[i]})
        if mode != 'popular' and count < 3:
            continue
        score = gain if mode == 'rising' else n
        ranked.append((-score, -count, word))

    result = []
    for _, negative_count, word in sorted(ranked)[:15]:
        n, old = len(index[word]), old_counts[word]
        result.append(dict(
            name=word, count=n, previous=old, agencies=-negative_count,
            previous_agencies=len(old_agencies[word]),
            share=round(100 * n / total, 2), previous_share=round(100 * old / before, 2) if before else None,
            **_details(word, index[word], current, terms, agencies)))
    return result
