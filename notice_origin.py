"""게시판별로 확인된 공개 주소만 읽는다. 목록 수집과 같은 인증서 검증을 사용한다."""
import hashlib
from html import unescape
import re
import unicodedata
from urllib.parse import parse_qs, unquote, urljoin, urlsplit, urlencode, quote

from bs4 import BeautifulSoup
import requests

from crawlers.ca_bundle import get_ca_bundle


_HOSTS = frozenset("""
www.changwon.go.kr www.cleaneye.go.kr www.incheon.go.kr www.suwon.go.kr www.sejong.go.kr
www.chungbuk.go.kr www.gg.go.kr www.gumi.go.kr sido.jeonnam.go.kr ypa.or.kr www.andong.go.kr
www.pen.go.kr www.yangju.go.kr www.gyeyang.go.kr www.gp.go.kr www.daejeon.go.kr www.gjf.or.kr
www.jeju.go.kr www.nile.or.kr www.cbe.go.kr www.chungnam.go.kr state.gwd.go.kr www.jeonbuk.go.kr
www.gwep.or.kr www.hongcheon.go.kr www.bizbc.or.kr www.ctp.or.kr www.giba.or.kr www.gipa.or.kr
www.gepa.kr www.snip.or.kr www.ice.go.kr www.goe.go.kr gneti.gne.go.kr www.arko.or.kr
www.geumcheon.go.kr www.yeoncheon.go.kr www.osan.go.kr www.gccity.go.kr www.iris.go.kr
www.bizinfo.go.kr dgtp.or.kr touraz.kr www.jejutp.or.kr www.gwtp.or.kr www.technopark.or.kr
www.busan.go.kr www.ulsan.go.kr www.daegu.go.kr minwon.gyeongnam.go.kr www.seoul.go.kr
www.sd.go.kr www.gb.go.kr www.mohw.go.kr www.moel.go.kr www.nia.or.kr www.msit.go.kr
www.mss.go.kr www.gbtp.or.kr www.gntp.or.kr www.motie.go.kr www.khidi.or.kr www.alio.go.kr
www.moe.go.kr www.hrdkorea.or.kr www.gwangjin.go.kr www.nipa.kr kist.re.kr fanfandaero.kr
www.gwangbo.go.kr www.smes.go.kr www.sba.seoul.kr tyedu.gne.go.kr jjedu.gne.go.kr
www.kocca.kr www.k-startup.go.kr www.bojo.go.kr www.smart-factory.kr www.kosmes.or.kr
www.kosac.re.kr www.sbiz24.kr www.ptp.or.kr www.djbea.or.kr www.kwater.or.kr www.korail.com
ebid.lh.or.kr ebid.kwater.or.kr ebid.korail.com ebid.ex.co.kr www.knto.or.kr www.motir.go.kr
""".split()) | frozenset('eminwon.' + h + '.go.kr' for h in (
    'suwon sejong yongin seocho mapo ydp bsseogu gijang ihc donggu jeongseon jincheon brcn wanju '
    'imsil hwasun jejusi jungnang').split())


class OriginError(Exception):
    """메시지에는 요청 주소와 응답 본문을 넣지 않는다."""


def is_supported(url):
    try:
        u = urlsplit(url)
        return bool(u.scheme == 'https' and u.hostname in _HOSTS and not u.username
                    and u.port in (None, 443) and '@' not in u.netloc and '\\' not in url)
    except (TypeError, ValueError):
        return False


