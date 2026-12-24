from datetime import timedelta

from database import db, TenderMemo, TenderView


def test_unread_excludes_older_and_own_memos_without_hiding_them(
        app, client, make_user, make_prefs, make_tender, login, fake_model):
    from routes.bookmarks import bp
    app.register_blueprint(bp)
    reader, author = make_user(), make_user()
    prefs = make_prefs(reader)
    login(reader)
    old, own, mixed, viewed = [make_tender() for _ in range(4)]
    joined = reader.created_at

    def memo(tender, user, seconds):
        db.session.add(TenderMemo(tender_id=tender.id, user_id=user.id, content='메모',
                                  created_at=joined + timedelta(seconds=seconds)))

    memo(old, author, -1)
    memo(own, reader, 1)
    db.session.commit()
    assert client.get('/api/memos/unread-count').json == {'count': 0, 'tenders': []}
    memo(mixed, author, 0)
    memo(mixed, reader, 2)
    memo(viewed, author, 1)
    memo(viewed, reader, 3)
    db.session.add(TenderView(user_id=reader.id, tender_id=viewed.id, viewed_at=joined + timedelta(seconds=2)))
    db.session.commit()

    popup = client.get('/api/memos/unread-count').json
    assert popup['count'] == 1
    assert [t['tender_id'] for t in popup['tenders']] == [mixed.id]
    assert all(t['author'] == author.display_name for t in popup['tenders'])
    rows = {t['id']: t for t in client.get('/api/memos/tenders').json}
    assert {i for i, t in rows.items() if t['is_unread']} == {mixed.id}
    assert rows[old.id]['memo_count'] == rows[own.id]['memo_count'] == 1
    assert rows[mixed.id]['latest_memo']['user_id'] == reader.id
    prefs.memos_last_seen_at = joined + timedelta(seconds=1)
    db.session.commit()
    assert client.get('/api/memos/unread-count').json['count'] == 0
    assert not any(t['is_unread'] for t in client.get('/api/memos/tenders').json)


def test_same_timestamp_newer_memo_changes_notification_even_for_one_tender(
        app, client, login, make_user, make_tender):
    from routes.bookmarks import bp
    app.register_blueprint(bp)
    reader, author = make_user(), make_user()
    login(reader)
    tender = make_tender()
    timestamp = reader.created_at + timedelta(seconds=1)
    for text in ['처음', '추가']:
        memo = TenderMemo(tender_id=tender.id, user_id=author.id, content=text, created_at=timestamp)
        db.session.add(memo)
        db.session.commit()
        result = client.get('/api/memos/unread-count').get_json()
        assert result['count'] == 1
        latest = result['tenders'][0]
        assert latest['memo_id'] == memo.id and latest['content_preview'] == text


