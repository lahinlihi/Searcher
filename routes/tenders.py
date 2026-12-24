from collections import namedtuple

from flask import Blueprint, request, jsonify, g, current_app
from access import sharing_scope
from database import db, User, Tender, CrawlLog, TenderMemo, DismissedTender, Filter, RecommendationOverride
from recommendation_feedback import split_recommendations
from decorators import legacy_staff_required, login_required, admin_required, trends_required
from scoring import (load_user_prefs, load_interest_keywords, _BUSINESS_TYPE_CATEGORIES,
                     business_type, keyword_matches, keyword_pattern)
from goods_rules import DEFAULT_RULES
from relevance import Scorer
from notice_kinds import NOTICE_KINDS, classify_notice, filter_by_kind
from deduplication import current_notices, inactive_notices, unique_cross_posts, incubator_partners
from sqlalchemy import func as sql_func
from config import Config
from datetime import datetime, timedelta
import json
import re
import threading

bp = Blueprint('tenders', __name__)
UNCLASSIFIED = '유형 미분류'
BUSINESS_TYPES = tuple(name for name, _, _ in _BUSINESS_TYPE_CATEGORIES) + (UNCLASSIFIED,)


@bp.app_context_processor
def notice_kind_context():
    return {'notice_kinds': NOTICE_KINDS, 'classify_notice': classify_notice,
            'business_types': BUSINESS_TYPES}


@bp.route('/api/trends')
@trends_required
def api_trends():
    """비교에 쓸 관심공고는 로그인한 본인의 목록으로 제한한다."""
    from market.trends import build_trends, TrendInputError
    args = request.args
    days, common = args.get('days', '7'), args.get('common', '0')
    hidden = args.get('show_hidden', '0')
    topics = args.get('topics', '1')
    matched = args.get('matched', '0')
    if days not in ('7', '30') or any(v not in ('0', '1') for v in (common, hidden, topics, matched)):
        return jsonify(error='조회 조건을 확인하세요.'), 400
    if 'days' in args and ('start' in args or 'end' in args):
        return jsonify(error='기간 단축 버튼과 직접 지정 중 하나를 선택하세요.'), 400
    try:
        response = jsonify(build_trends(
            g.user.id, days=int(days), common_only=common == '1',
            start=args.get('start'), end=args.get('end'), scope=args.get('scope', 'all'),
            field=args.get('field', ''), middle=args.get('middle', ''), detail=args.get('detail', ''),
            mode=args.get('mode', 'rising'), show_hidden=hidden == '1',
            include_topics=topics == '1', matched=matched == '1',
        ))
    except TrendInputError as exc:
        return jsonify(error=str(exc)), 400
    response.headers['Cache-Control'] = 'private, no-store'
    return response


@bp.put('/api/trends/preferences')
@trends_required
def api_trend_preferences():
    from market.visibility import save_visibility
    try:
        response = jsonify(save_visibility(g.user.id, request.get_json(silent=True)))
    except ValueError as exc:
        return jsonify(error=str(exc)), 400
    response.headers['Cache-Control'] = 'private, no-store'
    return response


@bp.put('/api/trends/hidden-topics')
@trends_required
def api_hidden_trend_topic():
    from market.visibility import set_topic_hidden
    try:
        response = jsonify(set_topic_hidden(g.user.id, request.get_json(silent=True)))
    except ValueError as exc:
        return jsonify(error=str(exc)), 400
    response.headers['Cache-Control'] = 'private, no-store'
    return response


# 제목 키워드 매칭 시 무시할 구두점/공백 문자
# "AI·빅데이터"(가운뎃점) vs "AI 빅데이터"(공백) vs "AI빅데이터"(붙여쓰기)처럼
# 표기만 다르고 의미는 같은 경우가 실제 공고 제목에 흔한데, 기존에는 완전
# 문자열 부분일치(LIKE)만 써서 표기가 조금만 달라도 검색이 실패했다.
# (실제 사례: "2026년도 AI·빅데이터 기반 소상공인 매출 증대 프로젝트 운영 용역"을
#  "AI 빅데이터"나 "매출증대"로 검색하면 안 나오던 문제)
_TITLE_SEARCH_STRIP_CHARS = [' ', '·', '/', '-', '~', '(', ')', '[', ']']


def _normalized_title():
    title = Tender.title
    for ch in _TITLE_SEARCH_STRIP_CHARS:
        title = sql_func.replace(title, ch, '')
    return title


def _title_contains(keyword, normalized=None):
    """제목과 검색어 양쪽에서 공백·가운뎃점 등 구두점을 제거한 뒤 부분일치 비교하는
    SQLAlchemy 필터 조건을 반환한다."""
    title = _normalized_title() if normalized is None else normalized
    for ch in _TITLE_SEARCH_STRIP_CHARS:
        keyword = keyword.replace(ch, '')
    return title.contains(keyword)


@bp.route('/api/tender/<int:tender_id>/related')
@login_required
def api_tender_related(tender_id):
    """
    연관 공고 검색.
    우선순위:
      1) 사업번호(business_number) 기반 — G2B 사전규격↔입찰공고 정확 연계
      2) 채널 + 수요기관 + 제목 핵심어 기반 (폴백)
    """
    import re as _re2

    tender = Tender.query.get_or_404(tender_id)

    # ── 1. 채널 패밀리 결정 ──────────────────────────────────────
    if tender.source_site and tender.source_site.startswith('나라장터'):
        site_filter = Tender.source_site.like('나라장터%')
    else:
        site_filter = Tender.source_site == tender.source_site

    # ── 2-A. 사업번호 기반 검색 (G2B 우선) ──────────────────────
    biz_results = []
    if tender.business_number:
        biz_results = Tender.query.filter(
            Tender.id != tender_id,
            Tender.business_number == tender.business_number,
            site_filter,
        ).order_by(
            db.case((Tender.status != tender.status, 0), else_=1),
            Tender.announced_date.desc()
        ).limit(8).all()

    # ── 2-B. 폴백: 수요기관 + 제목 핵심어 ──────────────────────
    title_results = []
    if not biz_results:
        search_agency = tender.demand_agency or tender.agency
        agency_filter = db.or_(
            Tender.demand_agency == search_agency,
            db.and_(Tender.demand_agency == None, Tender.agency == search_agency),
            Tender.agency == search_agency,
        ) if search_agency else None

        raw = tender.title or ''
        raw = _re2.sub(r'\[[^\]]+\]', '', raw)
        raw = _re2.sub(r'\d{4}년도?', '', raw)
        raw = _re2.sub(r"'\d{2}년도?", '', raw)
        raw = _re2.sub(r'제\s*\d+\s*회차?', '', raw)
        raw = _re2.sub(r'\d+\s*차년도', '', raw)
        raw = _re2.sub(r'\d+\s*차\b', '', raw)
        raw = _re2.sub(r'^\(?\s*(재공고|재입찰)\s*\)?[\s-]*', '', raw)
        raw = _re2.sub(r'\s+', ' ', raw).strip()
        title_key = raw[:20] if len(raw) > 20 else raw

        filters = [Tender.id != tender_id, site_filter]
        if agency_filter is not None:
            filters.append(agency_filter)
        if title_key:
            filters.append(_title_contains(title_key))

        title_results = Tender.query.filter(*filters).order_by(
            db.case((Tender.status != tender.status, 0), else_=1),
            Tender.announced_date.desc()
        ).limit(8).all()

    related = biz_results or title_results

    result = []
    for t in related:
        dl = None
        if t.deadline_date:
            dl = (t.deadline_date - datetime.now()).days
        result.append({
            'id': t.id,
            'title': t.title,
            'status': t.status,
            'source_site': t.source_site,
            'deadline_date': t.deadline_date.strftime('%Y-%m-%d') if t.deadline_date else None,
            'days_left': dl,
            'business_number': t.business_number,
        })
    return jsonify(result)


