"""추천·사례·상세검색은 같은 공고 근거만 공유하고 개인별 응답 전체를 보존한다."""
from contextlib import closing
from datetime import datetime, timedelta
import json
from pathlib import Path
import subprocess
import sys

from sqlalchemy import event

import case_store
from database import db, DismissedTender, Tender, TenderReason, TenderView
from deduplication import current_notices, inactive_notices, linked_alio_inactive
import relevance
import scoring
import tender_vectors


def _mirror(make_tender, root, deadline, title='교육 운영 용역'):
    return make_tender(
        title=title, tender_number='ALIO-17', source_site='알리오 공공기관 입찰공고',
        url='https://www.alio.go.kr/occasional/bidDtl.do?seq=17',
        deadline_date=deadline.replace(hour=23, minute=59, second=59, microsecond=0),
        extra_data=json.dumps({'notice_verification': {'g2b_ref': [root, '000']}}))


def test_identical_json_with_and_without_cache(cases_app, client, login, make_user, make_prefs,
                                              make_tender, fake_model, monkeypatch, tmp_path):
    monkeypatch.setattr(relevance, 'SETTINGS_FILE', str(tmp_path / 'settings.json'))
    me, other = make_user(), make_user()
    make_prefs(me, interest=['교육'])
    make_prefs(other, interest=['공공앱'])
    old = datetime.now() - timedelta(days=60)
    for i in range(5):
        example = make_tender(title=f'공공앱 사례 {i}', announced_date=old, deadline_date=old)
        case_store.add_case(me.id, example.id, 'report')
    main = make_tender(title='교육 운영 용역', tender_number='R26BK00000001')
    copy = _mirror(make_tender, main.tender_number, main.deadline_date)
    similar = make_tender(title='공공앱 유지관리 용역')
    viewed = make_tender(title='교육 위탁 용역')
    hidden = make_tender(title='공공앱 개발 용역')
    spec = make_tender(title='교육 전시 운영', status='사전규격', announced_date=old, deadline_date=old)
    excluded = make_tender(title=spec.title)
    make_tender(title='교육 취소 전', tender_number='R26BK00000002')
    make_tender(title='다른 제목', tender_number='R26BK00000002-001',
                status='취소공고', deadline_date=None)
    db.session.add_all([TenderView(user_id=me.id, tender_id=viewed.id),
                        DismissedTender(user_id=me.id, tender_id=spec.id),
                        TenderReason(user_id=me.id, tender_id=spec.id, reason='field'),
                        DismissedTender(user_id=me.id, tender_id=hidden.id)])
    db.session.commit()
    # 최초 계산과 재요청 모두 저장된 float16 벡터를 사용한다.
    with closing(tender_vectors.connect()) as conn:
        tender_vectors.ensure(conn, Tender.query.all(), encoder=fake_model)

    # days_left와 추천 날짜 경계도 비교 대상에 포함한다.
    now, utc = datetime.now(), datetime.utcnow()

    class Clock(datetime):
        now = staticmethod(lambda: now)
        utcnow = staticmethod(lambda: utc)

    for module in ('database', 'routes.tenders', 'routes.cases'):
        monkeypatch.setattr(module + '.datetime', Clock)

    def responses(user):
        login(user)
        bodies = []
        for url in ('/api/dashboard?fresh=1', '/api/cases/similar', '/api/tenders?per_page=100'):
            response = client.get(url)
            assert response.status_code == 200, response.get_data(as_text=True)
            bodies.append(response.data)
        return bodies

    with monkeypatch.context() as uncached:
        uncached.setitem(cases_app.config, 'NOTICE_CACHE_ENABLED', False)
        for fn in (scoring._clean_title_for_scoring, scoring._detect_business_type):
            uncached.setattr(scoring, fn.__name__, fn.__wrapped__)
        baseline = responses(me)
        second_user = responses(other)
    dashboard, cases, search = map(json.loads, baseline)
    assert [r['id'] for r in dashboard['urgent_tenders']] == [main.id]
    assert [r['id'] for r in dashboard['feedback_hidden']] == [excluded.id]
    assert [r['id'] for r in cases['items']] == [similar.id]
    assert search['total'] == 5
    assert next(r for r in search['tenders'] if r['id'] == main.id)['other_sources'][0]['id'] == copy.id
    assert second_user != baseline
    assert responses(me) == baseline
    assert responses(other) == second_user
    assert responses(me) == baseline


def test_cached_negative_is_invalidated_on_commit_and_never_sees_rollback(app, make_tender):
    first = make_tender(tender_number='R26BK00000001')
    assert current_notices([first]) == [first]
    later = make_tender(tender_number='R26BK00000001-001', status='취소공고')
    assert current_notices([first]) == []
    later.status = '사전규격'
    db.session.flush()
    assert current_notices([first]) == [first]
    db.session.rollback()
    assert current_notices([first]) == []
    later.status = '사전규격'
    db.session.commit()
    assert current_notices([first]) == [first]
    later.status = '변경공고'
    db.session.commit()
    assert current_notices([first]) == []
    Tender.query.filter_by(id=later.id).delete()
    db.session.commit()
    assert current_notices([first]) == [first]


