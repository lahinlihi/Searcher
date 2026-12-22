"""동일 수집 조건을 날짜와 출처별로 검증한다. 외부 요청은 없다."""
from collections import Counter
from datetime import date, datetime, timedelta
import json

import pytest
from sqlalchemy import event

from database import CrawlLog, db
from market.coverage import comparison


BEGIN, MID, END = date(2026, 12, 4), date(2026, 12, 11), date(2026, 12, 18)
OK = {'name': '기관', 'success': True, 'count': 3}


def _report(sites=('기관',)):
    return comparison(BEGIN, MID, END, END, set(sites))


def _log(day, payload, status='partial'):
    at = datetime(2026, 12, day, 9)
    row = CrawlLog(started_at=at, completed_at=at, status=status,
                   site_results=json.dumps(payload) if isinstance(payload, dict) else payload)
    db.session.add(row)
    db.session.commit()
    return row


def _history(make_tender, name='기관', saved=2):
    make_tender(source_site=name, announced_date=datetime(2026, 12, 2),
                created_at=datetime(2026, 12, saved))


@pytest.mark.parametrize('span', range(1, 91))
def test_equal_weekdays_exclude_today_and_weekends(span):
    start = END - timedelta(days=span - 1)
    result = comparison(start - timedelta(days=span), start, END + timedelta(days=1), END, set())
    prev, now = [[date.fromisoformat(d) for d in result[k]] for k in ('previous_dates', 'dates')]
    assert len(set(now)) == len(now) == len(set(prev)) == len(prev)
    assert all(start - timedelta(days=span) <= d < start for d in prev)
    assert all(start <= d < END and d.weekday() < 5 for d in now)
    assert Counter(d.weekday() for d in prev) == Counter(d.weekday() for d in now)
    assert all(a.weekday() == b.weekday() for a, b in zip(prev, now))
    available = [Counter((start - timedelta(days=offset + 1)).weekday() for offset in range(span)),
                 Counter((start + timedelta(days=offset)).weekday() for offset in range(span - 1))]
    assert len(now) == sum(min(period[d] for period in available) for d in range(5))
    assert result['reason']
    if span == 1:
        assert not now and '요일' in result['reason']
    if span == 7:
        assert len(now) == 4


def test_old_keys_and_later_verified_recovery(make_tender):
    _history(make_tender)
    _history(make_tender, '신규', 14)
    _log(4, {'a': dict(success=True, count=1), 'b': dict(OK, name='신규')})
    _log(16, {'a': dict(OK, success=False, errors=['중복'], expected_count=3)})
    _log(18, {'a': dict(OK, since='2026-12-07', expected_count=3),
              'b': dict(OK, name='신규', since='2026-12-04', range_complete=True)})
    result = _report(('기관', '신규'))
    assert result['sources'] == result['recovered'] == ['기관']
    assert '신규' in result['reasons'] and not result['reason']
    assert result['previous_dates'] == [f'2026-12-{d:02d}' for d in (4, 7, 8, 9, 10)]
    assert result['dates'] == [f'2026-12-{d}' for d in (11, 14, 15, 16, 17)]
    assert not _report(('신규',))['sources']


@pytest.mark.parametrize('bad', [
    dict(success=False), dict(count=0), dict(errors=['불완전']), dict(warning='일부만 확인'),
    dict(expected_count=4), dict(range_complete=False), dict(range_complete='true'),
    dict(since=None), dict(since='오류'), dict(since='2026-12-19'),
    dict(expected_count=None), dict(count=True), dict(success='true')
])
def test_invalid_run_never_fills_a_gap(make_tender, bad):
    _history(make_tender)
    _log(4, {'a': OK})
    record = dict(OK, since='2026-12-07', expected_count=3)
    record.update(bad)
    _log(18, {'a': record})
    result = _report()
    assert not result['sources'] and result['reason'] and '기관' in result['reasons']


def test_missing_malformed_ambiguous_and_unfinished_records(make_tender):
    _history(make_tender)
    assert _report()['reason']
    for payload in ('{', '[]', '{"k":null}', '{"a":{"count":1,"name":[]}}'):
        _log(4, payload)
    _log(4, {'a': dict(success=True, count=2)})
    _log(7, {'a': dict(OK, name='타기관', success=False)})
    _log(17, {'a': dict(OK, since='2026-12-04', range_complete=True)})
    _log(4, {'a': OK}, 'running')
    _log(19, {'a': OK})
    assert not _report()['sources']


def test_cache_invalidation_and_no_repeat_history_scan(make_tender):
    _history(make_tender)
    _log(4, {'a': OK})
    row = _log(17, {'a': dict(OK, since='2026-12-07', range_complete=True)}, 'running')
    assert not _report()['sources']
    row.status = 'completed'
    db.session.commit()
    assert _report()['sources'] == ['기관']
    statements = []
    def record(conn, cursor, sql, *args):
        statements.append(sql.lower())
    event.listen(db.engine, 'before_cursor_execute', record)
    try:
        assert _report()['sources'] == ['기관']
        comparison(BEGIN + timedelta(days=1), MID, END - timedelta(days=1), END, {'기관'})
    finally:
        event.remove(db.engine, 'before_cursor_execute', record)
    assert not any('group by' in q or 'site_results' in q for q in statements)


def test_direct_evidence_is_not_marked_as_recovery(make_tender):
    _history(make_tender)
    for day in (4, 7, 8, 9, 10, 11, 14, 15, 16, 17):
        _log(day, {'a': OK})
    result = _report()
    assert result['sources'] == ['기관'] and result['recovered'] == []


def test_later_range_cannot_replace_a_previous_run_or_prior_storage(make_tender):
    _log(18, {'a': dict(OK, since='2026-12-04', range_complete=True)})
    _history(make_tender)
    assert not _report()['sources']
    _log(4, {'a': OK, 'b': dict(OK, name='신규')})
    _log(17, {'b': dict(OK, name='신규', since='2026-12-04', range_complete=True)})
    make_tender(source_site='신규', announced_date=datetime(2026, 12, 3),
                created_at=datetime(2026, 12, 4, 15))
    assert _report(('기관', '신규'))['sources'] == ['기관']


def test_new_history_and_new_evidence_update_independently(make_tender):
    _log(4, {'a': OK})
    assert not _report()['sources']
    _log(17, {'a': dict(OK, since='2026-12-07', expected_count=3)})
    assert not _report()['sources']
    _history(make_tender)
    assert _report()['sources'] == ['기관']
    assert not _report(('다른 기관',))['sources']
