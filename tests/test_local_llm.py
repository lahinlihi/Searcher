"""
Local LLM(사내 Open WebUI) 어댑터와 엔진 선택 테스트.

2026-12-03 확인: 서버는 `/api/chat/completions`(OpenAI 호환 본문)이고 `/v1/...` 는 웹 화면 HTML 을 준다.
실제 서버는 부르지 않는다 — llm_local._post 를 바꿔 끼운다.
"""
import json
import time

import pytest
from google import genai

import document_analyzer as da
import llm_local


# ── 1. Gemini 후처리 고정 (추출 리팩터링 전후 동일해야 한다) ─────────────────

NESTED = {
    'summary': '서울시 AI 교육 플랫폼',
    'kpi': {'예산': '3억원', '연도': ['2026', '2027']},
    'proposal_requirements': ['요구 1', '요구 2', '해당 없음'],
    'special_notes': '**공동수급**\n- 불가\n- [실적] 걸러져야 함',
}


def _fake_gemini(monkeypatch, payload):
    class _Resp:
        text = json.dumps(payload, ensure_ascii=False)

    class _Models:
        def generate_content(self, model, contents, config=None):
            return _Resp()

    class _Client:
        def __init__(self, *a, **k):
            self.models = _Models()

    monkeypatch.setattr(genai, 'Client', _Client)
    monkeypatch.setattr(time, 'sleep', lambda *_: None)


def test_gemini_postprocess_golden(monkeypatch):
    _fake_gemini(monkeypatch, NESTED)
    out = da.gemini_analyze('본문 ' * 50, 'KEY', '공고', model_priority='quality')
    assert out['_model'] == 'gemini-3.5-flash'
    assert out['summary'] == '서울시 AI 교육 플랫폼'
    assert out['kpi'] == '- **예산**: 3억원\n**연도**\n- 2026\n- 2027'
    assert out['proposal_requirements'] == '- 요구 1\n- 요구 2'
    sn = out['special_notes']
    assert sn.startswith('**사업 구조 특이점**\n- 다년차 여부: 해당 없음')
    assert '[실적]' not in sn
    assert '**공동수급**' in sn


# ── 2. 어댑터 ────────────────────────────────────────────────────────────────

@pytest.fixture
def env(monkeypatch):
    monkeypatch.setenv('LOCAL_LLM_URL', 'http://llm.test:8080/')
    monkeypatch.setenv('LOCAL_LLM_API_KEY', 'sk-secret')
    monkeypatch.delenv('LOCAL_LLM_MODEL', raising=False)


def _reply(content):
    return {'choices': [{'message': {'content': content}}]}


def _capture(monkeypatch, content='{"a": 1}'):
    seen = {}

    def fake_post(url, headers, body, timeout):
        seen.update(url=url, headers=headers, body=body, timeout=timeout)
        return _reply(content)

    monkeypatch.setattr(llm_local, '_post', fake_post)
    return seen


def test_request_shape(env, monkeypatch):
    seen = _capture(monkeypatch)
    obj, model = llm_local.chat_json('안녕')
    assert obj == {'a': 1}
    assert model == 'ht-proposal-AI'          # 기본 모델
    assert seen['url'] == 'http://llm.test:8080/api/chat/completions'
    assert seen['headers']['Authorization'] == 'Bearer sk-secret'
    assert seen['body']['model'] == 'ht-proposal-AI'
    assert seen['body']['messages'] == [{'role': 'user', 'content': '안녕'}]
    assert seen['body']['response_format'] == {'type': 'json_object'}
    assert seen['body']['stream'] is False


def test_model_override_from_env_and_arg(env, monkeypatch):
    seen = _capture(monkeypatch)
    monkeypatch.setenv('LOCAL_LLM_MODEL', 'qwen3.6:35b-a3b')
    assert llm_local.chat_json('x')[1] == 'qwen3.6:35b-a3b'
    assert llm_local.chat_json('x', model='m2')[1] == 'm2'
    assert seen['body']['model'] == 'm2'


@pytest.mark.parametrize('content', [
    '{"a": 1}',
    '```json\n{"a": 1}\n```',
    '{"a": 1}\n\n설명을 덧붙인 꼬리',
    '<think>생각 중...</think>\n{"a": 1}',
])
def test_parses_messy_json(env, monkeypatch, content):
    _capture(monkeypatch, content)
    assert llm_local.chat_json('x')[0] == {'a': 1}


def test_list_top_level_is_returned_as_is(env, monkeypatch):
    # tender_brief 는 목록이 올 때를 스스로 처리한다 — 어댑터가 바꾸지 않는다
    _capture(monkeypatch, '[{"n": 1}]')
    assert llm_local.chat_json('x')[0] == [{'n': 1}]


def test_non_json_raises(env, monkeypatch):
    _capture(monkeypatch, '죄송합니다. 답할 수 없습니다.')
    with pytest.raises(llm_local.LocalLLMError):
        llm_local.chat_json('x')


