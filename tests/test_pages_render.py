"""모든 화면이 새 공통 틀(상단 막대·디자인 규칙)로 오류 없이 열리는지, 메뉴가 권한대로 보이는지."""
import pytest

PAGES = ['/', '/recommendations', '/search', '/trends', '/bookmarks', '/cases', '/review-tenders', '/filters', '/me',
         '/newsletter/review', '/newsletter/send', '/newsletter/brief', '/newsletter/settings',
         '/admin/users', '/settings', '/logs']


@pytest.fixture
def full_app(app):
    from routes.pages import bp as pages_bp
    from routes.tenders import bp as tenders_bp
    from routes.cases import bp as cases_bp
    from routes.bookmarks import bp as bookmarks_bp
    from routes.auth import bp as auth_bp
    from routes.admin import bp as admin_bp
    from routes.filters import bp as filters_bp
    from routes.newsletter import bp as newsletter_bp
    for b in (pages_bp, tenders_bp, cases_bp, bookmarks_bp, auth_bp, admin_bp, filters_bp, newsletter_bp):
        app.register_blueprint(b)
    # app.py 가 등록하는 템플릿 전역·필터의 시험용 대역 (app.py 를 임포트하면 운영 DB·스케줄러가 붙는다)
    from datetime import datetime
    app.jinja_env.globals['now'] = datetime.now
    app.jinja_env.globals['parse_g2b_dt'] = lambda s: None
    app.jinja_env.filters['safe_url'] = lambda u: u or '#'
    app.jinja_env.filters['format_price'] = lambda p: f'{p}원' if p else '미정'
    return app


def _get(client, login, user, path):
    login(user)
    r = client.get(path)
    return r.status_code, r.get_data(as_text=True)


@pytest.mark.parametrize('path', PAGES)
def test_page_renders_with_new_shell(full_app, client, login, make_user, path):
    code, html = _get(client, login, make_user(role='admin'), path)
    assert code == 200, path
    assert 'class="hs-topbar' in html
    assert 'css/hs-theme.css' in html
    assert 'IBM+Plex+Sans+KR' in html


def test_tender_detail_renders_with_new_shell(full_app, client, login, make_user, make_tender):
    t = make_tender(title='교육 운영 용역')
    code, html = _get(client, login, make_user(role='admin'), f'/tender/{t.id}')
    assert code == 200 and 'class="hs-topbar' in html
    assert 'id="notice-evidence"' not in html
    from bs4 import BeautifulSoup
    doc = BeautifulSoup(html, 'html.parser')
    assert len(doc.select('#memos')) == 1 and doc.select_one('#memos #memos-list')


@pytest.mark.parametrize('days, hours, expected', [(10, 2, '예정'), (2, 1, '예정'), (10, 0, '진행중')])
def test_submission_status_respects_start(full_app, client, login, make_user, make_tender, days, hours, expected):
    from datetime import datetime, timedelta
    import json
    from bs4 import BeautifulSoup
    now = datetime.now().replace(second=0, microsecond=0)
    full_app.jinja_env.globals.update(now=lambda: now, parse_g2b_dt=lambda s: datetime.fromisoformat(s) if s else None)
    extra = {'sucsfbidMthdNm': '협상', 'bidBeginDt': (now + timedelta(hours=hours)).isoformat(sep=' ')}
    tender = make_tender(deadline_date=now + timedelta(days=days), extra_data=json.dumps(extra))
    login(make_user())
    doc = BeautifulSoup(client.get(f'/tender/{tender.id}').data, 'html.parser')
    for label in ('제안서 제출', '입찰서 제출'):
        row = doc.select_one('.js-timeline').find(string=label).find_parent(attrs={'data-sort-dt': True})
        assert '개시' in row.text and expected in row.text
        if expected == '예정':
            assert '진행중' not in row.text and 'D-' not in row.text


