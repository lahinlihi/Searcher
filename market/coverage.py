"""사업동향 비교에 쓸 평일과 수집처를 판정한다. 공고가 없는 날도 수집 기록으로 판단한다."""
from collections import defaultdict
from datetime import date, timedelta
from functools import lru_cache
import json
from threading import Lock
from time import monotonic

from flask import current_app

from database import CrawlLog, Tender, db


def _weekdays(begin, end):
    result = defaultdict(list)
    for i in range((end - begin).days):
        day = begin + timedelta(days=i)
        if day.weekday() < 5:
            result[day.weekday()].append(day)
    return result


def _pairs(previous_start, start, stop, today):
    # 각 요일이 양쪽에 모두 있는 횟수만큼만, 각 기간의 끝에서부터 고른다.
    previous = _weekdays(previous_start, start)
    current = _weekdays(start, min(stop, today))
    pairs = []
    for weekday, days in current.items():
        pairs.extend(zip(reversed(previous[weekday]), reversed(days)))
    return sorted(pairs, key=lambda pair: pair[1])


def _history(version):
    # 공고일은 게시일 기준, 최초 저장 시각은 DB의 UTC를 한국 날짜로 환산한다.
    rows = db.session.query(Tender.source_site, db.func.min(Tender.announced_date),
                            db.func.min(Tender.created_at)).group_by(Tender.source_site)
    return {name: (notice.date(), (saved + timedelta(hours=9)).date())
            for name, notice, saved in rows if notice and saved}


def _normal(info):
    count = info.get('count')
    expected = info.get('expected_count')
    complete = info.get('range_complete')
    return (info.get('success') is True and type(count) is int and count > 0
            and not info.get('warning') and not info.get('errors') and not info.get('error')
            and (complete is None or complete is True)
            and (expected is None or (type(expected) is int and expected == count)))


def _since(info, day):
    # 조회 시작일만으로는 마지막 쪽까지 수집했는지 확인할 수 없다.
    if info.get('range_complete') is not True and info.get('expected_count') is None:
        return None
    try:
        since = date.fromisoformat(info.get('since'))
    except (ValueError, TypeError):
        return None
    return since if since <= day else None


def _evidence(begin, today, version):
    # 뒤에 완료한 소급 조회도 확인한다. 회차가 부분 성공이면 출처별로 따로 판단한다.
    rows = db.session.query(CrawlLog.started_at, CrawlLog.site_results).filter(
        CrawlLog.started_at >= begin, CrawlLog.completed_at >= CrawlLog.started_at,
        CrawlLog.completed_at < today + timedelta(days=1),
        CrawlLog.status.in_(('completed', 'partial')))
    names, keys = defaultdict(set), defaultdict(set)
    successes = []
    for started, payload in rows.yield_per(50):
        try:
            sites = json.loads(payload or '{}')
        except (ValueError, TypeError, RecursionError):
            continue
        if not isinstance(sites, dict):
            continue
        day = started.date()
        for key, info in sites.items():
            if not key or not isinstance(info, dict):
                continue
            name = info.get('name')
            if name is not None and not isinstance(name, str):
                continue
            if name:
                names[key].add(name)
                keys[name].add(key)
            if _normal(info):
                successes.append((key, name, day, _since(info, day)))

    ran, ranges = defaultdict(set), defaultdict(set)
    for key, name, day, since in successes:
        # 옛 기록의 출처명은 수집 키와 이름이 일대일일 때만 복원한다.
        if not name and len(names[key]) == 1:
            name = next(iter(names[key]))
        if not name or len(keys[name]) != 1:
            continue
        ran[name].add(day)
        if since:
            ranges[name].add((since, day))
    return dict(ran), dict(ranges)


class _Cache:
    """공개 기록만 앱별로 재사용한다. 여러 화면에서 동시에 열어도 한 번만 읽는다."""

    def __init__(self):
        self.lock = Lock()
        self.history = lru_cache(maxsize=1)(_history)
        self.evidence = lru_cache(maxsize=2)(_evidence)

    def read(self, previous_start, today):
        # 최근 90일씩 두 기간은 날짜를 바꿔도 같은 기록을 쓴다.
        begin = min(previous_start, date.fromordinal(max(1, today.toordinal() - 180)))
        with self.lock:
            last = db.session.query(CrawlLog.id, CrawlLog.status, CrawlLog.completed_at).order_by(
                CrawlLog.id.desc()).first()
            version = int(monotonic() // 120)
            ran, ranges = self.evidence(begin, today, (last, version))
            if not ran:
                return {}, ran, ranges
            latest = db.session.query(db.func.max(Tender.id)).scalar()
            return self.history((latest, version)), ran, ranges


def comparison(previous_start, start, stop, today, eligible_sources):
    """양쪽 공고일과 수집 근거가 있는 출처만 고른다. 종료일은 포함하지 않는다."""
    pairs = _pairs(previous_start, start, stop, today)
    result = dict(sources=[], recovered=[], reasons={}, reason='',
                  previous_dates=[old.isoformat() for old, _ in pairs],
                  dates=[new.isoformat() for _, new in pairs])
    if not pairs:
        result['reason'] = '오늘과 주말을 빼면 양쪽에 같은 요일이 없습니다.'
        return result
    if not eligible_sources:
        result['reason'] = '선택한 조건에 비교할 출처가 없습니다.'
        return result

    cache = current_app.extensions.get('trend_coverage')
    if cache is None:
        cache = current_app.extensions.setdefault('trend_coverage', _Cache())
    history, ran, ranges = cache.read(previous_start, today)
    required = {d for pair in pairs for d in pair}
    for name in sorted(eligible_sources):
        days = ran.get(name, set())
        if not days:
            result['reasons'][name] = '정상 수집 기록을 확인할 수 없음'
        elif name not in history or max(history[name]) > previous_start:
            result['reasons'][name] = '비교 시작일까지 공고와 저장 이력이 확인되지 않음'
        elif not any(previous_start <= d < start for d in days):
            result['reasons'][name] = '직전 기간에 정상 수집 기록이 없음'
        else:
            missing = required - days
            for since, day in ranges.get(name, ()):
                if not missing:
                    break
                missing = {d for d in missing if not since <= d <= day}
            if missing:
                result['reasons'][name] = f'비교 평일 중 {len(missing)}일의 수집 근거 부족'
                continue
            result['sources'].append(name)
            if not required <= days:
                result['recovered'].append(name)
    if not result['sources']:
        result['reason'] = '양쪽의 비교 평일에 수집 근거가 모두 확인되는 출처가 없습니다.'
    return result
