"""교육·평생교육, 문화·관광·일자리 기관과 시·군·구의 공개 게시판."""
from datetime import datetime, time
import hashlib
from html import unescape
import re
from urllib.parse import parse_qs, urlencode, urljoin, urlsplit

from bs4 import BeautifulSoup

from .notice_feed import Feed, Notice, Page


def _text(node):
    return ' '.join(node.get_text(' ', strip=True).split())


def _date(raw):
    return datetime.fromisoformat(raw.strip().replace('.', '-'))


def _end(raw):
    if not raw or raw.strip() == '-':
        return None
    return datetime.combine(_date(raw.split('~')[-1]), time(23, 59, 59))


def _page(rows, parse, last=False):
    notices = []
    for row in rows:
        try:
            item = parse(row)
            if item.uid and item.title:
                notices.append(item)
        except (ValueError, KeyError, IndexError, TypeError, AttributeError):
            continue
    return Page(notices, last, len(rows) - len(notices))


def _detail(base, anchor, keys):
    link = urlsplit(urljoin(base, anchor['href']))
    if link.netloc != urlsplit(base).netloc or link.scheme != 'https':
        raise ValueError('원문 주소 확인 필요')
    params = parse_qs(link.query)
    uid = next(params[x][0] for x in keys if x in params) if params.keys() & set(keys) else ''
    if not uid.isdecimal():
        raise ValueError('게시물 번호 확인 필요')
    extra = ('key', 'not_ancmt_se_code', 'pst_id', 'bbsNo')
    keep = {k: params[k][0] for k in (*keys, *extra) if k in params}
    return uid, link._replace(query=urlencode(keep), fragment='').geturl()


def _table(parse, page_param='pageIndex'):
    def fetch(crawler, page):
        response = crawler.fetch(params={page_param: page})
        soup = BeautifulSoup(response.content.decode('utf-8'), 'html.parser')
        body = soup.select_one('tbody')
        rows = body.select('tr') if body else []
        # 양주시 첫 쪽은 20건이고 2쪽은 11~20번째 글을 다시 보여 준다.
        # 다음 쪽 번호와 일치하도록 10건 단위로 맞춘다.
        if crawler.key == 'yangju' and page == 1 and len(rows) == 20:
            rows = rows[:10]
        return _page(rows, lambda row: parse(crawler.base_url, row), last=len(rows) < 10)
    return fetch


def _municipal(base, tr):
    link = tr.select_one('a[href]')
    uid, url = _detail(base, link, ('not_ancmt_mgt_no', 'notAncmtMgtNo'))
    cells = tr.find_all('td')
    # 고시의 게재 종료일은 사업 신청 마감일과 다르다.
    day = _text(cells[2 if 'selectGosiList' in base else 4])
    return Notice(uid, _text(link), url, _date(day),
                  extra={'notice_number': _text(cells[1])})


def _school(base, tr):
    link = tr.select_one('td.al a, td.bbs_tit a')
    uid = link.get('data-id')
    if not uid:
        uid = re.search(r"nttView\('(\d+)'\)", link['onclick'])[1]
    if not uid.isdecimal():
        raise ValueError('게시물 번호 확인 필요')
    url = base.replace('selectNttList.do', 'selectNttInfo.do') + '&nttSn=' + uid
    posted = tr.select_one('td[data-table="date"]') or tr.find_all('td')[-2]
    return Notice(uid, _text(link), url, _date(re.search(r'20\d\d[.-]\d\d[.-]\d\d', _text(posted))[0]))


_NILE = 'https://www.nile.or.kr/usr/wap/'
_NILE_FIELD = re.compile(r"'(nttSeq|nttSj|registDt)':\s*'((?:\\.|[^'\\])*)'")


def _nile(crawler, page):
    # 목록의 공개 데이터에 필요한 세 필드만 읽는다. 페이지의 스크립트를 실행하지 않는다.
    html = crawler.fetch(params={'pageIndex': page}).content.decode('utf-8')
    blocks = re.split(r"(?='nttSeq':\s*'\d+')", html)[1:]
    app = parse_qs(urlsplit(crawler.base_url).query)['app'][0]

    def parse(block):
        row = dict(_NILE_FIELD.findall(block))
        uid = row['nttSeq']
        title = unescape(re.sub(r"\\(['/\\])", r"\1", row['nttSj'])).strip()
        url = f'{_NILE}detail.do?app={app}&seq={uid}&lang=ko'
        return Notice(uid, title, url, _date(row['registDt']))
    return _page(blocks, parse, len(blocks) < 10)


def _jobs(base, tr):
    link = tr.select_one('td.subject a')
    uid, url = _detail(base, link, ('pst_sn',))
    return Notice(uid, _text(link), url, _date(_text(tr.select_one('td.mo_nowrap'))))


def _arts(base, tr):
    link = tr.select_one('td.subject a')
    uid, url = _detail(base, link, ('cid',))
    end = tr.select_one('.endDate')
    return Notice(uid, _text(link), url, _date(_text(tr.select_one('td.date'))),
                  deadline=_end(_text(end)) if end else None)


