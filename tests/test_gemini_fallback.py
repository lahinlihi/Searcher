"""
제안요청서 분석(document_analyzer.gemini_analyze) — 모델 폴백 회귀 테스트.

2026-12-03 운영: gemini-3.5-flash 가 `504 DEADLINE_EXCEEDED` 를 내자 '예상치 못한 오류'로 분류돼
gemini-2.5-flash 로 넘어가지 않고 곧바로 오류가 저장됐다. 서버 쪽 일시 오류(500/502/503/504)와
시간 초과는 다음 모델로 넘어가야 한다. Gemini 는 실제로 부르지 않는다.
"""
import json
import time

import pytest
from google import genai

import document_analyzer as da

GOOD = json.dumps({
    'summary': '요약', 'kpi': '해당 없음',
    'proposal_requirements': '해당 없음', 'special_notes': '해당 없음',
}, ensure_ascii=False)

ERR_504 = ("504 DEADLINE_EXCEEDED. {'error': {'code': 504, "
           "'message': 'Deadline expired before operation could complete.', "
           "'status': 'DEADLINE_EXCEEDED'}}")


def _install_fake(monkeypatch, behavior):
    """behavior: {모델명: 예외 문자열 또는 None(성공)}. 호출 순서를 calls 에 기록한다."""
    calls = []

    class _Resp:
        text = GOOD

    class _Models:
        def generate_content(self, model, contents, config=None):
            calls.append(model)
            err = behavior.get(model)
            if err:
                raise Exception(err)
            return _Resp()

    class _Client:
        def __init__(self, *a, **k):
            self.models = _Models()

    monkeypatch.setattr(genai, 'Client', _Client)
    monkeypatch.setattr(time, 'sleep', lambda *_: None)
    return calls


@pytest.mark.parametrize('err', [
    ERR_504,
    '500 INTERNAL. {"error": {"code": 500, "status": "INTERNAL"}}',
    '502 Bad Gateway',
    '503 UNAVAILABLE. The model is overloaded.',
    'The read operation timed out',
])
def test_transient_error_falls_back_to_next_model(monkeypatch, err):
    calls = _install_fake(monkeypatch, {'gemini-3.5-flash': err})
    out = da.gemini_analyze('본문 ' * 100, 'KEY', '공고', model_priority='quality')
    assert 'error' not in out, out
    assert out['_model'] == 'gemini-2.5-flash'
    assert calls == ['gemini-3.5-flash', 'gemini-2.5-flash']


def test_all_models_deadline_gives_timeout_message(monkeypatch):
    calls = _install_fake(monkeypatch, {'gemini-3.5-flash': ERR_504, 'gemini-2.5-flash': ERR_504})
    out = da.gemini_analyze('본문 ' * 100, 'KEY', '공고', model_priority='quality')
    assert calls == ['gemini-3.5-flash', 'gemini-2.5-flash']
    assert 'error' in out
    # 일일 한도 초과 문구로 잘못 안내하면 안 된다
    assert '할당량' not in out['error']
    assert '시간' in out['error']


def test_unknown_error_still_returns_immediately(monkeypatch):
    # 인증 오류처럼 다른 모델로 바꿔도 소용없는 오류는 그대로 즉시 반환
    calls = _install_fake(monkeypatch, {'gemini-3.5-flash': '400 INVALID_ARGUMENT. API key not valid'})
    out = da.gemini_analyze('본문 ' * 100, 'KEY', '공고', model_priority='quality')
    assert calls == ['gemini-3.5-flash']
    assert '[Gemini 오류]' in out['error']