def test_notice_evidence_on_detail(full_app, client, login, make_user, make_tender):
    import json
    verification = {
        'deadline_source': '본문', 'deadline_evidence': '접수 마감 2027. 2. 8.(월) 10시',
        'budget': 75400000, 'budget_source': '첨부 공고문', 'budget_evidence': '사업비 75,400천원',
        'eligibility_source': '첨부 공고문', 'eligibility': '참가 자격 <중소기업> & 대학',
        'filename': '첨부 <1>.hwp', 'checked_at': '2026-12-14 11:30:00',
    }
    t = make_tender(tender_number='FEED:ptp:2', source_site='포항테크노파크',
                    extra_data=json.dumps({'notice_verification': verification}))
    code, html = _get(client, login, make_user(), f'/tender/{t.id}')
    assert code == 200
    evidence = html.split('id="notice-evidence"')[1].split('</section>')[0]
    for text in ('접수 마감 2027.', '본문', '75,400,000원', '사업비 75,400천원', '첨부 공고문',
                 '참가 자격 &lt;중소기업&gt; &amp; 대학', '첨부 &lt;1&gt;.hwp', '2026-12-14 11:30:00'):
        assert text in evidence


def test_notice_audit_links_only_for_admin(full_app, client, login, make_user):
    _, html = _get(client, login, make_user(), '/logs')
    assert 'id="notice-audit"' not in html
    code, html = _get(client, login, make_user(role='admin'), '/logs')
    assert code == 200
    assert html.index('id="collection-health"') < html.index('id="notice-audit"')
    assert 'id="collection-search"' in html and 'id="collection-filter"' in html
    assert '72시간' in html and '자동 점검' in html
    audit = html.split('id="notice-audit"', 1)[1]
    assert audit.index('id="audit-queue"') < audit.index('</summary>') < audit.index('id="audit-queue-details"')
    assert html.index('id="notice-audit"') < html.index('id="logs-list"')
    assert 'https://www.data.go.kr/data/15159012/openapi.do' in html
    assert 'https://www.data.go.kr/data/15125364/openapi.do' in html


def test_feed_does_not_advertise_closed_or_replaced_as_open(full_app, client, login, make_user, make_tender):
    from market.trends import _stage
    t = make_tender(tender_number='FEED:ptp:1', source_site='포항테크노파크',
                    title='[취소공고 후 신규공고] 테스트 사업', extra_data='{"application_status":"접수마감"}')
    code, html = _get(client, login, make_user(), f'/tender/{t.id}')
    assert code == 200 and '접수마감' in html and '입찰 진행 중' not in html
    assert '입찰보증서 접수' not in html and '입찰서 제출' not in html and '접수 마감' in html
    assert '>취소공고<' not in html and _stage(t) is None
    assert 'deadlineIso: ""' in html and t.to_dict()['application_closed']
    assert client.get('/api/tenders').json['total'] == 0
    assert client.get('/api/tenders?include_expired=1').json['total'] == 1


def test_seoul_opening_and_kocca_deadline_are_dates(full_app, client, login, make_user, make_tender):
    from datetime import datetime
    user = make_user()
    t = make_tender(source_site='서울특별시 입찰공고', opening_date=datetime(2099, 3, 2), deadline_date=None)
    code, html = _get(client, login, user, f'/tender/{t.id}')
    assert code == 200 and '03/02 00:00' not in html and '2099.03.02 00:00' not in html
    t = make_tender(source_site='한국콘텐츠진흥원', deadline_date=datetime(2099, 3, 2, 23, 59, 59))
    code, html = _get(client, login, user, f'/tender/{t.id}')
    assert code == 200 and '23:59' not in html and '알리오 목록' not in html


@pytest.mark.parametrize('hour, minute, second, date_only', [(23, 59, 59, True), (10, 0, 0, False)])
def test_alio_shows_only_known_deadlines(full_app, client, login, make_user, make_tender,
                                        hour, minute, second, date_only):
    from datetime import datetime
    deadline = datetime(2099, 4, 1, hour, minute, second)
    t = make_tender(source_site='알리오 공공기관 입찰공고', deadline_date=deadline)
    code, html = _get(client, login, make_user(), f'/tender/{t.id}')
    assert code == 200
    if date_only:
        assert '23:59' not in html and '마감 시각은 원문' in html
        assert 'deadlineIso: ""' in html and t.to_dict()['deadline_date'] == '2099-04-01'
    else:
        assert '04/01 10:00' in html and '2099-04-01T10:00:00' in html
        assert t.to_dict()['deadline_date'] == deadline.isoformat()


