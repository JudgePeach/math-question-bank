// Shared point directory and picker. Names, paths and evidence are text nodes;
// selecting a point never changes the question's curriculum location or tags.
const knowledgePointCatalogCache = new Map();
const knowledgePointViews = new Map();
const knowledgePointNames = new Map();
function knowledgePointVersion() { return window.activeCurriculumVersion || window.editorCurriculumVersion || 'A'; }
function knowledgePointName(code) { return knowledgePointNames.get(code) || code; }
function knowledgePointNode(tag, text = '', className = '') {
    const node = document.createElement(tag); node.textContent = text;
    if (className) node.className = className;
    return node;
}
function knowledgePointButton(text, action) {
    const node = knowledgePointNode('button', text, 'glass-btn mb-kp-button'); node.type = 'button';
    node.addEventListener('click', event => { event.stopPropagation(); action(event); }); return node;
}
function currentKnowledgePointLocation(kind) {
    if (kind === 'paper') {
        const f = window.PaperStore?.filters || {};
        return {compulsory: f.compulsory || '', chapter: f.chapter || '', knowledge: f.knowledge || ''};
    }
    const prefix = kind === 'edit' ? 'edit' : 'filter';
    return {compulsory: document.getElementById(prefix + 'Compulsory')?.value || '',
        chapter: document.getElementById(prefix + 'Chapter')?.value || '',
        knowledge: document.getElementById(prefix + 'Knowledge')?.value || ''};
}
async function loadKnowledgePointCatalog(force = false) {
    const version = knowledgePointVersion();
    let entry = knowledgePointCatalogCache.get(version);
    if (!force && entry?.ready) {
        entry.items.forEach(item => knowledgePointNames.set(item.code, item.name));
        return entry.items;
    }
    if (!force && entry?.promise) return entry.promise;
    entry = {items: entry?.items || [], hierarchy: entry?.hierarchy || [], ready: false, error: '', promise: null};
    knowledgePointCatalogCache.set(version, entry);
    entry.promise = (async () => {
        try {
            const items = [], codes = new Set();
            let total = null, hierarchy = [];
            while (total === null || items.length < total) {
                const offset = items.length;
                const params = new URLSearchParams({version_code: version, limit: '1000', offset: String(offset)});
                const response = await fetch('/api/knowledge-points?' + params.toString());
                if (!response.ok) throw new Error('知识点目录加载失败');
                const data = await response.json();
                if (!data || !Array.isArray(data.items) || data.items.length > 1000
                    || !Number.isSafeInteger(data.total) || data.total < 0
                    || (data.version_code !== undefined && data.version_code !== version)
                    || (data.offset !== undefined && data.offset !== offset)) throw new Error('知识点目录响应无效');
                if (total !== null && data.total !== total) throw new Error('知识点目录已变化，请重新加载');
                total = data.total;
                if (offset === 0 && data.hierarchy !== undefined) {
                    if (!Array.isArray(data.hierarchy)) throw new Error('知识点目录层级无效');
                    const locations = new Set();
                    for (const row of data.hierarchy) {
                        if (!row || !['compulsory','chapter','knowledge'].every(field => typeof row[field] === 'string' && row[field].trim())
                            || !Array.isArray(row.ancestors) || row.ancestors.some(value => typeof value !== 'string' || !value.trim())
                            || new Set(row.ancestors).size !== row.ancestors.length || row.ancestors.includes(row.knowledge)) {
                            throw new Error('知识点目录层级无效');
                        }
                        const key = JSON.stringify([row.compulsory,row.chapter,row.knowledge]);
                        if (locations.has(key)) throw new Error('知识点目录层级重复');
                        locations.add(key);
                    }
                    hierarchy = data.hierarchy;
                }
                if (!data.items.length && items.length < total) throw new Error('知识点目录不完整，请重新加载');
                for (const item of data.items) {
                    if (!item || typeof item.code !== 'string' || !item.code.trim()
                        || typeof item.name !== 'string' || !item.name.trim() || codes.has(item.code)) {
                        throw new Error('知识点目录编码重复或项目无效');
                    }
                    codes.add(item.code); items.push(item);
                }
                if (items.length > total) throw new Error('知识点目录数量不一致');
            }
            // Publish one complete catalogue. A failed later page must never
            // replace the last complete cache with a partial tree.
            entry.items = items;
            entry.hierarchy = hierarchy;
            if (knowledgePointCatalogCache.get(version) === entry && version === knowledgePointVersion()) {
                items.forEach(item => knowledgePointNames.set(item.code, item.name));
            }
            entry.ready = true;
            return entry.items;
        } catch (error) { entry.error = error.message; throw error; }
        finally {
            entry.promise = null;
            if (knowledgePointCatalogCache.get(version) === entry && version === knowledgePointVersion()) renderKnowledgePointViews();
        }
    })();
    renderKnowledgePointViews();
    return entry.promise;
}
function reloadBankKnowledgePointFilters() {
    currentBankPage = currentDraftPage = 1;
    updateBankFilterSummary();
    if (activeSidebarTab === 'bank') loadQuestions(); else loadDrafts();
}
function updateKnowledgePointFilter(kind, patch) {
    KnowledgePointState.setFilter(kind, patch);
    renderKnowledgePointPicker(kind);
    if (kind === 'paper' && typeof window.onPaperFilterChange === 'function') {
        window.onPaperFilterChange('knowledge_point_codes', KnowledgePointState.filter(kind).knowledge_point_codes);
    } else reloadBankKnowledgePointFilters();
}
function positionKnowledgePointPicker(view) {
    if (view.picker.hidden) return;
    const anchor = view.toggle.getBoundingClientRect();
    if (!anchor.width || !anchor.height) { setKnowledgePointPickerOpen(view, false); return; }
    const viewport = window.visualViewport;
    const leftEdge = (viewport?.offsetLeft || 0) + 12;
    const topEdge = (viewport?.offsetTop || 0) + 12;
    const rightEdge = leftEdge + (viewport?.width || innerWidth) - 24;
    const bottomEdge = topEdge + (viewport?.height || innerHeight) - 24;
    const split = view.annotating && rightEdge - leftEdge >= 740;
    const width = Math.min(split ? 864 : 520, rightEdge - leftEdge);
    const below = Math.max(0, bottomEdge - anchor.bottom - 6);
    const above = Math.max(0, anchor.top - topEdge - 6);
    const preferredHeight = view.annotating ? 526 : view.options.classList.contains('mb-kp-tree') ? 660 : 430;
    const opensBelow = below >= Math.min(preferredHeight, above);
    const maximumHeight = Math.max(44, Math.min(preferredHeight, bottomEdge - topEdge, opensBelow ? below : above));
    view.picker.style.width = width + 'px';
    view.picker.style.left = Math.max(leftEdge, Math.min(anchor.left, rightEdge - width)) + 'px';
    view.picker.style.setProperty('--mb-kp-panel-height', maximumHeight + 'px');
    if (view.annotating && view.picker.classList.contains('is-split') !== split) {
        view.picker.classList.toggle('is-split', split);
        // The compact review tab becomes a permanent column on rotation.
        view.reviewing = !split && view.reviewPanel.contains(document.activeElement);
        syncPointTabs(view);
    }
    const height = view.picker.getBoundingClientRect().height;
    const top = opensBelow ? anchor.bottom + 6 : anchor.top - 6 - height;
    view.picker.style.top = Math.max(topEdge, Math.min(top, bottomEdge - height)) + 'px';
}
function setKnowledgePointPickerOpen(view, open) {
    if (!open && view.picker.hidden) return;
    if (open) knowledgePointViews.forEach(other => { if (other !== view) setKnowledgePointPickerOpen(other, false); });
    view.picker.open = Boolean(open); view.picker.hidden = !open;
    view.toggle.setAttribute('aria-expanded', String(Boolean(open)));
    view.host.classList.toggle('mb-kp-open', Boolean(open));
    if (open) {
        view.panel.scrollTop = 0;
        view.query = ''; view.page = 0; view.reviewing = false;
        view.options.scrollTop = 0;
        view.scope = 'current';
        view.stem.hidden = true;
        view.stemToggle.setAttribute('aria-expanded', 'false');
        view.stemToggle.hidden = !view.readStem?.().trim();
        renderKnowledgePointOptions(view);
        loadKnowledgePointCatalog().catch(() => {});
        const focus = window.matchMedia('(pointer: fine) and (min-width: 641px)').matches ? view.search : view.done;
        focus.focus({preventScroll:true});
    } else {
        view.stem.replaceChildren();
        view.list.replaceChildren();
        view.undo = null;
        if (view.card) {
            view.picker.remove();
            knowledgePointViews.delete('import');
        }
    }
}

