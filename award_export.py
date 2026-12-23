"""수주 목록의 열만 지정하고 사이트의 CSV 작성기를 재사용한다."""
from itertools import islice

from excel_exporter import ExcelExporter

LIMIT = 5000
_HEADERS = {
    'companies': ['업체명', '사업자등록번호', '계약 건수', '낙찰 건수', '확인된 업체 몫(원)',
                  '지분 미공개 건수', '지분 미공개 계약 전체 금액(원)', '최근 계약일'],
    'agencies': ['수요기관', '계약 건수', '낙찰 건수'],
    'events': ['구분', '계약일·낙찰일', '사업명', '수요기관', '계약 전체 금액(원)', '낙찰 금액(원)',
               '업체 및 참여 지분', '공고번호', '변경 차수', '공동 참여 업체'],
}


def _party(p):
    name = p.get('name') or '업체명 미상'
    if p.get('bizno'):
        name += f" ({p['bizno']})"
    share = '지분 미공개' if p.get('share') is None else f"지분 {p['share']:g}%"
    return name + ' ' + share + (' (이전 차수 기준)' if p.get('share_inferred') else '')


def _values(kind, row):
    if kind == 'agencies':
        return row['name'], row['contract_count'], row['award_count']
    if kind == 'companies':
        return (row['name'], row['bizno'], row['contract_count'], row['award_count'], row['total_amount'],
                row['unknown_count'], row['unknown_amount'], row['last_contract_date'])
    contract = row['kind'] == 'contract'
    if contract:
        parties = row['parties'] if 'parties' in row else [dict(row, name=row['company_name'])]
        companies = ' / '.join(_party(p) for p in parties)
    else:
        companies = ' '.join(filter(None, (row['company_name'], row['bizno'])))
    award = row.get('award')
    date = f"{award['date'] or '미상'} → {row['date'] or '미상'}" if award else row['date']
    return ('낙찰 → 계약' if award else '계약' if contract else '낙찰', date, row['name'], row['agency'],
            row['amount'] if contract else '', award['amount'] if award else '' if contract else row['amount'],
            companies, row.get('notice_no'), row.get('change_order') if contract else '',
            ' / '.join(' '.join(filter(None, (p['name'], p['bizno']))) for p in row.get('partners', ())))


def _cell(value):
    if isinstance(value, str) and value.lstrip().startswith(('=', '+', '-', '@')):
        return "'" + value
    return value


class _AwardCSV(ExcelExporter):
    def __init__(self, kind):
        self.kind = kind
        self.headers = _HEADERS[kind]

    def _tender_to_row(self, row):
        return [_cell(value) for value in _values(self.kind, row)]


def csv_bytes(kind, rows):
    return _AwardCSV(kind).export_to_csv(islice(rows, LIMIT)).encode('utf-8-sig')
