"""표준 출력 받아 넘기기, 시작·종료 기록, 잡히지 않은 예외 (계획 Task 2).

기존 print() 424곳을 고치지 않고도 그 줄들이 시각·수준과 함께 로그에 남아야 한다.
"""
import json
import logging
import sys
import threading

import pytest

from opslog import capture, lifecycle, setup


def _flush():
    for h in logging.getLogger('hs').handlers:
        h.flush()


def _recs(d):
    _flush()
    p = d / 'app.jsonl'
    return [json.loads(l) for l in p.read_text('utf-8').splitlines()] if p.exists() else []


@pytest.fixture
def logdir(tmp_path):
    setup.configure(str(tmp_path))
    yield tmp_path
    capture.uninstall()
    lifecycle.uninstall()
    setup.shutdown()


def test_print_lands_in_log_with_timestamp_and_still_reaches_stdout(logdir, capsys):
    capture.install()
    print('[크롤] 완료: 100건')
    sys.stderr.write('경고 아닌 그냥 줄\n')
    capture.uninstall()
    recs = _recs(logdir)
    out = [r for r in recs if r['logger'] == 'hs.stdout']
    assert [r['msg'] for r in out] == ['[크롤] 완료: 100건'] and out[0]['level'] == 'INFO' and out[0]['ts']
    assert [r['level'] for r in recs if r['logger'] == 'hs.stderr'] == ['WARNING']
    cap = capsys.readouterr()
    assert '[크롤] 완료: 100건' in cap.out and '그냥 줄' in cap.err          # 원래 가던 곳에도 그대로 간다


def test_partial_writes_are_joined_into_lines(logdir):
    capture.install()
    sys.stdout.write('앞')
    sys.stdout.write('뒤\n둘째 줄\n\n')
    capture.uninstall()
    assert [r['msg'] for r in _recs(logdir)] == ['앞뒤', '둘째 줄']                # 빈 줄은 남기지 않는다


def test_error_looking_print_becomes_error(logdir):
    capture.install()
    print('[git] push 실패 (무시하고 계속): x')
    print('[스케줄러] 오류: boom')
    print('[실행기록] 조회 경고')
    capture.uninstall()
    assert [r['level'] for r in _recs(logdir)] == ['ERROR', 'ERROR', 'WARNING']


def test_no_feedback_loop(logdir):
    """로그 핸들러가 표준 오류로 쓰더라도(폴더를 못 쓸 때의 폴백) 한 줄은 한 번만 남는다."""
    seen = []

    class Spy(logging.Handler):
        def emit(self, record):
            seen.append(record.getMessage())
            sys.stderr.write('핸들러가 쓴 줄: ' + record.getMessage() + '\n')     # 받아 넘기는 스트림으로 되돌아온다

    spy = Spy()
    logging.getLogger('hs').addHandler(spy)
    try:
        capture.install()
        print('한 번만')
        capture.uninstall()
    finally:
        logging.getLogger('hs').removeHandler(spy)
    assert seen == ['한 번만']


def test_capture_install_twice_is_one_layer(logdir):
    capture.install()
    capture.install()
    print('겹치지 않는다')
    capture.uninstall()
    assert [r['msg'] for r in _recs(logdir)] == ['겹치지 않는다']
    assert sys.stdout is not None and not isinstance(sys.stdout, capture.Tee)


def test_previous_exit_states(logdir):
    info = lifecycle.install(str(logdir))
    assert info['previous_exit'] == 'first' and info['pid'] > 0 and info['version']
    lifecycle.uninstall()                                    # 종료 표시 없이 끝났다 (죽었다)
    assert lifecycle.install(str(logdir))['previous_exit'] == 'unclean'
    lifecycle.mark_clean()                                   # 정상 종료
    lifecycle.uninstall()
    assert lifecycle.install(str(logdir))['previous_exit'] == 'clean'
    starts = [r for r in _recs(logdir) if r['event'] == 'server.start']
    assert [r['extra']['previous_exit'] for r in starts] == ['first', 'unclean', 'clean']
    assert [r['level'] for r in starts] == ['INFO', 'WARNING', 'INFO']             # 비정상 종료 뒤의 시작은 눈에 띄게


def test_thread_exception_is_logged_critical(logdir):
    lifecycle.install(str(logdir))

    def boom():
        raise RuntimeError('스레드에서 터짐')

    t = threading.Thread(target=boom, name='worker-x')
    t.start()
    t.join()
    rec = [r for r in _recs(logdir) if r['event'] == 'thread.uncaught'][0]
    assert rec['level'] == 'CRITICAL' and 'RuntimeError' in rec['exc'] and 'boom' in rec['exc']
    assert rec['extra']['thread'] == 'worker-x'


def test_lifecycle_survives_unwritable_state_file(tmp_path, monkeypatch):
    setup.configure(str(tmp_path))
    try:
        info = lifecycle.install(str(tmp_path / 'no' / 'such' / 'dir'))            # 폴더가 없어도 서버는 뜬다
        assert info['previous_exit'] in ('first', 'unknown')
    finally:
        lifecycle.uninstall()
        setup.shutdown()
