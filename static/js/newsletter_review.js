/* 뉴스레터 편집실 — 근거 대조 · 직접 편집 · 승인
 *
 * 편집자 모델
 *   문장 고치기 / 순서 바꾸기 / 잘라내기 / 헤드라인은 편집자가 직접 한다.
 *   다시 쓰기는 AI 가 '대안'을 가져오기만 하고, 채택은 편집자가 한다.
 *   AI 가 써온 것을 자동으로 갈아끼우면 편집자는 사후 확인자가 되고
 *   통제권이 사실상 AI 에게 넘어간다.
 *
 * 왜 전체 재렌더를 피하는가
 *   검증 결과·대안 패널은 해당 행의 일부만 교체한다. 카드 전체를 다시 그리면
 *   편집 중이던 textarea 내용이 날아간다.
 *
 * 발송 버튼은 이 화면에 없다. /newsletter/send 로 분리했다.
 */

let RUN_DATE = null;
let ITEMS = [];
let FOCUS = null;      // 내가 정하는 주제 설정 (계약서 48부) — null 이면 아직 못 불러옴
const VERIFY = {};     // insight_id → 검증 결과

const STATUS_LABEL = {
    pending:  { text: '검토 대기', cls: 'bg-amber-100 text-amber-800 border-amber-200' },
    approved: { text: '승인됨',   cls: 'bg-green-100 text-green-800 border-green-200' },
    skipped:  { text: '제외됨',   cls: 'bg-gray-100 text-gray-600 border-gray-200' },
};

function esc(s) {
    // 공통 함수(common.js)를 쓴다. 사본마다 바꾸는 글자가 달랐다(따옴표 누락 등).
    return safeHtml(s);
}

let toastTimer;
function toast(msg, isError) {
    const t = document.getElementById('toast');
    t.textContent = msg;
    t.className = t.className.replace(/bg-\w+-\d+/, isError ? 'bg-red-600' : 'bg-gray-900');
    t.classList.remove('hidden');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => t.classList.add('hidden'), 3600);
}

async function api(url, opts) {
    const r = await fetch(url, opts);
    let data = null;
    try { data = await r.json(); } catch (e) { /* 본문 없음 */ }
    if (!r.ok) throw new Error((data && data.error) || `HTTP ${r.status}`);
    return data;
}

/* ── 로딩 ─────────────────────────────────────────────── */

async function loadRuns() {
    const runs = await api('/api/newsletter/runs');
    const sel = document.getElementById('run-select');
    if (!runs.length) {
        sel.innerHTML = '<option value="">생성된 시사점 없음</option>';
        document.getElementById('insight-list').innerHTML =
            '<p class="text-gray-400 text-sm text-center py-8">' +
            '생성된 시사점이 없습니다. [빈자리 채우기]을 누르거나 07:30 자동 생성을 기다리세요.</p>';
        return;
    }
    sel.innerHTML = runs.map(r =>
        `<option value="${r.run_date}">${r.run_date} (${r.total}건)</option>`).join('');
    await loadRun();
    refreshSummary();
}

async function loadRun() {
    const select = document.getElementById('run-select');
    const date = select.value;
    if (date !== RUN_DATE && hasEdits()) { select.value = RUN_DATE; return; }
    const data = await api('/api/newsletter/run' + (date ? `?date=${date}` : ''));
    RUN_DATE = data.run_date;
    ITEMS = data.items || [];
    render();
    refreshSummary();
}

/* ── 렌더 ─────────────────────────────────────────────── */

function lintBadges(it) {
    const d = it.lint_detail || {};
    const blocking = d.blocking || [];
    const warning = d.warning || [];
    let html = '';
    if (blocking.length) {
        html += `<div class="mt-2 text-xs rounded border border-red-200 bg-red-50 px-3 py-2">
            <div class="font-semibold text-red-800 mb-1">검사 차단 ${blocking.length}건 — 수정 후 승인 가능</div>
            ${blocking.map(b => `<div class="text-red-700">· ${esc(b.label)}
                ${b.match ? `<span class="text-red-500">"${esc(b.match)}"</span>` : ''}</div>`).join('')}
        </div>`;
    }
    if (warning.length) {
        html += `<div class="mt-2 text-xs rounded border border-amber-200 bg-amber-50 px-3 py-2">
            <div class="font-semibold text-amber-800 mb-1">확인 권고 ${warning.length}건</div>
            ${warning.map(w => `<div class="text-amber-700">· ${esc(w.label)}
                ${w.match ? `<span class="text-amber-600">"${esc(w.match)}"</span>` : ''}</div>`).join('')}
        </div>`;
    }
    return html;
}

function visibleItems() {
    const active = ITEMS.filter(i => i.status !== 'skipped');
    return focusActive() ? active.slice(0, FOCUS.focus.count) : active;
}

function approvalTargets() {
    return visibleItems().filter(i => i.status === 'pending' && i.lint_ok);
}

const signalLabel = {like:'개별 승인', duplicate:'중복', dislike:'관심 없음', once:'이번만 제외'};

