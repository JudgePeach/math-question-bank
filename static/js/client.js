(() => {
    'use strict';
    const http = window.fetch.bind(window);
    const invoke = window.__mathbankDesktop && window.__TAURI__?.core?.invoke;
    if (!invoke) {
        window.MathBankClient = Object.freeze({ desktop: false, fetch: http });
        return;
    }
    function encode(bytes) {
        let value = '';
        for (let i = 0; i < bytes.length; i += 32768)
            value += String.fromCharCode(...bytes.subarray(i, i + 32768));
        return btoa(value);
    }
    async function request(input, init) {
        const req = new Request(input, init);
        const url = new URL(req.url);
        if (url.origin !== location.origin) {
            if (url.protocol === 'blob:' || url.protocol === 'data:') return http(req);
            throw new TypeError('桌面版只接受本地请求');
        }
        if (!/^\/(?:api\/|healthz$|static\/uploads\/)/.test(url.pathname)) return http(req);
        const { signal } = req;
        const aborted = () => new DOMException('请求已取消', 'AbortError');
        if (signal.aborted) throw aborted();
        const body = req.body ? encode(new Uint8Array(await req.arrayBuffer())) : "";
        if (signal.aborted) throw aborted();
        const payload = { method: req.method, path: url.pathname + url.search, body,
            headers: Object.fromEntries(req.headers.entries()) };
        let onAbort;
        try {
            const done = invoke('request', { payload });
            const reply = await Promise.race([done, new Promise((_, reject) => {
                onAbort = () => reject(aborted());
                signal.addEventListener('abort', onAbort, { once: true });
            })]);
            const data = [204, 205, 304].includes(reply.status) || req.method === 'HEAD'
                ? null : Uint8Array.from(atob(reply.body), c => c.charCodeAt(0));
            return new Response(data, { status: reply.status, headers: reply.headers });
        } finally {
            signal.removeEventListener('abort', onAbort);
        }
    }
    const style = document.createElement('style');
    style.textContent = window.__paperCss;
    document.head.appendChild(style);
    if (window.__qaEnabled === false) document.documentElement.classList.add('qa-disabled');
    const recoveryKey = 'mathbank_desktop_editor_recovery';
    let recoveryTimer;
    let recoveryWarning = false;
    function rememberEditor() {
        try {
            if (!window.isEditorModified?.()) {
                localStorage.removeItem(recoveryKey);
                return;
            }
            const draft = window.captureEditorDraft();
            draft.id = 'draft-recovered-' + Date.now();
            localStorage.setItem(recoveryKey, JSON.stringify(draft));
        } catch {
            if (!recoveryWarning) window.showToast?.('无法保留编辑恢复副本，请手动暂存草稿。', 'warning');
            recoveryWarning = true;
        }
    }
    function scheduleRecovery() {
        clearTimeout(recoveryTimer);
        recoveryTimer = setTimeout(rememberEditor, 350);
    }
    function recoverEditor() {
        try {
            const draft = JSON.parse(localStorage.getItem(recoveryKey) || 'null');
            if (!draft || !draft.isDraft || typeof draft.content !== 'string') return;
            const drafts = window.getLocalStorageDrafts();
            if (!drafts.some(item => item.id === draft.id)) {
                window.setLocalStorageDrafts([draft, ...drafts]);
            }
            localStorage.removeItem(recoveryKey);
            window.updateDraftCountBadge();
            window.showToast?.('已将上次未保存的编辑放入草稿箱。', 'info');
        } catch { window.showToast?.('恢复草稿失败，已保留原副本。', 'warning'); }
    }
    let closing = false;
    async function close(busy = false, explicit = false) {
        if (closing) return;
        closing = true;
        try {
            const changed = window.isEditorModified?.();
            let working = busy || window.MathBankDocumentQueue?.active();
            try {
                const response = await request('/api/desktop/busy');
                working = working || (await response.json()).busy;
            } catch { working = true; }
            if ((explicit || changed || working) && !window.confirm([
                changed ? '当前题目有未保存的修改。' : '',
                working ? '还有正在处理的任务，退出可能中断任务。' : '',
                '确定退出题库吗？'
            ].filter(Boolean).join('\n'))) return;
            clearTimeout(recoveryTimer);
            rememberEditor();
            await invoke('finish');
        } finally { closing = false; }
    }
    async function save(blob, name) {
        try {
            const body = encode(new Uint8Array(await blob.arrayBuffer()));
            const saved = await invoke('save_export', { name, body });
            if (saved) document.getElementById('desktopExports')?.removeAttribute('hidden');
            return saved;
        } catch (error) {
            window.showToast?.(String(error), 'error');
            return false;
        }
    }
    document.addEventListener('DOMContentLoaded', () => {
        recoverEditor();
        // A WebView anchor would navigate outside the embedded document.
        document.getElementById('libraryTransferDownload')?.addEventListener('click', async event => {
            event.preventDefault();
            const path = new URL(event.currentTarget.href).pathname;
            const match = /^\/api\/library-transfer\/tasks\/([0-9a-f-]{36})\/download$/i.exec(path);
            if (!match) return;
            try {
                if (window.__mathbankWriter === 'rust') {
                    if (await invoke('save_transfer', { id: match[1] }))
                        document.getElementById('desktopExports')?.removeAttribute('hidden');
                } else {
                    const reply = await request(path);
                    if (!reply.ok) throw Error('无法下载分享包');
                    await save(await reply.blob(), 'MathBank.zip');
                }
            } catch (error) { window.showToast?.(String(error), 'error'); }
        });
        for (const type of ['input', 'change', 'click']) document.addEventListener(type, scheduleRecovery, true);
        window.addEventListener('mathbank-question-mutated', scheduleRecovery);
        window.addEventListener('pagehide', rememberEditor);
        const shutdown = document.querySelector('[onclick*="confirmShutdown"]');
        if (!shutdown) return;
        const button = document.createElement('button');
        button.hidden = true;
        button.id = 'desktopExports';
        button.type = 'button';
        button.className = 'p-2 text-slate-500 hover:text-brand-600';
        button.dataset.tooltip = '打开导出目录';
        button.setAttribute('aria-label', '打开导出目录');
        button.innerHTML = '<i class="fa-solid fa-folder-open"></i>';
        button.onclick = () => invoke('open_exports').catch(e => window.showToast?.(String(e), 'error'));
        shutdown.before(button);
    });
    window.MathBankClient = Object.freeze({ desktop: true, fetch: request, close, save });
})();
