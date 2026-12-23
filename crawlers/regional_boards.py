"""경북·경남·광진구 고시공고와 경남테크노파크 사업 신청 목록."""
from datetime import date, datetime, timedelta
import json
import re

import requests
from bs4 import BeautifulSoup

from .base_crawler import BaseCrawler


_GN = 'https://minwon.gyeongnam.go.kr/citynet/jsp/sap/SAPGosiBizProcess.do'
_GWANGJIN = 'https://www.gwangjin.go.kr/portal/bbs/B0000378'
SITE_CONFIGS = {
    key: {
        'name': name, 'url': url, 'board': key, 'enabled': True,
        'crawler_type': 'regional_board', 'verify_ssl': True,
    }
    for key, name, url in (
        ('gb', '경상북도', 'https://www.gb.go.kr/page/10109/67.do'),
        ('gn', '경상남도', _GN + '?command=searchList&flag=gosiGL&svp=Y&sido='),
        ('gwangjin-gu', '광진구', _GWANGJIN + '/list.do?menuNo=200192'),
        ('gntp', '경남테크노파크', 'https://www.gntp.or.kr/biz/applyN'),
    )
}


class RegionalBoardCrawler(BaseCrawler):
    def __init__(self, site_name, site_config):
        super().__init__(site_name, site_config['url'])
        self.board = site_config['board']
        limit = 20 if self.board == 'gn' else 12
        self.max_pages = min(limit, int(site_config.get('max_pages', limit)))

    def crawl(self, since=None, **kwargs):
        self.reset()
        since = since or date.today() - timedelta(days=3)
        # 광진구는 공고중 목록의 끝(수년 전) 뒤에 최근 종료 공고가 다시 나온다.
        # 두 공개 필터로 나눠야 오래된 공고를 모두 거치지 않고 양쪽을 확인할 수 있다.
        groups = ('Y', 'N') if self.board == 'gwangjin-gu' else (None,)
        seen = set()
        for group in groups:
            self._read_pages(since, group, seen)
            if self.errors:
                break
        return self.get_results()

    def _read_pages(self, since, group, seen):
        cancel = getattr(self, 'cancel_event', None)
        for page in range(1, self.max_pages + 1):
            if cancel and cancel.is_set():
                self.errors.append('사용자 중지')
                return
            try:
                rows, last, total = self._fetch_list(page, group)
            except requests.RequestException as exc:
                status = f'HTTP {exc.response.status_code}' if exc.response is not None else type(exc).__name__
                self.errors.append(f'목록 {page}쪽 요청 실패 ({status})')
                return
            except (KeyError, TypeError, ValueError):
                self.errors.append('사용자 중지' if cancel and cancel.is_set()
                                   else f'목록 {page}쪽 응답 또는 페이지 정보 오류')
                return
            if not rows:
                self.errors.append(f'목록 {page}쪽에서 공고 행을 찾지 못함')
                return

            before = len(seen)
            accepted_before = len(self.results)
            skipped = 0
            has_recent = False
            last_date = None
            for row in rows:
                try:
                    item = self._parse_row(row)
                except (KeyError, IndexError, TypeError, ValueError, AttributeError):
                    skipped += 1
                    continue
                number = item['tender_number']
                if number in seen:
                    continue
                seen.add(number)
                last_date = item['announced_date'].date()
                # 경남TP는 게시일보다 접수기간이 긴 사업도 수개월 뒤까지 목록에 남는다.
                deadline = item['deadline_date']
                if (last_date >= since or
                        (self.board == 'gntp' and deadline and deadline.date() >= since)):
                    has_recent = True
                    self.results.append(item)
            if group is None:  # 두 필터 각각의 1쪽을 하나의 연속된 게시판으로 오인하지 않는다.
                new = len(seen) - before
                accepted = len(self.results) - accepted_before
                self.record_page(page, new, len(rows) - new - skipped, skipped,
                                 self.results[accepted_before] if accepted else None,
                                 outside_range=new - accepted)
            if skipped:
                self.errors.append(f'목록 {page}쪽 {skipped}행 판독 실패 (제목·번호·날짜 확인 필요)')
            if len(seen) == before:
                if not skipped:
                    self.errors.append(f'목록 {page}쪽 반복')
                return

            self.pages_read += 1
            if last is not None:
                if page == last:
                    if len(seen) != total:
                        self.errors.append(f'목록 총 {total}건 중 {len(seen)}건만 확인')
                    return
            # 도청 게시판은 등록일 내림차순이다. 광진구는 날짜가 섞이므로 한 쪽을 모두 확인한다.
            elif len(rows) < 10 or not has_recent or (self.board in ('gb', 'gn') and last_date < since):
                return
        self.errors.append(f'목록 {self.max_pages}쪽 상한 도달, 이전 공고 미확인')

    def _fetch_list(self, page, group):
        params = {'currPageNo' if self.board == 'gn' else 'pageIndex': page}
        url = self.base_url
        if group:
            params['noticeType'] = group
        if self.board == 'gntp':
            url += '/list'
            params['register'] = 'all'
        # 경남도 공개 목록에서 같은 GET이 400 뒤 정상 응답한 경우만 한 번 더 확인한다.
        response = self._get_listing(url, cancel=getattr(self, 'cancel_event', None),
                                     params=params, timeout=15, retry_bad_request=self.board == 'gn')
        if self.board == 'gntp':
            data = response.json()
            pagination = data['pagination']
            last = int(pagination['lastPageNo'])
            total = int(pagination['totalRecordCount'])
            if int(pagination['currentPageNo']) != page or page > last or not isinstance(data['bizNotiList'], list):
                raise ValueError('페이지 정보 불일치')
            return data['bizNotiList'], last, total

        selectors = {'gb': 'table.notice tbody tr', 'gn': 'table.toolBoardList tbody tr',
                     'gwangjin-gu': 'table tbody tr'}
        soup = BeautifulSoup(response.content, 'html.parser', from_encoding='utf-8')
        return soup.select(selectors[self.board]), None, None

    def _parse_row(self, row):
        end = None
        extra = {}
        if self.board == 'gntp':
            number = str(row['BUSINESS_NOTI_SEQ'])
            title = self.clean_text(row['BUSINESS_NOTI_NM'])
            agency = self.site_name
            start = row['BUSINESS_NOTI_START'] + ' ' + (row.get('BUSINESS_NOTI_START_TIME') or '')
            if row.get('BUSINESS_REPT_END'):
                end = row['BUSINESS_REPT_END'] + ' ' + (row.get('BUSINESS_REPT_END_TIME') or '')
            url = f'https://www.gntp.or.kr/biz/applyInfoN/{number}'
        else:
            cells = [self.clean_text(c.get_text(' ', strip=True)) for c in row.find_all('td')]
            if self.board == 'gb':
                link = row.select_one('a.board_title')
                number = re.search(r"boardList\.view\('(\d+)'\)", link['onclick'])[1]
                title = link.select_one('p.except')
                badge = title.select_one('span.new_label')
                if badge:
                    badge.decompose()
                title = self.clean_text(title.get_text(' ', strip=True))
                agency, start = cells[2], cells[5]
                url = f'{self.base_url}?pageDtlOrdrNo=1&importUrl=/board/view.do&boardMngNo=71&boardNo={number}'
            elif self.board == 'gn':
                match = re.search(r"viewData\('(\d+)',\s*'([a-zA-Z])'\)", row['onclick'])
                number, kind = match.groups()
                title, agency, start = cells[1:4]
                extra = {'notice_number': cells[0]}
                url = _GN + f'?command=searchDetail&flag=gosiGL&svp=Y&sido=&sno={number}&gosiGbn={kind}'
            else:
                href = row.select_one('td.tit a')['href']
                number = re.search(r'[?&]notAncmtMgtNo=(\d+)', href)[1]
                title, agency, start = cells[3:6]
                # 공고종료일은 게시기간의 끝이다. 신청 마감은 공고문 확인이 필요하다.
                extra = {'notice_number': cells[1], 'notice_end_date': cells[6]}
                url = _GWANGJIN + f'/view.do?notAncmtMgtNo={number}&menuNo=200192'

        if not title or not number.isdecimal():
            raise ValueError('공고명 또는 번호 누락')
        return {
            'source_site': self.site_name, 'agency': agency or self.site_name, 'title': title,
            'tender_number': f'{self.site_name}-{number}', 'url': url,
            'announced_date': datetime.fromisoformat(start.strip()),
            'deadline_date': datetime.fromisoformat(end.strip()) if end else None,
            'bid_method': '수의계약' if re.search(r'수의\s*계약', title) else '미확인',
            'extra_data': json.dumps(extra, ensure_ascii=False) if extra else None,
        }
