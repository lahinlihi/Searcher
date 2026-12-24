"""수집 때는 같은 원문만, 조회 때는 근거가 충분한 교차 게시도 한 건씩 표시한다."""
from collections import defaultdict
from datetime import date, datetime, time, timedelta
import json
import hashlib
import re
import unicodedata
from urllib.parse import parse_qsl, urlencode

from notice_cache import lookup


_G2B = {f'나라장터 API ({kind})' for kind in ('용역', '물품', '공사', '외자')}
_ALIO = '알리오 공공기관 입찰공고'
_SEOUL = '서울특별시 입찰공고'
_NIA = '한국지능정보사회진흥원'
_DIRECT_BIDS = ('FEED:korail_bid:', 'FEED:lh_service:', 'FEED:ex_service:', 'FEED:kwater_bid:')
_BID_EDITION = re.compile(r'^FEED:(ex_service:\d+-\d+|korail_bid:\d+-\d+|lh_service:\d+)-(\d+)$')
_ORD = re.compile(r'[?&](?:bidPbancOrd|bidNtceOrd)=(\d{1,3})(?:&|$)', re.I)
_REVISION = re.compile(r'-(\d{3})$')


def normalize_title(value):
    """공백·전각·대소문자만 통일한다. 차수, 재공고, 지역 표기는 남긴다."""
    return ''.join(unicodedata.normalize('NFKC', value or '').casefold().split())


def normalize_agency(value):
    return re.sub(r'^(?:\(주\)|주식회사)|(?:\(주\)|주식회사)$', '', normalize_title(value))


def _field(tender, key):
    return tender.get(key) if isinstance(tender, dict) else getattr(tender, key, None)


def alio_reference(tender):
    """실제 알리오 상세와 대조한 나라장터 입찰번호와 차수만 쓴다."""
    if _field(tender, 'source_site') != _ALIO:
        return None
    seq = re.fullmatch(r'ALIO-([0-9]+)', _field(tender, 'tender_number') or '')
    if not seq or _field(tender, 'url') != f'https://www.alio.go.kr/occasional/bidDtl.do?seq={seq[1]}':
        return None
    try:
        proof = json.loads(_field(tender, 'extra_data') or '{}')['notice_verification']
        ref = proof['g2b_ref']
        if (isinstance(ref, list) and len(ref) == 2 and re.fullmatch(r'R[0-9]{2}BK[0-9]{8}', ref[0])
                and re.fullmatch(r'[0-9]{3}', ref[1])):
            return ref[0], int(ref[1])
    except (TypeError, ValueError, KeyError, RecursionError):
        return None


def _bid_edition(tender):
    number = _field(tender, 'tender_number') or ''
    order = _REVISION.search(number) or _ORD.search(_field(tender, 'url') or '')
    return _REVISION.sub('', number), int(order[1]) if order else 0


def linked_alio_inactive(tenders, now=None, *, confirmed=None):
    """취소·대체된 입찰과, 동향에서 요청한 경우 같은 번호·차수·제목의 대표 ID를 찾는다."""
    from sqlalchemy import String, column, func, values
    from database import Tender

    by_number = defaultdict(list)
    for t in tenders:
        if t.source_site == _ALIO and (ref := alio_reference(t)):
            by_number[ref[0]].append((ref[1], t))
    inactive = {}
    roots = list(by_number)
    for start in range(0, len(roots), 2000):
        keys = values(column('root', String)).data([(n,) for n in roots[start:start + 2000]]).cte('linked')
        evidence = (Tender.id, Tender.title, Tender.announced_date, Tender.is_duplicate) if confirmed is not None else ()
        query = Tender.query.with_entities(Tender.tender_number, Tender.url, Tender.status,
                                           Tender.deadline_date, *evidence).select_from(keys).join(
            Tender, Tender.tender_number.between(keys.c.root, keys.c.root + '-999')
        )
        # SQLite가 출처별 전체 행 × 원번호를 대조하지 않고 번호 UNIQUE 범위를 먼저 읽게 한다.
        # 빈 출처는 _G2B에 없다. 동향의 대표 ID와 옛 URL·명시 차수가 겹치는 경우는
        # 먼저 읽은 행이 판정을 정하므로 기존 질의 순서를 유지한다.
        rows = None
        if confirmed is None:
            rows = query.filter(func.coalesce(Tender.source_site, '').in_(_G2B),
                                Tender.status != '사전규격').all()
        if rows is None or len({_bid_edition(row) for row in rows}) != len(rows):
            rows = query.filter(Tender.source_site.in_(_G2B), Tender.status != '사전규격')
        latest = {}
        for row in rows:
            number, order = _bid_edition(row)
            if number not in latest or order > latest[number][0]:
                latest[number] = order, row.status in ('취소', '취소공고'), row.deadline_date
            if confirmed is not None and not row.is_duplicate and row.announced_date:
                title = normalize_title(row.title)
                for edition, original in by_number.get(number, ()):
                    if edition == order and title and title == normalize_title(original.title):
                        confirmed[original.id] = row.id
        for number, (order, cancelled, deadline) in latest.items():
            for edition, original in by_number[number]:
                if edition < order or (edition == order and cancelled):
                    inactive[original.tender_number] = '취소' if cancelled else '이전 공고'
                elif (now and edition == order and deadline and deadline < now
                      and date_only_deadline(original) and original.deadline_date.date() == deadline.date()):
                    inactive[original.tender_number] = '마감'
    return inactive


