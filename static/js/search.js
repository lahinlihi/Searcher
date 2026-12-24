// 검색 페이지 JavaScript

// ── 모바일 필터 드로어 ─────────────────────────────────────────────────────
function openFilterDrawer() {
    document.getElementById('filter-card').classList.add('drawer-open');
    document.getElementById('filter-drawer-overlay').classList.add('active');
    document.body.style.overflow = 'hidden';
}

function closeFilterDrawer() {
    document.getElementById('filter-card').classList.remove('drawer-open');
    document.getElementById('filter-drawer-overlay').classList.remove('active');
    document.body.style.overflow = '';
}

// 모바일 여부
function isMobile() {
    return window.innerWidth < 640;
}

let currentPage = 1;
let filterTimer;
let searchSerial = 0;
let searchLoading = false;
let currentFilters = {};
let savedPresetId = null;
let currentKeywords = []; // 현재 검색한 키워드들
let bookmarkedIds = new Set();
let searchTotal = 0;
let currentResults = [];  // 현재 검색 결과 (정렬용)
let searchSortField = 'announced';  // 기본: 발주일
let searchSortDir   = 'desc';       // 기본: 최신순
let interestMode    = null;         // 관심 키워드 검색 모드 {keywords, exclude_keywords}
let selectedRegions = new Set();    // 선택된 광역시도
let withinResultsQuery = '';        // 결과 내 검색 쿼리
let searchPerformed = false;        // 검색 히어로 숨김 플래그
let includeUnknownPreferred = true; // 날짜 등 다른 조건을 해제하면 사용자가 선택한 값으로 복귀

// ── 검색 히어로 (초기 화면) ───────────────────────────────────────────────────
function _hideSearchHero() {
    if (searchPerformed) return;
    searchPerformed = true;
    const hero = document.getElementById('search-hero');
    if (hero) hero.classList.add('hidden');
}

// ── 모바일 검색 함수 ──────────────────────────────────────────────────────────
function doMobileSearch() {
    const mobileInput = document.getElementById('mobile-search-input');
    const mainKw      = document.getElementById('include-keywords');
    if (mobileInput && mainKw) mainKw.value = mobileInput.value;
    // 결과 내 검색 초기화
    withinResultsQuery = '';
    const withinInput = document.getElementById('within-results-input');
    if (withinInput) withinInput.value = '';
    const withinToggle = document.getElementById('within-results-toggle');
    if (withinToggle) { withinToggle.checked = false; toggleWithinSearch(false); }
    interestMode = null;
    searchTenders(1);
}

// 결과 내 검색 체크박스 토글
function toggleWithinSearch(checked) {
    const box = document.getElementById('within-search-box');
    if (!box) return;
    if (checked) {
        box.classList.remove('hidden');
        document.getElementById('within-results-input')?.focus();
    } else {
        box.classList.add('hidden');
        filterWithinResults('');
    }
}

// 결과 내 검색 (클라이언트 사이드 필터)
function filterWithinResults(query) {
    withinResultsQuery = (query || '').trim().toLowerCase();
    const groups = keywordGroups(withinResultsQuery);
    const normalize = value => value.replace(/[ ·\/~()\[\]-]/g, '');
    const filtered = groups.length ? currentResults.filter(t => {
        const fields = [t.title, t.agency, t.demand_agency].filter(Boolean).map(text => text.toLowerCase());
        const normalized = fields.map(normalize);
        return groups.some(group => group.every(word => word.startsWith('"')
            ? fields.some(text => text.includes(word.slice(1, -1)))
            : normalized.some(text => text.includes(normalize(word)))));
    }) : currentResults;
    renderResults(sortItems(filtered));
    const countEl = document.getElementById('result-count');
    if (countEl) {
        countEl.textContent = groups.length
            ? `현재 페이지 ${currentResults.length}건 중 ${filtered.length}건`
            : `전체 ${searchTotal.toLocaleString('ko-KR')}건`;
    }
}

// 모바일 정렬 기준 변경
function onMobileSortFieldChange(field) {
    searchSortField = field;
    // 기준마다 기본 방향 설정
    searchSortDir = (field === 'days') ? 'asc' : 'desc';
    _syncMobileSortDirBtn();
    _reRenderWithFilter();
}

// 모바일 정렬 방향 토글
function toggleMobileSortDir() {
    searchSortDir = searchSortDir === 'asc' ? 'desc' : 'asc';
    _syncMobileSortDirBtn();
    _reRenderWithFilter();
}

function _syncMobileSortDirBtn() {
    const btn = document.getElementById('mobile-sort-dir-btn');
    if (btn) btn.textContent = searchSortDir === 'asc' ? '↑' : '↓';
}

function _reRenderWithFilter() {
    filterWithinResults(withinResultsQuery);
}

// 공통 정렬 함수
// 마감일 정렬: 일반 공고(요청 방향) → 사전규격(오래 남은 순) 으로 그룹 분리
function sortItems(items) {
    if (!items || !items.length) return items;
    const field = searchSortField, dir = searchSortDir;

    if (field === 'days') {
        const regular = items.filter(t => t.status !== '사전규격');
        const pre     = items.filter(t => t.status === '사전규격');
        const byDays  = (arr, asc) => [...arr].sort((a, b) => {
            const va = a.days_left ?? 99999, vb = b.days_left ?? 99999;
            return asc ? va - vb : vb - va;
        });
        if (dir === 'asc') {
            return [...byDays(regular, true), ...byDays(pre, true)];
        } else {
            return [...byDays(pre, false), ...byDays(regular, false)];
        }
    }

    return [...items].sort((a, b) => {
        const ag = t => (t.agency && t.agency.includes('조달청') && t.demand_agency)
            ? t.demand_agency : (t.demand_agency || t.agency || '');
        if (field === 'title')    { const va = a.title || '', vb = b.title || ''; return dir === 'asc' ? va.localeCompare(vb,'ko') : vb.localeCompare(va,'ko'); }
        if (field === 'agency')   { const va = ag(a), vb = ag(b);                 return dir === 'asc' ? va.localeCompare(vb,'ko') : vb.localeCompare(va,'ko'); }
        if (field === 'announced'){ const va = a.announced_date || '', vb = b.announced_date || ''; return dir === 'asc' ? va.localeCompare(vb) : vb.localeCompare(va); }
        if (field === 'score' && dir !== 'asc') {      // 적합도 높은 순: 후순위 발주처는 맨 아래, 같은 점수면 중점 발주처 먼저
            const k = t => { const m = hsAgencyMark(t); return [m === 'low' ? 1 : 0, -(t.relevance_score ?? 0), m === 'key' ? 0 : 1]; };
            const ka = k(a), kb = k(b);
            return (ka[0] - kb[0]) || (ka[1] - kb[1]) || (ka[2] - kb[2]);
        }
        let va, vb;
        if (field === 'budget') { va = a.estimated_price ?? -1; vb = b.estimated_price ?? -1; }
        else if (field === 'memo')  { va = a.memo_count ?? 0; vb = b.memo_count ?? 0; }
        else if (field === 'score') { va = a.relevance_score ?? 0; vb = b.relevance_score ?? 0; }
        else                    { va = 0; vb = 0; }
        return dir === 'asc' ? va - vb : vb - va;
    });
}

