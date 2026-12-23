"""한 공고를 함께 쓰는 두 회사. 실제 라우트와 임시 SQLite만 사용한다."""
from datetime import datetime, timedelta
import json
from types import SimpleNamespace

import pytest

from database import (db, Bookmark, Company, DismissedTender, Filter, TenderMemo, TenderView,
                      User, UserPreference, UserPreferenceHistory)


@pytest.fixture
def site(app, make_user, monkeypatch, tmp_path):
    import digest_store
    import newsletter
    import usage_monitor
    from data_manager import DataManager
    from settings_manager import SettingsManager
    from routes import admin, bookmarks, cases, data, digest, filters, newsletter as editorial
    from routes import pages, reasons, settings, tenders

    # 레거시 설정도 임시 폴더에서만 읽는다.
    monkeypatch.chdir(tmp_path)
    (tmp_path / 'data').mkdir()
    (tmp_path / 'data' / 'settings.json').write_text(json.dumps({'user_preferences': {
        'interest_keywords': ['staff,training'], 'exclude_keywords': ['private'],
        'budget_range': {'min': 100}}}), encoding='utf-8')
    manager = SettingsManager(str(tmp_path / 'data' / 'settings.json'))
    monkeypatch.setattr(settings, 'settings_manager', manager)
    monkeypatch.setattr(data, 'settings_manager', manager)
    monkeypatch.setattr(newsletter, 'smtp_config', lambda: {})
    monkeypatch.setattr(newsletter, '_send_one', lambda *a: pytest.fail('unexpected SMTP'))
    for group in (admin, bookmarks, cases, data, digest, filters, editorial, pages, reasons, settings, tenders):
        app.register_blueprint(group.bp)
    app.data_manager = DataManager(app)
    app.jinja_env.globals['now'] = datetime.now
    with digest_store.connect() as c:
        digest_store.ensure_schema(c)
    usage_monitor.install(app)

    def member(role, org):
        user = make_user(role)
        user.company_id = org.id if org else None
        db.session.commit()
        return user

    return member


@pytest.fixture
def teams(site):
    # 먼저 만든 회사의 번호가 더 크다. created_at이 같을 때만 id로 구별한다.
    a = Company(id=9, name='A', slug='a', plan_code='basic', seat_limit=8,
                created_at=datetime(2025, 1, 1))
    b = Company(id=2, name='B', slug='b', plan_code='basic', seat_limit=8,
                created_at=datetime(2026, 1, 1))
    db.session.add_all([a, b])
    db.session.commit()
    t = SimpleNamespace(a=a, b=b, admin=site('admin', a), author=site('user', a),
                        other=site('admin', b), mod=site('moderator', b), peer=site('user', b))
    t.other.is_operator = True  # 운영자 표시만으로 회사 경계를 넘을 수 없다.
    db.session.commit()
    return t


