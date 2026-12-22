from datetime import datetime, timedelta
import json
from types import SimpleNamespace

from digest_store import connect, defaults


def test_private_news_only_opted_in(app, make_user):
    from digest_jobs import initialize_mail, refresh, schedule_mail
    from digest_selection import select_items
    initialize_mail(app)
    initialize_mail(app)
    jobs = []
    schedule_mail(app, SimpleNamespace(add_job=lambda *args, **kw: jobs.append((args,kw))))
    assert {j[1]['id']:j[1]['max_instances'] for j in jobs} == {'digest_collect':1,'digest_send':1}
    now = datetime(2026,12,21,8,20)
    prefs = {**defaults(), 'news_keywords':['디지털 + 직무교육']}
    calls = []
    def lookup(term):
        calls.append(term)
        return [dict(title='직장인 디지털 직무교육 프로그램 확대',
                     description='디지털 직무교육 프로그램을 전국으로 확대한다는 소식이 전해졌습니다.',
                     originallink='https://www.example.org/news/1',
                     pubDate='Mon, 21 Dec 2026 07:00:00 +0900')]
    uids = [make_user().id for n in range(3)]
    with connect() as c:
        for idx, uid in enumerate(uids):
            mail = f'test{idx}@example.org'
            c.execute('UPDATE users SET email=? WHERE id=?',(mail,uid))
            cfg = prefs if idx < 2 else {**prefs,'news_keywords':['보내지마']}
            c.execute('INSERT INTO digest_subscriptions VALUES(?,?,?,?,?,?,?)',
                      (uid,mail,idx<2,str(now),json.dumps(cfg),str(idx),str(now)))
        c.commit()
        refresh(c, now, lookup=lookup)
        refresh(c, now, lookup=lookup)
        assert calls == ['디지털 직무교육']
        row = c.execute('SELECT * FROM digest_news').fetchone()
        assert row['id'] < 0 and prefs['news_keywords'][0] not in row['passages']
        assert len(select_items(c,prefs,now)['news']) == 1
        assert c.execute("select count(*) from sqlite_master where name='hr_news'").fetchone()[0] == 0
        refresh(c,now+timedelta(days=1),lookup=lookup)
        assert len(calls)==2 and c.execute('SELECT COUNT(*) FROM digest_news').fetchone()[0]==1


def test_private_refresh_backoff(app,make_user):
    from digest_jobs import initialize_mail, refresh
    initialize_mail(app)
    now = datetime(2026,12,21,8,20)
    prefs = {**defaults(), 'news_keywords':['안전교육']}
    calls = []
    def lookup(term):
        calls.append(term)
        raise TimeoutError('should not leak the request')
    uid=make_user().id
    with connect() as c:
        c.execute("UPDATE users SET email='test@example.org' WHERE id=?",(uid,))
        c.execute('INSERT INTO digest_subscriptions VALUES(?,?,?,?,?,?,?)',
                     (uid,'test@example.org',1,str(now),json.dumps(prefs),'stop',str(now)))
        c.commit()
        for n in [0,1,11,12,22,23]:
            refresh(c,now+timedelta(minutes=n),lookup=lookup)
        assert calls==['안전교육','안전교육']
        assert c.execute('SELECT count(*) FROM digest_news').fetchone()[0]==0


def test_new_keywords_wait_briefly_until_refreshed(app, make_user):
    from digest_jobs import initialize_mail, news_pending
    initialize_mail(app)
    with connect() as c:
        now = datetime(2026,12,21,8,30)
        keywords = {**defaults(), 'news_keywords':['직무교육']}
        batch = {'slot':'09:00','completed_at':'2026-12-21 09:12:00'}
        now = now.replace(hour=9,minute=12)
        assert news_pending(c, keywords, now, batch)
        assert not news_pending(c, defaults(), now, batch)
        assert not news_pending(c, keywords, now+timedelta(minutes=10), batch)


def test_lookup_uses_relevance_without_user_info(monkeypatch):
    import digest_jobs
    import hr_news
    import io
    from urllib.parse import urlsplit, parse_qs
    urls = []
    def mock(request, timeout):
        urls.append(request.full_url)
        return io.BytesIO(b'{"items": []}')
    monkeypatch.setattr(hr_news, '_keys', lambda: {'X-Test':'test'})
    monkeypatch.setattr(digest_jobs, 'urlopen', mock)
    assert digest_jobs._lookup('직무교육') == []
    assert len(urls) == 1
    assert parse_qs(urlsplit(urls[0]).query) == {
        'query':['직무교육'], 'start':['1'], 'display':['50'], 'format':['json'], 'sort':['sim']}