def read_public(url, client, limit=2_500_000, *, with_location=False, json_referrer=None,
                allow_redirects=True, prefix_reader=None):
    """공개 게시물/첨부파일 단건만 읽는다. 제한 응답은 재호출하지 않는다."""
    if not is_supported(url):
        raise OriginError('지원하지 않는 주소')
    extra = {}
    if json_referrer:
        if not is_supported(json_referrer) or urlsplit(json_referrer).hostname != urlsplit(url).hostname:
            raise OriginError('지원하지 않는 원문 주소')
        extra['headers'] = {'Content-Type': 'application/json', 'Accept': 'application/json',
                            'Referer': json_referrer}
    if urlsplit(url).hostname == 'eminwon.seocho.go.kr':
        # 서초구에서 기본 keep-alive 헤더의 뒷부분만 수신해 400이 발생한 경우가 있다.
        # 첫 요청부터 단건 연결을 사용한다. 오류 시 추가 요청을 보내지 않는다.
        extra.setdefault('headers', {})['Connection'] = 'close'
    for _ in range(3):
        try:
            address = urlsplit(url)
            busan = address.hostname == 'www.busan.go.kr' and address.path in ('/nbgosi/view', '/nbgosi/download')
            r = client.get(url, timeout=(4, 18 if busan else 9), verify=get_ca_bundle(),
                           allow_redirects=False, stream=True, **extra)
            try:
                if r.status_code in (301, 302, 303, 307, 308):
                    target = urljoin(url, r.headers.get('Location', ''))
                    if not allow_redirects or json_referrer or not is_supported(target) or target == url:
                        raise OriginError('다른 주소로 이동')
                    before, after = urlsplit(url), urlsplit(target)
                    ministry = (before.hostname == 'www.motie.go.kr' and after.hostname == 'www.motir.go.kr'
                                and before.path.startswith('/kor/article/') and before.path == after.path
                                and before.query == after.query)
                    if before.hostname != after.hostname and not ministry:
                        raise OriginError('다른 주소로 이동')
                    url = target
                    continue
                if r.status_code != 200:
                    raise OriginError(f'HTTP {r.status_code}')
                # 경북TP의 큰 본문 내장 그림에 앞서 완결된 접수표만 제한적으로 읽는다.
                partial = (prefix_reader and address.hostname == 'www.gbtp.or.kr'
                           and address.path == '/user/boardDetail.do')
                oversized = int(r.headers.get('Content-Length') or 0) > limit
                if oversized and not partial:
                    raise OriginError('용량 제한')
                data = bytearray()
                prefix_limit = min(limit, 768 * 1024)
                for block in r.iter_content(65536):
                    if len(data) + len(block) > limit:
                        raise OriginError('용량 제한')
                    data.extend(block)
                    if (partial and len(data) <= prefix_limit
                            and data.find(b'data:image/bmp;base64,Qk', 0, max(0, len(data) - 70)) >= 0):
                        table = prefix_reader(bytes(data))
                        partial = False
                        if table is not None:
                            return (table, url) if with_location else table
                    if oversized and len(data) >= prefix_limit:
                        raise OriginError('용량 제한')
                if oversized:
                    raise OriginError('용량 제한')
                return (bytes(data), url) if with_location else bytes(data)
            finally:
                r.close()
        except (requests.RequestException, ValueError) as exc:
            raise OriginError('접속 실패 ' + type(exc).__name__) from None
    raise OriginError('주소 이동 반복')


def as_html(content):
    for encoding in ('utf-8-sig','cp949'):
        try:
            return content.decode(encoding)
        except UnicodeError:
            pass
    return content.decode('utf8',errors='replace')


def digest(value):
    return hashlib.sha256(value.encode('utf8')).hexdigest()


def normalized(text):
    return re.sub(r'[^가-힣0-9a-z]', '', unicodedata.normalize('NFKC', text).casefold())



_FILE = re.compile(r'\.(?:hwpx?|pdf)\b',re.I)
_EMINWON = re.compile(r"javascript:goDownLoad\(\s*'([^'\\/]+)'\s*,\s*'([^'\\/]+)'\s*,\s*'(/ntishome/file/upload/ofr/ofr/\d{8})'\s*\);?", re.I)
_EDU = re.compile(r"javascript:goFileDown\('([a-z0-9]{12,80})'\);?", re.I)
_DAEGU = re.compile(r"javascript:fn_egov_downFile\('(gF[0-9]{17} ?)','([0-9]{1,3})'\)")


