"""관리 화면의 분모·근거·변경 이력. 임시 DB만 사용한다."""
from datetime import datetime, timedelta
import sqlite3
import json

import pytest
from database import db
import notice_audit as audit
import notice_quality as quality


SITE = {'busan': {'name': '부산광역시'}}
TITLE = '미래 산업 육성 사업 신청 공고'
URL = 'https://www.busan.go.kr/nbgosi/view?sno=12345&curPage=1'
NOW = datetime(2026, 12, 14, 15, 20)
AT = '2026-12-14 15:10:00'


@pytest.fixture
def conn():
    c = sqlite3.connect(':memory:')
    c.row_factory = sqlite3.Row
    c.execute('CREATE TABLE tenders (id INTEGER PRIMARY KEY,source_site,title,tender_number,url,'
              'status,announced_date,deadline_date,extra_data)')
    c.execute('CREATE TABLE crawl_logs (id INTEGER PRIMARY KEY,started_at,site_results,status)')
    audit.ensure_schema(c)
    yield c
    c.close()


def add(c, n, site='부산광역시'):
    c.execute('INSERT INTO tenders VALUES (?,?,?,?,?,?,?,?,?)',
              (n, site, TITLE, f'공고-{n}', URL, '일반', '2026-12-07', None, None))
    return audit._load(c, n)


def pair(row, at=AT, closing='17:00', price='6,000,000'):
    page = dict(match=True, text=TITLE + '\n접수 마감 2026.12.20. 16:00\n기초금액: 금5,000,000원')
    file = TITLE + '\n접수 마감 2026.12.20. ' + closing + '\n기초금액: 금' + price + '원'
    return dict(audit.assess(row, page, file, '공고문.pdf'), checked_at=at, file_checked=True)


def test_two_conflicts_and_no_copy_of_an_ambiguous_deadline(conn):
    row = add(conn, 1)
    review = pair(row)
    assert not review.get('deadline') and 'budget' not in review
    assert audit.store(conn, [(row, review)]) == 1
    items = quality.conflicts(conn, SITE)['items']
    assert len(items) == 2
    by_kind = {i['kind']:i for i in items}
    assert by_kind['budget']['body'] == '5,000,000원'
    assert by_kind['budget']['attachment'] == '6,000,000원'
    assert by_kind['deadline']['body'].endswith('16:00')
    assert by_kind['deadline']['attachment'].endswith('17:00')
    assert not audit._load(conn,1)['deadline_date']
    assert audit.store(conn, [(row, review)]) == 0
    assert len(quality.conflicts(conn, SITE)['items']) == 2


def test_conflicting_number_is_distinct_from_missing_proof(conn):
    row = add(conn, 1)
    text = TITLE + '\n고시공고번호\n2026-12\n부서명\n부산광역시 기장소방서 소방행정과'
    doc = '기장소방서 공고 제2026-120호\n' + TITLE
    first = audit.assess(row, dict(match=True,text=text),doc,'첨부.pdf')
    other = add(conn,2)
    second = audit.assess(other,dict(match=True,text=TITLE),'사업신청서', '지원서.hwp')
    audit.store(conn, [(row, first),(other,second)])
    item, = quality.conflicts(conn,SITE)['items']
    assert (item['id'],item['kind'],item['body'],item['attachment']) == (1,'number','2026-12','2026-120')
    assert item['filename']=='첨부.pdf'
    conn.execute("UPDATE tenders SET title='정정공고' WHERE id=1")
    assert quality.conflicts(conn,SITE)['items'] == []


def test_review_uses_optimistic_token_and_reopens_changed_values(conn):
    row = add(conn,1)
    audit.store(conn,[(row,pair(row))])
    def current():
        return next(i for i in quality.conflicts(conn,SITE)['items'] if i['kind']=='deadline')
    item = current()
    params = dict(kind='deadline', token=item['token'], note='공고 확인 중',status='hold')
    quality.decide(conn,1,params,'담당자')
    assert current()['status']=='hold' and current()['history'][0]['by']=='담당자'
    with pytest.raises(quality.StaleReview):
        quality.decide(conn,1,params,'담당자')
    audit.store(conn,[(row,pair(row,'2026-12-14 15:11:00'))])
    assert current()['status']=='hold' and current()['first_at']==AT
    audit.store(conn,[(row,dict(audit.assess(row,None,error='HTTP 429'),checked_at='2026-12-14 15:12:00'))])
    assert current()['status']=='hold'
    audit.store(conn,[(row,pair(row,'2026-12-14 15:13:00','18:00'))])
    assert current()['status']=='open'
    audit.store(conn,[(row,pair(row,'2026-12-14 15:14:00','16:00','5,000,000'))])
    assert not quality.conflicts(conn,SITE)['items']


