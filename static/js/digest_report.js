(() => {
    'use strict';
    const el = id => document.getElementById('dg-' + id);
    const days = el('days');
    const requestedDays = new URLSearchParams(location.search).get('days');
    if (['7', '30', '90'].includes(requestedDays)) days.value = requestedDays;
    const filter = el('filter');
    const list = el('deliveries');
    const statuses = new Map([
        ['sending', ['발송 중', 'pre']], ['accepted', ['서버 접수', 'other']],
        ['retry', ['재시도 대기', 'flag']], ['failed', ['발송 실패', 'bad']],
        ['unknown', ['접수 불명', 'flag']], ['empty', ['새 항목 없음', '']]
    ]);
    let deliveries = [];
    const count = n => Number(n).toLocaleString('ko-KR');
    const tag = (label, kind) => '<span class="hs-chip hs-chip-' + kind + '">' + label + '</span>';
    const stamp = value => safeHtml(value?.slice(0, 16).replace('T', ' '));

    function members(rows) {
        const sum = k => count(rows.reduce((n, r) => n + Number(r[k]), 0));
        const totals = [
            ['현재 구독', sum('enabled') + '명'],
            ['서버 접수', sum('accepted') + '통'],
            ['수신 확인', sum('received') + '통'],
            ['열람 / 공고 수', sum('opened') + ' / ' + sum('total')],
            ['발송 실패', sum('failed') + '통']
        ];
        el('totals').innerHTML = totals.map(([label, value]) =>
            '<div><dt>' + label + '</dt><dd>' + value + '</dd></div>').join('');
        const selected = filter.value;
        filter.replaceChildren(new Option('전체 회원', ''));
        el('members').innerHTML = rows.map(row => {
            const uid = Number(row.user_id);
            filter.add(new Option(row.name + ' · ' + (row.email || '#' + uid), String(uid)));
            const state = row.enabled ? tag('구독 중', 'other') : row.verified ? '구독 안 함' :
                (row.email ? '미인증' : '주소 미등록');
            return '<tr><th scope="row"><button type="button" data-member="' + uid +
                '" class="hs-link">' + safeHtml(row.name) + ' <span aria-hidden="true">↓</span></button>' +
                '<p class="dg-note">' + safeHtml(row.email || '#' + uid) + '</p></th>' +
                '<td data-label="구독">' + state + '</td>' +
                '<td data-label="서버 접수">' + count(row.accepted) + '</td>' +
                '<td data-label="수신 확인">' + count(row.received) + '</td>' +
                '<td data-label="열람 / 공고 수">' + count(row.opened) + ' / ' + count(row.total) + '</td>' +
                '<td data-label="발송 실패">' + count(row.failed) + '</td></tr>';
        }).join('') || '<tr><td colspan="6">회원이 없습니다.</td></tr>';
        if (rows.some(m => String(m.user_id) === selected)) filter.value = selected;
    }

    function delivery(mail) {
        const [label, kind] = statuses.get(mail.status) || ['상태 미확인', 'flag'];
        const sent = ['accepted', 'unknown'].includes(mail.status);
        const opened = mail.tenders.filter(t => t.opened_at).length;
        const receipt = mail.received_at ? '수신 확인 ' + stamp(mail.received_at) : '수신 확인 기록 없음';
        const details = [
            mail.accepted_at && '서버 접수 ' + stamp(mail.accepted_at),
            (sent ? '뉴스 ' : '준비한 뉴스 ') + count(mail.news_count) + '건',
            (sent ? '공고 ' : '준비한 공고 ') + count(mail.tenders.length) + '건'
        ].filter(Boolean);
        const tenders = mail.tenders.map(t => '<li>' + (t.id ? '<a href="/tender/' + Number(t.id) +
            '" target="_blank" rel="noopener noreferrer" class="dg-title">' + safeHtml(t.title) +
            ' ↗</a>' : safeHtml(t.title)) + '<span class="' + (t.opened_at ? 'dg-ok' : 'dg-note') + '">' +
            (t.opened_at ? '열람 ' + stamp(t.opened_at) : sent ? '열람 기록 없음' : '') + '</span></li>');
        const cycle = mail.slot ? ' ' + safeHtml(mail.slot) + ' 회차' : '';
        return '<details><summary>' + safeHtml(mail.day) + cycle + ' · ' + safeHtml(mail.name) + ' ' +
            tag(label, kind) + (sent ? '<span class="dg-summary">' + receipt + ' · 공고 열람 ' +
            opened + '/' + mail.tenders.length + '</span>' : '') + '</summary>' +
            (mail.error ? '<p class="dg-error">' + safeHtml(mail.error) + '</p>' : '') +
            '<p class="dg-note">' + details.join(' · ') + '</p><ul>' + tenders.join('') + '</ul></details>';
    }

    function history() {
        const rows = deliveries.filter(d => !filter.value || String(d.user_id) === filter.value);
        list.replaceChildren();
        if (!rows.length) {
            list.textContent = '표시할 기록이 없습니다.';
            return;
        }
        const more = document.createElement('button');
        more.type = 'button';
        more.className = 'hs-btn';
        list.append(more);
        let shown = 0;
        function append() {
            const page = rows.slice(shown, shown + 25);
            more.insertAdjacentHTML('beforebegin', page.map(delivery).join(''));
            shown += page.length;
            more.hidden = shown === rows.length;
            more.textContent = '더 보기 · ' + shown + ' / ' + rows.length;
        }
        more.onclick = append;
        append();
    }

    async function load() {
        days.disabled = el('refresh').disabled = true;
        el('message').textContent = '발송 기록을 불러오고 있습니다.';
        el('message').className = 'dg-note';
        el('report').hidden = el('warning').hidden = true;
        try {
            const res = await fetch('/api/admin/digest?days=' + days.value, {cache: 'no-store'});
            const data = await res.json();
            if (!res.ok) throw Error(data.error || '현황을 불러오지 못했습니다.');
            deliveries = data.deliveries;
            const info = el('capacity');
            info.textContent = '오늘 개인 메일 발송 시도 ' + count(data.attempts_today) + ' / ' +
                count(data.daily_limit) + '회 (내부 제한)' +
                (data.news_errors == null ? '' : ' · 뉴스 보충 검색 실패 ' + count(data.news_errors) + '건');
            info.className = data.news_errors || data.attempts_today >= data.daily_limit ? 'dg-error' : 'dg-note';
            members(data.members);
            history();
            el('warning').hidden = data.ready;
            el('truncated').hidden = !data.truncated;
            el('report').hidden = false;
            el('message').textContent = '';
        } catch (err) {
            el('message').className = 'dg-error';
            el('message').textContent = err.constructor === Error ? err.message : '현황을 불러오지 못했습니다. 새로고침해 주세요.';
        } finally {
            days.disabled = el('refresh').disabled = false;
        }
    }
    days.onchange = el('refresh').onclick = load;
    filter.onchange = history;
    el('members').onclick = e => {
        const btn = e.target.closest('button[data-member]');
        if (!btn) return;
        filter.value = btn.dataset.member;
        history();
        filter.focus({preventScroll: true});
        el('history').scrollIntoView({block: 'start'});
    };
    load();
})();