function card(it) {
    const st = STATUS_LABEL[it.status] || STATUS_LABEL.pending;
    const blocked = !it.lint_ok || it.status !== 'pending';
    const points = it.points || [];

    return `
<div class="card" data-id="${it.id}">
  <div class="px-4 py-3 space-y-2">

    <div class="flex flex-wrap items-start justify-between gap-2">
      <div class="min-w-0 flex-1" style="min-width:min(100%,260px)">
        <button type="button" class="text-left text-sm font-semibold hover:text-blue-700" onclick="cardEl(${it.id}).querySelector('details').toggleAttribute('open')">${esc(it.headline || it.topic)}</button>
        <p class="text-xs text-gray-600 my-1 line-clamp-2"><strong>${it.synthesis ? '시사점' : it.closing ? '판단 재료' : '사실'}</strong> · ${esc(it.synthesis || it.closing || points[0] || '')}</p>
        <div class="flex items-center gap-2 flex-wrap">
          <span class="text-xs font-semibold px-2 py-0.5 rounded border ${st.cls}">${st.text}</span>
          <span class="text-xs text-gray-500">${esc(it.category || '')}</span>
          <span class="text-xs text-gray-400">${it.synthesis ? '해석 포함' : '사실 중심'}${it.editor_signal ? ' · ' + esc(signalLabel[it.editor_signal]) : ''}</span>
          <span class="text-xs text-gray-400">${it.lint_ok ? '' : '검사 차단'}</span>
          ${it.closeness !== null && it.closeness !== undefined
            ? `<span class="text-xs font-semibold px-2 py-0.5 rounded border bg-blue-50 text-blue-800 border-blue-200" title="내가 정한 주제와 이 토픽 제목들의 가까움">주제 가까움 ${Math.round(it.closeness)}%</span>` : ''}
        </div>

      </div>
      <div class="flex items-center flex-wrap gap-1.5">
        ${it.status === 'skipped'
          ? `<button type="button" class="btn-secondary text-xs" onclick="setStatus(${it.id},'pending')">되돌리기</button>`
          : `<button type="button" class="btn-secondary text-xs" onclick="setStatus(${it.id},'skipped','duplicate')" title="같은 보도만 잠시 숨김 · 선호도 유지">중복</button>
             <button type="button" class="btn-secondary text-xs" onclick="setStatus(${it.id},'skipped','dislike')" title="같은 보도를 잠시 숨기고 관련 후보 순위를 낮춤">관심 없음</button>
             <button type="button" class="btn-secondary text-xs" onclick="setStatus(${it.id},'skipped','once')" title="이번 발행분에서만 제외 · 선호도 유지">이번만 제외</button>`}
        ${it.status === 'approved' ? `<button type="button" class="btn-secondary text-xs" onclick="setStatus(${it.id},'pending')">승인 취소</button>` : ''}
        ${it.status === 'pending' ? `<button type="button" class="text-xs px-3 py-1.5 rounded font-semibold
                ${blocked ? 'bg-gray-200 text-gray-400 cursor-not-allowed' : 'bg-green-600 text-white hover:bg-green-700'}"
                ${blocked ? 'disabled title="검사 차단 상태에서는 승인할 수 없습니다"' : ''}
                onclick="setStatus(${it.id},'approved','like')">승인</button>` : ''}
      </div>
    </div>

    <details class="space-y-3" data-editor>
      <summary class="text-xs text-blue-700 cursor-pointer">본문 편집 · 근거 대조</summary>
      <button type="button" class="btn-secondary text-xs" onclick="save(${it.id})">저장·재검사</button>
    <!-- 근거 대조 바 -->
    <div class="flex flex-wrap items-center gap-2 bg-gray-50 border border-gray-200 rounded px-3 py-2">
      <span class="text-xs font-semibold text-gray-700">근거 대조</span>
      <span class="text-xs text-gray-500" data-vsummary>아직 대조하지 않았습니다</span>
      <div class="ml-auto flex items-center gap-1.5">
        <button type="button" class="btn-secondary text-xs"
                onclick="runVerify(${it.id}, false)">수치·기관 대조</button>
        <button type="button" class="btn-secondary text-xs"
                onclick="runVerify(${it.id}, true)">AI 위치 지목</button>
        <button type="button" class="btn-secondary text-xs"
                onclick="toggleMaterial(${it.id})">재료 전체</button>
      </div>
    </div>
    <div data-material class="hidden"></div>

    <div>
      <label class="block text-xs font-semibold text-gray-600 mb-1">헤드라인</label>
      <input type="text" class="form-input text-sm w-full" data-f="headline"
             value="${esc(it.headline)}">
    </div>

    <div>
      <div class="flex items-center justify-between mb-1">
        <label class="block text-xs font-semibold text-gray-600">사실 항목
          <span class="text-gray-400 font-normal">▲▼ 로 순서를 바꿉니다</span></label>
        <button type="button" class="text-xs text-blue-600" onclick="addPoint(${it.id})">+ 항목 추가</button>
      </div>
      <div class="space-y-2" data-points>
        ${points.map((p, i) => pointRow(it.id, i, p)).join('') ||
          '<p class="text-xs text-gray-400">항목이 없습니다.</p>'}
      </div>
    </div>


    <div>
      <label class="block text-xs font-semibold text-gray-600 mb-1">시사점 · 종합 판단
        <span class="text-gray-400 font-normal">사실 항목 번호를 [1,2]처럼 표기합니다. 해석할 근거가 부족하면 비워 두세요.</span></label>
      <textarea class="form-input text-sm w-full" rows="2" data-f="synthesis">${esc(it.synthesis || '')}</textarea>
    </div>

    <div>
      <label class="block text-xs font-semibold text-gray-600 mb-1">마무리 — 판단 재료</label>
      <textarea class="form-input text-sm w-full" rows="2" data-f="closing">${esc(it.closing || '')}</textarea>
    </div>

    ${lintBadges(it)}
    </details>
  </div>
</div>`;
}

