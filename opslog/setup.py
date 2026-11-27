"""로그 설정 — 날짜별로 넘어가는 파일 세 개.

    logs/app.log     사람이 읽는 한 줄 글 (INFO 이상)
    logs/app.jsonl   한 줄에 JSON 한 건 — 검색·화면용 (INFO 이상)
    logs/error.log   WARNING 이상만

자정에 app.log → app.log.2026-11-27 처럼 넘어간다. 서버를 다시 띄워도 이어 쓴다(덮어쓰지 않는다).
보관: 일반 KEEP_DAYS 일, 오류 KEEP_DAYS_ERROR 일 — purge_old 가 파일 이름의 날짜로 지운다.
로그를 쓸 수 없어도 서버는 떠야 하므로, 여기의 어떤 함수도 예외를 밖으로 내지 않는다.
"""
import json
import logging
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from logging.handlers import TimedRotatingFileHandler

from . import context, redact

KST = timezone(timedelta(hours=9))
KEEP_DAYS = 30
KEEP_DAYS_ERROR = 180
ROOT = 'hs'

_OWN = '_hs_handler'
_DATED = re.compile(r'^(app\.log|app\.jsonl|error\.log)\.(\d{4}-\d{2}-\d{2})$')


def _ts(record):
    return datetime.fromtimestamp(record.created, KST)


def _exc_text(record):
    if record.exc_info:
        return logging.Formatter().formatException(record.exc_info)
    return None


class TextFormatter(logging.Formatter):
    """2026-11-27 16:03:33.120 INFO hs.crawl [run=ab12] 메시지"""

    def format(self, record):
        ids = ' '.join(f'{k}={v}' for k, v in (('req', context.request_id.get()), ('run', context.run_id.get())) if v)
        line = (f"{_ts(record).strftime('%Y-%m-%d %H:%M:%S.%f')[:-3]} {record.levelname} {record.name} "
                f"{'[' + ids + '] ' if ids else ''}{record.getMessage()}")
        exc = _exc_text(record)
        return line + ('\n' + exc if exc else '')


class JsonFormatter(logging.Formatter):
    def format(self, record):
        extra = getattr(record, 'hs_extra', None) or {}
        d = {
            'ts': _ts(record).isoformat(timespec='milliseconds'),
            'level': record.levelname,
            'logger': record.name,
            'event': getattr(record, 'hs_event', None),
            'msg': record.getMessage(),
            'request_id': context.request_id.get(),
            'run_id': context.run_id.get(),
            'user_id': context.user_id.get(),
            'extra': redact.scrub(extra),
            'exc': _exc_text(record),
        }
        return json.dumps(d, ensure_ascii=False, default=str)


def _own_handlers(logger):
    return [h for h in logger.handlers if getattr(h, _OWN, False)]


def shutdown():
    """붙여 둔 핸들러를 닫고 뗀다 (서버 종료, 테스트 정리)."""
    logger = logging.getLogger(ROOT)
    for h in _own_handlers(logger):
        try:
            logger.removeHandler(h)
            h.close()
        except Exception:
            pass


def configure(log_dir='logs', level=logging.INFO):
    """로그 파일을 붙인다. 여러 번 불러도 한 벌만 붙는다.

    디렉터리를 만들 수 없으면 False — 그때는 표준 오류로만 내보낸다(서버는 계속 뜬다).
    """
    logger = logging.getLogger(ROOT)
    logger.setLevel(level)
    logger.propagate = False
    shutdown()
    try:
        os.makedirs(log_dir, exist_ok=True)
        specs = (('app.log', TextFormatter(), level),
                 ('app.jsonl', JsonFormatter(), level),
                 ('error.log', TextFormatter(), logging.WARNING))
        handlers = []
        for name, fmt, lv in specs:
            h = TimedRotatingFileHandler(os.path.join(log_dir, name), when='midnight', encoding='utf-8', delay=True)
            h.setFormatter(fmt)
            h.setLevel(lv)
            setattr(h, _OWN, True)
            handlers.append(h)
        for h in handlers:
            logger.addHandler(h)
        return True
    except Exception as e:
        # 원래의 표준 오류로 쓴다 — 표준 출력을 받아 넘기는 층(capture)을 거치면 되먹임이 생긴다
        h = logging.StreamHandler(sys.__stderr__)
        h.setFormatter(TextFormatter())
        setattr(h, _OWN, True)
        logger.addHandler(h)
        try:
            sys.__stderr__.write(f'[로그] 로그 폴더를 쓸 수 없습니다 — 표준 오류로만 남깁니다: {type(e).__name__}: {e}\n')
        except Exception:
            pass
        return False


def purge_old(log_dir='logs', now=None):
    """보관 기한이 지난 날짜별 파일을 지운다. 지운 파일 수를 돌려준다."""
    now = now or datetime.now()
    removed = 0
    try:
        names = os.listdir(log_dir)
    except OSError:
        return 0
    for name in names:
        m = _DATED.match(name)
        if not m:
            continue
        try:
            day = datetime.strptime(m.group(2), '%Y-%m-%d')
            keep = KEEP_DAYS_ERROR if m.group(1) == 'error.log' else KEEP_DAYS
            if (now - day).days > keep:
                os.remove(os.path.join(log_dir, name))
                removed += 1
        except (ValueError, OSError):
            continue
    return removed
