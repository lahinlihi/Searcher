// 같은 두 기간의 공개 집계만 사용한다. 대분류와 이름이 같은 다른 업무의 경로를 분리한다.
window.trendWork = (() => {
    'use strict';
    const q = new URLSearchParams(location.search);
    const options = [['large', '대분류'], ['middle', '중분류'], ['detail', '세부분류']];
    let level = options.find(([key]) => key === q.get('level'))?.[0] || 'middle';
    let sort = q.get('sort') === 'count' ? 'count' : 'growth';
    let parent = q.get('parent') || '', branch = q.get('branch') || '';
    const num = n => n.toLocaleString('ko-KR');
    const matches = (path, prefix) => prefix.every((part, i) => path[i] === part);
    const gain = row => row.count - row.previous;

    function params(out) {
        out.set('level', level);
        out.set('sort', sort);
        if (level !== 'large' && parent) out.set('parent', parent);
        if (level === 'detail' && parent && branch) out.set('branch', branch);
    }

    function set(key, value) {
        if (key === 'level') level = value;
        if (key === 'sort') sort = value;
        if (key === 'parent') {
            parent = value;
            branch = '';
        }
        if (key === 'branch') branch = value;
    }

    function open(path) {
        level = options[path.length - 1][0];
        parent = path.length > 1 ? path[0] : '';
        branch = path.length > 2 ? path[1] : '';
    }

    function select(key, label, names, value) {
        return `<select data-work="${key}" aria-label="${label} 선택">
            <option value="">전체 ${label}</option>${names.map(n =>
                `<option value="${safeHtml(n)}" ${n === value ? 'selected' : ''}>${safeHtml(n)}</option>`
            ).join('')}</select>`;
    }

    function table(report) {
        const groups = report.work_groups;
        const large = report.fields.map(row => ({...row, path: [row.name]}));
        const depth = options.findIndex(([key]) => key === level) + 1;
        const fields = large.map(r => r.name);
        if (!fields.includes(parent)) parent = '';
        const mids = groups.filter(g => g.path.length === 2 && g.path[0] === parent);
        if (!mids.some(g => g.path[1] === branch)) branch = '';
        const prefix = depth === 1 || !parent ? [] : depth === 3 && branch ? [parent, branch] : [parent];
        const base = prefix.length === 2 ? mids.find(g => g.path[1] === branch)
            : prefix.length ? large.find(r => r.name === parent) : {count: report.total, previous: report.previous};
        const rows = depth === 1 ? large : groups.filter(g => g.path.length === depth && matches(g.path, prefix))
            .map(g => ({...g, name: g.path.at(-1),
                share: report.total ? 100 * g.count / report.total : null,
                previous_share: report.previous ? 100 * g.previous / report.previous : null}));
        rows.sort((a, b) => (sort === 'growth' ? gain(b) - gain(a) : 0) ||
            b.count - a.count || a.name.localeCompare(b.name, 'ko'));
        const buttons = options.map(([key, label]) =>
            `<button type="button" data-work="level" value="${key}" aria-pressed="${key === level}">${label}</button>`);
        const selectors = [depth > 1 ? select('parent', '대분류', fields, parent) : '',
            depth === 3 && mids.length ? select('branch', '중분류', mids.map(g => g.path[1]), branch) : '',
            `<select data-work="sort" aria-label="업무 정렬">
                <option value="growth" ${sort === 'growth' ? 'selected' : ''}>증가 폭순</option>
                <option value="count" ${sort === 'count' ? 'selected' : ''}>공고 수순</option>
            </select>`];
        let scope = '항목을 선택하면 하위 업무의 증감과 실제 공고를 볼 수 있습니다.';
        if (depth > 1) {
            const sum = key => rows.reduce((total, row) => total + row[key], 0);
            const now = sum('count'), old = sum('previous');
            scope = `나라장터 공식 ${options[depth - 1][1]} 기준 · 직전 ${num(old)}건 → 이번 ${num(now)}건`;
            if (base.count > now || base.previous > old) {
                scope += `<br>이 단계의 분류가 없는 공고는 직전 ${num(base.previous - old)}건, 이번 ${num(base.count - now)}건입니다. 대분류에 포함됩니다.`;
            }
        }
        const html = `<section class="tw-panel" aria-label="업무별 증감">
            <div class="tw-controls"><h2>업무별 공고 추이</h2>
            <div class="td-period" role="group" aria-label="분류 단계">${buttons.join('')}</div>
            ${selectors.join('')}</div><p>${scope}</p></section>`;
        return {html, rows};
    }

    function children(report, row) {
        if (row.path.length >= 3) return [];
        return report.work_groups.filter(g => g.path.length === row.path.length + 1 && matches(g.path, row.path))
            .sort((a, b) => gain(b) - gain(a) || b.count - a.count);
    }

    // 최근 네 건이 같은 세부 업무에 몰려도 다른 업무의 사례를 먼저 한 건씩 보여 준다.
    function examples(row, parts) {
        const first = parts.flatMap(g => g.samples.slice(0, 1));
        const unique = new Map([...first, ...row.samples].map(item => [item.id, item]));
        return [...unique.values()].slice(0, 4);
    }

    function breakdown(row, parts, delta) {
        if (row.path.length >= 3) return '';
        if (!parts.length) return '<p>공식 하위 분류가 없는 분야입니다.</p>';
        const hidden = row.count - parts.reduce((s, p) => s + p.count, 0);
        const rows = parts.map(g => `<button type="button" data-open-work="${safeHtml(JSON.stringify(g.path))}">
            <b>${safeHtml(g.path.at(-1))}</b><span>${num(g.previous)} → ${num(g.count)}</span>
            ${delta(g.count, g.previous)}</button>`);
        return `<div class="tw-children"><h3>${options[row.path.length][1]}별 증감</h3>
            ${rows.slice(0, 6).join('')}${rows.length > 6 ?
                `<details><summary>${num(rows.length - 6)}개 더 보기</summary>${rows.slice(6).join('')}</details>` : ''}
            ${hidden ? `<p>이번 기간 하위 분류 없음 ${num(hidden)}건</p>` : ''}</div>`;
    }

    function issuers(row, delta) {
        if (row.path.length < 2) return '';
        const leader = row.leader;
        const note = `<p>발주처 ${num(row.previous_agencies)}곳 → ${num(row.agencies)}곳</p>`;
        if (!leader) return note;
        const rest = row.count - leader.count, old = row.previous - leader.previous;
        return note + `<div class="tw-issuer">
            <b>${leader.tied ? '공동 최다 발주처 중 한 곳' : '이번 최다 발주처'} · ${safeHtml(leader.name)}</b>
            <div><span>${num(leader.previous)}건 → ${num(leader.count)}건 · 이번 ${(leader.count * 100 / row.count).toFixed(1)}%</span>
            ${delta(leader.count, leader.previous)}</div>
            <div><span>이 기관 제외 · ${num(old)}건 → ${num(rest)}건</span>${delta(rest, old)}</div>
        </div>`;
    }

    return {table, children, breakdown, examples, issuers, params, set, open};
})();