function pointRow(id, i, text) {
    return `<div class="border border-gray-100 rounded p-2" data-point>
      <div class="flex items-start gap-1.5">
        <div class="flex flex-col items-center gap-0.5 pt-1 shrink-0">
          <button type="button" class="text-gray-400 hover:text-gray-700 text-xs leading-none px-1"
                  title="위로" onclick="movePoint(this,-1)">&#9650;</button>
          <span class="text-xs text-gray-500 font-semibold" data-n>${i + 1}</span>
          <button type="button" class="text-gray-400 hover:text-gray-700 text-xs leading-none px-1"
                  title="아래로" onclick="movePoint(this,1)">&#9660;</button>
        </div>
        <textarea class="form-input text-sm flex-1" rows="2">${esc(text)}</textarea>
        <button type="button" class="text-gray-400 hover:text-red-600 text-lg leading-none pt-1.5 px-1 shrink-0"
                title="이 항목 잘라내기" onclick="removePoint(this)">&times;</button>
      </div>
      <div class="flex flex-wrap items-center gap-2 mt-1.5 ml-7" data-vbar>
        <button type="button" class="text-xs text-blue-600" onclick="openRewrite(${id}, this)">다시 쓰기 요청</button>
      </div>
      <div data-rw class="hidden ml-7 mt-2"></div>
    </div>`;
}

function render() {
    const btn = document.getElementById('btn-approve-all');
    btn.textContent = `대기 ${approvalTargets().length}건 일괄 승인`;
    btn.disabled = !approvalTargets().length;
    const old = new Map([...document.querySelectorAll('#insight-list .card[data-id]')].map(c => [Number(c.dataset.id), c]));
    const el = document.getElementById('insight-list');
    if (!ITEMS.length) {
        el.innerHTML = '<p class="text-gray-400 text-sm text-center py-8">이 날짜에 생성된 시사점이 없습니다.</p>';
        return;
    }
    // 주제 모드에서 노출 수보다 많으면 앞 N개만 발송 대상 — 나머지는 지우지 않고 접어 둔다
    // 제외한 카드는 목록에서 치우고 맨 아래에 접어 둔다 (되돌릴 수 있게 지우지는 않는다)
    const skipped = ITEMS.filter(i => i.status === 'skipped');
    const alive = ITEMS.filter(i => i.status !== 'skipped');
    const shown = visibleItems();
    const extra = alive.slice(shown.length);
    const skippedHtml = skipped.length
        ? `<details class="card" id="skipped-box"><summary class="card-body cursor-pointer text-sm text-gray-600">
             제외한 ${skipped.length}건 · 사유 확인 및 되돌리기</summary>
           <div class="space-y-4 p-3">${skipped.map(card).join('')}</div></details>` : '';
    if (!shown.length && !extra.length && skipped.length) {
        el.innerHTML = '<p class="text-gray-400 text-sm text-center py-6">남은 시사점이 없습니다. 제외한 것만 있습니다.</p>' + skippedHtml;
        document.getElementById('go-send').href = '/newsletter/send' + (RUN_DATE ? `?date=${encodeURIComponent(RUN_DATE)}` : '');
        Object.keys(VERIFY).forEach(id => paintVerify(Number(id)));
        return;
    }
    el.innerHTML = shown.map(card).join('') + (extra.length
        ? `<details class="card"><summary class="card-body cursor-pointer text-sm text-gray-600">
             노출 수 밖 ${extra.length}건 — 노출 수를 ${FOCUS.focus.count}개로 두어 발송 대상이 아닙니다 (지워지지 않았습니다)</summary>
           <div class="space-y-4 p-3">${extra.map(card).join('')}</div></details>` : '') + skippedHtml;
    for (const it of ITEMS) {
        const prev = old.get(it.id), next = cardEl(it.id);
        if (!prev || !next) continue;
        const editor = prev.querySelector('[data-editor]');
        if (editor?.dataset.dirty) next.querySelector('[data-editor]').replaceWith(editor);
        else if (editor?.open) next.querySelector('[data-editor]').open = true;
    }
    document.getElementById('go-send').href =
        '/newsletter/send' + (RUN_DATE ? `?date=${encodeURIComponent(RUN_DATE)}` : '');
    Object.keys(VERIFY).forEach(id => paintVerify(Number(id)));
}

/* ── 근거 대조 ─────────────────────────────────────────── */

