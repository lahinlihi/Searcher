"""수주 이력 조회. 목록은 계약 전체 금액, 업체·기관별 합계는 지분 반영 금액을 쓴다."""
from datetime import date, timedelta

from award_db import AWARD_DATE, CONTRACT_AMOUNT, bizno


def _rows(c, sql, params):
    return [dict(r) for r in c.execute(sql, params)]


def event_ranges(c):
    """날짜 인덱스 양끝을 별도로 찾아 빈 날짜는 건너뛴다. 등록 기간과 구분한다."""
    result = {}
    for api, source, field in [('contract', 'contracts c', 'c.conclusion_date'),
                               ('award', 'award_results a', AWARD_DATE)]:
        def bound(direction):
            row = c.execute(f"""SELECT {field} FROM {source} WHERE {field}>''
                                ORDER BY {field} {direction} LIMIT 1""").fetchone()
            return row[0] if row else None

        start = bound('ASC')
        if start or c.execute(f'SELECT 1 FROM {source} LIMIT 1').fetchone():
            result[api] = (start, bound('DESC'))
    return result


def coverage(c):
    dates = event_ranges(c)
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
        latest = dict(rows[0]) if rows else None
        if latest:
            latest.pop('settlement_key', None)
        report[api] = dict(
            ranges=ranges, event_range=dates.get(api), has_data=bool(ranges or api in dates),
            done=sum(r['status'] == 'done' for r in rows),
            settled_short=sum(r['status'] == 'done' and
                              (r['rows_saved'] or 0) + r['skipped_rows'] < (r['total_count'] or 0) for r in rows),
            partial=sum(r['status'] == 'partial' for r in rows),
            last_run=latest, last_error=next((r['error'] for r in rows if r['error']), None))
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


# 현재 차수를 먼저 정한 뒤 같은 기본번호의 다른 버전만 역순으로 확인한다.
# CROSS JOIN으로 사업자번호 전체 대신 해당 기본번호의 짧은 차수 목록부터 읽는다.
_SHARE = """CASE WHEN p.participation='단독' THEN 100 WHEN p.share>0 THEN p.share
    WHEN p.bizno<>'' AND c.base_no<>'' THEN (
        SELECT x.share FROM contracts v CROSS JOIN contract_parties x ON x.contract_no=v.contract_no
        WHERE v.base_no=c.base_no AND v.contract_no<>c.contract_no AND x.bizno=p.bizno AND x.share>0
        ORDER BY v.change_order DESC,v.registered_at DESC,v.contract_no DESC LIMIT 1
    ) END"""
_ONE_PARTY = """(p.bizno='' OR p.position=(SELECT min(x.position) FROM contract_parties x
                 WHERE x.contract_no=p.contract_no AND x.bizno=p.bizno))"""


def _events(contract_filter, award_filter, prefix='', *, projects=False):
    # 외부 입력은 바인드 변수로만 받는다. 같은 계약·번호가 여러 역할로 올라와도 한 번 센다.
    if projects:
        # 수요기관 목록은 참여 업체 수와 무관하게 계약 한 줄이다. 업체는 쪽을 자른 후 붙인다.
        source = 'current_contracts c'
        party = ("'' bizno, '' company_name, '' participation, NULL share, "
                 "NULL raw_share, '' role, c.contract_no item_id")
    else:
        source = 'contract_parties p JOIN current_contracts c USING(contract_no)'
        party = (f'p.bizno, p.name company_name, p.participation, {_SHARE} share, '
                 'p.share raw_share, p.role, p.rowid item_id')
        contract_filter = f'({contract_filter}) AND {_ONE_PARTY}'
    return f"""
    WITH {prefix} entries AS (
        SELECT 'contract' kind, c.contract_no ref, {party},
               c.conclusion_date date, c.name, c.notice_no, '' notice_order,
               {CONTRACT_AMOUNT} amount,
               c.method, c.joint_flag, c.detail_url, c.classification_name, '' demand_name,
               c.base_no, c.change_order, c.origin_date
        FROM {source} WHERE ({contract_filter})
            AND (:year='' OR substr(c.conclusion_date,1,4)=:year)
            AND (:min_amount=0 OR {CONTRACT_AMOUNT}>=:min_amount*100000000)
        UNION ALL
        SELECT 'award', a.notice_no, a.winner_bizno, a.winner_name, '', NULL, NULL, '', a.rowid,
               {AWARD_DATE}, a.name, a.notice_no,
               a.notice_order, a.amount, '', '', '', '', a.agency_name, '', 0, ''
        FROM award_results a WHERE ({award_filter})
            AND (:year='' OR substr({AWARD_DATE},1,4)=:year)
            AND (:min_amount=0 OR a.amount>=:min_amount*100000000)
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
    SELECT kind, item_id, bizno, company_name, date, amount, share,
           CASE WHEN bizno='' THEN kind || ':' || item_id ELSE bizno END identity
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
"""
_SEARCH_ORDER = ' ORDER BY contract_count DESC, award_count DESC, total_amount DESC, identity'
_AGENCY_ORDER = """ ORDER BY contract_count DESC, coalesce(total_amount,0)+coalesce(unknown_amount,0) DESC,
                     award_count DESC, identity"""
