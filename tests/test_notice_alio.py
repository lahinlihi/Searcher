"""알리오 상세 공개 응답을 축약해 운영 사이트 재호출 없이 대조한다."""
from datetime import datetime
import json

import pytest

from notice_alio import alio_detail
from notice_documents import extract_evidence
from notice_origin import OriginError

_URL = 'https://www.alio.go.kr/occasional/bidDtl.do?seq=3607179'
_TITLE = '2027년 IBK TNFD 보고서 발간 컨설팅'


def _sample(**values):
    row = dict(seq='3607179', rtitle=_TITLE, bidType='1', bidInfoEndDt=' ',
               bdate='2026.12.10', content='')
    row.update(values)
    return dict(status='success', data={'bidDtl': row, 'fileList': [
        {'fileNm': '입찰공고문.hwp', 'fileNo': 'https://www.g2b.go.kr/outside.hwp'},
    ]})


def _page(monkeypatch, response, *, title=_TITLE):
    calls = []

    def read(url, client):
        calls.append((url, client))
        if isinstance(response, Exception):
            raise response
        return response if isinstance(response, bytes) else json.dumps(response).encode()

    monkeypatch.setattr('notice_alio.read_public', read)
    session = object()
    try:
        return alio_detail(_URL, title, session)
    finally:
        assert calls == [('https://www.alio.go.kr/occasional/findBidDtl.json?seq=3607179', session)]


def test_alio_empty_end_and_external_files_require_no_guess_or_query(monkeypatch):
    page = _page(monkeypatch, _sample())
    assert page == {'match': True, 'text': '', 'files': []}


@pytest.mark.parametrize('value,expected,date_only', [
    ('2026.12.24', datetime(2026, 12, 24, 23, 59, 59), True),
    ('2026.12.30 11:00', datetime(2026, 12, 30, 11), False),
    ('2026-12-30 15:30:05', datetime(2026, 12, 30, 15, 30, 5), False),
])
def test_alio_only_official_end_date_is_used(monkeypatch, value, expected, date_only):
    page = _page(monkeypatch, _sample(bidInfoEndDt=value, content='제출기한 2027-09-30'))
    info = extract_evidence(page['text'])
    assert info['deadline'] == expected
    assert info['date_only'] == date_only
    assert '입찰종료일' in info['deadline_evidence']


@pytest.mark.parametrize('bad', [None, '2026.12.27 예정', '2026-12-25~2027-01-03',
                                 '2026-12-25 25:00', '2026-13-31', '2026.12.27\n신청마감 2027-01-01'])
def test_unconfirmed_end_dates_do_not_leak_bad_fields(monkeypatch, bad):
    page = _page(monkeypatch, _sample(bidInfoEndDt=bad))
    assert not extract_evidence(page['text'])


@pytest.mark.parametrize('field', [{'seq': '3607180'}, {'rtitle': _TITLE + ' [취소]'}])
def test_identity_mismatch_rejects_text_and_files(monkeypatch, field):
    response = _sample(**field, bidInfoEndDt='2026.12.24', bidType='2')
    response['data']['fileList'] = [{'fileNo': 15, 'fileNm': '공고문.hwp'}]
    assert _page(monkeypatch, response) == {'match': False, 'text': '', 'files': []}


@pytest.mark.parametrize('bid_type', [0, '2'])
def test_official_file_numbers_only_and_notice_first(monkeypatch, bid_type):
    response = _sample(bidType=bid_type)
    response['data']['fileList'].extend([
        {'fileNo': '13', 'fileNm': '입찰참가신청서.hwp'},
        {'fileNo': '14', 'fileNm': '사업안내.exe'},
        {'fileNo': 15, 'fileNm': '공고문.hwpx'},
        {'fileNo': 15, 'fileNm': '공고문.hwpx'},
        {'fileNo': '17&u=x', 'fileNm': '공고문.pdf'},
        {'fileNo': '18', 'fileNm': '../공고문.pdf'},
    ])
    assert _page(monkeypatch, response)['files'] == [
        ('https://www.alio.go.kr/download/download.json?fileNo=15', '공고문.hwpx'),
        ('https://www.alio.go.kr/download/download.json?fileNo=13', '입찰참가신청서.hwp'),
    ]


@pytest.mark.parametrize('url', [_URL + '&seq=3', _URL + '#123', _URL.replace('https:', 'http:'),
                                 _URL.replace('www.alio.go.kr', 'www.alio.go.kr.invalid')])
def test_invalid_detail_addresses_fail_before_request(url):
    with pytest.raises(OriginError):
        alio_detail(url, _TITLE, None)