// 정렬 헤더 클릭
function setSearchSort(field) {
    const sel = document.getElementById('mobile-sort-field');
    if (sel) sel.value = field;
    if (searchSortField === field) {
        searchSortDir = searchSortDir === 'asc' ? 'desc' : 'asc';
    } else {
        searchSortField = field;
        searchSortDir = (field === 'budget' || field === 'announced' || field === 'memo' || field === 'score') ? 'desc' : 'asc';
    }
    if (currentResults.length) _reRenderWithFilter();
}

// 마감 전 공고를 찾을 때만 최근 30일의 마감일 미확인 공고를 함께 조회할 수 있다.
function syncUnknownOption() {
    const option = document.getElementById('include-unknown');
    const hasDates = ['announced-date-from', 'announced-date-to', 'deadline-date-from', 'deadline-date-to']
        .some(id => document.getElementById(id).value);
    option.disabled = hasDates || document.getElementById('unknown-deadline').checked
        || document.getElementById('include-expired').checked || document.getElementById('notice-kind').value === '결과';
    option.checked = includeUnknownPreferred && !option.disabled;
    return option.checked;
}

// routes.tenders._keyword_expression과 같은 문법. 인용한 구절의 공백·쉼표·+는 유지한다.
function keywordGroups(expr) {
    const groups = [[]];
    for (const token of expr.match(/"[^"]*"|[^,\s+"]+|,/g) || []) {
        if (token === ',') groups.push([]);
        else if (!/^"\s*"$/.test(token)) groups[groups.length - 1].push(token);
    }
    return groups.filter(group => group.length);
}

function keywordMeaning(groups) {
    return groups.map(group => group.join(' 그리고 ')).join(' 또는 ');
}

function showKeywordMeaning(text) {
    document.getElementById('keyword-interpretation').textContent = text;
    document.getElementById('mobile-keyword-interpretation').textContent = text;
}

function selectedBusinessTypes() {
    return [...document.querySelectorAll('[name="business_types"]')]
        .filter(input => input.checked).map(input => input.value);
}

function setBusinessTypes(names = []) {
    for (const input of document.querySelectorAll('[name="business_types"]')) {
        input.checked = names.includes(input.value);
    }
}

function showBusinessCounts(counts = {}) {
    for (const counter of document.querySelectorAll('[data-business-count]')) {
        const n = counts[counter.dataset.businessCount];
        counter.textContent = n == null ? '' : n.toLocaleString('ko-KR') + '건';
    }
}

// 페이지 로드 시 실행
document.addEventListener('DOMContentLoaded', function() {
    loadBookmarkedIds();

    // ── 모바일 입력 동기화 (하단 검색바 ↔ 드로어 내 포함키워드) ───────────
    const mobileInput = document.getElementById('mobile-search-input');
    const mainKw      = document.getElementById('include-keywords');
    if (mobileInput && mainKw) {
        for (const input of [mobileInput, mainKw]) {
            input.addEventListener('input', () => {
                interestMode = null;
                const otherInput = input === mainKw ? mobileInput : mainKw;
                otherInput.value = input.value;
                showKeywordMeaning(keywordMeaning(keywordGroups(input.value)));
            });
        }
    }

    const urlParams = new URLSearchParams(window.location.search);
    const preset = document.getElementById('saved-preset')?.dataset;
    if (preset?.id) {
        savedPresetId = preset.id;
        if (!urlParams.has('include_goods')) urlParams.set('include_goods', preset.goods);
        if (!urlParams.has('business_types')) urlParams.set('business_types', preset.types);
        if (!urlParams.has('include_unknown')) urlParams.set('include_unknown', '0');
    }
    for (const input of document.querySelectorAll('[name="business_types"]')) {
        input.addEventListener('change', scheduleFilterSearch);
    }
    const goods = document.getElementById('include-goods');
    goods.addEventListener('change', () => searchTenders(1));
    document.getElementById('hidden-goods').addEventListener('click', () => {
        goods.checked = true;
        return searchTenders(1);
    });
    const unknown = document.getElementById('unknown-deadline');
    const dated = ['include-expired', 'deadline-date-from', 'deadline-date-to'].map(id => document.getElementById(id));
    unknown.addEventListener('change', () => {
        if (!unknown.checked) return;
        dated[0].checked = false;
        dated[1].value = dated[2].value = '';
    });
    dated.forEach(input => input.addEventListener('change', () => { unknown.checked = false; }));
    document.getElementById('include-unknown').addEventListener('change', event => {
        includeUnknownPreferred = event.target.checked;
    });
    [unknown, ...dated, document.getElementById('announced-date-from'), document.getElementById('announced-date-to'),
        document.getElementById('notice-kind')].forEach(input => input.addEventListener('change', syncUnknownOption));
    if (urlParams.get('filter')) {
        includeUnknownPreferred = false;
        applyDashboardFilter(urlParams.get('filter'));
    } else if (urlParams.get('unknown_deadline') === '1' && urlParams.size === 1) {
        // 대시보드 바로가기만 최근 30일로 제한한다.
        unknown.checked = true;
        const start = new Date();
        start.setDate(start.getDate() - 29);
        document.getElementById('announced-date-from').value = start.toLocaleDateString('sv-SE');
        searchTenders(1, false, {fromUrl: true});
    } else {
        restoreSearch(urlParams);
    }

    // 화면 크기 변경 시 결과 재렌더링 + 모바일 상태 정리
    let resizeTimer;
    window.addEventListener('resize', () => {
        clearTimeout(resizeTimer);
        resizeTimer = setTimeout(() => {
            // 데스크톱으로 전환 시 드로어 상태 초기화
            if (!isMobile()) {
                document.getElementById('filter-card').classList.remove('drawer-open');
                document.getElementById('filter-drawer-overlay').classList.remove('active');
                document.body.style.overflow = '';
            }
            if (currentResults.length > 0) {
                _reRenderWithFilter();
            }
        }, 200);
    });
});

