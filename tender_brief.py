# -*- coding: utf-8 -*-
"""
입찰동향 — 발송 조건 설정 + A/B/C 분류

설계 근거 (실측, 2026-09-22)
  - 하루 수집 612건 중 기업이 직접 신청 가능한 지원사업(A)은 약 5%.
    나머지 90%(B)는 발주기관이 용역업체를 찾는 입찰이라 수요기업에 무관하다.
    무작위 40건 AI 분류 후 전수 육안검토 결과 오분류 0건.
  - 키워드만으로는 A/B 를 가를 수 없다. "모집공고" 가 주택건설 감리자 모집을
    전부 끌어왔고, 키워드로 좁히면 하루 2.6건까지 줄어 발행이 불가능했다.
    분류기를 쓰면 A 가 하루 30건 확보된다.

이 모듈은 tenders 테이블과 database.py 를 건드리지 않는다.
분류 결과는 tender_classes 에 따로 쌓고 tender_id 로 조인한다.
(운영 중인 스코어링·대시보드에 영향을 주지 않기 위함)

사용:
    python tender_brief.py --preview          # 현재 프리셋으로 미리보기
    python tender_brief.py --classify         # 미분류 후보 분류
    python tender_brief.py --preset           # 프리셋 확인
"""
import argparse
import json
import sqlite3
from goods_rules import DEFAULT_RULES, load_rules
import os
import sys
import time
from datetime import datetime, timedelta, timezone

BASE = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE, 'data', 'tenders.db')
KST = timezone(timedelta(hours=9))

MODELS = ('gemini-3.5-flash', 'gemini-3.1-flash-lite', 'gemini-2.5-flash')

CLASS_LABEL = {
    'A': '기업이 직접 신청 가능한 지원사업',
    'B': '발주기관이 용역업체를 찾는 입찰',
    'C': '행정공시·취소·기타',
}

# ── 구분 ─────────────────────────────────────────────────────────
# tenders.status 로 나눈다. 실측 분포(최근 30일):
#   사전규격 4,901(나라장터 사전규격) / 등록공고 7,550·일반 2,700·재공고 311
#   변경공고 456 / 기술지원 159·창업지원 52(중소벤처24)
# '지원사업' 은 status 만으로는 중소벤처24 밖을 놓친다. 서울시·테크노파크의
# 'status=일반' 중에도 기업 신청형 지원사업이 섞여 있어, A/B/C 분류기가
# A 로 판정한 것도 지원사업으로 올린다.
SECTION_KEY = ('pre', 'normal', 'support')
SECTION_LABEL = {
    'pre':     '사전규격',
    'normal':  '일반공고',
    'support': '지원사업',
}
STATUS_PRE = {'사전규격'}
STATUS_SUPPORT = {'기술지원', '창업지원'}
STATUS_NORMAL = {'등록공고', '일반', '재공고', '변경공고', '접수중'}
STATUS_DROP = {'취소공고', '결과공고', '마감'}   # 어느 구분에도 넣지 않는다


def section_of(status, cls=None):
    """공고 하나의 구분. 어디에도 속하지 않으면 None."""
    st = (status or '').strip()
    if st in STATUS_DROP:
        return None
    if st in STATUS_PRE:
        return 'pre'
    if st in STATUS_SUPPORT:
        return 'support'
    if st in STATUS_NORMAL:
        # 분류기가 '기업이 직접 신청 가능한 지원사업' 으로 본 것은 지원사업으로
        return 'support' if cls == 'A' else 'normal'
    return None


def _within(created_at, days):
    """created_at 이 최근 days 일 안인가. 'YYYY-MM-DD HH:MM:SS.ffffff' 문자열이라
    앞 10자 비교로 충분하다 — 파싱 비용 없이 후보 전체를 거른다."""
    if not created_at:
        return True
    cutoff = (datetime.now(KST) - timedelta(days=int(days))).strftime('%Y-%m-%d')
    return str(created_at)[:10] >= cutoff