def test_counts_use_actual_denominators_and_latest_identity(conn):
    for n, age in enumerate((1,2,12)):
        conn.execute('INSERT INTO crawl_logs VALUES (?,?,?,?)', (n, str(NOW-timedelta(days=age)),
                     '{"busan":{"success":true,"count":10}}' if n!=1 else '{"busan":{"success":false,"count":0}}','completed'))
    row = add(conn,1,'busan')
    failed = add(conn,2)
    other = add(conn,3)
    idle = add(conn,4)
    add(conn,5)
    good = pair(row, closing='16:00', price='5,000,000')
    bad = dict(audit.assess(failed,None,error='HTTP 400'), checked_at=AT)
    old = dict(bad, checked_at='2026-11-29 00:00:00')
    audit.store(conn, [(row,good),(failed,bad),(other,old),(idle,good)])
    conn.execute("UPDATE tenders SET title='수정' WHERE id=4")
    report = quality.report(conn,SITE,7,now=NOW)
    item, = report['rows']
    assert item['collection']==[1,2] and item['origin']==[1,2]
    assert item['file']==[1,1] and item['deadline']==[1,2] and item['errors']==1
    assert report['totals']['pending']==1
    assert quality.report(conn,SITE,30,now=NOW)['rows'][0]['collection']==[2,3]
    issues = quality.report(conn,SITE,30,site='부산광역시',kind='issue',page=1,now=NOW)
    assert {i['id'] for i in issues['items']}=={2,3}
    assert issues['items'][0]['first_at']==old['checked_at']


def test_quality_and_conflicts_are_admin_only(tenders_app,client,login,make_user):
    for url in ('/api/quality','/api/quality/items?site=부산광역시','/api/conflicts'):
        assert client.get(url).status_code==401
    login(make_user(role='moderator'))
    assert client.get('/api/conflicts').status_code==403
    assert client.post('/api/conflicts/1',json={}).status_code==403
    login(make_user(role='admin'))
    assert client.get('/api/quality?days=12').status_code==400
    assert client.get('/api/quality/items').status_code==400
    assert client.get('/api/conflicts').get_json()['items']==[]
    assert client.post('/api/conflicts/3',json={}).status_code==400


def test_review_via_api_is_durable(tenders_app,client,login,make_user,make_tender):
    login(make_user(role='admin'))
    tender = make_tender(source_site='부산광역시',title=TITLE,url=URL,deadline_date=None)
    number = tender.id
    c=db.session.connection().connection.driver_connection
    c.row_factory=sqlite3.Row
    audit.ensure_schema(c)
    row=audit._load(c,number)
    audit.store(c,[(row,pair(row))])
    item=client.get('/api/conflicts').get_json()['items'][0]
    args=dict(kind=item['kind'],token=item['token'],note='확인 완료',status='reviewed')
    url='/api/conflicts/'+str(number)
    assert client.post(url,json=dict(args,note='')).status_code==400
    assert client.post(url,json=args).status_code==200
    assert client.post(url,json=args).status_code==409
    items=client.get('/api/conflicts').get_json()['items']
    assert [i['status'] for i in items if i['kind']==item['kind']]==['reviewed']


def test_approval_document_does_not_displace_public_notice():
    title = '2026년 산업맞춤형 혁신바우처 지원사업 과제 모집'
    approval = ('a', '[본문] ' + title + '공고 승인.pdf (파일크기: 211 KB )')
    notice = ('b', '붙임1. ' + title + ' 공고문.hwpx (파일크기: 171 KB )')
    assert audit._document_choices({'title':title}, [approval,notice]) == [notice]


