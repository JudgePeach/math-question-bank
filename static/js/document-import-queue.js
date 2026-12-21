/* Based on Arlen-LT's Word queue in PR #28. Each document uses its normal import task. */
(() => {
    'use strict';

    const labels = {
        pending: '等待处理', uploading: '正在上传', running: '正在拆题', retry: '待重试',
        review: '待核对', partial: '缺页待补做', failed: '处理失败',
        unknown: '结果待核对', done: '已入库',
    };
    const strategies = [
        ['layout_aware', '智能图文提取'],
        ['native_preferred', '文字优先'],
        ['force_ocr', '全页识图'],
    ];
    const runnable = new Set(['pending', 'uploading', 'running', 'retry']);
    const endpoint = {docx: '/api/upload/docx-task', pdf: '/api/upload/pdf-task',
        tex: '/api/upload/text-task', markdown: '/api/upload/text-task'};
    const extensions = {docx: 'docx', pdf: 'pdf', md: 'markdown', tex: 'tex', zip: 'tex'};
    const maxWorkers = window.MathBankLimits?.document_workers || 1;
    const workerCount = () => Math.min(maxWorkers, Math.max(1, Number(element('documentQueueConcurrency').value) || 1));
    const delay = ms => new Promise(resolve => setTimeout(resolve, ms));
    const inFlight = new Set();
    const element = id => document.getElementById(id);
    const bridge = () => window.MathBankDocumentQueueImport;
    // Reuse the existing store for recoverable jobs. PDF stays page-local.
    const pdfJobs = new Map();
    let database, jobs = [], running = false, editing = false, stopRequested = false;
    let leaseTimer = null, retaining = false, reviewTimer = null;
    let availableAfter = 0, wakeScheduler = null;
    const rows = new Map();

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
        render(job);
    }

    function notify(error) {
        showToast(error.message || String(error), 'warning');
    }

    const lockQueue = action => navigator.locks.request('mathbank-word-queue', {ifAvailable: true}, async lock => {
        if (!lock) throw new Error('另一个页面正在处理队列，请到原页面查看。');
        await action();
    });

    async function edit(action, review = false) {
        if ((running && !review) || editing) return;
        editing = true;
        render();
        try {
            // A running queue already holds the tab lock. Opening a completed
            // paper never consumes a worker slot or touches a running job.
            if (navigator.locks && !running) await lockQueue(action);
            else await action();
        } catch (error) {
            notify(error);
        } finally {
            editing = false;
            render();
        }
    }

    function add(files, folder = false) {
        const selected = Array.from(files);
        if (!selected.length) return;
        return edit(async () => {
            let papers;
            if (folder) {
                const name = selected[0].webkitRelativePath?.split('/')[0];
                if (!name || selected.some(file => !file.webkitRelativePath.startsWith(name + '/'))) {
                    throw new Error('请一次选择一个完整的 LaTeX 工程文件夹，或使用 ZIP。');
                }
                const parts = selected.filter(file => /\.(tex|png|jpe?g|webp|gif)$/i.test(file.name)
                    && !file.webkitRelativePath.split('/').slice(1).some(piece => piece.startsWith('.') || piece === '__MACOSX'));
                const sources = parts.filter(file => /\.tex$/i.test(file.name));
                if (!sources.length) throw new Error('选择的文件夹中没有 .tex 文件。');
                if (parts.length > 512) throw new Error('每个工程最多 512 个源码和配图文件，请只选择本卷所需目录。');
                // Keep relative paths independent of File serialization in IndexedDB.
                papers = [{name, title: name, kind: 'tex', parts: parts.map(file => ({
                    file, path: file.webkitRelativePath.slice(name.length + 1),
                })), message: `工程文件夹 · ${sources.length} 个源码文件，${parts.length - sources.length} 张配图`}];
            } else {
                papers = selected.map(file => {
                    const match = /\.(docx|pdf|md|tex|zip)$/i.exec(file.name);
                    if (!match) throw new Error('请选择 Word、PDF、LaTeX、Markdown 或 LaTeX 工程 ZIP。');
                    const ext = match[1].toLowerCase();
                    return {name: file.name, kind: extensions[ext], file, title: file.name.slice(0, match.index),
                        project: ext === 'zip', message: ext === 'zip' ? 'LaTeX 工程 ZIP' : ''};
                });
            }
            await reload();
            if (jobs.length + papers.length > 100) throw new Error('队列最多保留 100 份试卷，请移除已处理的记录。');
            let created = Math.max(Date.now(), (jobs[jobs.length - 1]?.created || 0) + 1);
            const additions = papers.map(paper => ({...paper, id: crypto.randomUUID(),
                created: created++, options: bridge().options(paper.kind), status: 'pending'}));
            const durable = additions.filter(job => job.kind !== 'pdf');
            if (durable.length) await transaction('readwrite', store => durable.forEach(job => store.put(job)));
            additions.filter(job => job.kind === 'pdf').forEach(job => pdfJobs.set(job.id, job));
            jobs.push(...additions);
            element('documentQueuePanel').open = true;
        });
    }

    function queueButton(row, text, action, review = false) {
        const button = document.createElement('button');
        button.type = 'button';
        button.className = 'glass-btn';
        button.textContent = text;
        button.disabled = (running && !review) || editing;
        button.onclick = () => edit(action, review);
        row.append(button);
    }

    function addImages(row, job) {
        const images = document.createElement('input');
        images.type = 'file';
        images.accept = '.png,.jpg,.jpeg,.gif,.webp';
        images.multiple = true;
        images.hidden = true;
        images.onchange = () => {
            const selected = Array.from(images.files);
            if (!selected.length) return;
            edit(async () => {
                if (selected.length > 20 || selected.some(file => !/\.(png|jpe?g|webp|gif)$/i.test(file.name))) {
                    throw new Error('每卷可添加最多 20 张 PNG、JPEG、GIF 或 WebP 图片。');
                }
                job.images = selected;
                await save(job);
            });
        };
        row.append(images);
        const button = document.createElement('button');
        button.type = 'button';
        button.className = 'glass-btn';
        button.textContent = job.images?.length ? `更换配图（${job.images.length}）` : '添加配图';
        button.disabled = running || editing;
        button.onclick = () => images.click();
        row.append(button);
        if (job.images?.length) queueButton(row, '清空配图', async () => { job.images = []; await save(job); });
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

    function renderRow(row, job) {
        row.replaceChildren();
        row.dataset.status = job.status;
        if (job.taskId && job.taskId === window.currentPdfTaskId) row.setAttribute('aria-current', 'true');
        else row.removeAttribute('aria-current');
        const title = document.createElement('p');
        title.textContent = `${job.name} · ${labels[job.status] || '结果待核对'}`;
        row.append(title);
        if (job.message) {
            const note = document.createElement('p');
            note.className = 'document-queue-help';
            note.textContent = job.message;
            row.append(note);
        }
        const diagnostics = job.task?.diagnostics;
        const project = diagnostics?.tex_project;
        const warnings = (job.kind === 'tex' || job.kind === 'markdown') ? diagnostics?.warnings : null;
        if (project || warnings?.length) {
            const details = document.createElement('details');
            const summary = document.createElement('summary');
            summary.textContent = [project && `${project.entry} · 引用了 ${project.files.length} 个源码文件`,
                warnings?.length && `${warnings.length} 项核对提示`].filter(Boolean).join(' · ');
            details.append(summary);
            for (const text of [project?.files.join('、'), ...(warnings || [])].filter(Boolean)) {
                const p = document.createElement('p');
                p.textContent = text;
                details.append(p);
            }
            row.append(details);
        }
        if (job.kind === 'pdf' && job.status === 'pending') renderPdfOptions(row, job);
        const actions = document.createElement('div');
        actions.className = 'document-queue-tools';
        if (job.status === 'pending' && !job.parts && !job.project && ['tex', 'markdown'].includes(job.kind)) {
            addImages(actions, job);
        }
        if (job.questions?.length || (job.task?.can_resume && job.kind === 'pdf')) {
            queueButton(actions, '查看题目', async () => {
                if (!bridge().ready(Boolean(currentJob()))) throw new Error('请收起批量导入，先处理当前试卷的输入、校对或保存任务。');
                await rememberCurrent();
                await retain(job);
                bridge().show(job);
            }, true);
        }
        if (job.status === 'unknown' && !job.uncertainSave) queueButton(actions, '重连原任务', async () => {
            job.status = job.taskId ? 'running' : 'uploading';
            job.message = '继续队列时将读取原任务。';
            await save(job);
        });
        if (job.status === 'failed' && job.task?.can_resume && ['tex', 'markdown'].includes(job.kind)) {
            queueButton(actions, '重试拆题', async () => {
                if (!confirm('将使用原文件重试此卷，可能再次调用拆题模型。继续吗？')) return;
                job.status = 'retry';
                job.message = '点击「开始 / 继续队列」后重试。';
                await save(job);
            });
        }
        queueButton(actions, '移除记录', async () => {
            if (job.kind === 'pdf') pdfJobs.delete(job.id);
            else await transaction('readwrite', store => store.delete(job.id));
            jobs = jobs.filter(item => item !== job);
        });
        row.append(actions);
    }

    function render(changedJob) {
        const list = element('documentQueueList');
        if (!list) return;
        const waiting = jobs.filter(job => runnable.has(job.status) || job.status === 'saving').length;
        const needsRetention = jobs.some(job => job.taskId && ['review', 'partial'].includes(job.status));
        const panel = element('documentQueuePanel');
        const step = running ? 'parsing' : waiting ? 'configure' : needsRetention ? 'review' : '';
        if (panel.dataset.importStep !== step) panel.dataset.importStep = step;
        element('parsedCardsContainer').inert = editing;
        element('documentQueueStart').disabled = running || editing || !waiting;
        element('documentQueuePause').disabled = !running || stopRequested;
        for (const id of ['Files', 'Add', 'AddFolder', 'Folder']) {
            element('documentQueue' + id).disabled = running || editing;
        }
        element('documentQueueConcurrency').disabled = editing || (running && stopRequested);
        const failed = jobs.filter(job => ['failed', 'unknown'].includes(job.status)).length;
        const complete = jobs.length - waiting;
        element('documentQueueSummary').textContent = jobs.length
            ? `已处理 ${complete} / ${jobs.length} 份`
                + (failed ? ` · ${failed} 份异常` : '')
                + (running ? ` · 同时处理 ${inFlight.size} 份` : '')
                + (running && stopRequested ? ' · 在途试卷完成后暂停' : '')
            : '0 份试卷';
        if (panel.open) {
            const pendingReview = jobs.filter(job => ['review', 'partial'].includes(job.status)).length;
            element('importPlaceholderTitle').textContent = pendingReview ? `${pendingReview} 份试卷待核对`
                : running ? '正在批量拆题' : failed ? '有试卷需要处理' : waiting ? '等待开始队列' : '添加试卷';
            element('importPlaceholderText').textContent = pendingReview
                ? '点击「查看题目」校对已完成的试卷。其他试卷可以继续拆题，核对后再手动入库。'
                : running ? '可随时调整同时处理的份数。暂停派发后，已提交的试卷会继续处理。'
                : failed ? '请查看各卷提示。回执不明时请重连原任务，避免重复拆题。'
                : waiting ? '确认配图、PDF 页码和同时处理的份数，再点击「开始 / 继续队列」。'
                : '选择多份试卷或一个 LaTeX 工程。收起「批量导入」即可返回单份解析。';
        }
        const progress = element('documentQueueProgress');
        progress.hidden = !jobs.length;
        progress.max = jobs.length || 1;
        progress.value = complete;
        // Polling updates only its own row. Keep the other rows' scroll,
        // expanded diagnostics and controls intact when jobs finish out of order.
        if (changedJob && rows.has(changedJob.id)) {
            renderRow(rows.get(changedJob.id), changedJob);
        } else {
            const scroll = list.scrollTop;
            const fragment = document.createDocumentFragment();
            rows.clear();
            jobs.forEach(job => {
                const row = document.createElement('li');
                rows.set(job.id, row);
                renderRow(row, job);
                fragment.append(row);
            });
            list.replaceChildren(fragment);
            list.scrollTop = scroll;
        }
        if (needsRetention && !leaseTimer) leaseTimer = setInterval(retainQueue, 600000);
        if (!needsRetention && leaseTimer) { clearInterval(leaseTimer); leaseTimer = null; }
    }

    function currentJob() {
        return jobs.find(job => job.taskId && job.taskId === window.currentPdfTaskId);
    }

    async function rememberCurrent() {
        clearTimeout(reviewTimer);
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

    function uploadForm(job) {
        const form = new FormData();
        if (job.file) form.append('file', job.file, job.name);
        for (const part of job.parts || []) form.append('files', part.file, part.path);
        for (const image of job.images || []) form.append('files', image, image.name);
        form.append('client_request_id', job.id);
        form.append('paper_title', job.title);
        for (const [key, value] of Object.entries(job.options || {})) {
            if (value !== '') form.append(key, value);
        }
        return form;
    }

    async function submit(job) {
        const original = job.status;
        const retry = original === 'retry';
        const url = retry ? `/api/tasks/${encodeURIComponent(job.taskId)}/resume` : endpoint[job.kind];
        for (let attempt = 0; ; attempt++) {
            // Persist an ambiguous state BEFORE the POST. Even after a crash
            // we will only poll by UUID, unless capacity was explicitly refused.
            job.status = 'uploading';
            job.message = '';
            await save(job);
            try {
                const reply = await fetchDocumentImportJson(url, {
                    method: 'POST', body: retry ? undefined : uploadForm(job),
                }, MathBankTimeouts.UPLOAD_MS);
                if (reply.status !== 'success' || !reply.task_id) throw new Error('未收到完整的上传回执。');
                job.taskId = reply.task_id;
                job.status = 'running';
                await save(job);
                return true;
            } catch (error) {
                if (error.httpStatus !== 429) throw error;
                job.status = original;
                job.message = '后台名额已满，等待空位。';
                if (attempt >= 2) {
                    stopRequested = true;
                    job.message = '后台仍繁忙，稍后可继续队列。';
                }
                await save(job);
                availableAfter = Math.max(availableAfter, Date.now() + 1000 * 2 ** attempt);
                if (!await waitForCapacity()) return false;
            }
        }
    }

    async function waitForCapacity() {
        while (!stopRequested && availableAfter > Date.now()) {
            await delay(Math.min(400, availableAfter - Date.now()));
        }
        return !stopRequested;
    }

    async function runJob(job) {
        try {
            if (['pending', 'retry'].includes(job.status) && !await submit(job)) return;
            let failures = 0;
            while (true) {
                let task;
                try {
                    task = await taskStatus(job);
                    if (!task.status || (job.taskId && task.task_id && job.taskId !== task.task_id)) {
                        throw new Error('任务状态回执不完整。');
                    }
                    failures = 0;
                } catch (error) {
                    if ((error.httpStatus && error.httpStatus < 500 && error.httpStatus !== 429)
                            || stopRequested) throw error;
                    job.message = '连接中断，正在重连原任务。暂停派发可稍后再查。';
                    render(job);
                    await delay(Math.min(1000 * 2 ** failures++, 10000));
                    continue;
                }
                if (task.task_id) job.taskId = task.task_id;
                if (['completed', 'partial', 'error', 'cancelled', 'interrupted'].includes(task.status)) {
                    job.task = task;
                    job.questions = task.data || [];
                    if (task.paper_title) job.title = task.paper_title;
                    describeResult(job);
                    // The server owns the original now. Do not persist a second
                    // copy of a whole project for every subsequent card edit.
                    delete job.file;
                    delete job.parts;
                    delete job.images;
                    await save(job);
                    return;
                }
                job.status = 'running';
                job.message = task.log || '正在拆题。';
                render(job);
                await delay(2000);
            }
        } catch (error) {
            job.status = !job.taskId && [400, 413, 422].includes(error.httpStatus) ? 'failed' : 'unknown';
            job.message = error.message || '暂未取得任务状态。';
            await save(job);
        }
    }

    async function processQueue() {
        // Reconnect prior uploads first. The shared cursor is claimed before
        // each await, so completion order cannot reorder or double-submit jobs.
        const work = jobs.filter(job => runnable.has(job.status));
        const newRequest = job => Number(['pending', 'retry'].includes(job.status));
        work.sort((a, b) => newRequest(a) - newRequest(b));
        let next = 0;
        // Raising the selection wakes the dispatcher immediately. Lowering it
        // drains existing work without cancelling a model call already sent.
        const active = new Set();
        const launch = async job => {
            inFlight.add(job.id);
            try {
                render(job);
                await runJob(job);
            } catch (error) {
                stopRequested = true;
                notify(error);
            } finally {
                inFlight.delete(job.id);
                render(job);
            }
        };
        try {
            while (!stopRequested && next < work.length) {
                if (!await waitForCapacity() || stopRequested) break;
                while (!stopRequested && next < work.length && active.size < workerCount()) {
                    const slot = launch(work[next++]).finally(() => {
                        active.delete(slot);
                        wakeScheduler?.();
                    });
                    active.add(slot);
                }
                if (active.size && next < work.length) {
                    await new Promise(resolve => { wakeScheduler = resolve; });
                }
            }
        } finally {
            wakeScheduler = null;
            await Promise.allSettled(active);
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
                    if (!bridge().ready(Boolean(currentJob()))) throw new Error('请收起批量导入，先完成或清空单份试卷的输入、草稿和任务。');
                    await rememberCurrent();
                    for (const job of jobs.filter(item => item.status === 'saving')) {
                        job.status = 'unknown';
                        job.message = '上次入库的回执待核对。';
                        job.uncertainSave = true;
                        await save(job);
                    }
                    render();
                    await processQueue();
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
        rememberSoon() {
            if (!currentJob()) return;
            clearTimeout(reviewTimer);
            reviewTimer = setTimeout(() => rememberCurrent().catch(notify), 200);
        },
    };

    function initialize() {
        const files = element('documentQueueFiles');
        if (!files) return;
        const panel = element('documentQueuePanel');
        const title = element('importPlaceholderTitle');
        const subtitle = element('importPlaceholderText');
        const originalTitle = title.textContent;
        const originalSubtitle = subtitle.textContent;
        panel.addEventListener('toggle', () => {
            element('importInputPane').classList.toggle('queue-open', panel.open);
            if (!panel.open) {
                title.textContent = originalTitle;
                subtitle.textContent = originalSubtitle;
            }
            render();
        });
        panel.addEventListener('dragover', event => {
            event.preventDefault();
            if (!running && !editing) panel.classList.add('queue-drag');
        });
        panel.addEventListener('dragleave', () => panel.classList.remove('queue-drag'));
        panel.addEventListener('drop', event => {
            event.preventDefault();
            panel.classList.remove('queue-drag');
            if (Array.from(event.dataTransfer.items || []).some(item => item.webkitGetAsEntry?.()?.isDirectory)) {
                notify(new Error('工程目录请使用「选择 LaTeX 文件夹」，或拖入工程 ZIP。'));
                return;
            }
            add(event.dataTransfer.files);
        });
        const folder = element('documentQueueFolder');
        element('documentQueueAdd').onclick = () => files.click();
        element('documentQueueAddFolder').onclick = () => folder.click();
        element('documentQueueAddFolder').hidden = !('webkitdirectory' in folder);
        folder.onchange = event => { add(event.target.files, true); event.target.value = ''; };
        const selector = element('documentQueueConcurrency');
        for (let n = 1; n <= maxWorkers; n++) selector.add(new Option(`${n} 份`, String(n)));
        selector.value = String(Math.min(4, maxWorkers));
        selector.onchange = () => wakeScheduler?.();
        files.onchange = event => { add(event.target.files); event.target.value = ''; };
        element('documentQueueStart').onclick = start;
        element('documentQueuePause').onclick = () => { stopRequested = true; wakeScheduler?.(); render(); };
        for (const type of ['click', 'keydown', 'input', 'change', 'drop', 'paste']) {
            document.addEventListener(type, event => {
                if ((running || editing) && event.target.closest?.('#importWorkspaceSection')
                        && !event.target.closest('#documentQueuePanel')
                        && (editing || !event.target.closest('#parsedQuestionsWrapper'))) {
                    event.preventDefault();
                    event.stopImmediatePropagation();
                }
            }, true);
        }
        window.addEventListener('beforeunload', event => {
            if (running) { event.preventDefault(); event.returnValue = ''; }
        });
        reload().then(() => render()).catch(notify);
    }
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', initialize, {once: true});
    else initialize();
})();
