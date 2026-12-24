// 공고 한 줄 — 대시보드·검색·관심공고가 함께 쓴다 (2026-11 디자인 개편, B 목록형).
// 외부에서 온 글자(제목·기관)는 common.js 의 safeHtml/highlightSafe 를 거쳐 넣는다.
// 표시 규칙: docs/superpowers/specs/2026-11-24-hisearch-design-refresh-design.md

// 이전 응답에만 표시용 headline_price가 없다.
function hsHeadlinePrice(t) {
    return t.headline_price === undefined ? t.estimated_price : t.headline_price;
}

// 금액: 1억 이상 "5.5억", 1만원 이상 "3,000만원", 없으면 "금액 미정"
function hsPrice(won) {
    const n = Number(won);
    if (!won || !isFinite(n) || n <= 0) return '금액 미정';
    if (n >= 1e8) {
        const eok = Math.round(n / 1e7) / 10;           // 소수 한 자리
        return (Number.isInteger(eok) ? String(eok) : eok.toFixed(1)) + '억';
    }
    if (n >= 1e4) return Math.round(n / 1e4).toLocaleString('ko-KR') + '만원';
    return n.toLocaleString('ko-KR') + '원';
}

// 마감: days_left(서버 계산) 기준. 오늘~2일 빨강, 3~7일 주황, 그 이상 회색
function hsInactive(t) {
    if (t && (t.inactive_reason === '취소' || t.status === '취소공고' || t.status === '취소')) return '취소';
    return t && t.inactive_reason === '이전 공고' ? '이전 공고' : '';
}
const hsDateKst = new Intl.DateTimeFormat('sv-SE', {timeZone: 'Asia/Seoul'});
// 한국 달력 기준으로 같은 해의 앞뒤 6개월까지만 연도를 생략한다.
function hsShortDate(value, now = new Date()) {
    const date = String(value || '').slice(0, 10);
    if (!/^\d{4}-\d{2}-\d{2}$/.test(date)) return '';
    const [year, month, day] = date.split('-').map(Number);
    const [thisYear, thisMonth, today] = hsDateKst.format(now).split('-').map(Number);
    const months = month - thisMonth;
    const showYear = year !== thisYear || Math.abs(months) > 6
        || (months === 6 && day > today) || (months === -6 && day < today);
    return date.slice(showYear ? 0 : 5).replaceAll('-', '/');
}

function hsDday(t, now = new Date()) {
    const inactive = hsInactive(t);
    if (inactive) return { cls: '', top: '공고', big: inactive === '취소' ? '취소' : '변경', label: inactive };
    if (t && (t.status === '결과공고' || t.notice_kind === '결과')) return { cls: '', top: '결과', big: '공고', label: '결과공고' };
    // 정렬·필터의 days_left는 바꾸지 않고 표시할 때만 달력 날짜를 비교한다.
    const date = Date.parse(t?.deadline_date?.slice(0, 10));
    const d = Number.isFinite(date) ? (date - Date.parse(hsDateKst.format(now))) / 86400000 : t?.days_left;
    if (t?.application_closed && !(d < 0)) return { cls: '', top: '접수', big: '마감', label: '접수 종료' };
    const alt = t?.alternate_date;
    if (d == null && ['개찰', '제안서 마감'].includes(alt?.label)) {
        const big = hsShortDate(alt.date, now);
        if (big) return { cls: '', top: alt.label, big, label: alt.label + ' ' + big, alternate: true };
    }
    if (d == null) return { cls: '', top: '마감일', big: '없음', label: '마감 미정' };
    if (d < 0) return { cls: '', top: '마감', big: `${-d}일 지남`, label: `마감 ${-d}일 지남` };
    if (d === 0) return { cls: 'hs-dd-bad', top: '오늘', big: '마감', label: '오늘 마감' };
    const label = 'D-' + d;
    return { cls: d <= 2 ? 'hs-dd-bad' : d <= 7 ? 'hs-dd-warn' : '', top: '마감', big: label, label };
}

