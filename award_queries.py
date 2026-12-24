"""수주 이력 조회. 목록은 계약 전체 금액, 업체·기관별 합계는 지분 반영 금액을 쓴다."""
from datetime import date, timedelta
from math import ceil
import re
import unicodedata

from award_db import (AWARD_DATE, CONTRACT_AMOUNT, CONTRACT_WINDOWS, _ONE_PARTY, _SHARE,
                      bizno, history_floor, title_text)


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


def _completed_days(rows, start, today):
    # 매일 최근 7일이 겹친다. 저장 행 수나 회차 수와 별개로 목표 범위 안의 완료 일수만 센다.
    days = 0
    for first, last in sorted((r['window_start'], r['window_end']) for r in rows if r['status'] == 'done'):
        begin = max(start, date.fromisoformat(first))
        end = min(today, date.fromisoformat(last) + timedelta(days=1))
        if end > begin:
            days += (end - begin).days
            start = end
    return days


def list_coverage(c, *, today=None):
    """등록일 기준 수집 범위다. 일부 저장된 기간은 표시하되 완료 일수에는 넣지 않는다."""
    today = today or date.today()
    floor = history_floor(today)
    rows = c.execute("""SELECT api,window_start,window_end,status FROM award_fetch_windows
                        WHERE (status='done' OR rows_saved>0 OR has_saved=1) AND window_end>=?
                          AND window_start<? ORDER BY window_start""", (str(floor), str(today))).fetchall()
    contracts = [r for r in rows if r['api'] == 'contract']
    if _completed_days(contracts, floor, today) == (today - floor).days:
        return None
    starts = {}
    for row in rows:
        starts.setdefault(row['api'], max(str(floor), row['window_start'])[:7])
    return starts


def coverage(c, *, today=None):
    today = today or date.today()
    floor = history_floor(today)
    target = (today - floor).days
    remaining = {}
    progress = dict(target_weeks=ceil(target / 7), per_day=CONTRACT_WINDOWS)
    dates = event_ranges(c)
    report = {}
    for api in ('award', 'contract'):
        rows = c.execute("""SELECT * FROM award_fetch_windows WHERE api=?
                            ORDER BY started_at DESC, rowid DESC""", (api,)).fetchall()
        completed = _completed_days(rows, floor, today)
        remaining[api] = ceil((target - completed) / 7)
        progress[api] = completed // 7 if completed < target else progress['target_weeks']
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
        gaps = [r['total_count'] - (r['rows_saved'] or 0) - r['skipped_rows'] for r in rows
                if r['status'] == 'done' and (r['total_count'] or 0) > (r['rows_saved'] or 0) + r['skipped_rows']]
        report[api] = dict(
            ranges=ranges, event_range=dates.get(api), has_data=bool(ranges or api in dates),
            done=sum(r['status'] == 'done' for r in rows),
            settled_short=len(gaps), short_range=[min(gaps), max(gaps)] if gaps else None,
            partial=sum(r['status'] == 'partial' for r in rows),
            last_run=latest, last_error=next((r['error'] for r in rows if r['error']), None))
    # 기간이 겹치거나 원문을 재판독해도 지금 남은 계약만 한 번 센다.
    report['contract']['unparsed_rows'] = c.execute(
        'SELECT count(*) FROM current_contracts WHERE unparsed=1').fetchone()[0]
    # 낙찰부터 처리하고 같은 밤 계약을 최대 20주 보충한다. 호출 제한·재시도로 늦어질 수 있다.
    nights = max(int(remaining['award'] > 0), ceil(remaining['contract'] / CONTRACT_WINDOWS))
    report['progress'] = dict(progress, complete=not nights,
                              eta=str(today + timedelta(days=nights)) if nights else None)
    return report