def _post_key(tender, *, linked=False):
    def get(key):
        return _field(tender, key)
    site = get('source_site')
    number = get('tender_number')
    deadline = get('deadline_date')
    status = get('status') or '일반'
    if (not number or not isinstance(deadline, date) or status == '사전규격'
            or (not linked and status not in ('일반', '등록공고', '실공고', '입찰공고', '재공고'))):
        return None
    title = get('title') or ''
    if site in _G2B:
        revision = _REVISION.search(number) or _ORD.search(get('url') or '')
        if not linked and revision and int(revision[1]):
            return None
    elif site == _NIA and title.startswith('[조달입찰공고]'):
        title = re.sub(r'\s*-\s*(첨부)?파일\s*(있음|없음)$', '', title.removeprefix('[조달입찰공고]'))
    elif site != _ALIO and not number.startswith(_DIRECT_BIDS):
        return None
    agency = normalize_agency(get('demand_agency') or get('agency'))
    if site in _G2B or site == _ALIO:
        agency = re.sub(r'^(?:\(재\)|재단법인)', '', agency)
    title = normalize_title(title)
    if agency in ('', '-', '미상') or not title:
        return None
    day = deadline.date() if isinstance(deadline, datetime) else deadline
    return title, agency, day, status == '재공고' or '재공고' in title


def date_only_deadline(tender):
    """날짜 검색용 하루 끝 값과 실제 마감 시각을 구분한다."""
    deadline = _field(tender, 'deadline_date')
    return (isinstance(deadline, datetime) and deadline.time() == time(23, 59, 59)
            and (_field(tender, 'source_site') in (_ALIO, '한국콘텐츠진흥원', '판판대로(중소벤처기업부)') or
                 (_field(tender, 'tender_number') or '').startswith('FEED:') or
                 '"notice_verification"' in (_field(tender, 'extra_data') or '')))


def _incubator_key(tender):
    """입주기업 모집의 생략 가능한 조사·공고 표지만 정규화한다. 게시일과 마감일도 일치해야 한다."""
    number = _field(tender, 'tender_number') or ''
    if not number.startswith(('FEED:kstartup:', 'FEED:jungnang_eminwon:')):
        return None
    if _field(tender, 'status') != '일반' or _field(tender, 'application_closed'):
        return None
    posted, end = _field(tender, 'announced_date'), _field(tender, 'deadline_date')
    if not isinstance(posted, date) or not isinstance(end, datetime):
        return None
    name = normalize_title(_field(tender, 'title'))
    term = re.fullmatch(r'(20\d\d)년?([상하]반기)([가-힣0-9a-z]{2,30}창업지원센터)(신규)?입주기업모집(공고)?', name)
    if not term:
        return None
    site = _field(tender, 'source_site')
    if number.startswith('FEED:kstartup:'):
        if (site != 'K-Startup' or not term[4] or not date_only_deadline(tender)
                or normalize_agency(_field(tender, 'agency')) != term[3]):
            return None
    else:
        if site not in ('서울 중랑구','중랑구') or term[4] or not term[5]:
            return None
        try:
            proof = json.loads(_field(tender, 'extra_data') or '{}')['notice_verification']
            if (proof['incubator_verified'] is not True or proof['deadline_source'] != '첨부 공고문'
                    or proof['date_only'] is not False or proof['deadline'] != end.isoformat(' ')):
                return None
        except (KeyError, TypeError, ValueError):
            return None
    return term[1], term[2], term[3], str(posted)[:10], end.date()