async function runVerify(id, useAi) {
    const c = cardEl(id);
    const sum = c.querySelector('[data-vsummary]');
    sum.textContent = useAi ? 'AI 위치 지목 중... (항목당 10~20초)' : '대조 중...';
    try {
        const res = await api(`/api/newsletter/insight/${id}/verify${useAi ? '?ai=1' : ''}`);
        VERIFY[id] = res;
        paintVerify(id);
    } catch (e) {
        sum.textContent = '';
        toast(e.message, true);
    }
}

function paintVerify(id) {
    const c = cardEl(id);
    const res = VERIFY[id];
    if (!c || !res) return;

    const sum = c.querySelector('[data-vsummary]');
    if (!res.verifiable) {
        sum.innerHTML = res.material_rebuilt
            ? '<span class="text-amber-700">원본 재료가 저장되지 않은 시사점입니다 — 대조 불가. '
              + '토픽으로 재구성한 재료만 참고로 볼 수 있습니다.</span>'
            : '<span class="text-amber-700">재료가 없어 대조할 수 없습니다.</span>';
    } else {
        sum.innerHTML = res.flagged
            ? `<span class="text-amber-800 font-semibold">${res.flagged}개 항목에 확인할 것이 있습니다</span>`
              + `<span class="text-gray-400"> · 재료 ${res.material.length}건`
              + `${res.ai_used ? ' · AI 위치 지목 포함' : ' · 수치·기관만'}</span>`
            : `<span class="text-green-700">표시된 항목 없음</span>`
              + `<span class="text-gray-400"> · 재료 ${res.material.length}건`
              + `${res.ai_used ? ' · AI 위치 지목 포함' : ' · 수치·기관만'}</span>`;
    }

    const rows = c.querySelectorAll('[data-point]');
    (res.items || []).forEach(item => {
        const row = rows[item.i - 1];
        if (!row) return;
        const bar = row.querySelector('[data-vbar]');
        bar.innerHTML = vbarHtml(id, item, res);
        row.className = item.flags.length
            ? 'border border-amber-300 bg-amber-50/40 rounded p-2'
            : 'border border-gray-100 rounded p-2';
    });
}

function vbarHtml(id, item, res) {
    const chips = (item.cited || []).map(n => {
        const m = (res.material || []).find(x => x.n === n);
        return `<button type="button" class="text-xs font-semibold border border-blue-200
                bg-blue-50 text-blue-800 rounded px-1.5" title="${esc(m ? m.title : '')}"
                onclick="toggleMaterial(${id}, ${n})">${n}</button>`;
    }).join(' ');

    const state = !res.verifiable
        ? '<span class="text-xs text-gray-400">대조 불가</span>'
        : item.flags.length
            ? `<span class="text-xs text-amber-800 font-semibold">${item.flags.map(esc).join(' · ')}</span>`
            : '<span class="text-xs text-green-700">대조 통과</span>';

    const quotes = (item.ai || []).map(a => {
        const ok = a.quote_verified;
        const mm = a.subject_mismatch;
        return `<div class="text-xs border rounded px-2 py-1.5 mt-1
            ${ok ? (mm ? 'border-amber-200 bg-amber-50' : 'border-gray-200 bg-gray-50')
                 : 'border-red-200 bg-red-50'}">
          <div class="${ok ? 'text-gray-600' : 'text-red-700 font-semibold'}">
            ${ok ? `재료 [${a.material_n}] 에서 확인` : '재료에 없는 인용 — 믿지 마세요'}
            ${mm ? '<span class="text-amber-800 font-semibold">· 주어 확인 필요</span>' : ''}
          </div>
          <div class="text-gray-700 mt-0.5">"${esc((a.quote || '').slice(0, 180))}"</div>
          ${a.note ? `<div class="text-amber-800 mt-0.5">→ ${esc(a.note)}</div>` : ''}
        </div>`;
    }).join('');

    return `<span class="text-xs text-gray-400">근거</span> ${chips || '<span class="text-xs text-red-600">없음</span>'}
      <span class="text-gray-300">·</span> ${state}
      <button type="button" class="text-xs text-blue-600 ml-auto"
              onclick="openRewrite(${id}, this)">다시 쓰기 요청</button>
      <div class="w-full">${quotes}</div>`;
}

function toggleMaterial(id, only) {
    const c = cardEl(id);
    const box = c.querySelector('[data-material]');
    const res = VERIFY[id];
    if (!res) { toast('먼저 [수치·기관 대조]를 누르세요.'); return; }
    if (!box.classList.contains('hidden') && box.dataset.only == (only ?? '')) {
        box.classList.add('hidden');
        return;
    }
    const list = (res.material || []).filter(m => only == null || m.n === only);
    box.dataset.only = only ?? '';
    box.innerHTML = `<div class="border border-gray-200 rounded bg-gray-50 p-3 space-y-2">
      <div class="text-xs text-gray-500">
        ${only == null ? `재료 전체 ${list.length}건` : `재료 [${only}]`}
        ${res.material_rebuilt ? ' · <span class="text-amber-700">토픽으로 재구성된 재료 (원본 아님)</span>' : ''}
        · 조각 경계는 <code>⁄</code> 로 표시됩니다. 조각을 이어 읽지 마세요.
      </div>
      ${list.map(m => `<div class="text-xs border-t border-gray-200 pt-2">
        <div class="font-semibold text-gray-700">[${m.n}] ${esc(m.title)}</div>
        <div class="text-gray-400">${esc(m.source)}</div>
        <div class="text-gray-600 mt-1 leading-relaxed">${esc(m.body)}</div>
      </div>`).join('')}
    </div>`;
    box.classList.remove('hidden');
}