def test_incomparable_amounts_cannot_clear_prior_conflict(conn):
    row = add(conn,1)
    audit.store(conn,[(row,pair(row))])
    page = dict(match=True,text=TITLE + '\n기초금액 금5,000,000원')
    review = audit.assess(row,page,TITLE + '\n추정금액 금5,000,000원','공고문.pdf')
    assert 'budget' not in review.get('agreed',[])
    assert 'budget' not in review.get('conflicts',{})
    assert not review.get('budget')
    audit.store(conn,[(row,dict(review,checked_at='2026-12-14 15:11:00'))])
    assert len(quality.conflicts(conn,SITE)['items'])==2
    a = {'budget':100,'budget_evidence':'사업금액 금100원'}
    b = {'budget':200,'budget_evidence':'사업금액 200원'}
    assert quality.differences(a,b)['budget'][:2] == ['100원','200원']


def test_conflict_is_not_a_successful_attachment_verification():
    assert quality.file_status({'file_checked':True,'conflicts':{'budget':['a','b','c']}})=='failed'
    assert quality.file_status({'no_document':True,'file_error':'첨부 HTTP 403'})=='failed'
    assert quality.file_status({'no_document':True,'file_error':'공식 접수표만 확인 · 이미지 본문과 첨부 미확인'})=='none'


def test_number_clash_retracts_only_supplement_from_same_file(conn):
    proof = dict(filename='공고.pdf',deadline='2026-12-19 13:00:00',deadline_source='첨부 공고문',
                 budget=145000000,budget_source='첨부 공고문',eligibility='시 관내',eligibility_source='본문')
    extra = json.dumps(dict(notice_verification=proof,notice_number='화천군 공고 제2026-41호'))
    page = dict(match=True,text='공고번호\n화천군 공고 제2026-41호\n'+TITLE)
    doc = '화천군 공고 제2026-42호\n'+TITLE
    for n,name in enumerate(['공고.pdf','참고.pdf'],1):
        add(conn,n)
        conn.execute('UPDATE tenders SET deadline_date=?,extra_data=? WHERE id=?',(proof['deadline'],extra,n))
        row = audit._load(conn,n)
        review = audit.assess(row,page,doc,name)
        assert review['conflicts']['number'][:2] == ['2026-41','2026-42']
        audit.store(conn,[(row,review)])
        current = audit._load(conn,n)
        saved = json.loads(current['extra_data'])['notice_verification']
        assert saved['eligibility']=='시 관내'
        assert bool(current['deadline_date']) == (n==2)
        assert bool(saved.get('budget')) == (n==2)
    for other in (doc.replace('화천군','의령군'),doc+' 화천군 공고 제2026-43호',doc.replace('공고 제','고시 제')):
        assert not audit.assess(row,page,other,'공고.pdf').get('conflicts')


def test_scan_confirmed_after_mismatch_and_existing_deadlines(conn):
    row = dict(add(conn,1),extra_data='{"notice_number":"전의면 공고 제2026-41호"}')
    body = '전의면 공고 제2026-41호\n접수마감 2026.12.18. 16:00'
    page = dict(match=True,text='공고번호\n'+body)
    result = audit._check_scan(row,page,body.replace('16:00','17:00'))
    audit.store(conn,[(row,dict(result,checked_filename='표지.pdf',checked_at=AT))])
    confirmed = audit._check_scan(row,page,body)
    assert 'deadline' in confirmed.get('agreed',[])
    for i,name in enumerate(['다른.pdf','표지.pdf']):
        audit.store(conn,[(row,dict(confirmed,checked_filename=name,checked_at=f'2026-12-14 15:1{i+1}:00'))])
        assert len(quality.conflicts(conn,SITE)['items']) == 1-i
    row = add(conn,2)
    review = pair(dict(row,deadline_date='2026-12-20'))
    audit.store(conn,[(row,review)])
    items = quality.report(conn,SITE,7,site='부산광역시',kind='file',now=NOW)['items']
    assert len(items)==1 and '마감' in items[0]['reason']


