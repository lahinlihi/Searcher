// 키워드·예산과 무관한 전체 집계. 개인 데이터는 현재 로그인한 계정의 응답만 쓴다.
(() => {
    'use strict';
    const root = document.getElementById('trends');
    const content = root.querySelector('#td-content');
    const status = root.querySelector('#td-status');
    const common = root.querySelector('#td-common');
    const scope = root.querySelector('#td-scope');
    const modePanel = root.querySelector('#td-topics');
    const field = root.querySelector('#td-field');
    const topicSettings = root.querySelector('#td-topic-settings');
    const work = window.trendWork;
    let workTable;
    let selectedWork = [];
    const range = root.querySelector('#td-range-form');
    const from = root.querySelector('#td-start');
    const until = root.querySelector('#td-end');
    const invalid = root.querySelector('#td-range-error');
    const links = [...root.querySelectorAll('[data-view]')];
    const query = new URLSearchParams(location.search);
    const wide = matchMedia('(min-width: 900px)');
    let view = links.find(a => a.dataset.view === query.get('view'))?.dataset.view || 'overview';
    let days = query.get('days') === '30' ? '30' : '7';
    let mode = ['new', 'popular'].includes(query.get('mode')) ? query.get('mode') : 'rising';
    let selectedField = query.get('field') || '';
    let middle = query.get('middle') || '', detail = query.get('detail') || '';
    const topicPath = () => [selectedField, middle, detail].filter(Boolean);
    let period = null;
    if (query.has('start') || query.has('end')) {
        days = 'custom';
        period = {start: query.get('start') || '', end: query.get('end') || ''};
        from.value = period.start;
        until.value = period.end;
    }
    range.hidden = days !== 'custom';
    scope.value = ['direct', 'g2b'].includes(query.get('scope')) ? query.get('scope') : 'all';
    common.checked = query.get('common') !== '0';
    let matched = query.get('matched') === '1';
    let report, pending;
    const basisLabels = {official: '나라장터 공식', agency: '기관 분류', inferred: '제목 추정', unknown: '미분류'};
    const num = value => Number(value || 0).toLocaleString('ko-KR');
    const percent = value => value == null ? '—' : Number(value).toLocaleString('ko-KR', {maximumFractionDigits: 2}) + '%';
    const shortDate = iso => iso.slice(5).replace('-', '/');
    const delta = (value, previous) => {
        const n = value - previous;
        return `<span class="${n > 0 ? 'td-up' : 'td-down'}">${n > 0 ? '+' : ''}${num(n)}건</span>`;
    };

    function params() {
        const q = new URLSearchParams(period || {days});
        q.set('common', common.checked ? '1' : '0');
        q.set('scope', scope.value);
        if (matched) q.set('matched', '1');
        q.set('mode', mode);
        if (window.trendVisibility?.showAll) q.set('show_hidden', '1');
        if (selectedField) q.set('field', selectedField);
        if (middle) q.set('middle', middle);
        if (detail) q.set('detail', detail);
        return q;
    }

    function setControls() {
        const options = params();
        work?.params(options);
        const route = key => `?view=${key}&${options}`;
        for (const link of links) {
            const active = link.dataset.view === view;
            link.href = route(link.dataset.view);
            link.classList.toggle('active', active);
            if (active) link.setAttribute('aria-current', 'page');
            else link.removeAttribute('aria-current');
        }
        root.querySelectorAll('[data-days]').forEach(button => {
            button.setAttribute('aria-pressed', button.dataset.days === days);
            if (button.dataset.days === 'custom') button.setAttribute('aria-expanded', !range.hidden);
        });
        modePanel.hidden = topicSettings.hidden = view !== 'topics';
        modePanel.querySelectorAll('[data-mode]').forEach(button =>
            button.setAttribute('aria-pressed', button.dataset.mode === mode));
        history.replaceState(null, '', route(view));
    }

    function dailyChart(rows) {
        // 긴 기간은 시작일부터 7일 단위로 묶는다. 날짜별 값은 하단 표에 그대로 둔다.
        const step = rows.length > 30 ? 7 : 1;
        const groups = [];
        for (let i = 0; i < rows.length; i += step) {
            const part = rows.slice(i, i + step);
            const rangeOf = key => part.length === 1 ? part[0][key] : part[0][key] + ' ~ ' + part.at(-1)[key];
            const sum = key => part.reduce((n, row) => n + row[key], 0);
            groups.push({date: rangeOf('date'), previous_date: rangeOf('previous_date'),
                count: sum('count'), previous: sum('previous')});
        }
        const max = Math.max(0, ...groups.map(d => Math.max(d.count, d.previous)));
        const scale = max || 1;
        const labels = new Set(Array.from({length: 4}, (_, i) => Math.round(i * (groups.length - 1) / 3)));
        const columns = groups.map((d, i) => {
            const note = `${d.date} 공고 ${num(d.count)}건 / ${d.previous_date} 공고 ${num(d.previous)}건`;
            return `<div class="td-day" title="${safeHtml(note)}">
                <i style="height:${100 * d.count / scale}%"></i><i style="height:${100 * d.previous / scale}%"></i>
                ${groups.length <= 7 ? `<b style="bottom:${100 * Math.max(d.count, d.previous) / scale}%">${num(d.count)}</b>` : ''}
                ${labels.has(i) ? `<small>${safeHtml(shortDate(d.date.slice(0, 10)))}</small>` : ''}</div>`;
        });
        return `<div class="td-chart-wrap">
            <div class="td-legend">${step === 1 ? '일별 공고 수' : '7일 단위 공고 수'}
            <span>이번 기간</span><span>직전 기간</span>
            최대 ${num(max)}건 ${step > 1 && rows.length % step ? '· 마지막 ' + rows.length % step + '일' : ''}</div>
            <div class="td-chart" aria-hidden="true">${columns.join('')}</div></div>`;
    }

    // 현재 기간 상위 4개를 실제 건수로 그린다. 나머지와 미분류는 분모에서 빼지 않는다.
    function fieldMix(d) {
        if (!d.total) return '';
        const top = d.fields.filter(row => row.count > 0).slice(0, 4);
        let sum = 0;
        const stops = [];
        const legend = top.map((row, i) => {
            const start = sum;
            sum += row.count;
            stops.push(`var(--mix-${i}) ${100 * start / d.total}% ${100 * sum / d.total}%`);
            return `<button type="button" data-field-index="${i}" style="--key:var(--mix-${i})" aria-controls="td-evidence">
                <span>${safeHtml(row.name)}</span><b>${percent(row.share)}</b></button>`;
        });
        if (sum < d.total) {
            stops.push(`var(--hs-surface2) ${100 * sum / d.total}% 100%`);
            legend.push(`<div style="--key:var(--hs-surface2)"><span>그 외</span><b>${percent(100 * (d.total - sum) / d.total)}</b></div>`);
        }
        return `<section class="td-mix" aria-label="분야별 구성">
            <div class="td-ring" aria-hidden="true" style="background:conic-gradient(${stops.join(',')})"><b>분야 비중</b></div>
            <div class="td-mix-key">${legend.join('')}</div></section>`;
    }

    function summary(d) {
        if (view === 'topics') {
            const how = {
                popular: '제목에 해당 표현이 나온 공고가 많은 순입니다. 한 공고에서 같은 말은 한 번만 셉니다.',
                rising: '직전보다 공고 수와 비중이 함께 늘어난 표현을 비중 상승 폭 순으로 봅니다.',
                new: '직전 기간에 한 번도 없던 표현입니다. 과거에 반복됐던 사업도 포함될 수 있습니다.'
            };
            return `<div><b>${safeHtml(topicPath().join(' › ') || '전체 분야')} · 직전 ${num(d.topic_previous)}건 → 이번 ${num(d.topic_total)}건</b>
                ${middle || detail ? '<button type="button" class="hs-link tw-clear" data-clear-work>하위 분류 해제</button>' : ''}
                <p>${how[mode]} ${mode === 'popular' ? '' : '공고 5건, 발주처 3곳 이상을 표시합니다.'}</p></div>`;
        }
        if (view === 'interest') {
            return `<div><h2>이번 기간 공고 중 내가 담은 공고</h2>
                <div class="td-value">${num(d.bookmarked)}<span>건</span></div>
                <p>직전 ${num(d.previous_bookmarked)}건에서 ${delta(d.bookmarked, d.previous_bookmarked)} · 전체 ${num(d.total)}건과 비교</p>
                <p>담은 날짜와 관계없이 공고일로 비교합니다. <a class="hs-link" href="/bookmarks">관심공고 보기</a></p></div>`;
        }
        return `<div><h2>${d.coverage.applied ? '같은 조건의 공고' : '이 기간에 나온 공고'}</h2>
            <div class="td-value">${num(d.total)}<span>건</span></div>
            <p>직전 ${num(d.previous)}건 대비 ${delta(d.total, d.previous)}</p>
            <p>변경 반영 ${num(d.changed)}건 · 마감일 미확인 ${num(d.unknown_deadline)}건</p></div>${dailyChart(d.daily)}${fieldMix(d)}`;
    }

    function basisLine(counts) {
        return `<div class="td-basis">${Object.entries(basisLabels).map(([key, name]) =>
            `<span>${name} <b>${num(counts?.[key])}건</b></span>`).join('')}</div>`;
    }

    function counts(title, items, unit) {
        if (!items?.length) return '';
        return `<h3>${title}</h3><ul class="td-counts">${items.map(item =>
            `<li>${safeHtml(item.name)} <b>${num(item.count)}${unit}</b></li>`).join('')}</ul>`;
    }

    function samples(title, list) {
        if (!list.length) return '';
        return `<h3>${title}</h3>` + list.map(item =>
            `<a class="td-sample" href="${safeUrl(item.url)}" target="_blank" rel="noopener">
                ${safeHtml(item.title)} <span aria-label="새 창에서 열기">↗</span>
                <small>${safeHtml(item.agency || '발주처 미확인')}${item.source_site && item.source_site !== item.agency ?
                    ' · ' + safeHtml(item.source_site) : ''}${item.changed ? ' · 변경 반영' : ''}</small>
                <small class="td-origin">${safeHtml(basisLabels[item.basis] || '미분류')}
                ${safeHtml(item.original || item.evidence || '')}</small></a>`).join('');
    }

    function evidence(row) {
        const heading = (row.path?.length > 1 ? `<small class="tw-path">${safeHtml(row.path.slice(0, -1).filter(Boolean).join(' › '))}</small>` : '') +
            `<h2>${safeHtml(row.name)}</h2>`;
        const movement = `직전 ${num(row.previous)}건 → 이번 ${num(row.count)}건`;
        const market = `<p>${view === 'topics' && selectedField ? '선택한 분야' : '전체'}에서 차지한 비중 ${percent(row.previous_share)} → ${percent(row.share)}</p>`;
        if (view === 'topics') {
            const visible = ['유지관리', '유지보수'].filter(t => report.visibility.show_all || !report.visibility.hidden_topics.includes(t));
            return window.trendVisibility.topicHeading(row.name) + `<p>${movement} · 발주처 ${num(row.previous_agencies)}곳 → ${num(row.agencies)}곳</p>` + market +
                (row.maintenance && !visible.includes(row.name) ? `<p>이 중 ${num(row.maintenance)}건은 제목에 ‘${visible.join('’ 또는 ‘')}’가 있습니다.</p>` : '') +
                counts('함께 나온 표현', row.related, '건') + counts('주요 발주처', row.issuers, '건') +
                samples('발주처별 공고 예시', row.samples);
        }
        const saved = view === 'interest' ? `<p>내 관심공고에서 차지한 비중 ${percent(row.previous_bookmark_share)} → ${percent(row.bookmark_share)}</p>
            <p>내가 담은 공고 ${num(row.previous_bookmarked)}건 → ${num(row.bookmarked)}건</p>`
            + samples('내가 담은 예시', row.bookmark_samples) : '';
        const ids = new Set(view === 'interest' ? row.bookmark_samples.map(r => r.id) : []);
        const parts = view === 'overview' ? work.children(report, row) : [];
        const examples = parts.length ? work.examples(row, parts) : row.samples;
        return heading + `<p>${movement} · ${delta(row.count, row.previous)}</p>` + market +
            (row.basis ? basisLine(row.basis) : '') +
            (view === 'overview' ? work.issuers(row, delta) + work.breakdown(row, parts, delta) : '') +
            (row.count ? `<button type="button" class="td-explore" data-explore="${safeHtml(row.name)}">이 ${row.path?.length > 1 ? '업무' : '분야'}의 공고명 트렌드 보기 →</button>` : '') + saved +
            samples(parts.length ? '업무별 공고 예시' : row.path?.length > 1 ? '발주처별 공고 예시' : '전체 공고 예시', examples.filter(r => !ids.has(r.id))) +
            (row.count ? '' : '<p>이번 기간에는 이 분야 공고가 없습니다.</p>');
    }

    const rows = () => view === 'topics' ? report.topics : view === 'overview' ? workTable.rows : report.fields;
    function choose(index) {
        const buttons = content.querySelectorAll('[data-index]');
        if (!buttons[index]) return;
        buttons.forEach((button, i) => button.setAttribute('aria-pressed', i === index));
        const panel = content.querySelector('.td-evidence');
        panel.hidden = false;
        if (view === 'overview') selectedWork = rows()[index].path;
        panel.innerHTML = evidence(rows()[index]);
        // 작은 화면에서는 선택한 줄 바로 아래에서 근거 공고를 읽는다.
        if (wide.matches) content.querySelector('.td-matrix').append(panel);
        else buttons[index].after(panel);
    }

    function movementCell(row) {
        const change = row.count - row.previous;
        const rate = row.previous ? (change > 0 ? '+' : '') +
            (100 * change / row.previous).toLocaleString('ko-KR', {maximumFractionDigits: 1}) + '%' : '직전 없음';
        return delta(row.count, row.previous) + `<small class="tw-rate">${rate}</small>`;
    }

    function matrix() {
        if (!rows().length) {
            let message = '이 범위에 집계할 공고가 없습니다.';
            if (view === 'topics') {
                message = mode !== 'popular' && !report.topic_previous ?
                    '직전 기간에 비교할 공고가 없습니다.' : '지금 조건에 맞는 표현이 없습니다.';
            }
            const action = view === 'topics' && mode !== 'popular' ?
                '<button type="button" class="hs-link" data-mode="popular">자주 나온 말 보기</button>' :
                '기간이나 출처 조건을 바꿔 보세요.';
            if (view === 'overview' && report.fields.length) {
                return '<div class="hs-empty">선택한 범위에 공식 하위 분류가 없습니다. <button type="button" class="hs-link" data-work="level" value="large">대분류 보기</button></div>';
            }
            return `<div class="hs-empty">${message} ${action}</div>`;
        }
        const title = view === 'topics' ? '제목에 나온 표현' : view === 'interest' ? '분야별 비중 비교' : '분야별 공고 수';
        const columns = view === 'topics' ? ['주제', '공고 수', '증감', '발주처'] :
            view === 'interest' ? ['분야', '전체 비중', '관심 비중', '담은 수'] : ['분야·업무', '직전', '이번', '증감'];
        const list = rows().map((r, index) => {
            const cells = view === 'interest'
                ? [percent(r.share), percent(r.bookmark_share), num(r.bookmarked)]
                : view === 'overview' ? [num(r.previous), num(r.count), movementCell(r)]
                    : [num(r.count), delta(r.count, r.previous), num(r.agencies) + '곳'];
            return `<button type="button" data-index="${index}" class="td-row" aria-controls="td-evidence">
                <b>${r.path?.length > 1 ? `<small class="tw-path">${safeHtml(r.path.slice(0, -1).filter(Boolean).join(' › '))}</small>` : ''}${safeHtml(r.name)}</b>${cells.map(c => `<span>${c}</span>`).join('')}</button>`;
        });
        return `<div class="td-matrix${view === 'overview' ? ' tw-matrix' : ''}"><div class="td-table">
            ${view === 'overview' ? '' : `<h2>${title}</h2><p>항목을 선택하면 실제 공고를 확인할 수 있습니다.</p>`}
            <div class="td-head">${columns.map(c => `<span>${c}</span>`).join('')}</div>${list.join('')}</div>
            <aside id="td-evidence" class="td-evidence" aria-live="polite" aria-label="선택한 항목의 근거 공고"></aside></div>`;
    }

    function breakdown(label, first, description, items) {
        return `<details><summary>${label}</summary><p>${description}</p>
            <table aria-label="${label}"><thead><tr><th>${first}</th><th>이번 기간</th><th>직전 기간</th></tr></thead>
            <tbody>${items.map(r => `<tr><td>${safeHtml(r.name)}${r.included === false ? ' (제외)' : ''}</td>
            <td>${num(r.count)}건</td><td>${num(r.previous)}건</td></tr>`).join('')}</tbody></table></details>`;
    }

    function comparisonPanel(c) {
        const ready = c.total != null;
        const active = c.applied;
        const growth = ready && c.previous > 0
            ? ' · ' + (c.total > c.previous ? '+' : '') + percent((c.total - c.previous) * 100 / c.previous)
            : '';
        const line = (a, b) => `<strong>${num(a)} → ${num(b)}건</strong>`;
        const sources = c.sources.map(safeHtml).join(', ');
        const list = rows => rows.map(shortDate).join(' · ');
        const reasons = new Map();
        for (const [site, why] of Object.entries(c.reasons)) {
            if (!reasons.has(why)) reasons.set(why, []);
            reasons.get(why).push(site);
        }
        const evidence = ready ? `<p><b>직전</b> ${list(c.previous_dates)}<br><b>이번</b> ${list(c.dates)}</p>
            <p><b>비교한 출처 ${c.sources.length}곳</b>　${sources}</p>
            ${c.recovered.length ? `<p>나중에 다시 조회해 수집을 확인한 출처　${c.recovered.map(safeHtml).join(', ')}</p>` : ''}` : '';
        return `<section class="td-compare" aria-label="집계 기준 선택">
            <div class="td-choices">
                <button type="button" aria-pressed="${!active}" data-matched="0">
                    <span>수집 공고 · ${num(c.raw_sources)}곳</span>
                    ${line(c.raw_previous, c.raw_total)}
                </button>
                <button type="button" aria-pressed="${active}" data-matched="1" ${ready ? '' : 'disabled'}>
                    <span>같은 조건 비교${ready ? ` · ${num(c.sources.length)}곳 · 평일 ${c.dates.length}일씩` : ''}</span>
                    ${ready ? line(c.previous, c.total) + `<em>${growth}</em>` : '<strong>비교 불가</strong>'}
                </button>
            </div>
            <p>${!ready ? safeHtml(c.reason) + ' 수집된 공고 기준으로 표시합니다.' : active
                ? '아래 분야와 순위는 두 기간 모두 수집을 확인한 출처의 같은 요일만 비교합니다.'
                : '직전 → 이번 순입니다. 수집처가 늘면 건수도 늘 수 있습니다. 같은 조건 비교를 선택하면 아래 분석도 바뀝니다.'}</p>
            <details><summary>비교 날짜와 출처 확인</summary>
                <p>선택한 범위와 숨김 설정을 적용한 뒤 오늘과 주말은 빼고, 양쪽의 월~금 중 같은 요일을 같은 일수만큼 비교합니다.
                정상 수집 또는 이후 재조회 기록을 확인합니다. 전체 시장의 증감률과 다를 수 있습니다.</p>
                ${evidence}
                ${[...reasons].map(([why, group]) => `<p><b>${safeHtml(why)} · ${group.length}곳</b>　${group.map(safeHtml).join(', ')}</p>`).join('')}
            </details>
        </section>`;
    }

    function render() {
        if (!report) return;
        const d = report;
        if (view === 'overview') workTable = work.table(d);
        const sourceText = d.common_only ? `공통 출처 ${num(d.common_sources)}곳 / 전체 ${num(d.all_sources)}곳`
            : `전체 출처 ${num(d.all_sources)}곳`;
        const excluded = d.common_only && d.all_sources > d.common_sources ?
            '<button type="button" class="hs-link" data-show-all>한 기간에만 공고가 있는 출처도 포함</button>' : '';
        const dates = `<div class="td-range"><div class="td-dates"><b>${safeHtml(d.start)} ~ ${safeHtml(d.end)}</b>
            <span>직전 ${safeHtml(d.previous_start)} ~ ${safeHtml(d.previous_end)}</span></div>
            <div class="td-scope"><a class="hs-link" href="#td-sources">${sourceText}</a>${excluded}</div></div>`;
        const notes = [];
        if (d.partial_today) notes.push('오늘은 수집 중이라 공고 수가 더 늘 수 있습니다.');
        if (view === 'interest' && !d.bookmarked) notes.push('이 기간에 나온 공고 중 담아둔 공고가 없어 관심 비중은 표시하지 않습니다.');
        const gaps = d.empty_days || d.previous_empty_days ?
            `<p>집계된 공고가 없는 날은 이번 ${num(d.empty_days)}일, 직전 ${num(d.previous_empty_days)}일입니다. 휴일 또는 수집 공백이 포함될 수 있습니다.</p>` : '';
        const basis = view === 'overview' ? `<div class="td-provenance"><b>분류 근거</b>${basisLine(d.basis)}</div>` : '';
        content.innerHTML = dates + comparisonPanel(d.coverage) + (notes.length ? `<div class="td-note">${notes.join(' ')}</div>` : '') +
            `<div class="td-summary">${summary(d)}</div>` + basis + (view === 'overview' ? workTable.html : '') + matrix() +
            `<div id="td-sources"><p>수집한 공고를 공고일 기준으로 셉니다. 실제 사업 수와 다를 수 있습니다.</p>${gaps}</div>` +
            breakdown('출처별 수집 범위', '출처', '선택 기간 전체의 원자료입니다. 교차 게시 통합, 개인 숨김, 같은 조건 비교를 적용하기 전 수입니다. ' +
                (d.common_only ? `두 기간 중 한쪽에만 공고가 있는 출처를 빼면서 이번 기간 ${num(d.excluded)}건이 제외됐습니다.` :
                    '수집처를 추가하거나 복구하면 공고 수가 늘 수 있습니다.'), d.sources) +
            breakdown('공고 상태별 원문 수', '종류', '확인된 변경은 최신 내용으로 한 번 반영합니다. 사전규격·취소·재공고·결과공고는 본 집계에서 제외합니다.', d.stages) +
            breakdown('날짜별 상세 내역', '이번 / 직전', d.coverage.applied ? '같은 요일끼리 짝지어 비교합니다.' : '두 기간을 시작일부터 하루씩 짝지어 비교합니다.', d.daily.map(r => ({
                ...r, name: shortDate(r.date) + ' / ' + shortDate(r.previous_date)
            })));
        const selected = view === 'interest' ? d.fields.findIndex(r => r.bookmarked) :
            view === 'overview' ? rows().findIndex(r => r.path.length === selectedWork.length &&
                r.path.every((name, i) => name === selectedWork[i])) : 0;
        choose(Math.max(0, selected));
    }

    async function load({force = false} = {}) {
        setControls();
        const options = params();
        if (view !== 'topics') options.set('topics', '0');
        const url = '/api/trends?' + options;
        if (!force && pending?.url === url) return;
        pending?.controller.abort();
        pending = {url, controller: new AbortController()};
        const {signal} = pending.controller;
        report = null;
        status.textContent = '공고를 집계하고 있습니다.';
        content.replaceChildren();
        try {
            const response = await fetch(url, {signal, cache: 'no-store'});
            const data = await response.json();
            if (signal.aborted) return;
            if (!response.ok) {
                if (response.status !== 400) throw new Error();
                status.textContent = data.error || '선택한 조건을 확인해 주세요.';
                const reset = document.createElement('a');
                reset.href = '?view=' + view;
                reset.className = 'hs-link';
                reset.textContent = ' 기본 조건으로 보기';
                status.append(reset);
                return;
            }
            report = data;
            if (matched && !data.coverage.applied) {
                matched = false;
                setControls();
            }
            window.trendVisibility?.render(report);
            const names = report.fields.map(row => row.name);
            if (selectedField && !names.includes(selectedField)) names.push(selectedField);
            field.replaceChildren(new Option('전체 분야', ''), ...names.map(name => new Option(name, name)));
            field.value = selectedField;
            status.textContent = '';
            render();
        } catch (error) {
            if (signal.aborted) return;
            report = null;
            status.innerHTML = '공고를 불러오지 못했습니다. <button type="button" class="hs-link" data-retry>다시 시도</button>';
        } finally {
            if (!signal.aborted) pending = null;
        }
    }

    function updateWork(target, path) {
        if (!report || view !== 'overview') return;
        selectedWork = path || [];
        if (path) work.open(path);
        else work.set(target.dataset.work, target.value);
        render();
        setControls();
        const focus = path ? content.querySelector('[data-index][aria-pressed=true]') :
            content.querySelector(`[data-work="${target.dataset.work}"]:not(button), [data-work="${target.dataset.work}"][aria-pressed=true]`);
        focus?.focus({preventScroll: true});
        if (path) focus?.scrollIntoView({block: 'start'});
    }

    root.addEventListener('change', event => {
        if (event.target.matches('select[data-work]')) updateWork(event.target);
    });

    root.addEventListener('click', event => {
        const button = event.target.closest('button, a');
        if (!button || button.closest('#td-visibility')) return;
        if (button.dataset.matched !== undefined) {
            const next = button.dataset.matched === '1';
            if (matched !== next) {
                matched = next;
                load();
            }
            return;
        }
        if (button.dataset.view && !event.ctrlKey && !event.metaKey && !event.shiftKey && !event.altKey) {
            event.preventDefault();
            view = button.dataset.view;
            // null은 미계산, 빈 배열은 조건에 해당하는 공고명이 없는 경우다.
            if (!report || (view === 'topics' && report.topics === null)) {
                load();
            } else {
                setControls();
                render();
            }
        } else if (button.dataset.days === 'custom') {
            range.hidden = !range.hidden;
            if (!range.hidden) {
                if (report) {
                    from.value = report.start;
                    until.value = report.end;
                }
                invalid.textContent = '';
                from.focus();
            }
            setControls();
        } else if (button.dataset.days) {
            range.hidden = true;
            if (days === button.dataset.days && report) {
                setControls();
                return;
            }
            period = null;
            days = button.dataset.days;
            load();
        } else if (button.dataset.mode) {
            if (mode === button.dataset.mode && report?.topics) return;
            mode = button.dataset.mode;
            load();
        } else if (button.dataset.work) {
            updateWork(button);
        } else if (button.dataset.openWork) {
            updateWork(button, JSON.parse(button.dataset.openWork));
        } else if (button.hasAttribute('data-clear-work')) {
            middle = detail = '';
            load();
        } else if (button.dataset.explore) {
            [selectedField, middle = '', detail = ''] = view === 'overview' ? selectedWork : [button.dataset.explore];
            field.value = selectedField;
            view = 'topics';
            mode = 'popular';
            load();
            modePanel.scrollIntoView({block: 'start'});
            field.focus({preventScroll: true});
        } else if (button.hasAttribute('data-show-all')) {
            common.checked = false;
            load();
            root.scrollIntoView({block: 'start'});
        } else if (button.hasAttribute('data-field-index')) {
            updateWork(button, [report.fields[Number(button.dataset.fieldIndex)].name]);
        } else if (button.hasAttribute('data-index')) {
            if (!wide.matches && button.getAttribute('aria-pressed') === 'true') {
                button.setAttribute('aria-pressed', 'false');
                content.querySelector('.td-evidence').hidden = true;
                return;
            }
            choose(Number(button.dataset.index));
            if (!wide.matches) button.scrollIntoView({block: 'start'});
        } else if (button.hasAttribute('data-retry')) {
            load();
        } else if (button.hash === '#td-sources') {
            content.querySelector('#td-sources + details').open = true;
        }
    });
    from.max = until.max = new Date().toLocaleDateString('sv-SE', {timeZone: 'Asia/Seoul'});
    range.addEventListener('submit', event => {
        event.preventDefault();
        const length = (until.valueAsNumber - from.valueAsNumber) / 86400000 + 1;
        if (length < 1 || length > 90) {
            invalid.textContent = length < 1 ? '종료일은 시작일보다 빠를 수 없습니다.' : '시작일과 종료일을 포함해 90일 이내로 선택하세요.';
            return;
        }
        invalid.textContent = '';
        period = {start: from.value, end: until.value};
        days = 'custom';
        load();
    });
    function resetField() {
        selectedField = middle = detail = '';
        work?.set('parent', '');
        field.value = '';
        // 숨김 설정은 요청 주소가 같아도 달라졌을 수 있다.
        load({force: true});
    }
    scope.addEventListener('change', resetField);
    window.addEventListener('trend-visibility-change', resetField);
    window.addEventListener('trend-topic-change', () => load({force: true}));
    field.addEventListener('change', () => {
        selectedField = field.value;
        middle = detail = '';
        load();
    });
    common.addEventListener('change', load);
    wide.addEventListener('change', () => {
        const current = content.querySelector('[data-index][aria-pressed=true]');
        if (current) choose(Number(current.dataset.index));
        else if (wide.matches && report) choose(0);
    });
    load();
})();