def incubator_partners(rows):
    """키워드 필터 밖의 원문과 실제 마감 시각도 찾는다. 해당 후보가 있을 때만 두 번호 범위를 조회한다."""
    keys = {k for t in rows if (k := _incubator_key(t))}
    if not keys:
        return {}
    from database import Tender, db
    numbers = Tender.tender_number
    candidates = Tender.query.filter(
        db.or_(numbers.op('GLOB')('FEED:kstartup:*'), numbers.op('GLOB')('FEED:jungnang_eminwon:*')),
        Tender.is_duplicate.isnot(True), Tender.title.contains('입주'),
        Tender.deadline_date.isnot(None)).all()
    grouped = defaultdict(list)
    for candidate in candidates:
        key = _incubator_key(candidate)
        if key in keys:
            grouped[key].append(candidate)
    partners = {}
    for group in grouped.values():
        if len(group) == 2 and date_only_deadline(group[0]) != date_only_deadline(group[1]):
            a, b = group
            partners[a.id], partners[b.id] = b, a
    return partners


def detail_partner(tender):
    """상세에서 같은 짝의 다른 원문을 연다. 이력과 충돌한 두 마감 시각은 합치지 않는다."""
    if _incubator_key(tender):
        return incubator_partners([tender]).get(tender.id)
    key = _post_key(tender, linked=True)
    shared = (tender.url or '').startswith(_DGTP_DETAIL)
    if not key and not shared:
        return None
    from database import Tender
    query = Tender.query.filter(Tender.is_duplicate.isnot(True))
    if shared:
        query = query.filter(Tender.url == tender.url)
    else:
        start = datetime.combine(key[2], time.min)
        query = query.filter(Tender.deadline_date >= start, Tender.deadline_date < start + timedelta(days=1))
    # 기관 표기는 아래 unique_cross_posts에서 원문 번호·차수 확인 여부에 따라 대조한다.
    candidates = current_notices([t for t in query if shared or (
        (other := _post_key(t, linked=True)) and other[0] == key[0] and other[2:] == key[2:])])
    aliases = {}
    unique_cross_posts(candidates, aliases=aliases)
    return next((t for t in candidates if aliases.get(t.id) == tender.id or aliases.get(tender.id) == t.id), None)


def unique_cross_posts(tenders, *, aliases=None, keep_earliest=False, incubators=None):
    """일대일 교차 게시만 한 번 표시한다. aliases에 생략된 공고 ID → 대표 ID를 남긴다."""
    groups = defaultdict(list)
    # 번호가 확인된 알리오는 제목이 같아도 다른 번호의 입찰과 짝짓지 않는다.
    refs = {i: ref for i, t in enumerate(tenders) if _field(t, 'source_site') == _ALIO
            and (ref := alio_reference(t))}
    linked = set(refs.values())
    for i, tender in enumerate(tenders):
        url = _field(tender, 'url') or ''
        if url.startswith(_DGTP_DETAIL) and _ARTICLE_ID.search(url):
            # 직접 게시판과 전국 TP에서 같은 개별 글을 전달한 경우만 묶는다.
            number = _field(tender, 'tender_number') or ''
            site = _field(tender, 'source_site')
            if number.startswith('FEED:ktpa:') or site == '대구테크노파크':
                name = normalize_title(_field(tender, 'title'))
                day = str(_field(tender, 'announced_date') or '')[:10]
                if name and day:
                    key = (url, name, day, _field(tender, 'status'))
                    groups[key].append((i, 'ktpa' if number.startswith('FEED:ktpa:') else 'dgtp'))
            continue
        booking = _incubator_key(tender)
        if booking and (incubators is None or _field(tender, 'id') in incubators):
            origin = 'startup' if date_only_deadline(tender) else 'municipal'
            groups[booking].append((i, origin))
            continue
        site = _field(tender, 'source_site')
        ref = refs.get(i)
        if linked and site in _G2B and (edition := _bid_edition(tender)) in linked:
            ref = edition
        key = _post_key(tender, linked=bool(ref))
        if key:
            if ref:
                # 번호·차수로 먼저 일대일인지 확인한 뒤 아래에서 기관을 비교한다.
                title, _, day, reissued = key
                key = (ref, title, day, reissued)
            origin = 'g2b' if site in _G2B else site
            if _field(tender, 'tender_number').startswith(_DIRECT_BIDS):
                origin = 'direct'
            groups[key].append((i, origin))
    hidden = set()
    for rows in groups.values():
        origins = {origin for _, origin in rows}
        if len(rows) == 2 and len(origins) == 2 and ('g2b' in origins or origins in ({'direct', _ALIO}, {'ktpa', 'dgtp'}, {'startup', 'municipal'})):
            first, second = rows[0][0], rows[1][0]
            if first in refs or second in refs:
                # 다른 기관과 같은 기관의 두 지사는 합치지 않는다.
                parent, branch = sorted((_post_key(tenders[i], linked=True)[1] for i in (first, second)), key=len)
                if parent != branch and not (branch.startswith(parent) and
                                              branch.endswith(('본부', '지사', '지부', '사업소', '지역단'))):
                    continue
            prefer_g2b = first in refs and rows[1][1] == 'g2b'
            if rows[0][1] == 'ktpa' or ('ktpa' not in origins and not keep_earliest
                                        and (prefer_g2b or date_only_deadline(tenders[first]))):
                first, second = second, first
            hidden.add(second)
            if aliases is not None:
                original = _field(tenders[first], 'id')
                duplicate = _field(tenders[second], 'id')
                if original is not None and duplicate is not None:
                    aliases[duplicate] = original
    return [t for i, t in enumerate(tenders) if i not in hidden]


