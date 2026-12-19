import json
import sqlite3
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

import notice_audit as audit
from notice_origin import OriginError


def row(**kwargs):
    return dict(dict(id=12, source_site='경기도', tender_number='FEED:gg:101', title='참여기업 모집 공고',
                     status='일반', url='https://www.gg.go.kr/board?idx=101',
                     announced_date='2026-12-10', deadline_date=None, extra_data='{"keep":"원본"}'), **kwargs)


def page(text='신청기간 2026.12.11. ~ 2026.12.23. 18:00', match=True):
    return dict(match=match, text=text, files=[])


@pytest.fixture
def conn():
    con = sqlite3.connect(':memory:')
    con.row_factory = sqlite3.Row
    con.execute('create table tenders (id integer primary key,source_site,title,tender_number,url,status,announced_date,deadline_date,extra_data)')
    con.execute('insert into tenders values (:id,:source_site,:title,:tender_number,:url,:status,:announced_date,:deadline_date,:extra_data)',row())
    con.commit()
    audit.ensure_schema(con)
    yield con
    con.close()


@pytest.mark.parametrize('change', [dict(status='취소공고'),dict(title='합격자 발표'),dict(title='과태료 공시송달')])
def test_skip_non_application(change):
    assert 'deadline' not in audit.assess(row(**change),page())


def test_moved_board_only_restores_verified_identity(conn, monkeypatch):
    old = 'https://www.gb.go.kr/Main/page.do?mnu_uid=6789&BD_CODE=gosi_notice&cmd=2&B_NUM=105'
    new = 'https://www.gb.go.kr/page/10109/67.do?pageDtlOrdrNo=1&importUrl=/board/view.do&boardMngNo=71&boardNo=10'
    conn.execute("update tenders set source_site='경상북도',url=?", (old,))
    original = dict(conn.execute('select * from tenders').fetchone())
    monkeypatch.setattr(audit, 'gb_relocated', lambda row, client: dict(page(), verified_url=new))
    verified = audit.verify(original)
    assert verified['matched'] and verified['verified_url'] == new
    audit.store(conn, [(original, verified)])
    saved = conn.execute('select * from tenders').fetchone()
    assert saved['url'] == new and saved['id'] == 12
    extra = json.loads(saved['extra_data'])
    assert extra['previous_notice_url'] == old and extra['keep'] == '원본'
    assert conn.execute('select identity from notice_checks').fetchone()[0] == audit._identity(saved)
    assert saved['deadline_date'].startswith('2026-12-23')


def test_unverified_relocation_does_not_rewrite_url(conn):
    result = audit.assess(row(), dict(page(), verified_url='https://www.gb.go.kr/fake'))
    audit.store(conn, [(row(), result)])
    assert conn.execute('select url from tenders').fetchone()[0] == row()['url']


def test_smes_category_is_not_an_article_number():
    base = 'https://www.smes.go.kr/sanhakin/websquare/wq_smesDtlBsns.do'
    assert audit._screen_only(base + '?BSNSCLCODESE=0000003C')
    assert not audit._screen_only(base + '?NTTSN=2668&BBSCLCODESE=00000018&BSNSCLCODESE=0000003L')


def test_title_conflict_and_body_attachment_conflict():
    assert 'deadline' not in audit.assess(row(),page(match=False))
    assert 'deadline' not in audit.assess(row(),page(),'참여기업 모집 공고 접수마감 2026-12-25 18:00')
    result=audit.assess(row(),page('신청기간 2026.12.11 ~ 2026.12.23'),'참여기업 모집 공고 접수마감 2026-12-23 18:00')
    assert result['deadline'].endswith('18:00:00')
    assert result['deadline_source']=='첨부 공고문'


def test_supplement_and_refresh(conn):
    result=audit.assess(row(),page())
    audit.store(conn,[(row(),result)]*2)
    current=dict(conn.execute('select * from tenders').fetchone())
    assert current['deadline_date'].startswith('2026-12-23 18:00:00')
    assert json.loads(current['extra_data'])['keep']=='원본'
    assert audit.summary(conn)['deadlines']==1
    ex=SimpleNamespace(**{**current,'deadline_date':datetime.fromisoformat(current['deadline_date'])})
    updates=dict(extra_data='{"other":5}',deadline_date=None)
    audit.preserve_review(ex,updates)
    assert 'deadline_date' not in updates
    assert json.loads(updates['extra_data'])['other']==5
    vague=dict(deadline_date=datetime(2026,12,23,23,59,59),extra_data=None)
    audit.preserve_review(ex,vague)
    assert 'deadline_date' not in vague and 'deadline_evidence' in vague['extra_data']
    for change in (dict(status='취소공고'),dict(title='수정'),dict(url='https://www.gg.go.kr/new')):
        audit.preserve_review(ex,change)
        assert 'notice_verification' not in json.loads(change['extra_data'])
        assert change['deadline_date'] is None
    direct=dict(deadline_date=datetime(2026,12,26,12))
    audit.preserve_review(ex,direct)
    assert direct['deadline_date'].day==26
    assert 'deadline' not in json.loads(direct['extra_data']).get('notice_verification',{})


