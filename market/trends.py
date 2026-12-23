"""공고일 기준 동향. 차수·교차 게시를 먼저 정리하고 두 기간에 같은 개인 설정을 적용한다."""
from collections import Counter, defaultdict, namedtuple
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from functools import lru_cache
import json
import re
import unicodedata

from flask import current_app

from database import Bookmark, CrawlLog, Tender, db
from deduplication import alio_cancellations, linked_alio_inactive, procurement_version, unique_cross_posts
from market.coverage import comparison
from market.fields import classify
from market.terms import agency_key, rank_topics
from market.visibility import visibility_rule, visibility_settings


_STAGES = ('사전규격', '재공고', '변경공고', '취소공고', '결과공고')
_BASIS = ('official', 'agency', 'inferred', 'unknown')
_DATE = re.compile(r'\d{4}-\d{2}-\d{2}')


# 기간 비교와 중복 확인에서 같은 속성을 여러 차례 읽는다. 조회 열을 기준으로
# 가벼운 행을 한 번 만들어 두고 원본·변경 공고에 같은 필드 순서를 사용한다.
_WINDOW_COLUMNS = (
    Tender.id, Tender.title, Tender.agency, Tender.demand_agency, Tender.announced_date,
    Tender.source_site, Tender.tender_number, Tender.deadline_date, Tender.status, Tender.url,
    Tender.extra_data,
)
_WindowRow = namedtuple('_WindowRow', [column.key for column in _WINDOW_COLUMNS])


class TrendInputError(ValueError):
    """조회자가 바꿀 수 있는 조건 오류만 사용자에게 전달한다."""


def _window(days, start, end, today):
    if start is None and end is None:
        if days not in (7, 30):
            raise TrendInputError('7일, 30일 또는 직접 지정을 선택하세요.')
        end = today - timedelta(days=1)
        start = today - timedelta(days=days)
    else:
        if not all(isinstance(s, str) and _DATE.fullmatch(s) for s in (start, end)):
            raise TrendInputError('시작일과 종료일을 모두 입력하세요.')
        try:
            start, end = date.fromisoformat(start), date.fromisoformat(end)
        except ValueError:
            raise TrendInputError('달력에 있는 날짜를 입력하세요.') from None
        if not 0 <= (end - start).days < 90 or end > today:
            raise TrendInputError('오늘까지, 시작일과 종료일을 포함해 1~90일을 선택하세요.')
    span = end - start + timedelta(days=1)
    try:
        return start - span, start, end + timedelta(days=1)
    except OverflowError:
        raise TrendInputError('비교 기간을 계산할 수 없는 날짜입니다.') from None


_DELIVERY_WORK = re.compile(r'용역|발송대행|입찰공고|견적서?제출|시스템(?:구축|유지|운영|고도화)')


def _delivery_notice(title):
    # '입찰참가자격 제한 처분 공시송달'도 행정 통지다. 발송 대행 등 실제 발주는 남긴다.
    if '송' not in title:
        return False
    compact = re.sub(r'[\s·.\-]+', '', unicodedata.normalize('NFKC', title))
    return '공시송달' in compact and not _DELIVERY_WORK.search(compact)


def _stage(row):
    status = row.status
    if status in ('사전규격', '결과공고'):
        return status
    title = ''.join(row.title.split()).removeprefix('[취소공고후신규공고]')
    if status in ('취소공고', '취소') or '취소공고' in title:
        return '취소공고'
    if status == '재공고' or '재공고' in title:
        return '재공고'
    if '결과공고' in title:
        return '결과공고'
    if (status in ('변경공고', '수정공고', '정정공고', '변경')
            or any(token in title for token in ('정정공고', '변경공고', '수정공고'))):
        return '변경공고'


def _sort_version(row):
    # 같은 차수의 재게시라면 원본 정보가 풍부한 조달청 자료를 선호한다.
    return (procurement_version(row)[1], _stage(row) == '취소공고',
            row.source_site.startswith('나라장터'), row.announced_date or datetime.min, row.id)