def _revision_number(t):
    edition = _BID_EDITION.fullmatch(t.tender_number)
    if edition:
        return int(edition[2])
    # 개편 전 원번호에 저장된 공고는 URL에만 실제 차수가 남아 있다.
    order = _REVISION.search(t.tender_number) or _ORD.search(t.url or '')
    return int(order[1]) if order else 0


def procurement_version(row):
    """같은 입찰의 최초 번호와 차수를 돌려준다. 공구·재입찰 번호는 유지한다."""
    edition = _BID_EDITION.fullmatch(row.tender_number)
    if edition:
        base = '1' if edition[1].startswith('ex_service:') else '00'
        return f'FEED:{edition[1]}-{base}', int(edition[2])
    if row.source_site in _G2B and row.status != '사전규격':
        return _REVISION.sub('', row.tender_number), _revision_number(row)
    if row.source_site == _SEOUL and (row.url or '').startswith(_G2B_LINK):
        number = re.search(r'[?&](?:bidPbancNo|bidNtceNo)=([A-Za-z0-9]+)(?:&|$)', row.url, re.I)
        order = _ORD.search(row.url)
        if number and order:
            return number[1], int(order[1])
    return None


def alio_cancellations(active):
    """같은 기관·제목(원문번호 포함)·마감의 단일 원본에만 뒤따른 취소를 연결한다."""
    deadlines = {t.deadline_date for t in active if t.source_site == _ALIO and t.deadline_date}
    return {n for group in lookup(deadlines, _alio_by_deadline).values() for n in group}


def _alio_by_deadline(deadlines):
    from database import Tender

    # 검색 조건 밖의 동명 글까지 한꺼번에 확인해야 잘못 짝짓지 않는다.
    rows = Tender.query.with_entities(
        Tender.tender_number, Tender.title, Tender.agency, Tender.announced_date,
        Tender.deadline_date, Tender.status, Tender.source_site, Tender.extra_data, Tender.url,
    ).filter(Tender.source_site == _ALIO, Tender.deadline_date.in_(deadlines))
    groups = defaultdict(list)
    for row in rows:
        number = re.fullmatch(r'ALIO-(\d+)', row.tender_number)
        if not number or not row.announced_date or not row.agency:
            continue
        title = normalize_title(row.title)
        cancelled = row.status in ('취소', '취소공고')
        if cancelled:
            # [취소공고K123] → [K123]. 다른 게시물 번호나 재공고 표기는 유지한다.
            title = re.sub(r'^\[취소공고([a-z0-9-]+)\]', r'[\1]', title)
            title = re.sub(r'^(?:\[취소공고\]|\(취소공고\))', '', title)
        if title:
            ref = alio_reference(row)
            groups[(row.agency, row.deadline_date, title, ref[0] if ref else None)].append(
                (int(number[1]), row.announced_date, cancelled, row.tender_number))
    removed = defaultdict(list)
    for (_, deadline, _, _), events in groups.items():
        pending = []
        for _, announced, cancelled, number in sorted(events):
            if not cancelled:
                pending.append((announced, number))
            elif len(pending) == 1 and pending[0][0] <= announced:
                removed[deadline].append(pending.pop()[1])
    return {day: tuple(numbers) for day, numbers in removed.items()}


def _cancelled(t):
    return (t.status in ('취소공고', '취소') or
            (t.source_site == _SEOUL and '취소공고' in normalize_title(t.title)))


def _lookup_root(t):
    match = _BID_EDITION.fullmatch(t.tender_number)
    if match:
        return 'FEED:' + match[1]
    version = procurement_version(t)
    return version[0] if version else None


