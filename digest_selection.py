"""개인 메일 후보를 읽기 전용 연결 하나로 선별한다. 시간 기준은 한국시간이다."""
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
import re
from types import SimpleNamespace
import unicodedata
from urllib.parse import urlsplit

from deduplication import (alio_reference, date_only_deadline, normalize_title,
                           procurement_version, unique_cross_posts)
from hr_news import is_noise, _grams, _norm, _overlap_coef
from notice_kinds import classify_notice


_LIMIT = 50  # 발송 이력과 대조하기 전, 종류별 후보 상한
_KST = timezone(timedelta(hours=9))
_PROMO = re.compile(r'\[(?:광고|협찬|홍보|포토|사진|인사|부고|보도자료|동정)\]|'
                    r'유료광고|선착순.{0,12}(?:증정|할인)|수혜주|급등주|특징주|목표주가|무료체험이벤트')
_CANCELED = re.compile(r'취소(?:안내)?공고|(?:입찰|등록|공고)취소|\(취소\)$')
_CONTRACT = re.compile(r'견적서?제출|(?:관리|구축|운영|제작|구매|대행|보수|발송|개발)용역|'
                       r'수행기관(?:공모|모집)|참여기업모집|용역입찰|사업자선정')
_CLOSED = {'신청마감', '접수마감', '공모종료', '마감', '종료', '마감공고'}
_CANCEL_STATUS = {'취소공고', '취소'}


def _text(raw):
    # 한국어 띄어쓰기는 유연하게, 영문 약어 AI와 AIR·BRAIN은 구별한다.
    text = unicodedata.normalize('NFKC', raw or '').casefold()
    return re.sub(r'(?<=[가-힣])[\s·]+(?=\w)|(?<=\w)[\s·]+(?=[가-힣])', '', text)


def _rules(words):
    rules = []
    for word in words or ():
        terms = []
        for part in word.split('+'):
            term = _text(part.strip())
            if term:
                pattern = re.escape(term)
                if 'a' <= term[0] <= 'z':
                    pattern = '(?<![a-z])' + pattern
                if 'a' <= term[-1] <= 'z':
                    pattern += '(?![a-z])'
                terms.append(re.compile(pattern))
        if terms:
            rules.append((word, terms))
    return rules


def _match(text, rules, snippets=None):
    for name, terms in rules:
        if all(t.search(text) for t in terms):
            if snippets is None or any(t.search(s) for s in snippets for t in terms):
                return name
    return None


def _object(raw):
    try:
        data = json.loads(raw or '{}')
        return data if isinstance(data, dict) else {}
    except (TypeError, ValueError, RecursionError):
        return {}


def safe_link(link):
    if not isinstance(link, str) or re.search(r'[\s\\\x00-\x1f]', link):
        return False
    try:
        u = urlsplit(link)
        return (u.scheme in ('http', 'https') and bool(u.hostname) and u.username is None
                and u.password is None and u.port != 0)
    except ValueError:
        return False


def _same_story(headline, evidence, accepted):
    # 다른 매체가 제목을 바꾼 보도는 제목과 요약 양쪽이 비슷한 경우에만 묶는다.
    for previous, lead in accepted:
        title_share = _overlap_coef(headline, previous)
        if headline == previous or (title_share >= .85 and _overlap_coef(evidence, lead) >= .15):
            return True
        if title_share >= .25 and min(len(evidence), len(lead)) >= 20:
            overlap = _overlap_coef(evidence, lead)
            if overlap >= .5 or (title_share >= .4 and overlap >= .4):
                return True
    return False