def _apply_interest_filters(query, prefs, *, normalized=None, similar=False):
    """
    사용자 관심 설정으로 거른다: 제외 키워드 → 관심 키워드(하나라도 포함) → 금액 범위.
    금액이 비어 있는 공고는 금액 조건을 통과시킨다.
    """
    for keyword in prefs['exclude_keywords']:
        query = query.filter(~_title_contains(keyword, normalized))
    keywords = prefs['interest_keywords']
    if keywords:
        # 구두점을 지운 문자열로는 AI·IT와 AIT 등을 구별할 수 없다.
        if any(keyword_pattern(kw) for kw in keywords):
            conn = db.session.connection().connection.driver_connection
            conn.create_function('keyword_matches', 2, keyword_matches, deterministic=True)
        includes = db.or_(*(db.and_(Tender.title.contains(kw), sql_func.keyword_matches(kw, Tender.title))
                            if keyword_pattern(kw) else _title_contains(kw, normalized) for kw in keywords))
        query = query.filter(~includes if similar else includes)
    budget = prefs['budget_range']
    if budget.get('min') or budget.get('max'):
        conn = db.session.connection().connection.driver_connection
        conn.create_function('within_budget', 4, Tender.within_budget, deterministic=True)
        query = query.filter(sql_func.within_budget(
            Tender.estimated_price, Tender.extra_data, budget.get('min'), budget.get('max')))
    return query


def _scored_dict(tender, prefs, result):
    """공고를 화면용 dict 로 바꾸고 적합도를 붙인다. result 는 Scorer.score() 가 그 공고에 낸 값."""
    d = tender.to_dict(interest_keywords=prefs['interest_keywords'])
    d['relevance_score'] = result['total']
    d['business_type'] = result['business_type']
    d['score_breakdown'] = Scorer.breakdown(result)
    if 'score_matches' in result:
        d['score_matches'] = result['score_matches']
    if result.get('nearest_case'):
        d['nearest_case'] = result['nearest_case']
    return d


SECTION_NAMES = ('pre_tenders', 'urgent_tenders', 'recent_tenders')
DASHBOARD_TOP_N = 15   # 추천 탭의 기본 표시 건수


def _recommendation_page(ordered, response, section):
    # 신규 먼저는 적합도 순위와 무관하게 구역 전체를 정렬한 뒤 쪽을 나눈다.
    if request.args.get('sort') == 'new':
        ordered = sorted(ordered, key=lambda t: (t.created_at or datetime.min, t.id), reverse=True)
    offset = max(0, request.args.get('offset', 0, type=int))
    limit = min(150, max(1, request.args.get('limit', DASHBOARD_TOP_N, type=int)))
    if 'offset' in request.args or 'limit' in request.args:
        response.setdefault('totals', {})[section] = len(ordered)
        response.setdefault('has_more', {})[section] = offset + limit < len(ordered)
    return ordered[offset:offset + limit]


def dashboard_section_conditions(now):
    """대시보드 구역 3개의 조건. {구역: [(설명, 조건, 구역을 가르는 조건인가)]}

    '구역을 가르는 조건'(출처·사전규격 여부)은 공고가 어느 구역 소속인지를 정하고,
    나머지(기간·상태·수의계약)는 그 구역 안에서 거르는 조건이다. 놓친 공고 진단이 이 구분을 쓴다.
    순서는 예전 api_dashboard 의 filter() 인자 순서 그대로다.
    """
    seven_days_ago = (now - timedelta(days=7)).replace(hour=0, minute=0, second=0, microsecond=0)
    recent_open = [
        ('공고일이 최근 7일 밖 (또는 공고일 없음)', Tender.announced_date >= seven_days_ago, False),
        ('공고일이 적재 시점보다 뒤', Tender.announced_date <= now, False),
        ('사전규격 아님', Tender.status != '사전규격', True),
        ('결과공고', Tender.status != '결과공고', False),
        ('마감이 지남 (또는 마감일 없음)', Tender.deadline_date >= now, False),
        ('수의계약 (또는 입찰방식 없음)', ~Tender.bid_method.contains('수의계약'), False),
    ]
    return {
        # 사전규격: 나라장터 사전규격 중 마감 전
        'pre_tenders': [
            ('마감이 지남 (또는 마감일 없음)', Tender.deadline_date >= now, False),
            ('사전규격', Tender.status == '사전규격', True),
            ('나라장터', db.or_(Tender.source_site.contains('나라장터'), Tender.source_site.contains('g2b')), True),
        ],
        # 신규공고(나라장터 API)
        'urgent_tenders': recent_open + [
            ('나라장터 API', db.or_(Tender.source_site.contains('나라장터 API'),
                                    Tender.source_site.like('%g2b_api%')), True),
        ],
        # 신규공고(기타 채널): 나라장터 제외
        'recent_tenders': recent_open + [
            ('나라장터 아님', ~Tender.source_site.contains('나라장터'), True),
            ('g2b 아님', ~Tender.source_site.like('%g2b%'), True),
        ],
    }


def dashboard_section_queries(now):
    """대시보드 구역 3개의 쿼리 (관심 설정 필터 적용 전)."""
    return {name: Tender.query.filter(*[c for _, c, _ in conds])
            for name, conds in dashboard_section_conditions(now).items()}


def recommendation_rows(rows, skip_ids, aliases=None, *, now=None):
    """출처를 먼저 묶은 뒤 읽음·담기·제외를 대표에 적용한다."""
    aliases = {} if aliases is None else aliases
    display = unique_cross_posts(current_notices(rows, now=now), aliases=aliases)
    skipped = skip_ids | {main for copy, main in aliases.items() if copy in skip_ids}
    return [t for t in display if t.id not in skipped]


def _dashboard_rows(now, prefs, *, similar=False, rules=DEFAULT_RULES):
    """서로 겹치지 않는 세 구역의 후보를 한 번에 읽고 원래 순서로 나눈다."""
    from sqlalchemy import case

    sections = {key: db.and_(*(expr for _, expr, _ in rules))
                for key, rules in dashboard_section_conditions(now).items()}
    section = case(*((condition, key) for key, condition in sections.items())).label('section')
    # 수십 개의 포함·제외어마다 같은 제목의 공백과 구두점을 다시 지우지 않는다.
    # 마감 전 후보의 번호·구역·제목만 먼저 만들고, 통과한 공고에만 본문을 붙인다.
    candidates = (db.session.query(Tender.id, section, _normalized_title().label('normalized'))
                  .filter(Tender.deadline_date >= now, db.or_(*sections.values()))
                  .cte('candidates').prefix_with('MATERIALIZED', dialect='sqlite'))
    query = (Tender.query.add_columns(candidates.c.section)
             .join(candidates, Tender.id == candidates.c.id))
    query = _apply_interest_filters(query, prefs, normalized=candidates.c.normalized, similar=similar)
    rows = {key: [] for key in sections}
    for tender, key in query.order_by(Tender.id):
        if not tender.is_duplicate and not rules.match(tender):
            rows[key].append(tender)
    return rows


def _search_base(show_results=False):
    """신규 카드와 상세검색에 공통으로 적용하는 제외 조건."""
    query = Tender.query.filter(db.or_(Tender.bid_method.is_(None), ~Tender.bid_method.contains('수의계약')),
                                Tender.is_duplicate.isnot(True))
    return query if show_results else query.filter(Tender.status != '결과공고')


def _without_result_notices(rows):
    return [t for t in rows if classify_notice(t.title, t.status) != '결과']


def _filter_closed_partners(rows, now):
    """포털의 날짜만 남은 공고도 연결된 기관 원문의 실제 마감 시각을 따른다."""
    partners = incubator_partners(rows)
    if partners:
        rows = [t for t in rows if t.id not in partners or partners[t.id].deadline_date >= now]
    return rows, partners


_SUMMARY_COLUMNS = (
    Tender.id, Tender.title, Tender.agency, Tender.demand_agency, Tender.tender_number,
    Tender.source_site, Tender.status, Tender.announced_date, Tender.deadline_date, Tender.url, Tender.extra_data,
    Tender.estimated_price,
)


class _SummaryRow(namedtuple('_SummaryRow', [column.key for column in _SUMMARY_COLUMNS])):
    """집계에는 본문용 ORM 객체 없이 접수 종료·교차 게시 판정에 필요한 열만 읽는다."""
    __slots__ = ()
    application_status = Tender.application_status
    application_closed = Tender.application_closed


