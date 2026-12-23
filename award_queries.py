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
        done = sorted((r['window_start'], r['window_end']) for r in rows if r['status'] == 'done')
        ranges = []
        for start, end in done:
            if ranges and date.fromisoformat(start) <= date.fromisoformat(ranges[-1][1]) + timedelta(days=1):
                ranges[-1][1] = max(ranges[-1][1], end)
            else:
                ranges.append([start, end])
        report[api] = dict(ranges=ranges, done=len(done), partial=sum(r['status'] == 'partial' for r in rows),
                           last_run=dict(rows[0]) if rows else None,
                           last_error=next((r['error'] for r in rows if r['error']), None))
    # 기간이 겹치거나 원문을 재판독해도 지금 남은 계약만 한 번 센다.
    report['contract']['unparsed_rows'] = c.execute('SELECT count(*) FROM contracts WHERE unparsed=1').fetchone()[0]
    return report


# 검색에 걸린 상호뿐 아니라 그 번호의 모든 이력을 가져온다. 빈 번호는 해당 행에서만 일치한다.
_SEARCH = """
hits AS (
    SELECT bizno FROM contract_parties WHERE instr(lower(name),lower(:q))
    UNION SELECT winner_bizno FROM award_results WHERE instr(lower(winner_name),lower(:q))
    UNION SELECT bizno FROM contract_parties WHERE bizno GLOB :prefix
    UNION SELECT winner_bizno FROM award_results WHERE winner_bizno GLOB :prefix
),
"""


def _events(party_filter, award_filter, prefix=''):
    # 외부 입력은 바인드 변수로만 받는다. 같은 계약·번호가 여러 역할로 올라와도 한 번 센다.
    return f"""
    WITH {prefix} events AS (
        SELECT 'contract' kind, c.contract_no ref, p.bizno, p.name company_name,
               c.conclusion_date date, c.name, c.notice_no, '' notice_order,
               CASE WHEN c.total_amount>0 THEN c.total_amount ELSE c.this_term_amount END amount,
               c.method, p.participation, p.share, p.role, c.joint_flag, c.detail_url,
               c.classification_name, '' demand_name, p.rowid item_id
        FROM contract_parties p JOIN contracts c ON c.contract_no=p.contract_no
        WHERE ({party_filter})
          AND (p.bizno='' OR p.position=(SELECT min(x.position) FROM contract_parties x
                                         WHERE x.contract_no=p.contract_no AND x.bizno=p.bizno))
        UNION ALL
        SELECT 'award', a.notice_no, a.winner_bizno, a.winner_name,
               coalesce(nullif(a.final_date,''),substr(a.opening_at,1,10)), a.name, a.notice_no,
               a.notice_order, a.amount, '', '', NULL, '', '', '', '', a.agency_name, a.rowid
        FROM award_results a WHERE {award_filter}
    ), entries AS (
        SELECT *, CASE WHEN share IS NULL THEN amount ELSE amount * share / 100.0 END share_amount
        FROM events
    )
    """


_SUMMARY = """
, ranked AS (
    SELECT *, CASE WHEN bizno='' THEN kind || ':' || item_id ELSE bizno END identity
    FROM entries
), grouped AS (
    SELECT *, row_number() OVER (PARTITION BY identity ORDER BY company_name<>'' DESC,
                                 date DESC, kind DESC, item_id DESC) AS priority FROM ranked
)
SELECT bizno, max(CASE WHEN priority=1 THEN company_name END) name,
       sum(kind='contract') contract_count, sum(kind='award') award_count,
       coalesce(sum(CASE WHEN kind='contract' THEN share_amount END),0) total_amount,
       max(CASE WHEN kind='contract' THEN date END) last_contract_date
FROM grouped GROUP BY identity
ORDER BY contract_count DESC, award_count DESC, total_amount DESC, identity
"""
_LIMIT = ' LIMIT :limit OFFSET :offset'


def _page(page, per_page, **values):
    return dict(values, limit=per_page, offset=(page - 1) * per_page)


def _groups(c, sql, params):
    grouped = ' FROM (' + sql + _SUMMARY + ')'
    rows = _rows(c, 'SELECT *,count(*) OVER() AS matches' + grouped + _LIMIT, params)
    total = rows[0]['matches'] if rows else 0
    if not rows and params['offset']:
        total = c.execute('SELECT count(*)' + grouped, params).fetchone()[0]
    for row in rows:
        del row['matches']
    return rows, total


def companies(c, q, page, per_page):
    if not q:
        return dict(items=[], total=0)
    number = bizno(q)
    params = _page(page, per_page, q=q, prefix=number + '*' if number.isdigit() else None)
    sql = _events("p.bizno IN hits AND (p.bizno<>'' OR instr(lower(p.name),lower(:q)))",
                  "a.winner_bizno IN hits AND (a.winner_bizno<>'' OR instr(lower(a.winner_name),lower(:q)))",
                  _SEARCH)
    items, total = _groups(c, sql, params)
    return dict(items=items, total=total)


def _listing(c, sql, params):
    total = c.execute(sql + 'SELECT count(*) FROM entries', params).fetchone()[0]
    items = _rows(c, sql + """
        SELECT kind,ref,bizno,company_name,date,name,notice_no,notice_order,amount,
               method,participation,share,role,joint_flag,detail_url,classification_name,
               CASE WHEN kind='award' THEN demand_name ELSE
                 (SELECT group_concat(DISTINCT name) FROM contract_demand_agencies
                  WHERE contract_no=entries.ref) END agency
        FROM entries ORDER BY date DESC,kind DESC,ref DESC,item_id DESC""" + _LIMIT, params)
    return dict(items=items, total=total)


def company(c, number, page, per_page):
    params = _page(page, per_page, bizno=number)
    sql = _events('p.bizno=:bizno', 'a.winner_bizno=:bizno')
    summary = c.execute(sql + _SUMMARY, params).fetchone()
    if not summary:
        return None
    result = _listing(c, sql, params)
    result['summary'] = dict(summary)
    result['by_year'] = _rows(c, sql + """
        SELECT substr(date,1,4) year, count(*) count, coalesce(sum(share_amount),0) amount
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


def agency(c, code, name, page, per_page):
    key = 'code' if code else 'name'
    params = _page(page, per_page, agency=code or name)
    sql = _events(f'p.contract_no IN (SELECT contract_no FROM contract_demand_agencies WHERE {key}=:agency)',
                  f'a.agency_{key}=:agency')
    result = _listing(c, sql, params)
    result['companies'], result['company_total'] = _groups(c, sql, params)
    return result
