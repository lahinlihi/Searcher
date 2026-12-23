"""편집실 '제외' — 주제 설정을 쓰지 않아도 제외한 토픽은 일정 기간 다시 만들어지지 않는다.

2026-12-04 사용자: "이해욱 공고가 제외를 눌러도 그대로". 12-03 에 제외한 DL 이해욱 건이 12-04 아침에
표현만 바뀐 새 토픽으로 다시 만들어졌다 (숨김은 '내가 정하는 주제'를 켰을 때만 동작했다).
"""
import sqlite3

import pytest

import hr_news
import insight
import settings_manager as sm
import topic_focus as tf


@pytest.fixture
def settings(tmp_path, monkeypatch):
    path = tmp_path / 'settings.json'
    path.write_text('{}', encoding='utf-8')          # 주제 설정 없음 = 꺼짐
    mgr = sm.SettingsManager(str(path))
    mgr.load_settings()
    monkeypatch.setattr(sm, 'settings_manager', mgr)
    monkeypatch.setattr(tf, 'SETTINGS_FILE', str(path))
    return path


@pytest.fixture
def conn():
    c = sqlite3.connect(':memory:')
    c.row_factory = sqlite3.Row
    c.executescript(hr_news.SCHEMA)
    for _, ddl in hr_news.MIGRATIONS:
        c.execute(ddl)
    insight.ensure_schema(c)
    tf.ensure_schema(c)
    yield c
    c.close()


def _topic(query):
    return {'query': query, 'metrics': {'excluded': False, 'off_domain': False, 'category': '노동'},
            'cluster': {'rows': [{'title': query}]}, 'rep': {'title': query}}


def test_generate_daily_without_focus_skips_hidden_topics(conn, settings, monkeypatch):
    tf.hide_topic(conn, '심야 회장 이해욱', '헤드라인', days=7)
    monkeypatch.setattr(hr_news, 'rank_topics', lambda c, days=3, top_n=10: (
        [_topic('회장 DL이앤씨 이해욱'), _topic('임금체불 단속 강화'), _topic('AI 직무교육 확대')], 3))
    monkeypatch.setattr(insight, 'build_material', lambda c, q, rows: [{'k': 1}])
    made = []
    monkeypatch.setattr(insight, 'generate', lambda material, key=None: made.append(1) or
                        {'obj': {'mode': 'fact'}, 'lint': {'ok': True, 'blocking': [], 'warning': []},
                         'model': 'm', 'attempts': 1})
    res, _ = insight.generate_daily(conn, top_n=2, quiet=True)
    assert [r['topic'] for r in res] == ['임금체불 단속 강화', 'AI 직무교육 확대']       # 이해욱 건은 어휘 겹침으로 빠지고 다음 순위가 오른다


def test_generate_daily_without_hidden_is_unchanged(conn, settings, monkeypatch):
    monkeypatch.setattr(hr_news, 'rank_topics', lambda c, days=3, top_n=10: ([_topic('회장 DL이앤씨 이해욱')], 1))
    monkeypatch.setattr(insight, 'build_material', lambda c, q, rows: [{'k': 1}])
    monkeypatch.setattr(insight, 'generate', lambda material, key=None: {
        'obj': {'mode': 'fact'}, 'lint': {'ok': True, 'blocking': [], 'warning': []}, 'model': 'm', 'attempts': 1})
    res, _ = insight.generate_daily(conn, top_n=3, quiet=True)
    assert [r['topic'] for r in res] == ['회장 DL이앤씨 이해욱']


def test_unhide_topic_removes_only_exact_topic(conn, settings):
    tf.hide_topic(conn, '심야 회장 이해욱', None, days=7)
    tf.hide_topic(conn, '임금체불 단속', None, days=7)
    assert tf.unhide_topic(conn, '심야 회장 이해욱') == 1
    assert [h['topic'] for h in tf.list_hidden(conn)] == ['임금체불 단속']
    assert tf.unhide_topic(conn, '없는 토픽') == 0


# ── API ──────────────────────────────────────────────────────────────────────

@pytest.fixture
def api(app, client, login, make_user, monkeypatch, tmp_path, settings):
    monkeypatch.setattr(hr_news, 'DB_PATH', str(tmp_path / 'news.db'))      # 운영 DB 를 건드리지 않게
    from routes.newsletter import bp
    app.register_blueprint(bp)
    login(make_user(role='moderator'))
    c = hr_news.connect()
    insight.ensure_schema(c)
    c.execute("INSERT INTO daily_insights (run_date, topic, headline, status, created_at) VALUES "
              "('2026-12-04', '회장 DL이앤씨 이해욱', 'DL 심야 소집 논란', 'pending', '2026-12-04T07:30:00+09:00')")
    c.commit()
    iid = c.execute('SELECT id FROM daily_insights').fetchone()[0]
    c.close()
    return client, iid


def _hidden():
    c = hr_news.connect()
    try:
        return [h['topic'] for h in tf.list_hidden(c)]
    finally:
        c.close()


