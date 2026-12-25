"""운영 DB 없이 실제 가입·검색·관심·메일 기록과 이용 통계를 대조한다."""
from datetime import datetime, timedelta

import pytest
from werkzeug.security import generate_password_hash

from database import db, User
import digest_store as store

START = datetime(2026, 12, 20, 23, 59, 42)
API = '/api/admin/usage'


@pytest.fixture
def installed(app, monkeypatch):
    import usage_monitor
    from routes import auth, pages, bookmarks, tenders, reasons
    for group in (auth, pages, bookmarks, tenders, reasons):
        app.register_blueprint(group.bp)
    app.jinja_env.filters['safe_url'] = lambda value: value or '#'
    app.jinja_env.filters['format_price'] = lambda value: str(value)
    app.jinja_env.globals.update(now=datetime.now, parse_g2b_dt=lambda s: None)
    with store.connect() as c:
        store.ensure_schema(c)
    clock = [START]
    monkeypatch.setattr(store, 'now_kst', lambda: clock[0])
    usage_monitor.install(app)
    # 설치 함수의 실수로 인한 중복 집계를 예방한다.
    usage_monitor.install(app)
    return clock


def test_roles_and_coverage(installed, client, login, make_user):
    assert client.get(API).status_code == 401
    assert client.get('/admin/usage').status_code == 302
    for role in ['user', 'moderator']:
        login(make_user(role))
        assert client.get(API).status_code == client.get('/admin/usage').status_code == 403
    owner = make_user('admin')
    login(owner)
    result = client.get(API + '?days=7')
    assert result.status_code == 200 and 'no-store' in result.headers['Cache-Control']
    assert result.json['tracking_since'] == str(START)
    assert result.json['summary']['members'] == 3
    assert len(result.json['daily']) == 7
    assert result.json['summary']['active'] == 0
    assert client.get('/admin/usage').status_code == 200
    assert client.get(API).json['summary']['visits'] == 0
    owner.status = 'suspended'
    db.session.commit()
    assert client.get(API).status_code == client.get('/admin/usage').status_code == 403


def test_real_member_actions_vs_auto_requests(installed, client, login, make_user, make_tender):
    u, admin = make_user(), make_user('admin')
    u.password_hash = generate_password_hash('test_password')
    db.session.commit()
    tender_id = make_tender(title='교육 지원 용역').id
    assert client.get('/search').status_code == 302
    for pw in ['wrong','test_password']:
        client.post('/login', data={'username':u.username, 'password':pw})
    for path in ['/', '/search', '/bookmarks', f'/tender/{tender_id}', f'/tender/{tender_id}']:
        assert client.get(path).status_code == 200
    client.get('/search', headers={'Sec-Purpose':'prefetch'})
    client.head('/search')
    client.get('/tender/999999')
    client.get('/api/bookmarks/ids')
    client.get('/api/tenders')
    header = {'X-Usage-Search':'1'}
    assert client.get('/api/tenders?include_keywords=private_keyword',headers=header).status_code == 200
    client.get('/api/tenders?page=2', headers=header)
    client.get('/api/tenders?notice_kind=bad_input', headers=header)
    for expected in [True, False]:
        result = client.post('/api/bookmarks/toggle',json={'tender_id':tender_id})
        assert result.json['bookmarked'] is expected
    assert client.post(f'/api/tenders/{tender_id}/memos',json={'content':'private_memo'}).status_code == 201
    assert client.post(f'/api/tenders/{tender_id}/memos',json={}).status_code == 400
    login(admin)
    data = client.get(API).json
    m = next(row for row in data['members'] if row['user_id'] == u.id)
    assert (m['visits'],m['logins'],m['views'],m['searches'],m['bookmarks'],m['reviews']) == (5,1,2,1,1,1)
    assert data['existing'] == {'views':1,'bookmarks':0,'memos':1}
    assert data['summary']['active'] == 1
    assert data['daily'][-1]['active'] == 1
    assert sum(menu['count'] for menu in data['menus']) == 5
    assert m['last_seen'] == str(START)
    assert 'email' not in m
    with store.connect() as c:
        rows = repr([tuple(r) for r in c.execute('SELECT * FROM usage_daily')])
    for secret in ['private_keyword','private_memo', '127.0.0.1', 'test_password']:
        assert secret not in str(data) + rows


@pytest.mark.parametrize('same_user', [False, True])
def test_login_post_uses_submitted_account(installed, client, make_user, make_tender, same_user):
    from database import Bookmark

    old = make_user('admin')
    target = old if same_user else make_user()
    target.password_hash = generate_password_hash('correct')
    db.session.commit()
    with client.session_transaction() as s:
        s.update(user_id=old.id, role=old.role, digest_email='old@example.org',
                 digest_next='/digest/read/abcdefghijklmnopqrst',
                 pending_social={'provider': 'google', 'id': 'old-link'})

    response = client.post('/login', data={'username': target.username, 'password': 'correct', 'next': '/me'})
    assert response.status_code == 302 and response.location == '/me'
    with client.session_transaction() as s:
        assert s.permanent and (s['user_id'], s['role']) == (target.id, target.role)
        assert not {'digest_email', 'digest_next', 'pending_social'} & s.keys()
    assert target.google_id is None
    assert target.username in client.get('/me').get_data(as_text=True)
    tid = make_tender().id
    assert client.post('/api/bookmarks/toggle', json={'tender_id': tid}).json['bookmarked']
    assert Bookmark.query.one().user_id == target.id
    memo = client.post(f'/api/tenders/{tid}/memos', json={'content': 'test'})
    assert memo.status_code == 201 and memo.json['user_id'] == target.id
    with store.connect() as c:
        logins = c.execute("SELECT user_id, hits FROM usage_daily WHERE metric='logins'")
        assert list(map(tuple, logins)) == [(target.id, 1)]