function restoreSearch(params) {
    const fields = ['include_keywords', 'exclude_keywords', 'status', 'notice_kind',
        'announced_date_from', 'announced_date_to', 'deadline_date_from', 'deadline_date_to',
        'demand_agency_include', 'demand_agency_exclude', 'min_price', 'max_price'];
    const checks = {include_expired: 'include-expired', unknown_deadline: 'unknown-deadline',
        show_result: 'show-result-notices', include_goods: 'include-goods'};
    const interest = params.get('use_interest') === '1';
    if (params.size && !interest && ![...fields, ...Object.keys(checks), 'regions', 'business_types', 'include_unknown', 'page']
        .some(key => params.has(key))) {
        showSearchPrompt();
        return;
    }

    for (const key of fields) {
        const input = document.getElementById(key === 'status' ? 'status-filter' : key.replaceAll('_', '-'));
        const value = params.get(key) || '';
        input.value = value && key.endsWith('_price') ? String(Number(value) / 10000) : value;
    }
    for (const [key, id] of Object.entries(checks)) document.getElementById(id).checked = params.get(key) === '1';
    setBusinessTypes((params.get('business_types') || '').split(','));
    for (const region of new Set((params.get('regions') || '').split(','))) {
        if (region && document.getElementById('region-' + region)) toggleRegion(region);
    }
    includeUnknownPreferred = params.has('include_unknown') ? params.get('include_unknown') === '1' : !interest;
    syncUnknownOption();
    const n = Number(params.get('page'));
    const page = Number.isSafeInteger(n) && n > 0 ? n : 1;
    const search = interest ? applyInterestAndSearch : searchTenders;
    search(page, params.has('page'), {fromUrl: true, initialList: !params.size});
}

function showSearchPrompt() {
    document.getElementById('results-container').innerHTML = '<p class="hs-empty">검색 버튼을 눌러주세요.</p>';
    searchLoading = false;
}

function saveSearchUrl(params) {
    const query = new URLSearchParams(params);
    query.delete('per_page');
    for (const [key, value] of params) {
        if (!value && !(savedPresetId && key === 'business_types')) query.delete(key);
    }
    if (!includeUnknownPreferred) query.set('include_unknown', '0');
    if (interestMode) {
        // 저장된 개인 키워드 목록은 주소에 노출하지 않는다.
        query.delete('include_keywords');
        query.delete('exclude_keywords');
        query.set('use_interest', '1');
    }
    try { window.history.replaceState(window.history.state, '', '?' + query); } catch (_) { /* 주소 변경이 제한돼도 검색은 계속한다. */ }
    return query;
}

async function applyInterestAndSearch(page = 1, paging = false, options) {
    try {
        const res = await fetch('/api/interest-keywords');
        const data = await res.json();
        interestMode = {
            keywords: data.keywords || [],
            exclude_keywords: data.exclude_keywords || []
        };
        searchTenders(page, paging, options);
    } catch (e) { console.error('관심 키워드 로드 실패:', e); }
}

// 대시보드 카드 클릭 시 필터 자동 적용
function applyDashboardFilter(filter) {
    const today = new Date();
    // 로컬 날짜 기준으로 yyyy-mm-dd 포맷
    const fmt = d => {
        const y = d.getFullYear();
        const m = String(d.getMonth() + 1).padStart(2, '0');
        const day = String(d.getDate()).padStart(2, '0');
        return `${y}-${m}-${day}`;
    };

    if (filter === 'new') {
        // 신규 카드와 같은 한국 달력 날짜를 쓴다. 월요일도 어제부터다.
        const end = new Intl.DateTimeFormat('sv-SE', {timeZone:'Asia/Seoul'}).format(today);
        const from = new Date(end);
        from.setUTCDate(from.getUTCDate() - 1);
        document.getElementById('announced-date-from').value = from.toISOString().slice(0, 10);
        document.getElementById('announced-date-to').value = end;

    } else if (filter === 'pre') {
        document.getElementById('status-filter').value = '사전규격';

    } else if (filter === 'deadline') {
        // 마감일: 오늘~오늘+3일
        const to = new Date(today);
        to.setDate(today.getDate() + 3);
        document.getElementById('deadline-date-from').value = fmt(today);
        document.getElementById('deadline-date-to').value   = fmt(to);

    }
    // 'all'은 별도 필터 없이 전체 검색
    searchTenders(1, false, {fromUrl: true});
}

// 지역 배지 토글
function toggleRegion(region) {
    const btn = document.getElementById(`region-${region}`);
    if (selectedRegions.has(region)) {
        selectedRegions.delete(region);
        btn.classList.remove('selected');
    } else {
        selectedRegions.add(region);
        btn.classList.add('selected');
    }
}

// 연달아 고르는 동안 드로어를 유지하고, 이전 조건의 응답이 새 결과를 덮지 않게 한다.
function scheduleFilterSearch() {
    ++searchSerial;
    clearTimeout(filterTimer);
    filterTimer = setTimeout(() => searchTenders(1, false, {automatic: true}), 300);
}

// 금액 프리셋 (min/max는 만원 단위)
function setAmountPreset(min, max, button) {
    document.getElementById('min-price').value = min ?? '';
    document.getElementById('max-price').value = max ?? '';
    document.querySelectorAll('.amount-preset-btn').forEach(b => b.classList.remove('active'));
    button.classList.add('active');
    scheduleFilterSearch();
}