def test_local_dismissal_is_per_user_survives_navigation_and_expires_on_newer_memo():
    import shutil
    import subprocess
    from pathlib import Path
    import pytest
    if not shutil.which('node'):
        pytest.skip('Node.js 미설치')
    script = r"""
    const assert = require('node:assert/strict');
    require('node:vm').runInThisContext(require('node:fs').readFileSync('static/js/common.js', 'utf8'));
    const store = new Map();
    global.localStorage = {getItem:k => store.get(k),setItem:(k,v)=>store.set(k,v)};
    const first = {created_at:'2026-12-23T01:02:00.000123Z',memo_id:8};
    const next = {...first,memo_id:9};
    const a = 'memoToastDismissed_u1', b = 'memoToastDismissed_u2';
    assert.equal(memoNotification(a, first).dismissed(), false);
    memoNotification(a, first).dismiss();
    assert.equal(memoNotification(a, first).dismissed(), true);
    assert.equal(memoNotification(b, first).dismissed(), false);
    assert.equal(memoNotification(a, next).dismissed(), false);
    memoNotification(a, next).dismiss();
    memoNotification(a, first).dismiss(); // 오래된 탭에서 뒤늦게 닫음
    assert.equal(memoNotification(a, next).dismissed(), true);
    assert.equal(memoNotification(a, {...first,created_at:'2026-12-23T01:02:00.000124Z'}).dismissed(),true);
    assert.equal(memoNotification(a, {...first,created_at:'2026-12-23T01:02:00Z'}).dismissed(),true);
    assert.deepEqual([...store.keys()],[a+':8',a+':9']);
    assert.equal(memoNotification(a, {...first,memo_id:10}).dismissed(),false);
    store.set(b,'2026-12-23T01:02:00.000123/00000000000000000008');
    assert.equal(memoNotification(b,first).dismissed(),true);
    assert.equal(memoNotification(b,next).dismissed(),false);
    const session = new Map();
    global.sessionStorage = {getItem:k=>session.get(k),setItem:(k,v)=>session.set(k,v)};
    global.localStorage = {getItem:k=>store.get(k),setItem(){throw Error('quota')}};
    memoNotification(b, next).dismiss();
    assert.equal(memoNotification(b,next).dismissed(),true);
    global.localStorage = {getItem(){throw Error()},setItem(){throw Error()}};
    assert.doesNotThrow(()=>memoNotification(a, first).dismiss());
    """
    subprocess.run(['node', '-e', script], cwd=Path(__file__).resolve().parents[1], check=True)


def test_post_marks_only_this_tender_read_through_creation_time(
        tenders_app, client, make_user, make_tender, login, fake_model):
    from routes.bookmarks import bp
    tenders_app.register_blueprint(bp)
    reader, author = make_user(), make_user()
    first, other = make_tender(), make_tender()
    view = TenderView(user_id=reader.id, tender_id=first.id, viewed_at=reader.created_at)
    db.session.add(view)
    db.session.commit()

    def post(tender, text):
        return client.post(f'/api/tenders/{tender.id}/memos', json={'content': text})

    def unread():
        popup = client.get('/api/memos/unread-count').json
        ids = {t['id'] for t in client.get('/api/memos/tenders').json if t['is_unread']}
        assert popup['count'] == len(ids)
        assert {m['tender_id'] for m in popup['tenders']} == ids
        return ids

    login(author)
    assert post(first, '상세 열람 중 도착').status_code == 201
    assert post(other, '별도 공고').status_code == 201
    login(reader)
    assert post(first, ' ').status_code == 400
    assert unread() == {first.id, other.id}
    reply = post(first, '검토했습니다')
    assert reply.status_code == 201
    assert unread() == {other.id}
    assert view.viewed_at.isoformat() + 'Z' == reply.json['created_at']

    # 작성과 같은 시각은 읽음, 그 다음에 도착한 타인 메모만 다시 알린다.
    db.session.add(TenderMemo(user_id=author.id, tender_id=first.id, content='동시',
                              created_at=view.viewed_at))
    db.session.commit()
    assert unread() == {other.id}
    login(author)
    assert post(first, '그 다음 의견').status_code == 201
    login(reader)
    assert unread() == {first.id, other.id}
    assert post(other, '직접 작성').status_code == 201
    assert unread() == {first.id}
    assert client.post('/api/memos/mark-seen').status_code == 200
    assert unread() == set()


def test_unread_includes_tenders_beyond_first_200_and_only_ten_previews(
        app, client, make_user, login, fake_model):
    from database import Tender
    from routes.bookmarks import bp
    app.register_blueprint(bp)
    reader, author = make_user(), make_user()
    login(reader)
    for i in range(201):
        tender = Tender(title=f'검토 {i}', tender_number=f'M{i}', source_site='공개 목록', agency='기관')
        db.session.add(TenderMemo(tender=tender, user_id=author.id, content='의견',
                                  created_at=reader.created_at + timedelta(seconds=i)))
    db.session.commit()
    popup = client.get('/api/memos/unread-count').json
    assert popup['count'] == 201 and len(popup['tenders']) == 10
    assert sum(row['is_unread'] for row in client.get('/api/memos/tenders').json) == 201
