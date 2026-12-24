// 모든 화면이 함께 쓰는 출력 안전 함수. base.html 의 <head> 에서 가장 먼저 불러온다.
//
// 공고 제목·기관명·첨부 파일명·오류 문구는 우리가 쓴 글이 아니라 외부 사이트와
// API 에서 받아 온 글자다. 이것을 innerHTML 에 그대로 끼워 넣으면 그 안의
// <태그> 가 화면을 보고 있는 사람의 브라우저에서 실행된다.
// 화면에 넣기 전에 반드시 아래 함수 중 하나를 거친다.

// HTML 본문·속성값에 넣을 글자. 따옴표까지 바꾸므로 속성값 안에서도 안전하다.
function safeHtml(value) {
    return String(value ?? '').replace(/[&<>"'`]/g, c => ({
        '&': '&amp;', '<': '&lt;', '>': '&gt;',
        '"': '&quot;', "'": '&#39;', '`': '&#96;',
    }[c]));
}

// href 에 넣을 주소. http(s) 와 사이트 내부 경로만 통과시킨다.
// (javascript: 주소는 클릭하는 순간 스크립트로 실행된다)
function safeUrl(value) {
    const u = String(value ?? '').trim();
    if (/^https?:\/\//i.test(u) || (u.startsWith('/') && !u.startsWith('//'))) {
        return safeHtml(u);
    }
    return '#';
}

// 정규식에 넣을 글자. 'C++', '(주' 같은 검색어가 정규식 문법으로 읽히지 않게 한다.
function escapeRegExp(value) {
    return String(value ?? '').replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
}

// 글자 안의 키워드를 <mark> 로 감싼 HTML 을 돌려준다.
// 원문을 조각내 조각마다 이스케이프하므로 결과에는 우리가 넣은 <mark> 만 태그로 남는다.
// 키워드를 하나씩 차례로 바꾸지 않고 한 번에 찾는다 — 차례로 바꾸면 앞서 넣은
// <mark class="..."> 안의 글자('mark', 'class')가 다음 키워드에 다시 걸린다.
function highlightSafe(text, keywords, markClass) {
    const s = String(text ?? '');
    const ks = (keywords || []).filter(Boolean).map(String)
        .sort((a, b) => b.length - a.length);
    if (!ks.length) return safeHtml(s);
    const re = new RegExp(ks.map(escapeRegExp).join('|'), 'gi');
    const cls = safeHtml(markClass || 'keyword-highlight');
    let out = '';
    let last = 0;
    let m;
    while ((m = re.exec(s)) !== null) {
        if (m[0] === '') { re.lastIndex++; continue; }
        out += safeHtml(s.slice(last, m.index))
            + `<mark class="${cls}">` + safeHtml(m[0]) + '</mark>';
        last = m.index + m[0].length;
    }
    return out + safeHtml(s.slice(last));
}

// ── 공고 표시 공통 ─────────────────────────────────────────────────────────
// 아래 셋은 dashboard.js · search.js · bookmarks.js 에 같은 내용으로 복사돼 있던 것이다.
// 한 군데만 고치고 다른 사본을 잊는 일이 없도록 여기 하나만 둔다.

// 제목의 [긴급]·[재공고] 표시를 배지 HTML 로 만든다 (우리가 만든 고정 HTML, 이스케이프 불필요)
function getNoticeBadgesHtml(title) {
    const t = title || '';
    let html = '';
    if (/\[긴급공고\]|\(긴급공고\)|\[긴급\]|\(긴급\)/.test(t)) {
        html += '<span style="display:inline-flex;align-items:center;border-radius:9999px;padding:1px 8px;font-size:0.7rem;font-weight:700;background:#FEE2E2;color:#B91C1C;border:1px solid #FCA5A5;white-space:nowrap;margin-right:3px;">긴급</span>';
    }
    if (/\[재공고\]|\(재공고\)/.test(t)) {
        html += '<span style="display:inline-flex;align-items:center;border-radius:9999px;padding:1px 8px;font-size:0.7rem;font-weight:700;background:#FFEDD5;color:#C2410C;border:1px solid #FDBA74;white-space:nowrap;margin-right:3px;">재공고</span>';
    }
    return html;
}

