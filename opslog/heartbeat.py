"""생존 신호 — 서버가 1분마다 logs/heartbeat 에 지금 시각을 쓴다.

서버 밖의 감시(tools/watchdog.py)가 이 파일을 보고 서버가 살아서 일하고 있는지 판단한다.
프로세스는 살아 있는데 신호가 끊겼다면 스케줄러가 멈춘 것이다.
"""
import json
import os
from datetime import datetime

from .setup import KST


def beat(log_dir='logs', version=None):
    try:
        path = os.path.join(log_dir, 'heartbeat')
        tmp = path + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump({'ts': datetime.now(KST).isoformat(timespec='seconds'), 'pid': os.getpid(), 'version': version}, f)
        os.replace(tmp, path)          # 읽는 쪽이 반쯤 쓰인 파일을 보지 않게
    except Exception:
        pass


def read(log_dir='logs'):
    try:
        with open(os.path.join(log_dir, 'heartbeat'), encoding='utf-8') as f:
            d = json.load(f)
        datetime.fromisoformat(d['ts'])
        return d
    except Exception:
        return None


def age_seconds(log_dir='logs', now=None):
    """마지막 신호로부터 지난 초. 신호가 없거나 읽을 수 없으면 None."""
    d = read(log_dir)
    if d is None:
        return None
    now = now or datetime.now(KST)
    return (now - datetime.fromisoformat(d['ts'])).total_seconds()
