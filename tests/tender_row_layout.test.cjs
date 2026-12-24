const test = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');

test('좁은 추천·검색 목록에서도 단위까지 금액 줄 안에 들어간다', async t => {
    let chromium;
    try { ({chromium} = require('playwright')); }
    catch { return t.skip('Playwright 미설치'); }
    const browser = await chromium.launch({executablePath: process.env.CHROME_PATH});
    t.after(() => browser.close());
    const page = await browser.newPage({offline: true});
    await page.setContent(`<style>*{box-sizing:border-box}body{margin:0}.px-4{padding:0 16px}.order-first{order:-1}</style>
        <main class="hs-main"><section class="hs-dash-main"><ul class="hs-list"></ul></section>
        <div id="search-results"><div id="results-container"></div></div></main>`);
    const file = name => path.join(__dirname, '../static', name);
    for (const name of ['style', 'hs-theme']) await page.addStyleTag({path:file('css/'+name+'.css')});
    for (const name of ['common', 'tender-row', 'search']) await page.addScriptTag({path:file('js/'+name+'.js')});
    await page.evaluate(() => {
        const rows = [70000000, 120000000, 300000000].map((estimated_price, id) => ({
            id, estimated_price, title:'교육 운영', agency:'이름이 매우 긴 교육사업 담당기관',
            source_site:'나라장터 API', created_at:new Date().toISOString(), days_left:2, other_sources:[{}],
        }));
        document.querySelector('.hs-list').innerHTML = rows.map(t => renderTenderRow(t,{dismiss:true})).join('');
        renderResults([...rows, {...rows[0], id:4, days_left:-1432}]);
    });
    for (const width of [320, 375, 640]) {
        await page.setViewportSize({width, height:812});
        const visible = await page.locator('.hs-row-price').evaluateAll(prices => prices.map(price => {
            const box = price.parentElement.getBoundingClientRect(), rect = price.getBoundingClientRect();
            return rect.right <= box.right && rect.bottom <= box.bottom && rect.right <= innerWidth
                ? price.textContent : '잘림';
        }));
        assert.deepEqual(visible, ['7,000만원','1.2억','3억','7,000만원','1.2억','3억','7,000만원'], width+'px');
    }
});

const fs = require('node:fs');
const vm = require('node:vm');

function renderers(tender) {
    const price = {};
    const ctx = vm.createContext({
        document: {addEventListener() {}, getElementById: id => id === 'headline-price' ? price : null},
        window: {addEventListener() {}}, DETAIL: tender,
        fetch: () => new Promise(() => {}),
    });
    for (const name of ['common', 'tender-row', 'review_tenders', 'bookmarks', 'detail']) {
        vm.runInContext(fs.readFileSync(path.join(__dirname, '../static/js', name + '.js'), 'utf8'), ctx);
    }
    return {ctx, price};
}

test('같은 배정예산이 상세·목록·검토·관심에서 같은 금액으로 반올림된다', () => {
    const tender = {id: 1, title: '용역', agency: '기관', estimated_price: 672727273, headline_price: 745934000};
    const {ctx, price} = renderers(tender);
    for (const html of [ctx.renderTenderRow(tender), ctx.renderReviewCard(tender), ctx.renderBookmarkRow(tender)]) {
        assert.match(html, />7\.5억</);
        assert.doesNotMatch(html, /6\.7억|7억 4593만원/);
    }
    assert.equal(price.textContent, '7.5억');
});

test('마감이 없을 때 개찰·제안서 일정을 기한으로 세지 않고 구분한다', () => {
    const {ctx} = renderers({});
    const now = new Date('2026-11-15T10:00:00+09:00');
    const tender = {id: 1, title: '용역', agency: '기관', days_left: null,
        alternate_date: {label: '개찰', date: '2027-02-17T13:30:00'}};
    assert.equal(ctx.hsDday(tender, now).label, '개찰 2027/02/17');
    assert.match(ctx.renderReviewCard(tender), /개찰 .*02\/17/);
    assert.equal(ctx.hsDday({...tender, status: '취소공고'}, now).label, '취소');
    assert.equal(ctx.hsDday({...tender, deadline_date: '2026-11-16'}, now).label, 'D-1');
    tender.alternate_date = {label: '제안서 마감', date: '2026-05-14'};
    assert.equal(ctx.hsDday(tender, now).label, '제안서 마감 2026/05/14');
    tender.alternate_date.date = '2026-05-15';
    assert.equal(ctx.hsDday(tender, now).label, '제안서 마감 05/15');
});