def _revisions_by_root(roots):
    from sqlalchemy import String, column, values
    from database import Tender

    evidence = defaultdict(list)
    # 검색어·마감일 필터 밖의 후속 차수도 본다. 공고번호 UNIQUE 색인으로 각
    # 원번호부터 -999까지 범위를 조회해 차수 누락과 공고별 추가 쿼리를 피한다.
    for start in range(0, len(roots), 2000):
        keys = values(column('root', String)).data([(n,) for n in roots[start:start + 2000]]).cte('keys')
        fields = (Tender.tender_number, Tender.source_site, Tender.announced_date, Tender.url,
                  Tender.status, Tender.title)
        revisions = Tender.query.with_entities(*fields).select_from(keys).join(
            Tender, Tender.tender_number.between(keys.c.root, keys.c.root + '-999')
        ).filter(Tender.status.is_distinct_from('사전규격'))
        # 서울시 계약마당은 공고번호가 URL에만 있다. 서로 다른 키 묶음마다 다시 읽지 않는다.
        if not start and any(not root.startswith('FEED:') for root in roots):
            revisions = revisions.union_all(Tender.query.with_entities(*fields).filter(
                Tender.source_site == _SEOUL, Tender.url.contains('Ord='),
                ~Tender.url.contains('Ord=000')))
        for row in revisions:
            order = _revision_number(row)
            if order:
                evidence[_lookup_root(row)].append((order, row.source_site, row.announced_date, _cancelled(row)))
    return {root: tuple(rows) for root, rows in evidence.items()}


def inactive_notices(tenders, *, now=None, membership_only=False):
    """공고번호별로 취소·대체 여부를 반환한다. 원래 상태와 사용자 이력은 보존한다."""
    active = [t for t in tenders if not _cancelled(t)]
    by_root = defaultdict(list)
    for t in active:
        root = _lookup_root(t)
        if root:
            by_root[root].append(t)

    inactive = {t.tender_number: '취소' for t in tenders if _cancelled(t)}
    inactive.update(dict.fromkeys(alio_cancellations(active), '취소'))
    inactive.update(linked_alio_inactive(active, now))
    latest = {}
    # 두 출처의 같은 차수가 충돌하면 먼저 읽은 쪽이 사유를 정한다. 서울시 행은
    # 첫 2,000개 뒤에 붙으므로 사유까지 표시할 때는 원래 묶음과 순서를 보존한다.
    roots = list(by_root)
    evidence = lookup(roots, _revisions_by_root) if membership_only else _revisions_by_root(roots)
    for root, originals in by_root.items():
        for order, site, announced, cancelled in evidence.get(root, ()):
            for t in originals:
                if (t.source_site != site and _SEOUL not in (t.source_site, site)
                        or order <= _revision_number(t)):
                    continue
                if t.announced_date and announced and announced < t.announced_date:
                    if _SEOUL not in (t.source_site, site) or announced.date() < t.announced_date.date():
                        continue
                if order > latest.get(t.tender_number, -1):
                    latest[t.tender_number] = order
                    inactive[t.tender_number] = '취소' if cancelled else '이전 공고'
    return inactive


def current_notices(tenders, *, now=None):
    """기본 목록은 취소되거나 후속 차수로 대체된 공고를 제외한다."""
    inactive = inactive_notices(tenders, now=now, membership_only=True)
    return [t for t in tenders if t.tender_number not in inactive and not getattr(t, 'application_closed', False)]


# 게시판 ID(bbsId 등)는 원문 번호가 아니다. 목록 주소로 한 건만 들어와도 중복으로 보지 않는다.
_ARTICLE_ID = re.compile(
    r'[?&](?:sno|nttId|nttNo|nttSeqNo|bcIdx|boardNo|notAncmtMgtNo|list_no|linkId|'
    r'bbs_seq|articleNo|pblancId|boardSeq|bidPbancNo|bidNtceNo|bfSpecRegNo|k)=([^&#]+)', re.I)