def _dashboard_summary(now, rules=DEFAULT_RULES):
    """신규·전체는 연결된 검색 범위, 사전규격·마감임박은 기존 카드 조건으로 센다."""
    start = datetime.combine(now.date() - timedelta(days=1), datetime.min.time())
    end = now.replace(hour=23, minute=59, second=59, microsecond=0)
    # ‘신규’에는 기한 미상·마감분도, ‘전체’에는 어제 이전 게시분도 들어간다.
    new = Tender.announced_date.between(start, end)
    query = _search_base().with_entities(*_SUMMARY_COLUMNS).filter(db.or_(new, Tender.deadline_date >= now))
    rows = _without_result_notices(map(_SummaryRow._make, query))
    new_rows = [t for t in rows if t.announced_date and start <= t.announced_date <= end]
    new_count = sum(not rules.match(t) for t in unique_cross_posts(
        new_rows, incubators=incubator_partners(new_rows)))
    # /search?filter=all 은 개인 관심사와 무관한 마감 전 검색이다.
    live = current_notices([t for t in rows if t.deadline_date and t.deadline_date >= now], now=now)
    live, partners = _filter_closed_partners(live, now)
    total = sum(not rules.match(t) for t in unique_cross_posts(live, incubators=partners))

    conn = db.session.connection().connection.driver_connection
    conn.create_function('goods_reason', 3, rules.reason, deterministic=True)
    eligible = sql_func.goods_reason(Tender.title, Tender.agency, Tender.demand_agency).is_(None)
    soon = db.and_(Tender.deadline_date <= now + timedelta(days=3), ~Tender.bid_method.contains('수의계약'))
    row = db.session.query(
        sql_func.count().filter(Tender.status == '사전규격').label('pre_announcement'),
        sql_func.count().filter(soon).label('deadline_soon'),
    ).filter(Tender.deadline_date >= now, db.or_(Tender.status == '사전규격', soon), eligible).one()
    return dict(row._mapping, new_today=new_count, total=total)


def dashboard_candidates(now, prefs, skip_ids, *, rules=DEFAULT_RULES):
    """대시보드와 놓친 공고 진단에 같은 선별·묶음 규칙을 적용한다."""
    filtered = _dashboard_rows(now, prefs, rules=rules)
    filtered['pre_tenders'] = [t for t in filtered['pre_tenders'] if t.id not in skip_ids]
    aliases = {}
    candidates = filtered['urgent_tenders'] + filtered['recent_tenders']
    representatives = {t.id for t in recommendation_rows(candidates, skip_ids, aliases, now=now)}
    for name in ('urgent_tenders', 'recent_tenders'):
        filtered[name] = [t for t in filtered[name] if t.id in representatives]
    return filtered, aliases


@bp.route('/api/dashboard')
@login_required
def api_dashboard():
    """대시보드 데이터 조회"""
    try:
        now = datetime.now()
        uid = g.user.id if g.user else None
        fresh_only = request.args.get('fresh') == '1'
        prefs = load_user_prefs(uid)
        saved_budget = prefs['budget_range']
        if request.args.get('ignore_budget') == '1':
            prefs = dict(prefs, budget_range={})
        include_keywords = prefs['interest_keywords']
        scorer = Scorer(uid)
        summary = _dashboard_summary(now, scorer.rules)

        # ── 목록 3개: 조건만 다르고, 관심 설정 필터와 정렬은 같다 ──────────────
        response_data = {'summary': summary}
        if 'limit' in request.args or saved_budget:
            response_data['budget_range'] = saved_budget
        # fresh=1: 15칸을 '아직 처리 안 한 공고'로 채운다 — 열어 본 공고는 바로, 담은 공고는 다음 날 빠지고 다음 순위가 올라온다
        if include_keywords:
            dismissed = {d.tender_id for d in DismissedTender.query.filter_by(user_id=uid).all()} if uid else set()
            handled = _handled(uid) if fresh_only else set()
            filtered, _ = dashboard_candidates(now, prefs, dismissed | handled, rules=scorer.rules)
        else:
            filtered = {name: [] for name in SECTION_NAMES}
        # 적합도(제품 계약서 3부): 구역을 합쳐 한 번에 점수를 낸다 — 좋은 사례 벡터를 한 번만 읽는다
        pool = [t for ts in filtered.values() for t in ts]
        shown, hidden = split_recommendations(uid, pool)
        if hidden:
            response_data['feedback_hidden'] = hidden
        scores = scorer.score(shown, explain=True)
        visible = {t.id for t in shown}
        for name, tenders in filtered.items():
            tenders = [t for t in tenders if t.id in visible]
            ordered = scorer.sort([t for t in tenders if scores[t.id]['total'] > 0], scores)
            page = _recommendation_page(ordered, response_data, name)
            response_data[name] = [_scored_dict(t, prefs, scores[t.id]) for t in page]

        # 배지는 기존처럼 개인 피드백만 빼며, 직접 채용과 0점은 추천 건수·쪽에서만 뺀다.
        summary['keyword_match'] = len(pool) - len(hidden)
        response_data['include_keywords'] = include_keywords
        response_data['exclude_keywords'] = prefs['exclude_keywords']
        import reasons          # 자격 확인 표시 (5부) — 순서와 점수가 정해진 뒤에 붙인다
        reasons.attach_flags(uid, [d for name in SECTION_NAMES for d in response_data[name]])
        return jsonify(response_data)
    except Exception as e:
        return jsonify({'error': str(e)}), 500


def _key_agency_candidates(names, now):
    """등록 이름이 발주기관·수요기관에 들어 있는 진행 중 공고, 수집일이 새로운 순.
    이름의 % 와 _ 는 글자 그대로 찾는다 (autoescape) — 그렇지 않으면 '%' 한 글자가 전 공고를 읽어 온다."""
    name_match = db.or_(*[c.contains(name, autoescape=True)
                          for name in names for c in (Tender.agency, Tender.demand_agency)])
    return (Tender.query
            .filter(name_match,
                    db.or_(Tender.deadline_date == None, Tender.deadline_date >= now),
                    db.or_(Tender.status == None, Tender.status != '결과공고'),
                    db.or_(Tender.is_duplicate == None, Tender.is_duplicate == False))
            .order_by(Tender.created_at.desc(), Tender.id.desc()).all())


@bp.route('/api/dashboard/key-agencies')
@login_required
def api_key_agencies():
    """중점 발주처 탭 (제품 계약서 3부 22.5): "이 발주처의 다른 사업들은 이렇다".

    중점으로 등록한 발주처의 공고 가운데 아직 처리하지 않은 것을 적합도·관심 키워드와 상관없이 모은다.
    적합도는 일 기준 그대로 붙인다(맞지 않는 사업은 낮게 보인다). 수의계약도 넣는다.
    마감이 지난 공고와 결과공고는 뺀다. 적합도 높은 순(같으면 수집일이 새로운 순), 기본 DASHBOARD_TOP_N 건.
    점수가 낮아도 빼지 않는다 — 중점 발주처의 공고는 "무조건" 나온다.
    """
    import relevance
    uid = g.user.id
    try:
        marks = relevance.load_agency_marks(uid)
        keys = sorted(name for name, m in marks.items() if m == relevance.MARK_KEY)
        if not keys:
            return jsonify({'agencies': [], 'items': []})
        skip = _handled(uid) | {d.tender_id for d in DismissedTender.query.filter_by(user_id=uid).all()}
        # 더 긴 이름으로 후순위에 둔 발주처면(예: '서울' 중점, '서울시교육청' 후순위) 중점 발주처가 아니다
        scorer = Scorer(uid)
        rows = [t for t in _key_agency_candidates(keys, datetime.now())
                if not scorer.rules.match(t) and relevance.agency_mark(t.agency, t.demand_agency, marks) == relevance.MARK_KEY]
        rows, hidden = split_recommendations(uid, recommendation_rows(rows, skip, now=datetime.now()))
        prefs = load_user_prefs(uid)
        scores = scorer.score(rows, explain=True)
        # rows 는 수집일이 새로운 순 — 안정 정렬이라 점수가 같으면 그 순서가 남는다
        ordered = sorted(rows, key=lambda t: -scores[t.id]['total'])
        items = []
        response = {'agencies': keys, 'items': items, 'feedback_hidden': hidden}
        for t in _recommendation_page(ordered, response, 'items'):
            d = _scored_dict(t, prefs, scores[t.id])
            d['matched_agency'] = relevance.matched_agency_name(t.agency, t.demand_agency, keys)
            items.append(d)
        import reasons
        reasons.attach_flags(uid, items)
        return jsonify(response)
    except Exception as e:
        return jsonify({'error': str(e)}), 500


