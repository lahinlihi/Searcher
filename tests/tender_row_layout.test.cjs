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