async function loadBookmarkedIds() {
    try {
        const res = await fetch('/api/bookmarks/ids');
        bookmarkedIds = new Set(await res.json());
    } catch (e) {}
}

// 검색 실행
async function searchTenders(page = 1, paging = false, {fromUrl = false, automatic = false, initialList = false} = {}) {
    clearTimeout(filterTimer);
    const serial = ++searchSerial;
    _hideSearchHero();
    searchLoading = true;
    currentResults = [];
    document.getElementById('mobile-results-tools').classList.add('hidden');
    document.getElementById('keyword-info').classList.add('hidden');
    const results = document.getElementById('results-container');
    results.innerHTML = '<p role="status" class="hs-empty">공고를 불러오는 중입니다.</p>';
    document.getElementById('result-count').textContent = '';
    document.getElementById('hidden-goods').hidden = true;
    document.getElementById('goods-list-link').hidden = true;
    document.getElementById('pagination').classList.add('hidden');

    const includeKeywords = interestMode
        ? (interestMode.keywords || []).join(', ')
        : document.getElementById('include-keywords').value;
    const excludeKeywords = interestMode
        ? (interestMode.exclude_keywords || []).join(', ')
        : document.getElementById('exclude-keywords').value;
    const status = document.getElementById('status-filter').value;
    const noticeKind = document.getElementById('notice-kind').value;

    const groups = interestMode ? interestMode.keywords.map(word => [word]) : keywordGroups(includeKeywords);
    const meaning = keywordMeaning(groups);
    showKeywordMeaning(interestMode ? '' : meaning);
    currentKeywords = groups.flat().map(word => word.replace(/^"|"$/g, ''));
    const businessTypes = selectedBusinessTypes();

    // 날짜 필터 값 가져오기
    const announcedDateFrom = document.getElementById('announced-date-from').value;
    const announcedDateTo = document.getElementById('announced-date-to').value;
    const deadlineDateFrom = document.getElementById('deadline-date-from').value;
    const deadlineDateTo = document.getElementById('deadline-date-to').value;
    const includeExpired = document.getElementById('include-expired').checked;
    const unknownDeadline = document.getElementById('unknown-deadline').checked;
    const includeUnknown = syncUnknownOption();
    const showResultNotices = document.getElementById('show-result-notices')?.checked || false;

    // 신규 필터
    const minPriceVal = document.getElementById('min-price').value;
    const maxPriceVal = document.getElementById('max-price').value;
    const minPrice = minPriceVal !== '' ? Math.round(parseFloat(minPriceVal) * 10000) : '';
    const maxPrice = maxPriceVal !== '' ? Math.round(parseFloat(maxPriceVal) * 10000) : '';
    const regionsStr = Array.from(selectedRegions).join(',');
    const demandAgencyInclude = document.getElementById('demand-agency-include').value;
    const demandAgencyExclude = document.getElementById('demand-agency-exclude').value;

    try {
        const params = new URLSearchParams({
            page: page,
            per_page: 100,  // 페이지당 100개 표시
            include_keywords: includeKeywords,
            exclude_keywords: excludeKeywords,
            status: status,
            notice_kind: noticeKind,
            announced_date_from: announcedDateFrom,
            announced_date_to: announcedDateTo,
            deadline_date_from: deadlineDateFrom,
            deadline_date_to: deadlineDateTo,
            include_goods: document.getElementById('include-goods').checked ? '1' : '0',
            include_expired: includeExpired ? '1' : '0',
            unknown_deadline: unknownDeadline ? '1' : '0',
            show_result: showResultNotices ? '1' : '0'
        });
        if (interestMode) params.set('use_interest', '1');
        if (savedPresetId) params.set('filter_id', savedPresetId);
        if (businessTypes.length || savedPresetId) params.set('business_types', businessTypes.join(','));
        if (includeUnknown) params.append('include_unknown', '1');
        if (minPrice !== '') params.append('min_price', minPrice);
        if (maxPrice !== '') params.append('max_price', maxPrice);
        if (regionsStr) params.append('regions', regionsStr);
        if (demandAgencyInclude) params.append('demand_agency_include', demandAgencyInclude);
        if (demandAgencyExclude) params.append('demand_agency_exclude', demandAgencyExclude);

        const appliedQuery = initialList ? params : saveSearchUrl(params);

        // 검색 실행만 센다. 결과의 첫 쪽으로 돌아오는 것도 쪽 이동이다.
        const response = await fetch(`/api/tenders?${params}`, {
            headers: paging || initialList ? {} : {'X-Usage-Search': '1'}
        });
        const data = await response.json();

        if (serial !== searchSerial) return;
        if (response.ok === false || data.error) throw new Error(data.error || response.status);

        currentPage = page;
        // 결과 저장 후 정렬 적용하여 렌더링
        currentResults = data.tenders || [];
        renderResults(sortItems(currentResults), data.total === 0 ? data.term_counts : null, appliedQuery);
        renderPagination(data.current_page, data.pages);

        // 결과 수 업데이트
        searchTotal = data.total;
        showBusinessCounts(data.business_type_counts);
        const hiddenGoods = document.getElementById('hidden-goods');
        hiddenGoods.hidden = !data.hidden_goods;
        document.getElementById('goods-list-link').hidden = hiddenGoods.hidden;
        hiddenGoods.textContent = data.hidden_goods
            ? '물품·공사 ' + data.hidden_goods.toLocaleString('ko-KR') + '건 숨김 · 보기' : '';
        document.getElementById('result-count').textContent = `전체 ${searchTotal.toLocaleString('ko-KR')}건`;

        // 검색 키워드 정보 표시
        const keywordInfo = document.getElementById('keyword-info');
        if (currentKeywords.length > 0) {
            keywordInfo.textContent = meaning;
            keywordInfo.classList.remove('hidden');
        } else {
            keywordInfo.classList.add('hidden');
        }

        // 적용된 필터 표시
        displayActiveFilters({
            includeKeywords,
            excludeKeywords,
            status,
            noticeKind,
            businessTypes,
            announcedDateFrom,
            announcedDateTo,
            deadlineDateFrom,
            deadlineDateTo,
            includeExpired,
            unknownDeadline,
            includeUnknown,
            showResultNotices,
            minPrice,
            maxPrice,
            regions: Array.from(selectedRegions),
            demandAgencyInclude,
            demandAgencyExclude
        });

        // 모바일 드로어 닫기
        if (!automatic && isMobile()) closeFilterDrawer();

        // 모바일 결과 도구 표시/숨김
        const mobileTools = document.getElementById('mobile-results-tools');
        if (mobileTools) {
            if (currentResults.length > 0) {
                mobileTools.classList.remove('hidden');
            } else {
                mobileTools.classList.add('hidden');
            }
        }
        // 주소 복원은 브라우저의 위치를 유지하고, 직접 검색하거나 쪽을 옮기면 결과 제목을 보여 준다.
        if (!fromUrl && !automatic) document.getElementById('search-results').scrollIntoView({block: 'start'});

        // 결과 내 검색 초기화
        withinResultsQuery = '';
        const withinInput = document.getElementById('within-results-input');
        if (withinInput) withinInput.value = '';

        // 모바일 하단 검색바 동기화
        const mobileInputEl = document.getElementById('mobile-search-input');
        if (mobileInputEl) mobileInputEl.value = interestMode ? '' : includeKeywords;

        // 활성 필터 카운트 뱃지 업데이트
        updateFilterCountBadge();

    } catch (error) {
        if (serial !== searchSerial) return;
        results.innerHTML = '<p role="alert" class="hs-empty">공고를 불러오지 못했습니다. 다시 검색해 주세요.</p>';
        console.error('Failed to search:', error);
    } finally {
        if (serial === searchSerial) searchLoading = false;
    }
}

