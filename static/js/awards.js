(() => {
    const form = document.getElementById('award-search');
    const input = document.getElementById('award-query');
    const mode = document.getElementById('award-mode');
    const status = document.getElementById('award-status');
    const results = document.getElementById('award-results');
    const num = value => Number(value || 0).toLocaleString('ko-KR');
    const label = value => safeHtml(value || '미상');
    const filters = document.getElementById('award-filters');
    const year = document.getElementById('award-year');
    const minimum = document.getElementById('award-min-amount');
    const titleForm = document.getElementById('award-title-filter');
    const titleInput = document.getElementById('award-title');
    const titleHelp = document.getElementById('award-title-help');
    const shortTitle = value => value && [...value.replace(/\s/g, '')].length < 2;
    const titlePrompt = '사업명을 공백 제외 2글자 이상 입력하세요.';
    const caveat = '<p class="mt-1 text-sm font-normal text-gray-600">지분 미공개 건은 공동수급체 전체 금액이며 이 업체의 몫은 공개되지 않았습니다.</p>';
    let state, requestId = 0;

    function money(value) {
        if (value == null) return '금액 미상';
        const won = Math.round(value);
        const short = toKoreanAmount(won).replace(/원$/, '');
        return (short ? short + ' / ' : '') + num(won) + '원';
    }

    function totals(row, amount, prefix = '') {
        const confirmed = `<strong>${prefix}확인된 업체 몫 ${money(amount)}</strong>`;
        if (!row.unknown_count) return confirmed;
        const whole = `지분 미공개 ${num(row.unknown_count)}건 · 공동수급체 전체 계약 금액 ${money(row.unknown_amount)}`;
        if (row.unknown_count === (row.contract_count ?? row.count)) return `<strong>${whole}</strong>${caveat}`;
        return `${confirmed}
            <p class="mt-1 text-sm">${whole}</p>${caveat}`;
    }

    function paging({page, per_page, total}, title, companies = false) {
        const last = Math.ceil(total / per_page);
        if (last <= 1) return '';
        const attr = companies ? 'data-company-page' : 'data-page';
        return `<nav class="flex justify-center items-center gap-4 mt-5 text-sm" aria-label="${title} 쪽 이동">
            <button class="hs-btn" ${attr}="${page - 1}" ${page <= 1 ? 'disabled' : ''}>이전</button>
            <span>${title} · ${num(page)} / ${num(last)}쪽</span>
            <button class="hs-btn" ${attr}="${page + 1}" ${page >= last ? 'disabled' : ''}>다음</button>
        </nav>`;
    }

    function companyLink(name, bizno) {
        return bizno ? `<button class="hs-link text-left py-1" data-bizno="${safeHtml(bizno)}">${label(name)}</button>` : label(name);
    }

    function agencyLink(name) {
        return `<button class="hs-link text-left py-1" data-agency="${safeHtml(name)}">${label(name)}</button>`;
    }

    function companies(rows) {
        return `<ul class="divide-y border-y text-sm">${rows.map(row => `
            <li class="py-3 sm:flex sm:justify-between sm:items-center gap-4">
                <div class="min-w-0"><strong class="text-base">${companyLink(row.name, row.bizno)}</strong>
                    <p class="text-gray-600">${safeHtml(row.bizno || '사업자번호 미상 · 개별 기록')}</p></div>
                <div class="mt-2 sm:mt-0 sm:text-right tabular-nums">
                    ${row.contract_count ? `계약 ${num(row.contract_count)}건 · ${totals(row, row.total_amount)}` : state.agency ? '' : '계약 0건'}
                    <p class="mt-1 text-gray-600">낙찰 ${num(row.award_count)}건${row.contract_count && row.last_contract_date ? ' · 최근 계약 ' + label(row.last_contract_date) : ''}</p>
                </div></li>`).join('')}</ul>`;
    }

    function breakdown(title, rows, link = label) {
        if (!rows.length) return '';
        return `<section><h3 class="font-semibold mb-2">${title}</h3>
            <ul class="space-y-2">${rows.map(x =>
            `<li class="flex gap-3 justify-between items-baseline"><span class="min-w-0">${link(x.name)}</span>
             <span class="shrink-0 tabular-nums">${num(x.count)}건</span></li>`
        ).join('')}</ul></section>`;
    }

    function participation(party) {
        if (party.participation === '단독') return '단독';
        const share = party.share > 0
            ? '지분 ' + num(party.share) + '%' + (party.share_inferred ? ' (이전 차수 기준)' : '')
            : '지분 미공개';
        return `${label(party.participation || '공동')} · ${share}`;
    }

    function partners(rows = []) {
        if (!rows.length) return '';
        const names = rows.map(p => companyLink(p.name, p.bizno));
        const more = names.length > 3 ? `<details><summary class="cursor-pointer hs-link py-1">
            ${num(names.length - 3)}곳 더 보기</summary>${names.slice(3).join(', ')}</details>` : '';
        return `<div class="mt-1">공동 참여 업체 · ${names.slice(0, 3).join(', ')}${more}</div>`;
    }

    function coverageText(coverage) {
        if (!coverage) return '';
        const periods = [['contract','계약'], ['award','낙찰']].map(([kind, name]) =>
            name + (coverage[kind] ? ' ' + label(coverage[kind]) + ' 이후' : ' 수집 기간 미확인'));
        return `<p class="mt-1 text-sm font-normal text-gray-600">수집 범위 · ${periods.join(' · ')} (일부 기간 수집 중)</p>`;
    }

    function suggestions(names) {
        if (!names?.length) return '';
        const agency = state.mode === 'agency';
        return `<section class="mt-3"><h3 class="font-semibold">혹시 이 ${agency ? '기관' : '업체'}인가요?</h3>
            ${state.year || state.min_amount ? '<p class="text-sm text-gray-600">추천 이름은 연도와 금액 조건 없이 조회합니다.</p>' : ''}
            <ul>${names.map(name => {
                const params = new URLSearchParams({mode:state.mode, q:name});
                if (agency) params.set('agency', name);
                return `<li><a class="hs-link inline-block py-2" href="/awards?${safeHtml(params.toString())}">${label(name)}</a></li>`;
            }).join('')}</ul></section>`;
    }

    function project(row) {
        const contract = row.kind === 'contract';
        const award = row.award;
        const names = row.agencies || (row.agency ? [row.agency] : []);
        const details = [names.map(agencyLink).join(', ') || '수요기관 미상', safeHtml(row.method)];
        if (contract && !row.parties) details.push(safeHtml(row.role), participation(row));
        if (!contract && !state.bizno) details.push(companyLink(row.company_name, row.bizno));
        const parties = (row.parties || []).map(p =>
            `<p>${companyLink(p.name, p.bizno)} · ${participation(p)}</p>`).join('');
        const winner = award && !state.bizno
            ? `<p class="mt-1">낙찰 업체 · ${companyLink(award.company_name, award.bizno)}</p>` : '';
        const awardLink = award?.tender_url && award.tender_url !== row.tender_url
            ? `<a class="hs-link" href="${safeUrl(award.tender_url)}">낙찰 공고 보기</a>` : '';
        const tender = row.tender_url ? `<a class="hs-link" href="${safeUrl(row.tender_url)}">공고 보기</a>` : '';
        const g2b = row.detail_url ? `<a class="hs-link" target="_blank" rel="noopener noreferrer" href="${safeUrl(row.detail_url)}">나라장터 상세 ↗</a>` : '';
        return `<li class="py-4 md:flex md:justify-between gap-6">
            <div class="min-w-0">
                <p><span class="hs-chip ${contract ? 'hs-chip-other' : 'hs-chip-warn'}">${award ? '낙찰 → 계약' : contract ? '계약' : '낙찰'}</span>
                    ${row.multi_winner ? '<span class="hs-chip hs-chip-warn">복수 낙찰</span>' : ''}
                    ${row.change_order > 0 ? `<span class="hs-chip hs-chip-other">변경 ${num(row.change_order)}차</span>` : ''}
                    <strong class="ml-1 text-base">${label(row.name)}</strong></p>
                <p class="text-gray-600 mt-1">${details.filter(Boolean).join(' · ')}</p>
                ${winner}${parties}${partners(row.partners)}
                ${tender || awardLink || g2b ? `<div class="mt-2 flex flex-wrap gap-4">${tender}${awardLink}${g2b}</div>` : ''}
            </div>
            <div class="mt-2 md:mt-0 md:max-w-xs md:shrink-0 md:text-right tabular-nums">
                ${award ? `<strong class="block">낙찰 ${money(award.amount)}</strong>
                    <p class="mb-1 text-gray-600">${label(award.date)}</p>` : ''}
                <strong class="text-base">${contract ? '계약 전체 ' : ''}${money(row.amount)}</strong>
                <p class="text-gray-600">${label(row.date)}</p>
            </div></li>`;
    }

    function download(path, params, total, ranking = false) {
        if (!total) return '';
        const selected = new URLSearchParams(params);
        selected.delete('page');
        selected.delete('company_page');
        selected.set('export', ranking ? 'ranking' : 'csv');
        const limit = total > 5000 ? ' (앞 5,000건)' : '';
        return `<a class="hs-link py-2 text-sm font-medium" href="/api/awards/${path}?${safeHtml(selected.toString())}"
            download>${ranking ? '업체 순위' : '목록'} CSV 저장${limit}</a>`;
    }

    function sortButton(value, text) {
        const active = state.sort === value;
        return `<button type="button" class="${active ? 'hs-btn-primary' : 'hs-btn'} text-sm"
            data-sort="${value}" aria-pressed="${active}">${text}</button>`;
    }

    function projectList(data, path, params) {
        const s = data.summary;
        const merged = s ? s.contract_count + s.award_count - data.total : 0;
        return `<section id="award-events" tabindex="-1" class="mt-6 scroll-mt-32">
            <div class="flex flex-wrap items-center justify-between gap-2 mb-2">
                <h3 class="font-semibold">계약·낙찰 ${num(data.total)}건${merged > 0 ? ` · 낙찰과 계약 ${num(merged)}쌍을 묶어 표시` : ''}</h3>
                ${download(path, params, data.total)}
            </div>
            <ul class="divide-y border-y text-sm">${data.items.map(project).join('')}</ul>
            ${paging(data, '계약·낙찰')}</section>`;
    }

    function companyHeadline(data) {
        const s = data.summary;
        const since = kind => {
            const start = data.coverage?.[kind] || data.event_ranges?.[kind]?.[0]?.slice(0, 7);
            return start ? label(start) + '~' : '기간 미확인';
        };
        const share = s.contract_count ? totals(s, s.total_amount, '계약 중 ') : '<strong>계약 내역 없음</strong>';
        return `<div class="mt-3 grid gap-3 sm:grid-cols-2 tabular-nums">
            <div><strong>낙찰 금액 합계 ${money(s.award_count ? s.award_amount : 0)}</strong>
                <p class="text-sm text-gray-600">낙찰 ${num(s.award_count)}건 · ${since('award')}</p></div>
            <div>${share}
                <p class="text-sm text-gray-600">계약 ${num(s.contract_count)}건 · ${since('contract')}</p></div>
        </div>
        <p class="mt-2 text-sm text-gray-600">${data.coverage ? '과거 계약 자료를 계속 채우고 있습니다. ' : ''}같은 사업의 낙찰액과 계약액은 더하지 않습니다.</p>`;
    }

    function detail(data, path, params) {
        const s = data.summary;
        const back = state.q ? '<button class="hs-link py-2 text-sm" data-back="1">← 검색 결과</button>' : '';
        const projects = projectList(data, path, params);
        if (state.agency) {
            const coverage = coverageText(data.coverage);
            const counts = [s.contract_count && `계약 ${num(s.contract_count)}건`,
                `낙찰 ${num(s.award_count)}건`].filter(Boolean).join(' · ');
            const period = s.start_date ? `${label(s.start_date)} ~ ${label(s.end_date)}` : '날짜 미상';
            return `${back}<h2 class="mt-3 text-xl font-bold">${label(state.agency)}</h2>
                <p class="mt-2 tabular-nums">${counts}</p>${coverage}
                ${s.award_count ? `<p class="mt-1 text-lg tabular-nums"><strong>낙찰 금액 합계 ${money(s.award_amount)}</strong></p>` : ''}
                ${s.contract_count ? `<p class="mt-1 text-lg tabular-nums"><strong>계약 전체 금액 ${money(s.total_amount)}</strong></p>` : ''}
                <p class="text-sm text-gray-600">${s.contract_start || s.award_start
                    ? [s.contract_start && '계약일 ' + label(s.contract_start) + ' ~ ' + label(s.contract_end),
                       s.award_start && '낙찰일 ' + label(s.award_start) + ' ~ ' + label(s.award_end)].filter(Boolean).join(' · ')
                    : '실적 기간 ' + period}</p>
                ${projects}
                <section id="award-ranking" tabindex="-1" class="mt-8 scroll-mt-32">
                    <div class="mb-3 flex flex-wrap items-center gap-2">
                        <div class="mr-auto"><h3 class="font-semibold">업체 순위 · ${num(data.company_total)}곳</h3>${coverage}</div>
                        <div role="group" class="flex gap-1" aria-label="업체 순위 정렬">
                            ${sortButton('count','계약 건수순')}${sortButton('amount','금액순')}
                        </div>
                        ${download(path, params, data.company_total, true)}
                    </div>
                    ${companies(data.companies)}
                    ${paging({page:data.company_page, per_page:data.per_page, total:data.company_total}, '업체 순위', true)}
                </section>`;
        }
        const annual = s.contract_count ? `<section class="lg:col-span-2">
            <h3 class="font-semibold">연도별 계약</h3>
            <ul class="mt-2 space-y-3 tabular-nums">${data.by_year.map(x =>
                `<li>${label(x.year)} · ${num(x.count)}건 · ${totals(x, x.amount)}</li>`).join('')}</ul>
            </section>` : '';
        const stats = annual + breakdown('주요 수요기관', data.top_agencies, agencyLink)
            + breakdown('주요 분류', data.top_classifications);
        return `${back}
            <h2 class="mt-3 text-xl font-bold">${label(s.name)} <span class="text-sm font-normal text-gray-600">${label(s.bizno)}</span></h2>
            ${companyHeadline(data)}
            ${stats ? `<div class="my-5 grid gap-5 lg:grid-cols-4 bg-gray-50 p-4 rounded-lg text-sm">${stats}</div>` : ''}
            ${projects}`;
    }

    function searchResults(data, path, params) {
        if (state.mode === 'title') return coverageText(data.coverage) + projectList(data, path, params);
        const rows = state.mode === 'company' ? companies(data.items)
            : `<ul class="divide-y border-y">${data.items.map(x => `<li class="py-2 flex flex-wrap justify-between gap-x-4 items-baseline">
                ${agencyLink(x.name)}<span class="text-sm tabular-nums">낙찰 ${num(x.award_count)}건 · 계약 ${num(x.contract_count)}건</span></li>`).join('')}</ul>`;
        return `<div class="flex flex-wrap justify-between items-center">${coverageText(data.coverage)}${download(path, params, data.total)}</div>` + rows + paging(data, '검색 결과');
    }

    function filterValues(y, min) {
        const values = {};
        if (/^[1-9][0-9]{3}$/.test(y)) values.year = y;
        if (['1','5','10','50'].includes(min)) values.min_amount = min;
        return values;
    }

    function readAddress() {
        const params = new URLSearchParams(window.location.search);
        const page = key => {
            const n = Number(params.get(key));
            return Number.isInteger(n) && n > 0 && n <= 10000000 ? n : 1;
        };
        const agency = params.get('agency')?.trim();
        const bizno = params.get('bizno');
        const mode = agency || params.get('mode') === 'agency' ? 'agency'
            : params.get('mode') === 'title' ? 'title' : 'company';
        const values = {mode, q:(params.get('q') || '').trim(), page:page('page')};
        if (agency) {
            Object.assign(values, {agency, company_page:page('company_page'), sort:params.get('sort') === 'amount' ? 'amount' : 'count'});
            const title = params.get('title')?.trim();
            if (title) values.title = title;
        } else if (mode === 'agency' && params.get('list') === '1') values.list = 1;
        else if (mode === 'company' && /^\d+$/.test(bizno)) values.bizno = bizno;
        if (agency || values.bizno) {
            values.list_page = page('list_page');
            const fromTitle = params.get('from_title')?.trim();
            if (fromTitle) values.from_title = fromTitle;
        }
        return {...values, ...filterValues(params.get('year'), params.get('min_amount'))};
    }

    function navigate(next, replace = false, listId = '') {
        const query = '?' + new URLSearchParams(next);
        if (query !== window.location.search) {
            try {
                if (replace) window.history.replaceState(null, '', query);
                else window.history.pushState(null, '', query);
            } catch { /* 주소 변경이 제한돼도 조회한다. */ }
        }
        return load(next, listId);
    }

    async function load(next, listId = '') {
        state = next;
        const id = ++requestId;
        const {q, bizno, agency, page} = state;
        const byAgency = state.mode === 'agency';
        const byTitle = state.mode === 'title';
        mode.value = state.mode;
        input.value = q;
        input.placeholder = byTitle ? '사업명' : byAgency ? '수요기관명' : '업체명 또는 사업자등록번호';
        titleHelp.hidden = !byTitle && !agency;
        titleForm.hidden = !agency;
        titleInput.value = state.title || '';
        document.getElementById('award-label').textContent = input.placeholder;
        filters.hidden = !(q || bizno || agency);
        year.value = state.year || '';
        minimum.value = state.min_amount || '';
        // 과거 링크의 연도가 현재 저장 범위에서 빠졌어도 적용된 조건을 보여 준다.
        if (state.year && !year.value) {
            year.add(new Option(state.year + '년', state.year));
            year.value = state.year;
        }
        if (!listId) results.innerHTML = '';
        if ((byTitle && (!q || shortTitle(q))) || shortTitle(state.title)) {
            status.textContent = titlePrompt;
            return;
        }
        if (!q && !bizno && !agency) {
            status.textContent = byAgency ? '수요기관명을 입력하세요.' : '업체명이나 사업자번호를 입력하세요.';
            return;
        }
        const params = new URLSearchParams({page, ...filterValues(state.year, state.min_amount)});
        let path;
        if (bizno) path = 'company/' + encodeURIComponent(bizno);
        else if (agency) {
            path = 'agency';
            params.set('name', agency);
            params.set('company_page', state.company_page);
            params.set('sort', state.sort);
            if (state.title) params.set('title', state.title);
        } else {
            path = byTitle ? 'projects' : byAgency ? 'agencies' : 'companies';
            params.set('q', q);
        }
        status.textContent = '수주 이력을 불러오는 중입니다.';
        try {
            const res = await fetch('/api/awards/' + path + '?' + params);
            if (!res.ok && !(bizno && res.status === 404)) throw Error();
            const data = await res.json();
            if (id !== requestId) return;
            if (!data.total) {
                results.innerHTML = byTitle || state.title ? '' : suggestions(data.suggestions);
                if (state.title) {
                    status.textContent = `‘${agency}’에서 조건에 맞는 실적이 없습니다. 사업명을 바꾸거나 비우고 적용해 보세요.`;
                    return;
                }
                if (state.year || state.min_amount) {
                    status.textContent = '선택한 조건에 맞는 실적이 없습니다. 연도나 최소 금액을 바꿔 보세요.';
                    return;
                }
                const range = data.range ?? status.dataset.range;
                status.textContent = range ? `검색 결과가 없습니다 (자료 범위: ${range})` : '아직 자료가 없습니다.';
                return;
            }
            // 저장한 링크를 다시 열기 전에 중복 계약이 정리돼 쪽 수가 줄어들 수 있다.
            const last = total => Math.max(1, Math.ceil(total / data.per_page));
            if (page > last(data.total) || (agency && state.company_page > last(data.company_total))) {
                const fixed = {...state, page:Math.min(page, last(data.total))};
                if (agency) fixed.company_page = Math.min(state.company_page, last(data.company_total));
                return navigate(fixed, true, listId);
            }
            // 한 곳이면 목록을 건너뛴다. 사용자가 직접 '검색 결과'로 돌아온 경우는 제외한다.
            if (byAgency && !agency && !state.list && data.total === 1 && data.items[0]?.name) {
                return navigate({...state, agency:data.items[0].name, company_page:1, sort:'count', list_page:1}, true);
            }
            status.textContent = bizno || agency ? '' : `‘${q}’ 검색 결과 ${num(data.total)}건`;
            results.innerHTML = bizno || agency ? detail(data, path, params) : searchResults(data, path, params);
            if (listId) {
                const list = document.getElementById(listId) || results;
                list.focus({preventScroll:true});
                list.scrollIntoView({block:'start'});
            } else {
                results.focus({preventScroll:true});
            }
        } catch {
            if (id !== requestId) return;
            results.innerHTML = '';
            status.textContent = '수주 이력을 불러오지 못했습니다. 다시 검색해 주세요.';
        }
    }

    const search = () => navigate({mode:mode.value, q:input.value.trim(), page:1});
    form.addEventListener('submit', event => {
        event.preventDefault();
        if (!input.value.trim()) {
            input.focus();
            input.animate?.([{backgroundColor:'var(--hs-brand-soft)', boxShadow:'0 0 0 3px var(--hs-brand)'},
                {backgroundColor:'var(--hs-bg)', boxShadow:'0 0 0 3px var(--hs-brand-soft)'}], {duration:650});
        }
        return search();
    });
    mode.addEventListener('change', search);
    function applyFilters() {
        const next = {...state, page:1};
        delete next.year;
        delete next.min_amount;
        if (state.agency) next.company_page = 1;
        if (state.list_page) next.list_page = 1;
        return navigate({...next, ...filterValues(year.value, minimum.value)});
    }
    titleForm.addEventListener('submit', event => {
        event.preventDefault();
        const title = titleInput.value.trim();
        if (shortTitle(title)) {
            status.textContent = titlePrompt;
            titleInput.focus();
            return;
        }
        const next = {...state, page:1, company_page:1};
        if (title) next.title = title;
        else delete next.title;
        return navigate(next);
    });
    year.addEventListener('change', applyFilters);
    minimum.addEventListener('change', applyFilters);
    results.addEventListener('click', event => {
        const button = event.target.closest('button');
        if (!button || button.disabled) return;
        const {bizno, agency, back, page, companyPage, sort} = button.dataset;
        if (sort && state.agency) {
            if (sort === state.sort) return;
            return navigate({...state, sort, company_page:1}, false, 'award-ranking');
        }
        const selected = filterValues(state.year, state.min_amount);
        if (bizno || agency) {
            const target = agency ? 'agency' : 'company';
            const sameMode = state.mode === target;
            return navigate({...selected, mode:target, q:sameMode ? state.q : agency || bizno,
                ...(agency ? {agency, company_page:1, sort:'count'} : {bizno}),
                ...(state.mode === 'title' ? {from_title:state.q} : {}),
                list_page:sameMode || state.mode === 'title' ? state.list_page || state.page : 1, page:1});
        }
        if (back && state.from_title) return navigate({
            ...selected, mode:'title', q:state.from_title, page:state.list_page || 1});
        if (back) return navigate({...selected, mode:state.mode, q:state.q, page:state.list_page || 1,
            ...(state.agency ? {list:1} : {})});
        if (companyPage) return navigate({...state, company_page:Number(companyPage)}, false, 'award-ranking');
        if (page) return navigate({...state, page:Number(page)}, false,
            state.bizno || state.agency ? 'award-events' : 'award-results');
    });
    const restore = () => load(readAddress());
    window.addEventListener('popstate', restore);
    restore();
})();
