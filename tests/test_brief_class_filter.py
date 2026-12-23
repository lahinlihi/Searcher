"""입찰동향의 '공고 분류' 필터는 분류를 거치는 공고에만 적용된다.

2026-12-03 운영: 편집실에 사전규격이 하나도 안 나왔다. DB 에는 그날만 499건이 들어와 있었고,
키워드·금액·마감 조건을 통과한 사전규격도 70건이었다. 설정의 `classes: ["B","A"]` 가
'분류가 없는 공고' 를 전부 제외했기 때문이다. 사전규격과 중소벤처24 지원사업은 status 만으로
구분이 끝나 분류를 돌리지 않으므로(preview 의 classify 대상은 등록공고·일반·재공고·변경공고·접수중),
분류 필터를 적용하면 안 된다.
"""
import sqlite3
from datetime import datetime

import pytest

import tender_brief as tb

NOW = datetime.now().strftime('%Y-%m-%d %H:%M:%S')


def _row(i, status, title='AI 교육 운영 용역'):
    return {'id': i, 'title': f'{title} {i}', 'agency': '기관', 'demand_agency': None,
            'source_site': 's', 'status': status, 'estimated_price': 200_000_000,
            'announced_date': NOW, 'deadline_date': None, 'url': 'u', 'created_at': NOW}


ROWS = [
    _row(1, '사전규격'),            # 분류 없음
    _row(2, '창업지원'),            # 분류 없음 (중소벤처24)
    _row(3, '등록공고'),            # 분류 B
    _row(4, '등록공고'),            # 분류 C — 필터로 제외
    _row(5, '등록공고'),            # 분류 없음 — 분류가 필요한 구분이므로 지금처럼 제외
]
CLASSES = {3: 'B', 4: 'C'}


@pytest.fixture
def conn(monkeypatch):
    c = sqlite3.connect(':memory:')
    c.row_factory = sqlite3.Row
    tb.ensure_schema(c)
    c.execute('CREATE TABLE tenders (id INTEGER PRIMARY KEY, created_at TEXT)')
    for tid, cls in CLASSES.items():
        c.execute('INSERT INTO tender_classes (tender_id, class, hr_related, created_at) VALUES (?,?,0,?)', (tid, cls, NOW))
    monkeypatch.setattr(tb, 'candidates', lambda conn, preset, days=3, limit=1500: ROWS)
    monkeypatch.setattr(tb, 'scoring_config', lambda conn, preset: {'include_keywords': [], 'core_keywords': []})
    monkeypatch.setattr(tb, 'score_rows', lambda rows, cfg, use_embedding=True: {})
    yield c
    c.close()


def _ids(result):
    return {s['key']: sorted(it['id'] for it in s['items']) for s in result['sections']}


def test_class_filter_does_not_drop_unclassified_sections(conn):
    preset = {**tb.DEFAULT_PRESET, 'classes': ['B', 'A']}
    out = _ids(tb.preview(conn, preset, days=3))
    assert out['pre'] == [1]            # 사전규격은 분류와 무관하게 남는다
    assert out['support'] == [2]        # 중소벤처24 지원사업도 마찬가지
    assert out['normal'] == [3]         # 분류가 필요한 구분은 B/A 만


def test_class_filter_counts_only_classified_drops(conn):
    preset = {**tb.DEFAULT_PRESET, 'classes': ['B', 'A']}
    assert tb.preview(conn, preset, days=3)['dropped']['분류제외'] == 2     # 4(C), 5(분류 없음)


def test_no_class_filter_keeps_everything(conn):
    out = _ids(tb.preview(conn, {**tb.DEFAULT_PRESET, 'classes': []}, days=3))
    assert out == {'pre': [1], 'normal': [3, 4, 5], 'support': [2]}