# 검색에 걸린 상호뿐 아니라 그 번호의 모든 이력을 가져온다. 빈 번호는 해당 행에서만 일치한다.
_NUMBER_HITS = """
    UNION SELECT bizno FROM company_contracts WHERE bizno GLOB :prefix
    UNION SELECT winner_bizno FROM award_results WHERE winner_bizno GLOB :prefix
"""
_SEARCH = f"""
WITH names AS MATERIALIZED (
    SELECT name FROM award_search_names WHERE kind='company' AND instr(lower(name),lower(:q))
), hits AS (
    SELECT bizno FROM company_contracts WHERE name COLLATE NOCASE IN names
    UNION SELECT winner_bizno FROM award_results WHERE winner_name COLLATE NOCASE IN names
    {{numbers}}
), entries AS (
    SELECT 'contract' kind, item_id, bizno, name company_name, date, amount, share
    FROM company_contracts
    WHERE bizno IN hits AND counted AND (bizno<>'' OR instr(lower(name),lower(:q)))
      AND (:year='' OR substr(date,1,4)=:year)
      AND (:min_amount=0 OR amount>=:min_amount*100000000)
    UNION ALL
    SELECT 'award', a.rowid, a.winner_bizno, a.winner_name, {AWARD_DATE}, a.amount, NULL
    FROM award_results a INDEXED BY award_search_biz
    WHERE winner_bizno IN hits AND (winner_bizno<>'' OR instr(lower(winner_name),lower(:q)))
      AND (:year='' OR substr({AWARD_DATE},1,4)=:year)
      AND (:min_amount=0 OR a.amount>=:min_amount*100000000)
)
"""


