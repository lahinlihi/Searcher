"""로그인한 회원의 일별 활동 집계. URL·검색어·공고 식별자·메모 원문은 저장하지 않는다."""
from collections import Counter
from datetime import date, timedelta
import sqlite3

from flask import Blueprint, current_app, g, jsonify, render_template, request, session

from decorators import login_required, role_forbidden
from access import sharing_scope
import digest_store as store


bp = Blueprint('usage', __name__)
RETENTION = 90

# 화면 이름은 허용 목록에서만 가져온다. 경로와 쿼리 문자열은 집계 키로 쓰지 않는다.
PAGES = {
    'pages.recommendations': '추천공고',
    'pages.search_page': '상세검색',
    'pages.tender_detail': '공고 상세',
    'pages.bookmarks_page': '관심공고',
    'pages.review_tenders_page': '검토공고',
    'pages.cases_page': '놓친 공고',
    'pages.trends': '사업동향',
    'pages.filters_page': '필터관리',
    'pages.logs_page': '수집 로그',
    'pages.quality_page': '수집 품질',
    'pages.conflicts_page': '공고 정보 충돌',
    'pages.settings_page': '설정',
    'auth.my_profile': '내 정보',
    'admin.admin_users_page': '회원관리',
    'digest.preferences_page': '내 메일',
    'digest.report_page': '개인 메일 현황',
    'newsletter.review_page': '뉴스레터 편집실',
    'newsletter.brief_page': '뉴스레터 조건',
    'newsletter.mail_settings_page': '뉴스레터 발송 설정',
    'newsletter.send_page': '뉴스레터 발송',
}
LOGINS = {('auth.login_page', 'POST'), ('auth.auth_kakao_callback', 'GET'),
          ('auth.auth_google_callback', 'GET'), ('auth.auth_naver_callback', 'GET')}
REVIEWS = {('tenders.api_tender_memos', 'POST'), ('reasons.api_tender_reasons', 'PUT'),
           ('tenders.api_dismiss_tender', 'POST')}
ACTIONS = ('visits', 'logins', 'views', 'searches', 'bookmarks', 'reviews')
MAIL = ('accepted', 'received', 'opened', 'total')


def _first_day(today):
    return today - timedelta(days=RETENTION - 1)


def _ensure(c, now):
    c.executescript("""
        CREATE TABLE IF NOT EXISTS usage_daily (
            day TEXT NOT NULL, user_id INTEGER NOT NULL, metric TEXT NOT NULL,
            hits INTEGER NOT NULL, last_seen TEXT NOT NULL,
            PRIMARY KEY(day,user_id,metric)
        ) WITHOUT ROWID;
        CREATE INDEX IF NOT EXISTS usage_user ON usage_daily(user_id);
        CREATE TABLE IF NOT EXISTS usage_coverage (
            id INTEGER PRIMARY KEY CHECK(id=1), tracking_since TEXT NOT NULL
        );
        CREATE TRIGGER IF NOT EXISTS usage_forget_user AFTER DELETE ON users BEGIN
            DELETE FROM usage_daily WHERE user_id=OLD.id;
        END;
    """)
    c.execute("INSERT OR IGNORE INTO usage_coverage VALUES (1,?)", (str(now),))
    c.execute("DELETE FROM usage_daily WHERE day<?", (str(_first_day(now.date())),))


def _action(response):
    """실제로 처리된 요청만 센다. 로그인 성공은 다음 페이지 요청과 구별한다."""
    endpoint, method = request.endpoint, request.method
    if response.status_code == 302 and (endpoint, method) in LOGINS:
        # 기존 계정에 소셜 로그인을 연결한 경우와 실패 리다이렉트를 제외한다.
        if g.user is None and session.get('user_id'):
            return session['user_id'], 'logins'
        return None
    if response.status_code not in (200, 201) or not g.user:
        return None
    # 사용자의 활성 여부는 기록 시점에 SQL에서 확인한다. commit 직후 ORM 재조회를 피한다.
    if method == 'GET' and endpoint in PAGES:
        return session.get('user_id'), endpoint
    if (endpoint, method) == ('tenders.api_tenders', 'GET'):
        # 페이지 번호만으로는 첫 페이지로 돌아가는 동작과 검색 실행을 구별할 수 없다.
        if request.headers.get('X-Usage-Search') == '1' and request.args.get('page', '1') == '1':
            return session.get('user_id'), 'searches'
    if (endpoint, method) == ('bookmarks.api_bookmark_toggle', 'POST'):
        if response.is_json and response.get_json().get('bookmarked') is True:
            return session.get('user_id'), 'bookmarks'
    if (endpoint, method) in REVIEWS:
        return session.get('user_id'), 'reviews'
    return None