// 신규: 최근 24시간 안에 새로 수집된 공고. created_at 은 UTC 로 저장된다 (표준시 표기가 없으면 UTC 로 읽는다)
const HS_NEW_HOURS = 24;
function hsCollectedMs(t) {
    if (!t || !t.created_at) return null;
    const s = String(t.created_at);
    const ms = Date.parse(/[zZ]|[+-]\d\d:?\d\d$/.test(s) ? s : s + 'Z');
    return isNaN(ms) ? null : ms;
}
function hsIsNew(t, nowMs) {
    const ms = hsCollectedMs(t);
    if (ms === null) return false;
    const age = (nowMs === undefined ? Date.now() : nowMs) - ms;
    return age >= 0 && age <= HS_NEW_HOURS * 3600 * 1000;
}

// 구분: 사전규격 / 나라장터 입찰 / 기타 채널
function hsKind(t) {
    if ((t.status || '') === '사전규격') return { key: 'pre', label: '사전규격', cls: 'hs-chip-pre' };
    const src = t.source_site || '';
    if (src.indexOf('나라장터') >= 0 || src.indexOf('g2b') >= 0) return { key: 'g2b', label: '나라장터 입찰', cls: 'hs-chip-g2b' };
    return { key: 'other', label: '기타 채널', cls: 'hs-chip-other' };
}

// 기관: 조달청 대행이면 수요기관, 중소벤처24 는 수요기관 우선
function hsAgency(t) {
    if (t.source_site === '중소벤처 24') return t.demand_agency || t.agency || '-';
    if (t.agency && t.agency.indexOf('조달청') >= 0 && t.demand_agency) return t.demand_agency;
    return t.agency || t.demand_agency || '-';
}

function hsStarButton(t, bookmarked) {
    const on = bookmarked && bookmarked.has(t.id);
    return `<button type="button" class="hs-icon-btn hs-star${on ? ' on' : ''}" aria-pressed="${on}" aria-label="${on ? '관심공고에서 빼기' : '관심공고에 담기'}" onclick="hsToggleBookmark(${t.id}, this)">
        <svg width="18" height="18" viewBox="0 0 24 24" fill="${on ? 'currentColor' : 'none'}" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="M12 3l2.7 5.6 6.1.9-4.4 4.3 1 6.1L12 17l-5.4 2.9 1-6.1L3.2 9.5l6.1-.9z"></path></svg>
    </button>`;
}

// 색은 화면에 나온 공고끼리 견주지 않고 100점 만점 기준으로 정한다 — 같은 점수는 어느 화면에서나 같은 색.
// 30점 이하 빨강 → 60점 노랑 → 90점 이상 녹색
const HS_SCORE_RED = 30, HS_SCORE_GREEN = 90;
function hsScoreHue(score) {
    const t = (score - HS_SCORE_RED) / (HS_SCORE_GREEN - HS_SCORE_RED);
    return Math.round(Math.max(0, Math.min(1, t)) * 130);      // 0 = 빨강, 65 = 노랑, 130 = 녹색
}
function hsScoreStyle(score) {
    if (score === null || score === undefined) return 'background: var(--hs-surface); color: var(--hs-muted)';
    const h = hsScoreHue(Number(score));
    return `background: hsl(${h}, 75%, 89%); color: hsl(${h}, 80%, 23%)`;
}

// 채점에서 실제로 일치한 낱말만 사용한다. 제목 강조용 검색어는 근거가 아니다.
function hsScoreTip(score, bd, matches, type) {
    if (score === null || score === undefined) return '적합도 없음';
    const why = ['적합도 ' + Number(score).toFixed(1)];
    if (Array.isArray(matches)) {
        why.push(matches.length ? '관심 키워드 ' + matches.map(m => m.keyword).join(', ') : '일치한 관심 키워드 없음');
    }
    if (type && type !== '기타' && bd?.type > 0) why.push('사업 유형 ' + type);
    if (bd?.case != null) why.push('담은 공고와 닮음 ' + Number(bd.case).toFixed(1));
    return why.join(' · ');
}

function hsScoreMatches(t, type) {
    if (!Array.isArray(t.score_matches)) return '';
    const chips = t.score_matches.map(m => {
        const word = hsEsc(m.keyword);
        return `<button type="button" class="hs-chip hs-match-word" data-keyword="${word}"
            title="이 낱말 제외" aria-label="이 낱말 제외 · ${word}" onclick="excludeMatchedKeyword(this)">${word} <span aria-hidden="true">×</span></button>`;
    });
    if (type) chips.push(`<span class="hs-chip">사업 유형 · ${hsEsc(type)}</span>`);
    if (t.score_breakdown?.case != null) chips.push(`<span>담은 공고와 닮음 ${Number(t.score_breakdown.case).toFixed(1)}점</span>`);
    return chips.length ? '<div class="hs-match-list">' + chips.join('') + '</div>' : '';
}

