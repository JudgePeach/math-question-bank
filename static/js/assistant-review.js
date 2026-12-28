// Local teacher actions. The stdio client cannot call the approval or undo paths.
(() => {
    'use strict';
    const el = id => document.getElementById(id);
    const fields = {content: '题干', question_type: '题型', answer_markdown: '答案与解析',
        review: '教师评析', source: '来源', difficulty: '难度', tags: '标签'};
    const statuses = {pending: '待确认', applied: '已应用', reverted: '已撤回', conflict: '原题已变化', deleted: '原题已删除'};
    let dialog = null;

    function node(tag, text = '', cls = '') {
        const e = document.createElement(tag);
        if (text) e.textContent = text;
        if (cls) e.className = cls;
        return e;
    }

    function button(id, name, primary = false) {
        const b = node('button', name, primary ? 'glass-btn-primary' : 'glass-btn');
        b.id = id;
        b.type = 'button';
        return b;
    }

    async function request(path, payload) {
        const abort = new AbortController();
        const timer = setTimeout(() => abort.abort(), window.MathBankTimeouts.UPLOAD_MS);
        try {
            const response = await fetch('/api/settings/assistant/' + path, {method: 'POST',
                headers: {'Content-Type': 'application/json', 'X-MathBank-Launch-ID': window.__serverInstanceId || ''},
                body: JSON.stringify(payload), signal: abort.signal});
            const result = await response.json();
            if (!response.ok) throw new Error(typeof result.detail === 'string' ? result.detail : '请核对本批数据和题目格式。');
            return result;
        } catch (err) {
            if (['AbortError', 'TypeError', 'SyntaxError'].includes(err.name)) {
                throw new Error('尚未收到结果，请刷新列表核对，不要重复提交。');
            }
            throw err;
        } finally { clearTimeout(timer); }
    }

    function open(title, detail, mode) {
        if (dialog) return;
        if (!['localhost', '127.0.0.1', '[::1]'].includes(location.hostname) || window.top !== window.self) {
            window.showToast('请在安装题库的电脑上从本机地址打开。', 'warning');
            return;
        }
        const root = node('div', '', 'mb-review-overlay glass-modal-overlay');
        root.id = 'assistantReviewDialog';
        root.setAttribute('aria-labelledby', 'mbReviewTitle');
        const body = node('section', '', 'mb-review-window glass-modal');
        body.dataset.mode = mode;
        const heading = node('div', '', 'mb-review-heading');
        const h = node('h2', title);
        h.id = 'mbReviewTitle';
        const close = button('mbReviewClose', '关闭');
        heading.append(h, close);
        const controls = node('div', '', 'mb-review-controls');
        const message = node('p', '', 'mb-review-message');
        message.setAttribute('role', 'status');
        const list = node('div', '', 'mb-review-list custom-scrollbar');
        const actions = node('div', '', 'mb-review-actions');
        body.append(heading, node('p', detail, 'mb-review-note'), controls, message, list, actions);
        root.append(body);
        document.body.append(root);
        dialog = root;
        const active = () => dialog === root && root.isConnected;
        function dismiss() {
            if (!active()) return;
            window.MathBankModal.close(root);
            root.remove();
            dialog = null;
        }
        close.onclick = dismiss;
        window.MathBankModal.open(root, {onEscape: dismiss});
        function report(text, error = false) {
            if (!active()) return;
            message.textContent = text;
            message.dataset.error = String(error);
        }
        async function run(fn) {
            if (!active() || root.getAttribute('aria-busy') === 'true') return;
            const interactive = [controls, list, actions];
            interactive.forEach(e => { e.inert = true; });
            root.setAttribute('aria-busy', 'true');
            try { await fn(); }
            catch (error) { report(error.message || '操作未完成，请刷新核对。', true); }
            finally {
                interactive.forEach(e => { e.inert = false; });
                root.setAttribute('aria-busy', 'false');
            }
        }
        return {active, report, run, controls, list, actions};
    }

    async function copyTask(text, row, report) {
        try { await navigator.clipboard.writeText(text); }
        catch (_) {
            let area = row.querySelector('textarea');
            if (!area) {
                area = node('textarea', '', 'glass-input');
                area.readOnly = true;
                area.rows = 5;
                area.setAttribute('aria-label', '选题篮复核任务');
                row.append(area);
            }
            area.value = text;
            area.focus();
            area.select();
            if (!document.execCommand('copy')) {
                report('请手动复制已选中的复核任务。');
                return;
            }
        }
        report('已复制复核任务，请粘贴到已接入这份题库的助手中发送。');
    }

    function openCart(count, current, prepare) {
        const ui = open('选题篮复核',
            '生成包含本卷题文、分值与考点的本机快照，不保存正式试卷。复制任务给可信助手后，该助手可凭编号读取。云端助手可能收到这些资料。',
            'cart');
        if (!ui) return;
        const {controls, list, run, report, active} = ui;
        const create = button('assistantCartCreate', '生成复核任务', true);
        const refresh = button('assistantCartRefresh', '刷新记录');
        create.disabled = count === 0;
        controls.append(node('strong', '当前已选 ' + count + ' 题'), create, refresh);
        ui.actions.append(node('span', '编号 24 小时内有效。撤销后不能再读取，已发给助手的内容不会被收回。'));
        async function refreshRows(created) {
            const data = await request('cart', {action: 'list'});
            if (!active()) return;
            list.replaceChildren();
            if (!data.items.length) list.append(node('p', '还没有分享记录。生成任务后，可在这里复制或撤销。', 'mb-review-empty'));
            for (const item of data.items) {
                const row = node('article', '', 'mb-review-item');
                row.dataset.cartId = item.id;
                const meta = node('div', '', 'mb-review-meta');
                meta.append(node('strong', item.title), node('span', item.count + ' 题 · ' + item.total_score + ' 分'));
                const time = new Date(item.expires).toLocaleString('zh-CN', {hour12: false});
                row.append(meta, node('p', item.expired ? '已到期' : '有效至 ' + time, 'mb-review-note'));
                const buttons = node('div', '', 'mb-review-rowbuttons');
                if (!item.expired) {
                    const copy = button('assistantCartCopy-' + item.id, '复制复核任务', true);
                    copy.onclick = () => copyTask(item.prompt, row, report);
                    buttons.append(copy);
                }
                const remove = button('assistantCartRevoke-' + item.id, item.expired ? '移除记录' : '撤销分享');
                remove.onclick = () => run(async () => {
                    if (!confirm('移除《' + item.title + '》这次分享？当前选题篮和已保存试卷都会保留。')) return;
                    await request('cart', {action: 'revoke', cart_id: item.id});
                    await refreshRows();
                    report('已移除这次分享。');
                });
                buttons.append(remove);
                row.append(buttons);
                list.append(row);
            }
            if (created) list.scrollTop = 0;
        }
        create.onclick = () => run(async () => {
            report('正在核对本卷题目…');
            const cart = await prepare();
            if (!active() || !current()) return;
            const item = await request('cart', {action: 'share', cart});
            if (!active() || !current()) {
                await request('cart', {action: 'revoke', cart_id: item.id});
                report('卷面已变化，已撤销刚才的分享，请重新打开。', true);
                return;
            }
            await refreshRows(item.id);
            report('已生成复核任务。请复制下方任务，发送给助手。');
        });
        refresh.onclick = () => run(async () => { await refreshRows(); report('已刷新。'); });
        run(() => refreshRows());
    }

    function highlighted(before, after) {
        const a = Array.from(before || ''), b = Array.from(after || '');
        let left = 0, right = 0;
        while (left < Math.min(a.length, b.length) && a[left] === b[left]) left++;
        while (right < Math.min(a.length, b.length) - left &&
                a[a.length - 1 - right] === b[b.length - 1 - right]) right++;
        return [a, b].map(chars => {
            const pre = node('pre');
            if (!chars.length) { pre.textContent = '（空）'; return pre; }
            pre.append(document.createTextNode(chars.slice(0, left).join('')));
            const changed = chars.slice(left, chars.length - right).join('');
            if (changed) pre.append(node('mark', changed));
            if (right) pre.append(document.createTextNode(chars.slice(-right).join('')));
            return pre;
        });
    }

    function fieldDiff(item, field) {
        const section = node('section', '', 'mb-diff');
        section.append(node('h4', fields[field]));
        const pair = node('div', '', 'mb-diff-pair');
        const texts = [item.before[field], item.after[field]].map(value => {
            if (!value) return value;
            const label = field === 'question_type' ? window.getTypeText?.(value) :
                field === 'difficulty' ? window.getDifficultyText?.(value) : '';
            return label && label !== value ? label + '（' + value + '）' : value;
        });
        const raw = highlighted(...texts);
        const previews = [];
        texts.forEach((value, i) => {
            const side = node('div', '', 'mb-diff-side');
            const label = node('strong', i ? '校订后' : '校订前');
            const preview = node('div', '', 'mb-diff-math');
            previews.push(preview);
            side.append(label, raw[i], preview);
            pair.append(side);
        });
        section.append(pair);
        if (['content','review','answer_markdown'].includes(field) && typeof window.renderQuestionPreviewContent === 'function') {
            const toggle = node('button', '查看排版', 'glass-btn');
            toggle.type = 'button';
            toggle.setAttribute('aria-pressed', 'false');
            toggle.onclick = () => {
                const show = toggle.getAttribute('aria-pressed') !== 'true';
                toggle.setAttribute('aria-pressed', String(show));
                toggle.textContent = show ? '收起排版' : '查看排版';
                previews.forEach((p, index) => {
                    p.replaceChildren();
                    if (show && texts[index]) window.renderQuestionPreviewContent(p, texts[index]);
                });
            };
            section.querySelector('h4').append(toggle);
        }
        return section;
    }

    function openCorrections() {
        const ui = open('原题校订', '以下是助手提出的建议。请逐题核对，勾选后才会修改题库原题。当天的应用和撤回共用一个整库恢复点。', 'correction');
        if (!ui) return;
        const {controls, list, run, report, active, actions} = ui;
        const select = node('select', '', 'glass-select');
        select.id = 'assistantCorrectionSelect';
        select.setAttribute('aria-label', '校订批次');
        const refresh = button('assistantCorrectionRefresh', '刷新建议');
        const remove = button('assistantCorrectionRemove', '移除记录');
        const selectAll = button('assistantCorrectionAll', '全选待审');
        const apply = button('assistantCorrectionApply', '应用所选', true);
        const undo = button('assistantCorrectionUndo', '撤回所选');
        const totals = node('span');
        totals.setAttribute('aria-live', 'polite');
        controls.append(select, refresh, remove);
        actions.append(selectAll, totals, undo, apply);
        let state;
        const boxes = () => Array.from(list.querySelectorAll('input[type=checkbox]'));
        const selected = status => boxes().filter(box => box.checked && box.dataset.status === status)
            .map(box => Number(box.value));
        function update() {
            const pending = selected('pending').length, applied = selected('applied').length;
            const all = boxes().filter(box => box.dataset.status === 'pending');
            selectAll.disabled = !all.length || applied > 0;
            selectAll.textContent = all.length && pending === all.length ? '取消全选' : '全选待审';
            totals.textContent = '已选 ' + (pending + applied) + ' 题';
            apply.disabled = !pending || !!applied;
            undo.disabled = !applied || !!pending;
            for (const box of boxes()) box.disabled = box.dataset.status === 'pending' ? !!applied : !!pending;
            remove.disabled = !state;
        }
        function render(item) {
            const article = node('article', '', 'mb-review-item');
            article.dataset.correction = item.number;
            const label = node('label', '', 'mb-review-meta');
            if (['pending','applied'].includes(item.status)) {
                const check = node('input');
                check.type = 'checkbox';
                check.value = String(item.number);
                check.dataset.status = item.status;
                check.setAttribute('aria-label', (item.status === 'pending' ? '应用' : '撤回') + '题库第 ' + item.seq_num + ' 题');
                check.onchange = update;
                label.append(check);
            }
            label.append(node('strong', item.seq_num ? '题库 #' + item.seq_num : '第 ' + item.number + ' 项'));
            const badge = node('span', statuses[item.status], 'mb-review-badge');
            badge.dataset.state = item.status;
            label.append(badge, node('span', item.source || '未注明出处'));
            if (item.paper_count) label.append(node('span', '已被 ' + item.paper_count + ' 份试卷引用'));
            article.append(label);
            if (!item.fields.includes('content') && item.context) {
                const stem = node('div', item.context, 'mb-review-stem');
                if (window.renderQuestionPreviewContent) {
                    window.renderQuestionPreviewContent(stem, item.context, {includeImages:false});
                }
                article.append(stem);
            }
            article.append(node('p', '校订理由　' + item.reason, 'mb-review-reason'));
            if (item.status === 'conflict') article.append(node('p', '题目有其他修改，无法应用或撤回。请重新核对原题。', 'mb-review-alert'));
            for (const field of item.fields) article.append(fieldDiff(item, field));
            list.append(article);
        }
        async function inspect() {
            state = null;
            list.replaceChildren();
            update();
            if (!select.value) {
                list.append(node('p', '暂无校订建议。请把题号发给助手，要求它核对原题并提交校订建议，再点「刷新建议」。', 'mb-review-empty'));
                report('');
                return;
            }
            report('正在读取原题和建议…');
            const data = await request('corrections', {action:'review', proposal_id:select.value});
            if (!active() || select.value !== data.proposal_id) return;
            state = data;
            state.items.forEach(render);
            list.scrollTop = 0;
            update();
            report(Object.entries(state.counts).map(([k,v]) => statuses[k] + ' ' + v + ' 题').join(' · '));
        }
        async function refreshList(preferred) {
            state = null;
            list.replaceChildren();
            update();
            const result = await request('corrections', {action:'list'});
            if (!active()) return;
            select.replaceChildren();
            for (const row of result.items) {
                const saved = new Date(row.created).toLocaleString('zh-CN', {hour12: false});
                select.add(new Option(row.title + ' · ' + row.count + ' 题 · ' + saved, row.id));
            }
            if (result.items.some(row => row.id === preferred)) select.value = preferred;
            select.disabled = !result.items.length;
            if (!result.items.length) select.add(new Option('暂无校订批次', ''));
            await inspect();
        }
        async function decide(action) {
            const current = state;
            const numbers = selected(action === 'apply' ? 'pending' : 'applied');
            if (!current || !numbers.length || current.proposal_id !== select.value) return;
            const chosen = current.items.filter(row => numbers.includes(row.number));
            if (chosen.some(row => row.id === window.EditorState?.questionId) && window.isEditorModified?.()) {
                throw new Error('所选题目正在编辑，请先处理未保存的输入。');
            }
            const verb = action === 'apply' ? '应用' : '撤回';
            const listing = chosen.map(row => '#' + row.seq_num).join('、');
            if (!confirm('确认' + verb + ' ' + numbers.length + ' 道原题的校订？\n' + listing +
                    '\n这会修改正式题库，影响所有引用原题的试卷。')) return;
            const key = current.proposal_id;
            report('正在核对当日恢复点并' + verb + '校订，请稍候…');
            let result;
            try {
                result = await request('corrections', {action, proposal_id:key, numbers,
                    review_token:current.review_token, confirmed:true});
            } catch (err) {
                if (active()) { state = null; list.replaceChildren(); update(); }
                throw new Error(err.message + ' 请刷新建议并重新核对。');
            }
            window.dispatchEvent(new CustomEvent('mathbank-question-mutated', {detail: {ids:chosen.map(row => row.id)}}));
            if (window.PaperStore?.activeWorkspace === 'paper') window.renderPaperWorkspace?.();
            if (window.PaperStore?.activeWorkspace === 'bank' &&
                    (typeof activeSidebarTab === 'undefined' || activeSidebarTab === 'bank')) {
                window.loadQuestions?.();
                const id = window.EditorState?.questionId;
                if (chosen.some(row => row.id === id) && !window.isEditorModified?.()
                        && el('editorSection')?.classList.contains('hidden')) {
                    window.selectQuestion?.({id}, {silent:true});
                }
            }
            if (!active()) return;
            await inspect();
            report('已' + verb + ' ' + result.numbers.length + ' 题。' + (result.warning || '已确认当日恢复点。'));
        }
        select.onchange = () => run(inspect);
        refresh.onclick = () => run(() => refreshList(null));
        selectAll.onclick = () => {
            const all = boxes().filter(box => box.dataset.status === 'pending');
            const value = !all.every(box => box.checked);
            all.forEach(box => { box.checked = value; });
            update();
        };
        apply.onclick = () => run(() => decide('apply'));
        undo.onclick = () => run(() => decide('undo'));
        remove.onclick = () => run(async () => {
            if (!state || !confirm('移除《' + state.title + '》的建议记录？不会删除题库原题。')) return;
            const applied = state.items.some(row => row.applied && !row.reverted);
            if (applied && !confirm('已有校订写入题库。继续移除会永久失去本批的一键撤回入口，已修改的原题仍保留。确定移除？')) return;
            await request('corrections', {action:'remove', proposal_id:state.proposal_id,
                review_token:state.review_token, confirmed:true, forget_undo:applied});
            if (active()) await refreshList(null);
        });
        update();
        run(() => refreshList(null));
    }

    el('assistantOpenCorrections')?.addEventListener('click', openCorrections);
    window.MathBankTeacherReview = Object.freeze({openCart});
})();