function closeKnowledgePointPicker(view) {
    setKnowledgePointPickerOpen(view, false);
    view.toggle.focus({preventScroll:true});
}
function dismissPointPicker(kind) {
    const view = knowledgePointViews.get(kind);
    if (view) setKnowledgePointPickerOpen(view, false);
}

function pointAction(text, className, action) {
    const button = knowledgePointButton(text, action);
    button.className = className;
    return button;
}
function pointIcon(name) {
    const icon = knowledgePointNode('i', '', 'fa-solid fa-' + name);
    icon.setAttribute('aria-hidden', 'true');
    return icon;
}

// A document card owns its labels and version checks. Mount only the active
// picker, even when there are hundreds of cards in the import workspace.
function openCardKnowledgePointPicker(toggle, card) {
    const current = knowledgePointViews.get('import');
    if (current) {
        setKnowledgePointPickerOpen(current, false);
        if (current.toggle === toggle) return;
    }
    if (!card.current()) return;
    const view = {host: toggle.parentElement, kind: 'import', card, toggle, treeExpanded: new Map(), readStem: card.stem};
    knowledgePointViews.set('import', view);
    buildKnowledgePointPanel(view);
    setKnowledgePointPickerOpen(view, true);
}

function buildKnowledgePointPanel(view) {
    const {host, kind} = view;
    view.annotating = kind === 'edit' || kind === 'import';
    view.picker = knowledgePointNode('div', '', 'mb-kp-picker'); view.picker.id = 'mb-kp-picker-' + kind;
    view.picker.open = false; view.picker.hidden = true;
    view.picker.setAttribute('role', 'dialog');
    view.picker.setAttribute('aria-label', view.annotating ? '编辑考查知识点' : '筛选考查知识点');
    view.toggle.setAttribute('aria-controls', view.picker.id);
    view.toggle.setAttribute('aria-expanded', 'false');
    view.toggle.setAttribute('aria-haspopup', 'dialog');
    const panel = knowledgePointNode('div', '', 'mb-kp-panel');
    view.panel = panel;
    view.picker.append(panel);
    const tools = knowledgePointNode('div', '', 'mb-kp-tools');
    const searchRow = knowledgePointNode('div', '', 'mb-kp-search-row');
    const searchBox = knowledgePointNode('label', '', 'mb-kp-search');
    view.search = document.createElement('input'); view.search.type = 'search';
    view.search.placeholder = '名称、别名或 #编码';
    view.search.dataset.tooltip = '用空格组合关键词，如“等比 通项”';
    view.search.autocomplete = 'off';
    view.search.setAttribute('aria-label', '搜索知识点，空格分隔多个词，井号加完整编码精确查找');
    view.search.addEventListener('input', () => {
        view.query = view.search.value;
        view.reviewing = false;
        view.page = 0; view.options.scrollTop = 0;
        renderKnowledgePointOptions(view);
    });
    searchBox.append(pointIcon('magnifying-glass'), view.search);
    view.stem = knowledgePointNode('div', '', 'mb-kp-stem');
    view.stem.id = view.picker.id + '-stem';
    view.stemToggle = pointAction('题干', 'mb-kp-stem-toggle', () => {
        view.stem.hidden = !view.stem.hidden;
        view.stemToggle.setAttribute('aria-expanded', String(!view.stem.hidden));
        if (!view.stem.hidden) renderQuestionPreviewContent(view.stem, view.readStem());
    });
    view.stemToggle.setAttribute('aria-controls', view.stem.id);
    view.done = pointAction('完成', 'mb-kp-done', () => closeKnowledgePointPicker(view));
    view.done.setAttribute('aria-label', '完成选择并收起知识点面板');
    searchRow.append(searchBox, view.stemToggle, view.done);
    const tabs = knowledgePointNode('div', '', 'mb-kp-tabs');
    function chooseScope(scope) {
        view.reviewing = false; view.scope = scope; view.query = '';
        view.page = 0; view.options.scrollTop = 0;
        renderKnowledgePointOptions(view);
    }
    view.current = pointAction('本节推荐', 'mb-kp-tab', () => chooseScope('current'));
    view.global = pointAction('全库目录', 'mb-kp-tab', () => chooseScope('global'));
    view.review = pointAction('', 'mb-kp-tab mb-kp-review', () => {
        view.reviewing = !view.reviewing;
        renderKnowledgePointOptions(view);
    });
    tabs.append(view.current, view.global, view.review);
    view.info = knowledgePointNode('div', '', 'mb-kp-info');
    view.info.setAttribute('role', 'status');
    tabs.append(view.info);
    tools.append(searchRow, tabs);
    view.options = knowledgePointNode('div', '', 'mb-kp-options');
    view.pager = knowledgePointNode('div', '', 'mb-kp-pager');
    const page = step => {
        view.page += step; view.options.scrollTop = 0;
        renderKnowledgePointOptions(view);
        if (document.activeElement?.disabled) view.search.focus({preventScroll:true});
    };
    view.previous = pointAction('上一组', 'mb-kp-page', () => page(-1));
    view.pageLabel = knowledgePointNode('span');
    view.next = pointAction('下一组', 'mb-kp-page', () => page(1));
    view.pager.append(view.previous, view.pageLabel, view.next);
    const candidates = knowledgePointNode('div', '', 'mb-kp-candidates');
    candidates.append(tools, view.stem, view.options, view.pager);
    panel.append(candidates);
    view.summary = knowledgePointNode('div', '', 'mb-kp-summary');
    view.summary.setAttribute('aria-live','polite');
    view.list = knowledgePointNode('div', '', 'mb-kp-list');
    view.undoButton = pointAction('撤销移除', 'mb-kp-undo', () => {
        if (!view.undo || !view.undo.valid()) return;
        const restore = view.undo.restore;
        view.undo = null; restore();
        view.search.focus({preventScroll:true});
    });
    const title = knowledgePointNode('div', '', 'mb-kp-summary-row');
    title.append(view.summary, view.undoButton);
    view.reviewPanel = knowledgePointNode('div', '', 'mb-kp-review-panel');
    view.reviewPanel.append(title, view.list);
    if (view.annotating) {
        view.reviewPanel.append(knowledgePointNode('p',
            view.card ? '完成后回到题卡，随题目导入。' : '完成后回到分类信息，随题目保存。', 'mb-kp-note'));
    }
    panel.append(view.reviewPanel);
    if (!view.annotating) {
        const controls = knowledgePointNode('div', '', 'mb-kp-filter-controls');
        [['knowledge_point_mode', '匹配方式', [['any','任意一个'],['all','同时包含全部']]],
            ['knowledge_point_role', '考查作用', [['main','主要考查'],['all','包括辅助']]]].forEach(([key, title, options]) => {
                const label = knowledgePointNode('label', title); const select = document.createElement('select');
                select.className = 'glass-select'; select.setAttribute('aria-label', title);
                options.forEach(([value, text]) => { const option = knowledgePointNode('option', text); option.value = value; select.append(option); });
                select.addEventListener('change', () => updateKnowledgePointFilter(kind, {[key]: select.value}));
                view[key] = select; label.append(select); controls.append(label);
            });
        const unlabelled = knowledgePointNode('label', '', 'mb-kp-check');
        view.unlabeled = document.createElement('input'); view.unlabeled.type = 'checkbox';
        view.unlabeled.addEventListener('change', () => updateKnowledgePointFilter(kind,
            {knowledge_point_unlabeled: view.unlabeled.checked, ...(view.unlabeled.checked ? {knowledge_point_codes: []} : {})}));
        unlabelled.append(view.unlabeled, knowledgePointNode('span','未标注')); controls.append(unlabelled); view.controls = controls;
        panel.append(controls);
    }
    view.picker.addEventListener('keydown', event => navigateKnowledgePoints(view, event));
    (host.closest('[role="dialog"]') || document.body).append(view.picker);
}

