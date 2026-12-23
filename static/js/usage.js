(() => {
    'use strict';
    const el = id => document.getElementById('usage-' + id);
    const days = el('days');
    const period = el('period');
    const chart = el('chart');
    const count = n => Number(n || 0).toLocaleString('ko-KR');
    const shortDate = d => d.slice(5, 10).replace('-', '.');
    const measures = [
        ['visits', '화면 조회'], ['searches', '검색 실행'], ['views', '공고 열람'],
        ['bookmarks', '관심 등록'], ['reviews', '검토 활동']
    ];
    let report, trackingDay;

    const measured = value => report.end < trackingDay ? '—' : count(value);
    const ratio = row => count(row.opened) + ' / ' + count(row.total);

    function overview() {
        const s = report.summary;
        el('range').textContent = report.start + ' ~ ' + report.end + ' · 한국 시간 · 이용 집계 시작 ' +
            report.tracking_since.slice(0, 16) + (report.start <= trackingDay ? ' · 시작 전 이용 기록은 알 수 없습니다.' : '');
        const counters = [
            ['이용 회원 / 전체', measured(s.active) + ' / ' + count(s.members) + '명'],
            ...measures.map(([key, label]) => [label, measured(s[key])])
        ];
        const mail = [
            ['서버 접수', count(s.accepted) + '통'],
            ['본인 수신 확인', count(s.received) + '통'],
            ['메일 공고 열람 / 전체', ratio(s) + '건']
        ];
        const stats = rows => rows.map(([label, value]) =>
            '<div><dt>' + label + '</dt><dd>' + value + '</dd></div>').join('');
        el('summary').innerHTML = stats(counters);
        el('mail').innerHTML = stats(mail);
        const historyDays = days.value === 'custom' ? '90' : days.value;
        el('mail-link').href = '/admin/digest?days=' + historyDays;
        el('mail-link').textContent = '최근 ' + historyDays + '일 발송 기록 보기 →';
        el('existing').hidden = !report.existing;
        if (report.existing) {
            const {views, bookmarks, memos} = report.existing;
            el('retained').textContent = '회원별 공고 열람 기록 ' + count(views) + '건 · 관심공고 ' +
                count(bookmarks) + '건 · 메모 ' + count(memos) + '건';
        }
    }

    function trend() {
        const metric = el('metric');
        const key = metric.value;
        const rows = report.daily.filter(r => r.day >= trackingDay);
        const info = el('chart-info');
        const note = el('chart-note');
        chart.replaceChildren();
        info.textContent = '';
        if (!rows.length) {
            note.textContent = '선택한 기간은 이용 집계를 시작하기 전입니다.';
            return;
        }
        const first = rows[0], last = rows[rows.length - 1];
        const peak = Math.max(1, ...rows.map(row => row[key]));
        const label = metric.selectedOptions[0].textContent;
        const unit = key === 'active' ? '명' : '회';
        const bars = document.createElement('div');
        bars.className = 'usage-bars';
        bars.setAttribute('aria-hidden', 'true');
        for (const row of rows) {
            const bar = document.createElement('span');
            bar.style.height = (row[key] * 100 / peak) + '%';
            if (rows.length <= 7) bar.dataset.value = count(row[key]);
            bars.append(bar);
        }
        const axis = document.createElement('div');
        axis.className = 'usage-axis';
        axis.setAttribute('aria-hidden', 'true');
        rows.forEach((row, i) => {
            const tick = document.createElement('span');
            if (rows.length <= 7 || !i || i === rows.length - 1) tick.textContent = shortDate(row.day);
            axis.append(tick);
        });
        const selector = document.createElement('input');
        selector.type = 'range';
        selector.min = 0;
        selector.max = rows.length - 1;
        selector.value = rows.length - 1;
        selector.setAttribute('aria-label', '날짜별 ' + label);
        function highlight(i) {
            const row = rows[i];
            const desc = row.day + ' · ' + label + ' ' + count(row[key]) + unit;
            bars.querySelector('.selected')?.classList.remove('selected');
            bars.children[i].classList.add('selected');
            info.textContent = desc;
            selector.value = i;
            selector.setAttribute('aria-valuetext', desc);
        }
        chart.append(bars, axis);
        if (rows.length > 1) {
            bars.classList.toggle('dense', rows.length > 7);
            bars.onclick = e => {
                const box = bars.getBoundingClientRect();
                const i = Math.floor((e.clientX - box.left) * rows.length / box.width);
                highlight(Math.max(0, Math.min(i, rows.length - 1)));
            };
            selector.oninput = () => highlight(Number(selector.value));
            if (rows.length <= 7) selector.className = 'usage-keyboard';
            chart.append(selector);
        }
        highlight(rows.length - 1);
        note.textContent = rows.length === 1 ? '집계한 날짜가 하루입니다.' :
            first.day + ' ~ ' + last.day + ' · 막대를 선택하면 그날의 수치를 볼 수 있습니다.';
    }

    function menus(expanded = false) {
        const rows = [...report.menus].sort((a, b) => b.count - a.count);
        const max = Math.max(1, rows[0]?.count || 0);
        el('menus').innerHTML = rows.slice(0, expanded ? rows.length : 5).map(item =>
            '<li><span>' + safeHtml(item.name) + '</span><b>' + count(item.count) +
            '회</b><meter min="0" max="' + max + '" value="' + Number(item.count) + '" aria-hidden="true"></meter></li>'
        ).join('') || '<li class="usage-muted">조회 기록이 없습니다.</li>';
        const btn = el('more');
        btn.hidden = rows.length <= 5;
        btn.textContent = expanded ? '접기' : '전체 ' + rows.length + '개 화면 보기';
        btn.setAttribute('aria-expanded', String(expanded));
    }

    function members() {
        const mode = el('filter').value;
        const query = el('name').value.trim().toLowerCase();
        const rows = report.members.filter(row =>
            row.name.toLowerCase().includes(query) &&
            (mode === 'all' || (mode === 'active' ? row.last_seen : !row.last_seen))
        ).sort((a, b) => (b.last_seen || '').localeCompare(a.last_seen || '') ||
            a.name.localeCompare(b.name, 'ko'));
        el('match').textContent = '최근 이용 순 · ' + count(rows.length) + '명';
        el('member-empty').hidden = !!rows.length;
        const fields = [['logins', '로그인'], ...measures, ['accepted', '메일 접수'], ['received', '수신 확인']];
        el('members').innerHTML = rows.map(row => {
            const last = row.last_seen ? row.last_seen.slice(0,16) : report.end < trackingDay ? '집계 전' : '이용 기록 없음';
            return '<tr><th scope="row">' + safeHtml(row.name) + '<span class="usage-muted"> #' + Number(row.user_id) +
                '</span><span class="usage-muted usage-seen">' + safeHtml(last) + '</span></th>' +
                fields.map(([key,label]) => '<td data-label="' + label + '">' +
                    (key === 'accepted' || key === 'received' ? count(row[key]) : measured(row[key])) + '</td>').join('') +
                '<td data-label="메일 공고 열람 / 전체">' + ratio(row) + '</td></tr>';
        }).join('');
    }

    function render() {
        trackingDay = report.tracking_since.slice(0, 10);
        if (days.value !== 'custom') {
            const min = new Date(report.end + 'T00:00:00Z');
            min.setUTCDate(min.getUTCDate() - 89);
            for (const id of ['start', 'end']) {
                el(id).min = min.toISOString().slice(0, 10);
                el(id).max = report.end;
                el(id).value = report[id];
            }
        }
        if (report.end < trackingDay) el('filter').value = 'all';
        el('filter').disabled = report.end < trackingDay;
        overview();
        trend();
        menus();
        members();
    }

    async function load() {
        const custom = days.value === 'custom';
        const message = el('message');
        message.className = 'usage-muted';
        el('report').hidden = true;
        const params = new URLSearchParams(custom ?
            {start: el('start').value, end: el('end').value} : {days: days.value});
        if (custom && el('start').value > el('end').value) {
            message.className = 'usage-error';
            message.textContent = '종료일은 시작일과 같거나 그 이후로 지정해 주세요.';
            return;
        }
        for (const field of period.elements) field.disabled = true;
        message.textContent = '이용 현황을 불러오고 있습니다.';
        try {
            const res = await fetch('/api/admin/usage?' + params, {cache: 'no-store'});
            const data = await res.json().catch(() => null);
            if (!res.ok || !data) throw Error(data?.error || '이용 기록을 불러올 수 없습니다. 다시 로그인해 주세요.');
            report = data;
            render();
            el('report').hidden = false;
            message.textContent = '';
        } catch (err) {
            message.className = 'usage-error';
            message.textContent = err.constructor === Error ? err.message : '이용 기록을 불러오지 못했습니다. 다시 시도해 주세요.';
        } finally {
            days.disabled = el('apply').disabled = false;
            el('start').disabled = el('end').disabled = !custom;
        }
    }

    days.onchange = () => {
        const custom = days.value === 'custom';
        el('custom').hidden = el('start').disabled = el('end').disabled = !custom;
        el('apply').textContent = custom ? '조회' : '새로고침';
        if (!custom) load();
    };
    period.onsubmit = event => { event.preventDefault(); load(); };
    el('more').onclick = () => menus(el('more').getAttribute('aria-expanded') !== 'true');
    el('metric').onchange = trend;
    el('filter').onchange = members;
    el('name').oninput = members;
    load();
})();
