"""Flask 시험 클라이언트 + 별도 임시 SQLite. 운영 앱과 설정을 불러오지 않는다."""
import pytest

import award_db as db
from routes.awards import bp
from tests.award_fixtures import AGENCY, BASE, BIZ, MIXED, URL, award, contract


@pytest.fixture
def api(app, client, tmp_path, monkeypatch):
    monkeypatch.setattr(db, 'DB_PATH', tmp_path / 'awards.db')
    app.register_blueprint(bp)
    return client


def test_login_admin_and_empty_state(api, login, make_user):
    for path in ('companies?q=x', 'company/123', 'agencies?q=x', 'agency?code=A', 'coverage'):
        assert api.get('/api/awards/' + path).status_code == 401
    for role in ('user', 'moderator', 'admin'):
        login(make_user(role))
        html = api.get('/awards').get_data(as_text=True)
        assert '수주 이력' in html and 'href="/awards"' in html and '아직 자료가 없습니다' in html
        assert 'id="award-mode"' in html and '수요기관' in html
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
        c.execute("""INSERT INTO award_fetch_windows (api,window_start,window_end,status,rows_saved)
                     VALUES ('contract','2026-12-16','2026-12-22','done',1)""")
    html = api.get('/awards').get_data(as_text=True)
    assert '2026-12-16' in html and '최근 5년' in html
    r = api.get('/api/awards/companies?q=부린').json
    assert r['total'] == 1 and r['items'][0]['bizno'] == BIZ
    assert r['items'][0]['total_amount'] == 720
    detail = '/api/awards/company/' + BIZ
    page = api.get(detail + '?per_page=1').json
    assert page['total'] == 1 and page['summary']['total_amount'] == 720
    assert page['items'][0]['amount'] == 1200 and page['items'][0]['share'] == 60
    assert page['items'][0]['tender_url'] == f'/tender/{t.id}'
    assert page['items'][0]['detail_url'] == URL
    assert api.get(detail + '?page=2&per_page=1').json['items'] == []
    row = page['items'][0]['award']
    assert row['kind'] == 'award' and row['tender_url'] == f'/tender/{revised.id}'
    assert row['detail_url'] == revised.url
    agency = api.get('/api/awards/agency?code=1482034').json
    assert agency['company_total'] == 2
    assert [company['total_amount'] for company in agency['companies']] == [720, 480]
    by_name = api.get('/api/awards/agency?name=서울시').json
    assert (by_name['total'], by_name['company_total']) == (1, 2)   # 계약 1건(업체 둘) — 업체 수만큼 줄을 늘리지 않는다
    assert api.get('/api/awards/agency').status_code == 400
    assert api.get(detail + '?page=0').status_code == 400
    assert api.get('/api/awards/company/9999999999').status_code == 404
    assert api.get('/api/awards/company/---').status_code == 400


def test_partial_coverage_and_agency_search(api, login, make_user):
    login(make_user())
    with db.connect() as c:
        db.save(c, 'contract', contract('latest', dcsnCntrctNo=BASE+'02', corpList=MIXED))
        db.save(c, 'contract', contract('first', dcsnCntrctNo=BASE+'00'))
        c.execute("""INSERT INTO award_fetch_windows (api,window_start,window_end,status,rows_saved,error)
                     VALUES ('contract','2026-12-16','2026-12-22','partial',2,'drift')""")
    html = api.get('/awards').get_data(as_text=True)
    assert '2026-12-16 ~ 12-16 자료' in html and '계속 채우는 중' in html
    assert '수집 준비 중' not in html and 'drift' not in html
    assert api.get('/api/awards/agencies?q=한강').json['items'] == [{'name': AGENCY, 'contract_count': 1, 'award_count': 0}]
    result = api.get('/api/awards/agency?name=서울시&per_page=1&company_page=4').json
    assert (result['total'], result['company_total'], result['company_page']) == (1, 4, 4)
    assert result['items'][0]['change_order'] == 2
    assert result['companies'][0]['total_amount'] == 132
    assert api.get('/api/awards/agency?name=서울시&company_page=0').status_code == 400
    assert api.get('/api/awards/agency?name=서울시&company_page=x').status_code == 400


def test_filtered_lists_and_real_event_dates(api, login, make_user):
    login(make_user())
    with db.connect() as c:
        db.save(c, 'award', award(fnlSucsfDate='20261223', sucsfbidAmt='100000000'))
        db.save(c, 'contract', contract(totCntrctAmt='500000000'))
        c.execute("""INSERT INTO award_fetch_windows (api,window_start,window_end,status,rows_saved)
                     VALUES ('award','2026-12-16','2026-12-22','done',1)""")
    html = api.get('/awards').get_data(as_text=True)
    assert '2026-12-23' in html and '12-22' not in html
    base = '/api/awards/'
    for target in ['companies?q=부린', 'agencies?q=한강', 'company/' + BIZ + '?page=1', 'agency?code=1482034']:
        assert api.get(base + target + '&year=2026&min_amount=5').json['total'] == 1
        empty = api.get(base + target + '&year=2025')
        assert empty.status_code == 200 and empty.json['total'] == 0
        assert '12-23' in empty.json['range']
        for bad in ('year=20', 'year=abc', 'min_amount=2', 'min_amount=-1'):
            assert api.get(base + target + '&' + bad).status_code == 400