def test_overlapping_candidates_only_read_missing_roots(app, make_tender):
    a, b = (make_tender(tender_number=f'R26BK{i:08d}') for i in (1, 2))
    numbers = a.tender_number, b.tender_number  # commit 뒤 만료된 ORM 객체를 미리 읽는다.
    assert current_notices([a]) == [a]
    calls = []

    def record(conn, cursor, sql, params, context, many):
        calls.append(params)

    event.listen(db.engine, 'before_cursor_execute', record)
    try:
        assert current_notices([b, a]) == [b, a]
        assert current_notices([a, b]) == [a, b]
    finally:
        event.remove(db.engine, 'before_cursor_execute', record)
    assert len(calls) == 1 and numbers[1] in calls[0] and numbers[0] not in calls[0]


def test_linked_deadline_is_live_even_on_cache_hits(app, make_tender):
    main = make_tender(tender_number='R26BK00000001', deadline_date=datetime(2027, 1, 4, 10))
    copy = _mirror(make_tender, main.tender_number, main.deadline_date)
    assert current_notices([copy], now=main.deadline_date) == [copy]
    assert current_notices([copy], now=main.deadline_date + timedelta(microseconds=1)) == []
    assert current_notices([copy]) == [copy]


def test_partial_cache_does_not_change_seoul_tie_reason_after_first_batch(app, make_tender):
    # 두 번째 묶음의 나라장터 정정보다 첫 묶음 UNION ALL의 서울시 취소를 먼저 읽는다.
    root = 'R26BK00002001'
    first = make_tender(tender_number=root)
    make_tender(tender_number=root + '-001', status='변경공고')
    make_tender(tender_number='서울-1', source_site='서울특별시 입찰공고', title='용역 (취소공고)',
                url=f'https://www.g2b.go.kr/link/PNPE027_01/single/?bidPbancNo={root}&bidPbancOrd=001')
    batch = [Tender(tender_number=f'R26BK{i:08d}', source_site=first.source_site,
                    status='등록공고') for i in range(2000)]
    assert current_notices([first]) == []
    assert inactive_notices(batch + [first]) == {root: '취소'}
    assert inactive_notices([first]) == {root: '이전 공고'}


def test_alio_range_uses_number_index_and_preserves_legacy_ties(app, make_tender):
    root = 'R26BK00000001'
    end = datetime(2027, 1, 4, 10)
    main = make_tender(tender_number=root, deadline_date=end)
    copy = _mirror(make_tender, root, end)
    with db.engine.begin() as conn:
        conn.exec_driver_sql('CREATE INDEX ix_tenders_site_deadline ON tenders(source_site,deadline_date)')
    plans = []

    def plan(conn, cursor, sql, params, context, many):
        if 'WITH linked' in sql:
            plans.extend(row[3] for row in cursor.execute('EXPLAIN QUERY PLAN ' + sql, params))

    event.listen(db.engine, 'before_cursor_execute', plan)
    try:
        assert not linked_alio_inactive([copy])
    finally:
        event.remove(db.engine, 'before_cursor_execute', plan)
    assert any('tender_number>?' in row for row in plans), plans
    # 원번호와 명시적 000이 같은 차수다. 기존 질의에서 먼저 읽은 행을 보존한다.
    make_tender(tender_number=root + '-000', deadline_date=end - timedelta(hours=1),
                status='취소공고', source_site=main.source_site)
    assert linked_alio_inactive([copy]) == linked_alio_inactive([copy], confirmed={})


def test_title_caches_keep_agency_and_type_weights_separate():
    clean = scoring._clean_title_for_scoring
    clean.cache_clear()
    title = '새봄재단 교육 운영 용역'
    assert clean(title, '새봄재단') == '교육 운영 용역'
    assert clean(title, '다른 기관') == title
    assert clean(title, '새봄재단') == '교육 운영 용역'
    assert clean.cache_info().hits == 1
    row = Tender(title=title, agency='새봄재단')
    assert scoring._score_and_type(row, ['교육'], {'교육운영': 15})[3] == 15
    assert scoring._score_and_type(row, ['교육'], {'교육운영': 45})[3] == 45


def test_benchmark_uses_fixture_without_modifying_it(app, make_tender, make_user, make_prefs, tmp_path):
    user = make_user()
    make_prefs(user, interest=['교육'])
    make_tender(title='교육 위탁 용역')
    path = Path(db.engine.url.database)
    before = path.read_bytes()
    script = Path(__file__).resolve().parents[1] / 'tools' / 'bench_requests.py'
    for flags in ([], ['--no-cache']):
        output = subprocess.check_output(
            [sys.executable, str(script), '--db', str(path), '--user-id', str(user.id),
             '--repeat', '2', *flags], cwd=tmp_path, text=True)
        for url in ('/api/dashboard?fresh=1', '/api/cases/similar', '/api/tenders?per_page=100'):
            assert output.count(url) == 2
    assert path.read_bytes() == before
