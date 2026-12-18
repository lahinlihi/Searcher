# -*- coding: utf-8 -*-
"""편집실 — 내가 정하는 주제 (제품 계약서 48부).

운영자가 자연어로 주제를 정하면 그 주제의 검색어로 기사를 새로 모으고, 주제와의 가까움을 점수에 반영해
토픽 순위를 매긴다. 제외한 토픽은 숨김 기간 동안 후보에서 빠지고 다음 순위가 올라온다.

주제 설정이 꺼져 있으면 이 모듈은 아무것도 바꾸지 않는다 — `hr_news.rank_topics` /
`insight.generate_daily` 의 기존 경로가 그대로 돈다.
"""
import json
import os
import re
from datetime import datetime, timedelta, timezone

import numpy as np

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
SETTINGS_FILE = os.path.join(BASE_DIR, 'data', 'settings.json')
KST = timezone(timedelta(hours=9))

COUNT_MIN, COUNT_MAX = 1, 20          # 노출 수 안전 한도 (제품 규칙이 아니다 — 계약서 48.6)
DEFAULT_COUNT = 3
DEFAULT_HIDE_DAYS = 7
HIDE_DAYS_MAX = 90
MAX_QUERIES = 10
SIMILAR_HIDE = 0.5                    # 제외한 토픽과 검색어 어휘가 이만큼 겹치면 같은 이슈로 본다
# 가까움: 코사인 유사도 [CLOSE_LO, CLOSE_HI] 를 0~100% 로 펴고, 점수 계수는 FACTOR_MIN~1.0
CLOSE_LO, CLOSE_HI = 0.25, 0.65
FACTOR_MIN = 0.3


class TopicError(Exception):
    """사용자에게 그대로 보여 줄 수 있는 오류."""


# ── 설정 ───────────────────────────────────────────────────────────────────

def _clean_queries(qs):
    out, seen = [], set()
    for q in qs or []:
        q = re.sub(r'\s+', ' ', str(q)).strip()
        if 2 <= len(q) <= 40 and q not in seen:
            seen.add(q)
            out.append(q)
    return out[:MAX_QUERIES]


def _int_in(v, lo, hi, default):
    try:
        return max(lo, min(hi, int(v)))
    except (TypeError, ValueError):
        return default


def get_focus():
    """저장된 주제 설정. 서버와 별도 프로세스(정기 작업)도 같은 값을 보도록 파일을 매번 읽는다."""
    raw = {}
    try:
        with open(SETTINGS_FILE, encoding='utf-8') as f:
            raw = (json.load(f).get('hr_news') or {}).get('focus') or {}
    except (OSError, ValueError):
        pass
    return {
        'enabled': bool(raw.get('enabled')),
        'text': str(raw.get('text') or '').strip(),
        'queries': _clean_queries(raw.get('queries')),
        'count': _int_in(raw.get('count'), COUNT_MIN, COUNT_MAX, DEFAULT_COUNT),
        'hide_days': _int_in(raw.get('hide_days'), 1, HIDE_DAYS_MAX, DEFAULT_HIDE_DAYS),
    }


def is_active(focus=None):
    f = focus if focus is not None else get_focus()
    return bool(f['enabled'] and f['queries'])


def save_focus(enabled, text, queries, count, hide_days):
    """검증 후 저장. 주제를 켜려면 검색어가 하나는 있어야 한다."""
    f = {
        'enabled': bool(enabled),
        'text': str(text or '').strip(),
        'queries': _clean_queries(queries),
        'count': _int_in(count, COUNT_MIN, COUNT_MAX, DEFAULT_COUNT),
        'hide_days': _int_in(hide_days, 1, HIDE_DAYS_MAX, DEFAULT_HIDE_DAYS),
    }
    if f['enabled'] and not f['queries']:
        raise TopicError('주제를 켜려면 검색어가 하나 이상 있어야 합니다. 검색어 제안을 받아 확인한 뒤 저장하세요.')
    from settings_manager import settings_manager

    def _apply(s):
        s.setdefault('hr_news', {})['focus'] = f
    settings_manager.modify(_apply)
    return f


# ── 검색어 제안 (저장하지 않는다) ─────────────────────────────────────────────

PROPOSE_PROMPT = """너는 기업 HR 담당자를 위한 뉴스 검색어를 만든다.
아래 '주제'에 맞는 기사를 네이버 뉴스에서 찾기 위한 검색어를 {n}개 이내로 제안하라.

규칙:
- 검색어는 2~4개 단어, 실제 기사 제목에 나올 법한 표현.
- 서로 다른 각도(제도·사례·통계·전망·현장 반응 등)를 섞는다. 같은 말을 조금씩 바꾼 것은 쓰지 않는다.
- 주제와 상관없는 일반 HR 이슈는 넣지 않는다.
- 설명 없이 JSON 만 출력: {{"queries": ["검색어1", "검색어2"]}}

주제: {text}
"""