/* ── 다시 쓰기 — 대안을 가져오기만 한다 ───────────────── */

function openRewrite(id, btn) {
    const row = btn.closest('[data-point]');
    const box = row.querySelector('[data-rw]');
    if (!box.classList.contains('hidden')) { box.classList.add('hidden'); return; }
    const idx = [...row.parentElement.querySelectorAll('[data-point]')].indexOf(row) + 1;
    box.innerHTML = `<div class="border border-gray-200 rounded bg-gray-50 p-3 space-y-2">
      <div class="text-xs font-semibold text-gray-700">기자에게 다시 쓰기 요청</div>
      <div class="flex gap-1.5">
        <input type="text" class="form-input text-xs flex-1" data-note
               placeholder="무엇이 문제인지 한 줄 (비워도 됩니다)">
        <button type="button" class="btn-secondary text-xs whitespace-nowrap"
                onclick="requestRewrite(${id}, ${idx}, this)">요청</button>
      </div>
      <div data-alts></div>
      <p class="text-xs text-gray-500">채택하기 전에는 아무것도 바뀌지 않습니다.
        교체한 뒤에도 [저장·재검사] 를 누르기 전까지는 저장되지 않습니다.</p>
    </div>`;
    box.classList.remove('hidden');
}

async function requestRewrite(id, idx, btn) {
    const box = btn.closest('[data-rw]');
    const note = box.querySelector('[data-note]').value.trim();
    const alts = box.querySelector('[data-alts]');
    btn.disabled = true; btn.textContent = '요청 중...';
    alts.innerHTML = '<p class="text-xs text-gray-400">기자가 쓰는 중... (10~30초)</p>';
    try {
        const res = await api(`/api/newsletter/insight/${id}/rewrite`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ index: idx, note }),
        });
        if (!res.alternatives.length) {
            alts.innerHTML = '<p class="text-xs text-red-600">대안을 받지 못했습니다. 다시 요청해 보세요.</p>';
            return;
        }
        alts.innerHTML = `
          <div class="text-xs border border-gray-200 bg-white rounded px-2 py-1.5">
            <div class="text-gray-400 font-semibold">현재</div>
            <div class="text-gray-600 mt-0.5">${esc(res.current)}</div>
          </div>
          ${res.alternatives.map((a, i) => altHtml(a, i + 1)).join('')}`;
    } catch (e) {
        alts.innerHTML = `<p class="text-xs text-red-600">${esc(e.message)}</p>`;
    } finally {
        btn.disabled = false; btn.textContent = '요청';
    }
}

function altHtml(a, n) {
    const badge = a.ok
        ? '<span class="text-xs px-1.5 rounded bg-green-100 text-green-800">검사 통과</span>'
        : '<span class="text-xs px-1.5 rounded bg-red-100 text-red-800">검사 걸림</span>';
    const why = [
        ...(a.lint.blocking || []).map(b => b.label),
        ...(a.code.missing_numbers || []).map(x => `재료에 없는 수치 ${x}`),
        ...(a.code.missing_orgs || []).map(x => `재료에 없는 기관 ${x}`),
        ...(a.copy && a.copy.level === 'block'
            ? [`기사 문장 ${a.copy.max_run}자 그대로`] : []),
    ];
    return `<div class="text-xs border border-blue-200 bg-white rounded px-2 py-1.5 mt-1.5">
      <div class="flex items-center gap-1.5 flex-wrap">
        <span class="text-xs font-semibold bg-blue-800 text-white rounded px-1.5">대안 ${n}</span>
        <span class="text-gray-400 flex-1 min-w-0">${esc(a.approach)}</span>
        ${badge}
      </div>
      <div class="text-gray-800 mt-1 leading-relaxed" data-alt-text>${esc(a.text)}</div>
      ${why.length ? `<div class="text-red-700 mt-0.5">· ${why.map(esc).join(' · ')}</div>` : ''}
      <div class="flex gap-1.5 mt-1.5">
        <button type="button" class="btn-secondary text-xs" onclick="adoptAlt(this)">이 안으로 교체</button>
      </div>
    </div>`;
}

function adoptAlt(btn) {
    const text = btn.closest('[class*=border-blue]').querySelector('[data-alt-text]').textContent;
    const row = btn.closest('[data-point]');
    const ta = row.querySelector('textarea');
    ta.dataset.prev = ta.value;          // 되돌리기용
    ta.value = text;
    ta.closest('[data-editor]').dataset.dirty = '1';
    const bar = row.querySelector('[data-vbar]');
    if (!bar.querySelector('[data-undo]')) {
        bar.insertAdjacentHTML('beforeend',
            `<button type="button" data-undo class="text-xs text-gray-500 underline w-full text-left mt-1"
                     onclick="undoAdopt(this)">되돌리기 — 교체 전 문장으로</button>`);
    }
    row.querySelector('[data-rw]').classList.add('hidden');
    toast('교체했습니다. [저장·재검사] 를 눌러야 저장됩니다.');
}

