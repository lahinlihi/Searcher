"""
범용 크롤러
설정 기반으로 다양한 사이트를 크롤링할 수 있는 범용 크롤러
"""

from .base_crawler import BaseCrawler
from . import legacy_boards
from .legacy_dates import DATE_PARSERS
from datetime import datetime, timedelta
import hashlib
import random
import re
import unicodedata
from urllib.parse import parse_qsl, urlsplit


def _listing_key(link, title, agency, page_param):
    """쪽 번호는 이동 정보다. 상세 번호와 차수, 게시판 구분자는 보존한다."""
    parts = urlsplit(link)
    paging = {'page', 'pageindex', 'pagenum', 'pageno', 'curpage', 'npage',
              'ps_currentpageno', 'maxindex', 'minindex', (page_param or '').lower()}
    query = tuple(sorted((k, v) for k, v in parse_qsl(parts.query) if k.lower() not in paging))
    # 공고번호가 없는 게시판은 여러 항목이 목록 주소 한 개를 공유할 수 있다.
    return parts.netloc, parts.path, query, parts.fragment, title, agency


class GenericCrawler(BaseCrawler):
    """
    설정 기반 범용 크롤러

    사이트 설정에 다음 정보가 포함되어야 함:
    - crawl_url: 크롤링할 페이지 URL
    - crawl_type: 'list' (공고 목록 페이지) 또는 'sample' (샘플 데이터 생성)
    - selectors: CSS 셀렉터 정보 (선택사항)
    """

    def __init__(self, site_name, site_config):
        """
        Args:
            site_name (str): 사이트 이름
            site_config (dict): 사이트 설정
                - url: 기본 URL
                - crawl_url: 크롤링 URL (선택)
                - crawl_type: 'list', 'sample' (기본값: 'sample')
                - selectors: CSS 셀렉터 설정 (선택)
                - verify_ssl: SSL 인증서 검증 여부 (선택, 기본값: True)
                - use_selenium: Selenium 사용 여부 (선택, 기본값: False)
                - encoding: 인코딩 (선택, 예: 'utf-8', 'euc-kr')
        """
        base_url = site_config.get('url', '')
        verify_ssl = site_config.get('verify_ssl', True)
        use_selenium = site_config.get('use_selenium', False)
        encoding = site_config.get('encoding', None)
        super().__init__(
            site_name,
            base_url,
            verify_ssl=verify_ssl,
            use_selenium=use_selenium,
            encoding=encoding)

        self.site_config = site_config
        self.crawl_url = site_config.get('crawl_url', base_url)
        self.legacy_board = legacy_boards.identify(self.crawl_url)
        self.crawl_type = site_config.get('crawl_type', 'sample')
        self.selectors = site_config.get('selectors', {})
        self.onclick_pattern = site_config.get('onclick_pattern', '')
        self.url_template = site_config.get('url_template', '')
        self.title_attr = site_config.get('title_attr', '')
        self.title_clean_regex = site_config.get('title_clean_regex', '')
        self.detail_price = site_config.get('detail_price', None)  # {selector, pattern}
        self.detail_deadline = site_config.get('detail_deadline', None)  # {label: "공고마감일자"} — dt/dd 구조
        self.default_agency = site_config.get('default_agency', '')  # 고정 수요기관명
        self.result_notice_pattern = site_config.get('result_notice_pattern', '')  # 결과공고 태깅 패턴 (수집은 하되 status='결과공고'로 마킹)
        # api_json 타입 전용 설정
        self.api_params = site_config.get('api_params', {})       # POST 파라미터 기본값
        self.api_items_key = site_config.get('api_items_key', '')  # 응답 JSON에서 목록 키
        self.api_total_key = site_config.get('api_total_key', '')  # 전체 건수 키
        self.api_page_param = site_config.get('api_page_param', 'pageIndex')   # 페이지 번호 파라미터명
        self.api_size_param = site_config.get('api_size_param', 'pageUnit')    # 페이지 크기 파라미터명
        self.api_page_size = site_config.get('api_page_size', 20)              # 페이지당 건수
        self.api_field_map = site_config.get('api_field_map', {})  # {응답필드: tender필드}
        # 다행 구조 지원: item이 특정 td일 때 이전/다음 tr에서 agency, date 추출
        _sel = self.selectors
        self.agency_prev_row_selector = _sel.get('agency_prev_row', '')   # 이전 tr에서 agency 추출
        self.date_next_row_selector = _sel.get('date_next_row', '')       # 다음 tr에서 announced_date 추출
        self.deadline_next_row_selector = _sel.get('deadline_next_row', '')  # 다음 tr에서 deadline_date 추출
        # 같은 행(item) 안에 시작일/마감일이 별개 엘리먼트로 분리된 구조 지원
        # (예: SBA — 같은 td 안에 <span>시작일</span><span>종료일</span>이 텍스트 구분자 없이 붙어있어
        #  date 셀렉터 하나로는 범위 파싱이 안 되는 경우)
        self.deadline_same_row_selector = _sel.get('deadline_same_row', '')
        self.text_after_split = site_config.get('text_after_split', '')   # 텍스트에서 '|' 등 구분자 뒤 부분만 사용

    def _use_browser_for_response(self, url, response):
        # 공단의 공개 목록에서 본문 없는 400, 같은 주소를 브라우저로 열면 정상 목록임을 확인했다.
        return (self.legacy_board == 'hrdkorea' and response.status_code == 400
                and not response.content and response.url == url
                and url.partition('?')[0] == 'https://www.hrdkorea.or.kr/3/1/1')

    def crawl(self, **kwargs):
        """크롤링 실행"""
        self.reset()
        print(f"[{self.site_name}] 크롤링 시작...")
        print(f"  타입: {self.crawl_type}")

        original_mode = self.use_selenium
        try:
            if self.crawl_type == 'list':
                # 실제 웹페이지 크롤링
                self._crawl_list_page()
            elif self.crawl_type == 'api_json':
                # JSON POST API 크롤링
                self._crawl_api_json()
            elif self.crawl_type == 'sample':
                # 샘플 데이터 생성 (테스트 목적으로만 사용)
                print(f"[{self.site_name}] 샘플 모드는 비활성화되었습니다 - 크롤링 건너뜀")
                self.errors.append("crawl_type 미설정(sample) — 수집하지 않음")
            else:
                print(f"[{self.site_name}] 알 수 없는 크롤링 타입: {self.crawl_type}")
                self.errors.append(f"알 수 없는 crawl_type: {self.crawl_type} — 수집하지 않음")

            print(f"[{self.site_name}] 완료: {len(self.results)}건 수집")

        except Exception as e:
            self.errors.append(f"크롤링 오류: {str(e)}")
            print(f"[{self.site_name}] 오류: {str(e)}")
        finally:
            self.use_selenium = original_mode

        return self.get_results()

    def _crawl_api_json(self):
        """
        JSON POST API 크롤링 (fanfandaero 등 REST API 기반 사이트)

        settings.json 예시:
        {
            "crawl_type": "api_json",
            "crawl_url": "https://example.kr/api/list.do",
            "api_params": {"searchOrder": 1, ...},  # 고정 POST 파라미터
            "api_items_key": "sprtBizApplList",      # 응답에서 목록 키
            "api_total_key": "cntTot",               # 전체 건수 키
            "api_page_param": "pageIndex",           # 페이지 번호 파라미터명
            "api_size_param": "pageUnit",            # 페이지 크기 파라미터명
            "api_page_size": 20,                     # 페이지당 건수
            "api_field_map": {                       # 응답 필드 → tender 필드 매핑
                "title": "sprtBizNm",
                "tender_number": "sprtBizCd",
                "agency": "operInstNm",
                "announced_date": "rcritBgngYmd",
                "deadline_date": "rcritEndYmd",
                "url": "url"
            }
        }
        """
        if not self.api_items_key:
            self.errors.append("api_items_key가 설정되지 않았습니다")
            return
        if not self.api_field_map:
            self.errors.append("api_field_map이 설정되지 않았습니다")
            return

        import requests as _req

        headers = {
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36',
            'Referer': self.base_url,
            'Content-Type': 'application/x-www-form-urlencoded; charset=UTF-8',
            'X-Requested-With': 'XMLHttpRequest',
        }

        max_items = int(self.site_config.get('max_items', 200))
        size = int(self.api_page_size)
        if size < 1 or max_items < 1:
            self.errors.append('페이지 크기와 수집 한도는 양수여야 합니다.')
            return
        seen = set()
        cancel = getattr(self, 'cancel_event', None)
        # 판독 실패나 페이지 간 중복이 있어도 설정 분량 이상의 요청을 보내지 않는다.
        for page in range(1, (max_items + size - 1) // size + 1):
            if cancel and cancel.is_set():
                self.errors.append('사용자 중지')
                break
            params = dict(self.api_params)
            params[self.api_page_param] = page
            params[self.api_size_param] = self.api_page_size

            try:
                resp = _req.post(self.crawl_url, headers=headers, data=params, timeout=20)
                resp.raise_for_status()
                data = resp.json()
            except Exception as e:
                self.errors.append(f"API 요청 실패 (페이지 {page}): {e}")
                break

            items = data.get(self.api_items_key)
            try:
                total = int(data.get(self.api_total_key) or 0) if self.api_total_key else 0
            except (TypeError, ValueError):
                total = 0
                self.errors.append(f'목록 {page}쪽 전체 건수 확인 불가')
            if not isinstance(items, list):
                self.errors.append(f'목록 {page}쪽 응답 형식 오류')
                break
            if not items:
                if len(self.results) < total:
                    self.errors.append(f'목록 {page}쪽이 전체 건수 도달 전에 비어 있습니다.')
                break
            before = len(self.results)
            skipped = 0
            processed = 0
            for item in items:
                if len(self.results) >= max_items:
                    break
                processed += 1
                try:
                    tender = self._convert_api_item(item)
                except (TypeError, ValueError, AttributeError, KeyError):
                    tender = None
                if not tender:
                    skipped += 1
                    continue
                # 원문번호를 제공하지 않는 곳은 제목 해시와 원문 주소를 함께 비교한다.
                key = (tender['tender_number'], None if self.api_field_map.get('tender_number') else tender['url'])
                if key not in seen:
                    seen.add(key)
                    self.results.append(tender)
            added = len(self.results) - before
            self.record_page(page, added, processed - skipped - added, skipped,
                             self.results[before] if added else None, unread=len(items) - processed)
            if skipped:
                self.errors.append(f'목록 {page}쪽 {skipped}행 판독 실패 (제목·공고번호 확인 필요)')
            if len(self.results) == before:
                if skipped < len(items):
                    self.errors.append(f'목록 {page}쪽 반복')
                break

            self.pages_read += 1
            print(f"[{self.site_name}] 페이지 {page}: {len(items)}건 (누적 {len(self.results)}건 / 전체 {total}건)")

            if len(self.results) >= max_items:
                break
            if len(items) < size or (total and page * size >= total):
                if len(self.results) < total:
                    self.errors.append(f'전체 {total}건 중 {len(self.results)}건 확인')
                break
        else:
            self.errors.append(f'페이지 조회 한도 도달, 서로 다른 공고 {len(self.results)}건 확인')

    def _convert_api_item(self, item):
        """api_json 타입의 응답 아이템을 tender 형식으로 변환"""
        from . import fanfandaero
        if self.crawl_url == fanfandaero.LIST_URL:
            return fanfandaero.convert(self, item)
        fm = self.api_field_map
        title_key = fm.get('title', '')
        title = self._sanitize_text(str(item.get(title_key) or '')) if title_key else ''
        if not title:
            return None

        agency_key = fm.get('agency', '')
        _agency_raw = item.get(agency_key) if agency_key else None
        agency = self._sanitize_text(str(_agency_raw)) if _agency_raw and _agency_raw != 'None' else ''
        if not agency:
            agency = self.default_agency or self.site_name

        num_key = fm.get('tender_number', '')
        tender_number = str(item.get(num_key, '')).strip() if num_key else self._generate_tender_number(title)
        if tender_number.lower() in ('', 'none', 'null'):
            return None

        ann_key = fm.get('announced_date', '')
        announced_date = self._parse_date(str(item.get(ann_key, ''))) if ann_key else None

        dl_key = fm.get('deadline_date', '')
        deadline_date = self._parse_date(str(item.get(dl_key, ''))) if dl_key else None

        url_key = fm.get('url', '')
        raw_url = item.get(url_key) if url_key else None
        url_val = str(raw_url) if raw_url and raw_url != 'None' else ''
        if url_val and url_val.startswith('/'):
            url_val = self.base_url.rstrip('/') + url_val
        if not url_val and self.url_template:
            url_val = self.url_template.format(tender_number=tender_number)
        url_val = url_val or self.base_url

        return {
            'title': title[:200],
            'agency': agency[:100],
            'tender_number': tender_number,
            'announced_date': announced_date,
            'deadline_date': deadline_date,
            'opening_date': None,
            'estimated_price': None,
            'bid_method': '일반경쟁입찰',
            'status': '결과공고' if (self.result_notice_pattern and re.search(self.result_notice_pattern, title)) else '일반',
            'is_sme_only': False,
            'source_site': self.site_name,
            'url': url_val,
        }

    def _build_page_url(self, url, param, page):
        """페이지 번호를 URL 쿼리 파라미터에 추가/변경"""
        from urllib.parse import urlparse, urlencode, parse_qs, urlunparse
        parsed = urlparse(url)
        params = parse_qs(parsed.query, keep_blank_values=True)
        params[param] = [str(page)]
        new_query = urlencode({k: v[0] for k, v in params.items()})
        return urlunparse(parsed._replace(query=new_query))

    # 기관별로 실제 페이지 링크를 확인한 게시판만 대상으로 한다.
    _NUMBERED_LINKS = {
        'https://www.khidi.or.kr/board?menuId=MENU01108': 'pageNum',
        'https://www.nipa.kr/home/2-2/': 'curPage',
        'https://www.hrdkorea.or.kr/3/1/1': 'pageNo',
    }

    def _pagination_settings(self):
        options = self.site_config.get('pagination') or {}
        param = self._NUMBERED_LINKS.get(self.crawl_url)
        return {**options, 'param': param} if param else options

    def _next_page_url(self, soup, param, page):
        """독립적인 쿼리 링크만 따른다. 목록 끝에서 임의로 다음 번호를 요청하지 않는다."""
        from urllib.parse import parse_qs

        if self.crawl_url not in self._NUMBERED_LINKS:
            return self._build_page_url(self.crawl_url, param, page)

        for anchor in soup.select('a[href^="?"]'):
            href = anchor['href'].strip()
            if '#' in href or anchor.get_text(strip=True) not in (str(page), '다음', '다음 페이지'):
                continue
            query = parse_qs(href[1:], keep_blank_values=True)
            if query.get(param) != [str(page)]:
                continue
            if param == 'pageNum':
                # 실제 4→5쪽 링크는 두 인덱스 모두 비어 있다. 누락·혼합 값은 보류한다.
                bounds = [query.get(k, []) for k in ('maxIndex', 'minIndex')]
                if (query.get('menuId') != ['MENU01108'] or query.get('rowCnt') != ['10']
                        or not (bounds == [[''], ['']]
                                or all(len(v) == 1 and v[0].isdecimal() for v in bounds))):
                    continue
            elif param == 'pageNo' and set(query) - {'pageNo', 'searchType', 'searchText'}:
                continue
            elif param == 'curPage' and set(query) != {'curPage'}:
                continue
            return self.crawl_url.partition('?')[0] + href
        return None

    def _selenium_click_page(self, page):
        """Selenium으로 페이지 번호 링크 클릭 (JavaScript 페이지네이션 사이트)"""
        import time
        try:
            from selenium.webdriver.common.by import By
            # 페이지 번호 링크 찾기: 숫자 텍스트가 page인 a 태그
            links = self.driver.find_elements(By.XPATH,
                f"//a[normalize-space(text())='{page}'] | "
                f"//button[normalize-space(text())='{page}']"
            )
            for link in links:
                parent_class = (link.find_element(By.XPATH, '..').get_attribute('class') or '').lower()
                own_class = (link.get_attribute('class') or '').lower()
                # 페이지네이션 영역의 링크만 클릭 (nav, paging, pagination 클래스)
                if any(x in parent_class + own_class for x in ['pag', 'page', 'num', 'navi']):
                    self.driver.execute_script("arguments[0].click();", link)
                    time.sleep(2)
                    from bs4 import BeautifulSoup
                    return BeautifulSoup(self.driver.page_source, 'html.parser')
            # 클래스 무관하게 숫자 링크 직접 클릭
            if links:
                self.driver.execute_script("arguments[0].click();", links[0])
                time.sleep(2)
                from bs4 import BeautifulSoup
                return BeautifulSoup(self.driver.page_source, 'html.parser')
        except Exception as e:
            print(f"[{self.site_name}] Selenium 페이지 클릭 실패 (page={page}): {e}")
        return None

    def _selenium_click_next(self):
        """
        Selenium으로 '다음 페이지' 화살표를 클릭 (숫자 링크 방식과 달리 페이지 수 제한 없음).
        일부 페이저는 숫자 링크를 한 번에 N개만 보여주는 슬라이딩 창 방식이라
        (예: 1~10만 보이고 11은 '다음 묶음' 이동 전엔 DOM에 없음) 숫자 클릭으로는
        창 밖의 페이지에 도달할 수 없다. '다음' 화살표는 항상 현재 창 안에 있으므로
        페이지 수가 많은 전체 이력 수집 등에 사용한다.
        """
        import time
        try:
            from selenium.webdriver.common.by import By
            candidates = self.driver.find_elements(
                By.CSS_SELECTOR,
                "a.next, button.next, input.next, "
                "a[class*='next'], input[class*='next']"
            )
            for btn in candidates:
                if not btn.is_displayed():
                    continue
                self.driver.execute_script("arguments[0].click();", btn)
                time.sleep(2)
                from bs4 import BeautifulSoup
                return BeautifulSoup(self.driver.page_source, 'html.parser')
        except Exception as e:
            print(f"[{self.site_name}] Selenium '다음' 클릭 실패: {e}")
        return None

    def _crawl_list_page(self):
        """
        실제 웹페이지 크롤링 (페이지네이션 지원)

        selectors 설정 예시:
        {
            'item': '.notice-item',  # 공고 목록 아이템 셀렉터
            'title': '.title',       # 제목
            'agency': '.agency',     # 발주기관
            'date': '.date',         # 날짜
            'link': 'a'              # 링크
        }

        pagination 설정 예시:
        {
            'param': 'pageIndex',  # 페이지 번호 쿼리 파라미터명
            'start': 1             # 시작 페이지 번호 (기본: 1)
        }
        """
        if not self.selectors or not self.selectors.get('item'):
            print(f"[{self.site_name}] 셀렉터 미설정 - 크롤링 건너뜀")
            self.errors.append("셀렉터(selectors.item) 미설정 — 수집하지 않음")
            return

        max_items = self.site_config.get('max_items', 100)
        pagination = self._pagination_settings()
        param_name = pagination.get('param') if pagination else None
        start_page = pagination.get('start', 1) if pagination else 1
        page_step = pagination.get('step', 1) if pagination else 1

        page = start_page
        seen = set()
        self.pages_read = 0
        # pagination.click: true 일 때만 Selenium DOM 클릭 방식 사용
        # (URL 파라미터가 서버에서 무시되는 JS 전용 사이트용)
        use_selenium_click = (self.use_selenium and pagination.get('click', False))
        # pagination.click_next: true — 숫자 링크가 아니라 '다음' 화살표를 계속 클릭
        # (숫자 링크가 슬라이딩 창(예: 1~10)만 보여줘 창 밖 페이지에 못 가는 사이트용.
        #  전체 이력처럼 페이지 수가 매우 많은 경우에 적합)
        use_selenium_click_next = (self.use_selenium and pagination.get('click_next', False))

        while len(self.results) < max_items:
            if getattr(self, 'cancel_event', None) and self.cancel_event.is_set():
                self.errors.append(f'목록 {page}쪽 전에 수집 중지')
                break
            # 현재 페이지 소스 가져오기
            if page == start_page:
                # 첫 페이지: 항상 원래 URL로 로드
                soup = self.fetch_page(self.crawl_url)
            elif use_selenium_click_next:
                soup = self._selenium_click_next()
            elif use_selenium_click:
                # pagination.click=true 사이트 2페이지~: 번호 클릭
                if (self.crawl_url == 'https://www.sba.seoul.kr/Pages/BusinessApply/OngoingList.aspx'
                        and not any(a.get_text(strip=True) == str(page) for a in soup.select('a, button'))):
                    break
                soup = self._selenium_click_page(page)
            elif param_name:
                # URL 파라미터 방식 (Selenium/requests 모두 지원)
                # step이 설정된 경우 오프셋 기반 페이지네이션 지원 (예: Start=0,10,20...)
                page_value = start_page + (page - start_page) * page_step
                url = self._next_page_url(soup, param_name, page_value)
                if url is None:
                    if any(a.get_text(strip=True) == str(page) for a in soup.select('a, button')):
                        self.errors.append(f'목록 {page}쪽 이동 주소 확인 필요')
                    break
                soup = self.fetch_page(url)
            else:
                break  # 페이지네이션 설정 없음

            if not soup:
                if page == start_page:
                    raise Exception("페이지를 가져올 수 없습니다")
                self.errors.append(f'목록 {page}쪽 응답 확인 불가')
                break

            items = soup.select(self.selectors.get('item', ''))
            # 콘텐츠진흥원은 마지막 쪽 다음에 빈 목록 안내 한 행을 반환한다.
            if (page > start_page and self.results and len(items) == 1
                    and self.crawl_url.partition('?')[0] == 'https://www.kocca.kr/kocca/pims/list.do'
                    and items[0].select_one('td[colspan="5"]')
                    and items[0].get_text(strip=True) == '데이터가 없습니다.'):
                break
            if not items:
                if page == start_page:
                    print(f"[{self.site_name}] 공고를 찾을 수 없습니다 - 크롤링 건너뜀")
                    # 첫 페이지는 받았는데 목록 행이 0개다. 게시판이 비는 일은 드물고,
                    # 대개 사이트 개편으로 선택자가 안 맞게 된 것이다. 오류로 남기지
                    # 않으면 '성공, 0건'으로 기록돼 죽은 사이트가 몇 달씩 정상으로 보인다
                    # (경상북도: 2026-09 개편 뒤 두 달간 성공 0건).
                    self.errors.append(
                        "목록에서 공고 행을 찾지 못함(0건) — 사이트 구조 변경 또는 "
                        f"선택자 불일치 가능 (item: {self.selectors.get('item')})")
                else:
                    self.errors.append(f'목록 {page}쪽 공고 행 없음 (마지막 쪽 여부 확인 필요)')
                break

            # 아이템 처리
            count_before = len(self.results)
            repeated = 0
            processed = 0
            skipped = 0
            msit_dates = legacy_boards.msit_dates(soup) if self.legacy_board == 'msit' else None
            for idx, item in enumerate(items):
                if len(self.results) >= max_items:
                    break
                processed += 1
                try:
                    previous = len(self.results)
                    if self._process_item(item, idx, msit_dates, seen=seen, page_param=param_name) is False:
                        repeated += 1
                    elif len(self.results) == previous and item.select_one('a[href]:not([href="#"])'):
                        skipped += 1
                        self.errors.append(f'목록 {page}쪽 {idx + 1}행 제목 판독 실패')
                except Exception as e:
                    skipped += 1
                    print(f"[{self.site_name}] 아이템 {idx} 파싱 오류: {str(e)}")
                    self.errors.append(f'목록 {page}쪽 {idx + 1}행 판독 실패 ({type(e).__name__})')
                    continue

            added = len(self.results) - count_before
            self.record_page(page, added, repeated, skipped, self.results[count_before] if added else None,
                             unread=len(items) - processed)
            if page > start_page:
                print(f"[{self.site_name}] 페이지 {page}: {added}건 추가 (누적 {len(self.results)}건)")

            # 빈 구분 행은 건너뛰되, 행이 전부 판독 불가인 경우를 성공으로 기록하지 않는다.
            if len(self.results) == count_before:
                if repeated:
                    self.errors.append(f'목록 {page}쪽 반복 (새 공고번호 없음)')
                else:
                    self.errors.append(f"목록 {page}쪽 {len(items)}행에서 제목이 있는 공고를 읽지 못함")
                break
            self.pages_read += 1

            # 단일 페이지 모드이면 종료
            # (param_name 방식과 click 방식 둘 다 페이지네이션이 설정된 경우로 인정)
            if not param_name and not use_selenium_click and not use_selenium_click_next:
                break
            page += 1

    def _process_item(self, item, idx, msit_dates=None, *, seen=None, page_param=None):
        """공고 아이템 하나를 파싱하여 results에 추가"""

        # 제목 추출
        title_selector = self.selectors.get('title', '')
        title_elem = None
        if title_selector:
            title_elem = item.select_one(title_selector)
            if title_elem:
                if self.title_attr:
                    raw = title_elem.get(self.title_attr, '')
                elif self.legacy_board == 'hrdkorea':
                    raw = legacy_boards.hrd_title(title_elem)
                else:
                    raw = title_elem.get_text(strip=True)
                if self.title_clean_regex:
                    raw = re.sub(self.title_clean_regex, '', raw).strip()
                title = self._sanitize_text(raw)
            else:
                # 셀렉터가 설정됐는데 요소를 못 찾으면 빈 행으로 간주 → 스킵
                return
        else:
            title = self._sanitize_text(
                item.get_text(strip=True)[:200]) if item else f'{self.site_name} 공고 {idx + 1}'
        if not title:
            return

        # 발주기관 추출
        agency_selector = self.selectors.get('agency', '')
        if agency_selector:
            agency_elem = item.select_one(agency_selector)
            agency = self._sanitize_text(agency_elem.get_text(
                strip=True)) if agency_elem else (self.default_agency or self.site_name)
        else:
            agency = self.default_agency or self.site_name

        # 다행 구조: 이전 tr에서 기관명 추출 (agency_prev_row 설정 시)
        if self.agency_prev_row_selector and item.parent:
            _prev_tr = item.parent.find_previous_sibling('tr')
            if _prev_tr:
                _agency_elem = _prev_tr.select_one(self.agency_prev_row_selector)
                if _agency_elem:
                    _raw = _agency_elem.get_text(strip=True)
                    if self.text_after_split and self.text_after_split in _raw:
                        agency = self._sanitize_text(_raw.split(self.text_after_split)[-1])
                    else:
                        agency = self._sanitize_text(_raw)
            if not agency:
                agency = self.default_agency or self.site_name

        # 링크 추출
        link_selector = self.selectors.get('link', 'a')
        if link_selector:
            link_elem = item.select_one(link_selector)
        else:
            link_elem = item.find('a')

        link = ''
        href = ''
        if link_elem:
            href = link_elem.get('href', '')
            onclick_sources = [href, link_elem.get('onclick', ''), item.get('onclick', '')]
        else:
            # <a> 태그가 없고 onclick이 행(item) 자체에 있는 구조 (예: <tr onclick="...">)
            onclick_sources = [item.get('onclick', '')]

        # onclick/javascript: 기반 URL 추출
        if self.onclick_pattern and self.url_template:
            for search_text in onclick_sources:
                if search_text:
                    m = re.search(self.onclick_pattern, search_text)
                    if m:
                        groups = m.groups()
                        fmt_kwargs = {f'id{i+1}': g for i, g in enumerate(groups)}
                        fmt_kwargs['id'] = groups[0] if groups else ''
                        link = self.url_template.format(**fmt_kwargs)
                        break

        if link_elem:
            if not link and href and not href.startswith('#') and not href.startswith('javascript:'):
                # jsessionid 제거 (예: path;jsessionid=xxx?params)
                if ';jsessionid=' in href:
                    href = href.split(';jsessionid=')[
                        0] + '?' + href.split('?', 1)[1] if '?' in href else href.split(';jsessionid=')[0]

                # 상대 경로면 절대 경로로 변환
                if href.startswith('/'):
                    link = self.base_url + href
                elif href.startswith('http'):
                    link = href
                else:
                    from urllib.parse import urljoin
                    link = urljoin(self.crawl_url, href)

        if self.legacy_board == 'dgtp' and not link:
            link = legacy_boards.dgtp_detail(title_elem)
        elif self.legacy_board == 'msit':
            link = legacy_boards.msit_detail(href, link)
        if self.legacy_board in ('dgtp', 'msit') and not link:
            self.errors.append(f'{self.site_name} {idx + 1}행 상세 주소 확인 불가')
            return

        # 고정 공지는 상세 조회 전 걸러 재요청하지 않는다.
        if seen is not None:
            key = _listing_key(link, title, agency, page_param)
            if key in seen:
                return False

        # 날짜 추출 (있으면)
        date_selector = self.selectors.get('date', '')
        if msit_dates is not None:
            cell = item.select_one('[id^="td_REG_DT_"]')
            date_text = msit_dates.get(cell['id'], '') if cell else ''
            if not date_text:
                self.errors.append(f'{self.site_name} {idx + 1}행 등록일 확인 불가')
        elif self.legacy_board == 'hrdkorea' and item.name == 'tr':
            cell = item.select_one('td:nth-child(3)')
            date_text = legacy_boards.hrd_date(cell.get_text(' ', strip=True)) if cell else None
            if not date_text:
                self.errors.append(f'{self.site_name} {idx + 1}행 등록일 확인 불가')
                date_text = ''
        elif date_selector:
            date_elem = item.select_one(date_selector)
            date_text = date_elem.get_text(strip=True) if date_elem else ''
        else:
            date_text = item.get_text(strip=True)

        # 다행 구조: 다음 tr에서 날짜 추출 (date_next_row 설정 시)
        _next_row_announced = None
        _next_row_deadline = None
        if (self.date_next_row_selector or self.deadline_next_row_selector) and item.parent:
            _next_tr = item.parent.find_next_sibling('tr')
            if _next_tr:
                if self.date_next_row_selector:
                    _de = _next_tr.select_one(self.date_next_row_selector)
                    if _de:
                        _dt = _de.get_text(strip=True)
                        if '|' in _dt:
                            _dt = _dt.split('|')[-1].strip()
                        _next_row_announced = self._parse_date(_dt)
                if self.deadline_next_row_selector:
                    _dd = _next_tr.select_one(self.deadline_next_row_selector)
                    if _dd:
                        _dlt = _dd.get_text(strip=True)
                        if '|' in _dlt:
                            _dlt = _dlt.split('|')[-1].strip()
                        _next_row_deadline = self._parse_date(_dlt)

        # 날짜 범위 파싱 시도 (시작일~종료일)
        start_date, end_date = self._parse_date_range(date_text)

        # 날짜 범위 파싱 실패시 단일 날짜 파싱
        if start_date is None:
            announced_date = _next_row_announced or self._parse_date(date_text)
            if _next_row_deadline:
                deadline_date = _next_row_deadline
            elif self.detail_deadline:
                # detail_deadline이 설정된 경우 상세 페이지에서 날짜를 가져오므로 초기값은 None
                deadline_date = None
            else:
                deadline_date = None
        else:
            announced_date = _next_row_announced or start_date
            deadline_date = _next_row_deadline or end_date

        # 같은 행 안의 별도 엘리먼트에서 마감일 추출 (deadline_same_row 설정 시 최우선 적용)
        if self.deadline_same_row_selector:
            _dsr = item.select_one(self.deadline_same_row_selector)
            if _dsr:
                _parsed_same_row = self._parse_date(_dsr.get_text(strip=True))
                if _parsed_same_row:
                    deadline_date = _parsed_same_row

        # 공고번호 생성 — title 기반 결정론적 해시
        tender_number = self._generate_tender_number(title)

        # 상세 페이지 공통 fetch (detail_price 또는 detail_deadline 사용 시)
        estimated_price = None
        detail_url = link if link else None
        _detail_soup = None
        if detail_url and (self.detail_price or self.detail_deadline):
            try:
                import requests as _req
                from bs4 import BeautifulSoup as _BS
                _headers = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36'}
                _r = _req.get(detail_url, headers=_headers, timeout=8, verify=self.verify_ssl)
                _detail_soup = _BS(_r.text, 'html.parser')
            except Exception:
                pass

        # 상세 페이지에서 가격 추출 (detail_price 설정된 경우)
        if self.detail_price and _detail_soup:
            try:
                _sel = self.detail_price.get('selector', '')
                _pat = self.detail_price.get('pattern', '')
                _target = _detail_soup.select_one(_sel) if _sel else _detail_soup.body
                if _target and _pat:
                    _text = _target.get_text(separator='\n')
                    _m = re.search(_pat, _text)
                    if _m:
                        _price_str = _m.group(1).replace(',', '').replace(' ', '')
                        estimated_price = int(_price_str)
            except Exception:
                pass

        # 상세 페이지에서 마감일 추출 (detail_deadline 설정된 경우)
        # 설정 형식:
        #   {"label": "공고마감일자"}       — <dt>라벨</dt><dd>날짜</dd> 구조
        #   {"td_label": "마감일시:"}      — <td>라벨</td><td>날짜</td> 구조 (NIA 등)
        if self.detail_deadline and _detail_soup:
            try:
                _label = self.detail_deadline.get('label', '')
                _td_label = self.detail_deadline.get('td_label', '')
                if _label:
                    for _dt in _detail_soup.find_all('dt'):
                        if _label in _dt.get_text(strip=True):
                            _dd = _dt.find_next_sibling('dd')
                            if _dd:
                                _dd_text = _dd.get_text(strip=True)
                                if _dd_text:
                                    _parsed = self._parse_date(_dd_text)
                                    if _parsed:
                                        deadline_date = _parsed
                            break
                elif _td_label:
                    for _td in _detail_soup.find_all('td'):
                        if _td_label in _td.get_text(strip=True):
                            _next_td = _td.find_next_sibling('td')
                            if _next_td:
                                _val = _next_td.get_text(strip=True)
                                if _val:
                                    _parsed = self._parse_date(_val)
                                    if _parsed:
                                        deadline_date = _parsed
                            break
            except Exception:
                pass

        # 공고일과 접수기간·개찰일이 따로 표기된 게시판은 각 열의 명칭을 따른다.
        opening_date = None
        date_parser = DATE_PARSERS.get((self.crawl_url or '').partition('?')[0])
        if date_parser:
            announced_date, deadline_date, opening_date = date_parser(item)
            if announced_date is None:
                self.errors.append(f'{self.site_name} {idx + 1}행 공고일 확인 불가')

        # 공고 데이터 생성
        tender = {
            'title': title[:200],
            'agency': agency[:100],
            'tender_number': tender_number,
            'announced_date': announced_date,
            'deadline_date': deadline_date,
            'opening_date': opening_date,
            'estimated_price': estimated_price,
            'bid_method': '일반경쟁입찰',
            'status': '결과공고' if (self.result_notice_pattern and re.search(self.result_notice_pattern, title)) else '일반',
            'is_sme_only': False,
            'source_site': self.site_name,
            'url': link if link else (self.crawl_url or self.base_url)
        }

        if date_parser and tender['status'] == '일반':
            from .notice_feed import notice_status
            tender['status'] = notice_status(title)
        self.results.append(tender)
        if seen is not None:
            seen.add(key)


    def _generate_tender_number(self, title=None):
        """공고번호 생성 — 제목 기반 결정론적 해시로 중복 방지"""
        site_prefix = ''.join([c for c in self.site_name if c.isalnum()])[:10] or 'SITE'
        if title:
            h = hashlib.md5(title.encode('utf-8', errors='ignore')).hexdigest()[:8].upper()
            return f"{site_prefix}-{h}"
        # 제목 없는 경우(샘플 데이터)만 랜덤
        return f"{site_prefix}-{datetime.now().year}-{random.randint(10000, 99999)}"

    def _sanitize_text(self, text):
        """
        텍스트 정리: 특수문자, replacement character 등을 제거
        """
        if not text:
            return text

        # Replacement character (�, U+FFFD) 제거
        text = text.replace('\ufffd', '')

        # 기타 제어 문자 제거 (탭, 개행 제외)
        text = ''.join(char for char in text if unicodedata.category(
            char)[0] != 'C' or char in '\t\n\r')

        # 연속된 공백을 하나로
        text = re.sub(r'\s+', ' ', text)

        # 앞뒤 공백 제거
        text = text.strip()

        return text

    def _parse_date(self, date_text):
        """날짜 문자열을 datetime으로 파싱. 파싱 실패 시 None 반환."""
        if not date_text:
            return None

        # 4자리 연도 패턴 우선 (YYYY-MM-DD, YYYY.MM.DD 등)
        date_patterns_4y = [
            r'(\d{4})-(\d{1,2})-(\d{1,2})',
            r'(\d{4})\.(\d{1,2})\.(\d{1,2})',
            r'(\d{4})/(\d{1,2})/(\d{1,2})',
        ]
        for pattern in date_patterns_4y:
            match = re.search(pattern, date_text)
            if match:
                try:
                    year, month, day = map(int, match.groups())
                    return datetime(year, month, day)
                except BaseException:
                    pass

        # 2자리 연도 패턴 (YY.MM.DD, YY-MM-DD) — 예: 26.05.22 → 2026-05-22
        date_patterns_2y = [
            r'(?<!\d)(\d{2})\.(\d{2})\.(\d{2})(?!\d)',
            r'(?<!\d)(\d{2})-(\d{2})-(\d{2})(?!\d)',
        ]
        for pattern in date_patterns_2y:
            match = re.search(pattern, date_text)
            if match:
                try:
                    yy, month, day = map(int, match.groups())
                    year = 2000 + yy
                    return datetime(year, month, day)
                except BaseException:
                    pass

        return None

    def _parse_date_range(self, text):
        """
        날짜 범위 문자열을 파싱하여 시작일과 종료일을 반환
        예: "신청기간 : 2025-12-15 16:27 ~ 2025-12-31 16:27"
        예: "2025.12.15 ~ 2025.12.31"

        Returns:
            tuple: (start_date, end_date) 또는 (None, None)
        """
        if not text:
            return None, None

        # 날짜 시간 범위 패턴: YYYY-MM-DD HH:MM ~ YYYY-MM-DD HH:MM
        pattern1 = (
            r'(\d{4})-(\d{1,2})-(\d{1,2})\s+(\d{1,2}):(\d{1,2})\s*~\s*'
            r'(\d{4})-(\d{1,2})-(\d{1,2})\s+(\d{1,2}):(\d{1,2})'
        )
        match = re.search(pattern1, text)
        if match:
            try:
                y1, m1, d1, h1, min1, y2, m2, d2, h2, min2 = map(
                    int, match.groups())
                start_date = datetime(y1, m1, d1, h1, min1)
                end_date = datetime(y2, m2, d2, h2, min2)
                return start_date, end_date
            except BaseException:
                pass

        # 날짜 범위 패턴 (시간 없이): YYYY-MM-DD ~ YYYY-MM-DD
        pattern2 = r'(\d{4})-(\d{1,2})-(\d{1,2})\s*~\s*(\d{4})-(\d{1,2})-(\d{1,2})'
        match = re.search(pattern2, text)
        if match:
            try:
                y1, m1, d1, y2, m2, d2 = map(int, match.groups())
                start_date = datetime(y1, m1, d1)
                end_date = datetime(y2, m2, d2)
                return start_date, end_date
            except BaseException:
                pass

        # 날짜 범위 패턴 (점 구분): YYYY.MM.DD ~ YYYY.MM.DD
        pattern3 = r'(\d{4})\.(\d{1,2})\.(\d{1,2})\s*~\s*(\d{4})\.(\d{1,2})\.(\d{1,2})'
        match = re.search(pattern3, text)
        if match:
            try:
                y1, m1, d1, y2, m2, d2 = map(int, match.groups())
                start_date = datetime(y1, m1, d1)
                end_date = datetime(y2, m2, d2)
                return start_date, end_date
            except BaseException:
                pass

        # 2자리 연도 범위 패턴: YY.MM.DD ~ YY.MM.DD (예: 26.05.22 ~ 26.06.05)
        pattern4 = r'(?<!\d)(\d{2})\.(\d{2})\.(\d{2})\s*~\s*(\d{2})\.(\d{2})\.(\d{2})(?!\d)'
        match = re.search(pattern4, text)
        if match:
            try:
                y1, m1, d1, y2, m2, d2 = map(int, match.groups())
                start_date = datetime(2000 + y1, m1, d1)
                end_date = datetime(2000 + y2, m2, d2)
                return start_date, end_date
            except BaseException:
                pass

        # 2자리 연도 단일 범위: YY-MM-DD ~ YY-MM-DD
        pattern5 = r'(?<!\d)(\d{2})-(\d{2})-(\d{2})\s*~\s*(\d{2})-(\d{2})-(\d{2})(?!\d)'
        match = re.search(pattern5, text)
        if match:
            try:
                y1, m1, d1, y2, m2, d2 = map(int, match.groups())
                start_date = datetime(2000 + y1, m1, d1)
                end_date = datetime(2000 + y2, m2, d2)
                return start_date, end_date
            except BaseException:
                pass

        return None, None
