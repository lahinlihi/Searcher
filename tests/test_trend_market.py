from datetime import date, datetime
from unittest.mock import Mock

from market import trends
from market.visibility import save_visibility

TODAY = date(2026, 12, 18)


def test_public_service_is_not_counted_even_when_unhiding(make_tender, make_user, bookmark):
    user = make_user()
    for i, title in enumerate(['입찰 참가자격 제한 처분 공시 송달 공고', '구매 보조금 환수 공시송달',
                               '공시송달문 발송 대행 용역 입찰공고', '불법주정차 단속시스템 유지보수 용역']):
        for d in (9, 16):
            row = make_tender(title=title, source_site='우리시', announced_date=datetime(2026,12,d),
                              created_at=datetime(2026,12,17,16))
            if i < 2:
                bookmark(user, row)
    for show in [False, True]:
        d = trends.build_trends(user.id, today=TODAY, mode='popular', show_hidden=show)
        assert (d['total'], d['previous'], d['topic_total'], d['bookmarked']) == (2,2,2,0)
        assert sum(r['count'] for r in d['daily']) == 2
        assert sum(r['count'] for r in d['fields']) == 2
        assert not any('공시송달' in r['name'] for r in d['topics'])


def test_arrival_uses_korean_first_save_date_and_user_selection(make_tender, make_user):
    first, second = make_user(), make_user()
    for title, saved, status in [
        ('어제 등록된 사업', datetime(2026,12,17,14,59), '일반'),
        ('오늘 들어온 돌봄사업', datetime(2026,12,17,15), '일반'),
        ('새 교육사업', datetime(2026,12,18,14,59), '일반'),
        ('내일 저장', datetime(2026,12,18,15), '일반'),
        ('돌봄사업 공시송달', datetime(2026,12,18,0), '일반'),
        ('취소사업', datetime(2026,12,18,0), '취소공고'),
        ('정정', datetime(2026,12,18,0), '변경공고'),
    ]:
        make_tender(title=title, source_site='우리군', announced_date=datetime(2026,12,15),
                    created_at=saved, status=status)
    save_visibility(first.id, dict(fields=[],keywords=['돌봄']))
    def read(uid, **kw):
        return trends.build_trends(uid, today=TODAY, **kw)['arrivals']
    assert read(first.id)==1 and read(second.id)==2
    assert read(first.id,show_hidden=True)==2
    assert read(second.id,scope='g2b')==0
    assert read(second.id,start='2026-12-01',end='2026-12-05')==2


def test_normal_view_does_not_fetch_source_history(tenders_app, client, login, make_user, make_tender, monkeypatch):
    login(make_user('admin'))
    make_tender(title='단일 출처 사업',announced_date=datetime(2026,12,12))
    compare = Mock(side_effect=AssertionError('옵션을 선택하지 않았음'))
    monkeypatch.setattr(trends, 'comparison', compare)
    out = client.get('/api/trends?start=2026-12-11&end=2026-12-17').get_json()
    assert out['coverage'] is None and out['total']==1
    compare.assert_not_called()


def test_no_clock_boundary_rebuild_and_new_source_refresh(make_tender, make_user, monkeypatch):
    user = make_user()
    make_tender(title='시민교육',announced_date=datetime(2026,12,11))
    calculate = Mock(wraps=trends._catalog)
    monkeypatch.setattr(trends, '_catalog', calculate)
    now = [119]
    monkeypatch.setattr(trends, 'monotonic', lambda: now[0], raising=False)
    def read():
        return trends.build_trends(user.id, today=TODAY, common_only=False)['total']
    assert read()==1
    before=calculate.call_count
    now[0]=121
    assert read()==1 and calculate.call_count==before
    make_tender(title='임직원 교육',announced_date=datetime(2026,12,15))
    assert read()==2


def test_prepare_avoids_repeating_classification_and_tracks_corrections(make_tender, make_user, monkeypatch):
    from flask import current_app
    import notice_audit
    from database import db

    user = make_user()
    item = make_tender(title='문화 행사', announced_date=datetime(2026, 12, 11),
                       created_at=datetime(2026, 12, 18))
    calculate = Mock(wraps=trends._catalog)
    monkeypatch.setattr(trends, '_catalog', calculate)
    app = current_app._get_current_object()
    trends.prepare_defaults(app, today=TODAY)
    assert calculate.call_count == 3
    trends.prepare_defaults(app, today=TODAY)
    for days in (7, 30):
        result = trends.build_trends(user.id, days=days, common_only=False, today=TODAY)
        assert (result['total'], result['arrivals']) == (1, 1)
    assert calculate.call_count == 3
    item.title = '문화 행사 과태료 공시송달'
    db.session.commit()
    monkeypatch.setattr(notice_audit, 'tender_revision', notice_audit.tender_revision + 1)
    result = trends.build_trends(user.id, common_only=False, today=TODAY)
    assert (result['total'], result['arrivals']) == (0, 0)


def test_arrival_does_not_recount_a_corrected_or_cancelled_bid(make_tender, make_user):
    for i, (original_day, status) in enumerate([(17, '변경공고'), (18, '변경공고'), (18, '취소공고')]):
        for edition in (0, 1):
            number = f'R26BK0190677{i}' + ('-001' if edition else '')
            make_tender(tender_number=number, title='과학관 행사', source_site='나라장터 API (용역)',
                        announced_date=datetime(2026, 12, 10 + edition),
                        created_at=datetime(2026, 12, 18 if edition else original_day),
                        status=status if edition else '일반')
    result = trends.build_trends(make_user().id, common_only=False, today=TODAY)
    assert result['arrivals'] == 1


def test_first_highway_contract_starts_at_one(make_tender, make_user):
    for order in ('1-1', '1-2', '2-2'):
        make_tender(tender_number='FEED:ex_service:202611805-' + order, title='교량 안전진단',
                    source_site='도로공사', created_at=datetime(2026, 12, 18))
    result = trends.build_trends(make_user().id, common_only=False, today=TODAY)
    assert result['arrivals'] == 1
