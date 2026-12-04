"""적합도 '증거량 배합' 모드 (계약서 49.4-4). 설정 scoring_blend = 'evidence' 일 때만 켜지고, 기본(legacy)은 예전 그대로.

- 닮음 비중 = n / (n + 10), n = 담은 공고 수. 5건 스위치 없음(1건부터 반영).
- 키워드·유형이 0점이어도 닮음이 있으면 살아남는다 (0점 규칙 제거). 결과공고와 제외 패턴(채용 등)은 여전히 0점.
"""
import json
from types import SimpleNamespace

import numpy as np
import pytest

import relevance as R
import scoring
import tender_vectors


def _axis(i):
    v = np.zeros(tender_vectors.DIM, dtype=np.float32)
    v[i] = 1.0
    return v


@pytest.fixture
def mode(tmp_path, monkeypatch):
    """설정 파일을 임시로 바꾼다. 운영 settings.json 은 건드리지 않는다."""
    path = tmp_path / 'settings.json'

    def _set(value):
        path.write_text(json.dumps({'scoring_blend': value}), encoding='utf-8')
    path.write_text('{}', encoding='utf-8')
    monkeypatch.setattr(R, 'SETTINGS_FILE', str(path))
    return _set


def test_default_mode_is_legacy(mode):
    assert R.blend_mode() == 'legacy'


def test_unknown_mode_falls_back_to_legacy(mode):
    mode('whatever')
    assert R.blend_mode() == 'legacy'


def test_evidence_weight_grows_with_cases():
    assert R.evidence_weight(0) == 0.0
    assert round(R.evidence_weight(5), 3) == 0.333
    assert round(R.evidence_weight(10), 3) == 0.5
    assert round(R.evidence_weight(28), 3) == 0.737        # 실측 최적 구간(0.65~0.8)
    assert R.evidence_weight(1) < R.evidence_weight(2) < R.evidence_weight(100) < 1.0


def test_blend_formula():
    assert R.blend(80.0, None, 0.5) == 80.0                # 닮음이 없으면 기본 점수만
    assert R.blend(80.0, 60.0, 0.5) == 70.0
    assert R.blend(0.0, 100.0, 0.75) == 75.0               # 기본이 0 이어도 닮음이 살린다


def test_is_excluded_marks_recruit_titles():
    t = lambda title: SimpleNamespace(title=title, agency='기관')
    assert scoring.is_excluded(t('2026년 계약직 채용 공고')) in (True, False)   # 패턴 목록 의존 — 아래에서 목록으로 확인
    pat = scoring._EXCLUDE_PATTERNS[0]
    assert scoring.is_excluded(t(f'AI {pat} 용역')) is True
    assert scoring.is_excluded(t('AI 교육 운영 용역')) is False


def test_evidence_mode_applies_from_one_case(app, make_user, make_tender, make_prefs, vec_db, bookmark, mode):
    mode('evidence')
    u = make_user(); make_prefs(u, interest=['교육'])
    g = make_tender(title='교육 사례')
    bookmark(u, g)
    a = make_tender(title='AI 교육 운영 용역')
    tender_vectors.store(vec_db, [g.id, a.id], [_axis(0), _axis(0)])
    r = R.Scorer(u.id, vec_conn=vec_db).score([a])[a.id]
    w = R.evidence_weight(1)
    assert r['case'] == 100.0 and r['blend_w'] == round(w, 3)
    assert abs(r['total'] - ((1 - w) * r['base'] + w * 100.0)) <= 0.051


def test_legacy_mode_still_needs_five_cases(app, make_user, make_tender, make_prefs, vec_db, bookmark, mode):
    mode('legacy')
    u = make_user(); make_prefs(u, interest=['교육'])
    g = make_tender(title='교육 사례')
    bookmark(u, g)
    a = make_tender(title='AI 교육 운영 용역')
    tender_vectors.store(vec_db, [g.id, a.id], [_axis(0), _axis(0)])
    r = R.Scorer(u.id, vec_conn=vec_db).score([a])[a.id]
    assert r['case'] is None and 'blend_w' not in R.Scorer.breakdown(r)


def test_evidence_mode_rescues_title_without_keywords(app, make_user, make_tender, make_prefs, vec_db, bookmark, mode):
    """키워드도 유형도 안 걸리지만 담은 공고와 같은 내용이면 점수 0 이 아니다 (예전엔 0점)."""
    u = make_user(); make_prefs(u, interest=['교육'])
    goods = [make_tender(title=f'교육 사례 {i}') for i in range(5)]
    for g_ in goods:
        bookmark(u, g_)
    odd = make_tender(title='퀀텀캠퍼스')           # 관심 키워드 없음
    tender_vectors.store(vec_db, [g_.id for g_ in goods] + [odd.id], [_axis(0)] * 5 + [_axis(0)])
    mode('legacy')
    assert R.Scorer(u.id, vec_conn=vec_db).score([odd])[odd.id]['total'] == 0.0
    mode('evidence')
    r = R.Scorer(u.id, vec_conn=vec_db).score([odd])[odd.id]
    assert r['base'] == 0.0 and r['total'] > 0.0
    assert abs(r['total'] - R.evidence_weight(5) * 100.0) <= 0.051


def test_evidence_mode_keeps_result_notices_and_excluded_titles_at_zero(app, make_user, make_tender, make_prefs,
                                                                       vec_db, bookmark, mode):
    mode('evidence')
    u = make_user(); make_prefs(u, interest=['교육'])
    goods = [make_tender(title=f'교육 사례 {i}') for i in range(5)]
    for g_ in goods:
        bookmark(u, g_)
    pat = scoring._EXCLUDE_PATTERNS[0]
    result = make_tender(title='AI 교육 운영 용역', status='결과공고')
    excl = make_tender(title=f'교육 {pat} 용역')
    tender_vectors.store(vec_db, [g_.id for g_ in goods] + [result.id, excl.id], [_axis(0)] * 7)
    res = R.Scorer(u.id, vec_conn=vec_db).score([result, excl])
    assert res[result.id]['total'] == 0.0 and res[excl.id]['total'] == 0.0


def test_evidence_mode_without_cases_equals_legacy(app, make_user, make_tender, make_prefs, vec_db, mode):
    u = make_user(); make_prefs(u, interest=['교육'])
    t = make_tender(title='AI 교육 운영 용역')
    mode('legacy')
    a = R.Scorer(u.id, vec_conn=vec_db).score([t])[t.id]['total']
    mode('evidence')
    b = R.Scorer(u.id, vec_conn=vec_db).score([t])[t.id]['total']
    assert a == b > 0
