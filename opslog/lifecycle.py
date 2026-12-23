"""서버가 언제 떴고, 직전에 어떻게 끝났고, 무엇이 잡히지 않고 터졌는지 남긴다.

2026-11-26 서버가 흔적 없이 꺼졌을 때 남아 있던 것은 'git push 완료' 한 줄뿐이었다.
- logs/server.state: 뜰 때 clean_exit=false 로 쓰고, 정상 종료 때 true 로 바꾼다.
  다음에 뜰 때 false 로 남아 있으면 직전 종료가 비정상(강제 종료·전원·충돌)이었다는 뜻이다.
- sys.excepthook / threading.excepthook: 잡히지 않은 예외를 스택과 함께 CRITICAL 로.
- faulthandler: 파이썬 밖(네이티브)에서 죽을 때의 스택을 logs/fault.log 에.
"""
import atexit
import faulthandler
import json
import logging
import os
import subprocess
import sys
import threading
from datetime import datetime

from . import event, get_logger
from .setup import KST

_log = get_logger('server')
_state = {'path': None, 'prev_excepthook': None, 'prev_thread_hook': None, 'fault_file': None, 'installed': False}


def _version():
    try:
        r = subprocess.run(['git', 'rev-parse', '--short', 'HEAD'], capture_output=True, text=True, timeout=5,
                           cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        return r.stdout.strip() or 'unknown'
    except Exception:
        return 'unknown'


def _read_previous(path):
    try:
        with open(path, encoding='utf-8') as f:
            return 'clean' if json.load(f).get('clean_exit') else 'unclean'
    except FileNotFoundError:
        return 'first'
    except Exception:
        return 'unknown'


def _write_state(clean):
    path = _state['path']
    if not path:
        return
    try:
        tmp = path + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump({'pid': os.getpid(), 'at': datetime.now(KST).isoformat(timespec='seconds'),
                       'clean_exit': clean}, f)
        os.replace(tmp, path)
    except Exception:
        pass


def mark_clean():
    """정상 종료 표시. atexit 에서 불린다."""
    if _state['installed']:
        event(_log, logging.INFO, 'server.stop', '서버 종료 (정상)', pid=os.getpid())
        _write_state(True)


def _excepthook(exc_type, exc, tb):
    try:
        _log.critical('잡히지 않은 예외로 종료', exc_info=(exc_type, exc, tb),
                      extra={'hs_event': 'server.uncaught', 'hs_extra': {}})
    except Exception:
        pass
    prev = _state['prev_excepthook'] or sys.__excepthook__
    prev(exc_type, exc, tb)


def _thread_hook(args):
    try:
        name = args.thread.name if args.thread else '?'
        _log.critical(f'스레드 {name} 에서 잡히지 않은 예외', exc_info=(args.exc_type, args.exc_value, args.exc_traceback),
                      extra={'hs_event': 'thread.uncaught', 'hs_extra': {'thread': name}})
    except Exception:
        pass
    prev = _state['prev_thread_hook']
    if prev:
        prev(args)


def install(log_dir='logs'):
    """시작을 기록하고 종료·예외 훅을 건다. 반환: {'previous_exit', 'version', 'pid'}."""
    uninstall()
    _state['path'] = os.path.join(log_dir, 'server.state')
    previous = _read_previous(_state['path'])
    info = {'previous_exit': previous, 'version': _version(), 'pid': os.getpid()}
    _state['installed'] = True
    _write_state(False)

    level = logging.WARNING if previous == 'unclean' else logging.INFO
    note = ' — 직전 종료가 비정상이었습니다' if previous == 'unclean' else ''
    event(_log, level, 'server.start', f"서버 시작 (버전 {info['version']}, PID {info['pid']}){note}", **info)

    _state['prev_excepthook'] = sys.excepthook
    sys.excepthook = _excepthook
    _state['prev_thread_hook'] = threading.excepthook
    threading.excepthook = _thread_hook
    atexit.register(mark_clean)
    try:
        _state['fault_file'] = open(os.path.join(log_dir, 'fault.log'), 'a', encoding='utf-8')
        faulthandler.enable(file=_state['fault_file'])
    except Exception:
        _state['fault_file'] = None
    return info


def uninstall():
    """훅을 되돌린다. 종료 표시는 하지 않는다 (테스트와 재설치용)."""
    if not _state['installed']:
        return
    _state['installed'] = False
    atexit.unregister(mark_clean)
    if sys.excepthook is _excepthook:
        sys.excepthook = _state['prev_excepthook'] or sys.__excepthook__
    if threading.excepthook is _thread_hook:
        threading.excepthook = _state['prev_thread_hook'] or threading.__excepthook__
    if _state['fault_file']:
        try:
            faulthandler.disable()
            _state['fault_file'].close()
        except Exception:
            pass
        _state['fault_file'] = None
