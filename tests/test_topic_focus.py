"""편집실 '내가 정하는 주제' (계약서 48부) — 설정 검증, 숨김/되살리기, 주제 검색어 기사만으로 순위, 노출 수 채우기."""
import sqlite3
from datetime import datetime, timedelta

import numpy as np
import pytest

import hr_news
import insight
import settings_manager as sm
import topic_focus as tf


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


@pytest.fixture
def settings(tmp_path, monkeypatch):
    """운영 settings.json 을 건드리지 않는다."""
    path = tmp_path / 'settings.json'
    path.write_text('{}', encoding='utf-8')
    mgr = sm.SettingsManager(str(path))
    mgr.load_settings()
    monkeypatch.setattr(sm, 'settings_manager', mgr)
    monkeypatch.setattr(tf, 'SETTINGS_FILE', str(path))
    return path


class FakeEncoder:
    """'AI' 가 들어간 문장은 [1,0], 나머지는 [0,1] — 주제 'AI 교육' 과의 가까움이 갈린다."""
    def encode(self, texts, **kw):
        return np.array([[1.0, 0.0] if 'AI' in t else [0.0, 1.0] for t in texts], dtype=np.float32)


def _add(conn, titles, query, source='연합뉴스'):
    now = datetime.now(hr_news.KST).isoformat(timespec='seconds')
    rows = [{'title': t, 'source': source, 'original_link': f'http://x/{query}/{i}/{t}', 'naver_link': None,
             'pub_date': now, 'queries': [query], 'passages': {}, 'sim_rank': i + 1} for i, t in enumerate(titles)]
    hr_news.upsert(conn, rows)


AI3 = ['AI 신입 직무교육 확대 시행', 'AI 신입 직무교육 현장 반응', 'AI 신입 직무교육 기업 도입']
WAGE3 = ['임금체불 단속 강화 방침', '임금체불 단속 사업장 적발', '임금체불 단속 결과 발표']


# ── 설정 ───────────────────────────────────────────────────────────────────

def test_focus_defaults_and_roundtrip(settings):
    assert tf.get_focus() == {'enabled': False, 'text': '', 'queries': [], 'count': 3, 'hide_days': 7}
    tf.save_focus(True, ' 신입 AI 교육 ', ['AI 직무교육', 'AI 직무교육', ' 신입  교육 '], '5', 10)
    f = tf.get_focus()
    assert f == {'enabled': True, 'text': '신입 AI 교육', 'queries': ['AI 직무교육', '신입 교육'], 'count': 5, 'hide_days': 10}
    assert tf.is_active(f)


def test_focus_count_has_safety_limits_only(settings):
    tf.save_focus(False, '', [], 0, 7)
    assert tf.get_focus()['count'] == tf.COUNT_MIN
    tf.save_focus(False, '', [], 999, 7)
    assert tf.get_focus()['count'] == tf.COUNT_MAX
    tf.save_focus(False, '', [], 11, 7)          # 3~5 로 못 박지 않는다
    assert tf.get_focus()['count'] == 11


def test_cannot_enable_without_queries(settings):
    with pytest.raises(tf.TopicError):
        tf.save_focus(True, '주제', [], 3, 7)
    assert tf.get_focus()['enabled'] is False


def test_propose_queries_does_not_save(settings):
    qs, model = tf.propose_queries('신입 직무교육과 AI 활용',
                                   ai=lambda p: ({'queries': ['AI 직무교육', 'AI 직무교육', '신입 교육']}, 'm'))
    assert qs == ['AI 직무교육', '신입 교육'] and model == 'm'
    assert tf.get_focus()['queries'] == []
    with pytest.raises(tf.TopicError):
        tf.propose_queries('짧', ai=lambda p: ({}, 'm'))
    with pytest.raises(tf.TopicError):
        tf.propose_queries('충분히 긴 주제 문장', ai=lambda p: (None, None))


# ── 숨김 ───────────────────────────────────────────────────────────────────

def test_hide_similar_then_restore(conn, settings):
    tf.hide_topic(conn, '임금체불 단속 강화', '헤드라인', days=7)
    hidden = tf.list_hidden(conn)
    assert len(hidden) == 1
    assert tf.is_hidden('임금체불 단속 강화', hidden)           # 같은 토픽
    assert tf.is_hidden('임금체불 단속 결과', hidden)           # 어휘 겹침 2/3
    assert not tf.is_hidden('AI 신입 직무교육', hidden)
    assert tf.restore_hidden(conn, hidden[0]['id']) is True
    assert tf.list_hidden(conn) == []
    assert tf.restore_hidden(conn, hidden[0]['id']) is False


def test_hidden_expires(conn, settings):
    tf.hide_topic(conn, '임금체불 단속', None, days=7, now=datetime.now(hr_news.KST) - timedelta(days=8))
    assert tf.list_hidden(conn) == []