_LIMIT = ' LIMIT :limit OFFSET :offset'


def _page(page, per_page, year=None, min_amount=0, **values):
    return dict(values, limit=per_page, offset=(page - 1) * per_page, year=str(year or ''), min_amount=min_amount)


def _groups(c, sql, params):
    grouped = ' FROM (' + sql + ')'
    rows = _rows(c, 'SELECT *,count(*) OVER() AS matches' + grouped + _LIMIT, params)
    total = rows[0]['matches'] if rows else 0
    if not rows and params['offset']:
        total = c.execute('SELECT count(*)' + grouped, params).fetchone()[0]
    for row in rows:
        del row['matches']
    return rows, total


def companies(c, q, page, per_page, *, year=None, min_amount=0):
    q = q.strip()
    if not q:
        return dict(items=[], total=0)
    number = bizno(q)
    params = _page(page, per_page, year, min_amount, q=q, prefix=number + '*' if number.isdigit() else None)
    sql = _events("p.bizno IN hits AND (p.bizno<>'' OR instr(lower(p.name),lower(:q)))",
                  "a.winner_bizno IN hits AND (a.winner_bizno<>'' OR instr(lower(a.winner_name),lower(:q)))",
                  _SEARCH.format(numbers=_NUMBER_HITS if number else ''))
    items, total = _groups(c, sql + _SUMMARY + _SEARCH_ORDER, params)
    return dict(items=items, total=total)


def _mark_share(row):
    published = row.pop('raw_share')
    row['share_inferred'] = (row['participation'] != '단독' and row['share'] is not None
                             and not published)


def _listing(c, sql, params, total, *, projects=False):
    # 복수 낙찰은 필터·쪽 밖도 보되, 화면에 올릴 행의 공고번호와 차수 안에서만 확인한다.
    items = _rows(c, sql + """
        SELECT e.*, CASE WHEN e.kind='award' THEN EXISTS (
            SELECT 1 FROM award_results other
            WHERE other.notice_no=e.notice_no AND other.notice_order=e.notice_order
              AND CASE WHEN e.bizno<>'' AND other.winner_bizno<>''
                       THEN other.winner_bizno<>e.bizno
                       ELSE e.company_name<>'' AND other.winner_name<>''
                            AND other.winner_name<>e.company_name END
        ) ELSE 0 END multi_winner FROM (
            SELECT kind,ref,bizno,company_name,date,name,notice_no,notice_order,amount,
                   method,participation,share,raw_share,role,joint_flag,detail_url,classification_name,
                   base_no,change_order,demand_name agency
            FROM entries ORDER BY date DESC,kind DESC,ref DESC,item_id DESC
            LIMIT :limit OFFSET :offset
        ) e""", params)
    contracts = {}
    for row in items:
        _mark_share(row)
        row['multi_winner'] = bool(row['multi_winner'])
        row['agencies'] = [row['agency']] if row['agency'] else []
        if row['kind'] == 'contract':
            contracts[row['ref']] = row
            row['parties' if projects else 'partners'] = []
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
        fields = f',p.participation,{_SHARE} share,p.share raw_share,p.role' if projects else ''
        source = 'contract_parties p JOIN contracts c USING(contract_no)' if projects else 'contract_parties p'
        for party in _rows(c, f"""SELECT p.contract_no,p.bizno,p.name{fields} FROM {source}
                                  WHERE p.contract_no IN ({slots}) AND {_ONE_PARTY}
                                  ORDER BY p.position""", refs):
            row = contracts[party.pop('contract_no')]
            if projects:
                _mark_share(party)
                row['parties'].append(party)
            elif party['bizno'] != row['bizno']:
                row['partners'].append(party)
    return dict(items=items, total=total)


