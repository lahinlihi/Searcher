"""서버 감시 — 서버 밖에서 5분마다 돈다 (윈도우 작업 스케줄러, install_watchdog.bat 로 등록).

    서버 프로세스가 없다                 → 기록하고, 다시 띄우고, 알린다
    막 떴다 (5분 이내)                   → 기다린다 (임베딩 로딩 중에는 신호가 없다)
    떠 있는데 생존 신호가 10분 넘게 없다 → 알리기만 한다 (크롤 중일 수 있어 죽이지 않는다)

2026-11-26 서버가 흔적 없이 꺼진 뒤 27시간 동안 아무도 몰랐다. 이 스크립트가 그 일을 막는다.
기록: logs/watchdog.log
"""
import os
import sys
import time
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

LOG_DIR = os.path.join(ROOT, 'logs')
BOOT_GRACE_SEC = 300        # 뜬 지 이만큼 안 됐으면 신호가 없어도 기다린다
HUNG_AFTER_SEC = 600        # 신호가 이만큼 끊기면 멈춘 것으로 본다
RECHECK_SEC = 20            # 꺼진 것을 보면 이만큼 뒤에 한 번 더 본다 (손으로 재시작하는 중일 수 있다)
PREFIX = '[High-Search 운영] '


def check(now, *, is_running, process_age, heartbeat_age, start, notify, note):
    """한 번 살핀다. 반환: 'ok' | 'starting' | 'hung' | 'restarted' | 'restart_failed'."""
    stamp = now.strftime('%Y-%m-%d %H:%M')
    if not is_running():
        try:
            start()
        except Exception as e:
            note(f'server down - restart FAILED: {type(e).__name__}: {e}')
            notify('server', 'restart_failed', PREFIX + '서버가 꺼져 있는데 다시 띄우지 못했습니다',
                   f'{stamp} 확인: 서버 프로세스가 없습니다.\n다시 띄우려 했으나 실패했습니다: {type(e).__name__}: {e}\n'
                   f'직접 start_server.vbs 를 실행해 주세요.')
            return 'restart_failed'
        note('server down - restarted (서버가 꺼져 있어 다시 띄움)')
        notify('server', 'down', PREFIX + '서버가 꺼져 있어 다시 띄웠습니다',
               f'{stamp} 확인: 서버 프로세스가 없어 다시 띄웠습니다.\n'
               f'왜 꺼졌는지는 logs/app.log 의 마지막 줄들과 logs/fault.log 를 보세요.\n'
               f'새 서버의 시작 줄에 "직전 종료가 비정상" 표시가 남습니다.')
        return 'restarted'

    age = process_age()
    if age is not None and age < BOOT_GRACE_SEC:
        return 'starting'
    if heartbeat_age is None or heartbeat_age > HUNG_AFTER_SEC:
        gap = '없음' if heartbeat_age is None else f'{int(heartbeat_age // 60)}분 전'
        note(f'server hung? heartbeat {gap}')
        notify('server', 'hung', PREFIX + '서버는 떠 있는데 생존 신호가 끊겼습니다',
               f'{stamp} 확인: 서버 프로세스는 있으나 마지막 생존 신호가 {gap}입니다.\n'
               f'스케줄러가 멈췄을 수 있습니다. 크롤 중일 수 있어 자동으로 끄지는 않았습니다.\n'
               f'logs/app.log 의 마지막 줄들을 확인해 주세요.')
        return 'hung'
    return 'ok'


# ── 실제 환경 ────────────────────────────────────────────────────────────────

def _server_processes():
    import psutil
    found = []
    for p in psutil.process_iter(['name', 'cmdline', 'create_time']):
        try:
            name = (p.info['name'] or '').lower()
            cmd = ' '.join(p.info['cmdline'] or [])
            if name.startswith('python') and 'app.py' in cmd and 'watchdog' not in cmd:
                found.append(p)
        except Exception:
            continue
    return found


def _is_running():
    return bool(_server_processes())


def _process_age():
    procs = _server_processes()
    return (time.time() - min(p.info['create_time'] for p in procs)) if procs else None


def _start():
    import subprocess
    flags = getattr(subprocess, 'DETACHED_PROCESS', 0) | getattr(subprocess, 'CREATE_NEW_PROCESS_GROUP', 0)
    subprocess.Popen(['wscript.exe', os.path.join(ROOT, 'start_server.vbs')], cwd=ROOT, creationflags=flags,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def _note(text):
    try:
        os.makedirs(LOG_DIR, exist_ok=True)
        with open(os.path.join(LOG_DIR, 'watchdog.log'), 'a', encoding='utf-8') as f:
            f.write(f"{datetime.now().strftime('%Y-%m-%d %H:%M:%S')} {text}\n")
    except Exception:
        pass


def main():
    from opslog import alerts, heartbeat
    from opslog.setup import KST
    if not _is_running():
        time.sleep(RECHECK_SEC)        # 손으로 재시작하는 몇 초 사이에 끼어들어 서버를 하나 더 띄우지 않게
    result = check(datetime.now(KST), is_running=_is_running, process_age=_process_age,
                   heartbeat_age=heartbeat.age_seconds(LOG_DIR), start=_start, notify=alerts.notify, note=_note)
    if result != 'ok':
        _note(f'result: {result}')
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except Exception as e:      # 감시가 죽으면서 창을 띄우거나 작업 스케줄러에 오류를 남기지 않게
        _note(f'watchdog error: {type(e).__name__}: {e}')
        sys.exit(0)