DEFAULT_PRESET = {
    'name': '기본',
    'include_keywords': ['일자리', '채용', '직무', '역량', '교육', '훈련',
                         '컨설팅', '인재', '진로', '소상공인', '디지털', 'AI'],
    'exclude_keywords': ['건설', '감리', '폐기물', '안전점검', '철거',
                         '상수도', '하수', '도로', '토목', '조경', '측량',
                         '준공', '포장', '전기공사'],
    'classes': [],             # 포함할 분류. 빈 배열이면 분류를 거르지 않는다
    'min_price': None,
    'max_price': None,
    'days_ahead': 30,          # 마감이 N일 이내인 것만
    'limit': 25,               # 전체 상한 (구분별 합계의 보호선)

    # ── 적합도 점수 (공고검색기 scoring.py 를 그대로 쓴다) ──────────
    'section_limits': {'pre': 10, 'normal': 10, 'support': 5},
    # 구분별 조회 기간(일). 지원사업은 모집 기간이 길어 같은 건이 2주 가까이
    # 열려 있는 반면, 입찰 공고는 짧게 뜨고 닫힌다. 한 기간으로 묶으면
    # 지원사업 후보가 모자라거나(짧게 잡을 때) 공고가 식은 것까지 실린다(길게 잡을 때).
    'section_days': {'pre': 7, 'normal': 7, 'support': 14},
    'core_keywords': [],       # 2배 가중. 비우면 scoring 기본값(AI·인공지능)
    'type_weights': {},        # 사업유형별 점수 45/35/25/15/0
    'use_embedding': True,     # 예전 설정 — 3부부터 쓰지 않는다 (저장된 프리셋과의 호환용으로 키만 남김)
    'min_score': 0,            # 이 점수 미만은 싣지 않는다
}


# ════════════════════════════════════════════════════════════ 저장소

SCHEMA = """
CREATE TABLE IF NOT EXISTS tender_classes (
    tender_id   INTEGER PRIMARY KEY,
    class       TEXT NOT NULL,          -- A / B / C
    hr_related  INTEGER NOT NULL DEFAULT 0,
    model       TEXT,
    created_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_tc_class ON tender_classes(class);

CREATE TABLE IF NOT EXISTS brief_presets (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT NOT NULL,
    config      TEXT NOT NULL,
    is_active   INTEGER NOT NULL DEFAULT 0,
    updated_by  TEXT,
    updated_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS brief_preset_history (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    preset_id   INTEGER NOT NULL,
    config      TEXT NOT NULL,
    changed_by  TEXT,
    changed_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_bph_preset ON brief_preset_history(preset_id, id DESC);
"""


def connect():
    import hr_news
    conn = hr_news.connect()          # WAL·row_factory 설정 재사용
    conn.executescript(SCHEMA)
    conn.commit()
    return conn


def ensure_schema(conn):
    conn.executescript(SCHEMA)
    conn.commit()


# ════════════════════════════════════════════════════════════ 프리셋

def get_preset(conn):
    ensure_schema(conn)
    row = conn.execute(
        'SELECT * FROM brief_presets WHERE is_active=1 ORDER BY id LIMIT 1'
    ).fetchone()
    if row is None:
        now = datetime.now(KST).isoformat(timespec='seconds')
        conn.execute(
            'INSERT INTO brief_presets (name, config, is_active, updated_at) '
            'VALUES (?,?,1,?)',
            (DEFAULT_PRESET['name'],
             json.dumps(DEFAULT_PRESET, ensure_ascii=False), now))
        conn.commit()
        row = conn.execute(
            'SELECT * FROM brief_presets WHERE is_active=1 LIMIT 1').fetchone()
    cfg = json.loads(row['config'])
    return {'id': row['id'], 'name': row['name'],
            'updated_by': row['updated_by'], 'updated_at': row['updated_at'],
            **{**DEFAULT_PRESET, **cfg}}


def save_preset(conn, config, changed_by=None):
    """프리셋 저장 + 변경 이력 기록 (누가 언제 무엇을 바꿨는지)"""
    ensure_schema(conn)
    cur = get_preset(conn)
    merged = {**DEFAULT_PRESET, **{k: v for k, v in config.items()
                                   if k in DEFAULT_PRESET}}
    now = datetime.now(KST).isoformat(timespec='seconds')
    conn.execute(
        'INSERT INTO brief_preset_history (preset_id, config, changed_by, changed_at) '
        'VALUES (?,?,?,?)',
        (cur['id'], json.dumps(merged, ensure_ascii=False), changed_by, now))
    conn.execute(
        'UPDATE brief_presets SET config=?, updated_by=?, updated_at=? WHERE id=?',
        (json.dumps(merged, ensure_ascii=False), changed_by, now, cur['id']))
    conn.commit()
    invalidate_snapshot(conn)      # 조건이 바뀌었으므로 저장해 둔 메일용 목록을 버린다
    return get_preset(conn)