test('추천 낱말·별표·모바일 알림은 좁은 화면에서 조작 영역을 가리지 않는다', async t => {
    let chromium;
    try { ({chromium} = require('playwright')); }
    catch { return t.skip('Playwright 미설치'); }
    const browser = await chromium.launch({executablePath: process.env.CHROME_PATH});
    t.after(() => browser.close());
    const page = await browser.newPage({offline:true});
    const kpis = fs.readFileSync(path.join(__dirname, '../templates/dashboard.html'), 'utf8')
        .split('<aside')[1].split('<details')[0];
    const alert = fs.readFileSync(path.join(__dirname,'../templates/base.html'),'utf8')
        .match(/<aside id="memo-toast"[\s\S]*?<\/aside>/)[0].replace(' hidden ', ' ');
    await page.setContent('<style>*{box-sizing:border-box}body{margin:0}.fixed{position:fixed}</style>' +
        '<header class="hs-topbar"><button id="menu" style="height:50px">메뉴</button></header>' +
        '<main class="hs-main">' + alert + '<input id="date" type="date">' +
        '<div class="hs-dash"><aside' + kpis + '</aside>' +
        '<section class="hs-dash-main"><ul class="hs-list"></ul></section></div></main>' +
        '<button id="bottom" style="position:fixed;bottom:12px;right:12px;height:48px">검색</button>');
    await page.locator('#toast-memo-list').evaluate(el => { el.innerHTML = '<p>새 메모</p>'.repeat(10); });
    await page.addStyleTag({path:path.join(__dirname,'../static/css/hs-theme.css')});
    for (const name of ['common','tender-row']) {
        await page.addScriptTag({path:path.join(__dirname,'../static/js/' + name + '.js')});
    }
    await page.evaluate(() => {
        const t = {id:1, title:'AI 교육 운영', days_left:3, agency:'기관', business_type:'교육운영',
            score_matches:[{keyword:'AI'}, {keyword:'교육'}, {keyword:'사업운영과역량강화프로그램'}],
            score_breakdown:{type:25}, relevance_score:60.2};
        document.querySelector('.hs-list').innerHTML = renderTenderRow(t, {explain:true, dismiss:true});
    });
    for (const [width, height] of [[320,540], [375,812], [390,720], [740,320], [1280,800]]) {
        await page.setViewportSize({width,height});
        const rect = id => page.locator(id).boundingBox();
        const toast = await rect('#memo-toast'), bottom = await rect('#bottom');
        const menu = await rect('#menu'), date = await rect('#date');
        assert.ok(menu.y + menu.height <= toast.y && toast.y + toast.height <= date.y);
        assert.ok(toast.y + toast.height <= bottom.y && toast.x >= 0, JSON.stringify(toast));
        const newLabel = await page.locator('.hs-new-label').evaluate(el =>
            el.innerText.includes('어제부터') && el.scrollWidth <= el.clientWidth);
        assert.ok(newLabel, width + 'px 신규 공고 기간 잘림');
        const star = await rect('.hs-star');
        const chips = await page.locator('.hs-match-word').evaluateAll(items =>
            items.map(item => item.getBoundingClientRect().right));
        assert.equal(chips.length, 3);
        assert.ok(chips.every(right => right <= star.x), JSON.stringify({width,chips,star}));
    }
});

test('관심공고 기준을 넘은 응답에서만 한 번 알리고 가산점 적용 범위를 안내한다', async () => {
    const {ctx} = renderers({id:3});
    const alerts = [];
    ctx.alert = text => alerts.push(text);
    const results = [{bookmarked:true,score_notice:'기준 변경'}, {bookmarked:true}];
    ctx.fetch = async () => ({ok:true, json:async()=>results.shift()});
    const button = {classList:{toggle(){}},setAttribute(){},querySelector(){}};
    await ctx.hsToggleBookmark(3,button);
    await ctx.hsToggleBookmark(4,button);
    assert.deepEqual(alerts,['기준 변경']);
    const menu = ctx.labelDropdown(3,'executable');
    assert.ok(menu.includes('수행 가능 (+15점)'));
    assert.match(menu,/관심공고 목록에서만/);
    assert.match(menu,/aria-describedby="bookmark-label-help"/);
});

