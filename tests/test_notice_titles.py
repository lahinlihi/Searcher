"""같은 접두어인 다른 공고·재수집·원문 검증이 서로의 제목을 바꾸지 않는다."""
import json
import sqlite3
from datetime import datetime
from types import SimpleNamespace

import pytest

import notice_audit as audit
from crawlers.town_sources import _ACTION
from scheduler import _refresh_notice


SHORT = '2027년 시청 통합정보시스템 유지보수 사업...'
FULL = SHORT[:-3] + ' 입찰 재공고'
NUMBER = '용인시 공고 제2026-123호'
URL = ('https://eminwon.yongin.go.kr' + _ACTION +
       '?method=selectOfrNotAncmt&not_ancmt_mgt_no=56')
HTML = f"""<div class="boardDefalutView"><dl><h3 class="viewOtherWidth">{FULL}</h3></dl>
<dl><dt>고시공고구분</dt><dd>공고(입찰공고)</dd>
<dt>고시공고번호</dt><dd>{NUMBER}</dd><dt>등록일</dt><dd>2026-12-12</dd></dl></div>
<p>신청기간 2026.12.12. ~ 2026.12.23. 18:00</p>"""


def short_row():
    return dict(id=1, title=SHORT, url=URL, source_site='용인시',
                tender_number='FEED:yongin_eminwon:56', status='일반',
                announced_date='2026-12-12', deadline_date=None,
                extra_data=json.dumps(dict(notice_number=NUMBER, title_truncated=True)))


def test_verify_one_request_store_and_recrawl(monkeypatch):
    row = short_row()
    calls = []
    def read(url, client, **kwargs):
        calls.append(url)
        return HTML.encode(), url
    monkeypatch.setattr(audit, 'read_public', read)
    review = audit.verify(row)
    assert calls == [URL]
    conn = sqlite3.connect(':memory:')
    conn.row_factory = sqlite3.Row
    columns = ', '.join(row)
    conn.execute(f'CREATE TABLE tenders({columns})')
    conn.execute('INSERT INTO tenders VALUES (' + ','.join('?'*len(row)) + ')', list(row.values()))
    audit.ensure_schema(conn)
    assert audit.store(conn, [(row, review)]) == 1
    saved = dict(conn.execute('SELECT * FROM tenders').fetchone())
    assert saved['title'] == FULL and saved['status'] == '재공고'
    assert saved['deadline_date'].startswith('2026-12-23 18:00')
    assert conn.execute('SELECT identity FROM notice_checks').fetchone()[0] == audit._identity(saved)
    assert audit.store(conn, [(row, review)]) == 0
    saved['deadline_date'] = datetime.fromisoformat(saved['deadline_date'])
    ex = SimpleNamespace(**saved, agency='용인시', bid_method='미확인', business_number=None)
    td = dict(row, _site_key='yongin_eminwon', agency=ex.agency, bid_method=ex.bid_method)
    _refresh_notice(ex, td)
    assert (ex.id, ex.title, ex.status, ex.deadline_date) == (1, FULL, '재공고', saved['deadline_date'])
    assert 'notice_verification' in json.loads(ex.extra_data)
    _refresh_notice(ex, dict(td, title='공고 취소', status='취소공고'))
    assert ex.title == '공고 취소' and ex.deadline_date is None
    conn.close()


@pytest.mark.parametrize('html,location', [
    (HTML.replace('제2026-123호', '제2026-124호'), URL),
    (HTML.replace('2026-12-12', '2026-12-14'), URL),
    (HTML.replace(FULL, '다른 사업명') + f'<p>{FULL}</p>', URL),
    (HTML + HTML, URL),
    (HTML, URL.replace('=56', '=57')),
    (HTML.replace(FULL, SHORT), URL),
])
def test_wrong_or_missing_heading(html, location):
    from notice_titles import verified_title
    assert verified_title(short_row(), location, html) is None