RECENT_VIEW_DAYS = 7    # '읽은 공고'에 남겨 두는 기간


def _utc_start_of_local_today():
    """오늘 0시(서버 현지 시각)를 UTC 로. 열람·북마크 시각은 UTC(datetime.utcnow)로 저장된다."""
    now = datetime.now()
    offset = now - datetime.utcnow()
    return now.replace(hour=0, minute=0, second=0, microsecond=0) - offset


def _handled(uid):
    """이미 처리한 공고 id — 열어 본 공고(바로)와 어제까지 담은 공고. 대시보드 15칸에서 뺀다.
    오늘 담은 공고는 남긴다 (별표를 누르자마자 사라지면 잘못 누른 것처럼 보인다)."""
    if not uid:
        return set()
    from database import Bookmark, TenderView
    seen = {r[0] for r in TenderView.query.filter(TenderView.user_id == uid)
            .with_entities(TenderView.tender_id).all()}
    kept = {r[0] for r in Bookmark.query.filter(Bookmark.user_id == uid, Bookmark.created_at < _utc_start_of_local_today())
            .with_entities(Bookmark.tender_id).all()}
    return seen | kept


@bp.route('/api/viewed/recent')
@login_required
def api_viewed_recent():
    """읽은 공고 — 열어 봤지만 담지도 숨기지도 지우지도 않은, 아직 마감 전인 공고. 최근에 본 순, 최대 15건.

    쌓이지 않게 하는 장치: 마감이 지나면 빠지고, 7일이 지나면 빠지고, 담거나 숨기거나 지우면 빠지고, 15건을 넘지 않는다.
    """
    from database import Bookmark, TenderView
    uid = g.user.id
    try:
        now = datetime.now()
        prefs = load_user_prefs(uid)
        skip = {d.tender_id for d in DismissedTender.query.filter_by(user_id=uid).all()}
        skip |= {r[0] for r in Bookmark.query.filter(Bookmark.user_id == uid).with_entities(Bookmark.tender_id).all()}
        rows = (db.session.query(TenderView, Tender).join(Tender, Tender.id == TenderView.tender_id)
                .filter(TenderView.user_id == uid, TenderView.cleared_at == None,
                        TenderView.viewed_at >= datetime.utcnow() - timedelta(days=RECENT_VIEW_DAYS),
                        db.or_(Tender.deadline_date == None, Tender.deadline_date >= now))
                .order_by(TenderView.viewed_at.desc()).all())
        shown = [(view, tender) for view, tender in rows if tender.id not in skip][:DASHBOARD_TOP_N]
        scores = Scorer(uid).score([tender for _, tender in shown])
        items = []
        for view, tender in shown:
            d = _scored_dict(tender, prefs, scores[tender.id])
            d['viewed_at'] = view.viewed_at.isoformat(timespec='seconds') + 'Z'
            items.append(d)
        import reasons
        reasons.attach_flags(uid, items)
        return jsonify({'items': items, 'days': RECENT_VIEW_DAYS})
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@bp.route('/api/viewed/<int:tender_id>', methods=['DELETE'])
@login_required
def api_viewed_clear(tender_id):
    """읽은 공고 목록에서 지운다. 열람 기록은 남겨 15칸으로 돌아오지 않게 한다."""
    from database import TenderView
    try:
        view = TenderView.query.filter_by(user_id=g.user.id, tender_id=tender_id).first()
        if view is None:
            return jsonify({'cleared': False})
        view.cleared_at = datetime.utcnow()
        db.session.commit()
        return jsonify({'cleared': True})
    except Exception as e:
        db.session.rollback()
        return jsonify({'error': str(e)}), 500


@bp.route('/api/viewed/ids')
@login_required
def api_viewed_ids():
    """내가 상세 화면을 열어 본 공고 id 목록 (대시보드가 '안 본 공고'를 앞에 두는 데 쓴다)."""
    from database import TenderView
    rows = TenderView.query.filter_by(user_id=g.user.id).with_entities(TenderView.tender_id).all()
    return jsonify(sorted(r[0] for r in rows))


@bp.route('/api/embed-scores', methods=['POST'])
@login_required
def api_embed_scores():
    """화면에 보이는 공고 ID 목록 → 적합도. 목록 API 와 같은 점수다 (3부부터 임베딩 혼합으로 숫자를 바꾸지 않는다).
    예전 화면 코드가 부르던 주소라 남겨 둔다."""
    try:
        tender_ids = (request.json or {}).get('tender_ids', [])
        if not tender_ids:
            return jsonify({'scores': {}})

        uid = g.user.id if g.user else None
        tenders = Tender.query.filter(Tender.id.in_(tender_ids)).all()
        scores = {}
        for tid, r in Scorer(uid).score(tenders).items():
            scores[str(tid)] = {
                'score': r['total'],
                'keyword': r['keyword'],
                'type': r['type'],
                'case': r['case'],
                'agency': r['agency'],
                'base': r['base'],
                'business_type': r['business_type'],
            }
        return jsonify({'scores': scores})
    except Exception as e:
        return jsonify({'error': str(e)}), 500


# ════════════════════════════════════════════════════════════ 검색 (/api/tenders)

def _csv_arg(name):
    """쉼표로 구분된 요청 파라미터 → 빈 값을 뺀 목록"""
    return [v.strip() for v in request.args.get(name, '').split(',') if v.strip()]


def _keyword_groups(expr):
    """쉼표는 OR, 공백과 +는 AND. 큰따옴표 안은 구두점과 공백까지 그대로 찾는다."""
    groups = [[]]
    for token in re.findall(r'"[^"]*"|[^,\s+"]+|,', expr):
        if token == ',':
            groups.append([])
        elif not token.startswith('"') or token[1:-1].strip():
            groups[-1].append(token)
    return [group for group in groups if group]


def _and_terms(expr):
    groups = _keyword_groups(expr)
    if len(groups) != 1:
        return []
    terms = list(dict.fromkeys(groups[0]))[:5]
    return terms if len(terms) > 1 else []


def _keyword_condition(token):
    if token.startswith('"'):
        return Tender.title.contains(token[1:-1], autoescape=True)
    return _title_contains(token)


def _keyword_expression(expr):
    clauses = [db.and_(*map(_keyword_condition, terms)) for terms in _keyword_groups(expr)]
    return db.or_(*clauses) if clauses else None


def _apply_keywords(query, include, exclude):
    for expressions, negate in ((include, False), (exclude, True)):
        for expr in expressions:
            condition = _keyword_expression(expr)
            if condition is not None:
                query = query.filter(~condition if negate else condition)
    return query


def _search_preset():
    filter_id = request.args.get('filter_id', type=int)
    if not filter_id:
        return None
    if 'search_preset' not in request.environ:
        presets = Filter.query.filter_by(id=filter_id)
        if not sharing_scope(g.user.id).legacy:
            presets = presets.filter_by(user_id=g.user.id)
        request.environ['search_preset'] = presets.first()
    return request.environ['search_preset']


def _apply_preset(query, preset):
    """저장된 필터의 조건을 적용한다. 포함 키워드는 모두 포함(AND)."""
    if not preset:
        return query
    query = _apply_keywords(query, json.loads(preset.include_keywords or '[]'),
                            json.loads(preset.exclude_keywords or '[]'))
    if preset.min_price:
        query = query.filter(Tender.estimated_price >= preset.min_price)
    if preset.max_price:
        query = query.filter(Tender.estimated_price <= preset.max_price)
    if preset.days_before_deadline:
        query = query.filter(
            Tender.deadline_date <= datetime.now() + timedelta(days=preset.days_before_deadline))
    return query


