"""실패한 기관 원문에서 가져온 최소 사례. 실제 사이트에 접속하지 않는다."""
import json
import sqlite3

import pytest

import notice_audit as audit
import notice_origin as origin
from crawlers.generic_crawler import GenericCrawler


BUSAN = 'https://www.busan.go.kr/nbgosi/view?sno=80754&gosiGbn=A&curPage=1'


def article(n=1):
    return dict(id=n, source_site='부산광역시', title='상수관로 이설공사(1공구)', tender_number=f'A{n}',
                url=BUSAN, announced_date='2026-12-14', deadline_date=None, extra_data=None, status='일반')


def test_busan_reads_the_same_way_as_the_list_and_checks_actual_heading(monkeypatch):
    found = []
    name = article()['title']
    expected = GenericCrawler('부산광역시', {'url': 'https://www.busan.go.kr'}).session.headers
    def read(url, client, **kw):
        found.append(url)
        assert client.headers == expected
        return (f'<div class="boardView"><h4 class="form-data-subject">{name}</h4>'
                f'<p>접수마감 2026.12.18. 16:00</p></div>').encode(), url
    monkeypatch.setattr(audit, 'read_public', read)
    assert audit.verify(article())['deadline'] == '2026-12-18 16:00:00'
    assert found == [BUSAN]
    body = f'<p>{name}</p><div class="boardView"><h4 class="form-data-subject">상수관로 이설공사(2공구)</h4></div>'
    assert not origin.inspect_html(name, BUSAN, body)['match']
    assert not origin.inspect_html(name, BUSAN + '&sno=80755', body)['match']


def test_reject_web_error_instead_of_reporting_broken_file(monkeypatch):
    page = dict(match=True, text='공고', files=[('https://www.busan.go.kr/nbgosi/download?seq=0', '공고문.pdf')])
    monkeypatch.setattr(audit.time, 'sleep', lambda *_: None)
    monkeypatch.setattr(audit, 'read_public', lambda *a, **k: b'<!doctype html><html><body>Invalid request</body></html>')
    result = audit.assess_page(article(), page, None)
    assert result['file_error'] == '첨부 대신 기관 안내 화면 수신'
    assert 'deadline' not in result


def test_busan_number_conflict_is_visible_even_when_project_and_dates_match():
    row = dict(article(), title='2027년 기장소방서 현업부서 청사 청소 용역')
    text = row['title'] + '\n고시공고번호\n2026-3601\n부서명\n부산광역시 기장소방서 소방행정과\n접수마감 2026.12.18. 10:00'
    page = dict(match=True, text=text)
    doc = '기장소방서 공고 제2026-3518호\n' + row['title'] + '\n접수마감 2026.12.18. 10:00'
    result = audit.assess(row, page, doc, '공고문.pdf')
    assert result['file_error'] == '본문과 첨부의 공고번호 불일치'
    assert 'deadline' not in result
    assert audit.assess(row, page, doc.replace('3518', '003601'))['deadline'] == '2026-12-18 10:00:00'
    assert audit.assess(row, page, row['title'] + '\n관련 근거 ' + doc)['deadline'] == '2026-12-18 10:00:00'