def _news(conn, include, exclude, start, now):
    # 두 자료의 ID 범위는 다르다. 검색에 쓴 단어나 API 순위만 일치한 결과는 보내지 않는다.
    sources = [r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name IN ('hr_news','digest_news')")]
    if not sources:
        return []
    select = """SELECT id, title, source, original_link, naver_link, pub_date, passages, tier
                FROM {} WHERE pub_date>=:start AND pub_date<=:end AND is_noise=0"""
    sql = ' UNION ALL '.join(select.format(table) for table in sources)
    rows = conn.execute(sql + ' ORDER BY pub_date DESC, tier ASC, id DESC',
                        {'start': start, 'end': now.replace(tzinfo=_KST).isoformat()})
    items, links, accepted = [], set(), []
    for row in rows:
        title, source = row['title'] or '', row['source'] or ''
        text = _text(title)
        if len(title) < 8 or not _match(text, include) or not source or is_noise(title, source):
            continue
        published = _as_date(row['pub_date'])
        if not published or published > now or _PROMO.search(normalize_title(title)):
            continue
        snippets = [_text(s) for s in _object(row['passages']).values()
                    if isinstance(s, str) and len(s.strip()) >= 20]
        reason = _match(text, include, snippets)
        if not reason or (exclude and any(_match(field, exclude) for field in [text, *snippets])):
            continue
        url = next((u for u in (row['original_link'], row['naver_link']) if safe_link(u)), None)
        if not url or url in links:
            continue
        links.add(url)
        # 요약문은 일치 여부 판단에만 쓴다. 본문이나 검색어 묶음은 절대 반환하지 않는다.
        fingerprint = _norm(text)
        headline = _grams(fingerprint, 3)
        evidence = _grams(_norm(max(snippets, key=len)), 3)
        if not headline or _same_story(headline, evidence, accepted):
            continue
        accepted.append((headline, evidence))
        items.append(dict(id=row['id'], key='news:' + sha256(fingerprint.encode()).hexdigest(),
                          title=title, source=source, date=row['pub_date'][:10], url=url, reason=reason))
        if len(items) >= _LIMIT:
            break
    return items


def _opportunity(title, status):
    text = normalize_title(title)
    if status in _CLOSED or status in _CANCEL_STATUS or status == '결과공고':
        return False
    if _CANCELED.search(text) and not re.search(r'신규공고|새로공고|재공고', text):
        return False
    kind = classify_notice(title, status)
    # 예: '불법주정차 단속장비 유지보수 용역', '채용촉진 지원사업 수행기관 모집'.
    if kind in ('행정처분·통지', '채용'):
        return bool(_CONTRACT.search(text))
    return kind != '결과'


def _as_date(value):
    if value:
        try:
            parsed = datetime.fromisoformat(value)
            if parsed.tzinfo:
                parsed = parsed.astimezone(_KST).replace(tzinfo=None)
            return parsed
        except (TypeError, ValueError, OverflowError):
            pass
    return None


def _unlinked_cancellations(groups):
    """알리오 번호순으로 같은 기관·마감·제목의 바로 앞 단독 원본만 취소한다."""
    removed = set()
    for events in groups.values():
        pending = []
        for _, day, cancelled, post_id in sorted(events):
            if not cancelled:
                pending.append((day, post_id))
            elif len(pending) == 1 and pending[0][0] <= day:
                removed.add(pending.pop()[1])
    return removed


def _active(rows, include, exclude, now):
    # ORM의 current_notices는 앱 전역 DB에 연결한다. 여기서는 전달받은 동일 DB의
    # 기간 내 전체 차수를 먼저 대조한다. 제목이 바뀐 취소·대체도 선별에 반영한다.
    latest, candidates, alio = {}, [], defaultdict(list)
    for row in rows:
        entry = SimpleNamespace(**row)
        entry.announced_date = _as_date(entry.announced_date)
        if not entry.announced_date or entry.announced_date > now:
            continue
        entry.g2b = entry.source_site.startswith('나라장터 API')
        entry.version = procurement_version(entry)
        cancelled = entry.status in _CANCEL_STATUS
        if entry.version:
            root, order = entry.version
            latest[root] = max(latest.get(root, (-1,)), (order, cancelled, entry.g2b))
        elif entry.source_site == '알리오 공공기관 입찰공고':
            entry.version = alio_reference(entry)
            seq = re.fullmatch(r'ALIO-(\d+)', entry.tender_number)
            if not entry.version and seq and entry.agency and entry.deadline_date:
                name = normalize_title(entry.title)
                if cancelled:
                    name = re.sub(r'^\[취소공고([a-z0-9-]+)\]', r'[\1]', name)
                    name = re.sub(r'^\[취소공고\]|^\(취소공고\)', '', name)
                alio[entry.agency, entry.deadline_date, name].append(
                    (int(seq[1]), entry.announced_date, cancelled, entry.id))
        if entry.is_duplicate:
            continue
        title = _text(entry.title)
        match = _match(title, include)
        if not match or _match(title, exclude) or not _opportunity(entry.title, entry.status):
            continue
        entry.deadline_date = _as_date(entry.deadline_date)
        if entry.deadline_date and entry.deadline_date <= now:
            continue
        if str(_object(entry.extra_data).get('application_status')) in _CLOSED:
            continue
        entry.reason = match
        candidates.append(entry)

    removed = _unlinked_cancellations(alio)
    for entry in candidates:
        if entry.id in removed:
            continue
        if entry.version:
            root, order = entry.version
            # 검증된 나라장터 번호가 있으면 알리오·서울의 같은 차수를 다시 보내지 않는다.
            if (order, False, entry.g2b) < latest.get(root, (-1,)):
                continue
        yield entry


def tender_key(tender):
    version = procurement_version(tender) or alio_reference(tender)
    return 'tender:' + (f'{version[0]}:{version[1]}' if version else tender.tender_number)


_TENDER_FIELDS = """t.id,t.title,t.tender_number,t.agency,t.demand_agency,t.source_site,t.url,t.status,
                    t.announced_date,t.deadline_date,t.extra_data,t.is_duplicate"""


def _batch_rows(conn, numbers, include):
    """신규 번호와 취소·정정 판단에 필요한 다른 회차의 근거만 색인으로 읽는다."""
    if not numbers:
        return []
    # json_each는 회차가 커져도 SQLite의 바인딩 변수 상한을 넘지 않는다.
    query = f"""SELECT {_TENDER_FIELDS} FROM tenders AS t
                WHERE tender_number IN (SELECT value FROM json_each(?))"""
    rows = {r['id']: r for r in conn.execute(query, (json.dumps(list(numbers)),))}
    roots, days = set(), set()
    for row in rows.values():
        if not _match(_text(row['title']), include):
            continue
        entry = SimpleNamespace(**row)
        version = procurement_version(entry) or alio_reference(entry)
        if version:
            root = version[0]
            # 공기업 자체 번호는 마지막 숫자가 최초 차수이므로 그 앞까지가 조회 범위다.
            roots.add(root.rsplit('-', 1)[0] if root.startswith('FEED:') else root)
        # 입찰번호가 없는 교차 게시와 알리오 취소는 같은 마감일의 원문으로 검증한다.
        if not entry.source_site.startswith('나라장터 API') and entry.deadline_date:
            days.add(entry.deadline_date[:10])

    for keys, condition in (
        (roots, "tender_number BETWEEN k.value AND k.value || '-999'"),
        (days, "deadline_date >= k.value AND deadline_date < date(k.value,'+1 day')"),
    ):
        if keys:
            query = f"""SELECT {_TENDER_FIELDS} FROM json_each(?) AS k CROSS JOIN tenders AS t
                        WHERE {condition}"""
            for row in conn.execute(query, (json.dumps(list(keys)),)):
                rows[row['id']] = row
    if any(not root.startswith('FEED:') for root in roots):
        # 서울시는 자체 번호로 저장하고 실제 입찰번호·차수는 원문 링크에만 둔다.
        query = f"""SELECT {_TENDER_FIELDS} FROM tenders AS t WHERE source_site='서울특별시 입찰공고'
                    AND url LIKE 'https://www.g2b.go.kr/link/%Ord=%'"""
        for row in conn.execute(query):
            version = procurement_version(SimpleNamespace(**row))
            if version and version[0] in roots:
                rows[row['id']] = row
    return rows.values()


def _tenders(conn, include, exclude, start, now, new_numbers):
    if new_numbers is None:
        rows = conn.execute(
            f"""SELECT {_TENDER_FIELDS} FROM tenders AS t WHERE announced_date>=? AND announced_date<?""",
            (start, (now.date() + timedelta(days=1)).isoformat()))
    else:
        rows = _batch_rows(conn, new_numbers, include)
    active = sorted(_active(rows, include, exclude, now), key=lambda t: not t.g2b)
    ordered = sorted(unique_cross_posts(active), key=lambda t: (t.announced_date, t.id), reverse=True)
    items, seen = [], set()
    for t in ordered:
        # 다른 회차는 판정 근거에만 사용하고 후보 상한을 적용하기 전에 제외한다.
        if new_numbers is not None and t.tender_number not in new_numbers:
            continue
        key = tender_key(t)
        if key in seen:
            continue
        seen.add(key)
        end = '미확인'
        if t.deadline_date:
            end = t.deadline_date.strftime('%Y-%m-%d' if date_only_deadline(t) else '%Y-%m-%d %H:%M')
        items.append(dict(id=t.id, key=key, title=t.title, agency=t.demand_agency or t.agency,
                          date=t.announced_date.date().isoformat(), deadline=end, reason=t.reason))
        if new_numbers is None and len(items) >= _LIMIT:
            break
    return items


def select_items(conn, prefs, now, *, new_numbers=None):
    """미리보기·뉴스는 최근 일주일, 실제 공고 발송은 이번 수집의 신규 번호만 대상으로 한다."""
    start = (now.date() - timedelta(days=7)).isoformat()
    news = _rules(prefs.get('news_keywords'))
    bids = _rules(prefs.get('tender_keywords'))
    return {
        'news': _news(conn, news, _rules(prefs.get('news_exclude')), start, now) if news else [],
        'tenders': _tenders(conn, bids, _rules(prefs.get('tender_exclude')), start, now,
                            new_numbers) if bids else [],
    }