def _apply_search_fields(query, *, include_keywords=True):
    """목록과 내보내기의 검색어·금액 조건을 같은 방식으로 해석한다."""
    args = request.args
    query = _apply_preset(query, _search_preset())
    if args.get('use_interest') == '1':
        # 관심 설정의 복합어는 대시보드처럼 한 구절로 유지한다. 가격은 검색창 기준이다.
        prefs = dict(load_user_prefs(g.user.id), budget_range={})
        query = _apply_interest_filters(query, prefs)
    else:
        include = [args.get('include_keywords', '')] if include_keywords else []
        query = _apply_keywords(query, include, [args.get('exclude_keywords', '')])
    if args.get('status'):
        query = query.filter_by(status=args['status'])
    min_price = args.get('min_price', type=int)
    max_price = args.get('max_price', type=int)
    if min_price is not None:
        query = query.filter(Tender.estimated_price >= min_price)
    if max_price is not None:
        query = query.filter(Tender.estimated_price <= max_price)
    return query


def _search_type_options():
    preset = _search_preset()
    selected = set(_csv_arg('business_types') if 'business_types' in request.args
                   else json.loads(preset.business_types or '[]') if preset else ())
    if selected.difference(BUSINESS_TYPES):
        raise ValueError('사업 유형을 확인하세요.')
    include = (request.args['include_goods'] == '1' if 'include_goods' in request.args
               else bool(preset and preset.include_goods))
    return selected, include


def _search_business_type(tender, rules=DEFAULT_RULES):
    name, _ = business_type(tender, rules)
    return name if name != '기타' else UNCLASSIFIED


def _apply_business_types(tenders, selected, scores=None, *, rules=DEFAULT_RULES, include_goods=False):
    """대표 공고를 먼저 센다. ‘보기’로 실제 늘어날 건수만 숨김 안내에 표시한다."""
    counts = dict.fromkeys(BUSINESS_TYPES, 0)
    filtered = []
    hidden = 0
    for tender in tenders:
        if not include_goods and rules.match(tender):
            if not selected or UNCLASSIFIED in selected:
                hidden += 1
            continue
        if scores is None:
            name = _search_business_type(tender, rules)
        else:
            name = scores[tender.id]['business_type']
            if name not in counts:
                name = UNCLASSIFIED
        counts[name] += 1
        if not selected or name in selected:
            filtered.append(tender)
    return filtered, counts, hidden


def _apply_date_range(query, column, date_from, date_to):
    """YYYY-MM-DD 문자열 범위를 적용한다. 끝 날짜는 그날 23:59:59 까지. 형식이 틀리면 무시."""
    if date_from:
        try:
            query = query.filter(column >= datetime.strptime(date_from, '%Y-%m-%d'))
        except ValueError:
            pass
    if date_to:
        try:
            end = datetime.strptime(date_to, '%Y-%m-%d').replace(hour=23, minute=59, second=59)
            query = query.filter(column <= end)
        except ValueError:
            pass
    return query


def _apply_agency_and_region(query, regions, agency_include, agency_exclude):
    """지역(제목·기관명에서 찾음)과 수요기관 포함/제외 조건"""
    if regions:
        # 광역시도를 고르면 하위 시/군/구 이름도 함께 찾는다
        terms = []
        for r in regions:
            terms.append(r)
            terms.extend(_REGION_ALIASES.get(r, []))
        conditions = []
        for term in terms:
            conditions.append(Tender.title.ilike(f'%{term}%'))
            conditions.append(Tender.agency.ilike(f'%{term}%'))
            conditions.append(Tender.demand_agency.ilike(f'%{term}%'))
        query = query.filter(db.or_(*conditions))

    if agency_include:      # 하나라도 포함
        conditions = []
        for term in agency_include:
            conditions.append(Tender.demand_agency.ilike(f'%{term}%'))
            conditions.append(Tender.agency.ilike(f'%{term}%'))
        query = query.filter(db.or_(*conditions))

    # 제외: demand_agency 가 NULL 이면 NOT ILIKE 가 NULL 로 평가돼 공고가 통째로 빠진다.
    # → NULL 은 "해당 없음"으로 보고 통과시킨다
    for term in agency_exclude:
        query = query.filter(
            db.or_(Tender.demand_agency.is_(None),
                   ~Tender.demand_agency.ilike(f'%{term}%')),
            ~Tender.agency.ilike(f'%{term}%'),
        )
    return query


def _search_term_counts(query, terms, visible_rows, business_types, scorer, include_goods):
    """최대 다섯 조건을 한 번에 읽어 취소·대체 근거를 공유하고, 각 단어 안에서 교차 게시를 합친다."""
    if not terms:
        return []
    checks = [_keyword_condition(term) for term in terms]
    matches = {}
    rows = []
    width = len(_SUMMARY_COLUMNS)
    for row in query.with_entities(*_SUMMARY_COLUMNS, *checks).filter(db.or_(*checks)):
        tender = _SummaryRow._make(row[:width])
        rows.append(tender)
        matches[tender.id] = row[width:]

    found, partners = visible_rows(rows)
    if business_types:
        filtered, _, _ = _apply_business_types(found, business_types, rules=scorer.rules,
                                                include_goods=include_goods)
        passing = {t.id for t in filtered}
    else:
        passing = {t.id for t in found if include_goods or not scorer.rules.match(t)}
    counts = []
    for index, term in enumerate(terms):
        candidates = [t for t in found if matches[t.id][index]]
        aliases = {}
        representatives = unique_cross_posts(candidates, aliases=aliases, incubators=partners)
        # 교차 게시 두 제목의 제외·유형 판정이 다르면 실제 목록과 같은 순서로 대표를 정한다.
        # 해당 쌍만 채점하고 나머지는 중복 판정에 필요한 문맥으로 남긴다.
        disputed = {tid for a, b in aliases.items() if (a in passing) != (b in passing) for tid in (a, b)}
        if disputed:
            ordered = scorer.sort(t for t in candidates if t.id in disputed)
            ordered.extend(t for t in candidates if t.id not in disputed)
            representatives = unique_cross_posts(ordered, incubators=partners)
        counts.append({'term': term, 'count': sum(t.id in passing for t in representatives)})
    return counts


