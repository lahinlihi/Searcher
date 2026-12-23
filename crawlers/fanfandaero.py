"""판판대로 지원사업 공고. 수행기관 공모는 다른 상세 화면을 사용한다."""
from datetime import datetime, time
import json
import re


LIST_URL = 'https://fanfandaero.kr/portal/v2/selectSprtBizPbancList.do'
DETAIL_URL = 'https://fanfandaero.kr/portal/v2/preSprtBizPbancDetail.do?sprtBizCd='


def _date(value):
    if not value:
        return None
    text = str(value).strip()
    if not re.fullmatch('[0-9]{8}', text):
        raise ValueError('판판대로 일자 형식 오류')
    return datetime.strptime(text, '%Y%m%d')


def convert(crawler, item):
    """지원사업 목록 응답만 사용하므로 각 사업의 상세 요청이 추가되지 않는다."""
    code = str(item.get('sprtBizCd') or '').strip()
    title = crawler._sanitize_text(item.get('sprtBizNm') or '')
    if not re.fullmatch('[0-9]{12}', code) or not title:
        return None
    agency = crawler._sanitize_text(item.get('operInstNm') or '')
    extra = {}
    for key, label in (('aplyDdlnYn', '신청마감'), ('rcritRlsYn', '모집예정'), ('aplyPsblYn', '모집중')):
        if item.get(key) == 'Y':
            extra['application_status'] = label
            break

    # 상세 화면이 예산 소진 시까지로 안내하면 내부 종료일은 신청 기한이 아니다.
    deadline = None
    if item.get('rcritEndChk') == 'Y':
        extra['deadline_note'] = '예산소진시까지'
    elif item.get('rcritEndYmd'):
        end = _date(item['rcritEndYmd'])
        clock = (item.get('rcritEndTime') or '').strip()
        if not clock:
            extra['deadline_date_only'] = True
        deadline = datetime.combine(end, time.fromisoformat(clock or '23:59:59'))

    return {
        'title': title[:200], 'tender_number': code, 'url': DETAIL_URL + code,
        'source_site': crawler.site_name,
        'agency': (agency or crawler.default_agency or crawler.site_name)[:100],
        # 공고 공개일은 모집 시작일(rcritBgngYmd)과 다른 경우가 있다.
        'announced_date': _date(item.get('pbancRlsBgngYmd')),
        'deadline_date': deadline, 'opening_date': None, 'estimated_price': None,
        'bid_method': '미확인', 'status': '일반', 'is_sme_only': False,
        'extra_data': json.dumps(extra, ensure_ascii=False) if extra else None,
    }
