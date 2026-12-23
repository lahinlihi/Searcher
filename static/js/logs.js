// 기관별 문제를 위에 두고 정상 목록과 원인 기록은 필요할 때 열어 본다.
const statusNames = {completed:'완료', partial:'일부 확인 필요', failed:'실패', stopped:'중지', running:'수집 중',
    interrupted:'중단됨', overdue:'실행 지연', planned:'예정'};
const legacyNames = {gb:'경상북도', gn:'경상남도', gntp:'경남테크노파크', 'gwangjin-gu':'광진구',
    busan:'부산광역시', g2b_api:'나라장터 입찰', g2b_pre_spec:'나라장터 사전규격', alio_bid:'알리오'};
const num = n => Number(n || 0).toLocaleString('ko-KR');

const collectionLabels = {ok:'최근 정상', failed:'수집 실패', partial:'일부 수집·경고', stale:'72시간 초과', untried:'기록 없음'};
const collectionFilters = {
    repeat: row => row.streak >= 2,
    recovered: row => row.state === 'ok' && row.failures > 0,
    once: row => row.attempts === 1
};
let collectionRows = [];
let storage = null;
let zeroBounds = {}, recentSaves = {};
const ZERO_MARK_DAYS = 3;
const displayName = name => name === '나라장터 API (용역)' ? '나라장터 (용역)' : name;

function errorText(reason, detail, reasons) {
    const messages = reasons?.length ? reasons.map(r => {
        const color = r.severity === '참고' ? 'text-gray-600' : r.severity === '오류' ? 'text-red-700' : 'text-amber-800';
        return `<p class="mt-1 break-words ${color}"><b>${safeHtml(r.severity)}</b> · ${safeHtml(r.text)}</p>`;
    }).join('') : `<p class="mt-1 break-words text-amber-800">${safeHtml(reason || '수집 결과를 확인해 주세요.')}</p>`;
    return messages +
        (detail ? `<details class="mt-1"><summary class="cursor-pointer hs-link">자세히</summary>
            <pre class="mt-1 whitespace-pre-wrap break-all text-xs text-gray-600">${safeHtml(detail)}</pre></details>` : '');
}

function showRuns(data) {
    const last = data?.last;
    const summary = document.getElementById('run-summary');
    const slots = document.getElementById('run-slots');
    const warning = document.getElementById('run-warning');
    const minutes = last?.minutes_ago || 0;
    const ago = minutes >= 1440 ? `${Math.floor(minutes/1440)}일 전` :
        minutes >= 60 ? `${Math.floor(minutes/60)}시간 ${minutes%60}분 전` : minutes ? `${minutes}분 전` : '방금';
    const recent = last ? `마지막 수집 ${last.started_at} (${ago}) · ${statusNames[last.status] || '확인 필요'}` : '아직 수집 기록이 없습니다';
    summary.textContent = data
        ? `${recent} · 오늘 정기 수집 ${data.slots.length}회 중 실행 ${data.ran}회 · 완료 ${data.finished}회`
        : '오늘 수집 현황을 불러오지 못했습니다.';
    slots.textContent = (data?.slots || []).map(s =>
        `${s.time} ${statusNames[s.status] || '확인 필요'}${s.estimated ? ' (시각으로 추정)' : ''}`).join('　');
    const late = (data?.slots || []).filter(s => s.status === 'overdue').map(s => s.time);
    const alerts = [];
    if (late.length) alerts.push(`${late.join(', ')} 정기 수집이 지연됐습니다. 실행 기록을 확인해 주세요.`);
    if (data?.interrupted?.length) alerts.push(`${data.interrupted.join(', ')} 시작 후 60분 넘게 종료 기록이 없어 중단됨으로 표시합니다. 담당자에게 알려 주세요.`);
    warning.textContent = alerts.join('\n');
    warning.hidden = !alerts.length;
}