def propose_queries(text, n=8, ai=None):
    """주제 문장 → 검색어 제안. `ai(prompt)` 는 (obj, model) 을 돌려주는 함수 (기본: 설정된 AI 엔진)."""
    text = (text or '').strip()
    if len(text) < 4:
        raise TopicError('주제를 조금 더 구체적으로 적어 주세요.')
    if ai is None:
        import insight
        ai = insight._call
    obj, model = ai(PROPOSE_PROMPT.format(n=n, text=text))
    qs = _clean_queries((obj or {}).get('queries') if isinstance(obj, dict) else None)
    if not qs:
        raise TopicError('검색어를 만들지 못했습니다. 잠시 뒤 다시 시도하거나 직접 입력하세요.')
    return qs, model


# ── 숨긴 토픽 ──────────────────────────────────────────────────────────────

HIDDEN_SCHEMA = """
CREATE TABLE IF NOT EXISTS hr_topic_hidden (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    topic        TEXT NOT NULL,
    headline     TEXT,
    hidden_until TEXT NOT NULL,
    created_at   TEXT NOT NULL
);
"""


def ensure_schema(conn):
    conn.executescript(HIDDEN_SCHEMA)
    if 'insight_id' not in {r[1] for r in conn.execute('PRAGMA table_info(hr_topic_hidden)')}:
        conn.execute('ALTER TABLE hr_topic_hidden ADD COLUMN insight_id INTEGER')
    cols = {r[1] for r in conn.execute('PRAGMA table_info(daily_insights)')}
    if cols and 'closeness' not in cols:
        conn.execute('ALTER TABLE daily_insights ADD COLUMN closeness REAL')
    conn.commit()


def _now():
    return datetime.now(KST)


def hide_topic(conn, topic, headline=None, days=None, now=None):
    ensure_schema(conn)
    insert_hidden(conn, topic, headline, days, now)
    conn.commit()


def insert_hidden(conn, topic, headline, days=None, now=None, insight_id=None):
    days = days or get_focus()['hide_days']
    now = now or _now()
    conn.execute('INSERT INTO hr_topic_hidden (topic, headline, hidden_until, created_at, insight_id) VALUES (?,?,?,?,?)',
                 (topic, headline, (now + timedelta(days=days)).isoformat(timespec='seconds'),
                  now.isoformat(timespec='seconds'), insight_id))


def unhide_topic(conn, topic):
    """제외를 되돌릴 때, 그 토픽 이름으로 숨긴 기록을 지운다 (이름이 같은 것만). 지운 개수."""
    ensure_schema(conn)
    cur = conn.execute('DELETE FROM hr_topic_hidden WHERE topic=?', (topic,))
    conn.commit()
    return cur.rowcount


def list_hidden(conn, now=None):
    """숨김 기간이 남은 토픽 (최근 숨긴 순)."""
    ensure_schema(conn)
    now_s = (now or _now()).isoformat(timespec='seconds')
    return [dict(r) for r in conn.execute(
        'SELECT id, topic, headline, hidden_until, created_at, insight_id FROM hr_topic_hidden '
        'WHERE hidden_until > ? ORDER BY id DESC', (now_s,))]


def restore_hidden(conn, hidden_id):
    ensure_schema(conn)
    cur = conn.execute('DELETE FROM hr_topic_hidden WHERE id=?', (hidden_id,))
    conn.commit()
    return cur.rowcount > 0


def _overlap(a, b):
    if not a or not b:
        return 0.0
    return len(a & b) / min(len(a), len(b))


def hidden_for_ranking(conn, now=None):
    """제외한 초안의 원 보도 제목도 대조한다. 브라우저에는 전달하지 않는다."""
    hidden = list_hidden(conn, now)
    if not hidden or not conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='daily_insights'").fetchone():
        return hidden
    cols = {r[1] for r in conn.execute('PRAGMA table_info(daily_insights)')}
    signal_col = 'editor_signal' if 'editor_signal' in cols else 'NULL'
    for h in hidden:
        row = conn.execute(
            f"SELECT material, {signal_col} FROM daily_insights WHERE topic=? AND status='skipped' "
            "AND (? IS NULL OR id=?) ORDER BY id DESC LIMIT 1",
            (h['topic'], h['insight_id'], h['insight_id'])).fetchone()
        if row:
            h['signal'] = row[1]
        if row and row[0]:
            try:
                h['titles'] = [r['title'] for r in json.loads(row[0]) if isinstance(r, dict) and r.get('title')]
            except (TypeError, ValueError):
                pass
    return hidden


