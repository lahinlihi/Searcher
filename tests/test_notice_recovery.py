"""실제 원문 점검에서 발생한 서로 다른 실패 유형을 오프라인에서 재현한다."""
from datetime import datetime, timedelta
import sqlite3

import pytest
import notice_audit as audit


@pytest.fixture
def db():
    conn = sqlite3.connect(':memory:')
    conn.row_factory = sqlite3.Row
    conn.execute('CREATE TABLE tenders(id INTEGER PRIMARY KEY, source_site, title, tender_number, url, status, announced_date, deadline_date, extra_data)')
    for idx in (1, 2, 3):
        conn.execute("INSERT INTO tenders VALUES(?, '경기도','지역기업 지원사업 모집','견본',?,'일반','2026-12-01',NULL,NULL)",
                     (idx, f'https://www.gg.go.kr/view?articleNo={idx}'))
    conn.commit()
    audit.ensure_schema(conn)
    yield conn
    conn.close()


def one(conn, idx=1):
    return dict(conn.execute('select * from tenders where id=?',(idx,)).fetchone())


def test_expiry_is_not_crawler_failure_or_repeated_request(db):
    r=one(db)
    result=audit.assess(r,{'match':False,'unavailable':'게시 종료'})
    assert result['state']=='unavailable'
    audit.store(db, [(r,result)])
    assert audit.summary(db)['issues'][0]['category']=='게시 종료·권한'
    assert all(i['id']!=1 for i in audit.pick(db,None))
    assert audit.assess(r,None,error='기관 일시 장애')['state']=='retry'


def test_attachments_use_only_same_document_as_fallback(monkeypatch,db):
    items=[('https://www.gg.go.kr/a','지원사업 모집 공고.hwpx'),
           ('https://www.gg.go.kr/b','중요한 다른 공고.pdf'),
           ('https://www.gg.go.kr/c','지원사업 모집 공고.pdf (12 KB)')]
    seen=[]
    def read(url,client,*args,**kw):
        seen.append(url)
        if kw.get('with_location'):return b'html',url
        return url.encode()
    monkeypatch.setattr(audit,'read_public',read)
    monkeypatch.setattr(audit,'inspect_html',lambda *args:dict(match=True,text='본문',files=items))
    monkeypatch.setattr(audit,'attachment_text',lambda content: '지역기업 지원사업 모집 접수마감 2026.12.22. 18:00' if content.endswith(b'/c') else '')
    monkeypatch.setattr(audit.time,'sleep',lambda n:None)
    result=audit.verify(one(db))
    assert seen[1:]==[items[0][0],items[2][0]]
    assert result['deadline']=='2026-12-22 18:00:00'
    assert result['filename']==items[2][1]


def test_rounds_count_separate_runs_not_number_of_rows(db):
    def post(idx, minute, error):
        r=one(db,idx)
        at=(datetime.now()-timedelta(minutes=minute)).isoformat(' ',timespec='seconds')
        result=(audit.assess(r,None,error=error) if error else
                audit.assess(r,dict(match=True,text='기한 없음')))
        result['checked_at']=at
        audit.store(db,[(r,result)],round_at=at)
    post(1,40,'원문 제목 대조 필요')
    post(2,40,'원문 제목 대조 필요')
    assert audit.summary(db)['history']['repeat']==[]
    post(3,20,'원문 제목 대조 필요')
    h=audit.summary(db)['history']
    assert h['rounds']==2 and h['repeat'][0]['streak']==2
    assert h['repeat'][0]['stage']=='원문'
    post(1,0,None)
    assert not audit.summary(db)['history']['repeat']


def test_budget_only_and_posted_after_close_are_not_empty_http(db):
    result=audit.assess(one(db),dict(match=True,text='접수기간 2026.10.26 ~ 2026.11.20 18:00'))
    assert 'deadline' not in result and '게시일' in result['reason']
    r=one(db)
    r.update(url='https://fanfandaero.kr/portal/v2/preSprtBizPbancDetail.do?sprtBizCd=202603010100',
             extra_data='{"deadline_note":"예산소진시까지"}')
    assert audit.waiting(r)['state']=='conditional'


def test_transient_failure_older_than_limit_does_not_hide_new_notices(db):
    for idx in (1,2,3):
        item=one(db,idx)
        result=audit.assess(item,None,error='접속 실패 ReadTimeout')
        audit.store(db,[(item,result)])
    assert not audit.pick(db,None)
    db.execute("update notice_checks set checked_at='2026-01-01'")
    db.execute("update tenders set deadline_date='2026-12-20' where id=3")
    assert audit.pick(db,None)[0]['id']!=3


def test_alio_cancellation_attachment_is_only_a_hint(db):
    row = one(db)
    result = audit.assess(row, dict(match=True, text='입찰종료일: 2026-12-24 10:00',
                                    cancellation_hint='취소공고.png'))
    assert result['state'] == 'manual' and '취소' in result['reason']
    assert 'deadline' not in result
    audit.store(db, [(row, result)])
    assert not any(r['id'] == row['id'] for r in audit.pick(db, None))
    assert one(db)['status'] == '일반'


def test_shared_websquare_screen_is_not_an_individual_notice(db):
    row = one(db)
    row['url'] = 'https://www.smes.go.kr/sanhakin/websquare/wq_smesDtlBsns.do'
    assert audit.waiting(row)['state'] == 'manual'


