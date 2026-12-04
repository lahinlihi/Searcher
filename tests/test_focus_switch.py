"""편집실 '주제 설정' 켜고 끄는 스위치 — 끄면 설정은 남고 동작만 멈춘다 (2026-12-04 "주제설정 못 끄나?").

화면의 스위치는 저장된 값(text·queries·count·hide_days)에 enabled 만 바꿔 PUT 한다.
"""
import pytest

import hr_news
import settings_manager as sm
import topic_focus as tf


@pytest.fixture
def settings(tmp_path, monkeypatch):
    path = tmp_path / 'settings.json'
    path.write_text('{}', encoding='utf-8')
    mgr = sm.SettingsManager(str(path))
    mgr.load_settings()
    monkeypatch.setattr(sm, 'settings_manager', mgr)
    monkeypatch.setattr(tf, 'SETTINGS_FILE', str(path))
    return path


def test_switch_off_keeps_topic_and_queries(settings):
    tf.save_focus(True, '신입 직무교육', ['직무교육', 'AI 교육'], 3, 7)
    assert tf.is_active()
    tf.save_focus(False, '신입 직무교육', ['직무교육', 'AI 교육'], 3, 7)       # 스위치 끄기
    f = tf.get_focus()
    assert not tf.is_active() and f['enabled'] is False
    assert f['text'] == '신입 직무교육' and f['queries'] == ['직무교육', 'AI 교육'] and f['count'] == 3


def test_switch_back_on_restores_without_retyping(settings):
    tf.save_focus(True, '주제', ['검색어 하나'], 4, 10)
    tf.save_focus(False, '주제', ['검색어 하나'], 4, 10)
    tf.save_focus(True, '주제', ['검색어 하나'], 4, 10)
    assert tf.is_active() and tf.get_focus()['count'] == 4


def test_switch_on_without_queries_is_refused(settings):
    with pytest.raises(tf.TopicError):
        tf.save_focus(True, '주제만 있음', [], 3, 7)
    assert not tf.is_active()


# ── API: 스위치가 보내는 요청 그대로 ─────────────────────────────────────────

@pytest.fixture
def api(app, client, login, make_user, monkeypatch, tmp_path, settings):
    monkeypatch.setattr(hr_news, 'DB_PATH', str(tmp_path / 'news.db'))
    from routes.newsletter import bp
    app.register_blueprint(bp)
    login(make_user(role='moderator'))
    return client


def _put(client, enabled, f):
    return client.put('/api/newsletter/focus', json={'enabled': enabled, 'text': f['text'], 'queries': f['queries'],
                                                      'count': f['count'], 'hide_days': f['hide_days']})


def test_api_switch_off_then_on(api):
    assert _put(api, True, {'text': '주제', 'queries': ['검색어'], 'count': 3, 'hide_days': 7}).status_code == 200
    saved = api.get('/api/newsletter/focus').get_json()['focus']
    assert saved['enabled'] is True
    off = _put(api, False, saved)
    assert off.status_code == 200
    now = api.get('/api/newsletter/focus').get_json()['focus']
    assert now['enabled'] is False and now['queries'] == ['검색어'] and now['text'] == '주제'
    assert _put(api, True, now).status_code == 200
    assert api.get('/api/newsletter/focus').get_json()['focus']['enabled'] is True


def test_api_switch_on_without_queries_is_400_and_stays_off(api):
    r = _put(api, True, {'text': '', 'queries': [], 'count': 3, 'hide_days': 7})
    assert r.status_code == 400 and r.get_json()['error']
    assert api.get('/api/newsletter/focus').get_json()['focus']['enabled'] is False


def test_switch_markup_is_in_the_always_visible_summary(app, client, login, make_user):
    from routes.newsletter import bp
    app.register_blueprint(bp)
    login(make_user(role='moderator'))
    html = client.get('/newsletter/review').get_data(as_text=True)
    box = html[html.index('id="focus-box"'):]
    summary = box[:box.index('</summary>')]
    assert 'id="focus-enabled"' in summary and 'role="switch"' in summary and 'toggleFocus(this)' in summary
    assert box.count('id="focus-enabled"') == 1               # 패널 안쪽 예전 체크박스는 없앴다
