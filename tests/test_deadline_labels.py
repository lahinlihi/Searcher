from datetime import datetime, timedelta


def test_deadline_label_uses_calendar_dates():
    from routes import format_deadline
    today = datetime(2026, 12, 22, 18)
    assert format_deadline(None, today) == ''
    assert format_deadline(datetime(2026, 12, 21, 9), today) == '마감 1일 지남'
    assert format_deadline(datetime(2026, 12, 22, 9), today) == '오늘 마감'
    assert format_deadline(datetime(2026, 12, 23, 9), today) == 'D-1'


def test_popup_deadline_label(app, client, login, make_user, make_tender):
    from routes.bookmarks import bp
    from database import db, TenderMemo
    app.register_blueprint(bp)
    reader, author = make_user(), make_user()
    login(reader)
    tender = make_tender(deadline_date=datetime.now() - timedelta(days=127))
    db.session.add(TenderMemo(user_id=author.id, tender_id=tender.id, content='확인'))
    db.session.commit()
    assert client.get('/api/memos/unread-count').json['tenders'][0]['deadline_label'] == '마감 127일 지남'
