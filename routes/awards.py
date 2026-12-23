"""로그인 회원 공통 수주 이력. 모든 조회는 로컬 DB만 사용한다."""
from flask import Blueprint, jsonify, render_template, request

import award_db as db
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
    with db.connect() as c:
        c.execute('BEGIN')
        options = {'company_page': company_page} if query is queries.agency else {}
        result = query(c, *args, page, size, **options)
        if result is not None and not result['total']:
            result['range'] = _range_text(_periods(c))
    if result is None:
        return jsonify(error='해당 사업자번호의 수주 이력이 없습니다.'), 404
    if query in (queries.company, queries.agency):
        _with_links(result['items'])
    return jsonify(**result, page=page, per_page=size)


def _periods(c):
    periods = {}
    report = queries.coverage(c)
    for api, label in [('contract', '계약'), ('award', '낙찰')]:
        if not report[api]['has_data']:
            continue
        periods[label] = ', '.join(
            f'{start} ~ {end[5:] if start[:4] == end[:4] else end}'
            for start, end in report[api]['ranges']) or '기간 확인 중'
    return periods


def _range_text(periods):
    return ' · '.join(f'{label} {dates}' for label, dates in periods.items())


@bp.get('/awards')
@login_required
def awards():
    with db.connect() as c:
        periods = _periods(c)
    return render_template('awards.html', periods=periods, range_text=_range_text(periods))


@bp.get('/api/awards/companies')
@login_required
def companies():
    return _page(queries.companies, request.args.get('q', '').strip())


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
        return jsonify(queries.coverage(c))
