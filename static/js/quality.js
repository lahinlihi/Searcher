(() => {
    'use strict';

    const get = id => document.getElementById('qc-' + id);
    const quality = document.querySelector('.qc').dataset.mode === 'quality';
    const site = get('site'), days = get('days'), list = get('list'), message = get('message');
    const number = n => n.toLocaleString('ko-KR');
    const metrics = {collection: '목록 수집', origin: '원문 일치', file: '첨부 대조', deadline: '마감 확인'};
    const states = {
        ok: ['목록 정상', 'key'], partial: ['목록 일부 수집', 'warn'], failed: ['목록 수집 실패', 'bad'],
        untried: ['목록 기록 없음', 'low'], stale: ['목록 수집 지연', 'warn'],
        open: ['미검토', 'bad'], hold: ['보류', 'warn'], reviewed: ['검토 완료', 'key'],
    };
    const kinds = {number: '공고번호', deadline: '마감', budget: '금액'};
    const drafts = new Map();
    let data, conflictPage = 1;

    function node(tag, cls, text) {
        const el = document.createElement(tag);
        if (cls) el.className = cls;
        if (text != null) el.textContent = text;
        return el;
    }

    function button(text, action) {
        const el = node('button', 'hs-btn', text);
        el.type = 'button';
        el.addEventListener('click', action);
        return el;
    }

    function chip(state) {
        const [text, color] = states[state] || ['미확인', 'low'];
        return node('span', 'hs-chip hs-chip-' + color, text);
    }

    function link(url, text, cls = 'hs-link') {
        const el = node('a', cls, text);
        el.href = url;
        el.target = '_blank';
        el.rel = 'noopener noreferrer';
        return el;
    }

    function noticeLinks(item) {
        const line = node('div', 'qc-flex qc-links');
        line.append(link('/tender/' + encodeURIComponent(item.id), item.title || '공고 상세', 'qc-title'));
        try {
            const url = new URL(item.url);
            if (['https:', 'http:'].includes(url.protocol) && !url.username && !url.password) {
                line.append(link(url.href, '원문 ↗'));
            }
        } catch { /* 원문 주소가 없거나 깨졌을 때는 하이서치 상세만 연결한다. */ }
        return line;
    }

    async function request(url, options) {
        const response = await fetch(url, {cache: 'no-store', ...options}).catch(() => {
            throw new Error('서버에 연결하지 못했습니다. 잠시 후 새로고침해 주세요.');
        });
        const result = await response.json().catch(() => null);
        if (response.redirected || response.status === 401 || response.status === 403) {
            throw new Error(result?.error || '다시 로그인해 주세요.');
        }
        if (!response.ok || !result) {
            throw new Error(result?.error || '요청에 실패했습니다. 새로고침해 주세요.');
        }
        return result;
    }

    function pager(page, pages, move) {
        const nav = node('div', 'qc-flex qc-pager');
        const prev = button('이전', () => move(page - 1));
        const next = button('다음', () => move(page + 1));
        prev.disabled = page <= 1;
        next.disabled = page >= pages;
        nav.append(prev, node('span', '', `${page} / ${pages}쪽`), next);
        return nav;
    }

    // 서버에서 받은 두 한국 시각의 차이만 사용한다.
    function elapsed(start, at) {
        const ms = t => Date.parse(t.replace(' ', 'T') + '+09:00');
        const minutes = Math.floor((ms(at) - ms(start)) / 60000);
        if (minutes >= 1440) return `${Math.floor(minutes / 1440)}일`;
        if (minutes >= 60) return `${Math.floor(minutes / 60)}시간`;
        return minutes > 0 ? `${minutes}분` : '방금';
    }

    function percentage(confirmed, total) {
        // 한 건이라도 빠진 경우 반올림으로 100%가 되지 않아야 한다.
        const value = confirmed === total ? 100 : Math.min(99.9, Math.round(confirmed * 1000 / total) / 10);
        return value + '%';
    }

    function showRecovery(record, period) {
        get('recovery').hidden = !record;
        if (!record) return;
        get('recovery-period').textContent = `최근 ${period}일`;
        get('recovery-pending').textContent = number(record.pending_files) + '건';
        get('recovery-since').textContent = record.since ? '기록 시작 ' + record.since : '아직 자동 재검사 기록이 없습니다.';
        for (const kind of ['file', 'origin']) {
            const result = record[kind];
            for (const key of ['attempted', 'recovered', 'unresolved', 'deadlines']) {
                const cell = get(kind + '-' + key);
                cell.textContent = number(result[key]) + '건';
                if (key === 'recovered' && result.attempted) {
                    cell.append(node('span', '', ' (' + percentage(result.recovered, result.attempted) + ')'));
                }
            }
        }
    }

    function rates(row) {
        const grid = node('div', 'qc-rates');
        for (const [key, label] of Object.entries(metrics)) {
            const [confirmed, total] = row[key];
            const cell = node('div', 'qc-rate');
            cell.append(node('span', '', label));
            if (total) {
                const bar = node('progress');
                bar.max = total;
                bar.value = confirmed;
                bar.setAttribute('aria-hidden', 'true');
                cell.append(node('strong', '', percentage(confirmed, total)), bar,
                    node('span', 'qc-meta', `${number(confirmed)} / ${number(total)}${key === 'collection' ? '회' : '건'}`));
            } else {
                cell.append(node('span', 'qc-meta', '집계 대상 없음'));
            }
            grid.append(cell);
        }
        return grid;
    }

    function counts(row, overviewAt = null) {
        const line = node('div', 'qc-flex qc-counts');
        function add(label, n, cls = '') {
            if (n || overviewAt) line.append(node('span', n ? cls : 'qc-meta', `${label} ${number(n)}건`));
        }
        add('원문 오류', row.errors, 'qc-bad');
        add('첨부 문제', row.files, 'qc-bad');
        if (row.queued_files) add('이 중 재대조 예약', row.queued_files);
        add('제한·대기', row.held, 'qc-bad');
        add('게시 종료·별도 확인', row.separate || 0);
        add('판독 기록 미상', row.unknown_files);
        add('마감 미확인', row.deadline[1] - row.deadline[0]);
        add('첫 점검 대기', row.pending);
        if (row.conflicts || overviewAt) {
            const a = node('a', 'hs-link', `충돌 검토 대기 ${number(row.conflicts)}건 →`);
            a.href = '/conflicts?status=active' + (overviewAt ? '' : '&site=' + encodeURIComponent(row.site));
            line.append(a);
        }
        if (overviewAt && row.oldest) line.append(node('span', '', '최장 오류 경과 · ' + elapsed(row.oldest, overviewAt)));
        return line;
    }

    function issue(item) {
        const el = node('article', 'qc-item');
        const reason = node('p', 'qc-flex');
        if (item.category) reason.append(node('span', 'hs-chip', item.category));
        reason.append(item.reason || '점검 결과 없음');
        el.append(noticeLinks(item), reason);
        const stamps = [
            item.first_at && `최초 기록 ${item.first_at}`,
            `마지막 점검 ${item.checked_at || '대기 중'}`,
            `마감 ${item.deadline || '미확인'}`,
        ];
        el.append(node('p', 'qc-meta', stamps.filter(Boolean).join(' · ')));
        return el;
    }

    function drilldown(row) {
        const section = node('section', 'qc-detail');
        const head = node('div', 'qc-flex');
        const select = node('select', 'hs-input');
        select.setAttribute('aria-label', row.site + ' 공고 종류');
        for (const [value, label] of Object.entries({
            issue: '문제 공고', origin: '원문 오류', file: '첨부 문제', held: '제한·대기',
            separate: '게시 종료·별도 확인', pending: '첫 점검 대기', all: '전체 점검 공고',
        })) select.add(new Option(label, value));
        if (!(row.errors || row.files || row.held)) select.value = row.separate ? 'separate' : row.pending ? 'pending' : 'all';
        const total = node('span', 'qc-meta');
        const body = node('div');
        body.setAttribute('aria-live', 'polite');
        head.append(select, total);
        section.append(head, body);
        async function loadPage(page) {
            select.disabled = true;
            total.textContent = '';
            body.textContent = '공고를 불러오고 있습니다.';
            try {
                const params = new URLSearchParams({site: row.site, days: data.days, page, kind: select.value});
                const info = await request('/api/quality/items?' + params);
                total.textContent = `${number(info.total)}건`;
                body.replaceChildren(...info.items.map(issue));
                if (!info.total) body.textContent = '해당하는 공고가 없습니다.';
                if (info.pages > 1) body.append(pager(info.page, info.pages, next => {
                    section.scrollIntoView({block: 'start'});
                    loadPage(next);
                }));
            } catch (error) {
                body.replaceChildren(node('p', 'qc-bad', error.message), button('다시 시도', () => loadPage(page)));
            } finally {
                select.disabled = false;
            }
        }
        select.onchange = () => loadPage(1);
        loadPage(1);
        return section;
    }

    function institution(row) {
        const el = node('article', 'qc-institution');
        const info = node('div', 'qc-info');
        const name = node('h2', 'qc-flex', row.site);
        name.append(chip(row.state));
        info.append(name, node('div', 'qc-meta', row.last_at ? '최근 수집 ' + row.last_at : '수집 시각 없음'));
        if (row.oldest) {
            const age = node('span', 'qc-bad', '가장 오래된 오류 · ' + elapsed(row.oldest, data.at));
            age.title = row.oldest;
            info.append(age);
        }
        const open = button('공고 보기', () => {
            const show = open.getAttribute('aria-expanded') !== 'true';
            open.textContent = show ? '공고 닫기' : '공고 보기';
            open.setAttribute('aria-expanded', String(show));
            if (show) el.append(drilldown(row));
            else el.querySelector('.qc-detail').remove();
        });
        open.setAttribute('aria-expanded', 'false');
        open.setAttribute('aria-description', row.site);
        el.append(info, rates(row), open);
        if (row.reason) el.append(node('p', row.state === 'untried' ? 'qc-meta' : 'qc-bad', row.reason));
        el.append(counts(row));
        return el;
    }

    function showInstitutions() {
        const term = site.value.toLowerCase().replace(/\s/g, '');
        const sort = get('sort').value;
        const onlyErrors = get('errors').checked;
        const rows = data.rows.filter(row => {
            const hasError = row.errors || row.files || row.held || ['failed', 'partial', 'stale'].includes(row.state);
            return (!onlyErrors || hasError) && (row.site + ' ' + row.key).toLowerCase().replace(/\s/g, '').includes(term);
        });
        rows.sort((a, b) => {
            if (sort === 'oldest') {
                const diff = (a.oldest || '9999').localeCompare(b.oldest || '9999');
                if (diff) return diff;
            } else if (sort !== 'site' && a[sort] !== b[sort]) return b[sort] - a[sort];
            return a.site.localeCompare(b.site, 'ko');
        });
        get('count').textContent = `기관 ${number(rows.length)}곳 / 전체 ${number(data.rows.length)}곳`;
        list.replaceChildren(...rows.map(institution));
        if (!rows.length) list.append(node('p', 'qc-empty', '조건에 맞는 기관이 없습니다.'));
    }

    function review(item) {
        const section = node('details', 'qc-review');
        const history = item.history || [];
        section.append(node('summary', 'hs-link', `검토하기 · 이력 ${history.length}건`));
        const form = node('form', 'qc-form');
        const status = node('select', 'hs-input');
        status.setAttribute('aria-label', '검토 상태 변경');
        for (const value of ['open', 'hold', 'reviewed']) status.add(new Option(states[value][0], value));
        const note = node('textarea', 'hs-input');
        note.setAttribute('aria-label', '검토 메모');
        note.rows = 2;
        note.maxLength = 500;
        note.placeholder = '검토 근거를 남겨 주세요. 보류와 검토 완료는 메모가 필요합니다. (500자 이내)';
        // 목록을 거르는 중에도 같은 근거에 대해 작성한 메모는 유지한다.
        const key = `${item.id}:${item.kind}:${item.token}`;
        const draft = drafts.get(key);
        status.value = draft?.status || item.status;
        note.value = draft?.note || '';
        form.oninput = () => drafts.set(key, {status: status.value, note: note.value});
        const save = node('button', 'hs-btn-primary', '검토 저장');
        save.type = 'submit';
        const feedback = node('p', 'qc-bad');
        feedback.setAttribute('role', 'alert');
        form.append(status, note, save, feedback);
        form.onsubmit = async event => {
            event.preventDefault();
            if (get('refresh').disabled) return;
            if (status.value !== 'open' && !note.value.trim()) {
                feedback.textContent = '보류하거나 검토를 마치려면 메모를 적어 주세요.';
                note.focus();
                return;
            }
            feedback.textContent = '';
            save.textContent = '저장 중…';
            busy(true);
            try {
                const result = await request('/api/conflicts/' + encodeURIComponent(item.id), {
                    method: 'POST',
                    headers: {'Content-Type': 'application/json'},
                    body: JSON.stringify({
                        kind: item.kind, token: item.token, status: status.value, note: note.value.trim(),
                    }),
                });
                if (!result.ok) throw new Error(result.error || '저장되지 않았습니다.');
                drafts.delete(key);
                await refresh('검토를 저장했습니다.');
            } catch (error) {
                feedback.textContent = error.message;
            } finally {
                save.textContent = '검토 저장';
                busy(false);
            }
        };
        section.append(form);
        for (const entry of history) {
            const row = node('div', 'qc-history');
            row.append(chip(entry.status), node('span', 'qc-meta', `${entry.by} · ${entry.at}`));
            if (entry.note) row.append(node('p', '', entry.note));
            section.append(row);
        }
        return section;
    }

    function conflict(item) {
        const el = node('article', 'qc-conflict');
        const label = node('div', 'qc-flex');
        label.append(chip(item.status), node('strong', '', kinds[item.kind]), node('span', 'qc-meta', item.site));
        const evidence = node('dl', 'qc-compare');
        for (const [name, value] of [['본문', item.body], ['첨부', item.attachment]]) {
            const cell = node('div');
            cell.append(node('dt', '', name), node('dd', '', value || '미확인'));
            evidence.append(cell);
        }
        el.append(label, noticeLinks(item), evidence);
        if (item.reason) el.append(node('p', '', item.reason));
        if (item.status === 'hold' && item.history?.[0]?.note) {
            el.append(node('p', 'qc-hold', '보류 사유 · ' + item.history[0].note));
        }
        if (item.filename) el.append(node('p', 'qc-meta', '첨부파일 · ' + item.filename));
        el.append(node('p', 'qc-meta', `최초 기록 ${item.first_at || '미상'} · 마지막 점검 ${item.checked_at || '미상'}`));
        el.append(review(item));
        return el;
    }

    function showConflicts() {
        const kind = get('kind').value, status = get('status').value;
        const items = data.items.filter(item =>
            (!site.value || item.site === site.value)
            && (!kind || item.kind === kind)
            && (!status || (status === 'active' ? item.status !== 'reviewed' : item.status === status)));
        get('count').textContent = `충돌 ${number(items.length)}건 / 전체 ${number(data.items.length)}건`;
        const size = 15;
        const pages = Math.ceil(items.length / size);
        conflictPage = Math.min(conflictPage, pages || 1);
        list.replaceChildren(...items.slice((conflictPage - 1) * size, conflictPage * size).map(conflict));
        if (!items.length) list.append(node('p', 'qc-empty', '조건에 맞는 충돌이 없습니다.'));
        if (pages > 1) list.append(pager(conflictPage, pages, page => {
            conflictPage = page;
            showConflicts();
            list.scrollIntoView({block: 'start'});
        }));
    }

    function busy(active) {
        list.inert = active;
        const controls = 'header button, header select, .qc-filters input, .qc-filters select';
        document.querySelector('.qc').querySelectorAll(controls).forEach(field => field.disabled = active);
    }

    const query = new URLSearchParams(location.search);
    async function refresh(saved = '') {
        busy(true);
        message.textContent = saved || '자료를 불러오고 있습니다.';
        message.className = '';
        try {
            const result = await request(quality ? '/api/quality?days=' + days.value : '/api/conflicts');
            if (quality) {
                get('overview').replaceChildren(rates(result.totals), counts(result.totals, result.at));
                get('overview').hidden = false;
                showRecovery(result.recovery, result.days);
            } else {
                const selected = data ? site.value : query.get('site');
                const names = new Set(result.items.map(row => row.site));
                if (selected) names.add(selected);
                site.replaceChildren(new Option('모든 기관', ''));
                for (const name of [...names].sort((a, b) => a.localeCompare(b, 'ko'))) site.add(new Option(name, name));
                if (selected) site.value = selected;
            }
            data = result;
            get('time').textContent = data.at + ' 기준';
            if (quality) showInstitutions();
            else showConflicts();
            message.textContent = saved;
        } catch (error) {
            if (quality && data) days.value = data.days;
            message.className = 'qc-bad';
            message.textContent = `${saved} ${error.message} ${data ? '이전 조회 결과를 표시합니다.' : ''}`;
        } finally {
            busy(false);
        }
    }

    if (quality) {
        if (query.get('site')) site.value = query.get('site');
        days.onchange = () => refresh();
        site.oninput = () => { if (data) showInstitutions(); };
        get('errors').onchange = get('sort').onchange = () => { if (data) showInstitutions(); };
    } else {
        if (['active', 'open', 'hold', 'reviewed'].includes(query.get('status'))) get('status').value = query.get('status');
        site.onchange = get('kind').onchange = get('status').onchange = () => {
            if (!data) return;
            conflictPage = 1;
            showConflicts();
        };
    }
    get('refresh').onclick = () => refresh();
    refresh();
})();