function updateFilterCountBadge() {
    let count = 0;
    if (interestMode) { count++; }
    else {
        if (document.getElementById('include-keywords').value) count++;
        if (document.getElementById('exclude-keywords').value) count++;
    }
    if (document.getElementById('status-filter').value) count++;
    if (document.getElementById('notice-kind').value) count++;
    if (document.getElementById('show-result-notices').checked) count++;
    if (document.getElementById('announced-date-from').value || document.getElementById('announced-date-to').value) count++;
    if (document.getElementById('deadline-date-from').value || document.getElementById('deadline-date-to').value) count++;
    if (document.getElementById('min-price').value || document.getElementById('max-price').value) count++;
    if (selectedBusinessTypes().length) count++;
    if (selectedRegions.size > 0) count++;
    if (document.getElementById('demand-agency-include').value) count++;
    if (document.getElementById('demand-agency-exclude').value) count++;
    if (document.getElementById('include-expired').checked) count++;
    if (document.getElementById('include-goods').checked) count++;
    if (document.getElementById('unknown-deadline').checked) count++;

    // 히어로 옵션 배지
    const optBadge = document.getElementById('mobile-option-badge');
    if (optBadge) {
        if (count > 0) {
            optBadge.textContent = count;
            optBadge.classList.remove('hidden');
        } else {
            optBadge.classList.add('hidden');
        }
    }
}

function searchAlternatives(counts, appliedQuery) {
    if (!counts?.length) return '';
    const query = new URLSearchParams(appliedQuery);
    query.delete('page');
    // 건수는 다섯 낱말까지 세지만 OR로 바꿀 때는 입력한 낱말을 모두 유지한다.
    const terms = keywordGroups(query.get('include_keywords'))[0];
    function link(expression, text) {
        query.set('include_keywords', expression);
        return `<a class="hs-link underline" href="/search?${safeHtml(query)}">${safeHtml(text)}</a>`;
    }
    const links = counts.map(({term, count}) =>
        link(term, term.replace(/^"(.*)"$/s, '“$1”') + ' ' + count.toLocaleString('ko-KR') + '건'));
    return `<div class="text-center text-sm leading-7">
        <p>낱말별로 찾아보세요.</p>
        <p>${links.join(' · ')}</p>
        ${link(terms.join(', '), '하나라도 포함(OR)으로 보기')}
    </div>`;
}

// 결과 렌더링 — 공고 한 줄(tender-row.js). 진행중 → 마감된 사전규격 → 마감된 일반공고 순으로 묶는다
function renderResults(tenders, termCounts, appliedQuery) {
    const container = document.getElementById('results-container');
    if (!tenders || tenders.length === 0) {
        container.className = 'p-4 sm:p-6';
        container.innerHTML = '<p class="hs-empty">검색 결과가 없습니다.</p>'
            + searchAlternatives(termCounts, appliedQuery);
        return;
    }
    container.className = 'px-4 sm:px-5';

    const isExpired = t => t.application_closed || (t.days_left !== null && t.days_left < 0);
    const rowOf = t => renderTenderRow(t, {
        keywords: currentKeywords, bookmarked: bookmarkedIds, announced: true, origin: true,
        // 좁은 화면에서는 공고 둘째 줄의 뒷부분이 잘리므로 출처를 앞으로 보낸다.
        metaHtml: Array.isArray(t.other_sources) && t.other_sources.length
            ? `<a class="hs-link order-first lg:order-none" href="/tender/${safeHtml(t.id)}" target="_blank" rel="noopener">출처 ${t.other_sources.length + 1}곳</a>`
            : ''
    });
    const label = (text, n) => `<li class="hs-list-label">${text} ${n}건<span class="hs-list-label-note">현재 페이지 기준</span></li>`;

    const historical = tenders.filter(hsInactive);
    const announcements = tenders.filter(t => !hsInactive(t) && t.notice_kind === '결과');
    const valid = tenders.filter(t => !hsInactive(t) && t.notice_kind !== '결과');
    const unknown = valid.filter(t => t.days_left === null && !isExpired(t));
    const active = valid.filter(t => t.days_left !== null && !isExpired(t));
    const expiredPre = valid.filter(t => isExpired(t) && t.status === '사전규격');
    const expiredGeneral = valid.filter(t => isExpired(t) && t.status !== '사전규격');
    const hasExpired = expiredPre.length > 0 || expiredGeneral.length > 0;

    let html = '';
    if (active.length) html += (hasExpired || unknown.length || announcements.length || historical.length ? label('접수 중', active.length) : '') + active.map(rowOf).join('');
    if (unknown.length) {
        html += `<li class="hs-list-label">마감일 미확인 ${unknown.length}건<span class="hs-list-label-note">현재 페이지 기준 · 원문에서 접수 기간을 확인하세요.</span></li>`;
        html += unknown.map(rowOf).join('');
    }
    if (expiredPre.length) html += label('마감된 사전규격', expiredPre.length) + expiredPre.map(rowOf).join('');
    if (expiredGeneral.length) html += label('마감된 일반공고', expiredGeneral.length) + expiredGeneral.map(rowOf).join('');
    if (announcements.length) html += label('결과 발표', announcements.length) + announcements.map(rowOf).join('');
    if (historical.length) html += label('취소·변경 전 공고', historical.length) + historical.map(rowOf).join('');

    container.innerHTML = `<ul class="hs-list">${html}</ul>`;     // 점수는 서버가 준 값이 최종이다 (나중에 고치지 않는다)
}