def _track(response):
    if not request.endpoint or request.endpoint in ('static', 'usage.page', 'usage.api'):
        return response
    if any('prefetch' in request.headers.get(h, '').lower() for h in ('Purpose', 'Sec-Purpose')):
        return response
    try:
        event = _action(response)
        if event:
            uid, metric = event
            now = store.now_kst()
            with store.connect() as c:
                # 수집 중 쓰기 잠금이 길면 이용자 화면을 지연시키지 않고 이 집계만 건너뛴다.
                c.execute('PRAGMA busy_timeout=35')
                c.execute("""INSERT INTO usage_daily(day,user_id,metric,hits,last_seen)
                             SELECT ?,id,?,1,? FROM users WHERE id=? AND status='active'
                             ON CONFLICT(day,user_id,metric) DO UPDATE SET
                                 hits=hits+1, last_seen=max(last_seen,excluded.last_seen)""",
                          (str(now.date()), metric, str(now), uid))
                c.execute('DELETE FROM usage_daily WHERE day<?', (str(_first_day(now.date())),))
    except sqlite3.Error as exc:
        current_app.logger.warning('서비스 이용 집계 기록 생략 (%s)', type(exc).__name__)
    return response


def install(app):
    if app.extensions.get('usage_monitor'):
        return
    with app.app_context(), store.connect() as c:
        _ensure(c, store.now_kst())
    app.register_blueprint(bp)
    app.after_request(_track)
    app.extensions['usage_monitor'] = True


@bp.before_request
@login_required
def _require_admin():
    if g.user.status != 'active' or g.user.role != 'admin':
        return role_forbidden('admin')


@bp.after_request
def _private(response):
    response.headers['Cache-Control'] = 'private, no-store'
    return response


@bp.get('/admin/usage')
def page():
    return render_template('usage.html')


def _period(args, today):
    if 'start' in args or 'end' in args:
        start = date.fromisoformat(args.get('start', ''))
        end = date.fromisoformat(args.get('end', ''))
        if ('days' in args or str(start) != args['start'] or str(end) != args['end']
                or not _first_day(today) <= start <= end <= today):
            raise ValueError
        return start, end
    days = args.get('days', '7')
    if days not in ('7','30','90'):
        raise ValueError
    return today - timedelta(days=int(days)-1), today


def _report(c, start, end, *, scope):
    since = c.execute('SELECT tracking_since FROM usage_coverage WHERE id=1').fetchone()[0]
    daily = {str(start + timedelta(days=n)): dict(active=0,views=0,searches=0,visits=0)
             for n in range((end-start).days+1)}
    members = {}
    # 같은 발송일 기준으로 메일 현황과 수치가 일치해야 한다. 이메일 주소는 응답에서 뺀다.
    for row in store.member_totals(c, str(start), str(end), scope=scope):
        members[row['user_id']] = {**dict.fromkeys(ACTIONS, 0), 'last_seen': None,
                                  **{k: row[k] for k in ('user_id','name',*MAIL)}}
    menus = Counter()
    users_by_day = set()
    events = c.execute(f"""SELECT d.*,coalesce(nullif(u.nickname,''),u.username) name
                          FROM usage_daily d JOIN users u ON u.id=d.user_id
                          WHERE d.day BETWEEN :start AND :end AND {scope.sql('u.id')}""",
                       dict(scope.params, start=str(start), end=str(end)))
    for row in events:
        uid, day, metric, hits = row['user_id'], row['day'], row['metric'], row['hits']
        # 메일이 없고 현재 정지된 회원도 정지 전의 이용 실적까지 사라지지는 않는다.
        if uid not in members:
            members[uid] = dict(user_id=uid, name=row['name'], last_seen=None,
                                **dict.fromkeys(ACTIONS + MAIL, 0))
        member = members[uid]
        member['last_seen'] = max(member['last_seen'] or '', row['last_seen'])
        if (uid,day) not in users_by_day:
            daily[day]['active'] += 1
            users_by_day.add((uid,day))
        if metric in PAGES:
            menus[PAGES[metric]] += hits
            member['visits'] += hits
            daily[day]['visits'] += hits
            if metric == 'pages.tender_detail':
                member['views'] += hits
                daily[day]['views'] += hits
        elif metric in ACTIONS:
            member[metric] += hits
            if metric == 'searches':
                daily[day]['searches'] += hits
    rows = list(members.values())
    summary = {k: sum(row[k] for row in rows) for k in (*ACTIONS, *MAIL)}
    summary.update(members=len(rows), active=sum(bool(row['last_seen']) for row in rows))
    # 기존 기록은 마지막 열람·현재 남은 관심/메모 수다. 과거 방문 횟수로 합산하지 않는다.
    owned = scope.sql('user_id')
    existing = dict(c.execute(f"""SELECT (SELECT count(*) FROM tender_views WHERE {owned}) AS views,
                            (SELECT count(*) FROM bookmarks WHERE {owned}) AS bookmarks,
                            (SELECT count(*) FROM tender_memos WHERE {owned}) AS memos""",
                              scope.params).fetchone())
    return dict(start=str(start), end=str(end), tracking_since=since, summary=summary,
                daily=[dict(day=k, **v) for k,v in daily.items()], members=rows, existing=existing,
                menus=[dict(name=name, count=n) for name,n in menus.most_common()])


@bp.get('/api/admin/usage')
def api():
    try:
        start, end = _period(request.args, store.now_kst().date())
    except ValueError:
        return jsonify(error='최근 90일 안에서 조회 기간을 선택해 주세요.'), 400
    with store.connect() as c:
        c.execute('BEGIN')
        return jsonify(_report(c, start, end, scope=sharing_scope(g.user.id, conn=c)))
