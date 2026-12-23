"""공공 게시판의 공통 처리. 각 게시판은 목록 한 쪽을 읽는 함수만 제공한다."""
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from itertools import pairwise
import json
import re
from time import monotonic
from urllib.parse import urlsplit

import requests

from .base_crawler import BaseCrawler
from .public_enterprise import _status


def notice_status(title):
    """명백한 결과 발표만 기존 '결과공고 포함' 옵션으로 보낸다."""
    status = _status(title)
    compact = ''.join(title.split())
    if (status == '일반' and not re.search(r'(?:추가|재)모집|추가공모', compact)
            and re.search(r'(?:선정|낙찰|심사|평가|개찰)결과(?:공고|발표|공개|안내|알림|$)', compact)):
        return '결과공고'
    return status


@dataclass(frozen=True)
class Notice:
    uid: str
    title: str
    url: str
    posted: datetime
    agency: str = ''
    deadline: datetime | None = None
    extra: dict | None = None
    status: str = ''
    bid_method: str = ''


@dataclass(frozen=True)
class Page:
    rows: list[Notice]
    last: bool = False
    skipped: int = 0
    empty_reason: str = ''
    undated: int = 0


@dataclass(frozen=True)
class Feed:
    name: str
    url: str
    fetch: Callable[['NoticeCrawler', int], Page]
    max_pages: int = 8
    ordered: bool = True
    follow_active: bool = False


class NoticeCrawler(BaseCrawler):
    def __init__(self, key, feed):
        super().__init__(feed.name, feed.url)
        self.key = key
        self.feed = feed
        self._until = None

    def fetch(self, url=None, *, method='GET', **kwargs):
        kwargs.setdefault('timeout', (4, 12))
        # 같은 공개 목록이 400 응답 뒤 한 번의 재확인으로 회복된 두 기관만 대상으로 한다.
        if self.key in ('seocho_eminwon', 'jungnang_eminwon'):
            kwargs['retry_bad_request'] = True
        return self._get_listing(url or self.base_url, cancel=getattr(self, 'cancel_event', None),
                                 until=self._until, method=method, **kwargs)

    def _row(self, item):
        uid = str(item.uid or '').strip()
        link = urlsplit(item.url)
        title = self.clean_text(item.title)
        if (not uid or not title or link.scheme != 'https' or not link.hostname
                or item.url == self.base_url or not isinstance(item.posted, datetime)
                or (item.deadline is not None and not isinstance(item.deadline, datetime))):
            raise ValueError('번호·제목·게시일·원문 오류')
        return dict(tender_number=f'FEED:{self.key}:{uid}', title=title, source_site=self.site_name,
                    agency=(item.agency or '').strip() or self.site_name, announced_date=item.posted,
                    url=item.url, deadline_date=item.deadline, bid_method=item.bid_method or '미확인',
                    status=item.status or notice_status(title),
                    extra_data=json.dumps(item.extra, ensure_ascii=False) if item.extra else None)

    def crawl(self, since=None, **kwargs):
        self.reset()
        self._until = monotonic() + 145
        cancel = getattr(self, 'cancel_event', None)
        self.checked_since = since or date.today() - timedelta(days=3)
        today = date.today()
        seen = set()
        for page in range(1, self.feed.max_pages + 1):
            if cancel and cancel.is_set():
                self.errors.append('사용자 중지')
                break
            try:
                batch = self.feed.fetch(self, page)
            except requests.RequestException as exc:
                reason = f'HTTP {exc.response.status_code}' if exc.response is not None else type(exc).__name__
                self.errors.append(f'목록 {page}쪽 요청 실패 ({reason})')
                break
            except (ValueError, AttributeError, TypeError, KeyError, IndexError) as exc:
                self.errors.append(f'목록 {page}쪽 판독 중단 ({type(exc).__name__})')
                break

            before = len(seen)
            accepted_before = len(self.results)
            skipped = batch.skipped
            recent = False
            open_found = False
            sample = None
            repeated = 0
            within_page = 0
            page_keys = set()
            for item in batch.rows:
                try:
                    row = self._row(item)
                except (ValueError, TypeError, AttributeError):
                    skipped += 1
                    continue
                key = row['tender_number']
                if key in page_keys:
                    within_page += 1
                page_keys.add(key)
                if key in seen:
                    repeated += 1
                    continue
                seen.add(key)
                sample = sample or key
                current = item.posted.date() >= self.checked_since
                recent |= current
                active = item.deadline is not None and item.deadline.date() >= today
                open_found |= active
                # 첫 쪽의 저빈도 게시판과 기한순·접수중 게시판의 유효 글도 유지한다.
                if page == 1 or current or active or not self.feed.ordered:
                    self.results.append(row)
            new = len(seen) - before
            accepted = len(self.results) - accepted_before
            if accepted:
                sample = self.results[accepted_before]['tender_number']
            self.record_page(page, new, repeated, skipped, sample, outside_range=new - accepted)
            if batch.undated > 0:
                self.page_checks[-1]['undated'] = batch.undated
            if within_page:
                self.page_checks[-1]['within_page'] = within_page
            if skipped:
                self.errors.append(f'목록 {page}쪽 {skipped}행 판독 실패')
            if not batch.rows:
                reason = f' ({batch.empty_reason})' if batch.empty_reason else ''
                self.errors.append(f'목록 {page}쪽 빈 결과{reason}')
                break
            if len(seen) == before:
                self.errors.append(f'목록 {page}쪽 반복 또는 판독 실패')
                break
            self.pages_read += 1
            if batch.last:
                break
            if self.feed.ordered and not recent and not skipped:
                # 첫 쪽에 접수 중인 공고가 있으면 다음 쪽도 확인한다.
                # 접수 중 목록은 유효한 글이 계속 나올 때만 더 진행한다.
                if open_found and (self.feed.follow_active or (page == 1 and self.feed.max_pages > 1)):
                    continue
                if (page > 1 or self.feed.max_pages == 1 or
                        not any(a.posted.date() < b.posted.date() for a, b in pairwise(batch.rows))):
                    break
        else:
            self.errors.append(f'목록 {self.feed.max_pages}쪽 상한 도달, 이전 공고 미확인')
        return self.get_results()