def test_cancelled_notice_never_has_live_countdown(full_app, client, login, make_user, make_tender):
    from datetime import datetime
    t = make_tender(title='용역', status='취소공고', deadline_date=datetime(2099, 1, 1))
    code, html = _get(client, login, make_user(), f'/tender/{t.id}')
    assert code == 200 and '취소된 공고입니다' in html and 'deadlineIso: ""' in html
    assert '입찰 진행 중' not in html


def test_login_page_renders(full_app, client):
    r = client.get('/login')
    assert r.status_code == 200 and 'css/hs-theme.css' in r.get_data(as_text=True)


def _menu_links(html):
    import re
    start = html.index('class="hs-topbar')
    end = html.index('</header>', start)
    return set(re.findall(r'href="(/[^"#?]*)"', html[start:end]))


def _room_tabs(html):
    """화면 위 '방' 탭: (묶음 이름, [(주소, 이름, 지금 방인가)])"""
    import re
    if 'class="hs-rooms"' not in html:
        return None, []
    part = html[html.index('class="hs-rooms"'):]
    part = part[:part.index('</nav>')]
    name = re.search(r'aria-label="([^"]+)"', part).group(1)
    tabs = [(m.group(2), re.sub(r'<[^>]+>|\s+', '', m.group(3)), 'active' in m.group(1))
            for m in re.finditer(r'<a class="(hs-tab[^"]*)" href="([^"]+)"[^>]*>(.*?)</a>', part, re.S)]
    return name, tabs


NEWSLETTER = ['/newsletter/review', '/newsletter/brief', '/newsletter/settings', '/newsletter/send']
OPS = ['/admin/users', '/settings/goods', '/settings', '/logs', '/quality', '/conflicts']


def test_nav_has_one_entry_per_hub(full_app, client, login, make_user):
    """관리 메뉴에서 고르는 것은 '편집실' 하나, '운영' 하나다. 그 안의 방은 메뉴에 늘어놓지 않는다."""
    base = {'/', '/recommendations', '/search', '/bookmarks', '/cases', '/review-tenders'}
    inner = {'/newsletter/brief', '/newsletter/settings', '/newsletter/send', '/settings', '/logs'}

    _, html = _get(client, login, make_user(role='user'), '/')
    links = _menu_links(html)
    assert base <= links and '/newsletter/review' not in links and '/filters' in links
    assert not (({'/admin/users'} | inner) & links)

    _, html = _get(client, login, make_user(role='moderator'), '/')
    links = _menu_links(html)
    assert {'/admin/users', '/newsletter/review', '/filters'} <= links and not (inner & links)

    _, html = _get(client, login, make_user(role='admin'), '/')
    links = _menu_links(html)
    assert {'/admin/users', '/newsletter/review', '/filters'} <= links and not (inner & links)
    head = html[html.index('class="hs-topbar'):html.index('</header>')]
    assert head.count('>편집실<') == 2 and head.count('>운영<') == 2          # 넓은 화면 메뉴 + 휴대폰 메뉴에 하나씩


@pytest.mark.parametrize('path', NEWSLETTER)
def test_member_denied_newsletter_has_no_menu_or_steps(full_app, client, login, make_user, path):
    code, html = _get(client, login, make_user(), path)
    assert code == 403 and '팀장 또는 총괄 관리자만 볼 수 있습니다.' in html
    assert '/newsletter/review' not in _menu_links(html)
    assert _room_tabs(html) == (None, [])
    if path == '/newsletter/review':
        assert '편집실은 팀장 또는 총괄 관리자만 볼 수 있습니다.' in html


@pytest.mark.parametrize('path', NEWSLETTER)
@pytest.mark.parametrize('role', ['admin', 'moderator'])
def test_newsletter_rooms_are_tabs_in_one_hub(full_app, client, login, make_user, path, role):
    """편집실 안의 방 네 개: 편집실 → 입찰동향 조건 → 발송 설정 → 발송. 어느 방에서나 같은 탭이 보인다."""
    _, html = _get(client, login, make_user(role=role), path)
    name, tabs = _room_tabs(html)
    assert name == '편집실'
    assert [(href, label) for href, label, _ in tabs] == [
        ('/newsletter/review', '1편집실'), ('/newsletter/brief', '2입찰동향조건'),
        ('/newsletter/settings', '3발송설정'), ('/newsletter/send', '4발송')]
    assert [href for href, _, on in tabs if on] == [path]
    head = html[html.index('class="hs-topbar'):html.index('</header>')]
    assert 'href="/newsletter/review" class="active"' in head               # 메뉴의 '편집실'이 켜져 있다