function storageInfo(row) {
    if (!storage) return null;
    // 초기 저장분은 기관명 대신 설정 키가 들어 있다. 이름이 키와 같을 때는 한 번만 센다.
    const sources = [...new Set([row.key, row.name])].filter(key => Object.hasOwn(storage, key)).map(key => storage[key]);
    const latest = sources.sort((a,b) => a.days_without_new - b.days_without_new)[0];
    // 회차 저장 직후에는 60초 캐시가 뒤처질 수 있다. 오래된 숫자를 사실처럼 표시하지 않는다.
    const observed = recentSaves[row.key];
    if (observed < (latest?.days_without_new ?? Infinity)) return {pending:true, days:observed};
    const bound = !latest && zeroBounds[row.key];
    return {last:latest?.last_new, before:bound?.before, days:latest?.days_without_new ?? bound?.days ?? Infinity,
        count:sources.reduce((sum, source) => sum + source.new_7d, 0)};
}

function collectionLine(row) {
    const label = collectionFilters.recovered(row) ? '과거 실패·주의 후 정상' : collectionLabels[row.state];
    const tone = row.state === 'ok' ? 'hs-chip-other' : row.state === 'failed' ? 'hs-chip-bad' : 'hs-chip-warn';
    const stats = [`실행 ${num(row.attempts)}회`, `실패·주의 ${num(row.failures)}회`];
    if (row.pages_read > 0) stats.push('확인한 목록 ' + num(row.pages_read) + '쪽');
    if (row.streak >= 2) stats.push(`연속 ${num(row.streak)}회`);
    if (row.last_success && row.state !== 'ok') stats.push('직전 정상 ' + row.last_success);
    const saved = storageInfo(row);
    const last = saved?.before ? saved.before.slice(5) + ' 이전' : saved?.last || '기록 없음';
    const mark = Number.isFinite(saved?.days) && saved.days >= ZERO_MARK_DAYS
        ? ` · 신규 0건 ${num(saved.days)}${saved.before ? '일 이상' : '일째'}` : '';
    const storageText = saved?.pending ? '회차의 신규 저장 기록과 현재 보관 자료가 다릅니다.' : saved ? `마지막 신규 저장일 ${last} · 최근 7일 신규 ${num(saved.count)}건${mark}` : '신규 저장 통계 확인 불가';
    return `<li class="py-3 break-words">
        <div class="flex flex-wrap items-center gap-2">
            <strong>${safeHtml(displayName(row.name))}</strong><span class="hs-chip ${tone}">${safeHtml(label)}</span>
            ${row.last_at ? `<span class="text-gray-600 sm:ml-auto">${safeHtml(row.last_at)} · ${num(row.count)}건</span>` : ''}
        </div>
        <p class="mt-1 text-gray-600">${safeHtml(stats.join(' · '))}</p>
        <p class="mt-1 text-gray-700 tabular-nums">${safeHtml(storageText)}</p>
        ${row.reason ? errorText(row.reason, row.detail, row.reasons) : ''}
    </li>`;
}

function renderCollection() {
    const compact = text => text.toLowerCase().replace(/\s+/g, '');
    const query = compact(document.getElementById('collection-search').value || '');
    const filter = document.getElementById('collection-filter').value;
    const days = Math.max(1, Math.floor(Number(document.getElementById('zero-days').value) || 7));
    document.getElementById('zero-label').textContent = `신규 0건 ${days}일째 이상`;
    document.getElementById('zero-control').hidden = filter !== 'zero';
    if (filter === 'zero' && !storage) {
        document.getElementById('collection-count').textContent = '신규 저장 통계를 확인할 수 없습니다. 새로고침해 주세요.';
        document.getElementById('collection-list').innerHTML = '';
        return;
    }
    const match = filter === 'zero' ? row => row.count > 0 && storageInfo(row)?.days >= days :
        collectionFilters[filter] || (row => !filter || row.state === filter);
    const rows = collectionRows.filter(r => match(r) && compact(r.name + ' ' + displayName(r.name) + ' ' + r.key).includes(query));
    document.getElementById('collection-count').textContent = `총 ${num(collectionRows.length)}개 경로 중 ${num(rows.length)}개 표시`;
    document.getElementById('collection-list').innerHTML = rows.length
        ? rows.map(collectionLine).join('')
        : '<li class="py-3 text-gray-600">검색 조건에 맞는 수집 경로가 없습니다.</li>';
}

