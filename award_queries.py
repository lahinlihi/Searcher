"""수주 이력 조회. 목록은 계약 전체 금액, 업체·기관별 합계는 지분 반영 금액을 쓴다."""
from datetime import date, timedelta

from award_db import bizno


def _rows(c, sql, params):
    return [dict(r) for r in c.execute(sql, params)]


def coverage(c):
    report = {}
    for api in ('award', 'contract'):
        rows = c.execute("""SELECT * FROM award_fetch_windows WHERE api=?
                            ORDER BY started_at DESC, rowid DESC""", (api,)).fetchall()
        saved = sorted((r['window_start'], r['window_end']) for r in rows if r['rows_saved'] or r['has_saved'])
        ranges = []
        for start, end in saved:
            if ranges and date.fromisoformat(start) <= date.fromisoformat(ranges[-1][1]) + timedelta(days=1):
                ranges[-1][1] = max(ranges[-1][1], end)
            else:
                ranges.append([start, end])
        table = 'contracts' if api == 'contract' else 'award_results'
        has_data = bool(ranges or c.execute(f'SELECT 1 FROM {table} LIMIT 1').fetchone())
        report[api] = dict(ranges=ranges, has_data=has_data, done=sum(r['status'] == 'done' for r in rows),
                           partial=sum(r['status'] == 'partial' for r in rows),
                           last_run=dict(rows[0]) if rows else None,
                           last_error=next((r['error'] for r in rows if r['error']), None))
    # 기간이 겹치거나 원문을 재판독해도 지금 남은 계약만 한 번 센다.
    report['contract']['unparsed_rows'] = c.execute(
        'SELECT count(*) FROM current_contracts WHERE unparsed=1').fetchone()[0]
    return report


# 검색에 걸린 상호뿐 아니라 그 번호의 모든 이력을 가져온다. 빈 번호는 해당 행에서만 일치한다.
_NUMBER_HITS = """
    UNION SELECT bizno FROM contract_parties WHERE bizno GLOB :prefix
    UNION SELECT winner_bizno FROM award_results WHERE winner_bizno GLOB :prefix
"""
_SEARCH = """
names AS (
    SELECT name FROM award_search_names WHERE kind='company' AND instr(lower(name),lower(:q))
),
hits AS (
    SELECT p.bizno FROM contract_parties p JOIN current_contracts c USING(contract_no)
    WHERE p.name COLLATE NOCASE IN names
    UNION SELECT winner_bizno FROM award_results WHERE winner_name COLLATE NOCASE IN names
    {numbers}
),
"""


_SHARE = "CASE WHEN p.participation='단독' THEN 100 WHEN p.share>0 THEN p.share END"
_ONE_PARTY = """(p.bizno='' OR p.position=(SELECT min(x.position) FROM contract_parties x
                 WHERE x.contract_no=p.contract_no AND x.bizno=p.bizno))"""


def _events(contract_filter, award_filter, prefix='', *, projects=False):
    # 외부 입력은 바인드 변수로만 받는다. 같은 계약·번호가 여러 역할로 올라와도 한 번 센다.
    if projects:
        # 수요기관 목록은 참여 업체 수와 무관하게 계약 한 줄이다. 업체는 쪽을 자른 후 붙인다.
        source = 'current_contracts c'
        party = "'' bizno, '' company_name, '' participation, NULL share, '' role, c.contract_no item_id"
    else:
        source = 'contract_parties p JOIN current_contracts c USING(contract_no)'
        party = f'p.bizno, p.name company_name, p.participation, {_SHARE} share, p.role, p.rowid item_id'
        contract_filter = f'({contract_filter}) AND {_ONE_PARTY}'
    return f"""
    WITH {prefix} entries AS (
        SELECT 'contract' kind, c.contract_no ref, {party},
               c.conclusion_date date, c.name, c.notice_no, '' notice_order,
               CASE WHEN c.total_amount>0 THEN c.total_amount ELSE c.this_term_amount END amount,
               c.method, c.joint_flag, c.detail_url, c.classification_name, '' demand_name,
               c.base_no, c.change_order, c.origin_date
        FROM {source} WHERE {contract_filter}
        UNION ALL
        SELECT 'award', a.notice_no, a.winner_bizno, a.winner_name, '', NULL, '', a.rowid,
               coalesce(nullif(a.final_date,''),substr(a.opening_at,1,10)), a.name, a.notice_no,
               a.notice_order, a.amount, '', '', '', '', a.agency_name, '', 0, ''
        FROM award_results a WHERE {award_filter}
    )
    """


# 지분 미상은 전체 금액을 별도로 집계한다. 전부 미상이면 반영 금액은 NULL이다.
_TOTALS = """
    sum(kind='contract' AND share IS NULL) unknown_count,
    sum(amount) FILTER (WHERE kind='contract' AND share IS NULL) unknown_amount,
    share_total(amount, share) FILTER (WHERE kind='contract')
"""
_SUMMARY = f"""
, ranked AS (
    SELECT *, CASE WHEN bizno='' THEN kind || ':' || item_id ELSE bizno END identity
    FROM entries
), grouped AS (
    SELECT *, row_number() OVER (PARTITION BY identity ORDER BY company_name<>'' DESC,
                                 date DESC, kind DESC, item_id DESC) AS priority FROM ranked
)
SELECT bizno, max(CASE WHEN priority=1 THEN company_name END) name,
       sum(kind='contract') contract_count, sum(kind='award') award_count,
       {_TOTALS} total_amount,
       max(CASE WHEN kind='contract' THEN date END) last_contract_date
FROM grouped GROUP BY identity
ORDER BY contract_count DESC, award_count DESC, total_amount DESC, identity
"""
_LIMIT = ' LIMIT :limit OFFSET :offset'