function undoAdopt(btn) {
    const row = btn.closest('[data-point]');
    const ta = row.querySelector('textarea');
    if (ta.dataset.prev !== undefined) ta.value = ta.dataset.prev;
    ta.closest('[data-editor]').dataset.dirty = '1';
    btn.remove();
    toast('되돌렸습니다.');
}

/* ── 편집 ─────────────────────────────────────────────── */

function cardEl(id) {
    return document.querySelector(`#insight-list .card[data-id="${id}"]`);
}

function addPoint(id) {
    const box = cardEl(id).querySelector('[data-points]');
    const n = box.querySelectorAll('[data-point]').length;
    box.insertAdjacentHTML('beforeend', pointRow(id, n, ''));
    renumber(box);
}

function removePoint(btn) {
    const row = btn.closest('[data-point]');
    const box = row.parentElement;
    row.remove();
    renumber(box);
}

function movePoint(btn, dir) {
    const row = btn.closest('[data-point]');
    const box = row.parentElement;
    const sib = dir < 0 ? row.previousElementSibling : row.nextElementSibling;
    if (!sib || !sib.hasAttribute('data-point')) return;
    if (dir < 0) box.insertBefore(row, sib);
    else box.insertBefore(sib, row);
    renumber(box);
}

function renumber(box) {
    box.closest('[data-editor]').dataset.dirty = '1';
    box.querySelectorAll('[data-point]').forEach((row, i) => {
        const n = row.querySelector('[data-n]');
        if (n) n.textContent = i + 1;
    });
}

function collect(id) {
    const c = cardEl(id);
    const get = f => {
        const el = c.querySelector(`[data-f="${f}"]`);
        return el ? el.value.trim() : null;
    };
    const points = [...c.querySelectorAll('[data-point] textarea')]
        .map(t => t.value.trim()).filter(Boolean);
    return {
        headline: get('headline'),
        points,
        synthesis: get('synthesis'),
        closing: get('closing'),
    };
}

async function save(id) {
    try {
        const res = await api(`/api/newsletter/insight/${id}`, {
            method: 'PUT',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(collect(id)),
        });
        const i = ITEMS.findIndex(x => x.id === id);
        if (i >= 0) {
            ITEMS[i] = {
                ...ITEMS[i],
                headline: res.headline,
                mode: res.mode,
                editor_signal: res.status === 'pending' ? null : ITEMS[i].editor_signal,
                points: res.points,
                synthesis: res.synthesis,
                closing: res.closing_material,
                lint_ok: res.lint.ok ? 1 : 0,
                lint_detail: { blocking: res.lint.blocking, warning: res.lint.warning },
                // 승인된 항목을 고쳐 검사에 걸리면 서버가 승인을 푼다
                status: res.status || ITEMS[i].status,
            };
        }
        // 문장이 바뀌었으니 이전 대조 결과는 더 이상 유효하지 않다
        delete cardEl(id).querySelector('[data-editor]').dataset.dirty;
        delete VERIFY[id];
        render();
        refreshSummary();
        invalidatePool();
        toast(res.lint.ok ? '저장했습니다. 검사 통과. 근거 대조는 다시 눌러주세요.' :
              `저장했습니다. 검사 차단 ${res.lint.blocking.length}건 남음.`, !res.lint.ok);
    } catch (e) {
        toast(e.message, true);
    }
}

function edited(id) {
    return !!cardEl(id)?.querySelector('[data-editor]')?.dataset.dirty;
}
async function setStatus(id, status, signal = null) {
    if (edited(id)) return toast('수정한 내용을 먼저 저장해 주세요.', true);
    try {
        await api(`/api/newsletter/insight/${id}/status`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ status, signal }),
        });
        const it = ITEMS.find(x => x.id === id);
        if (it) Object.assign(it, {status, editor_signal: signal});
        invalidatePool();
        render();
        refreshSummary();
        if (status !== 'approved') {
            api('/api/newsletter/focus').then(data => {
                if (FOCUS) { FOCUS.hidden = data.hidden; paintHidden(); }
            }).catch(e => toast(e.message, true));
        }
        toast(({duplicate:'중복으로 제외했습니다. 선호도는 그대로입니다.',
            dislike:'제외했습니다. 관련 기사 순위를 낮춥니다.',
            once:'이번 발행분에서만 제외했습니다.', like:'승인했습니다. 관련 기사 순위에 반영합니다.'})[signal]
            || '검토 대기로 되돌렸습니다. 선호도 반영도 취소했습니다.');
    } catch (e) {
        toast(e.message, true);
    }
}

async function approveAll() {
    const targets = approvalTargets();
    const button = document.getElementById('btn-approve-all');
    if (targets.some(i => edited(i.id))) return toast('수정한 내용을 먼저 저장해 주세요.', true);
    if (!targets.length) { toast('승인할 항목이 없습니다.'); return; }
    button.disabled = true;
    let done = 0;
    for (const it of targets) {
        if (!approvalTargets().includes(it) || edited(it.id)) continue;
        try {
            await api(`/api/newsletter/insight/${it.id}/status`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ status: 'approved' }),
            });
            it.status = 'approved';
            done++;
        } catch (e) { toast(e.message, true); }
    }
    render();
    toast(`${done}건 승인 · ${targets.length - done}건 실패`, done !== targets.length);
    refreshSummary();
}