def test_team_memos_counts_preview_alert_and_direct_ids(teams, client, login, make_tender,
                                                       bookmark, fake_model):
    t = teams
    bid, private = make_tender(), make_tender()
    path = f'/api/tenders/{bid.id}/memos'
    for u in (t.admin, t.other):
        bookmark(u, bid)
    login(t.author)
    first = client.post(path, json={'content': 'A only'}).json
    url = f"{path}/{first['id']}"
    client.post(f'/api/tenders/{private.id}/memos', json={'content': 'A second'})
    login(t.other)
    assert client.get(path).json == []
    assert client.get('/api/memos/unread-count').json == {'count': 0, 'tenders': []}
    assert client.get('/api/memos/tenders').json == []
    assert client.get('/api/bookmarks').json[0]['memo_count'] == 0
    assert all(r['memo_count'] == 0 for r in client.get('/api/tenders').json['tenders'])
    assert client.put(url, json={'content': 'changed'}).status_code == 404
    assert client.delete(url).status_code == 404
    assert client.delete(path + '/99999').status_code == 404
    login(t.peer)
    own = client.post(path, json={'content': 'B only', 'user_id': t.author.id}).json
    assert own['user_id'] == t.peer.id
    login(t.other)
    alerts = client.get('/api/memos/unread-count').json
    assert alerts['count'] == 1 and alerts['tenders'][0]['content_preview'] == 'B only'
    assert client.post('/api/memos/mark-seen').status_code == 200
    assert client.get('/api/memos/unread-count').json['count'] == 0
    login(t.admin)
    assert [m['content'] for m in client.get(path).json] == ['A only']
    assert client.get('/api/memos/unread-count').json['count'] == 2
    review = {r['id']: r for r in client.get('/api/memos/tenders').json}
    assert set(review) == {bid.id, private.id}
    assert review[bid.id]['latest_memo']['content'] == 'A only'
    assert review[bid.id]['memo_count'] == 1 and review[bid.id]['is_unread']
    assert client.get('/api/bookmarks').json[0]['memo_count'] == 1
    assert {r['id']: r['memo_count'] for r in client.get('/api/tenders').json['tenders']} == {
        bid.id: 1, private.id: 1}
    assert client.put(url, json={'content': 'A edit'}).json['content'] == 'A edit'
    assert client.delete(url).status_code == 200
    assert client.get(path).json == []
    assert db.session.get(TenderMemo, own['id']).content == 'B only'


def test_review_unread_ignores_newer_foreign_memo(teams, client, login, make_tender, fake_model):
    t, bid = teams, make_tender()
    now = datetime.utcnow()
    db.session.add_all([
        TenderMemo(user_id=t.author.id, tender_id=bid.id, content='seen', created_at=now),
        TenderView(user_id=t.admin.id, tender_id=bid.id, viewed_at=now),
        TenderMemo(user_id=t.peer.id, tender_id=bid.id, content='foreign', created_at=now + timedelta(seconds=1)),
    ])
    db.session.commit()
    login(t.admin)
    item, = client.get('/api/memos/tenders').json
    assert not item['is_unread'] and item['latest_memo']['content'] == 'seen'
    assert item['latest_memo_at'] == now.isoformat() + 'Z'


def test_empty_companies_then_unassigned_are_individuals(site, client, login, make_tender, fake_model):
    import scoring
    admin, author = site('admin', None), site('user', None)
    bid = make_tender()
    path = f'/api/tenders/{bid.id}/memos'
    login(author)
    memo = client.post(path, json={'content': 'old'}).json
    login(admin)
    assert "const memoToastKey = 'memoToastDismissed';" in client.get('/').get_data(as_text=True)
    assert len(client.get('/api/admin/users').json) == 2
    assert client.get(path).json == [memo]
    assert client.get('/api/memos/unread-count').json['count'] == 1
    assert scoring.load_user_prefs(admin.id)['interest_keywords'] == ['staff', 'training']
    assert client.get('/api/admin/usage').json['existing']['memos'] == 1
    assert len(client.get('/api/admin/digest').json['members']) == 2
    db.session.add(Company(name='first', slug='first', plan_code='basic', seat_limit=5))
    db.session.commit()
    assert [u['id'] for u in client.get('/api/admin/users').json] == [admin.id]
    assert client.get(path).json == []
    assert client.get('/api/memos/unread-count').json['count'] == 0
    assert client.get('/api/admin/usage').json['existing']['memos'] == 0
    assert [r['user_id'] for r in client.get('/api/admin/digest').json['members']] == [admin.id]
    assert client.delete(f"{path}/{memo['id']}").status_code == 404
    assert client.get('/api/interest-keywords').json['keywords'] == []
    assert 'window.HS_PERSONAL_DASHBOARD = true' in client.get('/').get_data(as_text=True)
    assert client.get('/api/brief/preset').status_code == 403
    login(author)
    assert client.get(path).json == [memo]
    assert client.delete(f"{path}/{memo['id']}").status_code == 200