@pytest.mark.parametrize('path', OPS)
def test_ops_rooms_are_tabs_in_one_hub(full_app, client, login, make_user, path):
    _, html = _get(client, login, make_user(role='admin'), path)
    name, tabs = _room_tabs(html)
    assert name == '운영'
    assert [(href, label) for href, label, _ in tabs] == [
        ('/admin/users', '회원관리'), ('/settings/goods', '물품·공사설정'), ('/settings', '설정'), ('/logs', '로그'),
        ('/quality', '수집품질'), ('/conflicts', '공고정보충돌')]
    assert [href for href, _, on in tabs if on] == [path]
    head = html[html.index('class="hs-topbar'):html.index('</header>')]
    assert 'href="/admin/users" class="active"' in head


def test_role_labels_actions_and_denials(full_app, client, login, make_user):
    member, lead, owner = [make_user(role) for role in ('user', 'moderator', 'admin')]
    for user, label in [(member, '일반회원'), (lead, '팀장'), (owner, '총괄 관리자')]:
        code, html = _get(client, login, user, '/me')
        assert code == 200 and f'>{label}</span>' in html
    code, html = _get(client, login, member, '/admin/users')
    message = '회원관리는 팀장 또는 총괄 관리자만 볼 수 있습니다.'
    assert code == 403 and message in html
    assert client.get('/api/admin/users').json['error'] == message
    assert client.get('/api/newsletter/runs').json['error'] == '팀장 또는 총괄 관리자만 볼 수 있습니다.'
    code, html = _get(client, login, lead, '/settings')
    assert code == 403 and '설정은 총괄 관리자만 볼 수 있습니다.' in html
    path = f'/api/admin/users/{member.id}/role'
    denied = client.post(path, json={'role': 'admin'})
    assert denied.status_code == 403 and '총괄 관리자만' in denied.json['error']
    assert member.role == 'user'
    code, html = _get(client, login, owner, '/admin/users')
    assert code == 200
    for role, label in [('moderator', '팀장으로'), ('admin', '총괄 관리자로'), ('user', '일반회원으로')]:
        assert label + ' 변경' in html
        changed = client.post(path, json={'role': role})
        assert changed.status_code == 200 and changed.json['role'] == role
        assert label in changed.json['message']


def test_admin_reports_use_the_same_denial_on_page_and_api(full_app, client, login, make_user):
    from routes import digest
    import usage_monitor
    full_app.register_blueprint(digest.bp)
    full_app.register_blueprint(usage_monitor.bp)
    login(make_user('moderator'))
    for path, name in [('/admin/usage', '서비스 이용 현황'), ('/admin/digest', '개인 메일 현황')]:
        page, api = client.get(path), client.get('/api' + path)
        assert page.status_code == api.status_code == 403
        assert api.json['error'] == f'{name}은 총괄 관리자만 볼 수 있습니다.'
        assert api.json['error'] in page.get_data(as_text=True)


def test_ops_tabs_show_only_rooms_the_role_can_open(full_app, client, login, make_user):
    _, html = _get(client, login, make_user(role='moderator'), '/admin/users')
    name, tabs = _room_tabs(html)
    assert name == '운영' and [href for href, _, _ in tabs] == ['/admin/users', '/settings/goods']


def test_pages_outside_hubs_have_no_room_tabs(full_app, client, login, make_user):
    u = make_user(role='admin')
    for path in ('/', '/search', '/bookmarks', '/filters', '/cases', '/me'):
        _, html = _get(client, login, u, path)
        assert _room_tabs(html) == (None, []), path