function updateCollection(data) {
    collectionRows = data?.rows || [];
    zeroBounds = data?.zero_bounds || {};
    recentSaves = data?.recent_saves || {};
    document.getElementById('collection-summary').textContent = data
        ? `전체 ${num(data.total)}개 · 정상 ${num(data.normal)} · 수집 실패 ${num(data.stopped)} · 일부 수집·경고 ${num(data.partial)} · 72시간 초과 ${num(data.stale)} · 기록 없음 ${num(data.untried)}`
        : '기관별 상태를 불러오지 못했습니다. 아래 회차별 수집 기록을 확인하세요.';
    document.getElementById('collection-samples').textContent = data
        ? `실패·주의 2회 이상 연속 ${num(collectionRows.filter(collectionFilters.repeat).length)}개 · 과거 실패·주의 후 정상 ${num(collectionRows.filter(collectionFilters.recovered).length)}개 · 한 번만 실행 ${num(data.once)}개`
        : '';
    document.getElementById('collection-search').disabled = !data;
    document.getElementById('collection-filter').disabled = !data;
    if (!data) {
        document.getElementById('collection-count').textContent = '';
        document.getElementById('collection-list').innerHTML = '';
        return;
    }
    renderCollection();
}

function pageComparison(pages, open = false) {
    if (!Array.isArray(pages) || !pages.length) return '';
    const rows = pages.map((p, index) => {
        const text = [`처음 본 번호 ${num(p.new)}건`, `반복 ${num(p.repeated)}건`];
        if (p.outside_range) text.push(`기간 밖 ${num(p.outside_range)}건`);
        if (p.skipped) text.push(`판독 실패 ${num(p.skipped)}행`);
        if (p.unread) text.push(`수집 상한으로 미확인 ${num(p.unread)}행`);
        const tone = p.skipped || p.unread || !p.new ? 'text-amber-800' : 'text-gray-600';
        return `<li class="py-1 ${tone}"><b>${index + 1}쪽</b> · ${text.join(' · ')}</li>`;
    });
    return `<details class="mt-1 hs-page-comparison"${open ? ' open' : ''}>
        <summary class="cursor-pointer text-gray-700">목록별 수집 내역</summary>
        <p class="mt-2 text-gray-600">처음 본 번호는 이번 수집에서 처음 나온 공고입니다. 이미 저장된 공고도 포함합니다.</p>
        <ol class="mt-1">${rows.join('')}</ol></details>`;
}

function siteLine([key, site], attention, recovered = false, run = null) {
    const name = safeHtml(displayName(site.name || legacyNames[key] || key));
    const counts = [`읽음 ${num(site.count)}건`];
    if (site.new_count != null) counts.push(`신규 ${num(site.new_count)}건`, `중복 ${num(site.duplicate_count)}건`);
    if (site.expected_count != null) counts.push(`예정 ${num(site.expected_count)}건`);
    if (site.retries) counts.push(`재시도 ${num(site.retries)}회`);
    if (site.pages_read) counts.push(`목록 ${num(site.pages_read)}쪽`);
    if (site.unlinked_expired) counts.push(`원문이 닫힌 종료 공고 ${num(site.unlinked_expired)}건`);
    if (site.activity_note) counts.push(safeHtml(site.activity_note));
    if (site.latest_date) counts.push(`최근 게시 ${safeHtml(site.latest_date)}`);
    if (attention && site.last_success) counts.push(`직전 정상 ${safeHtml(site.last_success)}`);
    if (site.since) counts.push(`${safeHtml(site.since)}부터 조회`);
    const label = site.success ? '점검' : site.count ? '일부 수집' : '실패';
    const errors = [...(site.errors || []), site.warning].filter(Boolean);
    const note = site.detail || errors.join('\n');
    const retry = site.retry ?? !/429|403|호출 제한|사용자 강제 중지/.test(note);
    return `<li class="py-3 border-b border-gray-100 last:border-0 text-sm">
        <div class="flex gap-2 items-center flex-wrap">
          <strong>${name}</strong>
          ${attention ? `<span class="text-amber-800">${label}</span>` : ''}
          ${recovered ? '<span class="hs-chip hs-chip-other">이후 정상 수집</span>' : ''}
          <span class="text-gray-600">${counts.join(' · ')}</span>
          ${attention && retry ? `<button type="button" class="hs-link ml-auto" data-site="${safeHtml(key)}">이곳만 다시 수집</button>` : ''}
        </div>
        ${attention || site.reasons?.length ? errorText(site.reason, note, site.reasons) : ''}
        ${site.has_pages ? `<button type="button" class="hs-link mt-1" data-pages="${safeHtml(key)}" data-log="${run}">목록별 수집 내역 보기</button>` : pageComparison(site.page_checks)}
    </li>`;
}

