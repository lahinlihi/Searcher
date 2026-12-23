(() => {
    const form = document.getElementById('award-search');
    const input = document.getElementById('award-query');
    const mode = document.getElementById('award-mode');
    const status = document.getElementById('award-status');
    const results = document.getElementById('award-results');
    const num = value => Number(value || 0).toLocaleString('ko-KR');
    const label = value => safeHtml(value || '미상');
    const explanation = `<p class="mt-2 text-sm text-gray-600">계약은 최신 차수만 한 건으로 세고 목록에는 전체 금액을 표시합니다.
        단독은 전액, 공동계약은 확인된 지분만 합산합니다. 지분이 0이거나 없으면 계약 전체 금액을 따로 표시합니다.
        낙찰 금액은 합계에서 제외합니다.</p>`;
    let state, requestId = 0;

    function money(value) {
        if (value == null) return '금액 미상';
        const won = Math.round(value);
        const short = toKoreanAmount(won).replace(/원$/, '');
        return (short ? short + ' / ' : '') + num(won) + '원';
    }

    function totals(row, amount) {
        const known = amount == null && row.unknown_count ? '—' : money(amount);
        const unknown = row.unknown_count
            ? `<p class="mt-1 text-sm font-normal text-gray-600">지분 미상 ${num(row.unknown_count)}건 · 계약 금액 합계 ${money(row.unknown_amount)}</p>`
            : '';
        return `<strong>지분 반영 금액 ${known}</strong>${unknown}`;
    }

    function paging({page, per_page, total}, companies = false) {
        const last = Math.ceil(total / per_page);
        if (last <= 1) return '';
        const attr = companies ? 'data-company-page' : 'data-page';
        return `<nav class="flex justify-center items-center gap-4 mt-5 text-sm" aria-label="${companies ? '업체' : '결과'} 쪽 이동">
            <button class="hs-btn" ${attr}="${page - 1}" ${page <= 1 ? 'disabled' : ''}>이전</button>
            <span>${num(page)} / ${num(last)}쪽</span>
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
                    ${row.contract_count ? `계약 ${num(row.contract_count)}건 · ${totals(row, row.total_amount)}` : '계약 0건'}
                    <p class="mt-1 text-gray-600">낙찰 ${num(row.award_count)}건${row.last_contract_date ? ' · 최근 계약 ' + label(row.last_contract_date) : ''}</p>
                </div></li>`).join('')}</ul>`;
    }

    function breakdown(title, rows, link = label) {
        if (!rows.length) return '';
        return `<section><h3 class="font-semibold mb-2">${title}</h3><ul class="space-y-2">${rows.map(x =>
            `<li class="flex gap-3 justify-between items-baseline"><span class="min-w-0">${link(x.name)}</span>
             <span class="shrink-0 tabular-nums">${num(x.count)}건</span></li>`
        ).join('')}</ul></section>`;
    }

    function participation(party) {
        if (party.participation === '단독') return '단독';
        const share = party.share > 0 ? '지분 ' + num(party.share) + '%' : '지분 미상';
        return `${label(party.participation || '공동')} · ${share}`;
    }

    function project(row) {
        const contract = row.kind === 'contract';
        const names = row.agencies || (row.agency ? [row.agency] : []);
        const details = [names.map(agencyLink).join(', ') || '수요기관 미상', safeHtml(row.method)];
        if (contract && !row.parties) details.push(safeHtml(row.role), participation(row));
        if (!contract && state.agency) details.push(companyLink(row.company_name, row.bizno));
        const parties = (row.parties || []).map(p =>
            `<p>${companyLink(p.name, p.bizno)} · ${participation(p)}</p>`).join('');
        const tender = row.tender_url ? `<a class="hs-link" href="${safeUrl(row.tender_url)}">공고 보기</a>` : '';
        const g2b = row.detail_url ? `<a class="hs-link" target="_blank" rel="noopener noreferrer" href="${safeUrl(row.detail_url)}">나라장터 상세 ↗</a>` : '';
        return `<li class="py-4 md:flex md:justify-between gap-6">
            <div class="min-w-0">
                <p><span class="hs-chip ${contract ? 'hs-chip-other' : 'hs-chip-warn'}">${contract ? '계약' : '낙찰'}</span>
                    ${row.change_order > 0 ? `<span class="hs-chip hs-chip-other">변경 ${num(row.change_order)}차</span>` : ''}
                    <strong class="ml-1 text-base">${label(row.name)}</strong></p>
                <p class="text-gray-600 mt-1">${details.filter(Boolean).join(' · ')}</p>
                ${parties}
                ${tender || g2b ? `<div class="mt-2 flex gap-4">${tender}${g2b}</div>` : ''}
            </div>
            <div class="mt-2 md:mt-0 md:max-w-xs md:shrink-0 md:text-right tabular-nums">
                <strong class="text-base">${money(row.amount)}</strong>
                <p class="text-gray-600">${label(row.date)}</p>
            </div></li>`;
    }

    function detail(data) {
        const s = data.summary;
        const back = state.q ? '<button class="hs-link py-2 text-sm" data-back="1">← 검색 결과</button>' : '';
        const projects = `<ul class="divide-y border-y text-sm">${data.items.map(project).join('')}</ul>${paging(data)}`;
        if (state.agency) {
            return `${back}<h2 class="mt-3 text-xl font-bold">${label(state.agency)}</h2>${explanation}
                <h3 class="mt-5 mb-2 font-semibold">업체 ${num(data.company_total)}곳</h3>
                ${companies(data.companies)}
                ${paging({page:data.company_page, per_page:data.per_page, total:data.company_total}, true)}
                <h3 class="mt-6 mb-2 font-semibold">계약·낙찰 ${num(data.total)}건</h3>${projects}`;
        }
        return `${back}
            <h2 class="mt-3 text-xl font-bold">${label(s.name)} <span class="text-sm font-normal text-gray-600">${label(s.bizno)}</span></h2>
            ${s.contract_count ? `<div class="mt-2 text-lg tabular-nums">계약 ${num(s.contract_count)}건 · ${totals(s, s.total_amount)}</div>
                ${explanation}
                <div class="my-5 grid gap-5 lg:grid-cols-4 bg-gray-50 p-4 rounded-lg text-sm">
                    <section class="lg:col-span-2"><h3 class="font-semibold">연도별 계약</h3>
                        <p class="mt-1 text-gray-600">최초 계약 체결일 기준입니다. 원계약이 없으면 가장 이른 체결일을 씁니다.</p>
                        <ul class="mt-2 space-y-3 tabular-nums">${data.by_year.map(x =>
                            `<li>${label(x.year)} · ${num(x.count)}건 · ${totals(x, x.amount)}</li>`).join('')}</ul>
                    </section>
                    ${breakdown('주요 수요기관', data.top_agencies, agencyLink)}
                    ${breakdown('주요 분류', data.top_classifications)}
                </div>` : ''}
            <h3 class="mt-5 mb-2 font-semibold">계약 ${num(s.contract_count)}건 · 낙찰 ${num(s.award_count)}건</h3>${projects}`;
    }

    function searchResults(data) {
        const rows = state.mode === 'company' ? companies(data.items)
            : `<ul class="divide-y border-y">${data.items.map(x => `<li class="py-2">${agencyLink(x.name)}</li>`).join('')}</ul>`;
        return rows + paging(data);
    }

    function readAddress() {
        const params = new URLSearchParams(window.location.search);
        const page = key => {
            const n = Number(params.get(key));
            return Number.isInteger(n) && n > 0 && n <= 10000000 ? n : 1;
        };
        const agency = params.get('agency')?.trim();
        const bizno = params.get('bizno');
        const mode = agency || params.get('mode') === 'agency' ? 'agency' : 'company';
        const values = {mode, q:(params.get('q') || '').trim(), page:page('page')};
        if (agency) Object.assign(values, {agency, company_page:page('company_page')});
        else if (mode === 'company' && /^\d+$/.test(bizno)) values.bizno = bizno;
        if (agency || values.bizno) values.list_page = page('list_page');
        return values;
    }

    function navigate(next, replace = false) {
        const query = '?' + new URLSearchParams(next);
        if (query !== window.location.search) {
            try {
                if (replace) window.history.replaceState(null, '', query);
                else window.history.pushState(null, '', query);
            } catch { /* 주소 변경이 제한돼도 조회한다. */ }
        }
        return load(next);
    }

    async function load(next) {
        state = next;
        const id = ++requestId;
        const {q, bizno, agency, page} = state;
        const byAgency = state.mode === 'agency';
        mode.value = state.mode;
        input.value = q;
        input.placeholder = byAgency ? '수요기관명' : '업체명 또는 사업자등록번호';
        document.getElementById('award-label').textContent = input.placeholder;
        results.innerHTML = '';
        if (!q && !bizno && !agency) {
            status.textContent = byAgency ? '수요기관명을 입력하세요.' : '업체명이나 사업자번호를 입력하세요.';
            return;
        }
        const params = new URLSearchParams({page});
        let path;
        if (bizno) path = 'company/' + encodeURIComponent(bizno);
        else if (agency) {
            path = 'agency';
            params.set('name', agency);
            params.set('company_page', state.company_page);
        } else {
            path = byAgency ? 'agencies' : 'companies';
            params.set('q', q);
        }
        status.textContent = '수주 이력을 불러오는 중입니다.';
        try {
            const res = await fetch('/api/awards/' + path + '?' + params);
            if (!res.ok && !(bizno && res.status === 404)) throw Error();
            const data = await res.json();
            if (id !== requestId) return;
            if (!data.total) {
                const range = data.range ?? status.dataset.range;
                status.textContent = range ? `검색 결과가 없습니다 (자료 범위: ${range})` : '아직 자료가 없습니다.';
                return;
            }
            // 저장한 링크를 다시 열기 전에 중복 계약이 정리돼 쪽 수가 줄어들 수 있다.
            const last = total => Math.max(1, Math.ceil(total / data.per_page));
            if (page > last(data.total) || (agency && state.company_page > last(data.company_total))) {
                const fixed = {...state, page:Math.min(page, last(data.total))};
                if (agency) fixed.company_page = Math.min(state.company_page, last(data.company_total));
                return navigate(fixed, true);
            }
            status.textContent = bizno || agency ? '' : `‘${q}’ 검색 결과 ${num(data.total)}건`;
            results.innerHTML = bizno || agency ? detail(data) : searchResults(data);
            results.focus();
        } catch {
            if (id !== requestId) return;
            status.textContent = '수주 이력을 불러오지 못했습니다. 다시 검색해 주세요.';
        }
    }

    const search = () => navigate({mode:mode.value, q:input.value.trim(), page:1});
    form.addEventListener('submit', event => {
        event.preventDefault();
        if (!input.value.trim()) input.focus();
        return search();
    });
    mode.addEventListener('change', search);
    results.addEventListener('click', event => {
        const button = event.target.closest('button');
        if (!button || button.disabled) return;
        const {bizno, agency, back, page, companyPage} = button.dataset;
        if (bizno || agency) {
            const target = agency ? 'agency' : 'company';
            const sameMode = state.mode === target;
            return navigate({mode:target, q:sameMode ? state.q : agency || bizno,
                ...(agency ? {agency, company_page:1} : {bizno}),
                list_page:sameMode ? state.list_page || state.page : 1, page:1});
        }
        if (back) return navigate({mode:state.mode, q:state.q, page:state.list_page || 1});
        if (companyPage) return navigate({...state, company_page:Number(companyPage)});
        if (page) return navigate({...state, page:Number(page)});
    });
    const restore = () => load(readAddress());
    window.addEventListener('popstate', restore);
    restore();
})();
