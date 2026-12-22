(() => {
    'use strict';
    const el = id => document.getElementById('dg-' + id);
    const controls = el('controls');
    const email = el('email');
    const code = el('code');
    const consent = el('consent');
    const results = el('preview-results');
    const days = [...controls.querySelectorAll('[name=weekday]')];
    const fields = ['news_keywords', 'news_exclude', 'tender_keywords', 'tender_exclude'];
    let current;

    async function api(path = '', data) {
        const res = await fetch('/api/digest' + path, data === undefined ? {cache: 'no-store'} : {
            method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(data)
        });
        const json = await res.json().catch(() => null);
        if (!res.ok || !json) throw Error(json?.error || '요청을 처리하지 못했습니다. 다시 로그인해 주세요.');
        return json;
    }

    function message(out, text, error = false) {
        out.className = error ? 'dg-error' : 'dg-ok';
        out.textContent = text;
    }

    async function act(out, wait, work) {
        if (current && controls.disabled) return;
        controls.disabled = true;
        message(out, wait);
        try {
            const done = await work();
            if (done !== undefined) message(out, done);
        } catch (err) {
            message(out, err instanceof TypeError ? '서버 연결을 확인하고 다시 시도해 주세요.' : err.message, true);
        } finally {
            controls.disabled = !current;
        }
    }

    const address = () => email.value.trim().toLowerCase();
    const changed = () => address() !== (current.email || '').toLowerCase();

    function refreshAddress() {
        const verified = current.verified && !changed();
        el('verified').className = verified ? 'hs-chip hs-chip-other' : 'hs-chip hs-chip-flag';
        el('verified').textContent = verified ? '인증 완료' : '인증 필요';
        el('verify').hidden = verified;
        el('code-row').hidden = true;
        el('verify').textContent = '인증번호 받기';
        code.value = '';
        el('email-hint').textContent = verified
            ? '계정 이메일을 바꾸려면 새 주소를 입력하고 인증해 주세요.'
            : '인증하면 내 계정에 이 주소를 등록합니다.' +
                (current.enabled ? ' 기존 주소로의 발송은 중단되며 새 주소로 다시 신청해야 합니다.' : '');
        el('start').disabled = !verified || !current.ready;
        el('save').disabled = current.enabled && !verified;
        el('consent').disabled = !verified || !current.ready;
        consent.checked = false;
    }

    function display(data, loadFields = false) {
        current = data;
        const {enabled, ready, prefs, crawl_times} = data;
        el('crawl-times').textContent = crawl_times?.length ? crawl_times.join(' · ') : '수집 일정 미확인';
        el('warning').hidden = ready;
        el('state').textContent = enabled ? '구독 중' : '구독 안 함';
        el('state').className = enabled ? 'hs-chip hs-chip-other' : 'hs-chip';
        el('consent-row').hidden = el('start').hidden = enabled;
        el('stop').hidden = !enabled;
        el('save').className = enabled ? 'hs-btn-primary' : 'hs-btn';
        el('save').textContent = enabled ? '변경 사항 저장' : '설정만 저장';
        if (loadFields) {
            for (const key of fields) el(key).value = prefs[key].join(', ');
            days.forEach(box => box.checked = prefs.weekdays.includes(Number(box.value)));
        }
        email.value = data.email || '';
        refreshAddress();
    }

    // Keep unsaved keywords when the member verifies an address or stops delivery.
    email.addEventListener('input', () => {
        el('email-status').textContent = '';
        el('save-status').textContent = '';
        refreshAddress();
    });
    el('verify').onclick = () => {
        if (!email.reportValidity()) return;
        act(el('email-status'), '인증번호를 보내고 있습니다.', async () => {
            const data = await api('/verify', {email: address()});
            el('code-row').hidden = false;
            el('verify').textContent = '다시 받기';
            requestAnimationFrame(() => code.focus());
            return data.message;
        });
    };
    el('confirm').onclick = () => {
        if (!email.reportValidity() || !code.reportValidity()) return;
        act(el('email-status'), '인증번호 확인 중…', async () => {
            const data = await api('/confirm', {email: address(), code: code.value.trim()});
            display(await api());
            el('save-status').textContent = '';
            return data.message;
        });
    };
    code.onkeydown = e => { if (e.key === 'Enter') el('confirm').click(); };

    function preferences(requireKeywords) {
        const weekdays = days.filter(day => day.checked).map(day => Number(day.value));
        if (!weekdays.length) throw Error('받을 요일을 하나 이상 선택해 주세요.');
        const prefs = {weekdays};
        for (const key of fields) {
            const words = el(key).value.split(/[,\n]/).map(x => x.trim()).filter(Boolean);
            if (words.length > 10 || words.some(w => [...w].length > 40)) throw Error('각 칸은 10개까지, 한 키워드는 40자까지 입력할 수 있습니다.');
            prefs[key] = words;
        }
        if (requireKeywords && !prefs.news_keywords.length && !prefs.tender_keywords.length) {
            throw Error('뉴스 또는 공고에 포함할 말을 입력해 주세요.');
        }
        return prefs;
    }

    function sample(rows, title, news) {
        const items = rows.map(item => {
            const url = news ? safeUrl(item.url) : '/tender/' + Number(item.id);
            const meta = [news ? item.source : item.agency, item.date,
                !news && (item.deadline ? '마감 ' + item.deadline : '마감 미확인'), item.reason].filter(Boolean);
            return '<li><a class="dg-title" target="_blank" rel="noopener noreferrer" href="' + url + '">' +
                safeHtml(item.title) + ' ↗</a><p class="dg-note">' + safeHtml(meta.join(' · ')) + '</p></li>';
        });
        const more = items.length - 3;
        return '<h3>' + title + '</h3>' + (items.length ? '<ul>' + items.slice(0, 3).join('') + '</ul>' :
            '<p class="dg-note">조건에 맞는 항목이 없습니다.</p>') +
            (more > 0 ? '<details><summary>' + more + '건 더 보기</summary><ul>' + items.slice(3).join('') + '</ul></details>' : '');
    }

    controls.addEventListener('input', e => {
        el('save-status').textContent = '';
        if (e.target.tagName === 'TEXTAREA') results.hidden = true;
    });
    el('preview').onclick = async () => {
        results.hidden = false;
        await act(results, '최근 자료를 찾고 있습니다.', async () => {
            const prefs = preferences(true);
            const data = await api('/preview', {prefs});
            results.className = '';
            results.innerHTML = '<p class="dg-note">최근 일주일간 모은 자료로 만든 예시입니다. 메일에는 이번 회차의 신규 공고와 최근 일주일간의 뉴스 중 아직 보내지 않은 항목을 각각 최대 10건 표시합니다. 공고가 더 있으면 전체 목록 링크도 함께 보냅니다.</p>' +
                (prefs.news_keywords.length ? sample(data.news, '뉴스', true) : '') +
                (prefs.tender_keywords.length ? sample(data.tenders, '공고', false) : '');
        });
        results.focus();
    };

    function save(start) {
        act(el('save-status'), '저장 중…', async () => {
            if (start && !consent.checked) throw Error('안내를 확인하고 수신에 동의해 주세요.');
            const enabled = start || current.enabled;
            if (enabled && changed()) throw Error('입력한 주소를 먼저 인증하거나 등록된 주소로 되돌려 주세요.');
            const saved = await api('', {enabled, start, consent: start && consent.checked, prefs: preferences(enabled)});
            // 조건만 저장할 때는 진행 중인 주소 인증을 유지한다.
            if (enabled) display(saved, true);
            else current = saved;
            return start ? '메일을 신청했습니다.' : current.enabled ? '발송 조건을 변경했습니다.' : '설정만 저장했습니다. 아직 메일을 보내지 않습니다.';
        });
    }
    el('save').onclick = () => save(false);
    el('start').onclick = () => save(true);
    el('stop').onclick = () => act(el('save-status'), '중단 중…', async () => {
        await api('/stop', {});
        display(await api());
        el('email-status').textContent = '';
        return '수신을 중단했습니다. 저장한 조건은 유지됩니다.';
    });
    act(el('message'), '설정을 불러오고 있습니다.', async () => {
        display(await api(), true);
        return '';
    });
})();