function logCard(log, latest) {
    const start = new Date(log.started_at).toLocaleString('ko-KR');
    if (!log.site_results) {
        return `<article class="card"><div class="card-body flex flex-wrap gap-3 items-center text-sm">
            <strong>${start}</strong><span>${statusNames[log.status] || '확인 필요'}</span>
            <span>신규 ${num(log.new_tenders)}건 · 읽음 ${num(log.total_found)}건 · 수집처 ${num(log.site_count)}곳 중 확인 필요 ${num(log.attention_count)}곳</span>
            <button type="button" class="hs-link ml-auto" data-run="${log.id}">회차 상세 보기</button>
        </div></article>`;
    }
    const ok = [], attention = [], notes = [];
    for (const row of Object.entries(log.site_results || {})) {
        const s = row[1];
        const good = s.reasons?.length ? s.reasons[0].severity === '참고' :
            Boolean(s.success && s.count && !s.warning && !s.errors?.length);
        if (!latest.has(row[0])) latest.set(row[0], good);
        (good && s.reasons?.length ? notes : good ? ok : attention).push(row);
    }
    const badge = log.status === 'completed' ? 'success' : ['failed','interrupted'].includes(log.status) ? 'danger' : 'warning';
    const finished = log.completed_at ? new Date(log.completed_at).toLocaleTimeString('ko-KR') : '';
    return `<article class="card"><div class="card-body">
        <div class="flex items-center gap-3 flex-wrap">
            <h3 class="font-semibold">${start}</h3>
            <span class="badge badge-${badge}">${statusNames[log.status] || '확인 필요'}</span>
            <span class="text-sm text-gray-500">${finished ? finished + ' 종료' : ''}</span>
        </div>
        <div class="mt-3 text-sm text-gray-700">신규 <strong>${num(log.new_tenders)}건</strong> · 읽음 ${num(log.total_found)}건 · 수집처 ${ok.length+attention.length+notes.length}곳 중 확인 필요 ${attention.length}곳</div>
        ${log.error_message ? errorText(log.reason, log.error_message) : ''}
        <ul>${attention.map(row => siteLine(row, true, latest.get(row[0]), log.id)).join('')}</ul>
        ${notes.length ? `<ul>${notes.map(row => siteLine(row, false, false, log.id)).join('')}</ul>` : ''}
        ${ok.length ? `<details class="mt-2"><summary class="cursor-pointer text-sm text-gray-600">자료를 읽은 수집처 ${ok.length}곳</summary><ul>${ok.map(row => siteLine(row, false, false, log.id)).join('')}</ul></details>` : ''}
    </div></article>`;
}

function officialLabel(report) {
    if (!report) return '대조 기록이 없습니다.';
    const states = {
        disabled: report.configured ? '대조 꺼짐 · 인증키 설정됨' : '대조 꺼짐 · 인증키 미설정',
        waiting: '대조 대기 중',
        missing_key: '승인 후 서버에 인증키를 설정해 주세요.',
        error: '대조 실패 · 포털의 승인 상태와 사용량을 확인하세요.',
        empty: '이번 조회에서 제공된 공고가 없습니다.',
        compared: `조회 ${num(report.count)}건 · 번호와 제목 일치 ${num(report.matched)}건 · 마감 불일치 ${num(report.deadline_conflicts)}건 · 마감 보완 후보 ${num(report.deadline_candidates)}건`
    };
    const label = states[report.status] || '대조 상태 확인 필요';
    return report.checked_at ? `${label} · ${report.checked_at}` : label;
}

