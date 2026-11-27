"""로그에 남기면 안 되는 값을 가린다 — 비밀번호, 키, 토큰, 쿠키, 메일 주소."""
import re

_SECRET_KEY = re.compile(r'password|passwd|secret|token|key|cookie|authorization', re.I)
_EMAIL = re.compile(r'^([^@\s]{1,2})[^@\s]*(@[^@\s]+\.[^@\s]+)$')


def scrub(value):
    """dict/list 를 따라 내려가며 이름이 비밀값처럼 보이는 항목의 값을 *** 로 바꾼다."""
    if isinstance(value, dict):
        return {k: ('***' if isinstance(k, str) and _SECRET_KEY.search(k) else scrub(v)) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [scrub(v) for v in value]
    return value


_SECRET_IN_TEXT = re.compile(r'(?i)\b(password|passwd|secret|token|api[_-]?key|authorization|cookie)\b(\s*[=:]\s*)\S+')


def scrub_text(s):
    """글 안의 'password=값' 같은 조각에서 값을 가린다."""
    return _SECRET_IN_TEXT.sub(r'\1\2***', s or '')


def mask_email(s):
    """someone@example.com → so***@example.com. 주소가 아니면 그대로."""
    m = _EMAIL.match(s or '')
    return f'{m.group(1)}***{m.group(2)}' if m else s