def preset_history(conn, limit=20):
    ensure_schema(conn)
    rows = conn.execute(
        'SELECT * FROM brief_preset_history ORDER BY id DESC LIMIT ?',
        (limit,)).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d['config'] = json.loads(d['config'])
        out.append(d)
    return out


# ════════════════════════════════════════════════════════════ 후보 조회

def _where(preset, days):
    """키워드·금액·마감 조건을 SQL 로 변환. (절, 파라미터) 반환."""
    cond = ["date(created_at) >= date('now', ?)"]
    params = [f'-{int(days)} day']

    inc = [k.strip() for k in (preset.get('include_keywords') or []) if k.strip()]
    if inc:
        cond.append('(' + ' OR '.join(['title LIKE ?'] * len(inc)) + ')')
        params += [f'%{k}%' for k in inc]

    exc = [k.strip() for k in (preset.get('exclude_keywords') or []) if k.strip()]
    for k in exc:
        cond.append('title NOT LIKE ?')
        params.append(f'%{k}%')

    if preset.get('min_price'):
        cond.append('(estimated_price IS NULL OR estimated_price >= ?)')
        params.append(int(preset['min_price']))
    if preset.get('max_price'):
        cond.append('(estimated_price IS NULL OR estimated_price <= ?)')
        params.append(int(preset['max_price']))

    if preset.get('days_ahead'):
        cond.append("(deadline_date IS NULL OR date(deadline_date) "
                    "BETWEEN date('now') AND date('now', ?))")
        params.append(f"+{int(preset['days_ahead'])} day")

    return ' AND '.join(cond), params


def candidates(conn, preset, days=3, limit=1500):
    """분류 이전의 키워드 통과 후보.

    금액 내림차순으로 자르지 않는다. 적합도 점수로 뽑을 것이므로 금액으로
    먼저 자르면 점수 높은 소액 공고가 후보에 들지도 못한다.
    status·announced_date 는 구분 판정과 점수 계산에 쓴다.
    """
    where, params = _where(preset, days)
    rules = load_rules(conn=conn, newsletter=True)
    conn.create_function('brief_goods', 3, rules.reason, deterministic=True)
    return conn.execute(
        f"""SELECT id, title, agency, demand_agency, source_site, status,
                   estimated_price, announced_date, deadline_date, url,
                   created_at
            FROM tenders
            WHERE {where} AND is_duplicate = 0 AND brief_goods(title, agency, demand_agency) IS NULL
            ORDER BY id DESC
            LIMIT ?""", params + [limit]).fetchall()


# ════════════════════════════════════════════════════════════ 적합도 점수

class _Row:
    """scoring.py 는 SQLAlchemy Tender 객체를 받는다. sqlite3.Row 를 그 모양으로 감싼다.

    별도 점수 로직을 새로 만들지 않는 이유는, 공고검색기에서 이미 쓰이며
    튜닝된 규칙(키워드 밀도·경계 가중치·핵심어 2배·사업유형)과 100점 눈금
    (relevance.py, 제품 계약서 3부)을 뉴스레터에서도 똑같이 적용해야 두 화면의
    순위가 어긋나지 않기 때문이다.
    """
    __slots__ = ('id', 'title', 'agency', 'demand_agency', 'status',
                 'estimated_price', 'announced_date')

    def __init__(self, r):
        self.id = r['id']
        self.title = r['title']
        self.agency = r['agency']
        self.demand_agency = r['demand_agency']
        self.status = r['status']
        self.estimated_price = r['estimated_price']
        self.announced_date = r['announced_date']


def scoring_config(conn, preset):
    """최초 회사 공용 편집실의 점수 설정. 같은 회사의 1번 회원만 상속 원본이 된다.

    뉴스레터는 전원 동일 1종이므로 수신자별 개인화는 없다. 대신 '대상 업체가
    관심 있을 사업' 의 기준을 관리자가 공고검색기에서 이미 튜닝해 두었으므로
    그것을 출발점으로 쓴다. 프리셋에 값이 있으면 그쪽이 이긴다.
    """
    base = {'core_keywords': [], 'type_weights': {}}
    try:
        from access import sharing_scope
        row = None
        if sharing_scope(1, conn=conn).legacy_owner:
            row = conn.execute(
                'SELECT type_weights, core_keywords FROM user_preferences WHERE user_id=1').fetchone()
        if row:
            base['core_keywords'] = json.loads(row['core_keywords'] or '[]')
            base['type_weights'] = json.loads(row['type_weights'] or '{}')
    except Exception as e:
        print(f'[입찰동향] 공고검색기 설정 상속 실패 — 기본값 사용: {e}')
    return {
        'include_keywords': preset.get('include_keywords') or [],
        'core_keywords': preset.get('core_keywords') or base['core_keywords'],
        'type_weights': preset.get('type_weights') or base['type_weights'],
    }