function auditHistory(history) {
    if (!history) return '';
    const repeated = history.repeat || [];
    const latest = history.latest ? ' · 최근 ' + safeHtml(history.latest) : '';
    const header = `<p class="font-semibold">원문 점검 ${num(history.rounds)}회${latest}</p>`;
    if (!repeated.length) return header + '<p class="mt-1 text-gray-600">기록된 반복 오류가 없습니다.</p>';
    return header + `<p class="mt-2 text-amber-800">같은 단계에서 반복된 오류</p>
        <ul class="max-h-52 overflow-auto">${repeated.map(row =>
            `<li class="mt-1 break-words"><strong>${safeHtml(displayName(row.site))}</strong> · ${safeHtml(row.stage)} 연속 ${num(row.streak)}회 · ${safeHtml(row.reason)}</li>`
        ).join('')}</ul>`;
}

const issueTips = {
    '원문 오류': '개별 공고에 접속하거나 제목을 대조하지 못했습니다.',
    '첨부 확인': '첨부파일을 열거나 공고와 같은 문서인지 확인해야 합니다.',
    '제한·대기': '접속 횟수 제한이나 일시적인 오류가 있으면 즉시 다시 요청하지 않습니다.',
    '게시 종료·권한': '게시가 끝났거나 기관에서 접근을 제한했을 수 있습니다.',
    '별도 확인': '기관 목록이나 전용 화면에서 직접 확인할 공고입니다. 자동 점검에서 제외해도 수집한 공고는 유지합니다.',
    '기한 미확정': '접수 마감이 불분명하면 날짜를 비워 둡니다.'
};

function auditIssues(issues) {
    if (!issues?.length) return '';
    const groups = new Map();
    for (const row of issues) {
        const category = Object.hasOwn(issueTips, row.category) ? row.category : '별도 확인';
        if (!groups.has(category)) groups.set(category, []);
        groups.get(category).push(row);
    }
    return '<h3 class="font-semibold mb-2">확인이 필요한 공고</h3>' +
        Object.keys(issueTips).filter(category => groups.has(category)).map(category => {
            const rows = groups.get(category);
            const count = rows.reduce((sum, row) => sum + Number(row.count), 0);
            return `<details class="border-t py-2">
                <summary class="cursor-pointer font-medium">${category} ${num(count)}건</summary>
                <p class="mt-1 text-gray-600">${issueTips[category]}</p>
                <ul class="max-h-56 overflow-auto">${rows.map(row =>
                    `<li class="mt-2 break-words"><strong>${safeHtml(displayName(row.site))}</strong> · ${safeHtml(row.reason)} <span class="text-amber-800">${num(row.count)}건</span></li>`
                ).join('')}</ul>
            </details>`;
        }).join('');
}

