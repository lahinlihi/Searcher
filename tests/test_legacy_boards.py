"""대구TP·과기정통부 범용 목록 수집의 원문 및 등록일 회귀 시험."""
from datetime import datetime

from bs4 import BeautifulSoup

from crawlers.generic_crawler import GenericCrawler


DGTP = {
    'url': 'https://dgtp.or.kr',
    'crawl_url': 'https://dgtp.or.kr/bbs/BoardControll.do?bbsId=BBSMSTR_000000000003',
    'crawl_type': 'list',
    'onclick_pattern': r"fn_egov_inqire_notice\('(\d+)'",
    'selectors': {'item': 'table.tablelist tbody tr', 'title': 'td:nth-child(3) a',
                  'agency': 'td:nth-child(2)', 'date': 'td:nth-child(8)'},
}
MSIT = {
    'url': 'https://www.msit.go.kr',
    'crawl_url': 'https://www.msit.go.kr/bbs/list.do?sCode=user&mPid=121&mId=311',
    'crawl_type': 'list',
    'onclick_pattern': r'fn_detail\((\d+)\)',
    'url_template': 'https://www.msit.go.kr/bbs/view.do?sCode=user&mPid=121&mId=311&nttSeqNo={id}',
    'selectors': {'item': '.board_list .toggle:not(.thead)', 'title': 'p.title', 'link': 'a[onclick]'},
}


def crawl(monkeypatch, config, *pages):
    crawler = GenericCrawler('기관', config)
    documents = iter(pages)
    monkeypatch.setattr(crawler, 'fetch_page', lambda url: BeautifulSoup(next(documents), 'html.parser'))
    return crawler.crawl()


def test_daegu_uses_notice_id_and_board_id_instead_of_author_or_list(monkeypatch):
    html = """<table class="tablelist"><tbody><tr><td>1</td><td>경영기획실</td>
      <td><span class="tooltiptext"><a href="#link"
          onclick="javascript:fn_egov_inqire_notice('15908', 'BBSMSTR_000000000003', '030144')">
          스포츠산업지원센터 입주기업 모집</a></span></td>
      <td></td><td></td><td></td><td></td><td>2026-12-09</td></tr></tbody></table>"""
    result = crawl(monkeypatch, DGTP, html)
    assert result['success']
    entry, = result['data']
    assert entry['url'] == 'https://dgtp.or.kr/bbs/BoardControllView.do?bbsId=BBSMSTR_000000000003&nttId=15908'
    assert entry['agency'] == '경영기획실' and entry['announced_date'] == datetime(2026, 12, 9)
    assert entry['tender_number'] == '기관-F2D33515'


def test_daegu_invalid_detail_does_not_publish_list_link(monkeypatch):
    html = """<table class="tablelist"><tbody><tr><td>1</td><td>기관</td>
        <td><a href="#link" onclick="fn_egov_inqire_notice('42','BBSMSTR_000000000002','50')">
        다른 게시판</a></td></tr></tbody></table>"""
    result = crawl(monkeypatch, DGTP, html)
    assert not result['success'] and not result['data']


def msit_item(suffix, title, rendered=''):
    return f"""<div class="toggle"><a href="#" onclick="fn_detail(123{suffix});return false;">
      <p class="title">{title}</p>
      <div class="date" aria-label="등록일" id="td_REG_DT_{suffix}">{rendered}</div>
      </a></div>"""


def test_msit_matches_active_assignment_by_dom_id_ignoring_commented_db_date(monkeypatch):
    html = ('<div class="board_list">' + msit_item(4, '2024-01-01~2024-03-31 실적 접수')
            + msit_item(1, '기술사업 공고') + """</div><script>
      // $('#td_'+'REG_DT'+'_4').html('2021-03-01');
      $('#td_'+'REG_DT'+'_1').html('2026. 12. 4');
      $('#td_'+'REG_DT'+'_4').html('Dec 11, 2026');
      /*
      $('#td_'+'REG_DT'+'_4').html('2020-02-01');
      */
      </script>""")
    result = crawl(monkeypatch, MSIT, html)
    assert result['success']
    first, second = result['data']
    assert first['announced_date'] == datetime(2026, 12, 11)
    assert first['url'].endswith('bbsSeqNo=100&nttSeqNo=1234') and first['deadline_date'] is None
    assert second['announced_date'] == datetime(2026, 12, 4)