@pytest.mark.parametrize('bad', [b'not json', {}, [], {'status': 'error'}, {'status': 'success', 'data': None}])
def test_error_or_malformed_payload(monkeypatch, bad):
    with pytest.raises(OriginError):
        _page(monkeypatch, bad)


def test_access_limit_is_propagated_without_retry(monkeypatch):
    with pytest.raises(OriginError, match='HTTP 429'):
        _page(monkeypatch, OriginError('HTTP 429'))



_REF = ('R26BK01894121', '000')
_BID = 'https://www.g2b.go.kr/link/PNPE027_01/single/?bidPbancNo=R26BK01894121&bidPbancOrd=000'


def test_official_reference_is_data_only(monkeypatch):
    assert _page(monkeypatch, _sample(refrUrl=_BID))['g2b_ref'] == _REF
    for url in (_BID + '&bidPbancOrd=001', _BID.replace('g2b.go.kr', 'g2b.go.kr.invalid'),
                _BID.replace('R26BK', 'R26BD'), _BID[:-1]):
        assert 'g2b_ref' not in _page(monkeypatch, _sample(refrUrl=url))
    assert 'g2b_ref' not in _page(monkeypatch, _sample(refrUrl=_BID, bidType='0'))


@pytest.fixture
def cross_check():
    import sqlite3

    conn = sqlite3.connect(':memory:')
    conn.row_factory = sqlite3.Row
    conn.execute("""CREATE TABLE tenders(
        id INTEGER,source_site TEXT,tender_number TEXT,title TEXT,agency TEXT,demand_agency TEXT,
        status TEXT,url TEXT,announced_date TEXT,deadline_date TEXT,opening_date TEXT,extra_data TEXT)""")
    conn.executemany('INSERT INTO tenders VALUES(?,?,?,?,?,?,?,?,?,?,?,?)', [
        (204384, '알리오 공공기관 입찰공고', 'ALIO-3607179', _TITLE, '중소기업은행', None, '일반',
         _URL, '2026-12-10', None, None, None),
        (200683, '나라장터 API (용역)', _REF[0], _TITLE, '중소기업은행', None, '등록공고',
         _BID, '2026-12-10 09:55:00', '2026-12-21 16:00:00', '2026-12-21 17:00:00', '{}'),
    ])
    row = conn.execute('SELECT * FROM tenders WHERE id=204384').fetchone()
    result = {'matched': True, 'state': 'empty', 'reason': '상세 본문 또는 제출 일정 확인 필요', 'g2b_ref': _REF}
    yield conn, row, result
    conn.close()


def test_exact_source_number_with_official_end_proof(cross_check):
    from notice_alio import with_alio_deadline
    db, row, review = cross_check
    before = db.total_changes
    data = with_alio_deadline(db, row, review)
    assert data['state'] == 'ok' and data['reason'] == ''
    assert data['deadline'] == '2026-12-21 16:00:00' and not data['date_only']
    assert data['deadline_source'] == '나라장터 대조'
    assert data['deadline_evidence'] == '동일 입찰번호 R26BK01894121 차수 000 · 입찰서 제출 마감 2026-12-21 16:00:00'
    assert 'deadline' not in review and db.total_changes == before


@pytest.mark.parametrize('field,value', [
    ('source_site', '나라장터 사전규격 (용역)'), ('status', '취소공고'), ('title', _TITLE + ' 2차'),
    ('agency', '다른 은행'), ('announced_date', '2026-12-11'), ('tender_number', _REF[0] + '-001'),
    ('url', _BID[:-1] + '1'), ('extra_data', '{"bidNtceOrd": "001"}'),
    ('extra_data', '{"notice_verification":{"deadline":"2026-12-21 16:00:00"}}'),
    ('extra_data', '{"bidClseDt":"2026-12-21 12:00:00"}'),
    ('extra_data', '{"ntceKindNm":"취소공고"}'),
    ('opening_date', '2026-12-20 16:00:00'),
    ('deadline_date', '2026-12-01 16:00:00'), ('deadline_date', '2026-12-21'),
])
def test_g2b_inconsistent_or_indirect_source_is_rejected(cross_check, field, value):
    from notice_alio import with_alio_deadline
    db, row, review = cross_check
    db.execute(f'UPDATE tenders SET {field}=? WHERE id=200683', (value,))
    assert 'deadline' not in with_alio_deadline(db, row, review)


