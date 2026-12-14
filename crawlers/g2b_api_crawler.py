"""
나라장터(G2B) 공공데이터 API 크롤러
조달청 공공데이터포털 API를 사용하여 입찰공고 데이터 수집

API 문서: 조달청_OpenAPI참고자료_나라장터_입찰공고정보서비스.docx 참조
"""

from .base_crawler import BaseCrawler
from datetime import datetime, timedelta
from .g2b_pages import fetch_pages
import re as _re_biz

_G2B_BIZ_PATTERN = _re_biz.compile(r'^[A-Z]\d+[A-Z]+(\d+)$')


class G2BApiCrawler(BaseCrawler):
    """
    나라장터 입찰공고정보서비스 API 크롤러

    공공데이터포털(data.go.kr)에서 제공하는 나라장터 입찰공고 API 사용

    Required config:
        - service_key: 공공데이터포털 서비스 인증키
        - bid_type: 'cnstwk' (공사), 'servc' (용역), 'thng' (물품), 'frgcpt' (외자)
    """

    # API 기본 정보
    BASE_URL = "http://apis.data.go.kr/1230000/ad/BidPublicInfoService"

    # API 오퍼레이션 (업무구분별)
    API_ENDPOINTS = {
        'cnstwk': '/getBidPblancListInfoCnstwk',      # 공사
        'servc': '/getBidPblancListInfoServc',         # 용역
        'thng': '/getBidPblancListInfoThng',           # 물품
        'frgcpt': '/getBidPblancListInfoFrgcpt',       # 외자
    }

    # 업무구분 한글명
    BID_TYPE_NAMES = {
        'cnstwk': '공사',
        'servc': '용역',
        'thng': '물품',
        'frgcpt': '외자'
    }

    def __init__(self, site_name, site_config):
        """
        Args:
            site_name (str): 사이트 이름
            site_config (dict): 사이트 설정
                - service_key: API 서비스키 (필수)
                - bid_type: 'cnstwk', 'servc', 'thng', 'frgcpt' (기본: 'thng')
                - num_of_rows: 한 번에 가져올 결과 수 (기본: 100, 최대 999)
                - days_range: 조회할 일자 범위 (기본: 7일)
        """
        base_url = self.BASE_URL
        super().__init__(site_name, base_url)

        self.service_key = site_config.get('service_key', '')
        self.bid_type = site_config.get('bid_type', 'thng')
        self.num_of_rows = min(site_config.get('num_of_rows', 100), 999)
        self.days_range = site_config.get('days_range', 7)

        # API 엔드포인트 설정
        self.endpoint = self.API_ENDPOINTS.get(
            self.bid_type, self.API_ENDPOINTS['thng'])
        self.bid_type_name = self.BID_TYPE_NAMES.get(self.bid_type, '물품')

    def crawl(self, **kwargs):
        """크롤링 실행"""
        self.reset()

        if not self.service_key:
            self.errors.append("서비스 키가 설정되지 않았습니다")
            return self.get_results()

        print(f"[{self.site_name}] 나라장터 API 크롤링 시작...")
        print(f"  업무구분: {self.bid_type_name}")
        print(f"  조회 기간: 최근 {self.days_range}일")

        try:
            # 날짜 범위 설정 (최근 N일)
            end_date = datetime.now()
            start_date = end_date - timedelta(days=self.days_range)

            # API 호출
            all_data = self._fetch_api_data(start_date, end_date)

            # 데이터 변환
            for item in all_data:
                tender = self._convert_to_tender(item)
                if tender:
                    self.results.append(tender)

            print(f"[{self.site_name}] 완료: {len(self.results)}건 수집")

        except Exception as e:
            self.errors.append(f"크롤링 오류: {str(e)}")
            print(f"[{self.site_name}] 오류: {str(e)}")

        return self.get_results()

    def _fetch_api_data(self, start_date, end_date):
        return fetch_pages(self, start_date, end_date, key_name='ServiceKey', number_field='bidNtceNo')

    def _convert_to_tender(self, item):
        """
        API 응답 데이터를 tender 형식으로 변환

        Args:
            item (dict): API 응답 항목

        Returns:
            dict: tender 데이터 또는 None
        """
        try:
            # 입찰공고번호
            tender_number = item.get('bidNtceNo', '')
            order = str(item.get('bidNtceOrd') or '000').strip().zfill(3)

            # 입찰공고명
            title = item.get('bidNtceNm', '')

            # 발주기관
            agency = item.get('dminsttNm', '') or item.get('ntceInsttNm', '미상')

            # 실수요기관 (발주기관과 다를 경우 표시)
            demand_agency = self.clean_text(item.get('rlDminsttNm', '') or '')[:100] or None

            # 입찰공고일자
            bid_date_str = item.get('bidNtceDt', '')
            announced_date = self.parse_date(
                bid_date_str) if bid_date_str else None

            # 개찰일자
            opening_date_str = item.get('opengDt', '')
            opening_date = self.parse_date(
                opening_date_str) if opening_date_str else None

            # 개찰 일시와 제출 마감은 별도 일정이다. 마감이 누락되면 미확인으로 둔다.
            deadline_str = item.get('bidClseDate') or item.get('bidClseDt', '')
            deadline_date = self.parse_date(deadline_str) if deadline_str else None

            # 추정가격
            estimated_price_str = item.get(
                'asignBdgtAmt', '') or item.get(
                'presmptPrce', '')
            estimated_price = self._parse_amount(estimated_price_str)

            # 계약방법
            bid_method = item.get('cntrctCnclsMthdNm', '일반경쟁입찰')

            # 중소기업 제한 여부
            is_sme_only = item.get('rgnlmtdYn', 'N') == 'Y'

            # URL - API가 제공하는 공식 URL 사용 (나라장터 공개 링크)
            # bidNtceUrl: 입찰공고 URL (R26BK 타입 등)
            # bidNtceDtlUrl: 입찰공고 상세 URL
            url = item.get('bidNtceUrl') or item.get('bidNtceDtlUrl')

            if not url:
                url = "https://www.g2b.go.kr"

            # 공고 상태
            status = item.get('ntceKindNm', '일반')

            # 추가 API 필드 (상세 페이지 표시용)
            extra = {
                'bidNtceOrd': order,
                # 기관 정보
                'ntceInsttNm':               item.get('ntceInsttNm', ''),              # 공고기관
                'ntceKindNm':                item.get('ntceKindNm', ''),               # 공고종류 (실공고/재공고 등)
                # 가격 정보
                'asignBdgtAmt':              item.get('asignBdgtAmt', ''),             # 배정예산
                'presmptPrce':               item.get('presmptPrce', ''),              # 추정가격(원본)
                'VAT':                       item.get('VAT', ''),                      # 부가세 (API 직접 제공)
                # 입찰방식 — API 실제 필드: bidMethdNm (전자입찰/직찰 등)
                'bidMethdNm':                item.get('bidMethdNm', ''),                   # 입찰방식 (API 실제 필드)
                'bidPblancMthdNm':           item.get('bidMethdNm', '') or item.get('bidPblancMthdNm', '') or item.get('elctrnBidYn', ''),  # 하위호환
                # 낙찰/계약
                'sucsfbidMthdNm':            item.get('sucsfbidMthdNm', ''),           # 낙찰방법
                'sucsfbidMthdDtlsNm':        item.get('sucsfbidMthdDtlsNm', ''),       # 낙찰방법세부기준
                'sucsfbidLwltRate':          item.get('sucsfbidLwltRate', ''),         # 낙찰하한율
                'cntrctCnclsMthdNm':         item.get('cntrctCnclsMthdNm', ''),        # 계약방법
                'cntrctCnclsSeNm':           item.get('cntrctCnclsSeNm', ''),          # 계약구분 (총액/단가 등)
                'prearngPrceDcsnMthdNm':     item.get('prearngPrceDcsnMthdNm', ''),   # 예정가격결정방법
                # 개찰/입찰
                'opengPlce':                 item.get('opengPlce', ''),                # 개찰장소
                'intrbidYn':                 item.get('intrbidYn', ''),               # 국제입찰여부 (Y=국제입찰, N=국내입찰)
                'reBidYn':                   item.get('reBidYn', ''),                  # 재입찰여부
                'rbidPermsnYn':              item.get('rbidPermsnYn', ''),             # 재입찰허용여부 (API 실제 필드)
                'reNtceYn':                  item.get('reNtceYn', ''),                 # 재공고여부
                'srvceDivNm':                item.get('srvceDivNm', ''),              # 서비스구분
                # 공동수급 — jntcontrYn은 API에 없음, cmmnSpldmdMethdNm 사용
                'cmmnSpldmdMethdNm':         item.get('cmmnSpldmdMethdNm', ''),        # 공동수급협정서 제출 및 구성방식
                'cmmnSpldmdAgrmntRcptdocMethd': item.get('cmmnSpldmdAgrmntRcptdocMethd', ''),  # 협정서 접수방법
                'bidPrtcptLmtYn':            item.get('bidPrtcptLmtYn', ''),          # 입찰참가제한
                'bidPrtcptFeePaymntYn':      item.get('bidPrtcptFeePaymntYn', ''),    # 입찰참가비 납부여부
                'bidGrntymnyPaymntYn':       item.get('bidGrntymnyPaymntYn', ''),     # 입찰보증금 납부여부
                # 타임라인 일정
                'bidBeginDt':                item.get('bidBeginDt', ''),              # 입찰서 개시일시
                'bidClseDt':                 deadline_str,                           # 입찰서 마감일시 원문
                'bidQlfctRgstDt':            item.get('bidQlfctRgstDt', ''),          # 자격등록 마감일시
                'dcmtgOprtnDt':              item.get('dcmtgOprtnDt', ''),            # 현장설명회 일시
                'dcmtgOprtnPlce':            item.get('dcmtgOprtnPlce', ''),          # 현장설명회 장소
                'cmmnSpldmdAgrmntClseDt':    item.get('cmmnSpldmdAgrmntClseDt', ''), # 공동수급협정서 마감
                'pqApplDocRcptDt':           item.get('pqApplDocRcptDt', ''),         # PQ 신청 마감
                'tpEvalApplClseDt':          item.get('tpEvalApplClseDt', ''),        # TP 평가 신청 마감
                # 참가자격
                # rgnlmtdYn은 API에 없음 → rgnLmtBidLocplcJdgmBssNm 사용
                'rgnLmtBidLocplcJdgmBssNm':  item.get('rgnLmtBidLocplcJdgmBssNm', ''), # 지역제한 기준명
                'indstrytyLmtYn':            item.get('indstrytyLmtYn', ''),          # 업종제한여부 (Y/N)
                # indstrytyNm은 API에 없음 → pubPrcrmntClsfcNm+No 조합으로 대체
                'pubPrcrmntClsfcNm':         item.get('pubPrcrmntClsfcNm', ''),       # 품목분류명 (업종제한사항 대체)
                'pubPrcrmntClsfcNo':         item.get('pubPrcrmntClsfcNo', ''),       # 품목분류번호
                'pubPrcrmntLrgClsfcNm':      item.get('pubPrcrmntLrgClsfcNm', ''),   # 대분류명
                'pubPrcrmntMidClsfcNm':      item.get('pubPrcrmntMidClsfcNm', ''),   # 중분류명
                'mnfctYn':                   item.get('mnfctYn', ''),                 # 제조여부 (Y/N 또는 빈값)
                'arsltCmptYn':               item.get('arsltCmptYn', ''),             # 실적제한여부 (Y/N)
                'prdctClsfcLmtYn':           item.get('prdctClsfcLmtYn', ''),         # 물품분류제한여부 (Y/N)
                'dsgntCmptYn':               item.get('dsgntCmptYn', ''),             # 지정경쟁여부
            }

            import json as _json
            _biz_m = _G2B_BIZ_PATTERN.match(tender_number or '')
            tender = {
                'title': self.clean_text(title)[:200],
                'agency': self.clean_text(agency)[:100],
                'demand_agency': demand_agency,
                'tender_number': tender_number if order == '000' else f'{tender_number}-{order}',
                'business_number': _biz_m.group(1) if _biz_m else None,
                'announced_date': announced_date,
                'deadline_date': deadline_date,
                'opening_date': opening_date,
                'estimated_price': estimated_price,
                'bid_method': bid_method,
                'status': status,
                'is_sme_only': is_sme_only,
                'source_site': self.site_name,
                'url': url,
                'extra_data': _json.dumps(extra, ensure_ascii=False),
            }

            return tender

        except Exception as e:
            self.errors.append(f"데이터 변환 오류: {str(e)}")
            return None

    def _parse_amount(self, amount_str):
        """
        금액 문자열 파싱

        Args:
            amount_str (str): 금액 문자열

        Returns:
            int: 파싱된 금액 (원) 또는 None
        """
        if not amount_str:
            return None

        try:
            # 숫자만 추출
            amount_str = ''.join(filter(str.isdigit, str(amount_str)))
            if amount_str:
                return int(amount_str)
        except BaseException:
            pass

        return None

    def parse_date(self, date_str):
        """
        날짜 문자열 파싱 (YYYYMMDD, YYYY-MM-DD 형식 지원)

        Args:
            date_str (str): 날짜 문자열

        Returns:
            datetime: 파싱된 날짜 또는 None
        """
        if not date_str:
            return None

        # 공백 및 특수문자 제거
        date_str = str(date_str).strip().replace(
            '-',
            '').replace(
            '.',
            '').replace(
            '/',
            '').replace(
                ':',
            '')

        # G2B API 네이티브 포맷 우선 시도 (공백 포함, 시간 완전 보존)
        s = str(date_str).strip()
        for fmt in ('%Y-%m-%d %H:%M:%S', '%Y-%m-%d %H:%M'):
            try:
                return datetime.strptime(s, fmt)
            except ValueError:
                pass

        # 숫자만 추출하여 컴팩트 포맷 파싱 (공백·특수문자 완전 제거)
        digits = ''.join(c for c in date_str if c.isdigit())
        try:
            if len(digits) >= 12:
                return datetime.strptime(digits[:12], '%Y%m%d%H%M')
            elif len(digits) >= 8:
                return datetime.strptime(digits[:8], '%Y%m%d')
        except ValueError:
            pass

        # 기본 파서로 시도
        return super().parse_date(date_str)