_ARTICLE_PATH = re.compile(r'/(?:detail|view|notice|applyInfoN?|pblancDetail)/(\d+)(?:[./?#]|$)', re.I)
_GNTP = 'https://www.gntp.or.kr/biz/applyInfo/'
_DGTP_DETAIL = 'https://dgtp.or.kr/bbs/BoardControllView.do?'
_SMART_FACTORY = 'https://www.smart-factory.kr/usr/bg/ba/ma/bsnsPbancDtl'
_SHARED_LINKS = (
    _SMART_FACTORY + '?',
    _GNTP, _DGTP_DETAIL, 'https://www.bizinfo.go.kr/sii/siia/selectSIIA200Detail.do?',
    'https://www.ctp.or.kr/business/datadetail.do?seq=',
    'https://www.ptp.or.kr/main/board/view.do?',
)
_G2B_LINK = 'https://www.g2b.go.kr/link/'
_HASH_SUFFIX = re.compile(r'-[0-9A-F]{8}$')
_PAGED_BOARDS = {
    '성동구': ('https://www.sd.go.kr/main/selectBbsNttView.do', 'nttNo'),
    '부산광역시': ('https://www.busan.go.kr/nbgosi/view', 'sno'),
    '보건복지부': ('https://www.mohw.go.kr/board.es', 'list_no'),
    '한국콘텐츠진흥원': ('https://www.kocca.kr/kocca/pims/view.do', 'intcNo'),
    '한국산업인력공단': ('https://www.hrdkorea.or.kr/3/1/1', 'k'),
    '한국보건산업진흥원': ('https://www.khidi.or.kr/board/view', 'linkId'),
}
_LIST_OPTIONS = frozenset(('pageNo', 'pageNum', 'pageIndex', 'curPage', 'nPage',
                           'rowCnt', 'no1', 'maxIndex', 'minIndex',
                           'searchType', 'searchText', 'schType', 'schText', 'schStartDate',
                           'schEndDate', 'boardStyle', 'categoryId', 'continent', 'country'))


def _paged_url(t):
    """검증한 게시판에서 글 번호·게시판·차수를 유지하고 목록 이동·검색 조건만 제외한다."""
    board = _PAGED_BOARDS.get(t.get('source_site'))
    if not board:
        return None
    path, _, query = (t.get('url') or '').partition('?')
    if path != board[0]:
        return None
    pairs = parse_qsl(query, keep_blank_values=True)
    ids = [v for k, v in pairs if k == board[1]]
    pattern = r'[a-zA-Z0-9]+' if board[1] == 'intcNo' else r'[0-9]+'
    if len(ids) != 1 or not re.fullmatch(pattern, ids[0]):
        return None
    retained = sorted((k, v) for k, v in pairs if k not in _LIST_OPTIONS)
    return path + '?' + urlencode(retained)


def _best_record(records, incoming):
    """원문 번호가 같은 과거 자료가 여러 개라면 제목·게시일이 일치한 자료를 우선한다."""
    if len(records) == 1:
        return records[0]
    day = str(incoming.get('announced_date') or '')[:10]
    title = normalize_title(incoming.get('title'))
    return max(records, key=lambda row: (
        normalize_title(row.get('title')) == title,
        str(row.get('announced_date') or '')[:10] == day,
        row.get('tender_number') == incoming.get('tender_number'),
        row.get('id') or 0,
    ))


_BOARD_ARTICLES = (
    re.compile(r'https://www\.nipa\.kr/home/2-2/(\d+)/?(?:[?#]|$)'),
    re.compile(r'https://www\.kosac\.re\.kr/menus/274/bns/((?:PBANC_|ANCM)\d+)/?(?:[?#]|$)'),
    re.compile(r'https://www\.motie\.go\.kr/kor/article/ATCL2826a2625/(\d+)/view/?(?:[?#]|$)'),
)
_BOARD_QUERY = {
    _SMART_FACTORY: re.compile(r'\?pbancId=([0-9]{4}-[A-Z]+-\d+&pbancSn=\d+)$'),
    'https://www.kocca.kr/kocca/pims/view.do': re.compile(r'[?&]intcNo=([a-zA-Z0-9]+)(?:&|$)'),
    'https://www.sba.seoul.kr/Pages/BusinessApply/PostingDetail.aspx':
        re.compile(r'[?&]mid=([a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12})(?:&|$)', re.I),
    'https://www.ctp.or.kr/business/datadetail.do': re.compile(r'[?&]seq=(\d+)(?:&|$)'),
    'https://www.ptp.or.kr/main/board/view.do': re.compile(r'[?&]board_idx=(\d+)(?:&|$)'),
}


def _article_id(url):
    """원문을 인정한 모든 경로에서 같은 규칙으로 식별자를 뽑는다. mid 등은 특정 상세 주소만 허용한다."""
    match = _ARTICLE_ID.search(url) or _ARTICLE_PATH.search(url)
    if match:
        return match[1]
    query_key = _BOARD_QUERY.get(url.partition('?')[0])
    if query_key:
        match = query_key.search(url)
        return match[1] if match else None
    for pattern in _BOARD_ARTICLES:
        match = pattern.match(url)
        if match:
            return match[1]
    return None