def test_legacy_opening_time_fallback_requires_original_api_field(cross_check):
    from notice_alio import with_alio_deadline
    db, row, review = cross_check
    db.execute('UPDATE tenders SET opening_date=deadline_date WHERE id=200683')
    check = with_alio_deadline(db, row, review)
    assert 'deadline' not in check and '개찰' in check['reason']
    db.execute('UPDATE tenders SET extra_data=? WHERE id=200683', ('{"bidClseDt":"2026-12-21 16:00:00"}',))
    assert with_alio_deadline(db, row, review)['deadline'] == '2026-12-21 16:00:00'


@pytest.mark.parametrize('status', ['취소공고', '변경공고'])
def test_later_revision_blocks_old_version(cross_check, status):
    from notice_alio import with_alio_deadline
    db, row, review = cross_check
    db.execute("""INSERT INTO tenders(tender_number,source_site,status,url)
                  VALUES(?, '나라장터 API (용역)', ?, ?)""", (_REF[0] + '-001', status, _BID[:-1] + '1'))
    assert 'deadline' not in with_alio_deadline(db, row, review)


def test_existing_end_or_unverified_page_must_be_preserved(cross_check):
    from notice_alio import with_alio_deadline
    db, row, review = cross_check
    for changes in ({'matched': False}, {'reason':'복수 일정 또는 조건부 접수'},
                    {'g2b_ref':[_REF[0], '001']}, {'state':'failed'}, {'deadline':'2026-12-18 16:00:00'}):
        value = {**review, **changes}
        assert with_alio_deadline(db, row, value).get('deadline') == value.get('deadline')



_POWER_TITLE = '[E012608684]2026년 대전세종충남본부 산업안전관리 업무 위탁용역'


def _power(**fields):
    row = dict(rtitle=_POWER_TITLE, boardNo=3607179, pname='한국전력공사', bidType='0')
    row.update(fields)
    response = _sample(**row)
    response['data']['fileList'] = [{'fileNo': 3094031, 'fileNm': '3. 대전세종충남본부 산업안전관리 업무 위탁용역.pdf'}]
    return response


def test_kepco_list_change_badge_preserves_complete_title_and_bid_number(monkeypatch):
    result = _page(monkeypatch, _power(), title='(수정) ' + _POWER_TITLE)
    assert result['match'] and result['text'] == ''
    assert result['files'] == [('https://www.alio.go.kr/download/download.json?fileNo=3094031',
                                '3. 대전세종충남본부 산업안전관리 업무 위탁용역.pdf')]


@pytest.mark.parametrize('fields', [
    {'pname': '다른 기관'}, {'boardNo': 3607180}, {'boardNo': None}, {'seq': '3607180'},
    {'bidType': '1'}, {'rtitle': _POWER_TITLE.replace('8684', '8685')},
    {'rtitle': _POWER_TITLE.replace('업무', '업-무')}, {'rtitle': _POWER_TITLE + ' (취소)'},
    {'rtitle': _POWER_TITLE.replace('[E012608684]', '')},
])
def test_change_marker_never_excuses_another_disclosure(monkeypatch, fields):
    page = _page(monkeypatch, _power(**fields), title='(수정) ' + _POWER_TITLE)
    assert page == {'match': False, 'text': '', 'files': []}


def test_same_title_different_board_number_is_not_the_same_bid(monkeypatch):
    assert not _page(monkeypatch, _sample(boardNo=3607180))['match']


def test_cancellation_image_blocks_automatic_deadline(monkeypatch):
    title = '[E012608679]154kV 동세종S/S 전력통신설비 시설공사'
    response = _power(rtitle=title, bidInfoEndDt='2026.12.24')
    response['data']['fileList'] = [{'fileNo': 3093958, 'fileNm': '취소공고.png'}]
    page = _page(monkeypatch, response, title='(수정) ' + title)
    assert page == {'match': True, 'text': '', 'files': [], 'cancellation_hint': '취소공고.png'}



def _supplemented_row(db, row, review, *, source='나라장터 대조', actual=None):
    from notice_alio import with_alio_deadline
    first = with_alio_deadline(db, row, review)
    assert first['deadline_source'] == '나라장터 대조'
    proof = {k: first[k] for k in ('deadline', 'deadline_evidence', 'date_only')}
    proof['deadline_source'] = source
    data = json.dumps({'notice_verification': proof})
    db.execute('UPDATE tenders SET deadline_date=?,extra_data=? WHERE id=?',
               (actual or first['deadline'] + '.000000', data, row['id']))
    return db.execute('SELECT * FROM tenders WHERE id=?', (row['id'],)).fetchone()


