"""Flask 시험 클라이언트 + 별도 임시 SQLite. 운영 앱과 설정을 불러오지 않는다."""
import pytest

import award_db as db
from routes.awards import bp
from tests.award_fixtures import BIZ, URL, award, contract


@pytest.fixture
def api(app, client, tmp_path, monkeypatch):
    monkeypatch.setattr(db, 'DB_PATH', tmp_path / 'awards.db')
    app.register_blueprint(bp)
    return client


def test_login_admin_and_empty_state(api, login, make_user):
    for path in ('companies?q=x', 'company/123', 'agency?code=A', 'coverage'):
        assert api.get('/api/awards/' + path).status_code == 401
    for role in ('user', 'moderator', 'admin'):
        login(make_user(role))
        html = api.get('/awards').get_data(as_text=True)
        assert '수주 이력' in html and 'href="/awards"' in html and '수집 준비 중' in html
        assert api.get('/api/awards/companies?q=xx').json['items'] == []
        res = api.get('/api/awards/coverage')
        assert res.status_code == (200 if role == 'admin' else 403)
    assert res.json['contract']['done'] == 0


def test_company_and_agency_pages_with_tender_links(api, login, make_user, make_tender):
    login(make_user())
    t = make_tender(tender_number='N1')
    revised = make_tender(tender_number='N1-001', url='https://www.g2b.go.kr/link/notice/1')
    with db.connect() as c:
        db.save(c, 'contract', contract())
        db.save(c, 'award', award(bidNtceOrd='001'))
        c.execute("""INSERT INTO award_fetch_windows (api,window_start,window_end,status)
                     VALUES ('contract','2026-12-16','2026-12-22','done')""")
    html = api.get('/awards').get_data(as_text=True)
    assert '2026-12-16' in html and '최근 5년' in html
    r = api.get('/api/awards/companies?q=부린').json
    assert r['total'] == 1 and r['items'][0]['bizno'] == BIZ
    assert r['items'][0]['total_amount'] == 720
    detail = '/api/awards/company/' + BIZ
    page = api.get(detail + '?per_page=1').json
    assert page['total'] == 2 and page['summary']['total_amount'] == 720
    assert page['items'][0]['amount'] == 1200 and page['items'][0]['share'] == 60
    assert page['items'][0]['tender_url'] == f'/tender/{t.id}'
    assert page['items'][0]['detail_url'] == URL
    row = api.get(detail + '?page=2&per_page=1').json['items'][0]
    assert row['kind'] == 'award' and row['tender_url'] == f'/tender/{revised.id}'
    assert row['detail_url'] == revised.url
    agency = api.get('/api/awards/agency?code=1482034').json
    assert agency['company_total'] == 2
    assert [company['total_amount'] for company in agency['companies']] == [720, 480]
    assert api.get('/api/awards/agency?name=서울시').json['total'] == 2
    assert api.get('/api/awards/agency').status_code == 400
    assert api.get(detail + '?page=0').status_code == 400
    assert api.get('/api/awards/company/9999999999').status_code == 404
    assert api.get('/api/awards/company/---').status_code == 400