def score_rows(rows, cfg, use_embedding=True):
    """후보 전체에 적합도 점수를 매긴다. {id: (점수, 사업유형)} 반환.

    공고검색기와 같은 100점 눈금이다: (키워드 + 유형)을 100점으로 환산한다. 발주처는 점수에 들어가지 않는다.
    사례 점수는 섞지 않는다 — 뉴스레터는 수신자별 담은 공고가 없다.
    use_embedding 은 예전 프리셋과의 호환용으로 받기만 한다 (3부부터 임베딩 혼합을 쓰지 않는다).
    """
    import relevance
    import scoring
    objs = [_Row(r) for r in rows]
    kws = cfg['include_keywords']
    rules = cfg.get('goods_rules', DEFAULT_RULES)
    if not kws:
        return {o.id: (0.0, scoring.business_type(o, rules)[0]) for o in objs}

    tmax = relevance.type_max(cfg['type_weights'])
    out = {}
    for o in objs:
        _, type_name, kw, ty, _ = scoring._score_and_type(
            o, kws, cfg['type_weights'], None, cfg['core_keywords'], rules=rules)
        if type_name == '결과공고' or (kw == 0 and ty == 0):
            out[o.id] = (0.0, type_name)
            continue
        out[o.id] = (relevance.combine(relevance.base_score(kw, ty, tmax), None), type_name)
    return out


# ════════════════════════════════════════════════════════════ A/B/C 분류

PROMPT = """너는 HR·인재양성 전문기업의 뉴스레터 편집자다.
우리는 일반 기업의 CEO·인사담당자에게 뉴스레터를 보낸다.

아래 공공 공고 목록을 3가지로 분류하라.

A = 기업이 직접 수혜자로 신청·참여할 수 있는 지원사업
    (바우처, 컨설팅 지원, 인력양성 참여기업 모집, 보조금, 판로지원,
     교육훈련 참여기업 모집 등)
B = 발주기관이 용역업체를 찾는 입찰
    (감리, 설계, 유지보수, 연구용역, 운영대행, 폐기물처리, 시설공사 등.
     수주하려면 전문 수행사여야 하는 것)
C = 둘 다 아님
    (행정공시, 인사발령, 포상, 부동산, 취소공고, 기부금품 모집 등)

각 항목에 hr_related 도 판정하라.
채용·교육·훈련·인사·노무·일자리와 직접 관련되면 true.

JSON만: {{"items":[{{"n":1,"class":"A","hr_related":true}}]}}

목록:
{data}
"""


def _api_key():
    with open(os.path.join(BASE, 'data', 'settings.json'), encoding='utf-8') as f:
        k = json.load(f).get('gemini_api_key')
    if not k:
        raise RuntimeError('settings.json 에 gemini_api_key 가 없습니다.')
    return k


def _call(prompt, api_key=None):
    # 설정 ai_engine 이 'local' 이면 사내 Local LLM 으로 보낸다 (Gemini 로 넘어가지 않는다)
    import llm_local
    if llm_local.is_local():
        try:
            return llm_local.chat_json(prompt)
        except llm_local.LocalLLMError as e:
            print(f'  [분류] Local LLM 실패 — {str(e)[:80]}')
            return None, None
    from google import genai
    from google.genai import types
    client = genai.Client(api_key=api_key or _api_key(),
                          http_options=types.HttpOptions(timeout=120_000))
    last = ''
    for rnd in range(2):
        for model in MODELS:
            try:
                r = client.models.generate_content(
                    model=model, contents=prompt,
                    config=types.GenerateContentConfig(
                        response_mime_type='application/json'))
                return json.loads(r.text), model
            except Exception as e:
                last = f'{model}: {str(e)[:80]}'
                time.sleep(2)
        time.sleep(10)
    print(f'  [분류] 전 모델 실패 — {last}')
    return None, None


