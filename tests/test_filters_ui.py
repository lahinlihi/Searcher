"""필터 저장 전 변경 표시와 이탈 경고를 실제 화면 스크립트로 확인한다."""
import shutil
import subprocess
from pathlib import Path

import pytest


def test_filter_warning_tracks_only_unsaved_changes():
    node = shutil.which('node')
    if not node:
        pytest.skip('Node.js 미설치')
    script = r"""
    const assert = require('node:assert/strict'), fs = require('fs');
    const html = fs.readFileSync('templates/filters.html','utf8');
    const el = Object.fromEntries([...html.matchAll(/<[^>]+\bid="([^"]+)"[^>]*>/g)].map(([tag,id]) =>
        [id, {value:id.endsWith('-unit')?'1':'', hidden:tag.includes('hidden'), classList:{add(){},remove(){}}}]));
    const get = id => el[id];
    global.document = {getElementById:get, addEventListener(){}};
    global.window = new EventTarget();
    global.alert = global.setTimeout = () => {};
    global.safeHtml = String;
    let ok = true;
    global.fetch = async path => ({ok, json:async () => path.includes('agency-weights') ? [] :
        {keywords:['교육'], exclude_keywords:['채용'], type_weights:{교육운영:45}, budget_range:{min:10000}}});
    require('vm').runInThisContext(fs.readFileSync('static/js/common.js', 'utf8'));
    require('vm').runInThisContext(html.split('<script>')[1].split('</script>')[0]);
    function check(dirty) {
        const event = new Event('beforeunload', {cancelable:true});
        window.dispatchEvent(event);
        assert.equal(event.defaultPrevented, dirty);
        assert.equal(get('filter-dirty')?.hidden ?? true, !dirty);
    }
    (async () => {
        await loadInterestKeywords();
        check(false);
        await updateAgencyWeight(1,'low');
        check(false);
        removeKeyword(0); check(true);
        get('new-keyword-input').value='교육'; addKeyword(); check(false);
        removeExcludeKeyword(0); check(true);
        get('new-exclude-keyword-input').value='채용'; addExcludeKeyword(); check(false);
        toggleCoreKeyword('교육'); check(true); toggleCoreKeyword('교육'); check(false);
        setTypeWeight('행사운영',0); check(true); setTypeWeight('행사운영',25); check(false);
        clearBudgetRange(); check(true);
        get('budget-min').value='10000'; updateBudgetPreview(); check(false);
        setTypeWeight('교육운영',35); check(true);
        ok=false; await saveKeywordFilters(); check(true);
        ok=true; const saving=saveKeywordFilters();
        removeKeyword(0); await saving; check(true);
        await saveKeywordFilters(); check(false);
    })();
    """
    subprocess.run([node, '-e', script], cwd=Path(__file__).resolve().parents[1], check=True, timeout=10)
