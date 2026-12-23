(() => {
    const form = document.getElementById('award-search');
    const input = document.getElementById('award-query');
    const status = document.getElementById('award-status');
    const results = document.getElementById('award-results');
    const num = value => Number(value || 0).toLocaleString('ko-KR');
    const money = value => value == null ? '금액 미상' : num(value) + '원';
    const label = value => safeHtml(value || '미상');
    let query = '', company = '', listPage = 1, requestId = 0;

    function paging({page, per_page, total}) {
        const last = Math.ceil(total / per_page);
        if (last <= 1) return '';
        return `<nav class="flex justify-center items-center gap-4 mt-6 text-sm" aria-label="결과 쪽 이동">
            <button class="hs-btn" data-page="${page - 1}" ${page <= 1 ? 'disabled' : ''}>이전</button>
            <span>${num(page)} / ${num(last)}쪽</span>
            <button class="hs-btn" data-page="${page + 1}" ${page >= last ? 'disabled' : ''}>다음</button>
        </nav>`;
    }

    function companies(data) {
        const rows = data.items.map(row => {
            const name = `<strong class="text-base">${label(row.name)}</strong>`;
            const title = row.bizno
                ? `<button class="hs-link text-left py-2" data-bizno="${safeHtml(row.bizno)}">${name}</button>`
                : name;
            return `<li class="py-3 sm:flex sm:justify-between sm:items-center gap-4">
                <div>${title}<p class="text-gray-600">${safeHtml(row.bizno || '사업자번호 미상 · 개별 기록')}</p></div>
                <div class="mt-2 sm:mt-0 sm:text-right tabular-nums">
                    <strong>계약 ${num(row.contract_count)}건 · 지분 반영 금액 ${money(row.total_amount)}</strong>
                    <p class="mt-1 text-gray-600">낙찰 ${num(row.award_count)}건${row.last_contract_date ? ' · 최근 계약 ' + label(row.last_contract_date) : ''}</p>
                </div></li>`;
        });
        return `<ul class="divide-y border-y text-sm">${rows.join('')}</ul>${paging(data)}`;
    }

    function breakdown(title, rows) {
        if (!rows.length) return '';
        return `<section><h3 class="font-semibold mb-2">${title}</h3><ul class="space-y-2">${rows.map(x =>
            `<li class="flex gap-3 justify-between items-start"><span class="min-w-0">${label(x.name || x.year)}</span>
             <span class="shrink-0 text-right tabular-nums">${num(x.count)}건${x.amount != null ? ' · ' + money(x.amount) : ''}</span></li>`
        ).join('')}</ul></section>`;
    }

    function project(row) {
        const isContract = row.kind === 'contract';
        const joint = isContract && (row.joint_flag === 'Y' || row.participation === '공동');
        const details = [row.agency || '수요기관 미상', row.method, row.role,
            row.participation === '공동' ? '' : row.participation].filter(Boolean);
        if (joint) details.push('공동', row.share == null ? '지분 미상' : '지분 ' + num(row.share) + '%');
        const tender = row.tender_url ? `<a class="hs-link" href="${safeUrl(row.tender_url)}">공고 보기</a>` : '';
        const g2b = row.detail_url ? `<a class="hs-link" target="_blank" rel="noopener noreferrer" href="${safeUrl(row.detail_url)}">나라장터 상세 ↗</a>` : '';
        return `<li class="py-4 sm:flex sm:justify-between gap-6">
            <div class="min-w-0">
                <p><span class="hs-chip ${isContract ? 'hs-chip-other' : 'hs-chip-warn'}">${isContract ? '계약' : '낙찰'}</span>
                    <strong class="ml-1 text-base">${label(row.name)}</strong></p>
                <p class="text-gray-600 mt-2">${safeHtml(details.join(' · '))}</p>
                ${tender || g2b ? `<div class="mt-2 flex gap-4">${tender}${g2b}</div>` : ''}
            </div>
            <div class="mt-2 sm:mt-0 shrink-0 flex justify-between sm:block sm:text-right tabular-nums">
                <strong class="text-base">${money(row.amount)}</strong>
                <p class="text-gray-600">${label(row.date)}</p>
            </div></li>`;
    }

    function detail(data) {
        const s = data.summary;
        return `<button class="hs-link py-2 text-sm" data-back="1">← 검색 결과</button>
            <h2 class="mt-3 text-xl font-bold">${label(s.name)} <span class="text-sm font-normal text-gray-600">${label(s.bizno)}</span></h2>
            <p class="mt-2 text-lg font-semibold">계약 ${num(s.contract_count)}건 · 지분 반영 금액 ${money(s.total_amount)}</p>
            <p class="mt-1 text-sm text-gray-600">목록에는 계약 전체 금액을 표시합니다. 합계에는 업체 지분을 반영하고, 지분 정보가 없으면 전액을 더합니다. 낙찰 금액은 제외합니다.</p>
            ${s.contract_count ? `<div class="my-5 grid gap-5 lg:grid-cols-3 bg-gray-50 p-4 rounded-lg text-sm">
                ${breakdown('연도별 계약 · 지분 반영 금액', data.by_year)}
                ${breakdown('주요 수요기관', data.top_agencies)}
                ${breakdown('주요 분류', data.top_classifications)}
            </div>` : ''}
            <h3 class="mt-5 mb-2 font-semibold">계약 ${num(s.contract_count)}건 · 낙찰 ${num(s.award_count)}건</h3>
            <ul class="divide-y border-y text-sm">${data.items.map(project).join('')}</ul>${paging(data)}`;
    }

    async function load(page) {
        const id = ++requestId;
        const params = new URLSearchParams({page});
        if (!company) {
            params.set('q', query);
            listPage = page;
        }
        const path = company ? 'company/' + encodeURIComponent(company) : 'companies';
        status.textContent = '수주 이력을 불러오는 중입니다.';
        results.innerHTML = '';
        try {
            const res = await fetch('/api/awards/' + path + '?' + params);
            if (!res.ok) throw Error();
            const data = await res.json();
            if (id !== requestId) return;
            if (!data.total) {
                status.textContent = status.dataset.pending === '1'
                    ? '자료를 수집 중입니다. 수집이 끝난 뒤 다시 검색해 주세요.'
                    : '저장된 자료에 검색 결과가 없습니다. 업체명이나 사업자번호를 확인하세요.';
                return;
            }
            status.textContent = company ? '' : `‘${query}’ 검색 결과 ${num(data.total)}건`;
            results.innerHTML = company ? detail(data) : companies(data);
            results.focus();
        } catch {
            if (id !== requestId) return;
            status.textContent = '수주 이력을 불러오지 못했습니다. 다시 검색해 주세요.';
        }
    }

    form.addEventListener('submit', event => {
        event.preventDefault();
        query = input.value.trim();
        company = '';
        if (query) return load(1);
        ++requestId;
        results.innerHTML = '';
        status.textContent = '업체명이나 사업자번호를 입력하세요.';
        input.focus();
    });
    results.addEventListener('click', event => {
        const button = event.target.closest('button');
        if (!button || button.disabled) return;
        const {bizno, back, page} = button.dataset;
        if (bizno) {
            company = bizno;
            return load(1);
        }
        if (back) {
            company = '';
            return load(listPage);
        }
        if (page) return load(Number(page));
    });
})();
