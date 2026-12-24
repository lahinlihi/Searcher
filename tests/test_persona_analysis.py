"""제보된 출력 조각과 메모리 안의 분석 결과만 사용한다. 모델·첨부 다운로드는 호출하지 않는다."""
import json
import unittest
from datetime import datetime

import document_analyzer as analyzer


# 화면에서 보고된 지시문 세 개. 표와 실제 안내는 보존 대상 대조군이다.
SAMPLE = {
    'proposal_requirements': (
        '**정량 평가 세부 배점** ← 가장 중요. 배점표 전체를 빠짐없이 추출.\n'
        '| 실적 | 10점 | 실적금액/예산×10점 |\n'
        '※ 점수 산정 공식이 있으면 수식 그대로 기입\n'
        '※ 점수 산정 공식은 (사업비/예산)×10점'
    ),
    'special_notes': '해당 없는 태그는 줄 전체 생략:\n- [주의] 허위 기재 시 실격',
}


class AnalysisTextTests(unittest.TestCase):
    def test_echo_removed_without_losing_heading_scores_or_real_notes(self):
        sections = analyzer._sections_from_data(SAMPLE, 'test')
        self.assertEqual(sections['proposal_requirements'].splitlines(), [
            '**정량 평가 세부 배점**',
            '| 실적 | 10점 | 실적금액/예산×10점 |',
            '※ 점수 산정 공식은 (사업비/예산)×10점',
        ])
        self.assertNotIn('태그는 줄 전체 생략', sections['special_notes'])
        self.assertIn('[주의] 허위 기재 시 실격', sections['special_notes'])

    def test_prompt_schema_contains_no_sample_instructions(self):
        prompt = analyzer._GEMINI_PROMPT.format(title='제목', text='본문')
        schema = json.loads(prompt[prompt.rindex('\n{'):])
        self.assertEqual(set(schema), {'summary', 'kpi', 'proposal_requirements', 'special_notes'})
        self.assertEqual(set(schema.values()), {''})

    def test_legacy_full_lines_and_literal_examples(self):
        raw = {
            'proposal_requirements': (
                '정량 평가 세부 배점 ← 가장 중요. 배점표 전체를 빠짐없이 추출.\n'
                '※ 점수 산정 공식이 있으면 수식 그대로 기입 (예: 실적금액/예산×100점)\n'
                '※ 등급 구간이 있으면 모든 구간 표기 (예: 50%이상=만점, 30%이상=X점 등)'
            ),
            'special_notes': (
                '※ 일반적인 공공입찰 절차(전자입찰, 나라장터 제출 등)는 생략. '
                '이 사업에서만 적용되는 사항만 아래 태그로 추출. 해당 없는 태그는 줄 전체 생략:\n'
                '- [발표] 15분'
            ),
            '_model': '기존 모델',
        }
        cleaned = analyzer.clean_analysis_sections(raw)
        self.assertEqual(cleaned['proposal_requirements'], '정량 평가 세부 배점')
        self.assertEqual(cleaned['special_notes'], '- [발표] 15분')
        self.assertEqual(cleaned['_model'], '기존 모델')
        self.assertEqual(cleaned, analyzer.clean_analysis_sections(cleaned))
        self.assertIn('←', raw['proposal_requirements'])


