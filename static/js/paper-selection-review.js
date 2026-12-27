/* Review a proposed selection before putting any of it in the current draft. */
(() => {
    'use strict';

    function node(tag, className, text) {
        const element = document.createElement(tag);
        if (className) element.className = className;
        if (text) element.textContent = text;
        return element;
    }

    function button(text, className) {
        const element = node('button', className, text);
        element.type = 'button';
        return element;
    }

    function addQuestionDetails(article, question) {
        const details = node('details', 'paper-review-details');
        details.append(node('summary', '', '查看答案与教师评析'));
        details.addEventListener('toggle', () => {
            if (!details.open || details.children.length > 1) return;
            for (const [title, text] of [['答案与解析', question.answer_markdown], ['教师评析', question.review]]) {
                if (!text) continue;
                const content = node('div', 'paper-review-content');
                details.append(node('strong', '', title), content);
                window.renderQuestionPreviewContent(content, text, {imageLayouts: question.image_layouts});
            }
        });
        article.append(details);
    }

    async function checkQuestions(questions, signal) {
        const response = await fetch('/api/paper/check-selection', {
            method: 'POST', headers: {'Content-Type': 'application/json'}, signal,
            body: JSON.stringify({expected_version_code: window.activeCurriculumVersion,
                items: questions.map(q => ({id: q.id, revision: q.selection_revision,
                    image_hashes: q.selection_image_hashes}))})
        });
        const body = await response.json();
        if (!response.ok || body.status !== 'success') {
            throw new Error(typeof body.detail === 'string' ? body.detail : '题目版本核对失败。');
        }
    }

    window.reviewPaperSelection = function (data, stillCurrent) {
        if (!data.data.length) return Promise.resolve(true);
        const dialog = node('dialog', 'paper-review-dialog');
        dialog.id = 'paperSelectionReview';
        dialog.setAttribute('aria-labelledby', 'paperReviewTitle');
        const heading = node('h2', '', '审阅选题');
        heading.id = 'paperReviewTitle';
        const header = node('header', 'paper-review-header');
        const summary = data.selection_summary || {};
        header.append(heading, node('p', '', '计划 ' + (summary.requested || data.data.length) +
            ' 题，选出 ' + data.data.length + ' 题。勾选要加入卷面的题目。'));
        if (data.fallback) header.append(node('p', 'paper-review-note', '本次按本地规则配题，请核对各题的设问和教学用途。'));
        const list = node('div', 'paper-review-list');
        const footer = node('footer', 'paper-review-footer');
        const cancel = button('取消', 'glass-btn-secondary');
        const accept = button('', 'glass-btn-primary');
        footer.append(cancel, accept);
        dialog.append(header, list, footer);
        const groups = summary.groups || [];
        const groupById = new Map();
        for (const group of groups) {
            for (const id of group.ids) groupById.set(id, group.index + 1);
            if (group.shortfall) header.append(node('p', 'paper-review-note',
                '第 ' + (group.index + 1) + ' 组缺 ' + group.shortfall + ' 题（选出 ' +
                group.selected + ' / ' + group.requested + '）。'));
        }
        const readings = new Map((data.selection_reading?.selected || []).map(item => [item.id, item.basis]));
        const modelText = {
            ai_full_review: 'AI 已复读整题',
            ai_screening_full_text: 'AI 已读完整短题',
            local_unreviewed: '本地规则选入'
        };
        const slots = data.data.map(original => ({original, current: original, checked: true}));
        function updateCount() {
            const count = slots.filter(slot => slot.checked).length;
            accept.textContent = '加入勾选的 ' + count + ' 题';
            accept.disabled = count === 0;
        }
        function showSlot(slot, article) {
            const question = slot.current;
            const alternative = data.alternatives?.[slot.original.id];
            const swapped = question !== slot.original;
            const group = groupById.get(slot.original.id);
            const label = node('label', 'paper-review-choice');
            const checkbox = node('input');
            checkbox.type = 'checkbox';
            checkbox.checked = slot.checked;
            checkbox.onchange = () => {
                slot.checked = checkbox.checked;
                updateCount();
            };
            const number = question.seq_num ? '题库 #' + question.seq_num : '题库 ID ' + question.id;
            label.append(checkbox, node('span', '', (group ? '第 ' + group + ' 组 · ' : '') + number));
            const head = node('div', 'paper-review-row');
            head.append(label);
            if (alternative) {
                const swap = button(swapped ? '换回原题' : '换一道', 'paper-review-swap glass-btn-secondary');
                swap.onclick = () => {
                    slot.current = swapped ? slot.original : alternative;
                    showSlot(slot, article);
                    article.querySelector('.paper-review-swap').focus();
                };
                head.append(swap);
            }
            const evidence = question.selection_evidence || {};
            const facts = [...(evidence.topic_evidence || []), ...(evidence.signals || [])];
            const basis = swapped ? '本地备选，待教师核对' : modelText[readings.get(question.id)];
            const points = (question.knowledge_points || []).filter(row => row.role === 'main').map(row => row.name).filter(Boolean);
            const provenance = [basis, question.source, question.category_knowledge || question.category_chapter,
                points.length ? '主考点：' + points.slice(0, 3).join('、') : '', ...facts];
            const stem = node('div', 'paper-review-content');
            article.replaceChildren(head, node('p', 'paper-review-note', [...new Set(provenance.filter(Boolean))].join(' · ')), stem);
            window.renderReadOnlyQuestionStem(stem, question, () => dialog.open && slot.current === question && stillCurrent());
            if (question.answer_markdown || question.review) addQuestionDetails(article, question);
        }
        document.body.append(dialog);
        return new Promise((resolve, reject) => {
            let accepted = false;
            cancel.onclick = () => dialog.close();
            accept.onclick = async () => {
                const chosen = slots.filter(slot => slot.checked);
                accept.disabled = true;
                list.inert = true;
                try {
                    if (chosen.some(slot => slot.current.selection_revision)) {
                        await checkQuestions(chosen.map(slot => slot.current));
                        if (!dialog.open) return;
                    }
                    if (stillCurrent()) {
                        data.adoptions = Object.fromEntries(chosen.map(slot => [slot.original.id, slot.current.id]));
                        data.data = chosen.map(slot => slot.current);
                        const changes = slots.filter(slot => slot.checked && slot.current !== slot.original)
                            .map(slot => 'ID ' + slot.original.id + ' → ID ' + slot.current.id + '（本地备选）');
                        const omitted = slots.filter(slot => !slot.checked).map(slot => slot.original.id);
                        if (omitted.length) changes.push('未采用 ID ' + omitted.join('、'));
                        if (changes.length) data.ai_analysis = ['教师审阅：' + changes.join('；'),
                            '原推荐题单的选题说明', data.ai_analysis || ''].join('\n');
                        accepted = true;
                    } else {
                        window.showToast?.('卷面或选题要求已变化，请按当前条件重新选题。', 'warning');
                    }
                    dialog.close();
                } catch (error) {
                    if (!dialog.open) return;
                    let status = header.querySelector('[role="alert"]');
                    if (!status) {
                        status = node('p', 'paper-review-note');
                        status.setAttribute('role', 'alert');
                        header.append(status);
                    }
                    status.textContent = error.message || '暂时无法核对题目，请稍后重试。';
                    list.inert = false;
                    updateCount();
                }
            };
            dialog.addEventListener('close', () => {
                dialog.remove();
                resolve(accepted);
            }, {once: true});
            try {
                dialog.showModal();
                for (const slot of slots) {
                    const article = node('article', 'paper-review-card');
                    list.append(article);
                    showSlot(slot, article);
                }
                updateCount();
                cancel.focus();
            } catch (error) {
                dialog.remove();
                reject(error);
            }
        });
    };

    const reasonNames = {method: '同解法', pitfall: '同易错点', structure: '题干相近',
        linked: '已关联', points: '考点组合'};
    const fieldNames = {stem: '题干', answer_markdown: '解析', review: '评析'};

    function variantEvidence(article, match) {
        const reasons = node('div', 'paper-variant-reasons');
        const proofs = node('details', 'paper-review-details paper-variant-proof');
        proofs.append(node('summary', '', '对照两题依据'));
        for (const reason of match.reasons) {
            const prefix = ['method', 'pitfall'].includes(reason.kind) ? reasonNames[reason.kind] + ' · ' : '';
            reasons.append(node('span', '', prefix + reason.label));
            if (reason.change) reasons.append(node('p', '', '变化 · ' + reason.change));
            if (reason.seed && reason.candidate) {
                const pair = node('div', 'paper-variant-pair');
                for (const [name, part] of [['原题', reason.seed], ['候选', reason.candidate]]) {
                    const quote = node('div');
                    quote.append(node('b', '', name + fieldNames[part.field]), node('span', '', part.quote));
                    pair.append(quote);
                }
                proofs.append(pair);
            }
        }
        article.append(reasons);
        if (proofs.children.length > 1) {
            proofs.addEventListener('toggle', () => {
                if (proofs.open) window.renderMathInElement?.(proofs, {
                    delimiters: [
                        {left: '$$', right: '$$', display: true}, {left: '$', right: '$', display: false},
                        {left: '\\(', right: '\\)', display: false}, {left: '\\[', right: '\\]', display: true}
                    ], mathbankCache: true, throwOnError: false, trust: false
                });
            }, {once: true});
            article.append(proofs);
        }
    }

    window.reviewPaperVariants = function ({request, filters, byNumber, current, edited, describe}) {
        const dialog = node('dialog', 'paper-review-dialog paper-variants');
        dialog.id = 'paperVariants';
        dialog.setAttribute('aria-labelledby', 'paperVariantTitle');
        const header = node('header', 'paper-review-header');
        const heading = node('h2', '', '找变式');
        heading.id = 'paperVariantTitle';
        const title = node('div', 'paper-review-row');
        const scope = button('改在全库查找', 'glass-btn');
        scope.hidden = !(filters.keyword?.trim() || filters.search_rules.length || filters.question_type ||
            filters.difficulty || filters.compulsory || filters.chapter || filters.knowledge ||
            filters.knowledge_point_codes?.length || filters.knowledge_point_unlabeled);
        title.append(heading, scope);
        const status = node('p');
        status.setAttribute('role', 'status');
        header.append(title, status);
        const body = node('div', 'paper-variant-body');
        const original = node('section', 'paper-variant-original');
        const results = node('section', 'paper-variant-results');
        const types = node('div', 'paper-variant-types');
        types.setAttribute('role', 'group');
        types.setAttribute('aria-label', '按关联依据筛选');
        const list = node('div', 'paper-review-list');
        results.append(types, list);
        body.append(original, results);
        const footer = node('footer', 'paper-review-footer');
        const review = button('AI 对照', 'glass-btn');
        const hint = node('span', 'paper-review-note');
        const tools = node('div', 'paper-variant-tools');
        tools.append(review, hint);
        const cancel = button('取消', 'glass-btn');
        const accept = button('', 'glass-btn-primary');
        footer.append(tools, cancel, accept);
        dialog.append(header, body, footer);
        const selected = new Set();
        let scoped = !scope.hidden, busy = false, local, reviewed, showing, accepted, controller;
        const currentMessage = '卷面、教材或筛选已变化，请关闭后重新查找。';

        function updateActions() {
            accept.disabled = busy || !selected.size;
            accept.textContent = '加入勾选的 ' + selected.size + ' 题';
            scope.disabled = busy || selected.size > 0;
            review.disabled = busy || selected.size > 0;
            tools.hidden = !local?.review_count;
            review.textContent = showing?.ai_review ? '返回本地结果' : reviewed ? '查看 AI 结果' : 'AI 对照';
            const hiddenCount = list.querySelectorAll('article[hidden] input:checked').length;
            hint.textContent = hiddenCount ? '已勾选的题中有 ' + hiddenCount + ' 道在其他分类，确认后会一起加入。'
                : selected.size ? '取消勾选后可切换查找范围或对照方式。'
                : reviewed ? '本次已对照 ' + reviewed.review_count + ' 道候选，可切换查看。'
                : '点击后将原题和最多 ' + (local?.review_count || 0) + ' 道候选的题干、题图、解析和评析发给解题模型，可能产生费用。';
            body.inert = busy;
            dialog.setAttribute('aria-busy', String(busy));
        }

        function addQuestion(container, question) {
            const details = [describe(question), question.source].filter(Boolean).join(' · ');
            if (details) container.append(node('p', 'paper-review-note', details));
            const stem = node('div', 'paper-review-content');
            container.append(stem);
            window.renderReadOnlyQuestionStem(stem, question, () => dialog.open && stem.isConnected && current());
            if (question.answer_markdown || question.review) addQuestionDetails(container, question);
        }

        function render(data) {
            showing = data;
            selected.clear();
            scope.textContent = scoped ? '改在全库查找' : '沿用组卷筛选';
            const range = scoped ? '当前筛选范围' : '本地题库';
            const count = data.data.length;
            status.textContent = (data.ai_review ? 'AI 对照了 ' + data.review_count + ' 道候选' : range + ' · 本地匹配') +
                '，找到 ' + count + ' 道。';
            original.replaceChildren(node('h3', '', '原题  #' + data.seed.seq_num));
            if (edited) original.append(node('p', 'paper-review-note', '本卷已改题文，这里按题库原题查找。'));
            if (byNumber) original.append(node('p', 'paper-review-note', '搜索框中的题号仅用于定位原题。'));
            addQuestion(original, data.seed);
            const main = data.seed.knowledge_points.filter(row => row.role === 'main').map(row => row.name);
            if (main.length) original.append(node('p', 'paper-review-note', '主考点 · ' + main.join('、')));
            list.replaceChildren();
            types.replaceChildren();
            if (!count) {
                list.append(node('p', 'paper-variant-empty', data.ai_review
                    ? '本次 AI 对照没有找到强关联，可以切回本地结果。'
                    : '暂未找到有充分依据的变式。' + (scoped ? '可以改在全库查找。'
                        : data.review_count ? '还有同主考点的候选，可用 AI 进一步对照。' : '可以换一道带解析或评析的题再试。')));
            }
            const entries = data.data.map(question => {
                const card = node('article', 'paper-review-card');
                const choice = node('label', 'paper-review-choice');
                const check = node('input');
                check.type = 'checkbox';
                check.onchange = () => {
                    if (check.checked) selected.add(question);
                    else selected.delete(question);
                    card.classList.toggle('is-checked', check.checked);
                    updateActions();
                };
                choice.append(check, node('span', '', '题库 #' + question.seq_num));
                const match = question.variant_match;
                const row = node('div', 'paper-review-row');
                row.append(choice);
                if (match.common_points.length) row.append(node('span', 'paper-review-note',
                    '共同主考点 · ' + match.common_points.join('、')));
                card.append(row);
                list.append(card);
                variantEvidence(card, match);
                addQuestion(card, question);
                return {card, kinds: match.reasons.map(item => item.kind)};
            });
            const kinds = ['all', 'method', 'pitfall', 'structure', 'linked', 'points'];
            for (const kind of kinds) {
                const visible = entry => kind === 'all' || entry.kinds.includes(kind);
                const n = entries.filter(visible).length;
                if (!n || (kind !== 'all' && n === count)) continue;
                const tab = button((reasonNames[kind] || '全部') + ' ' + n);
                tab.setAttribute('aria-pressed', String(kind === 'all'));
                tab.onclick = () => {
                    for (const entry of entries) entry.card.hidden = !visible(entry);
                    for (const child of types.children) child.setAttribute('aria-pressed', String(child === tab));
                    list.scrollTop = 0;
                    updateActions();
                };
                types.append(tab);
            }
            types.hidden = types.children.length < 2;
            body.scrollTop = list.scrollTop = original.scrollTop = 0;
            updateActions();
        }

        async function run(message, ai, action) {
            if (busy) return;
            if (!current()) {
                status.textContent = currentMessage;
                return;
            }
            busy = true;
            updateActions();
            status.textContent = message;
            controller = new AbortController();
            const timer = ai ? null : setTimeout(() => controller.abort(), MathBankTimeouts.QUERY_MS);
            try {
                await action(controller.signal);
            } catch (error) {
                if (dialog.open) status.textContent = error.name === 'AbortError' ? '查询超时，请重新查找。'
                    : error.message || '暂时无法完成查询。';
            } finally {
                clearTimeout(timer);
                busy = false;
                if (dialog.open) updateActions();
            }
        }

        function load(useScope, ai = false) {
            return run(ai ? '正在对照两题的关键步骤和易错点…' : '正在本地查找关联题和变式…', ai, async signal => {
                const response = await fetch('/api/paper/variants', {
                    method: 'POST', headers: {'Content-Type': 'application/json'}, signal,
                    body: JSON.stringify({...request, ...(useScope ? filters : {}),
                        ...(ai ? {ai_review: true, seed_revision: local.seed.selection_revision} : {})})
                });
                const result = await response.json();
                if (!dialog.open) return;
                if (!current()) throw new Error(currentMessage);
                if (!response.ok || result.seed?.id !== request.question_id || !Array.isArray(result.data)) {
                    throw new Error(typeof result.detail === 'string' ? result.detail : '未取得可用的变式题。');
                }
                if (ai) reviewed = result;
                else {
                    scoped = useScope;
                    local = result;
                    reviewed = null;
                }
                render(result);
            });
        }

        scope.onclick = () => load(!scoped);
        review.onclick = () => {
            if (!current()) status.textContent = currentMessage;
            else if (showing.ai_review) render(local);
            else if (reviewed) render(reviewed);
            else load(scoped, true);
        };
        cancel.onclick = () => dialog.close();
        accept.onclick = () => run('正在核对原题和勾选题目…', false, async signal => {
            const chosen = showing.data.filter(q => selected.has(q));
            await checkQuestions([showing.seed, ...chosen], signal);
            if (!dialog.open) return;
            if (!current()) throw new Error(currentMessage);
            accepted = chosen;
            dialog.close();
        });
        return new Promise(resolve => {
            dialog.addEventListener('close', () => {
                controller?.abort();
                dialog.remove();
                resolve(accepted);
            }, {once: true});
            document.body.append(dialog);
            dialog.showModal();
            cancel.focus();
            load(scoped);
        });
    };
})();