@bp.route('/api/tenders')
@login_required
def api_tenders():
    """공고 목록 조회 (필터링, 페이징)"""
    try:
        args = request.args
        page = args.get('page', 1, type=int)
        per_page = args.get('per_page', Config.ITEMS_PER_PAGE, type=int)

        kind = args.get('notice_kind', '')
        if kind and kind not in NOTICE_KINDS:
            return jsonify(error='공고 유형을 확인하세요.'), 400
        show_results = args.get('show_result') == '1' or kind == '결과'
        # 수의계약은 항상 제외한다. 결과만 선택하면 기한이 없는 과거 발표도 확인한다.
        query = _search_base(show_results)

        try:
            business_types, include_goods = _search_type_options()
        except ValueError as exc:
            return jsonify(error=str(exc)), 400
        # 0건이면 포함 검색어만 바꿔 같은 조건에서 다시 셀 수 있도록 분리한다.
        query = _apply_search_fields(query, include_keywords=False)
        expression = '' if args.get('use_interest') == '1' else args.get('include_keywords', '')

        # ── 날짜 ────────────────────────────────────────────────────────────
        date_args = {k: args.get(k, '') for k in (
            'announced_date_from', 'announced_date_to', 'deadline_date_from', 'deadline_date_to')}
        # 날짜를 하나도 지정하지 않으면 마감 전 공고만 보여준다 (include_expired=1 이면 마감된 것도)
        current_only = kind != '결과' and not any(date_args.values()) and args.get('include_expired', '0') != '1'
        now = datetime.now()
        unknown_only = args.get('unknown_deadline') == '1'
        include_unknown = current_only and not unknown_only and args.get('include_unknown') == '1'
        if unknown_only:
            query = query.filter(Tender.deadline_date.is_(None))
            date_args['deadline_date_from'] = date_args['deadline_date_to'] = ''
        elif current_only:
            window = Tender.deadline_date >= now
            if include_unknown:
                # 일반 검색 화면만 최근 미확인 건을 더한다. 저장 검색과 종전 API 기본값은 유지한다.
                since = datetime.combine(now.date() - timedelta(days=29), datetime.min.time())
                window = db.or_(window, db.and_(Tender.deadline_date.is_(None),
                                               Tender.announced_date >= since, Tender.announced_date <= now))
            query = query.filter(window)
        query = _apply_date_range(query, Tender.announced_date,
                                  date_args['announced_date_from'], date_args['announced_date_to'])
        query = _apply_date_range(query, Tender.deadline_date,
                                  date_args['deadline_date_from'], date_args['deadline_date_to'])

        query = _apply_agency_and_region(
            query, _csv_arg('regions'), _csv_arg('demand_agency_include'), _csv_arg('demand_agency_exclude'))
        if kind:
            query = filter_by_kind(query, kind)

        # ── 정렬 · 중복 제거 · 페이징 ────────────────────────────────────────
        # 점수/정렬은 항상 필터관리에 저장된 관심 키워드 기준 — 검색창 키워드와 무관.
        # 점수를 파이썬에서 계산하므로 조건에 맞는 공고를 전부 읽어 온 뒤 정렬한다.
        uid = g.user.id if g.user else None
        prefs = load_user_prefs(uid)
        interest_keywords = prefs['interest_keywords']
        scorer = Scorer(uid)
        only_active = current_only and not args.get('status') and not unknown_only

        def visible_rows(rows):
            # 마감일 색인 사용 여부로 동점 공고 순서가 바뀌지 않도록 기존 등록 순서를 맞춘다.
            found = sorted(rows, key=lambda tender: tender.id)
            if not kind and not show_results:
                # 예전 게시판은 발표도 일반으로 저장했으므로 DB를 덮어쓰지 않고 표시만 구분한다.
                found = _without_result_notices(found)
            if include_unknown:
                from crawlers.notice_feed import notice_status
                # 일부 게시판은 취소 표시가 제목에만 있다. 추가 노출하는 건에 기존 수집 기준을 적용한다.
                found = [t for t in found if t.deadline_date or notice_status(t.title) != '취소공고']
            if only_active:
                found = current_notices(found, now=now)
            elif include_unknown:
                # 상태 필터가 지정돼도 추가한 미확인 건은 취소·대체·접수종료를 제외한다.
                active = {t.id for t in current_notices([t for t in found if not t.deadline_date])}
                found = [t for t in found if t.deadline_date or t.id in active]
            if current_only and not unknown_only:
                found, partners = _filter_closed_partners(found, now)
            else:
                partners = incubator_partners(found)
            return found, partners

        found, partners = visible_rows(_apply_keywords(query, [expression], []))
        scores = scorer.score(found)
        aliases = {}
        tenders = unique_cross_posts(scorer.sort(found, scores), aliases=aliases, incubators=partners)
        if aliases:
            partners.update({aliases[t.id]: t for t in found if t.id in aliases})

        # Scorer는 관심 키워드가 없으면 유형 판정 전에 0점을 반환한다.
        tenders, type_counts, hidden_goods = _apply_business_types(
            tenders, business_types, scores if interest_keywords else None,
            rules=scorer.rules, include_goods=include_goods)
        total = len(tenders)
        term_counts = [] if total else _search_term_counts(
            query, _and_terms(expression), visible_rows, business_types, scorer, include_goods)
        page_items = tenders[(page - 1) * per_page:page * per_page]
        inactive = {} if only_active else inactive_notices(page_items)

        memo_counts = {}
        if page_items:
            memo_counts = dict(db.session.query(
                TenderMemo.tender_id, sql_func.count(TenderMemo.id)
            ).filter(sharing_scope(uid).includes(TenderMemo.user_id),
                     TenderMemo.tender_id.in_([t.id for t in page_items])
                     ).group_by(TenderMemo.tender_id).all())

        result = []
        for t in page_items:
            d = _scored_dict(t, prefs, scores[t.id])     # 관심 키워드가 없으면 Scorer 가 0점을 낸다
            if not interest_keywords:
                name = _search_business_type(t, scorer.rules)
                d['business_type'] = '기타' if name == UNCLASSIFIED else name
            if include_goods:
                d['goods_word'] = scorer.rules.match(t)
            d['memo_count'] = memo_counts.get(t.id, 0)
            d['inactive_reason'] = inactive.get(t.tender_number)
            other = partners.get(t.id)
            if other:
                d['other_sources'] = [dict(id=other.id, source_site=other.source_site, url=other.url,
                                           title=other.title)]
                if t.deadline_date_only and not other.deadline_date_only and other.deadline_date:
                    d.update(deadline_date=other.deadline_date.isoformat(),
                             days_left=(other.deadline_date-now).days)
            result.append(d)

        import reasons
        reasons.attach_flags(uid, result)
        return jsonify({
            'tenders': result,
            'total': total,
            'pages': (total + per_page - 1) // per_page,
            'current_page': page,
            'business_type_counts': type_counts,
            'term_counts': term_counts,
            'hidden_goods': hidden_goods,
            'interest_keywords': interest_keywords
        })
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@bp.route('/api/tenders/<int:tender_id>/memos', methods=['GET', 'POST'])
@login_required
def api_tender_memos(tender_id):
    """공고 공유 메모 조회/작성"""
    if request.method == 'GET':
        try:
            memos = TenderMemo.query.filter_by(tender_id=tender_id)\
                .filter(sharing_scope(g.user.id).includes(TenderMemo.user_id))\
                .order_by(TenderMemo.created_at.asc()).all()
            return jsonify([m.to_dict() for m in memos])
        except Exception as e:
            return jsonify({'error': str(e)}), 500

    elif request.method == 'POST':
        try:
            content = (request.json or {}).get('content', '').strip()
            if not content:
                return jsonify({'error': '내용을 입력하세요.'}), 400
            if len(content) > 1000:
                return jsonify({'error': '메모는 1000자 이내로 작성하세요.'}), 400
            created = datetime.utcnow()
            memo = TenderMemo(tender_id=tender_id, user_id=g.user.id, content=content,
                              created_at=created, updated_at=created)
            db.session.add(memo)
            # 작성 시각까지 이 공고에 도착한 메모만 읽음 처리한다. 더 늦은 열람은 되돌리지 않는다.
            from database import TenderView
            from sqlalchemy.dialects.sqlite import insert
            db.session.execute(insert(TenderView).values(
                user_id=g.user.id, tender_id=tender_id, viewed_at=created,
            ).on_conflict_do_update(
                index_elements=['user_id', 'tender_id'],
                set_={'viewed_at': created}, where=TenderView.viewed_at < created,
            ))
            db.session.commit()
            return jsonify(memo.to_dict()), 201
        except Exception as e:
            db.session.rollback()
            return jsonify({'error': str(e)}), 500


@bp.route('/api/tenders/<int:tender_id>/memos/<int:memo_id>', methods=['PUT', 'DELETE'])
@login_required
def api_tender_memo_edit_delete(tender_id, memo_id):
    """공고 공유 메모 수정/삭제 (본인 또는 admin)"""
    try:
        memo = TenderMemo.query.filter_by(id=memo_id, tender_id=tender_id).filter(
            sharing_scope(g.user.id).includes(TenderMemo.user_id)).first()
        if memo is None:
            return jsonify(error='Not found'), 404

        if request.method == 'PUT':
            # 수정: 본인 또는 admin
            if memo.user_id != g.user.id and g.user.role != 'admin':
                return jsonify({'error': f'작성자 또는 {User.ROLE_NAMES["admin"]}만 메모를 수정할 수 있습니다.'}), 403
            content = (request.json or {}).get('content', '').strip()
            if not content:
                return jsonify({'error': '내용을 입력하세요.'}), 400
            if len(content) > 1000:
                return jsonify({'error': '메모는 1000자 이내로 작성하세요.'}), 400
            if content != memo.content:
                memo.content = content
                memo.updated_at = datetime.utcnow()
                db.session.commit()
            return jsonify(memo.to_dict())

        else:  # DELETE
            # 삭제: 본인 또는 admin
            if memo.user_id != g.user.id and g.user.role != 'admin':
                return jsonify({'error': f'작성자 또는 {User.ROLE_NAMES["admin"]}만 메모를 삭제할 수 있습니다.'}), 403
            db.session.delete(memo)
            db.session.commit()
            return jsonify({'message': '삭제되었습니다.'})

    except Exception as e:
        db.session.rollback()
        return jsonify({'error': str(e)}), 500