def test_stored_and_polled_analysis(app, client, login, make_user, make_tender):
    from database import db, TenderAnalysis
    from routes.analysis import bp
    app.register_blueprint(bp)
    tender = make_tender(url='https://example.invalid')
    login(make_user())
    row = TenderAnalysis(
        tender_id=tender.id,
        files_found=json.dumps(['★ 입찰공고서.pdf', '제안요청서.hwp', '참가신청서.pdf']),
        gemini_sections=json.dumps(SAMPLE), updated_at=datetime(2026, 12, 22, 16, 30),
    )
    db.session.add(row)
    db.session.commit()

    url = f'/api/tender/{tender.id}/analyze'
    stored = client.get(url).get_json()
    fresh = client.get(url + '?poll=1').get_json()
    assert stored['cached'] is True and fresh['cached'] is False
    from routes.analysis import saved_analysis
    assert stored == saved_analysis(tender.analysis)
    assert stored['analysis_date'] == '2026-12-23'  # UTC → 한국 날짜
    assert stored['files_read'] == ['입찰공고서.pdf']
    assert '읽지 못해' in stored['analysis_notice']  # 발견은 했지만 읽기 실패
    row.files_found = json.dumps(['★ 입찰공고서.pdf'])
    assert saved_analysis(row)['analysis_notice'] == '제안요청서를 찾지 못해 공고문만 읽었습니다'
    assert stored['analysis_title'] == '공고서 AI 분석'
    assert '←' not in stored['gemini_sections']['proposal_requirements']
    assert json.loads(row.gemini_sections) == SAMPLE  # 재조회 시 원본을 덮어쓰지 않는다

    for name in ('제안 요청서.hwp', 'RFP.pdf', '과업지시서.hwpx', '과업내용서.hwp'):
        row.files_found = json.dumps(['★ 입찰공고서.pdf', '★ ' + name])
        assert saved_analysis(row)['analysis_title'] == '제안요청서(RFP) AI 분석'
    row.files_found = json.dumps(['제안요청서.hwp'])
    assert saved_analysis(row)['files_read'] == []
    row.files_found = json.dumps(['★ 부록.pdf', '제안요청서.hwp'])
    assert '읽지 못해' in saved_analysis(row)['analysis_notice']
    row.gemini_sections = 'null'
    assert saved_analysis(row) is None
    row.gemini_sections = json.dumps({'error': '[RPM] 대기'})
    assert saved_analysis(row) is None
    row.gemini_sections = '{broken'
    assert saved_analysis(row) is None


def test_analysis_panel_embeds_only_completed_results(app, make_tender):
    from bs4 import BeautifulSoup
    from database import db, TenderAnalysis
    from routes.analysis import bp
    app.register_blueprint(bp)
    tender = make_tender(url='https://example.invalid')
    # 실제 상세 템플릿에서 분석 패널만 렌더링한다. 다른 화면의 전역·필터는 필요 없다.
    source = app.jinja_env.loader.get_source(app.jinja_env, 'detail.html')[0]
    panel = source.split('<!-- AI 분석 패널 -->')[1].split('<!-- 공유 메모')[0]
    template = app.jinja_env.from_string(panel)

    def render_panel():
        return BeautifulSoup(template.render(tender=tender), 'html.parser')

    first = render_panel()
    assert first.select_one('#analyze-btn').get_text(strip=True) == '✦ AI 분석 시작'
    assert first.select_one('#saved-analysis') is None
    row = TenderAnalysis(
        tender=tender, updated_at=datetime(2026, 12, 22, 16, 30),
        files_found=json.dumps(['★ 공고서.pdf', '신청서.hwp']),
        gemini_sections=json.dumps({**SAMPLE, 'summary': '본문 </script> 내용'}),
    )
    db.session.add(row)
    db.session.commit()
    saved = render_panel()
    assert saved.select_one('#analyze-btn').get_text(strip=True) == '다시 분석'
    assert saved.select_one('#analysis-title').text == '공고서 AI 분석 (제안요청서 없음)'
    details = saved.select_one('details#analysis-result')
    assert 'open' not in details.attrs and 'hidden' not in details['class']
    assert '2026-12-23' in details.summary.text
    embedded = json.loads(saved.select_one('#saved-analysis').string)
    assert embedded['gemini_sections']['summary'] == '본문 </script> 내용'
    assert '빠짐없이 추출' not in embedded['gemini_sections']['proposal_requirements']
    row.error = '[RPM] 대기'
    assert render_panel().select_one('#saved-analysis') is None