function mountKnowledgePointPicker(kind, host) {
    if (!host) return;
    const old = knowledgePointViews.get(kind);
    if (old?.host === host && host.childNodes.length) { renderKnowledgePointPicker(kind); return; }
    old?.picker.remove();
    const view = {host, kind, menuCode: '', treeExpanded: old?.treeExpanded || new Map()};
    host.replaceChildren();
    host.classList.add('mb-knowledge-point-field');
    host.classList.toggle('mb-kp-edit', kind === 'edit');
    host.classList.remove('mb-kp-open', 'mb-kp-create-open');
    const header = knowledgePointNode('div', '', 'mb-kp-header');
    const heading = knowledgePointNode('div', '知识点', 'mb-kp-heading');
    view.selected = knowledgePointNode('div', '', 'mb-kp-selected');
    view.selected.setAttribute('aria-live', 'polite');
    view.menu = knowledgePointNode('div', '', 'mb-kp-menu');
    view.menu.hidden = true;
    view.toggle = knowledgePointButton(kind === 'edit' ? '选择知识点' : '选择／设置', () => setKnowledgePointPickerOpen(view, view.picker.hidden));
    view.toggle.classList.add('mb-kp-toggle');
    view.toggle.prepend(pointIcon('plus'));
    header.append(heading, view.toggle, view.selected); host.append(header);
    buildKnowledgePointPanel(view);
    host.append(view.menu);
    if (kind === 'edit') {
        view.readStem = () => document.getElementById('editContent').value;
        view.aiClassify = knowledgePointButton('AI 分类', () => { window.openClassifyModal(); window.runAIClassify(); });
        view.aiClassify.setAttribute('data-tooltip', '使用同一分类模型分析教材定位、题型与知识点');
        header.insertBefore(view.aiClassify, view.selected);
        view.aiClassify.disabled = Boolean(KnowledgePointState.busy);
        const create = document.createElement('details'); create.className = 'mb-kp-create'; create.append(knowledgePointNode('summary','自定义知识点'));
        create.addEventListener('toggle', () => host.classList.toggle('mb-kp-create-open', create.open));
        const nameLabel = knowledgePointNode('label','知识点名称'); view.createName = document.createElement('input'); view.createName.className = 'glass-input'; nameLabel.append(view.createName);
        const aliasLabel = knowledgePointNode('label','别名（每行一个，可不填）'); view.createAliases = document.createElement('textarea'); view.createAliases.className = 'glass-input'; view.createAliases.rows = 2; aliasLabel.append(view.createAliases);
        const pathLabel = knowledgePointNode('label', '', 'mb-kp-check'); view.createPath = document.createElement('input'); view.createPath.type = 'checkbox';
        pathLabel.append(view.createPath, knowledgePointNode('span','关联当前教材位置（可选）'));
        view.createError = knowledgePointNode('div', '', 'mb-kp-info'); view.createError.setAttribute('role','alert');
        view.createButton = knowledgePointButton('新增并选用', () => createEditorKnowledgePoint(view));
        create.append(nameLabel, aliasLabel, pathLabel, view.createError, view.createButton); host.insertBefore(create, view.menu);
    }
    knowledgePointViews.set(kind, view); renderKnowledgePointPicker(kind);
}

function knowledgePointMatchesQuery(point, query) {
    return knowledgePointQueryRank(point, query) >= 0;
}
// Search only public names. Codes (including source aliases) require # and
// a complete match. Whitespace joins terms without interpreting a regexp.
function knowledgePointQueryRank(point, query) {
    if (query.startsWith('#')) {
        const code = query.slice(1).trim();
        return [point.code, ...(Array.isArray(point.source_codes) ? point.source_codes : [])]
            .some(value => typeof value === 'string' && value.toLowerCase() === code) ? 0 : -1;
    }
    const name = point.name.toLowerCase();
    if (name === query) return 0;
    if (name.startsWith(query)) return 1;
    if (name.includes(query)) return 2;
    const terms = query.split(/\s+/);
    if (terms.every(term => name.includes(term))) return 3;
    const aliases = [point.original_name || '', ...(Array.isArray(point.aliases) ? point.aliases : [])]
        .map(value => String(value).toLowerCase());
    if (aliases.includes(query)) return 1;
    return terms.every(term => name.includes(term) || aliases.some(value => value.includes(term))) ? 4 : -1;
}

