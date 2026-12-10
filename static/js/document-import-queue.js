/* Based on Arlen-LT's Word queue in PR #28. Each document uses its normal import task. */
(() => {
    'use strict';

    const labels = {
        pending: '等待处理', uploading: '正在上传', running: '正在拆题',
        review: '待核对', partial: '缺页待补做', failed: '处理失败',
        unknown: '结果待核对', done: '已入库',
    };
    const strategies = [
        ['layout_aware', '智能图文提取'],
        ['native_preferred', '文字优先'],
        ['force_ocr', '全页识图'],
    ];
    const runnable = new Set(['pending', 'uploading', 'running']);
    const endpoint = {docx: '/api/upload/docx-task', pdf: '/api/upload/pdf-task'};
    const element = id => document.getElementById(id);
    const bridge = () => window.MathBankDocumentQueueImport;
    // Keep the existing Word store. PDF jobs and files live in this page.
    const pdfJobs = new Map();
    let database, jobs = [], running = false, editing = false, stopRequested = false;
    let leaseTimer = null, retaining = false;

    async function db() {
        if (database) return database;
        database = await new Promise((resolve, reject) => {
            const request = indexedDB.open('mathbank-word-queue-v1', 1);
            request.onupgradeneeded = () => request.result.createObjectStore('jobs', {keyPath: 'id'});
            request.onsuccess = () => resolve(request.result);
            request.onerror = () => reject(new Error('无法读取队列，请检查浏览器存储。'));
        });
        return database;
    }

    async function transaction(mode, action) {
        const connection = await db();
        return new Promise((resolve, reject) => {
            const tx = connection.transaction('jobs', mode);
            const request = action(tx.objectStore('jobs'));
            tx.oncomplete = () => resolve(request?.result);
            tx.onabort = tx.onerror = () => reject(new Error('队列保存失败，请检查浏览器存储空间。'));
        });
    }

    async function reload() {
        const stored = await transaction('readonly', store => store.getAll());
        jobs = [...stored.map(job => ({kind: 'docx', ...job})), ...pdfJobs.values()]
            .sort((a, b) => a.created - b.created || a.id.localeCompare(b.id));
    }

    async function save(job) {
        if (job.kind === 'pdf') pdfJobs.set(job.id, job);
        else await transaction('readwrite', store => {
            const request = store.get(job.id);
            request.onsuccess = () => { if (request.result) store.put(job); };
        });
        render();
    }

    function notify(error) {
        showToast(error.message || String(error), 'warning');
    }

    const lockQueue = action => navigator.locks.request('mathbank-word-queue', {ifAvailable: true}, async lock => {
        if (!lock) throw new Error('另一个页面正在处理队列，请到原页面查看。');
        await action();
    });

    async function edit(action) {
        if (running || editing) return;
        editing = true;
        render();
        try {
            if (navigator.locks) await lockQueue(action);
            else await action();
        } catch (error) {
            notify(error);
        } finally {
            editing = false;
            render();
        }
    }

    function add(files) {
        const selected = Array.from(files);
        if (!selected.length) return;
        return edit(async () => {
            if (selected.some(file => !/\.(docx|pdf)$/i.test(file.name))) {
                throw new Error('批量队列支持 Word（.docx）和 PDF。');
            }
            await reload();
            if (jobs.length + selected.length > 100) throw new Error('队列最多保留 100 份试卷，请移除已处理的记录。');
            let created = Math.max(Date.now(), (jobs[jobs.length - 1]?.created || 0) + 1);
            const additions = selected.map(file => {
                const kind = /\.pdf$/i.test(file.name) ? 'pdf' : 'docx';
                return {id: crypto.randomUUID(), name: file.name, kind, file,
                    title: file.name.replace(/\.(docx|pdf)$/i, ''), created: created++,
                    options: bridge().options(kind), status: 'pending'};
            });
            const word = additions.filter(job => job.kind === 'docx');
            if (word.length) await transaction('readwrite', store => word.forEach(job => store.put(job)));
            additions.filter(job => job.kind === 'pdf').forEach(job => pdfJobs.set(job.id, job));
            jobs.push(...additions);
            element('documentQueuePanel').open = true;
        });
    }

    function queueButton(row, text, action) {
        const button = document.createElement('button');
        button.type = 'button';
        button.className = 'glass-btn min-h-[44px] px-3 py-1.5';
        button.textContent = text;
        button.disabled = running || editing;
        button.onclick = () => edit(action);
        row.append(button);
    }

    function renderPdfOptions(row, job) {
        const fields = document.createElement('div');
        fields.className = 'flex flex-wrap gap-2 py-1';
        const strategy = document.createElement('select');
        strategy.className = 'glass-select min-h-[44px] max-w-full px-2 text-xs';
        strategy.setAttribute('aria-label', `${job.name} 解析策略`);
        strategies.forEach(([value, label]) => strategy.add(new Option(label, value)));
        strategy.value = job.options.pdf_strategy;
        strategy.disabled = running || editing;
        strategy.onchange = () => { job.options.pdf_strategy = strategy.value; };
        const range = document.createElement('input');
        range.className = 'glass-input min-h-[44px] w-28 px-2 text-xs';
        range.setAttribute('aria-label', `${job.name} 页码范围`);
        range.placeholder = '全部页';
        range.value = job.options.page_range || '';
        range.disabled = running || editing;
        range.oninput = () => { job.options.page_range = range.value.trim(); };
        fields.append(strategy, range);
        row.append(fields);
    }

    function render() {
        const list = element('documentQueueList');
        if (!list) return;
        const hasRunnableJobs = jobs.some(job => runnable.has(job.status) || job.status === 'saving');
        const needsRetention = jobs.some(job => job.taskId && ['review', 'partial'].includes(job.status));
        const panel = element('documentQueuePanel');
        let step = '';
        if (running) step = 'parsing';
        else if (hasRunnableJobs) step = 'configure';
        else if (needsRetention) step = 'review';
        if (panel.dataset.importStep !== step) panel.dataset.importStep = step;
        element('parsedCardsContainer').inert = running || editing;
        element('documentQueueStart').disabled = running || editing || !hasRunnableJobs;
        element('documentQueuePause').disabled = !running || stopRequested;
        element('documentQueueFiles').disabled = running || editing;
        element('documentQueueSummary').textContent = `${jobs.length} 份试卷`
            + (running ? (stopRequested ? ' · 当前卷完成后暂停' : ' · 正在处理') : '');
        const scroll = list.scrollTop;
        list.replaceChildren();
        jobs.forEach(job => {
            const row = document.createElement('li');
            row.className = 'space-y-1 border-b border-slate-200 py-2 dark:border-slate-700';
            const title = document.createElement('p');
            title.className = 'break-words';
            title.textContent = `${job.name} · ${labels[job.status] || '结果待核对'}`;
            row.append(title);
            if (job.message) {
                const note = document.createElement('p');
                note.className = 'break-words text-slate-500 dark:text-slate-300';
                note.textContent = job.message;
                row.append(note);
            }
            if (job.kind === 'pdf' && job.status === 'pending') renderPdfOptions(row, job);
            const actions = document.createElement('div');
            actions.className = 'flex flex-wrap gap-2';
            if (job.questions?.length || (job.task?.can_resume && job.kind === 'pdf')) {
                queueButton(actions, '查看题目', async () => {
                    const current = currentJob();
                    if (!bridge().ready(Boolean(current))) throw new Error('请先完成当前试卷校对、暂停或重置，再切换。');
                    await rememberCurrent();
                    await retain(job);
                    bridge().show(job);
                });
            }
            if (job.status === 'unknown' && !job.uncertainSave) queueButton(actions, '重连原任务', async () => {
                job.status = job.taskId ? 'running' : 'uploading';
                job.message = '继续队列时将读取原任务。';
                await save(job);
            });
            queueButton(actions, '移除记录', async () => {
                if (job.kind === 'pdf') pdfJobs.delete(job.id);
                else await transaction('readwrite', store => store.delete(job.id));
                jobs = jobs.filter(item => item !== job);
            });
            row.append(actions);
            list.append(row);
        });
        list.scrollTop = scroll;
        if (needsRetention && !leaseTimer) leaseTimer = setInterval(retainQueue, 600000);
        if (!needsRetention && leaseTimer) { clearInterval(leaseTimer); leaseTimer = null; }
    }

    function currentJob() {
        return jobs.find(job => job.taskId && job.taskId === window.currentPdfTaskId);
    }

    async function rememberCurrent() {
        const job = currentJob();
        if (!job) return;
        const view = bridge().snapshot();
        if (view) {
            job.questions = view.questions;
            job.title = view.title;
            job.task = {...job.task, ...view.task};
            if (['completed', 'partial', 'error', 'cancelled'].includes(job.task.status)) {
                describeResult(job);
            }
            await save(job);
        }
    }

    async function retain(job) {
        if (!job.taskId || !['review', 'partial'].includes(job.status)) return;
        try {
            await fetchDocumentImportJson(`/api/tasks/${encodeURIComponent(job.taskId)}/retain`, {method: 'POST'});
        } catch (error) {
            if (jobs.includes(job) && [404, 410].includes(error.httpStatus)) {
                job.message = '原任务资料已到期，留存题卡可查看，请核对配图。';
                job.task = {...job.task, source_available: false, can_resume: false, page_images: [], page_numbers: []};
                await save(job);
            }
        }
    }

    async function retainQueue() {
        if (retaining) return;
        retaining = true;
        try {
            for (const job of jobs) await retain(job);
        } catch (error) {
            notify(error);
        } finally {
            retaining = false;
        }
    }

    function taskStatus(job) {
        const url = job.taskId ? `/api/tasks/${encodeURIComponent(job.taskId)}/status`
            : `/api/tasks/by-request/${encodeURIComponent(job.id)}/status`;
        return fetchDocumentImportJson(url);
    }

    function describeResult(job) {
        const pending = job.questions.filter(question => !question.saved).length;
        const task = job.task;
        if (task.partial || task.status === 'partial' || (job.kind === 'pdf' && task.can_resume && task.status === 'error')) {
            job.status = 'partial';
            job.message = task.diagnostics?.pdf_partial_checkpoint?.failed_pages?.length
                ? `已保留 ${job.questions.length} 道题，${task.diagnostics.pdf_partial_checkpoint.failed_pages.length} 页待补做。`
                : '可打开试卷查看恢复选项。';
        } else if (task.status !== 'completed' || !job.questions.length) {
            job.status = 'failed';
            job.message = task.error || '没有取得完整题卡。';
        } else {
            job.status = pending ? 'review' : 'done';
            job.message = pending ? `${pending} 道题待核对入库。` : `${job.questions.length} 道题已入库。`;
        }
    }

    async function runJob(job) {
        try {
            if (job.status === 'pending') {
                job.status = 'uploading';
                await save(job);
                const form = new FormData();
                form.append('file', job.file, job.name);
                form.append('client_request_id', job.id);
                form.append('paper_title', job.title);
                for (const [key, value] of Object.entries(job.options || {})) {
                    if (value !== '') form.append(key, value);
                }
                const reply = await fetchDocumentImportJson(endpoint[job.kind], {
                    method: 'POST', body: form,
                }, MathBankTimeouts.UPLOAD_MS);
                if (reply.status !== 'success' || !reply.task_id) throw new Error('未收到完整的上传回执。');
                job.taskId = reply.task_id;
                job.status = 'running';
                await save(job);
            }
            while (true) {
                const task = await taskStatus(job);
                if (task.task_id) job.taskId = task.task_id;
                if (['completed', 'partial', 'error', 'cancelled', 'interrupted'].includes(task.status)) {
                    job.task = task;
                    job.questions = task.data || [];
                    describeResult(job);
                    await save(job);
                    return;
                }
                job.status = 'running';
                job.message = task.log || '正在拆题。';
                await save(job);
                await new Promise(resolve => setTimeout(resolve, 2000));
            }
        } catch (error) {
            job.status = !job.taskId && [400, 413, 422, 429].includes(error.httpStatus) ? 'failed' : 'unknown';
            job.message = error.message || '暂未取得任务状态。';
            await save(job);
        }
    }

    async function start() {
        if (running || editing) return;
        try {
            if (!navigator.locks) throw new Error('批量导入需要支持队列锁的浏览器。可继续单份导入。');
            await lockQueue(async () => {
                running = true;
                stopRequested = false;
                render();
                try {
                    await reload();
                    if (!bridge().ready(Boolean(currentJob()))) throw new Error('请先处理当前单份试卷的草稿或任务。');
                    await rememberCurrent();
                    for (const job of jobs.filter(item => item.status === 'saving')) {
                        job.status = 'unknown';
                        job.message = '上次入库的回执待核对。';
                        job.uncertainSave = true;
                        await save(job);
                    }
                    for (const job of jobs) {
                        if (stopRequested) break;
                        if (runnable.has(job.status)) await runJob(job);
                    }
                } finally {
                    running = false;
                    render();
                }
            });
        } catch (error) {
            notify(error);
        }
    }

    window.MathBankDocumentQueue = {
        add, start, active: () => running || editing,
        remember: () => rememberCurrent().catch(notify),
    };

    function initialize() {
        const files = element('documentQueueFiles');
        if (!files) return;
        files.onchange = event => { add(event.target.files); event.target.value = ''; };
        element('documentQueueStart').onclick = start;
        element('documentQueuePause').onclick = () => { stopRequested = true; render(); };
        for (const type of ['click', 'keydown', 'input', 'change', 'drop', 'paste']) {
            document.addEventListener(type, event => {
                if ((running || editing) && event.target.closest?.('#importWorkspaceSection')
                        && !event.target.closest('#documentQueuePanel')) {
                    event.preventDefault();
                    event.stopImmediatePropagation();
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