def _tour(crawler, page):
    response = crawler.fetch(params={'curPage': page})
    soup = BeautifulSoup(response.content.decode('utf-8'), 'html.parser')
    if crawler.key == 'tour_bid':
        def bid(link):
            row = link.find_parent(class_='board-data-group')
            uid, url = _detail(crawler.base_url, link, ('bbsSeq',))
            dates = row.select('.col-date')
            title = _text(link)
            return Notice(uid, title, url, _date(_text(dates[-1])),
                          agency='한국관광공사', deadline=_end(_text(dates[0])),
                          status='사전규격' if '사전규격' in title else '')
        links = soup.select('.col-subject a[href*="publicTenderView"]')
        return _page(links, bid, last=len(links) < 12)

    def contest(link):
        body = link.find_parent(class_='card-body')
        fields = {_text(dl.dt): _text(dl.dd) for dl in body.select('.card-info dl')}
        match = re.match(r'^/announcementList/pssrpView\?pssrpSeqEnc=([^&]+)', link['href'])
        # 목록의 암호화 주소는 매 조회마다 바뀐다. 신청 종료일 연장도 같은 글이다.
        parts = (fields['등록일'], fields['담당부서'], fields['신청기간'].split('~')[0].strip(), _text(link))
        uid = hashlib.sha256('\n'.join(parts).encode()).hexdigest()[:32]
        return Notice(uid, _text(link), urljoin(crawler.base_url, match[0] + '&tabMode=ktoip'),
                      _date(fields['등록일']), agency='한국관광공사', deadline=_end(fields['신청기간']))
    links = soup.select('.card-body .subject a')
    return _page(links, contest, last=len(links) < 16)


_school_list = _table(_school, 'currPage')
_arts_list = _table(_arts, 'page')
_job_list = _table(_jobs, 'page')
_city_list = _table(_municipal)
FEEDS = {
    'ice_notice': Feed('인천광역시교육청', 'https://www.ice.go.kr/ice/na/ntt/selectNttList.do?bbsId=1482&mi=10840', _school_list),
    'cbe_notice': Feed('충청북도교육청', 'https://www.cbe.go.kr/cbe/na/ntt/selectNttList.do?mi=11576&bbsId=1762', _school_list),
    'pen_board': Feed('부산광역시교육청 공고', 'https://www.pen.go.kr/main/na/ntt/selectNttList.do?bbsId=2342&mi=30361', _school_list),
    'pen_notice': Feed('부산광역시교육청 공지사항', 'https://www.pen.go.kr/main/na/ntt/selectNttList.do?mi=31659&bbsId=2282', _school_list),
    'tyedu_notice': Feed('통영교육지원청', 'https://tyedu.gne.go.kr/tyedu/na/ntt/selectNttList.do?bbsId=777&mi=1324', _school_list),
    'jjedu_notice': Feed('진주교육지원청', 'https://jjedu.gne.go.kr/jjedu/na/ntt/selectNttList.do?bbsId=317', _school_list),
    'goe_notice': Feed('경기도교육청', 'https://www.goe.go.kr/goe/na/ntt/selectNttList.do?bbsId=2012&mi=10100', _school_list),
    'gne_training': Feed('경상남도교육청 교육연수원', 'https://gneti.gne.go.kr/gneti/na/ntt/selectNttList.do?bbsId=4891', _school_list),
    'nile_notice': Feed('국가평생교육진흥원 공지사항', _NILE + 'list.do?app=11626&lang=ko&listAll=Y', _nile),
    'nile_bid': Feed('국가평생교육진흥원 입찰정보', _NILE + 'list.do?app=11631&lang=ko&listAll=Y', _nile),
    'arko_bid': Feed('한국문화예술위원회 입찰공고', 'https://www.arko.or.kr/board/list/4055', _arts_list),
    'arko_notice': Feed('한국문화예술위원회 공지사항', 'https://www.arko.or.kr/board/list/4053', _arts_list),
    'tour_bid': Feed('한국관광공사 입찰공고', 'https://touraz.kr/publicTenderList', _tour),
    'tour_contest': Feed('한국관광공사 공고·공모', 'https://touraz.kr/announcementList?tabMode=ktoip&cntPerPage=16', _tour),
    'gjf_notice': Feed('경기도일자리재단 일반공지', 'https://www.gjf.or.kr/main/pst/list.do?pst_id=notice', _job_list),
    'gjf_apply': Feed('경기도일자리재단 신청·발표', 'https://www.gjf.or.kr/main/pst/list.do?pst_id=notice_ap', _job_list),
    'yangju': Feed('양주시', 'https://www.yangju.go.kr/www/selectEminwonList.do?key=4075', _city_list, 16),
    'suwon': Feed('수원시', 'https://www.suwon.go.kr/web/saeallOfr/BD_ofrList.do', _table(_municipal, 'q_currPage'), 24),
    'hongcheon': Feed('홍천군', 'https://www.hongcheon.go.kr/www/selectEminwonList.do?key=278', _city_list, 16),
    'gapyeong': Feed('가평군', 'https://www.gp.go.kr/portal/selectGosiList.do?key=2148&not_ancmt_se_code=01', _city_list, 16),
    'yeoncheon': Feed('연천군', 'https://www.yeoncheon.go.kr/www/selectGosiList.do?key=3393&not_ancmt_se_code=01', _city_list, 16),
    'geumcheon': Feed('서울특별시 금천구', 'https://www.geumcheon.go.kr/portal/tblSeolGosiDetailList.do?key=294&rep=1', _city_list, 16),
}