def _detail_url(t):
    url = t.get('url') or ''
    if not url.startswith(('http://', 'https://')):
        return None
    if url.startswith(_G2B_LINK):
        # 서울시 입찰공고는 같은 나라장터 원문에 화면 옵션을 붙인다. 차수는 유지한다.
        url = url.removesuffix('&pbancType=pbanc')
        if t.get('source_site') in _G2B:
            revision = _REVISION.search(t.get('tender_number') or '')
            order = _ORD.search(url)
            if revision and (not order or int(revision[1]) != int(order[1])):
                return None
    elif url.startswith('https://www.gntp.or.kr/biz/applyInfoN/'):
        url = url.replace('/biz/applyInfoN/', '/biz/applyInfo/')
    return url if _article_id(url) else None


def _article_number(number, url, *, legacy=False):
    article = _article_id(url)
    if url.startswith(('https://www.hrdkorea.or.kr/3/1/1?', 'https://www.khidi.or.kr/board/view?')):
        # 서로 다른 도메인이나 추가 차수로 주소가 달라지면 보조 번호도 분리한다.
        article = url
    if not legacy and url.startswith(_G2B_LINK):
        order = _ORD.search(url)
        if order:
            article += f'-{int(order[1]):03d}'
    return number + '-' + hashlib.sha256(article.encode()).hexdigest()[:12]


def _resolve_collision(t, previous, url):
    """기존 번호가 차수 없는 옛 나라장터 번호 또는 제목 해시일 때만 분리한다."""
    number = t['tender_number']
    if t.get('source_site') in _G2B:
        # 예전에는 001이 먼저 들어오면 원번호가 001을 가리켰다. 기존 행은 바꾸지 않는다.
        revision = _ORD.search(previous.get('url') or '')
        if not _REVISION.search(number) and revision and int(revision[1]):
            return number + '-000'
    elif url and _HASH_SUFFIX.search(number) and previous.get('source_site') == t.get('source_site'):
        # GenericCrawler가 생성하던 제목 해시의 충돌은 상세 글 번호가 달라야 확정한다.
        old = _detail_url(previous)
        if old and old != url:
            digest = hashlib.md5((t.get('title') or '').encode('utf-8')).hexdigest()[:8].upper()
            if number.endswith('-' + digest) and _article_number(number, old) != _article_number(number, url):
                return _article_number(number, url)
    return number


def _same_article(candidate, incoming, url):
    if candidate['source_site'] == incoming.get('source_site'):
        return False
    if url.startswith(_G2B_LINK):
        return True
    return url.startswith(_SHARED_LINKS) and any(
        (row.get('tender_number') or '').startswith('FEED:') for row in (candidate, incoming))


def _source_priority(t):
    if t.get('source_site') in _G2B:
        return 0
    # 동일 사업을 전달하는 전국 TP 목록보다 상세 마감이 있는 기관 원문을 먼저 확인한다.
    return 2 if (t.get('tender_number') or '').startswith('FEED:ktpa:') else 1


def remove_duplicates(tenders, existing_tender_numbers=None, existing_titles=None, existing_urls=None,
                      *, existing_rows=()):
    """(신규, 중복)을 반환한다. 기존 호출 호환용 제목 집합만으로는 중복을 판정하지 않는다."""
    numbers = {n: {} for n in existing_tender_numbers or ()}
    details = {url: {} for url in existing_urls or ()}
    board_records = defaultdict(list)
    for row in existing_rows:
        number = row['tender_number']
        numbers[number] = row
        board_url = _paged_url(row)
        if board_url:
            board_records[board_url].append(row)
        url = _detail_url(row)
        if url:
            details[url] = row
        if row['source_site'] in _G2B and not _REVISION.search(number):
            revision = _ORD.search(url or '')
            if revision and int(revision[1]):
                numbers.setdefault(f"{number}-{int(revision[1]):03d}", row)

    # 같은 나라장터 원문이 한 배치에 있으면 API 쪽을 대표로 쓰되, 반환 순서는 유지한다.
    tenders = list(tenders)
    for i in sorted(range(len(tenders)), key=lambda i: _source_priority(tenders[i])):
        t = tenders[i]
        if numbers.get(t.get('tender_number')) is t:
            # 같은 페이지를 재사용할 때 첫 원소의 is_duplicate까지 바뀌지 않게 한다.
            t = tenders[i] = t.copy()
        t.pop('duplicate_reason', None)
        t.pop('duplicate_of', None)
        original = number = t.get('tender_number')
        board_url = _paged_url(t)
        if board_url and board_records.get(board_url):
            old = _best_record(board_records[board_url], t)
            t.update(is_duplicate=True, duplicate_reason='url', duplicate_of=old['tender_number'])
            continue
        url = _detail_url(t)
        if number and number in numbers:
            number = t['tender_number'] = _resolve_collision(t, numbers[number], url)

        previous = numbers.get(number)
        reason = 'number'
        if previous is None and url in details:
            candidate = details[url]
            # 같은 URL이라도 서로 다른 현행 번호가 확실하면 그대로 둔다.
            # 원문 주소에 게시물 번호가 확인되는 출처 조합만 연결한다.
            if (not candidate or _same_article(candidate, t, url)
                    or _HASH_SUFFIX.search(candidate.get('tender_number') or '')
                    or _HASH_SUFFIX.search(original or '')):
                previous = candidate
                reason = 'url'

        t['is_duplicate'] = previous is not None
        if previous is not None:
            t['duplicate_reason'] = reason
            if previous.get('source_site') == t.get('source_site') and previous.get('tender_number'):
                t['duplicate_of'] = previous['tender_number']
            elif (reason == 'url' and previous.get('source_site') == _SEOUL
                  and t.get('source_site') in _G2B and url.startswith(_G2B_LINK)):
                t['duplicate_of'] = previous['tender_number']
        else:
            if number:
                numbers[number] = t
            if board_url:
                board_records[board_url].append(t)
            if url:
                details[url] = t

    return ([t for t in tenders if not t['is_duplicate']],
            [t for t in tenders if t['is_duplicate']])