def test_detail_shows_score_parts_and_agency_mark_separately(full_app, client, login, make_user, make_prefs,
                                                           make_tender, add_mark, fake_model):
    """상세 화면: 점수 구성은 키워드·유형 / (사례가 있으면) 닮음. 발주처는 점수 밖의 표시로 따로 나온다."""
    u = make_user(); make_prefs(u, interest=['교육'])
    add_mark(u, '후순위기관', 'low')
    add_mark(u, '중점기관', 'key')

    def side(t):
        _, html = _get(client, login, u, f'/tender/{t.id}')
        part = html[html.index('id="fit-panel"'):]
        return part[:part.index('</section>')]        # 나와 맞는 정도는 히어로 아래 전체 폭 섹션

    low = side(make_tender(title='AI 교육 운영 용역', agency='후순위기관'))
    assert '왜 이 점수?' in low and '후순위 발주처' in low and '중점 발주처' not in low
    assert '>기관<' not in low and '아직 반영되지 않음' in low        # 담은 공고가 5건 미만이라 닮음은 계산 전이다
    assert 'hs-gauge' in low and 'linear-gradient' not in low         # 단색 게이지
    # '왜 이 점수?' 는 접혀 있다가 눌러야 펴진다 (details 에 open 속성이 없다)
    assert '<details class="hs-why-fold">' in low and '<summary class="hs-why-sum">' in low
    assert low.index('hs-gauge') < low.index('hs-why-fold') < low.index('아직 반영되지 않음')
    assert '발주처 +' not in low and '발주처 −' not in low            # 점수에 더하거나 빼는 숫자는 없다

    key = side(make_tender(title='AI 교육 운영 용역', agency='중점기관'))
    assert '중점 발주처' in key and '후순위 발주처' not in key

    plain = side(make_tender(title='AI 교육 운영 용역', agency='다른기관'))
    assert '중점 발주처' not in plain and '후순위 발주처' not in plain


def test_detail_has_reason_chips_and_flag_line(full_app, client, login, make_user, make_prefs, make_tender, fake_model):
    """상세 화면: 메모 옆에 이유 칩 자리가 있고, 켜 둔 규칙에 걸린 공고에는 '자격 확인 필요' 줄이 나온다."""
    import reasons as RS
    from routes.reasons import bp as reasons_bp
    full_app.register_blueprint(reasons_bp)
    u = make_user(); make_prefs(u, interest=['교육'])
    RS.add_rule(u.id, 'license', ['국외연수'])
    _, html = _get(client, login, u, f"/tender/{make_tender(title='교육 국외연수 운영').id}")
    assert 'id="reason-chips"' in html and 'id="review-btn"' in html      # 메모 옆 '검토 결과' 버튼과 작은 창
    assert '자격 확인 필요: 업종·등록 요건' in html
    _, html = _get(client, login, u, f"/tender/{make_tender(title='교육 운영 용역').id}")
    assert 'id="reason-chips"' in html and '자격 확인 필요:' not in html      # 안내 문구에는 이 말이 있고, 표시 줄은 없다


def test_filters_page_has_reason_rules_section(full_app, client, login, make_user):
    _, html = _get(client, login, make_user(role='admin'), '/filters')
    for i in ('id="reason-rules"', 'id="reason-candidates"', 'id="reason-rule-list"', 'id="reason-memo-backlog"'):
        assert i in html, i
    assert '표시만 붙고 점수와 순서는 바뀌지 않습니다' in html and '내 화면에만 적용' in html


def test_cases_page_has_no_sort_switch(full_app, client, login, make_user):
    _, html = _get(client, login, make_user(role='admin'), '/cases')
    assert 'id="sort-toggle"' not in html
    assert '제목을 비교할 수 있는 사례가 5건 이상' in html and '절반' in html


def test_filters_page_has_mark_choice(full_app, client, login, make_user):
    _, html = _get(client, login, make_user(role='admin'), '/filters')
    assert 'id="agency-mark-key"' in html and 'id="agency-mark-low"' in html
    assert 'agency-adjust-input' not in html and 'agency-weight-selector' not in html


def test_existing_badge_ids_kept(full_app, client, login, make_user):
    _, html = _get(client, login, make_user(role='admin'), '/')
    for i in ('id="memo-badge"', 'id="nl-badge"', 'id="nav-search-input"'):
        assert i in html, i