async function refreshSummary() {
    try {
        const runs = await api('/api/newsletter/runs');
        const r = runs.find(x => x.run_date === RUN_DATE);
        if (r) {
            document.getElementById('run-summary').textContent =
                `대기 ${r.pending} · 승인 ${r.approved} · 제외 ${r.skipped}` +
                (r.blocked ? ` · 차단 ${r.blocked}` : '');
        }
    } catch (e) { /* 요약은 실패해도 무시 */ }
}

async function generateNow() {
    if (hasEdits()) return;
    const btn = document.getElementById('btn-gen');
    btn.disabled = true;
    btn.textContent = '생성 중... (1~3분)';
    try {
        const res = await api('/api/newsletter/generate', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ days: 3, top_n: 3 }),
        });
        invalidatePool();
        toast(res.saved ? `${res.saved}건 생성 — 통과 ${res.ok}, 차단 ${res.blocked}` : '추가된 기사가 없습니다. 오늘의 기사 찾기에서 직접 선택할 수 있습니다.');
        await loadRuns();
    } catch (e) {
        toast(e.message, true);
    } finally {
        btn.disabled = false;
        btn.textContent = '빈자리 채우기';
    }
}

/* ── 내가 정하는 주제 ───────────────────────────────────── */

function focusActive() {
    return !!(FOCUS && FOCUS.focus.enabled && FOCUS.focus.queries.length);
}

async function loadFocus() {
    FOCUS = await api('/api/newsletter/focus');
    const f = FOCUS.focus;
    document.getElementById('focus-enabled').checked = f.enabled;
    document.getElementById('focus-switch-text').textContent = f.enabled ? '켜짐' : '꺼짐';
    document.getElementById('focus-text').value = f.text;
    document.getElementById('focus-queries').value = f.queries.join('\n');
    const cnt = document.getElementById('focus-count');
    cnt.min = FOCUS.limits.count_min; cnt.max = FOCUS.limits.count_max; cnt.value = f.count;
    document.getElementById('focus-hide').value = f.hide_days;
    document.getElementById('focus-summary').textContent = focusActive()
        ? `켜짐 · "${f.text.slice(0, 40)}" · 노출 ${f.count}개 · 숨긴 토픽 ${FOCUS.hidden.length}`
        : '꺼짐 — 자동으로 토픽을 고릅니다';
    paintHidden();
}

function paintHidden() {
    const box = document.getElementById('focus-hidden');
    const list = document.getElementById('focus-hidden-list');
    box.classList.toggle('hidden', !FOCUS.hidden.length);
    list.innerHTML = FOCUS.hidden.map(h => `
        <div class="flex items-center gap-2 text-xs border border-gray-100 rounded px-2 py-1">
            <span class="min-w-0 flex-1 truncate">${esc(h.headline || h.topic)}
                <span class="text-gray-400">· ${esc(h.hidden_until.slice(0, 10))} 까지</span></span>
            <button type="button" class="btn-secondary text-xs" onclick="restoreHidden(${h.id})">되살리기</button>
        </div>`).join('');
}

async function restoreHidden(id) {
    try {
        await api(`/api/newsletter/focus/hidden/${id}`, { method: 'DELETE' });
        await loadFocus();
        invalidatePool();
        toast('되살렸습니다. 다음 생성부터 다시 후보가 됩니다.');
    } catch (e) { toast(e.message, true); }
}

// 스위치: 저장돼 있는 주제·검색어는 그대로 두고 켜짐/꺼짐만 바꿔 저장한다 (입력창에서 고치던 값은 저장하지 않는다)
async function toggleFocus(el) {
    const want = el.checked;
    el.disabled = true;
    const f = FOCUS ? FOCUS.focus : null;
    try {
        if (!f) throw new Error('설정을 아직 불러오지 못했습니다.');
        await api('/api/newsletter/focus', {
            method: 'PUT', headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ enabled: want, text: f.text, queries: f.queries, count: f.count, hide_days: f.hide_days }) });
        await loadFocus();
        render();
        invalidatePool();
        document.getElementById('candidates').open = true;
        toast(want ? '주제 설정을 켰습니다. 다음 생성부터 이 주제로 고릅니다. 지금 바로 모으려면 [저장하고 수집·생성]을 누르세요.'
                   : '주제 설정을 껐습니다. 기본 후보에서 고르거나 새 기사를 수집하세요.');
    } catch (e) {
        el.checked = !want;      // 저장되지 않았으므로 스위치를 되돌린다 (검색어가 없으면 켤 수 없다)
        toast(e.message, true);
    } finally {
        el.disabled = false;
    }
}

