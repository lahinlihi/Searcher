const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

function setup(overrides = {}) {
    const fields = {'award-log':{open:true}, 'zero-days':{value:'7'}, 'collection-filter':{value:'zero'}};
    const document = {getElementById:id => fields[id] ??= {}, addEventListener() {}};
    const fetch = async url => ({ok:true, json:async () => overrides[url]});
    const js = ['common','logs'].map(n => fs.readFileSync(path.resolve(__dirname,'../static/js/'+n+'.js'),'utf8')).join('\n');
    const ui = new Function('document','fetch',js+';return {logCard,loadLogs,renderCollection};')(document, fetch);
    return {fields, ...ui};
}

test('last run, overdue and interrupted are visible, technical errors stay closed', async () => {
    const site = {count:0,success:false,reason:'사이트 구조가 바뀌었습니다',errors:['Stacktrace: <script>'],detail:'Stacktrace: <script>'};
    const today = {last:{started_at:'2026-12-23 09:00:00',minutes_ago:305,status:'interrupted'},
        slots:[{time:'09:00',status:'interrupted',estimated:true},{time:'13:00',status:'overdue'}],
        interrupted:['2026-12-23 09:00:00'],ran:1,finished:0};
    const logs = [{status:'interrupted',started_at:'2026-12-23T09:00:00',site_results:{a:site},
        error_message:'Stacktrace: <raw>',reason:'수집용 브라우저 오류'}];
    const ui = setup({'/api/logs?overview=1':{logs,today,storage:{}}});
    await ui.loadLogs();
    const top = ui.fields['run-summary'].textContent;
    assert.match(top,/09:00.*5시간 5분 전.*2회.*1회.*0회/);
    assert.match(ui.fields['run-slots'].textContent,/09:00.*중단됨.*추정.*13:00.*지연/);
    assert.match(ui.fields['run-warning'].textContent,/13:00/);
    assert.match(ui.fields['run-warning'].textContent,/60분/);
    const html = ui.fields['logs-list'].innerHTML;
    assert.match(html,/중단됨/);
    assert.match(html,/사이트 구조.*<details[\s\S]*자세히[\s\S]*Stacktrace: &lt;script&gt;/);
    assert.doesNotMatch(html.replace(/<details[\s\S]*?<\/details>/g,''),/Stacktrace|<script>|<raw>/);
});

test('new storage filter merges aliases, changes threshold and excludes sources with no reads', async () => {
    const base = {state:'ok',count:8,streak:0};
    const rows = [{...base,key:'a',name:'새기관'}, {...base,key:'b',name:'지난기관',state:'partial',streak:3,last_success:'2026-11-20'},
        {...base,key:'c',name:'저장없음'}, {...base,key:'d',name:'미수집',count:0}];
    const storage = {'새기관':{new_7d:2,last_new:'2026-12-23',days_without_new:0},
        a:{new_7d:1,last_new:'2026-12-20',days_without_new:3}, b:{last_new:'2026-12-16',new_7d:0,days_without_new:7}};
    const entry = {ranges:[],done:2,partial:0};
    const ui = setup({'/api/logs?overview=1':{logs:[],storage,today:{slots:[],interrupted:[]}},
        '/api/notice-audit':{collection:{rows,total:4}}, '/api/awards/coverage':{award:entry,contract:entry,
            progress:{award:261,contract:26,per_day:20,eta:'2027-01-04'}}});
    await ui.loadLogs();
    const html = () => ui.fields['collection-list'].innerHTML;
    assert.match(html(),/지난기관[\s\S]*연속 3회[\s\S]*직전 정상 2026-11-20[\s\S]*마지막 신규 저장일 2026-12-16/);
    assert.match(html(),/저장없음/);
    assert.doesNotMatch(html(),/새기관|미수집/);
    ui.fields['zero-days'].value = '8';
    ui.renderCollection();
    assert.doesNotMatch(html(),/지난기관/);
    ui.fields['collection-filter'].value = '';
    ui.renderCollection();
    assert.match(html(),/최근 7일 신규 3건/);
    assert.match(ui.fields['award-coverage'].textContent,/낙찰 5년 중 261주 완료.*계약 5년 중 26주 완료.*하루 약 20주.*2027-01-04/);
});

test('missing storage cannot pass as no matches, and retry respects the original restricted status', async () => {
    const ui = setup({'/api/notice-audit':{collection:{rows:[{key:'a',name:'기관',count:12}],total:1}}});
    await ui.loadLogs();
    assert.match(ui.fields['collection-count'].textContent,/통계를 확인할 수 없습니다/);
    const row = {status:'failed',started_at:'2026-12-23T09:00:00',site_results:{a:{
        count:0,success:false,retry:false,reason:'요청 한도',detail:'token=[숨김]'}}};
    assert.doesNotMatch(ui.logCard(row,new Map()),/data-site="a"/);
});