class AttachmentSelectionTests(unittest.TestCase):
    def test_generic_labels_do_not_mask_distinct_downloads(self):
        from unittest.mock import Mock, patch
        page = Mock(text='<a href="/공고문.pdf">다운로드</a><a href="/제안요청서.pdf">다운로드</a>'
                         '<a href="/붙임1.pdf">다운로드</a><a href="/붙임2.pdf">다운로드</a>')
        with patch.object(analyzer.requests, 'get', return_value=page), \
                patch.object(analyzer, 'download_file', side_effect=lambda url, folder: url.split('/')[-1]), \
                patch.object(analyzer, 'extract_text', side_effect=lambda path: path * 20), \
                patch.object(analyzer, '_route_analyze', return_value={}):
            result = analyzer.analyze_tender('https://example.invalid')
        self.assertEqual(result['files_found'], [
            '★ 제안요청서.pdf', '★ 공고문.pdf', '★ 붙임1.pdf', '★ 붙임2.pdf'])

    def test_amount_vat_ends_at_next_amount_label(self):
        rules = analyzer.rule_based_extract(
            '추정가격 256,900,000원 기초 금액 282,591,070원 (VAT 포함)\n'
            '배정예산(VAT 별도) 2억 8,000만원')
        self.assertEqual(rules['문서금액'], [
            ['추정가격', '256,900,000원', 'VAT 포함 여부 미확인'],
            ['기초금액', '282,591,070원', 'VAT 포함'],
            ['배정예산', '2억 8,000만원', 'VAT 별도']])

    def test_order_retry_and_context_are_per_document(self):
        from unittest.mock import patch
        names = ['입찰공고문.hwpx', '입찰공고문.pdf', '양식.hwp', '과업 내용서.pdf',
                 '제안 요청서.hwpx', '제안 요청서.pdf', '과업지시서.hwp']
        links = [dict(name=n, url=n) for n in names]

        def extract(name):
            if name == '제안 요청서.hwpx':
                return ''
            return name + '가' * 6000 + '교육과정 내용 ' + name + '나' * 10000

        with patch.object(analyzer, 'fetch_attachment_links', return_value=links), \
                patch.object(analyzer, 'download_file', side_effect=lambda url, folder: url) as download, \
                patch.object(analyzer, 'extract_text', side_effect=extract), \
                patch.object(analyzer, '_route_analyze', return_value={}) as route:
            result = analyzer.analyze_tender('https://example.invalid')
        read = [n[2:] for n in result['files_found'] if n.startswith('★ ')]
        self.assertEqual(read, ['제안 요청서.pdf', '과업 내용서.pdf', '과업지시서.hwp', '입찰공고문.hwpx'])
        self.assertLessEqual(download.call_count, 5)
        for limit in (5000, 15000):
            context = analyzer._select_text_for_gemini(route.call_args.args[0], limit)
            self.assertLessEqual(len(context), limit)
            for name in read:
                self.assertIn('[파일: ' + name + ']', context)
            self.assertIn('교육과정 내용 제안 요청서.pdf', context)
            self.assertNotIn('입찰공고문.pdf', context)

    def test_exact_number_and_edition_only(self):
        from unittest.mock import patch, Mock
        response = Mock(status_code=200)
        items = [dict(bidNtceNo=no, bidNtceOrd=order, ntceSpecDocUrl1=url, ntceSpecFileNm1='RFP.pdf')
                 for no, order, url in [('OTHER', '001', 'wrong'), ('BID', '000', 'old'), ('BID', '001', 'right')]]
        response.json.return_value = {'response': {'body': {'items': items}}}
        with patch.object(analyzer, '_load_g2b_service_key', return_value='test'), \
                patch.object(analyzer.requests, 'get', return_value=response) as get:
            links = analyzer._g2b_bid_links('BID', '001')
        self.assertEqual(links, [{'url': 'right', 'name': 'RFP.pdf'}])
        self.assertEqual(get.call_count, 1)
        self.assertEqual(get.call_args.kwargs['params']['inqryDiv'], '2')
        self.assertNotIn('inqryBgnDt', get.call_args.kwargs['params'])

    def test_attachment_name_and_amount_labels(self):
        self.assertEqual(analyzer.attachment_priority('1. RFP (양식).pdf'), 0)
        self.assertEqual(analyzer.attachment_priority('붙임_제안_요청서.hwp'), 0)
        self.assertEqual(analyzer.attachment_priority('과업 지시서.hwpx'), 1)
        self.assertEqual(analyzer.attachment_priority('과업내용서.hwp'), 1)
        self.assertEqual(analyzer.attachment_priority('공고문.pdf'), 2)
        rules = analyzer.rule_based_extract(
            '보증금 10,000원\n추정 가격 : 256,900,000원 (VAT 별도)\n기초금액: 282,591,070원 (부가세 포함)\n배정예산 285,048,760원')
        self.assertEqual(rules['문서금액'], [
            ['추정가격', '256,900,000원', 'VAT 별도'], ['기초금액', '282,591,070원', 'VAT 포함'],
            ['배정예산', '285,048,760원', 'VAT 포함 여부 미확인']])
        self.assertNotIn('예산', analyzer.rule_based_extract('참가비 12,000원'))