def _jeonbuk_file(url, anchor):
    """전북의 다운로드 단추는 파일명이 title에만 있다. 같은 공고의 첨부만 읽는다."""
    source, link = urlsplit(url), urlsplit(anchor['href'])
    if (source.path != '/board/view.jeonbuk' or link.path != '/board/download.jeonbuk'
            or link.scheme or link.netloc or link.fragment):
        return None
    article, download = (parse_qs(target.query, keep_blank_values=True) for target in (source, link))
    for key, pattern in [('boardId', 'BBS_0000129'), ('menuCd', 'DOM_[0-9]+'), ('dataSid', '[1-9][0-9]*')]:
        values = article.get(key, [])
        if len(values) != 1 or not re.fullmatch(pattern, values[0]) or values != download.get(key):
            return None
    if (download.get('command') != ['update']
            or set(download) - {'boardId', 'menuCd', 'dataSid', 'command', 'fileSid', 'paging', 'startPage'}):
        return None
    files = download.get('fileSid', [])
    label = anchor.get('title', '').strip()
    if (len(files) == 1 and re.fullmatch('[1-9][0-9]*', files[0])
            and re.fullmatch(r'[^/\\\x00-\x1f]{1,145}\.(?:hwpx?|pdf)', label, re.I)):
        return label


def _file_url(url, anchor):
    host = urlsplit(url).hostname
    allowed = {host}
    if host in ('www.suwon.go.kr', 'www.sejong.go.kr'):
        allowed.add(host.replace('www.', 'eminwon.'))
    href = anchor.get('href','').strip()
    if host == 'www.cleaneye.go.kr' and href.startswith('javascript:fn_FileDown'):
        from notice_agencies import cleaneye_file
        return cleaneye_file(url, anchor)
    label = anchor.get_text(' ',strip=True)
    if host == 'www.jeonbuk.go.kr' and 'ico_file' in anchor.get('class', []):
        label = _jeonbuk_file(url, anchor)
        if not label:
            return None
    if anchor.get('class') and 'btn-download' in anchor['class']:
        name = anchor.parent.select_one('.file-name')
        if name:
            label = name.get_text(' ',strip=True)
    match = _EMINWON.fullmatch(href)
    edu = _EDU.fullmatch(href)
    if match and (host.startswith('eminwon.') or host == 'www.suwon.go.kr'):
        if '..' in match[1] or '..' in match[2]:
            return None
        endpoint = 'https://' + host.replace('www.', 'eminwon.') + '/emwp/jsp/ofr/FileDown.jsp'
        link = endpoint + '?' + urlencode(dict(zip(('user_file_nm','sys_file_nm','file_path'),match.groups())),quote_via=quote)
        label = match[1]
    elif edu and host == 'www.ice.go.kr':
        link = urljoin(url,'/comm/nttFileDownload.do?fileKey='+edu[1])
    elif (host == 'www.daegu.go.kr' and urlsplit(url).path == '/front/daeguSidoGosi/daeguSidoGosiView.do'
          and 'download' in anchor.get('class', []) and (file := _DAEGU.fullmatch(href))):
        # 실제 상세의 fn_egov_downFile은 첨부 ID 끝 공백도 그대로 전달한다.
        link = urljoin(url, '/icms/cmm/fms/FileDown.do?atchFileId=' + quote(file[1]) + '&fileSn=' + file[2])
    elif href.startswith(('/', 'https://', './')) and not href.startswith('//'):
        link = urljoin(url,href)
    else:
        return None
    if (not is_supported(link) or urlsplit(link).hostname not in allowed or link == url
            or not _FILE.search(label+' '+link) or re.search('미리보기|바로보기|개인정보처리방침',label)):
        return None
    return link, label[:150]


def _file_order(pair):
    label = pair[1]
    return (bool(re.search('양식|서식|신청서|동의서|작성법|설계서|내역서|결과|명단',label)),
            not bool(re.search('공고|공모|모집|안내문|입찰',label)), not bool(re.search('제안요청|사업계획',label)))