test('390px에서도 내 검토는 한 줄이고 긴 결과와 메뉴 숫자는 화면에 들어간다', async t => {
    let chromium;
    try { ({chromium} = require('playwright')); }
    catch { return t.skip('Playwright 미설치'); }
    const browser = await chromium.launch({executablePath: process.env.CHROME_PATH});
    t.after(() => browser.close());
    const page = await browser.newPage({offline:true, viewport:{width:390, height:720}});
    const read = file => fs.readFileSync(path.join(__dirname, '..', 'templates', file), 'utf8');
    const review = read('detail.html').match(/<div class="hs-review hs-dj-review">[^]*?<\/div>\s*<\/div>/)[0];
    const menu = read('base.html').match(/<button id="mobile-menu-btn"[^]*?<\/button>/)[0].replace(/{%.*?%}/g, '');
    await page.setContent('<style>*{box-sizing:border-box}.hidden{display:none}body{margin:0}</style>' +
        '<div class="hs-topbar-inner"><div style="flex:1"></div>' + menu + '</div>' +
        '<main class="hs-main"><aside class="hs-dhero-side"><div class="hs-panel">' + review + '</div></aside></main>');
    await page.addStyleTag({path:path.join(__dirname,'../static/css/hs-theme.css')});
    await page.addScriptTag({path:path.join(__dirname,'../static/js/common.js')});
    await page.evaluate(() => {
        document.getElementById('review-btn').textContent = '자격 불가 · 업종 제한, 규모 제한, 실적 제한, 직접생산확인증명서 필요 ▾';
        updateMemoBadge(1204);
    });
    const lines = await page.locator('.hs-dj-l').evaluate(label => {
        const range = document.createRange();
        range.selectNodeContents(label);
        return range.getClientRects().length;
    });
    assert.equal(lines, 1);
    const result = await page.locator('#review-btn').boundingBox();
    assert.ok(result.x + result.width <= 390);
    const badge = await page.locator('#mobile-menu-btn .hs-count').boundingBox();
    assert.ok(badge && badge.y >= 0 && badge.x + badge.width <= 390);
    assert.equal(await page.locator('#mobile-menu-btn').getAttribute('aria-label'), '메뉴, 미열람 검토공고 1,204건');
    await page.evaluate(() => updateMemoBadge(0));
    assert.equal(await page.locator('#mobile-menu-btn .hs-count').isVisible(), false);
});


test('새 메모가 와도 닫은 항목은 다시 그리지 않고 미열람 배지는 유지한다', async () => {
    const layout = fs.readFileSync(path.join(__dirname, '../templates/base.html'), 'utf8');
    const code = layout.split('const memoToastKey = ')[1].split('</script>')[0];
    const store = new Map();
    const first = {memo_id:8,tender_id:1,created_at:'2026-12-23T01:02:00Z',content_preview:'이전메모'};
    const next = {...first,memo_id:9,tender_id:2,content_preview:'신규메모'};
    async function visit(id, tenders) {
        const elements = {};
        function get(key) {
            return elements[key] ??= {hidden:true, style:{}, setAttribute(){}, classList:{
                add(){get(key).hidden=true}, remove(){get(key).hidden=false}, toggle(){}}};
        }
        const ctx = vm.createContext({document:{getElementById:get},
            localStorage:{getItem:k=>store.get(k),setItem:(k,v)=>store.set(k,v)},
            fetch:async()=>({ok:true,json:async()=>({count:tenders.length,tenders})}),setTimeout:fn=>fn()});
        vm.runInContext(fs.readFileSync(path.join(__dirname,'../static/js/common.js'),'utf8'),ctx);
        vm.runInContext("const memoToastKey = 'memoToastDismissed_u" + id + "';" +
            code.slice(code.indexOf(';') + 1).replaceAll('{{ g.user.id }}', String(id)), ctx);
        await new Promise(setImmediate);
        return {get,close:ctx.dismissMemoToast};
    }
    const a = await visit(1,[first]);
    assert.equal(a.get('memo-toast').hidden, false);
    a.close();
    assert.equal((await visit(1,[first])).get('memo-toast').hidden,true);
    assert.equal((await visit(2,[first])).get('memo-toast').hidden,false);
    const b = await visit(1,[next, first]);
    assert.match(b.get('toast-memo-list').innerHTML,/신규메모/);
    assert.doesNotMatch(b.get('toast-memo-list').innerHTML,/이전메모/);
    assert.equal(b.get('memo-badge').textContent,'2');
    b.close();
    assert.equal((await visit(1,[first])).get('memo-toast').hidden,true);
});
