// 놓친 공고 화면 (templates/cases.html): 공고 찾기, 추천 사유와 순위 비교.
// 외부에서 온 글자(공고 제목 등)는 반드시 safeHtml() 을 거쳐 넣는다 (common.js).

const SECTION_LABELS = {
    pre_tenders: '사전규격', urgent_tenders: '나라장터 입찰', recent_tenders: '기타 채널',
};
const VERDICT_STYLE = {
    '묶임': 'bg-gray-100 text-gray-700',
    '걸러짐': 'bg-red-50 text-red-700',
    '순위 낮음': 'bg-amber-50 text-amber-800',
    '표시 범위 안': 'bg-green-50 text-green-700',
};

async function api(url, opts = {}) {
    const res = await fetch(url, {
        headers: {'Content-Type': 'application/json'}, ...opts,
        body: opts.body ? JSON.stringify(opts.body) : undefined,
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
        const err = new Error(data.error || data.reason || `HTTP ${res.status}`);
        err.status = res.status; err.data = data;
        throw err;
    }
    return data;
}

// ── 놓친 공고 신고 ──────────────────────────────────────────────────────────

let lastQuery = '';

async function lookupMissed(ev) {
    ev.preventDefault();
    const q = document.getElementById('missed-q').value.trim();
    const box = document.getElementById('missed-candidates');
    document.getElementById('missed-result').innerHTML = '';
    if (!q) { box.innerHTML = '<p class="text-sm text-red-600">공고번호·주소·제목을 넣어 주세요.</p>'; return; }
    lastQuery = q;
    box.innerHTML = '<p class="text-sm text-gray-400">찾는 중…</p>';
    try {
        const {candidates} = await api('/api/missed/lookup', {method: 'POST', body: {q}});
        if (!candidates.length) {
            box.innerHTML = `
                <div class="rounded-lg border border-gray-200 p-3 text-sm space-y-2">
                    <p>입력하신 내용과 일치하는 공고를 찾지 못했습니다. 어디서 보셨는지 알려 주시면 수집처를 늘릴 때 참고하겠습니다.</p>
                    <div class="flex gap-2">
                        <input id="source-note" type="text" placeholder="예: OO진흥원 홈페이지 공지사항"
                               class="flex-1 min-w-0 border border-gray-300 rounded-lg px-3 py-1.5">
                        <button onclick="reportNotFound(this)" class="shrink-0 border border-gray-300 rounded-lg px-3 py-1.5 hover:bg-gray-50">출처 남기기</button>
                    </div>
                </div>`;
            return;
        }
        box.innerHTML = `<p class="text-xs text-gray-500">어느 공고인가요? (${candidates.length}건)</p>` +
            candidates.map(c => `
                <button onclick="diagnose(${c.id})" class="w-full text-left text-sm border border-gray-200 rounded-lg px-3 py-2 hover:bg-orange-50">
                    <span class="block truncate">${safeHtml(c.title)}</span>
                    <span class="text-xs text-gray-500">${safeHtml(c.source_site)} · ${safeHtml(c.status || '')} · ${safeHtml(c.created_at.replace('T', ' '))} 수집</span>
                </button>`).join('');
    } catch (e) {
        box.innerHTML = `<p class="text-sm text-red-600">${safeHtml(e.message)}</p>`;
    }
}

async function reportNotFound(btn) {
    btn.disabled = true;
    const note = document.getElementById('source-note').value.trim();
    try {
        await api('/api/missed/diagnose', {method: 'POST', body: {q: lastQuery, source_note: note}});
        btn.textContent = '출처를 남겼습니다';
        loadEval();
    } catch (e) {
        btn.disabled = false;
        alert('기록하지 못했습니다: ' + e.message);
    }
}

async function diagnose(tenderId) {
    const out = document.getElementById('missed-result');
    out.innerHTML = '<p class="text-sm text-gray-400">추천 목록을 확인하고 있습니다…</p>';
    try {
        const r = await api('/api/missed/diagnose', {method: 'POST', body: {tender_id: tenderId, q: lastQuery}});
        document.getElementById('missed-candidates').innerHTML = '';
        out.innerHTML = renderVerdict(r);
        loadEval();
    } catch (e) {
        out.innerHTML = `<p class="text-sm text-red-600">${safeHtml(e.message)}</p>`;
    }
}

const VERDICT_LABELS = {
    '수집 안 됨': '공고를 찾지 못함',
    '묶임': '다른 공고와 함께 표시',
    '걸러짐': '추천에서 제외',
    '순위 낮음': '첫 화면 밖',
    '표시 범위 안': '첫 화면에 추천',
};

const REASON_TEXT = {
    '관심 키워드 없음': '관심 키워드와 겹치는 낱말이 없었습니다.',
    '금액 범위 밖': '공고 금액이 설정한 범위를 벗어났습니다.',
    '직접 제외함': '직접 제외한 공고입니다.',
    '같은 공고의 다른 출처에서 직접 제외함': '다른 곳에 올라온 같은 공고를 직접 제외했습니다.',
    '추천공고에 해당하지 않는 출처·상태': '이 출처나 공고 상태는 추천 대상에 포함되지 않습니다.',
    '공고일이 최근 7일 밖 (또는 공고일 없음)': '공고일이 7일보다 오래됐거나 공고일을 확인할 수 없었습니다.',
    '공고일이 적재 시점보다 뒤': '공고일이 처음 수집한 시점보다 늦었습니다.',
    '결과공고': '결과를 알리는 공고는 추천하지 않습니다.',
    '마감이 지남 (또는 마감일 없음)': '이미 마감됐거나 마감일을 확인할 수 없었습니다.',
    '수의계약 (또는 입찰방식 없음)': '수의계약이거나 입찰 방식을 확인할 수 없었습니다.',
    '취소 또는 후속 차수가 확인된 공고': '이 공고는 취소됐거나 다음 차수의 공고가 나왔습니다.',
    '사업영역이 다름으로 제외한 공고와 유사해 추천에서 숨김': '사업영역이 달라 제외한 공고와 비슷해서 추천 목록에서 숨겼습니다.',
};

function explainReason(reason) {
    const keyword = reason.match(/^제외 키워드 '([\s\S]*)'$/);
    if (keyword) return `공고 제목에 제외 키워드 ‘${keyword[1]}’ 문구가 있었습니다.`;
    return REASON_TEXT[reason] || reason;
}

function fmtPart(v) {
    return v == null ? '–' : Number(v).toFixed(1) + '점';
}

function renderVerdict(r) {
    const style = VERDICT_STYLE[r.verdict] || 'bg-gray-100 text-gray-700';
    const section = SECTION_LABELS[r.section] || r.section;
    const reasons = r.reasons || [];
    let summary, detail = '';
    if (r.rank) {
        const result = r.verdict === '표시 범위 안'
            ? `추천 목록에 나왔습니다 · ${r.rank}번째`
            : '순위가 낮아 첫 화면에 안 보였습니다.';
        summary = `${section} 탭을 다시 계산한 결과, ${result}`;
        const parts = r.breakdown;
        detail = `<p>${safeHtml(section)}에서 ${r.pool}건 중 ${r.rank}번째였습니다. 첫 화면에는 15건까지 나옵니다.</p>
            <table class="text-xs text-gray-600 mt-1"><tbody>
                <tr><td class="pr-3">추천 점수</td><td class="text-right">${fmtPart(r.score)}</td></tr>
                <tr><td class="pr-3">키워드와 사업 유형</td><td class="text-right">${fmtPart(parts.base)}</td></tr>
                <tr><td class="pr-3">고른 공고와 닮은 정도</td><td class="text-right">${parts.case == null ? '이번 추천 점수에는 반영되지 않았습니다' : fmtPart(parts.case)}</td></tr>
                <tr><td class="pr-3">발주처 표시 (점수와 별도)</td><td class="text-right">${parts.agency === 'key' ? '중점 발주처' : parts.agency === 'low' ? '후순위 발주처 · 목록 맨 아래에 표시' : '없음'}</td></tr>
            </tbody></table>`;
    } else if (r.verdict === '묶임') {
        summary = '같은 공고가 여러 번 올라와 하나로 모았습니다.';
        const main = reasons[0]?.match(/(\d+)번으로 묶임$/);
        if (main) detail = `<p>하이서치에서 ${main[1]}번 공고로 모았습니다.</p>`;
    } else {
        summary = reasons.map(explainReason).join(' ') || '추천 대상에 포함되지 않았습니다.';
    }
    const addBtn = r.is_case
        ? '<span class="text-xs text-green-700">이미 추천에 참고할 사례로 저장했습니다.</span>'
        : `<button onclick="addCase(${r.tender.id}, this)" class="hs-btn-primary">추천에 참고할 사례로 추가</button>`;
    return `
        <div class="rounded-lg border border-gray-200 p-3 space-y-2 text-sm">
            <p class="font-medium truncate"><a href="/tender/${r.tender.id}" target="_blank" rel="noopener" class="hover:underline">${safeHtml(r.tender.title)}</a></p>
            <p class="rounded px-2 py-1 ${style}">${safeHtml(summary)}</p>
            <details class="text-gray-600 space-y-1">
                <summary class="cursor-pointer font-medium">자세히</summary>
                <p class="text-xs">${safeHtml(r.tender.source_site)} · ${safeHtml(r.as_of.replace('T', ' '))} 수집 시점 기준</p>
                ${detail}
            </details>
            <div class="pt-1">${addBtn}</div>
        </div>`;
}

async function addCase(tenderId, btn) {
    btn.disabled = true;
    try {
        const r = await api('/api/cases', {method: 'POST', body: {tender_id: tenderId, source: 'report'}});
        if (r.score_notice) alert(r.score_notice);
        btn.outerHTML = `<span class="text-xs text-green-700">추천에 참고할 사례로 저장했습니다.</span>`;
        loadEval();
    } catch (e) {
        btn.disabled = false;
        alert('사례를 저장하지 못했습니다. ' + e.message);
    }
}

// ── 순위 비교 ────────────────────────────────────────────────────────────────────

function fmtRank(m) {
    return (m && m.median !== null && m.median !== undefined) ? `${Number(m.median).toFixed(0)}등` : '-';
}

function metricTable(title, block) {
    const row = (name, m) => `<tr class="border-t">
        <td class="py-1 pr-3">${name}</td><td class="text-right pr-3">${fmtRank(m)}</td>
        <td class="text-right pr-3">${m ? m.top100 : '-'}</td><td class="text-right pr-3">${m ? m.top500 : '-'}</td>
        <td class="text-right">${m ? m.n : '-'}</td></tr>`;
    return `<div class="overflow-x-auto"><p class="text-xs font-medium text-gray-600 mb-1">${title}</p>
        <table class="w-full text-sm"><thead class="text-xs text-gray-500"><tr>
            <th class="text-left font-normal">방식</th><th class="text-right font-normal pr-3">중간 순위</th>
            <th class="text-right font-normal pr-3">100등 안</th><th class="text-right font-normal pr-3">500등 안</th>
            <th class="text-right font-normal">비교한 공고 수</th></tr></thead>
        <tbody>${row('키워드와 사업 유형', block.current)}${row('고른 공고와 닮은 정도', block.case)}</tbody></table></div>`;
}

async function loadEval() {
    try {
        const d = await api('/api/cases/eval');
        const latest = document.getElementById('eval-latest');
        const metrics = document.getElementById('eval-metrics');
        const counts = Object.entries(d.report_counts || {});
        document.getElementById('eval-details').hidden = !d.latest && !d.cases && !counts.length;
        if (!d.latest) {
            latest.textContent = d.cases ? '아직 순위를 비교하지 않았습니다.' : '관심공고나 추천에 참고할 사례를 먼저 추가해 주세요.';
            metrics.innerHTML = d.cases ? `<p>관심공고와 직접 고른 사례가 총 ${d.cases}건 있습니다.</p>` : '';
        } else {
            const m = d.latest.metrics;
            latest.textContent = m.answers === 0 ? '제목을 비교할 수 있는 공고가 없었습니다.'
                : m.answers === 1 ? '키워드와 사업 유형으로만 순위를 확인했습니다. 닮은 정도를 비교하려면 다른 공고의 제목도 필요합니다.'
                : '두 기준으로 순위를 비교했습니다. ‘자세히’에서 각 기준에 따른 순위를 확인하세요.';
            metrics.innerHTML = `<p class="text-xs text-gray-500 mb-2">${safeHtml(d.latest.run_at.replace('T', ' '))} 비교 · 고른 공고 ${m.answers}건${m.missing_vectors ? ` · 제목을 비교할 수 없어 제외한 공고 ${m.missing_vectors}건` : ''}</p>
                <div class="grid gap-4 md:grid-cols-2">
                    ${metricTable('관심 설정에 맞는 공고 중', m.filtered)}
                    ${metricTable('전체 공고 중 (관심 설정에 맞지 않으면 키워드와 사업 유형 점수는 0점)', m.all)}
                </div>`;
        }
        document.getElementById('eval-history').innerHTML = d.history.length > 1
            ? `<p class="text-xs font-medium text-gray-600 mb-1">지난 비교 결과 (관심 설정에 맞는 공고 중 중간 순위)</p>
               <ul class="text-xs text-gray-600 space-y-0.5">${d.history.map(h => `<li>${safeHtml(h.run_at.replace('T', ' '))} · 키워드와 사업 유형 ${fmtRank(h.metrics.filtered?.current)} / 닮은 정도 ${fmtRank(h.metrics.filtered?.case)} (고른 공고 ${h.metrics.answers}건)</li>`).join('')}</ul>`
            : '';
        document.getElementById('report-counts').innerHTML = counts.length
            ? `<p class="text-xs font-medium text-gray-600 mb-1">지금까지 확인한 결과</p>
               <p class="text-sm">${counts.map(([k, v]) => `${safeHtml(VERDICT_LABELS[k] || k)} ${v}건`).join(' · ')}</p>`
            : '';
    } catch (e) {
        document.getElementById('eval-latest').textContent = '비교 결과를 불러오지 못했습니다. ' + e.message;
    }
}

async function runEval() {
    const btn = document.getElementById('eval-run');
    btn.disabled = true; btn.textContent = '비교 중… (1분 넘게 걸릴 수 있습니다)';
    try {
        await api('/api/cases/eval', {method: 'POST'});
        await loadEval();
    } catch (e) {
        alert('순위를 비교하지 못했습니다. ' + e.message);
    } finally {
        btn.disabled = false; btn.textContent = '순위 비교하기';
    }
}

document.addEventListener('DOMContentLoaded', () => { loadEval(); });