def apply_preferences(conn, candidates, now=None):
    """편집실 공통 순위. 현재 유효한 명시적 판단만 집계하므로 되돌리면 즉시 빠진다."""
    import hr_news
    if not candidates or 'editor_signal' not in {r[1] for r in conn.execute('PRAGMA table_info(daily_insights)')}:
        return
    cutoff = ((now or _now()) - timedelta(days=90)).isoformat(timespec='seconds')
    rows = conn.execute(
        """SELECT topic, editor_signal FROM daily_insights WHERE decision_at >= ? AND
           ((status='approved' AND editor_signal='like') OR
            (status='skipped' AND editor_signal='dislike'))""", (cutoff,))
    votes = [(hr_news.tokens(q.lower()), 1 if signal == 'like' else -1) for q, signal in rows]
    if not votes:
        return
    for item in candidates:
        tokens = hr_news.tokens(item['query'].lower() + ' ' + item['rep']['title'].lower())
        score, matches = 0, set()
        for words, vote in votes:
            shared = words & tokens
            if len(shared) >= 2 or (len(words) == 1 and words == hr_news.tokens(item['query'].lower())):
                score += vote
                matches.update(shared)
        change = max(-24, min(24, score * 8))
        item['preference'] = change
        item['matches'] = sorted(matches)[:4]
        base = item.get('final', item['metrics'].get('score', 0))
        item['editor_score'] = base + abs(base) * change / 100
    candidates.sort(key=lambda t: -t['editor_score'])


def similar_title(a, b):
    import hr_news
    x, y = (hr_news.tokens(t.lower()) for t in (a, b))
    return len(x & y) >= 3 and 2 * len(x & y) >= 0.72 * (len(x) + len(y))


def is_hidden(query, hidden, title=''):
    """검색어 어휘가 숨긴 토픽과 SIMILAR_HIDE 이상 겹치면 같은 이슈로 본다."""
    import hr_news
    toks = hr_news.tokens(query)
    for h in hidden:
        if title and any(title == old or similar_title(title, old)
                         for old in [h.get('headline'), *h.get('titles', [])] if old):
            return True
        if h.get('signal') in ('duplicate', 'dislike'):
            if h['topic'] == query:
                return True
            continue
        if h['topic'] == query or _overlap(toks, hr_news.tokens(h['topic'])) >= SIMILAR_HIDE:
            return True
    return False


# ── 수집 ───────────────────────────────────────────────────────────────────

def collect(conn, focus, days=4):
    """주제 검색어로 기사를 새로 모아 hr_news 에 쌓는다. (수집 건수, 신규, API 호출 수)."""
    import hr_news
    merged, calls = hr_news.collect(queries=focus['queries'], days=days, quiet=True)
    new, _ = hr_news.upsert(conn, list(merged.values()))
    return len(merged), new, calls


# ── 순위 ───────────────────────────────────────────────────────────────────

def closeness_pct(cos):
    """코사인 유사도 → 0~100%."""
    t = (float(cos) - CLOSE_LO) / (CLOSE_HI - CLOSE_LO)
    return round(max(0.0, min(1.0, t)) * 100.0, 0)


def factor(pct):
    return FACTOR_MIN + (1.0 - FACTOR_MIN) * (pct / 100.0)


def _closeness_list(text, clusters, encoder=None):
    """클러스터마다 (주제 문장과의 가까움 %) — 임베딩을 못 쓰면 전부 None."""
    try:
        import tender_vectors
        titles, spans = [], []
        for c in clusters:
            ts = [r['title'] for r in c['rows']][:12]
            spans.append((len(titles), len(titles) + len(ts)))
            titles.extend(ts)
        vecs = tender_vectors.encode([text] + titles, encoder=encoder)
    except Exception as e:                      # 모델 로딩 실패 등 — 순위는 기존 점수로 계속
        print(f'[주제] 가까움 계산 생략: {type(e).__name__}: {e}', flush=True)
        return [None] * len(clusters)
    q, body = vecs[0], vecs[1:]
    out = []
    for a, b in spans:
        v = body[a:b].mean(axis=0)
        n = float(np.linalg.norm(v))
        out.append(closeness_pct(float(q @ (v / n))) if n else 0.0)
    return out