def test_award_export_auth_filters_scope_and_sort(api, login, make_user):
    import csv
    import io
    from tests.award_fixtures import CORP, PARTNER
    base = '/api/awards/'
    assert api.get(base + 'companies?q=부린&export=csv').status_code == 401
    login(make_user())
    with db.connect() as c:
        db.save(c, 'contract', contract('low', corpList=CORP))
        db.save(c, 'contract', contract('older', corpList=CORP, cntrctCnclsDate='20250101'))
        db.save(c, 'contract', contract('high', corpList=PARTNER, totCntrctAmt='500000000'))
    assert api.get(base + 'agency?name=서울시&sort=bad').status_code == 400
    assert api.get(base + 'companies?q=부린&export=ranking').status_code == 400
    assert api.get(base + 'agency?name=서울시&export=csv&year=no').status_code == 400
    html = api.get('/awards').get_data(as_text=True)
    assert '<details' in html and '숫자 읽는 법' in html and '최신 차수' in html

    def download(target):
        response = api.get(base + target)
        assert response.status_code == 200 and response.mimetype == 'text/csv'
        assert response.data.startswith(b'\xef\xbb\xbf') and 'attachment' in response.headers['Content-Disposition']
        return list(csv.reader(io.StringIO(response.data.decode('utf-8-sig'))))[1:]

    assert download('companies?q=부린&year=2026&export=csv&page=2')[0][2] == '1'
    assert download('agencies?q=서울&min_amount=5&export=csv') == [['서울시', '1', '0']]
    assert len(download('company/' + BIZ + '?export=csv&year=2025')) == 1
    assert len(download('agency?name=서울시&export=csv&min_amount=5')) == 1
    assert download('agency?name=서울시&export=ranking&sort=amount')[0][0] == '동료사'
    assert download('agency?name=서울시&export=ranking&sort=count')[0][1] == BIZ


def test_zero_suggestions_for_search_and_direct_agency_and_period_hints(api, login, make_user):
    login(make_user())
    with db.connect() as c:
        db.save(c, 'award', award(dminsttNm='재단법인 광주정보.문화산업진흥원', bidwinnrNm='(주)미래'))
        c.execute("""INSERT INTO award_fetch_windows(api,window_start,window_end,status,rows_saved)
                     VALUES ('award','2026-12-09','2026-12-15','done',1)""")
    for path in ('agency?name=', 'agencies?q='):
        data = api.get('/api/awards/' + path + '광주정보문화산업진흥원').json
        assert data['total'] == 0 and data['suggestions'] == ['재단법인 광주정보.문화산업진흥원']
    assert api.get('/api/awards/companies?q=주식회사%20미래').json['suggestions'] == ['(주)미래']
    assert api.get('/api/awards/companies?q=미래주식회사&year=2026').json['suggestions'] == ['(주)미래']
    for path in ('agencies?q=광주', 'companies?q=미래', 'company/' + BIZ, 'agency?code=1482034'):
        data = api.get('/api/awards/' + path).json
        assert data['coverage'] == {'award': '2026-12'}
        assert 'suggestions' not in data


def test_title_api_csv_agency_and_separate_company_totals(api, login, make_user, make_tender):
    import csv
    import io
    base = '/api/awards/'
    assert api.get(base + 'projects?q=교육').status_code == 401
    login(make_user())
    for bad in ['projects', 'projects?q=가', 'agency?name=서울시&title=가', 'projects?q=교육&export=ranking']:
        assert api.get(base + bad).status_code == 400
    tender = make_tender(tender_number='N1')
    with db.connect() as c:
        db.save(c, 'contract', contract(cntrctNm='교육 운영 리더십'))
        db.save(c, 'award', award(bidNtceNm='리더십 교육'))
        db.save(c, 'award', award('N2', bidNtceNm='리더십 특강', sucsfbidAmt='900'))
        c.execute("""INSERT INTO award_fetch_windows(api,window_start,window_end,status,rows_saved)
                     VALUES ('award','2026-12-09','2026-12-15','done',2)""")
    page = api.get(base + 'projects?q=리더십+교육').json
    assert page['coverage'] == {'award': '2026-12'} and page['total'] == 1
    assert page['items'][0]['award']['tender_url'] == f'/tender/{tender.id}'
    empty = api.get(base + 'projects?q=교육&year=2025').json
    assert empty['total'] == 0 and '2026-12' in empty['range'] and not empty.get('suggestions')
    agency = base + 'agency?code=1482034&title=교육'
    assert api.get(agency).json['summary']['award_count'] == 1
    for target in [base + 'projects?q=교육&page=4', agency]:
        exported = api.get(target + '&export=csv')
        rows = list(csv.reader(io.StringIO(exported.data.decode('utf-8-sig'))))
        assert len(rows) == 2 and rows[1][:1] == ['낙찰 → 계약'] and rows[1][4:6] == ['1200', '1100']
    ranked = api.get(agency + '&export=ranking')
    assert list(csv.reader(io.StringIO(ranked.data.decode('utf-8-sig'))))[1][3] == '1'
    company = api.get(base + 'company/' + BIZ).json
    assert company['summary']['award_amount'] == 2000 and company['summary']['total_amount'] == 720
    assert company['event_ranges']['contract'][0] == '2026-12-16'