def _allow_recommendation(tender_id):
    from sqlalchemy.dialects.sqlite import insert
    db.session.execute(insert(RecommendationOverride).values(
        user_id=g.user.id, tender_id=tender_id).on_conflict_do_nothing())


@bp.put('/api/tenders/<int:tender_id>/recommendation-override')
@login_required
def restore_recommendation(tender_id):
    """해당 공고만 다시 후보로 허용한다. 직접 제외와 읽음 상태는 유지한다."""
    if db.session.get(Tender, tender_id) is None:
        return jsonify(error='공고를 찾을 수 없습니다.'), 404
    _allow_recommendation(tender_id)
    db.session.commit()
    return jsonify(ok=True)


@bp.route('/api/tenders/<int:tender_id>/dismiss', methods=['POST', 'DELETE'])
@login_required
def api_dismiss_tender(tender_id):
    """공고 관심없음 처리 / 취소.

    제외할 때는 이유를 꼭 받는다 (제품 계약서 5부 36.2): body {"reasons": [코드...]}, 자격·기타 묶음에서 하나 이상.
    이유가 없으면 제외하지 않는다. 이미 제외한 공고면 이유만 새 값으로 바꾼다.
    담는 이유 칩과 '자격 가능'은 남긴다 ('자격이 안 됨'을 골랐을 때만 '자격 가능'을 지운다).
    복원(DELETE)해도 이유는 남긴다 — 검토 기록이다."""
    import reasons
    try:
        existing = DismissedTender.query.filter_by(
            user_id=g.user.id, tender_id=tender_id).first()

        if request.method == 'POST':
            body = request.get_json(silent=True)
            try:
                codes = reasons.clean(body.get('reasons') if isinstance(body, dict) else None,
                                      groups=reasons.DISMISS_GROUPS)
                if not codes:
                    raise ValueError('이유 없음')
            except ValueError:
                return jsonify({'error': '제외하는 이유를 하나 이상 골라 주세요.'}), 400
            if not existing:
                db.session.add(DismissedTender(user_id=g.user.id, tender_id=tender_id))  # type: ignore[call-arg]
            RecommendationOverride.query.filter_by(user_id=g.user.id, tender_id=tender_id).delete()
            reasons.set_dismiss_reasons(g.user.id, tender_id, codes, commit=False)
            db.session.commit()            # 제외와 이유를 한 번에 — 하나만 저장되는 일이 없게
            return jsonify({'dismissed': True, 'reasons': codes})

        else:  # DELETE — 관심없음 취소
            if existing:
                db.session.delete(existing)
                _allow_recommendation(tender_id)
                db.session.commit()
            return jsonify({'dismissed': False})
    except Exception as e:
        db.session.rollback()
        return jsonify({'error': str(e)}), 500


@bp.route('/api/dismissed', methods=['GET'])
@login_required
def api_dismissed_list():
    """관심없음 공고 목록 조회"""
    try:
        include_keywords = load_interest_keywords(g.user.id)
        dismissed = DismissedTender.query.filter_by(
            user_id=g.user.id).order_by(DismissedTender.created_at.desc()).all()
        import reasons
        why = reasons.get_reasons(g.user.id, [d.tender_id for d in dismissed])
        result = []
        for d in dismissed:
            tender = d.tender
            if not tender:
                continue
            td = tender.to_dict(interest_keywords=include_keywords)
            td['dismissed_at'] = d.created_at.isoformat()
            td['dismissed_id'] = d.id
            td['reasons'] = why.get(d.tender_id, [])      # 이유를 받기 전에 제외한 기록은 빈 목록
            td['reason_labels'] = [reasons.REASONS[c]['label'] for c in td['reasons']]
            result.append(td)
        return jsonify(result)
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@bp.route('/api/dismissed/ids', methods=['GET'])
@login_required
def api_dismissed_ids():
    """관심없음 처리된 tender_id 목록"""
    try:
        ids = [d.tender_id for d in DismissedTender.query.filter_by(
            user_id=g.user.id).with_entities(DismissedTender.tender_id).all()]
        return jsonify(ids)
    except Exception as e:
        return jsonify({'error': str(e)}), 500


# ── 광역시도 → 하위 시/군/구 매핑 (지역 검색 확장용) ─────────────────────────
_REGION_ALIASES: dict = {
    '서울': ['강남구','강동구','강북구','강서구','관악구','광진구','구로구','금천구',
             '노원구','도봉구','동대문구','동작구','마포구','서대문구','서초구',
             '성동구','성북구','송파구','양천구','영등포구','용산구','은평구',
             '종로구','중구','중랑구'],
    '부산': ['강서구','금정구','기장군','남구','동구','동래구','부산진구','북구',
             '사상구','사하구','서구','수영구','연제구','영도구','해운대구'],
    '대구': ['남구','달서구','달성군','동구','북구','서구','수성구'],
    '인천': ['강화군','계양구','남동구','동구','미추홀구','부평구','서구',
             '연수구','옹진군'],
    '광주': ['광산구','남구','동구','북구','서구'],
    '대전': ['대덕구','동구','서구','유성구'],
    '울산': ['남구','동구','북구','울주군'],
    '세종': [],
    '경기': ['가평군','고양시','과천시','광명시','광주시','구리시','군포시','김포시',
             '남양주시','동두천시','부천시','성남시','수원시','시흥시','안산시',
             '안성시','안양시','양주시','양평군','여주시','연천군','오산시','용인시',
             '의왕시','의정부시','이천시','파주시','평택시','포천시','하남시','화성시'],
    '강원': ['강릉시','고성군','동해시','삼척시','속초시','양구군','양양군','영월군',
             '원주시','인제군','정선군','철원군','춘천시','태백시','평창군','홍천군',
             '화천군','횡성군'],
    '충북': ['괴산군','단양군','보은군','영동군','옥천군','음성군','제천시','증평군',
             '진천군','청주시','충주시'],
    '충남': ['계룡시','공주시','금산군','논산시','당진시','보령시','부여군','서산시',
             '서천군','아산시','예산군','천안시','청양군','태안군','홍성군'],
    '전북': ['고창군','군산시','김제시','남원시','무주군','부안군','순창군','완주군',
             '익산시','임실군','장수군','전주시','정읍시','진안군'],
    '전남': ['강진군','고흥군','곡성군','광양시','구례군','나주시','담양군','목포시',
             '무안군','보성군','순천시','신안군','여수시','영광군','영암군','완도군',
             '장성군','장흥군','진도군','함평군','해남군','화순군'],
    '경북': ['경산시','경주시','고령군','구미시','군위군','김천시','문경시','봉화군',
             '상주시','성주군','안동시','영덕군','영양군','영주시','영천시','예천군',
             '울릉군','울진군','의성군','청도군','청송군','칠곡군','포항시'],
    '경남': ['거제시','거창군','고성군','김해시','남해군','밀양시','사천시','산청군',
             '양산시','의령군','진주시','창녕군','창원시','통영시','하동군','함안군',
             '함양군','합천군'],
    '제주': ['제주시','서귀포시'],
}

@bp.route('/api/search', methods=['POST'])
@admin_required
@legacy_staff_required
def api_search():
    """즉시 검색 시작 (크롤링)"""
    return _start_crawl()


def _start_crawl():
    """전체 수집과 선별 재검사를 공유한다. 잘못된 선택을 전체 실행으로 바꾸지 않는다."""
    scheduler = getattr(current_app, 'crawler_scheduler', None)
    if not scheduler:
        return jsonify({'error': '스케줄러가 초기화되지 않았습니다.'}), 500
    # request.data는 폼을 처리한 뒤 빈 값이 될 수 있다. 실제 빈 본문과 JSON {}만 전체 수집이다.
    has_body = bool(request.content_length or request.get_data())
    payload = request.get_json(silent=True) if has_body else {}
    if request.args or not isinstance(payload, dict) or payload.keys() - {'sites'}:
        return jsonify(error='수집처 목록을 확인하세요.'), 400
    sites = payload.get('sites')
    if 'sites' in payload and (not isinstance(sites, list) or not sites or
                             any(not isinstance(s, str) or s not in scheduler.crawlers for s in sites)):
        return jsonify(error='유효한 수집처를 선택하세요.'), 400
    try:
        if scheduler.is_crawling:
            return jsonify({
                'message': '이미 크롤링이 진행 중입니다.',
                'status': 'already_running'
            }), 409

        # 백그라운드에서 크롤링 실행
        def run_crawl():
            scheduler.run_manual_crawl(sites)

        thread = threading.Thread(target=run_crawl)
        thread.daemon = True
        thread.start()

        return jsonify({
            'message': '크롤링이 시작되었습니다. 잠시 후 결과를 확인하세요.',
            'status': 'started'
        }), 200

    except Exception as e:
        return jsonify({'error': str(e)}), 500


