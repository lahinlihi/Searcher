"""
사내 Local LLM(Open WebUI) 어댑터 — "프롬프트 → JSON" 호출 하나만 제공한다.

AI 를 쓰는 곳(document_analyzer, insight, tender_brief)이 모두 "프롬프트를 주고 JSON 을 받는다"는
같은 일을 하므로, 엔진이 Local 일 때는 이 모듈의 chat_json() 으로 보낸다.

확인된 사실 (2026-12-03, 실제 서버에 단일 요청):
  - 주소 `LOCAL_LLM_URL` 는 Open WebUI. `/v1/...` 는 웹 화면 HTML 을 돌려주고,
    API 는 `/api/models`, `/api/chat/completions` (OpenAI 호환 본문, Bearer 인증).
  - 범용 모델 qwen3.6:35b-a3b 는 `think:false`·`reasoning_effort:none` 모두 무시하고
    간단한 요청에도 약 1,800~2,000토큰을 '생각'에 써서 20초 남짓 걸렸다.
  - 사내에서 추론을 꺼 둔 `ht-proposal-AI` 는 같은 요청에 1.5초, 39토큰.  → 기본 모델.

설정 (.env — 코드·로그에 값을 쓰지 않는다):
  LOCAL_LLM_URL       예) http://192.168.50.46:8080
  LOCAL_LLM_API_KEY   Open WebUI API 키
  LOCAL_LLM_MODEL     (선택) 기본 ht-proposal-AI
엔진 선택은 data/settings.json 의 `ai_engine` ('gemini' 기본 | 'local').
"""
import json
import os
import re

SETTINGS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'data', 'settings.json')
DEFAULT_MODEL = 'ht-proposal-AI'
DEFAULT_TIMEOUT = 300          # 초. 로컬 모델은 첫 호출에 모델을 올리느라 오래 걸릴 수 있다
ENGINES = ('gemini', 'local')


class LocalLLMError(Exception):
    """Local LLM 호출 실패. 메시지에는 키를 넣지 않는다."""


# ── 엔진 선택 ────────────────────────────────────────────────────────────────

def engine():
    """현재 AI 엔진. 설정 파일을 매번 읽는다 — 정기 작업(뉴스레터 등)은 서버와 다른 프로세스라
    서버 메모리의 설정을 볼 수 없고, 읽기만 하므로 settings_manager 의 쓰기 규칙과 충돌하지 않는다."""
    try:
        with open(SETTINGS_FILE, encoding='utf-8') as f:
            value = json.load(f).get('ai_engine', 'gemini')
    except (OSError, ValueError):
        return 'gemini'
    return value if value in ENGINES else 'gemini'


def is_local():
    return engine() == 'local'


# ── 접속 정보 ────────────────────────────────────────────────────────────────

_env_loaded = False


def _load_env():
    """app.py 밖(정기 작업 스크립트)에서도 .env 를 읽도록 한 번만 불러온다."""
    global _env_loaded
    if _env_loaded:
        return
    _env_loaded = True
    try:
        from dotenv import load_dotenv
        load_dotenv(os.path.join(os.path.dirname(os.path.abspath(__file__)), '.env'))
    except ImportError:
        pass


def _setting(name):
    value = os.environ.get(name, '')
    if not value:
        _load_env()
        value = os.environ.get(name, '')
    return value.strip()


def base_url():
    url = _setting('LOCAL_LLM_URL')
    if not url:
        raise LocalLLMError('LOCAL_LLM_URL 이 .env 에 설정되어 있지 않습니다.')
    return url.rstrip('/')


def model_name():
    return _setting('LOCAL_LLM_MODEL') or DEFAULT_MODEL


# ── 호출 ─────────────────────────────────────────────────────────────────────

def _post(url, headers, body, timeout):
    """HTTP POST(JSON). 테스트에서 바꿔 끼우는 지점."""
    import urllib.request
    req = urllib.request.Request(url, json.dumps(body).encode('utf-8'), headers, method='POST')
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read())


def parse_json_text(raw):
    """모델 응답 문자열에서 첫 JSON 값을 꺼낸다 (<think> 블록, 코드펜스, 뒤따르는 설명 허용)."""
    text = re.sub(r'<think>.*?</think>', '', raw or '', flags=re.DOTALL).strip()
    if text.startswith('```'):
        text = re.sub(r'^```[a-zA-Z]*\n?', '', text)
        text = re.sub(r'\n?```\s*$', '', text)
    if not text:
        raise LocalLLMError('Local LLM 이 빈 응답을 돌려줬습니다.')
    try:
        return json.loads(text)
    except ValueError:
        pass
    try:
        value, _ = json.JSONDecoder().raw_decode(text)
        return value
    except ValueError:
        pass
    # 앞에 설명이 붙은 경우: 첫 '{' 또는 '[' 부터 읽는다
    m = re.search(r'[\[{]', text)
    if m:
        try:
            value, _ = json.JSONDecoder().raw_decode(text[m.start():])
            return value
        except ValueError:
            pass
    raise LocalLLMError(f'Local LLM 응답을 JSON 으로 읽지 못했습니다: {text[:80]!r}')


def chat_json(prompt, model=None, timeout=None):
    """프롬프트를 보내고 (파싱된 JSON, 모델명) 을 돌려준다. 실패하면 LocalLLMError."""
    url = base_url() + '/api/chat/completions'
    key = _setting('LOCAL_LLM_API_KEY')
    model = model or model_name()
    headers = {'Content-Type': 'application/json'}
    if key:
        headers['Authorization'] = f'Bearer {key}'
    body = {
        'model': model,
        'messages': [{'role': 'user', 'content': prompt}],
        'response_format': {'type': 'json_object'},
        'temperature': 0.1,
        'stream': False,
    }
    try:
        data = _post(url, headers, body, timeout or DEFAULT_TIMEOUT)
    except Exception as e:                       # 네트워크·HTTP·디코딩 오류 전부
        msg = str(e)
        if key:
            msg = msg.replace(key, '***')
        raise LocalLLMError(f'Local LLM 호출 실패: {msg[:200]}') from None
    try:
        content = data['choices'][0]['message']['content']
    except (KeyError, IndexError, TypeError):
        raise LocalLLMError('Local LLM 응답 형식이 예상과 다릅니다.') from None
    return parse_json_text(content), model
