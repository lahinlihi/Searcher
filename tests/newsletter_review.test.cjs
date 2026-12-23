const test = require('node:test');
const assert = require('node:assert/strict');
const vm = require('node:vm');
const fs = require('node:fs');
const path = require('node:path');

test('일괄 승인은 보이는 대기 중 검사 통과분만 호출한다', async () => {
    const calls = [];
    const context = vm.createContext({
        document: {addEventListener() {}, getElementById() {return {}}},
        record: url => calls.push(url),
    });
    vm.runInContext(fs.readFileSync(path.join(__dirname, '../static/js/newsletter_review.js'), 'utf8'), context);
    await vm.runInContext(`
        FOCUS = {focus: {enabled:true, queries:['채용'], count:3}};
        ITEMS = ['pending','skipped','pending','approved','pending'].map((status,id) =>
            ({id, status, lint_ok:id!==2}));
        api = async url => record(url);
        edited = () => false;
        toast = refreshSummary = render = () => {};
        approveAll()
    `, context);
    assert.deepEqual(calls, ['/api/newsletter/insight/0/status']);
});
