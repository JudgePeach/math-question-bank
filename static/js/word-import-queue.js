/* Browser-owned Word queue. Refresh reconnects only after an explicit start. */
(() => {
    'use strict';
    let database, running = false, stopRequested = false, editing = false;
    let jobs = [];
    const labels = {pending: '等待处理', uploading: '正在上传', running: '正在拆题',
        saving: '正在入库', done: '完成', review: '部分题目待处理', failed: '拆题失败',
        unknown: '结果待核对'};
    const element = id => document.getElementById(id);
    const bridge = () => window.MathBankWordQueueImport;

    async function db() {
        if (database) return database;
        database = await new Promise((resolve, reject) => {
            const request = indexedDB.open('mathbank-word-queue-v1', 1);
            request.onupgradeneeded = () => request.result.createObjectStore('jobs', {keyPath: 'id'});
            request.onsuccess = () => resolve(request.result);
            request.onerror = () => reject(new Error('无法保存队列，请检查浏览器存储权限和剩余空间。'));
        });
        return database;
    }

    async function transaction(mode, operation) {
        const connection = await db();
        return new Promise((resolve, reject) => {
            const tx = connection.transaction('jobs', mode);
            const request = operation(tx.objectStore('jobs'));
            tx.oncomplete = () => resolve(request.result);
            tx.onabort = tx.onerror = () => reject(new Error('队列保存失败；处理已停止，请保留页面并检查浏览器空间。'));
        });
    }
    async function save(job) { await transaction('readwrite', store => store.put(job)); render(); }
    async function reload() {
        jobs = (await transaction('readonly', store => store.getAll())).sort((a, b) => a.created - b.created || a.id.localeCompare(b.id));
    }
    function notify(error) { showToast(error.message || String(error), 'warning'); }

    async function add(files) {
        let ownsEdit = false;
        try {
            const selected = Array.from(files);
            if (!selected.length) return;
            if (selected.some(file => !/\.docx$/i.test(file.name))) {
                throw new Error('多文件队列仅支持 Word .docx；其他格式请单份导入。');
            }
            if (running) throw new Error('请在当前队列暂停后追加文件。');
            if (editing) throw new Error('队列正在保存文件，请稍后追加。');
            editing = true;
            ownsEdit = true;
            await reload();
            if (jobs.length + selected.length > 100) throw new Error('队列最多保留 100 份试卷，请先移除已完成记录。');
            for (const file of selected) {
                const job = {id: crypto.randomUUID(), title: file.name.replace(/\.docx$/i, ''),
                    name: file.name, file, status: 'pending', created: Math.max(Date.now(), (jobs.at(-1)?.created || 0) + 1)};
                await save(job);
                jobs.push(job);
            }
            render();
            element('wordQueuePanel').open = true;
        } catch (error) { notify(error); }
        finally { if (ownsEdit) { editing = false; render(); } }
    }

    function render() {
        const list = element('wordQueueList');
        if (!list) return;
        element('parsedCardsContainer').inert = running || editing;
        list.replaceChildren();
        element('wordQueueStart').disabled = running || !jobs.some(job => ['pending', 'uploading', 'running', 'saving'].includes(job.status));
        element('wordQueuePause').disabled = !running || stopRequested;
        element('wordQueueSummary').textContent = `${jobs.length} 份试卷` + (running ? (stopRequested ? ' · 当前卷完成后暂停' : ' · 正在处理') : '');
        jobs.forEach(job => {
            const row = document.createElement('li');
            row.className = 'py-2 border-b border-slate-200 text-xs';
            const text = document.createElement('p');
            text.textContent = `${job.name} · ${!running && job.status === 'saving' ? '上次入库结果待核对' : labels[job.status] || job.status}`;
            row.append(text);
            if (job.message) {
                const note = document.createElement('p');
                note.className = 'text-slate-500 mt-1'; note.textContent = job.message; row.append(note);
            }
            function button(label, action) {
                const button = document.createElement('button');
                button.type = 'button'; button.className = 'glass-btn px-2 py-1 mt-1 mr-2';
                button.textContent = label; button.disabled = running || editing;
                button.onclick = async () => {
                    if (running || editing) return;
                    editing = true;
                    render();
                    try { await action(); }
                    catch (error) { notify(error); }
                    finally { editing = false; render(); }
                };
                row.append(button);
            }
            if (job.questions?.length) button('查看题目', async () => {
                const current = jobs.find(item => item.taskId && item.taskId === window.currentPdfTaskId);
                if (!bridge().ready(Boolean(current))) throw new Error('请先保存或重置当前导入题卡，再打开其他试卷。');
                if (current) { current.questions = bridge().snapshot(); await save(current); }
                bridge().show(job);
            });
            if (job.status === 'unknown' && !job.uncertainSave) button('重连原任务', async () => {
                job.status = job.taskId ? 'running' : 'uploading';
                await save(job);
            });
            button('移除记录', async () => {
                await transaction('readwrite', store => store.delete(job.id));
                jobs = jobs.filter(item => item.id !== job.id); render();
            });
            list.append(row);
        });
    }

    async function taskStatus(job) {
        const url = job.taskId ? `/api/tasks/${encodeURIComponent(job.taskId)}/status`
            : `/api/tasks/by-request/${encodeURIComponent(job.id)}/status`;
        return fetchDocumentImportJson(url);
    }

    async function runJob(job) {
        try {
            if (job.status === 'pending') {
                job.generateAnswers = element('importGenerateAnswers')?.checked === true;
                job.verify = element('docxVerifySuspicions')?.checked !== false;
                job.status = 'uploading';
                await save(job); // Persist intent before the first possible paid request.
                const form = new FormData();
                form.append('file', job.file, job.name);
                form.append('client_request_id', job.id);
                form.append('paper_title', job.title);
                form.append('generate_answers', String(job.generateAnswers));
                form.append('docx_verify_suspicions', String(job.verify));
                const result = await fetchDocumentImportJson('/api/upload/docx-task', {
                    method: 'POST', body: form,
                    headers: {'X-Local-Token': localStorage.getItem('local_token') || ''}
                }, MathBankTimeouts.UPLOAD_MS);
                if (result.status !== 'success' || !result.task_id) throw new Error(result.message || '未收到任务回执，请重连原任务。');
                job.taskId = result.task_id;
                job.status = 'running'; await save(job);
            }
            let task;
            while (true) {
                task = await taskStatus(job);
                if (task.task_id) job.taskId = task.task_id;
                if (['completed', 'error', 'cancelled', 'interrupted'].includes(task.status)) break;
                job.status = 'running'; job.message = String(task.log || '正在处理当前 Word 试卷');
                await save(job);
                await new Promise(resolve => setTimeout(resolve, 2000));
            }
            job.task = task;
            job.questions = task.data || [];
            if (task.status !== 'completed' || !job.questions.length) {
                job.status = 'failed'; job.message = task.error || '拆题未完成，原任务及已提取内容保留。';
                await save(job); return;
            }
            job.status = 'saving'; await save(job);
            job.questions = await bridge().save(job, async questions => {
                job.questions = questions; await save(job);
            });
            const saved = job.questions.filter(q => q.saved).length;
            job.status = saved === job.questions.length ? 'done' : 'review';
            job.message = `已入库 ${saved}/${job.questions.length} 题；疑似重复或校验未通过的题保留待处理。`;
            await save(job);
        } catch (error) {
            job.uncertainSave = job.status === 'saving';
            job.status = 'unknown';
            job.message = `${error.message || error}；不自动重新上传或重复入库。`;
            await save(job);
        }
    }

    async function start() {
        if (running) return;
        try {
            if (editing) throw new Error('队列正在保存文件，请稍后开始。');
            if (!navigator.locks) throw new Error('当前浏览器不支持安全队列调度，请使用新版浏览器。单份导入仍可使用。');
            await navigator.locks.request('mathbank-word-queue', {ifAvailable: true}, async lock => {
                if (!lock) throw new Error('另一个页面正在处理 Word 队列，请到原页面查看。');
                await reload();
                const current = jobs.find(job => job.taskId && job.taskId === window.currentPdfTaskId);
                if (!bridge().ready(Boolean(current))) throw new Error('请先完成或重置当前单份试卷导入，再启动队列。');
                if (current) { current.questions = bridge().snapshot(); await save(current); }
                // Never repeat a save whose receipt may have been lost at refresh.
                for (const job of jobs.filter(item => item.status === 'saving')) {
                    job.status = 'unknown'; job.message = '页面曾在入库期间离开，请先核对已入库题目；不会自动重复入库。';
                    job.uncertainSave = true;
                    await save(job);
                }
                running = true; stopRequested = false; render();
                try {
                    for (const job of jobs) {
                        if (stopRequested) break;
                        if (['pending', 'uploading', 'running'].includes(job.status)) await runJob(job);
                    }
                } finally { running = false; render(); }
            });
        } catch (error) { notify(error); }
    }

    window.MathBankWordQueue = {add, start, isRunning: () => running};
    function initialize() {
        element('wordQueueFiles').onchange = event => { add(event.target.files); event.target.value = ''; };
        element('wordQueueStart').onclick = start;
        element('wordQueuePause').onclick = () => { stopRequested = true; render(); };
        // Keep ordinary import controls from replacing cards owned by this queue.
        for (const type of ['click', 'keydown', 'input', 'change', 'drop', 'paste']) {
            document.addEventListener(type, event => {
                if ((running || editing) && event.target.closest?.('#importWorkspaceSection')
                        && !event.target.closest('#wordQueuePanel')) {
                    event.preventDefault(); event.stopImmediatePropagation();
                }
            }, true);
        }
        window.addEventListener('beforeunload', event => {
            if (running) { event.preventDefault(); event.returnValue = ''; }
        });
        reload().then(render).catch(notify);
    }
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', initialize, {once: true});
    else initialize();
})();
