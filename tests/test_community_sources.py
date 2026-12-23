from unittest.mock import Mock

import pytest

from crawlers.community_sources import FEEDS
from crawlers.notice_feed import NoticeCrawler


def fetch(key, source, page=1):
    c = NoticeCrawler(key, FEEDS[key])
    c.fetch = Mock(return_value=Mock(content=source.encode('utf8')))
    return c.feed.fetch(c, page), c.fetch.call_args.kwargs


@pytest.mark.parametrize('key', ['hongcheon', 'yangju', 'geumcheon', 'suwon'])
def test_local_posting_is_not_deadline(key):
    post, _ = fetch(key, '<table><tbody><tr><td>1</td><td>제2026-4호</td>'
        '<td><a href="./selectEminwonView.do?key=278&amp;not_ancmt_mgt_no=56454">사업 모집</a></td>'
        '<td>농촌지원과</td><td>2026-12-14</td><td>2026-12-14 ~ 2027-01-08</td></tr></tbody></table>')
    row = post.rows[0]
    assert row.deadline is None and row.posted.day == 14 and row.uid == '56454'


def test_unreadable_rows_reported():
    post, _ = fetch('goe_notice', '<table><tbody><tr><td>예고</td></tr></tbody></table>')
    assert post.rows == [] and post.skipped == 1


def test_nile_extracts_title_and_registration_not_application():
    post, _ = fetch('nile_notice', """<script>var list = [
        { 'nttSeq': '987', 'nttSj': '프로그램 \\'27년', 'ntceBgnde': '2026-12-01',
          'registDt': '2026-11-28 13:14:15' }];</script>""")
    assert post.rows[0].title == "프로그램 '27년"
    assert post.rows[0].posted.month == 11


def test_kto_stages_do_not_inflate_actual_bids():
    post, _ = fetch('tour_bid', '<div class="board-data-group">'
        '<div class="col-subject"><a href="/publicTenderList/publicTenderView?bbsSeq=61">'
        '[사전규격] 행사 용역</a></div><div class="col-date">2026-12-12</div>'
        '<div class="col-date">2026-12-09</div></div>')
    assert post.rows[0].status == '사전규격'
    assert post.rows[0].posted.day == 9 and post.rows[0].deadline.day == 12


def test_same_tour_card_may_have_new_encrypted_link():
    def entry(token, team):
        page, _ = fetch('tour_contest', f"""<div class="card-body">
        <div class="subject"><a href="/announcementList/pssrpView?pssrpSeqEnc={token}">지역행사</a></div>
        <div class="card-info"><dl><dt>등록일</dt><dd>2026-12-01</dd></dl>
        <dl><dt>담당부서</dt><dd>{team}</dd></dl>
        <dl><dt>신청기간</dt><dd>2026-12-03 ~ 2026-12-12</dd></dl></div></div>""")
        return page.rows[0]
    first, second = entry('abc', 'A'), entry('def', 'A')
    assert first.uid == second.uid and first.url != second.url
    assert entry('abc', 'B').uid != first.uid


def test_education_table_excludes_page_statistics():
    page, _ = fetch('pen_board', '<table><tbody><tr><td class="bbs_tit"><a data-id="125">공고</a>'
                    '</td><td>등록일 2026.12.09</td><td>14</td></tr></tbody></table>'
                    '<table><tbody><tr><td>통계</td></tr></tbody></table>')
    assert page.rows[0].uid == '125' and not page.skipped