def company(c, number, page, per_page, *, year=None, min_amount=0):
    params = _page(page, per_page, year, min_amount, bizno=number)
    sql = _events('p.bizno=:bizno', 'a.winner_bizno=:bizno')
    summary = c.execute(sql + _SUMMARY, params).fetchone()
    if not summary:
        if (year or min_amount) and c.execute(sql + 'SELECT 1 FROM entries LIMIT 1',
                                              dict(params, year='', min_amount=0)).fetchone():
            return dict(items=[], total=0)
        return None
    result = _listing(c, sql, params, summary['contract_count'] + summary['award_count'])
    result['summary'] = dict(summary)
    result['by_year'] = _rows(c, sql + f"""
        SELECT substr(origin_date,1,4) year, count(*) count, {_TOTALS} amount
        FROM entries WHERE kind='contract' GROUP BY year ORDER BY year DESC""", params)
    result['top_agencies'] = _rows(c, sql + """
        SELECT name, sum(n) count FROM (
            SELECT d.name, count(DISTINCT e.ref) n FROM entries e
            CROSS JOIN contract_demand_agencies d ON e.ref=d.contract_no
            WHERE e.kind='contract' AND d.name<>'' GROUP BY d.name
            UNION ALL
            SELECT demand_name, count(*) FROM entries
            WHERE kind='award' AND demand_name<>'' GROUP BY demand_name
        ) GROUP BY name ORDER BY count DESC,name LIMIT 5""", params)
    result['top_classifications'] = _rows(c, sql + """
        SELECT classification_name name, count(*) count FROM entries
        WHERE kind='contract' AND classification_name<>'' GROUP BY classification_name
        ORDER BY count DESC,classification_name LIMIT 5""", params)
    return result


def agencies(c, q, page, per_page, *, year=None, min_amount=0):
    q = q.strip()
    if not q:
        return dict(items=[], total=0)
    params = _page(page, per_page, year, min_amount, q=q)
    # 검색어는 고유 기관명에만 대조하고, 일치한 이름의 작은 연도·금액 집계만 읽는다.
    sql = """SELECT n.name, sum(CASE WHEN g.kind='contract' THEN g.entries ELSE 0 END) contract_count
             FROM award_search_names n CROSS JOIN agency_activity g ON g.name=n.name
             WHERE n.kind='agency' AND instr(lower(n.name),lower(:q))
               AND (:year='' OR g.year=:year) AND g.band>=:min_amount
             GROUP BY n.name
             ORDER BY lower(n.name)=lower(:q) DESC, instr(lower(n.name),lower(:q))=1 DESC,
                      contract_count DESC,n.name"""
    items, total = _groups(c, sql, params)
    return dict(items=items, total=total)


def agency(c, code, name, page, per_page, *, company_page=None, year=None, min_amount=0):
    key = 'code' if code else 'name'
    params = _page(page, per_page, year, min_amount, agency=code or name)
    demand = f'contract_no IN (SELECT contract_no FROM contract_demand_agencies WHERE {key}=:agency)'
    award = f'a.agency_{key}=:agency'
    sql = _events('c.' + demand, award, projects=True)
    summary = dict(c.execute(sql + """
        SELECT count(*) FILTER (WHERE kind='contract') contract_count,
               count(*) FILTER (WHERE kind='award') award_count,
               sum(amount) FILTER (WHERE kind='contract') total_amount,
               min(nullif(date,'')) start_date, max(nullif(date,'')) end_date FROM entries""", params).fetchone())
    result = _listing(c, sql, params, summary['contract_count'] + summary['award_count'], projects=True)
    result['summary'] = summary
    result['company_page'] = company_page or page
    company_params = _page(result['company_page'], per_page, year, min_amount, agency=code or name)
    ranking = _events('p.' + demand, award) + _SUMMARY + _AGENCY_ORDER
    result['companies'], result['company_total'] = _groups(c, ranking, company_params)
    return result
