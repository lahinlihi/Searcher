"""
중소벤처기업진흥공단 (kosmes) 입찰공고 크롤러
내부 AJAX API (/sh/nts/notice03.json) 사용
"""

from datetime import date, datetime, timedelta
from threading import Event

import requests

from .base_crawler import BaseCrawler


class KosmesCrawler(BaseCrawler):
    """중소벤처기업진흥공단 입찰공고 크롤러"""

    def __init__(self, site_config):
        super().__init__(
            '중소벤처기업진흥공단',
            'https://www.kosmes.or.kr',
            verify_ssl=False
        )
        self.max_items = max(1, min(100, int(site_config.get('max_items', 100))))
        self.max_pages = max(1, min(5, int(site_config.get('max_pages', 5))))
        self.days_range = max(1, int(site_config.get('days_range', 7)))
        self.api_url = 'https://www.kosmes.or.kr/sh/nts/notice03.json'
        # 입찰정보는 목록에 공고명, 일시, 첨부가 함께 표시되고 별도 상세 화면이 없다.
        self.list_url = 'https://www.kosmes.or.kr/nsh/SH/NTS/SHNTS005M0.do'

    def crawl(self, since=None, **kwargs):
        """기존 첫 쪽은 유지하고, 끝까지 조회 기간 안이면 다음 쪽도 확인한다."""
        self.reset()
        self.checked_since = since or date.today() - timedelta(days=self.days_range - 1)
        cancel = getattr(self, 'cancel_event', None) or Event()
        seen = set()
        for page in range(1, self.max_pages + 1):
            if cancel.is_set() or (page > 1 and cancel.wait(1.8)):
                self.errors.append('사용자 중지')
                break
            try:
                response = self.session.post(
                    self.api_url,
                    data={'nowPage': str(page), 'pageCount': str(self.max_items),
                          'rowCount': str(self.max_items), 'param': 'proc=List'},
                    headers={'Content-Type': 'application/x-www-form-urlencoded; charset=utf-8'},
                    timeout=30
                )
                if response.status_code != 200:
                    self.errors.append(f'목록 {page}쪽 HTTP {response.status_code}')
                    break
                data = response.json()
                items = data['ds_infoList']
                info = data.get('pageInfo') or {}
                if not isinstance(items, list) or int(info.get('nowPage', page)) != page:
                    raise ValueError
            except requests.RequestException as exc:
                self.errors.append(f'목록 {page}쪽 요청 실패 ({type(exc).__name__})')
                break
            except (AttributeError, KeyError, TypeError, ValueError):
                self.errors.append(f'목록 {page}쪽 응답 또는 페이지 번호 오류')
                break
            if not items:
                self.errors.append(f'목록 {page}쪽 빈 응답')
                break
            before = len(seen)
            skipped = 0
            last_date = None
            for item in items:
                try:
                    tender = self._parse_item(item)
                except (AttributeError, ValueError, TypeError):
                    tender = None
                if not tender:
                    skipped += 1
                    continue
                number = tender['tender_number']
                if number in seen:
                    continue
                seen.add(number)
                last_date = tender['announced_date']
                if not last_date:
                    skipped += 1
                if page == 1 or not last_date or last_date.date() >= self.checked_since:
                    self.results.append(tender)
            if skipped:
                self.errors.append(f'목록 {page}쪽 {skipped}행 판독 확인 필요')
            if len(seen) == before:
                if not skipped:
                    self.errors.append(f'목록 {page}쪽 반복')
                break
            self.pages_read += 1
            if len(items) < self.max_items or (last_date and last_date.date() < self.checked_since):
                break
        else:
            self.errors.append(f'목록 {self.max_pages}쪽 상한 도달, 이전 공고 미확인')
        return self.get_results()

    def _parse_item(self, item):
        slno = item.get('BUBD_BID_PUAN_SLNO')
        title = item.get('TITL_NM', '').strip()
        if not slno or not title:
            return None

        announced_date = self._parse_dt(item.get("TO_CHAR(REG_DTM,'YYYYMMDD')", ''))
        deadline_date = self._parse_dt_str(item.get('BIDPRICE_TTIME', ''))
        opening_date = self._parse_dt_str(item.get('BIDPRICE_STIME', ''))

        return {
            'title': title[:200],
            'agency': '중소벤처기업진흥공단',
            'tender_number': f"KOSMES-{slno}",
            'announced_date': announced_date,
            'deadline_date': deadline_date,
            'opening_date': opening_date,
            'estimated_price': None,
            'bid_method': '일반경쟁입찰',
            'status': '일반',
            'is_sme_only': False,
            'source_site': self.site_name,
            'url': self.list_url
        }

    def _parse_dt(self, date_str):
        """YYYYMMDD 형식 파싱"""
        if not date_str or len(date_str) < 8:
            return None
        try:
            return datetime.strptime(date_str[:8], '%Y%m%d')
        except ValueError:
            return None

    def _parse_dt_str(self, date_str):
        """YYYY-MM-DD HH:MM 형식 파싱"""
        if not date_str or date_str == '--':
            return None
        try:
            return datetime.strptime(date_str.strip(), '%Y-%m-%d %H:%M')
        except ValueError:
            try:
                return datetime.strptime(date_str.strip()[:10], '%Y-%m-%d')
            except ValueError:
                return None
