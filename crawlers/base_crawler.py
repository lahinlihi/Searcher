"""
기본 크롤러 클래스
모든 크롤러의 베이스 클래스
"""

from abc import ABC, abstractmethod
from datetime import datetime
from hashlib import sha256
import json
import re
import time
from time import monotonic
import requests
from bs4 import BeautifulSoup
import urllib3

from .ca_bundle import get_ca_bundle


def _sample_digest(row):
    values = [str(row.get(k) or '') for k in ('tender_number', 'title', 'agency', 'url')]
    values.append(str(row.get('announced_date') or '')[:10])
    return sha256(json.dumps(values, ensure_ascii=False).encode()).hexdigest()


def _transient_error(exc):
    """접근 거부, 호출 제한, 인증서 오류와 데이터 판독 실패에는 재요청하지 않는다."""
    if isinstance(exc, requests.exceptions.SSLError):
        return False
    if exc.response is not None:
        return exc.response.status_code in (408, 500, 502, 503, 504)
    return isinstance(exc, (requests.Timeout, requests.ConnectionError))


def listing_session():
    """목록과 동일한 방식으로 공개 상세를 여는 독립 세션."""
    session = requests.Session()
    session.headers.update({
        'User-Agent': (
            'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
            '(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36'
        ),
        'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8',
        'Accept-Language': 'ko-KR,ko;q=0.9,en-US;q=0.8,en;q=0.7',
        'Accept-Encoding': 'gzip, deflate, br',
        'Connection': 'keep-alive',
        'Upgrade-Insecure-Requests': '1',
        'Sec-Fetch-Dest': 'document',
        'Sec-Fetch-Mode': 'navigate',
        'Sec-Fetch-Site': 'none',
        'Sec-Fetch-User': '?1',
    })
    return session