def test_first_company_fallback_and_empty_dashboard(teams, client, login, make_tender,
                                                     make_prefs, add_mark, fake_model):
    import scoring
    t = teams
    make_tender(title='staff training')
    add_mark(t.author, '테스트기관', 'key')
    login(t.admin)
    staff = client.get('/api/interest-keywords').json
    assert staff['keywords'] == ['staff', 'training'] and staff['budget_range'] == {'min': 100}
    assert staff['exclude_keywords'] == ['private']
    login(t.other)
    assert client.get('/api/interest-keywords').json == dict(
        keywords=[], exclude_keywords=[], type_weights={}, core_keywords=[], budget_range={})
    assert client.get('/api/agency-weights').json == []
    assert client.get('/api/dashboard/key-agencies').json == {'agencies': [], 'items': []}
    dashboard = client.get('/api/dashboard').json
    for k in ('pre_tenders', 'urgent_tenders', 'recent_tenders', 'include_keywords', 'exclude_keywords'):
        assert dashboard[k] == []
    assert dashboard['summary']['keyword_match'] == 0
    make_prefs(t.other, interest=['my own'])
    assert scoring.load_user_prefs(t.other.id)['interest_keywords'] == ['my own']
    make_prefs(t.author)
    assert scoring.load_user_prefs(t.author.id)['interest_keywords'] == []


def test_filters_bookmarks_views_reasons_and_dismissals_are_personal(
        teams, client, login, make_tender, add_mark, fake_model):
    t, bid = teams, make_tender(title='visible tender')
    mark = add_mark(t.author, 'private agency', 'key')
    login(t.author)
    preset = client.post('/api/filters', json={'name': 'mine', 'include_keywords': ['missing']}).json
    query = f"/api/tenders?filter_id={preset['id']}"
    assert client.get(query).json['total'] == 0
    bm = client.post('/api/bookmarks/toggle', json={'tender_id': bid.id}).json['bookmark_id']
    path = f'/api/tenders/{bid.id}'
    assert client.post(path + '/dismiss', json={'reasons': ['budget']}).status_code == 200
    db.session.add(TenderView(tender_id=bid.id, user_id=t.author.id))
    db.session.commit()
    for viewer in (t.admin, t.other):
        login(viewer)
        assert client.get('/api/filters').json == []
        assert client.get(query).json == client.get('/api/tenders?filter_id=999999').json
        assert client.get(query).json['total'] == 1
        for method in (client.put, client.delete):
            assert method(f"/api/filters/{preset['id']}", json={}).status_code == 404
            assert method(f'/api/agency-weights/{mark.id}', json={}).status_code == 404
        assert client.get('/api/bookmarks/ids').json == []
        assert client.post(f'/api/bookmarks/{bm}/label', json={'label': 'reference'}).status_code == 404
        assert client.get('/api/dismissed/ids').json == client.get('/api/viewed/ids').json == []
        assert client.get(path + '/reasons').json == {'reasons': []}
        assert client.delete(path + '/dismiss').status_code == 200
        client.delete(f'/api/viewed/{bid.id}')
    assert db.session.get(Bookmark, bm).label is None
    assert db.session.get(Filter, preset['id']).name == 'mine'
    assert DismissedTender.query.filter_by(user_id=t.author.id).count() == 1
    assert TenderView.query.filter_by(user_id=t.author.id, cleared_at=None).count() == 1