function pointSearchResults(items, query, recommended, isLocal) {
    if (!query) return recommended ? items.filter(isLocal) : items;
    return items.map(point => ({point, rank: knowledgePointQueryRank(point, query)}))
        .filter(hit => hit.rank >= 0)
        .map(hit => ({...hit, local: isLocal(hit.point)}))
        .sort((a, b) => a.rank - b.rank || Number(b.local) - Number(a.local))
        .map(hit => hit.point);
}
// Curriculum paths are recommendations, not selectable parent points. Keep
// their real version and directory order, and discard only redundant parent
// mappings for the same point; a point can still appear in several leaf paths.
function buildKnowledgePointTree(items, version, curriculum = {}, hierarchy = []) {
    const makeBranch = (label, path, order = Number.MAX_SAFE_INTEGER) => ({label, path,
        key: JSON.stringify([version, ...path]), order, children: new Map(), points: new Map()});
    const root = makeBranch('', []);
    const numberOf = label => String(label).match(/^(\d+(?:\.\d+)+)(?:\s|$)/)?.[1] || '';
    const ensure = (parent, label, order = Number.MAX_SAFE_INTEGER) => {
        if (!parent.children.has(label)) parent.children.set(label, makeBranch(label, [...parent.path, label], order));
        return parent.children.get(label);
    };
    const books = Object.keys(curriculum || {});
    const at = (values, value) => { const index = values.indexOf(value); return index < 0 ? Number.MAX_SAFE_INTEGER : index; };
    const sectionHierarchy = new Map((Array.isArray(hierarchy) ? hierarchy : []).map(row =>
        [JSON.stringify([row.compulsory,row.chapter,row.knowledge]),row.ancestors]));
    const ancestorsOf = path => sectionHierarchy.get(JSON.stringify([path.compulsory,path.chapter,path.knowledge]));
    (Array.isArray(items) ? items : []).forEach(point => {
        if (!point || typeof point.code !== 'string' || typeof point.name !== 'string') return;
        const paths = (Array.isArray(point.curriculum_paths) ? point.curriculum_paths : []).filter(path =>
            path && path.version_code === version && typeof path.compulsory === 'string' && path.compulsory
            && typeof path.chapter === 'string' && path.chapter);
        const specific = paths.filter(path => !paths.some(other => other !== path
            && other.compulsory === path.compulsory && other.chapter === path.chapter
            && ((!path.knowledge && other.knowledge)
                || (path.knowledge && path.knowledge === other.knowledge && path.level === 'parent' && other.level === 'leaf')
                || (path.knowledge && ancestorsOf(other)?.includes(path.knowledge)))));
        if (!specific.length) {
            ensure(root, '未关联当前教材').points.set(point.code, point);
            return;
        }
        specific.forEach(path => {
            const chapters = curriculum?.[path.compulsory] || {};
            let branch = ensure(root, path.compulsory, at(books, path.compulsory));
            branch = ensure(branch, path.chapter, at(Object.keys(chapters), path.chapter));
            if (path.knowledge) {
                const sections = Array.isArray(chapters[path.chapter]) ? chapters[path.chapter] : [];
                const ancestors = ancestorsOf(path);
                (ancestors || []).forEach(ancestor => { branch = ensure(branch, ancestor, at(sections, ancestor)); });
                branch = ensure(branch, path.knowledge, at(sections, path.knowledge));
                const sectionNumber = numberOf(path.knowledge);
                const referenceNumber = numberOf(path.reference_section);
                if (!ancestors && path.level === 'leaf' && sectionNumber && referenceNumber.startsWith(sectionNumber + '.')) {
                    branch = ensure(branch, path.reference_section);
                }
            }
            branch.points.set(point.code, point);
        });
    });
    const finalize = branch => {
        const codes = new Set(branch.points.keys());
        const children = [...branch.children.values()].sort((left, right) => left.order - right.order
            || left.label.localeCompare(right.label, 'zh-CN', {numeric: true})).map(child => {
                const result = finalize(child); result.codes.forEach(code => codes.add(code)); return result;
            });
        return {...branch, children, points: [...branch.points.values()], codes, count: codes.size};
    };
    return finalize(root).children;
}
function knowledgePointPathMatchesLocation(path, version, location, hierarchy = []) {
    if (!path || path.version_code !== version || path.compulsory !== location.compulsory || path.chapter !== location.chapter) return false;
    if (!location.knowledge || path.knowledge === location.knowledge) return true;
    return (Array.isArray(hierarchy) ? hierarchy : []).some(row => row.compulsory === path.compulsory
        && row.chapter === path.chapter && row.knowledge === path.knowledge && row.ancestors.includes(location.knowledge));
}
function toggleKnowledgePointSelection(view, point) {
    if (view.kind === 'edit') {
        if (KnowledgePointState.busy) return;
        const labels = KnowledgePointState.snapshot();
        const selected = labels.some(item => item.code === point.code);
        if (selected) {
            // Preserve the original label, including AI evidence, order and
            // legacy fields. Never replay over a save, another edit or a new item.
            const revision = KnowledgePointState.revision + 1;
            view.undo = {code: point.code,
                valid: () => !KnowledgePointState.busy && KnowledgePointState.revision === revision,
                restore: () => KnowledgePointState.hydrate(labels)};
            KnowledgePointState.remove(point.code);
        } else if (view.undo?.code === point.code && view.undo.valid()) {
            view.undo.restore();
        } else KnowledgePointState.add({code: point.code, name: point.name});
    } else if (view.card) {
        if (!view.card.current()) return;
        const labels = view.card.read();
        if (labels.some(item => item.code === point.code)) {
            const rest = labels.filter(item => item.code !== point.code);
            view.undo = {code: point.code,
                valid: () => view.card.current() && JSON.stringify(view.card.read()) === JSON.stringify(rest),
                restore: () => view.card.write(labels)};
            view.card.write(rest);
        } else if (view.undo?.code === point.code && view.undo.valid()) {
            view.undo.restore();
        } else view.card.write([...labels, {code:point.code, name:point.name, role:'main', status:'confirmed', origin:'manual'}]);
    } else {
        const selected = KnowledgePointState.filter(view.kind).knowledge_point_codes;
        updateKnowledgePointFilter(view.kind, {knowledge_point_unlabeled: false,
            knowledge_point_codes: selected.includes(point.code) ? selected.filter(code => code !== point.code) : [...selected, point.code]});
    }
}