// 발주처 표시 — 점수와 별도다. bd.agency: 'key'(중점) / 'low'(후순위) / 없음
function hsAgencyMark(t) {
    const m = t && t.score_breakdown && t.score_breakdown.agency;
    return (m === 'key' || m === 'low') ? m : null;
}
function hsAgencyChip(bd) {
    const m = bd && bd.agency;
    if (m === 'key') return '<span class="hs-chip hs-chip-key" title="중점으로 등록한 발주처 — 적합도에는 들어가지 않습니다">중점 발주처</span>';
    if (m === 'low') return '<span class="hs-chip hs-chip-low" title="후순위로 등록한 발주처 — 적합도는 그대로이고 목록 아래에 나옵니다">후순위 발주처</span>';
    return '';
}
// 목록 순서 (서버의 relevance.rank_key 와 같은 규칙): 후순위 발주처는 맨 아래 → 적합도 높은 순 → 같으면 중점 발주처 먼저 → 받은 순서
function hsRankSort(items) {
    const key = t => { const m = hsAgencyMark(t); return [m === 'low' ? 1 : 0, -(t.relevance_score ?? -1), m === 'key' ? 0 : 1]; };
    return items.map((t, i) => [t, i, key(t)])
        .sort((a, b) => (a[2][0] - b[2][0]) || (a[2][1] - b[2][1]) || (a[2][2] - b[2][2]) || (a[1] - b[1]))
        .map(x => x[0]);
}

// ── 이유 칩과 자격 확인 표시 (제품 계약서 5부) ────────────────────────────────
function hsEsc(v) {
    return String(v === null || v === undefined ? '' : v)
        .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;').replace(/'/g, '&#39;');
}
// 내가 켜 둔 규칙에 걸린 공고의 표시. 표시만 붙는다 — 적합도와 순서는 그대로다.
function hsFlagChip(t) {
    // '자격 가능 · 참여 안 함' 으로 남긴 공고는 회색 배지를 하나 더 붙인다 (표시만 — 적합도·순서는 그대로)
    const pass = t && t.pass_label
        ? `<span class="hs-chip hs-chip-pass" title="자격은 되지만 들어가지 않기로 한 공고입니다 — 적합도와 순서는 그대로입니다">참여 안 함: ${hsEsc(t.pass_label)}</span>` : '';
    const flags = t && t.eligibility_flags;
    if (!flags || !flags.length) return pass;
    return `<span class="hs-chip hs-chip-flag" title="내가 켜 둔 규칙에 걸린 공고입니다 — 적합도와 순서는 그대로입니다">자격 확인 필요: ${flags.map(f => hsEsc(f.label)).join(', ')}</span>` + pass;
}
const HS_REASON_GROUP_LABEL = { ineligible: '자격이 안 됨', other: '그 밖의 이유', like: '담는 이유', eligible: '검토 결과', pass: '참여 안 함' };
// 이유 칩 버튼들 (groups 에 든 묶음만, 묶음 순서대로)
function hsReasonPickerHtml(options, groups) {
    return groups.map(g => {
        const chips = options.filter(o => o.group === g)
            .map(o => `<button type="button" class="hs-reason-chip" data-reason="${hsEsc(o.code)}">${hsEsc(o.label)}</button>`).join('');
        return chips ? `<div class="hs-reason-group"><span class="hs-reason-group-label">${hsEsc(HS_REASON_GROUP_LABEL[g] || g)}</span>${chips}</div>` : '';
    }).join('');
}
let _hsReasonOptions = null;
async function hsLoadReasonOptions() {
    if (!_hsReasonOptions) {
        const res = await fetch('/api/reasons/options');
        if (!res.ok) throw new Error(res.status);
        _hsReasonOptions = await res.json();
    }
    return _hsReasonOptions;
}
// anchorEl 아래에 이유 선택기를 띄운다. 칩을 누르면 onPick([코드]) 뒤 닫힌다. 바깥을 누르거나 Esc 면 그냥 닫힌다.
function hsCloseReasonPicker() {
    const old = document.getElementById('hs-reason-picker');
    if (old) { if (old._cleanup) old._cleanup(); old.remove(); }
}
async function hsOpenReasonPicker(anchorEl, cfg) {
    hsCloseReasonPicker();
    let data;
    try { data = await hsLoadReasonOptions(); } catch (e) { alert('이유 목록을 불러오지 못했습니다.'); return; }
    const box = document.createElement('div');
    box.id = 'hs-reason-picker';
    box.className = 'hs-reason-picker';
    box.setAttribute('role', 'dialog');
    box.setAttribute('aria-label', cfg.title || '이유 고르기');
    box.innerHTML = `<div class="hs-reason-title">${hsEsc(cfg.title || '왜 제외하나요?')}</div>` + hsReasonPickerHtml(data.options, cfg.groups || data.dismiss_groups);
    document.body.appendChild(box);
    // 누른 단추 바로 아래, 화면 밖으로 나가지 않게
    const r = anchorEl.getBoundingClientRect();
    const w = Math.min(320, window.innerWidth - 16);
    box.style.width = w + 'px';
    box.style.left = Math.max(8, Math.min(window.innerWidth - w - 8, r.right - w)) + window.scrollX + 'px';
    const below = r.bottom + 6 + box.offsetHeight <= window.innerHeight;
    box.style.top = (below ? r.bottom + 6 : Math.max(8, r.top - box.offsetHeight - 6)) + window.scrollY + 'px';
    const onDoc = e => { if (!box.contains(e.target) && e.target !== anchorEl && !anchorEl.contains(e.target)) hsCloseReasonPicker(); };
    const onKey = e => { if (e.key === 'Escape') { hsCloseReasonPicker(); anchorEl.focus(); } };
    box._cleanup = () => { document.removeEventListener('mousedown', onDoc, true); document.removeEventListener('keydown', onKey, true); };
    setTimeout(() => { document.addEventListener('mousedown', onDoc, true); document.addEventListener('keydown', onKey, true); }, 0);
    box.addEventListener('click', e => {
        const chip = e.target.closest('[data-reason]');
        if (!chip) return;
        hsCloseReasonPicker();
        cfg.onPick([chip.dataset.reason]);
    });
    const first = box.querySelector('[data-reason]');
    if (first) first.focus();
}

