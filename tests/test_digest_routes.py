"""실제 SMTP나 외부 API 없이 회원·권한·발송 흐름 검증."""
import re
from datetime import datetime

import pytest

from database import db, User


@pytest.fixture
def member_app(app, make_user, monkeypatch):
    from routes import digest
    import newsletter
    from digest_store import connect, ensure_schema
    from routes import auth
    app.register_blueprint(auth.bp)
    app.register_blueprint(digest.bp)
    with connect() as c:
        ensure_schema(c)
    mailbox = []
    monkeypatch.setattr(newsletter, 'smtp_config', lambda: {
        'user': 'from@example.org', 'password': 'fake', 'base_url': 'https://example.org'})
    monkeypatch.setattr(newsletter, '_send_one', lambda *args: mailbox.append(args))
    ids = [make_user(role).id for role in ('user', 'user', 'moderator', 'admin')]
    return app.test_client(), ids, mailbox


def login(client, uid):
    with client.session_transaction() as s:
        s['user_id'] = uid


def verify(client, mailbox, email='first@example.com'):
    assert client.post('/api/digest/verify', json={'email': email}).status_code == 200
    code = re.search(r'\b\d{6}\b', mailbox[-1][-1])[0]
    return client.post('/api/digest/confirm', json={'email': email, 'code': code})


def start(client):
    prefs = client.get('/api/digest').json['prefs']
    prefs['news_keywords'] = ['교육 + 인재', 'HR']
    return client.post('/api/digest', json={'prefs': prefs, 'enabled': True, 'consent': True, 'start': True})


def test_consent_identity_and_ownership(member_app):
    client, ids, mailbox = member_app
    assert client.get('/api/digest').status_code == 401
    login(client, ids[0])
    assert not client.get('/api/digest').json['enabled']
    assert start(client).status_code == 400
    assert verify(client, mailbox).status_code == 200
    assert client.get('/api/digest').json['verified']
    assert client.post('/api/digest/verify', json={'email': 'first@example.com'}).status_code == 429
    assert start(client).json['enabled']
    prefs = client.get('/api/digest').json['prefs']
    assert client.post('/api/digest', json={'enabled': True, 'prefs': prefs}).status_code == 200
    client.post('/api/digest/stop', json={})
    assert client.post('/api/digest', json={'enabled': True, 'prefs': prefs}).status_code == 400
    for key, bad in [('weekdays', [True]), ('weekdays', []),
                     ('tender_keywords', ['+']), ('news_keywords', ['x']*11)]:
        assert client.post('/api/digest', json={'prefs': {**prefs, key: bad}, 'enabled': False}).status_code == 400
    login(client, ids[1])
    assert client.get('/api/digest').json['prefs']['news_keywords'] == []
    assert client.post('/api/digest/verify', json={'email': 'FIRST@example.com'}).status_code == 409
    for uid in ids[:3]:
        login(client, uid)
        assert client.get('/api/admin/digest').status_code == 403
    login(client, ids[-1])
    report = client.get('/api/admin/digest?days=7').json
    assert len(report['members']) == 4
    assert 'news_keywords' not in str(report)
    assert len(mailbox) == 1


def test_verification_attempt_limit(member_app):
    client, ids, box = member_app
    login(client, ids[0])
    email = 'first@example.org'
    assert client.post('/api/digest/verify', json={'email': 'x@example.org\nBcc: recipient@test.io'}).status_code == 400
    assert client.post('/api/digest/verify', json={'email': email}).status_code == 200
    code = re.search(r'\b\d{6}\b', box[-1][-1])[0]
    for _ in range(5):
        result = client.post('/api/digest/confirm', json={'email': email, 'code': str((int(code)+1)%1000000).zfill(6)})
        assert result.status_code == 400
    assert client.post('/api/digest/confirm', json={'email': email, 'code': code}).status_code == 400
    assert not client.get('/api/digest').json['verified']