// 페이징 렌더링
function renderPagination(currentPage, totalPages) {
    const container = document.getElementById('pagination');

    if (totalPages <= 1) {
        container.classList.add('hidden');
        return;
    }

    container.classList.remove('hidden');

    const btnCls = 'w-9 h-9 flex items-center justify-center border rounded text-sm font-medium transition-colors';
    const activeCls = btnCls + ' bg-blue-600 text-white border-blue-600 cursor-default';
    const normalCls = btnCls + ' bg-white hover:bg-gray-100 text-gray-700';
    const disabledCls = btnCls + ' bg-white text-gray-300 border-gray-200 cursor-not-allowed';

    const firstBtn  = currentPage > 1
        ? `<button onclick="searchTenders(1, true)" class="${normalCls}" title="첫 페이지">«</button>`
        : `<button class="${disabledCls}" disabled>«</button>`;

    const prevBtn   = currentPage > 1
        ? `<button onclick="searchTenders(${currentPage - 1}, true)" class="${normalCls}" title="이전 페이지">‹</button>`
        : `<button class="${disabledCls}" disabled>‹</button>`;

    const nextBtn   = currentPage < totalPages
        ? `<button onclick="searchTenders(${currentPage + 1}, true)" class="${normalCls}" title="다음 페이지">›</button>`
        : `<button class="${disabledCls}" disabled>›</button>`;

    const lastBtn   = currentPage < totalPages
        ? `<button onclick="searchTenders(${totalPages}, true)" class="${normalCls}" title="마지막 페이지 (${totalPages})">»</button>`
        : `<button class="${disabledCls}" disabled>»</button>`;

    // 현재 페이지 — 직접 입력 가능한 input
    const pageInput = `
        <div class="flex items-center gap-1.5 text-sm text-gray-600">
            <input id="page-input" type="number" value="${currentPage}" min="1" max="${totalPages}"
                   class="w-14 h-9 text-center border rounded font-semibold text-gray-800 focus:outline-none focus:ring-2 focus:ring-blue-400"
                   onkeydown="if(event.key==='Enter'){goToPage(this.value,${totalPages})}"
                   onblur="goToPage(this.value,${totalPages})">
            <span class="text-gray-400">/ ${totalPages}</span>
        </div>`;

    container.innerHTML = `${firstBtn}${prevBtn}${pageInput}${nextBtn}${lastBtn}`;
}

function goToPage(val, totalPages) {
    const page = parseInt(val, 10);
    if (isNaN(page) || page < 1 || page > totalPages) {
        // 유효하지 않으면 현재 페이지로 되돌림
        const input = document.getElementById('page-input');
        if (input) input.value = currentPage;
        return;
    }
    if (page !== currentPage) searchTenders(page, true);
}

