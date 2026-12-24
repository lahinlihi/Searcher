"""로그인 회원 공통 수주 이력. 모든 조회는 로컬 DB만 사용한다."""
from flask import Blueprint, Response, jsonify, render_template, request

import award_db as db
import award_export
import award_queries as queries
from database import Tender
from decorators import admin_required, login_required

bp = Blueprint('awards', __name__)


def _with_links(items):
    """나라장터 크롤러의 000차는 번호만, 정정은 번호-차수로 저장된다."""
    numbers = []
    for row in items:
        no, order = row['notice_no'], row['notice_order']
        if order and order.isdecimal() and order.strip('0') and no:
            no = f'{no}-{order.zfill(3)}'
        numbers.append(no)
    targets = {n for n in numbers if n}
    targets.update(n[:-4] for n in numbers if n.endswith('-000'))
    links = {}
    if targets:
        matches = Tender.query.with_entities(Tender.tender_number, Tender.id, Tender.url).filter(
            Tender.tender_number.in_(targets))
        links = {n: (f'/tender/{tid}', url) for n, tid, url in matches}
    for row, no in zip(items, numbers):
        link = links.get(no) or links.get(no.removesuffix('-000'))
        row['tender_url'] = link[0] if link else None
        if row['kind'] == 'award' and link and (link[1] or '').startswith('https://www.g2b.go.kr/'):
            row['detail_url'] = link[1]


def _page(query, *args):
    try:
        page = int(request.args.get('page', '1'))
        size = int(request.args.get('per_page', '20'))
        company_page = int(request.args.get('company_page', page)) if query is queries.agency else page
    except ValueError:
        return jsonify(error='쪽 번호와 쪽당 건수를 숫자로 입력하세요.'), 400
    if not (1 <= page <= 10_000_000 and 1 <= company_page <= 10_000_000 and 1 <= size <= 100):
        return jsonify(error='쪽 번호와 쪽당 건수(1~100)를 확인하세요.'), 400
    year = request.args.get('year', '')
    minimum = request.args.get('min_amount', '')
    if year and not (len(year) == 4 and year.isascii() and year.isdigit() and year[0] != '0'):
        return jsonify(error='연도를 네 자리 숫자로 입력하세요.'), 400
    if minimum and minimum not in {str(n) for n in (0, *db.AMOUNT_LEVELS)}:
        return jsonify(error='최소 금액은 전체 또는 1·5·10·50억 중에서 선택하세요.'), 400
    export = request.args.get('export', '')
    if export and export != 'csv' and not (export == 'ranking' and query is queries.agency):
        return jsonify(error='내보낼 목록을 확인하세요.'), 400
    if export:
        page = company_page = 1
        size = award_export.LIMIT
    options = dict(year=year, min_amount=int(minimum or 0))
    title = request.args.get('title', '').strip() if query is queries.agency else ''
    if query is queries.projects or title:
        term = args[0] if query is queries.projects else title
        if len(''.join(term.split())) < 2 or '\x00' in term:
            return jsonify(error='사업명을 공백 제외 2글자 이상 입력하세요.'), 400
    if query is queries.agency:
        sort = request.args.get('sort', 'count')
        if sort not in ('count', 'amount'):
            return jsonify(error='업체 순위 정렬 기준을 확인하세요.'), 400
        options.update(company_page=company_page, sort=sort, title=title)
    with db.connect() as c:
        c.execute('BEGIN')
        result = query(c, *args, page, size, **options)
        if result is not None and not export:
            if not result['total']:
                result['range'] = _range_text(_periods(queries.event_ranges(c)))
                if query not in (queries.company, queries.projects) and not title:
                    kind = 'company' if query is queries.companies else 'agency'
                    result['suggestions'] = queries.suggestions(c, kind, args[-1])
            else:
                result['coverage'] = queries.list_coverage(c)
                if query is queries.company:
                    result['event_ranges'] = queries.event_ranges(c)
    if result is None:
        return jsonify(error='해당 사업자번호의 수주 이력이 없습니다.'), 404
    if export:
        kind = {queries.companies: 'companies', queries.agencies: 'agencies'}.get(query, 'events')
        rows = result['items']
        if export == 'ranking':
            kind, rows = 'companies', result['companies']
        return Response(award_export.csv_bytes(kind, rows), content_type='text/csv; charset=utf-8',
                        headers={'Content-Disposition': f'attachment; filename="awards_{kind}.csv"',
                                 'Cache-Control': 'private, no-store'})
    if query in (queries.company, queries.agency, queries.projects):
        items = result['items']
        _with_links(items + [row['award'] for row in items if 'award' in row])
    return jsonify(**result, page=page, per_page=size)


def _periods(ranges):
    periods = {}
    for api, label in [('contract', '계약'), ('award', '낙찰')]:
        if api in ranges:
            start, end = ranges[api]
            periods[label] = (f'{start} ~ {end[5:] if start[:4] == end[:4] else end}'
                              if start else '날짜 미상')
    return periods


def _range_text(periods):
    return ' · '.join(f'{label} {dates}' for label, dates in periods.items())


@bp.get('/awards')
@login_required
def awards():
    with db.connect() as c:
        c.execute('BEGIN')
        ranges = queries.event_ranges(c)
        filling = queries.list_coverage(c) is not None
    periods = _periods(ranges)
    bounds = [int(day[:4]) for pair in ranges.values() for day in pair if day]
    years = range(max(bounds), min(bounds) - 1, -1) if bounds else []
    return render_template('awards.html', periods=periods, range_text=_range_text(periods),
                           years=years, amounts=db.AMOUNT_LEVELS, filling=filling)


@bp.get('/api/awards/companies')
@login_required
def companies():
    return _page(queries.companies, request.args.get('q', '').strip())


@bp.get('/api/awards/projects')
@login_required
def projects():
    return _page(queries.projects, request.args.get('q', '').strip())


@bp.get('/api/awards/agencies')
@login_required
def agencies():
    return _page(queries.agencies, request.args.get('q', '').strip())


@bp.get('/api/awards/company/<bizno>')
@login_required
def company(bizno):
    number = db.bizno(bizno)
    if not number or not number.isdigit():
        return jsonify(error='사업자번호를 확인하세요.'), 400
    return _page(queries.company, number)


@bp.get('/api/awards/agency')
@login_required
def agency():
    code = request.args.get('code', '').strip()
    name = request.args.get('name', '').strip()
    if bool(code) == bool(name):
        return jsonify(error='수요기관 코드나 이름 중 하나를 입력하세요.'), 400
    return _page(queries.agency, code, name)


@bp.get('/api/awards/coverage')
@admin_required
def coverage():
    with db.connect() as c:
        c.execute('BEGIN')
        return jsonify(queries.coverage(c))
