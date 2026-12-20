/* Based on Arlen-LT's Word queue in PR #28. Native tasks use durable local receipts. */
(() => {
    'use strict';

    const labels = {
        pending: '等待处理', uploading: '正在上传', running: '正在拆题',
        review: '待核对', partial: '缺页待补做', failed: '处理失败',
        unknown: '结果待核对', interrupted: '处理已中断', done: '已入库',
    };
    const native = window.__mathbankNativeOnly === true;
    const nativePath = job => '/api/native-document-queue/' + encodeURIComponent(job.id);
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
            const request = indexedDB.open(native ? 'mathbank-native-document-queue-v1' : 'mathbank-word-queue-v1', 1);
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

    async function save(job, redraw = true) {
        if (!native && job.kind === 'pdf') pdfJobs.set(job.id, job);
        else await transaction('readwrite', store => {
            const request = store.get(job.id);
            request.onsuccess = () => { if (request.result) store.put(job); };
        });
        if (redraw) render();
    }

    function notify(error) {
        showToast(error.message || String(error), 'warning');
    }

    const lockQueue = action => navigator.locks.request(native ? 'mathbank-native-document-queue' : 'mathbank-word-queue', {ifAvailable: true}, async lock => {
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
            const persisted = additions.filter(job => native || job.kind === 'docx');
            if (persisted.length) await transaction('readwrite', store => persisted.forEach(job => store.put(job)));
            if (!native) additions.filter(job => job.kind === 'pdf').forEach(job => pdfJobs.set(job.id, job));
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
        (native ? [['native_preferred', '文字优先（本地）']] : strategies)
            .forEach(([value, label]) => strategy.add(new Option(label, value)));
        strategy.value = job.options.pdf_strategy;
        strategy.disabled = running || editing;
        strategy.onchange = () => {
            job.options.pdf_strategy = strategy.value;
            if (native) save(job, false).catch(notify);
        };
        const range = document.createElement('input');
        range.className = 'glass-input min-h-[44px] w-28 px-2 text-xs';
        range.setAttribute('aria-label', `${job.name} 页码范围`);
        range.placeholder = '全部页';
        range.value = job.options.page_range || '';
        range.disabled = running || editing;
        range.oninput = () => {
            job.options.page_range = range.value.trim();
            if (native) save(job, false).catch(notify);
        };
        fields.append(strategy, range);
        row.append(fields);
    }

    function pageRecoveryPanel(job) {
        const panel = document.createElement('details');
        panel.className = 'space-y-2';
        const summary = document.createElement('summary');
        summary.textContent = '查看 PDF 选页恢复';
        const content = document.createElement('div');
        content.className = 'space-y-2';
        const status = document.createElement('p');
        status.setAttribute('role', 'status');
        panel.append(summary, status, content);
        const route = nativePath(job) + '/recover-pages';
        const text = (tag, value) => {
            const el = document.createElement(tag);
            el.textContent = String(value);
            return el;
        };
        const command = (label, run) => {
            const button = text('button', label);
            button.type = 'button';
            button.className = 'glass-btn min-h-[44px] px-3 py-1.5';
            button.onclick = async () => {
                if (running || editing) return;
                editing = true;
                button.disabled = true;
                try {
                    if (navigator.locks) await lockQueue(run);
                    else await run();
                } catch (error) {
                    status.textContent = error.message || '选页恢复未完成。';
                } finally {
                    editing = false;
                    button.disabled = false;
                }
            };
            return button;
        };
        let reading = false;
        async function inspect() {
            if (reading) return;
            reading = true;
            try {
                status.textContent = '正在读取选页记录…';
                const listing = await fetchDocumentImportJson(route);
                if (!panel.isConnected) return;
                content.replaceChildren();
                const output = document.createElement('div');
                function present(receipt) {
                    output.replaceChildren();
                    const pages = Array.isArray(receipt.page_numbers) ? receipt.page_numbers.join('、') : '';
                    const phase = {pending:'等待结果', processing:'正在核对', interrupted:'处理已中断',
                        recorded:'已登记，尚无完成回执', finished:'已有完成回执',
                        completed:'候选已返回', partial:'只返回部分证据', error:'无法完成核对'};
                    const result = receipt.result || {};
                    const cards = Array.isArray(result.data) ? result.data : [];
                    const phaseText = phase[receipt.result_status] || phase[receipt.status] || '查看原回执';
                    output.append(text('p', '原件第 ' + pages + ' 页 · ' + phaseText));
                    if (result.error || receipt.error) output.append(text('p', result.error || receipt.error));
                    for (const card of cards.slice(0, 12)) {
                        const pre = text('pre', String(card.content || ''));
                        pre.className = 'max-h-48 overflow-auto whitespace-pre-wrap break-words';
                        output.append(pre);
                    }
                    const references = result.diagnostics?.native_pdf_text_pages;
                    if (Array.isArray(references)) for (const page of references.slice(0, 8)) {
                        if (!Number.isInteger(page.page_number) || typeof page.text !== 'string') continue;
                        const pre = text('pre', '原件第 ' + page.page_number + ' 页文字（非题卡）\n' + page.text);
                        pre.className = 'max-h-48 overflow-auto whitespace-pre-wrap break-words';
                        output.append(pre);
                    }
                    if (cards.length) output.append(text('p', '这是独立核对候选，原题卡和人工稿不变，不自动入库。'));
                }
                const checks = [];
                const pages = Array.isArray(listing.eligible_pages) ? listing.eligible_pages : [];
                const maxPages = Number.isInteger(listing.max_pages_per_request)
                    ? Math.max(1, Math.min(8, listing.max_pages_per_request)) : 8;
                for (const number of pages.filter(n => Number.isInteger(n) && n > 0).slice(0, 32)) {
                    const input = document.createElement('input');
                    input.type = 'checkbox';
                    const label = document.createElement('label');
                    label.className = 'mr-2 inline-flex items-center gap-1';
                    label.append(input, document.createTextNode('第 ' + number + ' 页'));
                    content.append(label);
                    checks.push({input, number});
                }
                if (checks.length) {
                    const start = command('重新核对所选页', async () => {
                        const page_numbers = checks.filter(row => row.input.checked).map(row => row.number).sort((a,b) => a-b);
                        if (!page_numbers.length) throw new Error('请先勾选要重新核对的页。');
                        if (page_numbers.length > maxPages) throw new Error('一次最多可核对 ' + maxPages + ' 页。请减少勾选。');
                        if (!window.confirm('用已保存的原件重新核对这些页？不会调用 AI、覆盖原题卡或写入题库。')) return;
                        job.pageRecovery = {request_id:crypto.randomUUID(),page_numbers};
                        await save(job, false);
                        try {
                            const receipt = await fetchDocumentImportJson(route, {
                                method:'POST',
                                headers:{'Content-Type':'application/json'},
                                body:JSON.stringify(job.pageRecovery),
                            }, MathBankTimeouts.UPLOAD_MS);
                            present(receipt);
                            status.textContent = '请求回执已保存；重新展开可再次查询。不影响题卡和入库状态。';
                        } catch (error) {
                            throw new Error((error.message || '未收到选页回执。') + ' 可重新展开查询同一请求；不会自动重发。');
                        }
                    });
                    content.append(start);
                }
                const saved = Array.isArray(listing.recoveries) ? listing.recoveries : [];
                const ids = new Set(saved.map(row => row.request_id).filter(id => typeof id === 'string'));
                if (job.pageRecovery?.request_id) ids.add(job.pageRecovery.request_id);
                for (const id of [...ids].slice(0, 32)) {
                    const item = saved.find(row => row.request_id === id);
                    const label = '查看选页回执' + (item?.page_numbers?.length ? '（' + item.page_numbers.join('、') + '）' : '');
                    const b = text('button', label);
                    b.type = 'button';
                    b.className = 'glass-btn min-h-[44px] px-3 py-1.5';
                    b.onclick = async () => {
                        b.disabled = true;
                        try { present(await fetchDocumentImportJson(route + '/' + encodeURIComponent(id))); }
                        catch (error) { output.textContent = (error.message || '原选页回执暂未读到。') + ' 未重复请求。'; }
                        finally { b.disabled = false; }
                    };
                    content.append(b);
                }
                content.append(output);
                status.textContent = checks.length
                    ? '仅可核对这份原件已标记的页，每次最多 ' + maxPages + ' 页；原有题卡和手改稿不变。'
                    : '没有当前组件能重新核对的页。可保存原件人工核对。';
            } catch (error) {
                if (panel.isConnected) status.textContent = error.message || '暂不可读取选页恢复记录。';
            } finally { reading = false; }
        }
        panel.addEventListener('toggle', () => { if (panel.open) inspect(); });
        return panel;
    }

    function render() {
        const list = element('documentQueueList');
        if (!list) return;
        const hasRunnableJobs = jobs.some(job => runnable.has(job.status) || job.status === 'saving');
        const awaitingReview = jobs.some(job => job.taskId && ['review', 'partial'].includes(job.status));
        const needsRetention = !native && awaitingReview;
        const panel = element('documentQueuePanel');
        let step = '';
        if (running) step = 'parsing';
        else if (hasRunnableJobs) step = 'configure';
        else if (awaitingReview) step = 'review';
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
            const label = native && job.status === 'partial' ? '仅部分可核对' : labels[job.status];
            title.textContent = `${job.name} · ${label || '结果待核对'}`;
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
                    if (native) await refreshNativeReceipts(job);
                    else await retain(job);
                    bridge().show(job);
                });
            }
            if (job.status === 'unknown' && !job.uncertainSave) queueButton(actions, '重连原任务', async () => {
                job.status = job.taskId ? 'running' : 'uploading';
                job.message = '继续队列时将读取原任务。';
                await save(job);
            });
            if (native && job.status === 'interrupted') queueButton(actions, '继续本地处理', async () => {
                job.retryLocal = true;
                job.status = 'running';
                job.message = '下一次开始队列时，只重试已保留的本地原件。';
                await save(job);
            });
            const textPages = native && job.kind === 'pdf' ? job.task?.diagnostics?.native_pdf_text_pages : null;
            if (Array.isArray(textPages) && textPages.length) {
                const review = document.createElement('details');
                review.className = 'space-y-2';
                const summary = document.createElement('summary');
                summary.textContent = '核对 PDF 页文字（不是题卡）';
                const guide = document.createElement('p');
                guide.textContent = '仅为 PDF 文字层原文。图、公式形状、双栏错序与扫描页可能未包含，请与原件逐页核对。';
                review.append(summary, guide);
                for (const page of textPages.slice(0, 32)) {
                    if (!Number.isInteger(page.page_number) || typeof page.text !== 'string') continue;
                    const header = document.createElement('p');
                    header.textContent = '原件第 ' + page.page_number + ' 页';
                    const excerpt = document.createElement('pre');
                    excerpt.className = 'max-h-48 overflow-auto whitespace-pre-wrap break-words';
                    excerpt.textContent = page.text;
                    review.append(header, excerpt);
                }
                row.append(review);
            }
            if (native && job.kind === 'pdf' && job.taskId && job.task?.status === 'partial') {
                row.append(pageRecoveryPanel(job));
            }
            if (native && job.taskId) queueButton(actions, '保存原件', async () => {
                const response = await fetch(nativePath(job) + '/source');
                if (!response.ok) throw new Error('暂时无法读取此任务的原件。');
                await window.MathBankClient.save(await response.blob(), job.name);
            });
            queueButton(actions, '移除记录', async () => {
                if (native && (job.taskId || ['uploading', 'running', 'unknown'].includes(job.status))
                        && !window.confirm('仅从此队列视图移除记录；如原件已接收，原件、处理回执和入库题目仍保留。继续吗？')) return;
                if (!native && job.kind === 'pdf') pdfJobs.delete(job.id);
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
        if (native) return fetchDocumentImportJson(nativePath(job));
        const url = job.taskId ? `/api/tasks/${encodeURIComponent(job.taskId)}/status`
            : `/api/tasks/by-request/${encodeURIComponent(job.id)}/status`;
        return fetchDocumentImportJson(url);
    }

    function describeResult(job) {
        const pending = job.questions.filter(question => !question.saved).length;
        const task = job.task;
        if (native && task.status === 'interrupted') {
            job.status = 'interrupted';
            job.message = '已保存原件，不会自动重试。可明确选择继续本地处理。';
        } else if (task.partial || task.status === 'partial' || (job.kind === 'pdf' && task.can_resume && task.status === 'error')) {
            job.status = 'partial';
            job.message = native ? (task.error || '只生成了部分待审题卡。请核对原件，未识别部分不会被标为完成。')
                : task.diagnostics?.pdf_partial_checkpoint?.failed_pages?.length
                ? `已保留 ${job.questions.length} 道题，${task.diagnostics.pdf_partial_checkpoint.failed_pages.length} 页待补做。`
                : '可打开试卷查看恢复选项。';
        } else if (task.status !== 'completed' || !job.questions.length) {
            job.status = 'failed';
            job.message = task.error || '没有取得完整题卡。';
        } else {
            job.status = pending ? 'review' : 'done';
            job.message = pending ? `${pending} 道题待核对入库。` : `${job.questions.length} 道题已入库。`;
            const deleted = native ? job.questions.filter(q => q.nativeQueueSaved && q.saved_id === null).length : 0;
            if (deleted) job.message += `有 ${deleted} 张题卡对应的原入库题已删除，不会重新创建。`;
        }
    }

    function setNativeSavedCards(job, task) {
        const saved = task.saved_cards;
        if (!saved || typeof saved !== 'object' || Array.isArray(saved)) return;
        for (const q of job.questions || []) {
            const i = q.nativeQueueCardIndex;
            if (Number.isInteger(i) && Object.hasOwn(saved, i)) {
                q.nativeQueueSaved = true;
                q.saved = true;
                q.saved_id = saved[i];
            }
        }
        if (currentJob()?.id === job.id) bridge().applySavedCards?.(job.id, saved);
    }

    async function refreshNativeReceipts(job) {
        try {
            const task = await taskStatus(job);
            if (task.task_id !== job.id || task.document_type !== job.kind) throw new Error('原任务身份不符，保留本机稿。');
            setNativeSavedCards(job, task);
            if (job.task) {
                job.task.saved_cards = task.saved_cards;
                describeResult(job);
            }
            await save(job);
        } catch (error) {
            job.message = error.message || '暂未读取入库回执。本机校对稿保留。';
            await save(job);
        }
    }

    async function runNativeJob(job) {
        try {
            if (job.status === 'pending') {
                job.status = 'uploading';
                await save(job);
                const form = new FormData();
                form.append('file', job.file, job.name);
                form.append('paper_title', job.title);
                if (job.kind === 'pdf') {
                    form.append('pdf_strategy', job.options.pdf_strategy);
                    form.append('page_range', job.options.page_range || '');
                }
                const reply = await fetchDocumentImportJson(nativePath(job), {method: 'POST', body: form}, MathBankTimeouts.UPLOAD_MS);
                if (reply.status !== 'success' || reply.task_id !== job.id) throw new Error('未收到完整的原件接收回执。');
            }
            // Even when the original HTTP response went missing, the ID in the
            // persisted row is authoritative. A 404 never triggers re-upload.
            let launched = false;
            for (;;) {
                let task = await taskStatus(job);
                if (task.task_id !== job.id || task.document_type !== job.kind) throw new Error('原任务身份不符。');
                job.taskId = job.id;
                delete job.file;
                if (!launched && (task.status === 'queued' || (task.status === 'interrupted' && job.retryLocal === true))) {
                    launched = true;
                    job.retryLocal = false;
                    job.status = 'running';
                    job.message = '已接收原件，正在本地处理。';
                    await save(job);
                    task = await fetchDocumentImportJson(nativePath(job) + '/run', {method: 'POST'}, MathBankTimeouts.UPLOAD_MS);
                    if (task.task_id !== job.id || task.document_type !== job.kind) throw new Error('本地回执的任务身份不符。');
                }
                if (['completed', 'partial', 'error', 'interrupted'].includes(task.status)) {
                    job.task = task;
                    job.questions = (task.data || []).map((card, index) => ({
                        ...card, nativeQueueTaskId: job.id, nativeQueueCardIndex: index,
                    }));
                    setNativeSavedCards(job, task);
                    describeResult(job);
                    await save(job);
                    return;
                }
                if (!['queued', 'processing'].includes(task.status)) throw new Error('未识别的本地任务状态。');
                job.status = 'running';
                job.message = '正在处理，或等待原任务回执。';
                await save(job);
                await new Promise(resolve => setTimeout(resolve, 500));
            }
        } catch (error) {
            job.status = !job.taskId && [400, 413, 422, 429].includes(error.httpStatus) ? 'failed' : 'unknown';
            job.message = error.httpStatus === 404
                ? '找不到原任务回执；未自动重新上传。' : (error.message || '暂未取得原任务状态。');
            await save(job);
        }
    }

    async function runJob(job) {
        if (native) return runNativeJob(job);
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
                if (native && !window.confirm('按顺序在本机处理试卷，不调用 AI。可核对的配图会暂存；只生成待审题卡，不自动入库。继续吗？')) return;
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
        if (native) {
            const note = element('documentQueuePanel').querySelector('summary + p');
            if (note) note.textContent = '逐卷本地处理，不调用 AI。重开可找回队列和已接收原件；配置了 PDF 组件才可读取部分原页文字，不替代人工核对。';
        }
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
        reload().then(async () => {
            render();
            const open = currentJob();
            if (native && open) {
                await rememberCurrent();
                if (jobs.includes(open)) await refreshNativeReceipts(open);
            }
        }).catch(notify);
    }
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', initialize, {once: true});
    else initialize();
})();