@pytest.mark.parametrize('actor', ['mod', 'other'])
def test_management_direct_ids_bulk_and_counts(teams, actor, client, login, site):
    t = teams
    pending, ours = site('user', t.a), site('user', t.b)
    pending.status = ours.status = 'pending'
    db.session.commit()
    login(getattr(t, actor))
    users = '/api/admin/users'
    expected = {t.peer.id, ours.id}
    if actor == 'other':
        expected.update([t.other.id, t.mod.id])
    assert {u['id'] for u in client.get(users + '?status=all').json} == expected
    assert client.get(users + '/pending-count').json == {'count': 1}
    assert [u['id'] for u in client.get(users + '?status=pending').json] == [ours.id]
    for action in ('approve', 'reject', 'suspend', 'password', 'role', 'nickname'):
        target = pending if action in ('approve', 'reject') else t.author
        response = client.post(f'{users}/{target.id}/{action}',
                               json={'role': 'moderator', 'password': 'newpw', 'nickname': 'x'})
        assert response.status_code == 404
    assert client.delete(f'{users}/{t.author.id}').status_code == 404
    if actor == 'other':
        assert client.post(users + '/nicknames', json=[
            {'id': t.author.id, 'nickname': 'x'}, {'id': t.peer.id, 'nickname': 'y'}]).json == {'updated': 1}
        assert t.peer.nickname == 'y'
    assert t.author.nickname is None and t.author.role == 'user' and t.author.password_hash is None
    assert pending.status == 'pending' and t.author.status == 'active'
    assert client.post(f'{users}/{ours.id}/approve').status_code == 200
    assert ours.status == 'active'


def test_seats_apply_to_create_approve_and_restore(teams, client, login, site):
    t = teams
    login(t.other)
    path = '/api/admin/users'
    forged = {'company_id': t.a.id, 'is_operator': True, 'role': 'moderator'}
    created = client.post(path, json=dict(forged, username='safe', password='pw'))
    assert created.status_code == 201
    assert created.json['id'] == t.peer.id + 1  # 직전에 만든 회원 다음 번호
    member = db.session.get(User, created.json['id'])
    assert member.company_id == t.b.id and not member.is_operator
    assert client.post(f'{path}/{t.peer.id}/role', json=forged).status_code == 200
    assert t.peer.company_id == t.b.id and not t.peer.is_operator
    t.b.seat_limit = 4
    pending = site('user', t.b)
    pending.status = 'pending'
    db.session.commit()
    assert client.post(f'{path}/{pending.id}/approve').status_code == 409
    assert client.post(f'{path}/{pending.id}/suspend').status_code != 200
    assert client.post(path, json=dict(forged, username='full', password='pw')).status_code == 409
    assert not User.query.filter_by(username='full').first()
    assert client.post(f'{path}/{member.id}/suspend').status_code == 200
    assert client.post(f'{path}/{pending.id}/approve').status_code == 200
    assert client.post(f'{path}/{member.id}/suspend').status_code == 409
    assert member.status == 'suspended'


def test_keyword_history_restore_and_both_copy_directions(teams, client, login, make_prefs):
    t = teams
    make_prefs(t.author, interest=['private'])
    make_prefs(t.peer, interest=['ours'])
    snap = UserPreferenceHistory(user_id=t.author.id, saved_at=datetime.utcnow(), interest_keywords='["old"]')
    db.session.add(snap)
    db.session.commit()
    login(t.other)
    path = '/api/admin/users'
    a, b = t.author.id, t.peer.id
    assert client.get(f'{path}/{a}/keyword-history').status_code == 404
    for u in (a, b):
        assert client.post(f'{path}/{u}/keyword-restore/{snap.id}').status_code == 404
    for src, dst in [(a, b), (b, a)]:
        assert client.post(f'{path}/{dst}/keyword-copy-from/{src}').status_code == 404
    assert UserPreferenceHistory.query.count() == 1
    assert t.author.preference.get_interest_keywords() == ['private']
    assert t.peer.preference.get_interest_keywords() == ['ours']
    login(t.admin)
    assert client.get(f'{path}/{a}/keyword-history').json['history'][0]['id'] == snap.id
    assert client.post(f'{path}/{a}/keyword-restore/{snap.id}').json['keywords'] == ['old']
    assert client.post(f'{path}/{t.admin.id}/keyword-copy-from/{a}').json['keywords'] == ['old']