def _page(page, per_page, **values):
    return dict(values, limit=per_page, offset=(page - 1) * per_page)


def _groups(c, sql, params):
    grouped = ' FROM (' + sql + ')'
    rows = _rows(c, 'SELECT *,count(*) OVER() AS matches' + grouped + _LIMIT, params)
    total = rows[0]['matches'] if rows else 0
    if not rows and params['offset']:
        total = c.execute('SELECT count(*)' + grouped, params).fetchone()[0]
    for row in rows:
        del row['matches']
    return rows, total


def companies(c, q, page, per_page):
    q = q.strip()
    if not q:
        return dict(items=[], total=0)
    number = bizno(q)
    params = _page(page, per_page, q=q, prefix=number + '*' if number.isdigit() else None)
    sql = _events("p.bizno IN hits AND (p.bizno<>'' OR instr(lower(p.name),lower(:q)))",
                  "a.winner_bizno IN hits AND (a.winner_bizno<>'' OR instr(lower(a.winner_name),lower(:q)))",
                  _SEARCH.format(numbers=_NUMBER_HITS if number else ''))
    items, total = _groups(c, sql + _SUMMARY, params)
    return dict(items=items, total=total)


def _listing(c, sql, params, *, projects=False):
    total = c.execute(sql + 'SELECT count(*) FROM entries', params).fetchone()[0]
    items = _rows(c, sql + """
        SELECT kind,ref,bizno,company_name,date,name,notice_no,notice_order,amount,
               method,participation,share,role,joint_flag,detail_url,classification_name,
               base_no,change_order,demand_name agency
        FROM entries ORDER BY date DESC,kind DESC,ref DESC,item_id DESC""" + _LIMIT, params)
    contracts = {}
    for row in items:
        row['agencies'] = [row['agency']] if row['agency'] else []
        if row['kind'] == 'contract':
            contracts[row['ref']] = row
            if projects:
                row['parties'] = []
    if contracts:
        refs = tuple(contracts)
        slots = ','.join('?' for _ in refs)
        for ref, name in c.execute(f"""SELECT contract_no,name FROM contract_demand_agencies
                                      WHERE contract_no IN ({slots}) AND name<>'' ORDER BY position""", refs):
            names = contracts[ref]['agencies']
            if name not in names:
                names.append(name)
        for row in contracts.values():
            row['agency'] = ','.join(row['agencies'])
        if projects:
            for party in _rows(c, f"""SELECT p.contract_no,p.bizno,p.name,p.participation,{_SHARE} share,p.role
                                      FROM contract_parties p WHERE p.contract_no IN ({slots})
                                      AND {_ONE_PARTY} ORDER BY p.position""", refs):
                contracts[party.pop('contract_no')]['parties'].append(party)
    return dict(items=items, total=total)


def company(c, number, page, per_page):
    params = _page(page, per_page, bizno=number)
    sql = _events('p.bizno=:bizno', 'a.winner_bizno=:bizno')
    summary = c.execute(sql + _SUMMARY, params).fetchone()
    if not summary:
        return None
    result = _listing(c, sql, params)
    result['summary'] = dict(summary)
    result['by_year'] = _rows(c, sql + f"""
        SELECT substr(origin_date,1,4) year, count(*) count, {_TOTALS} amount
        FROM entries WHERE kind='contract' GROUP BY year ORDER BY year DESC""", params)
    result['top_agencies'] = _rows(c, sql + """
        SELECT d.name, count(DISTINCT e.ref) count FROM entries e
        JOIN contract_demand_agencies d ON e.ref=d.contract_no
        WHERE e.kind='contract' AND d.name<>'' GROUP BY d.name ORDER BY count DESC,d.name LIMIT 5""", params)
    result['top_classifications'] = _rows(c, sql + """
        SELECT classification_name name, count(*) count FROM entries
        WHERE kind='contract' AND classification_name<>'' GROUP BY classification_name
        ORDER BY count DESC,classification_name LIMIT 5""", params)
    return result


def agencies(c, q, page, per_page):
    q = q.strip()
    if not q:
        return dict(items=[], total=0)
    params = _page(page, per_page, q=q)
    # 상세 API의 name과 같은 단위로 찾는다. 기관명에 쉼표가 있어도 나누지 않는다.
    sql = """SELECT name FROM award_search_names n
             WHERE kind='agency' AND instr(lower(name),lower(:q))
               AND (EXISTS (SELECT 1 FROM award_results WHERE agency_name=n.name)
                    OR EXISTS (SELECT 1 FROM contract_demand_agencies d JOIN current_contracts c USING(contract_no)
                               WHERE d.name=n.name))
             ORDER BY name"""
    items, total = _groups(c, sql, params)
    return dict(items=items, total=total)


def agency(c, code, name, page, per_page, *, company_page=None):
    key = 'code' if code else 'name'
    params = _page(page, per_page, agency=code or name)
    demand = f'contract_no IN (SELECT contract_no FROM contract_demand_agencies WHERE {key}=:agency)'
    award = f'a.agency_{key}=:agency'
    result = _listing(c, _events('c.' + demand, award, projects=True), params, projects=True)
    result['company_page'] = company_page or page
    company_params = _page(result['company_page'], per_page, agency=code or name)
    result['companies'], result['company_total'] = _groups(c, _events('p.' + demand, award) + _SUMMARY, company_params)
    return result
