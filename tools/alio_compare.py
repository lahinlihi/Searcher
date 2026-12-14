"""알리오 입찰공고 표본과 다른 경로로 저장된 본공고를 읽기 전용으로 비교한다.

    python tools/alio_compare.py sample.json [--db data/tenders.db] [--details]

findBidList.json 응답, 공식 CSV, 또는 표준 입력(-)을 받는다. 외부 요청을 보내지 않는다.
"""
import argparse
import csv
import io
import json
import sqlite3
import sys
from collections import Counter, defaultdict
from contextlib import closing
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from deduplication import normalize_agency, normalize_title  # noqa: E402


def _day(value):
    value = str(value or '').strip()
    if not value or value in ('-', 'null'):
        return ''
    value = value.split()[0].replace('.', '-')
    return datetime.strptime(value, '%Y-%m-%d' if '-' in value else '%Y%m%d').date().isoformat()


def parse_sample(raw):
    try:
        text = raw.decode('utf-8-sig')
    except UnicodeDecodeError:
        text = raw.decode('cp949')
    if text.lstrip().startswith('{'):
        payload = json.loads(text)
        if payload.get('status') != 'success' or not isinstance(payload.get('data'), dict):
            raise ValueError('ALIO 정상 목록 응답이 아닙니다.')
        records = payload['data'].get('result')
        if not isinstance(records, list):
            raise ValueError('목록이 없습니다.')
    else:
        records = csv.DictReader(io.StringIO(text))
    rows = []
    for i, row in enumerate(records, 1):
        if not isinstance(row, dict) or None in row:
            raise ValueError(f'{i}번 행 형식 오류')
        title = row.get('rtitle') or row.get('제목')
        name = row.get('pname') or row.get('기관명')
        published = _day(row.get('bdate') or row.get('등록일'))
        if not all(isinstance(v, str) and v.strip() for v in (name, title, published)):
            raise ValueError(f'{i}번 행의 기관·제목·등록일 누락')
        seq = str(row.get('seq') or '')
        rows.append({
            'agency': name.strip(), 'title': title.strip(), 'published': published,
            'deadline': _day(row.get('bidInfoEndDt') or row.get('입찰종료일')),
            'url': f'https://www.alio.go.kr/occasional/bidDtl.do?seq={seq}' if seq.isdigit() else '',
        })
    if not rows:
        raise ValueError('대조할 표본이 없습니다.')
    return rows


def compare(raw, db):
    rows = parse_sample(raw)
    by_title = {normalize_title(row['title']): [] for row in rows}
    uri = Path(db).resolve().as_uri() + '?mode=ro'
    with closing(sqlite3.connect(uri, uri=True)) as conn:
        conn.execute('PRAGMA query_only=1')
        for title, agency, demand, deadline, number in conn.execute("""
            SELECT title, agency, demand_agency, substr(deadline_date,1,10), tender_number
            FROM tenders WHERE coalesce(status,'') <> '사전규격'
              AND coalesce(source_site,'') NOT LIKE '%사전규격%'
              AND coalesce(tender_number,'') NOT LIKE 'ALIO-%'
        """):
            key = normalize_title(title)
            if key in by_title:
                names = {normalize_agency(agency), normalize_agency(demand)} - {''}
                by_title[key].append((names, deadline, number))

    for row in rows:
        name = normalize_agency(row['agency'])
        exact, possible = [], []
        for names, deadline, number in by_title[normalize_title(row['title'])]:
            if name in names and deadline and deadline == row['deadline']:
                exact.append((number, deadline))
            elif name and any(n.startswith(name) or name.startswith(n) for n in names):
                possible.append((number, deadline))
        row['matches'] = exact or possible
        row['result'] = '일치' if len(exact) == 1 else '후보' if row['matches'] else '신규 가능'
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('sample', help='ALIO 공개 목록 JSON 또는 CSV 파일, 표준 입력은 -')
    parser.add_argument('--db', default=ROOT / 'data/tenders.db')
    parser.add_argument('--details', action='store_true')
    args = parser.parse_args()
    try:
        data = sys.stdin.buffer.read() if args.sample == '-' else Path(args.sample).read_bytes()
        rows = compare(data, args.db)
    except (OSError, ValueError, csv.Error, sqlite3.Error) as exc:
        parser.error(str(exc))
    counts = defaultdict(Counter)
    for row in rows:
        counts[row['agency']][row['result']] += 1
    days = [r['published'] for r in rows]
    print(f'등록일 {min(days)} ~ {max(days)} / {len(counts)}개 기관 / {len(rows)}건')
    print('기관 | 일치 | 후보 | 신규 가능')
    for name, c in [*sorted(counts.items()), ('합계', Counter(r['result'] for r in rows))]:
        print(name, c['일치'], c['후보'], c['신규 가능'], sep=' | ')
    print('일치는 제목·기관·마감일이 같은 본공고 한 건, 후보는 지사명·기한·복수 결과 등 확인 필요.')
    print('신규 가능은 대응하는 본공고를 찾지 못한 표본으로, 실제 누락이나 모집 중임을 뜻하지 않습니다.')
    if args.details:
        for row in rows:
            print(row['result'], row['agency'], row['title'], row['deadline'],
                  row['url'], row['matches'], sep=' | ')


if __name__ == '__main__':
    main()