def _editions(q, originals, versions, previous_start, stop):
    """원번호와 차수로 확인된 글만 연결한다. 외부 게시 링크의 수정·취소도 적용한다."""
    missing = [root for root, series in versions.items() if root not in originals and
               any(r.announced_date and previous_start <= r.announced_date.date() < stop for r in series)]
    for i in range(0, len(missing), 1000):
        batch = q.filter(Tender.tender_number.in_(missing[i:i + 1000]))
        for r in map(_WindowRow._make, batch):
            if procurement_version(r):
                originals[r.tender_number] = r
    updates, related, official = {}, {}, {}
    for root, series in versions.items():
        if root in originals:
            series.append(originals[root])
        dated = [r for r in series if r.announced_date]
        if not dated:
            continue
        first = min(dated, key=lambda r: (r.announced_date, procurement_version(r)[1]))
        if not previous_start <= first.announced_date.date() < stop:
            originals.pop(root, None)
            continue
        latest = max(series, key=_sort_version)
        originals[root] = first
        updates[first.id] = latest
        related[first.id] = tuple(r.id for r in series)
        api = [r for r in series if r.source_site.startswith('나라장터') and r.extra_data]
        if api:
            official[first.id] = max(api, key=_sort_version)
    return updates, related, official


def _read_window(previous_start, start, stop, scope, *, confirmed=None, received=False):
    """기간 밖의 변경도 확인한다. 원본이 앞 기간보다 오래된 수정 건은 새 발주가 아니다."""
    columns = _WINDOW_COLUMNS
    if received:
        # 저장 시각만 UTC이다. 이 조회 안에서만 날짜 축을 한국 시각 최초 저장일로 바꾼다.
        local_time = db.func.datetime(Tender.created_at, '+9 hours', type_=db.DateTime)
        columns = tuple(local_time if col is Tender.announced_date else col for col in columns)
    q = db.session.query(*columns).filter(Tender.is_duplicate.isnot(True))
    if scope == 'direct':
        q = q.filter(~Tender.source_site.startswith('나라장터'))
    elif scope == 'g2b':
        q = q.filter(Tender.source_site.startswith('나라장터'))
    within = db.and_(Tender.announced_date >= previous_start, Tender.announced_date < stop)
    # 구형 자료는 원번호에 최신 상태만 있다. 신형 자료의 별도 차수는 조회 종료일 뒤라도
    # 취소나 변경을 반영해야 하므로 별도 차수 행도 가져온다.
    if received:
        midnight = datetime.combine(start, datetime.min.time()) - timedelta(hours=9)
        within = db.and_(Tender.created_at >= midnight, Tender.created_at < midnight + timedelta(days=1))
    elif scope != 'direct':
        suffix = Tender.tender_number.op('GLOB')('*-[0-9][0-9][0-9]')
        within = db.or_(within, db.and_(Tender.source_site.startswith('나라장터 API'), suffix))
    if not received and scope != 'g2b':
        within = db.or_(within, *(Tender.tender_number.op('GLOB')(f'FEED:{key}:*')
                                   for key in ('lh_service', 'ex_service', 'korail_bid')))
        within = db.or_(within, db.and_(Tender.source_site == '서울특별시 입찰공고',
                                        Tender.url.startswith('https://www.g2b.go.kr/link/')))
    events = [Counter(), Counter()]
    originals, versions = {}, defaultdict(list)
    for row in map(_WindowRow._make, q.filter(within).yield_per(1000)):
        day = row.announced_date.date() if row.announced_date else None
        if day and previous_start <= day < stop:
            stage = _stage(row)
            if stage and not _delivery_notice(row.title):
                events[int(day < start)][stage] += 1
        version = procurement_version(row)
        if version and version[0] != row.tender_number:
            versions[version[0]].append(row)
        elif day and previous_start <= day < stop:
            originals[row.tender_number] = row
    updates, related, official = _editions(q, originals, versions, previous_start, stop)
    for number in linked_alio_inactive(originals.values(), confirmed=confirmed):
        originals.pop(number, None)
    cancelled = alio_cancellations(originals.values())
    eligible, removed = [], set()
    for row in originals.values():
        latest = updates.get(row.id, row)
        if _delivery_notice(latest.title):
            continue
        if received:
            version = procurement_version(row)
            # 도로공사의 첫 차수는 1이다. 원번호와 같으면 최초 발주로 인정한다.
            # 구형 나라장터는 원번호에 URL의 정정 차수만 남아 있는 경우도 있다.
            revision = version and version[1] and (
                version[0] != row.tender_number or row.source_site.startswith('나라장터'))
            if _stage(row) or revision:
                continue
        if _stage(latest) not in (None, '변경공고') or row.tender_number in cancelled:
            # 취소된 원본과 함께 게시된 같은 글도 전체 목록에서 되살아나지 않게 한다.
            if latest is not row or row.tender_number in cancelled:
                removed.add(row.id)
                eligible.append(row)
            continue
        eligible.append(row)
    if removed:
        pairs = {}
        # 교차 게시의 필수 조건인 마감일이 일치하는 후보만 재확인한다.
        deadlines = {r.deadline_date.date() for r in eligible if r.id in removed and r.deadline_date}
        possible = [r for r in eligible if r.deadline_date and r.deadline_date.date() in deadlines]
        unique_cross_posts(possible, aliases=pairs)
        for a, b in pairs.items():
            if a in removed or b in removed:
                removed.update((a, b))
        eligible = [r for r in eligible if r.id not in removed]
    return eligible, updates, related, official, events


