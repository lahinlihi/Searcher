"""산업인력공단의 공개 공지와 단일 파일 내려받기. 외부 요청 없이 검증한다."""
from unittest.mock import MagicMock, Mock

import pytest
import requests
from bs4 import BeautifulSoup

from crawlers.generic_crawler import GenericCrawler
import notice_agencies as agencies
import notice_audit as audit
from notice_origin import OriginError


URL = 'https://www.hrdkorea.or.kr/3/1/1?k=56234&pageNo=10&searchType=&searchText='
TITLE = '2027년 운영기관 모집 공고'
DAY = '2026-12-03 00:00:00.000000'
TOKEN = 'MTIzNDU2Nw=='
HTML = f"""
<script>
function goDown(seq){{
    var form = document.createElement("form");
    form.method = "POST";
    form.action = "/cms/download/downloadFile2.hrd";
    var input1 = document.createElement("input");
    input1.type = "hidden";
    input1.name = "attachSeq2";
    input1.value = seq;
    form.appendChild(input1);
    document.body.appendChild(form);
    form.submit();
    document.body.removeChild(form);
}}
</script>
<input type="hidden" name="relationSeq" value="56234">
<div class="boardGrid">
    <div class="title_ item3">{TITLE}</div>
    <div class="date_ item4">Thu Dec 03 09:23:34 KST 2026</div>
    <div class="file_ item4"><a href="#" onclick="goDown('{TOKEN}');">모집 공고.hwpx</a></div>
    <div class="content">접수 방법을 안내합니다.</div>
</div>
<a href="#" onclick="goDown('{TOKEN}');">다른 공고.pdf</a>
<footer>접수 마감 2026-12-10</footer>"""


def response(body, status=200, headers=None):
    result = Mock(status_code=status, headers=headers or {})
    result.iter_content.return_value = [body]
    return result


@pytest.mark.parametrize('date_text', ['2024-02-21', 'Wed Feb 21 10:47:39 KST 2024'])
def test_hrd_list_uses_date_cell_not_title_or_board_number(date_text):
    crawler = GenericCrawler('한국산업인력공단', dict(
        crawl_url=URL.split('?')[0], url='https://www.hrdkorea.or.kr', crawl_type='list',
        selectors={'title': 'td:nth-child(2)', 'link': 'a'}))
    html = f'<tr><td>158</td><td><a href="{URL}">2025-01-01 모집 공고</a></td><td>{date_text}</td></tr>'
    crawler._process_item(BeautifulSoup(html, 'html.parser').tr, 0)
    assert str(crawler.results[0]['announced_date'])[:10] == '2024-02-21'


def detail(client, html=HTML):
    client.get.return_value = response(html.encode())
    return agencies.hrd_detail(URL, TITLE, client, announced_date=DAY)


def test_only_selected_public_attachment_is_requested():
    client = Mock()
    page = detail(client)
    assert page['match'] and '접수 방법' in page['text'] and '접수 마감' not in page['text']
    assert len(page['files']) == 1
    attachment, name = page['files'][0]
    assert name == '모집 공고.hwpx' and isinstance(attachment, agencies.HrdAttachment)
    client.get.assert_called_once()
    client.post.assert_not_called()
    data = b'PK\x03\x04test'
    client.post.return_value = response(data)
    assert agencies.hrd_attachment(attachment, client) == data
    client.post.assert_called_once_with(
        'https://www.hrdkorea.or.kr/cms/download/downloadFile2.hrd',
        data={'attachSeq2': TOKEN}, headers={'Referer': URL}, timeout=(4, 9),
        verify=agencies.get_ca_bundle(), allow_redirects=False, stream=True)
    client.post.return_value.close.assert_called_once()


@pytest.mark.parametrize('old,new', [
    ('name="relationSeq"', 'name="other"'), ('value="56234"', 'value="56237"'),
    ('<div class="boardGrid">', '<input type="hidden" name="relationSeq" value="56234"><div class="boardGrid">'),
    (TITLE, '다른 공고'), ('Dec 03', 'Dec 04'), ('Thu Dec 03 09:23:34 KST 2026', ''),
])
def test_wrong_or_missing_identity_never_uses_body_or_attachment(old, new):
    client = Mock()
    page = detail(client, HTML.replace(old, new) + TITLE)
    assert not page['match'] and not page['files'] and not page['text']
    client.post.assert_not_called()


def test_blank_hrd_notice_is_unavailable():
    blank = """<div class="boardGrid"><div class="title_"></div><div class="content"></div>
               <div class="file_"></div><div class="date_"></div></div>
               <input type="hidden" name="relationSeq" value="">"""
    page = detail(Mock(), blank)
    assert not page['match'] and page['unavailable'] == '원문 빈 화면'