def test_usage_and_digest_scope_before_totals_limit_and_mail_links(teams, client, login,
                                                                  make_tender, bookmark):
    import digest_store as store
    t, bid = teams, make_tender()
    bookmark(t.author, bid)
    db.session.add_all([TenderMemo(tender_id=bid.id, user_id=t.author.id, content='A memo'),
                        TenderView(tender_id=bid.id, user_id=t.author.id)])
    db.session.commit()
    day = str(store.now_kst().date())
    with store.connect() as c:
        c.execute('INSERT INTO usage_daily VALUES(?,?,?,?,?)',
                  (day, t.author.id, 'pages.tender_detail', 9, day))
        c.execute('INSERT INTO digest_lookups VALUES(?,?,1,?,?)', (day, 'private', day, 'error'))
        # 타사 메일 501통이 내 회사의 메일 한 통보다 최신이다.
        for i, uid in enumerate([t.peer.id] + [t.author.id] * 501):
            token = f'{i:032d}'
            c.execute("""INSERT INTO digest_deliveries
                (user_id,day,token,status,attempts,created_at,updated_at,slot)
                VALUES (?,?,?,'accepted',1,?,?,?)""", (uid, day, token, day, day, f'{i:04d}'))
            c.execute("INSERT INTO digest_items VALUES(last_insert_rowid(),'tenders',?,?,?,NULL)",
                      (bid.id, 'key', 'A private' if i else 'B only'))
    login(t.other)
    usage = client.get('/api/admin/usage').json
    assert usage['existing'] == dict(views=0, bookmarks=0, memos=0)
    assert usage['menus'] == [] and usage['daily'][-1]['active'] == 0
    assert usage['summary']['accepted'] == 1 and usage['summary']['views'] == 0
    report = client.get('/api/admin/digest').json
    for data in (usage, report):
        assert {u['user_id'] for u in data['members']} == {t.other.id, t.mod.id, t.peer.id}
    assert not report['truncated'] and report['attempts_today'] == 1
    assert report['news_errors'] is None
    mail, = report['deliveries']
    assert mail['tenders'][0]['title'] == 'B only'
    for path in (f'/digest/read/{token}', f'/digest/read/{token}/tender/{bid.id}'):
        assert client.get(path).status_code == client.post(path, json={}).status_code == 404
    login(t.admin)
    usage = client.get('/api/admin/usage').json
    assert usage['summary']['views'] == 9 and usage['daily'][-1]['active'] == 1
    assert usage['existing'] == dict(views=1, bookmarks=1, memos=1)
    report = client.get('/api/admin/digest').json
    assert report['truncated'] and report['attempts_today'] == 501
    assert len(report['deliveries']) == 500 and report['deliveries'][0]['tenders'][0]['title'] == 'A private'


def test_legacy_newsletter_and_shared_controls(teams, login, client, monkeypatch, tmp_path):
    import sqlite3
    import newsletter
    import tender_brief
    from routes import newsletter as editorial
    path = tmp_path / 'news.db'

    def connect():
        c = sqlite3.connect(path)
        c.row_factory = sqlite3.Row
        return c

    monkeypatch.setattr(editorial, '_conn', connect)
    monkeypatch.setattr(tender_brief, 'connect', connect)
    c = connect()
    tender_brief.ensure_schema(c)
    tender_brief.save_preset(c, {'include_keywords': ['A secret']})
    newsletter.add_subscriber(c, 'a@example.org')
    c.close()
    login(teams.admin)
    assert client.get('/api/brief/preset').json['include_keywords'] == ['A secret']
    assert 'a@example.org' in client.get('/api/newsletter/subscribers').get_data(as_text=True)
    # 격리가 깨진 경우에도 네트워크나 공용 설정에 접근하기 전에 실패한다.
    def forbidden_connection():
        pytest.fail('foreign request reached editorial storage')

    monkeypatch.setattr(editorial, '_conn', forbidden_connection)
    monkeypatch.setattr(tender_brief, 'connect', forbidden_connection)
    for actor in (teams.other, teams.mod):
        login(actor)
        for route in ('/api/newsletter/subscribers', '/api/newsletter/history', '/api/newsletter/send-status',
                      '/api/brief/preset', '/api/brief/history', '/api/newsletter/mail-settings',
                      '/api/newsletter/run', '/newsletter/review', '/newsletter/brief'):
            assert client.get(route).status_code == 403
        assert client.put('/api/brief/preset', json={}).status_code == 403
        assert client.delete('/api/newsletter/subscribers/1').status_code == 403
        for route in ('/api/newsletter/send', '/api/brief/classify', '/api/brief/preview'):
            assert client.post(route, json={}).status_code == 403
    login(teams.other)
    for route in ('/api/settings', '/api/email-settings', '/api/conflicts', '/api/quality'):
        assert client.get(route).status_code == 403
    assert client.post('/api/settings', json={'user_preferences': {}}).status_code == 403
    assert client.post('/api/conflicts/1', json={}).status_code == 403
    monkeypatch.setattr(editorial, '_conn', connect)
    monkeypatch.setattr(tender_brief, 'connect', connect)
    login(teams.admin)
    assert client.get('/api/brief/preset').json['include_keywords'] == ['A secret']
    assert 'a@example.org' in client.get('/api/newsletter/subscribers').get_data(as_text=True)


