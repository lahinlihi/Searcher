let _allTenders = [];
let _sortBy = 'memo_date'; // memo_date | deadline | memo_count
let _deadlineDescending = false;
let _filterMode = 'all';  // all | unread

document.addEventListener('DOMContentLoaded', () => {
    if (new URLSearchParams(window.location.search).get('filter') === 'unread') _filterMode = 'unread';
    _applyButtonState();
    loadReviewTenders();
});

async function loadReviewTenders() {
    try {
        const res = await fetch('/api/memos/tenders');
        const rows = await res.json();
        if (!res.ok || !Array.isArray(rows)) throw new Error(rows?.error || '목록을 불러오지 못했습니다.');
        _allTenders = rows;
        updateMemoBadge(rows.filter(t => t.is_unread).length);
        renderReviewList();
    } catch (e) {
        document.getElementById('review-list').innerHTML =
            `<p class="text-red-500 text-sm">불러오기 실패: ${safeHtml(e.message)}</p>`;
    }
}

function _applyButtonState() {
    // 세그먼트 컨트롤: active = 흰 배경 + 그림자, inactive = 투명
    document.querySelectorAll('.filter-btn').forEach(b => {
        const active = b.dataset.filter === _filterMode;
        b.setAttribute('aria-pressed', String(active));
        b.classList.toggle('bg-white',      active);
        b.classList.toggle('shadow-sm',     active);
        b.classList.toggle('text-gray-900', active);
        b.classList.toggle('font-semibold', active);
        b.classList.toggle('text-gray-500', !active);
        b.classList.toggle('font-medium',   !active);
    });
    document.querySelectorAll('.sort-btn').forEach(b => {
        const active = b.dataset.sort === _sortBy;
        b.setAttribute('aria-pressed', String(active));
        if (b.dataset.sort === 'deadline') {
            b.textContent = active ? (_deadlineDescending ? '마감일순 ↓' : '마감일순 ↑') : '마감일순';
            b.setAttribute('aria-label', active && !_deadlineDescending
                ? '마감일순, 누르면 먼 마감부터' : '마감일순, 누르면 가까운 마감부터');
        }
    });
}

function _updateFilterCounts() {
    const total = _allTenders.length;
    const unread = _allTenders.filter(t => t.is_unread).length;
    document.querySelectorAll('.filter-btn').forEach(b => {
        if (b.dataset.filter === 'all')    b.textContent = `전체 (${total.toLocaleString('ko-KR')})`;
        if (b.dataset.filter === 'unread') b.textContent = `미열람 (${unread.toLocaleString('ko-KR')})`;
    });
}

function setFilter(val) {
    _filterMode = val;
    _applyButtonState();
    renderReviewList();
}

function setSort(val) {
    _deadlineDescending = val === 'deadline' && _sortBy === val && !_deadlineDescending;
    _sortBy = val;
    _applyButtonState();
    renderReviewList();
}

function reviewExpired(t) {
    return t.application_closed || (t.days_left != null && t.days_left < 0);
}

function byDeadline(descending) {
    // days_left는 24시간 단위 내림값이라 다른 날짜도 같을 수 있다. 날짜만 있으면 그날 끝으로 본다.
    const now = Date.now();
    const time = t => {
        if (!t.deadline_date) return t.days_left == null ? null : now + t.days_left * 86400000;
        const iso = t.deadline_date.length === 10 ? t.deadline_date + 'T23:59:59' : t.deadline_date;
        return Date.parse(iso + '+09:00');
    };
    return (a, b) => {
        const first = time(a), second = time(b);
        if (first == null || second == null) return Number(first == null) - Number(second == null);
        return descending ? second - first : first - second;
    };
}