def _class_items(out):
    """AI 응답에서 분류 항목(dict)들을 꺼낸다.

    프롬프트는 {"items": [...]} 를 요구하지만 모델이 목록만 돌려줄 때가 있다
    (2026-11-25 운영: 'list' object has no attribute 'get' 로 그날 분류와 메일용 저장이 통째로 멈췄다).
    어떤 모양이 와도 예외를 내지 않고, 쓸 수 있는 항목만 돌려준다.
    """
    items = out.get('items') if isinstance(out, dict) else out
    if not isinstance(items, list):
        return []
    return [it for it in items if isinstance(it, dict)]


def classify(conn, rows, batch=40, api_key=None, quiet=False):
    """
    미분류 공고를 배치로 분류해 tender_classes 에 저장.

    실측: 40건 배치가 24.4초, 입력 1,688 / 출력 923 토큰.
    배치를 키우면 정확도가 떨어질 수 있어 40건을 유지한다.
    """
    ensure_schema(conn)
    done = {r['tender_id'] for r in conn.execute(
        'SELECT tender_id FROM tender_classes')}
    todo = [r for r in rows if r['id'] not in done]
    if not todo:
        return 0, 0

    now = datetime.now(KST).isoformat(timespec='seconds')
    saved, calls = 0, 0
    for i in range(0, len(todo), batch):
        chunk = todo[i:i + batch]
        lines = [f"{j}. [{r['demand_agency'] or r['agency'] or r['source_site']}] "
                 f"{(r['title'] or '')[:95]}"
                 for j, r in enumerate(chunk, 1)]
        out, model = _call(PROMPT.format(data='\n'.join(lines)), api_key)
        calls += 1
        if not out:
            continue
        for it in _class_items(out):
            n = it.get('n')
            cls = str(it.get('class') or '').upper()[:1]
            if type(n) is not int or not (1 <= n <= len(chunk)) or cls not in ('A', 'B', 'C'):
                continue
            conn.execute(
                'INSERT OR REPLACE INTO tender_classes '
                '(tender_id, class, hr_related, model, created_at) VALUES (?,?,?,?,?)',
                (chunk[n - 1]['id'], cls, int(bool(it.get('hr_related'))),
                 model, now))
            saved += 1
        conn.commit()
        if not quiet:
            print(f'  배치 {i // batch + 1}: {len(chunk)}건 → 저장 {saved} ({model})')
        time.sleep(0.5)
    invalidate_snapshot(conn)      # 분류가 바뀌었으므로 저장해 둔 메일용 목록을 버린다
    return saved, calls


# ════════════════════════════════════════════════════════════ 미리보기