@pytest.mark.parametrize('old,new', [
    ('downloadFile2.hrd', 'apply.hrd'), ('"POST"', '"GET"'), ('attachSeq2', 'other'),
    ("goDown('", "other('"), (TOKEN, 'not-a-file'), ('.hwpx', '.exe'),
    ('form.submit();', 'form.reset();'), ('<a href="#"', '<button type="button"'),
])
def test_unknown_download_form_needs_separate_review(old, new):
    client = Mock()
    page = detail(client, HTML.replace(old, new))
    assert page['match'] and not page['files'] and page['file_error'] == '첨부 별도 확인'
    client.post.assert_not_called()


def test_no_attachment_no_download_warning():
    page = detail(Mock(), HTML.replace(f'<a href="#" onclick="goDown(\'{TOKEN}\');">모집 공고.hwpx</a>', ''))
    assert page['match'] and not page['files'] and not page.get('file_error')


@pytest.mark.parametrize('url', [URL + '&k=56237', URL.replace('www.hrdkorea.or.kr', 'example.org'),
                                 URL.replace('/3/1/1', '/3/1/2')])
def test_unverified_hrd_address_makes_no_request(url):
    client = Mock()
    with pytest.raises(OriginError):
        agencies.hrd_detail(url, TITLE, client)
    assert not client.method_calls


@pytest.mark.parametrize('status,headers,size,error', [
    (302, {'Location': URL}, 0, 'HTTP 302'), (429, {}, 0, 'HTTP 429'),
    (200, {'Content-Type': 'text/html; charset=utf-8'}, 15, '별도 확인'),
    (200, {'Content-Length': str((8 << 20) + 1)}, 0, '용량 제한'),
    (200, {}, (8 << 20) + 1, '용량 제한'),
])
def test_download_stops_without_redirect_retry_or_oversize(status, headers, size, error):
    client = Mock()
    file, _ = detail(client)['files'][0]
    client.post.return_value = response(b'x' * size, status, headers)
    with pytest.raises(OriginError, match=error):
        agencies.hrd_attachment(file, client)
    assert client.post.call_count == 1
    client.post.return_value.close.assert_called_once()


def test_download_timeout_does_not_retry_or_echo_attachment_key():
    client = Mock()
    file, _ = detail(client)['files'][0]
    client.post.side_effect = requests.ReadTimeout(TOKEN)
    with pytest.raises(OriginError, match='접속 실패 ReadTimeout') as exc:
        agencies.hrd_attachment(file, client)
    assert client.post.call_count == 1 and TOKEN not in str(exc.value)


@pytest.mark.parametrize('scenario', ['ok', 'wrong_article', 'changed_form', 'rate_limit', 'bad_request'])
def test_audit_verifies_hrd_before_downloading_one_document(monkeypatch, scenario):
    session = MagicMock()
    client = session.__enter__.return_value
    monkeypatch.setattr(audit.requests, 'Session', lambda: session)
    monkeypatch.setattr(audit.time, 'sleep', lambda _: None)
    reader = Mock(return_value=TITLE + '\n신청기간 2026.12.11. ~ 2026.12.23. 18:00')
    monkeypatch.setattr(audit, 'attachment_text', reader)
    html = HTML
    if scenario == 'wrong_article':
        html = html.replace('value="56234"', 'value="56235"')
    if scenario == 'changed_form':
        html = html.replace('downloadFile2.hrd', 'apply.hrd')
    client.get.return_value = response(html.encode(), 400 if scenario == 'bad_request' else 200)
    client.post.return_value = response(b'PK\x03\x04test', 429 if scenario == 'rate_limit' else 200)
    row = dict(id=1, source_site='한국산업인력공단', tender_number='공단-1', title=TITLE,
               status='일반', url=URL, announced_date=DAY, deadline_date=None, extra_data=None)
    result = audit.verify(row)
    assert client.get.call_count == 1 and client.get.call_args.kwargs['allow_redirects'] is False
    assert client.post.call_count == (1 if scenario in ('ok', 'rate_limit') else 0)
    if scenario == 'ok':
        reader.assert_called_once_with(b'PK\x03\x04test')
        assert result['matched'] and result['deadline'] == '2026-12-23 18:00:00'
        assert result['deadline_source'] == '첨부 공고문'
    else:
        reader.assert_not_called()
        assert 'deadline' not in result
        if scenario == 'changed_form':
            assert result['matched'] and result['file_error'] == '첨부 별도 확인'
        elif scenario == 'rate_limit':
            assert result['state'] == 'deferred' and result['reason'] == '첨부 HTTP 429'
        else:
            assert not result['matched']