def _existing_rows(tenders):
    """번호 인덱스로 재수집을 먼저 확인하고 신규 후보의 상세주소만 DB와 비교한다."""
    from database import Tender

    query = Tender.query.with_entities(Tender.tender_number, Tender.source_site, Tender.url)
    numbers = {t['tender_number'] for t in tenders if t.get('tender_number')}
    requested = defaultdict(set)
    for t in tenders:
        number = t.get('tender_number') or ''
        board_url = _paged_url(t)
        if board_url:
            requested[t['source_site']].add(board_url)
        if t.get('source_site') in _G2B and number:
            root = _REVISION.sub('', number)
            numbers.update((root, root + '-000'))
        elif _HASH_SUFFIX.search(number):
            url = _detail_url(t)
            if url:
                numbers.add(_article_number(number, url))
                if url.startswith(_G2B_LINK):
                    # 예전 서울시 동명 공고의 보조 번호에는 차수가 없다. 같은 원문일 때만
                    # details[url]로 연결하므로 저장된 관심·검토 이력과 기존 번호를 유지한다.
                    numbers.add(_article_number(number, url, legacy=True))
    known = {}
    # URL 열에는 색인이 없다. 이 게시판의 유효한 이전 연도·임의 번호와 제목 해시 모두
    # 기관명- 접두사가 있으므로 공고번호 색인에서 요청한 기관의 구간만 읽는다.
    for site, wanted in requested.items():
        board = query.add_columns(Tender.id, Tender.title, Tender.announced_date)
        for row in board.filter(Tender.tender_number.op('GLOB')(site + '-*'), Tender.source_site == site):
            record = row._asdict()
            if row.tender_number in numbers or _paged_url(record) in wanted:
                known[row.tender_number] = row.url
                yield record
    numbers = list(numbers - known.keys())
    for start in range(0, len(numbers), 5000):
        for row in query.filter(Tender.tender_number.in_(numbers[start:start + 5000])):
            known[row.tender_number] = row.url
            yield row._asdict()

    urls = set()
    for t in tenders:
        if _paged_url(t):
            continue
        number = t.get('tender_number') or ''
        if number in known and (known[number] == t.get('url') or not _HASH_SUFFIX.search(number)):
            continue
        url = _detail_url(t)
        if url:
            # 수정된 제목이 다른 글과 같아진 경우 기존 제목의 원문도 확인한다.
            # 보조 번호까지 이미 저장된 동명 공고는 주소를 다시 조회할 필요가 없다.
            if number in known and _article_number(number, url) in known:
                continue
            urls.add(url)
            if url.startswith(_G2B_LINK):
                urls.add(url + '&pbancType=pbanc')
            elif url.startswith(_GNTP):
                urls.add(url.replace('/biz/applyInfo/', '/biz/applyInfoN/'))
    if urls:
        for row in query.filter(Tender.url.in_(urls)):
            if row.tender_number not in known:
                yield row._asdict()


def mark_duplicates_in_db(app, new_tenders):
    """저장 전 중복을 표시한다. 기존 DB와 사용자 이력은 바꾸지 않는다."""
    with app.app_context():
        unique, duplicate = remove_duplicates(new_tenders, existing_rows=_existing_rows(new_tenders))
        return unique, len(duplicate)
