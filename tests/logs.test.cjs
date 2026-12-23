const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

function setup(overrides = {}) {
    const fields = {'award-log':{open:true}, 'zero-days':{value:'7'}, 'collection-filter':{value:'zero'}};
    const document = {getElementById:id => fields[id] ??= {}, addEventListener() {}};
    const fetch = async url => ({ok:true, json:async () => overrides[url]});
    const js = ['common','logs'].map(n => fs.readFileSync(path.resolve(__dirname,'../static/js/'+n+'.js'),'utf8')).join('\n');
    const ui = new Function('document','fetch',js+';return {logCard,loadLogs,renderCollection,loadHistoryDetail};')(document, fetch);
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

test('three days threshold, alias freshness, bounded dates and display-only source label', async () => {
    const rows = ['나라장터 API (용역)','둘','셋','미상'].map((name,i) =>
        ({key:String(i), name, count:9, pages_read:0, state:'ok'}));
    const storage = {'나라장터 API (용역)':{days_without_new:1,new_7d:4353,last_new:'2026-12-22'},
        0:{days_without_new:20,new_7d:0,last_new:'2026-12-03'},1:{days_without_new:2,new_7d:1,last_new:'2026-12-21'},
        2:{days_without_new:3,new_7d:1,last_new:'2026-12-20'}};
    const ui = setup({'/api/logs?overview=1':{logs:[], storage}, '/api/notice-audit':{
        collection:{rows,total:4,zero_bounds:{3:{before:'2026-12-14',days:9}}}}});
    ui.fields['collection-filter'].value = '';
    await ui.loadLogs();
    const html = ui.fields['collection-list'].innerHTML;
    assert.doesNotMatch(html,/신규 0건 [12]일째|최근 0쪽|나라장터 API/);
    assert.match(html,/나라장터 \(용역\)[\s\S]*4,353건/);
    assert.match(html,/신규 0건 3일째/);
    assert.match(html,/12-14 이전.*9일 이상/);
});

test('history initially has no page rows, old sources, or retry for information', async () => {
    const logs = [{id:2, status:'completed', started_at:'2026-12-23T13:00:00', site_results:{a:{
        count:4458,success:false,has_pages:true,name:'나라장터 API (용역)',reasons:[{severity:'참고',text:'중복 1건'}]}}},
        {id:1, status:'interrupted', started_at:'2026-07-08T13:00:00',site_count:30}];
    const ui = setup({'/api/logs?overview=1':{logs,storage:{}}});
    await ui.loadLogs();
    const html = ui.fields['logs-list'].innerHTML;
    assert.match(html,/참고.*중복 1건/);
    assert.match(html,/확인 필요 0곳/);
    assert.match(html,/data-run="1"/);
    assert.match(html,/data-pages="a"/);
    assert.doesNotMatch(html,/나라장터 API|data-site=|쪽별 공고 비교|둘째 쪽|<ol/);
});

test('expanding requests one run, then one source, with retry after a failed request', async () => {
    const data = {'/api/logs?run=33':{id:33,started_at:'2026-12-11T09:00:00',status:'partial',
        site_results:{a:{name:'자료',count:10,has_pages:true,success:true}}}};
    const ui = setup(data);
    const article = {};
    await ui.loadHistoryDetail({dataset:{run:'33'},closest:() => article});
    assert.match(article.outerHTML, /data-pages="a" data-log="33"/);
    assert.doesNotMatch(article.outerHTML, /<ol/);
    const button = {dataset:{pages:'a',log:'33'}};
    data['/api/logs?run=33&site=a'] = [{new:2,repeated:3}];
    await ui.loadHistoryDetail(button);
    assert.match(button.outerHTML,/open>[\s\S]*반복 3건/);
    const fail = {dataset:{before:'999'}};
    await ui.loadHistoryDetail(fail);
    assert.equal(fail.disabled,false);
    assert.match(fail.textContent,/다시 시도/);
});

test('a recent recorded save prevents a stale cached zero-day warning', async () => {
    const row = {key:'a',name:'기록',state:'ok',count:2};
    const ui = setup({'/api/logs?overview=1':{logs:[],storage:{a:{
        last_new:'2026-12-14',days_without_new:9,new_7d:0}}},
        '/api/notice-audit':{collection:{rows:[row],total:1, recent_saves:{a:1}}}});
    ui.fields['collection-filter'].value = '';
    await ui.loadLogs();
    assert.doesNotMatch(ui.fields['collection-list'].innerHTML, /신규 0건|최근 7일 신규 0건/);
    ui.fields['collection-filter'].value = 'zero';
    ui.renderCollection();
    assert.match(ui.fields['collection-count'].textContent,/0개 표시/);
});
