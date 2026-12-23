"""tender-row.js 의 순수 함수 확인 (node 가 있을 때만)."""
import json
import os
import shutil
import subprocess

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
node = shutil.which('node')
pytestmark = pytest.mark.skipif(node is None, reason='node 가 없다')


def _run(expr):
    js = os.path.join(ROOT, 'static', 'js', 'tender-row.js').replace('\\', '/')
    out = subprocess.run([node, '-e', f"const m = require('{js}'); console.log(JSON.stringify({expr}))"],
                         capture_output=True, text=True, encoding='utf-8', timeout=30)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def test_score_tip_with_case():
    assert _run("m.hsScoreTip(83.7, {keyword: 36.9, type: 25, case: 79, agency: null, base: 88.4})") == \
        '적합도 83.7 · 담은 공고와 닮음 79.0'


def test_score_tip_without_case():
    assert _run("m.hsScoreTip(78.6, {keyword: 30, type: 25, case: null, agency: null, base: 78.6})") == \
        '적합도 78.6'


def test_score_tip_never_mentions_agency():
    """발주처는 점수에 들어가지 않는다 — 구성 설명에도 나오지 않는다."""
    for mark in ('key', 'low'):
        tip = _run(f"m.hsScoreTip(78.6, {{keyword: 30, type: 25, case: null, agency: '{mark}', base: 78.6}})")
        assert tip == '적합도 78.6'


def test_score_tip_without_score_or_breakdown():
    assert _run("m.hsScoreTip(null, null)") == '적합도 없음'
    assert _run("m.hsScoreTip(51.2, null)") == '적합도 51.2'
    # 저장해 둔 예전 응답(구성에 base 가 없다)을 그릴 때도 깨지지 않는다
    assert _run("m.hsScoreTip(51.2, {keyword: 7, type: 25, agency: 5})") == '적합도 51.2'


def test_agency_chip():
    assert _run("m.hsAgencyChip({agency: 'key'})") == \
        '<span class="hs-chip hs-chip-key" title="중점으로 등록한 발주처 — 적합도에는 들어가지 않습니다">중점 발주처</span>'
    assert _run("m.hsAgencyChip({agency: 'low'})") == \
        '<span class="hs-chip hs-chip-low" title="후순위로 등록한 발주처 — 적합도는 그대로이고 목록 아래에 나옵니다">후순위 발주처</span>'
    for none in ("{agency: null}", "null", "{agency: 20}", "{}"):
        assert _run(f"m.hsAgencyChip({none})") == ''


def test_flag_chip():
    chip = _run("m.hsFlagChip({eligibility_flags: [{label: '규모 제한'}, {label: '업종·등록 요건'}]})")
    assert 'class="hs-chip hs-chip-flag"' in chip and '자격 확인 필요: 규모 제한, 업종·등록 요건' in chip
    assert '적합도와 순서는 그대로' in chip                      # 왜 붙었고 무엇이 안 바뀌는지 툴팁으로
    for none in ("{}", "{eligibility_flags: []}", "{eligibility_flags: null}", "null"):
        assert _run(f"m.hsFlagChip({none})") == ''


def test_pass_chip_shows_alone_or_after_flag_and_escapes():
    only = _run("m.hsFlagChip({pass_label: '금액·기간이 안 맞음', eligibility_flags: []})")
    assert 'class="hs-chip hs-chip-pass"' in only and '참여 안 함: 금액·기간이 안 맞음' in only and 'hs-chip-flag' not in only
    both = _run("m.hsFlagChip({pass_label: '기타', eligibility_flags: [{label: '규모 제한'}]})")
    assert both.index('hs-chip-flag') < both.index('hs-chip-pass')
    assert '<img' not in _run("m.hsFlagChip({pass_label: '<img src=x>'})")
    assert _run("m.hsFlagChip({pass_label: null})") == ''


def test_flag_chip_escapes_labels():
    chip = _run("m.hsFlagChip({eligibility_flags: [{label: '<img src=x onerror=1>'}]})")
    assert '<img' not in chip and '&lt;img' in chip


def test_reason_picker_html_shows_only_requested_groups():
    opts = "[{code:'size',label:'규모 제한',group:'ineligible'},{code:'etc',label:'기타',group:'other'},{code:'like_field',label:'분야가 맞음',group:'like'}]"
    html = _run(f"m.hsReasonPickerHtml({opts}, ['ineligible','other'])")
    assert 'data-reason="size"' in html and 'data-reason="etc"' in html and 'like_field' not in html
    assert html.index('규모 제한') < html.index('기타')
    escaped = _run("m.hsReasonPickerHtml([{code:'x',label:'<b>굵게</b>',group:'other'}], ['other'])")
    assert '<b>' not in escaped and '&lt;b&gt;굵게' in escaped


def test_rank_puts_low_last_and_key_first_on_ties():
    order = _run("""m.hsRankSort([
        {id: 1, relevance_score: 90, score_breakdown: {agency: 'low'}},
        {id: 2, relevance_score: 60, score_breakdown: {agency: null}},
        {id: 3, relevance_score: 60, score_breakdown: {agency: 'key'}},
        {id: 4, relevance_score: 70},
        {id: 5, relevance_score: 95, score_breakdown: {agency: 'low'}},
    ]).map(t => t.id)""")
    assert order == [4, 3, 2, 5, 1]


def test_dday_distinguishes_past_today_future_and_missing():
    assert _run("[-432, -1, 0, 1, 8, null].map(days_left => m.hsDday({days_left}).label)") == [
        '마감 432일 지남', '마감 1일 지남', '오늘 마감', 'D-1', 'D-8', '마감 미정']
    assert _run("m.hsDday({days_left:-12, application_closed:true}).label") == '마감 12일 지남'
    assert _run("m.hsDday({days_left:null, application_closed:true}).label") == '접수 종료'
    # 시간 차이가 24시간 이내라도 날짜가 다르면 내일이다.
    assert _run("""m.hsDday({deadline_date:'2026-12-23T10:00:00',days_left:0},
                             new Date('2026-12-22T23:00:00+09:00')).label""") == 'D-1'


def test_score_tip_names_actual_matches_and_type():
    tip = _run("m.hsScoreTip(60.2, {base:60.2,case:null,type:25}, [{keyword:'AI'},{keyword:'교육'}], '교육운영')")
    assert tip == '적합도 60.2 · 관심 키워드 AI, 교육 · 사업 유형 교육운영'
    assert _run("m.hsScoreTip(51, {base:51,type:0,case:null}, [], '기타')") == '적합도 51.0 · 일치한 관심 키워드 없음'
