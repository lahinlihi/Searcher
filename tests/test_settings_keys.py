"""설정 화면에서 키를 내려받거나 저장할 때 지우지 않는다."""
from settings_manager import SettingsManager


def test_settings_only_expose_key_presence(app, client, login, make_user, tmp_path, monkeypatch):
    from routes import settings
    manager = SettingsManager(str(tmp_path / 'settings.json'))
    monkeypatch.setattr(settings, 'settings_manager', manager)
    app.register_blueprint(settings.bp)
    login(make_user('admin'))
    for engine in ('gemini', 'groq'):
        path = f'/api/settings/{engine}-key'
        assert client.get(path).json == {'has_key': False}
        manager.set(engine + '_api_key', 'hidden-value-' + engine)
        assert client.get(path).json == {'has_key': True}

    manager.set('secret_key', 'hidden-secret')
    manager.set('crawl.sites', {'keep': {'service_key': 'hidden-service', 'name': '기관'},
                                'remove': {'service_key': 'hidden-other'}})
    result = client.get('/api/settings')
    assert result.status_code == 200 and 'hidden-' not in result.get_data(as_text=True)
    sites = result.json['crawl']['sites_config']
    assert sites['keep']['name'] == '기관'
    del sites['remove']
    sites['keep']['enabled'] = False
    assert client.post('/api/settings', json={'crawl': {'sites': sites, 'sites_config': sites}}).status_code == 200
    for field in ('sites', 'sites_config'):
        saved = manager.get('crawl.' + field)
        assert saved['keep']['enabled'] is False and saved['keep']['service_key'] == 'hidden-service'
        assert 'remove' not in saved
    assert manager.get('gemini_api_key') == 'hidden-value-gemini'
