"""DB나 외부 사이트에 연결하지 않고 수집 품질의 기간 전환을 확인한다."""
import json
from pathlib import Path
import re
import shutil
import subprocess
from types import SimpleNamespace

from flask import Flask, g, render_template
import pytest


@pytest.mark.skipif(not shutil.which('node'), reason='Node.js 미설치')
def test_recovery_uses_selected_period_and_omits_rate_without_attempts():
    root = Path(__file__).resolve().parents[1]
    app = Flask(__name__, root_path=str(root))
    with app.test_request_context('/quality'):
        g.user = SimpleNamespace(id=1, role='admin', display_name='담당자', ROLE_NAMES={'admin': '총괄 관리자'})
        html = render_template('quality.html', mode='quality')
    ids = re.findall(r'id="(qc-[\w-]+)"', html)
    script = """
    const fs = require('fs');
    const element = () => ({
        value:'', textContent:'', replaceChildren(){},
        append(child){ this.textContent += child.textContent || ''; },
    });
    const fields = Object.fromEntries(JSON.parse(fs.readFileSync(0,'utf8')).map(id=>[id,element()]));
    const get = id => fields['qc-'+id];
    const document = {
        getElementById:id=>fields[id], createElement:element,
        querySelector:()=>({dataset:{mode:'quality'}, querySelectorAll:()=>[]}),
    };
    const zero = {attempted:0, recovered:0, unresolved:0, deadlines:0};
    const totals = {collection:[0,0],origin:[0,0],file:[0,0],deadline:[0,0],errors:0,
        files:0,held:0,unknown_files:0,pending:0,conflicts:0};
    const fetch = async url => {
        const days = Number(new URLSearchParams(url.split('?')[1]).get('days'));
        const recovery = {pending_files:397, since:days===7 ? null : '2026-12-01 10:20:30',
            origin:zero, file:days===7 ? zero : {attempted:9,recovered:3,unresolved:6,deadlines:1}};
        return {ok:true, json:async()=>({days, rows:[], totals, recovery, at:'2026-12-14 15:30:00'})};
    };
    get('days').value='7';
    new Function('document','fetch','location',fs.readFileSync('quality.js','utf8'))(document,fetch,{search:''});
    setImmediate(async () => {
        console.log(JSON.stringify(fields));
        get('days').value='30';
        await get('days').onchange();
        console.log(JSON.stringify(fields));
    });
    """
    result = subprocess.run([shutil.which('node'), '-e', script], input=json.dumps(ids),
                            cwd=root / 'static/js', timeout=15, encoding='utf-8', check=True, capture_output=True)
    short, long = map(json.loads, result.stdout.splitlines())
    for fields in (short, long):
        assert not fields['qc-recovery']['hidden'] and not fields['qc-message']['textContent']
        assert fields['qc-recovery-pending']['textContent'] == '397건'
        assert fields['qc-origin-recovered']['textContent'] == '0건'
    assert short['qc-recovery-period']['textContent'] == '최근 7일'
    assert '기록이 없습니다' in short['qc-recovery-since']['textContent']
    assert short['qc-file-recovered']['textContent'] == '0건'
    assert long['qc-recovery-period']['textContent'] == '최근 30일'
    assert '2026-12-01 10:20:30' in long['qc-recovery-since']['textContent']
    assert [long['qc-file-' + key]['textContent'] for key in ('attempted', 'recovered', 'unresolved', 'deadlines')] == [
        '9건', '3건 (33.3%)', '6건', '1건']