def _events(contract_filter, award_filter, *, projects=False):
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
    WITH entries AS (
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
_SUMMARY_SQL = f"""
SELECT {{extra}}bizno, latest_name(company_name,date,kind,item_id) name,
       sum(kind='contract') contract_count, sum(kind='award') award_count,
       {_TOTALS} total_amount,
       max(CASE WHEN kind='contract' THEN date END) last_contract_date,
       CASE WHEN bizno='' THEN kind || ':' || item_id ELSE bizno END identity
FROM entries GROUP BY identity
"""
_SUMMARY = _SUMMARY_SQL.format(extra='')
_COMPANY_DETAIL = _SUMMARY_SQL.format(extra="sum(amount) FILTER (WHERE kind='award') award_amount, ")
_SEARCH_ORDER = ' ORDER BY contract_count DESC, award_count DESC, total_amount DESC, identity'
_RANK_AMOUNT = 'coalesce(total_amount,0)+coalesce(unknown_amount,0)'
_AGENCY_ORDER = {
    'count': f' ORDER BY contract_count DESC, {_RANK_AMOUNT} DESC, award_count DESC, identity',
    'amount': f' ORDER BY {_RANK_AMOUNT} DESC, contract_count DESC, award_count DESC, identity',
}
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
        row.pop('identity', None)
    return rows, total


def companies(c, q, page, per_page, *, year=None, min_amount=0):
    q = q.strip()
    if not q:
        return dict(items=[], total=0)
    number = bizno(q)
    params = _page(page, per_page, year, min_amount, q=q, prefix=number + '*' if number.isdigit() else None)
    sql = _SEARCH.format(numbers=_NUMBER_HITS if number else '')
    items, total = _groups(c, sql + _SUMMARY + _SEARCH_ORDER, params)
    return dict(items=items, total=total)


_LEGAL_FORM = (
    r'(?:\((?:재|사|주|유|합|복|학|의|재단법인|사단법인|주식회사|유한회사)\)|'
    r'재단법인|사단법인|주식회사|유한책임회사|유한회사|합자회사|합명회사|학교법인|의료법인|사회복지법인)')
_LEGAL = re.compile(rf'^(?:{_LEGAL_FORM}\s*)+|(?:\s*{_LEGAL_FORM})+$')
_ACTIVE_NAME = {
    'agency': 'SELECT 1 FROM agency_activity WHERE name=? LIMIT 1',
    'company': """SELECT 1 FROM company_contracts WHERE name=? COLLATE NOCASE
                  UNION ALL SELECT 1 FROM award_results WHERE winner_name=?1 COLLATE NOCASE LIMIT 1""",
}


def _words(name):
    cleaned = _LEGAL.sub('', unicodedata.normalize('NFKC', name).strip())
    return re.findall(r'[^\W_]+', cleaned.casefold())


def suggestions(c, kind, query):
    """실패한 검색만 고유 이름 색인에서 후보를 찾는다. 과거에만 남은 이름은 제외한다."""
    words = _words(query)
    target = ''.join(words)
    if len(target) < 2 or target.isdecimal():
        return []
    tokens = sorted({w for w in words if len(w) >= 2 and not w.isdecimal()}, key=lambda w: (-len(w), w))
    terms = [target, *tokens[:3]]
    if kind == 'agency':
        terms.extend(w[:-1] for w in tokens[:3] if len(w) >= 4 and w.endswith(('과', '실', '팀', '국', '부')))
    terms = list(dict.fromkeys(terms))
    # 구두점이 끼어 있어도 첫 글자는 남는다. 전체 계약·낙찰 테이블은 검색하지 않는다.
    initials = sorted({t[0] for t in terms})
    where = ' OR '.join('instr(lower(name), ?)' for _ in initials)
    names = c.execute(f'SELECT name FROM award_search_names WHERE kind=? AND ({where})',
                      (kind, *initials))
    candidates = []
    for (name,) in names:
        compact = ''.join(_words(name))
        for rank, term in enumerate(terms):
            if term in compact:
                candidates.append((compact != target, rank, not compact.startswith(term), len(compact), name))
                break
    result = []
    for *_, name in sorted(candidates):
        if name != query and c.execute(_ACTIVE_NAME[kind], (name,)).fetchone():
            result.append(name)
            if len(result) == 5:
                break
    return result


def _mark_share(row):
    published = row.pop('raw_share')
    row['share_inferred'] = (row['participation'] != '단독' and row['share'] is not None
                             and not published)


def _listing(c, sql, params, total, *, projects=False):
    # 양쪽 모두 필터를 통과한 일대일 대응만 묶는다. 수요기관 목록에서는 공동 참여사도 대조한다.
    winner = """EXISTS (SELECT 1 FROM contract_parties p
                        WHERE p.contract_no=k.ref AND p.bizno=a.bizno)""" if projects else 'k.bizno=a.bizno'
    linked = sql + f"""
        , candidates AS (
            SELECT k.ref, a.item_id award_id,
                   count(*) OVER (PARTITION BY k.ref) contracts,
                   count(*) OVER (PARTITION BY a.item_id) awards
            FROM entries k JOIN entries a ON a.notice_no=k.notice_no
            WHERE k.kind='contract' AND a.kind='award' AND k.notice_no<>'' AND a.bizno<>''
              AND {winner}
        ), pairs AS MATERIALIZED (
            SELECT ref,award_id FROM candidates WHERE contracts=1 AND awards=1
        )
    """
    # 사업명은 별도 요약이 없다. 같은 후보를 다시 검색하지 않고 목록과 함께 건수를 센다.
    count = '(SELECT count(*) FROM entries)' if total is None else ':entry_count'
    params = dict(params, entry_count=total)
    items = _rows(c, linked + f"""
        SELECT e.*, {count} - (SELECT count(*) FROM pairs) AS list_count,
               a.amount award_amount, {AWARD_DATE} award_date, a.winner_bizno, a.winner_name,
               a.notice_order award_order, a.agency_name award_agency, a.name award_name,
               CASE WHEN a.rowid IS NOT NULL THEN EXISTS (
                   SELECT 1 FROM award_results other
                   WHERE other.notice_no=a.notice_no AND other.notice_order=a.notice_order
                     AND CASE WHEN a.winner_bizno<>'' AND other.winner_bizno<>''
                              THEN other.winner_bizno<>a.winner_bizno
                              ELSE a.winner_name<>'' AND other.winner_name<>''
                                   AND other.winner_name<>a.winner_name END
               ) ELSE 0 END multi_winner
        FROM (
            SELECT kind,ref,bizno,company_name,date,name,notice_no,notice_order,amount,
                   method,participation,share,raw_share,role,joint_flag,detail_url,classification_name,
                   base_no,change_order,demand_name agency,item_id
            FROM entries
            WHERE kind='contract' OR item_id NOT IN (SELECT award_id FROM pairs)
            ORDER BY date DESC,kind DESC,ref DESC,item_id DESC LIMIT :limit OFFSET :offset
        ) e LEFT JOIN pairs p ON e.kind='contract' AND p.ref=e.ref
            LEFT JOIN award_results a ON a.rowid=CASE WHEN e.kind='award' THEN e.item_id ELSE p.award_id END
        ORDER BY e.date DESC,e.kind DESC,e.ref DESC,e.item_id DESC""", params)
    if items:
        total = items[0]['list_count']
    elif params['offset'] and total != 0:
        total = c.execute(linked + f'SELECT {count} - (SELECT count(*) FROM pairs)', params).fetchone()[0]
    else:
        total = 0
    contracts = {}
    for row in items:
        _mark_share(row)
        del row['item_id'], row['list_count']
        winner_no = row.pop('winner_bizno')
        award = dict(kind='award', notice_no=row['notice_no'], notice_order=row.pop('award_order'),
                     bizno=winner_no, company_name=row.pop('winner_name'), amount=row.pop('award_amount'),
                     name=row.pop('award_name'), date=row.pop('award_date'), agency=row.pop('award_agency'),
                     multi_winner=bool(row['multi_winner']))
        if row['kind'] == 'contract' and winner_no:
            row['award'] = award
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
    summary = c.execute(sql + _COMPANY_DETAIL, params).fetchone()
    if not summary:
        if (year or min_amount) and c.execute(sql + 'SELECT 1 FROM entries LIMIT 1',
                                              dict(params, year='', min_amount=0)).fetchone():
            return dict(items=[], total=0)
        return None
    result = _listing(c, sql, params, summary['contract_count'] + summary['award_count'])
    result['summary'] = dict(summary)
    del result['summary']['identity']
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
    sql = """SELECT n.name, sum(CASE WHEN g.kind='contract' THEN g.entries ELSE 0 END) contract_count,
                    sum(CASE WHEN g.kind='award' THEN g.entries ELSE 0 END) award_count
             FROM award_search_names n CROSS JOIN agency_activity g ON g.name=n.name
             WHERE n.kind='agency' AND instr(lower(n.name),lower(:q))
               AND (:year='' OR g.year=:year) AND g.band>=:min_amount
             GROUP BY n.name
             ORDER BY sum(g.entries) DESC, lower(n.name)=lower(:q) DESC,
                      instr(lower(n.name),lower(:q))=1 DESC,n.name"""
    items, total = _groups(c, sql, params)
    return dict(items=items, total=total)


def _title_match(title):
    # 각 단어는 FTS 연산자가 아닌 문자 그대로의 구절이다. 공백으로 나눈 구절은 모두 일치해야 한다.
    return ' AND '.join('"' + title_text(term).replace('"', '""') + '"'
                        for term in dict.fromkeys(title.split()))


_TITLE_CONTRACT = """c.contract_no IN (
    SELECT contract_no FROM contracts WHERE rowid IN (
        SELECT rowid FROM contract_titles WHERE contract_titles MATCH :title))"""
_TITLE_AWARD = "a.rowid IN (SELECT rowid FROM award_titles WHERE award_titles MATCH :title)"


def projects(c, q, page, per_page, *, year=None, min_amount=0):
    if len(''.join(q.split())) < 2:
        return dict(items=[], total=0)
    params = _page(page, per_page, year, min_amount, title=_title_match(q))
    sql = _events(_TITLE_CONTRACT, _TITLE_AWARD, projects=True)
    return _listing(c, sql, params, None, projects=True)


def agency(c, code, name, page, per_page, *, company_page=None, year=None, min_amount=0, sort='count',
           title=''):
    key = 'code' if code else 'name'
    params = _page(page, per_page, year, min_amount, agency=code or name)
    demand = f'contract_no IN (SELECT contract_no FROM contract_demand_agencies WHERE {key}=:agency)'
    award = f'a.agency_{key}=:agency'
    if title:
        params['title'] = _title_match(title)
        demand += ' AND ' + _TITLE_CONTRACT
        award += ' AND ' + _TITLE_AWARD
    sql = _events('c.' + demand, award, projects=True)
    summary = dict(c.execute(sql + """
        SELECT count(*) FILTER (WHERE kind='contract') contract_count,
               count(*) FILTER (WHERE kind='award') award_count,
               sum(amount) FILTER (WHERE kind='contract') total_amount,
               sum(amount) FILTER (WHERE kind='award') award_amount,
               min(nullif(date,'')) FILTER (WHERE kind='contract') contract_start,
               max(nullif(date,'')) FILTER (WHERE kind='contract') contract_end,
               min(nullif(date,'')) FILTER (WHERE kind='award') award_start,
               max(nullif(date,'')) FILTER (WHERE kind='award') award_end,
               min(nullif(date,'')) start_date, max(nullif(date,'')) end_date FROM entries""", params).fetchone())
    result = _listing(c, sql, params, summary['contract_count'] + summary['award_count'], projects=True)
    result['summary'] = summary
    result['company_page'] = company_page or page
    company_params = dict(params, offset=(result['company_page'] - 1) * per_page)
    ranking = _events('p.' + demand, award) + _SUMMARY + _AGENCY_ORDER[sort]
    result['companies'], result['company_total'] = _groups(c, ranking, company_params)
    return result