function auditQueue(queue) {
    if (!queue?.last_hour) return null;
    const {initial, remaining, incoming, completed, held, last_hour: hour, top} = queue;
    // 구버전은 점검 전 수정·취소로 빠진 공고와 실제 점검한 공고를 구분할 수 없다.
    const done = completed ?? (initial - remaining);
    const excluded = initial - remaining - done;
    const counts = [initial, remaining, incoming, held, done, excluded,
                    hour.arrived, hour.processed, hour.matched, hour.deadlines];
    if (!counts.every(n => Number.isSafeInteger(n) && n >= 0) || held > remaining + incoming) return null;
    const label = completed == null ? '대기에서 빠짐' : '점검';
    const progress = initial
        ? `최초 ${num(initial)}건 중 ${num(done)}건 ${label} (${num(Math.floor(done * 1000 / initial) / 10)}%)${excluded ? ` · 제외 ${num(excluded)}건` : ''}
           <progress class="block w-full h-2 mt-1"
                     aria-label="최초 대기 공고 중 ${label}" max="${initial}" value="${done}"></progress>`
        : '처음 대기한 공고가 없습니다.';
    const growing = incoming > 0 && hour.arrived > hour.processed;
    const activity = [`새 공고 ${num(hour.arrived)}건`, `첫 점검 ${num(hour.processed)}건`,
                      `원문 일치 ${num(hour.matched)}건`, `마감 근거 ${num(hour.deadlines)}건`];
    const sites = Array.isArray(top) ? top.slice(0, 3).filter(row => row?.site && row.count > 0).map(row =>
        `<li class="break-words">${safeHtml(displayName(row.site))} <strong>${num(row.count)}건</strong></li>`).join('') : '';
    return {
        summary: `현재 대기 ${num(remaining + incoming)}건 · 이 중 보류 ${num(held)}건`,
        quick: `<span class="mt-2 block font-medium">${progress}</span>
            <span class="mt-2 flex flex-wrap gap-x-3 gap-y-1 text-gray-700">
                <strong>최근 1시간</strong>${activity.map(label => `<span>${label}</span>`).join('')}
            </span>
            ${growing ? '<span class="mt-1 block break-keep text-amber-800">최근 1시간 동안 첫 점검한 공고보다 새로 들어온 공고가 많습니다.</span>' : ''}`,
        details: `<p class="mt-3 border-t pt-3">집계 시작 ${safeHtml(queue.started_at)}</p>
            <p>기존 공고 ${num(remaining)}건과 새 공고 ${num(incoming)}건이 대기 중입니다.</p>
            ${excluded || completed == null ? '<p class="break-keep">수정·취소되거나 다른 경로에서 마감일을 확인한 공고도 대기에서 빠집니다.</p>' : ''}
            <p class="mt-1 break-keep">첫 점검에는 원문을 열지 못했거나 제목이 다른 경우도 포함됩니다. 자동 점검이 꺼져 있거나 접속이 제한된 기관은 점검을 보류합니다.</p>
            ${sites ? `<p class="mt-2 font-medium">대기 공고가 많은 기관</p><ul class="flex flex-wrap gap-x-4 gap-y-1">${sites}</ul>` : ''}`
    };
}

async function loadNoticeAudit() {
    const summary = document.getElementById('audit-summary');
    const queue = document.getElementById('audit-queue');
    const queueDetails = document.getElementById('audit-queue-details');
    const totals = document.getElementById('audit-totals');
    const issues = document.getElementById('audit-issues');
    const history = document.getElementById('audit-history');
    const services = ['lh_service', 'kstartup'];
    try {
        const res = await fetch('/api/notice-audit');
        if (!res.ok) throw new Error();
        const data = await res.json();
        updateCollection(data.collection);
        const stats = auditQueue(data.queue);
        const results = `제목 대조 ${num(data.checked)}건 · 일치 ${num(data.matched)}건 · 마감 보완 ${num(data.deadlines)}건`;
        summary.textContent = stats?.summary || `${results} · 대기 ${num(data.pending)}건`;
        queue.innerHTML = stats?.quick || '';
        queueDetails.innerHTML = stats?.details || '';
        totals.textContent = [
            ...(stats ? [results] : []),
            `예산 근거 ${num(data.budgets)}건`, `참가 자격 근거 ${num(data.eligibility)}건`, `재시도 ${num(data.retries)}회`,
            data.last_checked ? `최근 점검 ${data.last_checked}` : '아직 점검 기록이 없습니다.'
        ].join(' · ');
        history.innerHTML = auditHistory(data.history);
        issues.innerHTML = auditIssues(data.issues);
        for (const site of services) {
            document.getElementById('audit-' + site).textContent = officialLabel(data.official?.[site]);
        }
    } catch {
        updateCollection(null);
        summary.textContent = '점검 기록을 불러오지 못했습니다. 새로고침해 주세요.';
        queue.innerHTML = '';
        queueDetails.innerHTML = '';
        totals.textContent = '';
        history.innerHTML = '';
        issues.innerHTML = '';
        for (const site of services) document.getElementById('audit-' + site).textContent = '';
    }
}

