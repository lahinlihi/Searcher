"""지금 처리 중인 요청·작업·사용자 — 그 안에서 남는 모든 로그 줄에 함께 찍힌다."""
import uuid
from contextvars import ContextVar

request_id: ContextVar = ContextVar('hs_request_id', default=None)
run_id: ContextVar = ContextVar('hs_run_id', default=None)
user_id: ContextVar = ContextVar('hs_user_id', default=None)


def new_id():
    return uuid.uuid4().hex[:12]