def preview(conn, preset=None, days=3, classify_missing=False, api_key=None, full=False):
    """
    조건 → 구분별 건수·목록.

    선별 순서
      1. 키워드·금액·마감 조건 (SQL)
      2. 구분 판정 — 사전규격 / 일반공고 / 지원사업 (section_of)
      3. 적합도 점수 (공고검색기와 동일한 scoring.py)
      4. 구분별로 점수 내림차순 상위 N

    '지금 몇 건이 걸리는지' 를 바로 보여주는 것이 이 화면의 핵심이므로
    분류는 기본적으로 이미 저장된 것만 쓴다(빠른 응답).
    classify_missing=True 면 미분류분을 그 자리에서 분류한다(느림).
    full=True 면 구분마다 조건에 맞는 전체 목록(all)도 함께 돌려준다 — 메일의 '외 N건' 을 눌렀을 때 보여 줄 것.
    """
    preset = preset or get_preset(conn)
    ensure_schema(conn)

    # 조회는 가장 긴 구분 기간으로 한 번만 한다. 구분마다 SQL 을 날리면
    # 같은 공고를 세 번 읽고 점수도 세 번 매기게 된다.
    sec_days = {**DEFAULT_PRESET['section_days'],
                **(preset.get('section_days') or {})}
    span = max(list(sec_days.values()) + [int(days or 0)])
    rows = candidates(conn, preset, days=span)

    if classify_missing and rows:
        # 사전규격·중소벤처24 는 status 만으로 구분이 끝난다. 분류가 필요한 것은
        # '등록공고/일반/재공고/변경공고' 뿐이다 — 이 중 A(기업이 직접 신청) 를
        # 지원사업으로 올려야 하므로. 전수를 돌리면 API 호출이 두 배가 된다.
        need = [r for r in rows if (r['status'] or '').strip() in STATUS_NORMAL]
        if need:
            classify(conn, need, api_key=api_key, quiet=True)

    cls_map = {}
    if rows:
        ids = [r['id'] for r in rows]
        q = ','.join('?' * len(ids))
        for c in conn.execute(
                f'SELECT tender_id, class, hr_related FROM tender_classes '
                f'WHERE tender_id IN ({q})', ids):
            cls_map[c['tender_id']] = (c['class'], c['hr_related'])

    cfg = scoring_config(conn, preset)
    cfg['goods_rules'] = load_rules(conn=conn, newsletter=True)
    scores = score_rows(rows, cfg, preset.get('use_embedding', True))

    wanted = set(preset.get('classes') or [])
    min_score = float(preset.get('min_score') or 0)

    buckets = {k: [] for k in SECTION_KEY}
    counts = {'A': 0, 'B': 0, 'C': 0, '미분류': 0}
    dropped = {'구분없음': 0, '기간초과': 0, '분류제외': 0, '점수미달': 0}

    for r in rows:
        cls, hr = cls_map.get(r['id'], (None, 0))
        counts['미분류' if cls is None else cls] += 1

        sec = section_of(r['status'], cls)
        if sec is None:
            dropped['구분없음'] += 1
            continue
        if not _within(r['created_at'], sec_days.get(sec, span)):
            dropped['기간초과'] += 1
            continue
        # 분류 필터는 분류를 거치는 공고(등록공고·일반·재공고·변경공고·접수중)에만 적용한다.
        # 사전규격과 중소벤처24 지원사업은 status 만으로 구분이 끝나 분류가 없는데(위 classify_missing),
        # 여기에 적용하면 '분류 없음' 이 전부 제외돼 사전규격이 한 건도 안 나온다 (2026-12-03 운영).
        if wanted and cls not in wanted and (r['status'] or '').strip() in STATUS_NORMAL:
            dropped['분류제외'] += 1
            continue

        score, type_name = scores.get(r['id'], (0.0, '기타'))
        if score < min_score:
            dropped['점수미달'] += 1
            continue

        p = r['estimated_price']
        buckets[sec].append({
            'id': r['id'],
            'title': r['title'],
            'agency': r['demand_agency'] or r['agency'] or r['source_site'],
            'price': round(p / 1e8, 1) if p and p > 0 else None,
            'deadline': (r['deadline_date'] or '')[:10],
            'url': r['url'],
            'class': cls,
            'hr_related': bool(hr),
            'status': r['status'],
            'section': sec,
            'score': score,
            'type': type_name,
        })

    # 구분별 점수 내림차순 → 동점이면 금액 큰 순
    limits = {**DEFAULT_PRESET['section_limits'],
              **(preset.get('section_limits') or {})}
    sections, selected = [], []
    for k in SECTION_KEY:
        buckets[k].sort(key=lambda x: (-x['score'], -(x['price'] or 0)))
        take = buckets[k][:int(limits.get(k, 0))]
        selected += take
        sections.append({
            'key': k,
            'label': SECTION_LABEL[k],
            'limit': int(limits.get(k, 0)),
            'days': int(sec_days.get(k, span)),
            'available': len(buckets[k]),
            'items': take,
        })
        if full:
            sections[-1]['all'] = buckets[k]

    total_raw = conn.execute(
        "SELECT COUNT(*) FROM tenders WHERE date(created_at) >= date('now', ?)",
        (f'-{span} day',)).fetchone()[0]

    return {
        'days': span,
        'section_days': sec_days,
        'total_collected': total_raw,
        'passed_keywords': len(rows),
        'class_counts': counts,
        'dropped': dropped,
        'scored': len(scores),
        'embedding_used': False,      # 3부부터 임베딩 혼합을 쓰지 않는다 (화면 호환용으로 키만 남김)
        'keywords_used': cfg['include_keywords'],
        'core_keywords_used': cfg['core_keywords'],
        'sections': sections,
        'selected': len(selected),
        'items': selected,                      # 구분 순서대로 평탄화
        'items_all': sum(len(buckets[k]) for k in SECTION_KEY),
        'limit': sum(int(limits.get(k, 0)) for k in SECTION_KEY),
    }


def build_section(conn, preset=None, days=3):
    """뉴스레터용 데이터 — 미리보기와 같은 조건, 메일에 실을 형태로"""
    pv = preview(conn, preset, days=days, full=True)
    return {'count': pv['items_all'],
            'items': pv['items'],
            'sections': pv['sections']}