def test_empty_content_raises(env, monkeypatch):
    _capture(monkeypatch, '')
    with pytest.raises(llm_local.LocalLLMError):
        llm_local.chat_json('x')


def test_missing_url_raises(monkeypatch):
    monkeypatch.setenv('LOCAL_LLM_URL', '')
    monkeypatch.setattr(llm_local, '_load_env', lambda: None)
    with pytest.raises(llm_local.LocalLLMError, match='LOCAL_LLM_URL'):
        llm_local.chat_json('x')


def test_error_message_never_contains_key(env, monkeypatch):
    def boom(url, headers, body, timeout):
        raise RuntimeError('401 Unauthorized for Bearer sk-secret')

    monkeypatch.setattr(llm_local, '_post', boom)
    with pytest.raises(llm_local.LocalLLMError) as ei:
        llm_local.chat_json('x')
    assert 'sk-secret' not in str(ei.value)


# ── 3. 엔진 선택 ─────────────────────────────────────────────────────────────

def _settings(tmp_path, monkeypatch, data):
    p = tmp_path / 'settings.json'
    p.write_text(json.dumps(data), encoding='utf-8')
    monkeypatch.setattr(llm_local, 'SETTINGS_FILE', str(p))


def test_engine_default_is_gemini(tmp_path, monkeypatch):
    _settings(tmp_path, monkeypatch, {})
    assert llm_local.engine() == 'gemini'
    assert llm_local.is_local() is False


def test_engine_local_and_garbage(tmp_path, monkeypatch):
    _settings(tmp_path, monkeypatch, {'ai_engine': 'local'})
    assert llm_local.is_local() is True
    _settings(tmp_path, monkeypatch, {'ai_engine': 'whatever'})
    assert llm_local.engine() == 'gemini'


def test_engine_missing_file_is_gemini(tmp_path, monkeypatch):
    monkeypatch.setattr(llm_local, 'SETTINGS_FILE', str(tmp_path / 'none.json'))
    assert llm_local.engine() == 'gemini'


# ── 4. 호출부 연결 ───────────────────────────────────────────────────────────

class _NoGemini:
    def __init__(self, *a, **k):
        raise AssertionError('local 엔진인데 Gemini 가 호출됨')


def _force_local(monkeypatch, content='{"items": []}'):
    monkeypatch.setattr(llm_local, 'is_local', lambda: True)
    monkeypatch.setattr(genai, 'Client', _NoGemini)
    calls = []

    def fake_chat(prompt, model=None, timeout=None):
        calls.append(prompt)
        return json.loads(content), 'ht-proposal-AI'

    monkeypatch.setattr(llm_local, 'chat_json', fake_chat)
    return calls


def test_insight_call_uses_local(monkeypatch):
    import insight
    calls = _force_local(monkeypatch, '{"x": 1}')
    assert insight._call('P') == ({'x': 1}, 'ht-proposal-AI')
    assert calls == ['P']


def test_insight_call_local_failure_returns_none(monkeypatch):
    import insight
    monkeypatch.setattr(llm_local, 'is_local', lambda: True)
    monkeypatch.setattr(genai, 'Client', _NoGemini)
    monkeypatch.setattr(time, 'sleep', lambda *_: None)

    def bad(*a, **k):
        raise llm_local.LocalLLMError('연결 실패')

    monkeypatch.setattr(llm_local, 'chat_json', bad)
    assert insight._call('P') == (None, None)


def test_tender_brief_call_uses_local(monkeypatch):
    import tender_brief
    calls = _force_local(monkeypatch, '{"items": [1]}')
    assert tender_brief._call('P') == ({'items': [1]}, 'ht-proposal-AI')
    assert calls == ['P']


def test_rfp_analysis_local_needs_no_gemini_key(monkeypatch):
    calls = _force_local(monkeypatch, json.dumps(NESTED, ensure_ascii=False))
    out = da._route_analyze('본문 ' * 50, None, None, '공고', model_priority='quality')
    assert 'error' not in out, out
    assert out['_model'] == 'ht-proposal-AI'
    assert out['kpi'] == '- **예산**: 3억원\n**연도**\n- 2026\n- 2027'
    assert out['special_notes'].startswith('**사업 구조 특이점**')
    assert len(calls) == 1


def test_rfp_analysis_local_error_is_reported_not_swallowed(monkeypatch):
    monkeypatch.setattr(llm_local, 'is_local', lambda: True)
    monkeypatch.setattr(genai, 'Client', _NoGemini)

    def bad(*a, **k):
        raise llm_local.LocalLLMError('연결 실패')

    monkeypatch.setattr(llm_local, 'chat_json', bad)
    out = da._route_analyze('본문', None, None, '공고')
    assert '[Local LLM' in out['error'] and '연결 실패' in out['error']