// 적용된 필터 표시
function displayActiveFilters(filters) {
    const container = document.getElementById('active-filters');
    const wrapper = document.getElementById('active-filters-container');

    let html = '';
    let hasFilters = false;

    // 포함/제외 키워드
    if (interestMode) {
        // 관심 키워드 모드: 단일 배지로 표시
        html += `
            <span class="inline-flex items-center gap-1 px-3 py-1 bg-blue-100 text-blue-800 text-sm rounded-full">
                <span>🔖 관심 키워드</span>
                <button onclick="resetInterestMode()" class="hover:bg-blue-200 rounded-full p-0.5">
                    <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                        <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M6 18L18 6M6 6l12 12"></path>
                    </svg>
                </button>
            </span>
        `;
        hasFilters = true;
    } else {
        // 일반 포함 키워드
        if (filters.includeKeywords) {
            const groups = keywordGroups(filters.includeKeywords);
            if (groups.length) {
                const keywordText = safeHtml(keywordMeaning(groups));
                html += `
                    <span class="inline-flex items-center gap-1 px-3 py-1 bg-blue-100 text-blue-800 text-sm rounded-full">
                        <span>포함: ${keywordText}</span>
                        <button onclick="removeFilter('include-all', '')" class="hover:bg-blue-200 rounded-full p-0.5">
                            <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                                <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M6 18L18 6M6 6l12 12"></path>
                            </svg>
                        </button>
                    </span>
                `;
                hasFilters = true;
            }
        }

        // 일반 제외 키워드
        if (filters.excludeKeywords) {
            const groups = keywordGroups(filters.excludeKeywords);
            if (groups.length) {
                const keywordText = safeHtml(keywordMeaning(groups));
                html += `
                    <span class="inline-flex items-center gap-1 px-3 py-1 bg-red-100 text-red-800 text-sm rounded-full">
                        <span>제외: ${keywordText}</span>
                        <button onclick="removeFilter('exclude-all', '')" class="hover:bg-red-200 rounded-full p-0.5">
                            <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                                <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M6 18L18 6M6 6l12 12"></path>
                            </svg>
                        </button>
                    </span>
                `;
                hasFilters = true;
            }
        }
    }

    if (filters.businessTypes.length) {
        html += '<button class="px-3 py-1 bg-blue-50 text-blue-800 text-sm rounded-full" onclick="removeFilter(\'business-types\')">사업 유형 · ' +
            safeHtml(filters.businessTypes.map(name => name === '유형 미분류' ? '유형 없음' : name).join(' 또는 ')) + ' ×</button>';
        hasFilters = true;
    }
    if (filters.noticeKind) {
        html += `<button class="px-3 py-1 bg-blue-50 text-blue-800 text-sm rounded-full" onclick="removeFilter('notice-kind', '')">공고 유형 · ${safeHtml(filters.noticeKind)} ×</button>`;
        hasFilters = true;
    }
    if (filters.showResultNotices && filters.noticeKind !== '결과') {
        html += `<button class="px-3 py-1 bg-blue-50 text-blue-800 text-sm rounded-full" onclick="removeFilter('show-result', '')">결과 포함 ×</button>`;
        hasFilters = true;
    }

    // 상태 필터
    if (filters.status) {
        html += `
            <span class="inline-flex items-center gap-1 px-3 py-1 bg-purple-100 text-purple-800 text-sm rounded-full">
                <span>상태: ${safeHtml(filters.status)}</span>
                <button onclick="removeFilter('status', '')" class="hover:bg-purple-200 rounded-full p-0.5">
                    <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                        <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M6 18L18 6M6 6l12 12"></path>
                    </svg>
                </button>
            </span>
        `;
        hasFilters = true;
    }

    // 공고일 범위
    if (filters.announcedDateFrom || filters.announcedDateTo) {
        const fromText = filters.announcedDateFrom || '시작';
        const toText = filters.announcedDateTo || '끝';
        html += `
            <span class="inline-flex items-center gap-1 px-3 py-1 bg-green-100 text-green-800 text-sm rounded-full">
                <span>공고일: ${safeHtml(fromText)} ~ ${safeHtml(toText)}</span>
                <button onclick="removeFilter('announced-date', '')" class="hover:bg-green-200 rounded-full p-0.5">
                    <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                        <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M6 18L18 6M6 6l12 12"></path>
                    </svg>
                </button>
            </span>
        `;
        hasFilters = true;
    }

    // 마감일 범위
    if (filters.deadlineDateFrom || filters.deadlineDateTo) {
        const fromText = filters.deadlineDateFrom || '시작';
        const toText = filters.deadlineDateTo || '끝';
        html += `
            <span class="inline-flex items-center gap-1 px-3 py-1 bg-orange-100 text-orange-800 text-sm rounded-full">
                <span>마감일: ${safeHtml(fromText)} ~ ${safeHtml(toText)}</span>
                <button onclick="removeFilter('deadline-date', '')" class="hover:bg-orange-200 rounded-full p-0.5">
                    <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                        <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M6 18L18 6M6 6l12 12"></path>
                    </svg>
                </button>
            </span>
        `;
        hasFilters = true;
    } else if (filters.unknownDeadline) {
        html += '<button class="px-3 py-1 bg-orange-50 text-orange-800 text-sm rounded-full" onclick="removeFilter(\'unknown-deadline\', \'\')">마감일 미확인만 ×</button>';
        hasFilters = true;
    } else if (filters.includeUnknown) {
        html += `<button class="px-3 py-1 bg-blue-50 text-blue-800 text-sm rounded-full" onclick="removeFilter('include-unknown')" aria-label="마감일 미확인 공고 제외">접수 중 + 마감일 미확인 (최근 30일 게시) ×</button>`;
        hasFilters = true;
    } else if (!filters.announcedDateFrom && !filters.announcedDateTo && !filters.includeExpired && filters.noticeKind !== '결과') {
        // 날짜 필터가 전혀 없으면 기본 범위 표시
        html += `
            <span class="inline-flex items-center gap-1 px-3 py-1 bg-gray-100 text-gray-700 text-sm rounded-full">
                <span>마감 전 공고</span>
            </span>
        `;
        hasFilters = true;
    }

    // 마감 공고 포함
    if (filters.includeExpired) {
        html += `
            <span class="inline-flex items-center gap-1 px-3 py-1 bg-red-100 text-red-800 text-sm rounded-full">
                <span>🔒 마감 공고 포함</span>
                <button onclick="removeFilter('include-expired', '')" class="hover:bg-red-200 rounded-full p-0.5">
                    <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                        <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M6 18L18 6M6 6l12 12"></path>
                    </svg>
                </button>
            </span>
        `;
        hasFilters = true;
    }

    // 금액 범위
    const amount = formatAmountRange(filters.minPrice, filters.maxPrice);
    if (amount) {
        html += `
            <span class="inline-flex items-center gap-1 px-3 py-1 bg-indigo-100 text-indigo-800 text-sm rounded-full">
                <span>${safeHtml(amount)}</span>
                <button onclick="removeFilter('amount', '')" class="hover:bg-indigo-200 rounded-full p-0.5">
                    <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                        <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M6 18L18 6M6 6l12 12"></path>
                    </svg>
                </button>
            </span>
        `;
        hasFilters = true;
    }

    // 지역
    if (filters.regions && filters.regions.length > 0) {
        html += `
            <span class="inline-flex items-center gap-1 px-3 py-1 bg-teal-100 text-teal-800 text-sm rounded-full">
                <span>지역: ${safeHtml(filters.regions.join(', '))}</span>
                <button onclick="removeFilter('regions', '')" class="hover:bg-teal-200 rounded-full p-0.5">
                    <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                        <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M6 18L18 6M6 6l12 12"></path>
                    </svg>
                </button>
            </span>
        `;
        hasFilters = true;
    }

    // 수요기관 포함
    if (filters.demandAgencyInclude) {
        html += `
            <span class="inline-flex items-center gap-1 px-3 py-1 bg-cyan-100 text-cyan-800 text-sm rounded-full">
                <span>수요기관: ${safeHtml(filters.demandAgencyInclude)}</span>
                <button onclick="removeFilter('demand-agency-include', '')" class="hover:bg-cyan-200 rounded-full p-0.5">
                    <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                        <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M6 18L18 6M6 6l12 12"></path>
                    </svg>
                </button>
            </span>
        `;
        hasFilters = true;
    }

    // 수요기관 제외
    if (filters.demandAgencyExclude) {
        html += `
            <span class="inline-flex items-center gap-1 px-3 py-1 bg-rose-100 text-rose-800 text-sm rounded-full">
                <span>수요기관 제외: ${safeHtml(filters.demandAgencyExclude)}</span>
                <button onclick="removeFilter('demand-agency-exclude', '')" class="hover:bg-rose-200 rounded-full p-0.5">
                    <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                        <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M6 18L18 6M6 6l12 12"></path>
                    </svg>
                </button>
            </span>
        `;
        hasFilters = true;
    }

    // 필터가 있으면 표시, 없으면 숨김
    if (hasFilters) {
        container.innerHTML = html;
        wrapper.classList.remove('hidden');
    } else {
        wrapper.classList.add('hidden');
    }
}