def test_no_global_reset_or_other_company_stats(teams, login, client, make_tender, bookmark):
    bid = make_tender()
    bookmark(teams.author, bid)
    db.session.add(Filter(name='A', user_id=teams.author.id))
    db.session.commit()
    for actor, count in [(teams.other, 0), (teams.admin, 1)]:
        login(actor)
        stats = client.get('/api/data/stats').json
        assert stats['total_filters'] == stats['total_bookmarks'] == count
        for name in ('reset', 'clear-tenders', 'cleanup', 'delete-old'):
            assert client.post('/api/data/' + name, json={'keep_filters': False}).status_code == 403
    assert Bookmark.query.count() == Filter.query.count() == 1


def test_legacy_brief_inherits_only_first_company_user_one(teams, make_prefs):
    import digest_store
    import tender_brief
    assert teams.admin.id == 1
    prefs = make_prefs(teams.admin, interest=['staff'])
    prefs.core_keywords, prefs.type_weights = '["staff"]', '{"training": 2}'
    db.session.commit()
    with digest_store.connect() as c:
        assert tender_brief.scoring_config(c, {})['core_keywords'] == ['staff']
        for company_id in (teams.b.id, None):
            teams.admin.company_id = company_id
            db.session.commit()
            assert tender_brief.scoring_config(c, {}) == dict(
                include_keywords=[], core_keywords=[], type_weights={})
            assert tender_brief.scoring_config(c, {'core_keywords': ['explicit']})['core_keywords'] == ['explicit']


def test_scheduler_selects_each_subscribers_own_terms(teams, make_tender):
    import digest_store as store
    from digest_delivery import run_due
    now = datetime(2026, 12, 21, 9, 12)
    a = make_tender(title='alpha 교육 사업', tender_number='A1', announced_date=now,
                    created_at=now, deadline_date=now + timedelta(days=3))
    b = make_tender(title='bravo 교육 사업', tender_number='B1', announced_date=now,
                    created_at=now, deadline_date=now + timedelta(days=3))
    sent = {}
    with store.connect() as c:
        for member, word in ((teams.author, 'alpha'), (teams.peer, 'bravo')):
            email = f'{word}@example.org'
            c.execute('UPDATE users SET email=? WHERE id=?', (email, member.id))
            prefs = dict(store.defaults(), tender_keywords=[word])
            c.execute("""INSERT INTO digest_subscriptions VALUES
                (?,?,1,'2026-12-20 12:00:00',?,?,'2026-12-20 12:00:00')""",
                      (member.id, email, json.dumps(prefs), word))
        c.execute("INSERT INTO digest_batches VALUES(?, '09:00', 1, ?, 0, ?)",
                  (str(now.date()), str(now), json.dumps([a.tender_number, b.tender_number])))
        c.commit()
        for minute in (0, 2):
            run_due(c, now + timedelta(minutes=minute), config={
                'user': 'sender', 'password': 'test', 'base_url': 'https://example.org'},
                send=lambda cfg, to, subject, body: sent.update({to: body}))
    assert set(sent) == {'alpha@example.org', 'bravo@example.org'}
    assert a.title in sent['alpha@example.org'] and b.title not in sent['alpha@example.org']
    assert b.title in sent['bravo@example.org'] and a.title not in sent['bravo@example.org']