function awardReason(reason) {
    if (reason === 'drift') return '저장한 건수가 원자료보다 적어 다음 수집 때 다시 확인합니다.';
    if (reason === 'totalCount 불일치') return '조회 중 전체 건수가 줄었거나 응답 건수가 맞지 않습니다.';
    if (reason === 'totalCount 형식 오류') return '응답에서 전체 건수를 읽을 수 없습니다.';
    if (reason === 'HTTP 429') return '요청 한도에 도달했습니다 (HTTP 429).';
    if (/^HTTP \d+$/.test(reason)) return `나라장터 요청에 실패했습니다 (${reason}).`;
    if (/^결과 코드 [0-9]{2,3}$/.test(reason)) return '나라장터에서 오류를 반환했습니다 (' + reason + ').';
    return '수집에 문제가 생겼습니다 · 담당자에게 알려 주세요.';
}

function settledNote(entry) {
    if (!entry.settled_short) return '';
    const [low, high] = entry.short_range || [];
    const gap = low ? (low === high ? num(low) : num(low) + '~' + num(high)) + '건 ' : '';
    return `원자료에 같은 건이 중복돼 ${gap}적게 저장된 기간 ${num(entry.settled_short)}곳 (정상)`;
}

async function loadAwardCoverage() {
    if (!document.getElementById('award-log')?.open) return;
    const box = document.getElementById('award-coverage');
    try {
        const response = await fetch('/api/awards/coverage');
        if (!response.ok) throw Error();
        const data = await response.json();
        const p = data.progress;
        const progress = p ? `낙찰 5년 중 ${p.award}주 완료 · 계약 5년 중 ${p.contract}주 완료 · ` +
            (p.complete ? '5년 수집 완료' : `하루 약 ${p.per_day}주 · 예상 완료일 ${p.eta}`) : '';
        const details = [['award', '낙찰'], ['contract', '계약']].map(([api, label]) => {
            const {ranges, done, partial, last_run: run, last_error: error} = data[api];
            const period = ranges.map(pair => pair.join(' ~ ')).join(', ') ||
                (data[api].has_data ? '저장 자료의 기간 확인 중' : '저장된 자료 없음');
            const state = run?.status === 'done' ? '완료' : statusNames[run?.status] || '확인 필요';
            const dates = data[api].event_range;
            return [label + ' · 조회 구간 ' + period, dates?.[0] && '실적일 ' + dates.join(' ~ '),
                '완료 ' + done + '회 · 미완료 ' + partial + '회',
                settledNote(data[api]),
                run && '최근 실행 ' + run.started_at + ' · ' + state + ' · 저장 ' + num(run.rows_saved) + '건 · 신규 ' + num(run.new_rows) + '건',
                run?.skipped_rows > 0 && '최근 실행에서 건너뛴 항목 ' + num(run.skipped_rows) + '건',
                data[api].unparsed_rows > 0 && '업체·기관 미판독 계약 ' + num(data[api].unparsed_rows) + '건',
                error && '최근 미완료 사유 · ' + awardReason(error)].filter(Boolean).join('\n');
        }).join('\n\n');
        box.textContent = [progress, details].filter(Boolean).join('\n\n');
    } catch {
        box.textContent = '수주 이력 수집 상태를 불러오지 못했습니다. 새로고침해 주세요.';
    }
}

// 원문 점검과 수집 이력은 한쪽의 오류가 다른 화면을 가리지 않게 따로 갱신한다.
let logsLoading = null;
function loadLogs() {
    if (logsLoading) return logsLoading;
    const button = document.getElementById('refresh-logs');
    button.disabled = true;
    button.textContent = '불러오는 중…';
    logsLoading = Promise.all([loadCrawlLogs(), loadNoticeAudit(), loadAwardCoverage()]).finally(() => {
        logsLoading = null;
        button.disabled = false;
        button.textContent = '새로고침';
    });
    return logsLoading;
}