def test_expired_origins_and_queued_files_remain_visible_separately(conn):
    expired, file = add(conn,1), add(conn,2)
    gone = audit.assess(expired,dict(match=False,unavailable='열람 권한 필요'))
    unclear = audit.assess(file,dict(match=True,text=TITLE),'다른 사업','첨부.pdf')
    audit.store(conn,[(expired,dict(gone,checked_at=AT)),(file,dict(unclear,checked_at=AT))])
    assert audit.notice_queue.queue_files(conn,str(NOW))==1
    r = quality.report(conn,SITE,7,now=NOW)['totals']
    assert (r['separate'],r['errors'],r['files'],r['queued_files']) == (1,0,1,1)
    detail = quality.report(conn,SITE,7,site='부산광역시',kind='separate',now=NOW)
    assert [i['id'] for i in detail['items']]==[1]
    detail = quality.report(conn,SITE,7,site='부산광역시',kind='file',now=NOW)
    assert '재대조 예약' in detail['items'][0]['reason']
    assert quality.report(conn,SITE,7,site='부산광역시',kind='issue',now=NOW)['total']==1


def test_recovery_separates_attempts_manual_actions_and_real_results(conn):
    files = [add(conn,n) for n in range(1,6)]
    failed = audit.assess(files[0],dict(match=True,text=TITLE),'엉뚱한 서식','서식.pdf')
    bad = audit.assess(files[0],None,error='HTTP 503')
    audit.store(conn,[(row,dict(failed if i<4 else bad,checked_at=AT)) for i,row in enumerate(files)])
    verified = pair(files[0], '2026-12-14 15:12:00','16:00','5,000,000')
    audit.store(conn,[(files[0],verified)])  # 수동 조치는 제외
    no_doc = dict(audit.assess(files[2],dict(match=True,text=TITLE)),checked_at=verified['checked_at'],no_document=True)
    audit.store(conn,[(files[1],verified),(files[2],no_doc),(files[3],pair(files[3],verified['checked_at'])),
                      (files[4],no_doc)],round_at=verified['checked_at'])
    r = quality.report(conn,SITE,7,now=NOW)['recovery']
    assert r['file'] == dict(attempted=3,recovered=1,unresolved=2,deadlines=1)
    assert r['origin'] == dict(attempted=1,recovered=1,unresolved=0,deadlines=0)
    assert r['since']==verified['checked_at']
    assert quality.report(conn,SITE,7,now=NOW+timedelta(days=7))['recovery']['file']['attempted']==0
    audit.store(conn,[(files[3],dict(verified,checked_at='2026-12-14 15:15:00'))],round_at='2026-12-14 15:15:00')
    conn.execute("UPDATE tenders SET title='다른 공고' WHERE id=2")
    assert quality.report(conn,SITE,7,now=NOW)['recovery']['file']==dict(attempted=2,recovered=1,unresolved=1,deadlines=1)

def test_prespec_does_not_publish_submission_terms_from_spec_or_wrong_file(conn):
    row = dict(add(conn,1),title='[사전규격공개] 미래 지역 통합정보시스템 개발')
    file = '제안요청서.pdf'
    doc = '미래 지역 통합정보시스템 개발 제안요청서\n입찰서 제출 마감일시 2026.12.20 18:00\n기초금액 5,000,000원'
    page = dict(match=True,text=row['title']+'\n사업명: 미래 지역 통합정보시스템 개발\n공개기간\n정식공고가 아니며 사전공개\n첨부파일\n'+file)
    r = audit.assess(row,page,doc,file)
    assert not r['file_error'] and r['state']=='empty' and '사전규격' in r['reason']
    assert not r.get('deadline') and not r.get('budget')
    other = audit.assess(row,page,doc.replace('개발','개발 감리'),file)
    assert other['file_error'] and not other.get('deadline')


def test_different_filename_with_other_file_on_board_is_not_accepted(conn):
    row=add(conn,1)
    page=dict(match=True,text=TITLE+'\n첨부파일\n모집공고문.pdf')
    result=audit.assess(row,page,TITLE+'\n접수마감 2026.12.20. 16:00','다른공고.pdf')
    assert result['file_error'] and not result.get('deadline')