def _classification(row):
    try:
        data = json.loads(row.extra_data) if row.extra_data else {}
    except (TypeError, ValueError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    # 기존 중소벤처 24 수집기가 bizType을 두 가지 지원 유형으로 정리해 보관한다.
    if row.source_site == '중소벤처 24' and row.status in ('기술지원', '창업지원'):
        data.setdefault('bizType', row.status)
    return classify(row.source_site, row.title, data)


def _sample(row, classification, changed):
    return dict(id=row.id, title=row.title, agency=row.demand_agency or row.agency,
                source_site=row.source_site, url=f'/tender/{row.id}', changed=changed,
                **classification)


def _basis(samples):
    counts = Counter(r['basis'] for r in samples)
    return {basis: counts[basis] for basis in _BASIS}


def _share(n, total):
    return round(100 * n / total, 2) if total else None


def _categories(fields, marks, totals, bookmarked):
    categories = []
    for name in fields[0].keys() | fields[1].keys():
        n, old = (len(f[name]) for f in fields)
        saved_n, saved_old = (len(f[name]) for f in marks)
        categories.append(dict(
            name=name, count=n, previous=old, share=_share(n, totals[0]),
            previous_share=_share(old, totals[1]), bookmarked=saved_n, previous_bookmarked=saved_old,
            bookmark_share=_share(saved_n, bookmarked[0]), previous_bookmark_share=_share(saved_old, bookmarked[1]),
            samples=fields[0][name][:4], bookmark_samples=marks[0][name][:4], basis=_basis(fields[0][name])))
    return sorted(categories, key=lambda f: (-f['count'], f['name']))


def _work_groups(samples):
    """공식 분류 경로별 두 기간의 공고 수. 미제공과 공식 '기타'는 다르다."""
    groups = defaultdict(lambda: ([], []))
    for period, rows in enumerate(samples):
        for item in rows:
            if item['basis'] != 'official':
                continue
            path = (item['field'], item['middle'], item['detail'])
            agency = agency_key(item)
            for depth in (2, 3):
                if path[depth - 1]:
                    groups[path[:depth]][period].append((agency, item))
    return [_work_summary(path, now, old) for path, (now, old) in groups.items()]


def _work_summary(path, now, old):
    # 이번 최다 발주처를 두 기간에서 같은 기준으로 빼야 시장 전반의 변화와 구별할 수 있다.
    previous = Counter(agency for agency, _ in old if agency)
    current = Counter()
    first = {}
    for agency, item in now:
        if agency:
            current[agency] += 1
            first.setdefault(agency, item)
    leader = None
    if current:
        key, count = current.most_common(1)[0]
        if count > 1:
            leader = dict(name=first[key]['agency'], count=count, previous=previous[key])
            if sum(n == count for n in current.values()) > 1:
                leader['tied'] = True
    examples = list(first.values())[:4]
    if len(examples) < 4:
        ids = {r['id'] for r in examples}
        examples += [r for _, r in now[:4] if r['id'] not in ids][:4 - len(examples)]
    return dict(path=list(path), count=len(now), previous=len(old), samples=examples,
                agencies=len(current), previous_agencies=len(previous), leader=leader)


@dataclass(frozen=True, slots=True)
class _Entry:
    day: date
    item: dict
    unknown_deadline: bool
    linked_ids: tuple
    alternate: dict | None


def _catalog(previous_start, start, stop, scope, common_only, _version, *, received=False):
    """공개 자료만 준비한다. 계정별 정보와 개인 조건을 적용한 결과는 재사용하지 않는다."""
    confirmed = {}
    rows, updates, related, official, stages = _read_window(
        previous_start, start, stop, scope, confirmed=confirmed if scope == 'all' else None, received=received)
    sources = [Counter(), Counter()]
    for r in rows:
        sources[int(r.announced_date.date() < start)][r.source_site] += 1
    common = sources[0].keys() & sources[1].keys()
    all_sources = sources[0].keys() | sources[1].keys()
    included = common if common_only else all_sources
    ordered = sorted((r for r in rows if r.source_site in included),
                     key=lambda r: (r.announced_date, r.id))
    # 짧은 기간에서는 알리오만 공통 출처인 경우가 있다. 비교에 포함되지 않은
    # 정상 원 공고와 같은 기간인 경우에만 가장 이른 기관 게시글 한 건을 남긴다.
    if confirmed and common_only and included != all_sources:
        excluded = {key: r.announced_date.date() < start
                    for r in rows if r.source_site not in included and r.source_site.startswith('나라장터')
                    for key in related.get(r.id, (r.id,))}
        first = {}
        for r in ordered:
            key = confirmed.get(r.id)
            if key in excluded and excluded[key] == (r.announced_date.date() < start):
                if key in first:
                    confirmed[r.id] = first[key]
                else:
                    first[key] = r.id
                    del confirmed[r.id]
    aliases = {}
    # 최초 공고일과 관심 이력은 유지하고 교차 게시 비교에는 변경된 차수·제목·마감을 쓴다.
    matching = [updates[r.id]._replace(id=r.id) if r.id in updates else r for r in ordered]
    unique_cross_posts(matching, aliases=aliases, keep_earliest=True)
    # 제목·기관·마감으로 짝지은 결과보다 원문에 명시된 입찰번호와 차수를 우선한다.
    # 공식 발주가 기간 밖이거나 재공고로 빠진 경우에도 알리오 게시일로 새 발주를 만들지 않는다.
    copies = defaultdict(list)
    if confirmed:
        aliases = {k: v for k, v in aliases.items() if k not in confirmed and v not in confirmed}
        for r in ordered:
            if r.id in confirmed:
                copies[confirmed[r.id]].append(r)
    records = [r for r in ordered if r.id not in aliases and r.id not in confirmed]
    counterparts = {aliases[r.id]: r for r in ordered if r.id in aliases}
    entries = []
    for base in reversed(records):
        counterpart = counterparts.get(base.id)
        row = updates.get(base.id, base)
        classification = _classification(row)
        if base.id in official and classification['basis'] != 'official':
            supplement = _classification(official[base.id])
            if supplement['basis'] == 'official':
                classification = supplement
        ids = related.get(base.id, (base.id,))
        alternate = None
        if counterpart is not None:
            other = updates.get(counterpart.id, counterpart)
            ids += related.get(counterpart.id, (counterpart.id,))
            other_info = _classification(other)
            if other.source_site.startswith('나라장터') and (
                    other_info['basis'] == 'official' or other.id != counterpart.id):
                alternate = _sample(row, classification, _stage(row) == '변경공고')
                row, classification = other, other_info
            else:
                alternate = _sample(other, other_info, _stage(other) == '변경공고')
        if copies:
            mirrors = [mirror for key in ids for mirror in copies.get(key, ())]
            if mirrors:
                ids += tuple(mirror.id for mirror in mirrors)
                if alternate is None:
                    other = mirrors[0]
                    alternate = _sample(other, _classification(other), _stage(other) == '변경공고')
        version = procurement_version(row)
        changed = _stage(row) == '변경공고' or bool(version and version[1])
        entries.append(_Entry(base.announced_date.date(), _sample(row, classification, changed),
                              row.deadline_date is None, ids, alternate))
    return entries, sources, stages, all_sources, common, included


def _version():
    # 새 공고·수집 완료·원문 보정 때만 갱신한다. 개인 설정과 관심은 매 요청에 반영한다.
    import notice_audit
    last = db.session.query(CrawlLog.id, CrawlLog.status).order_by(CrawlLog.id.desc()).first()
    return db.session.query(db.func.max(Tender.id)).scalar(), last, notice_audit.tender_revision


def _public_window(previous_start, start, stop, scope, common_only, version):
    cache = current_app.extensions.get('trend_catalog')
    if cache is None:
        cache = current_app.extensions.setdefault('trend_catalog', lru_cache(maxsize=3)(_catalog))
    return cache(previous_start, start, stop, scope, common_only, version)


def _arrival_catalog(today, scope, version):
    entries, *_ = _catalog(today, today, today + timedelta(days=1), scope, False, version, received=True)
    return tuple((entry.item['field'], entry.item['title']) for entry in entries)


def _arrivals(today, scope, version):
    cache = current_app.extensions.get('trend_arrivals')
    if cache is None:
        cache = current_app.extensions.setdefault('trend_arrivals', lru_cache(maxsize=3)(_arrival_catalog))
    return cache(today, scope, version)


def prepare_defaults(app, today=None):
    """서버 시작과 자료 변경 뒤에만 기본 두 기간을 준비한다. 개인 자료는 읽지 않는다."""
    with app.app_context():
        day = today or date.today()
        version = _version()
        if app.extensions.get('trend_ready') == (day, version):
            return
        last = version[1]
        if last and last.status == 'running':
            return
        _arrivals(day, 'all', version)
        for days in (7, 30):
            _public_window(*_window(days, None, None, day), 'all', False, version)
        app.extensions['trend_ready'] = (day, version)


def _compare_visible(entries, hidden, visibility, show_hidden, periods, matched):
    """같은 숨김 조건을 한 번 적용한 뒤 원래 집계와 같은 요일 집계를 함께 만든다."""
    prev, start, stop, today = periods
    visible = []
    by_source = set()
    counts = [0, 0]
    for entry in entries:
        item = entry.item
        earlier = entry.day < start
        if hidden(item['field'], item['title']):
            visibility['previous_hidden_count' if earlier else 'hidden_count'] += 1
            if not show_hidden:
                continue
        visible.append(entry)
        by_source.add(item['source_site'])
        counts[earlier] += 1
    if not matched:
        return visible, None
    info = comparison(prev, start, stop, today, by_source)
    sources = set(info['sources'])
    available = bool(sources and info['dates'] and not info['reason'])
    chosen = []
    totals = [0, 0]
    if available:
        days = {date.fromisoformat(day) for day in info['dates'] + info['previous_dates']}
        for entry in visible:
            if entry.day in days and entry.item['source_site'] in sources:
                chosen.append(entry)
                totals[entry.day < start] += 1
    coverage = dict(info, applied=available and matched, raw_total=counts[0], raw_previous=counts[1],
                    raw_sources=len(by_source), total=totals[0] if available else None,
                    previous=totals[1] if available else None)
    return (chosen if coverage['applied'] else visible), coverage


def build_trends(user_id, days=7, common_only=True, today=None, *, start=None, end=None,
                 mode='legacy', field='', middle='', detail='', scope='all', show_hidden=False, include_topics=True, matched=False):
    if user_id is None:
        raise TrendInputError('로그인 계정이 필요합니다.')
    if scope not in ('all', 'direct', 'g2b') or mode not in ('popular', 'rising', 'new', 'legacy'):
        raise TrendInputError('수집 범위 또는 분석 방식이 잘못되었습니다.')
    if len(field) > 80 or max(len(middle), len(detail)) > 100 or ((middle or detail) and not field):
        raise TrendInputError('상위 분야와 업무 이름을 확인하세요.')
    today = today.date() if isinstance(today, datetime) else today or date.today()
    previous_start, start, stop = _window(days, start, end, today)
    span = stop - start
    version = _version()
    entries, sources, stages, all_sources, common, included = _public_window(
        previous_start, start, stop, scope, common_only, version)
    saved = {r.tender_id for r in db.session.query(Bookmark.tender_id).filter_by(user_id=user_id)}
    visibility = visibility_settings(user_id, show_hidden)
    hidden = visibility_rule(visibility)
    arrivals = sum(1 for field_name, title in _arrivals(today, scope, version)
                   if show_hidden or not hidden(field_name, title))
    entries, coverage = _compare_visible(
        entries, hidden, visibility, show_hidden, (previous_start, start, stop, today), matched)
    fields = [defaultdict(list), defaultdict(list)]
    marks = [defaultdict(list), defaultdict(list)]
    samples = [[], []]
    daily = Counter()
    bookmarked = [0, 0]
    unknown = changed_count = 0
    for entry in entries:
        day, item = entry.day, entry.item
        period = int(day < start)
        name = item['field']
        samples[period].append(item)
        daily[day] += 1
        if not period:
            unknown += int(entry.unknown_deadline)
            changed_count += int(item['changed'])
        fields[period][name].append(item)
        if saved and not saved.isdisjoint(entry.linked_ids):
            alternate = entry.alternate
            example = alternate if alternate and alternate['id'] in saved else item
            marks[period][name].append(example)
            bookmarked[period] += 1

    totals = [len(x) for x in samples]
    categories = _categories(fields, marks, totals, bookmarked)
    selection = [f.get(field, []) for f in fields] if field else samples
    if middle or detail:
        selection = [[r for r in rows if r.get('middle') == middle and (not detail or r.get('detail') == detail)]
                     for rows in selection]
    hidden_topics = set() if show_hidden else set(visibility['hidden_topics'])
    if coverage and coverage['applied']:
        pairs = zip(map(date.fromisoformat, coverage['dates']), map(date.fromisoformat, coverage['previous_dates']))
    else:
        pairs = ((start + timedelta(days=i), previous_start + timedelta(days=i)) for i in range(span.days))
    series = [dict(date=d.isoformat(), previous_date=p.isoformat(), count=daily[d], previous=daily[p])
              for d, p in pairs]
    return dict(
        coverage=coverage, arrivals=arrivals,
        days=span.days, common_only=common_only, start=start.isoformat(), end=(stop - timedelta(days=1)).isoformat(),
        previous_start=previous_start.isoformat(), previous_end=(start - timedelta(days=1)).isoformat(),
        partial_today=stop > today, empty_days=sum(r['count'] == 0 for r in series),
        previous_empty_days=sum(r['previous'] == 0 for r in series),
        total=totals[0], previous=totals[1], bookmarked=bookmarked[0], previous_bookmarked=bookmarked[1],
        unknown_deadline=unknown, unclassified=len(fields[0].get('미분류', [])), changed=changed_count,
        common_sources=len(common), all_sources=len(all_sources), visibility=visibility, basis=_basis(samples[0]),
        excluded=sum(sources[0][name] for name in all_sources - included),
        stages=[dict(name=name, count=stages[0][name], previous=stages[1][name]) for name in _STAGES],
        fields=categories, topics=rank_topics(*selection, mode, hidden_topics=hidden_topics) if include_topics else None,
        mode=mode, field=field, middle=middle, detail=detail, scope=scope, work_groups=_work_groups(samples),
        topic_total=len(selection[0]), topic_previous=len(selection[1]), daily=series,
        sources=[dict(name=s, count=sources[0][s], previous=sources[1][s], included=s in included)
                 for s in sorted(all_sources, key=lambda s: (-sources[0][s], s))])
