"""신규 저장 이전 확인과 원문 검사에서 같은 자료를 한 번 쓴다."""
import json
import sqlite3
from datetime import datetime

import pytest

import notice_audit as audit
import notice_intake as intake
import notice_queue
from crawlers.town_sources import _ACTION

TITLE = '2027년 통합 수질관리 플랫폼 유지관리...'
FULL = TITLE[:-3] + ' 용역 입찰 공고'
NO = '용인시 공고 제2026-918호'
URL = 'https://eminwon.yongin.go.kr' + _ACTION + '?method=selectOfrNotAncmt&not_ancmt_mgt_no=965'
HTML = f"""<div class="boardDefalutView"><h3 class="viewOtherWidth">{FULL}</h3>
<dl><dt>고시공고번호</dt><dd>{NO}</dd><dt>등록일</dt><dd>2026-12-13</dd></dl></div>"""


def item():
    return dict(tender_number='FEED:yongin_eminwon:965', source_site='용인시', announced_date=datetime(2026,12,13),
                title=TITLE, url=URL, extra_data=json.dumps(dict(notice_number=NO,title_truncated=True)),
                status='일반', deadline_date=None, _site_key='yongin_eminwon')


@pytest.fixture
def store():
    conn = sqlite3.connect(':memory:')
    conn.execute('create table tenders(id integer,url text)')
    audit.ensure_schema(conn)
    yield conn
    conn.close()


def test_title_ready_before_insert_and_no_second_download(store, monkeypatch):
    row, calls = item(), []
    def request(url, *args, **kwargs):
        calls.append(url)
        return HTML.encode(), url
    monkeypatch.setattr(audit, 'read_public', request)
    stats = {'yongin_eminwon': {}}
    intake.prepare(store, [row, dict(row, title='이미 확인한 제목')], stats, lambda: False)
    assert row['title'] == FULL and json.loads(row['extra_data'])['verified_short_title'] == TITLE
    assert stats['yongin_eminwon']['title_verified'] == 1
    assert 'eminwon.yongin.go.kr' in notice_queue.paused(store, datetime.now())
    assert audit.verify(row)['matched']
    assert calls == [URL]
    assert intake.consume(row) is None


def test_foreign_header_falls_back_without_overwriting(store, monkeypatch):
    row = item()
    monkeypatch.setattr(audit, 'read_public', lambda *a, **kw:(HTML.replace(NO,'다른 번호').encode(),URL))
    intake.prepare(store, [row], {'yongin_eminwon':{}}, lambda:False)
    assert row == item() and intake.consume(row) is None


def test_pause_honoured_and_bad_status_never_breaks_storage(store, monkeypatch):
    row, calls = item(), []
    def restricted(*a, **kw):
        calls.append(1)
        raise audit.OriginError('HTTP 429')
    monkeypatch.setattr(audit,'read_public',restricted)
    for _ in range(2):
        intake.prepare(store, [row], {'yongin_eminwon':{}}, lambda:False)
    assert calls == [1] and row == item()
    assert 'eminwon.yongin.go.kr' in notice_queue.paused(store, datetime.now())


def test_clipped_administrative_title_gets_a_single_source_check():
    row = dict(item(), title='무단방치차량 처리명령 공시송달...')
    assert audit.waiting(row)['state']=='pending'
    assert audit.waiting(dict(row,title='무단방치차량 처리명령 공시송달 공고'))['state']=='skip'
    assert audit.waiting(dict(row,status='취소공고'))['state']=='skip'