def test_skip_hides_topic_even_when_focus_is_off(api):
    client, iid = api
    assert not tf.is_active()
    r = client.post(f'/api/newsletter/insight/{iid}/status', json={'status': 'skipped'})
    assert r.status_code == 200 and r.get_json().get('hidden') is True
    assert _hidden() == ['회장 DL이앤씨 이해욱']


def test_undo_skip_lifts_the_hide(api):
    client, iid = api
    client.post(f'/api/newsletter/insight/{iid}/status', json={'status': 'skipped'})
    r = client.post(f'/api/newsletter/insight/{iid}/status', json={'status': 'pending'})
    assert r.status_code == 200
    assert _hidden() == []


def test_approve_does_not_hide(api):
    client, iid = api
    client.post(f'/api/newsletter/insight/{iid}/status', json={'status': 'approved'})
    assert _hidden() == []


# ── 제외하면 다음 순위가 올라온다 (주제 설정을 쓰지 않아도) ──────────────────

def _fake_pipeline(monkeypatch, queries):
    monkeypatch.setattr(hr_news, 'rank_topics', lambda c, days=3, top_n=10: ([_topic(q) for q in queries], len(queries)))
    monkeypatch.setattr(insight, 'build_material', lambda c, q, rows: [(1, '연합뉴스', '제목', '본문')])
    monkeypatch.setattr(insight, 'generate', lambda material, key=None: {
        'obj': {'mode': 'fact', 'headline': 'h', 'points': [], 'synthesis': '', 'closing_material': ''},
        'lint': {'ok': True, 'blocking': [], 'warning': []}, 'ok': True, 'model': 'm', 'attempts': 1})


def _seed(conn, topic, status, run_date='2026-12-04'):
    conn.execute("INSERT INTO daily_insights (run_date, topic, headline, status, created_at) VALUES (?,?,?,?,?)",
                 (run_date, topic, 'h', status, run_date + 'T07:30:00+09:00'))
    conn.commit()


def test_generate_daily_honors_skip_topics_without_focus(conn, settings, monkeypatch):
    _fake_pipeline(monkeypatch, ['A 토픽 하나', 'B 토픽 둘', 'C 토픽 셋'])
    res, _ = insight.generate_daily(conn, top_n=2, quiet=True, skip_topics={'A 토픽 하나'})
    assert [r['topic'] for r in res] == ['B 토픽 둘', 'C 토픽 셋']


def test_fill_without_focus_replaces_skipped_with_next_rank(conn, settings, monkeypatch):
    _fake_pipeline(monkeypatch, ['A 토픽 하나', 'B 토픽 둘', 'C 토픽 셋', 'D 토픽 넷'])
    for t, s in (('A 토픽 하나', 'skipped'), ('B 토픽 둘', 'pending'), ('C 토픽 셋', 'pending')):
        _seed(conn, t, s)
    out = tf.fill(conn, run_date='2026-12-04', count=3, require_focus=False)
    assert out['need'] == 1 and out['saved'] == 1                          # 제외 1건 → 1건 채움
    topics = {r['topic']: r['status'] for r in conn.execute("SELECT topic, status FROM daily_insights WHERE run_date='2026-12-04'")}
    assert 'D 토픽 넷' in topics and topics['A 토픽 하나'] == 'skipped'         # 이미 만든 토픽(제외분 포함)은 다시 만들지 않는다
    assert len(topics) == 4


def test_fill_without_focus_does_nothing_when_full(conn, settings, monkeypatch):
    _fake_pipeline(monkeypatch, ['A 토픽 하나', 'B 토픽 둘'])
    _seed(conn, 'A 토픽 하나', 'pending'); _seed(conn, 'B 토픽 둘', 'approved')
    out = tf.fill(conn, run_date='2026-12-04', count=2, require_focus=False)
    assert out['need'] == 0 and out['saved'] == 0


def test_fill_default_count_comes_from_settings_then_three(conn, settings):
    assert tf.default_count() == 3
    settings.write_text('{"hr_news": {"insight_topics": 5}}', encoding='utf-8')
    assert tf.default_count() == 5


def test_fill_still_refuses_when_focus_required_and_off(conn, settings):
    with pytest.raises(tf.TopicError):
        tf.fill(conn)


def test_api_generate_without_focus_fills_only_missing(api, monkeypatch):
    client, iid = api
    _fake_pipeline(monkeypatch, ['회장 DL이앤씨 이해욱', 'X 다음 토픽 하나', 'Y 다음 토픽 둘'])
    monkeypatch.setattr(tf, '_today', lambda: '2026-12-04')
    client.post(f'/api/newsletter/insight/{iid}/status', json={'status': 'skipped'})       # 이해욱 제외 → 숨김
    r = client.post('/api/newsletter/generate', json={'days': 3, 'top_n': 2})
    assert r.status_code == 200 and r.get_json()['need'] == 2
    c = hr_news.connect()
    try:
        got = [x['topic'] for x in c.execute("SELECT topic FROM daily_insights WHERE status != 'skipped'")]
    finally:
        c.close()
    assert got == ['X 다음 토픽 하나', 'Y 다음 토픽 둘']