def test_partner_card_for_both_sources(full_app, make_user, make_tender, client, login):
    from tests.test_search_sources import pair
    from bs4 import BeautifulSoup

    portal, board = pair(make_tender)
    user = make_user()
    for row, other in ((portal, board), (board, portal)):
        status, html = _get(client, login, user, '/tender/'+str(row.id))
        assert status==200
        detail = BeautifulSoup(html,'html.parser')
        panel = detail.select_one('#notice-sources')
        assert panel and '18:00' in panel.get_text() and '23:59' not in panel.get_text()
        links = [a['href'] for a in panel.select('a')]
        assert row.url in links and other.url in links and '/tender/'+str(other.id) in links
        assert any('18:00' in k.get_text() for k in detail.select('.hs-kpi-value'))
        assert '23:59:59' not in html

def test_source_card_warns_on_two_recorded_hours(full_app, make_user, make_tender, client, login):
    from datetime import datetime,timedelta
    at=(datetime.now()+timedelta(days=10)).replace(hour=10,minute=0,second=0,microsecond=0)
    common = dict(agency='한국지능정보사회진흥원')
    gov = make_tender(title='공공 AI 서비스 성과관리 용역',deadline_date=at, **common)
    make_tender(title='[조달입찰공고] 공공 AI 서비스 성과관리 용역',deadline_date=at.replace(hour=0),
                source_site=common['agency'],**common)
    status, html=_get(client,login,make_user(),f'/tender/{gov.id}')
    assert status == 200 and '출처별 마감 시각이 다릅니다' in html


@pytest.mark.parametrize('role', ['user', 'moderator', 'admin'])
def test_recommendations_home_and_trends_nav(full_app, client, login, make_user, role):
    from bs4 import BeautifulSoup

    user = make_user(role)
    labels = [('추천공고', '/recommendations'), ('상세검색', '/search')]
    for path, active, content in [
        ('/', '/recommendations', '.hs-dash'),
        ('/recommendations', '/recommendations', '.hs-dash'), ('/search', '/search', '#search-results'),
    ]:
        code, html = _get(client, login, user, path)
        doc = BeautifulSoup(html, 'html.parser')
        assert code == 200 and doc.select_one(content)
        nav = doc.select_one('.hs-nav')
        assert [(a.get_text(strip=True), a['href']) for a in nav.select('a')[:2]] == labels
        assert bool(doc.select_one('a[href="/trends"]')) == (role == 'admin')
        assert [a['href'] for a in nav.select('.active[aria-current="page"]')] == [active]
        assert doc.select_one('.hs-logo')['href'] == '/'
    assert not doc.select('.scrollable-results, #pagination.sticky')
    assert doc.select_one('#search-results #results-container')
    code, filters = _get(client, login, user, '/filters')
    assert code == 200 and 'id="filter-save-bar"' in filters
    assert "window.location.href = '/recommendations'" not in filters


def test_trend_link_keeps_options_for_admin(full_app, client, make_user, login):
    from bs4 import BeautifulSoup
    login(make_user('admin'))
    response = client.get('/?view=topics&days=30', follow_redirects=True)
    assert response.request.path == '/trends'
    assert response.request.args.to_dict() == {'view': 'topics', 'days': '30'}
    doc = BeautifulSoup(response.data, 'html.parser')
    assert doc.select_one('#trends')
    assert doc.select_one('a[href="/trends"][aria-current="page"]')
    assert client.get('/api/trends').status_code == 200


@pytest.mark.parametrize('role,status', [
    ('user', 'active'), ('moderator', 'active'), ('admin', 'suspended'), ('admin', 'pending')
])
def test_trends_not_exposed_through_direct_requests(full_app, client, login, make_user, role, status):
    from database import db
    from market.visibility import visibility_settings
    user = make_user(role)
    user.status = status
    db.session.commit()
    login(user)
    assert '사업동향' not in client.get('/?view=topics&days=7', follow_redirects=True).get_data(as_text=True)
    response = client.get('/trends?view=topics')
    assert response.status_code == 403
    assert '추천공고' in response.get_data(as_text=True)
    message = '사업동향은 총괄 관리자만 볼 수 있습니다.'
    assert message in response.get_data(as_text=True)
    api = client.get('/api/trends?role=admin')
    assert api.status_code == 403 and api.json['error'] == message
    assert client.put('/api/trends/preferences', json=dict(fields=[], keywords=['교육'])).status_code == 403
    assert client.put('/api/trends/hidden-topics', json=dict(topic='운영', hidden=True)).status_code == 403
    settings = visibility_settings(user.id, False)
    assert settings['keywords'] == settings['hidden_topics'] == []