// 개별 필터 제거
function removeFilter(type, value) {
    if (type === 'include-all') {
        // 모든 포함 키워드 제거
        document.getElementById('include-keywords').value = '';
    } else if (type === 'include') {
        const current = document.getElementById('include-keywords').value;
        const keywords = current.split(',').map(k => k.trim()).filter(k => k && k !== value);
        document.getElementById('include-keywords').value = keywords.join(', ');
    } else if (type === 'exclude-all') {
        // 모든 제외 키워드 제거
        document.getElementById('exclude-keywords').value = '';
    } else if (type === 'exclude') {
        const current = document.getElementById('exclude-keywords').value;
        const keywords = current.split(',').map(k => k.trim()).filter(k => k && k !== value);
        document.getElementById('exclude-keywords').value = keywords.join(', ');
    } else if (type === 'business-types') {
        setBusinessTypes();
    } else if (type === 'notice-kind') {
        document.getElementById('notice-kind').value = '';
    } else if (type === 'show-result') {
        document.getElementById('show-result-notices').checked = false;
    } else if (type === 'status') {
        document.getElementById('status-filter').value = '';
    } else if (type === 'announced-date') {
        document.getElementById('announced-date-from').value = '';
        document.getElementById('announced-date-to').value = '';
    } else if (type === 'deadline-date') {
        document.getElementById('deadline-date-from').value = '';
        document.getElementById('deadline-date-to').value = '';
    } else if (type === 'unknown-deadline') {
        document.getElementById('unknown-deadline').checked = false;
    } else if (type === 'include-unknown') {
        includeUnknownPreferred = false;
    } else if (type === 'include-expired') {
        document.getElementById('include-expired').checked = false;
    } else if (type === 'amount') {
        document.getElementById('min-price').value = '';
        document.getElementById('max-price').value = '';
        document.querySelectorAll('.amount-preset-btn').forEach(b => b.classList.remove('active'));
    } else if (type === 'regions') {
        selectedRegions.clear();
        document.querySelectorAll('.region-badge').forEach(b => b.classList.remove('selected'));
    } else if (type === 'demand-agency-include') {
        document.getElementById('demand-agency-include').value = '';
    } else if (type === 'demand-agency-exclude') {
        document.getElementById('demand-agency-exclude').value = '';
    }

    // 다시 검색
    searchTenders(1);
}

// 관심 키워드 모드 해제 (배지 X 버튼)
function resetInterestMode() {
    interestMode = null;
    searchTenders(1);
}

// 필터 초기화
function resetFilters() {
    clearTimeout(filterTimer);
    ++searchSerial;
    if (searchLoading) showSearchPrompt();
    if (savedPresetId) document.getElementById('saved-preset').hidden = true;
    savedPresetId = null;
    document.getElementById('include-goods').checked = false;
    document.getElementById('hidden-goods').hidden = true;
    document.getElementById('goods-list-link').hidden = true;
    setBusinessTypes();
    showBusinessCounts();
    showKeywordMeaning('');
    document.getElementById('notice-kind').value = '';
    document.getElementById('show-result-notices').checked = false;
    document.getElementById('unknown-deadline').checked = false;
    interestMode = null;
    document.getElementById('include-keywords').value = '';
    document.getElementById('exclude-keywords').value = '';
    document.getElementById('status-filter').value = '';
    document.getElementById('announced-date-from').value = '';
    document.getElementById('announced-date-to').value = '';
    document.getElementById('deadline-date-from').value = '';
    document.getElementById('deadline-date-to').value = '';
    document.getElementById('include-expired').checked = false;
    includeUnknownPreferred = true;
    syncUnknownOption();
    document.getElementById('min-price').value = '';
    document.getElementById('max-price').value = '';
    document.getElementById('demand-agency-include').value = '';
    document.getElementById('demand-agency-exclude').value = '';
    selectedRegions.clear();
    document.querySelectorAll('.region-badge').forEach(b => b.classList.remove('selected'));
    document.querySelectorAll('.amount-preset-btn').forEach(b => b.classList.remove('active'));

    // 모바일 하단 검색바 초기화
    const mobileInputEl = document.getElementById('mobile-search-input');
    if (mobileInputEl) mobileInputEl.value = '';

    // 적용된 필터 표시 숨김
    document.getElementById('active-filters-container').classList.add('hidden');
    updateFilterCountBadge();
}

// Excel 내보내기
function exportExcel() {
    // 현재 필터 조건 가져오기
    const includeKeywords = document.getElementById('include-keywords').value;
    const excludeKeywords = document.getElementById('exclude-keywords').value;
    const status = document.getElementById('status-filter').value;

    // CSV 다운로드 URL 생성
    const params = new URLSearchParams();
    params.set('include_goods', document.getElementById('include-goods').checked ? '1' : '0');
    if (interestMode) params.set('use_interest', '1');
    else {
        if (includeKeywords) params.append('include_keywords', includeKeywords);
        if (excludeKeywords) params.append('exclude_keywords', excludeKeywords);
    }
    const businessTypes = selectedBusinessTypes();
    if (savedPresetId) params.set('filter_id', savedPresetId);
    if (businessTypes.length || savedPresetId) params.set('business_types', businessTypes.join(','));
    for (const bound of ['min', 'max']) {
        const value = document.getElementById(bound + '-price').value;
        if (value !== '') params.set(bound + '_price', Math.round(Number(value) * 10000));
    }
    if (status) params.append('status', status);
    const noticeKind = document.getElementById('notice-kind').value;
    if (noticeKind) params.append('notice_kind', noticeKind);

    // CSV 다운로드
    window.location.href = `/api/export/csv?${params.toString()}`;
}
