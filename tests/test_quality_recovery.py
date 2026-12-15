"""자동 재검사 도중 원문 장애가 생겨도 첨부 결과를 잃거나 과장하지 않는다."""
from datetime import datetime
import sqlite3

import pytest

import notice_audit as audit
import notice_quality as quality


@pytest.fixture
def conn():
    db = sqlite3.connect(':memory:')
    db.row_factory = sqlite3.Row
    db.execute('CREATE TABLE tenders (id INTEGER PRIMARY KEY,source_site,title,tender_number,url,'
               'status,announced_date,deadline_date,extra_data)')
    db.execute('CREATE TABLE crawl_logs (id INTEGER PRIMARY KEY,started_at,site_results,status)')
    db.execute("INSERT INTO tenders VALUES (1,'부산광역시','지역 산업 활성화 지원 사업','공고-1',"
               "'https://www.busan.go.kr/nbgosi/view?sno=12345&curPage=1','일반','2026-12-07',NULL,NULL)")
    audit.ensure_schema(db)
    yield db
    db.close()


def check(db, minute, *, error='', file_error='', auto=True, **overrides):
    row = audit._load(db, 1)
    at = f'2026-12-14 10:{minute:02}:00'
    page = dict(match=True, text=row['title'])
    result = audit.assess(row, page, error=error, file_error=file_error)
    result.update(checked_at=at, **overrides)
    assert audit.store(db, [(row, result)], round_at=at if auto else None) == 1


def summary(db):
    return quality.report(db, {'busan': {'name': '부산광역시'}}, 7, now=datetime(2026, 12, 14, 11))['recovery']


def test_attachment_recovered_after_origin_error_and_access_limit(conn):
    check(conn, 1, file_error='첨부와 공고명 대조 필요')
    check(conn, 2, error='접속 실패 ReadTimeout')
    check(conn, 3, error='HTTP 429')
    assert summary(conn)['file'] == dict(attempted=1, recovered=0, unresolved=1, deadlines=0)
    check(conn, 4, file_checked=True, checked_filename='공고.pdf')
    result = summary(conn)
    for kind in ('file', 'origin'):
        assert result[kind] == dict(attempted=1, recovered=1, unresolved=0, deadlines=0)


def test_old_attachment_error_without_quality_history_survives_one_limit(conn):
    check(conn, 1, file_error='첨부 판독 불가')
    conn.execute('DELETE FROM notice_quality_events')  # 기록 시작 전의 notice_checks만 존재
    check(conn, 2, file_error='첨부 HTTP 429')
    check(conn, 3, file_checked=True, checked_filename='공고.pdf', state='ok',
          deadline='2026-12-20 16:00:00', deadline_source='첨부 공고문')
    counts = summary(conn)
    assert counts['file'] == dict(attempted=1, recovered=1, unresolved=0, deadlines=1)
    assert counts['origin']['attempted'] == 0


@pytest.mark.parametrize('result', [
    {'no_document': True}, {}, {'file_checked': True, 'state': 'deferred'},
    {'file_checked': True, 'state': 'manual'}, {'file_error': '첨부 판독 불가'},
    {'file_checked': True, 'no_document': True}, {'file_checked': True, 'state': 'failed'},
    {'file_checked': True, 'matched': False}, {'file_checked': True, 'state': 'retry'},
])
def test_unverified_file_does_not_close_after_limit(conn, result):
    check(conn, 1, file_error='첨부 판독 불가')
    check(conn, 2, file_error='첨부 HTTP 429')
    check(conn, 3, **result)
    assert summary(conn)['file'] == dict(attempted=1, recovered=0, unresolved=1, deadlines=0)


def test_limit_without_previous_attempt_is_not_file_recovery(conn):
    check(conn, 1, error='HTTP 429')
    check(conn, 2, file_checked=True)
    assert summary(conn)['file']['attempted'] == 0


def test_unverified_origin_is_not_marked_recovered(conn):
    check(conn, 1, error='HTTP 503')
    check(conn, 2, state='failed', reason='기존 자료 형식 확인 필요')
    assert summary(conn)['origin'] == dict(attempted=1, recovered=0, unresolved=1, deadlines=0)


def test_origin_matched_before_file_limit_counts_only_for_origin(conn):
    check(conn, 1, error='HTTP 503')
    check(conn, 2, file_error='첨부 HTTP 429')
    counts = summary(conn)
    assert counts['origin'] == dict(attempted=1, recovered=1, unresolved=0, deadlines=0)
    assert counts['file']['attempted'] == 0


def test_manual_intervention_interrupts_automatic_chain(conn):
    check(conn, 1, file_error='첨부 판독 불가')
    check(conn, 2, error='HTTP 429')
    check(conn, 3, error='접속 실패 ReadTimeout', auto=False)
    check(conn, 4, file_checked=True)
    assert summary(conn)['file'] == dict(attempted=1, recovered=0, unresolved=1, deadlines=0)


def test_changed_notice_cannot_inherit_previous_failure(conn):
    check(conn, 1, file_error='첨부 판독 불가')
    check(conn, 2, error='HTTP 429')
    conn.execute("UPDATE tenders SET title='다른 사업 공고'")
    check(conn, 3, error='HTTP 429')
    check(conn, 4, file_checked=True)
    assert summary(conn)['file']['attempted'] == 0