@pytest.mark.parametrize('status,new_ref', [('취소공고', '000'), ('변경공고', '000'), ('취소공고', '001')])
def test_later_revision_invalidates_only_own_previous_verification(cross_check, status, new_ref):
    from notice_alio import with_alio_deadline
    db, row, review = cross_check
    saved = _supplemented_row(db, row, review)
    db.execute("""INSERT INTO tenders(tender_number,source_site,status,url)
                  VALUES(?, '나라장터 API (용역)', ?, ?)""", (_REF[0] + '-001', status, _BID[:-1] + '1'))
    before = db.total_changes
    latest = dict(review, g2b_ref=[_REF[0], new_ref])
    result = with_alio_deadline(db, saved, latest)
    assert result.get('invalidate_alio') is True and 'deadline' not in result
    assert '나라장터' in result['reason'] and result['state'] == 'empty'
    assert db.total_changes == before and 'invalidate_alio' not in latest


@pytest.mark.parametrize('field,value', [
    ('status', '취소공고'), ('status', '취소'), ('extra_data', '{"ntceKindNm": "취소공고"}'),
])
def test_withdrawn_original_invalidates_its_own_deadline(cross_check, field, value):
    from notice_alio import with_alio_deadline
    db, row, review = cross_check
    saved = _supplemented_row(db, row, review)
    db.execute(f'UPDATE tenders SET {field}=? WHERE id=200683', (value,))
    result = with_alio_deadline(db, saved, review)
    assert result.get('invalidate_alio') is True and '취소' in result['reason']


def test_same_order_rechecks_confirmed_change_and_absence_is_not_cancellation(cross_check):
    from notice_alio import with_alio_deadline
    db, row, review = cross_check
    saved = _supplemented_row(db, row, review)
    db.execute("UPDATE tenders SET deadline_date='2026-12-21 15:30:00' WHERE id=200683")
    result = with_alio_deadline(db, saved, review)
    assert result['deadline'] == '2026-12-21 15:30:00'
    assert result.get('invalidate_alio') is None
    db.execute('DELETE FROM tenders WHERE id=200683')
    assert with_alio_deadline(db, saved, review) == review


@pytest.mark.parametrize('source,actual', [
    ('본문', None), ('첨부 공고문', None), ('나라장터 대조', '2026-12-21 15:40:00'),
])
def test_review_does_not_touch_original_or_manually_updated_deadlines(cross_check, source, actual):
    from notice_alio import with_alio_deadline
    db, row, review = cross_check
    saved = _supplemented_row(db, row, review, source=source, actual=actual)
    db.execute("UPDATE tenders SET status='취소공고' WHERE id=200683")
    assert with_alio_deadline(db, saved, review) == review


def test_unverified_detail_never_invalidates_prior_deadline(cross_check):
    from notice_alio import with_alio_deadline
    db, row, review = cross_check
    saved = _supplemented_row(db, row, review)
    db.execute("UPDATE tenders SET status='취소공고' WHERE id=200683")
    offline = dict(review, state='failed', matched=False)
    assert with_alio_deadline(db, saved, offline) == offline



@pytest.mark.parametrize('event', ['취소공고', '변경공고', '취소공고.png'])
def test_recheck_clears_materialized_deadline_and_summary(cross_check, event):
    import notice_audit as audit
    db, row, _ = cross_check
    audit.ensure_schema(db)
    page = {'match': True, 'text': '', 'files': [], 'g2b_ref': _REF}
    first = audit.assess(row, page)
    first['checked_at'] = '2026-12-14 10:00:00'
    audit.store(db, [(row, first)])
    assert audit.summary(db)['deadlines'] == 1
    saved = db.execute('SELECT * FROM tenders WHERE id=?', (row['id'],)).fetchone()
    if event.endswith('.png'):
        page = {'match': True, 'text': '', 'files': [], 'cancellation_hint': event}
    else:
        db.execute("""INSERT INTO tenders(id,tender_number,source_site,status,url,title)
                      VALUES(123,?, '나라장터 API (용역)', ?, ?, ?)""",
                   (_REF[0] + '-001', event, _BID[:-1] + '1', _TITLE))
        db.commit()
    later = audit.assess(saved, page)
    later['checked_at'] = '2026-12-14 11:00:00'
    audit.store(db, [(saved, later)])
    updated = db.execute('SELECT * FROM tenders WHERE id=?', (row['id'],)).fetchone()
    assert updated['deadline_date'] is None
    assert 'deadline_source' not in (updated['extra_data'] or '')
    assert db.execute('SELECT has_deadline FROM notice_checks WHERE tender_id=?', (row['id'],)).fetchone()[0] == 0
    assert audit.summary(db)['deadlines'] == 0



