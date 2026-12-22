"""실제 저장·정기 예약·수동 점검 경로와 메일 발송 연결을 외부 호출 없이 검증한다."""
from datetime import datetime, timedelta
import json
from unittest.mock import Mock

import pytest

import digest_delivery
import digest_jobs
import digest_store as store
from database import db, Tender, CrawlLog


@pytest.fixture
def setup_cycle(app, make_user, monkeypatch):
    import scheduler
    monkeypatch.setattr(scheduler.CrawlScheduler, '_load_crawlers', lambda self: None)
    monkeypatch.setattr(scheduler, '_store_new_vectors', lambda: None)
    monkeypatch.setattr(scheduler.git_sync,'pull',lambda:None)
    monkeypatch.setattr(scheduler.git_sync,'push',lambda:None)
    runner = scheduler.CrawlScheduler(app)
    app.crawler_scheduler = runner
    monkeypatch.setattr(runner,'_get_crawl_times',lambda:['09:00','13:00'])
    runner.crawlers = {'test': Mock(site_name='기관', driver=None)}
    calls=[]
    def simulate(key,obj):
        calls.append(key)
        notices=[dict(tender_number=f'N{len(calls)}',agency='시험기관',title=f'교육 운영 {len(calls)}차 용역',
                      source_site='테스트기관', announced_date=datetime.now()-timedelta(days=1),
                      deadline_date=datetime.now()+timedelta(days=5),bid_method='일반')]
        return dict(success=True, count=1, data=notices, errors=[]),'ok'
    monkeypatch.setattr(runner,'_run_crawler_with_timeout',simulate)
    digest_jobs.initialize_mail(app)
    uid=make_user().id
    with store.connect() as c:
        prefs=dict(store.defaults(), tender_keywords=['교육'],times=['06:00','18:00'])
        c.execute("UPDATE users SET email='member@example.org' WHERE id=?",(uid,))
        c.execute("""INSERT INTO digest_subscriptions VALUES(?, 'member@example.org',1,?,?,?,?)""",
                   (uid,'2020-01-01 00:00:00',json.dumps(prefs),'test','2020-01-01 00:00:00'))
        c.commit()
        yield runner,c,calls


def tick(c, sent, now):
    return digest_delivery.run_due(c, now=now,
        config=dict(base_url='https://example.org',user='test',password='fake'),
        send=lambda *args:sent.append(args[-1]))


def test_automatic_twice_manual_never(setup_cycle):
    runner,c,calls=setup_cycle
    runner._add_crawl_jobs()
    sent=[]
    jobs=sorted(runner.scheduler.get_jobs(),key=lambda job:job.id)
    assert len(jobs)==2
    assert runner.run_manual_crawl()['new_tenders']==1
    now=store.now_kst()
    tick(c,sent,now)
    assert not sent
    for n,job in enumerate(jobs):
        job.func(*job.args, **job.kwargs)
        batch=c.execute("SELECT * FROM digest_batches ORDER BY slot DESC LIMIT 1").fetchone()
        assert batch['slot']==['09:00','13:00'][n] and json.loads(batch['new_numbers'])==[f'N{n+2}']
        at=now+timedelta(minutes=2+n*2)
        tick(c,sent,at)
        tick(c,sent,at+timedelta(minutes=1))
        assert len(sent)==n+1
        assert f'교육 운영 {n+2}차' in sent[n]
        assert '교육 운영 1차' not in sent[n]
        assert batch['slot'] in sent[n]
    assert '교육 운영 2차' not in sent[1]
    assert calls==['test']*3


def test_information_does_not_escape_uncommitted_or_failed_collection(setup_cycle):
    from digest_freshness import record
    runner,c,_=setup_cycle
    now=store.now_kst()
    for status in ('running','failed','stopped','completed'):
        log=CrawlLog(status=status,started_at=now,completed_at=now)
        db.session.add(log)
        db.session.flush()
        record(log,'09:00',{'only-this'})
        assert c.execute('SELECT count(*) FROM digest_batches').fetchone()[0]==0
        if status=='completed':
            db.session.rollback()
        else:
            db.session.commit()
    assert c.execute('SELECT count(*) FROM digest_batches').fetchone()[0]==0


def test_duplicate_batch_keeps_first_and_old_days_do_not_send(setup_cycle):
    from digest_freshness import record
    _,c,_=setup_cycle
    now=store.now_kst()-timedelta(days=1)
    for number in ('A','B'):
        log=CrawlLog(status='partial',started_at=now,completed_at=now)
        db.session.add(log)
        db.session.flush()
        record(log,'13:00',{number})
        db.session.commit()
    batch=c.execute('SELECT * FROM digest_batches').fetchone()
    assert batch['partial'] and json.loads(batch['new_numbers'])==['A']
    sent=[]
    tick(c,sent,store.now_kst())
    assert not sent and not c.execute('SELECT * FROM digest_deliveries').fetchall()


def test_mail_queue_fault_does_not_rollback_public_notice(setup_cycle):
    runner,c,_=setup_cycle
    c.execute('DROP TABLE digest_batches')
    c.commit()
    runner.run_crawl_job(scheduled_slot='09:00')
    assert Tender.query.count()==1
    assert CrawlLog.query.one().status in ('completed','partial')
