"""키워드 부분 저장은 내 금액·가중치와 다른 회원의 설정을 그대로 둔다."""


def test_first_keyword_save_preserves_inherited_budget(app, client, login, make_user, monkeypatch):
    import scoring
    from routes.settings import bp

    app.register_blueprint(bp)
    login(make_user())
    budget = {'min': 10000, 'max': 90000}
    inherited = {'interest_keywords': ['기존'], 'exclude_keywords': [], 'budget_range': budget}
    monkeypatch.setattr(scoring, 'load_user_prefs', lambda uid: inherited)
    url = '/api/interest-keywords'
    assert client.get(url).get_json()['budget_range'] == budget
    data = {'keywords': ['기존', '교육'], 'core_keywords': ['교육'], 'exclude_keywords': ['채용']}
    assert client.post(url, json=data).status_code == 200
    saved = client.get(url).get_json()
    assert saved['budget_range'] == budget
    assert {key: saved[key] for key in data} == data


def test_keyword_save_is_personal_and_keeps_manual_settings(app, client, login, make_user, make_prefs):
    from routes.settings import bp

    app.register_blueprint(bp)
    user, other = make_user(), make_user()
    make_prefs(user, interest=['교육'], budget_min=5000)
    make_prefs(other, interest=['행사'], budget_max=10000)
    url = '/api/interest-keywords'
    login(user)
    weights = {'교육운영': 35}
    assert client.post(url, json={'type_weights': weights}).status_code == 200
    assert client.post(url, json={
        'keywords': [], 'core_keywords': [], 'exclude_keywords': ['공사'],
    }).status_code == 200
    saved = client.get(url).get_json()
    assert saved['keywords'] == [] and saved['exclude_keywords'] == ['공사']
    assert saved['budget_range'] == {'min': 5000} and saved['type_weights'] == weights
    login(other)
    theirs = client.get(url).get_json()
    assert theirs['keywords'] == ['행사'] and theirs['exclude_keywords'] == []
    assert theirs['budget_range'] == {'max': 10000} and theirs['type_weights'] == {}


def test_first_star_alone_keeps_inherited_interest_and_budget(app, client, login, make_user, monkeypatch):
    import scoring
    from routes.settings import bp
    app.register_blueprint(bp)
    login(make_user())
    inherited = {'interest_keywords': ['교육'], 'exclude_keywords': ['채용'], 'budget_range': {'min': 5000}}
    monkeypatch.setattr(scoring, 'load_user_prefs', lambda uid: inherited)
    result = client.post('/api/interest-keywords', json={'core_keywords': ['교육']})
    assert result.status_code == 200
    assert result.json['core_keywords'] == result.json['keywords'] == ['교육']
    assert result.json['exclude_keywords'] == ['채용']
    assert result.json['budget_range'] == {'min': 5000}
