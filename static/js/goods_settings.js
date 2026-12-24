(() => {
    const status = document.getElementById('goods-status');
    const panels = [...document.querySelectorAll('[data-goods-list]')];
    const api = '/api/settings/goods';
    let timer, controller, pending;
    let saving = false;

    async function request(path, change, signal) {
        const options = change ? {method: 'POST', headers: {'Content-Type': 'application/json'},
            body: JSON.stringify(change), signal} : {};
        const response = await fetch(path, options);
        const data = await response.json();
        if (!response.ok) throw new Error(data.error || '목록을 확인할 수 없습니다.');
        return data;
    }

    function clear(except) {
        clearTimeout(timer);
        controller?.abort();
        pending = null;
        for (const panel of panels) {
            panel.querySelector('[data-preview]').hidden = true;
            panel.querySelector('[data-save]').hidden = true;
            panel.querySelector('[type=submit]').disabled = true;
            if (panel !== except) panel.querySelector('input').value = '';
        }
    }

    function preview(panel, action, word = '') {
        if (saving) return;
        clear(action === 'add' ? panel : null);
        status.textContent = '';
        if (action === 'add' && !word) return;
        const change = {list: panel.dataset.goodsList, action, word};
        controller = new AbortController();
        const signal = controller.signal;
        const result = panel.querySelector('[data-result]');
        const examples = panel.querySelector('[data-examples]');
        panel.querySelector('[data-preview]').hidden = false;
        examples.replaceChildren();
        result.textContent = '대상 공고를 확인하고 있습니다.';
        timer = setTimeout(async () => {
            try {
                const data = await request(api + '/preview', change, signal);
                if (signal.aborted) return;
                const name = action === 'reset' ? '기본값으로 복원하면' :
                    action === 'remove' ? '‘' + word + '’을(를) 삭제하면' : '이 낱말로 지금';
                const restore = data.restored || (!data.hidden && (action === 'add') === (change.list === 'exceptions'));
                const counts = data.hidden && data.restored
                    ? data.hidden + '건이 빠지고 ' + data.restored + '건이 다시 보입니다.'
                    : data.count.toLocaleString('ko-KR') + (restore ? '건이 다시 보입니다.' : '건이 빠집니다.');
                result.textContent = name + ' ' + counts;
                for (const title of data.examples) {
                    const line = document.createElement('li');
                    line.className = 'py-2 break-words';
                    line.textContent = title;
                    examples.append(line);
                }
                pending = {panel, change};
                if (action === 'add') panel.querySelector('[type=submit]').disabled = false;
                else {
                    const save = panel.querySelector('[data-save]');
                    save.textContent = action === 'remove' ? '삭제 저장' : '기본값으로 저장';
                    save.hidden = false;
                }
            } catch (error) {
                if (!signal.aborted) result.textContent = error.message;
            }
        }, action === 'add' ? 350 : 0);
    }

    function render(data) {
        for (const panel of panels) {
            const words = data[panel.dataset.goodsList];
            panel.querySelector('[data-size]').textContent = words.length;
            const list = panel.querySelector('[data-words]');
            list.replaceChildren();
            for (const word of words) {
                const button = document.createElement('button');
                button.type = 'button';
                button.className = 'text-sm rounded border px-3 py-2 bg-white hover:bg-blue-50 break-all';
                button.textContent = word + ' ×';
                button.setAttribute('aria-label', word + ' 삭제 미리보기');
                button.onclick = () => preview(panel, 'remove', word);
                list.append(button);
            }
            panel.querySelector('input').disabled = false;
        }
    }

    async function save(panel) {
        if (saving || pending?.panel !== panel) return;
        saving = true;
        const change = pending.change;
        panels.forEach(item => { item.inert = true; });
        status.textContent = '저장 중입니다.';
        try {
            const data = await request(api, change);
            clear();
            render(data);
            status.textContent = '저장했습니다. 다음 조회부터 적용됩니다.';
        } catch (error) {
            status.textContent = error.message;
        } finally {
            panels.forEach(item => { item.inert = false; });
            saving = false;
        }
    }

    for (const panel of panels) {
        const input = panel.querySelector('input');
        input.oninput = () => preview(panel, 'add', input.value.trim());
        panel.querySelector('form').onsubmit = event => {
            event.preventDefault();
            if (pending?.change.action === 'add') save(panel);
        };
        panel.querySelector('[data-reset]').onclick = () => preview(panel, 'reset');
        panel.querySelector('[data-cancel]').onclick = () => clear();
        panel.querySelector('[data-save]').onclick = () => save(panel);
    }
    request(api).then(data => {
        render(data);
        status.textContent = '';
    }).catch(error => { status.textContent = error.message; });
})();