function renderReviewList() {
    _updateFilterCounts();
    const filtered = _allTenders.filter(t => _filterMode !== 'unread' || t.is_unread);
    const container = document.getElementById('review-list');
    if (!filtered.length) {
        const msg = _filterMode === 'unread'
            ? '미열람 공고가 없습니다.' : '메모가 작성된 공고가 없습니다.';
        container.innerHTML = `<div class="text-center py-12"><p class="text-gray-400 text-sm">${msg}</p></div>`;
        return;
    }
    if (_sortBy === 'deadline') {
        const open = [], inactive = [], past = [];
        for (const t of filtered) {
            if (reviewExpired(t)) past.push(t);
            else if (hsInactive(t) || t.notice_kind === '결과' || t.status === '결과공고') inactive.push(t);
            else open.push(t);
        }
        const expanded = container.querySelector?.('details')?.open;
        const cards = open.sort(byDeadline(_deadlineDescending)).concat(inactive).map(renderReviewCard).join('');
        container.innerHTML = cards + (past.length
            ? `<details${expanded ? ' open' : ''}>
                <summary class="cursor-pointer font-semibold py-3">마감 지난 공고 ${past.length.toLocaleString('ko-KR')}건</summary>
                <div class="space-y-3">${past.sort(byDeadline(true)).map(renderReviewCard).join('')}</div>
               </details>` : '');
        return;
    }
    filtered.sort((a, b) => _sortBy === 'memo_count' ? b.memo_count - a.memo_count
        : new Date(b.latest_memo_at || 0) - new Date(a.latest_memo_at || 0));
    container.innerHTML = filtered.map(renderReviewCard).join('');
}

function renderReviewCard(tender) {
    const daysLeft = tender.days_left;
    const isExpired = reviewExpired(tender);
    const deadlineText = hsDday(tender).label;
    const deadlineClass = isExpired ? 'text-gray-400' : (daysLeft != null && daysLeft <= 2 ? 'text-red-600 font-semibold' : 'text-gray-600');
    const price = hsPrice(hsHeadlinePrice(tender));
    const statusBadge = tender.status === '사전규격'
        ? '<span class="tender-status-badge tender-status-pre">사전규격</span>'
        : '<span class="tender-status-badge tender-status-normal">일반</span>';
    const latestMemo = tender.latest_memo;
    const latestMemoAt = tender.latest_memo_at
        ? new Date(tender.latest_memo_at).toLocaleString('ko-KR', { year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' })
        : '';
    const agency = (tender.agency && tender.agency.includes('조달청') && tender.demand_agency)
        ? escapeHtml(tender.demand_agency) : escapeHtml(tender.agency);

    const unreadBadge = tender.is_unread
        ? '<span class="hs-chip hs-chip-bad">미열람</span>'
        : '<span class="hs-chip hs-chip-low">열람완료</span>';

    return `
        <div class="tender-item">
            <div class="flex justify-between items-start mb-1">
                <div class="flex flex-wrap items-center gap-1">
                    ${statusBadge}
                    ${unreadBadge}
                    <span class="hs-chip hs-chip-case">✎ ${(tender.memo_count ?? 0).toLocaleString('ko-KR')}개</span>
                </div>
                <span class="${deadlineClass} text-sm shrink-0 ml-2">${deadlineText}</span>
            </div>
            <h4 class="font-medium mt-1 line-clamp-1">
                <a href="/tender/${tender.id}" target="_blank" rel="noopener" class="hover:text-blue-600 hover:underline">
                    ${escapeHtml(tender.title)}
                </a>
            </h4>
            <div class="flex flex-wrap items-center gap-3 mt-2 text-sm">
                <span class="font-medium truncate">${agency}</span>
                <span class="font-medium text-blue-600">${price}</span>
                <a href="/tender/${tender.id}#memos" target="_blank" rel="noopener" class="hs-btn">의견 보기 →</a>
                ${tender.url ? `<a href="${safeUrl(tender.url)}" target="_blank" class="text-gray-500 hover:underline text-xs">공고 원문 →</a>` : ''}
            </div>
            ${latestMemo ? `
            <div class="mt-2 px-3 py-2 bg-purple-50 border border-purple-100 rounded-lg text-sm text-gray-700">
                <span class="font-semibold text-purple-700">${escapeHtml(latestMemo.username)}</span>
                <span class="text-gray-400 text-xs ml-1">${latestMemoAt}</span>
                <p class="mt-0.5 text-gray-600 line-clamp-2">${escapeHtml(latestMemo.content)}</p>
            </div>` : ''}
        </div>`;
}

function escapeHtml(s) {
    // 공통 함수(common.js)를 쓴다. 사본마다 바꾸는 글자가 달랐다(따옴표 누락 등).
    return safeHtml(s);
}
