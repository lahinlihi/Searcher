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
    assert stored['analysis_title'] == '공고서 AI 분석 (제안요청서 없음)'
    assert '←' not in stored['gemini_sections']['proposal_requirements']
    assert json.loads(row.gemini_sections) == SAMPLE  # 재조회 시 원본을 덮어쓰지 않는다

    for name in ('제안 요청서.hwp', 'RFP.pdf', '과업지시서.hwpx', '과업내용서.hwp'):
        row.files_found = json.dumps(['★ 입찰공고서.pdf', '★ ' + name])
        assert saved_analysis(row)['analysis_title'] == '제안요청서(RFP) AI 분석'
    row.files_found = json.dumps(['제안요청서.hwp'])
    assert saved_analysis(row)['files_read'] == []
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