def _localhost_only():
    """127.0.0.1에서 온 요청인지 확인. 아니면 403 반환."""
    from flask import request as _req
    remote = _req.remote_addr
    if remote not in ('127.0.0.1', '::1', 'localhost'):
        from flask import abort
        abort(403)


@bp.route('/api/internal/crawl/start', methods=['POST'])
def api_internal_crawl_start():
    """로컬 전용 — 인증 없이 크롤링 시작 (CLI/스크립트용)"""
    _localhost_only()
    return _start_crawl()


@bp.route('/api/internal/crawl/stop', methods=['POST'])
def api_internal_crawl_stop():
    """로컬 전용 — 인증 없이 크롤링 강제 중지 (CLI/스크립트용)"""
    _localhost_only()
    scheduler = getattr(current_app, 'crawler_scheduler', None)
    if not scheduler:
        return jsonify({'error': '스케줄러가 초기화되지 않았습니다.'}), 500
    if scheduler.stop_crawl():
        return jsonify({'message': '크롤링 중지 요청이 전송되었습니다.', 'status': 'stopping'}), 200
    else:
        return jsonify({'message': '진행 중인 크롤링이 없습니다.', 'status': 'not_running'}), 200


@bp.route('/api/internal/crawl/status')
def api_internal_crawl_status():
    """로컬 전용 — 인증 없이 상태 조회 (CLI/스크립트 검증용)"""
    _localhost_only()
    scheduler = getattr(current_app, 'crawler_scheduler', None)
    is_running = scheduler.is_crawling if scheduler else False
    progress = scheduler.crawl_progress if scheduler else None
    latest_log = CrawlLog.query.order_by(CrawlLog.started_at.desc()).first()
    data = latest_log.to_dict() if latest_log else {}
    data['is_running'] = is_running
    data['progress'] = progress
    return jsonify(data)


@bp.route('/api/crawl/stop', methods=['POST'])
@admin_required
@legacy_staff_required
def api_crawl_stop():
    """실행 중인 크롤링 강제 중지"""
    scheduler = getattr(current_app, 'crawler_scheduler', None)
    if not scheduler:
        return jsonify({'error': '스케줄러가 초기화되지 않았습니다.'}), 500
    if scheduler.stop_crawl():
        return jsonify({'message': '크롤링 중지 요청이 전송되었습니다.', 'status': 'stopping'}), 200
    else:
        return jsonify({'message': '진행 중인 크롤링이 없습니다.', 'status': 'not_running'}), 200


@bp.route('/api/notice-audit')
@admin_required
@legacy_staff_required
def api_notice_audit():
    """현황 조회로 외부 요청을 발생시키지 않는다."""
    from notice_audit import summary
    from notice_health import collection_health
    from scheduler import collection_sites, enabled_notice_sites, settings_manager
    conn = db.session.connection().connection.driver_connection
    sites = collection_sites(settings_manager.get('crawl', {}))
    data = summary(conn, enabled_notice_sites(sites))
    data['collection'] = collection_health(conn, sites)
    return jsonify(data)


def _quality_context():
    from scheduler import collection_sites, settings_manager
    return db.session.connection().connection.driver_connection, collection_sites(settings_manager.get('crawl', {}))


@bp.route('/api/quality')
@bp.route('/api/quality/items')
@admin_required
@legacy_staff_required
def api_quality():
    from notice_quality import report
    options = {}
    try:
        if request.path.endswith('/items'):
            options = dict(site=request.args.get('site',''), page=int(request.args.get('page','1')),
                           kind=request.args.get('kind','issue'))
        return jsonify(report(*_quality_context(), days=int(request.args.get('days','7')), **options))
    except ValueError:
        return jsonify(error='기관, 조회 기간과 항목을 확인해 주세요.'), 400


@bp.route('/api/conflicts')
@admin_required
@legacy_staff_required
def api_conflicts():
    from notice_quality import conflicts
    return jsonify(conflicts(*_quality_context()))


@bp.route('/api/conflicts/<int:tender_id>', methods=['POST'])
@admin_required
@legacy_staff_required
def api_decide_conflict(tender_id):
    from notice_quality import decide, StaleReview
    if not request.is_json or request.headers.get('Sec-Fetch-Site') == 'cross-site':
        return jsonify(error='관리 화면에서 다시 시도해 주세요.'), 400
    try:
        decide(db.session.connection().connection.driver_connection, tender_id,
               request.get_json(silent=True), g.user.display_name)
    except ValueError as exc:
        return jsonify(error=str(exc)), 400
    except StaleReview:
        return jsonify(error='공고 근거나 검토 내역이 바뀌었습니다. 새로고침 후 확인해 주세요.'), 409
    return jsonify(ok=True)


@bp.route('/api/crawl/status')
@admin_required
@legacy_staff_required
def api_crawl_status():
    """최근 크롤링 상태 조회"""
    try:
        scheduler = getattr(current_app, 'crawler_scheduler', None)
        is_running = scheduler.is_crawling if scheduler else False
        progress = scheduler.crawl_progress if scheduler else None

        latest_log = CrawlLog.query.order_by(
            CrawlLog.started_at.desc()).first()
        if latest_log:
            data = latest_log.to_dict()
            data['is_running'] = is_running
            data['progress'] = progress
            return jsonify(data)
        else:
            return jsonify({'message': '크롤링 기록이 없습니다.', 'is_running': is_running, 'progress': progress}), 404
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@bp.route('/api/crawl/site-stats')
@admin_required
@legacy_staff_required
def api_crawl_site_stats():
    """
    사이트별 평균 소요 시간 및 성공률 통계.
    최근 N개 크롤링 로그의 site_results(elapsed_sec 포함)를 집계한다.
    오래된 로그는 elapsed_sec가 없을 수 있으며 해당 기록은 시간 집계에서 제외된다.
    """
    try:
        limit = int(request.args.get('limit', 20))
        logs = CrawlLog.query.filter(
            CrawlLog.site_results.isnot(None)
        ).order_by(CrawlLog.started_at.desc()).limit(limit).all()

        stats = {}  # site_name -> {durations: [], success: 0, fail: 0, timeout: 0}
        for log in logs:
            try:
                site_results = json.loads(log.site_results)
            except Exception:
                continue
            for site_name, r in site_results.items():
                s = stats.setdefault(site_name, {'durations': [], 'success': 0, 'fail': 0})
                if 'elapsed_sec' in r:
                    s['durations'].append(r['elapsed_sec'])
                if r.get('success'):
                    s['success'] += 1
                else:
                    s['fail'] += 1

        result = []
        for site_name, s in stats.items():
            durations = s['durations']
            avg_sec = round(sum(durations) / len(durations), 1) if durations else None
            max_sec = max(durations) if durations else None
            total = s['success'] + s['fail']
            result.append({
                'site': site_name,
                'avg_elapsed_sec': avg_sec,
                'max_elapsed_sec': max_sec,
                'runs_counted': len(durations),
                'success_count': s['success'],
                'fail_count': s['fail'],
                'success_rate': round(s['success'] / total * 100, 1) if total else None,
            })

        # 평균 소요 시간이 긴 순서로 정렬 (느린 사이트를 먼저 보여줌)
        result.sort(key=lambda x: (x['avg_elapsed_sec'] is None, -(x['avg_elapsed_sec'] or 0)))

        return jsonify({'sites': result, 'logs_analyzed': len(logs)})
    except Exception as e:
        return jsonify({'error': str(e)}), 500