// 공고 한 줄 — 항상 두 줄이다. 앞 칸: 적합도 / 첫 줄: 제목 / 둘째 줄: 구분·기관·금액·유형 … / 오른쪽: 마감·버튼
// opts: { keywords, bookmarked:Set, dismiss:bool, announced:bool(공고일), origin:bool(원문 링크),
//         metaHtml:string(둘째 줄 끝에 붙일, 이미 이스케이프된 HTML), actionsHtml:string,
//         noAgencyChip:bool(중점 발주처 탭처럼 발주처별로 이미 묶어 보여 줄 때) }
function renderTenderRow(t, opts) {
    opts = opts || {};
    const dd = hsDday(t);
    const price = hsHeadlinePrice(t);
    const kind = hsKind(t);
    const title = typeof cleanNoticeTitle === 'function' ? cleanNoticeTitle(t.title || '') : (t.title || '');
    // 추천은 서버의 표시용 일치어를 쓰고, 상세검색은 직접 입력한 숫자도 강조한다.
    const words = opts.explain && Array.isArray(t.matched_keywords) ? t.matched_keywords : opts.keywords || [];
    const kws = words.filter(k => k && title.toLowerCase().indexOf(String(k).toLowerCase()) >= 0);
    const titleHtml = typeof highlightSafe === 'function' ? highlightSafe(title, kws, 'hs-mark') : safeHtml(title);
    const badges = typeof getNoticeBadgesHtml === 'function' ? getNoticeBadgesHtml(t.title || '') : '';
    const score = (t.relevance_score !== undefined && t.relevance_score !== null) ? Number(t.relevance_score) : null;
    const bd = t.score_breakdown;
    const scoreTip = hsScoreTip(score, bd, t.score_matches, t.business_type);
    const explain = opts.explain && Array.isArray(t.score_matches);
    const type = (t.business_type && t.business_type !== '기타') ? t.business_type : '';
    const dismiss = opts.dismiss
        ? `<button type="button" class="hs-icon-btn" aria-label="관심없음 — 목록에서 숨기기" title="관심없음" onclick="dismissTender(${t.id}, this)">
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="M6 6l12 12M18 6L6 18"></path></svg>
           </button>` : '';
    const expired = hsInactive(t) || t.application_closed || t.notice_kind === '결과' || (t.days_left !== null && t.days_left !== undefined && t.days_left < 0);
    const announced = (opts.announced && t.announced_date) ? `<span>공고 ${hsShortDate(t.announced_date)}</span>` : '';
    const memo = t.memo_count > 0 ? `<span class="hs-chip" title="팀 메모 ${t.memo_count}개">메모 ${t.memo_count}</span>` : '';
    const origin = (opts.origin && t.url && typeof safeUrl === 'function')
        ? `<a class="hs-link" href="${safeUrl(t.url)}" target="_blank" rel="noopener noreferrer">${t.source_list_only ? '기관 목록' : '원문'}</a>` : '';
    return `<li class="hs-row${expired ? ' hs-row-expired' : ''}" data-id="${t.id}">
        <div class="hs-score" style="${hsScoreStyle(score)}" title="${safeHtml(scoreTip)}" aria-label="${safeHtml(scoreTip)}">
            <small>적합도</small><strong data-score="${t.id}">${score === null ? '-' : score.toFixed(1)}</strong>
        </div>
        <div class="hs-row-body">
            <a class="hs-row-title" href="/tender/${t.id}" target="_blank" rel="noopener" title="${safeHtml(title)}">${badges}${titleHtml}</a>
            <div class="hs-row-line2">
                ${!expired && hsIsNew(t) ? '<span class="hs-chip hs-chip-new">신규</span>' : ''}
                ${kind.key !== 'other' || !t.notice_kind ? `<span class="hs-chip ${kind.cls}">${kind.label}</span>` : ''}
                ${t.notice_kind && !(kind.key === 'g2b' && t.notice_kind === '입찰·용역') ? `<span class="hs-chip hs-chip-other" title="공고명과 상태로 추정한 유형">${safeHtml(t.notice_kind)}</span>` : ''}
                ${t.goods_word ? `<span class="hs-chip">걸린 낱말: ${safeHtml(t.goods_word)}</span>` : ''}
                <span class="hs-row-agency">${safeHtml(hsAgency(t))}</span>
                <b class="hs-row-price${price ? '' : ' none'}">${hsPrice(price)}</b>
                ${type && !explain ? `<span>${safeHtml(type)}</span>` : ''}
                ${opts.noAgencyChip ? '' : hsAgencyChip(bd)}${hsFlagChip(t)}${announced}${origin}${memo}${opts.metaHtml || ''}
            </div>
            ${explain ? hsScoreMatches(t, type) : ''}
        </div>
        <div class="hs-row-side">
            <span class="hs-deadline ${dd.cls}" title="${dd.alternate ? '마감일은 원문 확인' : '마감까지'}">${dd.alternate ? dd.top + '<br>' + dd.big : dd.label}</span>
            <div class="hs-row-actions">${opts.actionsHtml !== undefined ? opts.actionsHtml : hsStarButton(t, opts.bookmarked) + dismiss}</div>
        </div>
    </li>`;
}

async function hsToggleBookmark(tenderId, btn) {
    try {
        const res = await fetch('/api/bookmarks/toggle', {
            method: 'POST', headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ tender_id: tenderId })
        });
        const data = await res.json();
        if (!res.ok) throw new Error(res.status);
        if (data.score_notice) alert(data.score_notice);
        const on = !!data.bookmarked;
        if (typeof bookmarkedIds !== 'undefined') { on ? bookmarkedIds.add(tenderId) : bookmarkedIds.delete(tenderId); }
        btn.classList.toggle('on', on);
        btn.setAttribute('aria-pressed', String(on));
        btn.setAttribute('aria-label', on ? '관심공고에서 빼기' : '관심공고에 담기');
        const svg = btn.querySelector('svg');
        if (svg) svg.setAttribute('fill', on ? 'currentColor' : 'none');
    } catch (e) { console.error(e); }
}

if (typeof module !== 'undefined') module.exports = { hsPrice, hsDday, hsKind, hsAgency, hsIsNew, hsCollectedMs, hsScoreHue, hsScoreTip, hsAgencyChip, hsAgencyMark, hsRankSort, hsFlagChip, hsReasonPickerHtml };