def test_trends_access_revoked_without_new_login(full_app, client, make_user, login):
    from database import db
    user = make_user('admin')
    login(user)
    assert client.get('/api/trends').status_code == 200
    user.role = 'moderator'
    db.session.commit()
    assert client.get('/api/trends').status_code == 403
    assert client.get('/trends').status_code == 403
    assert client.get('/search').status_code == 200


def test_missing_page_and_api_have_different_404_responses(full_app, client, login, make_user):
    for user in (None, make_user()):
        if user:
            login(user)
        page = client.get('/없는-화면')
        assert page.status_code == 404 and page.mimetype == 'text/html'
        html = page.get_data(as_text=True)
        assert '페이지를 찾을 수 없습니다' in html and 'class="hs-topbar' in html
        assert 'href="/"' in html and '홈으로 돌아가기' in html
        api = client.get('/api/no-such-endpoint')
        assert api.status_code == 404 and api.json == {'error': 'Not found'}


def test_evidence_explanation_uses_current_setting(full_app, client, login, make_user,
                                                   make_tender, make_prefs, monkeypatch):
    import relevance
    monkeypatch.setattr(relevance, 'blend_mode', lambda: relevance.BLEND_EVIDENCE)
    user = make_user()
    make_prefs(user, interest=['교육'])
    tender = make_tender(title='교육 운영 용역')
    for path in ('/cases', '/filters', f'/tender/{tender.id}'):
        code, html = _get(client, login, user, path)
        assert code == 200
        assert '1건부터' in html and '사례가 늘수록' in html
        assert '5건 이상 담으면' not in html


def test_review_badges_link_to_unread_and_keep_default_menu(full_app, client, login, make_user):
    from bs4 import BeautifulSoup
    code, html = _get(client, login, make_user(), '/review-tenders?filter=unread')
    doc = BeautifulSoup(html, 'html.parser')
    assert code == 200
    assert doc.select_one('.hs-nav a[href="/review-tenders"][aria-current="page"]')
    for selector in ('.hs-nav #memo-badge', '#mobile-menu #memo-badge-mobile'):
        badge = doc.select_one(selector)
        assert badge and badge.name == 'a' and badge['href'] == '/review-tenders?filter=unread'
        assert 'hidden' in badge['class'] and '미열람' in badge['aria-label']
    assert len(doc.select('.sort-btn.hs-btn')) == 3


@pytest.mark.parametrize('role', ['user', 'admin'])
def test_mobile_menu_includes_all_permitted_links_and_unread_count(full_app, client, login, make_user, role):
    from bs4 import BeautifulSoup
    code, html = _get(client, login, make_user(role), '/bookmarks')
    assert code == 200
    page = BeautifulSoup(html, 'html.parser')
    drawer = page.select_one('#mobile-menu')
    links = [a['href'] for a in drawer.select('a')]
    assert len(links) == len(set(links))
    assert {a['href'] for a in page.select('.hs-nav a')} <= set(links)
    assert '/awards' in links and ('/trends' in links) == (role == 'admin')
    assert drawer.select_one('a[aria-current="page"]')['href'] == '/bookmarks'
    assert page.select_one('#mobile-menu-btn #memo-badge-toggle.hidden')


@pytest.mark.parametrize('site,method', [('중소벤처 24', '정보'), ('서울특별시', '공시공고'), ('강원도', '미확인')])
def test_support_detail_uses_application_words_and_omits_empty_bid_tables(
        full_app, client, login, make_user, make_tender, site, method):
    from bs4 import BeautifulSoup
    tender = make_tender(title='기업 성장 지원사업', source_site=site, bid_method=method,
                         estimated_price=30000000, is_sme_only=(site == '중소벤처 24'),
                         extra_data='{"notice_verification":{"eligibility":"관내 기업"}}')
    code, html = _get(client, login, make_user(), f'/tender/{tender.id}')
    assert code == 200
    page = BeautifulSoup(html, 'html.parser')
    assert '신청 마감' in page.select_one('.hs-dfacts').text
    assert '신청 접수 마감' in page.select_one('.js-timeline').text
    assert '관내 기업' in page.select_one('#notice-evidence').text
    text = page.select_one('main').text
    for placeholder in ('입찰 진행 중', '입찰서 제출', '입찰 조건', '입찰방식', '낙찰방법', '해당사항 없음', '투찰 비율 계산기'):
        assert placeholder not in text
    if site == '중소벤처 24':
        assert '중소기업 전용' in text