def test_rate_limit_blocks_only_its_host_and_delay_waits_45_minutes(db):
    db.execute("update tenders set url='https://www.moel.go.kr/x?id=3' where id=3")
    row = one(db)
    result = audit.assess(row, dict(match=True, text='본문'), file_error='첨부 응답 지연 대기')
    audit.store(db, [(row, result)])
    assert [r['id'] for r in audit.pick(db, None)] == [3]
    db.execute("update notice_checks set checked_at=?", ((datetime.now() - timedelta(hours=1)).isoformat(' '),))
    assert len(audit.pick(db, None)) == 2


def test_agency_prefix_is_not_a_document_match(db):
    row = one(db)
    row['title'] = '2026년 서울특별시 성동구 창업지원센터 입주기업 모집 공고'
    result = audit.assess(row, dict(match=True, text='기관 공지'),
                          '서울특별시 성동구 공영주차장 위탁관리 용역 입찰공고\n접수마감 2026.12.29. 18:00')
    assert 'deadline' not in result
    assert result['file_error'] == '첨부와 공고명 대조 필요'


def test_unresolved_attachment_must_not_silently_confirm_a_body_deadline(db):
    row = one(db)
    row.update(title='소액수의 견적제출 안내공고[시설 유지 관리 용역]', announced_date='2026-12-09')
    page = dict(match=True, text='입찰기간 : 2026. 12. 09.(수) 09:00 ~ 12. 16.(수) 09:00')
    assert audit.assess(row, page)['deadline'] == '2026-12-16 09:00:00'
    result = audit.assess(row, page, '지소 공고 제2026-31호 소액수의 안내 전자입찰 마감일시 12.16.(수) 10:00')
    assert 'deadline' not in result and result['file_error'] == '첨부와 공고명 대조 필요'


def test_proposal_request_reannouncement_is_not_the_notice_itself(db):
    files = [('https://www.gg.go.kr/a', '제안요청서(재공고).hwpx'),
             ('https://www.gg.go.kr/b', '환경복원 용역사 모집 공고문(재공고).hwpx'),
             ('https://www.gg.go.kr/c', '과업지시서(환경복원 용역).hwpx')]
    assert audit._document_choices(one(db), files) == [files[1]]


def test_kepco_registration_is_not_bid_submission(db):
    row = one(db)
    row['title'] = '(수정) [E012608684]2026년 대전세종충남본부 산업안전관리 업무 위탁용역'
    doc = ('공고명 2026년 대전세종충남본부 산업안전관리 업무 위탁용역\n공고번호 E012608684\n'
           '입찰신청 2026/12/10 17:00 ~ 2026/12/17 18:00')
    page = dict(match=True, text='')
    assert 'deadline' not in audit.assess(row, page, doc)
    doc += '\n상시투찰적용여부 : 적용\n투찰 2026/12/10 17:00 ~ 2026/12/18 14:00'
    assert audit.assess(row, page, doc)['deadline'] == '2026-12-18 14:00:00'
    assert 'deadline' not in audit.assess(row, page, doc.replace('E012608684','E012608685'))


@pytest.mark.parametrize('file', [False, True])
def test_rate_limited_notice_is_tried_only_once_after_cooldown(db, file):
    row = one(db)
    db.execute('DELETE FROM tenders WHERE id<>1')
    result = (audit.assess(row, dict(match=True, text='본문'), file_error='첨부 HTTP 429')
              if file else audit.assess(row, None, error='HTTP 429'))
    audit.store(db, [(row, result)])
    assert not audit.pick(db, None)
    db.execute("update notice_checks set checked_at='2026-01-02'")
    assert len(audit.pick(db, None)) == 1
    audit.store(db, [(row, result)])
    db.execute("update notice_checks set checked_at='2026-01-03'")
    assert not audit.pick(db, None)
    assert audit.summary(db)['retries'] == 1


def test_modified_deleted_and_conditional_rows_are_current(db):
    db.execute("UPDATE tenders SET extra_data=? WHERE id=3", ('{"deadline_note":"예산소진시까지"}',))
    for i in (1, 2):
        row = one(db, i)
        audit.store(db, [(row, audit.assess(row, None, error='제목 불일치'))])
    db.execute('DELETE FROM tenders WHERE id=1')
    db.execute("UPDATE tenders SET title='수정 안내' WHERE id=2")
    report = audit.summary(db)
    assert report['checked'] == 0 and report['pending'] == 1
    assert not any(r['category'] == '원문 오류' for r in report['issues'])
    assert [r['id'] for r in audit.pick(db, None)] == [2]


def test_revoked_alio_proof_does_not_reappear_in_summary(db):
    row = one(db)
    result = audit.assess(row, dict(match=True, text='접수마감 2026.12.29. 18:00'))
    result.update(deadline_source='나라장터 대조', checked_at='2026-01-01')
    audit.store(db, [(row, result)])
    assert audit.summary(db)['deadlines'] == 1
    row = one(db)
    result = audit.assess(row, dict(match=True, text='', cancellation_hint='취소공고.png'))
    audit.store(db, [(row, result)])
    assert one(db)['deadline_date'] is None
    assert db.execute('select has_deadline from notice_checks').fetchone()[0] == 0

