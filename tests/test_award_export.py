import csv
import io
import unittest

import award_export


class AwardExportTests(unittest.TestCase):
    def rows(self, kind, data):
        result = award_export.csv_bytes(kind, data)
        self.assertTrue(result.startswith(b'\xef\xbb\xbf'))
        return list(csv.reader(io.StringIO(result.decode('utf-8-sig'))))

    def test_agencies_have_a_hard_cap_and_escape_formulas_and_quotes(self):
        rows = self.rows('agencies', (dict(name=f' =기관, "{n}"', contract_count=n, award_count=n+1) for n in range(5001)))
        self.assertEqual(len(rows), 5001)
        self.assertEqual(rows[0], ['수요기관', '계약 건수', '낙찰 건수'])
        self.assertEqual(rows[1], ["' =기관, \"0\"", '0', '1'])
        self.assertEqual(rows[-1][1], '4999')

    def test_company_totals_and_events_do_not_attribute_the_whole_unknown_amount(self):
        data = dict(name='업체', bizno='100', contract_count=2, award_count=1, total_amount=10,
                    unknown_count=1, unknown_amount=50, last_contract_date='2026-12-16')
        self.assertEqual(self.rows('companies', [data])[1],
                         ['업체', '100', '2', '1', '10', '1', '50', '2026-12-16'])
        entries = [dict(kind='contract', name='사업', date='2026-12-16', amount=50, agency='기관',
                        parties=[dict(name='업체',bizno='100',share=None,participation='공동')]),
                   dict(kind='award', name='사업', date='2026-12-15', amount=40, agency='기관',
                        company_name='업체',bizno='100')]
        header, contract, award = self.rows('events', entries)
        self.assertEqual(contract[:6], ['계약','2026-12-16','사업','기관','50',''])
        self.assertIn('지분 미공개', str(contract))
        self.assertEqual(award[:6], ['낙찰','2026-12-15','사업','기관','','40'])
        self.assertIn('업체', str(award))
        entries[0]['award'] = entries[1]
        self.assertEqual(self.rows('events', entries[:1])[1][:6],
                         ['낙찰 → 계약', '2026-12-15 → 2026-12-16', '사업', '기관', '50', '40'])

    def test_company_event_also_lists_other_participants(self):
        row = dict(kind='contract', name='사업', date='2026-12-16', amount=50, agency='기관', company_name='주관사',
                   share=60, bizno='100', partners=[dict(name='참여사',bizno='200')])
        event = self.rows('events', [row])[1]
        self.assertIn('주관사', str(event))
        self.assertIn('참여사', str(event))