async function proposeQueries() {
    const text = document.getElementById('focus-text').value.trim();
    const btn = document.getElementById('btn-propose');
    btn.disabled = true; btn.textContent = '제안받는 중...';
    try {
        const res = await api('/api/newsletter/focus/propose', {
            method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ text }) });
        document.getElementById('focus-queries').value = res.queries.join('\n');
        toast(`검색어 ${res.queries.length}개를 제안했습니다. 확인·수정한 뒤 저장하세요.`);
    } catch (e) { toast(e.message, true); }
    finally { btn.disabled = false; btn.textContent = '검색어 제안받기'; }
}

async function saveFocus(thenRun) {
    const body = {
        enabled: document.getElementById('focus-enabled').checked,
        text: document.getElementById('focus-text').value,
        queries: document.getElementById('focus-queries').value.split('\n').map(s => s.trim()).filter(Boolean),
        count: document.getElementById('focus-count').value,
        hide_days: document.getElementById('focus-hide').value,
    };
    try {
        await api('/api/newsletter/focus', {
            method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
        await loadFocus();
        render();
        invalidatePool();
        if (!thenRun) { toast('저장했습니다.'); return; }
        if (hasEdits()) return;
        if (!focusActive()) { document.getElementById('candidates').open = true; return loadPool(true); }
        const btn = document.getElementById('btn-focus-run');
        btn.disabled = true; btn.textContent = '수집·생성 중... (1~3분)';
        try {
            const r = await api('/api/newsletter/focus/run', { method: 'POST' });
            toast(`기사 ${r.collected}건 수집(신규 ${r.new}) · ${r.saved}건 생성`);
            await loadRuns();
        } finally { btn.disabled = false; btn.textContent = '저장하고 수집·생성'; }
    } catch (e) { toast(e.message, true); }
}

document.addEventListener('DOMContentLoaded', () => {
    loadFocus().catch(e => toast(e.message, true)).finally(() => {
        loadRuns().catch(e => toast(e.message, true));
    });
});

document.addEventListener('input', e => {
    const editor = e.target.closest('[data-editor]');
    if (editor && e.target.matches('[data-f], [data-point] textarea')) editor.dataset.dirty = '1';
});

function hasEdits() {
    if (!document.querySelector('[data-editor][data-dirty]')) return false;
    toast('편집 중인 기사를 먼저 저장해 주세요.', true);
    return true;
}

let pool = null, poolVersion = 0;
function invalidatePool() {
    pool = null;
    poolVersion++;
    document.getElementById('refresh-news').disabled = false;
    if (document.getElementById('candidates').open) loadPool();
}

async function loadPool(refresh = false) {
    const version = ++poolVersion;
    const msg = document.getElementById('pool-status');
    const btn = document.getElementById('refresh-news');
    btn.disabled = true;
    pool = {items: []};
    document.getElementById('pool-list').replaceChildren();
    msg.textContent = refresh ? '새 기사를 수집하는 중…' : '후보를 찾는 중…';
    try {
        const data = await api('/api/newsletter/candidates', {
            method: 'POST', headers: {'Content-Type':'application/json'}, body: JSON.stringify({refresh})
        });
        if (version !== poolVersion) return;
        pool = data;
        paintPool();
    } catch (e) {
        if (version === poolVersion) { pool = null; msg.textContent = e.message; }
    } finally {
        if (version === poolVersion) btn.disabled = false;
    }
}

function paintPool() {
    if (!pool?.date) return;
    const q = document.getElementById('candidate-search').value.trim().toLowerCase();
    const rows = [];
    pool.items.forEach((t, i) => {
        if (!`${t.title} ${t.topic}`.toLowerCase().includes(q)) return;
        rows.push(`<div class="flex items-center gap-3 py-2 text-sm">
            <div class="flex-1">${esc(t.title)}<div class="text-xs text-gray-500">${esc(t.source || '')} · 관련 보도 ${t.count}건${t.preference ? ` · 선호도 ${t.preference > 0 ? '+' : ''}${t.preference}% (${esc(t.matches.join(' · '))})` : ''}</div></div>
            <button type="button" class="btn-secondary text-xs shrink-0" onclick="addCandidate(${i},this)">초안 추가</button></div>`);
    });
    document.getElementById('pool-status').textContent =
        `${pool.active ? '설정 주제' : '기본 주제'} · 최근 3일 후보 ${rows.length}건 · ${pool.date} 대기 목록에 추가됩니다.`;
    document.getElementById('pool-list').innerHTML = rows.join('') || '일치하는 후보가 없습니다.';
}

async function addCandidate(i, btn) {
    if (hasEdits()) return;
    const {topic, title} = pool.items[i];
    btn.disabled = true;
    btn.textContent = '작성 중…';
    try {
        await api('/api/newsletter/candidates', {
            method: 'POST', headers: {'Content-Type':'application/json'},
            body: JSON.stringify({topic, title, date:pool.date})
        });
        await loadRuns();
        invalidatePool();
        toast(focusActive() && ITEMS.filter(t=>t.status !== 'skipped').length > FOCUS.focus.count
            ? '노출 수 밖에 추가했습니다. 기존 기사를 제외하면 올라옵니다.' : '오늘의 검토 대기에 추가했습니다.');
    } catch (e) { toast(e.message, true); }
    finally { btn.disabled = false; btn.textContent = '초안 추가'; }
}
