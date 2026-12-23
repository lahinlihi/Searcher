"""상세 화면의 '왜 이 점수?' — 걸린 키워드 설명이 실제 키워드 점수와 같은 규칙인지, 구간 색이 맞는지."""
from types import SimpleNamespace

import pytest

import relevance
import scoring

KW = ['프로그램', '미래', '기술', 'AI', '교육']


def _t(title, status='등록공고'):
    return SimpleNamespace(title=title, agency='기관', demand_agency=None, status=status)


def test_explain_matches_score_rule():
    t = _t('광진미래기술체험관 프로그램 운영 및 관리 용역')
    got = {m['keyword']: m['weight'] for m in scoring.explain_keywords(t, KW, ['AI'])}
    assert got == {'프로그램': 1.0, '미래': 0.5, '기술': 0.5}


def test_explain_weights_reproduce_keyword_score():
    """설명의 가중치 합 × 밀도 보정 × 10 이 `_score_and_type` 의 키워드 점수와 같다 (규칙이 갈라지지 않게)."""
    t = _t('광진미래기술체험관 프로그램 운영 및 관리 용역')
    _, _, kw_raw, _, _ = scoring._score_and_type(t, KW, None, None, ['AI'])
    cleaned = scoring._clean_title_for_scoring(t.title, t.agency)
    wc = max(4, len([w for w in cleaned.split() if len(w) >= 2]))
    total = sum(m['weight'] for m in scoring.explain_keywords(t, KW, ['AI']))
    assert round(min(total / wc ** 0.25 * 10, 45), 1) == kw_raw


def test_core_keyword_counts_double():
    m = scoring.explain_keywords(_t('AI 교육 운영'), KW, ['AI'])
    assert {x['keyword']: (x['core'], x['weight']) for x in m} == {'AI': (True, 2.0), '교육': (False, 1.0)}


@pytest.mark.parametrize('t', [_t('결과', status='결과공고'), _t('')])
def test_explain_empty_when_not_scored(t):
    assert scoring.explain_keywords(t, KW, None) == []
    assert scoring.explain_keywords(_t('AI 교육'), [], None) == []


@pytest.mark.parametrize('score,code', [(100, 'top'), (85, 'top'), (84.9, 'good'), (65, 'good'), (64.9, 'mid'),
                                        (45, 'mid'), (44.9, 'low'), (0, 'low'), (None, 'low')])
def test_fit_band(score, code):
    assert relevance.fit_band(score)[0] == code