_DETAIL = {
    'www.busan.go.kr': ('/nbgosi/view', 'sno', '.boardView'),
    'www.gwep.or.kr': ('/bbs/board.php', 'wr_id', 'article#bo_v'),
    'www.bizinfo.go.kr': ('/sii/siia/selectSIIA200Detail.do', 'pblancId', '.support_project_detail'),
    'dgtp.or.kr': ('/bbs/BoardControllView.do', 'nttId', 'form#board table.tableview'),
    'www.moel.go.kr': ('/news/notice/noticeView.do', 'bbs_seq', '.board_view_wrap > .b_info'),
}


def _detail_article(soup, target, title):
    """본문 태그가 중복되거나 제목이 머리글 안에 있어도 공고 단위로만 대조한다."""
    host = target.hostname
    path, parameter, selector = _DETAIL[host]
    ids = parse_qs(target.query).get(parameter, [])
    pattern = r'PBLN_[0-9]+' if parameter == 'pblancId' else r'[0-9]+'
    if target.path != path or len(ids) != 1 or not re.fullmatch(pattern, ids[0]):
        return None
    articles = soup.select(selector)
    if len(articles) != 1:
        return None
    article = articles[0]
    if host == 'www.busan.go.kr':
        headings = article.select('h4.form-data-subject')
        if len(headings) != 1:
            return None
        heading = headings[0].get_text(' ', strip=True)
    elif host == 'www.moel.go.kr':
        fields = {label.get_text(strip=True): unescape(value.get_text(' ', strip=True))
                  for label in article.select(':scope > dl > dt')
                  if (value := label.find_next_sibling('dd'))}
        heading = fields.get('제목', '')
        # 목록의 [구분]이 상세의 별도 구분 값과 일치하는 때만 분리한다.
        if fields.get('구분'):
            title = title.removeprefix('[' + fields['구분'] + ']')
        # 목록의 축약 표기는 사업명, 세부 사업, 연도, 공고번호가 모두 같을 때만 인정한다.
        expanded = re.fullmatch(
            r'(20[0-9]{2})년도\s*「([^「」]+)사업」\s*([^()]+공고)\s*\(제(20[0-9]{2})-([0-9]+)호\)',
            heading)
        if fields.get('구분') == '공고' and expanded:
            short = expanded.expand(r'\1년\2\3(제\4-\5호)')
            if ''.join(title.split()).replace('？', '-') == ''.join(short.split()):
                heading = title
    elif host == 'dgtp.or.kr':
        label = article.find('th')
        if not label or label.get_text(strip=True) != '제목':
            return None
        value = label.find_next_sibling('td')
        heading = value.get_text(' ', strip=True) if value else ''
    else:
        css = '#bo_v_title .bo_v_tit' if host == 'www.gwep.or.kr' else '.title_area h2.title'
        headings = article.select(css)
        if len(headings) != 1:
            return None
        heading = headings[0].get_text(' ', strip=True)
    needle = normalized(title)
    if len(needle) < 4 or needle != normalized(heading):
        return None
    for extra in article.select('#bo_v_top, #bo_vc, .bo_v_nb, .prevnext, .modal'):
        extra.decompose()
    return article