def test_specific_board_can_limit_reading_to_an_identified_table(monkeypatch):
    url = 'https://www.gbtp.or.kr/user/boardDetail.do?bbsId=BBSMSTR_000000000021&nttNo=11781'
    class Response:
        status_code = 200
        headers = {'Content-Length': '8000000'}
        def iter_content(self, chunk):
            yield b'board'
            yield b' data:image/bmp;base64,Qk' + b'A' * 70
            pytest.fail('완전한 표가 끝났는데 이미지까지 계속 다운로드함')
        def close(self):
            pass
    class Client:
        def get(self, *args, **kwargs):
            return Response()
    def reader(data):
        return b'board' if b'bmp;base64,Qk' in data else None
    assert origin.read_public(url, Client(), prefix_reader=reader) == b'board'
    for path, callback in [(BUSAN, reader), (url, None)]:
        with pytest.raises(origin.OriginError, match='용량 제한'):
            origin.read_public(path, Client(), prefix_reader=callback)
    seen = []
    def blocks(self, chunk):
        for _ in range(25):
            yield b'data:image/bmp;base64,Qk'.ljust(65536)
    monkeypatch.setattr(Response, 'iter_content', blocks)
    with pytest.raises(origin.OriginError, match='용량 제한'):
        origin.read_public(url, Client(), prefix_reader=lambda data:seen.append(len(data)))
    assert seen == [65536]
    seen.clear()
    def split(self, chunk):
        yield b'data:image/bmp;base64,Qk'
        yield b'A'*70
    monkeypatch.setattr(Response, 'iter_content', split)
    with pytest.raises(origin.OriginError, match='용량 제한'):
        origin.read_public(url, Client(), prefix_reader=lambda data:seen.append(len(data)))
    assert seen == [len(b'data:image/bmp;base64,Qk') + 70]


@pytest.mark.parametrize('reverse', [True, False])
def test_title_link_is_not_a_deadline_copy_and_expires_if_either_side_changes(reverse):
    db = sqlite3.connect(':memory:')
    db.row_factory = sqlite3.Row
    db.execute('CREATE TABLE tenders (id INTEGER PRIMARY KEY, source_site, title, tender_number, url, '
               'announced_date, deadline_date, extra_data, status)')
    audit.ensure_schema(db)
    old = article()
    new = dict(article(2), title='<장소변경> 사업설명회', url=BUSAN.replace('80754','80755'))
    for row in [old, new]:
        db.execute('INSERT INTO tenders VALUES (:id,:source_site,:title,:tender_number,:url,:announced_date,'
                   ':deadline_date,:extra_data,:status)', row)
    result = dict(audit.assess(old, None, error='현재 목록 미노출'), state='unavailable',
                  followup_id=2, followup_title=new['title'])
    rows = [(new, audit.assess(new, dict(match=True, text='접수마감 2026.12.18. 16:00'))), (old, result)]
    audit.store(db, rows[::-1] if reverse else rows)
    assert audit.followup_notice(db, 1)['title'] == new['title']
    assert audit._load(db, 1) == old
    assert db.execute('SELECT matched FROM notice_checks WHERE tender_id=1').fetchone()[0] == 0
    for sql in ["UPDATE tenders SET title='다른 글' WHERE id=1", "UPDATE tenders SET source_site='서울' WHERE id=2",
                "DELETE FROM tenders WHERE id=2", "UPDATE notice_checks SET matched=1 WHERE tender_id=1"]:
        db.execute(sql)
        assert not audit.followup_notice(db, 1)
        db.rollback()
    audit.store(db, [(old, dict(result, followup_id=3, checked_at='2099-01-01 00:00:00'))])
    assert not audit.followup_notice(db, 1)
    db.close()


@pytest.mark.parametrize('official, scanned, expected', [
    ('2026.12.18. 16:00', '2026.12.18. 16:00', '2026-12-18 16:00:00'),
    ('2026.12.18. 16:00', '2026.12.18. 17:00', None),
    ('', '2026.12.18. 16:00', None),
    ('2026.12.18. 16:00', '2027.12.18. 16:00', None),
])
def test_scanned_pdf_requires_a_separate_exact_deadline_and_number(monkeypatch, official, scanned, expected):
    row = dict(article(), extra_data='{"notice_number":"전의면 공고 제2026-41호"}')
    body = '공고번호\n전의면 공고 제2026-41호\n접수마감 ' + official
    page = dict(match=True, text=body, files=[(BUSAN, '공고문.pdf')])
    monkeypatch.setattr(audit.time, 'sleep', lambda *_: None)
    monkeypatch.setattr(audit, 'read_public', lambda *a, **kw: b'%PDF-1.4\nscan\n%%EOF')
    monkeypatch.setattr(audit, 'attachment_text', lambda *_: '')
    for n in ('41','42'):
        def scan(_):
            return '전의면 공고 제2026-' + n + '호\n접수마감 ' + scanned + '\n기초금액 5,000만원'
        monkeypatch.setattr(audit, 'scanned_text', scan)
        result = audit.assess_page(row, page, None)
        assert 'budget' not in result
        if n == '41' and expected:
            assert result['deadline'] == expected and result['deadline_source'] == '본문'
            assert not result['file_error']
        else:
            assert 'deadline' not in result and '스캔' in result['file_error']


