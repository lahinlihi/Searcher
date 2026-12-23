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