def _unavailable(soup, target):
    """개별 상세의 안내문 또는 검증된 빈 서식만 분류한다. 스크립트는 실행하지 않는다."""
    host = target.hostname
    sd_message = host == 'www.sd.go.kr' and target.path == '/common/neoAuthMsgBack.do' and not target.query
    if host in ('www.moel.go.kr', 'www.sd.go.kr', 'www.seoul.go.kr') and not sd_message:
        key = 'bbs_seq' if host == 'www.moel.go.kr' else 'nttNo'
        ids = parse_qs(target.query).get(key, [])
        if len(ids) != 1 or not re.fullmatch(r'[0-9]+', ids[0]):
            return None
    if host == 'www.gntp.or.kr' and re.fullmatch(r'/biz/applyInfoN?/[0-9]+', target.path):
        if len(soup.find_all('script')) == 1 and not soup.get_text(strip=True) and re.fullmatch(
                r"\s*alert\('이미 공고 일자가 만료된 게시글 입니다\.'\);\s*"
                r"location\.href='(?:https://www\.gntp\.or\.kr)?/biz/applyN?';\s*", soup.script.string or ''):
            return '게시 종료'
    elif host == 'www.sd.go.kr' and (sd_message or target.path == '/main/selectBbsNttView.do'):
        if (not soup.title or soup.title.get_text(strip=True) != '안내메시지(1)'
                or not soup.body or soup.body.get_text(strip=True) or len(soup.body.find_all('script')) != 1):
            return None
        script = soup.body.script.string or ''
        msg = re.search(r'msg\s*=\s*decodeURIComponent\("([^"]{1,256})"\)', script)
        if msg and 'window.history.back()' in script:
            return {'게시물 정보가 없습니다.': '원문 없음', '권한이 없습니다.1': '열람 권한 필요'}.get(unquote(msg[1]))
    elif host == 'www.seoul.go.kr' and target.path == '/news/news_notice.do':
        for tag in soup.find_all('script'):
            script = tag.string or ''
            if (script.strip().startswith('alert("존재하지 않는 게시글입니다.");')
                    and 'window.location.href = url.origin + url.pathname' in script):
                return '원문 없음'
    elif host == 'www.mohw.go.kr' and target.path == '/board.es':
        query = parse_qs(target.query, keep_blank_values=True)
        ids = query.get('list_no', [])
        errors = soup.select('#contents_body > div[style*="/error/img/icon_error.gif"]')
        if (query.get('bid') == ['0003'] and query.get('act') == ['view'] and len(ids) == 1
                and re.fullmatch('[1-9][0-9]*', ids[0]) and len(errors) == 1
                and not soup.select_one('input[name=list_no], #contents_body form')):
            message = errors[0].get_text(strip=True)
            if ('원하시는 페이지를 찾을 수가 없습니다.' in message
                    and '페이지 주소의 변경 혹은 삭제로 인해 현재 사용할 수 없습니다.' in message):
                return '원문 주소 변경 또는 삭제 안내'
    elif host == 'www.moel.go.kr' and target.path == '/news/notice/noticeView.do':
        error = soup.select_one('.error_wrap .error_page')
        if (error and '기술적인 문제로 서비스에 접속이 되지 않았습니다.' in error.get_text()
                and '일시적인 현상으로' in error.get_text() and not soup.select_one('.board_view_wrap')):
            raise OriginError('기관 일시 장애')
    elif host == 'www.hrdkorea.or.kr' and target.path == '/3/1/1':
        ids = parse_qs(target.query, keep_blank_values=True).get('k', [])
        fields = (soup.select_one('.boardGrid .' + key)
                  for key in ('title_', 'date_', 'file_', 'content'))
        seq = soup.select('input[type=hidden][name=relationSeq]')
        if (len(ids) == 1 and re.fullmatch(r'[1-9][0-9]*', ids[0])
                and len(seq) == 1 and seq[0].get('value') == ''
                and all(field and not field.get_text(strip=True) for field in fields)):
            return '원문 빈 화면'
    elif host == 'www.nia.or.kr' and target.path == '/site/nia_kor/ex/bbs/View.do':
        query = parse_qs(target.query, keep_blank_values=True)
        ids = query.get('bcIdx', [])
        if (query.get('cbIdx') == ['78336'] and len(ids) == 1 and ids == query.get('parentSeq')
                and re.fullmatch(r'[1-9][0-9]*', ids[0]) and not soup.select_one('input[name=bcIdx]')):
            for tag in soup.find_all('script'):
                script = (tag.string or '').strip().removeprefix('//<![CDATA[').strip()
                if (script.startswith('alert("보여 줄 항목이 없습니다.");')
                        and re.search(r'else\s*\{\s*history\.back\(\);\s*\}\s*//\]\]>$', script)):
                    return '원문 없음'
    return None