@pytest.mark.parametrize('status, method, suffix', [('active', 'DELETE', ''), ('pending', 'POST', '/reject')])
def test_personal_rows_after_delete_or_reject(teams, client, login, make_tender, status, method, suffix):
    """현재 동작 기록. 삭제된 번호가 재사용되면 관심공고와 필터가 새 계정에 연결될 수 있다."""
    uid, tid = teams.author.id, make_tender().id
    teams.author.status = status
    db.session.add_all([
        Bookmark(user_id=uid, tender_id=tid),
        DismissedTender(user_id=uid, tender_id=tid),
        TenderView(user_id=uid, tender_id=tid),
        UserPreference(user_id=uid, interest_keywords='["private"]'),
        Filter(user_id=uid, name='private'),
    ])
    db.session.commit()
    login(teams.admin)
    assert client.open(f'/api/admin/users/{uid}{suffix}', method=method).status_code == 200
    assert db.session.get(User, uid) is None
    assert Bookmark.query.filter_by(user_id=uid).count() == 1
    assert Filter.query.filter_by(user_id=uid).count() == 1
    assert DismissedTender.query.filter_by(user_id=uid).count() == 0
    assert TenderView.query.filter_by(user_id=uid).count() == 0
    assert UserPreference.query.filter_by(user_id=uid).count() == 0


def test_navigation_and_alert_dismissal_are_scoped(teams, client, login):
    login(teams.admin)
    assert 'window.HS_PERSONAL_DASHBOARD = false' in client.get('/').get_data(as_text=True)
    staff = client.get('/admin/users').get_data(as_text=True)
    login(teams.other)
    assert 'window.HS_PERSONAL_DASHBOARD = true' in client.get('/').get_data(as_text=True)
    customer = client.get('/admin/users').get_data(as_text=True)
    for link in ('/newsletter/review', '/settings', '/conflicts'):
        assert f'href="{link}"' in staff and f'href="{link}"' not in customer
    assert 'href="/admin/users"' in customer
    for page, who in ((staff, teams.admin), (customer, teams.other)):
        assert f"memoToastDismissed_u{who.id}'" in page


def test_shared_sender_cannot_be_redirected_across_companies(teams, client, login, monkeypatch):
    import newsletter
    from routes import settings
    monkeypatch.setattr(newsletter, 'update_mail_settings', lambda patch: pytest.fail('global mail write'))
    monkeypatch.setattr(settings.settings_manager, 'modify', lambda fn: pytest.fail('global settings write'))
    for admin in (teams.admin, teams.other):
        login(admin)
        assert client.put('/api/newsletter/mail-settings', json={'base_url': 'https://invalid.test'}).status_code == 403
        assert client.post('/api/settings', json={'newsletter': {'smtp': {}}}).status_code == 403


def test_email_verification_does_not_identify_other_company_address(teams, login, client, monkeypatch):
    import newsletter
    import digest_store
    teams.author.email = 'staff@example.org'
    db.session.commit()
    monkeypatch.setattr(newsletter, 'smtp_config', lambda: {'user': 'fake', 'password': 'test'})
    sent = []
    monkeypatch.setattr(newsletter, '_send_one', lambda cfg, to, *rest: sent.append(to))
    login(teams.other)
    taken = client.post('/api/digest/verify', json={'email': 'staff@example.org'})
    login(teams.peer)
    free = client.post('/api/digest/verify', json={'email': 'free@example.org'})
    assert taken.status_code == free.status_code == 200 and taken.json == free.json
    assert sent == ['free@example.org']
    with digest_store.connect() as c:
        assert not c.execute('SELECT 1 FROM digest_codes WHERE user_id=?', (teams.author.id,)).fetchone()
    login(teams.other)
    assert client.post('/api/digest/confirm', json={'email': 'staff@example.org', 'code': '000000'}).status_code == 400


