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
    assert popup['count'] == 2
    assert [t['tender_id'] for t in popup['tenders']] == [viewed.id, mixed.id]
    assert all(t['author'] == author.display_name for t in popup['tenders'])
    rows = {t['id']: t for t in client.get('/api/memos/tenders').json}
    assert {i for i, t in rows.items() if t['is_unread']} == {mixed.id}
    assert rows[old.id]['memo_count'] == rows[own.id]['memo_count'] == 1
    assert rows[mixed.id]['latest_memo']['user_id'] == reader.id
    prefs.memos_last_seen_at = joined + timedelta(seconds=1)
    db.session.commit()
    assert client.get('/api/memos/unread-count').json['count'] == 0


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
    assert.equal(memoNotification(a, {...first,created_at:'2026-12-23T01:02:00.000124Z'}).dismissed(),false);
    assert.equal(memoNotification(a, {...first,created_at:'2026-12-23T01:02:00Z'}).dismissed(),true);
    assert.deepEqual([...store.keys()],[a]);
    global.localStorage = {getItem(){throw Error()},setItem(){throw Error()}};
    assert.doesNotThrow(()=>memoNotification(a, first).dismiss());
    """
    subprocess.run(['node', '-e', script], cwd=Path(__file__).resolve().parents[1], check=True)
