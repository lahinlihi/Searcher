"""ALIO 공공기관 경영정보 공개시스템의 입찰공고 목록."""

import re
from datetime import date, timedelta
from threading import Event
from time import monotonic

import requests

from .base_crawler import BaseCrawler


_BASE = 'https://www.alio.go.kr/occasional'
SITE_CONFIGS = {
    'alio_bid': {
        'name': '알리오 공공기관 입찰공고',
        'enabled': True,
        'crawler_type': 'public_enterprise',
        'url': f'{_BASE}/bidList.do',
        'days': 5,
        'max_pages': 25,
    },
}


def _status(title):
    """본문 의미가 아닌 명시적인 공고 상태만 구별한다."""
    # 용인시산업진흥원은 이전 공고의 취소 이력을 신규 공고 제목 앞에 붙인다.
    compact = ''.join(title.split()).removeprefix('[취소공고후신규공고]')
    if re.search(r'취소공고|공고취소|[\[(【（]취소[\])】）]', compact):
        return '취소공고'
    if re.search(r'(?:정정|변경|수정)공고|[\[(【（](?:정정|변경|수정)[\])】）]', compact):
        return '변경공고'
    if '재공고' in compact:
        return '재공고'
    return '일반'


class PublicEnterpriseCrawler(BaseCrawler):
    """기관이나 분야를 제한하지 않고 공개 목록에서 직접 수집한다."""

    def __init__(self, site_name, site_config):
        super().__init__(site_name, f'{_BASE}/bidList.do')
        self.days = max(1, min(7, int(site_config.get('days', 5))))
        self.max_pages = max(1, min(25, int(site_config.get('max_pages', 25))))

    def crawl(self, since=None, **kwargs):
        self.reset()
        cancel = getattr(self, 'cancel_event', None) or Event()
        until = monotonic() + 145
        today = date.today()
        # 마지막 성공일도 다시 읽어 해당 일자에 뒤늦게 올라온 공고를 수집한다.
        start = since or getattr(self, 'since', None) or today - timedelta(days=self.days - 1)
        cutoff = max(start, today - timedelta(days=6))
        self.checked_since = cutoff
        seen = set()

        for number in range(1, self.max_pages + 1):
            try:
                rows, last_page = self._page(number, cancel, until)
            except (ValueError, requests.RequestException) as exc:
                self.errors.append(f'알리오 {number}페이지 수집 중단: {exc}')
                break

            # 새 글이 올라오면 앞 페이지 끝의 몇 건이 다시 나올 수 있다.
            before = len(seen)
            last_date = None
            invalid = 0
            for row in rows:
                item = self._notice(row)
                if not item:
                    invalid += 1
                    continue
                key = item['tender_number']
                if key in seen:
                    continue
                seen.add(key)
                last_date = item['announced_date']
                if last_date and last_date.date() < cutoff:
                    continue
                self.results.append(item)
            if invalid:
                self.errors.append(f'알리오 {number}페이지 식별번호·제목·기관명 오류 {invalid}건')
            if rows and len(seen) == before:
                self.errors.append(f'알리오 {number}페이지 반복 또는 유효한 공고 없음')
                break
            self.pages_read += 1
            # 변경 글이 중간에 끼어도 다음 쪽의 최신 공고를 놓치지 않는다.
            if number == last_page or (last_date and last_date.date() < cutoff):
                break
        else:
            self.errors.append(f'알리오 {self.max_pages}페이지 상한 도달, {cutoff}까지 수집 미완료')

        result = self.get_results()
        if cutoff > start:
            result['warning'] = f'알리오 조회 기간 제한으로 {start} ~ {cutoff - timedelta(days=1)} 미확인'
        return result

    def _page(self, number, cancel, until):
        # 목록에서 한 번에 최대 100건을 제공한다. 개별 상세·첨부는 요청하지 않는다.
        response = self._get_listing(
            f'{_BASE}/findBidList.json', cancel=cancel, until=until,
            params={'type': 'title', 'word': '', 'pageNo': number, 'area': '', 'countPerPage': 100},
            headers={'Referer': self.base_url, 'Accept': 'application/json, text/plain, */*'},
            timeout=(4, 12), allow_redirects=False,
        )
        if response.status_code != 200:
            raise ValueError(f'HTTP {response.status_code}')

        payload = response.json()
        if not isinstance(payload, dict) or payload.get('status') != 'success':
            raise ValueError('목록 응답 오류')
        data = payload.get('data')
        if not isinstance(data, dict) or not isinstance(data.get('page'), dict):
            raise ValueError('페이지 정보 누락')
        page, rows = data['page'], data.get('result')
        total = page.get('totalPage')
        if page.get('currPage') != number or not isinstance(total, int) or total < number:
            raise ValueError('페이지 번호 불일치')
        if not isinstance(rows, list) or not rows:
            raise ValueError('목록 누락')
        count = page.get('totalCount')
        if isinstance(count, int) and len(rows) < min(100, count - (number - 1) * 100):
            self.errors.append(f'알리오 {number}페이지 일부 누락, {len(rows)}건 수신')
        return rows, total

    def _notice(self, row):
        if not isinstance(row, dict):
            return None
        seq = str(row.get('seq') or '').strip()
        title, agency = row.get('rtitle'), row.get('pname')
        if not seq.isascii() or not seq.isdigit() or not all(
            isinstance(value, str) and value.strip() for value in (title, agency)
        ):
            return None
        announced = self.parse_date(str(row.get('bdate') or ''))
        if not row.get('bdate'):
            self.errors.append(f'알리오 {seq} 등록일 누락')
        # 목록의 '입찰종료일'만 사용한다. 등록일이나 게시 기간으로 마감을 추정하지 않는다.
        end = str(row.get('bidInfoEndDt') or '').strip()
        deadline = self.parse_date(end)
        if deadline and ':' not in end:
            deadline = deadline.replace(hour=23, minute=59, second=59)
        return {
            'title': self.clean_text(title)[:500],
            'agency': self.clean_text(agency)[:200],
            'tender_number': f'ALIO-{seq}',
            'announced_date': announced,
            'deadline_date': deadline,
            'estimated_price': None,
            'bid_method': '미확인',
            'status': _status(title),
            'source_site': self.site_name,
            'url': f'{_BASE}/bidDtl.do?seq={seq}',
        }