// 제목에서 [긴급]·[재공고] 표시를 뗀다 (배지로 따로 보여 주므로)
function cleanNoticeTitle(title) {
    return (title || '')
        .replace(/\[긴급공고\]/g, '').replace(/\(긴급공고\)/g, '')
        .replace(/\[긴급\]/g, '').replace(/\(긴급\)/g, '')
        .replace(/\[재공고\]/g, '').replace(/\(재공고\)/g, '')
        .trim();
}

/** 공고 상세와 수주 이력의 한글 금액. 300000000 → "3억원" */
function toKoreanAmount(won) {
    const uk  = Math.floor(won / 100000000);
    const man = Math.floor((won % 100000000) / 10000);
    const parts = [];
    if (uk  > 0) parts.push(uk.toLocaleString('ko-KR')  + '억');
    if (man > 0) parts.push(man.toLocaleString('ko-KR') + '만');
    return parts.length ? parts.join(' ') + '원' : '';
}

// 원 단위 검색 경계. 만원 아래 잔액이 있으면 반올림하지 않는다.
function formatAmountRange(minWon, maxWon) {
    const label = value => {
        if (value == null || value === '') return '';
        const won = Number(value);
        if (!won || won % 10000) return won.toLocaleString('ko-KR') + '원';
        return toKoreanAmount(won).replace(/억원$/, '억');
    };
    const min = label(minWon), max = label(maxWon);
    if (min && max) return min + ' ~ ' + max;
    if (min) return min + ' 이상';
    return max ? max + ' 이하' : '';
}

// 공고 대표 금액은 tender-row.js의 hsPrice로 표시한다.
function formatPrice(price) {
    if (price >= 100000000) {
        return (price / 100000000).toFixed(1) + '억원';
    } else if (price >= 10000000) {
        return (price / 10000000).toFixed(1) + '천만원';
    } else if (price >= 10000) {
        return (price / 10000).toFixed(0) + '만원';
    } else {
        return price.toLocaleString() + '원';
    }
}


// 알림을 닫은 여부와 관계없이 미열람 공고 수를 표시한다.
function updateMemoBadge(count) {
    const label = count > 0 ? count.toLocaleString('ko-KR') : '';
    const menu = document.getElementById('mobile-menu-btn');
    if (menu) menu.setAttribute('aria-label', label ? '메뉴, 미열람 검토공고 ' + label + '건' : '메뉴');
    for (const id of ['memo-badge', 'memo-badge-mobile', 'memo-badge-toggle']) {
        const badge = document.getElementById(id);
        if (!badge) continue;
        badge.textContent = label;
        badge.setAttribute('aria-label', '미열람 검토공고 ' + (label || '0') + '건');
        badge.classList.toggle('hidden', !label);
    }
}

// 기존 버전의 계정별 닫은 시각도 존중한다. 새 기록은 다른 탭과 덮어쓰지 않도록 메모별로 둔다.
function memoNotification(accountKey, memo) {
    const key = accountKey + ':' + memo.memo_id;
    const [second, fraction = ''] = memo.created_at.replace(/Z$/, '').split('.');
    const stamp = second + '.' + fraction.padEnd(6, '0') + '/' + String(memo.memo_id).padStart(20, '0');
    function dismissed() {
        try {
            if (localStorage.getItem(key) === '1' || (localStorage.getItem(accountKey) || '') >= stamp) return true;
        } catch (_) { /* 저장소 접근이 차단된 경우에도 탭의 기록을 확인한다. */ }
        // 용량이 가득 차면 읽기는 성공해도 쓰기는 실패할 수 있다.
        try { return sessionStorage.getItem(key) === '1'; } catch (_) { return false; }
    }
    return {
        dismissed,
        dismiss() {
            try { localStorage.setItem(key, '1'); }
            catch (_) {
                try { sessionStorage.setItem(key, '1'); } catch (_) { /* 현재 화면에서만 닫기 */ }
            }
        },
    };
}