# ── 순위 ───────────────────────────────────────────────────────────────────

def test_rank_uses_only_focus_query_articles(conn, settings):
    _add(conn, AI3, 'AI 직무교육')
    _add(conn, WAGE3, '임금체불')                            # 다른 검색어로 모인 기사 — 후보에 없어야 한다
    focus = {'text': 'AI 신입 교육', 'queries': ['AI 직무교육']}
    ranked, n = tf.focus_rank(conn, focus, encoder=FakeEncoder())
    assert n == 3 and len(ranked) == 1
    assert 'AI' in ranked[0]['cluster']['rows'][0]['title']


def test_rank_closeness_reorders_and_is_reported(conn, settings):
    _add(conn, AI3, 'q1')
    _add(conn, WAGE3, 'q1')                                 # 같은 검색어로 두 토픽이 모였다
    ranked, _ = tf.focus_rank(conn, {'text': 'AI 신입 교육', 'queries': ['q1']}, encoder=FakeEncoder())
    assert len(ranked) == 2
    assert ranked[0]['closeness'] == 100.0 and ranked[1]['closeness'] == 0.0
    assert 'AI' in ranked[0]['cluster']['rows'][0]['title']
    assert tf.factor(0) == tf.FACTOR_MIN and tf.factor(100) == 1.0


def test_rank_without_embedding_keeps_base_score(conn, settings, monkeypatch):
    _add(conn, AI3, 'q1')
    import tender_vectors

    def boom(*a, **k):
        raise RuntimeError('모델 없음')
    monkeypatch.setattr(tender_vectors, 'encode', boom)
    ranked, _ = tf.focus_rank(conn, {'text': 'AI 신입 교육', 'queries': ['q1']})
    assert ranked[0]['closeness'] is None and ranked[0]['final'] == ranked[0]['metrics']['score']


def test_hidden_topic_drops_out_and_next_rises(conn, settings):
    _add(conn, AI3, 'q1')
    _add(conn, WAGE3, 'q1')
    focus = {'text': 'AI 신입 교육', 'queries': ['q1']}
    first = tf.focus_rank(conn, focus, encoder=FakeEncoder())[0]
    tf.hide_topic(conn, first[0]['query'], None, days=7)
    after = tf.focus_rank(conn, focus, encoder=FakeEncoder())[0]
    assert len(after) == 1 and after[0]['query'] != first[0]['query']


# ── 채우기 ─────────────────────────────────────────────────────────────────

def _res(topic):
    return {'topic': topic, 'ok': True, 'closeness': 80.0, 'model': 'm', 'attempts': 1, 'category': '기타',
            'lint': {'ok': True, 'blocking': [], 'warning': []}, 'material': [],
            'obj': {'headline': topic + ' 헤드라인', 'mode': 'facts', 'points': ['a'],
                    'synthesis': '', 'closing_material': ''}}


def test_fill_only_tops_up_to_count_and_skips_made_topics(conn, settings, monkeypatch):
    tf.save_focus(True, '주제 문장', ['q1'], 3, 7)
    insight.save_daily(conn, [_res('t1'), _res('t2'), _res('t3')], run_date=tf._today())
    conn.execute("UPDATE daily_insights SET status='skipped' WHERE topic='t1'")
    conn.commit()
    seen = {}

    def fake_generate(c, days=3, top_n=3, focus=None, skip_topics=(), **kw):
        seen.update(top_n=top_n, skip=set(skip_topics), focus=bool(focus))
        return [_res('t4')], 1
    monkeypatch.setattr(insight, 'generate_daily', fake_generate)
    out = tf.fill(conn)
    assert seen == {'top_n': 1, 'skip': {'t1', 't2', 't3'}, 'focus': True}     # 제외분은 세지 않고, 만든 토픽은 건너뛴다
    assert out['need'] == 1 and out['saved'] == 1
    assert conn.execute("SELECT closeness FROM daily_insights WHERE topic='t4'").fetchone()[0] == 80.0
    assert tf.fill(conn)['need'] == 0                                         # 이미 채워짐 — 더 만들지 않는다


def test_lowering_count_does_not_delete_rows(conn, settings, monkeypatch):
    tf.save_focus(True, '주제 문장', ['q1'], 5, 7)
    insight.save_daily(conn, [_res(f't{i}') for i in range(5)], run_date=tf._today())
    tf.save_focus(True, '주제 문장', ['q1'], 3, 7)
    assert conn.execute('SELECT COUNT(*) FROM daily_insights').fetchone()[0] == 5

    def no_generate(*a, **k):
        pytest.fail('줄였는데 생성하면 안 된다')
    monkeypatch.setattr(insight, 'generate_daily', no_generate)
    assert tf.fill(conn)['need'] == 0


def test_fill_refuses_when_off(conn, settings):
    with pytest.raises(tf.TopicError):
        tf.fill(conn)
