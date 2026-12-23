"""공고명 추출과 순위는 저장된 공고를 추가 요청 없이 비교한다."""
import pytest

from market.terms import extract_terms, rank_topics


def notices(title, n, agencies=('서울시', '한전', '경상북도')):
    return [dict(id=i, title=title, agency=agencies[i % len(agencies)], url=f'/tender/{i}',
                 basis='inferred', field='기술용역', evidence='', original='') for i in range(n)]


@pytest.mark.parametrize('title', ['전기안전관리대행', '전기안전관리자', '전기 안전 관리 용역'])
def test_compounds_are_found_across_word_boundaries(title):
    assert '전기안전관리' in extract_terms(title)


def test_discovers_terms_outside_dictionary_and_ignores_boilerplate():
    terms = extract_terms('[긴급] 2027학년도 해양바이오마커 해양바이오마커 입찰공고 (수의계약)')
    assert terms == {'해양바이오마커'}
    assert {'통합관제', '공동참여기관 모집'} <= extract_terms(
        '경남 마산 디지털 통합관제센터 구축사업 공동참여기관 모집 공고')
    assert {'재해예방', '기술지도'} <= extract_terms('건설재해예방 기술지도용역')
    assert extract_terms('') == set()
    assert extract_terms('관리용역 운영용역 위탁처리용역 보수용역') == set()
    assert extract_terms('청소대행용역') == {'청소대행'}


def test_english_acronyms_and_korean_synonyms():
    assert 'AI' in extract_terms('AI기반 인공 지능')
    assert 'AI' in extract_terms('생성형 인공지능')
    assert '생성형AI' in extract_terms('생성형 ai 기반')
    assert 'AI' not in extract_terms('KRAIL BRAIN MAIN DATA')
    assert extract_terms('인공지능(AI) 생성형 AI') == {'AI', '생성형AI'}
    assert {'수소', '전기차'} <= extract_terms('수소 충전 및 전기차 충전')
    assert '수소' not in extract_terms('연수소 운영')


def test_cooccurrence_includes_specific_activities_within_broad_categories():
    assert {'폐기물', '생활폐기물'} <= extract_terms('생활 폐기물 처리용역')
    assert {'폐기물', '건설폐기물'} <= extract_terms('건설폐기물처리용역')


def test_popular_counts_notices_not_occurrences_and_normalizes_issuers():
    rows = notices('통합관제센터 통합관제 유지 보수', 5, ('한전(주)', '한 전', '공단', '서울시', '미상'))
    rows += notices('통합관제센터 구축', 1, ('',))
    items = rank_topics(rows, [], 'popular')
    first = items[0]
    assert first['name'] == '통합관제'
    assert (first['count'], first['share'], first['previous_share']) == (6, 100.0, None)
    assert first['agencies'] == 3 and first['maintenance'] == 5
    assert first['issuers'][0]['count'] == 2
    assert {'name': '유지보수', 'count': 5} in first['related']
    assert [s['id'] for s in first['samples']][:3] == [0, 2, 3]
    assert first['samples'][0] == rows[0]
    assert len(first['samples']) <= 4


def test_growth_uses_both_share_and_count_and_ranks_by_share_gain():
    previous = notices('통합관제', 4) + notices('디지털트윈', 2) + notices('기술지도', 1) + notices('', 3)
    now = notices('통합관제', 6) + notices('디지털트윈', 7) + notices('기술지도', 6) + notices('', 1)
    topics = rank_topics(now, previous, 'rising')
    assert [t['name'] for t in topics] == ['기술지도', '디지털트윈']
    assert topics[0]['previous_agencies'] == 1
    assert topics[0]['share'] == 30.0 and topics[0]['previous_share'] == 10.0
    assert not rank_topics(notices('도시광산', 5), notices('도시광산', 5) + notices('', 10), 'rising')


def test_new_and_rising_are_separate_and_require_minimum_evidence():
    now = (notices('도시광산', 5) + notices('전기 안전 관리', 6)
           + notices('초전도체', 4) + notices('나노소재', 8, ('한전', '(주)한전', '미확인')))
    old = notices('전기안전관리대행', 1) + notices('', 20)
    assert [t['name'] for t in rank_topics(now, old, 'new')] == ['도시광산']
    assert [t['name'] for t in rank_topics(now, old, 'rising')] == ['전기안전관리']
    assert not rank_topics(now, [], 'new')
    assert not rank_topics(now, [], 'rising')
    with pytest.raises(ValueError):
        rank_topics(now, old, 'typo')


def test_legacy_mode_preserves_three_issuer_minimum():
    now = notices('도시광산 통합관제센터 유지보수', 3) + notices('집중사업', 5, ('서울시',))
    topics = {r['name']: r for r in rank_topics(now, notices('도시광산', 1) + notices('', 2), 'legacy')}
    assert topics['도시광산']['previous'] == 1
    assert topics['통합관제']['maintenance'] == 3
    assert '집중사업' not in topics


def test_current_korean_candidate_checks_both_periods_for_spaced_and_longer_forms():
    current = notices('해양바이오마커', 5) + notices('해양 바이오 마커', 1)
    previous = notices('부산해양바이오마커용역', 1) + notices('', 10)
    assert not rank_topics(current, previous, 'new')
    index = {r['name']: r for r in rank_topics(current, previous, 'rising')}
    assert (index['해양바이오마커']['count'], index['해양바이오마커']['previous']) == (6, 1)


def test_english_substring_crossing_words_does_not_fake_a_past_occurrence():
    previous = notices('SOLIDWORKS Professional 유지보수', 10)
    assert [t['name'] for t in rank_topics(notices('KSP', 5), previous, 'new')] == ['KSP']


@pytest.mark.parametrize('tail', ['...', '…', '...  '])
def test_clipped_last_word_cannot_seed_a_spurious_topic(tail):
    current = (notices('하천시설물 유지보' + tail, 3) + notices('유지관' + tail, 3)
               + notices('정보시스템 유지보수', 5) + notices('유지관리', 4))
    previous = notices('유지보' + tail, 2) + notices('유지보수', 3)
    results = {t['name']: t for t in rank_topics(current, previous, 'popular')}
    assert not {'유지보', '유지관'} & results.keys()
    assert (results['유지보수']['count'], results['유지보수']['previous']) == (5, 3)
    assert results['유지관리']['count'] == 4
    assert results['정보시스템']['related'] == [dict(name='유지보수', count=5)]
    assert extract_terms('도시광산 유지보수' + tail) == {'도시광산', '유지보수'}
    assert extract_terms('도시광산' + tail + ' 계속') == {'도시광산'}


@pytest.mark.parametrize('mode', ['popular', 'rising', 'new', 'legacy'])
def test_hidden_topics_refill_rank_and_leave_other_terms_intact(mode):
    rows = notices('유지보수 정보시스템', 9) + notices('유지관리', 7)
    for letter in '가나다라마바사아자차카타파하':
        rows += notices('시험주제' + letter, 5)
    old = notices('', 100)
    if mode == 'rising':
        old += rows[::5]
    result = rank_topics(rows, old, mode, hidden_topics={'유지보수'})
    assert len(result) == 15
    assert all(t['name'] != '유지보수' and '유지보수' not in {v['name'] for v in t['related']}
               for t in result)
    assert next(t['count'] for t in result if t['name'] == '정보시스템') == 9
    assert next(t['count'] for t in result if t['name'] == '유지관리') == 7