function knowledgePointOption(view, point, selected, tree = false) {
    const isSelected = selected.has(point.code);
    const choose = () => {
        const focused = option.contains(document.activeElement);
        toggleKnowledgePointSelection(view, point);
        if (focused) {
            const replacement = [...view.options.querySelectorAll('.mb-kp-option')].find(node =>
                node.dataset.code === point.code && node.dataset.treePath === option.dataset.treePath);
            (replacement?.querySelector('input') || replacement || view.search).focus({preventScroll:true});
        }
    };
    const option = tree ? knowledgePointNode('label', '', 'mb-kp-option mb-kp-tree-leaf')
        : pointAction('', 'mb-kp-option', choose);
    option.dataset.kpCode = point.code; option.dataset.code = point.code;
    option.setAttribute('aria-pressed', String(isSelected));
    const locked = view.kind === 'edit' && KnowledgePointState.busy;
    if (tree) {
        const checkbox = document.createElement('input'); checkbox.type = 'checkbox'; checkbox.checked = isSelected;
        checkbox.className = 'mb-kp-tree-checkbox'; checkbox.disabled = locked;
        checkbox.addEventListener('change', choose);
        option.append(checkbox);
    } else {
        option.disabled = locked;
        const check = knowledgePointNode('span', '', 'mb-kp-box');
        if (isSelected) check.append(pointIcon('check'));
        option.append(check);
    }
    const label = knowledgePointNode('span', '', 'mb-kp-option-name');
    const lower = point.name.toLowerCase();
    const query = view.query.trim().toLowerCase();
    if (query && !query.startsWith('#')) {
        const terms = query.split(/\s+/);
        let start = 0;
        // Use text nodes even for highlighted user-defined names.
        while (start < lower.length) {
            const matches = terms.map(term => ({term, at:lower.indexOf(term, start)}))
                .filter(hit => hit.at >= 0).sort((a,b) => a.at - b.at || b.term.length - a.term.length);
            if (!matches.length) break;
            const {term, at} = matches[0];
            label.append(point.name.slice(start, at), knowledgePointNode('mark', point.name.slice(at, at + term.length)));
            start = at + term.length;
        }
        label.append(point.name.slice(start));
        const alias = [point.original_name, ...(point.aliases || [])].find(value =>
            value && terms.some(term => !lower.includes(term) && String(value).toLowerCase().includes(term)));
        if (alias) {
            option.dataset.match = '别名 · ' + alias;
            option.setAttribute('aria-label', point.name + '，匹配别名 ' + alias);
        }
    } else label.textContent = point.name;
    option.append(label);
    return option;
}

function navigateKnowledgePoints(view, event) {
    if (event.isComposing || event.keyCode === 229 || event.altKey || event.ctrlKey || event.metaKey) return;
    const target = event.target;
    if (event.key === 'Tab') {
        const elements = [...view.picker.querySelectorAll('button:enabled,input:enabled,select:enabled,summary')]
            .filter(node => node.getClientRects().length);
        const first = elements[0], last = elements[elements.length - 1];
        if (event.shiftKey ? target === first : target === last) {
            event.preventDefault(); event.stopPropagation();
            (event.shiftKey ? last : first)?.focus();
        }
        return;
    }
    if (view.reviewing || (target !== view.search && !view.options.contains(target))) return;
    const rows = [...view.options.querySelectorAll('button:enabled,input:enabled')];
    if (event.key === 'Enter' && target === view.search && view.query.trim()) {
        event.preventDefault();
        if (rows[0]?.classList.contains('mb-kp-option')) {
            rows[0].click();
            view.search.select();
        }
        return;
    }
    if (event.key !== 'ArrowDown' && event.key !== 'ArrowUp') return;
    event.preventDefault();
    const index = rows.indexOf(target);
    const next = event.key === 'ArrowDown' ? rows[index + 1] : index < 0 ? rows[rows.length - 1] : rows[index - 1];
    (next || view.search).focus();
}
function renderKnowledgePointTree(view, roots, selected, location) {
    const version = knowledgePointVersion();
    const pathKey = JSON.stringify([version, location.compulsory, location.chapter, location.knowledge]);
    const newPath = pathKey !== view.treeLocation;
    if ((newPath || !view.treeExpanded.has(version)) && roots.length && !view.picker.hidden) {
        view.treeLocation = pathKey;
        const expanded = new Set();
        let branches = roots;
        const hierarchy = knowledgePointCatalogCache.get(version)?.hierarchy || [];
        const ancestors = hierarchy.find(row => row.compulsory === location.compulsory && row.chapter === location.chapter
            && row.knowledge === location.knowledge)?.ancestors || [];
        const wanted = [location.compulsory, location.chapter, ...ancestors, location.knowledge];
        // Open the current path initially; with no location, show a first
        // concrete path so the tree immediately includes selectable leaves.
        for (let depth = 0; branches.length; depth += 1) {
            const branch = branches.find(item => item.label === wanted[depth]) || branches[0];
            expanded.add(branch.key); branches = branch.children;
        }
        view.treeExpanded.set(version, expanded);
    }
    const expanded = view.treeExpanded.get(version) || new Set();
    const list = knowledgePointNode('ul', '', 'mb-kp-tree-list');
    list.setAttribute('aria-label','按当前教材查找知识点');
    const appendBranch = (parent, branch, depth) => {
        const row = knowledgePointNode('li', '', 'mb-kp-tree-branch');
        const toggle = pointAction('', 'mb-kp-tree-toggle', () => {
            if (expanded.has(branch.key)) expanded.delete(branch.key); else expanded.add(branch.key);
            const scrollTop = view.options.scrollTop;
            renderKnowledgePointOptions(view); view.options.scrollTop = scrollTop;
            const replacement = [...view.options.querySelectorAll('.mb-kp-tree-toggle')].find(node => node.dataset.treeKey === branch.key);
            replacement?.focus({preventScroll: true});
        });
        toggle.dataset.treeKey = branch.key;
        const picked = [...selected].filter(code => branch.codes.has(code)).length;
        if (picked) toggle.classList.add('has-selected');
        toggle.setAttribute('aria-expanded', String(expanded.has(branch.key)));
        toggle.setAttribute('aria-label', `${branch.label}，${branch.count} 个知识点，已选 ${picked} 项，${expanded.has(branch.key) ? '收起' : '展开'}`);
        toggle.style.setProperty('--mb-kp-tree-depth', String(depth));
        const arrow = knowledgePointNode('i', '', 'fa-solid fa-chevron-right mb-kp-tree-arrow'); arrow.setAttribute('aria-hidden','true');
        toggle.append(arrow, knowledgePointNode('span', branch.label, 'mb-kp-tree-label'),
            knowledgePointNode('span', picked ? '已选 ' + picked + ' / ' + branch.count : String(branch.count), 'mb-kp-tree-count'));
        row.append(toggle);
        if (expanded.has(branch.key)) {
            const group = knowledgePointNode('ul', '', 'mb-kp-tree-list');
            branch.children.forEach(child => appendBranch(group, child, depth + 1));
            branch.points.forEach(point => {
                const leaf = knowledgePointNode('li'); const option = knowledgePointOption(view, point, selected, true);
                option.dataset.treePath = branch.key;
                option.style.setProperty('--mb-kp-tree-depth', String(depth + 1)); leaf.append(option); group.append(leaf);
            });
            row.append(group);
        }
        parent.append(row);
    };
    roots.forEach(branch => appendBranch(list, branch, 0)); view.options.append(list);
}
function pointEvidence(item) {
    const details = document.createElement('details');
    details.className = 'mb-kp-label-details';
    details.append(knowledgePointNode('summary','查看来源与依据'));
    const origin = item.origin;
    const research = origin && typeof origin === 'object' && (origin.source === 'ai_research_candidates' || origin.kind === 'reviewed_research_candidate');
    details.append(knowledgePointNode('p',research ? 'AI研究标注（已接入，可修改）' : origin === 'manual' ? '手动标注' : origin === 'ai_classification' ? 'AI 自动分类（可修改）' : '已有知识点标注'));
    if (Array.isArray(item.scope)) {
        const scope = item.scope.filter(value => typeof value === 'string' || typeof value === 'number').join('、');
        if (scope) details.append(knowledgePointNode('p','范围：' + scope));
    }
    const sourceLabel = new Map([['content','题干'],['analysis','解析'],['answer_markdown','解析'],['review','教师评析'],['review_markdown','教师评析']]).get(item.evidence_source);
    if (typeof item.evidence === 'string' && item.evidence) details.append(knowledgePointNode('p',(sourceLabel ? sourceLabel + '原文：' : '原文证据：') + item.evidence));
    if (typeof item.reason === 'string' && item.reason) details.append(knowledgePointNode('p','标注理由：' + item.reason));
    return details;
}

