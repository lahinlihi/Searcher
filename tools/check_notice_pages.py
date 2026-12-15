"""공개 목록의 페이지 이동을 점검한다. 기본은 최근 수집 기록만 읽는다.

python tools/check_notice_pages.py --live --output paging_feeds.json
python tools/check_notice_pages.py --recheck bizinfo kstartup --output checked.json
--live를 붙여도 최근 다중 페이지 확인 기록이 있거나 요청이 제한된 곳은 호출하지 않는다.
"""
import argparse
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import date, timedelta
import json
from pathlib import Path
import sqlite3
import sys
import time
from urllib.parse import urlsplit

import requests

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from crawlers.community_sources import FEEDS as COMMUNITY
from crawlers.enterprise_sources import FEEDS as ENTERPRISES
from crawlers.grant_sources import FEEDS as GRANTS
from crawlers.notice_feed import NoticeCrawler
from crawlers.province_sources import FEEDS as PROVINCES
from crawlers.town_sources import FEEDS as TOWNS


FEEDS = {**PROVINCES, **GRANTS, **ENTERPRISES, **COMMUNITY, **TOWNS}
_SINGLE = {'korail_bid', 'ex_service'}
_EXCLUDE = {'www.cleaneye.go.kr', 'www.jeonbuk.go.kr', 'ebid.lh.or.kr', 'apis.data.go.kr'}


def _result(method, verdict, note, first=None, second=None, new_ids=None):
    return dict(method=method, first=first, second=second, new_ids=new_ids,
                verdict=verdict, note=note)


def recent_logs(path):
    """기록 형식이 바뀌거나 최근 결과가 실패한 경우 과거의 성공으로 덮지 않는다."""
    latest = {}
    since = (date.today() - timedelta(days=6)).isoformat()
    with closing(sqlite3.connect(Path(path).resolve().as_uri() + '?mode=ro', uri=True)) as conn:
        for number, payload in conn.execute(
                'SELECT id,site_results FROM crawl_logs WHERE started_at>=? AND completed_at IS NOT NULL '
                'ORDER BY id DESC', (since,)):
            for key, entry in json.loads(payload or '{}').items():
                if key in FEEDS:
                    latest.setdefault(key, (number, entry))
            if len(latest) == len(FEEDS):
                break
    return latest


def history_result(key, record):
    if not record:
        return _result('log', 'unverified', '최근 7일 기록 없음')
    number, entry = record
    pages, count = entry.get('pages_read') or 0, entry.get('count') or 0
    if not entry.get('success') or entry.get('errors') or entry.get('warning') or not pages or not count:
        return _result('log', 'unverified', f'기록 {number} 정상 수집 증거 부족')
    if key in _SINGLE and pages == 1:
        return _result('log', 'single_response', f'기록 {number} 기간 전체를 한 응답에서 수신', count)
    if pages > 1:
        if 'page_checks' in entry:
            checks = entry['page_checks']
            if not isinstance(checks, list) or len(checks) != pages:
                return _result('log', 'unverified', f'기록 {number} 쪽별 기록 누락')
            for index, item in enumerate(checks, 1):
                if (not isinstance(item, dict) or item.get('page') != index or item.get('skipped') != 0
                        or any(type(item.get(k)) is not int for k in ('rows', 'new', 'repeated'))
                        or item['new'] <= 0 or item.get('unread')
                        or type(item.get('within_page', 0)) is not int
                        or not 0 <= item.get('within_page', 0) <= item['repeated']
                        or item['new'] + item['repeated'] != item['rows']):
                    return _result('log', 'unverified', f'기록 {number} {index}쪽 불완전')
            first, second = checks[:2]
            a = first['rows'] - first.get('within_page', 0)
            b = second['rows'] - second.get('within_page', 0)
            verdict = 'overlap' if b > second['new'] else 'distinct'
            return _result('log', verdict, f'기록 {number} 실제 수집 중 쪽별 번호 비교',
                           a, b, second['new'])
        # NoticeCrawler.crawl은 둘째 쪽에 새 고유번호가 없으면 오류로 종료한다.
        # 로그의 count는 기간 필터를 거쳐 저장한 수라 쪽별 원본 개수로 환산할 수 없다.
        return _result('log', 'advanced_log',
                       f'기록 {number} 총 {pages}쪽 정상 처리. 2쪽에 새 번호가 있었으나 쪽별 건수 미기록')
    return _result('log', 'unverified', f'기록 {number} 1쪽만 처리', count)