def test_msit_rendered_date_wins_and_page_reuses_cell_id(monkeypatch):
    pages = [
        '<div class="board_list">' + msit_item(0, 'A', '2026. 12. 11') + """</div>
            <script>$('#td_'+'REG_DT'+'_0').html('Nov 5, 2026');</script>""",
        '<div class="board_list">' + msit_item(0, 'B', 'Nov 3, 2026') + '</div>',
    ]
    result = crawl(monkeypatch, {**MSIT, 'pagination': {'param': 'pageIndex'}, 'max_items': 2}, *pages)
    assert [r['announced_date'] for r in result['data']] == [datetime(2026, 12, 11), datetime(2026, 11, 3)]


def test_msit_bad_date_never_falls_back_to_title_date(monkeypatch):
    html = '<div class="board_list">' + msit_item(0, '2024-01-11세미나', 'Feb 31, 2026') + '</div>'
    result = crawl(monkeypatch, MSIT, html)
    assert result['data'][0]['announced_date'] is None and not result['success']


def test_unrelated_board_with_same_dom_is_not_rewritten(monkeypatch):
    config = {**MSIT, 'crawl_url': 'https://example.org/bbs/list.do?sCode=user&mPid=121&mId=311'}
    html = '<div class="board_list">' + msit_item(0, '신청 접수 2026-10-01') + '</div>'
    result = crawl(monkeypatch, config, html)
    assert result['success'] and result['data'][0]['announced_date'] == datetime(2026, 10, 1)


def test_msit_board_number_in_real_href_is_required_to_open_detail(monkeypatch):
    href = '/bbs/view.do?sCode=user&amp;mId=311&amp;mPid=121&amp;bbsSeqNo=100&amp;nttSeqNo=3186922'
    html = f"""<div class="board_list"><div class="toggle">
        <a href="{href}" onclick="fn_detail(3186922); return false;">
        <p class="title">대회 공고</p><div id="td_REG_DT_0">2026. 12. 11</div>
        </a></div></div>"""
    entry, = crawl(monkeypatch, MSIT, html)['data']
    assert entry['url'] == ('https://www.msit.go.kr/bbs/view.do?sCode=user&mId=311&mPid=121'
                            '&bbsSeqNo=100&nttSeqNo=3186922')


def test_msit_does_not_save_a_listing_when_the_identifier_disappears(monkeypatch):
    item = msit_item(0, '사업 공고', 'Dec 11, 2026').replace('fn_detail(1230)', 'open()')
    result = crawl(monkeypatch, MSIT, '<div class="board_list">' + item + '</div>')
    assert not result['success'] and not result['data']


def test_hrd_badge_is_excluded_only_for_its_own_board(monkeypatch):
    site = 'https://www.hrdkorea.or.kr'
    config = {'url': site, 'crawl_url': site + '/3/1/1', 'crawl_type': 'list',
              'selectors': {'item': 'table tbody tr', 'title': 'td:nth-child(2)', 'link': 'a'}}
    html = """<table><tbody>
        <tr><td>247</td><td><a href="/3/1/1?k=56236">의견수렴 알림</a><span class="new">N</span></td>
        <td>2026-12-03</td></tr>
        <tr><td>246</td><td><a href="/3/1/1?k=56235">협력기구 UN<span class="ico_new">N</span></a></td>
        <td>2026-12-03</td></tr>
        <tr><td>245</td><td><a href="/3/1/1?k=56234">법인 N</a></td><td>2026-12-03</td></tr>
        </tbody></table>"""
    items = crawl(monkeypatch, config, html)['data']
    assert [r['title'] for r in items] == ['의견수렴 알림', '협력기구 UN', '법인 N']
    assert items[0]['url'] == 'https://www.hrdkorea.or.kr/3/1/1?k=56236'
    assert items[0]['announced_date'] == datetime(2026, 12, 3)
    elsewhere = {**config, 'crawl_url': 'https://other.go.kr/3/1/1'}
    assert crawl(monkeypatch, elsewhere, html)['data'][0]['title'] == '의견수렴 알림N'