# ════════════════════════════════════════════════════════════ 저장본
#
# build_section 은 후보 수백 건의 제목을 임베딩 모델로 다시 인코딩한다(약 6초).
# 발송 화면은 한 번 열 때 점검 API 와 미리보기가 각각 이것을 불러 12초가 걸렸고,
# 테스트 발송·정식 발송 때도 매번 다시 계산했다. 그래서 '미리보기에서 본 목록'과
# '실제로 나간 목록'이 같다는 보장이 없었다.
# 하루치 결과를 저장해 두고 같은 것을 돌려준다. 다음 경우에만 다시 계산한다.
#   - 저장본이 없다 / 날짜가 바뀌었다
#   - 저장한 뒤에 크롤이 끝났다 (새 공고가 들어왔다)
#   - 조건(프리셋)을 저장했거나 A/B/C 분류를 돌렸다 → invalidate_snapshot
#   - 화면에서 [다시 계산] 을 눌렀다 → force=True

SNAPSHOT_SCHEMA = """
CREATE TABLE IF NOT EXISTS brief_snapshots (
    snap_date  TEXT PRIMARY KEY,     -- YYYY-MM-DD (KST)
    payload    TEXT NOT NULL,        -- build_section 결과 JSON
    created_at TEXT NOT NULL
);
"""


# ── 보낸 날의 전체 목록 보관 ─────────────────────────────────────────────────
# 메일에는 구분마다 상위 몇 건만 싣고 "외 N건"이라고 적는다. 그 N건을 보고 싶을 때 여는 페이지가
# 보여 줄 목록을, 메일을 보낸 날 그대로 보관한다. 자료가 쌓이지 않게 ARCHIVE_DAYS 일만 둔다.

ARCHIVE_DAYS = 7
ARCHIVE_SCHEMA = """
CREATE TABLE IF NOT EXISTS brief_archives (
    run_date   TEXT PRIMARY KEY,     -- 발행일 YYYY-MM-DD
    kind       TEXT NOT NULL,        -- real(정식 발송) / test / preview
    payload    TEXT NOT NULL,        -- {"sections": [{"key", "label", "items": [전체 목록]}]}
    created_at TEXT NOT NULL
);
"""
_ARCHIVE_FIELDS = ('title', 'agency', 'price', 'deadline', 'url', 'score', 'type')


def archive_brief(conn, run_date, tb, kind='real', now=None):
    """발행일의 구분별 전체 목록을 보관한다.

    정식 발송(real) 때의 목록이 그날의 목록이다 — 한 번 보관되면 뒤의 미리보기·테스트·재발송이 바꾸지 못한다.
    정식 발송 전에는 미리보기·테스트가 서로 덮어쓴다. 저장할 때마다 ARCHIVE_DAYS 일이 지난 것을 지운다.
    """
    if not tb or not run_date:
        return False
    conn.executescript(ARCHIVE_SCHEMA)
    now = now or datetime.now(KST)
    row = conn.execute('SELECT kind FROM brief_archives WHERE run_date=?', (run_date,)).fetchone()
    if row is not None and row[0] == 'real':
        saved = False
    else:
        sections = [{'key': s.get('key'), 'label': s.get('label'),
                     'items': [{k: it.get(k) for k in _ARCHIVE_FIELDS} for it in (s.get('all') or s.get('items') or [])]}
                    for s in (tb.get('sections') or [])]
        conn.execute(
            """INSERT INTO brief_archives (run_date, kind, payload, created_at) VALUES (?,?,?,?)
               ON CONFLICT(run_date) DO UPDATE SET kind=excluded.kind, payload=excluded.payload, created_at=excluded.created_at""",
            (run_date, kind, json.dumps({'sections': sections}, ensure_ascii=False), now.isoformat(timespec='seconds')))
        saved = True
    conn.execute('DELETE FROM brief_archives WHERE created_at < ?',
                 ((now - timedelta(days=ARCHIVE_DAYS)).isoformat(timespec='seconds'),))
    conn.commit()
    return saved


def archived_brief(conn, run_date, now=None):
    """보관해 둔 그날의 전체 목록. 없거나 ARCHIVE_DAYS 일이 지났으면 None."""
    conn.executescript(ARCHIVE_SCHEMA)
    now = now or datetime.now(KST)
    row = conn.execute('SELECT kind, payload, created_at FROM brief_archives WHERE run_date=?', (run_date,)).fetchone()
    if row is None or row[2] < (now - timedelta(days=ARCHIVE_DAYS)).isoformat(timespec='seconds'):
        return None
    d = json.loads(row[1])
    d.update(run_date=run_date, kind=row[0], created_at=row[2])
    return d