let latestSites = new Map();

function historyHtml(logs, before) {
    const next = before ? `<button type="button" class="hs-link" data-before="${before}">이전 회차 더 보기</button>` : '';
    return logs.map(log => logCard(log, latestSites)).join('') + next;
}

async function loadHistoryDetail(button) {
    const {run, pages, log, before} = button.dataset;
    const params = new URLSearchParams(before ? {before} : pages != null ? {run:log, site:pages} : {run});
    button.disabled = true;
    try {
        const res = await fetch('/api/logs?' + params);
        if (!res.ok) throw Error();
        const data = await res.json();
        if (button.isConnected === false) return;
        if (before) button.outerHTML = historyHtml(data.logs, data.before);
        else if (pages != null) button.outerHTML = pageComparison(data, true) || '확인한 목록이 없습니다.';
        else {
            const latest = new Map(latestSites);
            for (const row of collectionRows) {
                if (!latest.has(row.key) && row.last_at && new Date(row.last_at.replace(' ', 'T')) > new Date(data.started_at)) {
                    latest.set(row.key, row.state === 'ok' || row.state === 'stale');
                }
            }
            button.closest('article').outerHTML = logCard(data, latest);
        }
    } catch {
        button.disabled = false;
        button.textContent = '불러오지 못했습니다 · 다시 시도';
    }
}

async function loadCrawlLogs() {
    const box = document.getElementById('logs-list');
    try {
        const res = await fetch('/api/logs?overview=1');
        if (!res.ok) throw new Error();
        const {logs, today, storage:stats, before} = await res.json();
        showRuns(today);
        storage = stats;
        // 최근 회차부터 조회하므로 처음 만나는 경로의 상태가 가장 최신이다.
        latestSites = new Map();
        box.innerHTML = logs.length ? historyHtml(logs, before) : '<p>아직 수집 기록이 없습니다.</p>';
    } catch {
        storage = null;
        box.textContent = '수집 이력을 불러오지 못했습니다. 다시 시도해 주세요.';
    } finally {
        if (collectionRows.length) renderCollection();
    }
}

document.addEventListener('DOMContentLoaded', () => {
    document.getElementById('award-log')?.addEventListener('toggle', loadAwardCoverage);
    document.getElementById('zero-days').addEventListener('input', renderCollection);
    document.getElementById('collection-search').addEventListener('input', renderCollection);
    document.getElementById('collection-filter').addEventListener('change', renderCollection);
    loadLogs();
    document.getElementById('logs-list').addEventListener('click', async event => {
        const detail = event.target.closest('button[data-run],button[data-pages],button[data-before]');
        if (detail) return loadHistoryDetail(detail);
        const btn = event.target.closest('button[data-site]');
        if (!btn) return;
        btn.disabled = true;
        const note = document.getElementById('crawl-notice');
        try {
            const res = await fetch('/api/search', {method:'POST', headers:{'Content-Type':'application/json'},
                body:JSON.stringify({sites:[btn.dataset.site]})});
            const data = await res.json();
            if (!res.ok) {
                note.textContent = data.error || data.message || '수집을 시작할 수 없습니다.';
                return;
            }
            note.textContent = '선택한 수집처를 다시 확인 중입니다.';
            for (let i = 0; i < 60; i++) {
                await new Promise(resolve => setTimeout(resolve, 4000));
                const check = await fetch('/api/crawl/status');
                if (!check.ok) throw new Error();
                const status = await check.json();
                if (!status.is_running) {
                    note.textContent = statusNames[status.status] || '결과를 확인해 주세요.';
                    await loadLogs();
                    return;
                }
            }
            note.textContent = '처리가 길어지고 있습니다. 새로고침으로 진행 상태를 확인하세요.';
        } catch {
            note.textContent = '수집 상태를 확인하지 못했습니다. 새로고침으로 결과를 확인하세요.';
        } finally {
            btn.disabled = false;
        }
    });
});
