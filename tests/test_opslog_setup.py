"""운영 로그 기반 — 파일 세 개, 시각·수준, 순환과 보관 (계약서 6부, 계획 Task 1)."""
import json
import logging
import os
import re
from datetime import datetime

import pytest

import opslog
from opslog import redact, setup


def _flush():
    for h in logging.getLogger('hs').handlers:
        h.flush()


def _json_lines(d):
    return [json.loads(l) for l in (d / 'app.jsonl').read_text('utf-8').splitlines()]


@pytest.fixture(autouse=True)
def _clean():
    yield
    setup.shutdown()


def test_three_files_and_json_shape(tmp_path):
    assert setup.configure(str(tmp_path)) is True
    log = opslog.get_logger('t')
    opslog.event(log, logging.INFO, 'crawl.done', '크롤 완료', count=3)
    try:
        raise ValueError('x')
    except ValueError:
        log.error('터짐', exc_info=True)
    _flush()
    rec = _json_lines(tmp_path)
    assert rec[0]['event'] == 'crawl.done' and rec[0]['extra'] == {'count': 3} and rec[0]['level'] == 'INFO'
    assert rec[0]['logger'] == 'hs.t' and rec[0]['msg'] == '크롤 완료'
    assert re.fullmatch(r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}\+09:00', rec[0]['ts'])
    assert set(rec[0]) >= {'ts', 'level', 'logger', 'event', 'msg', 'request_id', 'run_id', 'user_id', 'extra', 'exc'}
    assert 'ValueError' in rec[1]['exc']
    text = (tmp_path / 'app.log').read_text('utf-8')
    assert '크롤 완료' in text and re.search(r'^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\.\d{3} INFO ', text, re.M)
    err = (tmp_path / 'error.log').read_text('utf-8')
    assert '터짐' in err and '크롤 완료' not in err          # WARNING 이상만


def test_configure_twice_does_not_duplicate_lines(tmp_path):
    setup.configure(str(tmp_path))
    setup.configure(str(tmp_path))
    opslog.get_logger('t').info('한 번')
    _flush()
    assert (tmp_path / 'app.log').read_text('utf-8').count('한 번') == 1


def test_restart_appends_instead_of_overwriting(tmp_path):
    setup.configure(str(tmp_path))
    opslog.get_logger('t').info('재시작 전')
    setup.shutdown()                                         # 서버가 내려갔다
    setup.configure(str(tmp_path))                           # 다시 떴다
    opslog.get_logger('t').info('재시작 후')
    _flush()
    text = (tmp_path / 'app.log').read_text('utf-8')
    assert '재시작 전' in text and '재시작 후' in text


def test_unwritable_dir_returns_false_and_does_not_raise(tmp_path, monkeypatch):
    def boom(*a, **k):
        raise OSError('디스크 가득')
    monkeypatch.setattr(os, 'makedirs', boom)
    assert setup.configure(str(tmp_path / 'nope')) is False
    opslog.get_logger('t').info('그래도 죽지 않는다')         # 예외 없음


def test_event_never_raises_on_unserializable_fields(tmp_path):
    setup.configure(str(tmp_path))
    opslog.event(opslog.get_logger('t'), logging.INFO, 'odd', 'x', obj=object(), when=datetime(2026, 1, 1))
    _flush()
    assert _json_lines(tmp_path)[0]['event'] == 'odd'


def test_secrets_are_scrubbed(tmp_path):
    assert redact.scrub({'password': 'p', 'api_key': 'k', 'n': 1, 'a': {'Cookie': 'c'}, 'l': [{'token': 't'}]}) == \
        {'password': '***', 'api_key': '***', 'n': 1, 'a': {'Cookie': '***'}, 'l': [{'token': '***'}]}
    assert redact.mask_email('someone@example.com') == 'so***@example.com'
    assert redact.mask_email('a@example.com') == 'a***@example.com'
    assert redact.mask_email('주소아님') == '주소아님'
    setup.configure(str(tmp_path))
    opslog.event(opslog.get_logger('t'), logging.INFO, 'x', 'm', password='hunter2', smtp={'secret': 's3'})
    _flush()
    raw = (tmp_path / 'app.jsonl').read_text('utf-8')
    assert 'hunter2' not in raw and 's3' not in raw


def test_purge_keeps_30_days_and_error_180(tmp_path):
    now = datetime(2026, 11, 27, 3, 30)
    for name in ('app.log.2026-10-20', 'app.jsonl.2026-10-20', 'error.log.2026-10-20', 'error.log.2026-05-01',
                 'app.log.2026-11-20', 'app.log', 'heartbeat', 'server.state'):
        (tmp_path / name).write_text('x', 'utf-8')
    assert setup.purge_old(str(tmp_path), now=now) == 3
    left = sorted(p.name for p in tmp_path.iterdir())
    assert left == ['app.log', 'app.log.2026-11-20', 'error.log.2026-10-20', 'heartbeat', 'server.state']
    assert setup.KEEP_DAYS == 30 and setup.KEEP_DAYS_ERROR == 180
