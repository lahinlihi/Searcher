const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

function setup(fetch) {
    const elements = {};
    const document = {getElementById(id) {
        return elements[id] ??= {
            value:'', textContent:'', innerHTML:'', hidden:false, dataset:{},
            addEventListener(event, callback) { this[event] = callback; },
            focus() {}
        };
    }};
    const read = name => fs.readFileSync(path.resolve(__dirname, '../static/js', name + '.js'), 'utf8');
    new Function('document', 'fetch', read('common') + '\n' + read('awards'))(document, fetch);
    const submit = value => {
        elements['award-query'].value = value;
        return elements['award-search'].submit({preventDefault() {}});
    };
    const click = dataset => elements['award-results'].click({target:{closest:() => ({dataset})}});
    return {elements, submit, click, html:() => elements['award-results'].innerHTML};
}

const company = {bizno:'1088197749',name:'<부린>',contract_count:1,total_amount:720,
    last_contract_date:'2026-12-16',award_count:1};
const page = {items:[company],page:1,per_page:1,total:2};
const response = body => ({ok:true,json:async () => body});

test('search, summary, paging and safe links', async () => {
    const urls = [];
    const ui = setup(async url => {
        urls.push(url);
        if (url.includes('companies')) return response(page);
        return response({...page,summary:company,by_year:[{year:'2026',count:1,amount:720}],
            top_agencies:[{name:'<기관>',count:1}],top_classifications:[{name:'관측',count:1}],
            items:[{date:'2026-12-16',name:'<수위>',amount:1200,kind:'contract',agency:'<기관>',
                participation:'공동',role:'주계약업체',joint_flag:'Y',share:60,method:'일반경쟁',tender_url:'/tender/2',
                detail_url:'https://www.g2b.go.kr/link?id=1'}]});
    });
    await ui.submit('부린 &');
    assert.equal(new URL(urls[0],'https://local').searchParams.get('q'),'부린 &');
    assert.match(ui.html(), /&lt;부린&gt;/);
    assert.match(ui.html(), /지분 반영 금액 720원/);
    await ui.click({bizno:company.bizno});
    for (const text of ['지분 반영 금액 720원','1,200원','공동 · 지분 60%','주계약업체','관측','2026','&lt;수위&gt;','&lt;기관&gt;','/tender/2','www.g2b.go.kr']) {
        assert.ok(ui.html().includes(text), text);
    }
    assert.ok(!ui.html().includes('<기관>'));
    await ui.click({page:'2'});
    assert.match(urls.at(-1),/company\/1088197749\?.*page=2/);
    await ui.click({back:'1'});
    assert.match(ui.html(), /&lt;부린&gt;/);
});

test('joint flag shows the share without inventing a percentage for unknown shares', async () => {
    const ui = setup(async () => response({...page,summary:company,by_year:[],top_agencies:[],top_classifications:[],
        items:[{kind:'contract',joint_flag:'Y',amount:1200,share:12.5},
               {kind:'contract',joint_flag:'Y',amount:500,share:null},
               {kind:'contract',joint_flag:'N',amount:1000,share:100,participation:'단독'}]}));
    await ui.click({bizno:company.bizno});
    assert.match(ui.html(), /공동 · 지분 12\.5%/);
    assert.equal(ui.html().match(/공동 · 지분/g).length, 2);
    assert.doesNotMatch(ui.html(), /지분 0%/);
});

test('empty results and failed requests have distinct messages', async () => {
    let ok = true;
    const ui = setup(async () => ok ? response({...page,items:[],total:0}) : {ok:false});
    await ui.submit('희망');
    assert.match(ui.elements['award-status'].textContent, /없습니다/);
    ok = false;
    await ui.submit('다시');
    assert.match(ui.elements['award-status'].textContent, /불러오지 못했습니다/);
});

test('search during initial collection does not suggest the company has no history', async () => {
    const ui = setup(async () => response({...page,items:[],total:0}));
    ui.elements['award-status'].dataset.pending = '1';
    await ui.submit('부린');
    assert.match(ui.elements['award-status'].textContent, /수집 중/);
});

test('admin coverage loads only when expanded and shows gaps and failures', async () => {
    let requests = 0;
    const fields = {'award-log':{open:false}, 'award-coverage':{}};
    const document = {getElementById:id => fields[id], addEventListener() {}};
    const entry = {ranges:[['2026-12-01','2026-12-07'],['2026-12-15','2026-12-21']],
        done:2,partial:1,last_run:{started_at:'2026-12-22',status:'partial',new_rows:10,rows_saved:25},
        last_error:'HTTP 429'};
    const contract = {...entry, unparsed_rows:3, last_run:{...entry.last_run, skipped_rows:1}};
    const fetch = async () => { requests++; return response({award:entry,contract}); };
    const script = fs.readFileSync(path.resolve(__dirname,'../static/js/logs.js'),'utf8');
    const load = new Function('document','fetch',script + ';return loadAwardCoverage;')(document, fetch);
    await load();
    assert.equal(requests, 0);
    fields['award-log'].open = true;
    await load();
    assert.equal(requests, 1);
    for (const text of ['2026-12-07','2026-12-15','HTTP 429','신규 10건','저장 25건']) {
        assert.ok(fields['award-coverage'].textContent.includes(text));
    }
    assert.match(fields['award-coverage'].textContent, /미판독 계약 3건/);
    assert.match(fields['award-coverage'].textContent, /건너뛴 항목 1건/);
});
