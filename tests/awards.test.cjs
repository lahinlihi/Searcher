const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

function setup(fetch, search = '') {
    const elements = {};
    const document = {getElementById(id) {
        return elements[id] ??= {
            value:'', textContent:'', innerHTML:'', hidden:false, dataset:{},
            addEventListener(event, callback) { this[event] = callback; },
            focus(options) { this.focused = true; this.focusOptions = options; },
            scrollIntoView(options) { this.scroll = options; },
            animate() { this.flashed = true; }
        };
    }};
    const read = name => fs.readFileSync(path.resolve(__dirname, '../static/js', name + '.js'), 'utf8');
    const pushed = [], replaced = [];
    const window = {
        location:{search},
        history:{replaceState(_state, _title, query) {
            replaced.push(query);
            window.location.search = query;
        }, pushState(_state, _title, query) {
            pushed.push(query);
            window.location.search = query;
        }},
        addEventListener(event, callback) { this[event] = callback; }
    };
    new Function('document', 'fetch', 'window', read('common') + '\n' + read('awards'))(document, fetch, window);
    const submit = value => {
        elements['award-query'].value = value;
        return elements['award-search'].submit({preventDefault() {}});
    };
    const click = dataset => elements['award-results'].click({target:{closest:() => ({dataset})}});
    const restore = value => { window.location.search = value; return window.popstate(); };
    const mode = value => { elements['award-mode'].value = value; return elements['award-mode'].change(); };
    return {elements, submit, click, mode, pushed, replaced, restore, html:() => elements['award-results'].innerHTML};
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
    assert.match(ui.html(), /확인된 업체 몫 720원/);
    await ui.click({bizno:company.bizno});
    for (const text of ['확인된 업체 몫 720원','1,200원','공동 · 지분 60%','주계약업체','관측','2026','&lt;수위&gt;','&lt;기관&gt;','/tender/2','www.g2b.go.kr']) {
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

test('blank, empty storage and no matches within saved coverage are distinct', async () => {
    let calls = 0;
    const ui = setup(async () => { calls++; return response({...page,items:[],total:0}); });
    const status = ui.elements['award-status'];
    await ui.submit('   ');
    assert.match(status.textContent, /입력하세요/);
    assert.equal(calls, 0);
    assert.ok(ui.elements['award-query'].focused && ui.elements['award-query'].flashed);
    await ui.submit('부린');
    assert.match(status.textContent, /아직 자료가 없습니다/);
    status.dataset.range = '계약 2026-12-16 ~ 12-22';
    await ui.submit('부린');
    assert.match(status.textContent, /검색 결과가 없습니다.*자료 범위.*12-22/);
    await ui.submit('');
    await ui.mode('agency');
    assert.match(status.textContent, /수요기관.*입력하세요/);
    assert.equal(calls, 2);
});

test('current version, separate unknown amounts, whole won and clickable agency names', async () => {
    const s = {...company,contract_count:2,total_amount:185934051728.95,unknown_count:1,unknown_amount:3800000000};
    const ui = setup(async () => response({...page,summary:s,by_year:[{year:'2025',count:1,amount:null,
        unknown_count:1,unknown_amount:3800000000}],top_agencies:[{name:'<기관>',count:1}],top_classifications:[],
        items:[{kind:'contract',amount:3800000000,change_order:2,participation:'분담',share:0,
            agencies:['서울시, 본청','<기관>']},{kind:'contract',participation:'공동',share:54.13}]}));
    await ui.click({bizno:company.bizno});
    for (const text of ['185,934,051,729원','지분 미공개 1건 · 공동수급체 전체 계약 금액 38억 / 3,800,000,000원',
        '변경 2차','분담 · 지분 미공개','공동 · 지분 54.13%','data-agency="서울시, 본청"','data-agency="&lt;기관&gt;"']) {
        assert.ok(ui.html().includes(text), text);
    }
    assert.doesNotMatch(ui.html(), /지분 0%|\.95원|정보가 없으면 전액/);
});

test('agency mode, two pagers, drilldown and popstate keep the address and ignore stale data', async () => {
    const urls = [];
    const name = '서울시, 본청 & <부서>';
    let finish;
    const ui = setup(async url => {
        urls.push(url);
        if (url.includes('agencies')) return response({...page,items:[{name,contract_count:32}]});
        if (url.includes('companies')) return new Promise(resolve => { finish = resolve; });
        return response({...page,summary:{contract_count:32,award_count:4,total_amount:3800000000,
            start_date:'2021-12-30',end_date:'2026-12-23'},companies:[{...company,unknown_count:1,unknown_amount:3800000000}],
            company_total:3,company_page:1,items:[{kind:'contract',name:'사업',amount:3800000000,
                parties:[{...company,participation:'분담',share:null}]}]});
    });
    const old = ui.submit('먼저');
    await ui.submit('');
    await ui.mode('agency');
    await ui.submit('서울 &');
    assert.match(urls.at(-1), /\/agencies\?/);
    assert.ok(ui.html().includes('data-agency="서울시, 본청 &amp; &lt;부서&gt;"'));
    assert.match(ui.html(), /계약 32건/);
    const search = ui.pushed.at(-1);
    await ui.click({agency:name});
    const endpoint = new URL(urls.at(-1),'https://local');
    assert.equal(endpoint.pathname, '/api/awards/agency');
    assert.equal(endpoint.searchParams.get('name'), name);
    assert.match(ui.html(), /최근 계약 2026-12-16/);
    assert.match(ui.html(), /계약 32건 · 낙찰 4건/);
    assert.match(ui.html(), /계약 전체 금액 38억/);
    assert.match(ui.html(), /2021-12-30 ~ 2026-12-23/);
    assert.ok(ui.html().indexOf('사업') < ui.html().indexOf('최근 계약'));
    assert.match(ui.html(), /aria-label="계약·낙찰 쪽 이동"/);
    assert.match(ui.html(), /aria-label="업체 순위 쪽 이동"/);
    assert.match(ui.html(), /분담 · 지분 미공개/);
    assert.match(ui.html(), /지분 미공개 1건 · 공동수급체 전체 계약 금액/);
    assert.match(ui.html(), /data-company-page="2"/);
    await ui.click({companyPage:'2'});
    assert.equal(ui.elements['award-ranking'].scroll.block, 'start');
    await ui.click({page:'2'});
    assert.equal(ui.elements['award-events'].scroll.block, 'start');
    const params = new URLSearchParams(ui.pushed.at(-1));
    assert.deepEqual(['mode','q','agency','page','company_page'].map(k => params.get(k)),
                     ['agency','서울 &',name,'2','2']);
    const count = ui.pushed.length;
    await ui.restore(search);
    assert.equal(ui.pushed.length, count);
    assert.equal(ui.elements['award-query'].value, '서울 &');
    finish(response(page));
    await old;
    assert.match(ui.html(), /서울시/);
    assert.doesNotMatch(ui.html(), /부린/);
});

test('copy or refresh loads the selected company and returns to the right results page', async () => {
    const urls = [];
    const ui = setup(async url => { urls.push(url); return response({...page,total:4,summary:company,
        companies:[company],company_total:4,company_page:3,
        by_year:[],top_agencies:[],top_classifications:[],items:[]}); },
        '?mode=company&q=부린&bizno=1088197749&page=3&list_page=2');
    await new Promise(resolve => setImmediate(resolve));
    assert.match(urls[0], /company\/1088197749\?.*page=3/);
    assert.equal(ui.pushed.length, 0);
    assert.match(ui.html(), /부린/);
    await ui.click({back:'1'});
    assert.equal(new URLSearchParams(ui.pushed.at(-1)).get('page'), '2');
    await ui.click({bizno:company.bizno});
    assert.equal(new URLSearchParams(ui.pushed.at(-1)).get('bizno'),company.bizno);
    await ui.restore('?mode=agency&agency=서울시&page=2&company_page=3');
    assert.equal(ui.elements['award-mode'].value,'agency');
    assert.match(urls.at(-1), /agency\?.*company_page=3/);
});

test('a copied agency link past the last page recovers both lists without a new history entry', async () => {
    const ui = setup(async url => {
        const params = new URL(url, 'https://local').searchParams;
        const page = Number(params.get('page')), company_page = Number(params.get('company_page'));
        return response({page,company_page,total:1,company_total:2,per_page:1,
            summary:{contract_count:1,award_count:0,total_amount:100},
            companies:company_page === 2 ? [company] : [],
            items:page === 1 ? [{kind:'contract',name:'마지막 계약',parties:[]}] : []});
    });
    await ui.restore('?mode=agency&q=서울&agency=서울시&page=7&company_page=3');
    assert.equal(ui.pushed.length, 0);
    assert.equal(ui.replaced.length, 1);
    const params = new URLSearchParams(ui.replaced[0]);
    assert.deepEqual([params.get('page'),params.get('company_page')], ['1','2']);
    assert.match(ui.html(), /마지막 계약/);
    assert.match(ui.html(), /부린/);
});

test('company and agency links switch modes and browser back restores the original search', async () => {
    const ui = setup(async () => response({...page,summary:company,by_year:[],top_agencies:[],
        top_classifications:[],companies:[company],company_total:1,company_page:1,
        items:[{kind:'contract',agencies:['서울시'],participation:'단독',amount:1000}]}));
    await ui.submit('부린');
    await ui.click({bizno:company.bizno});
    const original = ui.pushed.at(-1);
    await ui.click({agency:'서울시'});
    assert.equal(ui.elements['award-mode'].value, 'agency');
    assert.equal(new URLSearchParams(ui.pushed.at(-1)).get('agency'), '서울시');
    await ui.click({bizno:company.bizno});
    assert.equal(ui.elements['award-mode'].value, 'company');
    await ui.restore(original);
    assert.equal(ui.elements['award-query'].value, '부린');
    assert.match(ui.html(), /data-agency="서울시"/);
});

test('admin coverage loads only when expanded and shows gaps and failures', async () => {
    let requests = 0;
    const fields = {'award-log':{open:false}, 'award-coverage':{}};
    const document = {getElementById:id => fields[id], addEventListener() {}};
    const entry = {event_range:['2026-12-02','2026-12-23'],ranges:[['2026-12-01','2026-12-07'],['2026-12-15','2026-12-21']],
        done:2,partial:1,last_run:{started_at:'2026-12-22',status:'partial',new_rows:10,rows_saved:25},
        last_error:'HTTP 429'};
    const contract = {...entry, settled_short:2, short_range:[1,3], unparsed_rows:3, last_error:'drift', last_run:{...entry.last_run, skipped_rows:1}};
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
    assert.match(fields['award-coverage'].textContent, /실적일 2026-12-02 ~ 2026-12-23/);
    assert.match(fields['award-coverage'].textContent, /중복.*1~3건.*2곳.*정상/);
    assert.match(fields['award-coverage'].textContent, /미판독 계약 3건/);
    assert.match(fields['award-coverage'].textContent, /건너뛴 항목 1건/);
    assert.match(fields['award-coverage'].textContent, /저장한 건수가.*다음 수집 때 다시 확인합니다/);
    assert.doesNotMatch(fields['award-coverage'].textContent, /drift/);
});

test('unpublished consortium total leads, earlier share and other linked members are explicit', async () => {
    const summary = {...company, total_amount:null, unknown_count:1, unknown_amount:100000000};
    const partners = Array.from({length:5}, (_, i) => ({name:'<동료'+i+'>',bizno:String(200+i)}));
    const ui = setup(async () => response({...page,summary,by_year:[],top_agencies:[],top_classifications:[],
        items:[{kind:'contract',amount:100000000,participation:'분담',share:null,partners}]}));
    await ui.click({bizno:company.bizno});
    assert.doesNotMatch(ui.html(), /확인된 업체 몫 —|지분 미상/);
    assert.match(ui.html(), /<strong>지분 미공개 1건 · 공동수급체 전체 계약 금액 1억/);
    assert.match(ui.html(), /이 업체의 몫은 공개되지 않았습니다/);
    assert.match(ui.html(), /분담 · 지분 미공개/);
    const [visible, hidden] = ui.html().split('<details');
    assert.match(visible, /data-bizno="202".*동료2/);
    assert.doesNotMatch(visible, /동료3|<동료/);
    assert.match(hidden, /2곳 더 보기/);
    assert.match(hidden, /data-bizno="204".*&lt;동료4&gt;/);
    await ui.click({bizno:'204'});
    assert.equal(new URLSearchParams(ui.pushed.at(-1)).get('bizno'), '204');
});

test('award-only agency and count appear above rows and multiple winners and share source are labelled', async () => {
    const ui = setup(async url => response({...page,summary:{...company,contract_count:url.includes('999') ? 0 : 1},
        by_year:[],top_agencies:[{name:'낙찰기관',count:1}],top_classifications:[],
        items:url.includes('999') ? [{kind:'award',multi_winner:true,name:'입찰'}] :
            [{kind:'contract',share:60,share_inferred:true,participation:'공동'}]}));
    await ui.click({bizno:'999'});
    assert.match(ui.html(), /낙찰 1건[\s\S]*주요 수요기관[\s\S]*data-agency="낙찰기관"[\s\S]*복수 낙찰/);
    await ui.click({bizno:company.bizno});
    assert.ok(ui.html().includes('지분 60% (이전 차수 기준)'));
    assert.doesNotMatch(ui.html(), /복수 낙찰/);
});

test('filters round trip through search, details, both pagers, empty result and history', async () => {
    const urls = [];
    const ui = setup(async url => {
        const p = new URL(url,'https://local').searchParams;
        urls.push(p);
        return response({...page,total:p.get('min_amount') === '50' ? 0 : 8,summary:company,
            company_total:8,company_page:Number(p.get('company_page') || 1),
            by_year:[],top_agencies:[],top_classifications:[],companies:[company]});
    });
    await ui.submit('부린');
    const year = ui.elements['award-year'], amount = ui.elements['award-min-amount'];
    year.value = '2025';
    await year.change();
    await ui.click({page:'2'});
    assert.equal(ui.elements['award-results'].scroll.block, 'start');
    await ui.click({bizno:company.bizno});
    await ui.click({agency:'서울시'});
    await ui.click({page:'3'});
    await ui.click({companyPage:'2'});
    amount.value = '5';
    await amount.change();
    const address = ui.pushed.at(-1);
    for (const params of [new URLSearchParams(address), urls.at(-1)]) {
        assert.deepEqual(['year','min_amount','page','company_page'].map(k => params.get(k)), ['2025','5','1','1']);
    }
    amount.value = '50';
    await amount.change();
    assert.equal(ui.elements['award-filters'].hidden, false);
    assert.match(ui.elements['award-status'].textContent, /조건/);
    await ui.restore(address);
    assert.deepEqual([year.value, amount.value], ['2025','5']);
    await ui.click({back:'1'});
    assert.equal(urls.at(-1).get('min_amount'), '5');
    await ui.submit('새 검색');
    assert.equal(urls.at(-1).has('year'), false);
});

test('agency ranking sort is in the URL, survives paging and only resets ranking page', async () => {
    const urls = [];
    const ui = setup(async url => {
        const params = new URL(url,'https://local').searchParams;
        urls.push(params);
        return response({...page, total:23, page:Number(params.get('page')),summary:company,companies:[company],
            company_page:Number(params.get('company_page')),company_total:5,items:[]});
    });
    await ui.restore('?mode=agency&agency=서울시&page=3&company_page=2&year=2026&min_amount=5');
    assert.match(ui.html(), /계약 건수순/);
    assert.match(ui.html(), /금액순/);
    await ui.click({sort:'amount'});
    for (const params of [urls.at(-1),new URLSearchParams(ui.pushed.at(-1))]) {
        assert.deepEqual(['sort','page','company_page','year','min_amount'].map(k => params.get(k)),
            ['amount','3','1','2026','5']);
    }
    await ui.click({companyPage:'2'});
    assert.equal(urls.at(-1).get('sort'),'amount');
    await ui.restore(ui.pushed.at(-1));
    assert.match(ui.html(), /data-sort="amount" aria-pressed="true"/);
    await ui.click({sort:'count'});
    assert.equal(urls.at(-1).get('sort'),'count');
});

test('CSV links export selected filters and list types with no page offset', async () => {
    const ui = setup(async () => response({...page, total:7000,summary:company, by_year:[],
        top_agencies:[],top_classifications:[],companies:[company],company_total:1,company_page:1}));
    const links = () => [...ui.html().matchAll(/href="([^"]*export=[^"]*)"/g)]
        .map(m => new URL(m[1].replaceAll('&amp;','&'),'https://local'));
    for (const [query, suffix] of [['mode=company&q=서울%26시','companies'],['mode=agency&q=서울','agencies'],
        ['mode=company&bizno=1088197749','company/1088197749'],['agency=서울시&sort=amount','agency']]) {
        await ui.restore('?' + query + '&min_amount=5&year=2026&page=2');
        const [first, ranking] = links();
        assert.equal(first.pathname,'/api/awards/' + suffix);
        assert.equal(first.searchParams.get('year'),'2026');
        assert.equal(first.searchParams.get('min_amount'),'5');
        assert.equal(first.searchParams.has('page'),false);
        assert.match(ui.html(),/5,000/);
        if (suffix === 'companies') assert.equal(first.searchParams.get('q'),'서울&시');
        if (suffix === 'agency') {
            assert.equal(ranking.searchParams.get('sort'),'amount');
            assert.equal(ranking.searchParams.get('export'),'ranking');
        }
    }
});

test('one visible line and a closed guide explain amounts before searching', () => {
    const html = fs.readFileSync(path.resolve(__dirname,'../templates/awards.html'),'utf8');
    const [visible, guide] = html.split('<details>');
    assert.match(visible, /<\/fieldset>[\s\S]*업체 합계에는 확인된 몫만/);
    assert.doesNotMatch(visible, /지분 반영 금액|최신 차수/);
    assert.match(guide, /숫자 읽는 법[\s\S]*최신 차수[\s\S]*지분 반영 금액[\s\S]*3천만 원[\s\S]*<\/details>/);
});

test('per-kind coverage, combined project prices and agency activity are visible', async () => {
    const data = {...page,summary:company,by_year:[],top_agencies:[],top_classifications:[],
        companies:[company],company_total:1,company_page:1,coverage:{contract:'2026-06',award:'2022-01'},
        items:[{kind:'contract', name:'사업', amount:99672228, award:{amount:99672220,date:'2026-02-01'}}]};
    const ui = setup(async url => response(url.includes('/agencies?') ?
        {...page,items:[{name:'서울',award_count:12,contract_count:0}]} : data));
    await ui.restore('?mode=agency&q=서울');
    assert.match(ui.html(), /낙찰 12건 · 계약 0건/);
    await ui.click({agency:'서울'});
    assert.match(ui.html(), /업체 순위[\s\S]*계약 2026-06 이후 · 낙찰 2022-01 이후/);
    for (const url of ['?agency=서울','?bizno=1088197749']) {
        await ui.restore(url);
        if (url.includes('agency')) assert.match(ui.html(), /계약 2026-06 이후 · 낙찰 2022-01 이후/);
        else assert.match(ui.html(), /낙찰 1건 · 2022-01~[\s\S]*계약 1건 · 2026-06~/);
        for (const value of ['낙찰 → 계약','99,672,220원','99,672,228원']) assert.ok(ui.html().includes(value));
    }
});

test('zero-result suggestions preserve search mode and escape unusual names', async () => {
    const ui = setup(async () => response({total:0,items:[],range:'2026',suggestions:['(재)<광주>&산업']}));
    for (const mode of ['agency','company']) {
        await ui.restore('?mode=' + mode + '&q=광주');
        assert.match(ui.html(), /혹시 이 (기관|업체)인가요/);
        assert.ok(ui.html().includes('&lt;광주&gt;&amp;산업'));
        assert.ok(!ui.html().includes('<광주>'));
        assert.ok(ui.html().includes('mode=' + mode));
    }
});

test('title mode validates input and keeps event rows, links, coverage, filters and CSV through paging', async () => {
    const urls = [];
    const ui = setup(async url => {
        const endpoint = new URL(url, 'https://local');
        urls.push(endpoint);
        const merged = {kind:'contract',name:'<교육>',agencies:['강남'],amount:1600,
            award:{company_name:'회사1',bizno:'101',date:'2024-05-15',amount:1500},
            parties:[{name:'회사2',bizno:'102',participation:'단독'}]};
        return response({...page,page:Number(endpoint.searchParams.get('page')),total:3,
            coverage:{award:'2022-02',contract:'2024-01'},items:[merged,{kind:'award',company_name:'회사3',bizno:'103'}]});
    });
    await ui.mode('title');
    await ui.submit('  가  ');
    assert.equal(urls.length, 0);
    assert.match(ui.elements['award-status'].textContent, /2글자/);
    await ui.restore('?mode=title&q=교육+%26+영어&year=2024&min_amount=5');
    assert.equal(ui.elements['award-mode'].value, 'title');
    assert.equal(ui.elements['award-query'].value, '교육 & 영어');
    assert.equal(ui.elements['award-title-filter'].hidden, true);
    assert.equal(urls.at(-1).pathname, '/api/awards/projects');
    for (const text of ['낙찰 → 계약', '&lt;교육&gt;', '회사1', '회사2', '회사3', '2022-02', '2024-01', 'data-agency="강남"']) {
        assert.ok(ui.html().includes(text), text);
    }
    await ui.click({page:'2'});
    const link = ui.html().match(/href="([^"]*export=csv[^"]*)"/)[1].replaceAll('&amp;', '&');
    const csv = new URL(link, 'https://local');
    assert.equal(csv.pathname, '/api/awards/projects');
    assert.equal(csv.searchParams.has('page'), false);
    assert.equal(urls.at(-1).searchParams.get('page'), '2');
    for (const params of [csv.searchParams,urls.at(-1).searchParams,new URLSearchParams(ui.pushed.at(-1))]) {
        assert.deepEqual(['q','year','min_amount'].map(k => params.get(k)), ['교육 & 영어','2024','5']);
    }
});

test('agency title filter scopes both lists, resets both pages, and stays editable even on zero', async () => {
    const urls = [];
    const ui = setup(async url => {
        const params = new URL(url, 'https://local').searchParams;
        urls.push(params);
        return response({...page,total:params.get('title') === '없음' ? 0 : 8,summary:company,
            companies:[company],company_total:6,company_page:Number(params.get('company_page'))});
    });
    await ui.restore('?mode=agency&q=서울&agency=서울시&year=2024&page=3&company_page=2&sort=amount');
    const form = ui.elements['award-title-filter'], input = ui.elements['award-title'];
    assert.equal(form.hidden, false);
    const filter = value => { input.value = value; return form.submit({preventDefault() {}}); };
    await filter(' 가 ');
    assert.equal(urls.length, 1);
    assert.equal(input.focused, true);
    await filter(' 가 나 ');
    const address = ui.pushed.at(-1);
    for (const params of [urls.at(-1),new URLSearchParams(address)]) {
        assert.deepEqual(['title','page','company_page','year','sort'].map(k => params.get(k)),['가 나','1','1','2024','amount']);
    }
    const csv = [...ui.html().matchAll(/href="([^"]*export=[^"]*)"/g)]
        .map(m => new URL(m[1].replaceAll('&amp;', '&'), 'https://local').searchParams);
    assert.deepEqual(csv.map(p => [p.get('export'),p.get('title')]), [['csv','가 나'],['ranking','가 나']]);
    await ui.click({companyPage:'2'});
    assert.equal(urls.at(-1).get('title'), '가 나');
    await filter('없음');
    assert.equal(form.hidden, false);
    assert.match(ui.elements['award-status'].textContent, /사업명/);
    await filter('');
    assert.equal(urls.at(-1).has('title'), false);
    await ui.restore(address);
    assert.equal(input.value, '가 나');
    await ui.mode('company');
    assert.equal(form.hidden, true);
    assert.equal(urls.at(-1).has('title'), false);
});

test('company headline separates whole award amounts from known shares and dates, even for a merged row', async () => {
    const ui = setup(async url => response({...page,total:1,summary:{...company,award_amount:1750000000},
        coverage:url.includes('999') ? null : {award:'2021-12',contract:'2026-06'},
        event_ranges:{award:['2020-04-19','2026-02-03'],contract:['2023-05-02','2026-02-05']},
        by_year:[],top_agencies:[],top_classifications:[],
        items:[{kind:'contract',name:'교육',amount:1200,award:{amount:1750000000}}]}));
    await ui.click({bizno:company.bizno});
    const headline = () => ui.html().split('id="award-events"')[0].replace(/<[^>]+>/g, '').replace(/\s+/g, ' ');
    assert.match(headline(), /낙찰 금액 합계 .*1,750,000,000원.*낙찰 1건.*2021-12~/);
    assert.match(headline(), /계약 중 확인된 업체 몫 720원.*2026-06~/);
    assert.match(headline(), /과거 계약.*채우/);
    assert.doesNotMatch(headline(), /1,750,000,720|2020-04|2023-05/);
    await ui.click({bizno:'999'});
    assert.match(headline(), /2020-04~.*2023-05~/);
    assert.doesNotMatch(headline(), /과거 계약.*채우/);
});

test('a single agency search opens its own page without trapping back navigation', async () => {
    const urls = [];
    const ui = setup(async url => {
        const endpoint = new URL(url, 'https://local');
        urls.push(endpoint);
        if (endpoint.pathname.endsWith('agencies')) {
            return response({...page,total:1,items:[{name:'서울 & 교육청',contract_count:2}]});
        }
        return response({...page,summary:company,companies:[company],company_total:1,company_page:1});
    });
    await ui.restore('?mode=agency&q=서울&year=2024&min_amount=1');
    assert.deepEqual(urls.map(x => x.pathname), ['/api/awards/agencies','/api/awards/agency']);
    assert.deepEqual(['name','year','min_amount'].map(k => urls[1].searchParams.get(k)), ['서울 & 교육청','2024','1']);
    assert.match(ui.html(), /서울 &amp; 교육청[\s\S]*업체 순위/);
    assert.equal(ui.pushed.length, 0);
    assert.equal(new URLSearchParams(ui.replaced[0]).get('agency'), '서울 & 교육청');
    if (ui.html().includes('data-back=')) {
        await ui.click({back:'1'});
        assert.equal(urls.length, 3);
        assert.match(ui.html(), /data-agency="서울 &amp; 교육청"/);
    }
});

test('사업명 목록에서 상세를 열고 검색 결과로 돌아오면 원래 검색어와 쪽을 복원한다', async () => {
    const urls = [];
    const ui = setup(async url => {
        const endpoint = new URL(url, 'https://local');
        urls.push(endpoint);
        if (endpoint.pathname.endsWith('projects')) {
            return response({...page, page:2, items:[{kind:'award', name:'교육 운영', bizno:company.bizno}]});
        }
        return response({...page, summary:company, companies:[company], company_total:1, company_page:1,
            by_year:[], top_agencies:[], top_classifications:[]});
    });
    for (const target of [{bizno:company.bizno}, {agency:'서울시'}]) {
        await ui.restore('?mode=title&q=교육+운영&page=2&year=2026&min_amount=1');
        await ui.click(target);
        await ui.restore(ui.pushed.at(-1));
        await ui.click({back:'1'});
        const last = urls.at(-1);
        assert.equal(last.pathname, '/api/awards/projects');
        assert.deepEqual(['q','page','year','min_amount'].map(k => last.searchParams.get(k)),
            ['교육 운영','2','2026','1']);
    }
});


test('사업명으로 거른 기관에 낙찰만 있으면 낙찰 합계를 표시하고 계약 0건은 생략한다', async () => {
    const ui = setup(async () => response({...page,total:4,items:[{kind:'award',name:'교육',amount:1000}],
        summary:{contract_count:0,award_count:4,total_amount:null,award_amount:4006},
        companies:[{...company,contract_count:0,award_count:4}],company_total:1,company_page:1}));
    await ui.restore('?mode=agency&agency=서울&title=교육');
    assert.match(ui.html(), /낙찰 금액 합계 .*4,006원/);
    assert.match(ui.html(), /낙찰 4건/);
    assert.doesNotMatch(ui.html(), /계약 전체 금액|계약 0건/);
});