function renderSelectedPoints(view, labels) {
    const scroll = view.list.scrollTop;
    const open = new Set([...view.list.querySelectorAll('.mb-kp-disclosure[aria-expanded="true"]')]
        .map(item => item.parentElement.dataset.code));
    const busy = view.kind === 'edit' && KnowledgePointState.busy;
    const count = labels.length;
    view.review.textContent = '已选 ' + count;
    const main = labels.filter(item => item.role === 'main').length;
    view.summary.replaceChildren(knowledgePointNode('strong', '已选 ' + count + ' 项'));
    if (view.annotating && count) view.summary.append(knowledgePointNode('span', '主要 ' + main + ' · 辅助 ' + (count - main)));
    if (view.undo && !view.undo.valid()) view.undo = null;
    view.undoButton.hidden = !view.undo;
    view.list.replaceChildren();
    for (const [index, item] of labels.entries()) {
        const row = knowledgePointNode('div', '', 'mb-kp-choice');
        row.dataset.code = item.code;
        const name = item.name || knowledgePointName(item.code);
        const title = knowledgePointNode('span', name, 'mb-kp-choice-name');
        if (view.annotating) {
            const evidence = knowledgePointNode('div', '', 'mb-kp-label-details');
            evidence.id = view.picker.id + '-evidence-' + index;
            evidence.hidden = !open.has(item.code);
            evidence.append(...pointEvidence(item).querySelectorAll('p'));
            const disclosure = pointAction('', 'mb-kp-disclosure', () => {
                evidence.hidden = !evidence.hidden;
                disclosure.setAttribute('aria-expanded', String(!evidence.hidden));
            });
            disclosure.append(pointIcon('chevron-right'), title);
            disclosure.setAttribute('aria-expanded', String(!evidence.hidden));
            disclosure.setAttribute('aria-controls', evidence.id);
            disclosure.setAttribute('aria-label', name + '，查看来源与依据');
            disclosure.dataset.tooltip = '查看来源与依据';
            const roles = knowledgePointNode('div', '', 'mb-kp-roles');
            roles.setAttribute('role', 'group'); roles.setAttribute('aria-label', name + '的考查作用');
            for (const [role, short, full] of [['main','主要','主要考查'], ['auxiliary','辅助','辅助涉及']]) {
                const button = pointAction(short, 'mb-kp-role', () => {
                    if (item.role === role) return;
                    if (view.card) {
                        if (!view.card.current()) return;
                        view.card.write(view.card.read().map(point => point.code === item.code ? {...point, role} : point));
                    } else if (!KnowledgePointState.busy) KnowledgePointState.setRole(item.code, role);
                    view.list.children[index]?.querySelector('[aria-pressed="true"]')?.focus({preventScroll:true});
                });
                button.disabled = busy;
                button.setAttribute('aria-label', name + '，' + full);
                button.setAttribute('aria-pressed', String(item.role === role));
                roles.append(button);
            }
            row.append(disclosure, roles, evidence);
        } else row.append(title);
        const remove = pointAction('', 'mb-kp-remove', () => {
            toggleKnowledgePointSelection(view, item);
            const next = view.list.children[Math.min(index, view.list.children.length - 1)];
            (next?.querySelector('.mb-kp-remove') || (view.undo ? view.undoButton : view.search)).focus({preventScroll:true});
        });
        remove.append(pointIcon('xmark'));
        remove.setAttribute('aria-label', '移除知识点 ' + name);
        remove.disabled = busy;
        row.append(remove); view.list.append(row);
    }
    if (!count) {
        const unlabeled = !view.annotating && view.unlabeled.checked;
        view.list.append(knowledgePointNode('p', unlabeled ? '当前只看未标注知识点的题目。' :
            view.annotating ? '勾选后可在这里调整主辅、查看依据。' : '尚未选择知识点。', 'mb-kp-empty'));
    }
    view.list.scrollTop = scroll;
}