def focus_rank(conn, focus, days=3, encoder=None, now=None):
    """주제 검색어로 모인 기사만으로 토픽을 만들고 '점수 × 가까움 계수' 순으로 돌려준다.
    `hr_news.rank_topics` 와 같은 모양({'cluster','metrics','query','rep'}) + closeness(%)·final."""
    import hr_news as H
    cutoff = (datetime.now(H.KST) - timedelta(days=days)).isoformat(timespec='seconds')
    wanted = set(focus['queries'])
    rows = []
    for r in conn.execute('SELECT title, source, original_link, sim_rank, queries, passages FROM hr_news '
                          'WHERE is_noise=0 AND (pub_date IS NULL OR pub_date >= ?) ORDER BY pub_date DESC',
                          (cutoff,)):
        try:
            qs = set(json.loads(r['queries'] or '[]'))
        except ValueError:
            continue
        if qs & wanted:                          # 주제 검색어로 모인 기사만 (계약서 48.4)
            rows.append(dict(r))
    clusters = H.cluster(rows)
    close = _closeness_list(focus['text'], clusters, encoder) if focus.get('text') else [None] * len(clusters)
    hidden = hidden_for_ranking(conn, now)
    out = []
    for c, pct in zip(clusters, close):
        m = H.score_cluster(c)
        q = H.topic_query(c)
        if m['excluded'] or is_hidden(q, hidden, H.representative(c)['title']):
            continue
        out.append({'cluster': c, 'metrics': m, 'query': q, 'rep': H.representative(c),
                    'closeness': pct,
                    'final': round(m['score'] * (factor(pct) if pct is not None else 1.0), 1)})
    out.sort(key=lambda x: -x['final'])
    return out, len(rows)


# ── 생성 채우기 ────────────────────────────────────────────────────────────

def _today():
    return _now().strftime('%Y-%m-%d')


def attach_closeness(conn, run_date, results):
    """저장된 시사점에 가까움(%)을 붙인다. insight.save_daily 를 건드리지 않으려고 따로 쓴다."""
    ensure_schema(conn)
    for r in results:
        if r.get('closeness') is not None:
            conn.execute('UPDATE daily_insights SET closeness=? WHERE run_date=? AND topic=?',
                         (r['closeness'], run_date, r['topic']))
    conn.commit()


def default_count(raw=None):
    """주제 설정을 쓰지 않을 때 하루에 만드는 토픽 수 — 정기 작업과 같은 값(hr_news.insight_topics, 없으면 deep_topics, 없으면 3)."""
    if raw is None:
        try:
            with open(SETTINGS_FILE, encoding='utf-8') as f:
                raw = json.load(f).get('hr_news') or {}
        except (OSError, ValueError):
            raw = {}
    return _int_in(raw.get('insight_topics') or raw.get('deep_topics'), COUNT_MIN, COUNT_MAX, 3)


def fill(conn, days=3, run_date=None, encoder=None, count=None, require_focus=True):
    """오늘 발행분이 노출 수보다 모자라면 다음 순위로 채운다. 제외된 토픽은 세지 않고, 이미 만든 토픽은 건너뛴다.
    노출 수를 늘렸을 때도 같은 길을 탄다. 돌려주는 값: {'need', 'saved', 'ok', 'blocked', 'run_date'}.

    주제 설정이 켜져 있으면 그 검색어로 모은 기사에서, 아니면 예전 자동 선정에서 다음 순위를 고른다.
    require_focus=True(기본)이면 주제 설정이 꺼진 상태에서 부르는 것을 막는다 (주제 수집 화면용).
    count 로 노출 수를 직접 줄 수 있다."""
    import insight
    focus = get_focus()
    active = is_active(focus)
    if require_focus and not active:
        raise TopicError('주제 설정이 꺼져 있거나 검색어가 없습니다.')
    insight.ensure_schema(conn)
    ensure_schema(conn)
    run_date = run_date or _today()
    have = conn.execute("SELECT topic, status FROM daily_insights WHERE run_date=?", (run_date,)).fetchall()
    alive = sum(1 for r in have if r['status'] != 'skipped')
    target = count if count else (focus['count'] if active else default_count())
    need = target - alive
    out = {'need': max(need, 0), 'saved': 0, 'ok': 0, 'blocked': 0, 'run_date': run_date}
    if need <= 0:
        return out
    results, _ = insight.generate_daily(conn, days=days, top_n=need, focus=focus if active else None,
                                        skip_topics={r['topic'] for r in have})
    saved, run_date = insight.save_daily(conn, results, run_date=run_date)
    if active:
        attach_closeness(conn, run_date, results)
    out.update(saved=saved, ok=sum(1 for r in results if r['ok']), blocked=sum(1 for r in results if not r['ok']))
    return out
