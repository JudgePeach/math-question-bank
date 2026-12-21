// Local MCP setup has its own explicit actions. It never submits the model settings form.
(() => {
    'use strict';
    const byId = id => document.getElementById(id);
    const panel = byId('settings-tab-assistant');
    if (!panel) return;
    const clients = Array.from(byId('assistantClients').querySelectorAll('[data-client]'));
    const state = byId('assistantState');
    const guide = byId('assistantGuide');
    const fields = byId('assistantFields');
    const configure = byId('assistantConfigure');
    const check = byId('assistantCheck');
    const remove = byId('assistantRemove');
    const feedback = byId('assistantFeedback');
    const manual = byId('assistantManual');
    let selected = clients[0];
    let generation = 0;
    let busy = false;

    function report(text, kind = '') {
        feedback.textContent = text;
        feedback.dataset.kind = kind;
    }

    function showField(label, value, id) {
        const row = document.createElement('div');
        const name = document.createElement('span');
        name.textContent = label;
        const code = document.createElement('code');
        code.id = id;
        code.textContent = value;
        const button = document.createElement('button');
        button.type = 'button';
        button.dataset.copy = id;
        button.textContent = '复制';
        button.setAttribute('aria-label', '复制' + label);
        row.append(name, code, button);
        fields.append(row);
    }

    function render(data, action) {
        renderExamples(data.examples);
        const client = selected.dataset.client;
        const configured = data.state === 'configured';
        const doubao = client === 'doubao';
        const manualOnly = client === 'other';
        const blocked = ['conflict', 'blocked'].includes(data.state);
        const label = {available: '未配置', configured: '已配置', blocked: '需手动配置',
            conflict: '同名配置', manual: '手动接入'};
        state.textContent = label[data.state];
        state.dataset.state = data.state;
        configure.hidden = data.state !== 'available';
        remove.hidden = !configured;
        fields.replaceChildren();
        fields.hidden = !doubao;
        manual.hidden = doubao;
        if (doubao) {
            guide.textContent = '在豆包工作选择「本地电脑」，进入「插件」→「添加」→「新建自定义连接器」。选择 STDIO，分别添加两个参数，环境变量留空，在豆包内保存。下方路径按本机题库位置生成，移动目录后请重新复制。路径可能含用户名，请勿公开分享。';
            showField('服务器名称', 'mathbank', 'assistantServerName');
            showField('命令', data.server.command, 'assistantCommand');
            data.server.args.forEach((arg, i) => showField('参数 ' + (i + 1), arg, 'assistantArg' + i));
        } else {
            byId('assistantCode').textContent = data.manual;
            byId('assistantTarget').textContent = (data.target ? '默认文件 ' + data.target + '。' : '') +
                '请合并 mathbank 条目，保留已有设置。配置含本机路径，请勿公开分享。';
            if (action === 'status') manual.open = blocked || manualOnly;
            if (manualOnly) {
                guide.textContent = '适用于支持本机 STDIO 的助手。在助手的 MCP 设置中导入下方 JSON，保存后重新打开助手。在助手中删除 mathbank 即可移除配置。';
            } else if (blocked) {
                guide.textContent = data.warning || '已有不同的 mathbank 配置，未改动原文件。请核对是否连接了另一份题库，或在助手中手动合并。';
            } else if (configured) {
                const tips = {
                    workbuddy: '在「连接器」中确认 mathbank 已启用，首次使用可能需要授权。',
                    antigravity: '在 MCP Servers 中确认 mathbank 已启用。命令行可输入 /mcp 检查。',
                };
                guide.textContent = '重新打开 ' + selected.textContent + '，新建对话试用。' +
                    (tips[client] || '如助手提示授权，请核对服务名称为 mathbank。');
            } else {
                guide.textContent = '请先退出 ' + selected.textContent + '。一键配置会检测服务，并将 mathbank 添加到当前用户的 ' +
                    data.target + '，所有项目可用。其他配置会保留，可在这里移除。';
            }
        }
        if (action === 'remove') {
            report('配置已移除。请重新启动助手，让已打开的连接退出。', 'ok');
        } else if (data.probe) {
            const next = {
                available: '请点击「一键配置」后再启动助手。',
                configured: '请在助手内提问，确认接入效果。',
                manual: '请在助手内保存连接并提问验证。',
            };
            report('本机检测通过，' + data.probe.tools + ' 个工具、' + data.probe.prompts + ' 个提问模板可用。' +
                (action === 'configure' ? '已保存配置。' : next[data.state] || '请手动核对助手配置。'), 'ok');
        } else {
            report('');
        }
    }

    async function request(action) {
        if (busy) return;
        const current = ++generation;
        const client = selected.dataset.client;
        const changing = action === 'configure' || action === 'remove';
        busy = action !== 'status';
        panel.setAttribute('aria-busy', 'true');
        clients.forEach(btn => { btn.disabled = busy; });
        [configure, remove, check].forEach(btn => { btn.disabled = true; });
        if (action === 'status') {
            configure.hidden = remove.hidden = fields.hidden = manual.hidden = true;
            state.textContent = '正在检查';
            state.dataset.state = '';
            guide.textContent = '';
            report('');
        } else {
            report(action === 'remove' ? '正在移除配置…' : '正在启动本机 MCP 并检查题库读取权限…');
        }
        const controller = new AbortController();
        const timeout = setTimeout(() => controller.abort(), window.MathBankTimeouts.QUERY_MS);
        try {
            const response = await fetch('/api/settings/assistant', {
                method: 'POST', headers: {'Content-Type': 'application/json'},
                body: JSON.stringify({client, action}), signal: controller.signal,
            });
            const data = await response.json();
            if (generation !== current) return;
            if (!response.ok) {
                if (action === 'status' || changing) {
                    state.textContent = '待检查';
                    state.dataset.state = '';
                    configure.hidden = remove.hidden = true;
                }
                report(typeof data.detail === 'string' ? data.detail : '请求未完成，请重新打开题库后重试。', 'error');
                return;
            }
            render(data, action);
        } catch (_) {
            if (generation !== current) return;
            state.textContent = '待检查';
            state.dataset.state = '';
            configure.hidden = remove.hidden = true;
            report(changing ? '尚未收到操作结果，请检测本机服务，确认配置状态。' :
                '未能连接本机服务。请确认题库正在运行，再重新检测。', 'error');
        } finally {
            clearTimeout(timeout);
            if (generation === current) {
                busy = false;
                panel.setAttribute('aria-busy', 'false');
                [...clients, configure, remove, check].forEach(btn => { btn.disabled = false; });
                if (changing && !panel.classList.contains('hidden') && byId('settingsModal').getAttribute('aria-hidden') === 'false') {
                    check.focus({preventScroll: true});
                }
            }
        }
    }

    async function copy(button) {
        const target = byId(button.dataset.copy);
        const text = target.textContent;
        let copied = false;
        try {
            await navigator.clipboard.writeText(text);
            copied = true;
        } catch (_) {
            const selection = window.getSelection();
            const range = document.createRange();
            range.selectNodeContents(target);
            selection.removeAllRanges();
            selection.addRange(range);
            try { copied = document.execCommand('copy'); } catch (_) { /* leave text selected */ }
            if (copied) selection.removeAllRanges();
        }
        if (!copied) {
            report('内容已选中，请手动复制。');
            return;
        }
        const original = button.textContent;
        button.textContent = '已复制';
        button.disabled = true;
        setTimeout(() => { button.textContent = original; button.disabled = false; }, 1400);
    }

    function renderExamples(examples) {
        const box = byId('assistantExamples');
        const select = byId('assistantExampleKind');
        if (!Array.isArray(examples) || !examples.length) { box.hidden = true; return; }
        const previous = select.value;
        select.replaceChildren(...examples.map(row => new Option(row.title, row.name)));
        if (examples.some(row => row.name === previous)) select.value = previous;
        select.onchange = () => { byId('assistantExample').textContent = examples[select.selectedIndex].text; };
        select.onchange();
        box.hidden = false;
    }

    clients.forEach(button => button.addEventListener('click', () => {
        if (busy) return;
        selected = button;
        clients.forEach(btn => btn.setAttribute('aria-pressed', String(btn === selected)));
        byId('assistantName').textContent = selected.textContent;
        request('status');
    }));
    configure.addEventListener('click', () => request('configure'));
    check.addEventListener('click', () => request('check'));
    remove.addEventListener('click', () => {
        if (confirm('从 ' + selected.textContent + ' 移除本题库的 mathbank 配置？题库数据将保留。')) request('remove');
    });
    panel.addEventListener('click', event => {
        const button = event.target.closest('button[data-copy]');
        if (button) copy(button);
    });
    window.MathBankAssistant = {open() {
        if (window.self !== window.top) {
            check.disabled = true;
            report('请直接打开题库页面，再设置 AI 助手接入。', 'error');
            return;
        }
        request('status');
    }};
})();