def test_stale_read_and_existing_date(conn):
    initial=audit.assess(row(),page())
    conn.execute("update tenders set title='재공고'")
    audit.store(conn,[(row(),initial)])
    assert conn.execute('select deadline_date from tenders').fetchone()[0] is None
    conn.execute("update tenders set title=:title, deadline_date='2026-12-29 12:00:00'",row())
    audit.store(conn,[(row(),initial)])
    assert conn.execute('select deadline_date from tenders').fetchone()[0]=='2026-12-29 12:00:00'
    assert audit.summary(conn)['deadlines']==0


def test_retry_only_transient(monkeypatch,conn):
    def fail(*args, **kwargs):
        raise OriginError('HTTP 503')
    monkeypatch.setattr(audit,'read_public',fail)
    first=audit.verify(row())
    audit.store(conn,[(row(),first)])
    assert not audit.pick(conn,None)
    conn.execute("update notice_checks set checked_at='2026-01-02 00:00:00'")
    assert len(audit.pick(conn,None))==1
    audit.store(conn,[(row(),first)])
    assert audit.summary(conn)['retries']==1
    assert not audit.pick(conn,None)
    assert audit.assess(row(),None,error='HTTP 429')['state']!='retry'


def test_one_delayed_recovery_only_after_another_article_on_the_same_host_works(conn):
    at = datetime.now() - timedelta(days=2)
    def result(hours):
        return dict(audit.assess(row(), None, error='접속 실패 ReadTimeout'),
                    checked_at=(at+timedelta(hours=hours)).isoformat(' ', timespec='seconds'))
    audit.store(conn, [(row(), result(0))])
    audit.store(conn, [(row(), result(1))])
    assert not audit.pick(conn, None)
    other = row(id=15, tender_number='FEED:gg:108', url='https://www.gg.go.kr/board?idx=108')
    conn.execute('insert into tenders values (:id,:source_site,:title,:tender_number,:url,:status,:announced_date,:deadline_date,:extra_data)', other)
    audit.store(conn, [(other, audit.assess(other, page()))])
    conn.execute("update notice_checks set checked_at=datetime('now','localtime','-2 hours') where tender_id=12")
    assert not audit.pick(conn, None)
    conn.execute("update notice_checks set checked_at=? where tender_id=12",(result(1)['checked_at'],))
    assert [r['id'] for r in audit.pick(conn, None)] == [12]
    audit.store(conn, [(row(),result(2))])
    assert not audit.pick(conn, None)
    assert tuple(conn.execute('select state,retries from notice_checks where tender_id=12').fetchone()) == ('failed',2)


def test_daily_claim_and_no_key_leak(monkeypatch,conn):
    called=[]
    monkeypatch.setattr(audit,'official_status',lambda:{'lh_service':dict(enabled=True,configured=True)})
    def compare(site,rows):
        called.append(site)
        return dict(status='compared',count=2,matched=1,message='key-never-display')
    monkeypatch.setattr(audit,'compare_official',compare)
    audit.compare_once(conn)
    audit.compare_once(conn)
    report=audit.summary(conn)
    assert called==['lh_service']
    assert report['official']['lh_service']['matched']==1
    assert 'key-never-display' not in str(report)


def test_unrelated_file_and_conflicting_weekday():
    result=audit.assess(row(),page('공고문 참조'),'주차장 사용허가 입찰서 제출기한 2026.12.21. 16시')
    assert 'deadline' not in result
    assert result['file_error']
    assert 'deadline' not in audit.assess(row(),page('접수기간 2026.12.10 ~ 12.16.(목)'))
    assert 'deadline' not in audit.assess(row(),page(),'참여기업 모집 공고 서류 접수: 2025년 1월 26일(월) ~ 1월 30일(금) 18:00까지')
    for title in ('기부금품 모집 등록 공고', '평가자료 공개 및 의견수렴 공고'):
        assert 'deadline' not in audit.assess(row(title=title),page())


