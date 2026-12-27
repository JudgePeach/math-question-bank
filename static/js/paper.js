/**
 * paper.js - 本地化数学题库组卷系统 (Paper Studio)
 * 纯 Vanilla JS + 渐进式级联架构
 * 严禁使用正则后行断言 (?<!...) 和 (?<=...)
 */

(function () {
    'use strict';

    // Local Storage Keys
    const STORAGE_KEY_CART = 'mathbank_paper_cart';
    const STORAGE_KEY_META = 'mathbank_paper_meta';
    const PAPER_STREAM_PAGE_SIZE = 15;
    const PAPER_QUESTION_CACHE_LIMIT = 120;
    const A4_PAGE = Object.freeze({ width: 794, height: 1123, margin: 96 });
    const paperQuestionCacheAccess = new Map();
    let paperViewMode = 'edit';
    const paperLivePreview = {
        enabled: false, draft: null, result: null, failure: null,
        timer: null, compiling: false, retries: 0
    };

    // Global Store State
    window.PaperStore = {
        cart: [], // Array of { id: number, score: number }
        meta: {
            title: '2026年高中数学模拟考试试卷',
            subtitle: '',
            paper_type: 'exam_19',
            section_order: [],
            answer_mode: 'with_questions',
            solution_space_default: '7.0',
            show_notice: true,
            show_secret: true
        },
        filters: {
            compulsory: '',
            chapter: '',
            knowledge: '',
            sub_knowledge: [],
            sub_knowledge_mode: 'any',
            question_type: '',
            difficulty: '',
            keyword: '',
            knowledge_point_codes: [],
            knowledge_point_mode: 'any',
            knowledge_point_role: 'main',
            knowledge_point_status: 'all',
            knowledge_point_unlabeled: false,
            tab: 'all' // 'all' or 'selected'
        },
        isFilterCollapsed: true,
        keywordRules: [],
        aiSelectionPrompt: '',
        aiSelectionLimit: 5,
        aiBlueprint: [],
        aiBlueprintExpanded: false,
        aiReviewPreference: null,
        aiReferenceMode: 'recent_gaokao',
        aiReferenceKey: '',
        aiSelectionBusy: false,
        aiReferenceExams: [],
        aiReferenceLoaded: false,
        aiReferenceLoading: false,
        aiReferenceError: '',
        bankQuestions: [], // Current server-paginated question bank page
        streamPagination: {
            all: { page: 1, total: null, totalPages: 1, loading: false, error: '', retryPage: 1 },
            selected: { page: 1 }
        },
        cartQuestionLoad: {
            loading: false,
            error: '',
            missingIds: [],
            confirmedMissingIds: [],
            failedIds: []
        },
        questionsMap: {}, // qid -> Question Object
        answerCache: Object.create(null), // qid -> full answer_markdown, loaded on demand
        expandedAnswerIds: new Set(),
        answerLoadingIds: new Set(),
        answerErrors: Object.create(null),
        get activeWorkspace() { return document.body.dataset.workspace || 'dashboard'; }
    };

    // Bound complete off-cart questions and answer objects across long paging sessions.
    // The visible page, selected paper and in-flight edits always retain their objects.
    window.prunePaperQuestionCache = function () {
        const store = window.PaperStore;
        const cartIds = new Set(store.cart.map(item => Number(item.id)));
        const protectedIds = new Set(store.bankQuestions.map(question => Number(question.id)));
        store.answerLoadingIds.forEach(qid => protectedIds.add(Number(qid)));
        if (window.EditorState && window.EditorState.questionId) protectedIds.add(Number(window.EditorState.questionId));
        Object.keys(store.questionsMap).forEach(key => {
            const qid = Number(key);
            if (typeof window.hasPendingFigureLayoutWrite === 'function' && window.hasPendingFigureLayoutWrite(qid)) {
                protectedIds.add(qid);
            }
            if (!paperQuestionCacheAccess.has(qid)) paperQuestionCacheAccess.set(qid, true);
        });
        store.bankQuestions.forEach(question => {
            const qid = Number(question.id);
            paperQuestionCacheAccess.delete(qid);
            paperQuestionCacheAccess.set(qid, true);
        });
        let count = Object.keys(store.questionsMap).filter(key => !cartIds.has(Number(key))).length;
        for (const qid of paperQuestionCacheAccess.keys()) {
            if (!store.questionsMap[qid]) {
                paperQuestionCacheAccess.delete(qid);
                continue;
            }
            if (count <= PAPER_QUESTION_CACHE_LIMIT) continue;
            if (cartIds.has(qid) || protectedIds.has(qid)) continue;
            delete store.questionsMap[qid];
            delete store.answerCache[qid];
            delete store.answerErrors[qid];
            store.expandedAnswerIds.delete(qid);
            paperQuestionCacheAccess.delete(qid);
            count -= 1;
        }
    };

    window.applyPaperPreviewZoom = applyPaperPreviewZoom;

    // Load State from LocalStorage
    function loadStateFromStorage() {
        try {
            const rawCart = localStorage.getItem(STORAGE_KEY_CART);
            if (rawCart) {
                window.PaperStore.cart = JSON.parse(rawCart);
            }
        } catch (e) {
            window.PaperStore.cart = [];
        }

        try {
            const rawMeta = localStorage.getItem(STORAGE_KEY_META);
            if (rawMeta) {
                window.PaperStore.meta = Object.assign({}, window.PaperStore.meta, JSON.parse(rawMeta));
            }
        } catch (e) { }

    }

    function saveCartToStorage() {
        try {
            if (window.PaperStore.cart.length === 0) {
                localStorage.removeItem(STORAGE_KEY_CART);
            } else {
                localStorage.setItem(STORAGE_KEY_CART, JSON.stringify(window.PaperStore.cart));
            }
        } catch (e) { }
        const loadState = window.PaperStore.cartQuestionLoad;
        if (loadState) {
            const cartIds = new Set(window.PaperStore.cart
                .map(item => parseInt(item.id, 10))
                .filter(qid => qid > 0));
            const missingIds = getMissingCartQuestionIds();
            loadState.missingIds = missingIds;
            loadState.confirmedMissingIds = (loadState.confirmedMissingIds || [])
                .map(qid => parseInt(qid, 10))
                .filter(qid => cartIds.has(qid));
            loadState.failedIds = (loadState.failedIds || [])
                .map(qid => parseInt(qid, 10))
                .filter(qid => cartIds.has(qid));
            if (missingIds.length === 0
                    && loadState.confirmedMissingIds.length === 0
                    && loadState.failedIds.length === 0) {
                loadState.error = '';
                if (!cartQuestionsLoadPromise) loadState.loading = false;
            } else if (loadState.confirmedMissingIds.length > 0
                    || loadState.failedIds.length > 0) {
                loadState.error = buildCartQuestionLoadError(
                    loadState.confirmedMissingIds,
                    loadState.failedIds
                );
            }
        }
        updateCartBadges();
        if (typeof window.prunePaperQuestionCache === 'function') window.prunePaperQuestionCache();
    }

    function saveMetaToStorage() {
        try {
            localStorage.setItem(STORAGE_KEY_META, JSON.stringify(window.PaperStore.meta));
        } catch (e) { }
    }

    function getQuestionFigAlign(q) {
        const defaultAlign = (window.PaperStore.meta.paper_type === 'quiz') ? 'bottom_right' : 'right';
        if (!q) return defaultAlign;
        if (q.custom_figure_align) return q.custom_figure_align;
        if (q.figure_align_custom && ['right', 'bottom_left', 'center', 'bottom_right'].includes(q.figure_align)) {
            return q.figure_align;
        }
        if (q.figure_align && q.figure_align !== 'right') return q.figure_align;
        return defaultAlign;
    }

    function hasCachedPaperAnswer(qid) {
        return Object.prototype.hasOwnProperty.call(window.PaperStore.answerCache, qid);
    }

    function seedPaperAnswerCache(q) {
        if (!q || !q.id || typeof q.answer_markdown !== 'string') return;
        window.PaperStore.answerCache[q.id] = q.answer_markdown;
        q.has_answer = Boolean(q.answer_markdown.trim());
    }

    let paperAnswerRevision = 0;
    function getPaperReferenceRefreshIds() {
        const ids = new Set(window.PaperStore.expandedAnswerIds);
        if (window.PaperStore.activeWorkspace === 'paper') {
            const visible = window.PaperStore.bankQuestions.concat(window.PaperStore.cart
                .map(item => window.PaperStore.questionsMap[item.id]).filter(Boolean));
            visible.forEach(question => {
                if ((question.question_references || []).some(item => item.field === 'content')) ids.add(question.id);
            });
        }
        return ids;
    }
    function refreshExpandedPaperReferences() {
        paperAnswerRevision += 1;
        Array.from(getPaperReferenceRefreshIds()).forEach(qid => loadPaperQuestionAnswer(qid, true));
    }
    window.addEventListener('focus', refreshExpandedPaperReferences);
    window.addEventListener('mathbank-question-mutated', refreshExpandedPaperReferences);

    async function loadPaperQuestionAnswer(qid, refresh = false) {
        qid = parseInt(qid, 10);
        if (!qid) return;
        if (window.PaperStore.answerLoadingIds.has(qid)) {
            updatePaperQuestionAnswer(qid);
            return;
        }

        const q = window.PaperStore.questionsMap[qid];
        if (q) seedPaperAnswerCache(q);
        if (hasCachedPaperAnswer(qid) && !refresh) {
            updatePaperQuestionAnswer(qid);
            return;
        }

        window.PaperStore.answerLoadingIds.add(qid);
        const requestRevision = paperAnswerRevision;
        delete window.PaperStore.answerErrors[qid];
        updatePaperQuestionAnswer(qid);

        try {
            const response = await fetch(`/api/questions/${qid}`);
            if (!response.ok) throw new Error(`HTTP ${response.status}`);
            const detail = await response.json();
            if (requestRevision !== paperAnswerRevision
                    || (detail.id != null && Number(detail.id) !== qid)) return;
            const answer = typeof detail.answer_markdown === 'string'
                ? detail.answer_markdown
                : '';
            window.PaperStore.answerCache[qid] = answer;
            const currentQuestion = window.PaperStore.questionsMap[qid];
            if (currentQuestion) {
                const oldContentReferences = JSON.stringify((currentQuestion.question_references || [])
                    .filter(item => item.field === 'content'));
                currentQuestion.answer_markdown = answer;
                currentQuestion.question_references = Array.isArray(detail.question_references)
                    ? detail.question_references : [];
                if (typeof detail.content === 'string' && detail.content !== currentQuestion.content) {
                    // A reference refresh cannot overwrite the visible stem.
                    currentQuestion.question_references = currentQuestion.question_references
                        .filter(item => item.field !== 'content');
                }
                currentQuestion.has_answer = Boolean(answer.trim());
                if (oldContentReferences !== JSON.stringify(currentQuestion.question_references.filter(item => item.field === 'content'))) {
                    refreshPaperQuestionReferenceStem(currentQuestion);
                }
            }
        } catch (error) {
            console.error('Load paper question answer error:', error);
            window.PaperStore.answerErrors[qid] = '答案加载失败，请重试。';
        } finally {
            window.PaperStore.answerLoadingIds.delete(qid);
            updatePaperQuestionAnswer(qid);
            if (typeof window.prunePaperQuestionCache === 'function') window.prunePaperQuestionCache();
            if (requestRevision !== paperAnswerRevision && getPaperReferenceRefreshIds().has(qid)) {
                loadPaperQuestionAnswer(qid, true);
            }
        }
    }

    window.togglePaperQuestionAnswer = function (qid) {
        qid = parseInt(qid, 10);
        if (!qid) return;
        if (window.PaperStore.expandedAnswerIds.has(qid)) {
            window.PaperStore.expandedAnswerIds.delete(qid);
            updatePaperQuestionAnswer(qid);
            return;
        }

        window.PaperStore.expandedAnswerIds.add(qid);
        const question = window.PaperStore.questionsMap[qid];
        const references = question && question.question_references;
        loadPaperQuestionAnswer(qid, !Array.isArray(references) || references.length > 0);
    };

    window.retryPaperQuestionAnswer = function (qid) {
        qid = parseInt(qid, 10);
        if (!qid) return;
        delete window.PaperStore.answerErrors[qid];
        delete window.PaperStore.answerCache[qid];
        loadPaperQuestionAnswer(qid);
    };

    window.collapseAllPaperAnswers = function () {
        const expandedIds = Array.from(window.PaperStore.expandedAnswerIds);
        window.PaperStore.expandedAnswerIds.clear();
        expandedIds.forEach(updatePaperQuestionAnswer);
    };

    // Public Cart Helper Functions
    window.isInCart = function (qid) {
        qid = parseInt(qid, 10);
        return window.PaperStore.cart.some(item => item.id === qid);
    };

    window.addToCart = function (qid, score = null) {
        qid = parseInt(qid, 10);
        if (!window.isInCart(qid)) {
            const q = window.PaperStore.questionsMap[qid];
            const defaultScore = q?.question_type === 'detailed_answer' ? 12 : 5;
            window.PaperStore.cart.push({ id: qid, score: normalizePaperScore(score, defaultScore) });
            saveCartToStorage();
            const seqNum = (q && q.seq_num !== undefined) ? q.seq_num : qid;
            if (window.showToast) window.showToast(`已将题目 #${seqNum} 加入试卷`, 'success');
            
            if (window.PaperStore.activeWorkspace === 'paper') {
                refreshCart();
                window.renderPaperCanvas();
            }
        }
    };

    window.removeFromCart = function (qid) {
        qid = parseInt(qid, 10);
        window.PaperStore.cart = window.PaperStore.cart.filter(item => item.id !== qid);
        saveCartToStorage();
        if (window.PaperStore.activeWorkspace === 'paper') {
            refreshCart();
            window.renderPaperCanvas();
        }
        const q = window.PaperStore.questionsMap[qid];
        const seqNum = (q && q.seq_num !== undefined) ? q.seq_num : qid;
        if (window.showToast) window.showToast(`已将题目 #${seqNum} 移出试卷`, 'info');
    };

    window.toggleCart = function (qid, score = null) {
        qid = parseInt(qid, 10);
        if (window.isInCart(qid)) {
            window.removeFromCart(qid);
        } else {
            window.addToCart(qid, score);
        }
    };

    window.clearCart = function () {
        if (confirm('确定要清空已加入试卷的所有题目吗？')) {
            window.PaperStore.cart = [];
            saveCartToStorage();
            if (window.PaperStore.activeWorkspace === 'paper') {
                refreshCart();
                window.renderPaperCanvas();
            }
            if (window.showToast) window.showToast('已清空试卷题目', 'info');
        }
    };

    function updateCartBadges() {
        const count = window.PaperStore.cart.length;
        const present = document.getElementById('studioFromPaper');
        if (present) present.disabled = count === 0;
        const badges = document.querySelectorAll('.paper-cart-badge');
        badges.forEach(b => {
            b.textContent = `${count}题`;
            b.setAttribute('aria-label', `当前试卷已选 ${count} 道题`);
            b.setAttribute('data-tooltip', `当前正在编排的试卷已选 ${count} 道题`);
            if (count > 0) {
                b.classList.remove('hidden');
            } else {
                b.classList.add('hidden');
            }
        });
    }

    const paperMobileViewport = window.matchMedia('(max-width: 960px)');

    window.setPaperMobilePane = function (pane) {
        const target = pane === 'preview' ? 'preview' : 'questions';
        if (target === 'preview' && paperMobileViewport.matches) {
            setPaperFiltersOpen(false);
        }
        const body = document.querySelector('.paper-studio-body');
        body.dataset.mobilePane = target;
        body.closest('.paper-studio-frame').dataset.mobilePane = target;
        document.querySelectorAll('.paper-mobile-switch [role="tab"]').forEach(tab => {
            const selected = tab.dataset.paperPane === target;
            tab.setAttribute('aria-selected', String(selected));
            tab.tabIndex = selected ? 0 : -1;
        });
        window.dispatchEvent(new Event('resize'));
    };

    function initPaperMobileTabs() {
        const tablist = document.querySelector('.paper-mobile-switch');
        if (!tablist) return;
        const tabs = Array.from(tablist.querySelectorAll('[role="tab"]'));

        function syncPanelRoles() {
            tabs.forEach(tab => {
                const panel = document.getElementById(tab.getAttribute('aria-controls'));
                if (!panel) return;
                if (paperMobileViewport.matches) {
                    panel.setAttribute('role', 'tabpanel');
                    panel.setAttribute('aria-labelledby', tab.id);
                } else {
                    panel.removeAttribute('role');
                    panel.removeAttribute('aria-labelledby');
                }
            });
        }

        tablist.addEventListener('keydown', event => {
            const index = tabs.indexOf(event.target);
            if (index < 0) return;
            const destinations = { Home: 0, End: tabs.length - 1 };
            const offset = event.key === 'ArrowLeft' ? -1 : 1;
            const nextIndex = event.key === 'ArrowLeft' || event.key === 'ArrowRight'
                ? (index + offset + tabs.length) % tabs.length : destinations[event.key];
            if (!Number.isInteger(nextIndex)) return;
            event.preventDefault();
            const tab = tabs[nextIndex];
            window.setPaperMobilePane(tab.dataset.paperPane);
            tab.focus();
        });
        syncPanelRoles();
        if (paperMobileViewport.addEventListener) paperMobileViewport.addEventListener('change', syncPanelRoles);
        else paperMobileViewport.addListener(syncPanelRoles);
    }

    function initPaperSplitResizer() {
        const workspaceBody = document.querySelector('.paper-studio-body');
        const library = document.querySelector('.paper-library-column');
        const preview = document.querySelector('.paper-preview-column');
        const resizer = document.getElementById('paperSplitResizer');
        if (!workspaceBody || !library || !preview || !resizer) return;

        const minRatio = Number(resizer.getAttribute('aria-valuemin')) || 36;
        const maxRatio = Number(resizer.getAttribute('aria-valuemax')) || 66;
        const defaultRatio = 45;
        let isDragging = false;

        function setPaperSplitRatio(value, { notify = false } = {}) {
            const ratio = Math.min(maxRatio, Math.max(minRatio, Number(value) || defaultRatio));
            workspaceBody.style.setProperty('--paper-library-track', `${ratio}fr`);
            workspaceBody.style.setProperty('--paper-preview-track', `${100 - ratio}fr`);
            resizer.setAttribute('aria-valuenow', String(Math.round(ratio)));
            if (notify) window.dispatchEvent(new Event('resize'));
            return ratio;
        }

        function ratioFromPointer(clientX) {
            const libraryRect = library.getBoundingClientRect();
            const previewRect = preview.getBoundingClientRect();
            const dividerWidth = resizer.getBoundingClientRect().width;
            const availableWidth = Math.max(1, previewRect.right - libraryRect.left - dividerWidth);
            const desiredLibraryWidth = clientX - libraryRect.left - dividerWidth / 2;
            return desiredLibraryWidth / availableWidth * 100;
        }

        function finishDragging(event) {
            if (!isDragging) return;
            isDragging = false;
            resizer.classList.remove('is-dragging');
            document.body.style.cursor = '';
            document.body.classList.remove('select-none');
            if (event && resizer.hasPointerCapture && resizer.hasPointerCapture(event.pointerId)) {
                resizer.releasePointerCapture(event.pointerId);
            }
            window.dispatchEvent(new Event('resize'));
        }

        resizer.addEventListener('pointerdown', event => {
            if (window.matchMedia('(max-width: 960px)').matches) return;
            event.preventDefault();
            isDragging = true;
            resizer.classList.add('is-dragging');
            document.body.style.cursor = 'col-resize';
            document.body.classList.add('select-none');
            if (resizer.setPointerCapture) resizer.setPointerCapture(event.pointerId);
            setPaperSplitRatio(ratioFromPointer(event.clientX));
        });

        resizer.addEventListener('pointermove', event => {
            if (!isDragging) return;
            event.preventDefault();
            setPaperSplitRatio(ratioFromPointer(event.clientX));
        });

        resizer.addEventListener('pointerup', finishDragging);
        resizer.addEventListener('pointercancel', finishDragging);

        resizer.addEventListener('keydown', event => {
            if (!['ArrowLeft', 'ArrowRight', 'Home'].includes(event.key)) return;
            event.preventDefault();
            const currentRatio = Number(resizer.getAttribute('aria-valuenow')) || defaultRatio;
            const nextRatio = event.key === 'Home'
                ? defaultRatio
                : currentRatio + (event.key === 'ArrowLeft' ? -2 : 2);
            setPaperSplitRatio(nextRatio, { notify: true });
        });

        resizer.addEventListener('dblclick', () => {
            setPaperSplitRatio(defaultRatio, { notify: true });
        });

        setPaperSplitRatio(defaultRatio);
        window.setPaperSplitRatio = setPaperSplitRatio;
    }

    function paperFilterCount() {
        const f = window.PaperStore.filters;
        const points = KnowledgePointState.filter('paper');
        return ['compulsory', 'chapter', 'knowledge', 'question_type', 'difficulty'].filter(key => f[key]).length
            + activePaperSearchRules().length + (f.sub_knowledge?.length ? 1 : 0)
            + (points.knowledge_point_codes?.length || points.knowledge_point_unlabeled ? 1 : 0);
    }

    function refreshPaperFilterSummary() {
        const count = paperFilterCount();
        const collapsed = window.PaperStore.isFilterCollapsed;
        const label = document.getElementById('paperFilterToggleTxt');
        const button = document.getElementById('togglePaperFilterBtn');
        if (label) label.textContent = count ? `筛选 (${count})` : '筛选';
        if (button) button.setAttribute('aria-expanded', String(!collapsed));
        const summary = document.getElementById('paperFilterConditions');
        if (!summary) return;
        summary.hidden = !activePaperSearchRules().length;
        summary.replaceChildren();
        if (!summary.hidden) {
            readQuestionSearchRows(document.getElementById('paperSearchRules')).forEach(({row, label, operator, keyword}) => {
                if (!keyword.trim()) return;
                const exclude = operator === 'exclude';
                const title = `${label}${exclude ? '排除' : '包含'}「${keyword.trim()}」`;
                summary.append(createQuestionFilterChip(title, () => row.querySelector('button').click(), exclude));
            });
        }
        fitPaperFilterPopover();
    }

    function fitPaperFilterPopover() {
        fitQuestionFilterPopover('paperAdvancedFilters', 'paperWorkspaceSection', '.paper-library-column');
    }

    function setPaperFiltersOpen(open, restoreFocus = false) {
        if (window.PaperStore.isFilterCollapsed === !open) return;
        window.PaperStore.isFilterCollapsed = !open;
        const panel = document.getElementById('paperAdvancedFilters');
        if (panel) panel.hidden = !open;
        refreshPaperFilterSummary();
        if (open) panel?.focus({preventScroll: true});
        else {
            const picker = knowledgePointViews.get('paper');
            if (picker?.open) setKnowledgePointPickerOpen(picker, false);
            if (restoreFocus) document.getElementById('togglePaperFilterBtn')?.focus({preventScroll: true});
        }
    }

    window.togglePaperFilterBar = function () {
        const open = window.PaperStore.isFilterCollapsed;
        if (open) {
            window.syncPaperConfiguration('meta', false);
            window.syncPaperConfiguration('ai', false);
        }
        setPaperFiltersOpen(open, !open);
    };
    window.closePaperFilterPopover = function (restoreFocus = true) {
        setPaperFiltersOpen(false, restoreFocus);
    };
    bindQuestionFilterPopover('paperAdvancedFilters',
        '#paperAdvancedFilters, #togglePaperFilterBtn, #paperFilterConditions, #mb-kp-picker-paper',
        restoreFocus => setPaperFiltersOpen(false, restoreFocus), fitPaperFilterPopover);
    window.togglePaperConfiguration = function (kind) {
        const meta = kind === 'meta';
        const panel = document.getElementById(meta ? 'paperMetaDetails' : 'paperAiDetails');
        if (!panel) return;
        window.syncPaperConfiguration(kind, panel.hidden);
    };
    window.syncPaperConfiguration = function (kind, open) {
        const meta = kind === 'meta';
        if (open) {
            setPaperFiltersOpen(false);
            window.syncPaperConfiguration(meta ? 'ai' : 'meta', false);
        }
        window.PaperStore[meta ? 'isMetaExpanded' : 'isAiExpanded'] = open;
        const panel = document.getElementById(meta ? 'paperMetaDetails' : 'paperAiDetails');
        if (panel) panel.hidden = !open;
        document.getElementById(meta ? 'togglePaperMetaBtn' : 'togglePaperAiBtn')?.setAttribute('aria-expanded', String(open));
        if (!meta && open) window.loadPaperReferenceExams();
    };
    window.clearPaperFilters = function () {
        Object.assign(window.PaperStore.filters, {compulsory:'', chapter:'', knowledge:'', sub_knowledge:[], sub_knowledge_mode:'any', question_type:'', difficulty:''});
        window.PaperStore.keywordRules = [];
        KnowledgePointState.setFilter('paper', {knowledge_point_codes:[], knowledge_point_mode:'any', knowledge_point_role:'main',
            knowledge_point_status:'all', knowledge_point_unlabeled:false});
        renderPart2FilterSection();
        reloadPaperFilterResults(true);
    };
    window.onPaperCurriculumChanged = function () {
        clearTimeout(filterDebounceTimer);
        cancelBankQuestionsFetch();
        const f = window.PaperStore.filters;
        Object.assign(f, {compulsory:'', chapter:'', knowledge:'', sub_knowledge:[], sub_knowledge_mode:'any'});
        // A chapter is meaningful only within the textbook it came from.
        if (window.PaperStore.aiBlueprint.some(row => row.compulsory)) {
            window.PaperStore.aiBlueprint.forEach(row => Object.assign(row, {compulsory:'', chapter:'', knowledge:''}));
            window.showToast?.('教材已切换，请重新选择各组的教材范围。', 'info');
        }
        const pagination = window.PaperStore.streamPagination.all;
        Object.assign(pagination, {page:1, total:null, totalPages:1, loading:false, error:'', retryPage:1});
        window.PaperStore.bankQuestions = [];
        renderPart2FilterSection();
        fetchBankQuestions(1).then(shouldRender => { if (shouldRender) renderPart3QuestionStream(); });
    };

    // Move Question Order
    window.movePaperQuestion = function (index, direction) {
        const cart = window.PaperStore.cart;
        let newIndex = index;
        const previousSelectedPage = window.PaperStore.streamPagination.selected.page;
        if (direction === 'up' && index > 0) {
            const temp = cart[index];
            cart[index] = cart[index - 1];
            cart[index - 1] = temp;
            newIndex = index - 1;
            if (window.PaperStore.filters.tab === 'selected') {
                window.PaperStore.streamPagination.selected.page = Math.floor(newIndex / PAPER_STREAM_PAGE_SIZE) + 1;
            }
            saveCartToStorage();
            refreshCart();
            window.renderPaperCanvas();
            if (window.PaperStore.streamPagination.selected.page !== previousSelectedPage) {
                scrollPaperQuestionStreamToTop();
            }
        } else if (direction === 'down' && index < cart.length - 1) {
            const temp = cart[index];
            cart[index] = cart[index + 1];
            cart[index + 1] = temp;
            newIndex = index + 1;
            if (window.PaperStore.filters.tab === 'selected') {
                window.PaperStore.streamPagination.selected.page = Math.floor(newIndex / PAPER_STREAM_PAGE_SIZE) + 1;
            }
            saveCartToStorage();
            refreshCart();
            window.renderPaperCanvas();
            if (window.PaperStore.streamPagination.selected.page !== previousSelectedPage) {
                scrollPaperQuestionStreamToTop();
            }
        }
    };

    // Update Score
    window.updatePaperQuestionScore = function (qid, newScore) {
        qid = parseInt(qid, 10);
        newScore = normalizePaperScore(newScore);
        const item = window.PaperStore.cart.find(it => it.id === qid);
        if (item) {
            item.score = newScore;
            saveCartToStorage();
            if (!updateScore(qid)) window.renderPaperCanvas();
        }
    };

    let bankQuestionsAbortController = null;
    let filterDebounceTimer = null;
    let bankQuestionsRequestSeq = 0;
    let cartQuestionsLoadPromise = null;
    const paperActionInFlight = new Set();

    function getPaperCartSignature() {
        return JSON.stringify({
            paper_type: (window.PaperStore.meta || {}).paper_type,
            section_order: normalizeSectionOrder((window.PaperStore.meta || {}).section_order),
            answer_mode: normalizePaperAnswerMode(window.PaperStore.meta?.answer_mode),
            questions: window.PaperStore.cart.map(item => [
            parseInt(item.id, 10) || 0,
            normalizePaperScore(item.score),
            item.solution_space === undefined ? null : String(item.solution_space),
            item.solution_space_lines ?? null,
            item.page_break_after === true,
            item.content_override ?? null
        ])});
    }

    function beginPaperAction(actionKey, actionLabel) {
        if (paperActionInFlight.has(actionKey)) {
            if (window.showToast) window.showToast(`${actionLabel}正在进行，请稍候。`, 'info');
            return false;
        }
        paperActionInFlight.add(actionKey);
        return true;
    }

    function finishPaperAction(actionKey) {
        paperActionInFlight.delete(actionKey);
    }

    function isPaperCartSnapshotCurrent(expectedSignature, actionLabel) {
        if (getPaperCartSignature() === expectedSignature) return true;
        if (window.showToast) {
            window.showToast(`卷面题目已变化，本次${actionLabel}已停止，请重新操作。`, 'warning');
        }
        return false;
    }

    function clampPaperStreamPage(page, totalPages) {
        const safeTotalPages = Math.max(1, parseInt(totalPages, 10) || 1);
        return Math.max(1, Math.min(parseInt(page, 10) || 1, safeTotalPages));
    }

    function getSelectedPaperTotalPages() {
        return Math.max(1, Math.ceil(window.PaperStore.cart.length / PAPER_STREAM_PAGE_SIZE));
    }

    function clampStoredPaperStreamPages() {
        const pagination = window.PaperStore.streamPagination;
        pagination.all.page = clampPaperStreamPage(pagination.all.page, pagination.all.totalPages);
        pagination.selected.page = clampPaperStreamPage(
            pagination.selected.page,
            getSelectedPaperTotalPages()
        );
    }

    function cancelBankQuestionsFetch() {
        bankQuestionsRequestSeq += 1;
        if (bankQuestionsAbortController) {
            bankQuestionsAbortController.abort();
            bankQuestionsAbortController = null;
        }
        const pagination = window.PaperStore.streamPagination.all;
        pagination.loading = false;
    }

    function getMissingCartQuestionIds() {
        return Array.from(new Set(
            window.PaperStore.cart
                .map(item => parseInt(item.id, 10))
                .filter(qid => qid && !window.PaperStore.questionsMap[qid])
        ));
    }

    function uniquePaperCartQuestionIds() {
        return Array.from(new Set(
            window.PaperStore.cart
                .map(item => parseInt(item.id, 10))
                .filter(qid => qid > 0)
        ));
    }

    function buildCartQuestionLoadError(confirmedMissingIds, failedIds) {
        const messages = [];
        if (confirmedMissingIds.length > 0) {
            messages.push(`有 ${confirmedMissingIds.length} 道已选题目已删除或不存在`);
        }
        if (failedIds.length > 0) {
            messages.push(`有 ${failedIds.length} 道已选题目暂未通过服务端核验`);
        }
        return messages.length > 0 ? `${messages.join('；')}。` : '';
    }

    async function ensureCartQuestionsLoaded(options = {}) {
        const revalidateAll = Boolean(options && options.revalidateAll);
        if (cartQuestionsLoadPromise) await cartQuestionsLoadPromise;

        const loadState = window.PaperStore.cartQuestionLoad;
        const cartIds = uniquePaperCartQuestionIds();
        const cartIdSet = new Set(cartIds);
        const missingIds = getMissingCartQuestionIds();
        const idsToLoad = revalidateAll ? cartIds : missingIds;
        const previousConfirmedMissingIds = (loadState.confirmedMissingIds || [])
            .map(qid => parseInt(qid, 10))
            .filter(qid => cartIdSet.has(qid));
        const previousFailedIds = (loadState.failedIds || [])
            .map(qid => parseInt(qid, 10))
            .filter(qid => cartIdSet.has(qid));

        if (cartIds.length === 0) {
            loadState.loading = false;
            loadState.error = '';
            loadState.missingIds = [];
            loadState.confirmedMissingIds = [];
            loadState.failedIds = [];
            clampStoredPaperStreamPages();
            return true;
        }

        if (idsToLoad.length === 0) {
            loadState.loading = false;
            loadState.missingIds = [];
            loadState.confirmedMissingIds = previousConfirmedMissingIds;
            loadState.failedIds = previousFailedIds;
            loadState.error = buildCartQuestionLoadError(
                previousConfirmedMissingIds,
                previousFailedIds
            );
            clampStoredPaperStreamPages();
            return previousConfirmedMissingIds.length === 0 && previousFailedIds.length === 0;
        }

        loadState.loading = true;
        loadState.error = '';
        loadState.missingIds = missingIds;
        const confirmedMissingIds = new Set(revalidateAll ? [] : previousConfirmedMissingIds);
        const failedIds = new Set(revalidateAll ? [] : previousFailedIds);
        const freshConfirmedMissingIds = new Set();
        const previouslyConfirmedIds = new Set(previousConfirmedMissingIds);
        idsToLoad.forEach(qid => {
            confirmedMissingIds.delete(qid);
            failedIds.delete(qid);
        });

        const activeLoadPromise = (async () => {
            for (let start = 0; start < idsToLoad.length; start += 50) {
                const batchIds = idsToLoad.slice(start, start + 50);
                const protectedFigureLayouts = snapshotFigureLayoutsForBankFetch();
                try {
                    const params = new URLSearchParams({ ids: batchIds.join(',') });
                    const response = await fetch(`/api/paper/questions?${params.toString()}`);
                    if (!response.ok) throw new Error(`HTTP ${response.status}`);
                    const payload = await response.json();
                    if (!payload || payload.status !== 'success' || !Array.isArray(payload.data)) {
                        throw new Error('Invalid paper question response');
                    }
                    const returnedIds = new Set();
                    payload.data.forEach(question => {
                        const qid = parseInt(question && question.id, 10);
                        if (!qid || !batchIds.includes(qid)) return;
                        returnedIds.add(qid);
                        preserveNewerFigureLayout(question, protectedFigureLayouts);
                        window.PaperStore.questionsMap[qid] = question;
                        seedPaperAnswerCache(question);
                    });
                    batchIds.forEach(qid => {
                        failedIds.delete(qid);
                        if (returnedIds.has(qid)) {
                            confirmedMissingIds.delete(qid);
                        } else {
                            confirmedMissingIds.add(qid);
                            freshConfirmedMissingIds.add(qid);
                        }
                    });
                } catch (error) {
                    console.error('Load cart question batch error:', error);
                    batchIds.forEach(qid => {
                        if (previouslyConfirmedIds.has(qid)) {
                            confirmedMissingIds.add(qid);
                            failedIds.delete(qid);
                        } else {
                            confirmedMissingIds.delete(qid);
                            failedIds.add(qid);
                        }
                    });
                }
            }
        })();
        cartQuestionsLoadPromise = activeLoadPromise;

        try {
            await activeLoadPromise;
        } finally {
            if (cartQuestionsLoadPromise === activeLoadPromise) {
                cartQuestionsLoadPromise = null;
            }
        }
        const currentCartIds = new Set(uniquePaperCartQuestionIds());
        const confirmedCurrentIds = Array.from(confirmedMissingIds)
            .filter(qid => currentCartIds.has(qid));
        const failedCurrentIds = Array.from(failedIds)
            .filter(qid => currentCartIds.has(qid) && !confirmedMissingIds.has(qid));
        confirmedCurrentIds.forEach(qid => {
            delete window.PaperStore.questionsMap[qid];
            window.PaperStore.expandedAnswerIds.delete(qid);
            delete window.PaperStore.answerErrors[qid];
            delete window.PaperStore.answerCache[qid];
        });
        const unresolvedIds = getMissingCartQuestionIds();
        loadState.loading = false;
        loadState.missingIds = unresolvedIds;
        loadState.confirmedMissingIds = confirmedCurrentIds;
        loadState.failedIds = failedCurrentIds;
        loadState.error = buildCartQuestionLoadError(confirmedCurrentIds, failedCurrentIds);
        clampStoredPaperStreamPages();
        if (options && typeof options.onConfirmedMissing === 'function') {
            options.onConfirmedMissing(Array.from(freshConfirmedMissingIds)
                .filter(qid => currentCartIds.has(qid)));
        }
        return unresolvedIds.length === 0
            && confirmedCurrentIds.length === 0
            && failedCurrentIds.length === 0;
    }

    async function ensurePaperCartReady(actionLabel, expectedSignature = null) {
        const complete = await ensureCartQuestionsLoaded({ revalidateAll: true });
        renderPart3QuestionStream();
        window.renderPaperCanvas();
        if (expectedSignature !== null && !isPaperCartSnapshotCurrent(expectedSignature, actionLabel)) {
            return false;
        }
        if (!complete) {
            const message = window.PaperStore.cartQuestionLoad.error || '已选题目尚未完整加载。';
            if (window.showToast) {
                window.showToast(`${message} 暂不能${actionLabel}。`, 'error');
            }
        }
        return complete;
    }

    // Fetch one server-paginated page for the Question Bank Stream.
    async function fetchBankQuestions(requestedPage = null) {
        clearTimeout(filterDebounceTimer);
        const protectedFigureLayouts = snapshotFigureLayoutsForBankFetch();
        const f = window.PaperStore.filters;
        const pagination = window.PaperStore.streamPagination.all;
        const targetPage = Math.max(1, parseInt(requestedPage, 10) || pagination.page || 1);
        const params = new URLSearchParams();
        if (f.compulsory) {
            params.append('compulsory', f.compulsory);
            params.append('category_compulsory', f.compulsory);
        }
        if (f.chapter) {
            params.append('chapter', f.chapter);
            params.append('category_chapter', f.chapter);
        }
        if (f.knowledge) {
            params.append('knowledge', f.knowledge);
            params.append('category_knowledge', f.knowledge);
        }
        if (f.question_type) {
            params.append('qtype', f.question_type);
            params.append('question_type', f.question_type);
        }
        if (f.difficulty) {
            params.append('difficulty', f.difficulty);
        }
        if (f.keyword) {
            params.append('q', f.keyword);
            params.append('search', f.keyword);
        }
        activePaperSearchRules().forEach(rule => params.append('search_rule', JSON.stringify(rule)));
        params.set('page', String(targetPage));
        params.set('page_size', String(PAPER_STREAM_PAGE_SIZE));
        params.set('sort', 'desc');
        KnowledgePointState.appendParams(params, KnowledgePointState.filter('paper'));

        const requestSeq = ++bankQuestionsRequestSeq;
        if (bankQuestionsAbortController) bankQuestionsAbortController.abort();
        const controller = new AbortController();
        bankQuestionsAbortController = controller;
        pagination.loading = true;
        pagination.error = '';
        pagination.retryPage = targetPage;
        if ((window.PaperStore.filters.tab || 'all') === 'all') {
            renderPart3QuestionStream();
        }

        try {
            const res = await fetch(`/api/questions?${params.toString()}`, {
                signal: controller.signal
            });
            if (!res.ok) throw new Error(`HTTP ${res.status}`);
            const payload = await res.json();
            if (requestSeq !== bankQuestionsRequestSeq) return false;
            if (payload && Array.isArray(payload.items)) {
                payload.items.forEach(q => preserveNewerFigureLayout(q, protectedFigureLayouts));
                window.PaperStore.bankQuestions = payload.items;
                pagination.total = Math.max(0, parseInt(payload.total, 10) || 0);
                pagination.totalPages = Math.max(1, parseInt(payload.total_pages, 10) || 1);
                pagination.page = clampPaperStreamPage(payload.page, pagination.totalPages);
                pagination.loading = false;
                pagination.error = '';
                payload.items.forEach(q => {
                    window.PaperStore.questionsMap[q.id] = q;
                });
                if (typeof window.prunePaperQuestionCache === 'function') window.prunePaperQuestionCache();
                return true;
            }
            throw new Error('Invalid paginated question response');
        } catch (e) {
            if (e && e.name === 'AbortError') return false;
            console.error('Fetch bank questions error:', e);
            if (requestSeq === bankQuestionsRequestSeq) {
                pagination.loading = false;
                pagination.error = '题库加载失败，请检查服务状态后重试。';
                return true;
            }
        } finally {
            if (requestSeq === bankQuestionsRequestSeq) {
                bankQuestionsAbortController = null;
            }
        }
        return false;
    }

    // Render Full Paper Workspace (Part 2, Part 3, Part 4)
    window.renderPaperWorkspace = async function () {
        renderPart2FilterSection();
        await fetchBankQuestions();
        await ensureCartQuestionsLoaded({ revalidateAll: true });
        renderPart3QuestionStream();
        window.renderPaperCanvas();
    };

    // Render Part 2: Config & 3-Level Cascade Filter Section
    function renderPart2FilterSection() {
        const meta = window.PaperStore.meta;
        const answersOnly = normalizePaperAnswerMode(meta.answer_mode) === 'answers_only';
        const f = window.PaperStore.filters;
        const container = document.getElementById('paperFilterSection');
        if (!container) return;
        const focusId = container.contains(document.activeElement) ? document.activeElement.id : '';
        const filterScroll = document.getElementById('paperFilterScroll')?.scrollTop || 0;

        const tree = window.categoryTree || {};

        // 1. Build Compulsory Book options
        let bookOptions = `<option value="">-- 选择学段 --</option>`;
        Object.keys(tree).forEach(b => {
            bookOptions += `<option value="${escapeHtml(b)}" ${f.compulsory === b ? 'selected' : ''}>${escapeHtml(b)}</option>`;
        });

        // 2. Build Chapter options (Level 2)
        let chapterOptions = `<option value="">-- 先选学段 --</option>`;
        let isChapterDisabled = true;
        if (f.compulsory && tree[f.compulsory]) {
            isChapterDisabled = false;
            chapterOptions = `<option value="">-- 所有章节 --</option>`;
            Object.keys(tree[f.compulsory]).forEach(ch => {
                chapterOptions += `<option value="${escapeHtml(ch)}" ${f.chapter === ch ? 'selected' : ''}>${escapeHtml(ch)}</option>`;
            });
        }

        // 3. Build Knowledge options (Level 3)
        let knowledgeOptions = `<option value="">-- 先选章节 --</option>`;
        let isKnowledgeDisabled = true;
        if (f.compulsory && f.chapter && tree[f.compulsory] && tree[f.compulsory][f.chapter]) {
            isKnowledgeDisabled = false;
            knowledgeOptions = `<option value="">-- 所有小节/知识点 --</option>`;
            const knowList = tree[f.compulsory][f.chapter];
            if (Array.isArray(knowList)) {
                knowList.forEach(k => {
                    knowledgeOptions += `<option value="${escapeHtml(k)}" ${f.knowledge === k ? 'selected' : ''}>${escapeHtml(k)}</option>`;
                });
            }
        }

        // 4. Build Question Type options
        let qTypeOptions = `<option value="">全部题型</option>`;
        paperTypeOptions().forEach(t => {
            qTypeOptions += `<option value="${escapeHtml(t.value)}" ${f.question_type === t.value ? 'selected' : ''}>${escapeHtml(t.label)}</option>`;
        });

        // 5. Build Difficulty options
        let diffOptions = `<option value="">全部难度</option>`;
        paperDifficultyOptions().forEach(d => {
            diffOptions += `<option value="${escapeHtml(d.value)}" ${f.difficulty === d.value ? 'selected' : ''}>${escapeHtml(d.label)}</option>`;
        });

        container.innerHTML = `
            <div class="question-filter-anchor">
                <div class="workspace-command-bar paper-command-bar">
                    <button type="button" id="togglePaperFilterBtn" class="glass-btn" onclick="togglePaperFilterBar()" aria-controls="paperAdvancedFilters" aria-expanded="${!window.PaperStore.isFilterCollapsed}"><i id="paperFilterToggleIcon" class="fa-solid fa-filter" aria-hidden="true"></i><span id="paperFilterToggleTxt">筛选</span></button>
                    <label class="workspace-search"><i class="fa-solid fa-magnifying-glass" aria-hidden="true"></i><input id="paperFilterKeyword" type="search" aria-label="搜索组卷题库" value="${escapeHtml(f.keyword)}" placeholder="空格组合关键词，或输入 #题号" data-tooltip="多个词需全部命中，可分布在题干、解析、评析、来源或标签中。例：等比 通项" class="glass-input"></label>
                    <button type="button" id="togglePaperMetaBtn" class="glass-btn" onclick="togglePaperConfiguration('meta')" aria-controls="paperMetaDetails" aria-expanded="${Boolean(window.PaperStore.isMetaExpanded)}">试卷信息</button>
                    <button type="button" id="togglePaperAiBtn" class="glass-btn" onclick="togglePaperConfiguration('ai')" aria-controls="paperAiDetails" aria-expanded="${Boolean(window.PaperStore.isAiExpanded)}"><i class="fa-solid fa-wand-magic-sparkles" aria-hidden="true"></i> AI 选题</button>
                </div>
                <div id="paperFilterConditions" class="bank-filter-conditions paper-filter-conditions" role="group" aria-label="组卷关键词条件" hidden></div>
                <section id="paperAdvancedFilters" class="question-filter-popover" aria-labelledby="paperFilterHeading" tabindex="-1" ${window.PaperStore.isFilterCollapsed ? 'hidden' : ''}>
                    <header class="question-filter-popover-heading">
                        <h2 id="paperFilterHeading">筛选试题</h2>
                        <button type="button" id="clearPaperFiltersBtn" class="question-filter-action" onclick="clearPaperFilters()">清除筛选</button>
                        <button type="button" class="question-filter-action question-filter-dismiss" aria-label="关闭筛选" onclick="closePaperFilterPopover()"><i class="fa-solid fa-xmark" aria-hidden="true"></i></button>
                    </header>
                    <div id="paperFilterScroll" class="workspace-filter-grid question-filter-scroll">
                        <div class="question-scope-filters" role="group" aria-label="题目范围">
                            <label>学段<select id="paperFilterCompulsory" class="glass-select" onchange="onPaperFilterChange('compulsory', this.value)">${bookOptions}</select></label>
                            <label>章节<select id="paperFilterChapter" class="glass-select" onchange="onPaperFilterChange('chapter', this.value)" ${isChapterDisabled ? 'disabled' : ''}>${chapterOptions}</select></label>
                            <label>小节<select id="paperFilterKnowledge" class="glass-select" onchange="onPaperFilterChange('knowledge', this.value)" ${isKnowledgeDisabled ? 'disabled' : ''}>${knowledgeOptions}</select></label>
                            <label>题型<select id="paperFilterType" class="glass-select" onchange="onPaperFilterChange('question_type', this.value)">${qTypeOptions}</select></label>
                            <label>难度<select id="paperFilterDifficulty" class="glass-select" onchange="onPaperFilterChange('difficulty', this.value)">${diffOptions}</select></label>
                            <div id="paperKnowledgePointPicker" class="mb-knowledge-point-field"></div>
                        </div>
                        <div class="bank-keyword-filters" role="group" aria-labelledby="paperKeywordHeading">
                            <div class="bank-keyword-heading">
                                <div><h3 id="paperKeywordHeading">关键词条件</h3><p id="paperKeywordHint">手动和 AI 选题共用</p></div>
                                <button type="button" id="addPaperSearchRuleBtn" class="glass-btn bank-keyword-add" aria-controls="paperSearchRules" aria-describedby="paperKeywordHint"><i class="fa-solid fa-plus" aria-hidden="true"></i> 添加条件</button>
                            </div>
                            <div id="paperSearchRules" class="bank-keyword-rules"></div>
                            <p id="paperSearchRuleLimit" class="bank-keyword-limit" role="status" hidden>已添加 8 条条件，移除一条后可继续添加。</p>
                        </div>
                    </div>
                </section>
                <section id="paperMetaDetails" class="paper-configuration-panel paper-meta-details paper-control-section" aria-labelledby="togglePaperMetaBtn" ${window.PaperStore.isMetaExpanded ? '' : 'hidden'}>
                    <div class="workspace-filter-grid">
                        <label>主标题<input type="text" id="paperMetaTitle" value="${escapeHtml(meta.title)}" oninput="updatePaperMeta('title', this.value)" onchange="updatePaperMeta('title', this.value)" class="glass-input"></label>
                        <label>副标题 / 备注<input type="text" id="paperMetaSubtitle" value="${escapeHtml(meta.subtitle)}" oninput="updatePaperMeta('subtitle', this.value)" onchange="updatePaperMeta('subtitle', this.value)" class="glass-input"></label>
                        <label>试卷模板<select id="paperMetaType" onchange="updatePaperMeta('paper_type', this.value)" class="glass-select"><option value="exam_19" ${meta.paper_type === 'exam_19' ? 'selected' : ''}>19题高考卷（含答题卡）</option><option value="exam" ${meta.paper_type === 'exam' ? 'selected' : ''}>常规试卷</option><option value="quiz" ${meta.paper_type === 'quiz' ? 'selected' : ''}>日常小练</option></select></label>
                        <label>答案导出方式
                            <select id="paperAnswerMode" class="glass-select" onchange="updatePaperMeta('answer_mode', this.value)"
                                title="此浏览器会记住选择，适用于打印答案、答案 PDF、Word 和 LaTeX 打包">
                                <option value="answers_only" ${answersOnly ? 'selected' : ''}>单独答案</option>
                                <option value="with_questions" ${answersOnly ? '' : 'selected'}>题目＋答案</option>
                            </select>
                        </label>
                    </div>
                </section>
                <section id="paperAiDetails" class="paper-configuration-panel paper-ai-details paper-control-section" aria-labelledby="togglePaperAiBtn" ${window.PaperStore.isAiExpanded ? '' : 'hidden'}>
                    <div class="paper-ai-entry"><input type="text" id="paperAiPromptInput" aria-label="AI选题要求" value="${escapeHtml(window.PaperStore.aiSelectionPrompt || '')}" oninput="window.PaperStore.aiSelectionPrompt = this.value" onkeydown="if(event.key==='Enter'&&!event.isComposing) triggerAiPaperSelect()" class="glass-input" placeholder="例如：函数专题，兼顾基础、迁移与综合应用"><button type="button" id="paperAiSelectBtn" onclick="triggerAiPaperSelect()" aria-busy="${Boolean(window.PaperStore.aiSelectionBusy)}" ${window.PaperStore.aiSelectionBusy ? 'disabled' : ''} class="glass-btn-primary">${window.PaperStore.aiSelectionBusy ? '正在选题…' : '开始选题'}</button></div>
                    <div class="paper-ai-options">
                        <label>新增题量<input id="paperAiLimitInput" type="number" min="1" max="30" step="1" value="${escapeHtml(String(window.PaperStore.aiSelectionLimit))}" oninput="window.PaperStore.aiSelectionLimit = this.value" class="glass-input"></label>
                        <label>风格参考<select id="paperAiReferenceMode" onchange="updatePaperAiReferenceMode(this.value)" class="glass-select"><option value="recent_gaokao" ${window.PaperStore.aiReferenceMode === 'recent_gaokao' ? 'selected' : ''}>近年高考真题</option><option value="none" ${window.PaperStore.aiReferenceMode === 'none' ? 'selected' : ''}>按选题要求</option></select></label>
                        <label class="paper-ai-reference-field">参考试卷<select id="paperAiReferenceKey" onchange="window.PaperStore.aiReferenceKey = this.value" class="glass-select" ${window.PaperStore.aiReferenceMode === 'none' ? 'disabled' : ''}><option value="">自动参考近年真题</option></select></label>
                    </div>
                    <div class="paper-ai-reference-status"><span id="paperAiReferenceStatus" role="status"></span><button type="button" id="paperAiReferenceRetryBtn" onclick="loadPaperReferenceExams(true)" class="glass-btn" hidden>重新加载参考卷</button></div>
                    <p class="paper-ai-help">在当前筛选范围内新增题目，自动参考相关课标要求。可说明已学进度与考查目标。分组时按各组题量合计，直接选题时优先采用要求中写明的题数。</p>
                    <details class="paper-blueprint" id="paperBlueprint">
                        <summary>分组配题 <span id="paperBlueprintTotal"></span></summary>
                        <p class="paper-ai-help">每组可指定教材范围、主要考点、题型或难度。同一道题只计入一组。</p>
                        <div id="paperBlueprintRows"></div>
                        <datalist id="paperBlueprintPoints"></datalist>
                        <div class="paper-blueprint-actions">
                            <button type="button" class="glass-btn" id="paperBlueprintAdd">添加一组</button>
                            <span id="paperBlueprintPointStatus" role="status"></span>
                            <button type="button" class="question-filter-action" id="paperBlueprintPointRetry" hidden>重试考点目录</button>
                        </div>
                    </details>
                    <label class="paper-ai-review-toggle"><input type="checkbox" id="paperAiReviewToggle">先审阅题单</label>
                    <div id="paperBlueprintResult" class="paper-blueprint-result" role="status" hidden></div>
                </section>
            </div>`;
        const keywordInput = document.getElementById('paperFilterKeyword');
        bindQuestionSearchInput(keywordInput, immediate => window.onPaperFilterChange('keyword', keywordInput.value, immediate),
            suspendPaperSearch);
        mountPaperSearchRules();
        mountKnowledgePointPicker('paper', document.getElementById('paperKnowledgePointPicker'));
        if (typeof window.renderSubKnowledgeOptions === 'function') window.renderSubKnowledgeOptions('paper', f.sub_knowledge || []);
        renderPaperAiReferenceOptions();
        mountPaperBlueprint();
        if (window.PaperStore.isAiExpanded) window.loadPaperReferenceExams();
        refreshPaperFilterSummary();
        document.getElementById('paperFilterScroll').scrollTop = filterScroll;
        if (focusId) document.getElementById(focusId)?.focus({preventScroll: true});
    }

    function mountPaperSearchRules() {
        const host = document.getElementById('paperSearchRules');
        const add = document.getElementById('addPaperSearchRuleBtn');
        const limit = document.getElementById('paperSearchRuleLimit');
        const updateControls = () => updateQuestionSearchRuleControls(host, add, limit);
        const commit = (immediate, reload) => {
            window.PaperStore.keywordRules = readQuestionSearchRows(host)
                .map(({field, operator, keyword}) => ({field, operator, keyword}));
            if (reload) reloadPaperFilterResults(immediate);
        };
        const remove = row => {
            const adjacent = row.nextElementSibling || row.previousElementSibling;
            const reload = Boolean(row.querySelector('input').value.trim());
            row.remove();
            updateControls();
            commit(true, reload);
            const target = window.PaperStore.isFilterCollapsed ? document.getElementById('togglePaperFilterBtn')
                : adjacent?.querySelector('input') || add;
            target.focus();
        };
        const append = rule => appendQuestionSearchRuleRow(host, rule, commit, suspendPaperSearch, remove);
        window.PaperStore.keywordRules.forEach(append);
        add.addEventListener('click', () => {
            if (host.children.length >= MAX_QUESTION_SEARCH_RULES) return;
            const input = append({field:'all', operator:'include', keyword:''});
            updateControls();
            commit(true, false);
            input.focus();
        });
        updateControls();
    }

    function suspendPaperSearch() {
        clearTimeout(filterDebounceTimer);
        cancelBankQuestionsFetch();
    }

    function reloadPaperFilterResults(immediate) {
        const allPagination = window.PaperStore.streamPagination.all;
        allPagination.page = 1;
        allPagination.total = null;
        allPagination.totalPages = 1;
        allPagination.error = '';
        allPagination.retryPage = 1;
        window.PaperStore.bankQuestions = [];
        suspendPaperSearch();
        refreshPaperFilterSummary();
        const load = async () => {
            if (await fetchBankQuestions(1)) renderPart3QuestionStream();
        };
        if (immediate) load();
        else {
            allPagination.loading = true;
            renderPart3QuestionStream();
            filterDebounceTimer = setTimeout(load, 300);
        }
    }

    window.onPaperFilterChange = function (key, value, immediate = key !== 'keyword') {
        const f = window.PaperStore.filters;
        f[key] = value;
        if (key === 'compulsory') {
            Object.assign(f, {chapter:'', knowledge:'', sub_knowledge:[]});
            renderPart2FilterSection();
        } else if (key === 'chapter') {
            Object.assign(f, {knowledge:'', sub_knowledge:[]});
            renderPart2FilterSection();
        } else if (key === 'knowledge') {
            f.sub_knowledge = [];
            if (typeof window.renderSubKnowledgeOptions === 'function') window.renderSubKnowledgeOptions('paper', []);
            renderKnowledgePointPicker('paper');
        }
        reloadPaperFilterResults(immediate);
    };

    function syncCanvasHeaderMeta(key, value) {
        const cleanVal = (value || '').trim();
        if (key === 'title') {
            const nodes = document.querySelectorAll('.canvas-meta-title');
            nodes.forEach(node => {
                if (node !== document.activeElement) {
                    if (!cleanVal) {
                        node.innerHTML = '';
                    } else if (node.innerText !== value) {
                        node.innerText = value;
                    }
                } else if (!cleanVal && node.innerHTML !== '') {
                    if (node.innerText.trim() === '') node.innerHTML = '';
                }
            });
            const leftInput = document.getElementById('paperMetaTitle');
            if (leftInput && leftInput !== document.activeElement && leftInput.value !== value) {
                leftInput.value = value;
            }
        } else if (key === 'subtitle') {
            const nodes = document.querySelectorAll('.canvas-meta-subtitle');
            nodes.forEach(node => {
                if (node !== document.activeElement) {
                    if (!cleanVal) {
                        node.innerHTML = '';
                    } else if (node.innerText !== value) {
                        node.innerText = value;
                    }
                } else if (!cleanVal && node.innerHTML !== '') {
                    if (node.innerText.trim() === '') node.innerHTML = '';
                }
            });
            const leftInput = document.getElementById('paperMetaSubtitle');
            if (leftInput && leftInput !== document.activeElement && leftInput.value !== value) {
                leftInput.value = value;
            }
        }
    }

    window.updatePaperMeta = function (key, value) {
        window.PaperStore.meta[key] = value;
        if (key === 'paper_type') {
            const newDefault = value === 'exam_19' ? '0.0' : '7.0';
            window.PaperStore.meta.solution_space_default = newDefault;
            window.PaperStore.cart.forEach(item => {
                item.solution_space = newDefault;
                delete item.solution_space_lines;
            });
            saveCartToStorage();
            renderPart2FilterSection();
        }
        saveMetaToStorage();

        // Only the teacher copy changes. Keep the student preview and focus intact.
        if (key === 'answer_mode') return;
        if (key === 'title' || key === 'subtitle') {
            syncCanvasHeaderMeta(key, value);
            syncPaperLivePreview();
            if (typeof window.scheduleActiveA4Repagination === 'function') {
                window.scheduleActiveA4Repagination();
            }
        } else {
            window.renderPaperCanvas();
        }
    };

    // Reference metadata stays outside the paper body and is fetched only on demand.
    function renderPaperAiReferenceOptions() {
        const store = window.PaperStore;
        const select = document.getElementById('paperAiReferenceKey');
        if (select) {
            select.replaceChildren();
            const addOption = (value, text) => {
                const option = document.createElement('option');
                option.value = value;
                option.textContent = text;
                select.appendChild(option);
            };
            addOption('', '自动参考近年真题');
            store.aiReferenceExams.forEach(exam => {
                if (!exam || typeof exam.key !== 'string') return;
                addOption(exam.key, `${exam.title || exam.key}（${Number(exam.question_count) || 0}题${exam.completeness_note ? '，' + exam.completeness_note : ''}）`);
            });
            if (store.aiReferenceKey && !store.aiReferenceExams.some(exam => exam.key === store.aiReferenceKey)) {
                addOption(store.aiReferenceKey, '原参考卷（请重新加载核对）');
            }
            select.value = store.aiReferenceKey;
            select.disabled = store.aiReferenceMode === 'none' || store.aiReferenceLoading;
        }
        const status = document.getElementById('paperAiReferenceStatus');
        if (status) status.textContent = store.aiReferenceMode === 'none' ? '按当前选题要求与筛选选题。'
            : store.aiReferenceLoading ? '正在读取库中近年高考参考卷…'
            : store.aiReferenceError || (store.aiReferenceLoaded
                ? (store.aiReferenceExams.length ? `可参考 ${store.aiReferenceExams.length} 份库内真题，完整性以各卷说明为准。` : '库中未找到可用的近年高考参考卷，选题时会说明参考不足。')
                : '展开后读取库内真题参考。');
        const retry = document.getElementById('paperAiReferenceRetryBtn');
        if (retry) retry.hidden = store.aiReferenceMode === 'none' || !store.aiReferenceError || store.aiReferenceLoading;
    }

    window.loadPaperReferenceExams = async function (retry = false) {
        const store = window.PaperStore;
        if (store.aiReferenceMode === 'none' || store.aiReferenceLoading || (store.aiReferenceLoaded && !retry)) return;
        store.aiReferenceLoading = true;
        store.aiReferenceError = '';
        renderPaperAiReferenceOptions();
        try {
            const response = await fetch('/api/paper/reference-exams');
            const data = await response.json();
            if (!response.ok || data.status !== 'success' || !Array.isArray(data.data)) {
                throw new Error(paperAiResponseMessage(data, '参考卷读取失败，请重试。'));
            }
            store.aiReferenceExams = data.data.filter(exam => exam && typeof exam.key === 'string');
            store.aiReferenceLoaded = true;
        } catch (error) {
            store.aiReferenceError = error.message || '参考卷读取失败，请重试。';
        } finally {
            store.aiReferenceLoading = false;
            renderPaperAiReferenceOptions();
        }
    };

    window.updatePaperAiReferenceMode = function (value) {
        window.PaperStore.aiReferenceMode = value === 'none' ? 'none' : 'recent_gaokao';
        renderPaperAiReferenceOptions();
        if (window.PaperStore.aiReferenceMode === 'recent_gaokao') window.loadPaperReferenceExams();
    };

    function paperAiResponseMessage(data, fallback) {
        if (!data || typeof data !== 'object') return fallback;
        const detail = data.detail || data.message;
        if (typeof detail === 'string' && detail) return detail;
        if (detail && typeof detail.message === 'string') return detail.message;
        if (Array.isArray(detail)) return detail.map(item => item && item.msg).filter(Boolean).join('；') || fallback;
        return fallback;
    }

    function paperTypeOptions() {
        return window.systemMetadata?.question_types || [
            {value:'single_choice', label:'单选题'}, {value:'multi_choice', label:'多选题'},
            {value:'fill_in_blank', label:'填空题'}, {value:'detailed_answer', label:'解答题'}
        ];
    }

    function paperDifficultyOptions() {
        return window.systemMetadata?.difficulties || [
            {value:'easy', label:'普通题'}, {value:'easy_error', label:'易错题'},
            {value:'medium', label:'挑战题'}, {value:'hard', label:'强基题'}
        ];
    }

    const blueprintFields = ['compulsory', 'chapter', 'knowledge', 'knowledge_point_code', 'question_type', 'difficulty'];
    const blueprintPointCodes = new Map();

    function blueprintTotal(rows) {
        return rows.reduce((sum, row) => sum + (Number(row.count) || 0), 0);
    }

    function reviewBeforeAdding() {
        return window.PaperStore.aiReviewPreference ?? Boolean(window.PaperStore.aiBlueprint?.length);
    }

    function refreshBlueprintTotals() {
        const store = window.PaperStore;
        const rows = store.aiBlueprint;
        const total = blueprintTotal(rows);
        const summary = document.getElementById('paperBlueprintTotal');
        summary.textContent = rows.length ? `· ${rows.length} 组，共 ${total} 题` : '';
        const limit = document.getElementById('paperAiLimitInput');
        limit.readOnly = Boolean(rows.length);
        limit.value = rows.length ? total : store.aiSelectionLimit;
        document.getElementById('paperBlueprintAdd').disabled = rows.length >= 10;
        document.getElementById('paperAiReviewToggle').checked = reviewBeforeAdding();
    }

    function blueprintSelect(field, label, options, row, disabled = false) {
        const id = 'paperBlueprint-' + row.index + '-' + field;
        const values = options.map(option => {
            const value = typeof option === 'string' ? option : option.value;
            const text = typeof option === 'string' ? option : option.label;
            return `<option value="${escapeHtml(value)}" ${value === row[field] ? 'selected' : ''}>${escapeHtml(text)}</option>`;
        });
        return `<label>${label}<select id="${id}" class="glass-select" data-field="${field}" ${disabled ? 'disabled' : ''}>
            <option value="">不限</option>${values.join('')}</select></label>`;
    }

    function renderBlueprintRows(focusId) {
        const host = document.getElementById('paperBlueprintRows');
        const tree = window.categoryTree || {};
        host.innerHTML = window.PaperStore.aiBlueprint.map((group, index) => {
            const row = {...group, index};
            const chapters = tree[row.compulsory] || {};
            const items = chapters[row.chapter];
            return `<fieldset class="paper-blueprint-row" data-group="${index}">
                <legend>第 ${index + 1} 组</legend>
                <div class="paper-blueprint-fields">
                    ${blueprintSelect('compulsory', '册次', Object.keys(tree), row)}
                    ${blueprintSelect('chapter', '章节', Object.keys(chapters), row, !row.compulsory)}
                    ${blueprintSelect('knowledge', '小节', Array.isArray(items) ? items : [], row, !row.chapter)}
                    <label>主要考点<input id="paperBlueprint-${index}-point" class="glass-input" data-field="point" list="paperBlueprintPoints" autocomplete="off" placeholder="搜索考点名称" value="${escapeHtml(row.point || '')}"></label>
                    ${blueprintSelect('question_type', '题型', paperTypeOptions(), row)}
                    ${blueprintSelect('difficulty', '难度', paperDifficultyOptions(), row)}
                    <label>题量<input id="paperBlueprint-${index}-count" class="glass-input" data-field="count" type="number" min="1" max="30" step="1" value="${escapeHtml(String(row.count))}"></label>
                    <button type="button" class="question-filter-action" data-remove aria-label="移除第 ${index + 1} 组">移除</button>
                </div></fieldset>`;
        }).join('');
        refreshBlueprintTotals();
        if (focusId) document.getElementById(focusId)?.focus();
    }

    async function loadBlueprintPoints(force = false) {
        const host = document.getElementById('paperBlueprintPoints');
        const status = document.getElementById('paperBlueprintPointStatus');
        const retry = document.getElementById('paperBlueprintPointRetry');
        const version = window.activeCurriculumVersion;
        try {
            const items = await window.loadKnowledgePointCatalog(force);
            if (!host.isConnected || version !== window.activeCurriculumVersion) return;
            const names = new Map();
            items.forEach(item => {
                const name = item.name.trim();
                names.set(name, (names.get(name) || 0) + 1);
            });
            const options = document.createDocumentFragment();
            blueprintPointCodes.clear();
            for (const item of items) {
                const name = item.name.trim();
                const label = names.get(name) > 1 ? `${name}（${item.code}）` : name;
                blueprintPointCodes.set(label, item.code);
                blueprintPointCodes.set(item.code, item.code);
                const option = document.createElement('option');
                option.value = label;
                const aliases = (item.aliases || []).filter(alias => alias !== name && alias !== item.code);
                if (aliases.length) option.label = aliases.join(' · ');
                options.append(option);
            }
            host.replaceChildren(options);
            for (const row of window.PaperStore.aiBlueprint) {
                row.knowledge_point_code = blueprintPointCodes.get(row.point.trim()) || '';
            }
            status.textContent = '';
            retry.hidden = true;
        } catch {
            if (!host.isConnected || version !== window.activeCurriculumVersion) return;
            status.textContent = '主要考点目录暂不可用';
            retry.hidden = false;
        }
    }

    function renderBlueprintResult() {
        const result = document.getElementById('paperBlueprintResult');
        if (!result) return;
        const groups = window.PaperStore.meta.ai_selection_summary?.groups;
        result.hidden = !groups?.length;
        result.replaceChildren();
        if (result.hidden) return;
        const heading = document.createElement('strong');
        heading.textContent = '上次分组配题结果';
        const list = document.createElement('ul');
        groups.forEach(group => {
            const item = document.createElement('li');
            const label = group.label ? ' · ' + group.label : '';
            const missing = group.shortfall ? `，缺 ${group.shortfall} 题` : '';
            const adopted = group.added !== undefined ? `，已加入 ${group.added} 题` : '';
            const supply = group.shortfall && Number.isInteger(group.candidate_count)
                ? `。本次候选中有 ${group.candidate_count} 道独立题` : '';
            const shared = group.shortfall && group.allocated_to_other_groups
                ? `，其中 ${group.allocated_to_other_groups} 道已配给其他组` : '';
            item.textContent = `第 ${Number(group.index) + 1} 组${label}　选出 ${group.selected}/${group.requested} 题${missing}${adopted}${supply}${shared}`;
            list.append(item);
        });
        result.append(heading, list);
    }

    function mountPaperBlueprint() {
        const store = window.PaperStore;
        const details = document.getElementById('paperBlueprint');
        const rows = document.getElementById('paperBlueprintRows');
        details.open = store.aiBlueprintExpanded;
        details.ontoggle = () => { store.aiBlueprintExpanded = details.open; };
        document.getElementById('paperBlueprintAdd').onclick = () => {
            if (store.aiBlueprint.length >= 10) return;
            store.aiBlueprint.push({compulsory:'', chapter:'', knowledge:'', point:'', knowledge_point_code:'', question_type:'', difficulty:'', count:1});
            renderBlueprintRows(`paperBlueprint-${store.aiBlueprint.length - 1}-compulsory`);
            if (store.aiBlueprint.length === 1) loadBlueprintPoints();
        };
        rows.onclick = event => {
            const remove = event.target.closest('[data-remove]');
            if (!remove) return;
            const index = Number(remove.closest('[data-group]').dataset.group);
            store.aiBlueprint.splice(index, 1);
            const next = Math.min(index, store.aiBlueprint.length - 1);
            renderBlueprintRows(next >= 0 ? `paperBlueprint-${next}-compulsory` : 'paperBlueprintAdd');
        };
        rows.oninput = event => {
            const field = event.target.dataset.field;
            if (field !== 'point' && field !== 'count') return;
            const row = store.aiBlueprint[Number(event.target.closest('[data-group]').dataset.group)];
            row[field] = event.target.value;
            if (field === 'point') row.knowledge_point_code = blueprintPointCodes.get(row.point.trim()) || '';
            if (field === 'count') refreshBlueprintTotals();
        };
        rows.onchange = event => {
            const field = event.target.dataset.field;
            if (event.target.tagName !== 'SELECT' || !blueprintFields.includes(field)) return;
            const row = store.aiBlueprint[Number(event.target.closest('[data-group]').dataset.group)];
            row[field] = event.target.value;
            if (field === 'compulsory') row.chapter = '';
            if (field === 'compulsory' || field === 'chapter') {
                row.knowledge = '';
                renderBlueprintRows(event.target.id);
            }
        };
        document.getElementById('paperBlueprintPointRetry').onclick = () => loadBlueprintPoints(true);
        document.getElementById('paperAiReviewToggle').onchange = event => { store.aiReviewPreference = event.target.checked; };
        renderBlueprintRows();
        if (store.aiBlueprint.length) loadBlueprintPoints();
        renderBlueprintResult();
    }

    function blueprintValidationMessage(rows) {
        if (rows.length > 10) return '最多可设置 10 个配题组。';
        for (const [index, row] of rows.entries()) {
            const name = '第 ' + (index + 1) + ' 组';
            if (row.point?.trim() && !row.knowledge_point_code) return name + '的主要考点请从目录中选择。';
            if (!blueprintFields.some(key => row[key])) return name + '请至少选择一项配题条件。';
            const count = Number(row.count);
            if (!Number.isInteger(count) || count < 1 || count > 30) return name + '题量须为 1 至 30 的整数。';
        }
        return blueprintTotal(rows) > 30 ? '各组题量合计最多 30 题。' : '';
    }

    function describeBlueprintGroup(row) {
        const typeLabel = paperTypeOptions().find(option => option.value === row.question_type)?.label;
        const difficultyLabel = paperDifficultyOptions().find(option => option.value === row.difficulty)?.label;
        return [row.compulsory, row.chapter, row.knowledge, row.point, typeLabel, difficultyLabel].filter(Boolean).join(' · ');
    }

    function activePaperSearchRules() {
        return (window.PaperStore.keywordRules || []).map(({field, operator, keyword}) => ({
            field, operator, keyword: keyword.trim()
        })).filter(rule => rule.keyword);
    }

    function paperSelectionFilters() {
        const f = window.PaperStore.filters;
        return {
            compulsory: f.compulsory, chapter: f.chapter, knowledge: f.knowledge,
            question_type: f.question_type, difficulty: f.difficulty, keyword: f.keyword,
            search_rules: activePaperSearchRules(),
            ...KnowledgePointState.filter('paper')
        };
    }

    function getPaperAiSelectionRequest() {
        const store = window.PaperStore;
        const input = document.getElementById('paperAiPromptInput');
        const blueprint = (store.aiBlueprint || []).map(({point, count, ...constraints}) =>
            ({...constraints, count:Number(count)}));
        return {
            prompt: input ? input.value.trim() : (store.aiSelectionPrompt || '').trim(),
            expected_version_code: window.activeCurriculumVersion || null,
            limit: blueprint.length ? blueprintTotal(blueprint) : Number(store.aiSelectionLimit),
            ...(blueprint.length ? {blueprint} : {}),
            ...(reviewBeforeAdding() ? {include_alternatives:true} : {}),
            reference_mode: store.aiReferenceMode,
            reference_key: store.aiReferenceMode === 'none' ? '' : store.aiReferenceKey,
            exclude_ids: store.cart.map(item => Number(item.id)),
            paper_type: store.meta.paper_type,
            ...paperSelectionFilters()
        };
    }

    function getPaperAiSelectionSignature() {
        return JSON.stringify({
            request: getPaperAiSelectionRequest(),
            groups: window.PaperStore.aiBlueprint,
            cart: getPaperCartSignature(),
            filters: window.PaperStore.filters,
            meta: window.PaperStore.meta,
            workspace: window.PaperStore.activeWorkspace
        });
    }

    let paperAiSelectionInFlight = false;
    function setPaperAiSelectionBusy(busy) {
        window.PaperStore.aiSelectionBusy = busy;
        const button = document.getElementById('paperAiSelectBtn');
        if (!button) return;
        button.disabled = busy;
        button.setAttribute('aria-busy', String(busy));
        button.textContent = busy ? '正在选题…' : '开始选题';
    }

    window.triggerAiPaperSelect = async function () {
        if (paperAiSelectionInFlight) {
            if (window.showToast) window.showToast('选题正在进行，请等待本次结果。', 'info');
            return;
        }
        const request = getPaperAiSelectionRequest();
        const groupError = blueprintValidationMessage(window.PaperStore.aiBlueprint || []);
        if (groupError) {
            window.showToast?.(groupError, 'warning');
            return;
        }
        if (!request.prompt && !request.blueprint?.length) {
            if (window.showToast) window.showToast('请先输入智能选题要求', 'warning');
            return;
        }
        if (!Number.isInteger(request.limit) || request.limit < 1 || request.limit > 30) {
            if (window.showToast) window.showToast('新增题量请输入 1 到 30 的整数。', 'warning');
            return;
        }
        const expectedSignature = getPaperAiSelectionSignature();
        const expectedCart = window.PaperStore.cart;
        const expectedMeta = window.PaperStore.meta;
        const selectionCurrent = () => window.PaperStore.cart === expectedCart
            && window.PaperStore.meta === expectedMeta
            && getPaperAiSelectionSignature() === expectedSignature;
        paperAiSelectionInFlight = true;
        setPaperAiSelectionBusy(true);
        try {
            if (window.showToast) window.showToast('正在结合选题要求与库内参考遴选题目…', 'info');
            const response = await fetch('/api/paper/ai-select', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(request)
            });
            const data = await response.json();
            if (!selectionCurrent()) {
                if (window.showToast) window.showToast('卷面、教材或选题条件已变化，本次结果未加入，请按当前条件重新选题。', 'warning');
                return;
            }
            if (!response.ok) throw new Error(paperAiResponseMessage(data, `选题请求失败（HTTP ${response.status}）`));
            if (data.status !== 'success' || !Array.isArray(data.data)) {
                throw new Error(paperAiResponseMessage(data, '未取得可用的选题结果。'));
            }
            // Explicit counts and mixed type quotas in the prompt may override
            // the default count. Follow the validated server plan without truncating it.
            const plannedCount = Number(data.selection_summary && data.selection_summary.requested);
            const effectiveLimit = Number.isInteger(plannedCount) && plannedCount >= 1 && plannedCount <= 30
                ? plannedCount : request.limit;
            if (request.include_alternatives && data.data.length) {
                if (typeof window.reviewPaperSelection !== 'function') throw new Error('审阅面板尚未就绪，请刷新后重试。');
                if (!(await window.reviewPaperSelection(data, selectionCurrent))) return;
                if (!selectionCurrent()) {
                    window.showToast?.('卷面或配题要求已变化，请按当前条件重新选题。', 'warning');
                    return;
                }
            }
            let addedCount = 0;
            const addedIds = new Set();
            data.data.forEach(q => {
                const qid = Number(q && q.id);
                if (addedCount >= effectiveLimit || !Number.isInteger(qid) || qid <= 0 || window.isInCart(qid)) return;
                const suggestedScore = Number(q.suggested_score);
                const score = Number.isFinite(suggestedScore) && suggestedScore > 0 && suggestedScore <= 1000
                    ? suggestedScore : q.question_type === 'detailed_answer' ? 12 : 5;
                window.PaperStore.cart.push({ id: qid, score });
                window.PaperStore.questionsMap[qid] = q;
                addedIds.add(qid);
                addedCount++;
            });
            const warnings = Array.isArray(data.warnings) ? data.warnings.filter(item => typeof item === 'string' && item) : [];
            const analysis = typeof data.ai_analysis === 'string' ? data.ai_analysis.trim() : '';
            const countNote = `本次新增 ${addedCount} / ${effectiveLimit} 题；当前卷面共 ${window.PaperStore.cart.length} 题。`;
            window.PaperStore.meta.ai_analysis = [countNote, analysis, warnings.length ? `提示：\n${warnings.join('\n')}` : ''].filter(Boolean).join('\n\n');
            window.PaperStore.meta.ai_model_used = data.fallback ? '本地规则选题' : (data.model_used || 'AI');
            window.PaperStore.meta.ai_selection_summary = data.selection_summary || null;
            if (Array.isArray(data.selection_summary?.groups)) {
                data.selection_summary.groups = data.selection_summary.groups.map(group => {
                    const row = window.PaperStore.aiBlueprint?.[group.index] || group.constraints || {};
                    const ids = (group.ids || []).map(id => Number(data.adoptions ? data.adoptions[id] : id))
                        .filter(id => addedIds.has(id));
                    return {...group, label:describeBlueprintGroup(row), added:ids.length, added_ids:ids};
                });
            }
            window.PaperStore.meta.ai_reference_profile = data.reference_profile || null;
            saveMetaToStorage();
            saveCartToStorage();
            renderBlueprintResult();
            renderPart3QuestionStream();
            window.renderPaperCanvas();
            if (window.showToast) {
                const hasShortfall = Number(data.selection_summary?.shortfall) > 0 || (!data.adoptions && addedCount < effectiveLimit);
                const limited = Boolean(data.fallback) || warnings.length > 0 || hasShortfall;
                const suffix = data.fallback ? '，本次使用本地规则，请核对选题依据。'
                    : hasShortfall ? '，未达到目标题量，请查看选题说明。'
                    : warnings.length ? '，请查看选题提示。' : '。';
                window.showToast(`已新增 ${addedCount} / ${effectiveLimit} 道题${suffix}`, limited ? 'warning' : 'success');
            }
        } catch (error) {
            if (window.showToast) window.showToast(error.message || '智能选题请求异常，请重试。', 'error');
        } finally {
            paperAiSelectionInFlight = false;
            setPaperAiSelectionBusy(false);
        }
    };

    window.findPaperVariants = async function (qid) {
        if (!beginPaperAction('variants', '查找变式')) return;
        try {
            const store = window.PaperStore;
            const {cart, meta} = store;
            const signature = () => JSON.stringify([getPaperCartSignature(), paperSelectionFilters(),
                window.activeCurriculumVersion, store.filters.tab, meta]);
            const expected = signature();
            const current = () => store.activeWorkspace === 'paper' && store.cart === cart
                && store.meta === meta && signature() === expected;
            const filters = paperSelectionFilters();
            // A #number locates the example. Applying it to the alternatives
            // would leave exactly the one record we must exclude.
            const byNumber = /^#\d+$/.test((filters.keyword || '').trim());
            if (byNumber) filters.keyword = '';
            const chosen = await window.reviewPaperVariants({
                request: {question_id: qid, exclude_ids: cart.map(item => Number(item.id)),
                    expected_version_code: window.activeCurriculumVersion || null},
                filters, byNumber, current,
                edited: cart.some(item => item.id === qid && item.content_override != null),
                describe: q => [getQuestionTypeCn(q.question_type),
                    paperDifficultyOptions().find(row => row.value === q.difficulty)?.label].filter(Boolean).join(' · ')
            });
            if (!chosen?.length) return;
            if (!current()) {
                window.showToast?.('卷面或筛选已变化，请重新查找变式。', 'warning');
                return;
            }
            let added = 0;
            for (const {variant_match, selection_revision, selection_image_hashes, ...q} of chosen) {
                if (q.id === qid || window.isInCart(q.id)) continue;
                store.questionsMap[q.id] = q;
                seedPaperAnswerCache(q);
                cart.push({id: q.id, score: q.question_type === 'detailed_answer' ? 12 : 5});
                added++;
            }
            if (!added) return;
            saveCartToStorage();
            renderPart3QuestionStream();
            window.renderPaperCanvas();
            window.showToast?.('已加入 ' + added + ' 道变式题。', 'success');
        } catch (error) {
            window.showToast?.(error.message || '暂时无法查找变式。', 'error');
        } finally {
            finishPaperAction('variants');
        }
    };

    window.clearAiAnalysis = function () {
        delete window.PaperStore.meta.ai_analysis;
        delete window.PaperStore.meta.ai_model_used;
        delete window.PaperStore.meta.ai_selection_summary;
        delete window.PaperStore.meta.ai_reference_profile;
        renderBlueprintResult();
        saveMetaToStorage();
        window.renderPaperCanvas();
    };

    function getPaperStreamPageNumbers(currentPage, totalPages) {
        const safeTotalPages = Math.max(1, parseInt(totalPages, 10) || 1);
        const safeCurrentPage = clampPaperStreamPage(currentPage, safeTotalPages);
        if (safeTotalPages <= 7) {
            return Array.from({ length: safeTotalPages }, (_, index) => index + 1);
        }

        const pages = [1];
        const windowStart = Math.max(2, safeCurrentPage - 1);
        const windowEnd = Math.min(safeTotalPages - 1, safeCurrentPage + 1);
        if (windowStart > 2) pages.push(null);
        for (let page = windowStart; page <= windowEnd; page += 1) pages.push(page);
        if (windowEnd < safeTotalPages - 1) pages.push(null);
        pages.push(safeTotalPages);
        return pages;
    }

    function renderPaperStreamPagination(tabName, currentPage, total, totalPages) {
        const safeTotal = Math.max(0, parseInt(total, 10) || 0);
        const safeTotalPages = Math.max(1, parseInt(totalPages, 10) || 1);
        const safeCurrentPage = clampPaperStreamPage(currentPage, safeTotalPages);
        const pageNumbers = getPaperStreamPageNumbers(safeCurrentPage, safeTotalPages);
        const pageDigits = Math.max(3, String(safeTotalPages).length);
        const baseButtonClass = 'min-w-[32px] h-8 px-2 rounded-lg border text-xs font-semibold transition-colors disabled:cursor-not-allowed disabled:opacity-35';
        const inactiveButtonClass = `${baseButtonClass} border-slate-200 bg-white text-slate-600 hover:border-brand-200 hover:text-brand-700 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-300`;

        return `
            <nav class="mt-5 flex flex-wrap items-center justify-between gap-3 border-t border-slate-200/70 pt-4 dark:border-slate-700/70"
                aria-label="${tabName === 'selected' ? '已选试题' : '全库试题'}分页">
                <span class="text-xs text-slate-500 dark:text-slate-400">共 ${safeTotal} 题 / ${safeTotalPages} 页</span>
                <div class="flex flex-wrap items-center justify-end gap-1.5">
                    <button type="button" onclick="window.changePaperStreamPage('${tabName}', ${safeCurrentPage - 1})"
                        ${safeCurrentPage <= 1 ? 'disabled' : ''}
                        class="${inactiveButtonClass}">
                        上一页
                    </button>
                    ${pageNumbers.map(page => page === null
                        ? '<span class="min-w-[24px] text-center text-xs text-slate-400" aria-hidden="true">…</span>'
                        : `<button type="button" onclick="window.changePaperStreamPage('${tabName}', ${page})"
                            ${page === safeCurrentPage ? 'aria-current="page"' : ''}
                            class="${page === safeCurrentPage
                                ? `${baseButtonClass} border-brand-500 bg-brand-600 text-white shadow-sm`
                                : inactiveButtonClass}">
                            ${page}
                        </button>`).join('')}
                    <button type="button" onclick="window.changePaperStreamPage('${tabName}', ${safeCurrentPage + 1})"
                        ${safeCurrentPage >= safeTotalPages ? 'disabled' : ''}
                        class="${inactiveButtonClass}">
                        下一页
                    </button>
                </div>
                ${safeTotalPages > 1 ? `
                    <form class="flex items-center gap-1.5" style="--pagination-digits-width: ${pageDigits}ch"
                        onsubmit="event.preventDefault(); window.changePaperStreamPage('${tabName}', this.elements.page.valueAsNumber)">
                        <label class="pagination-page-label text-slate-500 dark:text-slate-400">第
                            <input type="number" name="page" aria-label="跳转页码" inputmode="numeric"
                                min="1" max="${safeTotalPages}" step="1" required value="${safeCurrentPage}"
                                class="pagination-jump-input h-8">
                            页
                        </label>
                        <button type="submit" class="${inactiveButtonClass}">跳转</button>
                    </form>
                ` : ''}
            </nav>
        `;
    }

    function scrollPaperQuestionStreamToTop() {
        const stream = document.getElementById('paperQuestionStream');
        // Keep pagination inside the list: scrollIntoView also scrolls the page's ancestors.
        if (stream) stream.scrollTop = 0;
    }

    window.retryPaperBankQuestions = async function () {
        const pagination = window.PaperStore.streamPagination.all;
        const shouldRender = await fetchBankQuestions(pagination.retryPage || pagination.page || 1);
        if (shouldRender) renderPart3QuestionStream();
    };

    window.retryPaperCartQuestions = async function () {
        const actionKey = 'reload-cart';
        if (!beginPaperAction(actionKey, '重新加载卷面')) return;
        const expectedSignature = getPaperCartSignature();
        const expectedCart = window.PaperStore.cart;
        const expectedLoadState = window.PaperStore.cartQuestionLoad;
        let freshConfirmedMissingIds = [];
        try {
            const loadingPromise = ensureCartQuestionsLoaded({
                revalidateAll: true,
                onConfirmedMissing(ids) { freshConfirmedMissingIds = ids; }
            });
            renderPart3QuestionStream();
            window.renderPaperCanvas();
            await loadingPromise;
            if (!isPaperCartSnapshotCurrent(expectedSignature, '重新加载')) return;
            if (window.PaperStore.cart !== expectedCart
                    || window.PaperStore.cartQuestionLoad !== expectedLoadState) {
                if (window.showToast) window.showToast('卷面状态已变化，请重新操作。', 'warning');
                return;
            }
            removeConfirmedMissingPaperCartQuestions(freshConfirmedMissingIds, true);
        } finally {
            finishPaperAction(actionKey);
            renderPart3QuestionStream();
            window.renderPaperCanvas();
        }
    };

    window.removeMissingPaperCartQuestions = function () {
        return removeConfirmedMissingPaperCartQuestions();
    };

    function removeConfirmedMissingPaperCartQuestions(requestedIds = null, skipConfirmation = false) {
        const loadState = window.PaperStore.cartQuestionLoad;
        if (loadState.loading || cartQuestionsLoadPromise) return;
        const allowedIds = requestedIds === null ? null : new Set(
            Array.from(requestedIds).map(qid => parseInt(qid, 10))
        );
        const removableIds = new Set(
            (loadState.confirmedMissingIds || [])
                .map(qid => parseInt(qid, 10))
                .filter(qid => qid && (allowedIds === null || allowedIds.has(qid))
                    && window.PaperStore.cart.some(
                    item => parseInt(item.id, 10) === qid
                ))
        );
        if (removableIds.size === 0) {
            renderPart3QuestionStream();
            window.renderPaperCanvas();
            return;
        }
        if (!skipConfirmation
                && !confirm(`确定从卷面移除这 ${removableIds.size} 道已失效题目吗？其他已选题目会保留。`)) return;

        const previousLength = window.PaperStore.cart.length;
        window.PaperStore.cart = window.PaperStore.cart.filter(item => {
            return !removableIds.has(parseInt(item.id, 10));
        });
        const removedCount = previousLength - window.PaperStore.cart.length;
        removableIds.forEach(qid => {
            window.PaperStore.expandedAnswerIds.delete(qid);
            delete window.PaperStore.answerErrors[qid];
            delete window.PaperStore.answerCache[qid];
        });
        loadState.loading = false;
        loadState.confirmedMissingIds = (loadState.confirmedMissingIds || [])
            .filter(qid => !removableIds.has(parseInt(qid, 10)));
        loadState.failedIds = (loadState.failedIds || [])
            .filter(qid => !removableIds.has(parseInt(qid, 10)));
        loadState.missingIds = getMissingCartQuestionIds();
        loadState.error = buildCartQuestionLoadError(
            loadState.confirmedMissingIds,
            loadState.failedIds
        );
        saveCartToStorage();
        clampStoredPaperStreamPages();
        renderPart3QuestionStream();
        window.renderPaperCanvas();
        if (removedCount > 0 && window.showToast) {
            window.showToast(`已移除 ${removedCount} 道失效题目，其他已选题目已保留。`, 'success');
        }
    }

    window.changePaperStreamPage = async function (tabName, requestedPage) {
        if (!['all', 'selected'].includes(tabName)) return;

        if (tabName === 'selected') {
            window.PaperStore.streamPagination.selected.page = clampPaperStreamPage(
                requestedPage,
                getSelectedPaperTotalPages()
            );
            await ensureCartQuestionsLoaded();
            renderPart3QuestionStream();
            scrollPaperQuestionStreamToTop();
            return;
        }

        const allPagination = window.PaperStore.streamPagination.all;
        const targetPage = clampPaperStreamPage(requestedPage, allPagination.totalPages);
        if (targetPage === allPagination.page) return;
        const shouldRender = await fetchBankQuestions(targetPage);
        if (shouldRender) {
            renderPart3QuestionStream();
            scrollPaperQuestionStreamToTop();
        }
    };

    // Switch Part 3 Tab ('all' or 'selected') while preserving each tab's page.
    window.switchPaperStreamTab = async function (tabName) {
        if (!['all', 'selected'].includes(tabName)) return;
        window.PaperStore.filters.tab = tabName;
        clampStoredPaperStreamPages();
        if (tabName === 'selected') {
            const loadingPromise = ensureCartQuestionsLoaded();
            renderPart3QuestionStream();
            await loadingPromise;
        }
        renderPart3QuestionStream();
        scrollPaperQuestionStreamToTop();
    };

    function getPaperQuestionAnswerState(q) {
        const answerExpanded = window.PaperStore.expandedAnswerIds.has(q.id);
        const answerLoading = window.PaperStore.answerLoadingIds.has(q.id);
        const answerError = window.PaperStore.answerErrors[q.id] || '';
        const answerCached = hasCachedPaperAnswer(q.id);
        const answerText = answerCached ? window.PaperStore.answerCache[q.id] : '';
        const answerAvailabilityKnown = typeof q.has_answer === 'boolean' || answerCached;
        const hasAnswer = Boolean((answerText || '').trim()) || q.has_answer === true || !answerAvailabilityKnown;

        let answerBodyHtml = '';
        if (answerExpanded) {
            if (answerLoading) {
                answerBodyHtml = `
                    <div class="flex items-center justify-center gap-2 py-5 text-xs text-slate-500 dark:text-slate-400" aria-live="polite">
                        <i class="fa-solid fa-spinner fa-spin text-brand-500"></i>
                        <span>正在加载答案与解析...</span>
                    </div>
                `;
            } else if (answerError) {
                answerBodyHtml = `
                    <div class="flex flex-wrap items-center justify-between gap-2 py-3 text-xs text-rose-600 dark:text-rose-300" role="alert">
                        <span><i class="fa-solid fa-circle-exclamation mr-1"></i>${escapeHtml(answerError)}</span>
                        <button type="button" onclick="window.retryPaperQuestionAnswer(${q.id})"
                            class="px-3 py-1.5 rounded-lg border border-rose-200 bg-white hover:bg-rose-50 font-semibold transition-colors dark:bg-slate-800 dark:border-rose-900/60 dark:hover:bg-slate-700">
                            重试
                        </button>
                    </div>
                `;
            } else if ((answerText || '').trim()) {
                answerBodyHtml = typeof window.parseMarkdownWithMath === 'function'
                    ? window.parseMarkdownWithMath(answerText, {}, {
                        field: 'answer_markdown', source: answerText, sourceQuestionId: q.id, originalSource: answerText,
                        references: Array.isArray(q.question_references) ? q.question_references : [],
                        isCurrent: () => window.PaperStore.answerCache[q.id] === answerText
                            && window.PaperStore.expandedAnswerIds.has(q.id)
                    })
                    : window.MathBankSafe.sanitizeRichHtml(answerText);
            } else {
                answerBodyHtml = '<p class="py-3 text-xs text-slate-400 italic">本题暂无答案与解析。</p>';
            }
        }
        return { answerExpanded, answerLoading, hasAnswer, answerBodyHtml };
    }

    function renderPaperAnswerMath(qid) {
        const answerEl = document.getElementById(`paper-q-answer-content-${qid}`);
        if (!answerEl || window.PaperStore.answerLoadingIds.has(qid)
                || window.PaperStore.answerErrors[qid] || typeof renderMathInElement !== 'function') return;
        try {
            renderMathInElement(answerEl, {
                delimiters: [
                    { left: '$$', right: '$$', display: true },
                    { left: '$', right: '$', display: false },
                    { left: '\\(', right: '\\)', display: false },
                    { left: '\\[', right: '\\]', display: true }
                ],
                mathbankCache: true, throwOnError: false
            });
        } catch (e) { }
        initializeAutoFigureSizing(answerEl);
    }

    function refreshPaperQuestionReferenceStem(question) {
        if (window.PaperStore.cart.some(item => Number(item.id) === Number(question.id))) {
            schedulePaperReferenceCanvasRefresh();
        }
        const stem = document.getElementById(`paper-q-render-${question.id}`);
        if (!stem) return;
        const scrollLeft = stem.scrollLeft;
        const formulaScrolls = Array.from(stem.querySelectorAll('.katex-display')).map(node => node.scrollLeft);
        stem.innerHTML = formatQuestionContentHtml(question.content, question.id,
            getQuestionFigAlign(question), false, false, getQuestionFigSize(question), question.image_layouts || {});
        try {
            renderMathInElement(stem, {
                delimiters: [
                    {left: '$$', right: '$$', display: true}, {left: '$', right: '$', display: false},
                    {left: '\\(', right: '\\)', display: false}, {left: '\\[', right: '\\]', display: true}
                ], mathbankCache: true, throwOnError: false
            });
            if (typeof window.adaptChoicesGridLayout === 'function') window.adaptChoicesGridLayout(stem);
        } catch (_) { }
        initializeAutoFigureSizing(stem);
        stem.scrollLeft = scrollLeft;
        Array.from(stem.querySelectorAll('.katex-display')).forEach((node, index) => {
            node.scrollLeft = formulaScrolls[index] || 0;
        });
    }

    let referenceCanvasFrame = null;
    let referenceCanvasPending = false;
    const referenceCanvasComposing = new Set();
    function hasActiveReferenceCanvasEditor(canvas) {
        if (!canvas) return false;
        for (const element of referenceCanvasComposing) {
            if (!element.isConnected) referenceCanvasComposing.delete(element);
            else if (canvas.contains(element)) return true;
        }
        const active = document.activeElement;
        return Boolean(active && canvas.contains(active) && (
            active.matches('input,textarea,select') || active.isContentEditable
            || active.closest('[contenteditable="true"],[contenteditable=""]')
        ));
    }
    function schedulePaperReferenceCanvasRefresh() {
        referenceCanvasPending = true;
        if (referenceCanvasFrame !== null) return;
        referenceCanvasFrame = requestAnimationFrame(() => {
            referenceCanvasFrame = null;
            const canvas = document.getElementById('paperCanvasSection');
            // Reference updates arrive independently of title/field input.
            // Replacing the canvas during focus or IME composition would lose
            // the editable node, caret and unfinished composition text.
            if (hasActiveReferenceCanvasEditor(canvas)) return;
            referenceCanvasPending = false;
            const scrollTop = canvas ? canvas.scrollTop : 0;
            window.renderPaperCanvas();
            if (canvas) canvas.scrollTop = scrollTop;
        });
    }
    if (typeof document.addEventListener === 'function') {
        document.addEventListener('compositionstart', event => {
            const canvas = document.getElementById('paperCanvasSection');
            if (canvas && canvas.contains(event.target)) referenceCanvasComposing.add(event.target);
        }, true);
        document.addEventListener('compositionend', event => {
            referenceCanvasComposing.delete(event.target);
            if (referenceCanvasPending) schedulePaperReferenceCanvasRefresh();
        }, true);
        document.addEventListener('blur', event => {
            const canvas = document.getElementById('paperCanvasSection');
            if (referenceCanvasPending && canvas && canvas.contains(event.target)) schedulePaperReferenceCanvasRefresh();
        }, true);
    }

    function updatePaperQuestionAnswer(qid) {
        const stream = document.getElementById('paperQuestionStream');
        const button = document.getElementById(`paper-answer-toggle-${qid}`);
        const section = document.getElementById(`paper-q-answer-${qid}`);
        const content = document.getElementById(`paper-q-answer-content-${qid}`);
        const q = window.PaperStore.questionsMap[qid];
        // A delayed response must not replace a newly selected page or workspace.
        if (!stream || !button || !section || !content || !q) return;
        const streamTop = stream.getBoundingClientRect().top;
        const anchor = Array.from(stream.querySelectorAll('.paper-resource-card'))
            .find(card => card.getBoundingClientRect().bottom > streamTop);
        const anchorTop = anchor ? anchor.getBoundingClientRect().top : null;
        const { answerExpanded, answerLoading, hasAnswer, answerBodyHtml } = getPaperQuestionAnswerState(q);
        const hint = answerExpanded ? '收起本题答案与解析' : (hasAnswer ? '查看本题答案与解析' : '本题暂无答案');
        button.setAttribute('aria-expanded', String(answerExpanded));
        button.setAttribute('aria-busy', String(answerLoading));
        button.setAttribute('data-tooltip', hint);
        button.disabled = !hasAnswer && !answerExpanded;
        button.classList.toggle('is-expanded', answerExpanded);
        button.querySelector('i').className = `fa-solid ${answerLoading ? 'fa-spinner fa-spin' : (answerExpanded ? 'fa-eye-slash' : 'fa-eye')}`;
        button.querySelector('span').textContent = answerLoading ? '加载中' : (answerExpanded ? '收起答案' : (hasAnswer ? '查看答案' : '暂无答案'));
        section.hidden = !answerExpanded;
        content.innerHTML = answerBodyHtml;
        if (answerExpanded) renderPaperAnswerMath(qid);
        const collapseButton = document.getElementById('paperCollapseAnswersBtn');
        if (collapseButton) {
            const hasExpanded = Array.from(stream.querySelectorAll('.paper-answer-toggle'))
                .some(item => item.getAttribute('aria-expanded') === 'true');
            collapseButton.style.visibility = hasExpanded ? 'visible' : 'hidden';
            collapseButton.disabled = !hasExpanded;
        }
        // Measure at completion, so users can keep scrolling while the request runs.
        if (anchor && anchor.isConnected) {
            stream.scrollTop += anchor.getBoundingClientRect().top - anchorTop;
        }
    }

    let paperStreamLayoutRevision = 0;
    let paperStreamLayoutFrame = null;

    function reorderControls(cart, cartIndex) {
        return `
            <button onclick="window.movePaperQuestion(${cartIndex}, 'up')" ${cartIndex === 0 ? 'disabled' : ''}
                class="paper-resource-reorder" title="上移" aria-label="上移本题">
                <i class="fa-solid fa-arrow-up text-xs"></i>
            </button>
            <button onclick="window.movePaperQuestion(${cartIndex}, 'down')" ${cartIndex === cart.length - 1 ? 'disabled' : ''}
                class="paper-resource-reorder" title="下移" aria-label="下移本题">
                <i class="fa-solid fa-arrow-down text-xs"></i>
            </button>
        `;
    }

    function cartControls(q, inCart, currentScore) {
        return inCart ? `
            <!-- Score Selector -->
            <label class="paper-score-pill">
                <input type="number" min="0" max="100" value="${escapeHtml(currentScore)}"
                    onchange="window.updatePaperQuestionScore(${q.id}, this.value)"
                    aria-label="题目 #${escapeHtml(q.seq_num !== undefined ? q.seq_num : q.id)} 的分值"
                    class="text-center text-xs font-semibold rounded-md">
                <span aria-hidden="true">分</span>
            </label>

            <!-- Remove Button -->
            <button onclick="window.removeFromCart(${q.id})"
                class="paper-cart-action is-selected" title="点击移出试卷" aria-label="已入卷，点击移出本题">
                <i class="fa-solid fa-check text-xs"></i>
                <span>已入卷</span>
            </button>
        ` : `
            <!-- Add Button -->
            <button onclick="window.addToCart(${q.id})"
                class="paper-cart-action">
                <i class="fa-solid fa-plus text-xs"></i>
                <span>加入试卷</span>
            </button>
        `;
    }

    function cardClasses(inCart) {
        const cardBorderClass = inCart
            ? 'border-brand-500 ring-2 ring-brand-500/20 bg-brand-50/10 dark:border-brand-500/60 dark:bg-brand-900/20'
            : 'border-slate-200/80 hover:border-brand-200/80 bg-white/80 dark:bg-slate-800/80 dark:border-slate-700/70';
        return `paper-resource-card p-5 rounded-2xl border ${cardBorderClass} shadow-sm hover:shadow-md transition-all`;
    }

    function controlNodes(markup) {
        const template = document.createElement('template');
        template.innerHTML = markup;
        return Array.from(template.content.children);
    }

    // Only user cart actions may recycle cards. Fetches, tab switches and
    // layout/reference refreshes retain the normal page rendering path.
    function refreshCart() {
        const container = document.getElementById('paperQuestionStream');
        const store = window.PaperStore;
        const selected = store.filters.tab === 'selected';
        const ready = container?.getAttribute('aria-busy') === 'false' && !paperStreamLayoutFrame
            && container.children.length === 3 && container.querySelector('[data-paper-card-list]')
            && container.querySelector('.paper-stream-tabs button:last-child')?.getAttribute('aria-pressed') === String(selected)
            && !(selected && (store.cartQuestionLoad.error || store.cartQuestionLoad.loading));
        const cards = new Map();
        if (ready) {
            container.querySelectorAll('.paper-resource-card').forEach(card => {
                cards.set(Number(card.dataset.paperQuestionId), card);
            });
        }
        renderStreamPage(cards);
    }

    function renderPart3QuestionStream() {
        renderStreamPage(null);
    }

    function renderStreamPage(cards) {
        const container = document.getElementById('paperQuestionStream');
        if (!container) return;
        const layoutRevision = ++paperStreamLayoutRevision;
        if (paperStreamLayoutFrame && typeof cancelAnimationFrame === 'function') cancelAnimationFrame(paperStreamLayoutFrame);
        paperStreamLayoutFrame = null;
        const savedScrollTop = container.scrollTop;
        const activeWorkspace = window.PaperStore.activeWorkspace;

        const cart = window.PaperStore.cart;
        const bankQuestions = window.PaperStore.bankQuestions;
        const currentTab = window.PaperStore.filters.tab || 'all';
        const candidateLabel = window.PaperStore.filters.keyword?.trim() || paperFilterCount() ? '筛选结果' : '全库试题';
        const pagination = window.PaperStore.streamPagination;
        const cartLoadState = window.PaperStore.cartQuestionLoad;
        clampStoredPaperStreamPages();
        container.setAttribute(
            'aria-busy',
            (currentTab === 'all' ? pagination.all.loading : cartLoadState.loading) ? 'true' : 'false'
        );

        // Prepare one page while retaining the full-cart index for reorder actions.
        let displayEntries = [];
        let currentPage = pagination.all.page;
        let total = pagination.all.total;
        let totalPages = pagination.all.totalPages;
        if (currentTab === 'selected') {
            total = cart.length;
            totalPages = getSelectedPaperTotalPages();
            currentPage = clampPaperStreamPage(pagination.selected.page, totalPages);
            pagination.selected.page = currentPage;
            const startIndex = (currentPage - 1) * PAPER_STREAM_PAGE_SIZE;
            displayEntries = cart
                .slice(startIndex, startIndex + PAPER_STREAM_PAGE_SIZE)
                .map((item, pageIndex) => ({
                    question: window.PaperStore.questionsMap[item.id],
                    cartIndex: startIndex + pageIndex
                }))
                .filter(entry => Boolean(entry.question));
        } else {
            currentPage = clampPaperStreamPage(pagination.all.page, pagination.all.totalPages);
            pagination.all.page = currentPage;
            displayEntries = bankQuestions.map(question => ({ question, cartIndex: -1 }));
        }
        let displayList = displayEntries.map(entry => entry.question);
        const hasVisibleExpandedAnswers = displayList.some(
            q => q && window.PaperStore.expandedAnswerIds.has(q.id)
        );

        let html = `
            <!-- Part 3 Stream Header Bar -->
            <div id="paperQuestionStreamTop" class="flex flex-wrap items-center justify-between gap-2 pb-3 mb-4 border-b border-slate-200/60 dark:border-slate-700/60">
                <div class="paper-stream-tabs flex items-center space-x-1.5 bg-slate-200/60 p-1 rounded-xl dark:bg-slate-800">
                    <button type="button" onclick="switchPaperStreamTab('all')" aria-pressed="${currentTab === 'all'}"
                        class="px-3 py-1 rounded-lg text-xs font-bold transition-all ${currentTab === 'all' ? 'bg-white text-brand-600 shadow-sm dark:bg-slate-700 dark:text-brand-200' : 'text-slate-500 hover:text-slate-800 dark:text-slate-400'}">
                        ${candidateLabel} (${Number.isInteger(pagination.all.total) ? pagination.all.total : '—'})
                    </button>
                    <button type="button" onclick="switchPaperStreamTab('selected')" aria-pressed="${currentTab === 'selected'}"
                        class="px-3 py-1 rounded-lg text-xs font-bold transition-all ${currentTab === 'selected' ? 'bg-white text-brand-600 shadow-sm dark:bg-slate-700 dark:text-brand-200' : 'text-slate-500 hover:text-slate-800 dark:text-slate-400'}">
                        已选试题 (${cart.length})
                    </button>
                </div>

                <div class="flex flex-wrap items-center justify-end gap-3">
                    <button type="button" id="paperCollapseAnswersBtn" onclick="window.collapseAllPaperAnswers()"
                        aria-label="收起全部答案" title="收起全部答案" ${hasVisibleExpandedAnswers ? '' : 'disabled'}
                        style="visibility: ${hasVisibleExpandedAnswers ? 'visible' : 'hidden'}"
                        class="paper-collapse-answers text-xs font-medium text-slate-500 hover:text-brand-600">
                        <i class="fa-solid fa-eye-slash" aria-hidden="true"></i>
                    </button>
                </div>
            </div>
        `;

        if (currentTab === 'all' && pagination.all.loading) {
            html += `
                <div class="ui-state ui-state-loading min-h-[220px] rounded-2xl border border-slate-200/80 bg-white/60 dark:border-slate-700 dark:bg-slate-800/50" role="status" aria-live="polite">
                    <span class="ui-state-icon" aria-hidden="true"><i class="fa-solid fa-spinner fa-spin"></i></span>
                    <strong class="ui-state-title">正在加载题库第 ${pagination.all.retryPage || 1} 页</strong>
                    <span class="ui-state-description">正在读取当前筛选条件下的题目资源。</span>
                </div>
            `;
            container.innerHTML = html;
            return;
        }

        if (currentTab === 'all' && pagination.all.error) {
            html += `
                <div class="ui-state ui-state-error min-h-[220px] rounded-2xl border border-rose-200 bg-rose-50/60 px-5 dark:border-rose-900/60 dark:bg-rose-950/30" role="alert">
                    <span class="ui-state-icon" aria-hidden="true"><i class="fa-solid fa-circle-exclamation"></i></span>
                    <strong class="ui-state-title">${escapeHtml(pagination.all.error)}</strong>
                    <span class="ui-state-description">${Number.isInteger(pagination.all.total)
                        ? `上次成功加载时共 ${pagination.all.total} 题，本次请求尚未完成。`
                        : '当前筛选结果总数尚未确认。'}</span>
                    <button type="button" onclick="window.retryPaperBankQuestions()" class="ui-state-action">重新加载</button>
                </div>
            `;
            container.innerHTML = html;
            return;
        }

        if (currentTab === 'selected' && cartLoadState.error) {
            html += `
                <div class="mb-4 flex flex-wrap items-center justify-between gap-3 rounded-xl border border-amber-200 bg-amber-50/70 px-4 py-3 text-xs text-amber-800 dark:border-amber-900/60 dark:bg-amber-950/30 dark:text-amber-200" role="alert">
                    <span><i class="fa-solid fa-triangle-exclamation mr-1.5"></i>${escapeHtml(cartLoadState.error)}</span>
                    <span class="flex flex-wrap items-center gap-2">
                        <button type="button" onclick="window.retryPaperCartQuestions()" ${cartLoadState.loading ? 'disabled' : ''} aria-busy="${cartLoadState.loading ? 'true' : 'false'}" class="rounded-lg border border-amber-300 bg-white px-3 py-1.5 font-semibold hover:bg-amber-100 disabled:cursor-wait disabled:opacity-60 dark:border-amber-800 dark:bg-slate-800 dark:hover:bg-slate-700">重新加载</button>
                        ${(cartLoadState.confirmedMissingIds || []).length > 0 ? `
                            <button type="button" onclick="window.removeMissingPaperCartQuestions()" class="rounded-lg border border-rose-300 bg-white px-3 py-1.5 font-semibold text-rose-600 hover:bg-rose-50 dark:border-rose-800 dark:bg-slate-800 dark:text-rose-300 dark:hover:bg-slate-700">只移除确认失效题</button>
                        ` : ''}
                    </span>
                </div>
            `;
        } else if (currentTab === 'selected' && cartLoadState.loading) {
            html += `
                <div class="mb-4 flex items-center gap-2 rounded-xl border border-brand-200 bg-brand-50/60 px-4 py-3 text-xs text-brand-700 dark:border-brand-900/60 dark:bg-brand-900/30 dark:text-brand-200" role="status" aria-live="polite">
                    <i class="fa-solid fa-spinner fa-spin"></i><span>正在加载已选题目...</span>
                </div>
            `;
        }

        if (displayList.length === 0) {
            const emptyTitle = currentTab === 'selected'
                ? (cart.length > 0 ? '已选题目暂未载入' : '尚未选择试题')
                : '未找到符合条件的题目';
            const emptyDescription = currentTab === 'selected'
                ? (cart.length > 0 ? '请重新加载已选题目后再预览或导出试卷。' : `从「${candidateLabel}」中加入的题目会按卷面顺序显示。`)
                : '请在上方调节学段、章节、题型、难度或搜索条件。';
            html += `
                <div class="ui-state ui-state-empty py-20 bg-white/50 backdrop-blur-md rounded-2xl border border-dashed border-slate-300 dark:bg-slate-800/40 dark:border-slate-700">
                    <div class="ui-state-icon w-12 h-12 rounded-2xl bg-brand-50 text-brand-500 flex items-center justify-center text-xl dark:bg-slate-800">
                        <i class="fa-solid fa-folder-open"></i>
                    </div>
                    <h4 class="ui-state-title font-semibold text-slate-700 dark:text-slate-200">${emptyTitle}</h4>
                    <p class="ui-state-description text-xs text-slate-500 max-w-xs text-center">${emptyDescription}</p>
                </div>
            `;
            html += renderPaperStreamPagination(currentTab, currentPage, total, totalPages);
            container.innerHTML = html;
            return;
        }

        html += `<div class="space-y-4" data-paper-card-list>`;

        const retained = new Map();
        displayEntries.forEach((entry) => {
            const q = entry.question;
            const cartIndex = entry.cartIndex;
            const inCart = window.isInCart(q.id);
            const cartItem = cart.find(it => it.id === q.id);
            const currentScore = cartItem ? cartItem.score : (q.question_type === 'detailed_answer' ? 12 : 5);
            const old = cards?.get(q.id);
            const changed = old && old.dataset.inCart !== String(inCart);
            // Joining/leaving the cart can change an image's layout and menu.
            // Only rebuild that card, including any expanded answer images.
            if (old && !(changed && old.querySelector('img'))) {
                if (changed) {
                    old.dataset.inCart = String(inCart);
                    old.className = cardClasses(inCart);
                    old.querySelector('.paper-score-pill')?.remove();
                    old.querySelector('.paper-cart-action').replaceWith(...controlNodes(cartControls(q, inCart, currentScore)));
                }
                if (currentTab === 'selected') {
                    const heading = old.querySelector('.paper-resource-heading');
                    heading.querySelectorAll('.paper-resource-reorder').forEach(button => button.remove());
                    heading.append(...controlNodes(reorderControls(cart, cartIndex)));
                }
                retained.set(q.id, old);
                html += `<div data-paper-kept-card="${q.id}"></div>`;
                return;
            }
            const qTypeLabel = getQuestionTypeCn(q.question_type);
            const diffTag = getDifficultyBadge(q.difficulty);
            const usageCount = q.usage_count || 0;
            const questionSource = typeof q.source === 'string' ? q.source.trim() : '';
            seedPaperAnswerCache(q);
            const { answerExpanded, answerLoading, hasAnswer, answerBodyHtml } = getPaperQuestionAnswerState(q);

            html += `
                <div data-paper-question-id="${q.id}" data-in-cart="${inCart}" class="${cardClasses(inCart)}">
                    <!-- Card Top Controls Bar -->
                    <div class="paper-resource-header">
                        <div class="paper-resource-heading">
                            <span class="font-bold text-slate-800 dark:text-slate-100 text-sm">#${escapeHtml(q.seq_num !== undefined ? q.seq_num : q.id)}</span>
                            <span class="px-2 py-0.5 rounded-lg text-xs font-semibold bg-brand-50 text-brand-600 border border-brand-200/50 dark:bg-brand-900/30 dark:text-brand-200 dark:border-brand-900/50">${escapeHtml(qTypeLabel)}</span>
                            ${inCart && currentTab === 'selected' ? reorderControls(cart, cartIndex) : ''}

                        </div>

                        <div class="paper-resource-actions">
                            <button type="button" class="paper-find-variants" aria-haspopup="dialog"
                                onclick="window.findPaperVariants(${q.id})" title="在题库里找同解法、同易错点或题干相近的题">
                                <i class="fa-solid fa-code-branch" aria-hidden="true"></i><span>找变式</span>
                            </button>
                            <button type="button" id="paper-answer-toggle-${q.id}"
                                onclick="window.togglePaperQuestionAnswer(${q.id})"
                                aria-expanded="${answerExpanded ? 'true' : 'false'}"
                                aria-controls="paper-q-answer-${q.id}" aria-busy="${answerLoading ? 'true' : 'false'}"
                                ${!hasAnswer && !answerExpanded ? 'disabled' : ''}
                                title="${answerExpanded ? '收起本题答案与解析' : (hasAnswer ? '查看本题答案与解析' : '本题暂无答案')}"
                                class="paper-answer-toggle ${answerExpanded ? 'is-expanded' : ''}">
                                <i class="fa-solid ${answerLoading ? 'fa-spinner fa-spin' : (answerExpanded ? 'fa-eye-slash' : 'fa-eye')}" aria-hidden="true"></i>
                                <span>${answerLoading ? '加载中' : (answerExpanded ? '收起答案' : (hasAnswer ? '查看答案' : '暂无答案'))}</span>
                            </button>

                            ${cartControls(q, inCart, currentScore)}
                        </div>
                    </div>

                    <div class="paper-resource-meta">
                        ${diffTag}
                        <span class="paper-resource-category" title="${escapeHtml([q.category_compulsory, q.category_chapter].filter(Boolean).join(' · '))}">${escapeHtml([q.category_compulsory, q.category_chapter].filter(Boolean).join(' · '))}</span>
                        ${usageCount ? `<span class="paper-resource-usage">引用 ${escapeHtml(usageCount)} 次</span>` : ''}
                    </div>
                    ${questionSource ? `<p class="paper-resource-source" data-tooltip="${escapeHtml(questionSource)}" data-tooltip-variant="paper-source"><span class="paper-resource-source-text">来源：${escapeHtml(questionSource)}</span></p>` : ''}

                    <!-- Full Question Render Content -->
                    <div class="question-full-render-box text-sm leading-relaxed text-slate-800 dark:text-slate-100 overflow-x-auto select-text" id="paper-q-render-${q.id}">
                        ${formatQuestionContentHtml(q.content, q.id, getQuestionFigAlign(q), false, false, getQuestionFigSize(q), q.image_layouts || {})}
                    </div>

                        <section id="paper-q-answer-${q.id}" ${answerExpanded ? '' : 'hidden'}
                            role="region"
                            aria-label="题目 #${escapeHtml(q.seq_num !== undefined ? q.seq_num : q.id)} 的参考答案与解析"
                            class="mt-4 pt-4 border-t border-dashed border-brand-200/80 dark:border-brand-900/70">
                            <div class="mb-2 flex items-center gap-2 text-xs font-bold text-brand-700 dark:text-brand-200">
                                <i class="fa-solid fa-signature"></i>
                                <span>参考答案与解析</span>
                            </div>
                            <div class="paper-answer-render-box rounded-xl border border-brand-100 bg-brand-50/40 px-4 py-3 text-sm leading-relaxed text-slate-800 overflow-x-auto select-text dark:border-brand-900/60 dark:bg-brand-900/20 dark:text-slate-100">
                                <div id="paper-q-answer-content-${q.id}">${answerBodyHtml}</div>
                            </div>
                        </section>
                </div>
            `;
        });

        html += `</div>`;
        html += renderPaperStreamPagination(currentTab, currentPage, total, totalPages);
        if (retained.size) {
            const template = document.createElement('template');
            template.innerHTML = html;
            const next = template.content;
            container.querySelector('#paperQuestionStreamTop').replaceWith(next.querySelector('#paperQuestionStreamTop'));
            if (currentTab === 'selected') container.querySelector('nav').replaceWith(next.querySelector('nav'));
            const list = container.querySelector('[data-paper-card-list]');
            for (const [id, card] of cards) if (!retained.has(id)) card.remove();
            let cursor = list.firstElementChild;
            for (const slot of Array.from(next.querySelector('[data-paper-card-list]').children)) {
                const card = retained.get(Number(slot.dataset.paperKeptCard)) || slot;
                if (cursor !== card) list.insertBefore(card, cursor);
                cursor = card.nextElementSibling;
            }
            displayList = displayList.filter(q => !retained.has(q.id));
        } else container.innerHTML = html;

        // Render a few full cards per frame when entering a page at its top.
        // Rebuilds that preserve a scrolled viewport stay synchronous so a later
        // callback cannot overwrite scrolling performed after an add/remove.
        const layoutQuestion = q => {
            const el = document.getElementById(`paper-q-render-${q.id}`);
            if (el) {
                const pointMeta = document.createElement('div');
                renderKnowledgePointBadges(pointMeta, q.knowledge_points || [], currentTab === 'all' ? KnowledgePointState.filter('paper') : null, true);
                if (pointMeta.childNodes.length) el.before(pointMeta);
            }
            if (el && typeof renderMathInElement === 'function') {
                try {
                    renderMathInElement(el, {
                        delimiters: [
                            { left: '$$', right: '$$', display: true },
                            { left: '$', right: '$', display: false },
                            { left: '\\(', right: '\\)', display: false },
                            { left: '\\[', right: '\\]', display: true }
                        ],
                        mathbankCache: true, throwOnError: false
                    });
                    if (typeof window.adaptChoicesGridLayout === 'function') {
                        window.adaptChoicesGridLayout(el);
                    }
                } catch (e) { }
            }

            if (window.PaperStore.expandedAnswerIds.has(q.id)) renderPaperAnswerMath(q.id);
        };
        if (savedScrollTop > 0 || displayList.length <= 6 || typeof requestAnimationFrame !== 'function') {
            displayList.forEach(layoutQuestion);
            initializeAutoFigureSizing(container);
            container.scrollTop = savedScrollTop;
        } else {
            container.setAttribute('aria-busy', 'true');
            let nextIndex = 0;
            const renderNextCards = () => {
                paperStreamLayoutFrame = null;
                if (layoutRevision !== paperStreamLayoutRevision || container.isConnected === false
                        || document.getElementById('paperQuestionStream') !== container) return;
                if (window.PaperStore.activeWorkspace !== activeWorkspace) {
                    container.setAttribute('aria-busy', 'false');
                    return;
                }
                const end = Math.min(nextIndex + 6, displayList.length);
                while (nextIndex < end) {
                    const question = displayList[nextIndex++];
                    layoutQuestion(question);
                    const card = document.getElementById(`paper-q-render-${question.id}`);
                    if (card) initializeAutoFigureSizing(card);
                }
                if (nextIndex < displayList.length) paperStreamLayoutFrame = requestAnimationFrame(renderNextCards);
                else {
                    const state = window.PaperStore;
                    const stillLoading = state.filters?.tab === 'selected'
                        ? state.cartQuestionLoad?.loading : state.streamPagination?.all?.loading;
                    container.setAttribute('aria-busy', stillLoading ? 'true' : 'false');
                }
            };
            renderNextCards();
        }
    }

    // Only the currently mounted sheet owns these nodes. A removed question
    // cannot keep a detached page or a previous paper alive.
    const sheetState = new WeakMap();

    // Render Part 4: Right A4 Canvas & Action Bar
    window.renderPaperCanvas = function () {
        const container = document.getElementById('paperCanvasSection');
        if (!container) return;
        const showingPdf = paperViewMode === 'pdf';
        container.classList.toggle('paper-showing-pdf', showingPdf);

        if (window.activeA4PaginationResizeObserver) {
            window.activeA4PaginationResizeObserver.disconnect();
            window.activeA4PaginationResizeObserver = null;
        }
        if (window.activeA4PaginationFrame && typeof cancelAnimationFrame === 'function') {
            cancelAnimationFrame(window.activeA4PaginationFrame);
        }
        window.activeA4PaginationFrame = null;
        const previousLayout = window.scheduleActiveA4Repagination;
        if (previousLayout) {
            container.querySelectorAll('img').forEach(image => {
                image.removeEventListener('load', previousLayout);
                image.removeEventListener('error', previousLayout);
            });
        }
        window.scheduleActiveA4Repagination = null;

        // 保存更新前的 A4 画布与外层 Section 滚动位置，解决重绘导致的视口跳回第一页问题
        const oldSheet = document.getElementById('a4PaperPreviewSheet');
        const savedSheetScrollTop = oldSheet ? oldSheet.scrollTop : 0;
        const savedContainerScrollTop = container ? container.scrollTop : 0;

        const cart = window.PaperStore.cart;
        const meta = window.PaperStore.meta;
        const missingCartQuestionIds = getMissingCartQuestionIds();
        const cartLoadState = window.PaperStore.cartQuestionLoad;
        const unavailableCartQuestionIds = Array.from(new Set([
            ...missingCartQuestionIds,
            ...(cartLoadState.confirmedMissingIds || []),
            ...(cartLoadState.failedIds || [])
        ].map(qid => parseInt(qid, 10)).filter(qid => qid > 0)));
        const cartIncomplete = Boolean(cartLoadState.loading)
            || unavailableCartQuestionIds.length > 0;

        const validCartStats = cart.filter(item => {
            const q = window.PaperStore.questionsMap[item.id];
            return q && q.content && q.content.trim().length > 0;
        });

        const totalScore = validCartStats.reduce((sum, item) => sum + normalizePaperScore(item.score), 0);
        const totalCount = validCartStats.length;
        const exportDisabled = totalCount > 0 && !cartIncomplete ? '' : 'disabled';

        // Calculate difficulty ratio
        let easyCount = 0, medCount = 0, hardCount = 0;
        validCartStats.forEach(item => {
            const q = window.PaperStore.questionsMap[item.id];
            if (q) {
                if (q.difficulty === 'easy' || q.difficulty === 'normal') easyCount++;
                else if (q.difficulty === 'hard' || q.difficulty === 'qiangji') hardCount++;
                else medCount++;
            }
        });
        const easyPct = totalCount > 0 ? Math.round((easyCount / totalCount) * 100) : 0;
        const medPct = totalCount > 0 ? Math.round((medCount / totalCount) * 100) : 0;
        const hardPct = totalCount > 0 ? Math.max(0, 100 - easyPct - medPct) : 0;

        let aiAnalysisBanner = '';
        if (meta.ai_analysis) {
            aiAnalysisBanner = `
                <div class="mb-4 p-3.5 rounded-2xl border border-brand-200/80 bg-brand-50/50 backdrop-blur-md shadow-sm dark:bg-brand-900/40 dark:border-brand-900 transition-all">
                    <div class="flex items-center justify-between mb-1.5 pb-1 border-b border-brand-200/50 dark:border-brand-900/60">
                        <div class="flex items-center space-x-1.5 text-xs font-bold text-brand-700 dark:text-brand-200">
                            <i class="fa-solid fa-brain text-brand-500"></i>
                            <span>选题依据与覆盖情况 (${escapeHtml(meta.ai_model_used || 'AI')})</span>
                        </div>
                        <button onclick="window.clearAiAnalysis()" class="text-[10px] text-slate-400 hover:text-slate-600 dark:hover:text-slate-200 px-1.5 py-0.5 rounded-md hover:bg-slate-200/60 font-medium transition-all" title="关闭分析框">
                            <i class="fa-solid fa-xmark mr-1"></i>关闭分析
                        </button>
                    </div>
                    <div class="text-xs text-slate-700 dark:text-slate-300 whitespace-pre-wrap leading-relaxed">${escapeHtml(meta.ai_analysis)}</div>
                </div>
            `;
        }

        const cartLoadBanner = cartIncomplete ? `
            <div class="mb-3 flex flex-wrap items-center justify-between gap-2 rounded-xl border border-amber-200 bg-amber-50/80 px-3 py-2 text-xs text-amber-800 dark:border-amber-900/60 dark:bg-amber-950/30 dark:text-amber-200" role="alert">
                <span><i class="fa-solid fa-triangle-exclamation mr-1.5"></i>${cartLoadState.loading
                    ? '正在向服务端核验完整卷面，预览、保存与导出已暂停。'
                    : `${escapeHtml(cartLoadState.error || `有 ${unavailableCartQuestionIds.length} 道已选题目尚未完成核验。`)} 卷面预览、保存与导出已暂停。`}</span>
                <button type="button" onclick="window.retryPaperCartQuestions()" ${cartLoadState.loading ? 'disabled' : ''} aria-busy="${cartLoadState.loading ? 'true' : 'false'}" class="rounded-lg border border-amber-300 bg-white px-3 py-1.5 font-semibold hover:bg-amber-100 disabled:cursor-wait disabled:opacity-60 dark:border-amber-800 dark:bg-slate-800 dark:hover:bg-slate-700">重新加载</button>
            </div>
        ` : '';

        const headerKey = JSON.stringify([meta.paper_type, meta.title, meta.subtitle, meta.show_secret,
            meta.show_notice, meta.solution_space_default, meta.ai_analysis, meta.ai_model_used]);
        const previous = !showingPdf && !cartIncomplete && cart.length && !draggedItemData
            ? sheetState.get(oldSheet) : null;
        const rows = new Map();
        const markup = `
            <!-- Controls and A4 pages share one scroll area. -->
            <div class="flex-1 min-h-0 overflow-y-auto custom-scrollbar pt-1 pb-10 flex flex-col items-center" id="a4PaperPreviewSheet">
            <div class="paper-preview-actions w-full shrink-0 mb-3">
                ${aiAnalysisBanner}
                ${cartLoadBanner}
                <div class="paper-preview-controls bg-white dark:bg-slate-900 border border-slate-200/80 dark:border-slate-800 p-2 rounded-xl flex flex-col gap-1.5">
                    <!-- Row 1: Header Stats & Solution Space Config -->
                    <div class="flex items-center justify-between flex-wrap gap-2 pb-2 border-b border-slate-100 dark:border-slate-800/60">
                        <div class="paper-setup-line flex items-center w-full">
                            <div class="flex items-center space-x-1.5 px-3 py-1 rounded-xl bg-brand-50 text-brand-700 font-bold text-xs border border-brand-200/60 dark:bg-brand-900/40 dark:text-brand-200 dark:border-brand-900">
                                <span data-paper-cart-total>${cartIncomplete ? '已加载总分' : '总分'}: ${totalScore} 分</span>
                                <span class="text-slate-400 font-normal">|</span>
                                <span data-paper-cart-count>${cartIncomplete ? `已加载 ${totalCount} / 已选 ${cart.length} 题` : `${totalCount} 题`}</span>
                            </div>
                            <!-- Difficulty ratio bar -->
                            <div class="paper-difficulty-bar hidden xl:flex items-center space-x-1.5 text-xs">
                                <span class="text-slate-400 font-medium">难度比:</span>
                                <div class="w-20 h-2 rounded-full bg-slate-200 overflow-hidden flex dark:bg-slate-700" title="普通题: ${easyPct}% | 挑战题: ${medPct}% | 强基题: ${hardPct}%">
                                    <div class="bg-emerald-500 h-full" style="width: ${easyPct}%"></div>
                                    <div class="bg-amber-500 h-full" style="width: ${medPct}%"></div>
                                    <div class="bg-rose-500 h-full" style="width: ${hardPct}%"></div>
                                </div>
                            </div>
                            <!-- Solution Space Selector -->
                            <div class="paper-spacing-controls flex items-center space-x-1 text-xs">
                                <span class="text-slate-500 font-semibold dark:text-slate-300 flex items-center space-x-1">
                                    <i class="fa-solid fa-arrows-up-down text-brand-500"></i>
                                    <span>留白:</span>
                                </span>
                                <select aria-label="全卷解答题留白预设" onchange="window.updateGlobalSolutionSpace(this.value)"
                                    class="px-2 py-1 text-xs rounded-xl border border-brand-200/80 bg-brand-50/60 text-brand-900 font-bold focus:ring-2 focus:ring-brand-500 focus:outline-none dark:bg-brand-900/50 dark:border-brand-900 dark:text-brand-200">
                                    ${meta.paper_type === 'exam_19' ? `
                                        <option value="0.0" ${(parseFloat(meta.solution_space_default !== undefined ? meta.solution_space_default : '0.0') === 0.0) ? 'selected' : ''}>0 cm (不留白)</option>
                                        <option value="3.0" ${(parseFloat(meta.solution_space_default !== undefined ? meta.solution_space_default : '0.0') === 3.0) ? 'selected' : ''}>3 cm (紧凑留白)</option>
                                    ` : `
                                        <option value="0.0" ${(parseFloat(meta.solution_space_default !== undefined ? meta.solution_space_default : '7.0') === 0.0) ? 'selected' : ''}>0 cm (不留白)</option>
                                        <option value="7.0" ${(parseFloat(meta.solution_space_default !== undefined ? meta.solution_space_default : '7.0') === 7.0) ? 'selected' : ''}>7 cm (标准留白)</option>
                                    `}
                                    ${![0, meta.paper_type === 'exam_19' ? 3 : 7].includes(normalizePaperSolutionSpace(meta.solution_space_default, meta.paper_type === 'exam_19' ? 0 : 7)) ? `<option selected value="${normalizePaperSolutionSpace(meta.solution_space_default).toFixed(1)}">${normalizePaperSolutionSpace(meta.solution_space_default).toFixed(1)} cm (自定义)</option>` : ''}
                                </select>
                                <input type="number" min="0" max="30" step="0.5" aria-label="全卷解答题留白厘米，0到30" title="可手动输入0到30厘米" value="${normalizePaperSolutionSpace(meta.solution_space_default, meta.paper_type === 'exam_19' ? 0 : 7).toFixed(1)}" onkeydown="window.commitPaperSpaceOnEnter(event)" onchange="window.updateGlobalSolutionSpace(this.value)" class="paper-global-solution-input w-16 px-1 py-1 rounded border border-brand-200 text-center"><span>cm</span>
                            </div>
                            <button type="button" onclick="window.clearCart()" ${cart.length ? '' : 'disabled'} class="paper-clear-action" title="清空当前已选题目"><i class="fa-solid fa-trash-can" aria-hidden="true"></i><span>清空卷面</span></button>
                        </div>
                    </div>

                    <div class="paper-document-actions paper-main-actions${meta.paper_type === 'exam_19' ? ' has-answer-sheet' : ''}">
                        <button type="button" onclick="savePaperToDb()" ${cart.length ? '' : 'disabled'} class="glass-btn-primary" title="保存当前试卷至本地数据库"><i class="fa-solid fa-floppy-disk" aria-hidden="true"></i><span>保存试卷</span></button>
                        <button type="button" onclick="printPaperLayout()" ${exportDisabled} class="glass-btn paper-edit-print" title="打印当前 A4 排版，也可在打印对话框中另存为 PDF"><i class="fa-solid fa-print" aria-hidden="true"></i><span>按卷面打印</span></button>
                        <button type="button" onclick="printPaperLayout('answers')" ${exportDisabled} class="glass-btn paper-edit-print" title="打印答案与解析，可在「试卷信息」中设置答案导出方式"><i class="fa-solid fa-print" aria-hidden="true"></i><span>打印答案</span></button>
                        <button type="button" onclick="exportPaperPdf('paper')" ${exportDisabled} class="glass-btn paper-edit-print" title="预览并下载 XeLaTeX 编译的学生卷"><i class="fa-solid fa-file-pdf" aria-hidden="true"></i><span>LaTeX PDF</span></button>
                        <button type="button" onclick="exportPaperPdf('answers')" ${exportDisabled} class="glass-btn" title="预览并下载 XeLaTeX 编译的答案与解析"><i class="fa-solid fa-file-pdf" aria-hidden="true"></i><span>答案 PDF</span></button>
                        ${meta.paper_type === 'exam_19' ? `
                        <button type="button" onclick="exportPaperPdf('sheet')" ${exportDisabled} class="glass-btn" title="编译并打开 A3 双面答题卡 PDF 预览"><i class="fa-solid fa-file-lines" aria-hidden="true"></i><span>答题卡 PDF</span></button>
                        ` : ''}
                        <button type="button" onclick="exportPaperWord()" ${exportDisabled} class="glass-btn" title="导出学生卷和教师卷，可在「试卷信息」中设置答案导出方式"><i class="fa-solid fa-file-word" aria-hidden="true"></i><span>Word 导出</span></button>
                        <button type="button" onclick="exportPaperBundle()" ${exportDisabled} class="glass-btn" title="打包试卷和所选样式的答案，含 LaTeX 源码、插图与 PDF"><i class="fa-solid fa-box-archive" aria-hidden="true"></i><span>LaTeX 打包</span></button>
                    </div>
                </div>
            </div>

            <!-- Page frames size the scroll area without scaling the layout. -->
                ${showingPdf ? '' : cartIncomplete ? `
                    <div class="m-auto max-w-sm rounded-2xl border border-dashed border-amber-300 bg-white/80 px-6 py-8 text-center text-amber-800 shadow-sm dark:border-amber-800 dark:bg-slate-900/70 dark:text-amber-200">
                        <i class="fa-solid fa-file-circle-exclamation mb-3 text-2xl"></i>
                        <p class="text-sm font-semibold">卷面题目尚未完整加载</p>
                        <p class="mt-1 text-xs opacity-80">重新加载成功后才会显示完整 A4 预览。</p>
                    </div>
                ` : cart.length === 0 ? '<div class="paper-start-hint"><i class="fa-solid fa-file-circle-plus" aria-hidden="true"></i><strong>先选几道题，开始组卷</strong><p>在左侧点击“加入试卷”，这里会显示实时卷面。</p></div>' : generateA4PaperPagesHtml(cart, meta, totalCount, totalScore, rows, previous?.rows)}
            </div>
        `;

        // Parse only new material off screen. Keep live question nodes in
        // place until the measured paginator actually needs to move them.
        let sheet, fresh;
        const incremental = previous && rows.size > 0;
        if (incremental) {
            const staging = document.createElement('div');
            staging.innerHTML = markup;
            fresh = staging.firstElementChild;
            sheet = oldSheet;
            sheetState.delete(sheet);
        } else {
            container.innerHTML = markup;
            sheet = fresh = document.getElementById('a4PaperPreviewSheet');
        }

        syncPaperLivePreview();
        if (showingPdf) return;

        const macros = {};
        let rendered = false;
        renderPaperSubquestionNumbers(fresh);
        if (!incremental) applyPaperPreviewZoom(sheet);
        if (sheet && typeof renderMathInElement === 'function') {
            try {
                renderMathInElement(fresh, {
                    delimiters: [
                        { left: '$$', right: '$$', display: true },
                        { left: '$', right: '$', display: false },
                        { left: '\\(', right: '\\)', display: false },
                        { left: '\\[', right: '\\]', display: true }
                    ],
                    preProcess: formula => '\\displaystyle ' + formula,
                    macros, mathbankCache: true, throwOnError: false
                });
                if (!incremental) window.adaptChoicesGridLayout?.(sheet);
                rendered = true;
            } catch (e) { }
        }
        layoutPaperStemParagraphs(fresh);
        if (!incremental) initializeAutoFigureSizing(sheet);
        if (sheet && !cartIncomplete) {
            // Kept nodes must bypass KaTeX, subquestion numbering and Chinese
            // punctuation processing, but participate in real A4 measurement.
            const reusable = rendered && !Object.keys(macros).length;
            if (!reusable && incremental) {
                // A newly added formula may define a macro for a later row.
                // Re-run the original whole-sheet pass with a single macro scope.
                window.renderPaperCanvas();
                return;
            }
            const ordered = mountPaperRows(sheet, fresh, rows, headerKey === previous?.headerKey);
            if (incremental) {
                applyPaperPreviewZoom(sheet);
                for (const row of rows.values()) {
                    if (!row.fresh) continue;
                    window.adaptChoicesGridLayout?.(row.block);
                    initializeAutoFigureSizing(row.block);
                }
            }
            if (reusable && rows.size) sheetState.set(sheet, {rows, headerKey});
            rebalanceA4PaperPages(sheet, meta, totalCount, totalScore, ordered);

            let resizeObserver = null;
            const repaginateAfterLayoutChange = () => {
                if (!sheet.isConnected || window.scheduleActiveA4Repagination !== repaginateAfterLayoutChange) {
                    if (resizeObserver) resizeObserver.disconnect();
                    if (window.activeA4PaginationResizeObserver === resizeObserver) {
                        window.activeA4PaginationResizeObserver = null;
                    }
                    return;
                }
                if (typeof window.applyPaperPreviewZoom === 'function') window.applyPaperPreviewZoom(sheet);
                // The drag placeholder changes block heights. Keep pages still
                // until drop/cancel removes it and renders the final cart.
                if (draggedItemData) return;
                if (window.activeA4PaginationFrame) return;
                if (typeof requestAnimationFrame === 'function') {
                    const frame = requestAnimationFrame(() => {
                        if (window.activeA4PaginationFrame === frame) window.activeA4PaginationFrame = null;
                        if (sheet.isConnected && !draggedItemData
                                && window.scheduleActiveA4Repagination === repaginateAfterLayoutChange) {
                            rebalanceA4PaperPages(sheet, meta, totalCount, totalScore);
                        }
                    });
                    window.activeA4PaginationFrame = frame;
                } else {
                    rebalanceA4PaperPages(sheet, meta, totalCount, totalScore);
                }
            };
            window.scheduleActiveA4Repagination = repaginateAfterLayoutChange;

            if (typeof ResizeObserver !== 'undefined') {
                resizeObserver = new ResizeObserver(repaginateAfterLayoutChange);
                resizeObserver.observe(sheet);
                sheet.querySelectorAll('.paper-page-block:not(.paper-question-continuation)')
                    .forEach(block => resizeObserver.observe(block));
                const header = sheet.querySelector('.paper-page-header');
                if (header) resizeObserver.observe(header);
                window.activeA4PaginationResizeObserver = resizeObserver;
            }
            sheet.querySelectorAll('img').forEach(image => {
                if (!image.complete) {
                    image.addEventListener('load', repaginateAfterLayoutChange, { once: true });
                    image.addEventListener('error', repaginateAfterLayoutChange, { once: true });
                }
            });
            if (document.fonts && document.fonts.ready) {
                document.fonts.ready.then(() => {
                    if (!sheet.isConnected) return;
                    repaginateAfterLayoutChange();
                }).catch(() => {});
            }
        }

        // 恢复更新前的滚动位置，保证调排版/留白/格式时在原视口位置零跳跃渲染
        const owner = window.scheduleActiveA4Repagination;
        const restoreScroll = () => {
            if (owner !== window.scheduleActiveA4Repagination) return;
            const newSheet = document.getElementById('a4PaperPreviewSheet');
            if (!sheet || newSheet !== sheet || sheet.isConnected === false) return;
            if (savedSheetScrollTop > 0) {
                newSheet.scrollTop = savedSheetScrollTop;
            }
            const curContainer = document.getElementById('paperCanvasSection');
            if (curContainer && savedContainerScrollTop > 0) {
                curContainer.scrollTop = savedContainerScrollTop;
            }
        };

        restoreScroll();
        if (typeof requestAnimationFrame === 'function') {
            requestAnimationFrame(restoreScroll);
        }
    };

    function paperSubquestionCounter(number, format) {
        if (format === 'arabic' || number < 1) return String(number);
        if (format === 'alph' || format === 'Alph') {
            if (number > 26) return String(number);
            return String.fromCharCode((format === 'Alph' ? 64 : 96) + number);
        }
        if (number > 3999) return String(number);
        let numeral = '';
        for (const [value, letter] of [
            [1000, 'm'], [900, 'cm'], [500, 'd'], [400, 'cd'], [100, 'c'],
            [90, 'xc'], [50, 'l'], [40, 'xl'], [10, 'x'], [9, 'ix'],
            [5, 'v'], [4, 'iv'], [1, 'i']
        ]) {
            const count = Math.floor(number / value);
            numeral += letter.repeat(count);
            number %= value;
        }
        return format === 'Roman' ? numeral.toUpperCase() : numeral;
    }

    const paperClosingMark = /^[，、；：）]$/;

    function layoutPaperStemParagraphs(sheet) {
        const containers = '.paper-question-content, .paper-stem-fragment, .paper-choice-stem-text, .paper-subquestion';
        const block = 'address, blockquote, div, figure, h1, h2, h3, h4, h5, h6, hr, ol, p, pre, table, ul, .katex-display';
        for (const stem of sheet.querySelectorAll(containers)) {
            let paragraph = null;
            let indent = !stem.classList.contains('paper-side-figure-stem');
            let explicitIndent = false;
            for (const node of Array.from(stem.childNodes)) {
                if (node.matches?.('.mb-preview-paragraph-break')) {
                    paragraph = null;
                    indent = true;
                    explicitIndent = false;
                    node.remove();
                    continue;
                }
                if (node.matches?.(block) || node.firstElementChild?.matches('.katex-display')) {
                    // Text immediately following a display continues the same
                    // paragraph. A real paragraph marker re-enables indentation.
                    paragraph = null;
                    indent = false;
                    explicitIndent = false;
                    continue;
                }
                if (!paragraph && node.matches?.('.paper-noindent-marker, .paper-indent-marker')) {
                    indent = false;
                    explicitIndent = node.matches('.paper-indent-marker');
                    node.remove();
                    continue;
                }
                if (node.nodeType === Node.COMMENT_NODE) continue;
                if (!paragraph) {
                    if (node.nodeType === Node.TEXT_NODE && !node.data.trim()) continue;
                    paragraph = document.createElement('div');
                    paragraph.className = 'paper-stem-paragraph';
                    if (indent && !stem.classList.contains('paper-subquestion')) paragraph.classList.add('paper-paragraph-start');
                    if (explicitIndent) paragraph.classList.add('paper-explicit-indent');
                    stem.insertBefore(paragraph, node);
                }
                paragraph.append(node);
            }
        }
        sheet.querySelectorAll('.paper-stem-paragraph').forEach(layoutPaperProsePunctuation);
    }

    function layoutPaperProsePunctuation(prose) {
        for (const formula of prose.querySelectorAll('.katex')) {
            if (formula.closest('.katex-display')) continue;
            const parent = formula.parentElement;
            const inline = parent.localName === 'span' && parent.childNodes.length === 1 ? parent : formula;
            const next = inline.nextSibling;
            if (next?.nodeType !== Node.TEXT_NODE) continue;
            const punctuation = /^[ \t\r\n]*([，、。；：！？．）】》〉」』]+|[,.!?;:]+(?=\s|$))/.exec(next.data);
            if (!punctuation) continue;
            // Keep the trailing mark with the last KaTeX base. The internal
            // math spans still wrap at their own allowed breakpoints.
            const ending = document.createElement('span');
            ending.className = 'paper-math-ending';
            inline.before(ending);
            ending.append(inline, punctuation[1]);
            next.deleteData(0, punctuation[0].length);
        }

        const textNodes = [];
        const walker = document.createTreeWalker(prose, NodeFilter.SHOW_TEXT);
        while (walker.nextNode()) {
            const node = walker.currentNode;
            if (/[（，、。；：！？．）]/.test(node.data)
                && !node.parentElement.closest('.katex, .katex-error, .paper-subquestion-number, code, pre, a')) {
                textNodes.push(node);
            }
        }
        for (const node of textNodes) {
            const fragment = document.createDocumentFragment();
            const inMathEnding = node.parentElement.classList.contains('paper-math-ending');
            let atParagraphStart = node === prose.firstChild;
            for (const text of node.data.split(/([（，、。；：！？．）])/)) {
                const opening = atParagraphStart && text === '（';
                const closing = paperClosingMark.test(text) || (inMathEnding && /^[。！？．]$/.test(text));
                if (text.trim()) atParagraphStart = false;
                if (!opening && !closing) {
                    fragment.append(text);
                    continue;
                }
                const mark = document.createElement('span');
                mark.className = opening ? 'paper-opening-mark' : 'paper-closing-mark';
                mark.textContent = text;
                fragment.append(mark);
            }
            node.replaceWith(fragment);
        }
    }

    function renderPaperSubquestionNumbers(sheet) {
        const selector = ':is(.paper-question-content, .paper-print-answer-content) ol.list-decimal.pl-4';
        // The generated exam-zh PDF uses these actual labels for enumerate.
        const defaults = ['（\\arabic*）', '（\\alph*）', '（\\roman*）', '\\Alph*.'];
        const labelPattern = /^([^{}\\]*)\\(arabic|alph|Alph|roman|Roman)\*([^{}\\]*)$/;
        const lists = sheet.querySelectorAll(selector);
        lists.forEach(list => {
            let depth = 0;
            for (let parent = list.parentElement.closest(selector); parent; parent = parent.parentElement.closest(selector)) {
                depth++;
            }
            const defaultLabel = defaults[Math.min(depth, defaults.length - 1)];
            const [, prefix, format, suffix] = labelPattern.exec(list.dataset.enumerateLabel || '')
                || labelPattern.exec(defaultLabel);
            list.classList.add('paper-subquestion-list');
            list.setAttribute('role', 'list');
            const start = Number(list.dataset.enumerateStart ?? 1);
            let number = (Number.isSafeInteger(start) && start >= 0 ? start : 1) - 1;
            for (const item of list.children) {
                if (item.localName !== 'li' || item.classList.contains('list-none')) continue;
                const label = document.createElement('span');
                label.className = 'paper-subquestion-number';
                label.textContent = prefix + paperSubquestionCounter(++number, format) + suffix;
                item.classList.add('paper-subquestion');
                if (item.firstChild?.nodeType === Node.TEXT_NODE) {
                    item.firstChild.data = item.firstChild.data.trimStart();
                }
                item.prepend(label);
            }
        });
    }

    function examSummary(totalCount, totalScore, totalPages) {
        return `本试卷共 <span data-paper-total-pages>${totalPages}</span> 页，${totalCount} 题。全卷满分 ${totalScore} 分。考试用时 120 分钟。`;
    }

    function renderA4Header(meta, totalCount, totalScore, totalPages) {
        const isExamType = (meta.paper_type === 'exam' || meta.paper_type === 'exam_19');
        return `
            <!-- Top Secret Mark Bar -->
            ${isExamType ? `
                ${meta.show_secret !== false ? `
                    <div class="paper-secret-mark group relative flex justify-between items-center font-serif font-bold text-slate-800 hover:bg-amber-50/40 rounded-lg transition-colors duration-200 cursor-default">
                        <span>绝密★启用前</span>
                        <button type="button" onclick="updatePaperMeta('show_secret', false)"
                                title="点击移除绝密标记"
                                class="opacity-0 group-hover:opacity-100 absolute top-0.5 right-1 bg-amber-500 hover:bg-amber-600 text-white text-[10px] font-sans px-2 py-0.5 rounded-full shadow-md transition-all duration-200 flex items-center space-x-1 cursor-pointer z-20">
                            <i class="fa-solid fa-eye-slash text-[9px]"></i>
                            <span>移除标记</span>
                        </button>
                    </div>
                ` : `
                    <div onclick="updatePaperMeta('show_secret', true)"
                         title="点击恢复绝密标记"
                         class="paper-header-restore-control paper-secret-restore mb-3 border border-dashed border-slate-300 hover:border-brand-500 bg-slate-50/50 hover:bg-brand-50/50 rounded-lg py-0.5 px-2 text-xs text-slate-400 hover:text-brand-600 cursor-pointer transition-all duration-200 group select-none flex items-center space-x-1.5 w-fit">
                        <i class="fa-solid fa-circle-plus text-slate-400 group-hover:text-brand-500 text-xs group-hover:scale-110 transition-transform"></i>
                        <span class="font-sans font-medium text-[10px]">已移除绝密标记 (点击在此恢复)</span>
                    </div>
                `}
            ` : ''}

            <!-- Exam Header Title & Subject -->
            <div class="title-header-group text-center mb-3">
                <h1 contenteditable="true"
                    oninput="updatePaperMeta('title', this.innerText)"
                    onblur="saveMetaToStorage()"
                    title="点击直接在试卷上修改主标题"
                    placeholder="+ 点击在此直接添加主标题"
                    class="canvas-meta-title font-bold tracking-normal text-slate-900 font-serif outline-none hover:bg-amber-50/60 focus:bg-white focus:ring-2 focus:ring-brand-200/80 rounded-lg px-3 transition-all cursor-text inline-block min-w-[200px]"
                    spellcheck="false">${(meta.title && meta.title.trim()) ? escapeHtml(meta.title) : ''}</h1>
                <div class="paper-subject text-slate-900 font-serif select-none">数 学</div>
                <div contenteditable="true"
                     oninput="updatePaperMeta('subtitle', this.innerText)"
                     onblur="saveMetaToStorage()"
                     title="点击直接在试卷上修改副标题/备注"
                     placeholder="+ 点击在此直接添加副标题 / 备注"
                     class="canvas-meta-subtitle font-serif text-slate-900 outline-none hover:bg-amber-50/60 focus:bg-white focus:ring-2 focus:ring-brand-200/80 rounded-lg px-3 transition-all cursor-text min-w-[140px] inline-block"
                     spellcheck="false">${(meta.subtitle && meta.subtitle.trim()) ? escapeHtml(meta.subtitle) : ''}</div>
            </div>

            ${isExamType ? `
                <div class="paper-exam-summary text-center font-serif text-slate-800">
                    ${examSummary(totalCount, totalScore, totalPages)}
                </div>

                <!-- Standard LaTeX Notice Block with Interactive Toggle -->
                ${meta.show_notice !== false ? `
                    <div class="paper-exam-notice group relative font-serif text-slate-800 hover:bg-amber-50/40 rounded-xl transition-colors duration-200 cursor-default">
                        <button type="button" onclick="updatePaperMeta('show_notice', false)"
                                title="点击移除注意事项"
                                class="opacity-0 group-hover:opacity-100 absolute -top-2.5 right-2 bg-amber-500 hover:bg-amber-600 text-white text-[10px] font-sans px-2.5 py-0.5 rounded-full shadow-md transition-all duration-200 flex items-center space-x-1 cursor-pointer z-20">
                            <i class="fa-solid fa-eye-slash text-[9px]"></i>
                            <span>移除注意事项</span>
                        </button>
                        <div class="font-bold text-slate-900">注意事项：</div>
                        <ol class="list-decimal list-inside text-slate-800">
                            <li>答卷前，考生务必将自己的姓名、考生号、考场号、座位号填写在答题卡上。</li>
                            <li>回答选择题时，选出每小题答案后，用铅笔把答题卡上对应题目的答案标号涂黑，如需改动，用橡皮擦干净后，再选涂其他答案标号。回答非选择题时，将答案写在答题卡上。写在本试卷上无效。</li>
                            <li>考试结束后，将本试卷和答题卡一并交回。</li>
                        </ol>
                    </div>
                ` : `
                    <div onclick="updatePaperMeta('show_notice', true)"
                         title="点击恢复注意事项"
                         class="paper-header-restore-control paper-notice-restore mb-4 my-2 border border-dashed border-slate-300 hover:border-brand-500 bg-slate-50/50 hover:bg-brand-50/50 rounded-xl p-2 text-center text-xs text-slate-400 hover:text-brand-600 cursor-pointer transition-all duration-200 group select-none flex items-center justify-center space-x-1.5">
                        <i class="fa-solid fa-circle-plus text-slate-400 group-hover:text-brand-500 text-sm group-hover:scale-110 transition-transform"></i>
                        <span class="font-sans font-medium text-[10px]">已移除注意事项 (点击在此恢复)</span>
                    </div>
                `}
            ` : ''}
        `;
    }

    function paginatePaperBlocksByHeight(blocks, firstPageLimit, laterPageLimit, pages = []) {
        let currentPage = [];
        let currentHeight = 0;
        const minimumHeight = block => block.spaceHeight > 0
            ? block.height - block.spaceHeight + (block.minimumFirstSpaceHeight || 0) : block.height;
        const leadingBefore = (block, previous) => {
            if (!previous) return (pages.length && block.sectionTop) || block.topLeading || 0;
            if (previous.afterTextSolutionSpace) {
                return (block.topLeading || 0) - (block.interlineGap || 0);
            }
            // The exporter releases an oversize body back into paragraph
            // flow, without the gap it adds in front of a complete card.
            return block.flowStart ? (previous.bottomLeading || 0) + (block.topLeading || 0) : 0;
        };
        const finishPage = () => {
            pages.push(currentPage);
            currentPage = [];
            currentHeight = 0;
        };

        blocks.forEach((block, index) => {
            if (block.breakBefore && currentPage.length) finishPage();
            let pageLimit = pages.length === 0 ? firstPageLimit : laterPageLimit;
            const nextBlock = blocks[index + 1];
            const previous = currentPage[currentPage.length - 1];
            const minimumAdvance = minimumHeight(block) - leadingBefore(block, previous);
            const minimumAtPageEnd = minimumAdvance - (block.bottomLeading || 0);
            const keepWithNextHeight = (
                block.type === 'section_title'
                && nextBlock
                && nextBlock.type === 'question'
                && nextBlock.qType === block.qType
            ) ? minimumAdvance + minimumHeight(nextBlock) - (nextBlock.bottomLeading || 0) : minimumAtPageEnd;
            const wouldOverflow = currentHeight + minimumAtPageEnd > pageLimit;
            const wouldOrphanHeading = currentHeight + keepWithNextHeight > pageLimit;
            const headingPairFitsLaterPage = (
                block.type === 'section_title'
                && currentPage.length === 0
                && pages.length === 0
                && keepWithNextHeight > firstPageLimit
                && keepWithNextHeight <= laterPageLimit
            );
            if (headingPairFitsLaterPage) {
                pages.push([]);
                pageLimit = laterPageLimit;
            }
            const keepOversizeWithHeading = (
                block.type === 'question'
                && block.height > laterPageLimit
                && currentPage.length === 1
                && currentPage[0].type === 'section_title'
                && currentPage[0].qType === block.qType
            );

            if (currentPage.length > 0 && !keepOversizeWithHeading && (wouldOverflow || wouldOrphanHeading)) {
                finishPage();
                pageLimit = laterPageLimit;
            }

            const trimTop = leadingBefore(block, currentPage[currentPage.length - 1]);
            if (block.spaceHeight > 0) {
                const bodyHeight = block.height - block.spaceHeight - trimTop;
                const fittingSpace = available => block.lineHeight
                    ? Math.floor((available + 0.001) / block.lineHeight) * block.lineHeight
                    : available;
                // A lower figure has a flexible trailing gap in the TeX
                // template. If only that gap would spill, keep all the
                // requested centimetres here instead of creating a blank page.
                const room = pageLimit - currentHeight - bodyHeight + (block.bottomLeading || 0);
                const shortfall = block.spaceHeight - room;
                const trimEnd = shortfall > 0 && shortfall <= (block.figureClearance || 0) ? shortfall : 0;
                const firstSpace = Math.min(block.spaceHeight, fittingSpace(Math.max(
                    block.minimumFirstSpaceHeight || 0, room + trimEnd)));
                const first = {...block, trimTop, allocatedSpaceHeight: firstSpace, height: bodyHeight + firstSpace,
                    bottomLeading: (block.bottomLeading || 0) + trimEnd};
                currentPage.push(first);
                currentHeight += first.height;
                let remaining = block.spaceHeight - firstSpace;
                while (remaining > 0.1) {
                    finishPage();
                    const height = Math.min(remaining, fittingSpace(laterPageLimit));
                    if (height <= 0) break;
                    currentPage.push({type: 'solution_space_continuation', qType: block.qType,
                        questionId: block.questionId, afterTextSolutionSpace: true, height});
                    currentHeight = height;
                    remaining -= height;
                }
                return;
            }
            currentPage.push(trimTop ? {...block, trimTop, height: block.height - trimTop} : block);
            currentHeight += block.height - trimTop;
        });

        if (currentPage.length > 0) pages.push(currentPage);
        return pages;
    }
    window.paginatePaperBlocksByHeight = paginatePaperBlocksByHeight;

    function getPaperBlockOuterHeight(element, roundUp = true) {
        const style = window.getComputedStyle(element);
        const marginTop = parseFloat(style.marginTop) || 0;
        const marginBottom = parseFloat(style.marginBottom) || 0;
        const height = element.getBoundingClientRect().height / getPaperLayoutScale(element) + marginTop + marginBottom;
        return roundUp ? Math.ceil(height - 0.000001) : height;
    }

    function getPaperLayoutScale(element) {
        const page = element && typeof element.closest === 'function' ? element.closest('.a4-paper-sheet') : null;
        if (!page || !page.offsetWidth) return 1;
        const scale = page.getBoundingClientRect().width / page.offsetWidth;
        return Number.isFinite(scale) && scale > 0 ? scale : 1;
    }

    function applyPaperPreviewZoom(sheet) {
        if (!sheet || !sheet.clientWidth || !sheet.style) return;
        const style = window.getComputedStyle(sheet);
        const available = sheet.clientWidth - (parseFloat(style.paddingLeft) || 0) - (parseFloat(style.paddingRight) || 0);
        if (available <= 0) return;
        // Scale the page after layout, so rounding at mobile zoom cannot change
        // line wrapping, image dimensions, or pagination.
        const zoom = Math.min(1, available / A4_PAGE.width);
        if (Math.abs(Number(sheet.dataset.paperPreviewZoom || 0) - zoom) < 0.0001) return;
        sheet.dataset.paperPreviewZoom = String(zoom);
        sheet.style.setProperty('--paper-preview-zoom', String(zoom));
    }

    function createMeasuredA4Page(meta, totalCount, totalScore, pageIndex, totalPages, pageLimit, blocks) {
        const page = document.createElement('div');
        page.className = 'a4-paper-sheet w-full max-w-[794px] h-[1123px] bg-white text-slate-900 px-10 py-12 shadow-2xl rounded-sm border border-slate-300 font-serif leading-relaxed relative overflow-hidden select-none mb-8';
        page.innerHTML = `
            ${pageIndex === 0 ? `<div class="paper-page-header">${renderA4Header(meta, totalCount, totalScore, totalPages)}</div>` : ''}
            <div class="paper-page-content space-y-1.5 text-[13px]"></div>
            <div class="paper-page-footer absolute bottom-5 left-0 right-0 text-center text-xs font-serif text-slate-700 tracking-wider">
                数学试题第 ${pageIndex + 1} 页（共 ${totalPages} 页）
            </div>
        `;
        updateMeasuredA4Page(page, pageIndex, totalPages, pageLimit, blocks);
        return page;
    }

    function wrapPaperPreviewPage(page) {
        const frame = document.createElement('div');
        frame.className = 'paper-preview-page';
        frame.appendChild(page);
        return frame;
    }

    function updateMeasuredA4Page(page, pageIndex, totalPages, pageLimit, blocks) {
        const closingLeading = blocks[blocks.length - 1]?.bottomLeading || 0;
        const isExpanded = blocks.reduce((height, block) => height + block.height, 0) - closingLeading > pageLimit;
        page.classList.toggle('a4-paper-sheet--expanded', isExpanded);
        page.dataset.paperPageIndex = String(pageIndex);
        page.dataset.paperPageExpanded = isExpanded ? 'true' : 'false';
        page.toggleAttribute('data-paper-manual-start', Boolean(blocks[0]?.breakBefore));
        let notice = page.querySelector('.paper-oversize-notice');
        if (isExpanded && !notice) {
            notice = document.createElement('div');
            notice.className = 'paper-oversize-notice';
            notice.setAttribute('role', 'status');
            notice.textContent = '本页题目超过单页高度，预览已自动扩展以完整显示；导出时由排版引擎继续分页。';
            page.insertBefore(notice, page.querySelector('.paper-page-content'));
        } else if (!isExpanded && notice) {
            notice.remove();
        }
        const footer = page.querySelector('.paper-page-footer');
        const label = `数学试题第 ${pageIndex + 1} 页（共 ${totalPages} 页）`;
        if (footer.textContent !== label) footer.textContent = label;
    }

    function getA4PageHeightLimits(firstPage, firstContent, firstFooter) {
        const pageStyle = window.getComputedStyle(firstPage);
        const footerStyle = window.getComputedStyle(firstFooter);
        const pageRect = firstPage.getBoundingClientRect();
        const scale = getPaperLayoutScale(firstPage);
        // min-height stays at the standard A4 height even when an oversize page
        // expands. Never derive capacity from that expanded page's bottom.
        const standardHeight = parseFloat(pageStyle.minHeight) || 1123;
        const borderTop = parseFloat(pageStyle.borderTopWidth) || 0;
        const borderBottom = parseFloat(pageStyle.borderBottomWidth) || 0;
        const paddingTop = parseFloat(pageStyle.paddingTop) || 0;
        const footerTop = standardHeight - borderBottom - (parseFloat(footerStyle.bottom) || 0)
            - firstFooter.getBoundingClientRect().height / scale;
        const notice = firstPage.querySelector('.paper-oversize-notice');
        const contentTop = (firstContent.getBoundingClientRect().top - pageRect.top) / scale
            - (notice ? getPaperBlockOuterHeight(notice) : 0);
        const footerGap = 12;
        const paddingBottom = parseFloat(pageStyle.paddingBottom) || 0;
        const contentBottom = Math.min(footerTop - footerGap, standardHeight - borderBottom - paddingBottom);
        return {
            firstPageLimit: Math.max(0, contentBottom - contentTop),
            laterPageLimit: Math.max(0, contentBottom - borderTop - paddingTop)
        };
    }

    function getPaperTextLeading(element) {
        if (!element?.matches('.paper-stem-paragraph, .paper-written-heading')) return null;
        const range = document.createRange();
        let top = Infinity;
        let bottom = -Infinity;
        const include = rect => {
            if (rect.width > 0 && rect.height > 0) {
                top = Math.min(top, rect.top);
                bottom = Math.max(bottom, rect.bottom);
            }
        };
        const walker = document.createTreeWalker(element, NodeFilter.SHOW_TEXT);
        while (walker.nextNode()) {
            const text = walker.currentNode;
            if (!text.data.trim() || text.parentElement.closest('.katex')) continue;
            range.selectNodeContents(text);
            include(range.getBoundingClientRect());
        }
        element.querySelectorAll('.katex-html > .base, img').forEach(node => include(node.getBoundingClientRect()));
        if (top === Infinity) return null;
        const box = element.getBoundingClientRect();
        const scale = getPaperLayoutScale(element);
        const style = getComputedStyle(element);
        // Retain deliberate empty lines and trim only unused interline leading.
        const limit = Math.max(0, (parseFloat(style.lineHeight) - parseFloat(style.fontSize)) / 2) || 0;
        return {
            top: Math.min(limit, Math.max(0, (top - box.top) / scale)),
            bottom: Math.min(limit, Math.max(0, (box.bottom - bottom) / scale))
        };
    }

    function measurePaperBlock(node) {
        const section = node.querySelector('.paper-sec-block h3');
        if (section) {
            // TeX discards the skip before a heading at the start of a new
            // page. On the title page that space belongs below the masthead.
            const style = getComputedStyle(section);
            return {
                node, type: 'section_title', qType: node.dataset.paperBlockQtype || '',
                breakBefore: node.hasAttribute('data-paper-break-before'),
                height: getPaperBlockOuterHeight(node, false),
                sectionTop: parseFloat(style.marginTop) + (parseFloat(style.lineHeight) - parseFloat(style.fontSize)) / 4
            };
        }
        const body = node.querySelector('.paper-question-content');
        const zone = node.querySelector('[data-solution-space-total-px]');
        const spaceHeight = zone ? Number(zone.dataset.solutionSpaceTotalPx) || 0 : 0;
        const figure = zone && zone.querySelector('[data-solution-space-figure]');
        let first = node.querySelector('.paper-written-heading') || body?.firstElementChild;
        let last = zone ? zone.previousElementSibling : body?.lastElementChild;
        if (first?.matches('.paper-stem-fragment')) first = first.firstElementChild;
        if (last?.matches('.paper-stem-fragment')) last = last.lastElementChild;
        const topLeading = getPaperTextLeading(first);
        const bottomLeading = first === last ? topLeading : getPaperTextLeading(last);
        const firstFigure = body?.querySelector(':scope > .paper-stacked-figure');
        if (firstFigure) {
            let preceding = firstFigure.previousElementSibling;
            if (preceding?.matches('.paper-stem-fragment')) preceding = preceding.lastElementChild;
            const leading = preceding === first ? topLeading : getPaperTextLeading(preceding);
            // The last line's DOM range already includes some white space
            // below the baseline. Keep the full 2pt gap between image rows.
            firstFigure.style.marginTop = leading ? `-${leading.bottom + 2}px` : '';
        }
        if (zone && spaceHeight > 0) {
            zone.style.height = `${spaceHeight}px`;
            zone.style.minHeight = '0px';
        }
        const minimumFirstSpaceHeight = figure
            ? Math.max(Number(zone.dataset.figureReservePx) || 0,
                (figure.getBoundingClientRect().bottom - zone.getBoundingClientRect().top) / getPaperLayoutScale(zone)) : 0;
        const figureTop = first?.matches('.paper-stacked-figure') ? parseFloat(getComputedStyle(first).paddingTop) || 0 : 0;
        const card = node.querySelector('.paper-q-item');
        // Inter-question margins apply inside the page, not after its last item.
        const gap = card ? parseFloat(getComputedStyle(card).marginBottom) || 0 : 0;
        // A continuation starts with blank rows. The next complete written
        // question gets its normal interline gap, as in the TeX page builder.
        const heading = first?.matches('.paper-written-heading') ? getComputedStyle(first) : null;
        const interlineGap = heading ? parseFloat(heading.lineHeight) - parseFloat(heading.fontSize) : 0;
        const top = topLeading?.top || figureTop;
        // The problem label retains its font descent at the top of a page.
        // A complete TeX box gets one interline gap between questions. Only
        // remove the balance at page end, even for cards ending in a figure.
        const topInset = heading ? Math.max(0, top - parseFloat(heading.fontSize) / 5) : top;
        const trailing = (bottomLeading?.bottom || 0) + gap;
        const endInset = heading && !card?.classList.contains('paper-q-item--continued')
            ? Math.min(trailing, Math.max(0, interlineGap - topInset)) : trailing;
        const figureClearance = figure && card && heading && spaceHeight > minimumFirstSpaceHeight
            ? Math.max(0, parseFloat(getComputedStyle(card).paddingBottom) - parseFloat(heading.fontSize) / 4) : 0;
        return {
            node, zone, type: node.dataset.paperBlockType || 'question',
            breakBefore: node.hasAttribute('data-paper-break-before'),
            qType: node.dataset.paperBlockQtype || '', height: getPaperBlockOuterHeight(node, false),
            questionId: zone ? zone.dataset.solutionSpaceZoneQid : '',
            spaceHeight, minimumFirstSpaceHeight, lineHeight: zone ? Number(zone.dataset.solutionLinePx) || 0 : 0,
            interlineGap, topLeading: topInset, bottomLeading: endInset, figureClearance
        };
    }

    const paperQuestionSplits = new WeakMap();

    function splitLongPaperQuestion(block, pageLimit, restoreSplits) {
        if (block.type !== 'question'
                || block.height - block.spaceHeight + block.minimumFirstSpaceHeight <= pageLimit) return [block];

        const { node, zone } = block;
        const body = node.querySelector('.paper-question-content');
        const stem = body?.querySelector(':scope > .paper-stem-fragment');
        const figures = stem ? [...body.querySelectorAll(':scope > .paper-stacked-figure')] : [];
        if (figures.length < 2 || body.children.length !== 1 + figures.length + Number(Boolean(zone))) return [block];

        const stemParts = [...stem.children];
        const lastPart = stemParts[stemParts.length - 1];
        const groups = stemParts.map(part => [part]);
        const lastDisplay = lastPart?.querySelector(':scope > .katex-display');
        // If the last stem block and the first figure fit a complete page,
        // treat them as a single part. Each later figure remains independent.
        if (lastPart && getPaperBlockOuterHeight(lastDisplay || lastPart) + getPaperBlockOuterHeight(figures[0]) <= pageLimit) {
            groups[groups.length - 1].push(figures.shift());
        }
        figures.forEach(figure => groups.push([figure]));

        const stemChildren = [...stem.childNodes];
        const bodyChildren = [...body.childNodes];
        const card = node.querySelector('.paper-q-item');
        const written = body.parentElement.classList.contains('paper-written-question');
        const [first, ...later] = groups;
        card.classList.add('paper-q-item--continued');
        stem.replaceChildren(...(stemParts.length ? [first[0]] : []));
        body.replaceChildren(stem, ...first.slice(stemParts.length ? 1 : 0));
        const fragment = document.createDocumentFragment();
        const continuations = later.map((parts, index) => {
            const isLast = index === later.length - 1;
            const continuation = document.createElement('div');
            continuation.className = 'paper-page-block flow-root paper-question-continuation';
            continuation.classList.toggle('paper-written-question', written);
            continuation.classList.toggle('paper-question-continuation--end', isLast);
            continuation.dataset.paperBlockType = 'question_continuation';
            continuation.dataset.paperBlockQtype = block.qType;
            continuation.dataset.paperContinuationQid = card.dataset.qid;
            const content = document.createElement('div');
            content.className = 'paper-question-content flow-root';
            content.append(...parts);
            if (isLast && zone) content.append(zone);
            continuation.append(content);
            fragment.append(continuation);
            return continuation;
        });
        node.after(fragment);

        const restore = () => {
            stem.replaceChildren();
            stemChildren.forEach(child => stem.append(child));
            body.replaceChildren(...bodyChildren);
            card.classList.remove('paper-q-item--continued');
            continuations.forEach(continuation => continuation.remove());
        };
        const split = [node, ...continuations].map(measurePaperBlock);
        split[0].flowStart = true;
        split[0].interlineGap = 0;
        if (split.some(part => part.height - part.spaceHeight > pageLimit)) {
            restore();
            return [block];
        }
        restoreSplits.push(restore);
        return split;
    }

    // Return split content to its owner before moving it to another sheet.
    function restorePaperBlocks(sheet) {
        paperQuestionSplits.get(sheet)?.forEach(restore => restore());
        sheet.querySelectorAll('.paper-solution-continuation').forEach(node => node.remove());
        paperQuestionSplits.delete(sheet);
    }

    // Retain only the last plan on the live sheet. Measurements belong to
    // the actual DOM nodes, never to a question ID in a different layout.
    const paperPagePlans = new WeakMap();
    let paperBlockSizes = new WeakMap();
    if (typeof document !== 'undefined') {
        document.fonts?.addEventListener?.('loadingdone', () => { paperBlockSizes = new WeakMap(); });
    }

    function invalidatePaperMeasurement(block) {
        paperBlockSizes.delete(block);
    }

    function measureForPage(node, zoom, pageLimit) {
        const cached = paperBlockSizes.get(node);
        const rect = node.getBoundingClientRect();
        const stable = rect.width > 0 && rect.height > 0 && document.fonts?.status !== 'loading';
        if (stable && cached && cached.zoom === zoom && cached.width === rect.width
                && Math.abs(cached.height - rect.height) < 0.001
                && cached.block.breakBefore === node.hasAttribute('data-paper-break-before')) {
            return cached.block;
        }
        const block = measurePaperBlock(node);
        // Re-read changing images, split spaces and multi-part stems each pass.
        // Their intrinsic size or the amount reserved on this page can change
        // without changing the total height of the question.
        paperBlockSizes.delete(node);
        if (stable && block.type === 'question' && block.height <= pageLimit
                && !node.querySelector('img, .choices-grid')
                && (!block.zone || !block.spaceHeight ||
                    Math.abs(block.zone.getBoundingClientRect().height / zoom - block.spaceHeight) < .02)) {
            paperBlockSizes.set(node, {block, zoom, width: rect.width, height: node.getBoundingClientRect().height});
        }
        return block;
    }

    function planPaperPages(sheet, blocks, firstLimit, laterLimit) {
        const old = paperPagePlans.get(sheet);
        let start = 0;
        const fixed = [];
        if (old && old.firstLimit === firstLimit && old.laterLimit === laterLimit) {
            let same = 0;
            while (same < blocks.length && same < old.blocks.length) {
                const a = blocks[same], b = old.blocks[same];
                if (a !== b && (a.node !== b.node || a.type !== b.type || a.type !== 'section_title'
                        || a.breakBefore !== b.breakBefore || a.sectionTop !== b.sectionTop
                        || a.height !== b.height || a.qType !== b.qType)) break;
                same++;
            }
            // Include the first block after a boundary and the following
            // question in the comparison: a heading must stay with its stem.
            // Never restart between a question and a continuation.
            for (const page of old.pages) {
                const end = start + page.length;
                if (!page.length || end + 1 >= same || page.some(b => b.type.endsWith('continuation'))
                        || old.pages[fixed.length + 1]?.[0]?.type.endsWith('continuation')) break;
                fixed.push(page);
                start = end;
            }
        }
        const pages = paginatePaperBlocksByHeight(blocks.slice(start), firstLimit, laterLimit, fixed);
        paperPagePlans.set(sheet, {blocks, firstLimit, laterLimit, pages});
        return pages;
    }

    function rebalanceA4PaperPages(sheet, meta, totalCount, totalScore, orderedBlocks) {
        if (!sheet || !sheet.querySelectorAll) return;
        restorePaperBlocks(sheet);
        const blockNodes = orderedBlocks || Array.from(sheet.querySelectorAll('.paper-page-block'));
        const firstPage = sheet.querySelector('.a4-paper-sheet');
        const firstContent = firstPage ? firstPage.querySelector('.paper-page-content') : null;
        const firstFooter = firstPage ? firstPage.querySelector('.paper-page-footer') : null;
        if (!blockNodes.length || !firstPage || !firstContent || !firstFooter) return;

        const { firstPageLimit, laterPageLimit } = getA4PageHeightLimits(firstPage, firstContent, firstFooter);
        const restoreSplits = [];
        blockNodes.forEach(node => { node.style.marginTop = ''; });
        const zoom = getPaperLayoutScale(firstPage);
        const measuredBlocks = blockNodes.flatMap(node =>
            splitLongPaperQuestion(measureForPage(node, zoom, laterPageLimit), laterPageLimit, restoreSplits));
        paperQuestionSplits.set(sheet, restoreSplits);
        const pages = planPaperPages(sheet, measuredBlocks, firstPageLimit, laterPageLimit);
        if (!pages.length) return;

        const savedScrollTop = sheet.scrollTop;
        const oldPages = Array.from(sheet.querySelectorAll('.paper-preview-page > .a4-paper-sheet'));
        const existingHeader = firstPage.querySelector('.paper-page-header');
        const newPages = [];
        pages.forEach((blocks, pageIndex) => {
            const pageLimit = pageIndex === 0 ? firstPageLimit : laterPageLimit;
            // Retain existing pages, especially the first page and its editable
            // header: even reparenting the same header node loses focus/IME.
            let page = oldPages[pageIndex];
            if (page) {
                updateMeasuredA4Page(page, pageIndex, pages.length, pageLimit, blocks);
            } else {
                page = createMeasuredA4Page(meta, totalCount, totalScore, pageIndex, pages.length, pageLimit, blocks);
                sheet.appendChild(wrapPaperPreviewPage(page));
            }
            newPages.push(page);
        });

        if (existingHeader) {
            const totalPagesNode = existingHeader.querySelector('[data-paper-total-pages]');
            if (totalPagesNode && totalPagesNode.textContent !== String(pages.length)) {
                totalPagesNode.textContent = String(pages.length);
            }
        }

        pages.forEach((blocks, pageIndex) => {
            const content = newPages[pageIndex].querySelector('.paper-page-content');
            const pageLimit = pageIndex === 0 ? firstPageLimit : laterPageLimit;
            let nextNode = content.firstElementChild;
            blocks.forEach(block => {
                if (block.type === 'solution_space_continuation') {
                    block.node = document.createElement('div');
                    block.node.className = 'paper-page-block paper-solution-continuation';
                    block.node.style.height = `${block.height}px`;
                    block.node.dataset.solutionSpaceContinuationQid = String(block.questionId);
                    block.node.innerHTML = '<span class="paper-solution-continuation-label">作答留白（续）</span>';
                } else if (block.zone && block.allocatedSpaceHeight !== undefined) {
                    block.zone.style.height = `${block.allocatedSpaceHeight}px`;
                }
                block.node.style.marginTop = block.trimTop ? `${-block.trimTop}px` : '';
                block.node.classList.toggle('paper-page-block--oversize', block.height - (block.bottomLeading || 0) > pageLimit);
                if (block.node !== nextNode) content.insertBefore(block.node, nextNode);
                nextNode = block.node.nextElementSibling;
            });
        });
        newPages.forEach(page => {
            const frame = page.parentElement;
            if (page.dataset.paperPageExpanded === 'true') {
                frame.style.setProperty('--paper-page-height', `${page.offsetHeight}px`);
            } else {
                frame.style.removeProperty('--paper-page-height');
            }
        });
        oldPages.slice(pages.length).forEach(page => page.parentElement.remove());
        sheet.scrollTop = savedScrollTop;
    }
    window.rebalanceA4PaperPages = rebalanceA4PaperPages;

    function getNumberedPaperSections(cart, meta, getQuestion) {
        const grouped = new Map();
        for (const item of cart) {
            const question = getQuestion(item);
            if (!question?.content?.trim()) continue;
            const type = question.question_type || 'single_choice';
            if (!grouped.has(type)) grouped.set(type, []);
            grouped.get(type).push(item);
        }
        const typeOrder = getPaperTypeOrder([...grouped.keys()], meta.paper_type, meta.section_order);
        const examStarts = new Map([['single_choice', 1], ['multi_choice', 9], ['fill_in_blank', 12], ['detailed_answer', 15]]);
        let number = 1;
        return typeOrder.filter(type => grouped.has(type)).map(type => {
            if (meta.paper_type === 'exam_19') number = examStarts.get(type);
            return {type, items: grouped.get(type).map(item => ({...item, questionNumber: number++}))};
        });
    }

    function presentPaper(cart, meta, getQuestion, origin, opener) {
        const entries = getNumberedPaperSections(cart, meta, getQuestion).flatMap(({type, items}) =>
            items.map(item => ({
                id: item.id, number: item.questionNumber, type: getQuestionTypeCn(type),
                contentOverride: item.content_override,
            }))
        );
        if (entries.length) window.openPaperLesson(entries, origin, meta.title?.trim() || '试卷', opener);
        else window.showToast?.('这份试卷没有可讲解的题目。', 'info');
    }

    document.getElementById('assistantShareCart')?.addEventListener('click', () => {
        const store = window.PaperStore;
        const signature = () => JSON.stringify([getPaperCartSignature(), store.meta.title, store.meta.subtitle]);
        const initial = signature();
        const current = () => store.activeWorkspace === 'paper' && signature() === initial;
        window.MathBankTeacherReview.openCart(store.cart.length, current, async () => {
            if (!current() || !await ensurePaperCartReady('分享选题篮', getPaperCartSignature()) || !current()) {
                throw new Error('选题或题目已变化，请核对卷面后重新打开。');
            }
            const ordered = getNumberedPaperSections(store.cart, store.meta, item => store.questionsMap[item.id])
                .flatMap(section => section.items);
            if (ordered.length !== store.cart.length) throw new Error('有题目没有进入卷面，请先检查题型和题干。');
            const items = await Promise.all(ordered.map(async item => {
                const q = store.questionsMap[item.id];
                const bytes = new TextEncoder().encode(q.content);
                const hash = await crypto.subtle.digest('SHA-256', bytes);
                return {id: Number(item.id), score: normalizePaperScore(item.score), question_type: q.question_type,
                    content_sha256: Array.from(new Uint8Array(hash), b => b.toString(16).padStart(2, '0')).join(''),
                    content_override: item.content_override, solution_space_lines: item.solution_space_lines};
            }));
            if (!current()) throw new Error('当前选题已变化，请重新生成复核任务。');
            return {title: store.meta.title?.trim() || '未命名练习', subtitle: store.meta.subtitle || '',
                paper_type: store.meta.paper_type, items};
        });
    });

    document.getElementById('studioFromPaper').addEventListener('click', async event => {
        const button = event.currentTarget;
        const store = window.PaperStore;
        if (getMissingCartQuestionIds().length) {
            const signature = getPaperCartSignature();
            if (!await ensurePaperCartReady('整卷讲题', signature) || store.activeWorkspace !== 'paper') return;
        }
        presentPaper(store.cart, store.meta, item => store.questionsMap[item.id], 'paper', button);
    });

    function paperSectionTitle(meta, qType, items, index, typeLabel) {
        const secNum = ['一', '二', '三', '四', '五'][index] || (index + 1);
        const count = items.length;
        const secScore = items.reduce((sum, item) => sum + normalizePaperScore(item.score), 0);
        const unitScore = normalizePaperScore(items[0]?.score);

        let secHeaderText = '';
        if (meta.paper_type === 'quiz') {
            if (qType === 'single_choice') {
                secHeaderText = `${secNum}、单选题`;
            } else if (qType === 'multi_choice') {
                secHeaderText = `${secNum}、多选题`;
            } else if (qType === 'fill_in_blank') {
                secHeaderText = `${secNum}、填空题`;
            } else {
                secHeaderText = `${secNum}、${qType === 'detailed_answer' ? '解答题' : typeLabel}`;
            }
        } else {
            if (qType === 'single_choice') {
                secHeaderText = `${secNum}、选择题：本题共 ${count} 小题，每小题 ${unitScore} 分，共 ${secScore} 分。在每小题给出的四个选项中，只有一项是符合题目要求的。`;
            } else if (qType === 'multi_choice') {
                secHeaderText = `${secNum}、多选题：本题共 ${count} 小题，每小题 ${unitScore} 分，共 ${secScore} 分。在每小题给出的四个选项中，有多项符合题目要求。全部选对的得 ${unitScore} 分，部分选对的得部分分，有选错的得 0 分。`;
            } else if (qType === 'fill_in_blank') {
                secHeaderText = `${secNum}、填空题：本题共 ${count} 小题，每小题 ${unitScore} 分，共 ${secScore} 分。`;
            } else {
                secHeaderText = `${secNum}、${qType === 'detailed_answer' ? '解答题' : typeLabel}：本题共 ${count} 小题，共 ${secScore} 分。解答应写出文字说明、证明过程或演算步骤。`;
            }
        }
        return secHeaderText;
    }

    function syncPaperStats(sheet, fresh) {
        for (const selector of ['[data-paper-cart-total]', '[data-paper-cart-count]']) {
            const current = sheet.querySelector(selector);
            if (!current) continue;
            const text = fresh.querySelector(selector).textContent;
            if (current.textContent !== text) current.textContent = text;
        }
        // Preserve the original continuous text run after the page counter:
        // extra spans around numbers can change CJK spacing and glyph positioning.
        const pages = sheet.querySelector('[data-paper-total-pages]');
        if (pages) {
            const suffix = fresh.querySelector('[data-paper-total-pages]').nextSibling.data;
            if (pages.nextSibling.data !== suffix) pages.nextSibling.data = suffix;
        }
        const ratio = '.paper-difficulty-bar > div';
        const current = sheet.querySelector(ratio);
        const updated = fresh.querySelector(ratio);
        if ((current.dataset.tooltip || current.title) !== updated.title) current.replaceWith(updated);
    }

    function updateSection(section, slot) {
        const title = section.querySelector('h3');
        const updated = slot.querySelector('h3');
        if (!title.isEqualNode(updated)) title.replaceChildren(...updated.childNodes);
        const controls = section.querySelector('.paper-section-controls');
        const buttons = slot.querySelector('.paper-section-controls');
        if (controls && buttons) controls.replaceWith(buttons);
        else if (controls) controls.remove();
        else if (buttons) section.querySelector('.paper-sec-block').append(buttons);
    }

    function updateQuestionControls(block, slot) {
        invalidatePaperMeasurement(block);
        const card = block.querySelector('.paper-q-item');
        card.dataset.subIndex = slot.querySelector('.paper-q-item').dataset.subIndex;
        const heading = card.querySelector('.paper-written-heading')
            ? '.paper-written-heading' : '.paper-question-number';
        for (const selector of ['.paper-canvas-toolbar', heading]) {
            card.querySelector(selector).replaceWith(slot.querySelector(selector));
        }
    }

    function mountPaperRows(sheet, fresh, rows, keepHeader) {
        const updating = sheet !== fresh;
        const blocks = Array.from(fresh.querySelectorAll('.paper-page-block'));
        const sections = new Map();
        if (updating) {
            restorePaperBlocks(sheet);
            const retain = new Set(Array.from(rows.values(), row => row.block));
            sheet.querySelectorAll('.paper-page-block').forEach(block => {
                if (block.dataset.paperBlockType === 'section_title') sections.set(block.dataset.paperBlockQtype, block);
                else if (!retain.has(block)) block.remove();
            });
            // Title typing updates the live nodes between canvas renders. A
            // newly loaded paper can have the same key as the *older* title.
            const titlesMatch = ['.canvas-meta-title', '.canvas-meta-subtitle'].every(selector =>
                sheet.querySelector(selector)?.textContent === fresh.querySelector(selector)?.textContent);
            if (keepHeader && titlesMatch) syncPaperStats(sheet, fresh);
            else {
                for (const selector of ['.paper-preview-actions', '.paper-page-header']) {
                    sheet.querySelector(selector).replaceWith(fresh.querySelector(selector));
                }
            }
        }
        const ordered = [];
        for (const slot of blocks) {
            const row = rows.get(Number(slot.dataset.paperBlockIndex));
            const block = row ? row.block : sections.get(slot.dataset.paperBlockQtype);
            if (block) {
                block.dataset.paperBlockIndex = slot.dataset.paperBlockIndex;
                block.toggleAttribute('data-paper-break-before', slot.hasAttribute('data-paper-break-before'));
                if (!row) {
                    sections.delete(slot.dataset.paperBlockQtype);
                    updateSection(block, slot);
                } else if (!row.keepBlock) updateQuestionControls(block, slot);
                ordered.push(block);
                continue;
            }
            if (row) {
                row.block = slot;
                row.fresh = true;
            }
            if (updating) {
                if (ordered.length) ordered[ordered.length - 1].after(slot);
                else sheet.querySelector('.paper-page-content').prepend(slot);
            }
            ordered.push(slot);
        }
        sections.forEach(section => section.remove());
        return ordered;
    }

    function questionBodyHtml({q, item, meta, qType, typeLabel, writtenType, rawContent,
            figAlign, figSize, imageLayouts, solutionLines}) {
        const figureMetrics = getDetachedFigureMetrics(rawContent, figAlign, figSize);
        const renderedFigAlign = figureMetrics.effectiveAlign;

        let solSpaceCm = 0;
        let isSolSpaceEmbedded = false;

        if (writtenType) {
            const defaultFallback = meta.paper_type === 'exam_19' ? '0.0' : '7.0';
            const defaultSpace = parseFloat(meta.solution_space_default !== undefined ? meta.solution_space_default : defaultFallback);
            solSpaceCm = solutionLines === null
                ? normalizePaperSolutionSpace(item.solution_space ?? defaultSpace)
                : solutionLines * PAPER_SOLUTION_LINES.px * 2.54 / 96;

            if (solutionLines === null && solSpaceCm > 0 && figureMetrics.count === 1
                    && ['bottom_left', 'center', 'bottom_right'].includes(renderedFigAlign)) {
                isSolSpaceEmbedded = true;
            }
        }

        const isChoiceQuestion = qType === 'single_choice' || qType === 'multi_choice';
        const choiceContentParts = isChoiceQuestion
            ? splitChoiceContentForPaperPreview(rawContent)
            : { stemRaw: rawContent, choicesRaw: '' };
        const contentRes = q ? formatQuestionContentHtml(choiceContentParts.stemRaw, q.id, figAlign, isSolSpaceEmbedded, true, figSize, imageLayouts, true) : '';
        const separatedChoicesHtml = q && choiceContentParts.choicesRaw
            ? formatQuestionContentHtml(choiceContentParts.choicesRaw, q.id, figAlign, false, false, figSize, imageLayouts)
            : '';
        let contentHtml = '';
        let embeddedImgHtml = '';

        if (isSolSpaceEmbedded && typeof contentRes === 'object') {
            contentHtml = contentRes.stemHtml;
            embeddedImgHtml = contentRes.imgHtml || '';
        } else {
            contentHtml = typeof contentRes === 'string' ? contentRes : (contentRes.stemHtml || '');
        }

        let stemLine = '';
        if (isChoiceQuestion) {
            let stemContent = contentHtml;
            let choicesGrid = separatedChoicesHtml;
            if (!choicesGrid && (contentHtml.includes('choices-grid') || contentHtml.includes('katex-choices-grid') || contentHtml.includes('grid-cols-'))) {
                const match = contentHtml.match(/([\s\S]*?)(<(?:div|p)[^>]*class="[^"]*(?:choices-grid|katex-choices-grid|grid-cols-[124])"[\s\S]*)/i);
                if (match) {
                    stemContent = match[1];
                    choicesGrid = match[2];
                }
            }
            if (typeof window.cleanChoiceStemParentheses === 'function') {
                stemContent = window.cleanChoiceStemParentheses(stemContent);
            } else {
                stemContent = stemContent.replace(/(?:[\s\xa0\u3000]*[\(（]\s*\$?\s*(?:\\quad|\\qquad|\\hspace\{.*?\}|[\s\xa0\u3000_])*?\s*\$?\s*[\)）]\s*)+$/, '').replace(/\\paren\b/g, '').trim();
            }

            stemLine = `
                <div class="paper-choice-stem-row flex justify-between items-baseline mb-1">
                    <div class="paper-choice-stem-text flex-1 min-w-0">${stemContent}</div>
                    <div class="shrink-0 ml-4 font-serif text-slate-900 font-normal select-none">（ &nbsp; ）</div>
                </div>
                <div class="paper-choice-options-row">${choicesGrid}</div>
            `;
        } else {
            stemLine = contentHtml;
        }

        let solutionBlankHtml = '';
        if (writtenType) {
            const lineHeight = solutionLines === null ? 0 : PAPER_SOLUTION_LINES.px;
            const spacePx = lineHeight ? solutionLines * lineHeight : solSpaceCm * 96 / 2.54;
            const isZero = solSpaceCm <= 0;

            let embeddedImgContainer = '';
            if (isSolSpaceEmbedded && embeddedImgHtml) {
                const posClass = renderedFigAlign === 'center'
                    ? 'left-1/2 -translate-x-1/2'
                    : (renderedFigAlign === 'bottom_left' ? 'left-3' : 'right-3');
                embeddedImgContainer = `
                    <div class="absolute ${posClass} top-2 z-10" data-solution-space-figure>
                        ${embeddedImgHtml}
                    </div>
                `;
            }

            const embeddedFigureHeight = embeddedImgHtml ? getPaperFigureDimensions(figSize).maxHeight : 0;
            const minHeightStyle = (isSolSpaceEmbedded && embeddedImgHtml)
                ? `min-height: ${Math.max(spacePx, embeddedFigureHeight)}px; height: ${Math.max(spacePx, embeddedFigureHeight)}px;`
                : (isZero ? 'min-height: 20px;' : `height: ${spacePx}px;`);

            solutionBlankHtml = `
                <div class="solution-space-zone group/blank relative ${isZero ? 'py-1 border-b border-dashed border-slate-200 hover:border-sky-300' : 'rounded-lg border border-dashed border-sky-300/80 bg-sky-50/20'} transition-colors" data-solution-space-zone-qid="${q.id}" data-solution-space-total-px="${Math.max(spacePx, isSolSpaceEmbedded && embeddedImgHtml ? embeddedFigureHeight : 0)}" data-figure-reserve-px="${embeddedFigureHeight}" data-solution-space-cm="${solSpaceCm}" data-solution-line-px="${lineHeight}" style="${minHeightStyle}"
                    onclick="if (!event.target.closest('button,input,a,[data-solution-space-figure]')) window.focusPaperSolutionLines(${q.id})">
                    ${embeddedImgContainer}
                    <!-- Anchor controls to the zone's top edge. They stay out
                         of document flow, so preview pagination remains stable. -->
                    <div class="solution-space-controls absolute right-2 top-2 opacity-0 group-hover/blank:opacity-100 focus-within:opacity-100 transition-opacity flex items-center space-x-1 whitespace-nowrap bg-white/95 backdrop-blur-sm px-2 py-0.5 rounded-lg border border-slate-200 shadow-sm text-[10px] font-sans select-none z-20" data-solution-space-controls-qid="${q ? q.id : 0}">
                        <span class="text-slate-400 mr-1 font-medium">留白微调:</span>
                        <button type="button" data-solution-space-delta="-1" onclick="event.stopPropagation(); window.updateQuestionSolutionSpace(${q ? q.id : 0}, -1.0)" class="px-1.5 py-0.5 rounded bg-slate-100 text-slate-700 hover:bg-brand-100 hover:text-brand-700 font-bold transition-all" title="减少 1cm 留白">
                            - 1cm
                        </button>
                        <button type="button" data-solution-space-delta="-0.5" onclick="event.stopPropagation(); window.updateQuestionSolutionSpace(${q ? q.id : 0}, -0.5)" class="px-1.5 py-0.5 rounded bg-slate-100 text-slate-700 hover:bg-brand-100 hover:text-brand-700 font-bold transition-all" title="减少 0.5cm 留白">
                            - 0.5
                        </button>
                        <span class="inline-flex w-14 justify-center px-1 font-bold text-brand-600" data-solution-space-value="${q ? q.id : 0}"><input type="number" min="0" max="30" step="0.5" value="${solSpaceCm.toFixed(1)}" data-solution-space-input="${q ? q.id : 0}" aria-label="本题留白厘米，0到30" class="paper-solution-space-input" onclick="event.stopPropagation()" onkeydown="window.commitPaperSpaceOnEnter(event)" onchange="window.setQuestionSolutionSpace(${q ? q.id : 0}, this.value)"></span><span>cm</span>
                        <button type="button" data-solution-space-delta="0.5" onclick="event.stopPropagation(); window.updateQuestionSolutionSpace(${q ? q.id : 0}, 0.5)" class="px-1.5 py-0.5 rounded bg-slate-100 text-slate-700 hover:bg-brand-100 hover:text-brand-700 font-bold transition-all" title="增加 0.5cm 留白">
                            + 0.5
                        </button>
                        <button type="button" data-solution-space-delta="1" onclick="event.stopPropagation(); window.updateQuestionSolutionSpace(${q ? q.id : 0}, 1.0)" class="px-1.5 py-0.5 rounded bg-slate-100 text-slate-700 hover:bg-brand-100 hover:text-brand-700 font-bold transition-all" title="增加 1cm 留白">
                            + 1cm
                        </button>
                    </div>
                    <div class="absolute inset-0 flex items-center justify-center pointer-events-none ${isZero ? 'opacity-0 group-hover/blank:opacity-70' : 'opacity-40 group-hover/blank:opacity-80'} transition-opacity">
                        <span class="text-[10px] font-sans text-sky-700 font-medium tracking-wider select-none">
                            <i class="fa-solid fa-pen-ruler mr-1"></i> ${solutionLines === null
                                ? `${typeLabel}留白区域 (${solSpaceCm.toFixed(1)} cm)`
                                : `留白 ${solutionLines} 行`}
                        </span>
                    </div>
                </div>
            `;
        }
        return `${stemLine}\n${solutionBlankHtml}`;
    }

    function generateA4PaperPagesHtml(cart, meta, totalCount, totalScore, rows, previous) {
        if (cart.length === 0) {
            return `
                <div class="a4-paper-sheet w-full max-w-[794px] h-[1123px] bg-white text-slate-900 px-10 py-12 shadow-2xl rounded-sm border border-slate-300 font-serif leading-relaxed relative overflow-hidden select-none">
                    ${renderA4Header(meta, totalCount, totalScore, 1)}
                    <div class="text-center py-24 text-slate-400 font-sans text-xs">暂无试题数据，请在左侧点击“加入试卷”添加题目</div>
                    <div class="paper-page-footer absolute left-0 right-0 text-center text-xs font-serif text-slate-700">数学试题第 1 页（共 1 页）</div>
                </div>
            `;
        }

        const sections = getNumberedPaperSections(cart, meta, item => window.PaperStore.questionsMap[item.id]);
        const blocks = [];
        const byId = new Map();
        previous?.forEach(row => byId.set(row.id, row));
        const isExam19 = (meta.paper_type === 'exam_19');

        sections.forEach(({type: qType, items}, sectionIndex) => {
            const writtenType = isWrittenQuestionType(qType);
            const typeLabel = escapeHtml(getQuestionTypeCn(qType));
            const safeType = escapeHtml(qType);
            const secHeaderText = paperSectionTitle(meta, qType, items, sectionIndex, typeLabel);

            blocks.push({
                type: 'section_title',
                qType: qType,
                html: `
                    <div class="paper-sec-block mb-3 flex items-start gap-3" data-qtype="${safeType}">
                        <h3 class="flex-1 min-w-0 font-bold font-serif mt-2 mb-2 text-slate-900">${secHeaderText}</h3>
                        ${isExam19 ? '' : `
                        <div class="paper-section-controls flex shrink-0 gap-1 print:hidden" aria-label="${typeLabel}大题排序">
                            <button type="button" data-section-move="up" onclick="window.movePaperSection(this.closest('[data-qtype]').dataset.qtype, 'up')" ${sectionIndex === 0 ? 'disabled' : ''}
                                class="min-h-[44px] min-w-[44px] px-2 rounded-lg text-xs font-sans text-slate-600 hover:bg-slate-100 disabled:opacity-30 disabled:cursor-default" aria-label="上移${typeLabel}大题" title="上移整个大题">↑ 上移</button>
                            <button type="button" data-section-move="down" onclick="window.movePaperSection(this.closest('[data-qtype]').dataset.qtype, 'down')" ${sectionIndex === sections.length - 1 ? 'disabled' : ''}
                                class="min-h-[44px] min-w-[44px] px-2 rounded-lg text-xs font-sans text-slate-600 hover:bg-slate-100 disabled:opacity-30 disabled:cursor-default" aria-label="下移${typeLabel}大题" title="下移整个大题">↓ 下移</button>
                        </div>`}
                    </div>
                `
            });

            items.forEach((item, subIdx) => {
                const globalQIndex = item.questionNumber;
                const q = window.PaperStore.questionsMap[item.id];
                const rawContent = item.content_override ?? q?.content ?? '';
                const figAlign = getQuestionFigAlign(q);
                const figSize = getQuestionFigSize(q);
                const hasNextQuestion = subIdx + 1 < items.length || sectionIndex + 1 < sections.length;
                const breakAfter = item.page_break_after === true;
                const solutionLines = getPaperSolutionLines(item);
                const imageLayouts = q.image_layouts || {};
                // Compare the potentially long texts directly. Snapshot the
                // smaller mutable settings, including live cross-question links.
                const key = JSON.stringify([qType, typeLabel, meta.paper_type, q.question_references,
                    figAlign, figSize, imageLayouts, solutionLines, item.solution_space, meta.solution_space_default]);
                const frame = JSON.stringify([globalQIndex, subIdx, subIdx === items.length - 1,
                    hasNextQuestion, breakAfter, item.score, item.content_override === undefined]);
                const prior = byId.get(item.id);
                const row = {id: item.id, source: q.content, rawContent, key, frame};
                rows.set(blocks.length, row);
                if (prior && prior.source === q.content && prior.rawContent === rawContent
                        && prior.key === key && prior.block?.isConnected) {
                    byId.delete(item.id);
                    row.block = prior.block;
                    if (prior.frame === frame) {
                        row.keepBlock = true;
                        blocks.push({type: 'question', qType, breakAfter, html: ''});
                        return;
                    }
                }
                // Moving a question can change its number, drag targets and
                // break button. Rebuild those controls without touching the stem.
                const bodyHtml = row.block ? '' : questionBodyHtml({q, item, meta, qType, typeLabel,
                    writtenType, rawContent, figAlign, figSize, imageLayouts, solutionLines});
                const breakLabel = breakAfter ? '取消分页' : '插入分页';
                const numberHtml = `<span class="paper-question-number text-slate-900">${globalQIndex}.</span>`;
                const pointsHtml = Number(item.score) > 0
                    ? `<span class="paper-written-points">（${Number(item.score)}&nbsp;分）</span>` : '';
                const itemHtml = `
                    <div class="paper-q-item group relative text-[13px] leading-normal font-serif p-2 rounded-xl border border-transparent hover:border-brand-200 hover:bg-brand-50/30 transition-colors duration-200 cursor-grab active:cursor-grabbing mb-2"
                        draggable="true"
                        data-qid="${q ? q.id : ''}"
                        data-qtype="${safeType}"
                        data-sub-index="${subIdx}"
                        ondragstart="onPaperCanvasDragStart(event, ${q ? q.id : 0}, ${subIdx}, this.dataset.qtype)"
                        ondragover="onPaperCanvasDragOver(event)"
                        ondragenter="onPaperCanvasDragEnter(event)"
                        ondragleave="onPaperCanvasDragLeave(event)"
                        ondragend="onPaperCanvasDragEnd(event)"
                        ondrop="onPaperCanvasDrop(event)">

                        <!-- Hover Action Bar: Drag Handle & Quick Move/Remove Buttons -->
                        <div class="paper-canvas-toolbar absolute right-2 top-2 opacity-0 group-hover:opacity-100 focus-within:opacity-100 transition-opacity flex items-center space-x-1.5 px-2.5 py-1 rounded-lg text-[10px] font-sans select-none z-10">
                            ${writtenType ? `<button type="button" data-paper-solution-lines="${q.id}"
                                class="toolbar-btn px-1 py-0.5" title="回车增加一行，退格减少一行"
                                aria-keyshortcuts="Enter Backspace" onkeydown="window.editPaperSolutionLines(event, ${q.id})"
                                onclick="this.focus({preventScroll: true})">${solutionLines === null ? '留白行数' : `留白 ${solutionLines} 行`}</button>` : ''}
                            ${hasNextQuestion || breakAfter ? `<button type="button" class="toolbar-btn paper-break-action px-1 py-0.5"
                                data-paper-break-after="${q.id}" aria-pressed="${breakAfter}" aria-label="第 ${globalQIndex} 题后${breakLabel}"
                                title="${breakAfter ? '恢复自动分页' : '本题及留白结束后，下一题另起一页'}"
                                onclick="window.togglePaperPageBreak(${q.id})"><i class="fa-solid fa-file-lines" aria-hidden="true"></i> ${breakLabel}</button>` : ''}
                            <button type="button" data-paper-question-edit onclick="window.editPaperQuestion(${q ? q.id : 0}, ${globalQIndex})" class="toolbar-btn px-1 py-0.5" title="编辑第 ${globalQIndex} 题的本卷题文">
                                <i class="fa-solid fa-pen" aria-hidden="true"></i> ${item.content_override === undefined ? '改题文' : '改题文 · 已修改'}
                            </button>
                            <span class="toolbar-label font-medium mr-0.5"><i class="fa-solid fa-grip-vertical"></i> 按住拖拽排序</span>
                            <button type="button" data-paper-move="up" onclick="event.stopPropagation(); window.movePaperQuestionWithinType(this.closest('[data-qtype]').dataset.qtype, ${subIdx}, 'up', this)" ${subIdx === 0 ? 'disabled' : ''} class="toolbar-btn p-0.5 disabled:opacity-30" aria-label="上移第 ${globalQIndex} 题" title="上移">
                                <i class="fa-solid fa-chevron-up"></i>
                            </button>
                            <button type="button" data-paper-move="down" onclick="event.stopPropagation(); window.movePaperQuestionWithinType(this.closest('[data-qtype]').dataset.qtype, ${subIdx}, 'down', this)" ${subIdx === items.length - 1 ? 'disabled' : ''} class="toolbar-btn p-0.5 disabled:opacity-30" aria-label="下移第 ${globalQIndex} 题" title="下移">
                                <i class="fa-solid fa-chevron-down"></i>
                            </button>
                            <button onclick="event.stopPropagation(); window.removeFromCart(${q ? q.id : 0})" class="toolbar-btn p-0.5 hover:text-rose-500" title="移出试卷">
                                <i class="fa-solid fa-xmark"></i>
                            </button>
                        </div>

                        <div class="${writtenType ? 'paper-written-question' : 'flex items-baseline'}">
                            ${writtenType ? `<div class="paper-written-heading flex items-baseline">${numberHtml}${pointsHtml}</div>` : numberHtml}
                            <div class="paper-question-content min-w-0 flex-1">
                                ${bodyHtml}
                            </div>
                        </div>
                    </div>
                `;

                blocks.push({
                    type: 'question',
                    qType: qType,
                    breakAfter,
                    html: itemHtml
                });

            });
        });

        const initialContent = blocks.map((block, index) => `
            <div class="paper-page-block flow-root" data-paper-block-index="${index}" data-paper-block-type="${block.type}" data-paper-block-qtype="${escapeHtml(block.qType || '')}"${blocks[index - 1]?.breakAfter ? ' data-paper-break-before' : ''}>
                ${block.html}
            </div>
        `).join('');

        // Render all blocks once at the exact A4 width. After KaTeX and choice
        // layout finish, rebalanceA4PaperPages measures these DOM nodes and
        // replaces this provisional page with the real page set.
        return `
            <div class="paper-preview-page"><div class="a4-paper-sheet w-full max-w-[794px] h-[1123px] bg-white text-slate-900 px-10 py-12 shadow-2xl rounded-sm border border-slate-300 font-serif leading-relaxed relative overflow-hidden select-none mb-8" data-paper-page-index="0">
                <div class="paper-page-header">${renderA4Header(meta, totalCount, totalScore, 1)}</div>
                <div class="paper-page-content space-y-1.5 text-[13px]">
                    ${initialContent}
                </div>
                <div class="paper-page-footer absolute bottom-5 left-0 right-0 text-center text-xs font-serif text-slate-700 tracking-wider">
                    数学试题第 1 页（共 1 页）
                </div>
            </div></div>
        `;
    }

    function updateScore(qid) {
        const sheet = document.getElementById('a4PaperPreviewSheet');
        const rows = sheetState.get(sheet)?.rows;
        const {cart, meta, questionsMap, cartQuestionLoad} = window.PaperStore;
        if (!rows || rows.size !== cart.length || cartQuestionLoad.loading || getMissingCartQuestionIds().length
                || cartQuestionLoad.failedIds?.length || cartQuestionLoad.confirmedMissingIds?.length
                || draggedItemData || paperViewMode !== 'edit') return false;
        const sections = getNumberedPaperSections(cart, meta, item => questionsMap[item.id]);
        const index = sections.findIndex(section => section.items.some(item => item.id === qid));
        const section = sections[index];
        const heading = sheet.querySelectorAll('.paper-sec-block')[index];
        const card = sheet.querySelector(`.paper-q-item[data-qid="${qid}"]`);
        const total = sheet.querySelector('[data-paper-cart-total]');
        if (!section || !card || !total || heading?.dataset.qtype !== section.type
                || heading.querySelector('.katex, .katex-error')) return false;

        const score = section.items.find(item => item.id === qid).score;
        const totalScore = cart.reduce((sum, item) => sum + normalizePaperScore(item.score), 0);
        total.textContent = `总分: ${totalScore} 分`;
        const summary = sheet.querySelector('.paper-exam-summary');
        if (summary) {
            const pageCount = sheet.querySelectorAll('.a4-paper-sheet').length;
            summary.innerHTML = examSummary(cart.length, totalScore, pageCount);
        }
        heading.querySelector('h3').textContent = paperSectionTitle(meta, section.type, section.items,
            index, getQuestionTypeCn(section.type));
        invalidatePaperMeasurement(card.closest('.paper-page-block'));
        const written = card.querySelector('.paper-written-heading');
        if (written) {
            let points = written.querySelector('.paper-written-points');
            if (score > 0) {
                if (!points) {
                    points = document.createElement('span');
                    points.className = 'paper-written-points';
                    written.append(points);
                }
                points.textContent = `（${score}\u00a0分）`;
            } else points?.remove();
        }
        // The next structural edit will refresh this row's controls.
        for (const row of rows.values()) if (row.id === qid) row.frame = null;
        syncPaperLivePreview();
        rebalanceA4PaperPages(sheet, meta, cart.length, totalScore);
        return true;
    }

    window.movePaperSection = function (qType, direction) {
        const store = window.PaperStore;
        if (store.meta.paper_type === 'exam_19' || !['up', 'down'].includes(direction)) return;
        const present = store.cart.map(item => store.questionsMap[item.id])
            .filter(q => q && q.content && q.content.trim())
            .map(q => q.question_type || 'single_choice');
        const order = getPaperTypeOrder(present, store.meta.paper_type, store.meta.section_order);
        const visible = order.filter(type => present.includes(type));
        const index = visible.indexOf(qType);
        const targetIndex = index + (direction === 'up' ? -1 : 1);
        if (index < 0 || targetIndex < 0 || targetIndex >= visible.length) return;
        const from = order.indexOf(qType);
        order.splice(from, 1);
        const to = order.indexOf(visible[targetIndex]);
        order.splice(direction === 'up' ? to : to + 1, 0, qType);
        store.meta.section_order = order;
        saveMetaToStorage();
        window.renderPaperCanvas();
        const focusSection = () => {
            const section = Array.from(document.querySelectorAll('.paper-sec-block'))
                .find(element => element.dataset.qtype === qType);
            if (!section) return;
            section.scrollIntoView({ block: 'nearest' });
            const buttons = Array.from(section.querySelectorAll('[data-section-move]'));
            const button = buttons.find(item => item.dataset.sectionMove === direction && !item.disabled)
                || buttons.find(item => !item.disabled);
            if (button) button.focus({ preventScroll: true });
        };
        // Follow the moved heading after the canvas has restored its scroll position.
        if (typeof requestAnimationFrame === 'function') requestAnimationFrame(focusSection);
        else focusSection();
    };

    // Reorder Items strictly within the same Question Type section
    function reorderItemsWithinType(cart, qType, fromSubIdx, toSubIdx) {
        const itemsOfType = [];
        cart.forEach((item) => {
            const q = window.PaperStore.questionsMap[item.id];
            const t = q ? q.question_type : 'single_choice';
            if (t === qType) {
                itemsOfType.push(item);
            }
        });

        if (fromSubIdx < 0 || fromSubIdx >= itemsOfType.length || toSubIdx < 0 || toSubIdx >= itemsOfType.length) {
            return cart;
        }

        const moved = itemsOfType.splice(fromSubIdx, 1)[0];
        itemsOfType.splice(toSubIdx, 0, moved);

        const newCart = [...cart];
        let subIdx = 0;
        cart.forEach((item, idx) => {
            const q = window.PaperStore.questionsMap[item.id];
            const t = q ? q.question_type : 'single_choice';
            if (t === qType) {
                newCart[idx] = itemsOfType[subIdx];
                subIdx++;
            }
        });

        return newCart;
    }

    // Move Question Order within same question type
    window.movePaperQuestionWithinType = function (qType, subIndex, direction, trigger) {
        const focusedQuestion = trigger === document.activeElement
            ? trigger.closest('.paper-q-item')?.dataset.qid : null;
        const cart = window.PaperStore.cart;
        const targetSubIdx = direction === 'up' ? subIndex - 1 : subIndex + 1;
        const reordered = reorderItemsWithinType(cart, qType, subIndex, targetSubIdx);
        if (reordered === cart) return;
        window.PaperStore.cart = reordered;
        saveCartToStorage();
        refreshCart();
        window.renderPaperCanvas();
        if (!focusedQuestion) return;

        const restoreFocus = () => {
            if (document.activeElement !== document.body) return;
            const question = Array.from(document.querySelectorAll('#paperCanvasSection .paper-q-item'))
                .find(item => item.dataset.qid === focusedQuestion);
            const buttons = Array.from(question?.querySelectorAll('[data-paper-move]:enabled') || []);
            const button = buttons.find(item => item.dataset.paperMove === direction) || buttons[0];
            if (!button?.getClientRects().length) return;
            button.focus({ preventScroll: true });
            button.scrollIntoView({ block: 'nearest', inline: 'nearest' });
        };
        requestAnimationFrame(restoreFocus);
    };

    // Real-Time Dynamic Drag and Drop for A4 Paper Canvas Items (Restricted to same question type)
    let draggedItemData = null;
    let dragPlaceholder = null;

    function resetPaperDragTarget() {
        if (!draggedItemData) return;
        draggedItemData.target = null;
        const source = draggedItemData.element;
        if (dragPlaceholder && source.isConnected && source.parentNode) {
            source.parentNode.insertBefore(dragPlaceholder, source);
        }
    }

    function getPaperDragTargetPosition(cart, questionsMap, qType, sourceId, targetId, placeAfter) {
        const items = cart.filter(item => {
            const question = questionsMap[item.id];
            return question && question.question_type === qType;
        });
        const fromIndex = items.findIndex(item => item.id === sourceId);
        const targetIndex = items.findIndex(item => item.id === targetId);
        if (fromIndex < 0 || targetIndex < 0 || sourceId === targetId) return null;
        const insertionIndex = targetIndex + (placeAfter ? 1 : 0);
        return { fromIndex, toIndex: insertionIndex - (fromIndex < insertionIndex ? 1 : 0) };
    }

    window.onPaperCanvasDragStart = function (e, qid, subIndex, qType) {
        const card = e.currentTarget.closest('.paper-q-item');
        if (!card) return;

        draggedItemData = { 
            qid: parseInt(qid, 10),
            qType: qType,
            element: card,
            target: null
        };

        e.dataTransfer.effectAllowed = 'move';
        e.dataTransfer.setData('text/plain', String(qid));

        // Create or reuse dynamic drop placeholder
        if (!dragPlaceholder) {
            dragPlaceholder = document.createElement('div');
            dragPlaceholder.className = 'paper-drag-placeholder border-2 border-dashed border-brand-500 bg-brand-50/70 rounded-xl my-2 flex items-center justify-center text-xs font-semibold text-brand-600 shadow-inner transition-all duration-200 select-none';
            dragPlaceholder.style.height = `${Math.max(48, card.offsetHeight - 8)}px`;
            dragPlaceholder.innerHTML = '<span class="flex items-center space-x-1.5"><i class="fa-solid fa-arrow-down-long text-brand-500 animate-bounce"></i> <span>释放在同题型内插入试题</span></span>';
            // The placeholder is a sibling of the card, so its drop does not
            // bubble through the card's inline handlers.
            dragPlaceholder.addEventListener('dragover', event => {
                if (draggedItemData && draggedItemData.target) {
                    event.preventDefault();
                    event.dataTransfer.dropEffect = 'move';
                }
            });
            dragPlaceholder.addEventListener('drop', event => window.onPaperCanvasDrop(event));
        }

        // Apply drag style to current card after browser creates drag ghost image
        setTimeout(() => {
            if (card.isConnected && draggedItemData && draggedItemData.element === card) {
                card.classList.add('opacity-30', 'scale-[0.98]', 'bg-slate-100');
                if (card.parentNode) {
                    card.parentNode.insertBefore(dragPlaceholder, card);
                }
            }
        }, 0);
    };

    window.onPaperCanvasDragOver = function (e) {
        e.preventDefault();
        if (!draggedItemData || !dragPlaceholder) return;

        const targetCard = e.target.closest('.paper-q-item');
        if (!targetCard || targetCard === draggedItemData.element) {
            if (!dragPlaceholder.contains(e.target)) resetPaperDragTarget();
            return;
        }

        // Strict boundary: check if targetCard belongs to the SAME question type section!
        const targetQType = targetCard.dataset.qtype;
        if (targetQType !== draggedItemData.qType) {
            // Different question type section! Disallow drag placeholder insertion
            e.dataTransfer.dropEffect = 'none';
            resetPaperDragTarget();
            return;
        }

        e.dataTransfer.dropEffect = 'move';
        const rect = targetCard.getBoundingClientRect();
        const midY = rect.top + rect.height / 2;
        draggedItemData.target = {
            qid: parseInt(targetCard.dataset.qid, 10),
            placeAfter: e.clientY >= midY
        };

        if (e.clientY < midY) {
            if (targetCard.previousElementSibling !== dragPlaceholder) {
                targetCard.parentNode.insertBefore(dragPlaceholder, targetCard);
            }
        } else {
            if (targetCard.nextElementSibling !== dragPlaceholder) {
                targetCard.parentNode.insertBefore(dragPlaceholder, targetCard.nextElementSibling);
            }
        }
    };

    window.onPaperCanvasDragEnter = function (e) {
        e.preventDefault();
    };

    window.onPaperCanvasDragLeave = function (e) {
        e.preventDefault();
    };

    window.onPaperCanvasDragEnd = function (e, didDrop = false) {
        const drag = draggedItemData;
        if (!drag) return;
        const card = e.currentTarget.closest('.paper-q-item');
        if (card) {
            card.classList.remove('opacity-30', 'scale-[0.98]', 'bg-slate-100');
        }

        if (dragPlaceholder && dragPlaceholder.parentNode) {
            dragPlaceholder.parentNode.removeChild(dragPlaceholder);
        }
        draggedItemData = null;
        dragPlaceholder = null;
        // Each question has its own page-block wrapper. Resolve the insertion
        // against the cart's same-type IDs, independently of wrappers or pages.
        const position = didDrop && drag.target ? getPaperDragTargetPosition(
            window.PaperStore.cart, window.PaperStore.questionsMap,
            drag.qType, drag.qid, drag.target.qid, drag.target.placeAfter
        ) : null;
        const reordered = position && position.fromIndex !== position.toIndex;
        if (reordered) {
            window.PaperStore.cart = reorderItemsWithinType(
                window.PaperStore.cart, drag.qType, position.fromIndex, position.toIndex
            );
            saveCartToStorage();
        }
        refreshCart();
        window.renderPaperCanvas();
        if (reordered && window.showToast) window.showToast('试题顺序已更新', 'info');
    };

    window.onPaperCanvasDrop = function (e) {
        e.preventDefault();
        const drag = draggedItemData;
        const targetCard = e.target.closest('.paper-q-item');
        const onPlaceholder = dragPlaceholder && dragPlaceholder.contains(e.target);
        // A final drop can follow the last dragover at a different position.
        // Never commit a stale target when released on the source or elsewhere.
        const validDrop = Boolean(drag && drag.target && (onPlaceholder || (
            targetCard && targetCard !== drag.element
            && targetCard.dataset.qtype === drag.qType
            && parseInt(targetCard.dataset.qid, 10) === drag.target.qid
        )));
        window.onPaperCanvasDragEnd(e, validDrop);
    };

    window.editPaperQuestion = function (qid, number) {
        const item = window.PaperStore.cart.find(entry => entry.id === qid);
        const original = window.PaperStore.questionsMap[qid]?.content;
        if (!item || typeof original !== 'string') return;
        const dialog = document.getElementById('paperQuestionDialog');
        const textarea = document.getElementById('paperQuestionContent');
        const form = document.getElementById('paperQuestionForm');
        dialog.querySelector('h2').textContent = `编辑本卷第 ${number} 题`;
        textarea.value = item.content_override ?? original;
        textarea.setCustomValidity('');
        textarea.oninput = () => textarea.setCustomValidity('');
        dialog.querySelector('[data-paper-dialog-close]').onclick = () => dialog.close();
        document.getElementById('paperQuestionReset').onclick = () => {
            textarea.value = original;
            textarea.setCustomValidity('');
            textarea.focus();
        };
        form.onsubmit = (event) => {
            event.preventDefault();
            const content = textarea.value;
            if (!content.trim() || (content !== original && content.length > textarea.maxLength)) {
                textarea.setCustomValidity('本卷题文须为非空文本，且不能超过 50 万字。');
                textarea.reportValidity();
                return;
            }
            if (window.PaperStore.cart.includes(item)) {
                if (content === original.replace(/\r\n?/g, '\n')) delete item.content_override;
                else item.content_override = content;
                saveCartToStorage();
                dialog.close();
                window.renderPaperCanvas();
                document.querySelector(`.paper-q-item[data-qid="${qid}"] [data-paper-question-edit]`)?.focus({preventScroll: true});
            } else {
                dialog.close();
            }
        };
        dialog.showModal();
        textarea.focus();
    };

    window.togglePaperPageBreak = function (qid) {
        const item = window.PaperStore.cart.find(entry => entry.id === qid);
        if (!item) return;
        if (item.page_break_after === true) delete item.page_break_after;
        else item.page_break_after = true;
        saveCartToStorage();
        window.renderPaperCanvas();
        document.querySelector(`[data-paper-break-after="${qid}"]`)?.focus({preventScroll: true});
    };

    // Solution Space Handlers
    const PAPER_SOLUTION_LINES = window.__paperSolutionLines || {px: 21.84, max: 51};

    function getPaperSolutionLines(item) {
        const lines = item.solution_space_lines;
        return Number.isInteger(lines) && lines >= 0 && lines <= PAPER_SOLUTION_LINES.max ? lines : null;
    }

    window.focusPaperSolutionLines = function (qid) {
        document.querySelector(`[data-paper-solution-lines="${qid}"]`)?.focus({preventScroll: true});
    };

    window.commitPaperSpaceOnEnter = function (event) {
        event.stopPropagation();
        if (event.key !== 'Enter' || event.isComposing) return;
        // A change can replace this input and restore focus synchronously.
        // Consume Enter before blurring so it cannot activate the new control.
        event.preventDefault();
        event.currentTarget.blur();
    };

    window.editPaperSolutionLines = function (event, qid) {
        if (event.isComposing || event.metaKey || event.ctrlKey || event.altKey
            || !['Enter', 'Backspace'].includes(event.key)) return;
        event.preventDefault();
        event.stopPropagation();
        const item = window.PaperStore.cart.find(entry => entry.id === qid);
        if (!item) return;
        const meta = window.PaperStore.meta;
        const previous = getPaperSolutionLines(item);
        const previousCm = normalizePaperSolutionSpace(item.solution_space ?? meta.solution_space_default);
        const lines = previous ?? Math.round(previousCm * 96 / 2.54 / PAPER_SOLUTION_LINES.px);
        const delta = event.key === 'Enter' ? 1 : -1;
        const updated = Math.max(0, Math.min(PAPER_SOLUTION_LINES.max, lines + delta));
        if (updated === previous) return;
        const selector = `[data-solution-space-controls-qid="${qid}"]`;
        const anchorTop = document.querySelector(selector)?.getBoundingClientRect().top;
        item.solution_space_lines = updated;
        delete item.solution_space;
        saveCartToStorage();
        window.renderPaperCanvas();
        window.focusPaperSolutionLines(qid);
        restoreSolutionSpaceControlViewport(qid, anchorTop, null);
    };

    function normalizePaperSolutionSpace(value, fallback = 0) {
        const numeric = Number(value);
        const safeFallback = Number.isFinite(Number(fallback)) ? Number(fallback) : 0;
        return Math.round(Math.max(0, Math.min(30, Number.isFinite(numeric) ? numeric : safeFallback)) * 10) / 10;
    }

    function restoreSolutionSpaceControlViewport(qid, anchorTop, activeDelta) {
        if (!Number.isFinite(anchorTop)) return;

        const restoreAnchor = () => {
            const nextControl = document.querySelector(`[data-solution-space-controls-qid="${qid}"]`);
            if (!nextControl) return;
            const shift = nextControl.getBoundingClientRect().top - anchorTop;
            if (Math.abs(shift) > 0.5) {
                let scrollParent = nextControl.parentElement;
                while (scrollParent) {
                    const style = window.getComputedStyle(scrollParent);
                    const canScroll = /(auto|scroll)/.test(style.overflowY || '') &&
                        scrollParent.scrollHeight > scrollParent.clientHeight + 1;
                    if (canScroll) {
                        scrollParent.scrollTop += shift;
                        break;
                    }
                    scrollParent = scrollParent.parentElement;
                }
            }
            if (activeDelta !== null && activeDelta !== undefined) {
                if (activeDelta === 'input') {
                    const input = nextControl.querySelector('[data-solution-space-input]');
                    if (input) input.focus({preventScroll: true});
                }
                const nextButton = Array.from(
                    nextControl.querySelectorAll('[data-solution-space-delta]')
                ).find(button => button.getAttribute('data-solution-space-delta') === String(activeDelta));
                if (nextButton) nextButton.focus({ preventScroll: true });
            }
        };

        // renderPaperCanvas schedules its own scroll restoration. Queue this
        // anchor correction afterwards, then repeat once for late layout.
        if (typeof requestAnimationFrame === 'function') {
            requestAnimationFrame(() => {
                restoreAnchor();
                requestAnimationFrame(restoreAnchor);
            });
        } else {
            restoreAnchor();
        }
    }

    window.updateQuestionSolutionSpace = function (qid, delta) {
        qid = parseInt(qid, 10);
        const item = window.PaperStore.cart.find(it => it.id === qid);
        if (!item) return;
        const currentControl = document.querySelector(
            `[data-solution-space-controls-qid="${qid}"]`
        );
        const anchorTop = currentControl
            ? currentControl.getBoundingClientRect().top
            : Number.NaN;
        const activeDelta = currentControl && currentControl.contains(document.activeElement)
            ? document.activeElement.getAttribute('data-solution-space-delta')
            : null;
        const defaultSpace = normalizePaperSolutionSpace(window.PaperStore.meta.solution_space_default,
            window.PaperStore.meta.paper_type === 'exam_19' ? 0 : 7);
        const lines = getPaperSolutionLines(item);
        let currentSpace = lines === null ? parseFloat(item.solution_space ?? defaultSpace) : lines * PAPER_SOLUTION_LINES.px * 2.54 / 96;
        if (isNaN(currentSpace)) currentSpace = 7.0;
        
        let newSpace = normalizePaperSolutionSpace(currentSpace + delta);
        item.solution_space = newSpace.toFixed(1);
        delete item.solution_space_lines;
        saveCartToStorage();
        window.renderPaperCanvas();
        restoreSolutionSpaceControlViewport(qid, anchorTop, activeDelta);
        const q = window.PaperStore.questionsMap[qid];
        const seqNum = (q && q.seq_num !== undefined) ? q.seq_num : qid;
        if (window.showToast) window.showToast(`题目 #${seqNum} 留白高度设为 ${newSpace.toFixed(1)} cm`, 'info');
    };

    window.setQuestionSolutionSpace = function (qid, value) {
        const item = window.PaperStore.cart.find(it => it.id === Number(qid));
        if (!item) return;
        const control = document.querySelector(`[data-solution-space-controls-qid="${Number(qid)}"]`);
        const anchorTop = control ? control.getBoundingClientRect().top : Number.NaN;
        const fallback = window.PaperStore.meta.paper_type === 'exam_19' ? 0 : 7;
        const previous = item.solution_space !== undefined ? item.solution_space
            : normalizePaperSolutionSpace(window.PaperStore.meta.solution_space_default, fallback);
        item.solution_space = normalizePaperSolutionSpace(value, Number(previous)).toFixed(1);
        delete item.solution_space_lines;
        saveCartToStorage();
        window.renderPaperCanvas();
        restoreSolutionSpaceControlViewport(Number(qid), anchorTop, 'input');
    };

    window.updateGlobalSolutionSpace = function (val) {
        const spaceVal = normalizePaperSolutionSpace(val).toFixed(1);
        window.PaperStore.meta.solution_space_default = spaceVal;
        window.PaperStore.cart.forEach(item => {
            item.solution_space = spaceVal;
            delete item.solution_space_lines;
        });
        saveMetaToStorage();
        saveCartToStorage();
        window.renderPaperCanvas();
        if (window.showToast) {
            window.showToast(`解答题全局留白设为 ${spaceVal} cm`, 'success');
        }
    };

    // Helper: build cart questions payload with solution_space
    function buildCartQuestionsPayload() {
        const cart = window.PaperStore.cart;
        const missingIds = getMissingCartQuestionIds();
        if (missingIds.length > 0) {
            throw new Error(`Cannot build paper payload with ${missingIds.length} unloaded question(s)`);
        }
        const defaultSpace = normalizePaperSolutionSpace(window.PaperStore.meta.solution_space_default,
            window.PaperStore.meta.paper_type === 'exam_19' ? 0 : 7).toFixed(1);
        return cart.map((item, idx) => {
            const q = window.PaperStore.questionsMap[item.id];
            return {
                id: item.id,
                score: normalizePaperScore(item.score),
                order: idx + 1,
                figure_align: getQuestionFigAlign(q),
                figure_align_custom: Boolean(q.figure_align_custom || q.custom_figure_align),
                figure_size: getQuestionFigSize(q),
                content_override: item.content_override,
                page_break_after: item.page_break_after === true,
                solution_space_lines: item.solution_space_lines,
                solution_space: item.solution_space !== undefined ? item.solution_space.toString() : defaultSpace
            };
        });
    }

    function buildPaperExportPayload(target) {
        const meta = window.PaperStore.meta;
        return {
            title: meta.title, subtitle: meta.subtitle, paper_type: meta.paper_type,
            section_order: normalizeSectionOrder(meta.section_order),
            show_notice: meta.show_notice !== false, show_secret: meta.show_secret !== false,
            ...(target ? {target} : {}),
            ...(!target || target === 'answers' ? {answer_mode: normalizePaperAnswerMode(meta.answer_mode)} : {}),
            questions: buildCartQuestionsPayload()
        };
    }

    function currentPaperPreviewDraft() {
        const store = window.PaperStore;
        const load = store.cartQuestionLoad;
        if (!store.cart.length || load.loading || load.confirmedMissingIds?.length
                || load.failedIds?.length || getMissingCartQuestionIds().length) return null;
        const payload = buildPaperExportPayload('paper');
        const source = store.cart.map(item => {
            const question = store.questionsMap[item.id];
            return [question.content, question.question_type, question.image_layouts,
                question.image_paths, question.tikz_code, question.content_tikz_assets, question.question_references];
        });
        return { payload, key: JSON.stringify([payload, source]) };
    }

    function renderPaperLivePreview() {
        const root = document.getElementById('paperLivePreview');
        if (!root || paperViewMode !== 'pdf') return;
        const state = paperLivePreview;
        const status = document.getElementById('paperLivePreviewStatus');
        const error = document.getElementById('paperLivePreviewError');
        const pages = document.getElementById('paperLivePreviewPages');
        const download = document.getElementById('paperLivePreviewDownload');
        const refresh = document.getElementById('paperLivePreviewRefresh');
        const result = state.result;
        const current = state.draft && result?.key === state.draft.key;
        const previous = state.draft && result && !state.failure;
        const base = result ? `/api/paper/preview/${result.id}` : '';

        download.hidden = !current;
        if (!current) download.removeAttribute('href');
        refresh.hidden = !state.draft;
        refresh.disabled = state.compiling || state.timer !== null;
        root.setAttribute('aria-busy', String(Boolean(state.draft && !current && !state.failure)));
        error.hidden = !state.failure;
        pages.hidden = !(current || previous);
        pages.classList.toggle('is-updating', !current);
        if (state.failure) {
            error.innerHTML = state.failure.diagnostic ? paperDiagnosticBody(state.failure.diagnostic) : '';
            error.hidden = !state.failure.diagnostic;
        }
        if (!state.draft) {
            const store = window.PaperStore;
            status.textContent = !store.cart.length ? '加入题目后即可预览。'
                : (store.cartQuestionLoad.loading ? '正在读取卷面题目…' : '卷面题目尚未完整加载。');
            return;
        }
        if (!current) {
            status.textContent = state.failure?.message || (previous ? '正在更新 · 下方为上一版' : '正在编译 LaTeX 预览…');
            return;
        }

        download.href = base + '/pdf';
        download.download = (result.payload.title || '试卷').replace(/[\\/:*?"<>|]/g, '_') + '.pdf';
        status.textContent = `共 ${result.pages.length} 页`;
        if (pages.dataset.previewId === result.id) return;
        const scrollTop = root.scrollTop;
        pages.dataset.previewId = result.id;
        pages.replaceChildren(...result.pages.map(([width, height], index) => {
            const image = document.createElement('img');
            image.alt = `第 ${index + 1} 页，共 ${result.pages.length} 页`;
            image.loading = index === 0 ? 'eager' : 'lazy';
            image.decoding = 'async';
            image.style.aspectRatio = `${width} / ${height}`;
            image.src = base + '/pages/' + (index + 1);
            image.onerror = () => {
                if (paperLivePreview.result === result && paperLivePreview.draft?.key === result.key) {
                    paperLivePreview.result = null;
                    paperLivePreview.failure = {message: '预览页面暂不可用，请刷新。'};
                    renderPaperLivePreview();
                }
            };
            return image;
        }));
        root.scrollTop = scrollTop;
    }

    function queuePaperLivePreview(delay = 500) {
        const state = paperLivePreview;
        if (!state.draft || state.result?.key === state.draft.key || state.failure
                || state.compiling || state.timer !== null || window.PaperStore.activeWorkspace !== 'paper') return;
        state.timer = setTimeout(compilePaperLivePreview, delay);
    }

    function syncPaperLivePreview() {
        const state = paperLivePreview;
        if (!state.enabled || window.PaperStore.activeWorkspace !== 'paper') return;
        const draft = currentPaperPreviewDraft();
        if (draft?.key !== state.draft?.key) {
            clearTimeout(state.timer);
            state.timer = null;
            state.draft = draft;
            state.failure = null;
            state.retries = 0;
            if (!draft) state.result = null;
        }
        queuePaperLivePreview();
        renderPaperLivePreview();
    }

    async function compilePaperLivePreview() {
        const state = paperLivePreview;
        const draft = state.draft;
        state.timer = null;
        if (!draft || window.PaperStore.activeWorkspace !== 'paper') return;
        state.compiling = true;
        renderPaperLivePreview();
        try {
            const response = await fetch('/api/paper/preview', {
                method: 'POST', headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(draft.payload)
            });
            const data = await response.json();
            if (draft !== state.draft) return;
            if (response.status === 429 && state.retries < 4) {
                state.retries++;
                return;
            }
            if (!response.ok) {
                state.failure = {message: data.message || 'PDF 编译失败。', diagnostic: data.diagnostic};
                return;
            }
            if (!/^[a-f0-9]{32}$/.test(data.id) || !Array.isArray(data.pages) || !data.pages.length
                    || !data.pages.every(page => Array.isArray(page) && page.length === 2
                        && page.every(value => Number.isFinite(value) && value > 0))) {
                throw new Error('Invalid PDF preview');
            }
            state.result = {...draft, id: data.id, pages: data.pages};
            state.retries = 0;
        } catch (error) {
            if (draft === state.draft) state.failure = {message: '成品预览暂不可用，请刷新。'};
        } finally {
            state.compiling = false;
            queuePaperLivePreview(state.retries ? 1000 : 500);
            renderPaperLivePreview();
        }
    }

    window.setPaperViewMode = function (mode) {
        if (!['edit', 'pdf'].includes(mode) || mode === paperViewMode) return;
        paperViewMode = mode;
        if (mode === 'pdf') paperLivePreview.enabled = true;
        document.getElementById('paperLivePreview').hidden = mode !== 'pdf';
        document.getElementById('paperEditMode').setAttribute('aria-pressed', String(mode === 'edit'));
        document.getElementById('paperPreviewMode').setAttribute('aria-pressed', String(mode === 'pdf'));
        window.renderPaperCanvas();
    };

    window.refreshPaperLivePreview = function () {
        paperLivePreview.failure = null;
        paperLivePreview.result = null;
        paperLivePreview.retries = 0;
        syncPaperLivePreview();
    };

    window.suspendPaperLivePreview = function () {
        clearTimeout(paperLivePreview.timer);
        paperLivePreview.timer = null;
        paperLivePreview.draft = null;
        paperLivePreview.result = null;
        paperLivePreview.failure = null;
    };

    function renderPaperAnswerPrint(output, title) {
        const { cart, meta, questionsMap } = window.PaperStore;
        const withQuestions = normalizePaperAnswerMode(meta.answer_mode) === 'with_questions';
        const sections = getNumberedPaperSections(cart, meta, item => questionsMap[item.id]);
        if (!sections.length) return false;
        output.innerHTML = `<header><h1>${escapeHtml(title)}</h1><p>答案与解析</p></header>`;
        let breakBeforeNext = false;
        for (const { type, items } of sections) {
            const section = document.createElement('section');
            if (breakBeforeNext) section.classList.add('paper-print-new-page');
            breakBeforeNext = false;
            section.innerHTML = `<h2>${escapeHtml(getQuestionTypeCn(type))}</h2>`;
            output.append(section);
            for (const item of items) {
                const { id, questionNumber, content_override, page_break_after } = item;
                const entry = document.createElement('div');
                if (breakBeforeNext) entry.classList.add('paper-print-new-page');
                breakBeforeNext = withQuestions && page_break_after === true;
                entry.dataset.paperAnswerNumber = String(questionNumber);
                entry.innerHTML = `<h3>第 ${questionNumber} 题</h3><div class="paper-print-answer-content"></div>`;
                section.append(entry);
                const content = entry.lastElementChild;
                const question = questionsMap[id];
                if (withQuestions) {
                    const stem = document.createElement('div');
                    stem.className = 'paper-print-answer-content paper-print-stem';
                    const label = document.createElement('h3');
                    label.textContent = '答案与解析';
                    entry.insertBefore(stem, content);
                    entry.insertBefore(label, content);
                    const source = {
                        ...question, figure_align: getQuestionFigAlign(question),
                        ...(content_override == null ? {} : {content: content_override, image_paths: []})
                    };
                    window.renderReadOnlyQuestionStem(stem, source);
                    // The read-only renderer uses screen caps. Mark only the
                    // detached tail for the paper sizing pass after decode.
                    const {tail} = window.ImageLayoutTools.split(source.content);
                    const paths = window.MathBankImageAssets.spans(tail).map(span =>
                        window.MathBankSafe.safeImageUrl(span.path));
                    if (paths.length) {
                        const pictures = [...stem.querySelectorAll('.mb-inline-image img')].slice(-paths.length);
                        pictures.forEach((image, index) => {
                            if (image.getAttribute('src') !== paths[index]) return;
                            image.dataset.figureImageCount = String(paths.length);
                            image.dataset.figureSize = getQuestionFigSize(question);
                            image.dataset.figureAlign = paths.length > 1 ? 'center' : source.figure_align;
                        });
                    }
                    renderPaperSubquestionNumbers(stem);
                }
                window.renderReadOnlyQuestionAnswer(content, question);
                renderPaperSubquestionNumbers(content);
                if (!content.textContent.trim() && !content.querySelector('img')) {
                    content.textContent = '暂无答案与解析。';
                }
            }
        }
        return true;
    }

    function collectPaperPrintPages(sheet, output, notify) {
        const pages = Array.from(sheet.querySelectorAll('.paper-preview-page > .a4-paper-sheet'));
        if (!pages.length) return false;
        const expanded = pages.findIndex(page => page.dataset.paperPageExpanded === 'true');
        if (expanded !== -1) {
            notify(`第 ${expanded + 1} 页有超出 A4 高度的题目。可用「LaTeX PDF」重新分页。`);
            return false;
        }
        const widePage = pages.findIndex(page => Array.from(
            page.querySelectorAll('.paper-stem-paragraph, .katex-display, .choices-math-scroll, .overflow-x-auto')
        ).some(block => block.clientWidth > 0 && block.scrollWidth > block.clientWidth + 1));
        if (widePage !== -1) {
            notify(`第 ${widePage + 1} 页有内容超出正文宽度，请先调整公式或表格宽度。`);
            return false;
        }
        pages.forEach(page => {
            const wrapper = document.createElement('div');
            wrapper.className = 'paper-print-page';
            wrapper.appendChild(page.cloneNode(true));
            output.appendChild(wrapper);
        });
        return true;
    }

    window.printPaperLayout = async function (mode = 'paper') {
        const store = window.PaperStore;
        if (!store.cart.length || store.activeWorkspace !== 'paper' || paperViewMode !== 'edit') return;
        const printingAnswers = mode === 'answers';
        const action = 'print';
        const label = printingAnswers ? '打印答案' : '准备卷面 PDF';
        if (!beginPaperAction(action, label)) return;
        const cartSignature = getPaperCartSignature();
        const notify = (message, level = 'warning') => window.showToast?.(message, level);
        const output = document.createElement('main');
        output.id = 'paperPrintOutput';
        output.hidden = true;
        const pageStyle = document.createElement('style');
        let originalTitle;
        let printRequested = false;
        const cleanup = () => {
            window.removeEventListener('afterprint', cleanup);
            if (originalTitle !== undefined) {
                document.documentElement.classList.remove('printing-paper');
                document.title = originalTitle;
            }
            output.remove();
            pageStyle.remove();
            finishPaperAction(action);
        };
        const waitForLayout = () => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
        try {
            if (!await ensurePaperCartReady(label, cartSignature) || store.activeWorkspace !== 'paper') return;
            const sheet = document.getElementById('a4PaperPreviewSheet');
            if (!sheet) return;
            const title = store.meta.title?.trim() || '试卷';
            if (printingAnswers) {
                output.className = 'paper-answer-print';
                document.body.append(output);
                if (!renderPaperAnswerPrint(output, title)) return;
                await waitForLayout();
            }
            const images = Array.from((printingAnswers ? output : sheet).querySelectorAll('img'));
            images.forEach(image => { image.loading = 'eager'; });
            await Promise.all(images.map(image => image.decode().catch(() => {})));
            await document.fonts?.ready;
            if (!printingAnswers && sheet.isConnected && store.activeWorkspace === 'paper') {
                if (images.length) {
                    initializeAutoFigureSizing(sheet);
                    window.adaptChoicesGridLayout?.(sheet);
                }
                window.scheduleActiveA4Repagination?.();
                await waitForLayout();
            }
            if (store.activeWorkspace !== 'paper' || !isPaperCartSnapshotCurrent(cartSignature, label) || !sheet.isConnected) return;
            const brokenImage = images.find(image => !image.naturalWidth);
            if (brokenImage) {
                const number = brokenImage.closest('[data-paper-answer-number]')?.dataset.paperAnswerNumber;
                const part = brokenImage.closest('.paper-print-stem') ? '题干' : '解析';
                notify(number ? `第 ${number} 题的${part}配图无法加载，请核对后再打印。`
                    : '卷面有配图无法加载，请核对配图后再打印。', 'error');
                return;
            }
            const currentTitle = store.meta.title?.trim() || '试卷';
            if (printingAnswers) {
                if (currentTitle !== title) {
                    notify('试卷标题已变化，请重新打印答案。');
                    return;
                }
                output.querySelectorAll('.paper-print-stem img[data-figure-size]').forEach(sizePaperImage);
                // Size each solution diagram in place after decoding. Keep the
                // stem layout, per-image presets and cell/option constraints.
                output.querySelectorAll(
                    '.paper-print-answer-content:not(.paper-print-stem) img.mb-inline-image-size-auto, '
                    + '.paper-print-answer-content > img'
                ).forEach(image => {
                    if (!image.closest('table, .choices-grid')) sizeSingleAutoFigure(image);
                });
                if (images.length) window.adaptChoicesGridLayout?.(output);
                const pageHeight = A4_PAGE.height - 2 * A4_PAGE.margin - 1;
                const oversized = Array.from(output.querySelectorAll('.paper-print-answer-content')).find(content =>
                    content.scrollWidth > content.clientWidth + 1
                    || Array.from(content.querySelectorAll('.katex-display, tr')).some(block => block.offsetHeight > pageHeight));
                if (oversized) {
                    const number = oversized.parentElement.dataset.paperAnswerNumber;
                    const part = oversized.classList.contains('paper-print-stem') ? '题干' : '解析';
                    notify(`第 ${number} 题的${part}有公式或表格超出 A4 正文范围，请调整后再打印。`);
                    return;
                }
            } else if (!collectPaperPrintPages(sheet, output, notify)) return;

            pageStyle.media = 'print';
            // WebKit and print drivers can ignore the margins of a named page.
            pageStyle.textContent = `@page { size: A4; margin: ${printingAnswers ? '1in' : '0'}; }`;
            originalTitle = document.title;
            window.addEventListener('afterprint', cleanup, { once: true });
            if (!output.isConnected) document.body.appendChild(output);
            document.head.appendChild(pageStyle);
            document.documentElement.classList.add('printing-paper');
            document.title = printingAnswers ? `${title} - 答案与解析` : currentTitle;
            window.print();
            printRequested = true;
        } catch (error) {
            notify(`${printingAnswers ? '答案' : '卷面 PDF'}准备失败，请重试。`, 'error');
        } finally {
            if (!printRequested) cleanup();
        }
    };

    // The separate XeLaTeX mode compiles its own layout.

    function openPaperPdfPreview(target) {
        const dialog = document.getElementById('paperPdfDialog');
        if (!dialog) return null;
        const status = document.getElementById('paperPdfStatus');
        const diagnostic = document.getElementById('paperPdfDiagnostic');
        const frame = document.getElementById('paperPdfFrame');
        const openLink = document.getElementById('paperPdfOpen');
        const download = document.getElementById('paperPdfDownload');
        let url;
        const reset = () => {
            frame.hidden = openLink.hidden = download.hidden = diagnostic.hidden = true;
            frame.removeAttribute('src');
            openLink.removeAttribute('href');
            download.removeAttribute('href');
            diagnostic.replaceChildren();
            if (url) URL.revokeObjectURL(url);
        };
        if (dialog.onclose) dialog.onclose();
        const onClose = () => {
            if (!dialog.open) reset();
        };
        dialog.onclose = onClose;
        const showingAnswers = target === 'answers';
        const heading = showingAnswers ? '答案与解析 PDF' : '成品 PDF';
        document.getElementById('paperPdfDialogTitle').textContent = heading;
        frame.title = showingAnswers ? heading : '成品试卷 PDF';
        dialog.querySelector('[data-paper-dialog-close]').onclick = () => dialog.close();
        status.textContent = `正在核验题目并编译${heading}…`;
        dialog.showModal();
        return {
            dialog,
            showPdf(blob, title) {
                if (dialog.onclose !== onClose) return;
                url = URL.createObjectURL(blob);
                frame.src = openLink.href = download.href = url;
                const suffix = showingAnswers ? '_参考答案与解析.pdf' : '.pdf';
                download.download = (title || '试卷').replace(/[\\/:*?"<>|]/g, '_') + suffix;
                frame.hidden = openLink.hidden = download.hidden = false;
                status.textContent = '预览与下载使用同一份 PDF。';
            },
            showError(message, report) {
                if (dialog.onclose !== onClose) return;
                status.textContent = message;
                if (report) {
                    diagnostic.innerHTML = paperDiagnosticBody(report);
                    diagnostic.hidden = false;
                }
            }
        };
    }

    // Export PDF, Word, TeX, and Save Handlers
    window.exportPaperPdf = async function (target = 'paper') {
        const cart = window.PaperStore.cart;
        if (cart.length === 0) {
            if (window.showToast) window.showToast('卷面为空，无法导出 PDF', 'warning');
            return;
        }

        const targetName = target === 'sheet' ? '答题卡' : (target === 'answers' ? '答案与解析' : '试卷');
        const iconEmoji = (target === 'sheet') ? '📝' : '📄';
        const actionKey = `pdf:${target}`;
        if (!beginPaperAction(actionKey, `导出${targetName} PDF`)) return;
        const expectedCartSignature = getPaperCartSignature();

        let preview;
        let tab;
        try {
            preview = target === 'sheet' ? null : openPaperPdfPreview(target);
            if (!preview) {
                tab = window.open('', '_blank');
                setPdfTabLoadingState(tab, `${iconEmoji} ${targetName} PDF 编译中`, iconEmoji, `正在为您在线静默编译 ${targetName} 高清 PDF...`);
            }
            if (!await ensurePaperCartReady(`导出${targetName} PDF`, expectedCartSignature)) {
                if (preview?.dialog.open) preview.showError('卷面题目尚未完整加载，请返回编辑并重新加载。');
                if (tab && !tab.closed) {
                    setPdfTabErrorState(tab, `${targetName} PDF 暂不可导出`, null, '已选题目尚未完整加载，请返回工作台重新加载。');
                }
                return;
            }
            if (preview && !preview.dialog.open) return;
            if (!preview && window.showToast) {
                window.showToast(`正在静默编译 ${targetName} PDF...`, 'info');
            }

            const payload = buildPaperExportPayload(target);
            const result = target === 'paper' && paperLivePreview.result;
            let res;
            if (result && currentPaperPreviewDraft()?.key === result.key) {
                res = await fetch(`/api/paper/preview/${result.id}/pdf`);
            }
            if (!res?.ok) {
                res = await fetch('/api/paper/export/pdf', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify(payload)
                });
            }

            if (res.ok && res.headers.get('content-type')?.includes('application/pdf')) {
                document.getElementById('paperCompileErrorPanel')?.remove();
                const blob = await res.blob();
                if (preview) {
                    if (preview.dialog.open) preview.showPdf(blob, payload.title);
                    return;
                }
                const url = URL.createObjectURL(blob);
                if (tab && !tab.closed) {
                    tab.location.href = url;
                }
                if (window.showToast) window.showToast(`${targetName} PDF 编译成功！已在新窗口打开`, 'success');
            } else {
                let errLog = `${targetName} PDF 编译失败`;
                let errData = {};
                try {
                    errData = await res.json();
                    errLog = errData.message || errLog;
                } catch (e) {}
                if (preview) {
                    if (preview.dialog.open) preview.showError(errLog, errData.diagnostic);
                    return;
                }
                if (tab && !tab.closed) {
                    setPdfTabErrorState(tab, `${targetName} PDF 编译失败`, errData.diagnostic, errLog);
                } else {
                    showPaperExportDiagnostic(errData.diagnostic, errLog);
                }
                if (window.showToast) window.showToast(errLog, 'error');
            }
        } catch (e) {
            if (tab && !tab.closed) tab.close();
            if (preview?.dialog.open) preview.showError('PDF 请求编译异常，请返回编辑后重试。');
            if (!preview && window.showToast) window.showToast('PDF 请求编译异常', 'error');
        } finally {
            finishPaperAction(actionKey);
        }
    };

    function setPdfTabLoadingState(tab, title, iconEmoji, text) {
        if (!tab) return;
        try {
            const safeTitle = escapeHtml(title);
            const safeIcon = escapeHtml(iconEmoji);
            const safeText = escapeHtml(text);
            tab.document.write(`
                <!DOCTYPE html>
                <html>
                <head>
                    <meta charset="utf-8">
                    <title>${safeTitle}</title>
                    <style>
                        body {
                            margin: 0;
                            padding: 0;
                            background-color: #0f172a;
                            color: #f8fafc;
                            font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
                            display: flex;
                            min-height: 100vh;
                            align-items: center;
                            justify-content: center;
                        }
                        .card {
                            background: #1e293b;
                            border: 1px solid #334155;
                            border-radius: 16px;
                            padding: 32px 40px;
                            text-align: center;
                            box-shadow: 0 20px 25px -5px rgba(0,0,0,0.5);
                            max-width: 360px;
                        }
                        .icon-box {
                            width: 56px;
                            height: 56px;
                            border-radius: 14px;
                            background: rgba(99, 102, 241, 0.15);
                            display: flex;
                            align-items: center;
                            justify-content: center;
                            font-size: 28px;
                            margin: 0 auto 16px auto;
                        }
                        h2 { margin: 0 0 8px 0; font-size: 18px; font-weight: 700; color: #ffffff; }
                        p { margin: 0 0 20px 0; font-size: 13px; color: #94a3b8; line-height: 1.5; }
                        .status {
                            display: inline-flex;
                            align-items: center;
                            justify-content: center;
                            gap: 8px;
                            color: #818cf8;
                            font-size: 13px;
                            font-weight: 600;
                        }
                        @keyframes spin { 100% { transform: rotate(360deg); } }
                        .spinner {
                            width: 14px;
                            height: 14px;
                            border: 2px solid rgba(99, 102, 241, 0.3);
                            border-top-color: #818cf8;
                            border-radius: 50%;
                            animation: spin 0.8s linear infinite;
                        }
                    </style>
                </head>
                <body>
                    <div class="card">
                        <div class="icon-box">${safeIcon}</div>
                        <h2>${safeTitle}</h2>
                        <p>${safeText}</p>
                        <div class="status">
                            <div class="spinner"></div>
                            <span>LaTeX 引擎静默编译中...</span>
                        </div>
                    </div>
                </body>
                </html>
            `);
            tab.document.close();
        } catch(e) {}
    }

    function paperDiagnosticEvidenceHtml(report) {
        const excerptLabel = report.excerpt_location_confidence === 'compiler_context'
            ? '从这道题的公式开始检查'
            : report.source_candidate_count > 1 ? '相关片段（还有其他相同字符或命令，请逐处核对）'
            : '请核对这一处';
        const example = report.repair_example;
        const excerpt = example && example.before && example.after
            ? `<section class="section mt-4"><h2>修改示例，请先核对原题</h2><p>找到这一段</p><pre class="overflow-auto whitespace-pre-wrap break-all">${escapeHtml(example.before)}</pre><p>核对后可改为</p><pre class="overflow-auto whitespace-pre-wrap break-all">${escapeHtml(example.after)}</pre><p>${escapeHtml(example.note || '')}</p></section>`
            : report.error_excerpt
                ? `<section class="section mt-4"><h2>${excerptLabel}</h2><pre class="overflow-auto whitespace-pre-wrap break-all">${escapeHtml(report.error_excerpt)}</pre><p>请在题目编辑框中核对；这是导出时的片段，原题尚未修改。</p></section>` : '';
        const locationNote = report.location_note ? `<p>${escapeHtml(report.location_note)}</p>` : '';
        const ai = report.ai_suggestion;
        const suggestion = ai && report.ai_used
            ? `<details class="mt-4"><summary>AI 补充建议（未验证）</summary><p>${escapeHtml(ai.explanation || '')}</p><ol>${(ai.checks || []).map(item => `<li>${escapeHtml(item)}</li>`).join('')}</ol><p>建议依据的原文：</p>${(ai.evidence || []).map(item => `<pre class="overflow-auto whitespace-pre-wrap break-all">${escapeHtml(item.quote || '')}</pre>`).join('')}<p>${escapeHtml(report.ai_note || '')}</p></details>`
            : report.ai_note ? `<p class="mt-3">${escapeHtml(report.ai_note)}</p>` : '';
        return excerpt + locationNote + suggestion;
    }

    function paperDiagnosticBody(report) {
        return `<p>${escapeHtml(report.location || '位置待核对')}</p><p>${escapeHtml(report.cause || '')}</p><h4 class="font-semibold mt-3">先这样检查</h4><ol class="list-decimal pl-5">${(report.fixes || []).map(item => `<li>${escapeHtml(item)}</li>`).join('')}</ol>${paperDiagnosticEvidenceHtml(report)}<details><summary>查看局部源码和编译信息（反馈时可复制）</summary><pre class="overflow-auto whitespace-pre-wrap break-all">${escapeHtml(report.source_context || '')}\n${escapeHtml(report.technical_error || '')}</pre></details>`;
    }

    function showPaperExportDiagnostic(report, message) {
        const actions = document.querySelector('#a4PaperPreviewSheet .paper-preview-actions');
        if (!actions || !report) return;
        let panel = document.getElementById('paperCompileErrorPanel');
        if (!panel) {
            panel = document.createElement('section');
            panel.id = 'paperCompileErrorPanel';
            panel.style.gridColumn = '1 / -1';
            panel.style.width = '100%';
            panel.className = 'mt-3 rounded-xl border border-rose-200 bg-white p-4 text-sm text-slate-700 dark:bg-slate-900 dark:text-slate-200';
            panel.setAttribute('role', 'alert');
            actions.appendChild(panel);
        }
        panel.innerHTML = `<h3 class="font-semibold">${escapeHtml(message || report.summary)}</h3>${paperDiagnosticBody(report)}`;
    }

    function setPdfTabErrorState(tab, title, diagnostic, fallbackMessage) {
        if (!tab) return;
        const report = diagnostic || {};
        const fixes = Array.isArray(report.fixes) && report.fixes.length
            ? report.fixes
            : ['返回题目编辑页，核对报错位置附近的公式或排版命令。'];
        const fixesHtml = fixes.map(item => `<li>${escapeHtml(item)}</li>`).join('');
        const sourceHtml = report.source_context
            ? `<details><summary>查看出错位置附近的 LaTeX 源码</summary><pre>${escapeHtml(report.source_context)}</pre></details>`
            : '';
        const technicalHtml = report.technical_error
            ? `<details><summary>查看编译器技术信息</summary><pre>${escapeHtml(report.technical_error)}</pre></details>`
            : '';
        try {
            tab.document.open();
            tab.document.write(`
                <!DOCTYPE html>
                <html lang="zh-CN">
                <head>
                    <meta charset="utf-8">
                    <title>${escapeHtml(title)}</title>
                    <style>
                        * { box-sizing: border-box; }
                        body { margin: 0; padding: 36px 20px; background: #f8fafc; color: #1e293b; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", sans-serif; }
                        .card { max-width: 760px; margin: 0 auto; background: white; border: 1px solid #e2e8f0; border-radius: 18px; padding: 28px; box-shadow: 0 18px 45px rgba(15,23,42,.08); }
                        .head { display: flex; gap: 14px; align-items: flex-start; }
                        .icon { width: 46px; height: 46px; flex: 0 0 46px; border-radius: 13px; background: #fff1f2; color: #e11d48; display: grid; place-items: center; font-size: 23px; }
                        h1 { margin: 0 0 6px; font-size: 20px; }
                        .badge { display: inline-block; margin-top: 4px; padding: 3px 8px; border-radius: 999px; background: #f1f5f9; color: #64748b; font-size: 12px; }
                        .section { margin-top: 22px; padding-top: 18px; border-top: 1px solid #e2e8f0; }
                        h2 { margin: 0 0 8px; font-size: 14px; color: #475569; }
                        p, li { font-size: 14px; line-height: 1.75; overflow-wrap: anywhere; }
                        p { margin: 0; }
                        ol { margin: 6px 0 0; padding-left: 22px; }
                        code { background: #f1f5f9; border-radius: 5px; padding: 2px 5px; }
                        details { margin-top: 14px; border: 1px solid #e2e8f0; border-radius: 10px; padding: 10px 12px; }
                        summary { cursor: pointer; color: #475569; font-size: 13px; font-weight: 600; }
                        pre { margin: 10px 0; padding: 12px; border-radius: 8px; overflow: auto; background: #0f172a; color: #e2e8f0; font-size: 13px; line-height: 1.65; white-space: pre-wrap; overflow-wrap: anywhere; }
                        button { margin-top: 22px; min-height: 44px; border: 0; border-radius: 9px; padding: 10px 16px; background: #334155; color: white; cursor: pointer; }
                        @media (max-width: 480px) { body { padding: 16px 10px; } .card { padding: 18px; } h1 { font-size: 18px; overflow-wrap: anywhere; } }
                    </style>
                </head>
                <body>
                    <main class="card">
                        <div class="head">
                            <div class="icon">!</div>
                            <div>
                                <h1>${escapeHtml(report.summary || fallbackMessage || title)}</h1>
                                <p>${escapeHtml(report.location || '试卷公式或模板附近')}</p>
                                <span class="badge">本地诊断结果${report.ai_used ? ' · 附 AI 建议' : ''}</span>
                            </div>
                        </div>
                        <section class="section"><h2>为什么会这样</h2><p>${escapeHtml(report.cause || fallbackMessage || 'LaTeX 编译没有完成。')}</p></section>
                        <section class="section"><h2>先这样检查</h2><ol>${fixesHtml}</ol></section>
                        ${paperDiagnosticEvidenceHtml(report)}
                        ${sourceHtml}
                        ${technicalHtml}
                        <button onclick="window.close()">关闭此页并返回修改</button>
                    </main>
                </body>
                </html>
            `);
            tab.document.close();
        } catch (e) {}
    }

    function setPandocModalVisible(visible) {
        const modal = document.getElementById('pandocInstallModal');
        if (!modal) return;
        const surface = modal.querySelector('[data-modal-surface]');
        if (visible) {
            modal.classList.remove('hidden');
            modal.classList.add('flex');
            window.MathBankModal.open(modal, {
                returnFocus: () => document.querySelector('button[onclick="exportPaperWord()"]')
            });
            requestAnimationFrame(() => {
                if (modal.getAttribute('aria-hidden') === 'true') return;
                modal.classList.remove('opacity-0');
                if (surface) surface.classList.remove('scale-95');
            });
        } else {
            modal.classList.add('opacity-0');
            if (surface) surface.classList.add('scale-95');
            window.MathBankModal.close(modal);
            setTimeout(() => {
                if (modal.getAttribute('aria-hidden') !== 'true') return;
                modal.classList.add('hidden');
                modal.classList.remove('flex');
            }, 200);
        }
    }

    function resetPandocInstallModal() {
        const progress = document.getElementById('pandocInstallProgress');
        const error = document.getElementById('pandocInstallError');
        const install = document.getElementById('pandocInstallBtn');
        const compatibility = document.getElementById('pandocCompatibilityBtn');
        const cancel = document.getElementById('pandocCancelBtn');
        if (progress) progress.classList.add('hidden');
        if (error) {
            error.classList.add('hidden');
            error.textContent = '';
        }
        if (install) {
            install.disabled = false;
            install.innerHTML = '<i class="fa-solid fa-download mr-1.5" aria-hidden="true"></i>安装并继续导出';
        }
        if (compatibility) compatibility.disabled = false;
        if (cancel) {
            cancel.disabled = false;
            cancel.textContent = '取消';
        }
    }

    function pandocBytes(bytes) {
        if (bytes >= 1000000) return `${(bytes / 1000000).toFixed(1)} MB`;
        if (bytes >= 1000) return `${Math.round(bytes / 1000)} KB`;
        return `${bytes} B`;
    }

    function configurePandocSource(state) {
        const select = document.getElementById('pandocSource');
        if (!select) return;
        const supported = state.status !== 'unsupported';
        document.getElementById('pandocSourceGroup').classList.toggle('hidden', !supported);
        document.getElementById('pandocInstallBtn').disabled = !supported;
        select.disabled = !supported;
        const custom = select.querySelector('option[value="custom"]');
        custom.hidden = custom.disabled = !state.custom_mirror;
        select.value = state.selected_source || 'auto';
        document.getElementById('pandocDownloadSize').textContent = state.download_size
            ? `安装包约 ${pandocBytes(state.download_size)}` : '';
        const hints = {
            auto: '优先使用本地安装包，缺少时依次尝试 GitHub、SourceForge 和 GH-Proxy。所有来源均校验文件。',
            official: '仅从 Pandoc 官方 GitHub 下载。连接较慢时可改选第三方加速。',
            ghproxy: '通过 gh-proxy.com 下载官方安装包，下载后校验大小和 SHA-256。',
            custom: '仅使用本机配置的 HTTPS 镜像。安装前仍会校验文件。',
            offline: `请把 ${state.filename || '当前系统对应的 Pandoc ZIP'} 放入题库目录下的「离线安装包」文件夹，无需解压。此选项不会联网。`
        };
        select.onchange = () => {
            document.getElementById('pandocSourceHint').textContent = hints[select.value] || hints.auto;
        };
        select.onchange();
    }

    async function stopPandocDownload(taskId, button) {
        button.disabled = true;
        button.textContent = '正在停止…';
        try {
            const response = await fetch(`/api/runtime/pandoc/install/${encodeURIComponent(taskId)}/stop`, { method: 'POST' });
            if (!response.ok) throw new Error('暂时无法停止下载，请查看当前进度。');
            // The original poller owns the next decision and resumes this export.
        } catch (error) {
            if (window.showToast) window.showToast(error.message || '未能停止下载。', 'warning');
        }
    }

    function updatePandocInstallProgress(state) {
        const progress = document.getElementById('pandocInstallProgress');
        const text = document.getElementById('pandocInstallProgressText');
        const value = document.getElementById('pandocInstallProgressValue');
        const bar = document.getElementById('pandocInstallProgressBar');
        const install = document.getElementById('pandocInstallBtn');
        const compatibility = document.getElementById('pandocCompatibilityBtn');
        const cancel = document.getElementById('pandocCancelBtn');
        const percent = Math.max(0, Math.min(100, parseInt(state.progress || '0', 10)));
        const select = document.getElementById('pandocSource');
        if (select) {
            if (state.selected_source && state.selected_source !== select.value) configurePandocSource(state);
            select.disabled = true;
        }
        const error = document.getElementById('pandocInstallError');
        if (error) error.classList.add('hidden');
        const transfer = document.getElementById('pandocTransfer');
        if (transfer) {
            const downloading = state.status === 'downloading' && state.download_size > 0;
            transfer.classList.toggle('hidden', !downloading);
            transfer.classList.toggle('flex', downloading);
            if (downloading) {
                document.getElementById('pandocDownloaded').textContent =
                    `已下载 ${pandocBytes(state.downloaded_bytes || 0)} / ${pandocBytes(state.download_size)}`;
                document.getElementById('pandocSpeed').textContent = state.bytes_per_second == null
                    ? (state.downloaded_bytes ? '正在测速…' : '正在连接…') : `${pandocBytes(state.bytes_per_second)}/s`;
            }
        }
        if (progress) progress.classList.remove('hidden');
        if (text) text.textContent = state.message || '正在准备 Word 可编辑公式组件…';
        if (value) value.textContent = `总进度 ${percent}%`;
        if (bar) bar.style.width = `${percent}%`;
        document.getElementById('pandocProgressTrack')?.setAttribute('aria-valuenow', String(percent));
        if (install) {
            install.disabled = true;
            install.innerHTML = '<i class="fa-solid fa-spinner fa-spin mr-1.5" aria-hidden="true"></i>正在安装…';
        }
        if (compatibility) compatibility.disabled = true;
        if (cancel) {
            const canStop = state.status === 'downloading' && state.task_id && !state.stop_requested;
            cancel.disabled = !canStop;
            cancel.textContent = state.stop_requested ? '正在停止…' : canStop ? '停止并换源' : '取消';
            cancel.onclick = canStop ? () => stopPandocDownload(state.task_id, cancel) : null;
        }
    }

    function showPandocInstallError(message, reconnect = false) {
        const error = document.getElementById('pandocInstallError');
        const install = document.getElementById('pandocInstallBtn');
        const compatibility = document.getElementById('pandocCompatibilityBtn');
        const cancel = document.getElementById('pandocCancelBtn');
        const select = document.getElementById('pandocSource');
        if (select) select.disabled = reconnect;
        document.getElementById('pandocInstallProgress')?.classList.add('hidden');
        if (error) {
            error.textContent = message || 'Word 可编辑公式组件安装失败，可重试或选择本次兼容导出。';
            error.classList.remove('hidden');
        }
        if (install) {
            install.disabled = false;
            install.innerHTML = '<i class="fa-solid fa-rotate-right mr-1.5" aria-hidden="true"></i>'
                + (reconnect ? '重新连接原任务' : '重新安装');
        }
        if (compatibility) compatibility.disabled = false;
        if (cancel) {
            cancel.disabled = false;
            cancel.textContent = '取消';
        }
        if (select && !reconnect) select.focus();
    }

    function waitForPandocDecision(state) {
        resetPandocInstallModal();
        configurePandocSource(state);
        if (state.status === 'stopped') {
            document.getElementById('pandocSource')?.focus();
            if (window.showToast) window.showToast('已停止下载，可重新选择下载源。', 'info');
        } else {
            setPandocModalVisible(true);
        }
        return new Promise(resolve => {
            const install = document.getElementById('pandocInstallBtn');
            const compatibility = document.getElementById('pandocCompatibilityBtn');
            const cancel = document.getElementById('pandocCancelBtn');
            const finish = decision => {
                if (install) install.onclick = null;
                if (compatibility) compatibility.onclick = null;
                if (cancel) cancel.onclick = null;
                if (decision !== 'install') setPandocModalVisible(false);
                resolve(decision);
            };
            if (install) install.onclick = () => finish('install');
            if (compatibility) compatibility.onclick = () => finish('compatibility');
            if (cancel) cancel.onclick = () => finish('cancel');
        });
    }

    async function pollPandocInstall(taskId) {
        const deadline = Date.now() + MathBankTimeouts.PANDOC_INSTALL_MS;
        while (Date.now() < deadline) {
            const controller = new AbortController();
            const timeout = setTimeout(() => controller.abort(), Math.min(MathBankTimeouts.QUERY_MS, deadline - Date.now()));
            try {
                const response = await fetch(`/api/runtime/pandoc/install/${encodeURIComponent(taskId)}`, {signal: controller.signal});
                if (!response.ok) {
                    const error = new Error(response.status === 404 ? 'Pandoc 安装任务已失效。' : '暂时无法查询 Pandoc 安装进度。');
                    error.pandocTaskTerminal = response.status === 404;
                    throw error;
                }
                const data = await response.json();
                const state = data.pandoc || {};
                updatePandocInstallProgress(state);
                if (['stopped', 'completed', 'ready'].includes(state.status)) return state;
                if (state.status === 'error') {
                    const error = new Error(state.error || state.message || 'Pandoc 安装失败。');
                    error.pandocTaskTerminal = true;
                    throw error;
                }
            } catch (error) {
                if (error.name === 'AbortError') throw new Error('查询 Pandoc 安装进度超时，可重新连接原任务。');
                throw error;
            } finally {
                clearTimeout(timeout);
            }
            await new Promise(resolve => setTimeout(resolve, 750));
        }
        throw new Error('Pandoc 安装等待超时，可重新连接原任务查看进度。');
    }

    async function installPandocAndContinue(existingTaskId = null) {
        let retainedTaskId = existingTaskId;
        while (true) {
            try {
                let state;
                if (retainedTaskId) {
                    state = { task_id: retainedTaskId };
                } else {
                    const source = document.getElementById('pandocSource')?.value || 'auto';
                    updatePandocInstallProgress({ progress: 0, message: '正在准备安装…' });
                    const response = source === 'auto'
                        ? await fetch('/api/runtime/pandoc/install', { method: 'POST' })
                        : await fetch(`/api/runtime/pandoc/install?source=${encodeURIComponent(source)}`, { method: 'POST' });
                    const data = await response.json();
                    if (!response.ok || data.status !== 'success') {
                        throw new Error(data.message || 'Pandoc 安装任务创建失败。');
                    }
                    state = data.pandoc || {};
                }
                if (state.status !== 'ready') {
                    if (!state.task_id) throw new Error('Pandoc 安装任务缺少标识。');
                    retainedTaskId = state.task_id;
                    const result = await pollPandocInstall(state.task_id);
                    if (result.status === 'stopped') {
                        retainedTaskId = null;
                        const decision = await waitForPandocDecision(result);
                        if (decision !== 'install') return decision === 'compatibility';
                        continue;
                    }
                }
                setPandocModalVisible(false);
                if (window.showToast) window.showToast('Word 可编辑公式组件已安装，正在继续导出…', 'success');
                return true;
            } catch (error) {
                if (error?.pandocTaskTerminal) retainedTaskId = null;
                showPandocInstallError(error && error.message ? error.message : 'Pandoc 安装失败。', Boolean(retainedTaskId));
                const decision = await new Promise(resolve => {
                    const install = document.getElementById('pandocInstallBtn');
                    const compatibility = document.getElementById('pandocCompatibilityBtn');
                    const cancel = document.getElementById('pandocCancelBtn');
                    if (install) install.onclick = () => resolve('retry');
                    if (compatibility) compatibility.onclick = () => resolve('compatibility');
                    if (cancel) cancel.onclick = () => resolve('cancel');
                });
                if (decision === 'retry') continue;
                setPandocModalVisible(false);
                return decision === 'compatibility';
            }
        }
    }

    async function ensurePandocForWordExport() {
        let state;
        try {
            const response = await fetch('/api/runtime/pandoc/status');
            if (!response.ok) throw new Error('无法检查 Pandoc 状态。');
            const data = await response.json();
            state = data.pandoc || {};
            if (state.available || state.status === 'ready') return true;
            if (['queued', 'downloading', 'verifying'].includes(state.status) && state.task_id) {
                resetPandocInstallModal();
                configurePandocSource(state);
                setPandocModalVisible(true);
                updatePandocInstallProgress(state);
                return await installPandocAndContinue(state.task_id);
            }
            if (state.status === 'unsupported') {
                if (window.showToast) window.showToast('当前系统暂不支持自动安装 Pandoc，可使用兼容模式导出', 'warning');
            }
        } catch (error) {
            if (window.showToast) window.showToast(error.message || '无法检查 Word 公式组件', 'error');
            return false;
        }

        const decision = await waitForPandocDecision(state);
        if (decision === 'cancel') return false;
        if (decision === 'compatibility') return true;
        return installPandocAndContinue();
    }

    async function generateAndDownloadWord(payload) {
        try {
            const isExam19 = payload.paper_type === 'exam_19';
            if (window.showToast) {
                window.showToast(isExam19 ? '正在生成 Word 试卷及解析压缩包（正文+解析，不含答题卡）...' : '正在生成 Word 试卷及参考答案压缩包...', 'info');
            }
            const res = await fetch('/api/paper/export/word', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(payload)
            });
            if (!res.ok) {
                let message = 'Word 导出失败';
                try {
                    const data = await res.json();
                    message = data.message || message;
                } catch (e) {}
                if (window.showToast) window.showToast(message, 'error');
                return;
            }

            const blob = await res.blob();
            const rawTitle = (payload.title || '试卷').trim();
            const safeTitle = rawTitle.replace(/[/\\?%*:|"<>]/g, '_') || '试卷';
            const filename = `${safeTitle}_Word打包.zip`;
            const nativeCount = parseInt(res.headers.get('X-Word-Native-Formulas') || '0', 10);
            const fallbackCount = parseInt(res.headers.get('X-Word-Fallback-Formulas') || '0', 10);
            const failedCount = parseInt(res.headers.get('X-Word-Failed-Formulas') || '0', 10);

            if (typeof window.showSaveFilePicker === 'function') {
                try {
                    const handle = await window.showSaveFilePicker({
                        suggestedName: filename,
                        types: [{
                            description: 'Zip Archive',
                            accept: { 'application/zip': ['.zip'] }
                        }]
                    });
                    const writable = await handle.createWritable();
                    await writable.write(blob);
                    await writable.close();
                } catch (err) {
                    if (err && err.name === 'AbortError') return;
                    const url = URL.createObjectURL(blob);
                    const anchor = document.createElement('a');
                    anchor.href = url;
                    anchor.download = filename;
                    anchor.click();
                    URL.revokeObjectURL(url);
                }
            } else {
                const url = URL.createObjectURL(blob);
                const anchor = document.createElement('a');
                anchor.href = url;
                anchor.download = filename;
                anchor.click();
                URL.revokeObjectURL(url);
            }

            if (window.showToast) {
                const answerLabel = payload.answer_mode === 'answers_only' ? '单独答案' : '题目＋答案';
                const baseTip = `Word 已导出学生卷和教师卷（${answerLabel}）`;
                if (failedCount > 0) {
                    window.showToast(`Word 已导出。两份文档共 ${failedCount} 处公式未能转换，请查看红字「公式待核对」。`, 'warning');
                } else if (fallbackCount > 0) {
                    window.showToast(`${baseTip}，${nativeCount} 处原生公式，${fallbackCount} 处图片保真公式`, 'warning');
                } else if (nativeCount > 0) {
                    window.showToast(`${baseTip}，${nativeCount} 处公式均可直接编辑`, 'success');
                } else {
                    window.showToast(baseTip, 'success');
                }
            }
        } catch (e) {
            if (window.showToast) window.showToast('Word 生成请求异常', 'error');
        }
    }

    window.exportPaperWord = async function () {
        const cart = window.PaperStore.cart;
        if (cart.length === 0) {
            if (window.showToast) window.showToast('卷面为空，无法导出 Word 试卷', 'warning');
            return;
        }
        const actionKey = 'word';
        if (!beginPaperAction(actionKey, '导出 Word 试卷')) return;
        const expectedCartSignature = getPaperCartSignature();
        try {
            if (!await ensurePaperCartReady('导出 Word 试卷', expectedCartSignature)) return;
            if (!await ensurePandocForWordExport()) return;
            if (!isPaperCartSnapshotCurrent(expectedCartSignature, '导出 Word 试卷')) return;
            const payload = buildPaperExportPayload();
            await generateAndDownloadWord(payload);
        } finally {
            finishPaperAction(actionKey);
        }
    };

    window.exportPaperBundle = async function () {
        const cart = window.PaperStore.cart;
        if (cart.length === 0) {
            if (window.showToast) window.showToast('卷面为空，无法打包导出 LaTeX 资源包', 'warning');
            return;
        }
        const actionKey = 'bundle';
        if (!beginPaperAction(actionKey, '打包导出 LaTeX 资源')) return;
        const expectedCartSignature = getPaperCartSignature();

        try {
            if (!await ensurePaperCartReady('打包导出 LaTeX 资源', expectedCartSignature)) return;
            if (window.showToast) window.showToast('正在打包 LaTeX 源码并编译全套 PDF 归档...', 'info');

            const payload = buildPaperExportPayload();

            const res = await fetch('/api/paper/export/bundle', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(payload)
            });

            if (res.ok) {
                document.getElementById('paperCompileErrorPanel')?.remove();
                const blob = await res.blob();
                const rawTitle = (window.PaperStore.meta.title || '试卷').trim();
                const safeTitle = rawTitle.replace(/[/\\?%*:|"<>]/g, '_') || '试卷';
                const filename = `${safeTitle}_LaTeX打包.zip`;

                if (typeof window.showSaveFilePicker === 'function') {
                    try {
                        const handle = await window.showSaveFilePicker({
                            suggestedName: filename,
                            types: [{
                                description: 'Zip Archive',
                                accept: { 'application/zip': ['.zip'] }
                            }]
                        });
                        const writable = await handle.createWritable();
                        await writable.write(blob);
                        await writable.close();
                        if (window.showToast) window.showToast(`LaTeX 打包归档已保存至指定目录`, 'success');
                        return;
                    } catch (err) {
                        if (err && err.name === 'AbortError') return;
                    }
                }

                const url = URL.createObjectURL(blob);
                const a = document.createElement('a');
                a.href = url;
                a.download = filename;
                a.click();
                URL.revokeObjectURL(url);
                if (window.showToast) window.showToast(`LaTeX 打包《${filename}》导出成功！`, 'success');
            } else {
                const errData = await res.json();
                showPaperExportDiagnostic(errData.diagnostic, errData.message);
                if (window.showToast) window.showToast(errData.message || '导出失败', 'error');
            }
        } catch (e) {
            if (window.showToast) window.showToast('LaTeX 打包请求异常', 'error');
        } finally {
            finishPaperAction(actionKey);
        }
    };

    window.savePaperToDb = async function () {
        const cart = window.PaperStore.cart;
        if (cart.length === 0) {
            if (window.showToast) window.showToast('卷面为空，无法保存试卷', 'warning');
            return;
        }
        const actionKey = 'save';
        if (!beginPaperAction(actionKey, '保存试卷')) return;
        const expectedCartSignature = getPaperCartSignature();

        try {
            if (!await ensurePaperCartReady('保存试卷', expectedCartSignature)) return;
            const payload = {
                title: window.PaperStore.meta.title,
                subtitle: window.PaperStore.meta.subtitle,
                paper_type: window.PaperStore.meta.paper_type,
                section_order: normalizeSectionOrder(window.PaperStore.meta.section_order),
                answer_mode: normalizePaperAnswerMode(window.PaperStore.meta.answer_mode),
                show_notice: window.PaperStore.meta.show_notice !== false,
                show_secret: window.PaperStore.meta.show_secret !== false,
                solution_space_default: window.PaperStore.meta.solution_space_default,
                questions: cart
            };

            const res = await fetch('/api/paper/save', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(payload)
            });

            const data = await res.json();
            if (data.status === 'success') {
                if (window.showToast) window.showToast('试卷已保存到数据库，题目引用次数已自动更新！', 'success');
            } else {
                if (window.showToast) window.showToast(data.message || '保存失败', 'error');
            }
        } catch (e) {
            if (window.showToast) window.showToast('保存试卷请求异常', 'error');
        } finally {
            finishPaperAction(actionKey);
        }
    };

    // ----------------- Saved Papers Archive Library -----------------
    let savedPaperRecords = [];
    let savedPaperLoadSequence = 0;
    let savedPaperLessonRequest = null;
    window.presentSavedPaper = async function (paperId, button) {
        savedPaperLessonRequest?.abort();
        const controller = savedPaperLessonRequest = new AbortController();
        button.disabled = true;
        try {
            const response = await fetch(`/api/papers/${paperId}`, {signal: controller.signal});
            const result = await response.json();
            if (controller.signal.aborted || !button.isConnected || window.PaperStore.activeWorkspace !== 'records') return;
            if (!response.ok || result.status !== 'success' || !result.data) throw new Error();
            const paper = result.data;
            button.disabled = false;
            presentPaper(paper.questions || [], paper, item => item.question, 'records', button);
        } catch (error) {
            if (!controller.signal.aborted && button.isConnected && window.PaperStore.activeWorkspace === 'records') {
                window.showToast?.('读取试卷失败，请重试。', 'error');
            }
        } finally {
            if (controller === savedPaperLessonRequest) savedPaperLessonRequest = null;
            button.disabled = false;
        }
    };

    window.filterSavedPapers = function () {
        const container = document.getElementById('savedPapersListContainer');
        const countEl = document.getElementById('savedPaperTotalCount');
        if (!container) return;
            const term = (document.getElementById('savedPaperSearch')?.value || '').trim().toLocaleLowerCase();
            const type = document.getElementById('savedPaperType')?.value || '';
            const sort = document.getElementById('savedPaperSort')?.value || 'newest';
            const papers = savedPaperRecords.filter(paper => (!type || paper.paper_type === type) &&
                `${paper.title || ''} ${paper.subtitle || ''}`.toLocaleLowerCase().includes(term)).sort((a, b) =>
                sort === 'title' ? String(a.title || '').localeCompare(String(b.title || ''), 'zh-CN') :
                (sort === 'oldest' ? 1 : -1) * (String(a.created_at || '').localeCompare(String(b.created_at || '')) || Number(a.id) - Number(b.id)));
            const result = document.getElementById('savedPaperResultCount');
            if (result) result.textContent = `显示 ${papers.length} / ${savedPaperRecords.length} 份`;
            if (countEl) countEl.textContent = String(savedPaperRecords.length);
            if (papers.length === 0) {
                container.innerHTML = `
                    <div class="records-empty-state ui-state ui-state-empty">
                        <span class="ui-state-icon" aria-hidden="true"><i class="fa-solid fa-box-open"></i></span>
                        <strong class="ui-state-title">${savedPaperRecords.length ? '没有匹配的试卷' : '暂无保存的试卷'}</strong>
                        <span class="ui-state-description">${savedPaperRecords.length ? '请调整标题、类型或清空搜索条件。' : '在智能组卷中保存试卷后，会显示在这里。'}</span>
                    </div>
                `;
                return;
            }

            const paperTypeMap = {
                exam_19: '19题高考卷',
                exam: '常规试卷',
                quiz: '日常小练',
                handout: '讲义/教案'
            };
            container.innerHTML = `<div class="records-paper-grid">${papers.map((paper) => {
                const paperId = Number.parseInt(paper.id, 10);
                const typeLabel = paperTypeMap[paper.paper_type] || '试卷';
                const dateText = paper.created_at
                    ? new Date(paper.created_at).toLocaleString('zh-CN', {
                        year: 'numeric', month: '2-digit', day: '2-digit',
                        hour: '2-digit', minute: '2-digit'
                    })
                    : '未知时间';
                const score = escapeHtml(String(paper.total_score ?? 0));
                const questionCount = escapeHtml(String(paper.question_count ?? 0));
                const title = escapeHtml(paper.title || '未命名试卷');
                const subtitle = paper.subtitle
                    ? `备注：${escapeHtml(paper.subtitle)}`
                    : '暂无备注';

                return `
                    <article class="saved-paper-card">
                        <div class="saved-paper-card-heading">
                            <span class="saved-paper-type-badge">${escapeHtml(typeLabel)}</span>
                            <h4 title="${title}">${title}</h4>
                        </div>
                        <div class="saved-paper-card-meta">
                            <span><i class="fa-solid fa-calculator" aria-hidden="true"></i> ${score} 分</span>
                            <span><i class="fa-solid fa-list-check" aria-hidden="true"></i> ${questionCount} 题</span>
                            <span><i class="fa-regular fa-clock" aria-hidden="true"></i> ${escapeHtml(dateText)}</span>
                        </div>
                        <p class="saved-paper-card-note">${subtitle}</p>
                        <div class="saved-paper-card-actions">
                            <button type="button" class="saved-paper-lesson-action" onclick="presentSavedPaper(${paperId}, this)" ${Number(paper.question_count) > 0 ? '' : 'disabled'}>
                                <i class="fa-solid fa-chalkboard" aria-hidden="true"></i><span>讲题</span>
                            </button>
                            <button type="button" class="saved-paper-load-action" onclick="loadSavedPaper(${paperId})" title="载入试卷至智能组卷工作区">
                                <i class="fa-solid fa-arrow-right-to-bracket" aria-hidden="true"></i><span>载入试卷</span>
                            </button>
                            <button type="button" class="saved-paper-pdf-action" onclick="quickExportPaperPdf(${paperId})" title="快速编译 PDF">
                                <i class="fa-solid fa-file-pdf" aria-hidden="true"></i><span>导出 PDF</span>
                            </button>
                            <button type="button" class="saved-paper-delete-action" onclick="deleteSavedPaper(${paperId})" aria-label="删除试卷 ${title}" title="删除此保存试卷">
                                <i class="fa-solid fa-trash-can" aria-hidden="true"></i>
                            </button>
                        </div>
                    </article>
                `;
            }).join('')}</div>`;
    };

    async function showPhoneBaskets(sequence) {
        const heading = document.querySelector('#recordsWorkspaceSection .records-filters');
        if (!heading) return;
        heading.querySelectorAll('[data-phone-baskets]').forEach(node => node.remove());
        if (!['localhost', '127.0.0.1', '[::1]'].includes(location.hostname)) return;
        try {
            const response = await fetch('/api/mobile-link/drafts', {method: 'POST'});
            if (!response.ok || sequence !== savedPaperLoadSequence) return;
            const {items} = await response.json();
            if (!Array.isArray(items) || !items.length || sequence !== savedPaperLoadSequence) return;
            const select = document.createElement('select');
            select.dataset.phoneBaskets = '1';
            select.className = 'glass-select';
            select.style.width = 'min(155px, 100%)';
            select.setAttribute('aria-label', '接续手机选题');
            select.add(new Option('接续手机选题', ''));
            items.forEach((item, index) => {
                const saved = new Date(item.saved * 1000).toLocaleString('zh-CN', {hour12: false});
                select.add(new Option(item.title + ' · ' + item.questions.length + ' 题 · ' + saved, String(index)));
            });
            select.addEventListener('change', async () => {
                if (!select.value) return;
                const draft = items[Number(select.value)];
                select.value = '';
                const signature = getPaperCartSignature();
                const existing = new Set(window.PaperStore.cart.map(q => Number(q.id)));
                const incoming = draft.questions.filter(q => !existing.has(q.id));
                if (!incoming.length) return window.showToast('已选题目都在当前卷面中。', 'info');
                if (existing.size + incoming.length > 200) return window.showToast('合并后超过 200 题，请先处理当前卷面。', 'warning');
                const note = existing.size ? '保留原卷面和分值，仅追加新题。' : '同时载入手机上的卷名和模板。';
                if (!confirm('从《' + draft.title + '》载入 ' + incoming.length + ' 题？' + note)) return;
                select.disabled = true;
                try {
                    const res = await fetch('/api/paper/questions?ids=' + incoming.map(x => x.id).join(','));
                    const result = await res.json();
                    if (!res.ok || result.status !== 'success') throw new Error();
                    const known = new Map(result.data.map(q => [q.id, q]));
                    if (incoming.some(x => !known.has(x.id))) throw new Error();
                    if (sequence !== savedPaperLoadSequence || window.PaperStore.activeWorkspace !== 'records'
                            || signature !== getPaperCartSignature()) return;
                    for (const entry of incoming) {
                        window.PaperStore.questionsMap[entry.id] = known.get(entry.id);
                        window.PaperStore.cart.push({id: entry.id, score: entry.score});
                    }
                    if (!existing.size) {
                        Object.assign(window.PaperStore.meta, {
                            title: draft.title, subtitle: draft.subtitle, paper_type: draft.paper_type,
                            section_order: [], show_notice: draft.show_notice, show_secret: draft.show_secret,
                            solution_space_default: draft.paper_type === 'exam_19' ? '0.0' : '7.0'
                        });
                        saveMetaToStorage();
                    }
                    saveCartToStorage();
                    window.PaperStore.streamPagination.selected.page = 1;
                    window.selectWorkspace('paper', '智能组卷');
                    window.showToast('已接续手机选题，尚未保存为正式试卷。', 'success');
                } catch (_) {
                    window.showToast('暂存题目已变化或连接中断，请刷新后重试。', 'warning');
                } finally { select.disabled = false; }
            });
            heading.insertBefore(select, heading.querySelector('label[for="savedPaperSearch"]'));
        } catch (_) { /* The saved-paper list remains independent of phone drafts. */ }
    }

    async function loadAssistantPaperDraft(read, current) {
        const store = window.PaperStore;
        const signature = () => {
            let saved = null;
            try { saved = [localStorage.getItem(STORAGE_KEY_CART), localStorage.getItem(STORAGE_KEY_META)]; }
            catch (_) { /* The current tab may have no persistent storage. */ }
            return JSON.stringify([store.cart, store.meta, saved]);
        };
        const before = signature();
        const draft = await read();
        if (!current()) return;
        if (before !== signature()) throw new Error('当前卷面已变化，请重新载入选题。');
        if (draft.questions.some(q => !Number.isSafeInteger(q.id) || q.id <= 0)) {
            throw new Error('暂存题号无法核对，未改变当前卷面。');
        }
        const existing = new Set(store.cart.map(q => Number(q.id)));
        const incoming = draft.questions.filter(q => !existing.has(q.id));
        if (!incoming.length) return window.showToast('这些题目都已在当前卷面中。', 'info');
        if (existing.size + incoming.length > 200) throw new Error('合并后超过 200 题，请先处理当前卷面。');
        const note = existing.size ? '保留当前卷名、模板和已有题目分值，跳过重复题。'
            : '当前选题篮为空，将使用这份选题的卷名、模板和分值。';
        if (!confirm('从《' + draft.title + '》载入 ' + incoming.length + ' 题？' + note)) return;
        if (!current() || before !== signature()) return;
        if (!existing.size) {
            Object.assign(store.meta, {
                title: draft.title, subtitle: draft.subtitle, paper_type: draft.paper_type,
                section_order: [], show_notice: draft.show_notice, show_secret: draft.show_secret,
                solution_space_default: draft.paper_type === 'exam_19' ? '0.0' : '7.0'
            });
            saveMetaToStorage();
        }
        for (const entry of incoming) {
            const item = {id: entry.id, score: entry.score};
            if (Number.isInteger(entry.solution_space_lines)) item.solution_space_lines = entry.solution_space_lines;
            store.cart.push(item);
        }
        saveCartToStorage();
        store.streamPagination.selected.page = 1;
        store.filters.tab = 'selected';
        window.selectWorkspace('paper', '智能组卷');
        window.showToast('已载入 ' + incoming.length + ' 题，尚未保存为正式试卷。', 'success');
    }

    async function renderSavedPapersWorkspace() {
        const sequence = ++savedPaperLoadSequence;
        void showPhoneBaskets(sequence);
        void window.MathBankAssistantFiles?.refreshPaperDrafts?.(loadAssistantPaperDraft);
        const container = document.getElementById('savedPapersListContainer');
        const countEl = document.getElementById('savedPaperTotalCount');
        if (!container) return;

        container.innerHTML = `
            <div class="records-loading-state ui-state ui-state-loading" role="status" aria-live="polite">
                <span class="ui-state-icon" aria-hidden="true"><i class="fa-solid fa-spinner fa-spin"></i></span>
                <strong class="ui-state-title">正在获取历史试卷</strong>
                <span class="ui-state-description">已保存的试卷记录加载完成后会显示在这里。</span>
            </div>
        `;

        try {
            const res = await fetch('/api/papers');
            const data = await res.json();
            if (data.status !== 'success' || !Array.isArray(data.data)) {
                throw new Error(data.message || '无法读取历史试卷');
            }

            if (sequence !== savedPaperLoadSequence) return;
            savedPaperRecords = data.data;
            window.filterSavedPapers();
        } catch (error) {
            if (sequence !== savedPaperLoadSequence) return;
            console.error(error);
            if (countEl) countEl.textContent = '0';
            container.innerHTML = `
                <div class="records-error-state ui-state ui-state-error" role="alert">
                    <span class="ui-state-icon" aria-hidden="true"><i class="fa-solid fa-circle-exclamation"></i></span>
                    <strong class="ui-state-title">历史试卷加载失败</strong>
                    <span class="ui-state-description">${escapeHtml(error.message || '请稍后重试')}</span>
                </div>
            `;
        }
    }

    window.closeSavedPapersModal = function () {
        const modal = document.getElementById('savedPapersModal');
        if (!modal) {
            if (window.PaperStore.activeWorkspace === 'records' && typeof window.selectWorkspace === 'function') {
                window.selectWorkspace('paper', '智能组卷');
            }
            return;
        }
        window.MathBankModal.close(modal);
        modal.remove();
    };

    window.openSavedPapersModal = async function () {
        const recordsWorkspace = document.getElementById('recordsWorkspaceSection');
        if (recordsWorkspace && typeof window.selectWorkspace === 'function') {
            window.selectWorkspace('records', '试卷记录');
            await renderSavedPapersWorkspace();
            return;
        }

        let modal = document.getElementById('savedPapersModal');
        if (modal) {
            window.MathBankModal.close(modal);
            modal.remove();
        }

        modal = document.createElement('div');
        modal.id = 'savedPapersModal';
        modal.className = 'fixed inset-0 z-50 bg-slate-900/60 backdrop-blur-md flex items-center justify-center p-4 animate-in fade-in duration-200';
        modal.setAttribute('role', 'dialog');
        modal.setAttribute('aria-modal', 'true');
        modal.setAttribute('aria-labelledby', 'savedPapersModalTitle');
        modal.innerHTML = `
            <div class="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-3xl shadow-2xl w-full max-w-3xl max-h-[85vh] flex flex-col overflow-hidden font-sans">
                <!-- Header -->
                <div class="px-6 py-4 border-b border-slate-100 dark:border-slate-800 flex items-center justify-between bg-slate-50/50 dark:bg-slate-800/50">
                    <div class="flex items-center space-x-2.5">
                        <div class="w-9 h-9 rounded-2xl bg-amber-500/10 text-amber-600 dark:text-amber-400 flex items-center justify-center font-bold text-lg">
                            <i class="fa-solid fa-folder-open"></i>
                        </div>
                        <div>
                            <h3 id="savedPapersModalTitle" class="font-bold text-slate-800 dark:text-slate-100 text-base">历史试卷归档库</h3>
                            <p class="text-xs text-slate-400">查看、一键载入还原或删除已保存的历史试卷记录</p>
                        </div>
                    </div>
                    <button type="button" data-modal-close onclick="closeSavedPapersModal()" aria-label="关闭历史试卷归档库" class="w-8 h-8 rounded-full hover:bg-slate-200/60 dark:hover:bg-slate-700 text-slate-400 hover:text-slate-600 dark:hover:text-slate-200 flex items-center justify-center transition-colors">
                        <i class="fa-solid fa-xmark text-sm"></i>
                    </button>
                </div>

                <!-- Body (Scrollable List) -->
                <div class="p-6 overflow-y-auto flex-1 space-y-3" id="savedPapersListContainer">
                    <div class="text-center py-12 text-slate-400 font-sans text-xs">
                        <i class="fa-solid fa-spinner fa-spin text-xl text-brand-500 mb-2 block"></i>
                        正在获取历史试卷列表...
                    </div>
                </div>

                <!-- Footer -->
                <div class="px-6 py-3.5 border-t border-slate-100 dark:border-slate-800 bg-slate-50/50 dark:bg-slate-800/50 flex items-center justify-between text-xs text-slate-400">
                    <span>共保存 <strong id="savedPaperTotalCount" class="text-slate-700 dark:text-slate-200">0</strong> 份历史试卷</span>
                    <button type="button" onclick="closeSavedPapersModal()" class="px-4 py-1.5 rounded-xl bg-slate-200 text-slate-700 hover:bg-slate-300 font-medium transition-colors dark:bg-slate-800 dark:text-slate-200 dark:hover:bg-slate-700">
                        关闭窗口
                    </button>
                </div>
            </div>
        `;
        document.body.appendChild(modal);
        window.MathBankModal.open(modal, { onEscape: window.closeSavedPapersModal });

        try {
            const res = await fetch('/api/papers');
            const data = await res.json();
            const container = document.getElementById('savedPapersListContainer');
            const countEl = document.getElementById('savedPaperTotalCount');

            if (data.status === 'success' && data.data) {
                const papers = data.data;
                if (countEl) countEl.textContent = papers.length;

                if (papers.length === 0) {
                    container.innerHTML = `
                        <div class="text-center py-16">
                            <div class="w-14 h-14 mx-auto rounded-3xl bg-slate-100 dark:bg-slate-800 text-slate-300 dark:text-slate-600 flex items-center justify-center text-2xl mb-3">
                                <i class="fa-solid fa-box-open"></i>
                            </div>
                            <p class="text-sm font-semibold text-slate-500 dark:text-slate-400">暂无保存的历史试卷</p>
                            <p class="text-xs text-slate-400 mt-1">在组卷工作台中挑选题目后点击“保存试卷”即可归档在此处</p>
                        </div>
                    `;
                    return;
                }

                const paperTypeMap = {
                    'exam_19': { label: '19题高考卷', color: 'bg-indigo-50 text-indigo-600 border-indigo-200 dark:bg-indigo-950/40 dark:border-indigo-800 dark:text-indigo-300' },
                    'exam': { label: '常规试卷', color: 'bg-emerald-50 text-emerald-600 border-emerald-200 dark:bg-emerald-950/40 dark:border-emerald-800 dark:text-emerald-300' },
                    'quiz': { label: '日常小练', color: 'bg-amber-50 text-amber-600 border-amber-200 dark:bg-amber-950/40 dark:border-amber-800 dark:text-amber-300' },
                    'handout': { label: '讲义/教案', color: 'bg-rose-50 text-rose-600 border-rose-200 dark:bg-rose-950/40 dark:border-rose-800 dark:text-rose-300' }
                };

                container.innerHTML = papers.map(p => {
                    const typeInfo = paperTypeMap[p.paper_type] || { label: '试卷', color: 'bg-slate-100 text-slate-600' };
                    const dateStr = p.created_at ? new Date(p.created_at).toLocaleString('zh-CN', { year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' }) : '未知时间';

                    return `
                        <div class="bg-slate-50/70 dark:bg-slate-800/40 border border-slate-200/80 dark:border-slate-700/60 rounded-2xl p-4 flex items-center justify-between hover:border-brand-200 dark:hover:border-brand-600 hover:shadow-md transition-all group">
                            <div class="flex-1 min-w-0 pr-4">
                                <div class="flex items-center space-x-2 mb-1">
                                    <span class="inline-flex items-center text-[10px] font-semibold px-2 py-0.5 rounded-full border ${typeInfo.color}">
                                        ${typeInfo.label}
                                    </span>
                                    <h4 class="font-bold text-slate-800 dark:text-slate-100 text-sm truncate group-hover:text-brand-600 transition-colors">${escapeHtml(p.title)}</h4>
                                </div>
                                <div class="flex items-center space-x-4 text-xs text-slate-400">
                                    <span><i class="fa-solid fa-calculator text-[10px] mr-1 text-slate-400"></i>总分: <strong class="text-slate-600 dark:text-slate-300">${p.total_score}分</strong></span>
                                    <span><i class="fa-solid fa-list-check text-[10px] mr-1 text-slate-400"></i>题目数: <strong class="text-slate-600 dark:text-slate-300">${p.question_count}题</strong></span>
                                    <span><i class="fa-regular fa-clock text-[10px] mr-1 text-slate-400"></i>${dateStr}</span>
                                </div>
                                ${p.subtitle ? `<p class="text-xs text-slate-400 mt-1 truncate italic">备注: ${escapeHtml(p.subtitle)}</p>` : ''}
                            </div>
                            <div class="flex items-center space-x-2 shrink-0">
                                <button onclick="loadSavedPaper(${p.id})" class="px-3 py-1.5 rounded-xl bg-brand-500 hover:bg-brand-600 active:scale-95 text-white text-xs font-semibold shadow-sm transition-all flex items-center space-x-1" title="载入试卷至工作台">
                                    <i class="fa-solid fa-arrow-right-to-bracket text-[11px]"></i>
                                    <span>载入试卷</span>
                                </button>
                                <button onclick="quickExportPaperPdf(${p.id})" class="px-3 py-1.5 rounded-xl bg-emerald-600 hover:bg-emerald-700 active:scale-95 text-white text-xs font-semibold shadow-sm transition-all flex items-center space-x-1" title="快速编译 PDF">
                                    <i class="fa-solid fa-file-pdf text-[11px]"></i>
                                    <span>PDF</span>
                                </button>
                                <button onclick="deleteSavedPaper(${p.id})" class="p-1.5 rounded-xl text-slate-400 hover:text-rose-600 hover:bg-rose-50 dark:hover:bg-rose-950/40 transition-colors" title="删除此保存试卷">
                                    <i class="fa-solid fa-trash-can text-xs"></i>
                                </button>
                            </div>
                        </div>
                    `;
                }).join('');
            }
        } catch (e) {
            console.error(e);
            const container = document.getElementById('savedPapersListContainer');
            if (container) {
                container.innerHTML = `<div class="text-center py-12 text-rose-500 text-xs">加载历史试卷失败: ${escapeHtml(e.message)}</div>`;
            }
        }
    };

    window.loadSavedPaper = async function (paperId) {
        try {
            if (window.showToast) window.showToast('正在载入试卷数据...', 'info');

            const res = await fetch(`/api/papers/${paperId}`);
            const data = await res.json();
            if (data.status === 'success' && data.data) {
                const paper = data.data;

                // Update metadata
                window.PaperStore.meta.title = paper.title || '未命名试卷';
                window.PaperStore.meta.subtitle = paper.subtitle || '';
                window.PaperStore.meta.paper_type = paper.paper_type || 'exam';
                window.PaperStore.meta.solution_space_default = paper.solution_space_default
                    ?? (paper.paper_type === 'exam_19' ? '0.0' : '7.0');
                window.PaperStore.meta.section_order = normalizeSectionOrder(paper.section_order);
                // Loading a saved paper must not replace this browser’s answer layout preference.
                window.PaperStore.meta.show_notice = paper.show_notice !== false;
                window.PaperStore.meta.show_secret = paper.show_secret !== false;

                // Rebuild cart & questionsMap
                window.PaperStore.cart = [];
                if (paper.questions && paper.questions.length > 0) {
                    paper.questions.forEach(item => {
                        const qObj = item.question;
                        window.PaperStore.questionsMap[qObj.id] = qObj;
                        window.PaperStore.cart.push({
                            id: qObj.id,
                            score: item.score ?? 5,
                            ...(item.page_break_after === true ? {page_break_after: true} : {}),
                            content_override: item.content_override,
                            solution_space_lines: item.solution_space_lines,
                            solution_space: item.solution_space
                        });
                    });
                }
                window.PaperStore.streamPagination.selected.page = 1;
                window.PaperStore.cartQuestionLoad = {
                    loading: false,
                    error: '',
                    missingIds: [],
                    confirmedMissingIds: [],
                    failedIds: []
                };
                saveCartToStorage();
                saveMetaToStorage();

                // Close through the shared manager so background inert/aria state is restored.
                window.closeSavedPapersModal();

                // Re-render UI
                if (typeof window.renderPaperWorkspace === 'function') {
                    await window.renderPaperWorkspace();
                }
                if (window.showToast) window.showToast(`已成功载入试卷: 《${paper.title}》`, 'success');
            } else {
                if (window.showToast) window.showToast(data.message || '载入试卷失败', 'error');
            }
        } catch (e) {
            console.error('Load paper failed:', e);
            if (window.showToast) window.showToast('载入试卷请求失败', 'error');
        }
    };

    window.deleteSavedPaper = async function (paperId) {
        if (!confirm('确定要删除这份历史试卷记录吗？（不会影响题库中的题目数据）')) return;

        try {
            const res = await fetch(`/api/papers/${paperId}`, { method: 'DELETE' });
            const data = await res.json();
            if (data.status === 'success') {
                if (window.showToast) window.showToast('历史试卷已删除', 'success');
                window.openSavedPapersModal();
            } else {
                if (window.showToast) window.showToast(data.message || '删除失败', 'error');
            }
        } catch (e) {
            console.error('Delete paper failed:', e);
            if (window.showToast) window.showToast('删除试卷请求失败', 'error');
        }
    };

    window.quickExportPaperPdf = async function (paperId) {
        const actionKey = `saved-pdf:${paperId}`;
        if (!beginPaperAction(actionKey, '导出历史试卷 PDF')) return;
        try {
            const res = await fetch(`/api/papers/${paperId}`);
            const data = await res.json();
            if (data.status === 'success' && data.data) {
                const paper = data.data;
                const cartQuestions = (paper.questions || []).map(item => ({
                    id: item.id,
                    score: item.score,
                    content_override: item.content_override,
                    page_break_after: item.page_break_after === true,
                    solution_space_lines: item.solution_space_lines,
                    solution_space: item.solution_space ?? paper.solution_space_default,
                    figure_align: getQuestionFigAlign(item.question),
                    figure_align_custom: Boolean(item.question.figure_align_custom || item.question.custom_figure_align),
                    figure_size: getQuestionFigSize(item.question)
                }));

                const tab = window.open('', '_blank');
                setPdfTabLoadingState(tab, '📄 试卷 PDF 编译中', '📄', `正在在线静默编译《${paper.title}》高清 PDF...`);

                const pdfRes = await fetch('/api/paper/export/pdf', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({
                        title: paper.title,
                        subtitle: paper.subtitle,
                        paper_type: paper.paper_type,
                        section_order: normalizeSectionOrder(paper.section_order),
                        show_notice: paper.show_notice !== false,
                        show_secret: paper.show_secret !== false,
                        target: 'paper',
                        questions: cartQuestions
                    })
                });

                if (pdfRes.ok && pdfRes.headers.get('content-type')?.includes('application/pdf')) {
                    const blob = await pdfRes.blob();
                    const url = URL.createObjectURL(blob);
                    if (tab && !tab.closed) {
                        tab.location.href = url;
                    }
                } else {
                    let errorData = {};
                    try { errorData = await pdfRes.json(); } catch (e) {}
                    if (tab && !tab.closed) {
                        setPdfTabErrorState(tab, '试卷 PDF 编译失败', errorData.diagnostic, errorData.message || '编译 PDF 失败');
                    }
                    if (window.showToast) window.showToast(errorData.message || '编译 PDF 失败', 'error');
                }
            }
        } catch (e) {
            console.error('Quick export PDF failed:', e);
        } finally {
            finishPaperAction(actionKey);
        }
    };

    // Dynamic Helper utilities
    function escapeHtml(str) {
        return window.MathBankSafe.escapeText(str);
    }

    function isWrittenQuestionType(type) {
        return !['single_choice', 'multi_choice', 'fill_in_blank'].includes(type || 'single_choice');
    }

    function normalizeSectionOrder(value) {
        return Array.isArray(value) ? [...new Set(value.filter(type => typeof type === 'string' && type.length > 0))] : [];
    }

    function normalizePaperAnswerMode(value) {
        return value === 'answers_only' ? value : 'with_questions';
    }

    function normalizePaperScore(value, fallback = 5) {
        const score = parseInt(value, 10);
        return Number.isNaN(score) ? fallback : score;
    }

    function getPaperTypeOrder(presentTypes, paperType, sectionOrder = []) {
        const order = ['single_choice', 'multi_choice', 'fill_in_blank', 'detailed_answer'];
        if (paperType === 'exam_19') return order;
        const configured = window.systemMetadata && Array.isArray(window.systemMetadata.question_types)
            ? window.systemMetadata.question_types : [];
        configured.forEach(item => {
            if (item && typeof item.value === 'string' && presentTypes.includes(item.value) && !order.includes(item.value)) {
                order.push(item.value);
            }
        });
        presentTypes.forEach(type => {
            if (!order.includes(type)) order.push(type);
        });
        const preferred = normalizeSectionOrder(sectionOrder);
        return preferred.concat(order.filter(type => !preferred.includes(type)));
    }

    function getQuestionTypeCn(type) {
        if (!type) return '题目';
        if (window.systemMetadata && Array.isArray(window.systemMetadata.question_types)) {
            const found = window.systemMetadata.question_types.find(t => t && t.value === type && typeof t.label === 'string' && t.label.trim());
            if (found) return found.label;
        }
        const map = {
            single_choice: '单选题',
            multi_choice: '多选题',
            fill_in_blank: '填空题',
            detailed_answer: '解答题'
        };
        return Object.prototype.hasOwnProperty.call(map, type) ? map[type] : type;
    }

    function getDifficultyBadge(diff) {
        if (!diff) return '';
        let label = diff;
        let colorClass = '';
        if (window.systemMetadata && Array.isArray(window.systemMetadata.difficulties)) {
            const found = window.systemMetadata.difficulties.find(d => d.value === diff);
            if (found) {
                label = found.label;
                if (found.color) {
                    colorClass = found.color;
                }
            }
        } else {
            const fallbackMap = {
                easy: '普通题',
                easy_error: '易错题',
                medium: '挑战题',
                challenge: '挑战题',
                hard: '强基题',
                qiangji: '强基题'
            };
            label = fallbackMap[diff] || diff;
        }

        if (!colorClass) {
            if (typeof window.getDifficultyColor === 'function') {
                colorClass = window.getDifficultyColor(diff);
            } else if (diff === 'easy' || diff === 'normal') {
                colorClass = 'text-blue-600 bg-blue-50 border border-blue-200/60 dark:bg-blue-900/30 dark:text-blue-300';
            } else if (diff === 'easy_error') {
                colorClass = 'text-green-600 bg-green-50 border border-green-200/60 dark:bg-green-900/30 dark:text-green-300';
            } else if (diff === 'hard' || diff === 'qiangji') {
                colorClass = 'text-purple-600 bg-purple-50 border border-purple-200/60 dark:bg-purple-900/30 dark:text-purple-300';
            } else if (diff === 'challenge') {
                colorClass = 'text-red-600 bg-red-50 border border-red-200/60 dark:bg-red-900/30 dark:text-red-300';
            } else {
                colorClass = 'text-slate-600 bg-slate-100 border border-slate-200/60';
            }
        }

        const cleanLabel = String(label || '').replace(/[\u2700-\u27BF]|[\uE000-\uF8FF]|\uD83C[\uDC00-\uDFFF]|\uD83D[\uDC00-\uDFFF]|[\u2011-\u26FF]|\uD83E[\uDD00-\uDFFF]/g, '').trim();
        colorClass = window.MathBankSafe.safeClassList(colorClass, 'text-slate-600 bg-slate-100 border border-slate-200/60');
        return `<span class="px-2 py-0.5 rounded-lg text-xs font-semibold ${colorClass}">${escapeHtml(cleanLabel)}</span>`;
    }

    const figureLayoutWrites = Object.create(null);
    const figureLayoutMutationRevision = Object.create(null);

    function persistedFigureAlign(q) {
        const value = String(q && q.figure_align || 'right');
        return ['right', 'bottom_left', 'center', 'bottom_right'].includes(value) ? value : 'right';
    }

    function snapshotFigureLayoutsForBankFetch() {
        const revisions = { ...figureLayoutMutationRevision };
        const pending = Object.create(null);
        Object.keys(figureLayoutWrites).forEach(key => {
            const state = figureLayoutWrites[key];
            const q = window.PaperStore.questionsMap[key];
            if (!state || state.pending <= 0 || !q) return;
            pending[key] = {
                figure_align: persistedFigureAlign(q),
                custom_figure_align: q.custom_figure_align,
                figure_align_custom: Boolean(q.figure_align_custom),
                figure_size: getQuestionFigSize(q)
            };
        });
        return { revisions, pending };
    }

    function preserveNewerFigureLayout(question, snapshot) {
        const qid = parseInt(question && question.id, 10);
        if (!qid || !snapshot) return;
        const revisionChanged = (figureLayoutMutationRevision[qid] || 0)
            !== (snapshot.revisions[qid] || 0);
        const pendingLayout = snapshot.pending[qid];
        if (!revisionChanged && !pendingLayout) return;
        const current = window.PaperStore.questionsMap[qid];
        const source = current || pendingLayout;
        if (!source) return;
        question.figure_align = persistedFigureAlign(source);
        question.custom_figure_align = source.custom_figure_align;
        question.figure_align_custom = Boolean(source.figure_align_custom || source.custom_figure_align);
        question.figure_size = getQuestionFigSize(source);
    }

    function getFigureLayoutWriteState(qid, q) {
        if (!figureLayoutWrites[qid]) {
            figureLayoutWrites[qid] = {
                revision: 0,
                pending: 0,
                tail: Promise.resolve(),
                settled: Promise.resolve(),
                confirmed: {
                    figure_align: persistedFigureAlign(q),
                    custom_figure_align: q.custom_figure_align,
                    figure_align_custom: Boolean(q.figure_align_custom),
                    figure_size: getQuestionFigSize(q)
                }
            };
        }
        return figureLayoutWrites[qid];
    }

    window.waitForFigureLayoutWrite = async function(qid) {
        const normalizedId = parseInt(qid, 10);
        if (!normalizedId) return;
        while (true) {
            const state = figureLayoutWrites[normalizedId];
            if (!state || state.pending <= 0) return;
            const observed = state.settled;
            await observed.catch(() => undefined);
            const latest = figureLayoutWrites[normalizedId];
            if (!latest || latest.pending <= 0) return;
        }
    };

    window.hasPendingFigureLayoutWrite = function(qid) {
        const normalizedId = parseInt(qid, 10);
        const state = normalizedId ? figureLayoutWrites[normalizedId] : null;
        return Boolean(state && state.pending > 0);
    };

    window.getFigureLayoutMutationRevision = function(qid) {
        const normalizedId = parseInt(qid, 10);
        return normalizedId ? (figureLayoutMutationRevision[normalizedId] || 0) : 0;
    };

    window.getCurrentQuestionFigureLayout = function(qid) {
        const normalizedId = parseInt(qid, 10);
        const question = normalizedId ? window.PaperStore.questionsMap[normalizedId] : null;
        return question ? {
            figure_align: persistedFigureAlign(question),
            figure_align_custom: Boolean(question.figure_align_custom || question.custom_figure_align),
            figure_size: getQuestionFigSize(question)
        } : null;
    };

    function applyQuestionFigureLayout(question, layout) {
        if (!question || !layout) return;
        question.figure_align = persistedFigureAlign(layout);
        question.custom_figure_align = layout.custom_figure_align;
        question.figure_align_custom = Boolean(layout.figure_align_custom || layout.custom_figure_align);
        question.figure_size = normalizeFigureSize(layout.figure_size);
    }

    function rerenderFigureLayoutPreviews() {
        if (typeof window.renderPart3QuestionStream === 'function') {
            window.renderPart3QuestionStream();
        }
        if (typeof window.renderPaperCanvas === 'function') {
            window.renderPaperCanvas();
        }
    }

    function refreshCurrentEditorFigureLayout(qid) {
        if (!window.EditorState || window.EditorState.questionId !== qid) return;
        if (typeof window.renderIllustrationBadges === 'function') {
            window.renderIllustrationBadges();
        }
        const textarea = document.getElementById('editContent');
        if (textarea) textarea.dispatchEvent(new Event('input'));
    }

    function syncCurrentEditorFigureLayout(qid, layout, commitBaseline = false, expectedCurrent = null) {
        if (!window.EditorState || window.EditorState.questionId !== qid || !window.FigureLayoutState) {
            return;
        }
        const align = persistedFigureAlign(layout);
        const size = normalizeFigureSize(layout && layout.figure_size);
        const customAlign = Boolean(
            layout && (layout.figure_align_custom || layout.custom_figure_align)
        );
        if (commitBaseline && typeof window.commitEditorFigureLayoutBaseline === 'function') {
            window.commitEditorFigureLayoutBaseline(qid, align, size, customAlign);
        }
        if (expectedCurrent && typeof window.FigureLayoutState.snapshot === 'function') {
            const editorLayout = window.FigureLayoutState.snapshot();
            if (editorLayout.figure_align !== persistedFigureAlign(expectedCurrent)
                    || editorLayout.figure_size !== normalizeFigureSize(expectedCurrent.figure_size)
                    || Boolean(editorLayout.figure_align_custom) !== Boolean(
                        expectedCurrent.figure_align_custom || expectedCurrent.custom_figure_align
                    )) {
                return;
            }
        }
        window.FigureLayoutState.setAlign(align);
        window.FigureLayoutState.setSize(size);
        window.FigureLayoutState.setCustomAlign(customAlign);
        refreshCurrentEditorFigureLayout(qid);
    }

    window.setFigureLayout = function (qid, alignVal, sizeVal) {
        qid = parseInt(qid, 10);
        if (!qid) return;
        const q = window.PaperStore.questionsMap[qid];
        if (!q) return;
        if (typeof window.isQuestionSaveInFlight === 'function' && window.isQuestionSaveInFlight()) {
            if (window.showToast) window.showToast('题目正在保存，请稍候再调整插图排版。', 'info');
            return;
        }

        const allowedAlignments = ['right', 'bottom_left', 'center', 'bottom_right'];
        const nextAlign = allowedAlignments.includes(alignVal) ? alignVal : getQuestionFigAlign(q);
        const nextSize = normalizeFigureSize(sizeVal);
        const writeState = getFigureLayoutWriteState(qid, q);
        const requestSequence = writeState.revision + 1;
        writeState.revision = requestSequence;
        writeState.pending += 1;
        figureLayoutMutationRevision[qid] = (figureLayoutMutationRevision[qid] || 0) + 1;
        const requestedLayout = {
            figure_align: nextAlign,
            custom_figure_align: nextAlign,
            figure_align_custom: true,
            figure_size: nextSize
        };

        // Optimistically update both layout dimensions so position and size never
        // drift apart between the bank card and the A4 canvas.
        applyQuestionFigureLayout(q, requestedLayout);
        syncCurrentEditorFigureLayout(qid, requestedLayout);

        const existingPopover = document.getElementById('figureAlignPopoverMenu');
        if (existingPopover) existingPopover.remove();
        rerenderFigureLayoutPreviews();

        const formData = new FormData();
        formData.append('figure_align', nextAlign);
        formData.append('figure_size', nextSize);

        const requestPromise = writeState.tail.catch(() => undefined).then(() => fetch(
            `/api/questions/${qid}/figure_layout`,
            { method: 'POST', body: formData }
        )).then(async res => {
            const data = await res.json().catch(() => ({}));
            if (!res.ok || data.status !== 'success') {
                throw new Error(data.detail || data.message || `HTTP ${res.status}`);
            }
            return data;
        });
        writeState.tail = requestPromise;

        writeState.settled = requestPromise.then(data => {
            writeState.confirmed = {
                figure_align: allowedAlignments.includes(data.figure_align) ? data.figure_align : nextAlign,
                custom_figure_align: allowedAlignments.includes(data.figure_align) ? data.figure_align : nextAlign,
                figure_align_custom: data.figure_align_custom !== false,
                figure_size: normalizeFigureSize(data.figure_size || nextSize)
            };
            const editorReconciled = typeof window.reconcileEditorFigureLayout === 'function'
                && window.reconcileEditorFigureLayout(
                    qid,
                    writeState.confirmed,
                    requestedLayout,
                    true
                );
            if (!editorReconciled && typeof window.commitEditorFigureLayoutBaseline === 'function'
                    && window.EditorState && window.EditorState.questionId === qid) {
                window.commitEditorFigureLayoutBaseline(
                    qid,
                    writeState.confirmed.figure_align,
                    writeState.confirmed.figure_size,
                    writeState.confirmed.figure_align_custom
                );
            }
            if (writeState.revision !== requestSequence) return;
            const currentQuestion = window.PaperStore.questionsMap[qid];
            applyQuestionFigureLayout(currentQuestion, writeState.confirmed);
            if (editorReconciled) refreshCurrentEditorFigureLayout(qid);
            else syncCurrentEditorFigureLayout(qid, writeState.confirmed, true, requestedLayout);
            rerenderFigureLayoutPreviews();
            const alignLabels = {
                'right': '题干右侧',
                'bottom_left': '下方居左',
                'center': '下方居中',
                'bottom_right': '下方居右'
            };
            const seqNum = currentQuestion && currentQuestion.seq_num !== undefined
                ? currentQuestion.seq_num
                : qid;
            if (window.showToast) {
                window.showToast(`已调整题目 #${seqNum} 插图：${alignLabels[writeState.confirmed.figure_align]} · ${FIGURE_SIZE_LABELS[writeState.confirmed.figure_size]}`, 'success');
            }
        })
        .catch(err => {
            if (writeState.revision !== requestSequence) return;
            const currentQuestion = window.PaperStore.questionsMap[qid];
            applyQuestionFigureLayout(currentQuestion, writeState.confirmed);
            const editorReconciled = typeof window.reconcileEditorFigureLayout === 'function'
                && window.reconcileEditorFigureLayout(
                    qid,
                    writeState.confirmed,
                    requestedLayout,
                    false
                );
            if (editorReconciled) refreshCurrentEditorFigureLayout(qid);
            else syncCurrentEditorFigureLayout(qid, writeState.confirmed, false, requestedLayout);
            rerenderFigureLayoutPreviews();
            console.error('Update figure layout failed:', err);
            if (window.showToast) window.showToast(`插图排版保存失败：${err.message}`, 'error');
        })
        .finally(() => {
            writeState.pending = Math.max(0, writeState.pending - 1);
            if (writeState.pending === 0 && writeState.revision === requestSequence) {
                delete figureLayoutWrites[qid];
            }
            if (typeof window.prunePaperQuestionCache === 'function') window.prunePaperQuestionCache();
        });
    };

    window.setFigureAlign = function (qid, alignVal) {
        const q = window.PaperStore.questionsMap[parseInt(qid, 10)] || {};
        const currentSize = getQuestionFigSize(q);
        const nextSize = alignVal === 'right' && ['medium', 'large'].includes(currentSize)
            ? 'small'
            : currentSize;
        window.setFigureLayout(qid, alignVal, nextSize);
    };

    window.setFigureSize = function (qid, sizeVal) {
        const q = window.PaperStore.questionsMap[parseInt(qid, 10)] || {};
        const currentAlign = getQuestionFigAlign(q);
        const nextAlign = currentAlign === 'right' && ['medium', 'large'].includes(sizeVal)
            ? 'bottom_right'
            : currentAlign;
        window.setFigureLayout(qid, nextAlign, sizeVal);
    };

    window.showFigureAlignPopover = function (event, qid) {
        event.preventDefault();
        event.stopPropagation();

        qid = parseInt(qid, 10);
        const q = window.PaperStore.questionsMap[qid] || {};
        const currentAlign = getQuestionFigAlign(q);
        const currentSize = getQuestionFigSize(q);

        // Remove existing popover
        const existingPopover = document.getElementById('figureAlignPopoverMenu');
        if (existingPopover) existingPopover.remove();

        const popover = document.createElement('div');
        popover.id = 'figureAlignPopoverMenu';
        popover.setAttribute('role', 'dialog');
        popover.setAttribute('aria-label', '调整插图排版');
        popover.className = 'fixed z-50 w-56 bg-white/95 backdrop-blur-md rounded-2xl border border-slate-200 shadow-xl p-2 font-sans text-xs flex flex-col space-y-1 animate-in fade-in zoom-in-95 duration-150 dark:bg-slate-800 dark:border-slate-700 text-slate-800 dark:text-slate-100';

        // Position popover near mouse cursor
        let left = event.clientX + 5;
        let top = event.clientY + 5;

        // Keep inside viewport bounds
        if (left + 220 > window.innerWidth) left = window.innerWidth - 230;
        if (top + 265 > window.innerHeight) top = window.innerHeight - 275;

        popover.style.left = `${left}px`;
        popover.style.top = `${top}px`;

        popover.innerHTML = `
            <div class="px-2 py-1 text-[11px] font-bold text-slate-400 border-b border-slate-100 dark:border-slate-700 flex items-center justify-between">
                <span><i class="fa-solid fa-sliders text-brand-500 mr-1"></i> 调整插图排版</span>
                <button onclick="document.getElementById('figureAlignPopoverMenu').remove()" aria-label="关闭插图排版" class="text-slate-400 hover:text-slate-600 dark:hover:text-slate-200"><i class="fa-solid fa-xmark"></i></button>
            </div>
            <button onclick="window.setFigureAlign(${qid}, 'right')" aria-label="插图位置：题干右侧" aria-pressed="${currentAlign === 'right' ? 'true' : 'false'}" class="w-full text-left px-3 py-1.5 rounded-xl hover:bg-brand-50 hover:text-brand-600 transition-colors flex items-center justify-between ${currentAlign === 'right' ? 'bg-brand-50 font-bold text-brand-600' : ''}">
                <span><i class="fa-solid fa-align-right text-xs mr-2 text-brand-500"></i> 题干右侧 (默认)</span>
                ${currentAlign === 'right' ? '<i class="fa-solid fa-check text-xs"></i>' : ''}
            </button>
            <button onclick="window.setFigureAlign(${qid}, 'bottom_left')" aria-label="插图位置：题干下方居左" aria-pressed="${currentAlign === 'bottom_left' ? 'true' : 'false'}" class="w-full text-left px-3 py-1.5 rounded-xl hover:bg-brand-50 hover:text-brand-600 transition-colors flex items-center justify-between ${currentAlign === 'bottom_left' ? 'bg-brand-50 font-bold text-brand-600' : ''}">
                <span><i class="fa-solid fa-align-left text-xs mr-2 text-brand-500"></i> 题干下方居左</span>
                ${currentAlign === 'bottom_left' ? '<i class="fa-solid fa-check text-xs"></i>' : ''}
            </button>
            <button onclick="window.setFigureAlign(${qid}, 'center')" aria-label="插图位置：题干下方居中" aria-pressed="${currentAlign === 'center' ? 'true' : 'false'}" class="w-full text-left px-3 py-1.5 rounded-xl hover:bg-brand-50 hover:text-brand-600 transition-colors flex items-center justify-between ${currentAlign === 'center' ? 'bg-brand-50 font-bold text-brand-600' : ''}">
                <span><i class="fa-solid fa-align-center text-xs mr-2 text-brand-500"></i> 题干下方居中</span>
                ${currentAlign === 'center' ? '<i class="fa-solid fa-check text-xs"></i>' : ''}
            </button>
            <button onclick="window.setFigureAlign(${qid}, 'bottom_right')" aria-label="插图位置：题干下方居右" aria-pressed="${currentAlign === 'bottom_right' ? 'true' : 'false'}" class="w-full text-left px-3 py-1.5 rounded-xl hover:bg-brand-50 hover:text-brand-600 transition-colors flex items-center justify-between ${currentAlign === 'bottom_right' ? 'bg-brand-50 font-bold text-brand-600' : ''}">
                <span><i class="fa-solid fa-align-right text-xs mr-2 text-brand-500"></i> 题干下方居右</span>
                ${currentAlign === 'bottom_right' ? '<i class="fa-solid fa-check text-xs"></i>' : ''}
            </button>
            <div class="mt-1 border-t border-slate-100 px-1 pt-2 dark:border-slate-700">
                <div class="mb-1 flex items-center justify-between px-1 text-[10px] text-slate-400">
                    <span>尺寸</span>
                    <span>${currentAlign === 'right' ? '中/大图自动改为下方居右' : '下方布局生效'}</span>
                </div>
                <div class="flex items-center gap-1">
                    ${FIGURE_SIZE_VALUES.map(size => `
                        <button type="button" onclick="window.setFigureSize(${qid}, '${size}')"
                            class="min-w-0 flex-1 rounded-md border px-1.5 py-1 text-center text-[10px] transition-colors ${currentSize === size ? 'border-brand-200 bg-brand-50 font-bold text-brand-700' : 'border-slate-200 bg-white text-slate-500 hover:border-brand-200 hover:text-brand-600 dark:border-slate-600 dark:bg-slate-800 dark:text-slate-300'}"
                            title="${currentAlign === 'right' && ['medium', 'large'].includes(size) ? '为避免挤压题干，将自动改为下方居右' : `插图尺寸：${FIGURE_SIZE_LABELS[size]}`}"
                            aria-label="插图尺寸：${FIGURE_SIZE_LABELS[size]}" aria-pressed="${currentSize === size ? 'true' : 'false'}">${FIGURE_SIZE_LABELS[size]}</button>
                    `).join('')}
                </div>
            </div>
        `;

        document.body.appendChild(popover);

        // Click outside listener
        const closeHandler = function (e) {
            if (!popover.contains(e.target)) {
                popover.remove();
                document.removeEventListener('click', closeHandler);
            }
        };
        setTimeout(() => {
            document.addEventListener('click', closeHandler);
        }, 50);
    };

    function handleFigureAlignImageEvent(event) {
        const image = event.target && event.target.closest
            ? event.target.closest('img[data-figure-align-qid]')
            : null;
        if (!image) return;
        const qid = parseInt(image.dataset.figureAlignQid, 10);
        if (!qid) return;
        event.preventDefault();
        event.stopPropagation();
        window.showFigureAlignPopover(event, qid);
    }

    document.addEventListener('click', handleFigureAlignImageEvent);
    document.addEventListener('contextmenu', handleFigureAlignImageEvent);

    function splitChoiceContentForPaperPreview(raw) {
        const source = String(raw || '');
        const beginMarker = '\\begin{choices}';
        const endMarker = '\\end{choices}';
        const beginIndex = source.indexOf(beginMarker);
        if (beginIndex < 0) {
            return { stemRaw: source, choicesRaw: '' };
        }

        const endIndex = source.indexOf(endMarker, beginIndex + beginMarker.length);
        if (endIndex < 0) {
            return { stemRaw: source, choicesRaw: '' };
        }

        const choicesEnd = endIndex + endMarker.length;
        return {
            stemRaw: `${source.slice(0, beginIndex)}\n${source.slice(choicesEnd)}`.trim(),
            choicesRaw: source.slice(beginIndex, choicesEnd).trim()
        };
    }

    function shouldPreserveInlinePaperImages(raw) {
        const source = String(raw || '');
        const imagePattern = /!\[.*?\]\(([^)]+)\)/g;
        const matches = [...source.matchAll(imagePattern)];
        if (matches.length === 0) return false;

        // A trailing image (or a trailing cluster of images) is the legacy
        // detachable figure layout controlled by figure_align.  As soon as
        // authored content continues after the first image, the image is an
        // inline document anchor.  This includes images inside tabular cells,
        // between sub-questions, and before captions or explanatory text.
        const firstImageIndex = matches[0].index || 0;
        const trailingContent = source.slice(firstImageIndex)
            .replace(imagePattern, '')
            .trim();
        return trailingContent.length > 0;
    }

    const FIGURE_SIZE_VALUES = ['auto', 'small', 'medium', 'large'];
    const FIGURE_SIZE_LABELS = {
        auto: '自动',
        small: '小',
        medium: '中',
        large: '大'
    };

    function normalizeFigureSize(value) {
        return FIGURE_SIZE_VALUES.includes(value) ? value : 'auto';
    }

    function getQuestionFigSize(q) {
        return normalizeFigureSize(q && q.figure_size);
    }

    function getFigureDimensions(figSize, figAlign, imageCount) {
        const count = Math.max(1, parseInt(imageCount, 10) || 1);
        if (figAlign === 'right') {
            return count > 1
                ? { maxWidth: 125, maxHeight: 115 }
                : { maxWidth: 155, maxHeight: 135 };
        }

        const size = normalizeFigureSize(figSize);
        const sharedDimensions = window.ImageLayoutTools && typeof window.ImageLayoutTools.sizeDimensions === 'function'
            ? window.ImageLayoutTools.sizeDimensions('detached', size) : null;
        if (sharedDimensions) return sharedDimensions;
        if (size === 'medium') return { maxWidth: 320, maxHeight: 240 };
        if (size === 'large') return { maxWidth: 420, maxHeight: 300 };
        if (size === 'auto' && count > 1) return { maxWidth: 150, maxHeight: 140 };
        return { maxWidth: 200, maxHeight: 170 };
    }

    function getDetachedFigureMetrics(raw, figAlign, figSize) {
        const fullSource = String(raw || '');
        const source = window.ImageLayoutTools ? window.ImageLayoutTools.split(fullSource).tail : fullSource;
        if (shouldPreserveInlinePaperImages(source)) {
            return {
                count: 0,
                effectiveAlign: figAlign || 'right',
                maxWidth: 0,
                maxHeight: 0,
                blockHeight: 0
            };
        }

        const sources = [];
        const imagePattern = /!\[.*?\]\(([^)]+)\)/g;
        let match;
        while ((match = imagePattern.exec(source)) !== null) {
            const value = String(match[1] || '').trim();
            if (value && !sources.includes(value)) sources.push(value);
        }
        const count = sources.length;
        const effectiveAlign = count > 1 && figAlign === 'right'
            ? 'center'
            : (figAlign || 'right');
        if (count === 0) {
            return { count, effectiveAlign, maxWidth: 0, maxHeight: 0, blockHeight: 0 };
        }

        let dimensions = getFigureDimensions(figSize, effectiveAlign, count);
        if (normalizeFigureSize(figSize) === 'auto' && count === 1 && effectiveAlign !== 'right') {
            // Natural dimensions are not available until the image loads. Reserve
            // the wide-image ceiling up front so pagination and solution space
            // cannot clip a late auto expansion from 200px to 420px.
            dimensions = { maxWidth: 420, maxHeight: 300 };
        }
        if (effectiveAlign === 'right') {
            return {
                count,
                effectiveAlign,
                ...dimensions,
                blockHeight: Math.max(0, dimensions.maxHeight - 70)
            };
        }

        // Reserve against the fixed A4 body, including both page borders.
        // This conservative upper bound is only the provisional figure/space
        // budget; final pagination still measures the loaded DOM at that width.
        const bodyWidth = A4_PAGE.width - 2 * A4_PAGE.margin - 2;
        const columns = Math.max(1, Math.floor(bodyWidth / (dimensions.maxWidth + 8)));
        const rows = Math.ceil(count / columns);
        return {
            count,
            effectiveAlign,
            ...dimensions,
            blockHeight: rows * dimensions.maxHeight + Math.max(0, rows - 1) * 8 + 30
        };
    }

    function figureImageStyle(dimensions) {
        return `max-width: min(100%, ${dimensions.maxWidth}px); max-height: ${dimensions.maxHeight}px; width: auto; height: auto;`;
    }

    function getPaperFigureDimensions(size, count = 1) {
        const pxPerCm = window.ImageLayoutTools?.pxPerCm || 96 / 2.54;
        const limits = window.ImageLayoutTools?.sizeDimensions?.('detached', size);
        return limits || {maxWidth: (count > 1 ? 3.8 : 5) * pxPerCm, maxHeight: 6 * pxPerCm};
    }

    function sizePaperImage(image) {
        if (!(image.naturalWidth > 0 && image.naturalHeight > 0)) return;
        const {figureAlign, figureSize, figureImageCount} = image.dataset;
        if (figureAlign === 'right') return;
        const ratio = image.naturalWidth / image.naturalHeight;
        const limits = getPaperFigureDimensions(figureSize, Number(figureImageCount));
        if (figureSize === 'auto' && figureImageCount === '1' && ratio >= 1.6) {
            limits.maxWidth = 420;
        }
        // Uploaded rasters have no physical density. XeLaTeX places each
        // pixel at one PDF point, then applies both physical caps.
        const width = Math.min(image.naturalWidth * 96 / 72, limits.maxWidth, limits.maxHeight * ratio);
        image.style.width = `${width}px`;
        image.style.maxWidth = '100%';
        image.style.maxHeight = `${limits.maxHeight}px`;
        image.style.height = 'auto';
    }

    function applyAutoFigureImageSize(image) {
        if (!image || image.dataset.figureSize !== 'auto') return;
        if (image.dataset.figureAlign === 'right' || image.dataset.figureImageCount !== '1') return;
        sizeSingleAutoFigure(image);
    }

    function sizeSingleAutoFigure(image) {
        if (!(image.naturalWidth > 0) || !(image.naturalHeight > 0)) return;

        const isWide = image.naturalWidth / image.naturalHeight >= 1.6;
        const dimensions = isWide
            ? { maxWidth: 420, maxHeight: 300 }
            : { maxWidth: 200, maxHeight: 170 };
        image.style.maxWidth = `min(100%, ${dimensions.maxWidth}px)`;
        image.style.maxHeight = `${dimensions.maxHeight}px`;
        image.dataset.figureAutoResolved = isWide ? 'wide' : 'standard';
    }

    function initializeAutoFigureSizing(scope) {
        if (!scope || !scope.querySelectorAll) return;
        if (scope.id === 'a4PaperPreviewSheet' || scope.classList?.contains('paper-page-block')) {
            scope.querySelectorAll('.paper-figure-image').forEach(image => {
                if (image.complete) sizePaperImage(image);
                else image.addEventListener('load', () => sizePaperImage(image), {once: true});
            });
            return;
        }
        scope.querySelectorAll('img[data-figure-size="auto"]').forEach(image => {
            if (image.complete) {
                applyAutoFigureImageSize(image);
                return;
            }
            if (image.dataset.figureAutoListening === 'true') return;
            image.dataset.figureAutoListening = 'true';
            image.addEventListener('load', () => applyAutoFigureImageSize(image), { once: true });
        });
    }

    function paperContentReferenceContext(source, qid) {
        if (!window.PaperStore || !window.PaperStore.questionsMap) return null;
        const question = window.PaperStore.questionsMap[qid];
        const original = String(question && question.content || '');
        // Image extraction, choice cleanup and split options can change offsets.
        // Only a proved prefix keeps every original character at its position.
        if (!source || !original.startsWith(source) || !window.QuestionReferenceTools) return null;
        const checked = window.QuestionReferenceTools.prepare(original, {
            field: 'content', source: original,
            references: Array.isArray(question.question_references) ? question.question_references : []
        });
        const chars = Array.from(source);
        const references = checked.entries.filter(entry => entry.reference.end <= chars.length)
            .flatMap(entry => entry.members.map(member => ({
                ...member.reference,
                suffix: chars.slice(member.reference.end,
                    member.reference.end + Array.from(member.reference.suffix || '').length).join('')
            })));
        const signature = JSON.stringify((question.question_references || []).filter(item => item.field === 'content'));
        return {
            field: 'content', source, originalSource: original, sourceQuestionId: qid, references,
            isCurrent: () => String(window.PaperStore.questionsMap[qid]?.content || '') === original
                && !window.PaperStore.answerLoadingIds.has(qid)
                && JSON.stringify((window.PaperStore.questionsMap[qid]?.question_references || [])
                    .filter(item => item.field === 'content')) === signature
        };
    }

    function formatQuestionContentHtml(raw, qid = null, figAlign = 'right', embedInSolSpace = false, showControls = true, figSize = 'auto', imageLayouts = {}, paperParagraphs = false) {
        if (!raw) return embedInSolSpace ? { stemHtml: '', imgHtml: null } : '';
        let html = String(raw).trim();
        figAlign = figAlign || 'right';
        figSize = normalizeFigureSize(figSize);

        if (typeof window.cleanChoiceStemParentheses === 'function' && (html.includes('choices') || html.match(/^\s*[-*]?\s*[A-D][\.、\s]/m))) {
            if (html.includes('\\begin{choices}')) {
                const parts = html.split('\\begin{choices}');
                parts[0] = window.cleanChoiceStemParentheses(parts[0]);
                html = parts[0] + '\\begin{choices}' + parts[1];
            } else {
                html = window.cleanChoiceStemParentheses(html);
            }
        }

        const renderStem = source => typeof window.parseMarkdownWithMath === 'function'
            ? window.parseMarkdownWithMath(source, imageLayouts, paperContentReferenceContext(source, qid), {paperParagraphs})
            : window.MathBankSafe.sanitizeRichHtml(source);
        const stemFragment = paperParagraphs ? ' class="paper-stem-fragment"' : '';
        const imageParts = window.ImageLayoutTools ? window.ImageLayoutTools.split(html) : null;
        const anchoredHtml = imageParts && imageParts.tail && imageParts.body
            ? renderStem(imageParts.body) : '';
        if (imageParts && imageParts.tail) html = imageParts.tail;
        if (shouldPreserveInlinePaperImages(html)) {
            const inlineHtml = renderStem(html);
            if (embedInSolSpace) {
                return {
                    stemHtml: `<div${stemFragment}>${inlineHtml}</div>`,
                    imgHtml: null,
                    figAlign: figAlign
                };
            }
            return inlineHtml;
        }

        // 1. Extract ALL Markdown image syntaxes ![](/static/uploads/xxx.png) BEFORE KaTeX processing
        const imgSrcList = [];
        const imgMatches = [...html.matchAll(/!\[.*?\]\(([^)]+)\)/g)];
        imgMatches.forEach(m => {
            const safeSrc = window.MathBankSafe.safeImageUrl(m[1]);
            if (safeSrc && !imgSrcList.includes(safeSrc)) imgSrcList.push(safeSrc);
        });
        html = html.replace(/!\[.*?\]\(([^)]+)\)/g, '').trim();
        
        // 2. Process LaTeX formulas, \underline, choices environment & LaTeX standard paragraphs via preprocessFormulaForKaTeX
        html = renderStem(html);

        const stemText = anchoredHtml + html;

        if (imgSrcList.length > 0) {
            // 如果存在多张插图且原设定为右侧，默认自动优化调整为下方居中 (center) 展示
            const effectiveAlign = (imgSrcList.length > 1 && figAlign === 'right') ? 'center' : (figAlign || 'right');
            const alignLabelMap = {
                'right': '题干右侧',
                'bottom_left': '下方居左',
                'center': '下方居中',
                'bottom_right': '下方居右'
            };
            const currentLabel = alignLabelMap[effectiveAlign] || '下方居中';
            const currentSizeLabel = FIGURE_SIZE_LABELS[figSize] || FIGURE_SIZE_LABELS.auto;
            const iconClass = effectiveAlign === 'center'
                ? 'fa-align-center'
                : (effectiveAlign === 'bottom_left' ? 'fa-align-left' : 'fa-align-right');
            const qidAttr = parseInt(qid, 10) || 0;
            const countTag = imgSrcList.length > 1 ? ` (${imgSrcList.length}图)` : '';
            const dimensions = getFigureDimensions(figSize, effectiveAlign, imgSrcList.length);
            const imageStyle = figureImageStyle(dimensions);
            const sizingAttrs = `data-figure-size="${figSize}" data-figure-align="${effectiveAlign}" data-figure-image-count="${imgSrcList.length}"`;

            const imgClass = showControls 
                ? 'paper-figure-image max-w-full object-contain rounded-lg border border-slate-200 shadow-sm cursor-pointer hover:ring-2 hover:ring-brand-500 hover:scale-[1.02] transition-all inline-block'
                : 'paper-figure-image max-w-full object-contain rounded-lg border border-slate-200 shadow-sm inline-block';

            const imgsHtml = imgSrcList.map((src, idx) => {
                const controlAttrs = showControls
                    ? `data-figure-align-qid="${qidAttr}" title="点击或右击可切换插图排版位置 (图${idx + 1} 当前: ${currentLabel})"`
                    : '';
                return `<img src="${window.MathBankSafe.escapeAttribute(src)}" alt="题目配图 ${idx + 1}" class="${imgClass}" style="${imageStyle}" ${sizingAttrs} ${controlAttrs} loading="lazy" decoding="async">`;
            });

            const btnHtml = showControls ? `
                <div class="mt-1 ${effectiveAlign === 'center' ? 'text-center' : (effectiveAlign === 'bottom_left' ? 'text-left' : 'text-right')}">
                    <button onclick="event.stopPropagation(); window.showFigureAlignPopover(event, ${qidAttr})" class="inline-flex items-center text-[10px] font-sans text-brand-700 bg-brand-50 hover:bg-brand-100 border border-brand-200/80 rounded-md px-1.5 py-0.5 transition-colors shadow-sm">
                        <i class="fa-solid ${iconClass} text-[9px] mr-1 text-brand-500"></i> ${currentLabel} · ${currentSizeLabel}${countTag} <i class="fa-solid fa-chevron-down text-[8px] ml-1 opacity-70"></i>
                    </button>
                </div>
            ` : '';

            if (paperParagraphs && effectiveAlign !== 'right' && imgsHtml.length > 1 && ['medium', 'large'].includes(figSize)) {
                const textAlign = {bottom_left: 'text-left', center: 'text-center', bottom_right: 'text-right'}[effectiveAlign];
                return `<div${stemFragment}>${stemText}</div>` + imgsHtml.map((img, index) => `
                    <div class="paper-stacked-figure ${textAlign}">
                        ${img}${index === imgsHtml.length - 1 && btnHtml ? `<div class="paper-stacked-figure-tools">${btnHtml}</div>` : ''}
                    </div>`).join('');
            }

            const imgControlHtml = `
                <div class="inline-block max-w-full relative group/fig${paperParagraphs ? ' paper-figure-group' : ''}">
                    <div class="flex flex-wrap items-center ${effectiveAlign === 'center' ? 'justify-center' : (effectiveAlign === 'bottom_left' ? 'justify-start' : 'justify-end')} gap-2">
                        ${imgsHtml.join('')}
                    </div>
                    ${paperParagraphs ? `<div class="paper-stacked-figure-tools">${btnHtml}</div>` : btnHtml}
                </div>
            `;

            if (embedInSolSpace && ['bottom_left', 'center', 'bottom_right'].includes(effectiveAlign)) {
                return {
                    stemHtml: `<div${stemFragment}>${stemText}</div>`,
                    imgHtml: imgControlHtml,
                    figAlign: effectiveAlign
                };
            }

            if (effectiveAlign === 'bottom_left') {
                return `<div${stemFragment}>${stemText}</div><div class="my-2 text-left${paperParagraphs ? ' paper-lower-figure' : ''}">${imgControlHtml}</div>`;
            } else if (effectiveAlign === 'center') {
                return `<div${stemFragment}>${stemText}</div><div class="my-2 text-center${paperParagraphs ? ' paper-lower-figure' : ''}">${imgControlHtml}</div>`;
            } else if (effectiveAlign === 'bottom_right') {
                return `<div${stemFragment}>${stemText}</div><div class="my-2 text-right${paperParagraphs ? ' paper-lower-figure' : ''}">${imgControlHtml}</div>`;
            } else { // default 'right': Give text 70%+ dominant width, constrain figure container to 160px
                return `
                    <div class="flex items-start justify-between gap-3 my-1${paperParagraphs ? ' paper-side-figure' : ''}">
                        <div class="flex-1 min-w-0 pr-1${paperParagraphs ? ' paper-stem-fragment paper-side-figure-stem' : ''}" style="max-width: calc(100% - 170px);">${stemText}</div>
                        <div class="shrink-0 text-right" style="width: 160px; max-width: 160px;">${imgControlHtml}</div>
                    </div>
                `;
            }
        }
        
        if (embedInSolSpace) {
            return { stemHtml: stemText, imgHtml: null, figAlign: figAlign };
        }

        return stemText;
    }

    // Init on DOMContentLoaded
    document.addEventListener('DOMContentLoaded', function () {
        initPaperMobileTabs();
        initPaperSplitResizer();
        loadStateFromStorage();
        updateCartBadges();
    });

})();