def test_stop_and_email_change(member_app):
    from digest_store import connect
    client, ids, mailbox = member_app
    login(client, ids[0])
    verify(client, mailbox)
    assert start(client).json['enabled']
    with connect() as c:
        link = '/digest/stop/' + c.execute('SELECT stop_token FROM digest_subscriptions').fetchone()[0]
    anonymous = client.application.test_client()
    assert anonymous.get(link).status_code == 200
    assert client.get('/api/digest').json['enabled']
    assert anonymous.post(link).status_code == 200
    assert not client.get('/api/digest').json['enabled']
    assert start(client).json['enabled']
    anonymous.post(link)
    assert client.get('/api/digest').json['enabled']
    user = db.session.get(User, ids[0])
    user.email = 'changed@example.org'
    db.session.commit()
    assert not client.get('/api/digest').json['verified']
    assert not client.get('/api/digest').json['enabled']


def test_owned_mail_and_report(member_app, make_tender):
    from digest_store import connect
    client, ids, mailbox = member_app
    day = datetime.now().date().isoformat()
    login(client, ids[0])
    verify(client, mailbox)
    assert start(client).json['enabled']
    make_tender(id=15, tender_number='LOCAL-15', source_site='기관', title='교육 사업')
    make_tender(id=17, tender_number='LOCAL-17', source_site='기관', title='다른 공고')
    token = 'A'*32
    link = '/digest/read/' + token
    with connect() as c:
        c.execute("""INSERT INTO digest_deliveries(user_id,day,token,status,created_at,updated_at,accepted_at)
                     VALUES (?,?,?,'accepted',?,?,?)""", (ids[0],day,token,day,day,day))
        c.execute("INSERT INTO digest_items VALUES(1,'tenders',15,'tender:LOCAL-15','교육 사업',NULL)")
        c.execute("INSERT INTO digest_items VALUES(1,'tenders',17,'tender:OLD-77','이전 공고',NULL)")
        c.commit()
    assert client.application.test_client().get(link).status_code == 302
    login(client, ids[1])
    assert client.get(link).status_code == 404
    assert client.post(link).status_code == 404
    assert client.post(link+'/tender/15',json={}).status_code == 404
    login(client, ids[0])
    assert client.get(link).status_code == 200
    assert client.get(link+'/tender/15').status_code == 302
    with connect() as c:
        assert c.execute('SELECT received_at FROM digest_deliveries').fetchone()[0] is None
        assert c.execute('SELECT opened_at FROM digest_items').fetchone()[0] is None
    assert client.post(link).status_code in (200,302,303)
    assert client.post(link+'/tender/16',json={}).status_code == 404
    assert client.get(link+'/tender/17').status_code == 410
    assert client.post(link+'/tender/15',json={}).status_code == 200
    assert client.post(link+'/tender/15',json={}).status_code == 200
    login(client,ids[-1])
    report = client.get('/api/admin/digest?days=7').json
    row = next(r for r in report['members'] if r['user_id']==ids[0])
    assert (row['accepted'],row['received'],row['opened'],row['total']) == (1,1,1,2)
    assert report['deliveries'][0]['tenders'][0]['opened_at']
    assert token not in str(report)
    assert client.get('/api/admin/digest?days=0').status_code == 400
    login(client,ids[0])
    client.post('/api/digest/stop',json={})
    with connect() as c:
        c.execute('UPDATE digest_items SET opened_at=NULL')
        c.commit()
    for restart in [False, True]:
        if restart:
            assert start(client).json['enabled']
        assert client.get(link+'/tender/15').status_code==302
        client.post(link+'/tender/15',json={})
        with connect() as c:
            assert not c.execute('SELECT count(opened_at) FROM digest_items').fetchone()[0]
    db.session.delete(db.session.get(User,ids[0]))
    db.session.commit()
    with connect() as c:
        assert c.execute('SELECT COUNT(*) FROM digest_items').fetchone()[0] == 0


def test_account_screen_and_digest_share_verification(member_app):
    client, ids, box = member_app
    login(client, ids[0])
    assert client.post('/api/me/email/request-verify',json={'email':'one@example.org'}).status_code == 200
    code = re.search(r'\b\d{6}\b',box[-1][-1])[0]
    assert client.post('/api/me/email/confirm', json={'code':code}).status_code == 200
    assert client.get('/api/digest').json['verified']
    assert start(client).json['enabled']
    db.session.get(User,ids[0]).status='suspended'
    db.session.commit()
    assert client.get('/api/digest').status_code == 403
    db.session.get(User,ids[0]).status='active'
    db.session.commit()
    assert not client.get('/api/digest').json['enabled']