const POINT_PAGE_SIZE = 36;
function syncPointTabs(view) {
    const tree = view.options.classList.contains('mb-kp-tree');
    const review = view.reviewing;
    view.panel.classList.toggle('is-reviewing', review);
    view.review.setAttribute('aria-pressed', String(review));
    view.current.setAttribute('aria-pressed', String(!review && !tree && !view.query.trim()));
    view.global.setAttribute('aria-pressed', String(!review && (tree || Boolean(view.query.trim()))));
}
function renderKnowledgePointOptions(view) {
    if (view.picker.hidden) return;
    if (!view.host.isConnected || (view.card && !view.card.current())) {
        setKnowledgePointPickerOpen(view, false);
        return;
    }
    const version = knowledgePointVersion();
    const entry = knowledgePointCatalogCache.get(version);
    const location = view.card ? view.card.location() : currentKnowledgePointLocation(view.kind);
    view.current.disabled = !location.compulsory || !location.chapter;
    view.current.textContent = location.chapter && !location.knowledge ? '本章推荐' : '本节推荐';
    view.current.dataset.tooltip = view.current.disabled ? '先选择教材章节即可查看推荐' : location.knowledge || location.chapter;
    if (view.search.value !== view.query) view.search.value = view.query;
    const query = view.query.trim().toLowerCase();
    const recommended = view.scope === 'current' && !query && !view.current.disabled;
    const tree = !recommended && !query;
    const isLocal = point => !view.current.disabled && (point.curriculum_paths || []).some(path =>
        knowledgePointPathMatchesLocation(path, version, location, entry?.hierarchy));
    const candidates = pointSearchResults(entry?.items || [], query, recommended, isLocal);
    if (recommended && location.knowledge) {
        // Only order the already mapped suggestions. Never infer new paths.
        const topic = location.knowledge.replace(/^[\d.]+\s+/, '').trim();
        const priority = point => point.name.startsWith(topic) ? 0 : point.name.includes(topic) ? 1 : 2;
        candidates.sort((a,b) => priority(a) - priority(b) || a.name.length - b.name.length);
    }
    const pages = tree ? 1 : Math.max(1, Math.ceil(candidates.length / POINT_PAGE_SIZE));
    view.page = Math.max(0, Math.min(view.page, pages - 1));
    const scrollTop = view.options.scrollTop;
    const labels = view.card ? view.card.read() : view.kind === 'edit' ? KnowledgePointState.snapshot()
        : KnowledgePointState.filter(view.kind).knowledge_point_codes.map(code => ({code}));
    const selected = new Set(labels.map(item => item.code));
    view.info.replaceChildren(); view.options.replaceChildren();
    view.options.classList.toggle('mb-kp-tree', tree);
    syncPointTabs(view);
    view.panel.classList.toggle('is-compact', !view.annotating && !tree && !view.reviewing);
    renderSelectedPoints(view, labels);
    if (entry?.error) {
        view.info.append(knowledgePointButton('重试', () => loadKnowledgePointCatalog(true).catch(() => {})));
        view.options.append(knowledgePointNode('p',entry.error,'mb-kp-empty'));
    } else if (!entry?.ready) view.info.textContent = '加载中…';
    else if (tree) {
        const collapse = pointAction('全部收起','mb-kp-collapse', () => {
            view.treeExpanded.set(version, new Set()); view.options.scrollTop = 0;
            renderKnowledgePointOptions(view);
            view.info.querySelector('button')?.focus({preventScroll:true});
        });
        view.info.append(collapse);
    } else view.info.textContent = candidates.length + ' 项';
    if (tree && entry?.items.length) {
        // Only the open panel needs a tree. Invalidate with the catalog or
        // curriculum object so a redraw never reuses another edition's paths.
        const curriculum = window.systemMetadata?.curriculum;
        if (!entry.tree || entry.curriculum !== curriculum) {
            entry.tree = buildKnowledgePointTree(entry.items, version, curriculum || {}, entry.hierarchy);
            entry.curriculum = curriculum;
        }
        renderKnowledgePointTree(view, entry.tree, selected, location);
    } else candidates.slice(view.page * POINT_PAGE_SIZE, (view.page + 1) * POINT_PAGE_SIZE)
        .forEach(point => view.options.append(knowledgePointOption(view, point, selected)));
    if (entry?.ready && !candidates.length) {
        const empty = knowledgePointNode('div', '', 'mb-kp-empty');
        empty.append(knowledgePointNode('p', query ? '未找到匹配的知识点。' :
            recommended ? '当前教材位置暂无推荐。' : '暂无可选知识点。'));
        if (query || recommended) empty.append(pointAction(query ? '清空搜索' : '浏览全库目录', 'mb-kp-retry', () => {
            if (query) {
                view.search.value = ''; view.search.dispatchEvent(new Event('input')); view.search.focus();
            } else view.global.click();
        }));
        view.options.append(empty);
    }
    view.pager.hidden = pages <= 1; view.previous.disabled = view.page === 0; view.next.disabled = view.page === pages - 1;
    view.pageLabel.textContent = (view.page + 1) + ' / ' + pages;
    view.options.scrollTop = scrollTop;
    positionKnowledgePointPicker(view);
}
function renderKnowledgePointPicker(kind) {
    const view = knowledgePointViews.get(kind); if (!view?.host.isConnected) return;
    if (view.card) { renderKnowledgePointOptions(view); return; }
    const previousRoleControl = view.menu.contains(document.activeElement);
    const previousDetails = view.menu.querySelector('details[open]');
    const previousCode = view.menu.dataset.code;
    view.selected.replaceChildren(); view.menu.replaceChildren();
    if (kind === 'edit') {
        if (view.aiClassify) view.aiClassify.disabled = Boolean(KnowledgePointState.busy);
        if (view.editorGeneration !== EditorState.generation) {
            view.menuCode = ''; setKnowledgePointPickerOpen(view, false);
            view.editorGeneration = EditorState.generation;
        }
        const labels = KnowledgePointState.snapshot(); labels.forEach(item => { if (item.name) knowledgePointNames.set(item.code,item.name); });
        labels.forEach(item => {
            const button = knowledgePointButton(item.name || knowledgePointName(item.code), () => {
                if (KnowledgePointState.busy) return;
                view.menuCode = view.menuCode === item.code ? '' : item.code;
                if (view.menuCode) setKnowledgePointPickerOpen(view, false);
                renderKnowledgePointPicker(kind);
            });
            button.dataset.role = item.role;
            button.dataset.code = item.code;
            button.setAttribute('aria-label',(item.name || knowledgePointName(item.code)) + '，' + (item.role === 'auxiliary' ? '辅助涉及' : '主要考查') + '，编辑');
            button.setAttribute('aria-expanded',String(view.menuCode === item.code)); button.disabled = Boolean(KnowledgePointState.busy); view.selected.append(button);
        });
        const menuItem = labels.find(item => item.code === view.menuCode);
        view.menu.hidden = !menuItem;
        if (menuItem) {
            view.menu.append(knowledgePointNode('span',menuItem.name || knowledgePointName(menuItem.code)));
            const select = document.createElement('select'); select.className = 'glass-select'; select.setAttribute('aria-label','知识点考查作用');
            [['main','主要考查'],['auxiliary','辅助涉及']].forEach(([value,text]) => { const option = knowledgePointNode('option',text); option.value = value; select.append(option); });
            select.value = menuItem.role; select.addEventListener('change', () => { if (!KnowledgePointState.busy) KnowledgePointState.setRole(menuItem.code,select.value); });
            view.menu.append(select, knowledgePointButton('移除', () => { if (!KnowledgePointState.busy) { KnowledgePointState.remove(menuItem.code); view.menuCode = ''; } }),
                knowledgePointButton('完成', () => { view.menuCode = ''; renderKnowledgePointPicker(kind); }));
            const evidence = pointEvidence(menuItem);
            view.menu.dataset.code = menuItem.code;
            evidence.open = Boolean(previousDetails && previousCode === menuItem.code);
            view.menu.append(evidence);
            if (previousRoleControl && previousCode === menuItem.code) select.focus({preventScroll:true});
        }
        view.createPath.disabled = !currentKnowledgePointLocation('edit').compulsory || !currentKnowledgePointLocation('edit').chapter;
        if (view.createPath.disabled) view.createPath.checked = false;
    } else {
        const f = KnowledgePointState.filter(kind);
        f.knowledge_point_codes.forEach(code => view.selected.append(knowledgePointButton(knowledgePointName(code) + ' ×', () => updateKnowledgePointFilter(kind,
            {knowledge_point_codes: f.knowledge_point_codes.filter(item => item !== code)}))));
        ['knowledge_point_mode','knowledge_point_role'].forEach(key => { view[key].value = f[key]; });
        view.unlabeled.checked = f.knowledge_point_unlabeled;
    }
    view.selected.querySelectorAll('button').forEach(button => { button.dataset.tooltip = button.textContent; });
    if (!view.selected.childNodes.length) view.selected.append(knowledgePointNode('span',
        kind === 'edit' ? '未选择' : KnowledgePointState.filter(kind).knowledge_point_unlabeled ? '未标注' : '不限','mb-kp-info'));
    renderKnowledgePointOptions(view);
}
function renderKnowledgePointViews() {
    knowledgePointViews.forEach((view, kind) => renderKnowledgePointPicker(kind));
    if (typeof window.renderEditorPaperMeta === 'function') window.renderEditorPaperMeta();
    if (typeof window.renderBankKnowledgePointConditions === 'function') window.renderBankKnowledgePointConditions();
}
async function createEditorKnowledgePoint(view) {
    if (view.createButton.disabled || KnowledgePointState.busy) return;
    const name = view.createName.value.trim(); view.createError.textContent = '';
    if (!name) { view.createError.textContent = '请填写知识点名称。'; return; }
    const version = knowledgePointVersion(); const session = EditorState.snapshot();
    const aliases = view.createAliases.value.split(/\r?\n/).map(value => value.trim()).filter(Boolean);
    const existing = (knowledgePointCatalogCache.get(version)?.items || []).find(point =>
        [point.name, ...(point.aliases || [])].some(value => String(value).trim().toLowerCase() === name.toLowerCase()));
    if (existing) { view.createError.textContent = '目录中已存在该名称或别名，请直接选择：' + existing.name; return; }
    const paths = view.createPath.checked ? [{version_code: version, ...currentKnowledgePointLocation('edit')}] : [];
    view.createButton.disabled = true; view.createButton.setAttribute('aria-busy','true');
    try {
        const response = await fetch('/api/knowledge-points', {method:'POST', headers:{'Content-Type':'application/json'},
            body:JSON.stringify({name, aliases, curriculum_paths: paths, expected_version_code: version})});
        const point = await response.json();
        if (!response.ok || !point || typeof point.code !== 'string') throw new Error(typeof point?.detail === 'string' ? point.detail : '新增知识点失败，请检查名称是否重复。');
        knowledgePointCatalogCache.delete(version); knowledgePointNames.set(point.code,point.name);
        if (EditorState.isCurrent(session) && knowledgePointVersion() === version) {
            KnowledgePointState.add({code:point.code,name:point.name}); view.createName.value = ''; view.createAliases.value = '';
        }
        await loadKnowledgePointCatalog(true);
    } catch (error) { if (EditorState.isCurrent(session)) view.createError.textContent = error.message; }
    finally { view.createButton.disabled = false; view.createButton.removeAttribute('aria-busy'); }
}
function renderKnowledgePointBadges(host, value, f = null, compact = false) {
    if (!host) return;
    const labels = KnowledgePointState.normalize(value); labels.forEach(item => { if (item.name) knowledgePointNames.set(item.code,item.name); });
    const filtered = f?.knowledge_point_codes.length ? KnowledgePointState.matching(labels,f) : labels;
    if (!filtered.length) return;
    const container = knowledgePointNode('div', '', 'mb-kp-badges');
    if (f?.knowledge_point_codes.length) container.append(knowledgePointNode('span','命中考点：','mb-kp-info'));
    (compact ? filtered.slice(0,3) : filtered).forEach(item => container.append(knowledgePointNode('span',
        (item.name || knowledgePointName(item.code)) + ' · ' + (item.role === 'auxiliary' ? '辅助' : '主要'),'mb-kp-badge')));
    if (compact && filtered.length > 3) container.append(knowledgePointNode('span',`+${filtered.length - 3}`,'mb-kp-badge'));
    host.append(container);
}
function renderBankKnowledgePointConditions() {
    const host = document.getElementById('bankKnowledgePointConditions'); if (!host) return;
    host.replaceChildren();
    const f = KnowledgePointState.filter('bank');
    f.knowledge_point_codes.forEach(code => host.append(knowledgePointButton(knowledgePointName(code) + ' ×', () =>
        updateKnowledgePointFilter('bank',{knowledge_point_codes:f.knowledge_point_codes.filter(item => item !== code)}))));
    if (f.knowledge_point_unlabeled) host.append(knowledgePointButton('未标注知识点 ×', () => updateKnowledgePointFilter('bank',{knowledge_point_unlabeled:false})));
    if (f.knowledge_point_codes.length) host.append(knowledgePointNode('span',
        (f.knowledge_point_mode === 'all' ? '同时包含全部' : '包含任意一个') + ' · '
        + (f.knowledge_point_role === 'all' ? '含辅助' : '主要考查'),'mb-kp-info'));
    host.hidden = !host.childNodes.length;
}
window.onEditorKnowledgePointChange = () => {
    renderKnowledgePointPicker('edit');
    if (typeof window.renderEditorPaperMeta === 'function') window.renderEditorPaperMeta();
    if (typeof window.refreshEditorFeedback === 'function') window.refreshEditorFeedback();
};
Object.assign(window,{loadKnowledgePointCatalog, mountKnowledgePointPicker, renderKnowledgePointPicker, renderKnowledgePointViews,
    renderKnowledgePointBadges, knowledgePointName, updateKnowledgePointFilter,
    renderBankKnowledgePointConditions,
    hydrateEditorKnowledgePoints(record) { KnowledgePointState.hydrate(record?.knowledge_points || []); },
    getEditorKnowledgePointsSnapshot() { return KnowledgePointState.snapshot(); }});