class BaseCrawler(ABC):
    """크롤러 기본 클래스"""

    def __init__(
            self,
            site_name,
            base_url,
            verify_ssl=True,
            use_selenium=False,
            encoding=None):
        self.site_name = site_name
        self.base_url = base_url
        # 검증을 켤 경우 certifi + certs/ 의 추가 중간 CA 를 합친 번들 경로를 쓴다.
        # (일부 기관 사이트가 중간 CA 를 전송하지 않아 체인이 끊기는 문제 대응 —
        #  crawlers/ca_bundle.py 참고. 경로 문자열도 truthy 하므로 기존 분기 동작은 그대로다)
        self.verify_ssl = get_ca_bundle() if verify_ssl else False
        self.use_selenium = use_selenium
        self.encoding = encoding
        self.driver = None

        # SSL 검증 우회 시 경고 비활성화
        if not verify_ssl:
            urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

        self.session = listing_session()
        self.results = []
        self.page_checks = []
        self.errors = []
        self.page_retries = 0

    def _init_selenium_driver(self, _retries=2, _retry_wait=5):
        """
        Selenium 드라이버 초기화 (Selenium Manager로 버전 자동 관리)

        실측 확인된 문제: Chrome이 백그라운드에서 자동 업데이트되는 순간과
        크롤러의 드라이버 초기화 시점이 겹치면, chromedriver가 새로 교체되는
        중인 chrome.exe 실행 파일을 붙잡으려다 "unexpectedly exited
        (status 3221225794)"로 즉시 죽는 현상이 있다. 이 PC는 관리자 권한이
        없어 Chrome 자동 업데이트 서비스(gupdate)를 직접 끌 수 없으므로,
        코드 쪽에서 짧게 대기 후 재시도해 이 순간적 충돌을 넘기게 한다.
        """
        if self.driver:
            return

        from selenium import webdriver
        from selenium.webdriver.chrome.options import Options
        import time as _time

        last_err = None
        for attempt in range(_retries + 1):
            try:
                chrome_options = Options()
                chrome_options.add_argument('--headless')
                chrome_options.add_argument('--no-sandbox')
                chrome_options.add_argument('--disable-dev-shm-usage')
                chrome_options.add_argument('--disable-gpu')
                chrome_options.add_argument('--window-size=1920,1080')
                chrome_options.add_argument(
                    '--user-agent=Mozilla/5.0 (Windows NT 10.0; Win64; x64) '
                    'AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36')
                chrome_options.add_experimental_option(
                    'excludeSwitches', ['enable-logging'])
                chrome_options.add_argument('--log-level=3')

                if not self.verify_ssl:
                    chrome_options.add_argument('--ignore-certificate-errors')

                # Selenium Manager (selenium 4.6+ 내장)가 Chrome 버전에 맞는
                # ChromeDriver를 자동으로 찾아 ~/.cache/selenium 에 캐싱한다.
                # webdriver-manager의 수동 설치는 매 호출마다 네트워크 확인/다운로드를 시도해
                # 여러 크롤러가 순차 실행되는 동안 불안정하게 실패하는 문제가 있어 원복함.
                self.driver = webdriver.Chrome(options=chrome_options)
                self.driver.set_page_load_timeout(30)
                print(f"[Selenium] 드라이버 초기화 성공" + (f" ({attempt+1}번째 시도)" if attempt else ""))
                return

            except Exception as e:
                last_err = e
                self.driver = None
                if attempt < _retries:
                    print(f"[Selenium] 드라이버 초기화 실패 ({attempt+1}/{_retries+1}차 시도) — "
                          f"{_retry_wait}초 후 재시도: {e}")
                    _time.sleep(_retry_wait)

        self.errors.append(f"Selenium 드라이버 초기화 실패 ({_retries+1}회 시도 모두 실패): {str(last_err)}")
        raise last_err

    def _close_selenium_driver(self):
        """Selenium 드라이버 종료"""
        if self.driver:
            try:
                self.driver.quit()
                self.driver = None
            except Exception as e:
                self.errors.append(f"Selenium 드라이버 종료 실패: {str(e)}")

    @abstractmethod
    def crawl(self, **kwargs):
        """
        크롤링 실행 (하위 클래스에서 구현)

        Returns:
            list: 크롤링된 공고 데이터 리스트
        """

    def _get_listing(self, url, *, cancel, until=None, method='GET', retry_bad_request=False,
                     retry_empty=None, **kwargs):
        """기관 목록 조회. 일시 오류가 난 페이지만 한 번 다시 읽는다."""
        read = {'GET': self.session.get, 'POST': self.session.post}[method]
        for attempt in range(2):
            if cancel and cancel.is_set():
                raise ValueError('사용자 중지')
            if until is not None and monotonic() >= until:
                raise ValueError('수집 시간 초과')
            if attempt:
                self.page_retries += 1
            try:
                response = read(url, verify=self.verify_ssl, **kwargs)
                response.raise_for_status()
                if (attempt or method != 'GET' or retry_empty is None
                        or response.status_code != 200 or not retry_empty(response)):
                    return response
            except requests.RequestException as exc:
                repeated_400 = (retry_bad_request and method == 'GET' and exc.response is not None
                                and exc.response.status_code == 400)
                if attempt or not (_transient_error(exc) or repeated_400):
                    raise
            if cancel:
                cancel.wait(1)
            else:
                time.sleep(1)

    def _use_browser_for_response(self, url, response):
        return False

    def fetch_page(self, url, timeout=30, wait_time=3, retries=1, retry_wait=5):
        """
        페이지 HTML 가져오기. 일시적 오류(4xx/5xx) 발생 시 retry_wait초 후 retries회 재시도.

        Args:
            url (str): 페이지 URL
            timeout (int): 타임아웃 (초)
            wait_time (int): Selenium 사용 시 페이지 로드 대기 시간 (초)
            retries (int): 실패 시 재시도 횟수 (기본 1회)
            retry_wait (int): 재시도 전 대기 시간 (초)

        Returns:
            BeautifulSoup: 파싱된 HTML 또는 None
        """
        last_error = None
        for attempt in range(retries + 1):
            if attempt:
                self.page_retries += 1
            try:
                if not self.use_selenium:
                    response = self.session.get(url, timeout=timeout, verify=self.verify_ssl)
                    if self._use_browser_for_response(url, response):
                        self.use_selenium = True
                        self.page_retries += 1
                if self.use_selenium:
                    if not self.driver:
                        self._init_selenium_driver()
                    self.driver.get(url)
                    time.sleep(wait_time)
                    html = self.driver.page_source
                    return BeautifulSoup(html, 'html.parser')
                else:
                    response.raise_for_status()

                    if self.encoding:
                        response.encoding = self.encoding
                    elif response.encoding is None or response.encoding == 'ISO-8859-1':
                        response.encoding = response.apparent_encoding

                    if response.encoding and 'euc' not in response.encoding.lower(
                    ) and 'ut' not in response.encoding.lower():
                        try:
                            response.encoding = 'utf-8'
                            response.text
                        except BaseException:
                            response.encoding = 'euc-kr'

                    return BeautifulSoup(response.text, 'html.parser')

            except Exception as e:
                last_error = e
                if isinstance(e, requests.RequestException) and not _transient_error(e):
                    break
                if attempt < retries:
                    print(f"[{self.site_name}] 재시도 {attempt + 1}/{retries} ({retry_wait}초 후): {e}")
                    time.sleep(retry_wait)

        self.errors.append(f"페이지 로드 실패 ({url}): {str(last_error)}")
        return None

    def post_request(self, url, data, timeout=30):
        """
        POST 요청

        Args:
            url (str): 요청 URL
            data (dict): POST 데이터
            timeout (int): 타임아웃 (초)

        Returns:
            Response: 응답 객체 또는 None
        """
        try:
            response = self.session.post(
                url, data=data, timeout=timeout, verify=self.verify_ssl)
            response.raise_for_status()
            return response
        except Exception as e:
            self.errors.append(f"POST 요청 실패 ({url}): {str(e)}")
            return None

    def parse_date(self, date_str):
        """
        날짜 문자열 파싱

        Args:
            date_str (str): 날짜 문자열 (예: "2024-12-17")

        Returns:
            datetime: 파싱된 날짜 또는 None
        """
        if not date_str:
            return None

        # 공백 및 특수문자 제거
        date_str = date_str.strip().replace('.', '-').replace('/', '-')

        # 여러 포맷 시도
        formats = [
            '%Y-%m-%d',
            '%Y%m%d',
            '%Y-%m-%d %H:%M:%S',
            '%Y-%m-%d %H:%M',
        ]

        for fmt in formats:
            try:
                return datetime.strptime(date_str, fmt)
            except ValueError:
                continue

        self.errors.append(f"날짜 파싱 실패: {date_str}")
        return None

    def parse_price(self, price_str):
        """
        가격 문자열 파싱

        Args:
            price_str (str): 가격 문자열 (예: "500,000,000원")

        Returns:
            int: 파싱된 가격 (원) 또는 None
        """
        if not price_str:
            return None

        try:
            # 숫자만 추출
            price_str = price_str.replace(
                ',',
                '').replace(
                '원',
                '').replace(
                ' ',
                '')

            # 단위 처리
            if '억' in price_str:
                parts = price_str.split('억')
                value = float(parts[0]) * 100000000
                if len(parts) > 1 and parts[1]:
                    value += float(parts[1]) * \
                        10000 if '만' in parts[1] else float(parts[1])
                return int(value)
            elif '만' in price_str:
                parts = price_str.split('만')
                return int(float(parts[0]) * 10000)
            else:
                return int(float(price_str))
        except Exception as e:
            self.errors.append(f"가격 파싱 실패: {price_str} - {str(e)}")
            return None

    def clean_text(self, text):
        """
        텍스트 정리

        Args:
            text (str): 원본 텍스트

        Returns:
            str: 정리된 텍스트
        """
        if not text:
            return ""

        # 공백 정리
        text = ' '.join(text.split())
        return text.strip()

    def sleep(self, seconds=1):
        """
        대기 (서버 부하 방지)

        Args:
            seconds (int): 대기 시간 (초)
        """
        time.sleep(seconds)

    def get_results(self):
        """
        크롤링 결과 반환

        Returns:
            dict: 결과 및 에러 정보
        """
        return {
            'success': len(self.errors) == 0,
            'site': self.site_name,
            'count': len(self.results),
            'data': self.results,
            'errors': self.errors
        }

    def record_page(self, page, new, repeated, skipped=0, sample=None, *, unread=0, outside_range=0):
        """이번 실행의 쪽 이동 증거. 요청 주소·인증키·원문은 남기지 않는다."""
        check = dict(page=page, rows=new + repeated + skipped, new=new,
                     repeated=repeated, skipped=skipped)
        if unread:
            check['unread'] = unread
        if outside_range:
            check['outside_range'] = outside_range
        if new and isinstance(sample, dict):
            check['sample_digest'] = _sample_digest(sample)
            sample = sample.get('tender_number')
        if new and sample and re.fullmatch(r'[가-힣A-Za-z0-9:_.-]{1,120}', str(sample)):
            check['sample_id'] = str(sample)
        self.page_checks.append(check)

    def reset(self):
        """결과 및 에러 초기화"""
        self.results = []
        self.errors = []
        self.page_retries = 0
        self.pages_read = 0
        self.page_checks = []

    def __del__(self):
        """소멸자 - Selenium 드라이버 정리"""
        self._close_selenium_driver()