def test_deactivated_session_no_longer_resolves_after_migration(teams, app):
    from flask import session
    from decorators import _current_user
    with app.test_request_context('/'):
        session['user_id'] = teams.author.id
        assert _current_user() == teams.author
        teams.author.status = 'suspended'
        db.session.commit()
        assert _current_user() is None


def test_personal_review_history_trends_and_public_exports(teams, client, login, make_tender):
    from market.visibility import visibility_settings
    import case_store
    t, bid = teams, make_tender(title='공개 위탁 사업')
    login(t.admin)
    memo = '미달 PRIVATE-MEMO'
    assert client.post(f'/api/tenders/{bid.id}/memos', json={'content': memo}).status_code == 201
    assert client.get('/api/reasons/memo-backlog').json['items'][0]['memo'] == memo
    assert client.post('/api/cases', json={'tender_id': bid.id, 'source': 'report'}).json['added']
    case_store.save_eval(t.admin.id, {'private': 42})
    assert client.put('/api/trends/preferences', json={'fields': [], 'keywords': ['영업비밀']}).status_code == 200
    assert client.put('/api/trends/hidden-topics', json={'topic': '교육', 'hidden': True}).status_code == 200
    login(t.other)
    assert client.get('/api/reasons/memo-backlog').json['items'] == []
    assert client.get('/api/cases/eval').json['history'] == []
    assert not client.delete(f'/api/cases/{bid.id}').json['removed']
    assert client.get('/api/cases/similar').json['cases'] == 0
    mine = visibility_settings(t.other.id, False)
    assert mine['keywords'] == mine['hidden_topics'] == []
    assert client.put('/api/trends/hidden-topics', json={'topic': '교육', 'hidden': False}).status_code == 200
    assert visibility_settings(t.admin.id, False)['hidden_topics'] == ['교육']
    assert case_store.case_tender_ids(t.admin.id) == {bid.id}
    for kind in ('csv', 'excel'):
        response = client.get('/api/export/' + kind)
        assert response.status_code == 200 and bid.title in response.get_data(as_text=True)
        assert 'PRIVATE-MEMO' not in response.get_data(as_text=True)


def test_empty_company_management_preserves_approval_and_create(site, client, login):
    admin, pending = site('admin', None), site('user', None)
    pending.status = 'pending'
    db.session.commit()
    login(admin)
    assert client.post(f'/api/admin/users/{pending.id}/approve').status_code == 200
    assert pending.status == 'active'
    response = client.post('/api/admin/users', json={
        'username': 'legacy', 'password': 'secret', 'company_id': 777, 'is_operator': True})
    assert response.status_code == 201
    legacy = db.session.get(User, response.json['id'])
    assert legacy.company_id is None and not legacy.is_operator and legacy.status == 'active'


def test_signed_in_foreign_digest_stop_token_is_not_actionable(teams, client, login):
    import digest_store as store
    with store.connect() as c:
        c.execute("""INSERT INTO digest_subscriptions VALUES
                     (?, 'staff@example.org', 1, 'yes', '{}', 'stop-a', 'now')""", (teams.author.id,))
    login(teams.other)
    url = '/digest/stop/stop-a'
    assert client.get(url).status_code == client.post(url).status_code == 404
    with store.connect() as c:
        assert c.execute('SELECT enabled FROM digest_subscriptions').fetchone()[0] == 1
    assert client.application.test_client().post(url).status_code == 200
    with store.connect() as c:
        assert c.execute('SELECT enabled FROM digest_subscriptions').fetchone()[0] == 0