def _last_crawl_done(conn):
    """가장 최근에 끝난 크롤 시각 'YYYY-MM-DD HH:MM:SS' (없으면 빈 문자열)"""
    try:
        r = conn.execute(
            "SELECT MAX(completed_at) FROM crawl_logs WHERE status IN ('completed','partial')"
        ).fetchone()
        return (r[0] or '')[:19]
    except sqlite3.Error:
        return ''


def invalidate_snapshot(conn):
    """저장본을 버린다. 조건이나 분류가 바뀌면 이전 결과는 더 이상 맞지 않는다."""
    conn.executescript(SNAPSHOT_SCHEMA)
    conn.execute('DELETE FROM brief_snapshots')
    conn.commit()


def build_section_cached(conn, force=False):
    """build_section 의 저장본. 반환값에 computed_at(계산 시각)·cached 가 붙는다."""
    conn.executescript(SNAPSHOT_SCHEMA)
    now = datetime.now(KST)
    today = now.strftime('%Y-%m-%d')
    # 설정 변경 직전 시작한 예약 작업이 뒤늦게 기록해도 이전 판정은 다시 쓰지 않는다.
    rules = load_rules(conn=conn, newsletter=True)
    rule_key = [list(rules.words), list(rules.exceptions)]
    if not force:
        row = conn.execute(
            'SELECT payload, created_at FROM brief_snapshots WHERE snap_date=?',
            (today,)).fetchone()
        if row and row[1][:19].replace('T', ' ') >= _last_crawl_done(conn):
            d = json.loads(row[0])
            if d.pop('_goods_rules', None) == rule_key:
                d['computed_at'] = row[1]
                d['cached'] = True
                return d

    tb = build_section(conn)
    created = now.isoformat(timespec='seconds')
    out = {**tb, 'computed_at': created, 'cached': False}

    # (3부부터 점수에 임베딩을 쓰지 않는다 — 모델 로딩 여부와 상관없이 순위가 같으므로 늘 저장한다.)

    conn.execute(
        """INSERT INTO brief_snapshots (snap_date, payload, created_at)
           VALUES (?,?,?)
           ON CONFLICT(snap_date) DO UPDATE SET
             payload=excluded.payload, created_at=excluded.created_at""",
        (today, json.dumps(dict(tb, _goods_rules=rule_key), ensure_ascii=False, default=str), created))
    conn.execute('DELETE FROM brief_snapshots WHERE snap_date < ?', (today,))
    conn.commit()
    return out


# ════════════════════════════════════════════════════════════ CLI

def main():
    ap = argparse.ArgumentParser(description='입찰동향 조건 설정기')
    ap.add_argument('--preview', action='store_true')
    ap.add_argument('--classify', action='store_true', help='미분류 후보 분류')
    ap.add_argument('--preset', action='store_true')
    ap.add_argument('--days', type=int, default=3)
    args = ap.parse_args()

    conn = connect()
    try:
        if args.preset:
            p = get_preset(conn)
            print(json.dumps(p, ensure_ascii=False, indent=2))
            return
        if args.classify:
            p = get_preset(conn)
            rows = candidates(conn, p, days=args.days)
            print(f'후보 {len(rows)}건 — 미분류분 분류 시작')
            saved, calls = classify(conn, rows)
            print(f'분류 저장 {saved}건 / API {calls}회')
            return

        pv = preview(conn, days=args.days)
        print('=' * 70)
        print(f"최근 {pv['days']}일 수집 {pv['total_collected']:,}건")
        print(f"  → 키워드 통과 {pv['passed_keywords']}건")
        print(f"  → 분류 {pv['class_counts']}")
        print(f"  → 조건 부합 {pv['items_all']}건 (메일 게재 상위 {pv['limit']}건)")
        print('=' * 70)
        for i, it in enumerate(pv['items'], 1):
            price = f"{it['price']}억" if it['price'] else '미공개'
            hr = ' [HR]' if it['hr_related'] else ''
            print(f"{i:2d}. [{it['class'] or '?'}]{hr} {it['title'][:62]}")
            print(f"     {it['agency'][:28]} · {price} · 마감 {it['deadline'] or '미정'}")
    finally:
        conn.close()


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    main()
