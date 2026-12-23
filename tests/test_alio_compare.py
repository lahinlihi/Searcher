"""ALIO 대조는 공개 목록 파일과 격리된 SQLite 표본만 사용한다."""
import json
import sqlite3
from contextlib import closing

import pytest

from tools import alio_compare


def sample(*entries):
    return json.dumps({'status': 'success', 'data': {'result': [
        {'seq': i, 'pname': name, 'rtitle': title, 'bdate': '2026.12.11', 'bidInfoEndDt': end}
        for i, (name, title, end) in enumerate(entries, 1)
    ]}}).encode()


def test_matches_require_agency_title_and_deadline_and_ignore_pre_specs(tmp_path):
    path = tmp_path / '대조 #1.db'
    with closing(sqlite3.connect(path)) as conn:
        conn.execute('CREATE TABLE tenders (agency, demand_agency, title, deadline_date, '
                     'status, source_site, tender_number)')
        conn.executemany('INSERT INTO tenders VALUES (?, ?, ?, ?, ?, ?, ?)', [
            ('한전KDN(주)', None, 'ERP   유지', '2026-12-21 10:00', '재공고', '용역', 'A'),
            ('조달청', '한국전력공사', '전기 공사', '2026-12-21', '일반', '공사', 'B'),
            ('한국철도공사', None, '장비 구매', '2026-12-21', '일반', '물품', 'C'),
            ('한국도로공사', None, '대행', '2026-12-21', '사전규격', '용역', 'D'),
            ('한국도로공사', None, '정비', '2026-12-21', '일반', '나라장터 사전규격 (용역)', 'E'),
            ('한국전력공사 서울본부', None, '검사', '2026-12-21', '일반', '용역', 'F'),
            ('한국도로공사', None, '장비 구매', '2026-12-21', '일반', '알리오 공공기관 입찰공고', 'ALIO-8'),
        ])
        conn.commit()
    original = path.read_bytes()
    data = sample(
        ('한전KDN', 'ERP 유지', '2026.12.21'),
        ('한국전력공사', '전기공사', '20261221'),
        ('한국철도공사', '장비 구매', '2026.12.24'),
        ('한국철도공사', '장비 구매', None),
        ('한국전력공사', '검사', '2026.12.21'),
        ('한국도로공사', '대행', '2026.12.21'),
        ('한국도로공사', '정비', '2026.12.21'),
        ('한국도로공사', '장비 구매', '2026.12.21'),
    )
    rows = alio_compare.compare(data, path)
    assert [r['result'] for r in rows] == [
        '일치', '일치', '후보', '후보', '후보', '신규 가능', '신규 가능', '신규 가능']
    assert rows[1]['url'] == 'https://www.alio.go.kr/occasional/bidDtl.do?seq=2'
    assert rows[2]['matches'] == [('C', '2026-12-21')]
    assert path.read_bytes() == original


def test_official_korean_csv_keeps_quoted_comma_without_fake_detail_link():
    data = '제목,기관명,입찰종료일,등록일\n"점검, 수리",한국철도공사, ,2026.12.11\n'.encode('cp949')
    rows = alio_compare.parse_sample(data)
    assert len(rows) == 1 and rows[0]['title'] == '점검, 수리'
    assert not rows[0]['url'] and not rows[0]['deadline']


@pytest.mark.parametrize('data', [
    b'{"status":"error"}', b'<html>403</html>', sample((' ', '제목', '2026.12.21')),
])
def test_invalid_input_does_not_report_zero_matches(data):
    with pytest.raises(ValueError):
        alio_compare.parse_sample(data)


def test_missing_db_is_never_created(tmp_path):
    path = tmp_path / 'absent.db'
    with pytest.raises(sqlite3.OperationalError):
        alio_compare.compare(sample(('한전KDN', '인력지원', None)), path)
    assert not path.exists()