def test_legacy_bid_revised_in_place_uses_the_official_url_order(cross_check):
    from notice_alio import with_alio_deadline
    db, row, review = cross_check
    saved = _supplemented_row(db, row, review)
    db.execute("UPDATE tenders SET url=?, status='변경공고' WHERE id=200683", (_BID[:-1] + '1',))
    assert with_alio_deadline(db, saved, review).get('invalidate_alio') is True


def test_alio_link_survives_existing_deadline_and_list_refresh(cross_check, monkeypatch):
    from types import SimpleNamespace
    import notice_audit as audit
    db, row, _ = cross_check
    audit.ensure_schema(db)
    deadline = '2026-12-21 23:59:59.000000'
    db.execute('UPDATE tenders SET deadline_date=? WHERE id=?', (deadline, row['id']))
    row = db.execute('SELECT * FROM tenders WHERE id=?', (row['id'],)).fetchone()
    page = _page(monkeypatch, _sample(refrUrl=_BID, bidInfoEndDt='2026.12.21'))
    result = audit.assess(row, page)
    assert result['g2b_ref'] == _REF and 'deadline' not in result
    assert audit.store(db, [(row, result)]) == 1
    updated = dict(db.execute('SELECT * FROM tenders WHERE id=?', (row['id'],)).fetchone())
    assert updated['deadline_date'] == deadline
    assert updated['extra_data'] and json.loads(updated['extra_data'])['notice_verification']['g2b_ref'] == list(_REF)
    assert audit.summary(db)['deadlines'] == 0

    updated['deadline_date'] = datetime.fromisoformat(deadline)
    ex = SimpleNamespace(**updated)
    refresh = dict(extra_data='{"keep": 1}', deadline_date=ex.deadline_date)
    audit.preserve_review(ex, refresh)
    data = json.loads(refresh['extra_data'])
    assert data['keep'] == 1 and data['notice_verification']['g2b_ref'] == list(_REF)
    for field, value in [('title', '새 공고'), ('url', _URL + '9'), ('status', '취소공고'),
                         ('announced_date', '2026-12-11'), ('agency', '다른 기관'),
                         ('source_site', '다른 출처'), ('tender_number', 'ALIO-3607180')]:
        changed = {field: value}
        audit.preserve_review(ex, changed)
        assert 'g2b_ref' not in (changed['extra_data'] or '')


def test_alio_link_updates_preserve_other_proof_and_clear_only_on_matched_absence(cross_check):
    import notice_audit as audit
    db, row, review = cross_check
    saved = _supplemented_row(db, row, review)
    verified = dict(matched=True, state='ok', checked_at='2026-12-15 08:30:00')
    for ref in [_REF, (_REF[0], '001')]:
        audit._save_proof(db, saved, dict(verified, g2b_ref=ref))
        saved = db.execute('SELECT * FROM tenders WHERE id=?', (row['id'],)).fetchone()
        proof = json.loads(saved['extra_data'])['notice_verification']
        assert proof.get('g2b_ref') == list(ref)
        assert proof['deadline_source'] == '나라장터 대조'
        assert saved['deadline_date'] == '2026-12-21 16:00:00.000000'
    before = db.total_changes
    audit._save_proof(db, saved, dict(verified, matched=False))
    audit._save_proof(db, saved, dict(verified, state='retry'))
    audit._save_proof(db, saved, dict(verified, g2b_ref=proof['g2b_ref']))
    assert db.total_changes == before
    audit._save_proof(db, saved, audit.assess(saved, {'match': True, 'text': ''}))
    updated = db.execute('SELECT * FROM tenders WHERE id=?', (row['id'],)).fetchone()
    proof = json.loads(updated['extra_data'])['notice_verification']
    assert 'g2b_ref' not in proof and proof['deadline_source'] == '나라장터 대조'
    assert updated['deadline_date'] == saved['deadline_date']


@pytest.mark.parametrize('changes,review_changes', [
    ({'source_site': '다른 출처'}, {}), ({'tender_number': 'ALIO-3607178'}, {}),
    ({'url': _URL + '&seq=9'}, {}), ({}, {'matched': False}), ({}, {'state': 'failed'}),
    ({}, {'g2b_ref': [_REF[0], 1]}), ({}, {'g2b_ref': [_REF[0], '00']}),
    ({}, {'g2b_ref': ['R26BD01894121', '000']}), ({}, {'g2b_ref': ['잘못된 번호']}),
])
def test_unverified_reference_cannot_create_link(cross_check, changes, review_changes):
    import notice_audit as audit
    db, row, review = cross_check
    before = db.total_changes
    audit._save_proof(db, dict(row, **changes), dict(review, **review_changes))
    assert db.total_changes == before
