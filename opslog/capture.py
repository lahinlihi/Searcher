"""표준 출력·표준 오류를 로그로 받아 넘긴다.

이 프로젝트의 기록은 거의 전부 print() 다(424곳). 그것들을 한꺼번에 고치지 않고도 시각·수준과 함께
파일에 남도록, sys.stdout / sys.stderr 를 감싼다. 원래 가던 곳(server_restart.log)에도 그대로 쓴다.

줄에 '실패·오류·Traceback' 같은 낱말이 있으면 ERROR, '경고·무시' 면 WARNING 으로 올린다 — 어림이다.
제대로 된 수준은 그 자리를 logging 으로 바꿀 때 붙는다.
"""
import logging
import re
import sys
import threading

from .setup import ROOT

_ERROR = re.compile(r'실패|오류|Error|Traceback|Exception')
_WARN = re.compile(r'경고|WARNING|Warning|무시')
_busy = threading.local()          # 로그를 쓰는 중에 다시 들어온 출력은 받아 넘기지 않는다 (되먹임 방지)
_originals = {}


def _guess(line, floor):
    if _ERROR.search(line):
        return logging.ERROR
    if _WARN.search(line):
        return logging.WARNING
    return floor


class Tee:
    def __init__(self, stream, logger_name, floor):
        self._stream = stream
        self._logger = logging.getLogger(f'{ROOT}.{logger_name}')
        self._floor = floor
        self._buf = ''
        self._lock = threading.Lock()

    def write(self, s):
        try:
            n = self._stream.write(s)
        except Exception:
            n = len(s) if isinstance(s, str) else 0
        if getattr(_busy, 'on', False) or not isinstance(s, str):
            return n
        with self._lock:
            self._buf += s
            *lines, self._buf = self._buf.split('\n')
        self._emit(lines)
        return n

    def _emit(self, lines):
        _busy.on = True
        try:
            for line in lines:
                line = line.rstrip('\r')
                if line.strip():
                    self._logger.log(_guess(line, self._floor), line)
        except Exception:
            pass
        finally:
            _busy.on = False

    def flush(self):
        try:
            self._stream.flush()
        except Exception:
            pass

    def drain(self):
        """줄바꿈 없이 남아 있는 마지막 조각까지 내보낸다."""
        with self._lock:
            rest, self._buf = self._buf, ''
        self._emit([rest])

    def __getattr__(self, name):
        return getattr(self._stream, name)


def install():
    """sys.stdout → hs.stdout(INFO), sys.stderr → hs.stderr(WARNING). 여러 번 불러도 한 겹이다."""
    if not isinstance(sys.stdout, Tee):
        _originals['stdout'] = sys.stdout
        sys.stdout = Tee(sys.stdout, 'stdout', logging.INFO)
    if not isinstance(sys.stderr, Tee):
        _originals['stderr'] = sys.stderr
        sys.stderr = Tee(sys.stderr, 'stderr', logging.WARNING)


def uninstall():
    for name in ('stdout', 'stderr'):
        cur = getattr(sys, name)
        if isinstance(cur, Tee):
            cur.drain()
            setattr(sys, name, _originals.pop(name, cur._stream))