def _gbtp_receipt(soup, target):
    """경북TP 접수기간의 요일은 브라우저에서 채워진다. 빈 요일 괄호만 걷어낸다."""
    query = parse_qs(target.query, keep_blank_values=True)
    if query.get('bbsId') != ['BBSMSTR_000000000021']:
        return True
    ids = query.get('nttNo', [])
    hidden = soup.select('input[name=nttNo]')
    if (len(ids) != 1 or not re.fullmatch(r'[0-9]+', ids[0])
            or any(item.get('value') != ids[0] for item in hidden)):
        return False
    term = soup.select_one('td#dateTerm')
    label = term and term.find_previous_sibling('th')
    if (hidden and label and label.get_text(strip=True) == '접수기간/상태'
            and term.select_one('span#week:empty') and term.select_one('span#week2:empty')):
        term.string = term.get_text().replace('()', '')
    return True


def _nia_title(title, target, article):
    """목록의 이스케이프된 따옴표는 해당 글의 머리글과 다운로드 번호가 같을 때만 복원한다."""
    title = re.sub(r'-첨부파일 (?:있음|없음)$', '', title)
    decoded = unescape(title)
    if decoded == title:
        return title
    query = parse_qs(target.query, keep_blank_values=True)
    numbers = query.get('bcIdx', [])
    headings = article.select('#sub_contentsArea2 > .tit_area')
    if (target.path != '/site/nia_kor/ex/bbs/View.do' or query.get('cbIdx') != ['78336']
            or len(numbers) != 1 or numbers != query.get('parentSeq') or not re.fullmatch('[1-9][0-9]*', numbers[0])
            or len(headings) != 1 or headings[0].get_text(' ', strip=True) != decoded):
        return title
    files = article.select('#sub_contentsArea2 a[href^="/common/board/Download.do?"]')
    for link in files:
        data = parse_qs(urlsplit(link['href']).query, keep_blank_values=True)
        if data.get('bcIdx') != numbers or data.get('cbIdx') != ['78336']:
            return title
    return decoded if files else title


def inspect_html(title, url, html):
    soup = BeautifulSoup(html, 'html.parser')
    target = urlsplit(url)
    reason = _unavailable(soup, target)
    if reason:
        return {'match': False, 'text': '', 'files': [], 'unavailable': reason}
    if (target.hostname == 'www.gbtp.or.kr' and target.path == '/user/boardDetail.do'
            and not _gbtp_receipt(soup, target)):
        return {'match': False, 'text': '', 'files': []}
    specific = target.hostname in _DETAIL
    ignored = 'script, style, nav, footer, noscript, template, aside, .sidebar, #sidebar'
    for tag in soup.select(ignored if specific else ignored + ', header'):
        tag.decompose()
    text = _detail_article(soup, target, title) if specific else (soup.body or soup)
    if text is None:
        return {'match': False, 'text': '', 'files': []}
    raw = '\n'.join(' '.join(s.split()) for s in text.stripped_strings)
    raw = re.split(r'(?:^|\n)(?:이전\s*글|다음\s*글|이전\s*게시물|다음\s*게시물|이 페이지의 내용)[ \t\n:]',raw,maxsplit=1)[0]
    if target.hostname == 'www.nia.or.kr':
        title = _nia_title(title, target, text)
    needle = normalized(title)
    matched = specific or (len(needle) >= 4 and needle in normalized(raw))
    files = {}
    if matched:
        for a in text.select('a[href]'):
            pair = _file_url(url, a)
            if pair:
                files.setdefault(*pair)
            # 첨부파일명이나 옆 공고 링크에만 같은 제목이 있는 경우를 제외한다.
            if not specific:
                a.extract()
        if not specific:
            matched = needle in normalized(text.get_text())
    return {'match': matched, 'text': raw[:65000],
            'files': sorted(files.items(), key=_file_order)[:12] if matched else []}
