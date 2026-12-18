// 동향만의 개인 설정. 임시 전체 보기는 이 화면 메모리에서만 유지한다.
(() => {
    'use strict';
    const root = document.getElementById('td-visibility');
    if (!root) return;

    // 정적인 틀만 HTML로 만든다. 사용자 입력과 서버의 값은 DOM의 textContent/value로만 넣는다.
    root.innerHTML = `
        <div class="tdv-bar">
            <button type="button" id="tdv-toggle" aria-expanded="false" aria-controls="tdv-form">
                분야·제외어 설정 <span id="tdv-total"></span>
            </button>
            <span id="tdv-summary" role="status"></span>
            <button type="button" id="tdv-preview" hidden>임시로 전체 보기</button>
        </div>
        <form id="tdv-form" hidden>
            <fieldset id="tdv-settings">
                <legend>내 동향에서 숨길 분야</legend>
                <p>‘시설관리·청소’를 선택하면 그 분야 전체가, 제외어에 ‘청소’를 넣으면 제목에 ‘청소’가 들어간 공고만 숨겨집니다.</p>
                <div id="tdv-fields"></div>
                <label for="tdv-words">제목 제외어</label>
                <p id="tdv-help">쉼표나 줄바꿈으로 구분합니다. 단어당 40자 이내, 최대 60개입니다.</p>
                <textarea id="tdv-words" rows="2" placeholder="청소, 폐기물" aria-describedby="tdv-help tdv-error"></textarea>
                <div id="tdv-suggestions" hidden>
                    <p>내 검색 제외어에서 가져오기 · 선택하면 입력란에 추가되고 다시 누르면 빠집니다.</p>
                    <div id="tdv-picks"></div>
                </div>
                <p id="tdv-error" role="alert"></p>
                <p>내 계정의 사업 동향에만 적용됩니다. 수집·검색·관심공고 목록은 그대로 유지됩니다.</p>
                <div class="tdv-actions">
                    <button type="button" id="tdv-clear">모두 해제</button>
                    <button type="button" id="tdv-cancel">취소</button>
                    <button type="submit" id="tdv-save">저장</button>
                </div>
            </fieldset>
        </form>`;
    root.hidden = true;
    const el = id => root.querySelector('#tdv-' + id);
    const form = el('form'), toggle = el('toggle'), preview = el('preview'), words = el('words');
    const fields = el('fields'), picks = el('picks'), error = el('error');
    const num = n => Number(n || 0).toLocaleString('ko-KR');
    const parseWords = () => [...new Set(words.value.split(/[,\r\n]+/).map(k => k.trim()).filter(Boolean))];
    let saved, dirty = false, saving = false;

    const trends = document.getElementById('trends');
    const topics = document.getElementById('td-topic-settings');
    topics.innerHTML = `
        <details id="tdv-topics" hidden>
            <summary></summary>
            <p>주제를 복원하면 내 순위와 함께 나온 표현에 다시 표시될 수 있습니다. 전체 공고 수는 그대로입니다.</p>
            <div id="tdv-restore"></div>
            <p class="tdv-topic-error" role="alert"></p>
        </details>
        <p id="tdv-topic-status" role="status"></p>`;
    const hiddenMenu = topics.querySelector('details');
    const topicStatus = topics.querySelector('#tdv-topic-status');

    function topicHeading(name) {
        const label = safeHtml(name);
        const restore = saved?.hidden_topics?.includes(name);
        const action = restore ? '복원' : '숨기기';
        return `<div class="tdv-topic-heading"><h2>${label}</h2>
            <button type="button" data-topic="${label}" data-hide="${!restore}"
                aria-label="${label} 주제 ${action}" ${saving ? 'disabled' : ''}>이 주제 ${action}</button>
            <p class="tdv-topic-error" role="alert"></p></div>`;
    }

    function renderTopics(names, showAll) {
        hiddenMenu.hidden = !names.length;
        if (!names.length) hiddenMenu.open = false;
        hiddenMenu.querySelector('summary').textContent = '숨긴 주제 ' + num(names.length) + '개' +
            (showAll ? ' · 임시로 전체 표시 중' : '');
        const list = hiddenMenu.querySelector('#tdv-restore');
        list.replaceChildren();
        for (const name of names) {
            const button = document.createElement('button');
            button.type = 'button';
            button.dataset.topic = name;
            button.dataset.hide = 'false';
            button.textContent = name + ' 복원';
            list.append(button);
        }
    }

    function setSaving(busy) {
        saving = el('settings').disabled = preview.disabled = busy;
        trends.querySelectorAll('[data-topic]').forEach(button => { button.disabled = busy; });
    }

    trends.addEventListener('click', async event => {
        const button = event.target.closest('button[data-topic]');
        if (!button || saving) return;
        const topic = button.dataset.topic, hidden = button.dataset.hide === 'true';
        const feedback = button.closest('details, .tdv-topic-heading').querySelector('.tdv-topic-error');
        trends.querySelectorAll('.tdv-topic-error').forEach(el => { el.textContent = ''; });
        topicStatus.textContent = '';
        setSaving(true);
        try {
            const response = await fetch('/api/trends/hidden-topics', {
                method: 'PUT', headers: {'Content-Type': 'application/json'},
                body: JSON.stringify({topic, hidden})
            });
            const result = await response.json();
            if (!response.ok || result.topic !== topic || result.hidden !== hidden) throw new Error();
        } catch {
            const message = '주제 설정을 저장하지 못했습니다. 다시 시도해 주세요.';
            (feedback.isConnected ? feedback : topicStatus).textContent = message;
            return;
        } finally {
            setSaving(false);
        }
        if (!hidden) topicStatus.textContent = `‘${topic}’ 주제를 복원했습니다.`;
        else if (window.trendVisibility.showAll) {
            topicStatus.textContent = `‘${topic}’ 숨김을 저장했습니다. ‘다시 숨기기’를 누르면 적용됩니다.`;
        } else topicStatus.textContent = `‘${topic}’ 주제를 숨겼습니다. 공고 수는 그대로입니다.`;
        window.dispatchEvent(new Event('trend-topic-change'));
    });

    function expand(open) {
        form.hidden = !open;
        toggle.setAttribute('aria-expanded', String(open));
    }

    function updatePicks() {
        const selected = new Set(parseWords());
        for (const pick of picks.children) pick.setAttribute('aria-pressed', String(selected.has(pick.value)));
    }

    function restore() {
        dirty = false;
        error.textContent = '';
        words.value = saved.keywords.join(', ');
        const chosen = new Set(saved.fields);
        fields.replaceChildren();
        for (const name of new Set([...saved.available_fields, ...chosen])) {
            const input = document.createElement('input');
            input.type = 'checkbox';
            input.value = name;
            input.checked = chosen.has(name);
            const label = document.createElement('label');
            label.append(input, document.createTextNode(name));
            fields.append(label);
        }
        picks.replaceChildren();
        for (const word of new Set(saved.suggested)) {
            const button = document.createElement('button');
            button.type = 'button';
            button.value = button.textContent = word;
            picks.append(button);
        }
        el('suggestions').hidden = !picks.childElementCount;
        updatePicks();
    }

    function render(report) {
        const v = report.visibility;
        root.hidden = !v;
        if (!v || saving) return;
        saved = v;
        window.trendVisibility.showAll = Boolean(v.show_all);
        const n = v.fields.length + v.keywords.length;
        el('total').textContent = n ? '(' + n + ')' : '';
        const names = v.hidden_topics || [];
        renderTopics(names, v.show_all);
        preview.hidden = !n && !names.length;
        preview.textContent = v.show_all ? '다시 숨기기' : '임시로 전체 보기';
        const counts = '이번 ' + num(v.hidden_count) + '건 · 직전 ' + num(v.previous_hidden_count) + '건';
        el('summary').textContent = n ? counts + (v.show_all ? ' 포함해 전체 표시 중' : ' 숨김') :
            names.length && v.show_all ? '숨긴 주제까지 표시 중' : '';
        // 기간을 바꿔도 입력 중인 제외어와 펼침 상태를 유지한다.
        if (!dirty) restore();
    }

    function refresh(showAll) {
        topicStatus.textContent = '';
        window.trendVisibility.showAll = showAll;
        window.dispatchEvent(new Event('trend-visibility-change'));
    }

    window.trendVisibility = {showAll: false, render, topicHeading};
    toggle.addEventListener('click', () => expand(form.hidden));
    preview.addEventListener('click', () => refresh(!window.trendVisibility.showAll));
    form.addEventListener('input', () => {
        dirty = true;
        error.textContent = '';
        updatePicks();
    });
    picks.addEventListener('click', event => {
        const pick = event.target.closest('button');
        if (!pick) return;
        const selected = new Set(parseWords());
        if (selected.has(pick.value)) selected.delete(pick.value);
        else selected.add(pick.value);
        words.value = [...selected].join(', ');
        words.dispatchEvent(new Event('input', {bubbles:true}));
    });
    el('clear').addEventListener('click', () => {
        for (const input of fields.querySelectorAll('input')) input.checked = false;
        words.value = '';
        words.dispatchEvent(new Event('input', {bubbles:true}));
    });
    el('cancel').addEventListener('click', () => {
        restore();
        expand(false);
        toggle.focus();
    });
    form.addEventListener('submit', async event => {
        event.preventDefault();
        if (saving) return;
        const keywords = parseWords();
        if (keywords.length > 60 || keywords.some(k => [...k].length > 40)) {
            error.textContent = '제외어는 60개까지, 한 단어는 40자까지 저장할 수 있습니다.';
            words.focus();
            return;
        }
        const selected = [...fields.querySelectorAll('input:checked')].map(input => input.value);
        setSaving(true);
        el('save').textContent = '저장 중…';
        error.textContent = '';
        try {
            const response = await fetch('/api/trends/preferences', {
                method: 'PUT', headers: {'Content-Type': 'application/json'},
                body: JSON.stringify({fields: selected, keywords})
            });
            const result = await response.json();
            if (!response.ok) {
                error.textContent = result.error || '설정을 저장하지 못했습니다.';
                return;
            }
            saved = {...saved, fields: result.fields, keywords: result.keywords};
            restore();
            el('summary').textContent = '설정을 저장했습니다. 동향을 다시 계산합니다.';
        } catch {
            error.textContent = '설정을 저장하지 못했습니다. 연결을 확인하고 다시 시도해 주세요.';
            return;
        } finally {
            setSaving(false);
            el('save').textContent = '저장';
        }
        expand(false);
        toggle.focus();
        refresh(false);
    });
})();