def test_skipped_cannot_be_approved_directly(conn):
    _seed(conn, '기존 제외', 'skipped')
    conn.execute('UPDATE daily_insights SET lint_ok=1')
    assert 'error' in insight.set_status(conn, 1, 'approved')
    assert conn.execute('SELECT status FROM daily_insights').fetchone()[0] == 'skipped'


def test_hidden_uses_original_headline_even_after_rewrite(conn, settings):
    _seed(conn, '입사 전형', 'skipped')
    conn.execute('UPDATE daily_insights SET material=?',
                 ('[{"title":"상반기 청년 일자리 박람회 개최"}]',))
    tf.hide_topic(conn, '입사 전형', '취업 기회 확대')
    hidden = tf.hidden_for_ranking(conn)
    assert tf.is_hidden('채용 행사', hidden, '청년 일자리 박람회 상반기 개최 예정')
    assert not tf.is_hidden('청년 주거', hidden, '청년 일자리 연계 주택 공급')


def test_candidates_off_refresh_and_add_once(api, monkeypatch):
    client, iid = api
    _fake_pipeline(monkeypatch, ['회장 DL이앤씨 이해욱', '직무교육 확대'])
    monkeypatch.setattr(tf, '_today', lambda: '2026-12-04')
    calls = []
    monkeypatch.setattr(tf, 'collect', lambda conn, f: calls.append(f['queries']))
    url = '/api/newsletter/candidates'
    pool = client.post(url, json={'refresh': True}).get_json()
    assert calls == [None] and not pool['active']
    assert [t['topic'] for t in pool['items']] == ['직무교육 확대']
    pick = dict(pool['items'][0], date=pool['date'])
    assert client.post(url, json=pick).get_json()['saved'] == 1
    assert client.post(url, json=pick).status_code == 409
    rows = client.get('/api/newsletter/run?date=2026-12-04').get_json()['items']
    assert len(rows) == 2 and rows[0]['id'] == iid and rows[1]['status'] == 'pending'


@pytest.mark.parametrize('status,signal,expected,hidden', [
    ('approved', 'like', 8, False), ('approved', None, 0, False),
    ('skipped', 'dislike', -8, True), ('skipped', 'duplicate', 0, True),
    ('skipped', 'once', 0, False), ('skipped', None, 0, True)])
def test_preferences_and_undo(conn, settings, status, signal, expected, hidden):
    _seed(conn, '청년 채용 행사', 'pending')
    conn.execute('UPDATE daily_insights SET lint_ok=1')
    insight.set_status(conn, 1, status, signal)
    assert bool(tf.list_hidden(conn)) == hidden
    def rank():
        items = [_topic('청년 채용 확대'), _topic('임금 단체 교섭')]
        for t in items:
            t['metrics']['score'] = 100
        tf.apply_preferences(conn, items)
        return [(t['query'], t.get('preference', 0)) for t in items]
    assert dict(rank())['청년 채용 확대'] == expected
    if expected < 0:
        assert rank()[0][0] == '임금 단체 교섭'
    if signal == 'duplicate':
        assert not tf.is_hidden('청년 채용 확대', tf.hidden_for_ranking(conn), '신규 채용 발표')
        assert tf.is_hidden('청년 채용 행사', tf.hidden_for_ranking(conn))
    insight.set_status(conn, 1, 'pending')
    assert not tf.list_hidden(conn)
    assert dict(rank())['청년 채용 확대'] == 0


def test_preference_cap_expiry_and_rank(api, monkeypatch):
    client, iid = api
    url = f'/api/newsletter/insight/{iid}/status'
    assert client.post(url, json={'status':'approved', 'signal':'dislike'}).status_code == 400
    assert client.post(url, json={'status':'skipped', 'signal':'dislike'}).status_code == 200
    c = hr_news.connect()
    try:
        for n in range(3):
            _seed(c, '회장 이해욱 기사' + str(n), 'pending')
            insight.set_status(c, iid + n + 1, 'skipped', 'dislike')
        items = [_topic('이해욱 회장 발언'), _topic('근로시간 단축')]
        for t in items:
            t['metrics']['score'] = 100
        monkeypatch.setattr(hr_news, 'rank_topics', lambda *a, **kw: (items, 2))
        pool = client.post('/api/newsletter/candidates', json={}).get_json()['items']
        assert [t['preference'] for t in pool] == [0, -24]
        fresh = [_topic('이해욱 회장 발언')]
        tf.apply_preferences(c, fresh, now=tf._now()+tf.timedelta(days=91))
        assert not fresh[0].get('preference')
    finally:
        c.close()


def test_add_interpretation_requires_new_approval(conn):
    _seed(conn, '고용 동향', 'approved')
    res = insight.update_insight(conn, 1, points=['채용 인원 증가함 [1]'], synthesis='채용 규모가 확대됨 [1]')
    assert res['mode'] == 'interpretation' and res['status'] == 'pending'
    assert insight.update_insight(conn, 1, synthesis='')['mode'] == 'fact'
