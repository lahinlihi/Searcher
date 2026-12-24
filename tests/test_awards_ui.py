"""사업명 검색과 기관 내 필터를 로그인 화면에서 조작할 수 있어야 한다."""
from bs4 import BeautifulSoup

import award_db
from routes.awards import bp


def test_project_search_and_agency_filter_markup(app, client, login, make_user, monkeypatch, tmp_path):
    monkeypatch.setattr(award_db, 'DB_PATH', tmp_path / 'awards.db')
    app.register_blueprint(bp)
    login(make_user())
    page = BeautifulSoup(client.get('/awards').data, 'html.parser')
    assert page.select_one('#award-search #award-mode option[value="title"]').get_text(strip=True) == '사업명'
    form = page.select_one('form#award-title-filter[hidden]')
    assert form.select_one('label[for="award-title"]') and form.select_one('input#award-title[type="search"]')
    assert form.select_one('button[type="submit"]') and not form.find_parent('form')
    assert '모두' in page.get_text() and '2글자' in page.get_text()