def test_extension_and_other_activities():
    text = ('업체 모집기간 연장 공고. 접수 ❍ 연장기간 : 2026.12.11.(금) ~ 12.16.(수) 09:00~18:00'
            ' - 당초 접수기간 : 2026.12.8.(화) ~ 12.10.(목)')
    assert audit.assess(row(),page(text))['deadline']=='2026-12-16 18:00:00'
    assert 'deadline' not in audit.assess(row(),page('변경 전 접수기간 : 2026.12.8.(화) ~ 12.10.(목)'))
    assert 'deadline' not in audit.assess(row(),page('사업 연장기간 : 2026.12.11 ~ 12.29'))
    assert 'deadline' not in audit.assess(row(title='응시수수료 환불 안내'),page())
    assert 'deadline' not in audit.assess(row(),page('미제출 증빙서류 제출 - 2026.12.21 18시까지'))
    assert 'deadline' not in audit.assess(row(),page('변동자 추가 접수 : 2026.12.10 ~ 12.25'))


def test_revision_of_supplement(conn):
    assert audit.summary(conn)['pending']==1
    audit.store(conn,[(row(),audit.assess(row(),page()))])
    saved=dict(conn.execute('select * from tenders').fetchone())
    newer=audit.assess(saved,page('접수마감 2026.12.26 10:00'))
    newer['checked_at']='2027-01-01 13:00:00'
    audit.store(conn,[(saved,newer)])
    assert conn.execute('select deadline_date from tenders').fetchone()[0].startswith('2026-12-26 10:00')
    conn.execute("update tenders set status='취소공고',deadline_date=null,extra_data=null")
    assert not audit.pick(conn,None)
    assert audit.summary(conn)['deadlines']==0


def test_attachment_retry_updates_without_changing_list_deadline(conn,monkeypatch):
    import threading
    lock=threading.Lock()
    failed=audit.assess(row(),page(),file_error='첨부 접속 실패 ReadTimeout')
    audit.store(conn,[(row(),failed)])
    conn.execute("update notice_checks set checked_at='2026-01-02 00:00:00'")
    monkeypatch.setattr(audit,'official_status',lambda:{})
    monkeypatch.setattr(audit,'verify',lambda r:audit.assess(r, page()))
    assert audit.run_batch(conn,{'다른 시'},lock)==0
    assert audit.run_batch(conn,{'경기도'},lock)==1
    assert audit.summary(conn)['retries']==1
    assert audit.run_batch(conn,{'경기도'},lock)==0


def test_no_other_request_after_rate_limit(conn):
    failed=audit.assess(row(),page(),file_error='첨부 HTTP 429')
    audit.store(conn, [(row(),failed)])
    conn.execute("insert into tenders select 15,source_site,title,'FEED:gg:108',url,status,announced_date,null,null from tenders where id=12")
    assert not audit.pick(conn,None)
    conn.execute("update notice_checks set checked_at='2026-01-02 00:00:00'")
    assert len(audit.pick(conn,None))==1


@pytest.mark.parametrize('url', [
    'https://www.sbiz24.kr/#/pbanc/869',
    'https://www.bojo.go.kr/bojo.do?pid=POPUP&nttId=12',
    'https://www.smart-factory.kr/usr/bg/ba/ma/bsnsPbancDtl?pbancId=2027-U-0001&pbancSn=0',
    'https://www.kosmes.or.kr/nsh/SH/NTS/SHNTS005M0.do',
])
def test_browser_or_list_only_does_not_report_false_failure(url,conn):
    conn.execute('update tenders set url=?',(url,))
    assert audit.waiting(row(url=url))['state']=='manual'
    assert not audit.pick(conn,None)


def test_repeat_check_with_same_deadline_keeps_trend_cache(conn):
    result = dict(audit.assess(row(), page()), checked_at='2026-12-18 11:00:00')
    start = audit.tender_revision
    audit.store(conn, [(row(), result)])
    assert audit.tender_revision > start
    current = dict(conn.execute('SELECT * FROM tenders').fetchone())
    revised = audit.tender_revision
    assert audit.store(conn, [(current, dict(result, checked_at='2026-12-18 12:00:00'))]) == 1
    assert audit.tender_revision == revised