def compare(first, second=None):
    ids = {str(row.uid).strip() for row in first.rows if row.uid}
    a = len(ids)
    if not a:
        return _result('live', 'empty', '첫 쪽 공고번호 없음', 0)
    if second is None:
        if first.last and not first.skipped:
            return _result('live', 'last_page', '수집기가 1쪽에서 종료로 판정. 2쪽 미요청', a)
        return _result('live', 'partial', '첫 쪽 일부 판독 실패', a)
    more = {str(row.uid).strip() for row in second.rows if row.uid}
    b, novel = len(more), len(more - ids)
    if first.skipped or second.skipped:
        verdict, note = 'partial', f'판독 누락 {first.skipped + second.skipped}행'
    elif not b:
        verdict, note = 'empty', '2쪽에 공고번호 없음'
    elif not novel:
        verdict, note = 'repeat', '2쪽 고유번호가 전부 1쪽에 포함됨'
    elif novel < b:
        verdict, note = 'overlap', f'공통 번호 {b - novel}건. 고정 공지 여부 확인'
    else:
        verdict, note = 'distinct', '두 쪽 공고번호가 모두 다름'
    return _result('live', verdict, note, a, b, novel)


def _restricted(host):
    return not host or host in _EXCLUDE or host == 'g2b.go.kr' or host.endswith('.g2b.go.kr')


class _Stop(Exception):
    pass


class _Probe(NoticeCrawler):
    """운영용 재시도 대신 한 쪽당 단 한 번, 같은 호스트의 목록만 읽는다."""

    def fetch(self, url=None, *, method='GET', **kwargs):
        endpoint = url or self.base_url
        target = urlsplit(endpoint)
        if (self.sent or _restricted(target.hostname) or target.scheme != 'https'
                or target.netloc != urlsplit(self.base_url).netloc or method not in ('GET', 'POST')):
            raise _Stop('목록 외 요청 또는 추가 요청 방지')
        self.sent = True
        wait = self.after - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        kwargs.pop('retry_empty', None)
        kwargs.update(timeout=(4, 12), allow_redirects=False, verify=self.verify_ssl)
        try:
            response = self.session.request(method, endpoint, **kwargs)
        finally:
            self.after = time.monotonic() + 2.1
        if response.status_code != 200:
            raise _Stop(f'HTTP {response.status_code}')
        return response

    def page(self, n):
        self.sent = False
        batch = self.feed.fetch(self, n)
        for item in batch.rows:
            self._row(item)  # 운영 경로와 동일하게 번호, 제목, 날짜, 상세 주소를 검증
        return batch


def check_domain(keys):
    results, stop, after = {}, '', 0
    for key in keys:
        if stop:
            results[key] = _result('live', 'blocked', '같은 기관 요청 중단. ' + stop)
            continue
        crawler = _Probe(key, FEEDS[key])
        crawler.after = after
        first = None
        try:
            first = crawler.page(1)
            second = crawler.page(2) if first.rows and not first.last else None
            results[key] = compare(first, second)
            if results[key]['verdict'] == 'empty':
                stop = '목록 공고번호 없음'
        except (_Stop, requests.RequestException, ValueError, IndexError, TypeError, AttributeError, KeyError) as exc:
            stop = str(exc) if isinstance(exc, _Stop) else type(exc).__name__
            verdict = 'blocked' if stop in ('HTTP 401', 'HTTP 403', 'HTTP 416', 'HTTP 429') else 'unverified'
            count = len({r.uid for r in first.rows}) if first else None
            results[key] = _result('live', verdict, '목록 확인 중단. ' + stop, count)
        finally:
            crawler.session.close()
            after = crawler.after
    return results


def audit(logs, keys, *, live=False, recheck=False):
    grouped, result = defaultdict(list), {}
    for key in dict.fromkeys(keys):
        host = urlsplit(FEEDS[key].url).hostname
        info = history_result(key, logs.get(key))
        if (live and (recheck or info['verdict'] == 'unverified') and key not in _SINGLE
                and not _restricted(host) and not (logs.get(key) and not logs[key][1].get('success'))):
            grouped[host].append(key)
        else:
            if _restricted(host):
                info['note'] += '. 제한 대상이므로 추가 접속 없음'
            result[key] = info
    if grouped:
        with ThreadPoolExecutor(max_workers=3) as pool:
            for domain in pool.map(check_domain, grouped.values()):
                result.update(domain)
    return {key: result[key] for key in keys}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--db', type=Path, default=ROOT / 'data' / 'tenders.db')
    parser.add_argument('--output', type=Path, help='결과를 기록할 JSON 파일')
    parser.add_argument('--live', action='store_true', help='진행 기록이 없는 공개 목록만 최대 두 쪽 조회')
    parser.add_argument('--recheck', nargs='+', choices=sorted(FEEDS), metavar='KEY',
                        help='지정한 공개 목록은 수집 이력이 있어도 최대 두 쪽 직접 조회')
    args = parser.parse_args()
    result = audit(recent_logs(args.db), args.recheck or FEEDS, live=args.live or bool(args.recheck),
                   recheck=bool(args.recheck))
    text = json.dumps(result, ensure_ascii=False, indent=2)
    if args.output:
        args.output.write_text(text, encoding='utf-8')
    else:
        print(text)


if __name__ == '__main__':
    main()