def test_support_detail_keeps_meaningful_application_fields(full_app, client, login, make_user, make_tender):
    from bs4 import BeautifulSoup
    tender = make_tender(title='기업 성장 지원사업', source_site='서울시', bid_method='사업공고',
                         extra_data='{"bidMethdNm":"온라인 접수", "srvceDivNm":"창업 지원"}')
    code, html = _get(client, login, make_user(), f'/tender/{tender.id}')
    assert code == 200
    text = BeautifulSoup(html, 'html.parser').select_one('main').text
    assert '신청 조건' in text and '신청 방식' in text and '온라인 접수' in text
    assert '입찰 조건' not in text and '입찰방식' not in text


def test_detail_shows_only_sections_with_evidence(full_app, client, login, make_user, make_tender):
    from bs4 import BeautifulSoup
    user = make_user()

    def detail(method, extra):
        tender = make_tender(title='지역 문화 행사', source_site='경상북도', bid_method=method, extra_data=extra)
        code, html = _get(client, login, user, f'/tender/{tender.id}')
        assert code == 200
        return BeautifulSoup(html, 'html.parser').select_one('main').text

    empty = detail('공시공고', '{"bidMethdNm":" ", "sucsfbidMthdNm":"해당사항 없음"}')
    assert '입찰방식' not in empty and '참가자격' not in empty
    missing = detail(None, '{"sucsfbidMthdNm":null, "arsltCmptYn":null}')
    assert '입찰 조건' not in missing and '참가자격' not in missing
    regional = detail('미확인', '{"rgnLmtBidLocplcJdgmBssNm":"경북"}')
    assert '지역제한' in regional and '경북' in regional and '입찰 조건' not in regional
    direct = detail('수의계약', '{}')
    assert '입찰방식' in direct and '수의계약' in direct and '참가자격' not in direct
    award = detail(None, '{"sucsfbidMthdNm":"협상에 의한 계약","sucsfbidLwltRate":"85"}')
    assert '낙찰방법' in award and '하한율 85%' in award and '참가자격' not in award
    both = detail('수의계약', '{"arsltCmptYn":"N","indstrytyLmtYn":"Y","bidMethdNm":"전자입찰"}')
    assert '입찰 조건 · 참가자격' in both and '전자입찰' in both
    assert '실적제한 없음' in both and '투찰제한' in both


def test_case_comparison_explains_use_and_keeps_window_in_details(full_app, client, login, make_user):
    from bs4 import BeautifulSoup
    _, html = _get(client, login, make_user(), '/cases')
    page = BeautifulSoup(html, 'html.parser')
    header = page.select_one('#eval-run').find_parent(class_='card-header').text
    assert '관심공고' in header and '더 위' in header and '7일' not in header
    assert '앞뒤 7일' in page.select_one('details#eval-details').text


def test_review_helpers_describe_actual_visibility(full_app, client, login, make_user, make_tender):
    from bs4 import BeautifulSoup
    from database import Company, db
    user = make_user()
    login(user)

    def main(path):
        return BeautifulSoup(client.get(path).data, 'html.parser').select_one('main')

    assert '모든 회원' in main('/review-tenders').text
    company = Company(name='A', slug='a', plan_code='basic', seat_limit=5)
    db.session.add(company)
    db.session.commit()
    assert '나만' in main('/review-tenders').text
    user.company_id = company.id
    db.session.commit()
    review = main('/review-tenders')
    assert '같은 회사' in review.text and '공유 메모' in review.text
    bookmark = main('/bookmarks').select_one('#bookmark-label-help').text
    assert '나만' in bookmark and '검토 표시' in bookmark and '이 목록에서만' in bookmark
    detail = main(f'/tender/{make_tender().id}')
    helper = detail.select_one('#' + detail.select_one('#review-btn')['aria-describedby']).text
    assert '나만' in helper and '자격' in helper and '참여' in helper