document.addEventListener('DOMContentLoaded', () => {
    mountKnowledgePointPicker('edit',document.getElementById('editKnowledgePointPicker'));
    mountKnowledgePointPicker('bank',document.getElementById('bankKnowledgePointPicker'));
    document.getElementById('editPointsFromPreview')?.addEventListener('click', () => {
        openQuestionEditorModal('classification');
        const session = EditorState.snapshot();
        requestAnimationFrame(() => {
            const view = knowledgePointViews.get('edit');
            if (!view?.toggle.getClientRects().length || !EditorState.isCurrent(session)) return;
            view.toggle.scrollIntoView({block:'nearest'});
            setKnowledgePointPickerOpen(view, true);
        });
    });
});
window.addEventListener('pointerdown', event => {
    knowledgePointViews.forEach(view => {
        if (!view.picker.hidden && !view.picker.contains(event.target) && !view.toggle.contains(event.target)) {
            setKnowledgePointPickerOpen(view, false);
        }
    });
}, true);
window.addEventListener('keydown', event => {
    if (event.isComposing || event.keyCode === 229 || (event.key !== 'Escape' && event.key !== 'Esc')) return;
    const view = [...knowledgePointViews.values()].find(item => !item.picker.hidden);
    if (!view) return;
    event.preventDefault(); event.stopImmediatePropagation();
    closeKnowledgePointPicker(view);
}, true);
const repositionKnowledgePointPickers = () => knowledgePointViews.forEach(positionKnowledgePointPicker);
window.addEventListener('resize', repositionKnowledgePointPickers);
window.addEventListener('scroll', repositionKnowledgePointPickers, true);
window.visualViewport?.addEventListener('resize', repositionKnowledgePointPickers);
window.visualViewport?.addEventListener('scroll', repositionKnowledgePointPickers);
