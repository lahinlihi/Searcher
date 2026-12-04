"""수행이력 '낙찰/계약 업체' 클릭 → 계약현황 상세 링크 (GET /api/history/contract)."""
import pytest

import g2b_history
from routes import history as H

URL = 'https://www.g2b.go.kr/link/FIUA027_01/single/?ctrtNo=R26TA02449255&ctrtChgOrd=00&prcmBsneSeCd=조070002&srchName=ctrtCrst&openUrl=Y'


@pytest.fixture
def api(app, client, login, make_user, monkeypatch):
    if 'history' not in app.blueprints:
        app.register_blueprint(H.bp)
    login(make_user())
    monkeypatch.setattr(H, '_service_key', lambda: 'KEY')
    H._contract_cache.clear()
    return client


def _q(**kw):
    base = {'bid_no': 'R26BK01787656', 'title': '스마트도시 통합운영센터 정보시스템 유지관리 용역', 'open_date': '2026-10-01 10:00:00'}
    base.update(kw)
    return base


def test_found_returns_url(api, monkeypatch):
    seen = []
    monkeypatch.setattr(g2b_history, 'find_contract', lambda key, item, now: seen.append(item) or
                        {'winner': '가나다기업', 'amount': '1000', 'date': '2026-10-12', 'url': URL})
    r = api.get('/api/history/contract', query_string=_q())
    assert r.status_code == 200 and r.get_json() == {'found': True, 'url': URL, 'winner': '가나다기업', 'date': '2026-10-12'}
    assert seen[0]['bidNtceNo'] == 'R26BK01787656' and seen[0]['opengDt'] == '2026-10-01 10:00:00'


def test_not_found_is_200_with_found_false(api, monkeypatch):
    monkeypatch.setattr(g2b_history, 'find_contract', lambda *a: None)
    r = api.get('/api/history/contract', query_string=_q())
    assert r.status_code == 200 and r.get_json()['found'] is False


def test_found_without_url_counts_as_not_found(api, monkeypatch):
    monkeypatch.setattr(g2b_history, 'find_contract', lambda *a: {'winner': 'x', 'amount': '', 'date': '', 'url': None})
    assert api.get('/api/history/contract', query_string=_q()).get_json()['found'] is False


def test_result_is_cached_so_repeat_click_makes_no_api_call(api, monkeypatch):
    n = []
    monkeypatch.setattr(g2b_history, 'find_contract', lambda *a: n.append(1) or {'winner': 'w', 'amount': '', 'date': '', 'url': URL})
    api.get('/api/history/contract', query_string=_q())
    api.get('/api/history/contract', query_string=_q())
    assert len(n) == 1


@pytest.mark.parametrize('drop', ['bid_no', 'title', 'open_date'])
def test_missing_params_400(api, monkeypatch, drop):
    monkeypatch.setattr(g2b_history, 'find_contract', lambda *a: (_ for _ in ()).throw(AssertionError('호출하면 안 됨')))
    q = _q(); q.pop(drop)
    assert api.get('/api/history/contract', query_string=q).status_code == 400


def test_requires_login(app, client):
    if 'history' not in app.blueprints:
        app.register_blueprint(H.bp)
    assert client.get('/api/history/contract', query_string=_q()).status_code in (401, 302)


def test_only_g2b_urls_are_returned(api, monkeypatch):
    monkeypatch.setattr(g2b_history, 'find_contract', lambda *a: {'winner': 'w', 'amount': '', 'date': '', 'url': 'javascript:alert(1)'})
    assert api.get('/api/history/contract', query_string=_q()).get_json()['found'] is False