def test_a_result_announcement_is_not_reopened_by_words_in_the_old_project_name():
    assert audit._ineligible(dict(article(),title='기초이음 지원사업 추가 모집 선정 결과 공고'))
    assert audit._ineligible(dict(article(),title='기초이음 지원사업 3차 선정 변경 결과 공고'))
    assert not audit._ineligible(dict(article(),title='지원사업 선정 결과 공고 및 추가 모집'))


def test_scan_conflict_survives_unavailable_alternative_and_recheck(monkeypatch):
    row = dict(article(), extra_data='{"notice_number":"전의면 공고 제2026-41호"}')
    page = dict(match=True, text='공고번호\n전의면 공고 제2026-41호\n접수마감 2026.12.18. 16:00',
                files=[(BUSAN, '공고문.pdf'), (BUSAN+'a', '공고문.hwp')])
    monkeypatch.setattr(audit.time, 'sleep', lambda *_: None)
    monkeypatch.setattr(audit, 'attachment_text', lambda *a: '')
    monkeypatch.setattr(audit, 'scanned_text', lambda *a: '전의면 공고 제2026-41호\n접수마감 2026.12.18. 17:00')
    def read(url, *args):
        if url == BUSAN:
            return b'%PDF-1.4\n%%EOF'
        raise origin.OriginError('HTTP 429')
    monkeypatch.setattr(audit, 'read_public', read)
    result = audit.assess_page(row, page, None)
    assert result['state'] == 'deferred' and result['reason'] == '첨부 HTTP 429' and 'deadline' not in result
    page['files'].pop()
    page['text'] += '\n접수마감 2026.12.19. 16:00'
    assert audit.assess_page(row, page, None)['reason'] == '복수 일정 또는 조건부 접수'


def test_qualification_subheading_is_not_a_requirement():
    assert 'eligibility' not in audit.review_evidence('참가자격\n1) 수행기관 자격\n기타 사항')[0]


def test_scan_supplements_neither_existing_deadline_nor_amount():
    row = dict(article(), extra_data='{"notice_number":"전의면 공고 제2026-41호"}',
               deadline_date='2026-12-18 16:00:00')
    page = dict(match=True, text='공고번호\n전의면 공고 제2026-41호\n접수마감 2026.12.18. 16:00')
    result = audit._check_scan(row, page, '전의면 공고 제2026-41호\n접수마감 2026.12.18. 16:00')
    assert not result['file_error'] and 'deadline' not in result


@pytest.mark.parametrize('official, prior_only, discard', [
    ('2026.12.19. 16:00', False, True), ('2026.12.18. 17:00', False, True),
    ('2026.12.18. 16:00', False, False), ('2026.12.18.', False, False),
    ('2026.12.18. 17:00', True, False)])
def test_recheck_scanned_document_retires_only_disproved_auto_date(official, prior_only, discard):
    prior = '2026-12-18 16:00:00'
    proof = dict(deadline=prior, date_only=prior_only)
    row = dict(article(), extra_data=json.dumps(dict(notice_verification=proof)), deadline_date=prior)
    page = dict(match=True, text='전의면 공고 제2026-41호\n접수마감 ' + official)
    scan = '전의면 공고 제2026-41호\n접수마감 2026.12.20. 17:00'
    assert bool(audit._check_scan(row, page, scan).get('invalidate_schedule')) == discard
    assert not audit._check_scan(dict(row, extra_data=None), page, scan).get('invalidate_schedule')