def test_failed_login_ends_previous_session(installed, client, login, make_user):
    login(make_user('admin'))
    other = make_user()
    other.password_hash = generate_password_hash('correct')
    db.session.commit()
    response = client.post('/login', data={'username': other.username, 'password': 'wrong'})
    assert response.status_code == 200
    assert '아이디 또는 비밀번호가 올바르지 않습니다.' in response.get_data(as_text=True)
    assert client.get('/api/bookmarks/ids').status_code == 401
    assert client.get('/me').location.startswith('/login')


def test_login_get_keeps_current_account(installed, client, login, make_user):
    user = make_user()
    login(user)
    response = client.get('/login')
    assert response.status_code == 302 and response.location == '/'
    assert user.username in client.get('/me').get_data(as_text=True)


def test_kst_dates_activity_members_and_mail(installed, client, login, make_user):
    a,b,admin = make_user(),make_user(),make_user('admin')
    login(a)
    client.get('/search')
    installed[0] += timedelta(minutes=1)
    client.get('/search')
    login(b)
    client.get('/')
    with store.connect() as c:
        for i, day in enumerate(('2026-12-20','2026-12-21'),1):
            c.execute("""INSERT INTO digest_deliveries
                (id,user_id,day,token,status,created_at,updated_at,accepted_at,received_at,slot)
                VALUES (?,?,?,?,'accepted',?,?,?,?,?)""",
                (i,a.id,day,'private_token_'+str(i),day,day,day,day,'08:00'))
            c.execute("INSERT INTO digest_items VALUES(?,'tenders',?,?,'private_title',?)",
                      (i,i,'tender:'+str(i),day))
    login(admin)
    result = client.get(API+'?days=30').json
    assert [r['active'] for r in result['daily'][-2:]] == [1,2]
    assert result['summary']['active'] == 2
    assert result['summary']['visits'] == 3
    assert result['summary']['opened'] == 2
    data = client.get(API+'?start=2026-12-20&end=2026-12-20').json
    assert data['summary']['active'] == 1 and len(data['daily']) == 1
    for metric in ('accepted','received','total','opened'):
        assert data['summary'][metric] == 1
    assert 'private_token' not in str(data) and 'private_title' not in str(data)
    assert next(m for m in data['members'] if m['user_id']==b.id)['last_seen'] is None


@pytest.mark.parametrize('query', ['days=0','days=01','days=365','start=2026-12-10',
    'start=2026-12-20&end=2026-12-10','start=2026-10-11&end=2026-12-31',
    'start=2026-01-01&end=2026-12-20','start=2026-12-00&end=2026-12-18'])
def test_invalid_period(installed, client, login, make_user, query):
    login(make_user('admin'))
    assert client.get(API+'?'+query).status_code == 400


def test_clean_expired_deleted_and_disabled(installed, client, login, make_user):
    u = make_user()
    login(u)
    client.get('/search')
    installed[0] += timedelta(days=90)
    client.get('/search')
    with store.connect() as c:
        assert list(map(tuple,c.execute('SELECT day,hits FROM usage_daily'))) == [('2027-03-20',1)]
    u.status='suspended'
    db.session.commit()
    client.get('/search')
    with store.connect() as c:
        assert c.execute('SELECT sum(hits) FROM usage_daily').fetchone()[0] == 1
    db.session.delete(db.session.get(User,u.id))
    db.session.commit()
    with store.connect() as c:
        assert not c.execute('SELECT * FROM usage_daily').fetchall()


def test_busy_statistics_do_not_break_page(installed,client,login,make_user):
    login(make_user())
    with store.connect() as c:
        c.execute('BEGIN IMMEDIATE')
        assert client.get('/search').status_code == 200


def test_suspension_preserves_historical_totals(installed,client,login,make_user):
    member, admin = make_user(), make_user('admin')
    login(member)
    client.get('/search')
    member.status = 'suspended'
    db.session.commit()
    client.get('/search')
    login(admin)
    data = client.get(API).json
    assert data['summary']['active'] == 1
    assert data['summary']['visits'] == 1
    assert next(m for m in data['members'] if m['user_id']==member.id)['visits'] == 1


def test_separate_coverage_from_persisted_views(installed,client,login,make_user,make_tender):
    from database import TenderView
    owner,member = make_user('admin'),make_user()
    db.session.add(TenderView(tender_id=make_tender().id,user_id=member.id))
    db.session.commit()
    login(owner)
    data=client.get(API+'?start=2026-12-10&end=2026-12-19').json
    assert data['tracking_since'][:10] > data['end']
    assert data['summary']['active']==data['summary']['views']==0
    assert data['existing']['views']==1
