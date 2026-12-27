        // ocr.js is loaded immediately before this module. Keep its public badge
        // renderers, but normalize every image path at the cascade boundary so
        // stored answer Markdown and API payloads cannot break out through a
        // filename/title interpolation in the legacy badge markup.
        (() => {
            const renderContentBadges = window.renderIllustrationBadges;
            if (typeof renderContentBadges === 'function') {
                window.renderIllustrationBadges = function() {
                    uploadedImages = Array.isArray(uploadedImages)
                        ? Array.from(new Set(uploadedImages.map(path => window.MathBankSafe.safeImageUrl(path)).filter(Boolean)))
                        : [];
                    return renderContentBadges();
                };
            }

            const renderAnswerBadges = window.renderAnswerImageBadges;
            if (typeof renderAnswerBadges === 'function') {
                window.renderAnswerImageBadges = function() {
                    uploadedAnswerImages = Array.isArray(uploadedAnswerImages)
                        ? Array.from(new Set(uploadedAnswerImages.map(path => window.MathBankSafe.safeImageUrl(path)).filter(Boolean)))
                        : [];
                    return renderAnswerBadges();
                };
            }

            window.collectAnswerImagePaths = function(markdown) {
                if (window.MathBankImageAssets) return window.MathBankImageAssets.collect(markdown);
                markdown = String(markdown || '');
                const foundImages = [];
                const imagePattern = /!\[.*?\]\(([^)]+)\)/g;
                let match;
                while ((match = imagePattern.exec(markdown)) !== null) {
                    const safePath = window.MathBankSafe.safeImageUrl(match[1]);
                    if (safePath && !foundImages.includes(safePath)) {
                        foundImages.push(safePath);
                    }
                }
                return foundImages;
            };

            window.syncAnswerImagesFromMarkdown = function() {
                const textarea = document.getElementById('editAnswerMarkdown');
                const markdown = textarea ? textarea.value : '';
                const hidden = new Set(TikzState.referencePaths());
                uploadedAnswerImages = window.collectAnswerImagePaths(markdown).filter(path => !hidden.has(path));
                if (typeof window.renderAnswerImageBadges === 'function') {
                    window.renderAnswerImageBadges();
                }
            };
        })();

        function syncEditorImageReferences() {
            const hidden = new Set(TikzState.referencePaths());
            const content = document.getElementById('editContent');
            const answer = document.getElementById('editAnswerMarkdown');
            uploadedImages = window.collectAnswerImagePaths(content ? content.value : '')
                .filter(path => !hidden.has(path));
            uploadedAnswerImages = window.collectAnswerImagePaths(answer ? answer.value : '')
                .filter(path => !hidden.has(path));
        }
        window.syncEditorImageReferences = syncEditorImageReferences;

        function editorAssetReferences() {
            syncEditorImageReferences();
            return Array.from(new Set([...window.MathBankImageAssets.all(
                document.getElementById('editContent').value,
                document.getElementById('editAnswerMarkdown').value,
                TikzState.contentAssets, TikzState.answerAssets
            ), ...window.MathBankImageAssets.collect(document.getElementById('editReview').value)]));
        }
        window.editorAssetReferences = editorAssetReferences;

        function applyEditorAssetPathMap(rawMapping, session) {
            if (!EditorState.isCurrent(session) || !window.MathBankImageAssets) return;
            const mapping = window.MathBankImageAssets.normalizeMap(rawMapping);
            if (!Object.keys(mapping).length) return;
            const content = document.getElementById('editContent');
            const answer = document.getElementById('editAnswerMarkdown');
            const review = document.getElementById('editReview');
            const mapped = window.MathBankImageAssets.mapRecord({
                content: content.value, answer_markdown: answer.value,
                review: review.value,
                content_tikz_assets: TikzState.contentAssets, answer_tikz_assets: TikzState.answerAssets,
                image_layouts: FigureLayoutState.imageLayouts
            }, mapping);
            // Only migrate URLs in the current values: text typed while saving
            // and later additions/removals remain untouched and remain dirty.
            window.MathBankImageAssets.mapInput(content, mapping);
            window.MathBankImageAssets.mapInput(answer, mapping);
            window.MathBankImageAssets.mapInput(review, mapping);
            TikzState.contentAssets = mapped.content_tikz_assets;
            TikzState.answerAssets = mapped.answer_tikz_assets;
            FigureLayoutState.imageLayouts = mapped.image_layouts;
            syncEditorImageReferences();
            if (typeof window.updateContentPreview === 'function') window.updateContentPreview();
            if (typeof window.updateAnswerPreview === 'function') window.updateAnswerPreview();
            if (typeof window.updateReviewPreview === 'function') window.updateReviewPreview();
            if (typeof renderIllustrationBadges === 'function') renderIllustrationBadges();
            if (typeof window.renderAnswerImageBadges === 'function') window.renderAnswerImageBadges();
            if (typeof window.renderAnswerTikzAssets === 'function') window.renderAnswerTikzAssets();
        }

        function findContentTikzImagePath(markdown) {
            return window.collectAnswerImagePaths(markdown).find(path => {
                const filename = String(path).split('/').pop() || '';
                return filename.startsWith('tikz_');
            }) || '';
        }

        window.hydrateTikzState = function(record) {
            const tikzCode = String(record && record.tikz_code || '').trim();
            const storedContentAssets = Array.isArray(record && record.content_tikz_assets)
                ? record.content_tikz_assets
                : [];
            TikzState.contentAssets = storedContentAssets.length > 0
                ? storedContentAssets
                : (tikzCode ? [{
                    id: 'content_tikz_legacy',
                    image_path: findContentTikzImagePath(record.content || ''),
                    tikz_code: tikzCode,
                    instruction: '',
                    reference_image_path: window.MathBankSafe.safeImageUrl(
                        record.tikz_reference_image_path || ''
                    )
                }] : []);
            TikzState.answerAssets = Array.isArray(record && record.answer_tikz_assets)
                ? record.answer_tikz_assets
                : [];
        };

        function resetTikzEditorState() {
            TikzState.reset();
            FigureLayoutState.reset();
            if (typeof window.renderContentTikzAssets === 'function') window.renderContentTikzAssets();
            if (typeof window.renderAnswerTikzAssets === 'function') window.renderAnswerTikzAssets();
        }

        function startNewQuestionWithoutPrompt() {
            if (window.blockEditorSessionChangeWhileSaving && window.blockEditorSessionChangeWhileSaving()) {
                return;
            }
            if (typeof window.invalidatePendingQuestionDetailLoad === 'function') {
                window.invalidatePendingQuestionDetailLoad();
            }
            EditorState.reset();
            if (typeof window.setQuestionDetailEditAvailability === 'function') {
                window.setQuestionDetailEditAvailability(false);
            }
            document.getElementById('editorTitle').textContent = '录入新数学题';
            
            document.getElementById('editContent').value = '';
            document.getElementById('editSource').value = '';
            document.getElementById('editAnswerMarkdown').value = '';
            document.getElementById('aiCustomPrompt').value = '';
            document.getElementById('editReview').value = '';
            loadAssociatedQuestionsInList(null);
            if (document.getElementById('editTags')) document.getElementById('editTags').value = '';
            if (typeof window.resetEditorSubKnowledge === 'function') window.resetEditorSubKnowledge();
            
            document.getElementById('aiOutputBox').classList.add('hidden');
            document.getElementById('ocrOutputBox').classList.add('hidden');
            
            uploadedImages = [];
            uploadedAnswerImages = [];
            resetTikzEditorState();
            renderIllustrationBadges();
            
            document.getElementById('editQType').value = 'single_choice';
            document.getElementById('editDifficulty').value = 'easy_error';
            document.getElementById('editCompulsory').value = '';
            document.getElementById('editCompulsory').onchange();
            
            document.getElementById('editQType').dispatchEvent(new Event('change'));
            document.getElementById('editDifficulty').dispatchEvent(new Event('change'));
            clearContentOcrPreview();
            clearOcrPreview();
            
            document.getElementById('editContent').dispatchEvent(new Event('input'));
            document.getElementById('editAnswerMarkdown').dispatchEvent(new Event('input'));
            document.getElementById('editorSection').scrollTop = 0;
            
            backupEditorState(null, null);
        }

        // Toast Helper
        function switchWorkflowTab(tabId) {
            const tabs = ['ai', 'ocr', 'image'];
            tabs.forEach(t => {
                const btn = document.getElementById(`tabBtn-${t}`);
                const content = document.getElementById(`tabContent-${t}`);
                
                if (t === tabId) {
                    btn.className = "flex-1 py-2 px-3 rounded-lg font-medium text-xs flex items-center justify-center space-x-1.5 transition-all text-brand-600 bg-white shadow-sm border border-slate-200";
                    content.classList.remove('hidden');
                } else {
                    btn.className = "flex-1 py-2 px-3 rounded-lg font-medium text-xs flex items-center justify-center space-x-1.5 transition-all text-slate-600 hover:text-slate-800 hover:bg-white/50";
                    content.classList.add('hidden');
                }
            });
        }

        // Upload and drag and drop system for Illustration / OCR images
        function clearEditor() {
            // This function is called directly from index.html, so the guard
            // must live here rather than relying on the button or caller.
            if (window.blockEditorSessionChangeWhileSaving && window.blockEditorSessionChangeWhileSaving()) {
                return;
            }
            if (confirm('确认清空当前所有的编辑草稿吗？此操作无法撤销。')) {
                if (typeof window.invalidatePendingQuestionDetailLoad === 'function') {
                    window.invalidatePendingQuestionDetailLoad();
                }
                cancelAllOcr(); // Cancel any active OCR requests!
                EditorState.reset();
                document.getElementById('editorTitle').textContent = '录入新数学题';
                
                document.getElementById('editContent').value = '';
                document.getElementById('editSource').value = '';
                document.getElementById('editAnswerMarkdown').value = '';
                document.getElementById('aiCustomPrompt').value = '';
                document.getElementById('editReview').value = '';
                if (document.getElementById('editTags')) document.getElementById('editTags').value = '';
                if (typeof window.resetEditorSubKnowledge === 'function') window.resetEditorSubKnowledge();
                document.getElementById('editRelatedQuestion').value = '';
                document.getElementById('editRelatedQuestionNum').value = '';
                document.getElementById('editReview').dispatchEvent(new Event('input')); // Hide review preview
                loadAssociatedQuestionsInList(null); // Reset associated questions panel
                
                document.getElementById('aiOutputBox').classList.add('hidden');
                document.getElementById('ocrOutputBox').classList.add('hidden');
                
                uploadedImages = [];
                uploadedAnswerImages = [];
                resetTikzEditorState();
                renderIllustrationBadges();
                
                // Reset select lists
                document.getElementById('editQType').value = 'single_choice';
                document.getElementById('editDifficulty').value = 'easy_error';
                document.getElementById('editCompulsory').value = '';
                document.getElementById('editCompulsory').onchange();
                
                document.getElementById('editQType').dispatchEvent(new Event('change'));
                document.getElementById('editDifficulty').dispatchEvent(new Event('change'));
                
                // Clear OCR preview
                clearContentOcrPreview();
                clearOcrPreview();
                
                // Refresh previews
                document.getElementById('editContent').dispatchEvent(new Event('input'));
                document.getElementById('editAnswerMarkdown').dispatchEvent(new Event('input'));
                
                showToast('草稿已重置');

                // Reset the original state directly from the DOM!
                backupEditorState(null, null);
            }
        }

        function startNewQuestion() {
            if (window.blockEditorSessionChangeWhileSaving && window.blockEditorSessionChangeWhileSaving()) {
                return;
            }
            if (typeof window.invalidatePendingQuestionDetailLoad === 'function') {
                window.invalidatePendingQuestionDetailLoad();
            }
            EditorState.reset();
            if (typeof window.setQuestionDetailEditAvailability === 'function') {
                window.setQuestionDetailEditAvailability(false);
            }
            document.getElementById('editorTitle').textContent = '录入新数学题';

            document.getElementById('editContent').value = '';
            document.getElementById('editSource').value = '';
            document.getElementById('editAnswerMarkdown').value = '';
            document.getElementById('aiCustomPrompt').value = '';
            document.getElementById('editReview').value = '';
            if (document.getElementById('editTags')) document.getElementById('editTags').value = '';
            if (typeof window.resetEditorSubKnowledge === 'function') window.resetEditorSubKnowledge();
            
            document.getElementById('editRelatedQuestion').value = '';
            document.getElementById('editRelatedQuestionNum').value = '';
            document.getElementById('editReview').dispatchEvent(new Event('input')); // Hide review preview
            loadAssociatedQuestionsInList(null); // Reset associated questions panel
            
            // Clear hidden caches to avoid invisible leftovers when switching tabs
            document.getElementById('contentOcrResultText').textContent = '';
            document.getElementById('ocrResultText').textContent = '';
            document.getElementById('aiResultText').textContent = '';
            
            document.getElementById('aiOutputBox').classList.add('hidden');
            document.getElementById('ocrOutputBox').classList.add('hidden');
            
            uploadedImages = [];
            uploadedAnswerImages = [];
            resetTikzEditorState();
            renderIllustrationBadges();
            
            // Reset selects
            document.getElementById('editQType').value = 'single_choice';
            document.getElementById('editDifficulty').value = 'easy_error';
            document.getElementById('editCompulsory').value = '';
            document.getElementById('editCompulsory').onchange();
            
            document.getElementById('editQType').dispatchEvent(new Event('change'));
            document.getElementById('editDifficulty').dispatchEvent(new Event('change'));
            
            // Clear OCR preview
            clearContentOcrPreview();
            clearOcrPreview();
            
            // Sync-clear all previews to avoid 250ms debounce flash
            document.getElementById('contentPreview').innerHTML = '<p class="text-slate-400 italic">在左侧框中输入，此处将实时展示最终排版效果...</p>';
            document.getElementById('paperContent').innerHTML = '<p class="text-slate-400 italic text-center py-10">输入题干内容后，此处将展示实时试卷排版效果。</p>';
            document.getElementById('answerPreview').innerHTML = '<p class="text-slate-400 italic">在左侧输入解析内容，此处将实时展示 LaTeX 渲染排版...</p>';
            document.getElementById('paperAnalysisContent').innerHTML = '<p class="text-slate-400 italic">暂无解析内容。</p>';
            
            // Refresh previews
            document.getElementById('editContent').dispatchEvent(new Event('input'));
            document.getElementById('editAnswerMarkdown').dispatchEvent(new Event('input'));
            
            // Scroll editor into view
            document.getElementById('editorSection').scrollTop = 0;
            
            // Reload list styling selection
            loadQuestions();
            
            showToast('开始录入新数学题！');

            // Reset the original state directly from the DOM!
            backupEditorState(null, null);
        }

        let relatedListLoadSequence = 0;
        let relatedDropdownLoadSequence = 0;
        let relatedListController = null;
        let relatedCandidateController = null;
        let relatedCandidateTimer = null;
        let relatedSelectionRevision = 0;
        let relatedCandidatePage = 1;
        let relatedCandidatePages = 0;
        let relatedCandidateItems = [];
        let relatedCandidateSession = null;
        let relatedCandidateQuery = null;

        function cancelRelatedCandidateLoad() {
            ++relatedDropdownLoadSequence;
            clearTimeout(relatedCandidateTimer);
            relatedCandidateTimer = null;
            if (relatedCandidateController) relatedCandidateController.abort();
            relatedCandidateController = null;
        }

        function resetRelatedQuestionPicker() {
            cancelRelatedCandidateLoad();
            ++relatedListLoadSequence;
            if (relatedListController) relatedListController.abort();
            relatedListController = null;
            relatedSelectionRevision += 1;
            relatedCandidateItems = [];
            relatedCandidateSession = null;
            relatedCandidateQuery = null;
            relatedCandidatePage = 1;
            relatedCandidatePages = 0;
            const dropdown = document.getElementById('editRelatedQuestion');
            if (dropdown) dropdown.innerHTML = '<option value="">-- 选择要关联的题目 (可选) --</option>';
            ['editRelatedQuestionNum', 'editRelatedQuestionSearch'].forEach(id => {
                const input = document.getElementById(id);
                if (input) input.value = '';
            });
            const panel = document.getElementById('relatedQuestionSearchPanel');
            if (panel) panel.open = false;
            updateRelatedCandidatePagination('展开搜索或输入编号查找题目');
        }

        function updateRelatedCandidatePagination(message) {
            const label = document.getElementById('relatedQuestionPageStatus');
            if (label) label.textContent = message || (relatedCandidatePages
                ? `${relatedCandidatePage} / ${relatedCandidatePages} 页` : '未找到匹配题目');
            const previous = document.getElementById('relatedQuestionPrevPage');
            const next = document.getElementById('relatedQuestionNextPage');
            if (previous) previous.disabled = relatedCandidatePage <= 1;
            if (next) next.disabled = !relatedCandidatePages || relatedCandidatePage >= relatedCandidatePages;
        }

        function relatedQuestionOption(question) {
            const option = document.createElement('option');
            option.value = String(question.id);
            option.setAttribute('data-seq-num', question.seq_num || '');
            let snippet = String(question.content || '').replace(/[\$\#\*\_]/g, '').slice(0, 40);
            if (String(question.content || '').length > 40) snippet += '...';
            option.textContent = question.seq_num
                ? `#${question.seq_num} [${getTypeText(question.question_type)}] - ${snippet}`
                : `已选题目 ID ${question.id}`;
            return option;
        }

        // Render one bounded candidate page, preserving the current selected
        // option even when it lies outside that page. Never read the full bank.
        function renderRelatedQuestionOptions(items, selection, options = {}) {
            const dropdown = document.getElementById('editRelatedQuestion');
            if (!dropdown) return false;
            selection = String(selection || '');
            const previous = Array.from(dropdown.options).find(option => String(option.value) === selection);
            dropdown.innerHTML = '<option value="">-- 选择要关联的题目 (可选) --</option>';
            const seen = new Set();
            items.forEach(question => {
                const id = String(question.id);
                if (id === String(EditorState.questionId || '') || seen.has(id)) return;
                seen.add(id);
                const option = relatedQuestionOption(question);
                option.selected = id === selection;
                dropdown.appendChild(option);
            });
            if (selection && !seen.has(selection)) {
                const option = previous || relatedQuestionOption({id: selection});
                option.selected = true;
                dropdown.appendChild(option);
            }
            dropdown.value = selection;
            const numberInput = document.getElementById('editRelatedQuestionNum');
            const selected = Array.from(dropdown.options).find(option => String(option.value) === selection);
            if (numberInput && !options.keepNumberInput) {
                numberInput.value = selected ? (selected.getAttribute('data-seq-num') || '') : '';
            }
            return true;
        }

        function loadRelatedQuestionCandidates(options = {}) {
            const session = options.session || EditorState.snapshot();
            cancelRelatedCandidateLoad();
            const sequence = relatedDropdownLoadSequence;
            const revision = relatedSelectionRevision;
            const controller = new AbortController();
            relatedCandidateController = controller;
            const page = options.page || 1;
            const params = new URLSearchParams({page: String(page), page_size: '20'});
            if (session.questionId) params.set('exclude_id', session.questionId);
            if (options.seqNum) params.set('seq_num', options.seqNum);
            else if (options.questionId) params.set('question_id', options.questionId);
            else params.set('q', options.query || '');
            const isCurrent = () => EditorState.isCurrent(session)
                && sequence === relatedDropdownLoadSequence;
            updateRelatedCandidatePagination('查找中...');
            const timeout = setTimeout(() => controller.abort(), MathBankTimeouts.QUERY_MS);
            return fetch(`/api/questions/association-candidates?${params}`, {signal: controller.signal})
                .then(response => {
                    if (!response.ok) throw new Error('关联题目查找失败');
                    return response.json();
                })
                .then(result => {
                    if (!isCurrent()) return false;
                    if (!result || !Array.isArray(result.items) || result.items.length > 20) {
                        throw new Error('关联题目选项格式错误');
                    }
                    const dropdown = document.getElementById('editRelatedQuestion');
                    let selection = dropdown.value;
                    if (options.seqNum && revision === relatedSelectionRevision) {
                        selection = result.items.length ? String(result.items[0].id) : '';
                    }
                    if (options.clearMissingSelection && result.items.length === 0
                            && revision === relatedSelectionRevision
                            && selection === String(options.questionId)) {
                        // Only a successful exact lookup proves this stable ID
                        // disappeared; transport/JSON errors never clear edits.
                        const missingId = selection;
                        selection = '';
                        if (originalQuestionState
                                && String(originalQuestionState.related_question_id || '') === missingId) {
                            commitEditorRelatedBaseline(session, '');
                        }
                    }
                    relatedCandidateItems = result.items;
                    relatedCandidateSession = session;
                    relatedCandidatePage = Number(result.page) || page;
                    relatedCandidatePages = Number(result.total_pages) || 0;
                    relatedCandidateQuery = options.seqNum || options.questionId ? null : String(options.query || '');
                    renderRelatedQuestionOptions(result.items, selection, {keepNumberInput: Boolean(options.seqNum)});
                    updateRelatedCandidatePagination();
                    return true;
                })
                .catch(error => {
                    if (!isCurrent()) return false;
                    updateRelatedCandidatePagination(error.name === 'AbortError' ? '查找超时，请重试' : '查找失败，请重试');
                    if (error.name !== 'AbortError') console.error('Failed to find related questions:', error);
                    return false;
                })
                .finally(() => {
                    clearTimeout(timeout);
                    if (relatedCandidateController === controller) relatedCandidateController = null;
                });
        }

        // Hydration uses only already returned associated rows. A saved draft
        // may resolve its single selected stable ID through the bounded API.
        function refreshRelatedDropdown(selectedId, options = {}) {
            const session = options.session || EditorState.snapshot();
            if (!EditorState.isCurrent(session) || (options.isCurrent && !options.isCurrent())) return Promise.resolve(false);
            const dropdown = document.getElementById('editRelatedQuestion');
            if (!dropdown) return Promise.resolve(false);
            if (options.refreshAfterDelete) {
                cancelRelatedCandidateLoad();
                relatedCandidateItems = [];
                relatedCandidateSession = null;
                relatedCandidateQuery = null;
                relatedCandidatePage = 1;
                relatedCandidatePages = 0;
                updateRelatedCandidatePagination('展开搜索或输入编号查找题目');
            }
            const initialValue = options.expectedValue !== undefined ? options.expectedValue : dropdown.value;
            const changed = dropdown.value !== String(initialValue || '')
                || (options.selectionRevision !== undefined && options.selectionRevision !== relatedSelectionRevision);
            const selection = changed || selectedId === undefined ? dropdown.value : String(selectedId || '');
            const cachedItems = relatedCandidateSession && EditorState.isCurrent(relatedCandidateSession)
                ? relatedCandidateItems : [];
            const selectedRow = options.items && options.items.find(question => String(question.id) === selection);
            const items = selectedRow ? [selectedRow, ...cachedItems] : cachedItems;
            renderRelatedQuestionOptions(items, selection, {keepNumberInput: changed});
            if (options.commitBaseline) commitEditorRelatedBaseline(session, selectedId);
            if (options.refreshAfterDelete && selection) {
                return loadRelatedQuestionCandidates({session, questionId: selection, clearMissingSelection: true});
            }
            if (!options.items && selection && !items.some(question => String(question.id) === selection)
                    && !Array.from(dropdown.options).some(option => String(option.value) === selection
                        && option.getAttribute('data-seq-num'))) {
                return loadRelatedQuestionCandidates({session, questionId: selection});
            }
            return Promise.resolve(true);
        }

        function activateRelatedQuestionSearch(page = 1) {
            const search = document.getElementById('editRelatedQuestionSearch');
            const query = search ? search.value.trim() : '';
            if (relatedCandidateSession && EditorState.isCurrent(relatedCandidateSession)
                    && relatedCandidateQuery === query && relatedCandidatePage === page) return Promise.resolve(true);
            return loadRelatedQuestionCandidates({query, page});
        }

        function setupRelatedQuestionPicker() {
            const dropdown = document.getElementById('editRelatedQuestion');
            const numberInput = document.getElementById('editRelatedQuestionNum');
            const search = document.getElementById('editRelatedQuestionSearch');
            const panel = document.getElementById('relatedQuestionSearchPanel');
            if (!dropdown || !numberInput) return;
            dropdown.addEventListener('focus', () => {
                if (!relatedCandidateController && !relatedCandidateTimer) activateRelatedQuestionSearch();
            });
            dropdown.addEventListener('change', () => {
                relatedSelectionRevision += 1;
                const option = dropdown.options[dropdown.selectedIndex];
                numberInput.value = option && option.value ? option.getAttribute('data-seq-num') || '' : '';
            });
            numberInput.addEventListener('input', () => {
                relatedSelectionRevision += 1;
                cancelRelatedCandidateLoad();
                dropdown.value = '';
                const value = numberInput.value.trim();
                if (!/^[1-9]\d*$/.test(value) || !Number.isSafeInteger(Number(value))) return;
                const session = EditorState.snapshot();
                relatedCandidateTimer = setTimeout(() => {
                    if (EditorState.isCurrent(session)) loadRelatedQuestionCandidates({session, seqNum: value});
                }, 250);
            });
            if (panel) panel.addEventListener('toggle', () => {
                if (panel.open) activateRelatedQuestionSearch();
            });
            if (search) search.addEventListener('input', () => {
                cancelRelatedCandidateLoad();
                const session = EditorState.snapshot();
                relatedCandidateTimer = setTimeout(() => {
                    if (EditorState.isCurrent(session)) activateRelatedQuestionSearch();
                }, 250);
            });
            const previous = document.getElementById('relatedQuestionPrevPage');
            const next = document.getElementById('relatedQuestionNextPage');
            if (previous) previous.addEventListener('click', () => activateRelatedQuestionSearch(Math.max(1, relatedCandidatePage - 1)));
            if (next) next.addEventListener('click', () => activateRelatedQuestionSearch(relatedCandidatePage + 1));
        }

        // Associate selected target question with current loaded question (bidirectional, backend + UI)
        async function associateRelatedQuestion() {
            const targetSelect = document.getElementById('editRelatedQuestion');
            const targetId = targetSelect ? targetSelect.value : '';
            if (!targetId) {
                showToast('请先在编号框或下拉框中选择要关联的目标题目', 'warning');
                return;
            }

            if (!EditorState.questionId) {
                showToast('当前正在录入新题目，请先保存本题后再建立实时关联。', 'info');
                return;
            }

            if (parseInt(targetId, 10) === parseInt(EditorState.questionId, 10)) {
                showToast('题目不能与自身建立关联', 'warning');
                return;
            }

            const session = EditorState.snapshot();
            const sequence = ++relatedListLoadSequence;
            cancelRelatedCandidateLoad();
            if (relatedListController) relatedListController.abort();
            try {
                const formData = new FormData();
                formData.append('target_id', targetId);

                const res = await fetch(`/api/questions/${session.questionId}/associate`, {
                    method: 'POST',
                    headers: {
                        'X-Local-Token': localStorage.getItem('local_token') || ''
                    },
                    body: formData
                });

                const data = await res.json();
                if (!EditorState.isCurrent(session) || sequence !== relatedListLoadSequence) return false;
                if (res.ok && data.status === 'success') {
                    commitEditorRelatedBaseline(session, targetId);
                    const selectedOpt = Array.from(targetSelect.options).find(option => option.value === targetId);
                    const seqNum = selectedOpt ? selectedOpt.getAttribute('data-seq-num') : '';
                    showToast(`成功与题目 #${seqNum || targetId} 建立关联绑定！`, 'success');

                    // 刷新右侧预览区的关联变式题目卡片及下拉框
                    if (typeof loadAssociatedQuestionsInList === 'function') {
                        await loadAssociatedQuestionsInList(session.questionId, targetId);
                    }
                } else {
                    showToast(data.detail || data.message || '关联建立失败', 'error');
                }
            } catch (e) {
                console.error(e);
                showToast('关联请求异常: ' + e.message, 'error');
            }
        }

        // Clear the related question association (bidirectional, backend + UI)
        function clearRelatedQuestion() {
            relatedSelectionRevision += 1;
            cancelRelatedCandidateLoad();
            if (!EditorState.questionId) {
                // No question loaded, just clear the UI
                const dropdown = document.getElementById('editRelatedQuestion');
                const numInput = document.getElementById('editRelatedQuestionNum');
                if (dropdown) dropdown.value = '';
                if (numInput) numInput.value = '';
                showToast('已清除关联选择', 'success');
                return;
            }

            const session = EditorState.snapshot();
            const expectedValue = document.getElementById('editRelatedQuestion').value;
            const sequence = ++relatedListLoadSequence;
            cancelRelatedCandidateLoad();
            if (relatedListController) relatedListController.abort();
            return fetch(`/api/questions/${session.questionId}/associated`, { method: 'DELETE' })
                .then(r => {
                    if (!r.ok) throw new Error('解除关联请求失败');
                    return r.json();
                })
                .then(data => {
                    if (!EditorState.isCurrent(session) || sequence !== relatedListLoadSequence) return false;
                    if (data.status === 'success') {
                        commitEditorRelatedBaseline(session, '');
                        // Clear UI
                        const dropdown = document.getElementById('editRelatedQuestion');
                        const numInput = document.getElementById('editRelatedQuestionNum');
                        if (dropdown && dropdown.value === expectedValue) {
                            dropdown.value = '';
                            if (numInput) numInput.value = '';
                        }

                        // Hide associated list in preview
                        const wrapper = document.getElementById('paperAssociatedWrapper');
                        const container = document.getElementById('paperAssociatedList');
                        if (wrapper) wrapper.classList.add('hidden');
                        if (container) container.innerHTML = '';

                        showToast('已解除所有关联（双向生效）', 'success');
                    } else {
                        showToast(data.detail || '解除关联失败', 'error');
                    }
                })
                .catch(err => {
                    console.error('Failed to remove association:', err);
                    showToast('解除关联失败: ' + err.message, 'error');
                });
        }

        // Fetch associated questions under transitive group and populate live preview
        function loadAssociatedQuestionsInList(questionId, expectedValue) {
            const session = EditorState.snapshot();
            const sequence = ++relatedListLoadSequence;
            if (relatedListController) relatedListController.abort();
            const controller = new AbortController();
            relatedListController = controller;
            const selectionRevision = relatedSelectionRevision;
            const isCurrent = () => EditorState.isCurrent(session)
                && sequence === relatedListLoadSequence;
            const selectionAtRequest = expectedValue !== undefined
                ? expectedValue : document.getElementById('editRelatedQuestion').value;
            const wrapper = document.getElementById('paperAssociatedWrapper');
            const container = document.getElementById('paperAssociatedList');
            if (wrapper) wrapper.classList.add('hidden');
            if (container) container.innerHTML = '';
            
            if (!questionId) {
                return refreshRelatedDropdown('', { session, isCurrent, expectedValue: selectionAtRequest, items: [] });
            }
            
            return fetch(`/api/questions/${questionId}/associated`, {signal: controller.signal})
                .then(r => {
                    if (!r.ok) throw new Error('无法加载已关联题目');
                    return r.json();
                })
                .then(list => {
                    if (!isCurrent()) return false;
                    if (!Array.isArray(list)) throw new Error('已关联题目格式错误');
                    let associatedId = "";
                    if (list.length > 0) {
                        associatedId = list.some(q => String(q.id) === String(selectionAtRequest))
                            ? selectionAtRequest : list[0].id;
                        if (wrapper) wrapper.classList.remove('hidden');
                        
                        list.forEach(q => {
                            let cleanContent = (q.content || '').replace(/[\$\#\*\_]/g, '');
                            if (cleanContent.length > 50) cleanContent = cleanContent.substring(0, 50) + '...';

                            const item = document.createElement('div');
                            item.className = "glass-list-item p-2.5 rounded-xl text-xs text-slate-700 flex items-center justify-between";
                            item.onclick = () => selectQuestionById(q.id);
                            item.innerHTML = `
                                <div class="truncate pr-2">
                                    <span class="font-bold text-brand-600 bg-brand-50 px-1.5 py-0.5 rounded text-[10px] mr-1.5 shadow-sm">#${window.MathBankSafe.escapeText(q.seq_num)}</span>
                                    <span class="text-[10px] bg-slate-100 px-1.5 py-0.5 rounded text-slate-500 mr-1.5">${window.MathBankSafe.escapeText(getTypeText(q.question_type))}</span>
                                    <span>${window.MathBankSafe.escapeText(cleanContent)}</span>
                                </div>
                                <i class="fa-solid fa-chevron-right text-[9px] text-slate-400 shrink-0"></i>
                            `;
                            if (container) container.appendChild(item);
                        });
                    }
                    return refreshRelatedDropdown(associatedId, {
                        session, isCurrent, expectedValue: selectionAtRequest, commitBaseline: true,
                        items: list, selectionRevision
                    });
                })
                .catch(err => {
                    if (err.name !== 'AbortError' && isCurrent()) console.error('Failed to load associated questions list:', err);
                    return false;
                });
        }

        // Jump to select another question by ID
        // The normal selector owns the single detail GET and the unsaved-edit guard.
        function selectQuestionById(id) {
            checkAndSwitch(() => selectQuestion({id}));
        }

        let questionDetailController = null;
        let referenceRefreshController = null;
        let questionDetailLoadSequence = 0;
        let questionDetailLoading = false;
        let saveQuestionInFlight = null;
        let referenceRefreshSequence = 0;

        function updateEditorReferencePreviews() {
            ['updateContentPreview', 'updateAnswerPreview', 'updateReviewPreview'].forEach(name => {
                if (typeof window[name] === 'function') window[name]();
            });
        }
        // Refresh the reference baseline alone. Never reload form values while
        // the user is typing or replace an editor that has since switched.
        window.refreshCurrentQuestionReferences = async function() {
            if (!EditorState.questionId || questionDetailLoading || saveQuestionInFlight) return false;
            const session = EditorState.snapshot(), sequence = ++referenceRefreshSequence;
            window.QuestionReferenceState.invalidate();
            if (referenceRefreshController) referenceRefreshController.abort();
            const controller = new AbortController();
            referenceRefreshController = controller;
            try {
                const response = await fetch(`/api/questions/${session.questionId}`, {signal: controller.signal});
                if (!response.ok) return false;
                const question = await response.json();
                if (sequence !== referenceRefreshSequence || !EditorState.isCurrent(session)
                        || Number(question.id) !== Number(session.questionId)) return false;
                window.QuestionReferenceState.hydrate(question);
                updateEditorReferencePreviews();
                return true;
            } catch (_) { return false; }
        };
        window.addEventListener('focus', () => window.refreshCurrentQuestionReferences());
        window.addEventListener('mathbank-question-mutated', () => window.refreshCurrentQuestionReferences());

        function blockEditorSessionChangeWhileSaving() {
            if (!saveQuestionInFlight) return false;
            showToast('题目正在保存，请等待完成后再重置或切换', 'info');
            return true;
        }
        window.blockEditorSessionChangeWhileSaving = blockEditorSessionChangeWhileSaving;

        window.isQuestionSaveInFlight = function() {
            return Boolean(saveQuestionInFlight);
        };

        function updateQuestionSaveButtonState() {
            if (window.KnowledgePointState) window.KnowledgePointState.setBusy(questionDetailLoading);
            const button = document.getElementById('saveQuestionBtn');
            if (!button) return;

            const isSaving = Boolean(saveQuestionInFlight);
            const isBusy = questionDetailLoading || isSaving;
            button.disabled = isBusy;
            button.setAttribute('aria-busy', isBusy ? 'true' : 'false');
            button.classList.toggle('opacity-60', isBusy);
            button.classList.toggle('pointer-events-none', isBusy);

            if (questionDetailLoading) {
                button.innerHTML = '<i class="fa-solid fa-spinner animate-spin"></i><span>加载题目...</span>';
            } else if (isSaving) {
                button.innerHTML = '<i class="fa-solid fa-spinner animate-spin"></i><span>保存中...</span>';
            } else {
                button.innerHTML = '<i class="fa-solid fa-floppy-disk"></i><span>保存</span>';
            }
            if (typeof refreshEditorFeedback === 'function') refreshEditorFeedback();
        }

        function invalidatePendingQuestionDetailLoad(options = {}) {
            questionDetailLoadSequence += 1;
            referenceRefreshSequence += 1;
            if (questionDetailController) questionDetailController.abort();
            if (referenceRefreshController) referenceRefreshController.abort();
            questionDetailController = null;
            referenceRefreshController = null;
            if (options.preserveRelated) {
                cancelRelatedCandidateLoad();
                ++relatedListLoadSequence;
                if (relatedListController) relatedListController.abort();
            } else resetRelatedQuestionPicker();
            questionDetailLoading = false;
            updateQuestionSaveButtonState();
        }
        window.invalidatePendingQuestionDetailLoad = invalidatePendingQuestionDetailLoad;

        // Select a question to Edit & Preview. The editor identity is committed
        // only after the requested detail payload has arrived successfully.
        function selectQuestion(item, options = {}) {
            const silent = options && options.silent === true;
            if (blockEditorSessionChangeWhileSaving()) {
                return;
            }
            const requestedQuestionId = Number(item && item.id);
            if (!Number.isSafeInteger(requestedQuestionId) || requestedQuestionId <= 0) {
                showToast('无法加载题目：题目 ID 无效', 'error');
                return;
            }
            invalidatePendingQuestionDetailLoad({preserveRelated: true});
            EditorState.beginTransition();
            const controller = new AbortController();
            questionDetailController = controller;
            const loadSequence = ++questionDetailLoadSequence;
            const figureLayoutRevisionAtRequest = typeof window.getFigureLayoutMutationRevision === 'function'
                ? window.getFigureLayoutMutationRevision(requestedQuestionId)
                : 0;
            const figureLayoutPendingAtRequest = typeof window.hasPendingFigureLayoutWrite === 'function'
                && window.hasPendingFigureLayoutWrite(requestedQuestionId);
            questionDetailLoading = true;
            if (typeof window.setQuestionDetailEditAvailability === 'function') {
                window.setQuestionDetailEditAvailability(false);
            }
            updateQuestionSaveButtonState();

            // Lazy-load details asynchronously
            fetch(`/api/questions/${requestedQuestionId}`, {signal: controller.signal})
                .then(r => {
                    if (!r.ok) throw new Error('无法加载题目详情');
                    return r.json();
                })
                .then(async fullItem => {
                    if (loadSequence !== questionDetailLoadSequence) {
                        return;
                    }
                    if (!fullItem || Number(fullItem.id) !== requestedQuestionId) {
                        throw new Error('题目详情与请求 ID 不匹配');
                    }
                    if (fullItem.active_version_code && window.activeCurriculumVersion
                            && fullItem.active_version_code !== window.activeCurriculumVersion) {
                        throw new Error('教材版本已切换，请重新打开题目');
                    }
                    const currentFigureLayoutRevision = typeof window.getFigureLayoutMutationRevision === 'function'
                        ? window.getFigureLayoutMutationRevision(requestedQuestionId)
                        : figureLayoutRevisionAtRequest;
                    const figureLayoutStillPending = typeof window.hasPendingFigureLayoutWrite === 'function'
                        && window.hasPendingFigureLayoutWrite(requestedQuestionId);
                    if (figureLayoutPendingAtRequest || figureLayoutStillPending
                            || currentFigureLayoutRevision !== figureLayoutRevisionAtRequest) {
                        if (typeof window.waitForFigureLayoutWrite === 'function') {
                            await window.waitForFigureLayoutWrite(requestedQuestionId);
                        }
                        if (loadSequence !== questionDetailLoadSequence) return;
                        const latestLayout = typeof window.getCurrentQuestionFigureLayout === 'function'
                            ? window.getCurrentQuestionFigureLayout(requestedQuestionId)
                            : null;
                        if (latestLayout) {
                            fullItem.figure_align = latestLayout.figure_align;
                            fullItem.figure_size = latestLayout.figure_size;
                            fullItem.figure_align_custom = Boolean(
                                latestLayout.figure_align_custom
                            );
                        }
                    }
                    resetRelatedQuestionPicker();
                    EditorState.useQuestion(fullItem);
                    document.getElementById('editorTitle').textContent = '编辑数学题';

                    // Clear previous OCR state only after the question switch commits.
                    clearContentOcrPreview();
                    clearOcrPreview();

                    // Sync the active card highlight after the matching details load.
                    const questionsList = document.getElementById('questionsList');
                    const listCards = questionsList ? questionsList.children : [];
                    for (let i = 0; i < listCards.length; i++) {
                        const card = listCards[i];
                        if (parseInt(card.dataset.id, 10) === requestedQuestionId) {
                            card.classList.add('active');
                        } else {
                            card.classList.remove('active');
                        }
                    }
                    // Load values to editor
                    document.getElementById('editContent').value = fullItem.content;
                    document.getElementById('editSource').value = fullItem.source || '';
                    document.getElementById('editAnswerMarkdown').value = fullItem.answer_markdown || '';
                    document.getElementById('editReview').value = fullItem.review || '';

                    window.hydrateTikzState(fullItem);
                    FigureLayoutState.hydrate(fullItem);
                    const allStoredImages = Array.isArray(fullItem.image_paths)
                        ? fullItem.image_paths.map(path => window.MathBankSafe.safeImageUrl(path)).filter(Boolean)
                        : [];
                    uploadedAnswerImages = window.collectAnswerImagePaths(fullItem.answer_markdown || '');
                    const hiddenTikzReferencePaths = new Set(TikzState.referencePaths());
                    uploadedImages = window.MathBankImageAssets.withoutReviewOnly(
                        allStoredImages, fullItem.content, fullItem.answer_markdown, fullItem.review
                    ).filter(path => {
                        return !uploadedAnswerImages.includes(path)
                            && !hiddenTikzReferencePaths.has(path);
                    });
                    renderIllustrationBadges();
                    if (typeof window.renderAnswerImageBadges === 'function') {
                        window.renderAnswerImageBadges();
                    }
                    if (typeof window.renderAnswerTikzAssets === 'function') {
                        window.renderAnswerTikzAssets();
                    }
                    if (typeof window.renderContentTikzAssets === 'function') {
                        window.renderContentTikzAssets();
                    }
                    
                    // Cascade bindings
                    setEditorMetadataValue(document.getElementById('editQType'), fullItem.question_type);
                    setEditorMetadataValue(document.getElementById('editDifficulty'), fullItem.difficulty);
                    if (document.getElementById('editTags')) {
                        document.getElementById('editTags').value = fullItem.tags || '';
                    }
                    
                    const compSelect = document.getElementById('editCompulsory');
                    const chapSelect = document.getElementById('editChapter');
                    const knowSelect = document.getElementById('editKnowledge');
                    
                    // In case the categories in item are not in tree yet, add them temporarily
                    // Repopulate with clean categoryTree
                    populateCategoryDropdowns();
                    
                    setEditorMetadataValue(compSelect, fullItem.category_compulsory || '');
                    compSelect.onchange();
                    setEditorMetadataValue(chapSelect, fullItem.category_chapter || '');
                    if (fullItem.category_chapter) chapSelect.disabled = false;
                    chapSelect.onchange();
                    setEditorMetadataValue(knowSelect, fullItem.category_knowledge || '');
                    if (typeof window.hydrateEditorSubKnowledge === 'function') window.hydrateEditorSubKnowledge(fullItem);
                    if (typeof window.hydrateEditorKnowledgePoints === 'function') window.hydrateEditorKnowledgePoints(fullItem);
                    
                    // Dispatch input previews or update synchronously
                    if (typeof window.updateContentPreview === 'function') {
                        window.updateContentPreview();
                    } else {
                        document.getElementById('editContent').dispatchEvent(new Event('input'));
                    }
                    if (typeof window.updateAnswerPreview === 'function') {
                        window.updateAnswerPreview();
                    } else {
                        document.getElementById('editAnswerMarkdown').dispatchEvent(new Event('input'));
                    }
                    if (typeof window.updateReviewPreview === 'function') {
                        window.updateReviewPreview();
                    } else {
                        document.getElementById('editReview').dispatchEvent(new Event('input'));
                    }
                    
                    // Render editor metadata through the single shared preview path.
                    renderEditorPaperMeta();
                    
                    // Load associated questions list and handle group selection
                    document.getElementById('editRelatedQuestion').value = '';
                    document.getElementById('editRelatedQuestionNum').value = '';
                    loadAssociatedQuestionsInList(fullItem.id);
                    
                    // Scroll editor
                    document.getElementById('editorSection').scrollTop = 0;
                    
                    // Scroll to card active or highlight in current view
                    if (!silent) {
                        if (typeof window.showBankDetail === 'function') window.showBankDetail();
                        showToast(`题目 #${fullItem.seq_num} 载入成功`);
                    }
         
                    // Backup the original loaded question state directly from the DOM!
                    backupEditorState(fullItem.id, null);
                    if (typeof window.setQuestionDetailEditAvailability === 'function') {
                        window.setQuestionDetailEditAvailability(true);
                    }
                })
                .catch(err => {
                    if (loadSequence !== questionDetailLoadSequence || err.name === 'AbortError') return;
                    console.error('Failed to load full question details:', err);
                    showToast('获取题目详情失败: ' + err.message, 'error');
                    if (typeof window.setQuestionDetailEditAvailability === 'function') {
                        window.setQuestionDetailEditAvailability(false);
                    }
                })
                .finally(() => {
                    if (loadSequence !== questionDetailLoadSequence) return;
                    questionDetailLoading = false;
                    updateQuestionSaveButtonState();
                });
        }

        window.reloadCurrentQuestionSilently = function() {
            if (!EditorState.questionId) return false;
            if (typeof window.isEditorModified === 'function' && window.isEditorModified()) {
                showToast('配置已更新；当前未保存的编辑内容已保留，保存或重新打开题目后即可同步', 'info');
                return false;
            }
            selectQuestion({
                id: EditorState.questionId,
                seq_num: EditorState.seqNum,
                created_at: EditorState.createdAt
            });
            return true;
        };

        // Save/Update Question in SQLite (returns Promise)
        function saveQuestion(skipCheck = false) {
            if (window.editorCurriculumVersion && window.activeCurriculumVersion
                    && window.editorCurriculumVersion !== window.activeCurriculumVersion) {
                showToast('教材版本已切换，请切回原版本保存，或暂存草稿后重新打开题目。', 'info');
                return Promise.resolve(false);
            }
            if (questionDetailLoading) {
                showToast('题目详情仍在加载，请稍候再保存', 'info');
                return Promise.resolve(false);
            }
            if (saveQuestionInFlight) {
                return saveQuestionInFlight;
            }
            referenceRefreshSequence += 1;
            window.QuestionReferenceState.invalidate();

            let pendingAIClassify = null;
            const saveOperation = (async () => {
                const pendingLayoutQuestionId = EditorState.questionId;
                if (pendingLayoutQuestionId && typeof window.waitForFigureLayoutWrite === 'function') {
                    await window.waitForFigureLayoutWrite(pendingLayoutQuestionId);
                    if (EditorState.questionId !== pendingLayoutQuestionId) {
                        showToast('题目编辑会话已变化，本次保存已取消。', 'info');
                        return false;
                    }
                }
                if (typeof window.syncEditorImageReferences === 'function') window.syncEditorImageReferences();
                const editorSession = EditorState.snapshot();
                const knowledgePointCapture = KnowledgePointState.capture();
                const knowledgePoints = knowledgePointCapture.labels;
                const curriculumVersion = window.activeCurriculumVersion || '';
                const content = document.getElementById('editContent').value;
                const qtype = document.getElementById('editQType').value;
                const compulsory = document.getElementById('editCompulsory').value;
                const chapter = document.getElementById('editChapter').value;
                const knowledge = document.getElementById('editKnowledge').value;
                const subKnowledge = typeof window.getEditorSubKnowledge === 'function' ? window.getEditorSubKnowledge() : [];
                const difficulty = document.getElementById('editDifficulty').value;
                const source = document.getElementById('editSource').value;
                const answerMarkdown = document.getElementById('editAnswerMarkdown').value;
                const review = document.getElementById('editReview').value;
                let relatedQuestionId = document.getElementById('editRelatedQuestion').value;
                const contentTikzAssets = Array.isArray(TikzState.contentAssets)
                    ? TikzState.contentAssets
                    : [];
                const firstContentTikzAsset = contentTikzAssets[0] || null;
                const tikzCode = firstContentTikzAsset ? firstContentTikzAsset.tikz_code : '';
                const tikzReferencePath = firstContentTikzAsset
                    ? (window.MathBankSafe.safeImageUrl(firstContentTikzAsset.reference_image_path) || '')
                    : '';
                const rawTags = document.getElementById('editTags') ? document.getElementById('editTags').value : '';
                const tags = rawTags.trim();
                const figureLayout = FigureLayoutState.snapshot();
                
                const editorModal = document.getElementById('editorSection');
                if (editorModal) editorModal.dataset.validationAttempted = 'true';
                if (typeof refreshEditorFeedback === 'function') refreshEditorFeedback();
                if (!content.trim()) {
                    if (typeof switchQuestionEditorPanel === 'function') switchQuestionEditorPanel('content');
                    document.getElementById('editContent').focus();
                    showToast('保存失败：题干内容不能为空！', 'error');
                    return false;
                }
                
                // Check if Compulsory or Chapter classifications are missing
                if (!skipCheck && (!compulsory || !chapter)) {
                    const classifyContext = captureAIClassifyContext();
                    const classifySequence = classifyRequestSequence;
                    const choice = await showMissingCompulsoryModal();
                    if (choice === 'manual') {
                        if (typeof switchQuestionEditorPanel === 'function') switchQuestionEditorPanel('classification');
                        if (!compulsory) {
                            const compSelect = document.getElementById('editCompulsory');
                            if (compSelect) {
                                compSelect.scrollIntoView({ behavior: 'smooth', block: 'center' });
                                // Add premium temporary focus highlight (using brand color ring)
                                compSelect.classList.remove('border-slate-200');
                                compSelect.classList.add('ring-2', 'ring-brand-500', 'border-brand-500');
                                setTimeout(() => {
                                    compSelect.classList.remove('ring-2', 'ring-brand-500', 'border-brand-500');
                                    compSelect.classList.add('border-slate-200');
                                }, 2500);
                                compSelect.focus();
                            }
                        } else if (!chapter) {
                            const chapSelect = document.getElementById('editChapter');
                            if (chapSelect) {
                                chapSelect.scrollIntoView({ behavior: 'smooth', block: 'center' });
                                // Add premium temporary focus highlight (using brand color ring)
                                chapSelect.classList.remove('border-slate-200');
                                chapSelect.classList.add('ring-2', 'ring-brand-500', 'border-brand-500');
                                setTimeout(() => {
                                    chapSelect.classList.remove('ring-2', 'ring-brand-500', 'border-brand-500');
                                    chapSelect.classList.add('border-slate-200');
                                }, 2500);
                                chapSelect.focus();
                            }
                        }
                    } else if (choice === 'ai') {
                        // Finish this save attempt before entering classification.
                        // Both classifier entry points correctly reject active saves.
                        pendingAIClassify = {context: classifyContext, sequence: classifySequence};
                    }
                    return false;
                }

                let duplicateDecision = {
                    allowed: true,
                    duplicateOverride: '',
                    duplicateSnapshotHash: ''
                };
                if (typeof checkEditorDuplicateBeforeSave === 'function') {
                    duplicateDecision = await checkEditorDuplicateBeforeSave(editorSession);
                    if (!duplicateDecision.allowed) return false;
                    if (!EditorState.isCurrent(editorSession)) {
                        showToast('题目编辑会话已变化，本次保存已取消。', 'info');
                        return false;
                    }
                }
                relatedQuestionId = document.getElementById('editRelatedQuestion').value;
                if (curriculumVersion && window.activeCurriculumVersion !== curriculumVersion) {
                    showToast('教材版本在保存检查期间已变化，请重新打开题目后保存。', 'info');
                    return false;
                }

                const requestBackupSnapshot = Object.freeze({
                    content: content,
                    answer_markdown: answerMarkdown,
                    review: review,
                    question_type: qtype,
                    difficulty: difficulty,
                    source: source,
                    category_compulsory: compulsory,
                    category_chapter: chapter,
                    category_knowledge: knowledge,
                    knowledge_points: knowledgePoints,
                    sub_knowledge: subKnowledge,
                    version_code: curriculumVersion,
                    sub_knowledge_by_version: typeof window.editorSubKnowledgeVersionSnapshot === 'function' ? window.editorSubKnowledgeVersionSnapshot() : {},
                    classification_by_version: typeof window.editorClassificationVersionSnapshot === 'function' ? window.editorClassificationVersionSnapshot() : {},
                    related_question_id: relatedQuestionId,
                    image_paths: JSON.stringify(Array.from(uploadedImages)),
                    tikz_code: tikzCode,
                    tikz_reference_image_path: tikzReferencePath,
                    content_tikz_assets: JSON.stringify(contentTikzAssets),
                    answer_tikz_assets: JSON.stringify(TikzState.answerAssets),
                    figure_align: figureLayout.figure_align,
                    figure_size: figureLayout.figure_size,
                    image_layouts: figureLayout.image_layouts || {},
                    figure_align_custom: figureLayout.figure_align_custom,
                    tags: rawTags
                });
                if (typeof window.editorMatchesBackupSnapshot === 'function' &&
                    !window.editorMatchesBackupSnapshot(requestBackupSnapshot)) {
                    showToast('题目在查重期间已发生变化，请重新保存。', 'info');
                    return false;
                }
                
                const formData = new FormData();
                formData.append('content', content);
                formData.append('question_type', qtype);
                formData.append('category_compulsory', compulsory);
                formData.append('category_chapter', chapter);
                formData.append('category_knowledge', knowledge);
                formData.append('knowledge_points', JSON.stringify(knowledgePoints));
                if (curriculumVersion) formData.append('expected_version_code', curriculumVersion);
                if (editorSession.questionId && EditorState.editRevision) {
                    formData.append('expected_edit_revision', EditorState.editRevision);
                }
                formData.append('difficulty', difficulty);
                formData.append('source', source);
                formData.append('answer_markdown', answerMarkdown);
                formData.append('review', review);
                formData.append('related_question_id', relatedQuestionId);
                formData.append('tikz_code', tikzCode);
                formData.append('tikz_reference_image_path', tikzReferencePath);
                formData.append('content_tikz_assets', JSON.stringify(contentTikzAssets));
                formData.append('answer_tikz_assets', JSON.stringify(TikzState.answerAssets));
                formData.append('figure_align', figureLayout.figure_align);
                formData.append('figure_size', figureLayout.figure_size);
                formData.append('image_layouts', JSON.stringify(figureLayout.image_layouts || {}));
                formData.append(
                    'figure_align_custom',
                    figureLayout.figure_align_custom ? 'true' : 'false'
                );
                formData.append('tags', tags);
                const combinedImages = typeof window.editorAssetReferences === 'function'
                    ? window.editorAssetReferences() : Array.from(new Set([
                    ...uploadedImages,
                    ...(typeof uploadedAnswerImages !== 'undefined' ? uploadedAnswerImages : []),
                    ...TikzState.referencePaths()
                ].map(path => window.MathBankSafe.safeImageUrl(path)).filter(Boolean)));
                formData.append('image_paths', JSON.stringify(combinedImages));
                if (duplicateDecision.duplicateSnapshotHash) {
                    formData.append('duplicate_snapshot_hash', duplicateDecision.duplicateSnapshotHash);
                }
                if (duplicateDecision.duplicateOverride === 'independent') {
                    formData.append('duplicate_override', 'independent');
                }
                
                let url = '/api/questions';
                let method = 'POST';
                
                if (editorSession.questionId) {
                    url = `/api/questions/${editorSession.questionId}`;
                    method = 'PUT';
                }

                try {
                    let response = await fetch(url, {
                        method: method,
                        body: formData
                    });
                    let responseData = null;
                    try {
                        responseData = await response.json();
                    } catch (parseError) {
                        responseData = null;
                    }
                    if (response.status === 409 && responseData &&
                        responseData.code === 'duplicate_review_required' &&
                        Array.isArray(responseData.candidates) && responseData.candidates.length > 0) {
                        const conflictResult = {
                            level: 'exact',
                            snapshot_hash: String(responseData.snapshot_hash || ''),
                            candidates: Array.isArray(responseData.candidates)
                                ? responseData.candidates.map(candidate => ({
                                    ...candidate,
                                    level: 'exact',
                                    score: 1,
                                    reasons: ['EXACT_TEXT'],
                                    needs_visual_review: true
                                }))
                                : [],
                            batch_matches: [],
                            needs_visual_review: true
                        };
                        const action = await openParsedDuplicateReviewModal([{
                            label: editorSession.questionId ? '当前编辑题目' : '当前待录入题目',
                            result: conflictResult
                        }], 'single');
                        if (action !== 'independent') return false;
                        if (!window.editorMatchesBackupSnapshot(requestBackupSnapshot)) {
                            showToast('题目在复核期间已发生变化，请重新保存。', 'info');
                            return false;
                        }
                        formData.set('duplicate_snapshot_hash', String(responseData.snapshot_hash || ''));
                        formData.set('duplicate_override', 'independent');
                        response = await fetch(url, { method: method, body: formData });
                        try {
                            responseData = await response.json();
                        } catch (parseError) {
                            responseData = null;
                        }
                    }
                    if (!response.ok) {
                        throw new Error(questionSaveErrorMessage(responseData, `服务器返回错误 HTTP ${response.status}`));
                    }

                    const data = responseData;
                    if (data?.status === 'success') {
                        referenceRefreshSequence += 1;
                        if (data.warning) {
                            showToast(String(data.warning), 'warning');
                        } else {
                            showToast(editorSession.questionId ? '题目已成功更新！' : '题目已成功保存！');
                        }
                        const editorSessionStillCurrent = EditorState.isCurrent(editorSession);
                        if (editorSessionStillCurrent && typeof EditorState.acknowledgeRevision === 'function') {
                            EditorState.acknowledgeRevision(editorSession, data.question.edit_revision);
                        }
                        const requestStillVisible = editorSessionStillCurrent &&
                            window.editorMatchesBackupSnapshot(requestBackupSnapshot);
                        const mappedBackupSnapshot = window.MathBankImageAssets
                            ? window.MathBankImageAssets.mapRecord(requestBackupSnapshot,
                                window.MathBankImageAssets.normalizeMap(data.asset_path_map))
                            : requestBackupSnapshot;
                        const savedKnowledgePoints = Array.isArray(data.question.knowledge_points)
                            ? data.question.knowledge_points : knowledgePoints;
                        const savedBackupSnapshot = {...mappedBackupSnapshot, knowledge_points: savedKnowledgePoints};
                        if (editorSessionStillCurrent) KnowledgePointState.acknowledge(knowledgePointCapture, savedKnowledgePoints);
                        if (editorSessionStillCurrent && typeof applyEditorAssetPathMap === 'function') {
                            applyEditorAssetPathMap(data.asset_path_map, editorSession);
                        }

                        // Never clear OCR or overwrite fields belonging to a newer
                        // edit/switch that happened after this request started.
                        if (requestStillVisible) {
                            clearContentOcrPreview();
                            clearOcrPreview();
                        }

                        // A save confirms only this curriculum's mirror. Keep a
                        // linked draft while another version still has changes.
                        {
                            let drafts = getLocalStorageDrafts();
                            const draft = drafts.find(d => d.id === editorSession.draftId);
                            const version = requestBackupSnapshot.version_code;
                            const versionPaths = {...(draft?.sub_knowledge_by_version || {}), ...(requestBackupSnapshot.sub_knowledge_by_version || {})};
                            const savedPaths = {...(draft?.saved_sub_knowledge_by_version || originalQuestionState?.sub_knowledge_by_version || {}),
                                ...(version ? {[version]: subKnowledge} : {})};
                            const remaining = typeof window.subKnowledgeSignature === 'function'
                                ? Object.keys(versionPaths).filter(code => window.subKnowledgeSignature(versionPaths[code]) !== window.subKnowledgeSignature(savedPaths[code])) : [];
                            if (remaining.length) {
                                const retainedId = draft?.id || ('draft-' + Date.now());
                                const retained = {...(draft || {}), ...data.question, id: retainedId, isDraft: true,
                                    saved_question_id: data.question.id, version_code: version,
                                    sub_knowledge_by_version: versionPaths, saved_sub_knowledge_by_version: savedPaths,
                                    classification_by_version: {...(draft?.classification_by_version || {}), ...(requestBackupSnapshot.classification_by_version || {})},
                                    pending_sub_knowledge_versions: remaining, updated_at: new Date().toISOString()};
                                if (draft) drafts = drafts.map(item => item.id === draft.id ? retained : item);
                                else drafts.unshift(retained);
                                showToast(`当前版本已入库；草稿保留了 ${remaining.join('、')} 版本的未入库细分，请切换对应教材版本后继续保存。`, 'info');
                            } else drafts = drafts.filter(d => d.id !== editorSession.draftId);
                            setLocalStorageDrafts(drafts);
                            updateDraftCountBadge();
                            if (EditorState.draftId === editorSession.draftId) {
                                EditorState.clearDraft();
                            }
                        }

                        // Reload list, dropdown, and autocomplete selectors
                        loadQuestions();
                        loadCategories();

                        if (!editorSession.questionId && editorSessionStillCurrent) {
                            // The POST response already contains the complete saved
                            // question. Commit only its identity and saved baseline;
                            // never start a second detail request that could overwrite
                            // input typed after the POST response arrived.
                            EditorState.useQuestion(data.question);
                            backupEditorState(data.question.id, null, savedBackupSnapshot);
                            document.getElementById('editorTitle').textContent = '编辑数学题';
                            if (!requestStillVisible) {
                                showToast('题目已保存；保存后继续输入的内容仍待再次保存', 'info');
                            }
                        } else if (editorSessionStillCurrent) {
                            backupEditorState(data.question.id, null, savedBackupSnapshot);
                            window.QuestionReferenceState.hydrate(data.question);
                        }
                        if (editorSessionStillCurrent) {
                            updateEditorReferencePreviews();
                            refreshRelatedDropdown(relatedQuestionId, { expectedValue: relatedQuestionId });
                            if (typeof window.setQuestionDetailEditAvailability === 'function') {
                                window.setQuestionDetailEditAvailability(true);
                            }
                            const editorDialog = document.getElementById('editorSection');
                            if (editorDialog) {
                                delete editorDialog.dataset.newQuestionMode;
                                delete editorDialog.dataset.returnQuestionId;
                            }
                        }
                        return true;
                    } else {
                        showToast('保存题目失败: ' + questionSaveErrorMessage(data, '服务器未确认保存结果'), 'error');
                        return false;
                    }
                } catch (err) {
                    showToast('保存数据出错: ' + err.message, 'error');
                    return false;
                }
            })();

            saveQuestionInFlight = saveOperation.finally(() => {
                saveQuestionInFlight = null;
                updateQuestionSaveButtonState();
                window.refreshCurrentQuestionReferences();
            });
            updateQuestionSaveButtonState();
            return saveQuestionInFlight.then(result => {
                if (pendingAIClassify && !saveQuestionInFlight
                        && pendingAIClassify.sequence === classifyRequestSequence
                        && isAIClassifyContextCurrent(pendingAIClassify.context)) {
                    openClassifyModal();
                    runAIClassify();
                }
                return result;
            });
        }

        function questionSaveErrorMessage(data, fallback) {
            const detail = data?.detail;
            if (typeof detail === 'string' && detail.trim()) return detail;
            if (typeof detail?.message === 'string' && detail.message.trim()) return detail.message;
            if (Array.isArray(detail)) {
                const messages = detail.map(issue => {
                    if (typeof issue?.msg !== 'string' || !issue.msg.trim()) return '';
                    const field = Array.isArray(issue.loc) ? issue.loc.slice(1).join('.') : '';
                    return field ? `${field}：${issue.msg}` : issue.msg;
                }).filter(Boolean);
                if (messages.length) return messages.join('；');
            }
            return typeof data?.message === 'string' && data.message.trim() ? data.message : fallback;
        }

        // AI classification modal handlers
        let temporaryClassifyData = null;
        let temporaryClassifyQuestionType = null;
        let temporaryClassifyContext = null;
        let temporaryClassifyKnowledgePoints = [];
        let classifyRequestSequence = 0;
        let classifyRequestController = null;
        let classifyRefineInFlight = false;
        let classifyRefineLockedControls = [];

        function captureAIClassifyContext() {
            const fields = ['editContent', 'editAnswerMarkdown', 'editReview', 'editQType',
                'editCompulsory', 'editChapter', 'editKnowledge'];
            return {points: KnowledgePointState.capture(), version: window.activeCurriculumVersion || '',
                fields: fields.map(id => [id, String(document.getElementById(id)?.value || '')])};
        }

        function isAIClassifyContextCurrent(context) {
            return Boolean(context) && !context.serverVersionConflict && KnowledgePointState.isCurrent(context.points)
                && context.version === (window.activeCurriculumVersion || '')
                && context.fields.every(([id, value]) => String(document.getElementById(id)?.value || '') === value);
        }

        function renderClassifyKnowledgePoints(data) {
            const host = document.getElementById('classifyKnowledgePoints');
            if (!host) return;
            host.replaceChildren();
            const existing = new Map(temporaryClassifyContext.points.labels.map(item => [item.code, item]));
            const suggestions = KnowledgePointState.normalize(data.knowledge_points);
            temporaryClassifyKnowledgePoints = suggestions
                .filter(item => !existing.has(item.code)).map(item => ({...item, status: 'confirmed'}));
            const differences = suggestions.filter(item => existing.has(item.code)
                && ['role', 'evidence', 'evidence_source', 'reason'].some(key =>
                    String(item[key] || '') !== String(existing.get(item.code)[key] || '')));
            const differenceNotice = document.getElementById('classifyExistingPointDifferences');
            if (differenceNotice) {
                differenceNotice.textContent = differences.length
                    ? `AI 对 ${differences.map(item => existing.get(item.code).name || item.name || item.code).join('、')} 的主辅作用或依据有不同建议。已有标注全部保留，可在知识点标签中人工复核。`
                    : '';
                differenceNotice.classList.toggle('hidden', !differences.length);
            }
            if (!temporaryClassifyKnowledgePoints.length) {
                host.append(knowledgePointNode('p', existing.size ? '没有新增知识点，已有知识点保持原样。' : '未识别到可靠的知识点，可稍后手动选择。', 'text-slate-500'));
            }
            temporaryClassifyKnowledgePoints.forEach(item => {
                const row = knowledgePointNode('div', '', 'rounded-lg border border-slate-200 p-2 space-y-1');
                const label = knowledgePointNode('label', '', 'flex items-center gap-2');
                const include = document.createElement('input'); include.type = 'checkbox'; include.checked = true;
                include.addEventListener('change', () => {
                    if (classifyRefineInFlight) {
                        include.checked = item.classification_selected !== false;
                        return;
                    }
                    item.classification_selected = include.checked;
                    updateClassifyPointsApplyEnabled();
                });
                label.append(include, knowledgePointNode('span', item.name || item.code));
                const role = document.createElement('select'); role.className = 'glass-select text-[11px]';
                role.setAttribute('aria-label', (item.name || item.code) + '考查作用');
                [['main', '主要考查'], ['auxiliary', '辅助涉及']].forEach(([value, text]) => {
                    const option = knowledgePointNode('option', text); option.value = value; role.append(option);
                });
                role.value = item.role; role.addEventListener('change', () => {
                    if (classifyRefineInFlight) { role.value = item.role; return; }
                    item.role = role.value;
                });
                label.append(role); row.append(label);
                if (item.evidence || item.reason) {
                    const details = document.createElement('details'); details.className = 'text-[11px] text-slate-500';
                    details.append(knowledgePointNode('summary', '查看依据'));
                    if (typeof item.evidence === 'string') details.append(knowledgePointNode('p', item.evidence));
                    if (typeof item.reason === 'string') details.append(knowledgePointNode('p', item.reason));
                    row.append(details);
                }
                host.append(row);
            });
            const warnings = document.getElementById('classifyKnowledgePointWarnings');
            if (warnings) warnings.textContent = (Array.isArray(data.knowledge_point_warnings) ? data.knowledge_point_warnings : [])
                .filter(item => typeof item === 'string').join('\n');
            updateClassifyPointsApplyEnabled();
        }

        function updateClassifyPointsApplyEnabled() {
            const button = document.getElementById('classifyPointsApplyButton');
            if (!button) return;
            const enabled = Boolean(temporaryClassifyData)
                && !classifyRefineInFlight
                && isAIClassifyContextCurrent(temporaryClassifyContext)
                && temporaryClassifyKnowledgePoints.some(item => item.classification_selected !== false);
            button.disabled = !enabled;
            button.setAttribute('aria-disabled', enabled ? 'false' : 'true');
        }

        function setClassifyApplyEnabled(enabled) {
            const applyBtn = document.getElementById('classifyApplyButton');
            if (!applyBtn) return;
            enabled = enabled && !classifyRefineInFlight && Boolean(temporaryClassifyData)
                && isAIClassifyContextCurrent(temporaryClassifyContext) && temporaryClassifyData.placement_valid !== false;
            applyBtn.disabled = !enabled;
            applyBtn.setAttribute('aria-disabled', enabled ? 'false' : 'true');
        }

        function refreshClassifyRefineControls() {
            const mode = temporaryClassifyData?.classification_diagnostics?.policy?.mode;
            const current = isAIClassifyContextCurrent(temporaryClassifyContext);
            const button = document.getElementById('classifyRefineButton');
            if (button) {
                const visible = Boolean(temporaryClassifyData) && mode === 'quick';
                button.classList.toggle('hidden', !visible);
                button.disabled = !visible || !current || classifyRefineInFlight;
                button.setAttribute('aria-disabled', button.disabled ? 'true' : 'false');
                button.setAttribute('aria-busy', classifyRefineInFlight ? 'true' : 'false');
                button.textContent = classifyRefineInFlight ? '精细复核中…' : '本题精细复核';
            }
            const cancel = document.getElementById('classifyRefineCancelButton');
            if (cancel) cancel.classList.toggle('hidden', !classifyRefineInFlight);
            const label = document.getElementById('classifyResultMode');
            if (label) label.textContent = !temporaryClassifyData ? ''
                : temporaryClassifyContext?.serverVersionConflict ? '教材版本已变化，快速建议仅供参照；请重载目录'
                : !current ? '当前建议已失效，请重新分析'
                : classifyRefineInFlight ? '精细复核中，当前保留快速建议'
                : mode === 'quick' ? '本次结果：快速'
                : mode === 'precise' ? '本次结果：精细' : '本次分类建议';
            const aiButton = document.getElementById('classifyAIButton');
            if (aiButton) {
                aiButton.disabled = classifyRefineInFlight || Boolean(temporaryClassifyContext?.serverVersionConflict
                    && temporaryClassifyContext.version === (window.activeCurriculumVersion || ''));
                if (temporaryClassifyData && !current) aiButton.classList.remove('hidden');
            }
            if (!current) {
                setClassifyApplyEnabled(false);
                updateClassifyPointsApplyEnabled();
            } else if (temporaryClassifyData) {
                setClassifyApplyEnabled(temporaryClassifyData.question_form !== 'choice'
                    || Boolean(temporaryClassifyQuestionType));
                updateClassifyPointsApplyEnabled();
            }
        }

        function restoreClassifyResultActions() {
            const current = Boolean(temporaryClassifyData) && isAIClassifyContextCurrent(temporaryClassifyContext);
            setClassifyApplyEnabled(current && (temporaryClassifyData.question_form !== 'choice'
                || Boolean(temporaryClassifyQuestionType)));
            updateClassifyPointsApplyEnabled();
            refreshClassifyRefineControls();
        }

        function lockClassifyRefinePreview() {
            const host = document.getElementById('classifyKnowledgePoints');
            const controls = Array.from(host?.querySelectorAll?.('input, select') || [])
                .map(node => ({node, disabled: Boolean(node.disabled), id: ''}));
            ['classifySingleChoiceBtn', 'classifyMultiChoiceBtn'].forEach(id => {
                const node = document.getElementById(id);
                if (node) controls.push({node, disabled: Boolean(node.disabled), id});
            });
            classifyRefineLockedControls = controls;
            controls.forEach(({node}) => { node.disabled = true; });
        }

        function unlockClassifyRefinePreview({freshResult = false} = {}) {
            classifyRefineLockedControls.forEach(({node, disabled, id}) => {
                node.disabled = disabled;
                // A failed/cancelled preview regains its original flags;
                // a valid new preview gets normal choice controls.
                if (id) {
                    const current = document.getElementById(id);
                    if (current) current.disabled = freshResult ? false : disabled;
                }
            });
            classifyRefineLockedControls = [];
        }

        function resetClassifiedChoiceType() {
            temporaryClassifyQuestionType = null;
            ['classifySingleChoiceBtn', 'classifyMultiChoiceBtn'].forEach(id => {
                const button = document.getElementById(id);
                if (!button) return;
                button.setAttribute('aria-checked', 'false');
            });
        }

        function selectClassifiedChoiceType(questionType) {
            if (classifyRefineInFlight) return;
            if (questionType !== 'single_choice' && questionType !== 'multi_choice') return;
            temporaryClassifyQuestionType = questionType;
            const selectedId = questionType === 'single_choice'
                ? 'classifySingleChoiceBtn'
                : 'classifyMultiChoiceBtn';
            ['classifySingleChoiceBtn', 'classifyMultiChoiceBtn'].forEach(id => {
                const button = document.getElementById(id);
                if (!button) return;
                const selected = id === selectedId;
                button.setAttribute('aria-checked', selected ? 'true' : 'false');
            });
            setClassifyApplyEnabled(true);
        }

        function openClassifyModal() {
            if (questionDetailLoading || saveQuestionInFlight) return;
            classifyRequestSequence += 1;
            if (classifyRequestController) classifyRequestController.abort();
            classifyRequestController = null;
            unlockClassifyRefinePreview();
            classifyRefineInFlight = false;
            const modal = document.getElementById('aiClassifyModal');
            modal.dataset.classifyOpen = 'true';
            modal.classList.remove('hidden');
            window.MathBankModal.open(modal, { onEscape: closeClassifyModal });
            
            // Reset modal states
            document.getElementById('classifyLoading').classList.add('hidden');
            document.getElementById('classifyResult').classList.add('hidden');
            document.getElementById('classifyAIButton').classList.remove('hidden');
            document.getElementById('classifyApplyButton').classList.add('hidden');
            document.getElementById('classifyPointsApplyButton')?.classList.add('hidden');
            document.getElementById('choiceTypeConfirm').classList.add('hidden');
            document.getElementById('unknownQuestionFormNotice').classList.add('hidden');
            temporaryClassifyData = null;
            temporaryClassifyContext = null;
            temporaryClassifyKnowledgePoints = [];
            ['classifyPlacementNotice', 'classifyExistingPointDifferences'].forEach(id => {
                const notice = document.getElementById(id);
                if (notice) { notice.textContent = ''; notice.classList.add('hidden'); }
            });
            updateClassifyPointsApplyEnabled();
            resetClassifiedChoiceType();
            setClassifyApplyEnabled(true);
            refreshClassifyRefineControls();
            ['editContent', 'editAnswerMarkdown', 'editReview', 'editQType', 'editCompulsory', 'editChapter', 'editKnowledge']
                .forEach(id => ['input', 'change'].forEach(event =>
                    document.getElementById(id)?.addEventListener(event, refreshClassifyRefineControls)));
            
            setTimeout(() => {
                modal.classList.remove('opacity-0');
                modal.querySelector('div').classList.remove('scale-95');
                modal.querySelector('div').classList.add('scale-100');
            }, 50);
        }

        function closeClassifyModal() {
            classifyRequestSequence += 1;
            if (classifyRequestController) classifyRequestController.abort();
            classifyRequestController = null;
            unlockClassifyRefinePreview();
            classifyRefineInFlight = false;
            temporaryClassifyData = null;
            temporaryClassifyContext = null;
            temporaryClassifyKnowledgePoints = [];
            updateClassifyPointsApplyEnabled();
            refreshClassifyRefineControls();
            const modal = document.getElementById('aiClassifyModal');
            delete modal.dataset.classifyOpen;
            window.MathBankModal.close(modal);
            modal.classList.add('opacity-0');
            modal.querySelector('div').classList.remove('scale-100');
            modal.querySelector('div').classList.add('scale-95');
            setTimeout(() => {
                if (!modal.dataset.classifyOpen) modal.classList.add('hidden');
            }, 300);
        }

        function runAIClassify() {
            return requestAIClassify();
        }

        function refineAIClassify() {
            if (classifyRefineInFlight || temporaryClassifyData?.classification_diagnostics?.policy?.mode !== 'quick'
                    || !isAIClassifyContextCurrent(temporaryClassifyContext)) {
                refreshClassifyRefineControls();
                return Promise.resolve(false);
            }
            return requestAIClassify({quality: 'precise', preserveResult: true});
        }

        function cancelAIClassifyRefinement() {
            if (!classifyRefineInFlight) return;
            classifyRequestSequence += 1;
            if (classifyRequestController) classifyRequestController.abort();
            classifyRequestController = null;
            unlockClassifyRefinePreview();
            classifyRefineInFlight = false;
            document.getElementById('classifyLoading').classList.add('hidden');
            restoreClassifyResultActions();
            document.getElementById('classifyResultMode')?.focus?.({preventScroll: true});
            showToast('已停止等待精细复核，快速建议已保留；不会自动重发请求。', 'info');
        }

        function requestAIClassify({quality = null, preserveResult = false} = {}) {
            const content = document.getElementById('editContent').value;
            const modal = document.getElementById('aiClassifyModal');
            if (classifyRefineInFlight || questionDetailLoading || saveQuestionInFlight || !modal?.dataset.classifyOpen) return Promise.resolve(false);
            if (temporaryClassifyContext?.serverVersionConflict
                    && temporaryClassifyContext.version === (window.activeCurriculumVersion || '')) {
                showToast('教材版本已变化，请重新载入目录后再分析；旧建议仅供参照。', 'info');
                return Promise.resolve(false);
            }
            if (!content.trim()) { showToast('请先输入题干再进行 AI 分类。', 'info'); return Promise.resolve(false); }
            if (classifyRequestController) classifyRequestController.abort();
            const sequence = ++classifyRequestSequence;
            const context = preserveResult ? temporaryClassifyContext : captureAIClassifyContext();
            if (preserveResult && (!isAIClassifyContextCurrent(context)
                    || temporaryClassifyData?.classification_diagnostics?.policy?.mode !== 'quick')) return Promise.resolve(false);
            classifyRequestController = new AbortController();
            classifyRefineInFlight = preserveResult;
            if (!preserveResult) {
                temporaryClassifyData = null;
                temporaryClassifyContext = context;
                temporaryClassifyKnowledgePoints = [];
            } else lockClassifyRefinePreview();
            updateClassifyPointsApplyEnabled();
            const loading = document.getElementById('classifyLoading');
            const resultBox = document.getElementById('classifyResult');
            const aiBtn = document.getElementById('classifyAIButton');
            const applyBtn = document.getElementById('classifyApplyButton');
            
            loading.classList.remove('hidden');
            const loadingText = document.getElementById('classifyLoadingText');
            if (loadingText) loadingText.textContent = preserveResult
                ? '正在精细复核当前题，快速建议仍保留；可能增加耗时与用量。'
                : '正在分析题型、教材定位与知识点...';
            aiBtn.classList.add('hidden');
            if (!preserveResult) {
                resultBox.classList.add('hidden');
                applyBtn.classList.add('hidden');
                document.getElementById('classifyPointsApplyButton')?.classList.add('hidden');
            }
            setClassifyApplyEnabled(false);
            refreshClassifyRefineControls();
            
            const formData = new FormData();
            formData.append('content', content);
            formData.append('answer_markdown', document.getElementById('editAnswerMarkdown').value);
            formData.append('review_markdown', document.getElementById('editReview').value);
            if (context.version) formData.append('expected_version_code', context.version);
            if (quality) formData.append('quality', quality);
            
            return fetch('/api/ai/classify', {
                method: 'POST',
                body: formData,
                signal: classifyRequestController.signal
            })
            .then(r => {
                if (sequence !== classifyRequestSequence || !modal.dataset.classifyOpen) return null;
                if (preserveResult && r.status === 409) {
                    context.serverVersionConflict = true;
                    throw new Error('教材版本已变化，请重新载入目录后再分析；旧建议仅供参照。');
                }
                if (preserveResult && r.ok === false) throw new Error('精细复核请求未成功，请保留快速建议。');
                return r.json();
            })
            .then(data => {
                if (sequence !== classifyRequestSequence || !modal.dataset.classifyOpen) return false;
                loading.classList.add('hidden');
                if (!isAIClassifyContextCurrent(context) || (data.version_code && data.version_code !== context.version)) {
                    aiBtn.classList.remove('hidden');
                    if (!preserveResult) temporaryClassifyData = null;
                    showToast('题目或知识点已修改，本次分析结果未应用，请重新分析。', 'info');
                    return false;
                }
                if (preserveResult && (data.status !== 'success'
                        || data.classification_diagnostics?.policy?.mode !== 'precise'
                        || (context.version && data.version_code !== context.version)
                        || !['compulsory', 'chapter', 'knowledge'].every(key => typeof data[key] === 'string')
                        || !['choice', 'fill_in_blank', 'detailed_answer', 'unknown'].includes(data.question_form)
                        || typeof data.placement_valid !== 'boolean'
                        || !Array.isArray(data.knowledge_points))) {
                    showToast('精细复核未返回有效的精细结果，快速建议已保留。' + (data.message || ''), 'warning');
                    return false;
                }
                
                if (data.status === 'success') {
                    const previous = preserveResult ? {data: temporaryClassifyData, context: temporaryClassifyContext,
                        points: temporaryClassifyKnowledgePoints, questionType: temporaryClassifyQuestionType,
                        nodes: Array.from(resultBox.childNodes || [])} : null;
                    try {
                        // Keep actual quick nodes (and their selection listeners)
                        // detached until the entire precise preview renders. Any
                        // render failure restores the original usable preview.
                        if (previous) resultBox.replaceChildren(...previous.nodes.map(node => node.cloneNode(true)));
                        temporaryClassifyData = data;
                        renderClassifyKnowledgePoints(data);
                        document.getElementById('recCompulsory').textContent = data.compulsory || '未可靠定位';
                        document.getElementById('recChapter').textContent = data.chapter || '未可靠定位';
                        const recKnowledge = document.getElementById('recKnowledge');
                        if (recKnowledge) recKnowledge.textContent = data.knowledge
                            || (data.placement_valid === false ? '未可靠定位' : '整章定位（待细分）');
                        const placementNotice = document.getElementById('classifyPlacementNotice');
                        if (placementNotice) {
                            placementNotice.textContent = data.placement_valid === false
                                ? '教材位置未能可靠确定，原教材和题型保持不变。可以只应用所选知识点。'
                                : data.classification_review?.required === true
                                    ? '教材定位仍有待核对项，请检查推荐位置；也可以只应用所选知识点。' : '';
                            placementNotice.classList.toggle('hidden', !placementNotice.textContent);
                        }
                        const formLabels = {
                            'choice': '选择题',
                            'fill_in_blank': '填空题',
                            'detailed_answer': '解答题',
                            'unknown': '待手动确认'
                        };
                        const questionForm = formLabels[data.question_form] ? data.question_form : 'unknown';
                        document.getElementById('recQuestionForm').textContent = formLabels[questionForm];
                        document.getElementById('recQuestionFormSource').textContent = data.question_form_source === 'structure'
                            ? '结构规则识别'
                            : 'AI 建议';

                        const choiceConfirm = document.getElementById('choiceTypeConfirm');
                        const unknownNotice = document.getElementById('unknownQuestionFormNotice');
                        choiceConfirm.classList.toggle('hidden', questionForm !== 'choice' || data.placement_valid === false);
                        unknownNotice.classList.toggle('hidden', questionForm !== 'unknown');
                        resetClassifiedChoiceType();

                        if (questionForm === 'fill_in_blank') {
                            temporaryClassifyQuestionType = 'fill_in_blank';
                            setClassifyApplyEnabled(true);
                        } else if (questionForm === 'detailed_answer') {
                            temporaryClassifyQuestionType = 'detailed_answer';
                            setClassifyApplyEnabled(true);
                        } else if (questionForm === 'choice') {
                            setClassifyApplyEnabled(false);
                        } else {
                            setClassifyApplyEnabled(true);
                        }

                        resultBox.classList.remove('hidden');
                        applyBtn.classList.remove('hidden');
                        document.getElementById('classifyPointsApplyButton')?.classList.remove('hidden');
                        classifyRefineInFlight = false;
                        unlockClassifyRefinePreview({freshResult: true});
                        refreshClassifyRefineControls();
                    } catch (error) {
                        if (previous) {
                            temporaryClassifyData = previous.data;
                            temporaryClassifyContext = previous.context;
                            temporaryClassifyKnowledgePoints = previous.points;
                            temporaryClassifyQuestionType = previous.questionType;
                            classifyRefineInFlight = true;
                            resultBox.replaceChildren(...previous.nodes);
                        }
                        throw error;
                    }
                } else {
                    showToast(data.message || 'AI 智能分类分析失败！', 'error');
                    aiBtn.classList.remove('hidden');
                }
            })
            .catch(err => {
                if (err.name === 'AbortError' || sequence !== classifyRequestSequence || !modal.dataset.classifyOpen) return false;
                loading.classList.add('hidden');
                if (!preserveResult) aiBtn.classList.remove('hidden');
                showToast(preserveResult ? '精细复核未完成，快速建议已保留：' + err : 'AI 分类出错: ' + err, 'error');
            })
            .finally(() => {
                if (sequence !== classifyRequestSequence || !modal.dataset.classifyOpen) return;
                classifyRequestController = null;
                classifyRefineInFlight = false;
                unlockClassifyRefinePreview();
                loading.classList.add('hidden');
                restoreClassifyResultActions();
                if (preserveResult) document.getElementById('classifyResultMode')?.focus?.({preventScroll: true});
            });
        }

        function canApplyClassifyRecommendation() {
            if (classifyRefineInFlight || !temporaryClassifyData || questionDetailLoading || saveQuestionInFlight) return false;
            if (!isAIClassifyContextCurrent(temporaryClassifyContext)) {
                if (!temporaryClassifyContext?.serverVersionConflict) temporaryClassifyData = null;
                setClassifyApplyEnabled(false);
                updateClassifyPointsApplyEnabled();
                refreshClassifyRefineControls();
                document.getElementById('classifyAIButton').classList.remove('hidden');
                showToast('题目或知识点已修改，请重新分析后再采用。', 'info');
                return false;
            }
            return true;
        }

        function selectedClassifyKnowledgePoints() {
            return temporaryClassifyKnowledgePoints.filter(item => item.classification_selected !== false)
                .map(({classification_selected, ...item}) => item);
        }

        function applyClassifyKnowledgePointsOnly() {
            if (!canApplyClassifyRecommendation()) return;
            const additions = selectedClassifyKnowledgePoints();
            if (!additions.length) return;
            if (!KnowledgePointState.mergeSuggestions(temporaryClassifyContext.points, additions)) return;
            closeClassifyModal();
            showToast('所选知识点已应用，题目仍待保存。');
        }

        function applyClassifyRecommendation() {
            if (!canApplyClassifyRecommendation()) return;
            if (temporaryClassifyData.placement_valid === false) {
                showToast('教材位置未能可靠确定，请只应用知识点或人工核对教材位置。', 'info');
                return;
            }
            if (temporaryClassifyData.question_form === 'choice' && !temporaryClassifyQuestionType) {
                showToast('请先确认此题是单选题还是多选题！', 'error');
                return;
            }
            
            const compSelect = document.getElementById('editCompulsory');
            const chapSelect = document.getElementById('editChapter');
            const knowSelect = document.getElementById('editKnowledge');
            const qtypeSelect = document.getElementById('editQType');
            
            const comp = temporaryClassifyData.compulsory;
            const chap = temporaryClassifyData.chapter;
            
            // Ensure nodes exist in local dictionary structure
            if (!categoryTree[comp]) {
                categoryTree[comp] = {};
            }
            if (!categoryTree[comp][chap]) {
                categoryTree[comp][chap] = [];
            }
            
            populateCategoryDropdowns();
            
            compSelect.value = comp;
            compSelect.onchange();
            chapSelect.value = chap;
            chapSelect.onchange();
            knowSelect.value = temporaryClassifyData.knowledge || '';

            const additions = selectedClassifyKnowledgePoints();
            KnowledgePointState.mergeSuggestions(temporaryClassifyContext.points, additions);

            if (temporaryClassifyQuestionType && qtypeSelect) {
                qtypeSelect.value = temporaryClassifyQuestionType;
                qtypeSelect.dispatchEvent(new Event('change', { bubbles: true }));
            }
            
            closeClassifyModal();
            showToast('教材、题型及所选知识点已应用。');
            
            const classifiedSession = EditorState.snapshot();
            const classifiedContext = captureAIClassifyContext();
            const classifiedSequence = classifyRequestSequence;
            // Save only the editor session in which the teacher applied the result.
            setTimeout(() => {
                if (EditorState.isCurrent(classifiedSession)
                        && classifiedSequence === classifyRequestSequence
                        && isAIClassifyContextCurrent(classifiedContext)) saveQuestion(true);
            }, 250);
        }

        window.selectClassifiedChoiceType = selectClassifiedChoiceType;
        window.applyClassifyKnowledgePointsOnly = applyClassifyKnowledgePointsOnly;

        // Delete Question
        function confirmQuestionDeletion(impact, trigger, changed) {
            return new Promise(resolve => {
                const modal = document.createElement('div');
                modal.id = 'questionDeleteModal';
                modal.className = 'fixed inset-0 z-50 flex items-center justify-center bg-slate-900/50 p-4';
                modal.setAttribute('aria-labelledby', 'questionDeleteTitle');
                modal.setAttribute('aria-describedby', 'questionDeleteDescription');
                modal.innerHTML = `
                    <div class="glass-modal flex max-h-full w-full max-w-lg flex-col rounded-2xl text-slate-800 dark:text-slate-100">
                        <h2 id="questionDeleteTitle" class="px-5 pt-4 text-base font-semibold">删除题目</h2>
                        <div role="region" aria-label="删题影响" tabindex="0" class="min-h-0 space-y-3 overflow-y-auto px-5 py-3 text-sm">
                            <p id="questionDeleteDescription">确认后，这道题将从题库移除。</p>
                            <p data-impact-changed class="hidden font-medium text-amber-800 dark:text-amber-300">删题影响已变化，请核对更新后的内容。</p>
                            <p data-impact-summary></p>
                            <ul data-impact-papers class="space-y-2"></ul>
                        </div>
                        <div class="flex shrink-0 justify-end gap-2 border-t border-slate-200 px-5 py-3 dark:border-slate-700">
                            <button type="button" data-modal-close class="glass-btn min-h-[44px] px-4 py-2 text-sm">取消</button>
                            <button type="button" data-confirm-delete class="glass-btn-danger min-h-[44px] px-4 py-2 text-sm">确认删除</button>
                        </div>
                    </div>`;
                if (impact.seq_num != null) {
                    modal.querySelector('h2').textContent = `删除题库第 ${impact.seq_num} 题`;
                }
                modal.querySelector('[data-impact-changed]').classList.toggle('hidden', !changed);
                modal.querySelector('[data-impact-summary]').textContent =
                    `影响 ${impact.papers.length} 份已保存试卷，${impact.referencing_question_count} 道题引用此题（共 ${impact.reference_count} 处）。`;
                const list = modal.querySelector('[data-impact-papers]');
                impact.papers.forEach(paper => {
                    const item = document.createElement('li');
                    item.className = 'break-words rounded-lg bg-slate-100 px-3 py-2 dark:bg-slate-800';
                    const title = document.createElement('strong');
                    title.textContent = paper.title || '未命名试卷';
                    const details = document.createElement('div');
                    const questions = paper.questions.map(({number, position, score}) =>
                        `${number == null ? `卷内条目 ${position}` : `第 ${number} 题`}（${score} 分）`
                    );
                    const total = paper.total_before == null ? `${paper.total_after}` : `${paper.total_before} → ${paper.total_after}`;
                    details.textContent = `移除${questions.join('、')}，总分 ${total} 分。`;
                    item.append(title, details);
                    list.append(item);
                });
                const finish = confirmed => {
                    window.MathBankModal.close(modal);
                    modal.remove();
                    resolve(confirmed);
                };
                modal.querySelector('[data-modal-close]').onclick = () => finish(false);
                modal.querySelector('[data-confirm-delete]').onclick = () => finish(true);
                document.body.append(modal);
                window.MathBankModal.open(modal, {onEscape: () => finish(false), returnFocus: () => trigger});
            });
        }

        async function loadQuestionDeleteImpact(endpoint) {
            const controller = new AbortController();
            const timeout = setTimeout(() => controller.abort(), MathBankTimeouts.QUERY_MS);
            try {
                const response = await fetch(`${endpoint}/delete-impact`, {signal: controller.signal});
                const impact = await response.json();
                if (!response.ok) throw new Error(impact.detail || '删题影响查询失败');
                return impact;
            } finally {
                clearTimeout(timeout);
            }
        }

        let questionDeletionPending = false;
        async function deleteQuestion(id) {
            if (questionDeletionPending || blockEditorSessionChangeWhileSaving()) return;
            questionDeletionPending = true;
            const endpoint = `/api/questions/${id}`;
            const trigger = document.activeElement;
            let changed = false;
            try {
                while (true) {
                    const impact = await loadQuestionDeleteImpact(endpoint);
                    if (!await confirmQuestionDeletion(impact, trigger, changed)) return;
                    if (blockEditorSessionChangeWhileSaving()) return;

                    const response = await fetch(endpoint, {
                        method: 'DELETE',
                        headers: {'X-Question-Delete-Revision': impact.revision},
                    });
                    if (response.status === 409) {
                        changed = true;
                        continue;
                    }
                    const data = await response.json();
                    if (!response.ok || data.status !== 'success') {
                        throw new Error(data.detail || data.message || '删除请求失败');
                    }
                    showToast('题目已成功删除！');
                    if (EditorState.questionId === id) {
                        startNewQuestion();
                    } else {
                        loadQuestions();
                        loadCategories();
                    }
                    refreshRelatedDropdown(undefined, {refreshAfterDelete: true});
                    return;
                }
            } catch (error) {
                showToast(`删题操作失败：${error.message}`, 'error');
            } finally {
                questionDeletionPending = false;
            }
        }

        // Toggle Paper Analysis reveal
        function togglePaperAnalysis() {
            const content = document.getElementById('paperAnalysisContent');
            const icon = document.getElementById('analysisIcon');
            const text = document.getElementById('analysisText');
            const copyBtn = document.getElementById('copyAnalysisBtn');
            
            if (content.classList.contains('hidden')) {
                content.classList.remove('hidden');
                icon.className = 'fa-solid fa-eye-slash';
                text.textContent = '隐藏解析';
                if (copyBtn) copyBtn.classList.remove('hidden');
            } else {
                content.classList.add('hidden');
                icon.className = 'fa-solid fa-eye';
                text.textContent = '查看解析';
                if (copyBtn) copyBtn.classList.add('hidden');
            }
        }

        // ==========================================
        // LaTeX BATCH IMPORT & AI PARSE JS LOGIC
        // ==========================================
        let batchSelectedImages = [];
        let parsedQuestionsData = [];
        let parsedQuestionsGeneration = 0;
        let retainedDocumentResult = null;

        function stopDocumentResultRetention() {
            if (retainedDocumentResult?.timer) clearInterval(retainedDocumentResult.timer);
            retainedDocumentResult = null;
        }

        function refreshDocumentResultRetention() {
            const lease = retainedDocumentResult;
            if (!lease) return;
            const workspace = document.getElementById('importWorkspaceSection');
            const active = lease.generation === parsedQuestionsGeneration
                && window.currentPdfTaskId === lease.taskId
                && parsedQuestionsData.some(question => !question.saved)
                && (!workspace || (!workspace.hidden && !workspace.classList.contains('hidden')));
            if (!active) {
                if (lease.timer) clearInterval(lease.timer);
                lease.timer = null;
                return;
            }
            if (lease.pending) return;
            lease.pending = true;
            fetch(`/api/tasks/${encodeURIComponent(lease.taskId)}/retain`, { method: 'POST' })
                .then(response => {
                    if ((response.status === 404 || response.status === 410)
                            && retainedDocumentResult === lease) stopDocumentResultRetention();
                })
                .catch(() => {})
                .finally(() => { lease.pending = false; });
            if (!lease.timer) lease.timer = setInterval(refreshDocumentResultRetention, 60000);
        }

        function startDocumentResultRetention(taskId) {
            stopDocumentResultRetention();
            retainedDocumentResult = { taskId, generation: parsedQuestionsGeneration, timer: null, pending: false };
            refreshDocumentResultRetention();
        }

        const parsedQuestionSaveInFlight = new Map();
        let parsedBatchSaveInFlight = null;
        const parsedDuplicateResults = new Map();
        const parsedDuplicateSnapshots = new Map();
        let parsedDuplicateCheckSerial = 0;
        let parsedDuplicateCheckStatus = 'idle';
        let parsedDuplicateIndexStatus = null;
        let parsedDuplicateSummaryVisible = false;
        let parsedDuplicateActiveIndices = [];
        let parsedDuplicateReviewResolver = null;
        let parsedDuplicateCandidateObserver = null;
        let parsedDuplicateCandidateRenderJobs = new WeakMap();
        let parsedDuplicateCandidateFallbackQueue = [];
        let parsedDuplicateCandidateFallbackFrame = null;
        let parsedDuplicateCandidateRenderGeneration = 0;

        // Source comparison is optional evidence, never an import permission
        // gate. Model-verification labels still belong to the exact snapshot;
        // re-rendering or undoing an edit must not revive a revoked claim.
        const parsedSourceVisionVerifications = new WeakMap();
        const parsedSourceReviewSnapshots = new WeakMap();
        let parsedSourceReviewReport = null;
        const parsedFigureReviewEdits = new WeakSet();
        let parsedFigureReviewReport = null;

        function parsedSourceReviewSnapshot(index, q = parsedQuestionsData[index]) {
            const card = document.getElementById(`parsed-card-${index}`);
            const content = card?.__sourceQuestion === q ? card.querySelector('.card-content-textarea') : null;
            const answer = card?.__sourceQuestion === q ? card.querySelector('.card-answer-textarea') : null;
            return JSON.stringify([
                String(content ? content.value : (q?.content || '')),
                String(answer ? answer.value : (q?.answer_markdown || ''))
            ]);
        }

        function parsedQuestionWasVisionVerified(q) {
            return q?.source_review?.required === false && q.source_review.verified_by === 'vision';
        }

        function parsedSourceVerificationLabel(q) {
            return q?.source_review?.verification?.document_type === 'docx' ? '原文' : '原页';
        }

        function parsedQuestionHasSourceReview(q) {
            return q?.source_review?.required === true || parsedQuestionWasVisionVerified(q);
        }

        function parsedQuestionNeedsSourceReview(index, q = parsedQuestionsData[index]) {
            if (!parsedQuestionHasSourceReview(q)) return false;
            const card = document.getElementById(`parsed-card-${index}`);
            const currentCard = card && card.__sourceQuestion === q;
            const snapshot = currentCard ? parsedSourceReviewSnapshot(index, q)
                : JSON.stringify([String(q?.content || ''), String(q?.answer_markdown || '')]);
            if (currentCard && parsedQuestionWasVisionVerified(q) && parsedSourceVisionVerifications.has(q)
                && parsedSourceVisionVerifications.get(q) !== snapshot) {
                parsedSourceVisionVerifications.set(q, null);
            }
            const autoVerified = parsedQuestionWasVisionVerified(q) && parsedSourceVisionVerifications.get(q) === snapshot;
            // This reports evidence state only; it is never a prerequisite
            // for selecting, importing, or explicitly requesting AI answers.
            return q.source_review.required === true || !autoVerified;
        }

        function renderCurrentParsedCardPreview(index) {
            const card = document.getElementById(`parsed-card-${index}`);
            if (!card) return;
            const [content, answer] = JSON.parse(parsedSourceReviewSnapshot(index));
            renderParsedCardPreview(card, content, answer);
        }

        function parsedSourceReviewDisplay(index, q = parsedQuestionsData[index], report = parsedSourceReviewReport) {
            const review = q?.source_review || {};
            const snapshot = parsedSourceReviewSnapshot(index, q);
            if (parsedSourceReviewSnapshots.has(q) && parsedSourceReviewSnapshots.get(q) !== snapshot) {
                parsedSourceReviewSnapshots.set(q, null);
            }
            const edited = parsedSourceReviewSnapshots.has(q) && parsedSourceReviewSnapshots.get(q) === null;
            const confirmed = !edited && parsedQuestionWasVisionVerified(q)
                && parsedSourceVisionVerifications.get(q) === snapshot;
            const attempt = confirmed ? review.verification : review.verification_attempt;
            const decision = attempt?.decision;
            const evidence = typeof attempt?.evidence === 'string' ? attempt.evidence.trim() : '';
            const originalReasons = Array.isArray(review.reasons)
                ? review.reasons.filter(reason => typeof reason === 'string' && reason.trim()) : [];
            if (edited) return {state: 'edited', label: '内容已修改 · 查看旧核验记录',
                explanation: '题文已发生变化，旧核验结论仅供参考，不会因此再次调用核验模型。',
                reasons: ['内容已修改，先前的自动核验仅适用于旧内容。']};
            if (confirmed) return {state: 'confirmed', label: `查看${parsedSourceVerificationLabel(q)}自动核验记录`,
                explanation: '识图模型已对照原文确认本题，以下保留核验前的记录与确认依据。',
                reasons: evidence ? [evidence] : originalReasons};
            if (review.layout_review_pending === true && decision === 'equivalent') {
                const repaired = review.repair?.status === 'confirmed';
                return {state: 'pending', label: repaired ? '题文已修正 · 版面仍需核对' : '题文已核对 · 请查看版面提示',
                    explanation: '模型已对照原页核对题文，配图或跨页提示仍保留，未将整题标为通过。',
                    reasons: [...originalReasons.filter(r => /^PDF 第 /.test(r)), ...(evidence ? [evidence] : [])]};
            }
            if (evidence && ['different', 'uncertain'].includes(decision)) {
                return decision === 'different'
                    ? {state: 'different', label: '模型发现差异 · 查看具体位置',
                        explanation: '视觉核验发现以下差异，请结合原文查看；仍可编辑和导入。', reasons: [evidence]}
                    : {state: 'uncertain', label: '模型尚无法确认 · 查看原因',
                        explanation: '视觉核验未能作出明确判断，以下说明无法确认的地方；不表示已经发现错误。', reasons: [evidence]};
            }
            const verification = sourceVerificationForReport(report);
            const diagnostic = [
                ...(Array.isArray(verification?.invalid_items) ? verification.invalid_items : []),
                ...(Array.isArray(verification?.skipped_reasons) ? verification.skipped_reasons : []),
            ].find(item => item?.question_index === index && typeof item.reason === 'string' && item.reason.trim());
            const reasons = [...new Set([...(diagnostic ? [diagnostic.reason.trim()] : []), ...originalReasons])];
            // Keep every specific page, slot and formula. Generic alignment
            // triggers already appear in the expandable extraction history.
            const cardReasons = diagnostic ? reasons.filter((reason, i) => i === 0 ||
                !/^(?:题干|原版答案)?(?:文字或)?公式位置(?:不能对应|与原文未能完整对应)(?:，请对照原文核对)?。?$/.test(reason.trim())) : reasons;
            return {state: 'not_checked', label: '未完成视觉核验 · 查看提取说明',
                cardReasons,
                explanation: verification?.status === 'disabled'
                    ? '本次未启用视觉核验，以下是本地提取时的疑点，不是模型确认的错误。'
                    : '本题尚无可采用的视觉核验结论，以下是未完成原因或本地提取疑点，不是模型确认的错误。',
                reasons};
        }

        function parsedSourceRepairSummary(q) {
            const repair = q?.source_review?.repair;
            if (!repair || typeof repair !== 'object') return '';
            const attempts = Number.isSafeInteger(repair.attempts) && repair.attempts > 0 ? repair.attempts : 0;
            const reason = typeof repair.reason === 'string' && repair.reason.trim() ? repair.reason.trim() : '';
            if (repair.status === 'confirmed') return parsedQuestionWasVisionVerified(q)
                ? `自动修复后已核验${attempts ? `（尝试 ${attempts} 轮）` : ''}。` : '';
            if (!['exhausted', 'stopped', 'failed'].includes(repair.status)) return '';
            return (attempts ? `已尝试自动修复 ${attempts} 轮，` : '自动修复未完成，') +
                '仍未取得确认。' + (reason ? reason : '');
        }

        function updateParsedSourceReviewState(index) {
            const q = parsedQuestionsData[index];
            const card = document.getElementById(`parsed-card-${index}`);
            if (!q || !card || card.__sourceQuestion !== q || !parsedQuestionHasSourceReview(q)) return;
            const display = parsedSourceReviewDisplay(index, q);
            const label = card.querySelector('.card-source-review-status');
            if (label) label.textContent = display.label;
            const panel = card.querySelector('.card-source-review-panel');
            if (panel) panel.dataset.reviewState = display.state;
            const explanation = card.querySelector('.card-source-review-explanation');
            if (explanation) explanation.textContent = display.explanation;
            const reasons = card.querySelector('.card-source-review-reasons');
            if (reasons) reasons.textContent = (display.cardReasons || display.reasons).map(parsedSourceReasonText).join('\n');
            const repair = card.querySelector('.card-source-review-repair');
            if (repair) repair.textContent = display.state === 'edited' ? '' : parsedSourceRepairSummary(q);
            updateParsedFormulaNotice(card, q, display);
        }

        function updateParsedFormulaNotice(card, q, display) {
            let notice = card.querySelector('.card-formula-review-notice');
            const review = q.source_review || {};
            const native = Array.isArray(review.native_extraction_risks) && review.native_extraction_risks.some(item =>
                item.native_missing_glyphs === true || ['native_missing_glyphs', 'mtef_unavailable', 'symbols_unavailable']
                    .some(key => Number(item.risk_counters?.[key]) > 0));
            const confirmed = display.state === 'confirmed';
            const meaningful = !confirmed && display.state !== 'edited' && (review.formula_notice_required === true || native || review.formula_focus ||
                (display.state === 'different' && display.reasons.some(reason => /公式|符号|字母|上下标/.test(reason))));
            if (!notice && meaningful) {
                notice = document.createElement('p');
                notice.className = 'card-formula-review-notice mb-1 text-[11px] leading-5 text-amber-700 dark:text-amber-300';
                const preview = card.querySelector('.card-content-preview');
                if (preview) preview.parentElement.insertBefore(notice, preview);
                else card.prepend(notice);
            }
            if (notice) {
                notice.hidden = !meaningful;
                const fields = Array.isArray(review.formula_focus?.fields) ? review.formula_focus.fields : [];
                const place = fields.includes('answer_markdown') ? (fields.includes('content') ? '题干和解析' : '解析')
                    : fields.includes('content') ? '题干' : '';
                notice.textContent = meaningful ? place + '公式尚未确认，展开原文对照可查看原因。' : '';
            }
        }

        function invalidateParsedSourceReview(index) {
            const q = parsedQuestionsData[index];
            if (!q) return;
            parsedFigureReviewEdits.add(q);
            if (!parsedQuestionHasSourceReview(q)) {
                if (parsedFigureReviewReport) renderPdfFigureReviewPanel(parsedFigureReviewReport);
                return;
            }
            if (parsedQuestionWasVisionVerified(q)) parsedSourceVisionVerifications.set(q, null);
            parsedSourceReviewSnapshots.set(q, null);
            updateParsedSourceReviewState(index);
            if (parsedSourceReviewReport) renderSourceIntegrityReport(parsedSourceReviewReport);
            updateSelectedCount();
        }

        function createSourceExcerptDetails(excerpt, title = '展开原文对照') {
            const details = document.createElement('details');
            details.className = 'mt-2';
            const summary = document.createElement('summary');
            summary.className = 'cursor-pointer font-semibold py-2';
            summary.textContent = title;
            const source = document.createElement('div');
            source.className = 'whitespace-pre-wrap break-words max-h-72 overflow-y-auto rounded-lg border border-amber-200 bg-white p-3 text-slate-800 font-mono text-xs';
            // Raw source may contain HTML or model text. Preserve it as text,
            // and let KaTeX render only explicit math with trust disabled.
            source.textContent = String(excerpt || '未取得对应原文，请打开原始文件核对。');
            details.appendChild(summary);
            details.appendChild(source);
            const sourceImages = new Set();
            const imagePattern = /!\[[^\]\n]*\]\(\s*(\/static\/(?:uploads|test_uploads)\/[^\s)]+)\s*\)/g;
            let imageMatch;
            while ((imageMatch = imagePattern.exec(String(excerpt || ''))) !== null) {
                const safePath = window.MathBankSafe.safeImageUrl(imageMatch[1]);
                if (safePath) sourceImages.add(safePath);
            }
            if (sourceImages.size) {
                const images = document.createElement('div');
                images.className = 'mt-2 flex flex-wrap gap-2';
                sourceImages.forEach(path => {
                    const img = document.createElement('img');
                    img.src = path;
                    img.alt = '原文插图，仅供对照';
                    img.loading = 'lazy';
                    img.decoding = 'async';
                    img.className = 'max-w-full max-h-56 object-contain rounded-lg border border-amber-200 bg-white cursor-zoom-in';
                    img.dataset.safeImageOpen = 'true';
                    img.title = '点击查看原图';
                    images.appendChild(img);
                });
                details.appendChild(images);
            }
            details.addEventListener('toggle', () => {
                if (!details.open || details.dataset.mathRendered) return;
                if (typeof renderMathInElement === 'function') {
                    renderMathInElement(source, {
                        delimiters: [
                            {left: '$$', right: '$$', display: true},
                            {left: '$', right: '$', display: false},
                            {left: '\\(', right: '\\)', display: false},
                            {left: '\\[', right: '\\]', display: true}
                        ],
                        mathbankCache: true, throwOnError: false,
                        trust: false
                    });
                    details.dataset.mathRendered = 'true';
                }
            });
            return details;
        }

        function parsedClassificationValues(card, q) {
            const value = (selector, field) => String(card?.querySelector(selector)?.value ?? q?.[field] ?? '');
            return {
                category_compulsory: value('.card-compulsory', 'category_compulsory'),
                category_chapter: value('.card-chapter', 'category_chapter'),
                category_knowledge: value('.card-knowledge', 'category_knowledge')
            };
        }

        function parsedClassificationCatalog() {
            return typeof categoryTree !== 'undefined' ? categoryTree : (window.categoryTree || {});
        }

        function parsedClassificationCatalogSignature() {
            const tree = parsedClassificationCatalog();
            if (!tree || !Object.keys(tree).length) return '';
            const serialized = JSON.stringify([window.activeCurriculumVersion || '', tree]);
            let hash = 2166136261;
            for (let i = 0; i < serialized.length; i++) {
                hash = Math.imul(hash ^ serialized.charCodeAt(i), 16777619);
            }
            return String(hash >>> 0);
        }

        function parsedClassificationProblem(values) {
            const tree = parsedClassificationCatalog();
            const own = (object, key) => object && Object.prototype.hasOwnProperty.call(object, key);
            if (!tree || !Object.keys(tree).length) return 'catalog_pending';
            const compulsory = values.category_compulsory;
            const chapter = values.category_chapter;
            const knowledge = values.category_knowledge;
            if (!compulsory || !own(tree, compulsory)) return 'compulsory';
            if (!chapter || !own(tree[compulsory], chapter)) return 'chapter';
            if (knowledge && (!Array.isArray(tree[compulsory][chapter])
                    || !tree[compulsory][chapter].includes(knowledge))) return 'knowledge';
            return '';
        }

        function parsedQuestionNeedsClassificationReview(index, q = parsedQuestionsData[index]) {
            const review = q?.classification_review;
            if (!review || typeof review !== 'object') return false;
            const previousState = JSON.stringify([review.required, review.catalog_signature, review.catalog_changed]);
            const card = document.getElementById(`parsed-card-${index}`);
            const values = parsedClassificationValues(card?.__sourceQuestion === q ? card : null, q);
            const signature = parsedClassificationCatalogSignature();
            const problem = parsedClassificationProblem(values);
            if (signature && review.catalog_signature && review.catalog_signature !== signature) {
                review.required = true;
                review.catalog_changed = true;
            }
            if (signature && !review.catalog_signature) review.catalog_signature = signature;
            if (problem && problem !== 'catalog_pending') review.required = true;
            if (problem !== 'catalog_pending' && review.confirmed_by === 'user' && review.confirmed_classification
                    && JSON.stringify(review.confirmed_classification) !== JSON.stringify(values)) {
                review.required = true;
            }
            if (previousState !== JSON.stringify([review.required, review.catalog_signature, review.catalog_changed])) {
                window.MathBankDocumentImportSession?.saveSoon();
            }
            return review.required === true || problem === 'catalog_pending';
        }

        function confirmParsedClassificationReview(index) {
            const q = parsedQuestionsData[index];
            const card = document.getElementById(`parsed-card-${index}`);
            if (!q?.classification_review || !card || card.__sourceQuestion !== q) return false;
            const values = parsedClassificationValues(card, q);
            if (parsedClassificationProblem(values)) {
                updateParsedClassificationReview(index);
                return false;
            }
            Object.assign(q, values);
            Object.assign(q.classification_review, {
                required: false, confirmed_by: 'user', confirmed_classification: {...values},
                catalog_signature: parsedClassificationCatalogSignature(), catalog_changed: false
            });
            const checkbox = card.querySelector('.card-select-checkbox');
            if (checkbox && !q.saved) checkbox.checked = true;
            updateParsedClassificationReview(index);
            updateParsedSavedState(index);
            updateSelectedCount();
            window.MathBankDocumentImportSession?.saveSoon();
            return true;
        }

        function updateParsedClassificationReview(index) {
            const q = parsedQuestionsData[index];
            const card = document.getElementById(`parsed-card-${index}`);
            const review = q?.classification_review;
            if (!review || !card || card.__sourceQuestion !== q) return;
            const required = parsedQuestionNeedsClassificationReview(index, q);
            let panel = card.querySelector('.card-classification-review');
            const wasRequired = panel?.dataset.classificationRequired === 'true';
            if (required && (!panel || !wasRequired) && !q.saved) {
                const checkbox = card.querySelector('.card-select-checkbox');
                if (checkbox) checkbox.checked = false;
            }
            if (!panel) {
                panel = document.createElement('div');
                panel.className = 'card-classification-review rounded-lg px-3 py-2 text-[10px]';
                const status = document.createElement('p');
                status.className = 'card-classification-status font-semibold';
                panel.appendChild(status);
                const message = document.createElement('p');
                message.className = 'card-classification-message mt-1 whitespace-pre-wrap break-words';
                panel.appendChild(message);
                const details = document.createElement('details');
                details.className = 'mt-1';
                const summary = document.createElement('summary');
                summary.className = 'cursor-pointer';
                summary.textContent = '查看原分类建议';
                details.appendChild(summary);
                const original = document.createElement('p');
                original.className = 'card-classification-original mt-1 whitespace-pre-wrap break-words';
                const labels = {category_compulsory: '学段', category_chapter: '章节', category_knowledge: '小节'};
                original.textContent = Object.entries(labels).map(([field, label]) =>
                    `${label}：${String(review.original?.[field] || '（未提供）')}`).join('\n');
                if (review.candidates) original.textContent += '\n目录候选：' + JSON.stringify(review.candidates);
                details.appendChild(original);
                panel.appendChild(details);
                const confirm = document.createElement('button');
                confirm.type = 'button';
                confirm.className = 'card-classification-confirm glass-btn mt-2 px-3 py-1.5 rounded-lg font-semibold';
                confirm.textContent = '按整章保留';
                confirm.addEventListener('click', () => {
                    if (parsedClassificationProblem(parsedClassificationValues(card, q)) === 'knowledge') {
                        card.querySelector('.card-knowledge').value = '';
                    }
                    confirmParsedClassificationReview(index);
                });
                panel.appendChild(confirm);
                const linkage = card.querySelector('.card-compulsory')?.parentElement;
                if (linkage) card.insertBefore(panel, linkage.nextSibling);
                else card.prepend(panel);
            }
            panel.dataset.classificationRequired = String(required);
            panel.className = 'card-classification-review rounded-lg px-3 py-2 text-[10px] ' +
                (required ? 'border border-amber-200 bg-amber-50 text-amber-800' : 'text-slate-500');
            panel.querySelector('.card-classification-status').textContent = required ? '分类待确认'
                : (review.confirmed_by === 'user' ? '分类已人工确认'
                    : review.confirmed_by === 'ai' ? 'AI 已补全分类' : '分类名称已匹配当前目录');
            const values = parsedClassificationValues(card, q);
            const problem = parsedClassificationProblem(values);
            const message = panel.querySelector('.card-classification-message');
            message.hidden = !required;
            message.textContent = problem === 'catalog_pending' ? '教材目录尚未加载，请稍后确认分类。'
                : review.catalog_changed ? '教材目录已变化，请重新选择或确认当前分类。'
                : (String(review.message || '') || '原分类无法唯一匹配当前目录，请选择学段和章节后导入。');
            const confirm = panel.querySelector('.card-classification-confirm');
            confirm.hidden = !required || Boolean(problem && problem !== 'knowledge');
            confirm.textContent = !problem && values.category_knowledge ? '确认当前分类' : '按整章保留';
        }

        function refreshParsedClassificationReviews() {
            const signature = parsedClassificationCatalogSignature();
            parsedQuestionsData.forEach((q, index) => {
                if (!q?.classification_review) return;
                const card = document.getElementById(`parsed-card-${index}`);
                if (card?.__sourceQuestion === q && signature && card.__classificationOptionsSignature !== signature) {
                    card.__refreshClassificationOptions?.();
                }
                updateParsedClassificationReview(index);
            });
        }
        window.refreshParsedClassificationReviews = refreshParsedClassificationReviews;

        function parsedSourceReasonText(reason) {
            const labels = {
                source_math_delimiter_requires_review: '原识图稿的公式定界符需核对，请对照原页检查该题公式。',
                source_structure_census_requires_review: '题目数量或边界尚未完成独立核对，请检查逐页识图稿。',
                fragment_math_review: '本题首次识图稿的公式格式需要对照原页核对。',
                fragment_choices_review: '本题首次识图稿的选项或公式结构需要核对。',
                control_characters: '本题识图稿含异常字符，原稿已保留，请对照原页修改。',
                figure_layout_review: '本题的配图位置尚需核对，原图位已保留。',
                fragment_incoming_edge_ignored_for_visible_head: '已按清晰原题号独立保留本题；模型的跨页标记有冲突，请核对。',
                original_answer_conflict: '发现同一题号的多份原答案，已保留原文供核对。',
                fragment_answer_boundary_recovered: '已按原题号在本地分开相邻答案，原文未改，请核对归属。',
                fragment_same_page_continuation: '已合并本页相邻的同题续文，请对照原页核对。',
                fragment_answer_outgoing_recovered: '已按相邻原题号与原页范围连接跨页原答案，请对照原页核对。',
                fragment_answer_same_page_edge_recovered: '已按连续原文连接本题答案尾段，原模型的续页标记仍需核对。',
                fragment_answer_same_page_tail_recovered: '已按同页前后连续题号接回答案尾段，原文未改，请核对。',
                fragment_answer_outgoing_ignored_for_same_page_head: '已按同页下一题号纠正错误续页关系，原文未改，请核对。',
                fragment_possible_answer_tail_unassigned: '原页还有可能属于本题的答案尾段，已保留待核对，尚未自动合并。',
                fragment_continuation_unclosed: '跨页标记未能完整对应，已保留能确认的本题内容，请对照原页核对。',
                fragment_outgoing_not_page_tail: '续页标记与本页顺序不符，已保留本题原文，请核对是否完整。'
            };
            return labels[reason] || String(reason || '');
        }

        function renderParsedSourceReview(card, q, index) {
            if (!parsedQuestionHasSourceReview(q)) return;
            const panel = document.createElement('details');
            panel.className = 'card-source-review-panel text-[10px] text-slate-500';
            const status = document.createElement('summary');
            status.className = 'card-source-review-status cursor-pointer py-1';
            panel.appendChild(status);
            const explanation = document.createElement('p');
            explanation.className = 'card-source-review-explanation mt-2';
            panel.appendChild(explanation);
            const reasons = document.createElement('div');
            reasons.className = 'card-source-review-reasons mt-1 whitespace-pre-wrap';
            reasons.textContent = (Array.isArray(q.source_review.reasons) ? q.source_review.reasons : [])
                .map(parsedSourceReasonText).join('\n');
            panel.appendChild(reasons);
            const repair = document.createElement('p');
            repair.className = 'card-source-review-repair mt-1 whitespace-pre-wrap break-words';
            panel.appendChild(repair);
            const sourceDetails = createSourceExcerptDetails(q.source_review.source_excerpt, '查看原文依据');
            const attempt = parsedQuestionWasVisionVerified(q)
                ? q.source_review.verification : q.source_review.verification_attempt;
            if (typeof attempt?.evidence === 'string') {
                const evidence = document.createElement('p');
                evidence.className = 'mt-2 whitespace-pre-wrap break-words';
                evidence.textContent = '模型核验记录：' + attempt.evidence;
                sourceDetails.insertBefore(evidence, sourceDetails.children[1] || null);
            }
            panel.appendChild(sourceDetails);
            const history = document.createElement('details');
            history.className = 'card-source-review-history mt-2';
            const historyTitle = document.createElement('summary');
            historyTitle.className = 'cursor-pointer py-1';
            historyTitle.textContent = '查看最初提取说明';
            history.appendChild(historyTitle);
            const historyText = document.createElement('p');
            historyText.className = 'whitespace-pre-wrap break-words';
            historyText.textContent = (Array.isArray(q.source_review.reasons) ? q.source_review.reasons
                .filter(reason => typeof reason === 'string') : []).map(parsedSourceReasonText).join('\n');
            history.appendChild(historyText);
            panel.appendChild(history);
            const repairHistory = Array.isArray(q.source_review.repair?.history) ? q.source_review.repair.history : [];
            if (repairHistory.length) {
                const audit = document.createElement('details');
                audit.className = 'card-source-review-repair-history mt-2';
                const auditTitle = document.createElement('summary');
                auditTitle.className = 'cursor-pointer py-1';
                auditTitle.textContent = '查看自动修复记录';
                audit.appendChild(auditTitle);
                const auditText = document.createElement('div');
                auditText.className = 'whitespace-pre-wrap break-words max-h-72 overflow-y-auto';
                const entries = repairHistory.slice(0, 5).map((entry, round) => {
                    const decision = {equivalent: '核验通过', different: '仍有差异', uncertain: '无法确认', not_checked: '未完成核验'}[entry?.decision] || '未完成核验';
                    const patches = Array.isArray(entry?.patches) ? entry.patches.slice(0, 8).filter(patch =>
                        ['content', 'answer_markdown'].includes(patch?.field) && typeof patch.before === 'string' && typeof patch.after === 'string') : [];
                    return `第 ${round + 1} 轮：${decision}` +
                        (typeof entry?.verification_evidence === 'string' ? `\n复核依据：${entry.verification_evidence}` : '') +
                        patches.map(patch => `\n${patch.field === 'content' ? '题干' : '答案'}修正前：${patch.before}\n修正稿：${patch.after}`).join('');
                });
                auditText.textContent = '以下记录导入阶段的修正过程；未通过复核的修正稿不会替换题文。\n\n' + entries.join('\n\n');
                audit.appendChild(auditText);
                panel.appendChild(audit);
            }
            card.insertBefore(panel, card.lastElementChild || null);
            updateParsedSourceReviewState(index);
        }

        function pdfReportReusesSplit(report) {
            return (report?.pdf_project_legacy_parse || report?.pdf_project_parse)?.reused === true
                || report?.pdf_resume?.reused_split === true;
        }

        function pdfFigureReviewItems(report) {
            const items = report?.pdf_figure_review?.items;
            if (!Array.isArray(items)) return [];
            const seen = new Set();
            return items.filter(item => {
                if (!item || !Number.isSafeInteger(item.page_number) || item.page_number < 1
                        || typeof item.slot_id !== 'string' || !item.slot_id.trim()) return false;
                const key = JSON.stringify([item.page_number, item.slot_id]);
                if (seen.has(key)) return false;
                seen.add(key);
                return true;
            });
        }

        function pdfFigureReviewReason(value) {
            const messages = {
                not_reviewed: '等待自动配图核验。',
                provider_unavailable: '配图核验服务未配置或当前不可用，可手动补图。',
                unknown_request_outcome: '上次配图请求的响应尚未确定，不会自动重复请求。',
                budget_limit: '本轮自动配图核验额度已用完，未通过的图保留待补。',
                crop_not_accepted: '原配图尚未通过核验，请对照原页补图。',
                recrop_not_accepted: '重新裁切的配图仍未通过核验，请对照原页补图。',
                anchor_unresolved: '配图无法唯一对应到正文位置，请选择题卡后手动补图。',
                reviewed_asset_changed: '已核验的缓存图片发生变化，需要重新核对或手动补图。',
                candidate_overlaps_neighbor: '新图框与其他图或正文重叠，已保留待补。',
                initial_overlaps_neighbor: '原图框与其他图或正文重叠，已保留待补。',
                relocation_uncertain: '尚不能确定完整图框，请对照原页手动截图。'
            };
            const code = typeof value === 'string' ? value.trim() : '';
            if (Object.prototype.hasOwnProperty.call(messages, code)) return {message: messages[code], code};
            const requestFailure = /^(?:http(?:_error|_[1-5]\d\d)|(?:invalid|malformed|incomplete)_(?:json|response|protocol)|(?:request|response|protocol|transport)_(?:failed|error|invalid|incomplete)|cached_failed_request|[A-Z][A-Za-z]{0,63}(?:Error|Exception)|(?:Read|Connect)?Timeout)$/;
            return requestFailure.test(code)
                ? {message: '配图核验请求或回复未能完成检查，配图保留待补。', code}
                : {message: '配图尚未完成核验，请对照原页补图。', code: ''};
        }

        function pdfFigureReviewSummary(report) {
            const review = report?.pdf_figure_review;
            if (!review || typeof review !== 'object') return '';
            const known = value => Number.isSafeInteger(value) && value >= 0;
            const total = known(review.total) ? review.total : null;
            const verified = known(review.verified) && total !== null && review.verified <= total ? review.verified : null;
            const labels = [verified === null ? '配图通过进度暂未提供' : `配图通过 ${verified}/${total}`];
            if (known(review.corrected)) labels.push(`重裁 ${review.corrected}`);
            labels.push(known(review.pending) ? `待补 ${review.pending}` : '待补数量暂未提供');
            if (known(review.checked) && total !== null && review.checked <= total) {
                labels.push(`已取得核验结论 ${review.checked}/${total}`);
            }
            if (known(review.reused) && review.reused > 0) labels.push(`复用 ${review.reused} 幅核验记录`);
            if (known(review.calls)) labels.push(`本次配图模型调用 ${review.calls} 次`);
            if (review.status === 'disabled') labels.push('本次未启用自动配图核验');
            return labels.join(' · ');
        }

        function pdfFigureReviewPageIndex(pageNumber) {
            if (!Number.isSafeInteger(pageNumber) || pageNumber < 1) return -1;
            const matches = (Array.isArray(window.pdfPageImages) ? window.pdfPageImages : [])
                .map((_url, index) => originalPdfPageNumber(index) === pageNumber ? index : -1)
                .filter(index => index >= 0);
            return matches.length === 1 ? matches[0] : -1;
        }

        function pdfFigureReviewQuestionIndex(item) {
            if (Number.isSafeInteger(item.source_number) && item.source_number > 0) {
                const matches = parsedQuestionsData.map((question, index) =>
                    question?.source_number === item.source_number ? index : -1).filter(index => index >= 0);
                return matches.length === 1 ? matches[0] : -1;
            }
            const index = item.question_index;
            return Number.isSafeInteger(index) && index >= 0 && index < parsedQuestionsData.length ? index : -1;
        }

        function renderPdfFigureReviewPanel(report) {
            parsedFigureReviewReport = report;
            let panel = document.getElementById('pdfFigureReviewPanel');
            const summary = pdfFigureReviewSummary(report);
            if (!summary) {
                if (panel) panel.remove();
                return;
            }
            const wrapper = document.getElementById('parsedQuestionsWrapper');
            if (!wrapper) return;
            if (!panel) {
                panel = document.createElement('section');
                panel.id = 'pdfFigureReviewPanel';
                panel.className = 'rounded-xl border border-amber-200 bg-amber-50 p-3 text-xs text-slate-700 shrink-0 space-y-2';
                const heading = document.createElement('strong');
                heading.textContent = '自动配图核验记录';
                panel.appendChild(heading);
                for (const name of ['receipt', 'summary', 'edited']) {
                    const line = document.createElement('p');
                    line.className = `pdf-figure-review-${name} whitespace-pre-wrap break-words`;
                    if (name === 'summary') line.ariaLive = 'polite';
                    panel.appendChild(line);
                }
                const list = document.createElement('div');
                list.className = 'pdf-figure-review-items space-y-2';
                panel.appendChild(list);
                const note = document.createElement('p');
                note.className = 'text-[11px] text-slate-600';
                note.textContent = '可先导入题文；待补图可对照原页后手动截图，不需要逐题确认。';
                panel.appendChild(note);
                wrapper.insertBefore(panel, wrapper.firstChild);
            }
            const receipt = panel.querySelector('.pdf-figure-review-receipt');
            receipt.textContent = report?.pdf_local_draft?.persisted === true ? '首次正文稿已保存。' : '';
            receipt.hidden = !receipt.textContent;
            panel.querySelector('.pdf-figure-review-summary').textContent = summary;
            const edited = parsedQuestionsData.some(question => parsedFigureReviewEdits.has(question)
                || parsedSourceReviewSnapshots.has(question) && parsedSourceReviewSnapshots.get(question) === null);
            const changed = panel.querySelector('.pdf-figure-review-edited');
            changed.hidden = !edited;
            changed.textContent = edited ? '后续已手动调整，以当前题卡为准；以上保留自动核验时的记录。' : '';
            const pending = pdfFigureReviewItems(report).filter(item => !['verified', 'corrected'].includes(item.status));
            const signature = JSON.stringify([pending, window.pdfPageImages, window.pdfPageNumbers,
                parsedQuestionsData.map(question => [question.project_card_id || '', question.source_number || null])]);
            const list = panel.querySelector('.pdf-figure-review-items');
            if (list.dataset.signature === signature) return;
            list.dataset.signature = signature;
            list.innerHTML = '';
            pending.forEach(item => {
                const row = document.createElement('div');
                row.className = 'pdf-figure-review-item rounded-lg border border-amber-200 bg-white p-2 space-y-2';
                row.dataset.pageNumber = String(item.page_number);
                row.dataset.slotId = item.slot_id;
                const reason = document.createElement('p');
                reason.className = 'pdf-figure-review-reason whitespace-pre-wrap break-words';
                const explanation = pdfFigureReviewReason(item.reason);
                reason.textContent = `原卷第 ${item.page_number} 页 · ${item.slot_id}：` + explanation.message;
                if (explanation.code) reason.title = '原因代码：' + explanation.code;
                row.appendChild(reason);
                const actions = document.createElement('div');
                actions.className = 'flex flex-wrap items-center gap-2';
                const pageIndex = pdfFigureReviewPageIndex(item.page_number);
                const url = pageIndex >= 0 ? window.MathBankSafe.safeImageUrl(window.pdfPageImages[pageIndex]) : '';
                if (url) {
                    const original = document.createElement('a');
                    original.className = 'font-semibold text-brand-700 underline underline-offset-2';
                    original.textContent = '查看原页';
                    original.href = url;
                    original.target = '_blank';
                    original.rel = 'noopener noreferrer';
                    actions.appendChild(original);
                }
                let questionIndex = pdfFigureReviewQuestionIndex(item);
                const selectedQuestions = parsedQuestionsData.slice();
                const generation = parsedQuestionsGeneration;
                if (questionIndex < 0 && selectedQuestions.length) {
                    const select = document.createElement('select');
                    select.className = 'pdf-figure-review-question glass-input rounded-lg px-2 py-1 text-xs max-w-full';
                    select.ariaLabel = `原卷第 ${item.page_number} 页待补图对应题卡`;
                    const placeholder = document.createElement('option');
                    placeholder.value = '';
                    placeholder.textContent = '选择需要补图的题卡';
                    select.appendChild(placeholder);
                    selectedQuestions.forEach((question, index) => {
                        const option = document.createElement('option');
                        option.value = String(index);
                        option.textContent = Number.isSafeInteger(question.source_number) && question.source_number > 0
                            ? `原题号 ${question.source_number}` : `第 ${index + 1} 张题卡`;
                        select.appendChild(option);
                    });
                    select.addEventListener('change', () => {
                        const value = select.value === '' ? -1 : Number(select.value);
                        questionIndex = Number.isSafeInteger(value) && value >= 0 && value < selectedQuestions.length ? value : -1;
                        crop.disabled = !url || questionIndex < 0;
                    });
                    actions.appendChild(select);
                }
                const crop = document.createElement('button');
                crop.type = 'button';
                crop.className = 'pdf-figure-review-crop glass-btn px-3 py-1.5 rounded-lg text-xs font-semibold text-amber-800';
                crop.textContent = '手动截图';
                crop.disabled = !url || questionIndex < 0;
                crop.addEventListener('click', () => {
                    if (generation !== parsedQuestionsGeneration || questionIndex < 0
                            || parsedQuestionsData[questionIndex] !== selectedQuestions[questionIndex]) return;
                    openPdfCropModalForQuestion(questionIndex, {pageNumber: item.page_number, slotId: item.slot_id,
                        ...(['content', 'answer_markdown'].includes(item.target_field) ? {targetField: item.target_field} : {}),
                        ...(typeof item.slot_label === 'string' ? {slotLabel: item.slot_label} : {})});
                });
                actions.appendChild(crop);
                if (!url) {
                    const unavailable = document.createElement('span');
                    unavailable.textContent = '原页尚未载入，可重新打开工程后补图。';
                    actions.appendChild(unavailable);
                }
                row.appendChild(actions);
                list.appendChild(row);
            });
        }

        function pdfLayoutReportSummary(layout, report) {
            if (!layout || typeof layout !== 'object') return '';
            const count = key => {
                const value = Number(layout[key]);
                return Number.isFinite(value) && value > 0 ? Math.floor(value) : 0;
            };
            const calls = Object.prototype.hasOwnProperty.call(layout, 'joint_visual_calls')
                ? `联合识图 ${count('joint_visual_calls')} 次，单独配图定位 ${count('visual_calls')} 次`
                : `配图定位调用 ${count('visual_calls')} 次`;
            const review = layout.crop_review;
            const changed = (Number(review?.recropped) || 0) + (Number(review?.restored) || 0);
            const cropSummary = Number.isSafeInteger(review?.calls) && review.calls > 0
                ? '。配图复核调用 ' + review.calls + ' 次' +
                    (changed ? '，已重裁或补回 ' + changed + ' 张' : '') +
                    (Number.isSafeInteger(review.pending) && review.pending > 0 ? '，' + review.pending + ' 张未确认' : '') : '';
            const prefix = pdfReportReusesSplit(report) || report?.pdf_resume?.reused_layout === true
                ? '此前图文核对记录：' : 'PDF 图文核对：';
            return prefix + `本地图框检查 ${count('pages_checked')} 页，提取 ${count('figures_extracted')} 张配图，` +
                `已归位 ${count('figures_attached')} 张，未归位 ${count('unmatched_figures')} 张；` +
                calls + cropSummary + '。本地检查与归位不代表已通过视觉核验。' +
                (count('review_pages') ? count('review_pages') + ' 页保留配图说明。' : '');
        }

        function pdfCurrentOcrReportSummary(vision, resume, report) {
            if (report?.pdf_draft_restore?.working_copy === true) return '本次新增识图 0 次。';
            if (!resume || typeof resume !== 'object') return '';
            const known = value => Number.isSafeInteger(value) && value >= 0;
            const reuse = known(resume.reused_visual_pages) && resume.reused_visual_pages > 0
                ? `复用 ${resume.reused_visual_pages} 页识图缓存；` : '';
            const attempts = Array.isArray(vision?.attempts) ? vision.attempts : null;
            if (!known(resume.run) || !attempts || attempts.some(item => !item || !known(item.run))) {
                return reuse || vision ? reuse + '本次新增识图次数暂未提供。' : '';
            }
            const current = attempts.filter(item => item.run === resume.run && item.http_started !== false);
            const retries = current.every(item => Number.isSafeInteger(item.attempt) && item.attempt > 0)
                ? current.filter(item => item.attempt > 1).length : null;
            return reuse + `本次新增识图 ${current.length} 次` +
                (retries ? `，其中失败后重试 ${retries} 次` : '') + '。';
        }

        function pdfExtractionReportSummary(extraction, vision, resume, report) {
            if (report?.pdf_draft_restore?.working_copy === true) {
                return '已恢复本地校对稿；本次新增识图 0 次，未调用模型。';
            }
            if (!extraction || typeof extraction !== 'object') return '';
            const count = key => {
                const value = Number(extraction[key]);
                return Number.isFinite(value) && value > 0 ? Math.floor(value) : 0;
            };
            const nativePages = count('native_pages');
            const repairedPages = Number.isSafeInteger(extraction.repaired_pages) && extraction.repaired_pages > 0
                && extraction.repaired_pages <= nativePages ? extraction.repaired_pages : 0;
            const visionCalls = Number.isSafeInteger(vision?.calls) && vision.calls > 0 ? vision.calls : 0;
            const retryCount = Number.isSafeInteger(vision?.retries) && vision.retries >= 0
                && vision.retries < visionCalls ? vision.retries : null;
            const requestSummary = resume ? pdfCurrentOcrReportSummary(vision, resume, report) : visionCalls
                ? `逐页识别请求 ${visionCalls} 次` + (retryCount !== null ? `，其中失败后重试 ${retryCount} 次` : '') +
                    (Number.isSafeInteger(vision?.timeout_seconds) && vision.timeout_seconds > 0 && vision.timeout_seconds <= 7200
                        ? `；每次超时设为 ${vision.timeout_seconds} 秒。` : '。')
                : '';
            return `PDF 提取方式：原生直提 ${nativePages} 页` +
                (repairedPages ? `（其中本地公式结构修复 ${repairedPages} 页）` : '') +
                `，局部识别 ${count('regional_pages')} 页，` +
                `整页识别 ${count('full_vision_pages')} 页。` +
                (count('native_characters_reused') ? `局部页保留原生文字 ${count('native_characters_reused')} 字符。` : '') + requestSummary;
        }

        function pdfLayoutWarnings(report) {
            // New reports retain low-level diagnostics for audit only; their
            // review items and source excerpts supply the user-facing reasons.
            if (Array.isArray(report?.pdf_review_items)) return [];
            return Array.isArray(report?.pdf_layout?.warnings)
                ? report.pdf_layout.warnings.map(value => String(value)).filter(Boolean) : [];
        }

        function pdfProjectParseReportSummary(report, options = {}) {
            if (report?.pdf_draft_restore?.working_copy === true) {
                return (options.includeOcr !== false ? '本次新增识图 0 次。 ' : '')
                    + '已恢复本地校对稿；本次新增分类请求 0 次，本次新增拆题请求 0 次，未调用模型。';
            }
            const cache = report?.pdf_project_legacy_parse || report?.pdf_project_parse;
            const parallel = report?.pdf_parallel_split;
            const draft = report?.pdf_local_draft;
            const metadata = report?.pdf_draft_metadata;
            const summaries = [];
            const known = value => Number.isSafeInteger(value) && value >= 0;
            const projectPath = draft || metadata || cache && typeof cache === 'object'
                || ['mathbank.pdf-parallel-split.v1', 'mathbank.pdf-full-context-split.v1'].includes(parallel?.schema);
            if (projectPath && options.includeOcr !== false) {
                const ocr = pdfCurrentOcrReportSummary(report?.pdf_vision, report?.pdf_resume, report);
                if (ocr) summaries.push(ocr);
            }
            if (draft || metadata) {
                if (draft) {
                    if (options.includeLocalMessage !== false) summaries.push(draft.question_count === 0
                        ? '首次识图稿已保存，逐页工作稿可继续校对。' : '首次识图稿已保存，本地题稿可直接校对入库。');
                    if (known(draft.question_count)) summaries.push(`已在本地整理 ${draft.question_count} 道题。`);
                }
                if (metadata && typeof metadata === 'object') {
                    const outerReused = cache?.reused === true;
                    const calls = outerReused ? 0 : known(metadata.new_calls) ? metadata.new_calls : (known(metadata.calls) ? metadata.calls : null);
                    const reused = outerReused || metadata.status === 'reused' || metadata.reused === true || calls === 0
                        && ((Array.isArray(metadata.reused_cards) && metadata.reused_cards.length > 0) || Number(metadata.replayed_responses) > 0);
                    if (reused) summaries.push('已复用分类结果；本次新增分类请求 0 次。');
                    else if (calls !== null) summaries.push(`本次新增分类请求 ${calls} 次。`);
                    else summaries.push('本次新增分类请求次数暂未提供。');
                    if (metadata.status === 'unconfigured') summaries.push('分类服务未配置，可手动选择分类后入库。');
                    else if (metadata.metadata_failed === true || ['failed', 'metadata_failed', 'classification_pending'].includes(metadata.status)) {
                        summaries.push('自动分类有未完成记录，可手动选择分类；已补选的以当前题卡为准。');
                    }
                }
                return summaries.join(' ');
            }
            if (cache && typeof cache === 'object') {
                const calls = known(cache.new_calls) ? cache.new_calls : (known(cache.calls) ? cache.calls : null);
                if (cache.reused === true) summaries.push('已复用拆题结果；本次新增拆题请求 0 次。');
                else if (calls !== null) summaries.push(`本次新增拆题请求 ${calls} 次。`);
                else if (cache.executor_calls === 1) summaries.push('已执行拆题，本次请求次数暂未提供。');
                if (Array.isArray(cache.cache_errors) && cache.cache_errors.length) summaries.push('缓存记录未完全保存，已有题卡与原文仍保留。');
            }
            if (parallel?.used_parallel === true && known(parallel.group_count) && parallel.group_count > 0) {
                const done = known(parallel.completed_groups) ? parallel.completed_groups : 0;
                const reused = known(parallel.reused_groups) ? parallel.reused_groups : 0;
                summaries.push(`${cache?.reused === true ? '此前题组结果' : '题组拆解'}：已完成 ${done}/${parallel.group_count} 组` +
                    (reused ? `，其中复用 ${reused} 组` : '') + '。');
                if (!cache && known(parallel.calls)) summaries.push(`本次拆题请求 ${parallel.calls} 次。`);
            }
            return summaries.join(' ');
        }

        function pdfStructureReviewState(report, task = {}) {
            const draft = report?.pdf_local_draft;
            if (draft && typeof draft === 'object') {
                const ranges = Array.isArray(draft.unresolved_ranges) ? draft.unresolved_ranges : [];
                const issues = Array.isArray(draft.page_issues) ? draft.page_issues : [];
                const reasons = Array.isArray(draft.manual_reasons) ? draft.manual_reasons : [];
                const incomplete = ['manual', 'partial'].includes(draft.status) || ranges.length > 0
                    || reasons.length > 0 || issues.some(issue => issue?.blocked === true) || draft.question_count === 0;
                const labels = {
                    duplicate_question_number: '原题号重复，需要核对题干与答案的归属',
                    missing_question_number: '原题号不完整，需要核对',
                    source_boundary_uncertain: '题目边界尚不能确定',
                    source_page_binding_unproved: '识图稿与原页的对应尚需核对',
                    question_section_missing: '尚不能确定正文题目分区',
                    question_region_unproved: '答案标题之前尚未找到可确认的题干区域，需要核对逐页稿',
                    answer_section_ambiguous: '原版答案分区不唯一，需要核对',
                    question_numbers_unproved: '原题号与题目边界尚需核对',
                    question_number_census_requires_review: '原题号范围需要核对',
                    unbalanced_environment: '公式或表格环境不匹配，需要核对逐页稿',
                    empty_question_content: '该题尚未取得完整正文，需要核对逐页稿',
                    original_answer_ambiguous: '原版答案不能唯一对应，需要核对',
                    original_answer_unassigned: '部分原版答案尚未对应到题目',
                    original_answer_without_question: '原版答案中的题号尚未找到对应原题',
                    source_structure_requires_review: '原文中的公式、选项或表格结构需要核对',
                    source_math_delimiter_requires_review: parsedSourceReasonText('source_math_delimiter_requires_review'),
                    source_structure_census_requires_review: parsedSourceReasonText('source_structure_census_requires_review'),
                    nested_table: '表格包含嵌套结构，暂不能可靠确定题目边界',
                    invalid_choice_structure: '选项结构不完整，需要核对',
                    empty_source: '未取得可用于拆题的原文',
                    no_question_starts: '未找到可可靠绑定的题号',
                    source_contains_review_marker: '原文含待核对或待补占位，需要对照原页',
                    global_source_boundary_uncertain: '题目边界尚不能确定',
                    unowned_source_text: '部分原文尚未归属到题目',
                    unowned_section_statement: '部分说明尚未确定所属题目',
                    ambiguous_answer_binding: '原版答案与题目尚不能唯一对应',
                    unclosed_environment: '公式或表格结构未闭合，需要核对逐页稿',
                    empty_choice_options: '选项列表中存在空选项，需要核对',
                    fragment_metadata_missing: '此页已保留人工工作稿，需要核对题目与答案的对应',
                    fragment_pages_pending: '此页仍在识别，已到达页面的题卡可以先校对',
                    fragment_answer_boundary_recovered: '已按原题号在本地分开相邻答案，原文未改，请核对归属',
                    fragment_same_page_continuation: '已合并本页相邻的同题续文，请对照原页核对',
                    fragment_answer_outgoing_recovered: parsedSourceReasonText('fragment_answer_outgoing_recovered'),
                    fragment_answer_same_page_edge_recovered: parsedSourceReasonText('fragment_answer_same_page_edge_recovered'),
                    fragment_answer_same_page_tail_recovered: parsedSourceReasonText('fragment_answer_same_page_tail_recovered'),
                    fragment_answer_outgoing_ignored_for_same_page_head: parsedSourceReasonText('fragment_answer_outgoing_ignored_for_same_page_head'),
                    fragment_possible_answer_tail_unassigned: parsedSourceReasonText('fragment_possible_answer_tail_unassigned'),
                    number_embedded_answer_boundary_unproved: '原答案中疑似混入下一题，相关原文已单独保留',
                    fragment_continuation_unproved: '跨页续文尚不能唯一对应，已单独保留原文',
                    fragment_continuation_unclosed: '跨页题目或答案尚未找到完整续文',
                    fragment_continuation_interrupted: '跨页关系存在冲突，相关原文已单独保留',
                    fragment_outgoing_not_page_tail: '续页标记与本页顺序不符，需要核对',
                    fragment_repeated_head_continuation_conflict: '重复题号与跨页标记冲突，需要核对',
                    fragment_question_number_gap: '原题号不连续，请核对是否存在漏题',
                    fragment_page_incomplete: '此页尚未完整识别，已保留首次识图稿',
                    page_incomplete: '此页尚未完整识别，已保留首次识图稿',
                    number_prefix_unproved: '原题号与正文开头尚不能可靠对应',
                    number_prefix_missing: '正文开头缺少可确认的原题号',
                    number_mismatch: '识别题号与正文中的题号不一致',
                    number_missing: '此段尚未识别出可靠原题号',
                    number_not_applicable: '题号标记与内容类型冲突，需要核对',
                    duplicate_stem_number: '发现重复原题号，相关题文已单独保留',
                    no_proved_stem_fragments: '暂未找到能可靠对应的题干，逐页原稿已保留',
                    stem_relationship_unproved: '题干归属尚不能确认，原文已保留',
                    unknown_role: '此段尚不能判断是题目、答案还是说明，原文已保留',
                    unknown_edge: '此段的跨页关系尚不能确认，原文已保留',
                    original_answer_conflict: parsedSourceReasonText('original_answer_conflict'),
                    fragment_math_review: parsedSourceReasonText('fragment_math_review'),
                    fragment_choices_review: parsedSourceReasonText('fragment_choices_review'),
                    control_characters: parsedSourceReasonText('control_characters'),
                    figure_layout_review: parsedSourceReasonText('figure_layout_review'),
                    fragment_incoming_edge_ignored_for_visible_head: parsedSourceReasonText('fragment_incoming_edge_ignored_for_visible_head')
                };
                const describe = item => {
                    if (!item || typeof item !== 'object') return '';
                    const pages = [...new Set((Array.isArray(item.page_numbers) ? item.page_numbers : [item.page_number])
                        .filter(number => Number.isInteger(number) && number > 0))].sort((a,b) => a-b);
                    const scope = pages.length ? `第 ${pages.join('、')} 页` : '';
                    const number = Number.isInteger(item.source_number) && item.source_number > 0 ? `原题号 ${item.source_number}` : '';
                    const reasons = Array.isArray(item.reason_codes) ? item.reason_codes : [item.reason_code || item.reason];
                    const message = typeof item.message === 'string' && item.message.trim() ? item.message.trim()
                        : [...new Set(reasons.filter(code => typeof code === 'string' && code).map(code => labels[code] || '本地整理原因：' + code))].join('；');
                    const prefix = [scope, number].filter(Boolean).join('，');
                    return (prefix ? prefix + '：' : '') + (message || '原文尚未归属，已保留逐页工作稿。');
                };
                const lines = [...new Set([...issues, ...ranges, ...reasons.map(reason =>
                    typeof reason === 'string' ? {reason} : reason)].map(describe).filter(Boolean))];
                if (incomplete && !lines.length) lines.push('部分原文尚未整理为题卡，逐页识图稿已保留，可校对后在本地重新整理。');
                return {localDraft: true, incomplete, manual: draft.status === 'manual', lines, issues,
                    classificationPending: report?.pdf_draft_metadata?.metadata_failed === true
                        || ['failed', 'metadata_failed', 'unconfigured', 'classification_pending'].includes(report?.pdf_draft_metadata?.status),
                    summary: pdfProjectParseReportSummary(report, {includeLocalMessage: false})};
            }
            // A cached parse report may coexist with the current local
            // structure check. Prefer its concrete blockers over a generic
            // legacy partial-result message.
            const localStructure = report?.pdf_local_structure || {};
            const localIssues = Array.isArray(localStructure.page_issues) ? localStructure.page_issues
                : (Array.isArray(report?.pdf_project_structure?.page_issues) ? report.pdf_project_structure.page_issues : []);
            const localReasons = Array.isArray(localStructure.manual_reasons) ? localStructure.manual_reasons : [];
            const draftBoundaryCodes = ['answer_section_ambiguous', 'question_section_missing',
                'question_region_unproved', 'source_structure_census_requires_review',
                'source_page_binding_unproved', 'question_numbers_unproved'];
            const currentDraftBlocker = localReasons.some(code => draftBoundaryCodes.includes(code))
                || localIssues.some(issue => Array.isArray(issue?.reason_codes)
                    && issue.reason_codes.some(code => draftBoundaryCodes.includes(code)));
            if (currentDraftBlocker) {
                const review = pdfStructureReviewState({...report,
                    pdf_local_draft: {status: 'manual', question_count: 0, manual_reasons: localReasons,
                        page_issues: localIssues, unresolved_ranges: []}}, task);
                return {...review, localDraft: false, summary: pdfProjectParseReportSummary(report)};
            }
            const current = report?.pdf_project_legacy_parse || report?.pdf_project_parse;
            const parallel = report?.pdf_parallel_split;
            if ((current && typeof current === 'object')
                    || ['mathbank.pdf-parallel-split.v1', 'mathbank.pdf-full-context-split.v1'].includes(parallel?.schema)) {
                const incomplete = task.partial === true || current?.partial === true
                    || ['partial', 'cancelled', 'source_changed'].includes(parallel?.status)
                    || ['partial', 'partial_manual_review'].includes(current?.status)
                    || (typeof task.partial !== 'boolean' && report?.pdf_project_partial === true);
                const lines = [];
                if (incomplete) {
                    (Array.isArray(parallel?.groups) ? parallel.groups : []).forEach(group => {
                        if (!['failed', 'pending', 'running'].includes(group?.status)) return;
                        const numbers = [...new Set((Array.isArray(group.source_numbers) ? group.source_numbers : [])
                            .filter(n => Number.isSafeInteger(n) && n > 0))].sort((a,b) => a-b);
                        if (numbers.length) lines.push(`原题号 ${numbers.join('、')} 所在题组尚未完成，原文已保留。`);
                    });
                    if (!lines.length) lines.push('部分题目或原文范围尚未处理完成，未处理的原文和已有题卡均已保留。');
                }
                return {incomplete, manual: false, lines, issues: [], summary: pdfProjectParseReportSummary(report)};
            }
            const local = report?.pdf_local_structure || {};
            const codes = Array.isArray(local.manual_reasons) ? local.manual_reasons.filter(value => typeof value === 'string') : [];
            const issues = Array.isArray(local.page_issues) ? local.page_issues
                : (Array.isArray(report?.pdf_project_structure?.page_issues) ? report.pdf_project_structure.page_issues : []);
            const labels = {
                nested_table: '表格包含嵌套结构，暂不能可靠确定题目边界',
                unclosed_environment: '表格或公式环境未闭合，需要核对识别工作稿',
                empty_choice_options: '选项列表中存在空选项，需要核对',
                invalid_choice_structure: '选项结构不完整，需要核对',
                empty_source: '未取得可用于拆题的原文',
                no_question_starts: '未找到可可靠绑定的题号'
            };
            const explain = code => labels[code] || ('结构检查原因：' + code);
            const lines = [];
            issues.forEach(issue => {
                if (!Number.isInteger(issue?.page_number) || issue.page_number < 1) return;
                const reasons = Array.isArray(issue.reason_codes) ? issue.reason_codes.filter(code => typeof code === 'string') : [];
                if (!reasons.length) return;
                const number = Number.isInteger(issue.source_number) && issue.source_number > 0 ? `，原题号 ${issue.source_number}` : '';
                lines.push(`第 ${issue.page_number} 页${number}：` + [...new Set(reasons)].map(explain).join('；'));
            });
            if (!lines.length) lines.push(...[...new Set(codes)].map(explain));
            const manual = codes.length > 0 || issues.some(issue => issue?.blocked === true)
                || ['manual_review', 'partial_manual_review'].includes(local.status);
            const incomplete = task.partial === true || report?.pdf_project_partial === true || manual;
            if (incomplete && !lines.length) lines.push('部分题目或原文范围尚未可靠归类，已有识别原文已保留。');
            return { incomplete, manual, lines, issues };
        }

        function paperSplittingReportSummary(splitting, validation) {
            const partialSummary = validation?.partial === true
                && Number.isSafeInteger(validation.accepted_count) && validation.accepted_count > 0
                && Number.isSafeInteger(validation.rejected_count) && validation.rejected_count > 0
                ? `已保留 ${validation.accepted_count} 道有效题目；另有 ${validation.rejected_count} 项题目数据不完整，未生成题卡，请对照原页检查漏题。`
                : '';
            if (!splitting || !Number.isSafeInteger(splitting.calls) || splitting.calls < 1) return partialSummary;
            const retries = Number.isSafeInteger(splitting.retries) && splitting.retries >= 0
                && splitting.retries < splitting.calls ? splitting.retries : null;
            return partialSummary + `PDF 整卷拆题请求 ${splitting.calls} 次` +
                (retries !== null ? `，其中失败后重试 ${retries} 次` : '') +
                (Number.isSafeInteger(splitting.timeout_seconds) && splitting.timeout_seconds > 0 && splitting.timeout_seconds <= 7200
                    ? `；每次超时设为 ${splitting.timeout_seconds} 秒。` : '。');
        }

        function sourceVerificationForReport(report) {
            return report?.docx_source_verification || report?.pdf_source_verification;
        }

        function pdfLayoutNotes(report) {
            const notes = Array.isArray(report?.pdf_layout?.notes)
                ? report.pdf_layout.notes.map(value => String(value)).filter(Boolean) : [];
            // The server keeps only unresolved Word extraction warnings here;
            // historical extraction counts and general diagnostics are not
            // current warnings. Keep these concrete reasons inspectable even
            // when source comparison alone preserved a source placeholder.
            if (Array.isArray(report?.word_extraction_warnings)) {
                notes.unshift(...report.word_extraction_warnings
                    .filter(value => typeof value === 'string' && value.trim())
                    .map(value => `Word 提取：${value.trim()}`));
            }
            if (Array.isArray(report?.ignored_source_notes)) {
                notes.unshift(...report.ignored_source_notes.filter(value => typeof value === 'string' && value.trim()));
            }
            const nativeQuality = Array.isArray(report?.pdf_native_quality) ? report.pdf_native_quality : [];
            nativeQuality.forEach(page => {
                if (!Number.isInteger(page?.page_number) || page.page_number <= 0 || !Array.isArray(page.reasons)) return;
                const reasons = [...new Set(page.reasons.filter(reason => typeof reason === 'string')
                    .map(reason => reason.trim()).filter(Boolean))];
                if (reasons.length) notes.push(`第${page.page_number}页转入视觉识别：${reasons.join('；')}`);
            });
            const nativeRepair = Array.isArray(report?.pdf_native_repair) ? report.pdf_native_repair : [];
            nativeRepair.forEach(page => {
                if (!Number.isSafeInteger(page?.page_number) || page.page_number <= 0
                    || !['repaired', 'fallback'].includes(page.status)) return;
                const details = Array.isArray(page.notes) ? page.notes.filter(note => typeof note === 'string')
                    .map(note => note.trim()).filter(Boolean) : [];
                if (page.status === 'fallback' && typeof page.reason === 'string' && page.reason.trim()) {
                    details.unshift(page.reason.trim());
                }
                if (details.length) notes.push(`第${page.page_number}页${page.status === 'fallback' ? '未采用' : ''}` +
                    `本地公式结构修复：${[...new Set(details)].join('；')}`);
            });
            const verification = sourceVerificationForReport(report);
            const skipped = Array.isArray(verification?.skipped_reasons) ? verification.skipped_reasons : [];
            skipped.forEach(item => {
                if (!item || typeof item.reason !== 'string' || !item.reason.trim()) return;
                notes.push('未自动核验：' + pdfReviewItemLabel(item) + '：' + item.reason);
            });
            const invalid = Array.isArray(verification?.invalid_items) ? verification.invalid_items : [];
            invalid.forEach(item => {
                if (!item || typeof item.reason !== 'string' || !item.reason.trim()) return;
                notes.push('核验结果未采纳：' + pdfReviewItemLabel(item) + '：' + item.reason.trim());
            });
            return [...new Set(notes)];
        }

        function pdfReviewQuestionLabel(item) {
            const sourceNumber = Number(item?.source_number);
            if (Number.isInteger(sourceNumber) && sourceNumber > 0) return `第${sourceNumber}题`;
            const questionIndex = Number(item?.question_index);
            return item?.question_index != null && Number.isInteger(questionIndex) && questionIndex >= 0
                ? `第${questionIndex + 1}张题卡` : '题号未确定';
        }

        function pdfReviewPageLabel(item) {
            const pages = Array.isArray(item?.source_pages)
                ? [...new Set(item.source_pages.map(Number).filter(page => Number.isInteger(page) && page > 0))] : [];
            if (!pages.length && item?.page_index != null) {
                const pageIndex = Number(item.page_index);
                if (Number.isInteger(pageIndex) && pageIndex >= 0) pages.push(pageIndex + 1);
            }
            return pages.length ? `原卷第${pages.join('、')}页` : '';
        }

        function pdfReviewItemLabel(item) {
            const pageLabel = pdfReviewPageLabel(item);
            return pdfReviewQuestionLabel(item) + (pageLabel ? `（${pageLabel}）` : '');
        }

        function createPdfReviewQuestionLink(item, includePages = false) {
            const button = document.createElement('button');
            button.type = 'button';
            button.className = 'pdf-review-question-link text-left font-semibold underline underline-offset-2';
            button.textContent = includePages ? pdfReviewItemLabel(item) : pdfReviewQuestionLabel(item);
            const questionIndex = Number(item?.question_index);
            button.disabled = item?.question_index == null || !Number.isInteger(questionIndex) || questionIndex < 0;
            if (!button.disabled) {
                button.dataset.questionIndex = String(questionIndex);
                button.title = '点击定位到对应题卡';
                button.addEventListener('click', () => {
                    const card = document.getElementById(`parsed-card-${questionIndex}`);
                    if (!card) return;
                    card.scrollIntoView({behavior: 'smooth', block: 'start'});
                    card.tabIndex = -1;
                    card.focus({preventScroll: true});
                });
            }
            return button;
        }

        function pdfSourceExcerptTitle(item, index) {
            const reason = String(item?.reason || '请检查是否漏题或遗漏内容');
            const pageLabel = pdfReviewPageLabel(item);
            const affected = Array.isArray(item?.affected_questions) ? item.affected_questions : [];
            if (item?.scope === 'page_unassigned') {
                return `${pageLabel || '原卷页面'}，尚无法确定题号：${reason}`;
            }
            if (affected.length && ['question', 'possible_questions'].includes(item?.scope)) {
                const prefix = item.scope === 'possible_questions' ? '可能涉及' : '';
                return prefix + affected.map(pdfReviewQuestionLabel).join('、') +
                    (pageLabel ? `（${pageLabel}）` : '') + `：${reason}`;
            }
            return `原文或插图对照 ${index + 1}：${reason}`;
        }

        function pdfReviewItemsForReport(report) {
            if (!report || typeof report !== 'object') return [];
            const questions = Array.isArray(parsedQuestionsData) ? parsedQuestionsData : [];
            const matches = Array.isArray(report.source_matches) ? report.source_matches : [];
            const items = new Map();
            (Array.isArray(report.pdf_review_items) ? report.pdf_review_items : []).forEach(item => {
                const index = item?.question_index;
                if (Number.isInteger(index) && index >= 0 && index < questions.length) {
                    items.set(index, {...item});
                }
            });
            questions.forEach((question, index) => {
                const review = question?.source_review;
                const pending = parsedQuestionNeedsSourceReview(index, question);
                if (parsedQuestionWasVisionVerified(question) && !pending) {
                    items.delete(index);
                    return;
                }
                if (review?.required !== true && !pending && !items.has(index)) return;
                const existing = items.get(index);
                const display = parsedSourceReviewDisplay(index, question, report);
                const numbers = new Set(matches.filter(match => match?.question_index === index)
                    .map(match => match.source_number).filter(number => Number.isInteger(number) && number > 0));
                if (Number.isInteger(review?.source_number) && review.source_number > 0) {
                    numbers.add(review.source_number);
                }
                const pages = [...(Array.isArray(review?.source_pages) ? review.source_pages : [])];
                (Array.isArray(question?.pdf_source_figures) ? question.pdf_source_figures : []).forEach(figure => {
                    if (Number.isInteger(figure?.page_index) && figure.page_index >= 0) pages.push(figure.page_index + 1);
                });
                // A current card's required flag is sufficient to list the card,
                // but its position and model-written stem never establish the
                // original question number. Use only explicit source evidence.
                items.set(index, {
                    question_index: index,
                    source_number: existing
                        ? (Number.isInteger(existing.source_number) && existing.source_number > 0 ? existing.source_number : null)
                        : (numbers.size === 1 ? [...numbers][0] : null),
                    source_pages: Array.isArray(existing?.source_pages) ? existing.source_pages
                        : [...new Set(pages.filter(page => Number.isInteger(page) && page > 0))].sort((a, b) => a - b),
                    review_state: display.state,
                    repair_summary: display.state === 'edited' ? '' : parsedSourceRepairSummary(question),
                    reasons: display.state === 'not_checked'
                        ? ['未完成视觉核验：' + (display.reasons.length ? display.reasons.join('；')
                            : (Array.isArray(existing?.reasons) ? existing.reasons.join('；') : '尚无可采用的核验结论。'))]
                        : [(display.state === 'different' ? '模型发现差异：'
                            : display.state === 'uncertain' ? '模型尚无法确认：' : '') + display.reasons.join('；')],
                });
            });
            return [...items.values()].sort((a, b) => a.question_index - b.question_index);
        }

        function pdfSourceVerificationReportSummary(verification, report) {
            if (!verification || verification.status === 'disabled') return '';
            if (pdfReportReusesSplit(report)) {
                const history = pdfSourceVerificationReportSummary(verification);
                return history ? '此前核验记录：' + history.replace(/额外调用/g, '当时调用') : '';
            }
            const count = key => {
                const value = Number(verification[key]);
                return Number.isFinite(value) && value > 0 ? Math.floor(value) : 0;
            };
            const notes = Array.isArray(verification.notes) ? verification.notes.map(String).filter(Boolean)
                : (verification.note ? [String(verification.note)] : []);
            if (verification.status === 'failed') {
                return `自动核验额外调用 ${count('calls')} 次；` +
                    (notes.join('；') || '核验未完成，原有提取说明已保留，不影响导入。');
            }
            if (!count('calls')) {
                const skipped = Array.isArray(verification.skipped_reasons) ? verification.skipped_reasons : [];
                const reasons = [...new Set(skipped.filter(item => item && typeof item.reason === 'string')
                    .map(item => item.reason.trim()).filter(Boolean))];
                const explanation = reasons.length ? reasons.slice(0, 2).join('；')
                    : (notes.length ? notes.join('；') : '现有依据不足以自动确认');
                return count('pending')
                    ? `${explanation}；有 ${count('pending')} 题保留提取说明，不影响导入。` +
                        (reasons.length > 2 ? '其他原因可展开处理说明查看。' : '')
                    : '本地检查后，无需额外模型核验。';
            }
            const checkedSummary = verification.status === 'partial'
                ? `本地检查后，收到 ${count('checked')} 题的有效核验结论，`
                : `本地检查后，AI 核验 ${count('checked')} 题，`;
            const corrected = count('repaired') ? `其中自动修正 ${count('repaired')} 题，` : '';
            const pendingLayout = count('layout_pending')
                ? '其中 ' + count('layout_pending') + ' 题已核对题文，仍需查看版面提示。' : '';
            return checkedSummary + `已确认 ${count('confirmed')} 题，` + corrected +
                `保留提取说明 ${count('pending')} 题（额外调用 ${count('calls')} 次）。` +
                pendingLayout +
                (verification.status === 'partial' ? '有效结论已逐题保留，未完成的题目单独提示。' : '') +
                (count('skipped') ? `其中 ${count('skipped')} 题未执行自动核验。` : '') +
                (notes.length ? notes.join('；') : '');
        }

        function importIntegrityActions(report) {
            const proof = report?.import_integrity;
            if (!proof || !Array.isArray(proof.remaining) || !Array.isArray(proof.source_restores)) return [];
            const names = {options: '选项', subparts: '小问', answer_order: '答案对应关系', missing_answer: '原解', missing_figure: '题干配图',
                verification_invalidated: '修正后的题文'};
            const describe = (rows, restored) => {
                const groups = new Map();
                for (const row of rows) {
                    if (!row || typeof row.code !== 'string' || !Object.hasOwn(names, row.code)) continue;
                    const n = row.source_number;
                    const i = row.question_index;
                    const label = Number.isSafeInteger(n) && n > 0 && n < 1000 ? '原题 ' + n
                        : Number.isSafeInteger(i) && i >= 0 && i < 10000 ? '题卡 ' + (i+1) : '';
                    if (!label) continue;
                    if (!groups.has(row.code)) groups.set(row.code, new Set());
                    groups.get(row.code).add(label);
                }
                return [...groups.entries()].map(([key, labels]) => {
                    const bound = [...labels].slice(0, 12).join('、') + (labels.size > 12 ? '等' : '');
                    if (restored && key === 'answer_order') return bound + ' 的原解相互错位，已按原文归位并复查全卷';
                    if (restored) return bound + ' 缺少' + names[key] + '，已从原文补回并重新比对全卷';
                    if (key === 'missing_figure') return bound + ' 提到图形但题干没有图片，请检查原页和选页范围';
                    if (key === 'verification_invalidated') return bound + ' 在核验后发生变化，原核验已失效';
                    return bound + ' 的' + names[key] + '仍需对照原件';
                });
            };
            const actions = [...describe(proof.source_restores, true), ...describe(proof.remaining, false)];
            if (Array.isArray(proof.unlocated_numbers)) {
                const missing = proof.unlocated_numbers.filter(n => Number.isSafeInteger(n) && n > 0 && n < 1000);
                if (missing.length) actions.push('原文中有 ' + missing.length + ' 个题号未能定位到题卡，请核对第 '
                    + missing.slice(0, 12).join('、') + (missing.length > 12 ? ' 等' : '') + ' 题');
            }
            return actions;
        }

        function pdfReportedTokens(report) {
            if (!report?.pdf_stage_ms || pdfReportReusesSplit(report) || report.pdf_split_resumed || report.pdf_partial_recovery
                || report.pdf_partial_checkpoint || report.pdf_resume) return '';
            const stages = [];
            const valid = n => Number.isSafeInteger(n) && n >= 0;
            const count = usage => valid(usage?.total_tokens) ? usage.total_tokens : 0;
            const add = (name, n) => {
                if (valid(n) && n) stages.push([name, n]);
            };
            // OCR and layout share pdf_vision. The hybrid fallback counter
            // includes the full split, but its usage belongs to pdf_splitting.
            add('识图与定位', count(report.pdf_vision?.usage));
            add('配图复查', count(report.pdf_layout?.crop_review?.usage));
            const attempts = report.pdf_hybrid?.attempts;
            const hybrid = Array.isArray(attempts)
                ? attempts.reduce((sum, row) => sum + count(row?.usage), 0) : 0;
            add('拆题与分类', hybrid + count(report.pdf_splitting?.usage) + count(report.classification_recovery?.usage));
            add('原页核验与修正', count(report.pdf_source_verification?.usage));
            const total = stages.reduce((sum, pair) => sum + pair[1], 0);
            if (!valid(total) || !total) return '';
            return '模型回报用量合计 ' + total.toLocaleString('en-US') + ' tokens（'
                + stages.map(([label, n]) => label + ' ' + n.toLocaleString('en-US')).join('，')
                + '）。仅统计有用量回执的请求，实际计费以平台账单为准';
        }

        function pdfStageSummary(report) {
            const times = report?.pdf_stage_ms;
            const valid = n => Number.isSafeInteger(n) && n >= 0;
            if (!valid(times?.total) || !valid(times.split)) return '';
            const seconds = ms => ms > 0 && ms < 100 ? '不足 0.1 秒' : (ms / 1000).toFixed(1) + ' 秒';
            const labels = [['extraction', '提取与识图'], ['figures', '配图'], ['source', '原文整理'],
                ['split', '拆题与分类'], ['review', '原页复核与收尾']];
            const parts = labels.filter(([key]) => valid(times[key]) && times[key] > 0)
                .map(([key, label]) => label + ' ' + seconds(times[key]));
            const summary = '本次处理用时 ' + seconds(times.total);
            return parts.length ? summary + '（' + parts.join('，') + '）' : summary;
        }

        function pdfSplitRouteSummary(report) {
            const plan = report?.pdf_hybrid;
            if (!plan || !report.pdf_stage_ms) return '';
            if (plan.status === 'full_source_fallback') return '分类结果未能完整对应原文，已改为整卷拆题';
            if (plan.mode === 'original' && Array.isArray(plan.global_reasons)
                && plan.global_reasons.includes('metadata_reuse_below_mixed_character_fraction_policy')) {
                return '能独立保留的题文与原解不足一半，已采用整卷拆题';
            }
            if (plan.status !== 'used' || plan.source_basis !== 'first_pass_transcription') return '';
            if (plan.mode === 'whole_metadata') return '保留逐页转录的题文与原解，模型只做分类';
            if (plan.mode !== 'hybrid') return '';
            const kept = plan.attempts?.[0]?.retained_review_drafts;
            if (plan.calls === 1 && Number.isSafeInteger(kept) && kept > 0 && kept === plan.split_groups) {
                return '模型只做分类，其中 ' + kept + ' 题沿用待核对的转录稿';
            }
            return '已保留可逐题对应的转录稿，另行拆分存疑题组';
        }

        function renderSourceIntegrityReport(report) {
            parsedSourceReviewReport = report;
            parsedQuestionsData.forEach((question, index) => updateParsedSourceReviewState(index));
            renderPdfFigureReviewPanel(report);
            const oldReport = document.getElementById('parsedSourceIntegrityReport');
            if (oldReport) oldReport.remove();
            const unmatched = Array.isArray(report?.unmatched_source) ? report.unmatched_source : [];
            const reviewCount = Number(report?.source_review_count || 0);
            const layoutSummary = pdfLayoutReportSummary(report?.pdf_layout, report);
            const extractionSummary = pdfExtractionReportSummary(report?.pdf_extraction, report?.pdf_vision, report?.pdf_resume, report);
            const splittingSummary = pdfProjectParseReportSummary(report, {includeOcr: !extractionSummary})
                || ((report?.pdf_project_legacy_parse || report?.pdf_project_parse) ? '' : paperSplittingReportSummary(report?.pdf_splitting, report?.pdf_question_validation));
            const verificationSummary = pdfSourceVerificationReportSummary(sourceVerificationForReport(report), report);
            const warnings = pdfLayoutWarnings(report);
            const notes = pdfLayoutNotes(report);
            const reviewItems = pdfReviewItemsForReport(report);
            const classification = report?.classification_recovery;
            const anchors = Array.isArray(report?.restored_image_anchors) ? report.restored_image_anchors.length : 0;
            const actions = [];
            const timing = pdfStageSummary(report);
            if (timing) actions.push(timing);
            const usage = pdfReportedTokens(report);
            if (usage) actions.push(usage);
            actions.push(...importIntegrityActions(report));
            const zoom = report?.pdf_source_verification?.option_detail_pages;
            if (Array.isArray(zoom)) {
                const checked = [...new Set(zoom.filter(n => Number.isSafeInteger(n) && n > 0 && n <= 100000))];
                if (checked.length) actions.push('已放大原件第 ' + checked.join('、') + ' 页的选项行核对细节');
            }
            const route = pdfSplitRouteSummary(report);
            if (route) actions.push(route);
            const audit = report?.pdf_card_audit;
            const validCount = n => Number.isSafeInteger(n) && n >= 0;
            const numbers = list => Array.isArray(list)
                ? list.filter(n => validCount(n) && n > 0 && n <= 999).slice(0, 20).join('、') : '';
            const draftNumbers = numbers(report?.pdf_hybrid?.paired_draft_numbers);
            let auditNotice = '';
            if (audit && [audit.cards, audit.located_stems, audit.answers, audit.located_answers].every(validCount)
                    && audit.located_stems <= audit.cards && audit.located_answers <= audit.answers && audit.answers <= audit.cards) {
                const parts = ['题干 ' + audit.located_stems + '/' + audit.cards];
                if (audit.answers) parts.push('非空答案 ' + audit.located_answers + '/' + audit.answers);
                actions.push('在提取文本中定位到' + parts.join('，') + '，定位不代表已对照原页核验');
                if (validCount(audit.paired_questions) && audit.paired_questions !== audit.cards) {
                    auditNotice = '原卷题号与答案共 ' + audit.paired_questions + ' 组，生成 ' + audit.cards + ' 题，请核对';
                }
                if (validCount(audit.unreferenced_figures) && audit.unreferenced_figures > 0) {
                    actions.push(audit.unreferenced_figures + ' 张已归位配图未在最终题卡中找到，请对照原页');
                }
                const repairs = report?.pdf_source_field_protection?.choice_tails_restored;
                if (Array.isArray(repairs)) {
                    for (const item of repairs.slice(0, 20)) {
                        if (validCount(item?.source_number) && Array.isArray(item.options)
                                && item.options.length && item.options.every(v => typeof v === 'string' && /^[A-D]$/.test(v))) {
                            actions.push('第 ' + item.source_number + ' 题已从转录稿补回 ' + item.options.join('、') + ' 选项的后半段');
                        }
                    }
                }
                const pairs = report?.pdf_answer_pairs;
                if (Array.isArray(pairs?.pairs) && pairs.pairs.length) {
                    actions.push(pairs.pairs.length + ' 题已分别核对转录稿中的答案表和简析');
                }
                const conflicts = numbers(pairs?.conflicts);
                if (conflicts) actions.push('第 ' + conflicts + ' 题的答案表、简析或题卡有出入，请核对');
                if (draftNumbers) auditNotice ||= '第 ' + draftNumbers + ' 题仅保留转录稿，请核对原页';
                if (auditNotice) actions.push(auditNotice);
            }
            if (Array.isArray(report?.pdf_transcript_alignment)) {
                const changes = report.pdf_transcript_alignment;
                for (const [kind, action, name] of [
                    ['fraction_bar_extent', '按原页分数线位置校正', '分式'],
                    ['missing_cjk_glyph', '按原页字形补回', '漏字'],
                    ['extra_cjk_glyph', '按原页字形移除', '多识别的文字'],
                    ['repeated_ink_term', '按原页重复字形校正', '词语'],
                    ['horizontal_glyph', '按原页字形校正', '横线与汉字混淆'],
                    ['vector_label_case', '按原页校正', '向量字母大小写'],
                    ['angle_glyph', '按原页校正', '角号'],
                    ['absolute_value_bars', '按原页补回', '绝对值线'],
                    ['fraction_outer_sign', '按原页校正', '分式外的符号'],
                    ['numeric_table_cell', '按原页字形校正', '表格数字'],
                    ['score_annotation', '按原页行位置校正', '步骤分值'],
                    ['formula_review_note', '将识图备注移至核对记录，共', ''],
                    ['math_delimiter', '整理', '公式定界符'],
                    ['printed_prose_note', '按原页字形将识图备注移出正文，共', ''],
                    ['printed_page_number', '按原页排除', '混入正文的页码'],
                    ['empty_choice_position', '按原页确认', '选择题留空位置']
                ]) {
                    const records = changes.filter(item => item?.kind === kind);
                    if (!records.length) continue;
                    const pages = [...new Set(records.map(item => item.page_number)
                        .filter(n => Number.isSafeInteger(n) && n > 0))].sort((a, b) => a - b);
                    const suffix = pages.length ? '（第 ' + pages.join('、') + ' 页）' : '';
                    actions.push('已' + action + ' ' + records.length + ' 处' + name + suffix);
                }
            }
            const recovered = Array.isArray(report?.recovered_source_questions)
                ? report.recovered_source_questions.filter(n => Number.isSafeInteger(n) && n > 0) : [];
            if (recovered.length) actions.push('已从完整原文补回第 ' + recovered.join('、') + ' 题');
            if (anchors) actions.push(`已按原文恢复 ${anchors} 道题的配图位置`);
            if (classification?.calls === 1) {
                const resolved = Number.isSafeInteger(classification.resolved) ? classification.resolved : 0;
                actions.push(`教材分类复核调用 1 次，已补全 ${resolved} 道题的分类`);
            }
            if (!unmatched.length && !reviewCount && !layoutSummary && !extractionSummary && !splittingSummary && !verificationSummary && !reviewItems.length && !notes.length && !actions.length) return;
            const wrapper = document.getElementById('parsedQuestionsWrapper');
            if (!wrapper) return;
            const panel = document.createElement('details');
            panel.id = 'parsedSourceIntegrityReport';
            panel.className = 'rounded-xl border border-slate-200 bg-slate-50 p-3 text-xs text-slate-600 shrink-0';
            const reportToggle = document.createElement('summary');
            reportToggle.className = 'cursor-pointer font-semibold';
            const unplacedFigures = Number(report?.pdf_layout?.unmatched_figures || 0);
            const rejectedQuestions = report?.pdf_question_validation?.rejected_count;
            reportToggle.textContent = Number.isSafeInteger(rejectedQuestions) && rejectedQuestions > 0
                ? `有 ${rejectedQuestions} 项未生成题卡 · 请对照原页检查漏题`
                : auditNotice ? auditNotice + " · 查看提取说明"
                : Number.isSafeInteger(unplacedFigures) && unplacedFigures > 0
                ? `有 ${unplacedFigures} 张配图未自动归位 · 查看提取说明（不影响导入）`
                : reviewItems.length ? `提取说明与原文对照 · ${reviewItems.length} 道题可选查看（不影响导入）`
                : '提取说明与原文对照（可选查看，不影响导入）';
            panel.appendChild(reportToggle);
            if (actions.length) {
                const result = document.createElement('p');
                result.className = 'mb-2';
                result.textContent = actions.join('。') + '。';
                panel.appendChild(result);
            }
            if (splittingSummary) {
                const summary = document.createElement('p');
                summary.className = 'pdf-splitting-summary mb-2';
                summary.textContent = splittingSummary;
                panel.appendChild(summary);
            }
            if (verificationSummary) {
                const summary = document.createElement('p');
                summary.className = 'pdf-source-verification-summary mb-2 text-slate-600 whitespace-pre-wrap';
                summary.textContent = verificationSummary;
                panel.appendChild(summary);
            }
            if (reviewItems.length) {
                const heading = document.createElement('strong');
                heading.textContent = `原文对照记录（${reviewItems.length} 题）`;
                panel.appendChild(heading);
                const list = document.createElement('ul');
                list.className = 'pdf-review-question-list space-y-2 mt-2 mb-3';
                reviewItems.forEach(item => {
                    const row = document.createElement('li');
                    row.dataset.reviewState = item.review_state || 'not_checked';
                    row.appendChild(createPdfReviewQuestionLink(item, true));
                    const reason = document.createElement('span');
                    reason.className = 'whitespace-pre-wrap break-words';
                    reason.textContent = '：' + (Array.isArray(item?.reasons) && item.reasons.length
                        ? item.reasons.map(String).join('；') : '请对照原卷核对本题。') +
                        (item.repair_summary ? '；' + item.repair_summary : '');
                    row.appendChild(reason);
                    list.appendChild(row);
                });
                panel.appendChild(list);
            }
            if (layoutSummary) {
                const summary = document.createElement('p');
                summary.className = 'font-semibold mb-2';
                summary.textContent = layoutSummary;
                panel.appendChild(summary);
            }
            if (extractionSummary) {
                const summary = document.createElement('p');
                summary.className = 'pdf-extraction-summary mb-2';
                summary.textContent = extractionSummary;
                panel.appendChild(summary);
            }
            warnings.forEach(warning => {
                const line = document.createElement('p');
                line.className = 'mb-2 whitespace-pre-wrap break-words';
                line.textContent = warning;
                panel.appendChild(line);
            });
            const message = document.createElement('strong');
            message.textContent = (reviewCount && !reviewItems.length ? `有 ${reviewCount} 道题保留原文对照记录，不影响导入。` : '') +
                (unmatched.length ? `有 ${unmatched.length} 处原文或插图对照资料，请展开查看对应说明。` : '');
            if (message.textContent) panel.appendChild(message);
            unmatched.forEach((item, index) => {
                const details = createSourceExcerptDetails(item.source_excerpt, pdfSourceExcerptTitle(item, index));
                if (Array.isArray(item.affected_questions) && item.scope !== 'page_unassigned') {
                    const links = document.createElement('div');
                    links.className = 'mt-2 flex flex-wrap gap-3';
                    item.affected_questions.forEach(question => links.appendChild(createPdfReviewQuestionLink(question)));
                    details.appendChild(links);
                }
                panel.appendChild(details);
            });
            if (notes.length) {
                const details = document.createElement('details');
                details.className = 'pdf-layout-notes mt-2 text-slate-500';
                const summary = document.createElement('summary');
                summary.className = 'cursor-pointer py-1';
                summary.textContent = `处理说明（${notes.length} 项）`;
                details.appendChild(summary);
                notes.forEach(note => {
                    const line = document.createElement('p');
                    line.className = 'mt-1 whitespace-pre-wrap break-words';
                    line.textContent = note;
                    details.appendChild(line);
                });
                panel.appendChild(details);
            }
            wrapper.insertBefore(panel, wrapper.firstChild);
        }

        function appendSourceIntegrityLog(report) {
            const timing = pdfStageSummary(report);
            if (timing) appendImportLog(timing + '。', 'info');
            const extractionSummary = pdfExtractionReportSummary(report?.pdf_extraction, report?.pdf_vision, report?.pdf_resume, report);
            const splittingSummary = pdfProjectParseReportSummary(report, {includeOcr: !extractionSummary})
                || ((report?.pdf_project_legacy_parse || report?.pdf_project_parse) ? '' : paperSplittingReportSummary(report?.pdf_splitting, report?.pdf_question_validation));
            if (splittingSummary) appendImportLog(splittingSummary, 'info');
            const verificationSummary = pdfSourceVerificationReportSummary(sourceVerificationForReport(report), report);
            if (verificationSummary) appendImportLog(verificationSummary, 'info');
            if (extractionSummary) appendImportLog(extractionSummary, 'info');
            const layoutSummary = pdfLayoutReportSummary(report?.pdf_layout, report);
            if (layoutSummary) {
                appendImportLog(layoutSummary, 'info');
                pdfLayoutWarnings(report).forEach(warning => appendImportLog(warning, 'info'));
            }
            if (!report?.math_locks_created) return;
            const byId = Number(report.math_locks_restored_by_id || report.math_locks_by_id || 0);
            const byContent = Number(report.math_locks_restored_by_content || report.math_locks_by_content || 0);
            const pending = Number(report.source_review_count || 0);
            appendImportLog(`公式核对：${byId} 处按定位恢复，${byContent} 处与原文对应后恢复` +
                (pending ? `；${pending} 道题保留可选提取说明，不影响导入。` : '。'), 'info');
        }

        function replaceParsedQuestions(nextQuestions) {
            const options = arguments.length > 1 && arguments[1] ? arguments[1] : {};
            if (typeof stopDocumentResultRetention === 'function') stopDocumentResultRetention();
            parsedQuestionsGeneration += 1;
            parsedQuestionsData = Array.isArray(nextQuestions) ? nextQuestions : [];
            parsedQuestionsData.forEach(question => {
                if (parsedQuestionHasSourceReview(question) && !parsedSourceReviewSnapshots.has(question)) {
                    parsedSourceReviewSnapshots.set(question, JSON.stringify([
                        String(question.content || ''), String(question.answer_markdown || '')
                    ]));
                }
                if (parsedQuestionWasVisionVerified(question) && !parsedSourceVisionVerifications.has(question)) {
                    parsedSourceVisionVerifications.set(question, JSON.stringify([
                        String(question.content || ''), String(question.answer_markdown || '')
                    ]));
                }
            });
            renderSourceIntegrityReport(null);
            if (typeof resetParsedDuplicateCheckState === 'function') {
                resetParsedDuplicateCheckState();
            }
            if (options.saveDraft !== false) window.MathBankDocumentImportSession?.saveSoon();
            return parsedQuestionsGeneration;
        }

        function isParsedQuestionSaveContextCurrent(generation, index, question) {
            return generation === parsedQuestionsGeneration &&
                   parsedQuestionsData[index] === question;
        }

        function blockImportResetWhileSaving() {
            if (window.MathBankDocumentQueue?.active()) {
                showToast('批量队列正在处理，请先暂停派发并等待在途试卷完成。', 'info');
                return true;
            }
            if (parsedQuestionSaveInFlight.size === 0 && !parsedBatchSaveInFlight) return false;
            const activeCount = Math.max(parsedQuestionSaveInFlight.size, parsedBatchSaveInFlight ? 1 : 0);
            showToast(`仍有 ${activeCount} 个导入任务正在处理，请等待完成后再重置或关闭`, 'info');
            return true;
        }


        window.currentImportSourceFormat = 'tex';

        function setImportTextSourceFormat(format) {
            const markdown = format === 'markdown';
            window.currentImportSourceFormat = markdown ? 'markdown' : 'tex';
            const selector = document.getElementById('importSourceFormat');
            if (selector) selector.value = window.currentImportSourceFormat;
            const sourceLabel = document.getElementById('importSourceLabel');
            if (sourceLabel) sourceLabel.textContent = markdown ? '粘贴或编辑 Markdown 源文' : '粘贴或编辑 LaTeX 源码';
            const textarea = document.getElementById('importLatexContent');
            if (textarea) textarea.placeholder = markdown ? '在此粘贴试卷的 Markdown 内容...' : '在此粘贴试卷的 LaTeX 源代码...';
            const imagesLabel = document.getElementById('importImagesLabel');
            if (imagesLabel) imagesLabel.textContent = markdown ? 'Markdown 配套图片（可选）' : 'TeX 配套图片（可选）';
            const imagesHint = document.getElementById('importImagesHint');
            if (imagesHint) imagesHint.textContent = markdown
                ? '支持 PNG、JPEG、GIF、WebP；请保留与 Markdown 图片引用相同的文件名'
                : '支持 PNG、JPEG、GIF、WebP；请尽量保留与 \\includegraphics 相同的文件名';
            const note = document.getElementById('importMarkdownNote');
            if (note) note.hidden = !markdown;
        }

        function invalidateImportTextRead() {
            const reading = Boolean(window.currentTexReadToken);
            window.currentTexReadToken = null;
            if (reading) {
                const runBtn = document.getElementById('runParseBtn');
                if (runBtn) {
                    runBtn.disabled = false;
                    runBtn.innerHTML = '<i class="fa-solid fa-wand-magic-sparkles"></i><span>开始解析</span>';
                }
            }
        }

        function updateImportSourceView(kind) {
            const wordVerification = document.getElementById('docxVerificationContainer');
            if (wordVerification) {
                wordVerification.hidden = kind !== 'docx';
                wordVerification.classList.toggle('hidden', kind !== 'docx');
            }
            const details = document.getElementById('importSourceDetails');
            const summary = document.getElementById('importFileSummary');
            const images = document.getElementById('texImagesSection');
            if (!details || !summary || !images) return;
            const binary = kind === 'pdf' || kind === 'docx';
            details.hidden = binary;
            const textSource = kind === 'tex' || kind === 'markdown';
            details.open = textSource;
            images.hidden = !textSource;
            summary.classList.toggle('hidden', !binary);
            summary.textContent = binary ? (kind === 'pdf' ? 'PDF 已选择。请设置页码范围与识别策略，然后开始解析。' : 'Word 已选择。将提取正文、公式和插图，结果可逐题校对。') : '';
        }


        function openImportModal() {
            if (typeof window.selectWorkspace === 'function') {
                window.selectWorkspace('import', '导入中心');
            }
            refreshDocumentResultRetention();
        }

        function closeImportModal() {
            if (blockImportResetWhileSaving()) {
                return;
            }
            window.dismissPointPicker?.('import');
            if (typeof performOrphanedTempCropsCleanup === 'function') {
                performOrphanedTempCropsCleanup();
            }
            const workspace = document.getElementById('importWorkspaceSection');
            const returnNavTarget = workspace && workspace.dataset.returnNavTarget
                ? workspace.dataset.returnNavTarget
                : 'bank';
            if (workspace) delete workspace.dataset.returnNavTarget;
            if (typeof window.selectWorkspace === 'function') {
                const workspaceName = returnNavTarget === 'paper'
                    ? '智能组卷'
                    : (returnNavTarget === 'dashboard' ? '工作台'
                        : (returnNavTarget === 'qa' ? 'QA · 常见问题' : '题库管理'));
                window.selectWorkspace(returnNavTarget, workspaceName);
            }
            refreshDocumentResultRetention();
        }

        function syncImportStep() {
            const steps = document.querySelectorAll('.import-workspace-steps li');
            const results = document.getElementById('parsedQuestionsWrapper');
            const loading = document.getElementById('importLoadingState');
            const source = document.getElementById('importLatexContent');
            const queue = document.getElementById('documentQueuePanel');
            const queueStep = queue?.dataset.importStep;
            let current = 0;
            if (queueStep === 'parsing') current = 2;
            else if (results && !results.classList.contains('hidden')) current = 3;
            else if (loading && !loading.classList.contains('hidden')) current = 2;
            else if (window.currentPdfFile || window.currentDocxFile || (!source?.disabled && source?.value.trim())) current = 1;
            else if (queue?.open && queueStep === 'configure') current = 1;
            else if (queue?.open && queueStep === 'review') current = 3;
            steps.forEach((step, index) => {
                if (index === current) step.setAttribute('aria-current', 'step');
                else step.removeAttribute('aria-current');
            });
        }

        document.addEventListener('DOMContentLoaded', () => {
            const workspace = document.getElementById('importWorkspaceSection');
            if (workspace && typeof MutationObserver !== 'undefined') {
                new MutationObserver(refreshDocumentResultRetention)
                    .observe(workspace, { attributes: true, attributeFilter: ['class', 'hidden'] });
                // Both the import and document-session scripts change these views.
                const observer = new MutationObserver(syncImportStep);
                for (const id of ['parsedQuestionsWrapper', 'importLoadingState']) {
                    const view = document.getElementById(id);
                    if (view) observer.observe(view, { attributes: true, attributeFilter: ['class'] });
                }
                const queue = document.getElementById('documentQueuePanel');
                if (queue) observer.observe(queue, { attributes: true, attributeFilter: ['open', 'data-import-step'] });
            }
            workspace?.addEventListener('input', event => {
                if (event.target.id === 'importLatexContent') syncImportStep();
            });
            syncImportStep();
            const details = document.getElementById('importSourceDetails');
            if (details) details.addEventListener('toggle', () => {
                const images = document.getElementById('texImagesSection');
                if (images && !window.currentPdfFile && !window.currentDocxFile) images.hidden = !details.open;
            });
        });

        // PDF & Crop Global States
        window.currentPdfFile = null;
        window.pdfPageImages = [];
        window.pdfPageNumbers = [];
        window.currentPdfTaskId = null;
        window.activeCropQuestionIndex = null;
        window.tempCroppedPathsThisSession = [];
        window.pdfCropSessionSerial = 0;
        window.activePdfCropSession = null;

        // Crop Selection variables
        let isDrawing = false;
        let startX = 0;
        let startY = 0;
        let rectLeft = 0;
        let rectTop = 0;
        let rectWidth = 0;
        let rectHeight = 0;
        let activePageIndex = 0;
        let baseWidth = 0;
        let baseHeight = 0;
        let zoomFactor = 1.0;

        function selectedPdfStrategy() {
            const selected = document.querySelector('input[name="pdfStrategy"]:checked');
            return selected ? selected.value : 'layout_aware';
        }

        function selectedPdfSourceVerification() {
            return selectedPdfStrategy() === 'layout_aware' && document.getElementById('pdfVerifySuspicions')?.checked !== false;
        }

        function selectedDocxSourceVerification() {
            return document.getElementById('docxVerifySuspicions')?.checked !== false;
        }

        function updatePdfVerificationOption() {
            const checkbox = document.getElementById('pdfVerifySuspicions');
            const note = document.getElementById('pdfVerifySuspicionsNote');
            const enabled = selectedPdfStrategy() === 'layout_aware';
            if (checkbox) checkbox.disabled = !enabled;
            document.getElementById('pdfVisualOptions')?.classList.toggle('hidden', !enabled);
            const figureChoice = document.getElementById('pdfMineruFigures');
            if (figureChoice) figureChoice.disabled = !enabled || document.getElementById('pdfOcrEngine')?.value === 'mineru';
            if (note) note.textContent = enabled
                ? 'AI 精读可疑公式，检查配图并按需重裁，尝试补全分类。仅采用复核通过的修正，可能增加模型用量。'
                : '仅智能图文提取模式可用；当前模式不额外调用模型核验疑点。';
        }

        function updatePdfParseModelOption() {
            const provider = document.getElementById('pdfParseProvider')?.value;
            document.getElementById('pdfParseModelOption')?.classList.toggle('hidden', !provider);
        }

        function originalPdfPageNumber(pageIndex) {
            const number = Number(window.pdfPageNumbers?.[pageIndex]);
            return Number.isInteger(number) && number > 0 ? number : pageIndex + 1;
        }

        window.zoomPdfCropIn = function() {
            zoomFactor = Math.min(3.0, zoomFactor + 0.2);
            applyZoom();
        };

        window.zoomPdfCropOut = function() {
            zoomFactor = Math.max(0.5, zoomFactor - 0.2);
            applyZoom();
        };

        window.resetPdfCropZoom = function() {
            zoomFactor = 1.0;
            applyZoom();
        };

        function applyZoom() {
            const img = document.getElementById('pdfCropActiveImage');
            const container = document.getElementById('pdfCropImageContainer');
            const zoomText = document.getElementById('pdfZoomFactorText');
            if (!img || !container || baseWidth === 0) return;
            
            const w = baseWidth * zoomFactor;
            const h = baseHeight * zoomFactor;
            
            img.style.width = `${w}px`;
            img.style.height = `${h}px`;
            img.style.maxWidth = 'none';
            img.style.maxHeight = 'none';
            
            container.style.width = `${w}px`;
            container.style.height = `${h}px`;
            
            if (zoomText) {
                zoomText.textContent = `${Math.round(zoomFactor * 100)}%`;
            }
            
            clearPdfCropSelection();
        }

        function openPdfCropModalForQuestion(questionIndex, options = {}) {
            const question = parsedQuestionsData[questionIndex];
            const card = document.getElementById(`parsed-card-${questionIndex}`);
            if (!question || !card || card.__sourceQuestion !== question) return;
            const requestedPage = pdfFigureReviewPageIndex(options.pageNumber);
            const initialPageIndex = requestedPage >= 0 ? requestedPage : 0;
            const contentInput = card.querySelector('.card-content-textarea');
            const answerInput = card.querySelector('.card-answer-textarea');
            const snapshots = {content: String(contentInput?.value || ''), answer_markdown: String(answerInput?.value || '')};
            const replacement = options.replacement || null;
            if (replacement && !pdfCropReplacementIsValid(question, snapshots, replacement)) {
                showToast('插图位置已变化，请在最新预览中重新点击需要替换的图片。', 'info');
                return;
            }
            const lastTarget = window.pdfCropLastTargets?.get(question);
            const explicitField = ['content', 'answer_markdown'].includes(options.targetField) ? options.targetField : '';
            const targetField = replacement?.field || explicitField
                || (lastTarget && lastTarget.value === snapshots[lastTarget.field] ? lastTarget.field : 'content');
            window.activePdfCropSession = {
                serial: window.pdfCropSessionSerial = (window.pdfCropSessionSerial || 0) + 1,
                taskId: window.currentPdfTaskId,
                projectId: window.MathBankDocumentImportSession?.getProjectId?.() || null,
                generation: parsedQuestionsGeneration,
                question,
                card,
                cardId: String(question.project_card_id || ''),
                snapshots,
                modelSnapshot: JSON.stringify([question.content, question.answer_markdown]),
                imagePathsSnapshot: JSON.stringify(question.image_paths || []),
                replacement: replacement ? {...replacement} : null,
                targetField,
                slotLabel: typeof options.slotLabel === 'string' ? options.slotLabel : '',
                selections: {},
                submitting: false,
                questionIndex,
                slotId: typeof options.slotId === 'string' ? options.slotId : '',
                closed: false
            };
            if (replacement) {
                window.activePdfCropSession.selections[targetField] = {start: replacement.start || 0, end: replacement.end || 0};
            } else if (!options.slotId && lastTarget && lastTarget.field === targetField && lastTarget.value === snapshots[targetField]) {
                window.activePdfCropSession.selections[targetField] = {start: lastTarget.start, end: lastTarget.end};
            }
            configurePdfCropTarget(window.activePdfCropSession);
            window.activeCropQuestionIndex = questionIndex;
            activePageIndex = initialPageIndex;
            zoomFactor = 1.0;
            baseWidth = 0;
            baseHeight = 0;
            window.lastCropLoadedSrc = '';
            
            // Render sidebar page thumbnails
            renderPdfPagesThumbnails();
            
            // Setup drawing listeners FIRST to avoid load race conditions
            setupPdfCropDrawListeners();
            
            // Load the first page (triggers src change and onload cleanly)
            loadPdfCropPage(initialPageIndex);
            
            // Show modal
            const modal = document.getElementById('pdfCropModal');
            modal.classList.remove('hidden');
            window.MathBankModal.open(modal, { onEscape: closePdfCropModal });
            const openingSession = window.activePdfCropSession;
            setTimeout(() => {
                if (window.activePdfCropSession !== openingSession || openingSession.closed) return;
                modal.classList.remove('opacity-0');
                modal.querySelector('div').classList.remove('scale-95');
                modal.querySelector('div').classList.add('scale-100');
            }, 50);
        }

        function closePdfCropModal() {
            if (window.activePdfCropSession) window.activePdfCropSession.closed = true;
            const closingSession = window.activePdfCropSession;
            const modal = document.getElementById('pdfCropModal');
            window.MathBankModal.close(modal);
            modal.classList.add('opacity-0');
            modal.querySelector('div').classList.remove('scale-100');
            modal.querySelector('div').classList.add('scale-95');
            setTimeout(() => {
                if (window.activePdfCropSession !== closingSession || !closingSession?.closed) return;
                modal.classList.add('hidden');
                clearPdfCropSelection();
            }, 300);
        }

        function renderPdfPagesThumbnails() {
            const container = document.getElementById('pdfPagesThumbnailsContainer');
            container.innerHTML = '';
            
            window.pdfPageImages.forEach((url, i) => {
                const safeUrl = window.MathBankSafe.safeImageUrl(url);
                if (!safeUrl) return;
                const thumb = document.createElement('div');
                thumb.className = `cursor-pointer border-2 rounded-lg overflow-hidden transition-all duration-200 aspect-[3/4] relative group hover:border-brand-500 bg-white ${i === activePageIndex ? 'border-brand-500 shadow-md ring-2 ring-brand-500/20' : 'border-slate-200'}`;
                thumb.innerHTML = `
                    <img src="${window.MathBankSafe.escapeAttribute(safeUrl)}" class="w-full h-full object-cover" loading="lazy" decoding="async">
                    <div class="absolute bottom-1 right-1 bg-black/60 text-white text-[8px] px-1 rounded font-bold">P${originalPdfPageNumber(i)}</div>
                `;
                thumb.onclick = () => {
                    loadPdfCropPage(i);
                };
                container.appendChild(thumb);
            });
        }

        function loadPdfCropPage(pageIdx) {
            if (window.activePdfCropSession?.submitting) return;
            activePageIndex = pageIdx;
            
            // Update active thumbnail border class
            const thumbnails = document.getElementById('pdfPagesThumbnailsContainer').children;
            for (let i = 0; i < thumbnails.length; i++) {
                if (i === pageIdx) {
                    thumbnails[i].className = 'cursor-pointer border-2 rounded-lg overflow-hidden transition-all duration-200 aspect-[3/4] relative group hover:border-brand-500 bg-white border-brand-500 shadow-md ring-2 ring-brand-500/20';
                } else {
                    thumbnails[i].className = 'cursor-pointer border-2 rounded-lg overflow-hidden transition-all duration-200 aspect-[3/4] relative group hover:border-brand-500 bg-white border-slate-200';
                }
            }
            
            document.getElementById('pdfCropPageIndicator').textContent = `原卷第 ${originalPdfPageNumber(pageIdx)} 页（所选 ${pageIdx + 1} / ${window.pdfPageImages.length} 页）`;
            
            const img = document.getElementById('pdfCropActiveImage');
            const safePageUrl = window.MathBankSafe.safeImageUrl(window.pdfPageImages[pageIdx]);
            img.src = safePageUrl || '';
            
            clearPdfCropSelection();
        }

        function setupPdfCropDrawListeners() {
            const wrapper = document.getElementById('pdfCropCanvasWrapper');
            if (!wrapper) return;
            
            // Recreate wrapper to drop old listeners clean
            const newWrapper = wrapper.cloneNode(true);
            wrapper.parentNode.replaceChild(newWrapper, wrapper);
            
            const activeWrapper = document.getElementById('pdfCropCanvasWrapper');
            const activeContainer = document.getElementById('pdfCropImageContainer');
            const activeOverlay = document.getElementById('pdfCropOverlayRect');
            const activeImg = document.getElementById('pdfCropActiveImage');
            
            // Bind trackpad pinch zoom
            activeWrapper.addEventListener('wheel', (e) => {
                if (e.ctrlKey || e.metaKey) {
                    e.preventDefault();
                    const zoomSpeed = 0.03;
                    if (e.deltaY < 0) {
                        zoomFactor = Math.min(3.0, zoomFactor + zoomSpeed);
                    } else {
                        zoomFactor = Math.max(0.5, zoomFactor - zoomSpeed);
                    }
                    applyZoom();
                }
            }, { passive: false });
            
            // Bind image onload
            activeImg.onload = function() {
                if (baseWidth === 0 || activeImg.src !== window.lastCropLoadedSrc) {
                    // Reset style to read original viewport-fitted size
                    activeImg.style.width = '';
                    activeImg.style.height = '';
                    activeImg.style.maxWidth = '';
                    activeImg.style.maxHeight = '';
                    
                    baseWidth = activeImg.clientWidth || 600;
                    baseHeight = activeImg.clientHeight || 800;
                    window.lastCropLoadedSrc = activeImg.src;
                }
                applyZoom();
            };
            
            // Bind drawing select listeners
            activeContainer.addEventListener('mousedown', (e) => {
                if (e.button !== 0) return; // Only left click
                isDrawing = true;
                
                const rect = activeContainer.getBoundingClientRect();
                startX = e.clientX - rect.left;
                startY = e.clientY - rect.top;
                
                rectLeft = startX;
                rectTop = startY;
                rectWidth = 0;
                rectHeight = 0;
                
                activeOverlay.style.left = `${rectLeft}px`;
                activeOverlay.style.top = `${rectTop}px`;
                activeOverlay.style.width = '0px';
                activeOverlay.style.height = '0px';
                activeOverlay.classList.remove('hidden');
                
                e.preventDefault();
            });
            
            window.addEventListener('mousemove', (e) => {
                if (!isDrawing) return;
                
                const rect = activeContainer.getBoundingClientRect();
                let currentX = e.clientX - rect.left;
                let currentY = e.clientY - rect.top;
                
                currentX = Math.max(0, Math.min(currentX, rect.width));
                currentY = Math.max(0, Math.min(currentY, rect.height));
                
                rectLeft = Math.min(startX, currentX);
                rectTop = Math.min(startY, currentY);
                rectWidth = Math.abs(startX - currentX);
                rectHeight = Math.abs(startY - currentY);
                
                activeOverlay.style.left = `${rectLeft}px`;
                activeOverlay.style.top = `${rectTop}px`;
                activeOverlay.style.width = `${rectWidth}px`;
                activeOverlay.style.height = `${rectHeight}px`;
            });
            
            window.addEventListener('mouseup', () => {
                if (!isDrawing) return;
                isDrawing = false;
                
                if (rectWidth > 15 && rectHeight > 15) {
                    document.getElementById('pdfCropConfirmBtn').disabled = false;
                    document.getElementById('pdfCropClearBtn').disabled = false;
                } else {
                    clearPdfCropSelection();
                }
            });
        }

        function clearPdfCropSelection() {
            const overlay = document.getElementById('pdfCropOverlayRect');
            if (overlay) {
                overlay.classList.add('hidden');
                overlay.style.width = '0px';
                overlay.style.height = '0px';
            }
            rectWidth = 0;
            rectHeight = 0;
            
            const confirmBtn = document.getElementById('pdfCropConfirmBtn');
            if (confirmBtn) confirmBtn.disabled = true;
            
            const clearBtn = document.getElementById('pdfCropClearBtn');
            if (clearBtn) clearBtn.disabled = true;
        }

        function submitPdfCropCoordinates() {
            const img = document.getElementById('pdfCropActiveImage');
            const container = document.getElementById('pdfCropImageContainer');
            
            // Adjust coords relative to base (un-zoomed) dimensions
            const containerRect = container.getBoundingClientRect();
            
            const xmin = (rectLeft / containerRect.width) * 100.0;
            const ymin = (rectTop / containerRect.height) * 100.0;
            const xmax = ((rectLeft + rectWidth) / containerRect.width) * 100.0;
            const ymax = ((rectTop + rectHeight) / containerRect.height) * 100.0;
            
            const confirmBtn = document.getElementById('pdfCropConfirmBtn');
            const cropSession = window.activePdfCropSession || {
                taskId: window.currentPdfTaskId,
                projectId: window.MathBankDocumentImportSession?.getProjectId?.() || null,
                generation: parsedQuestionsGeneration,
                questionIndex: window.activeCropQuestionIndex,
                question: parsedQuestionsData[window.activeCropQuestionIndex],
                targetField: 'content',
                closed: false
            };
            if (cropSession.submitting) return;
            if (cropSession.snapshots && !pdfCropTargetIsCurrent(cropSession)) {
                showToast('题卡内容已变化，请关闭截图窗口后重新选择插入位置。', 'info');
                return;
            }
            const targetField = cropSession.targetField;
            const targetSelection = pdfCropTargetSelection(cropSession);
            const cropPageIndex = originalPdfPageNumber(activePageIndex) - 1;
            const cropPageUrl = window.pdfPageImages?.[activePageIndex];
            const cropIsCurrent = () => !cropSession.closed
                && (!window.activePdfCropSession || window.activePdfCropSession === cropSession)
                && cropSession.taskId === window.currentPdfTaskId
                && (cropSession.projectId || null) === (window.MathBankDocumentImportSession?.getProjectId?.() || null)
                && cropSession.generation === parsedQuestionsGeneration
                && parsedQuestionsData[cropSession.questionIndex] === cropSession.question
                && originalPdfPageNumber(activePageIndex) - 1 === cropPageIndex
                && window.pdfPageImages?.[activePageIndex] === cropPageUrl
                && (!cropSession.snapshots || pdfCropTargetIsCurrent(cropSession));
            cropSession.submitting = true;
            const fieldControl = document.getElementById('pdfCropTargetField');
            const positionControl = document.getElementById('pdfCropTargetText');
            if (fieldControl) fieldControl.disabled = true;
            if (positionControl) positionControl.disabled = true;
            confirmBtn.disabled = true;
            confirmBtn.innerHTML = '<i class="fa-solid fa-spinner animate-spin"></i><span>正在裁剪...</span>';
            
            fetch('/api/ai/manual-crop-pdf', {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json',
                    'X-Local-Token': localStorage.getItem('local_token') || ''
                },
                body: JSON.stringify({
                    task_id: cropSession.taskId,
                    ...(cropSession.projectId ? {project_id: cropSession.projectId} : {}),
                    page_index: cropPageIndex,
                    ymin: ymin,
                    xmin: xmin,
                    ymax: ymax,
                    xmax: xmax
                })
            })
            .then(r => {
                if (!r.ok) throw new Error("裁剪失败");
                return r.json();
            })
            .then(data => {
                if (data.status === 'success') {
                    const croppedUrl = window.MathBankSafe.safeImageUrl(data.image_path);
                    if (!croppedUrl) throw new Error('裁剪接口返回了无效的图片路径');
                    // A discarded response still owns a temporary asset that is
                    // cleaned by the existing project/session lifecycle.
                    if (!Array.isArray(window.tempCroppedPathsThisSession)) window.tempCroppedPathsThisSession = [];
                    if (!window.tempCroppedPathsThisSession.includes(croppedUrl)) window.tempCroppedPathsThisSession.push(croppedUrl);
                    if (!cropIsCurrent()) {
                        if (window.activePdfCropSession === cropSession && !cropSession.closed) {
                            showToast('截图期间题卡已变化，已保留当前编辑；请重新选择插入位置。', 'info');
                        }
                        return;
                    }
                    
                    const qIdx = cropSession.questionIndex;
                    if (qIdx !== null && parsedQuestionsData[qIdx]) {
                        const q = parsedQuestionsData[qIdx];
                        if (!q.image_paths) q.image_paths = [];
                        const card = document.getElementById(`parsed-card-${qIdx}`);
                        const textarea = card?.querySelector(targetField === 'answer_markdown'
                            ? '.card-answer-textarea' : '.card-content-textarea');
                        if (!textarea) throw new Error('目标编辑框已关闭，请重新打开题卡后截图');
                        const previous = textarea.value;
                        const replacement = cropSession.replacement;
                        const result = replacement
                            ? {text: replacement.attachment ? previous : previous.slice(0, replacement.start)
                                + croppedUrl + previous.slice(replacement.end), replacedPath: replacement.path}
                            : pdfCropInsertImage(previous, croppedUrl, targetSelection);
                        textarea.value = result.text;
                        q[targetField] = result.text;
                        if (replacement?.attachment) {
                            q.image_paths = q.image_paths.map(path => path === replacement.path ? croppedUrl : path);
                        }
                        if (!q.image_paths.includes(croppedUrl)) q.image_paths.push(croppedUrl);
                        const oldLayoutKey = result.replacedPath && window.ImageLayoutTools?.key(result.replacedPath);
                        const newLayoutKey = window.ImageLayoutTools?.key(croppedUrl);
                        if (oldLayoutKey && newLayoutKey && q.image_layouts?.[oldLayoutKey]) {
                            q.image_layouts = {...q.image_layouts, [newLayoutKey]: {...q.image_layouts[oldLayoutKey]}};
                        }
                        if (result.replacedPath && result.replacedPath !== croppedUrl) {
                            // A manually chosen raster supersedes this field's
                            // drawing only after its last visible use is gone.
                            // Other occurrences and the original import source
                            // retain their drawing evidence.
                            const assetField = targetField === 'content' ? 'content_tikz_assets' : 'answer_tikz_assets';
                            if (replacement && Array.isArray(q[assetField])
                                    && !window.MathBankImageAssets.collect(result.text).includes(result.replacedPath)) {
                                const retainedAssets = q[assetField].filter(asset => asset.image_path !== result.replacedPath);
                                if (retainedAssets.length !== q[assetField].length) {
                                    q[assetField] = retainedAssets;
                                    if (targetField === 'content') {
                                        q.tikz_code = retainedAssets[0]?.tikz_code || '';
                                        q.tikz_reference_image_path = retainedAssets[0]?.reference_image_path || '';
                                    }
                                }
                            }
                            const remaining = [card.querySelector('.card-content-textarea').value,
                                card.querySelector('.card-answer-textarea').value, q.review].join('\n');
                            // Private references are registered separately by
                            // prepare_question_assets; they must not become a
                            // visible, unanchored attachment after replacement.
                            const stillVisible = window.MathBankImageAssets
                                ? window.MathBankImageAssets.collect(remaining).includes(result.replacedPath)
                                : remaining.includes(result.replacedPath);
                            if (!stillVisible) {
                                q.image_paths = q.image_paths.filter(path => path !== result.replacedPath);
                                if (oldLayoutKey && q.image_layouts) delete q.image_layouts[oldLayoutKey];
                            } else if (!q.image_paths.includes(result.replacedPath)) q.image_paths.push(result.replacedPath);
                        }
                        if (cropSession.slotId || replacement) {
                            const receipts = Array.isArray(q.document_import_manual_crops) ? q.document_import_manual_crops : [];
                            q.document_import_manual_crops = receipts.filter(receipt => !(cropSession.slotId && receipt?.slot_id === cropSession.slotId
                                && receipt?.page_number === cropPageIndex + 1)).concat({slot_id: cropSession.slotId,
                                page_number: cropPageIndex + 1, target_field: targetField, image_path: croppedUrl,
                                project_card_id: String(q.project_card_id || ''), original_page_image: cropPageUrl || '',
                                project_id: cropSession.projectId, task_id: cropSession.taskId,
                                session_serial: cropSession.serial, original_selection: [targetSelection.start, targetSelection.end],
                                ...(replacement ? {replaced_image_path: replacement.path} : {}),
                                method: 'manual', ai_verified: false});
                        }
                        q.document_import_source_edited = true;
                        textarea.dispatchEvent(new Event('input', {bubbles: true}));
                        renderParsedCardPreview(card, card.querySelector('.card-content-textarea').value,
                            card.querySelector('.card-answer-textarea').value);
                        const badgesContainer = document.getElementById(`card-images-badges-${qIdx}`);
                        if (badgesContainer) {
                            badgesContainer.innerHTML = '';
                            q.image_paths.forEach(path => appendSafeImageBadge(badgesContainer, path));
                        }
                    }
                    showToast(cropSession.replacement ? '已用新截图替换此图，其他图片保持原位。'
                        : `截图已插入${targetField === 'answer_markdown' ? '答案与解析' : '题干'}的选定位置。`);
                    closePdfCropModal();
                    window.MathBankDocumentImportSession?.saveSoon();
                } else {
                    throw new Error(data.message || "裁剪错误");
                }
            })
            .catch(err => {
                if (!cropIsCurrent()) return;
                console.error(err);
                showToast(`手动截图报错: ${err.message}`, 'error');
            })
            .finally(() => {
                if (!cropIsCurrent() && window.activePdfCropSession !== cropSession) return;
                cropSession.submitting = false;
                if (fieldControl) fieldControl.disabled = !!cropSession.replacement;
                if (positionControl) positionControl.disabled = !!cropSession.replacement;
                if (!cropSession.closed) confirmBtn.disabled = !(rectWidth > 15 && rectHeight > 15);
                confirmBtn.innerHTML = '<i class="fa-solid fa-crop-simple mr-1.5"></i><span>'
                    + (cropSession.replacement ? '确认替换此图' : '确认截取配图') + '</span>';
            });
        }

        function pdfCropTargetIsCurrent(session) {
            const question = parsedQuestionsData[session.questionIndex];
            const card = document.getElementById(`parsed-card-${session.questionIndex}`);
            return question === session.question && card === session.card && card?.__sourceQuestion === question
                && String(question.project_card_id || '') === session.cardId
                && card.querySelector('.card-content-textarea')?.value === session.snapshots.content
                && card.querySelector('.card-answer-textarea')?.value === session.snapshots.answer_markdown
                && JSON.stringify([question.content, question.answer_markdown]) === session.modelSnapshot
                && JSON.stringify(question.image_paths || []) === session.imagePathsSnapshot;
        }

        function pdfCropTargetSelection(session) {
            if (session.replacement) return {start: session.replacement.start || 0, end: session.replacement.end || 0};
            const value = session.snapshots?.[session.targetField] || '';
            const control = document.getElementById('pdfCropTargetText');
            const chosen = control && control.dataset.targetField === session.targetField
                ? {start: control.selectionStart, end: control.selectionEnd} : session.selections?.[session.targetField];
            const clamp = number => Number.isSafeInteger(number) ? Math.max(0, Math.min(number, value.length)) : value.length;
            return {start: clamp(chosen?.start), end: clamp(chosen?.end)};
        }

        function pdfCropInsertImage(value, imagePath, selection) {
            const start = Math.max(0, Math.min(selection.start, value.length));
            const end = Math.max(start, Math.min(selection.end, value.length));
            const selected = value.slice(start, end);
            const oldImage = /^!\[[^\]\n]*\]\(\s*(\/static\/(?:uploads|test_uploads)\/[^\s)]+)\s*\)$/.exec(selected);
            const replacement = /^\[插图待补(?:\s*[:：]\s*[^\]\n]{0,80})?\]$/.test(selected) || oldImage;
            const stop = replacement ? end : start;
            const markdown = `![插图](${imagePath})`;
            const before = value.slice(0, start), after = value.slice(stop);
            const insert = replacement ? markdown : (before && !before.endsWith('\n') ? '\n\n' : '')
                + markdown + (after && !after.startsWith('\n') ? '\n\n' : '');
            return {text: before + insert + after, replacedPath: oldImage?.[1] || ''};
        }

        function configurePdfCropTarget(session, nextField) {
            if (session.submitting) return;
            if (session.replacement && nextField) return;
            const control = document.getElementById('pdfCropTargetText');
            const select = document.getElementById('pdfCropTargetField');
            if (nextField && ['content', 'answer_markdown'].includes(nextField)) {
                session.selections[session.targetField] = pdfCropTargetSelection(session);
                session.targetField = nextField;
            }
            const value = session.snapshots[session.targetField];
            if (!session.selections[session.targetField]) {
                let anchor = '';
                const receipts = Array.isArray(session.question.document_import_manual_crops)
                    ? session.question.document_import_manual_crops : [];
                const receipt = receipts.find(item => item?.slot_id === session.slotId && item?.target_field === session.targetField
                    && item?.project_card_id === session.cardId);
                if (receipt && window.MathBankSafe.safeImageUrl(receipt.image_path)) {
                    const images = [...value.matchAll(/!\[[^\]\n]*\]\(\s*(\/static\/(?:uploads|test_uploads)\/[^\s)]+)\s*\)/g)]
                        .filter(match => match[1] === receipt.image_path);
                    if (images.length === 1) anchor = images[0][0];
                }
                if (!anchor && session.slotLabel && /^\[插图待补(?:\s*[:：]\s*[^\]\n]{0,80})?\]$/.test(session.slotLabel)) {
                    anchor = session.slotLabel;
                }
                if (!anchor && !session.slotId) {
                    const markers = [...value.matchAll(/\[插图待补(?:\s*[:：]\s*[^\]\n]{0,80})?\]/g)];
                    if (markers.length === 1) anchor = markers[0][0];
                }
                const index = anchor ? value.indexOf(anchor) : -1;
                session.selections[session.targetField] = index >= 0 && value.indexOf(anchor, index + anchor.length) < 0
                    ? {start: index, end: index + anchor.length} : {start: value.length, end: value.length};
            }
            if (select) {
                select.disabled = !!session.replacement;
                select.value = session.targetField;
                select.onchange = () => configurePdfCropTarget(session, select.value);
            }
            if (control) {
                control.disabled = !!session.replacement;
                control.value = value;
                control.dataset.targetField = session.targetField;
                const selection = session.selections[session.targetField];
                control.setSelectionRange(selection.start, selection.end);
            }
            const hint = document.getElementById('pdfCropTargetHint');
            if (hint) hint.textContent = session.replacement
                ? '本次只替换点中的这一处插图。取消或裁剪失败会保留原图；确认后请检查图形及标注是否完整。'
                : '仅替换选中的待补图标记或已有图片；没有选中标记时，在光标处插入，后面的解答保持原位。';
            const preview = document.getElementById('pdfCropReplacementPreview');
            if (preview) {
                preview.hidden = !session.replacement;
                const image = preview.querySelector('img');
                if (session.replacement) image.src = session.replacement.path;
                else image.removeAttribute('src');
            }
            const instructions = document.getElementById('pdfCropTargetInstructions');
            if (instructions) instructions.textContent = session.replacement
                ? `正在替换${session.targetField === 'answer_markdown' ? '答案与解析' : '题干'}中的${session.replacement.attachment ? '附件图' : '插图'}。请在下方原 PDF 页面重新框选，也可从左侧切换原页。`
                : '在下方原文中点击需要插图的位置，再在原页上框选。选中的待补图标记会被原位替换。';
            const label = document.getElementById('pdfCropTargetLabel');
            if (label) label.textContent = session.replacement ? '替换位置（已锁定）' : '截图插入位置';
            const confirm = document.getElementById('pdfCropConfirmBtn');
            if (confirm) confirm.innerHTML = '<i class="fa-solid fa-crop-simple mr-1.5"></i><span>'
                + (session.replacement ? '确认替换此图' : '确认截取配图') + '</span>';
        }

        function pdfCropReplacementIsValid(question, snapshots, replacement) {
            if (!['content', 'answer_markdown'].includes(replacement.field)
                    || !window.MathBankSafe.safeImageUrl(replacement.path)) return false;
            if (replacement.attachment) {
                return replacement.field === 'content' && question.image_paths?.includes(replacement.path)
                    && !window.MathBankImageAssets.collect(snapshots.content).includes(replacement.path)
                    && !window.MathBankImageAssets.collect(snapshots.answer_markdown).includes(replacement.path);
            }
            return window.MathBankImageAssets.spans(snapshots[replacement.field]).some(span =>
                span.start === replacement.start && span.end === replacement.end && span.path === replacement.path);
        }

        function pdfCropReplacementPage(question, path) {
            const pages = new Set();
            (Array.isArray(question.document_import_manual_crops) ? question.document_import_manual_crops : []).forEach(receipt => {
                if (receipt?.image_path === path && Number.isInteger(receipt.page_number)) pages.add(receipt.page_number);
            });
            (Array.isArray(question.pdf_source_figures) ? question.pdf_source_figures : []).forEach(figure => {
                if (figure?.image_path === path && Number.isInteger(figure.page_index)) pages.add(figure.page_index + 1);
            });
            pdfFigureReviewItems(parsedFigureReviewReport).forEach(figure => {
                if (figure.image_path === path && Number.isInteger(figure.page_number)) pages.add(figure.page_number);
            });
            return pages.size === 1 ? [...pages][0] : null;
        }

        function configureParsedPdfImageReplacement(card, question, index, contentText, answerText) {
            if (!question || card.__sourceQuestion !== question || !window.pdfPageImages?.length) return;
            const snapshots = {content: contentText, answer_markdown: answerText};
            ['content', 'answer_markdown'].forEach(field => {
                const preview = card.querySelector(field === 'content' ? '.card-content-preview' : '.card-answer-preview');
                if (!preview) return;
                const spans = window.MathBankImageAssets.spans(snapshots[field]);
                const images = [...preview.querySelectorAll('img')];
                const paths = new Set(images.map(image => window.MathBankSafe.safeImageUrl(image.getAttribute('src'))).filter(Boolean));
                paths.forEach(path => {
                    const rendered = images.filter(image => window.MathBankSafe.safeImageUrl(image.getAttribute('src')) === path);
                    const matches = spans.filter(span => span.path === path);
                    const attachment = field === 'content' && matches.length === 0 && question.image_paths?.includes(path)
                        && !window.MathBankImageAssets.collect(answerText).includes(path);
                    // Mapping by occurrence is safe only when every authored
                    // reference has exactly one rendered counterpart.
                    if (!attachment && rendered.length !== matches.length) return;
                    rendered.forEach((image, occurrence) => {
                        const replacement = {field, path, ...(attachment ? {attachment: true} : matches[occurrence])};
                        image.dataset.pdfCropReplace = 'true';
                        image.setAttribute('role', 'button');
                        image.setAttribute('tabindex', '0');
                        image.setAttribute('aria-label', `重新截图替换${field === 'content' ? '题干' : '答案与解析'}中的此图`);
                        image.title = '点击重新截图替换此图；Cmd/Ctrl 点击查看大图';
                        image.style.cursor = 'crosshair';
                        const replace = event => {
                            if (event.ctrlKey || event.metaKey || event.altKey || event.shiftKey) return;
                            event.preventDefault();
                            event.stopPropagation();
                            if (parsedQuestionsData[index] !== question || card.__sourceQuestion !== question
                                    || card.querySelector('.card-content-textarea')?.value !== contentText
                                    || card.querySelector('.card-answer-textarea')?.value !== answerText) {
                                showToast('题卡内容已变化，请在最新预览中重新点击插图。', 'info');
                                return;
                            }
                            openPdfCropModalForQuestion(index, {targetField: field, replacement,
                                pageNumber: pdfCropReplacementPage(question, path)});
                        };
                        image.addEventListener('click', replace);
                        image.addEventListener('keydown', event => {
                            if (event.key === 'Enter' || event.key === ' ') replace(event);
                        });
                    });
                });
            });
        }

        function performOrphanedTempCropsCleanup() {
            const tempPaths = [];
            parsedQuestionsData.forEach(q => {
                if (!q.saved && q.image_paths) {
                    q.image_paths.forEach(p => {
                        if (p.includes('/tmp/')) {
                            tempPaths.push(p);
                        }
                    });
                }
            });
            
            if (window.tempCroppedPathsThisSession && window.tempCroppedPathsThisSession.length > 0) {
                window.tempCroppedPathsThisSession.forEach(p => {
                    if (!tempPaths.includes(p)) {
                        tempPaths.push(p);
                    }
                });
            }
            
            if (tempPaths.length === 0) return;
            
            fetch('/api/ai/clear-temp-crops', {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json',
                    'X-Local-Token': localStorage.getItem('local_token') || ''
                },
                body: JSON.stringify({ paths: tempPaths })
            })
            .then(r => r.json())
            .then(res => {
                console.log("[Storage Cleanup] Server cleaned temporary crops:", res);
                window.tempCroppedPathsThisSession = [];
            })
            .catch(err => {
                console.error("[Storage Cleanup] Error:", err);
            });
        }


        function setupImportFileHandlers() {
            const texDrop = document.getElementById('texDropzone');
            const texInput = document.getElementById('texFileInput');
            const texFileName = document.getElementById('texFileName');
            const texFileIcon = document.getElementById('texFileIcon');
            const latexTextarea = document.getElementById('importLatexContent');

            const imagesDrop = document.getElementById('imagesDropzone');
            const imagesInput = document.getElementById('imagesFileInput');
            const imagesCountName = document.getElementById('imagesCountName');
            const imagesFileIcon = document.getElementById('imagesFileIcon');
            const imagesListContainer = document.getElementById('importImagesList');

            // LaTeX / Markdown / PDF / Word file drag & select
            if (!texDrop || !texInput || !texFileName || !texFileIcon || !latexTextarea) {
                console.error('[Import] 试卷文件上传控件不完整，无法初始化文件选择。');
                return;
            }
            texDrop.addEventListener('click', () => texInput.click());
            function addBatch(files) {
                if (!files?.length || (files.length === 1 && !/\.zip$/i.test(files[0].name))) return false;
                window.MathBankDocumentQueue.add(files);
                return true;
            }
            texInput.addEventListener('change', (event) => {
                if (addBatch(event.target.files)) event.target.value = '';
                else handleTexFileSelect(event.target.files[0]);
            });

            ['dragenter', 'dragover'].forEach(eventName => {
                texDrop.addEventListener(eventName, (e) => {
                    e.preventDefault();
                    texDrop.classList.add('border-brand-500', 'bg-brand-50/20');
                }, false);
            });

            ['dragleave', 'drop'].forEach(eventName => {
                texDrop.addEventListener(eventName, (e) => {
                    e.preventDefault();
                    texDrop.classList.remove('border-brand-500', 'bg-brand-50/20');
                }, false);
            });

            texDrop.addEventListener('drop', (e) => {
                if (addBatch(e.dataTransfer.files)) return;
                const file = e.dataTransfer.files[0];
                const lowerFileName = file ? file.name.toLowerCase() : '';
                if (file && (lowerFileName.endsWith('.tex') || lowerFileName.endsWith('.md') || lowerFileName.endsWith('.pdf') || lowerFileName.endsWith('.docx'))) {
                    handleTexFileSelect(file);
                } else {
                    showToast('请拖入有效的 .tex、.md、.pdf 或 .docx (Word) 格式试卷文件！', 'warning');
                }
            });

            function readFileAsArrayBuffer(file) {
                if (file && typeof file.arrayBuffer === 'function') {
                    return file.arrayBuffer();
                }
                return new Promise((resolve, reject) => {
                    const reader = new FileReader();
                    reader.onload = () => resolve(reader.result);
                    reader.onerror = () => reject(reader.error || new Error('无法读取本地文件'));
                    reader.readAsArrayBuffer(file);
                });
            }

            async function decodeTexFileLocally(file) {
                const buffer = await readFileAsArrayBuffer(file);
                const bytes = new Uint8Array(buffer || new ArrayBuffer(0));
                const label = file.name.toLowerCase().endsWith('.md') ? 'Markdown' : 'TeX';
                if (!bytes.length) throw new Error(`${label} 文件为空`);
                const sourceLimit = window.MathBankLimits?.text_source_bytes || 5 * 1024 * 1024;
                if (bytes.length > sourceLimit) throw new Error(`${label} 文件超过 ${sourceLimit / (1024 * 1024)}MB 上限`);

                const attempts = [];
                if ((bytes[0] === 0xFF && bytes[1] === 0xFE) || (bytes[0] === 0xFE && bytes[1] === 0xFF)) {
                    attempts.push('utf-16');
                } else if (bytes.length >= 8) {
                    let evenNuls = 0;
                    let oddNuls = 0;
                    const sampleLength = Math.min(bytes.length, 200);
                    for (let i = 0; i < sampleLength; i++) {
                        if (bytes[i] === 0) {
                            if (i % 2 === 0) evenNuls++;
                            else oddNuls++;
                        }
                    }
                    if (oddNuls > Math.max(2, evenNuls * 3)) attempts.push('utf-16le');
                    if (evenNuls > Math.max(2, oddNuls * 3)) attempts.push('utf-16be');
                }
                attempts.push('utf-8', 'gb18030');

                for (const encoding of attempts) {
                    try {
                        const decoded = new TextDecoder(encoding, {fatal: true}).decode(bytes);
                        return decoded
                            .replace(/^\uFEFF/, '')
                            .replace(/\u0000/g, '')
                            .replace(/\r\n?/g, '\n');
                    } catch (_error) {
                        // Continue through the explicit safe encoding fallbacks.
                    }
                }
                throw new Error(`无法识别文件编码，请将 ${label} 另存为 UTF-8 后重试`);
            }

            function applyLocallyReadTex(file, source, diagnostics = null, serverTitle = '') {
                latexTextarea.value = source || '';
                latexTextarea.disabled = false;
                window.currentTexDiagnostics = diagnostics;
                const titleInput = document.getElementById('importPaperTitle');
                const autoTitle = serverTitle || extractTitleFromImportSource(source || '', window.currentImportSourceFormat);
                if (autoTitle) {
                    titleInput.value = autoTitle;
                } else if (!titleInput.value.trim()) {
                    titleInput.value = file.name.replace(/\.[^/.]+$/, '');
                }
                syncImportStep();
                return autoTitle;
            }

            function handleTexFileSelect(file) {
                if (!file) return;
                const lowerFileName = file.name.toLowerCase();
                if (!lowerFileName.endsWith('.tex') && !lowerFileName.endsWith('.md') && !lowerFileName.endsWith('.pdf') && !lowerFileName.endsWith('.docx')) {
                    showToast('仅支持 .tex、.md、.pdf 或 .docx 试卷文件。', 'warning');
                    texInput.value = '';
                    return;
                }
                const sourceFormat = lowerFileName.endsWith('.md') ? 'markdown' : 'tex';
                const sourceLabel = sourceFormat === 'markdown' ? 'Markdown' : 'TeX';
                invalidateImportTextRead();
                setImportTextSourceFormat(sourceFormat);
                window.currentTexDiagnostics = null;
                updateImportSourceView(lowerFileName.endsWith('.pdf') ? 'pdf' : lowerFileName.endsWith('.docx') ? 'docx' : sourceFormat);
                const texImagesSection = document.getElementById('texImagesSection');
                
                if (lowerFileName.endsWith('.docx')) {
                    window.currentDocxFile = file;
                    window.currentPdfFile = null;
                    texFileName.textContent = file.name;
                    texFileName.className = "text-xs text-brand-600 font-bold";
                    texFileIcon.className = "fa-solid fa-file-word text-blue-600 text-xl mb-1.5 animate-bounce";
                    latexTextarea.value = `[Word (.docx) 试卷已成功载入: ${file.name}]\n系统将安全提取 OMML 公式与高清插图；MathType 公式无法可靠转换时会保留原预览图并标记人工核对。`;
                    latexTextarea.disabled = true;
                    
                    const titleInput = document.getElementById('importPaperTitle');
                    if (!titleInput.value) {
                        titleInput.value = file.name.replace(/\.[^/.]+$/, "");
                    }
                    
                    const pdfRangeContainer = document.getElementById('pdfPageRangeContainer');
                    if (pdfRangeContainer) pdfRangeContainer.classList.add('hidden');
                    if (texImagesSection) texImagesSection.classList.add('hidden');
                } else if (lowerFileName.endsWith('.pdf')) {
                    window.currentDocxFile = null;
                    window.currentPdfFile = file;
                    texFileName.textContent = file.name;
                    texFileName.className = "text-xs text-brand-600 font-bold";
                    texFileIcon.className = "fa-solid fa-file-pdf text-brand-500 text-xl mb-1.5 animate-bounce";
                    latexTextarea.value = `[PDF 试卷已成功载入: ${file.name}]\n总页数、高清转换与插图定位将会在点击“开始解析”后于后台异步执行。`;
                    latexTextarea.disabled = true;
                    
                    const titleInput = document.getElementById('importPaperTitle');
                    if (!titleInput.value) {
                        titleInput.value = file.name.replace(/\.[^/.]+$/, "");
                    }
                    
                    const pdfRangeContainer = document.getElementById('pdfPageRangeContainer');
                    if (pdfRangeContainer) pdfRangeContainer.classList.remove('hidden');
                    if (texImagesSection) texImagesSection.classList.add('hidden');
                } else {
                    window.currentDocxFile = null;
                    window.currentPdfFile = null;
                    window.currentTexDiagnostics = null;
                    texFileName.textContent = file.name;
                    texFileName.className = "text-xs text-brand-600 font-bold";
                    texFileIcon.className = "fa-solid fa-file-circle-check text-brand-500 text-xl mb-1.5 animate-bounce";
                    latexTextarea.disabled = true;
                    latexTextarea.value = `正在安全读取并检查 ${sourceLabel} 源文编码与结构...`;
                    
                    const pdfRangeContainer = document.getElementById('pdfPageRangeContainer');
                    if (pdfRangeContainer) pdfRangeContainer.classList.add('hidden');
                    if (texImagesSection) texImagesSection.classList.remove('hidden');
                    
                    const runBtn = document.getElementById('runParseBtn');
                    if (runBtn) {
                        runBtn.disabled = true;
                        runBtn.innerHTML = `<i class="fa-solid fa-spinner fa-spin"></i><span>正在读取 ${sourceLabel}...</span>`;
                    }
                    const readToken = `${Date.now()}-${Math.random()}`;
                    window.currentTexReadToken = readToken;
                    let localTitle = '';
                    decodeTexFileLocally(file)
                    .then(localSource => {
                        if (window.currentTexReadToken !== readToken) return null;
                        localTitle = applyLocallyReadTex(file, localSource);

                        const formData = new FormData();
                        formData.append('file', file);
                        const controller = typeof AbortController === 'function' ? new AbortController() : null;
                        const timeoutId = controller ? setTimeout(() => controller.abort(), MathBankTimeouts.UPLOAD_MS) : null;
                        const sourceEndpoint = sourceFormat === 'markdown' ? '/api/upload/markdown-source' : '/api/upload/tex-source';
                        return fetch(sourceEndpoint, {
                            method: 'POST',
                            headers: {'X-Local-Token': localStorage.getItem('local_token') || ''},
                            body: formData,
                            signal: controller ? controller.signal : undefined
                        })
                        .then(async response => {
                            const data = await response.json().catch(() => ({}));
                            if (!response.ok || data.status !== 'success') {
                                throw new Error(data.message || data.detail || `HTTP ${response.status}`);
                            }
                            return data;
                        })
                        .then(data => {
                            if (window.currentTexReadToken !== readToken) return;
                            const autoTitle = applyLocallyReadTex(
                                file,
                                data.source || localSource,
                                data.diagnostics || null,
                                data.title || ''
                            );
                            if (autoTitle && autoTitle !== localTitle) {
                                showToast(`已自动从 ${sourceLabel} 文件中读取试卷标题：${autoTitle}`);
                            }
                            const diagnostics = data.diagnostics || {};
                            if (sourceFormat === 'tex' && diagnostics.external_inputs?.length) {
                                showToast('此文件引用了子文件。请清空单份输入后，在「批量导入」选择包含主文件和子目录的文件夹或 ZIP。', 'warning');
                                return;
                            }
                            if (diagnostics.encoding_fallback) {
                                showToast(`已按 ${diagnostics.encoding} 编码安全读取该 ${sourceLabel} 文件。`, 'info');
                            }
                            if (Array.isArray(diagnostics.warnings) && diagnostics.warnings.length) {
                                showToast(`${sourceLabel} 预检发现 ${diagnostics.warnings.length} 项提示，拆分后会继续显示。`, 'warning');
                            }
                        })
                        .catch(error => {
                            if (window.currentTexReadToken !== readToken) return;
                            console.warn(`${sourceLabel} 后端预检不可用，已保留浏览器本地读取结果:`, error);
                            window.currentTexDiagnostics = {
                                local_read_fallback: true,
                                warnings: [`后端 ${sourceLabel} 预检暂不可用，已使用浏览器本地读取结果`]
                            };
                            showToast(sourceFormat === 'markdown'
                                ? 'Markdown 文件已读取；后端预检暂不可用，不影响继续编辑。'
                                : 'TeX 文件已读取；后端预检暂不可用，不影响继续编辑。', 'warning');
                        })
                        .finally(() => {
                            if (timeoutId) clearTimeout(timeoutId);
                        });
                    })
                    .catch(error => {
                        if (window.currentTexReadToken !== readToken) return;
                        latexTextarea.value = '';
                        latexTextarea.disabled = false;
                        texInput.value = '';
                        texFileName.textContent = `${sourceLabel} 文件读取失败，请重新选择`;
                        texFileName.className = 'text-xs text-red-500 font-bold';
                        showToast(`${sourceLabel} 文件读取失败：${error.message}`, 'error');
                        syncImportStep();
                    })
                    .finally(() => {
                        if (window.currentTexReadToken !== readToken) return;
                        window.currentTexReadToken = null;
                        if (runBtn) {
                            runBtn.disabled = false;
                            runBtn.innerHTML = '<i class="fa-solid fa-wand-magic-sparkles"></i><span>开始解析</span>';
                        }
                    });
                }
                syncImportStep();
            }

            // 旧版独立配图区在部分页面布局中不存在；仅在整套控件齐全时绑定，
            // 避免空元素让试卷文件选择和后续初始化一起中断。
            if (imagesDrop && imagesInput && imagesCountName && imagesFileIcon && imagesListContainer) {
                imagesDrop.addEventListener('click', () => imagesInput.click());
                imagesInput.addEventListener('change', (e) => handleImagesSelect(e.target.files));

                ['dragenter', 'dragover'].forEach(eventName => {
                    imagesDrop.addEventListener(eventName, (e) => {
                        e.preventDefault();
                        imagesDrop.classList.add('border-brand-500', 'bg-brand-50/20');
                    }, false);
                });

                ['dragleave', 'drop'].forEach(eventName => {
                    imagesDrop.addEventListener(eventName, (e) => {
                        e.preventDefault();
                        imagesDrop.classList.remove('border-brand-500', 'bg-brand-50/20');
                    }, false);
                });

                imagesDrop.addEventListener('drop', (e) => {
                    handleImagesSelect(e.dataTransfer.files);
                });
            }

            function handleImagesSelect(files) {
                if (!files || files.length === 0) return;
                const allowedExtensions = ['.png', '.jpg', '.jpeg', '.gif', '.webp'];
                let rejected = 0;
                for (let i = 0; i < files.length; i++) {
                    const f = files[i];
                    const lowerName = (f.name || '').toLowerCase();
                    const allowed = f.type.startsWith('image/') && allowedExtensions.some(ext => lowerName.endsWith(ext));
                    if (allowed && batchSelectedImages.length < 20) {
                        if (!batchSelectedImages.some(img => img.name === f.name)) {
                            batchSelectedImages.push(f);
                        }
                    } else {
                        rejected++;
                    }
                }
                renderImagesList();
                if (rejected) {
                    showToast(`有 ${rejected} 个文件不是受支持的图片，或已超过 20 张上限。`, 'warning');
                }
            }

            const sourceFormatSelector = document.getElementById('importSourceFormat');
            if (sourceFormatSelector) sourceFormatSelector.addEventListener('change', () => {
                if (window.currentTexReadToken && latexTextarea.disabled) latexTextarea.value = '';
                invalidateImportTextRead();
                latexTextarea.disabled = false;
                window.currentTexDiagnostics = null;
                setImportTextSourceFormat(sourceFormatSelector.value);
                updateImportSourceView(window.currentImportSourceFormat);
                syncImportStep();
            });

            // Manual edits must keep a delayed source precheck from overwriting them.
            latexTextarea.addEventListener('input', () => {
                invalidateImportTextRead();
                window.currentTexDiagnostics = null;
                const autoTitle = extractTitleFromImportSource(latexTextarea.value, window.currentImportSourceFormat);
                if (autoTitle) {
                    const titleInput = document.getElementById('importPaperTitle');
                    if (titleInput.value.trim() === '') {
                        titleInput.value = autoTitle;
                        showToast(`已从输入中自动读取试卷标题: ${autoTitle}`);
                    }
                }
            });
        }

        function demoteCurrentImportLog(consoleDiv) {
            consoleDiv.querySelectorAll('[data-import-log-state="current"]').forEach(logEl => {
                logEl.dataset.importLogState = 'completed';
                logEl.className = 'text-slate-400 py-0.5';
                logEl.removeAttribute('aria-current');
            });
        }

        function appendImportLog(message, type = 'info') {
            const consoleDiv = document.getElementById('importLogsConsole');
            if (!consoleDiv) return;
            const logEl = document.createElement('div');

            const isCurrentStep = type === 'current' || type === 'success';
            if (isCurrentStep || type === 'error') {
                demoteCurrentImportLog(consoleDiv);
            }

            let colorClass = 'text-slate-500';
            if (isCurrentStep) {
                colorClass = 'text-emerald-500 font-semibold';
                logEl.dataset.importLogState = 'current';
                logEl.setAttribute('aria-current', 'step');
            } else if (type === 'completed') {
                colorClass = 'text-slate-400';
                logEl.dataset.importLogState = 'completed';
            } else if (type === 'error') {
                colorClass = 'text-red-500 font-semibold';
                logEl.dataset.importLogState = 'error';
            } else if (type === 'warning') {
                colorClass = 'text-amber-500';
                logEl.dataset.importLogState = 'warning';
            }

            logEl.className = `${colorClass} py-0.5`;
            logEl.textContent = `[${new Date().toLocaleTimeString()}] ${message}`;
            consoleDiv.appendChild(logEl);
            consoleDiv.scrollTop = consoleDiv.scrollHeight;
        }

        function runAIPaperParse() {
            const titleInput = document.getElementById('importPaperTitle');
            const title = titleInput.value.trim();
            const latex = document.getElementById('importLatexContent').value.trim();
            const sourceFormat = window.currentImportSourceFormat === 'markdown' ? 'markdown' : 'tex';
            const sourceLabel = sourceFormat === 'markdown' ? 'Markdown' : 'TeX';

            if (!latex && !window.currentPdfFile && !window.currentDocxFile) {
                showToast('请粘贴或上传 LaTeX、Markdown 试卷内容，或拖入 PDF、Word 文件！', 'warning');
                return;
            }

            if (!title && !window.currentPdfFile && !window.currentDocxFile) {
                if (!confirm('试卷标题为空，导入后题目来源将显示为空。\n确定继续吗？')) {
                    titleInput.focus();
                    return;
                }
            }

            const pdfParseProvider = document.getElementById('pdfParseProvider')?.value || '';
            const pdfParseModelInput = document.getElementById('pdfParseModel');
            const pdfParseModel = (pdfParseModelInput?.value || '').trim();
            if (window.currentPdfFile && pdfParseProvider && !pdfParseModel) {
                showToast('请填写所选拆题 API 的模型名。', 'warning');
                pdfParseModelInput?.focus();
                return;
            }

            // Keep the previous project's draft before clearing its cards.
            window.MathBankDocumentImportSession?.prepareNewImport?.();
            // One generation owns task creation, polling and terminal UI. A
            // reset or a newer import makes every older callback inert.
            const importTaskGeneration = beginDocumentImportTask();
            replaceParsedQuestions([]);

            // Hide placeholder & results, show loading skeleton
            document.getElementById('importPlaceholder').classList.add('hidden');
            document.getElementById('parsedQuestionsWrapper').classList.add('hidden');
            const loadingState = document.getElementById('importLoadingState');
            loadingState.classList.remove('hidden');

            const loadingIcon = loadingState.querySelector('.fa-circle-notch, .fa-spinner, .fa-circle-exclamation');
            if (loadingIcon) {
                loadingIcon.className = 'fa-solid fa-circle-notch fa-spin text-brand-600 text-3xl inline-block';
            }
            
            // Clear logs
            const consoleDiv = document.getElementById('importLogsConsole');
            consoleDiv.innerHTML = '<div>[SYSTEM] 初始化 AI 拆解任务...</div>';
            
            const runBtn = document.getElementById('runParseBtn');
            runBtn.disabled = true;
            runBtn.innerHTML = '<i class="fa-solid fa-spinner fa-spin inline-block"></i> <span>正在全力拆解中...</span>';

            const generateAnswersCheckbox = document.getElementById('importGenerateAnswers');
            const generateAnswers = generateAnswersCheckbox ? generateAnswersCheckbox.checked : false;

            // Handle Word (.docx) branch
            if (window.currentDocxFile) {
                document.getElementById('importLoadingText').textContent = '正在上传 Word 试卷并安全提取数学公式与高清插图...';
                appendImportLog('开始上传 Word (.docx) 试卷文件...', 'current');
                document.getElementById('importProgressBarContainer').classList.remove('hidden');
                document.getElementById('importProgressBar').style.width = '0%';

                const docxFormData = new FormData();
                const creation = createDocumentImportRequest(importTaskGeneration, 'docx');
                docxFormData.append('file', window.currentDocxFile);
                docxFormData.append('client_request_id', creation.requestId);
                docxFormData.append('paper_title', title);
                docxFormData.append('generate_answers', generateAnswers ? "true" : "false");
                docxFormData.append('docx_verify_suspicions', selectedDocxSourceVerification() ? 'true' : 'false');

                fetch('/api/upload/docx-task', {
                    method: 'POST',
                    headers: {
                        'X-Local-Token': localStorage.getItem('local_token') || ''
                    },
                    body: docxFormData,
                    signal: creation.controller?.signal
                })
                .then(r => {
                    if (!r.ok) {
                        return r.json().then(errData => {
                            throw new Error(errData.detail || errData.message || `HTTP ${r.status}`);
                        });
                    }
                    return r.json();
                })
                .then(taskData => {
                    if (!isCurrentDocumentImportTask(importTaskGeneration)) {
                        if (taskData.task_id) requestDocumentTaskCancellation(taskData.task_id, creation.requestId).catch(() => {});
                        return;
                    }
                    if (taskData.status === 'success') {
                        const taskId = taskData.task_id;
                        activeDocumentCreation = null;
                        window.MathBankDocumentImportSession?.update({ taskId, phase: 'running',
                            projectId: taskData.project_id, projectRevision: taskData.project_revision, expiresAt: taskData.expires_at });
                        appendImportLog(`Word 任务已成功创建！任务 ID: ${taskId}，开始轮询分析切片进度...`, 'success');
                        pollPdfTaskStatus(taskId, importTaskGeneration);
                    } else {
                        throw new Error(taskData.message || '创建 Word 解析任务失败');
                    }
                })
                .catch(err => {
                    if (!isCurrentDocumentImportTask(importTaskGeneration)) return;
                    activeDocumentCreation = null;
                    window.MathBankDocumentImportSession?.update({ phase: 'creation_uncertain', error: String(err.message || err) });
                    console.error(err);
                    appendImportLog(`Word 任务创建失败: ${err.message}`, 'error');
                    
                    const loadingIcon = document.querySelector('#importLoadingState .fa-spinner');
                    if (loadingIcon) {
                        loadingIcon.classList.remove('fa-spinner', 'animate-spin');
                        loadingIcon.classList.add('fa-circle-exclamation', 'text-red-500');
                    }
                    document.getElementById('importLoadingText').textContent = 'Word 上传解析出错！';

                    const loadingState = document.getElementById('importLoadingState');
                    let resetBtn = document.getElementById('resetImportBtn');
                    if (!resetBtn) {
                        resetBtn = document.createElement('button');
                        resetBtn.id = 'resetImportBtn';
                        resetBtn.className = 'mt-4 px-6 py-2.5 rounded-xl bg-gradient-to-r from-slate-500 to-slate-600 hover:from-slate-600 hover:to-slate-700 text-white font-bold text-xs shadow-lg transition-all active:scale-95 flex items-center space-x-2';
                        resetBtn.innerHTML = '<i class="fa-solid fa-arrow-rotate-left"></i><span>重置并重新开始</span>';
                        resetBtn.onclick = resetImportState;
                        loadingState.appendChild(resetBtn);
                    }
                    resetBtn.classList.remove('hidden');
                    runBtn.disabled = false;
                    runBtn.innerHTML = '<i class="fa-solid fa-wand-magic-sparkles"></i> <span>开始解析</span>';
                });
                return;
            }

            // Handle PDF branch
            if (window.currentPdfFile) {
                document.getElementById('importLoadingText').textContent = '正在上传 PDF 试卷并创建处理任务...';
                appendImportLog('开始上传 PDF 试卷文件...', 'current');
                document.getElementById('importProgressBarContainer').classList.remove('hidden');
                document.getElementById('importProgressBar').style.width = '0%';

                const pdfFormData = new FormData();
                const creation = createDocumentImportRequest(importTaskGeneration, 'pdf');
                pdfFormData.append('file', window.currentPdfFile);
                pdfFormData.append('client_request_id', creation.requestId);
                pdfFormData.append('paper_title', title);
                pdfFormData.append('generate_answers', generateAnswers ? "true" : "false");
                
                const pdfPageRangeInput = document.getElementById('pdfPageRange');
                const pageRange = pdfPageRangeInput ? pdfPageRangeInput.value.trim() : '';
                if (pageRange) {
                    pdfFormData.append('page_range', pageRange);
                }

                const strategy = selectedPdfStrategy();
                pdfFormData.append('pdf_strategy', strategy);
                pdfFormData.append('pdf_verify_suspicions', selectedPdfSourceVerification() ? 'true' : 'false');
                if (strategy === 'layout_aware') {
                    const engine = document.getElementById('pdfOcrEngine')?.value;
                    pdfFormData.append('pdf_ocr_engine', engine || 'existing');
                    if (engine !== 'mineru') {
                        pdfFormData.append('pdf_mineru_figures', document.getElementById('pdfMineruFigures')?.value || 'system');
                    }
                    pdfFormData.append('whole_page_ocr_dpi', document.getElementById('pdfWholePageOcrDpi')?.value || '150');
                }
                if (pdfParseProvider) pdfFormData.append('pdf_parse_model', `${pdfParseProvider}/${pdfParseModel}`);

                fetch('/api/upload/pdf-task', {
                    method: 'POST',
                    headers: {
                        'X-Local-Token': localStorage.getItem('local_token') || ''
                    },
                    body: pdfFormData,
                    signal: creation.controller?.signal
                })
                .then(r => {
                    if (!r.ok) {
                        return r.json().then(errData => {
                            throw new Error(errData.detail || errData.message || `HTTP ${r.status}`);
                        });
                    }
                    return r.json();
                })
                .then(async taskData => {
                    if (!isCurrentDocumentImportTask(importTaskGeneration)) {
                        if (taskData.task_id && !taskData.reused_project) requestDocumentTaskCancellation(taskData.task_id, creation.requestId).catch(() => {});
                        return;
                    }
                    if (taskData.status === 'success') {
                        const taskId = taskData.task_id;
                        activeDocumentCreation = null;
                        if (taskData.reused_project && taskData.project_id) {
                            const opened = await window.MathBankDocumentImportSession?.openProject(taskData.project_id);
                            if (!opened) throw new Error('原PDF工程未能打开，已有工作稿仍保留，请从工程列表重试。');
                            appendImportLog('已打开这份 PDF 的本地工程，继续使用已保存的校对稿。', 'success');
                            return;
                        }
                        window.MathBankDocumentImportSession?.update({ taskId, phase: 'running',
                            projectId: taskData.project_id, projectRevision: taskData.project_revision, expiresAt: taskData.expires_at });
                        appendImportLog(`任务已成功创建！任务 ID: ${taskId}，开始轮询后台分析进度...`, 'success');
                        pollPdfTaskStatus(taskId, importTaskGeneration);
                    } else {
                        throw new Error(taskData.message || '创建 PDF 解析任务失败');
                    }
                })
                .catch(err => {
                    if (!isCurrentDocumentImportTask(importTaskGeneration)) return;
                    activeDocumentCreation = null;
                    window.MathBankDocumentImportSession?.update({ phase: 'creation_uncertain', error: String(err.message || err) });
                    console.error(err);
                    appendImportLog(`PDF 任务创建失败: ${err.message}`, 'error');
                    
                    const loadingIcon = document.querySelector('#importLoadingState .fa-spinner');
                    if (loadingIcon) {
                        loadingIcon.classList.remove('fa-spinner', 'animate-spin');
                        loadingIcon.classList.add('fa-circle-exclamation', 'text-red-500');
                    }
                    document.getElementById('importLoadingText').textContent = 'PDF 上传解析出错！';

                    const loadingState = document.getElementById('importLoadingState');
                    let resetBtn = document.getElementById('resetImportBtn');
                    if (!resetBtn) {
                        resetBtn = document.createElement('button');
                        resetBtn.id = 'resetImportBtn';
                        resetBtn.className = 'mt-4 px-6 py-2.5 rounded-xl bg-gradient-to-r from-slate-500 to-slate-600 hover:from-slate-600 hover:to-slate-700 text-white font-bold text-xs shadow-lg transition-all active:scale-95 flex items-center space-x-2';
                        resetBtn.innerHTML = '<i class="fa-solid fa-arrow-rotate-left"></i><span>重置并重新开始</span>';
                        resetBtn.onclick = resetImportState;
                        loadingState.appendChild(resetBtn);
                    }
                    resetBtn.classList.remove('hidden');
                    runBtn.disabled = false;
                    runBtn.innerHTML = '<i class="fa-solid fa-wand-magic-sparkles"></i> <span>开始解析</span>';
                });
                return;
            }

            // Text-source branch shares image upload, source review, and answer generation.
            document.getElementById('importLoadingText').textContent = '正在上传配套图片并整理文件名映射...';
            appendImportLog('开始检查配套图片...', 'current');
            document.getElementById('importProgressBarContainer').classList.add('hidden');

            let uploadPromise = Promise.resolve({});
            if (batchSelectedImages.length > 0) {
                appendImportLog(`检测到 ${batchSelectedImages.length} 张配图，开始多线程上传中...`, 'current');
                const imgFormData = new FormData();
                batchSelectedImages.forEach(file => {
                    imgFormData.append('files', file);
                });

                uploadPromise = fetch('/api/upload/batch', {
                    method: 'POST',
                    headers: {
                        'X-Local-Token': localStorage.getItem('local_token') || ''
                    },
                    body: imgFormData
                })
                .then(r => r.json())
                .then(data => {
                    if (!isCurrentDocumentImportTask(importTaskGeneration)) return null;
                    if (data.status === 'success') {
                        appendImportLog('批量配图上传成功！已成功建立本地重命名路径映射。', 'success');
                        return data.mapping;
                    } else {
                        throw new Error(data.message || '图片上传失败');
                    }
                });
            } else {
                appendImportLog('无插图需关联，直接运行大文本 AI 拆解。', 'current');
            }

            uploadPromise
                .then(imageMapping => {
                    if (!isCurrentDocumentImportTask(importTaskGeneration)) return null;
                    let parseModelFriendly = systemPreferParseModel.includes('/') ? systemPreferParseModel.split('/').pop() : systemPreferParseModel;
                    let parseBrand = 'AI';
                    document.getElementById('importLoadingText').textContent = `${parseBrand} 正在智能分析并拆解试卷，请稍候...`;
                    appendImportLog(`正在调用 ${parseModelFriendly} 教研大模型进行试题智能分割与属性匹配...`, 'current');
                    appendImportLog('大纲映射范围：高中人教版A 必修一至选择性必修三。请耐心等候...', 'info');

                    const parseFormData = new FormData();
                    parseFormData.append('latex_content', latex);
                    parseFormData.append('source_format', sourceFormat);
                    parseFormData.append('paper_title', title);
                    parseFormData.append('image_mapping_json', JSON.stringify(imageMapping));
                    parseFormData.append('generate_answers', generateAnswers ? "true" : "false");

                    return fetch('/api/ai/parse-paper', {
                        method: 'POST',
                        headers: {
                            'X-Local-Token': localStorage.getItem('local_token') || ''
                        },
                        body: parseFormData
                    });
                })
                .then(r => {
                    if (!isCurrentDocumentImportTask(importTaskGeneration) || !r) return null;
                    if (!r.ok) {
                        return r.json().then(errData => {
                            throw new Error(errData.detail || errData.message || `HTTP ${r.status}`);
                        });
                    }
                    return r.json();
                })
                .then(data => {
                    if (!isCurrentDocumentImportTask(importTaskGeneration) || !data) return;
                    if (data.status === 'success') {
                        replaceParsedQuestions(data.questions);
                        appendImportLog(`试卷成功拆解完成！共提取出 ${parsedQuestionsData.length} 道高定数学题。`, 'success');
                        const texDiagnostics = data.tex_diagnostics || {};
                        const estimatedCount = texDiagnostics.question_count_estimate || 0;
                        const actualCount = texDiagnostics.question_count_actual || parsedQuestionsData.length;
                        if (estimatedCount) {
                            appendImportLog(`${sourceLabel} 题数核对：原文约 ${estimatedCount} 题，实际拆分 ${actualCount} 题。`, estimatedCount === actualCount ? 'info' : 'warning');
                        }
                        appendSourceIntegrityLog(texDiagnostics);
                        const texWarnings = Array.isArray(texDiagnostics.warnings) ? texDiagnostics.warnings : [];
                        texWarnings.forEach(message => appendImportLog(`${sourceLabel} 预检：${message}`, 'warning'));
                        if (texWarnings.length) {
                            showToast(`${sourceLabel} 拆分完成，但有 ${texWarnings.length} 项提示需要核对。`, 'warning');
                        }
                        
                        renderParsedQuestionsList(parsedQuestionsData);
                        renderSourceIntegrityReport(texDiagnostics);
                        
                        document.getElementById('importLoadingState').classList.add('hidden');
                        document.getElementById('parsedQuestionsWrapper').classList.remove('hidden');

                        if (generateAnswers) {
                            processAsyncAnswerGeneration(parsedQuestionsData, parsedQuestionsGeneration);
                        }
                    } else {
                        throw new Error(data.message || '拆解失败');
                    }
                })
                .catch(err => {
                    if (!isCurrentDocumentImportTask(importTaskGeneration)) return;
                    console.error(err);
                    appendImportLog(`拆解出错: ${err.message}`, 'error');

                    const loadingIcon = document.querySelector('#importLoadingState .fa-spinner');
                    if (loadingIcon) {
                        loadingIcon.classList.remove('fa-spinner', 'animate-spin');
                        loadingIcon.classList.add('fa-circle-exclamation', 'text-red-500');
                    }
                    document.getElementById('importLoadingText').textContent = '试卷拆解中断！';

                    const loadingState = document.getElementById('importLoadingState');
                    let resetBtn = document.getElementById('resetImportBtn');
                    if (!resetBtn) {
                        resetBtn = document.createElement('button');
                        resetBtn.id = 'resetImportBtn';
                        resetBtn.className = 'mt-4 px-6 py-2.5 rounded-xl bg-gradient-to-r from-slate-500 to-slate-600 hover:from-slate-600 hover:to-slate-700 text-white font-bold text-xs shadow-lg transition-all active:scale-95 flex items-center space-x-2';
                        resetBtn.innerHTML = '<i class="fa-solid fa-arrow-rotate-left"></i><span>重置并重新开始</span>';
                        resetBtn.onclick = resetImportState;
                        loadingState.appendChild(resetBtn);
                    }
                    resetBtn.classList.remove('hidden');

                    showToast(`试卷拆解失败: ${err.message}`, 'error');
                })
                .finally(() => {
                    if (!isCurrentDocumentImportTask(importTaskGeneration)) return;
                    runBtn.disabled = false;
                    runBtn.innerHTML = '<i class="fa-solid fa-wand-magic-sparkles"></i> <span>开始解析</span>';
                });
        }

        let documentImportTaskGeneration = 0;
        let activeDocumentPoll = null;
        let activeDocumentCreation = null;

        function createDocumentImportRequest(generation, documentType) {
            const requestId = typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function'
                ? crypto.randomUUID()
                : 'xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx'.replace(/[xy]/g, character => {
                    const value = Math.floor(Math.random() * 16);
                    return (character === 'x' ? value : (value & 3) | 8).toString(16);
                });
            const creation = { generation, requestId, documentType,
                controller: typeof AbortController === 'function' ? new AbortController() : null };
            activeDocumentCreation = creation;
            window.currentDocumentClientRequestId = requestId;
            window.MathBankDocumentImportSession?.begin({
                clientRequestId: requestId, documentType, phase: 'creating', taskId: null
            });
            return creation;
        }

        async function fetchDocumentImportJson(url, options = {}, timeoutMs = MathBankTimeouts.QUERY_MS) {
            const controller = typeof AbortController === 'function' ? new AbortController() : null;
            let timeoutId;
            const timeout = new Promise((resolve, reject) => {
                timeoutId = setTimeout(() => {
                    if (controller) controller.abort();
                    const error = new Error('连接本地服务超时，请重新连接查看任务。');
                    error.isConnectionTimeout = true;
                    reject(error);
                }, timeoutMs);
                if (timeoutId && typeof timeoutId.unref === 'function') timeoutId.unref();
            });
            try {
                return await Promise.race([
                    fetch(url, { ...options, signal: controller?.signal }).then(async response => {
                        const data = await response.json().catch(() => ({}));
                        if (!response.ok) {
                            const error = new Error(data.detail || data.message || `HTTP ${response.status}`);
                            error.httpStatus = response.status;
                            error.responseData = data;
                            throw error;
                        }
                        return data;
                    }),
                    timeout
                ]);
            } finally {
                clearTimeout(timeoutId);
            }
        }

        async function requestDocumentTaskCancellation(taskId, requestId, documentType) {
            const url = taskId ? `/api/tasks/${encodeURIComponent(taskId)}/cancel` : '/api/tasks/cancel-by-request';
            if (!taskId && !requestId) throw new Error('没有可确认取消的后台任务。');
            let data;
            try {
                data = await fetchDocumentImportJson(url, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json', 'X-Local-Token': localStorage.getItem('local_token') || '' },
                    body: taskId ? undefined : JSON.stringify({ client_request_id: requestId,
                        ...((documentType || (activeDocumentCreation?.requestId === requestId && activeDocumentCreation.documentType))
                            ? {document_type: documentType || activeDocumentCreation.documentType} : {}) })
                });
            } catch (error) {
                if (error.httpStatus !== 409 || !['completed', 'error', 'interrupted'].includes(error.responseData?.task_status)) throw error;
                data = { ...error.responseData, status: 'success', cancelled: false };
            }
            if (data.status !== 'success' && data.status !== 'cancelled') {
                throw new Error(data.message || data.detail || '服务器尚未确认取消。');
            }
            return data;
        }

        function stopCurrentDocumentPoll() {
            if (activeDocumentPoll?.intervalId) clearInterval(activeDocumentPoll.intervalId);
            activeDocumentPoll = null;
        }

        function beginDocumentImportTask(options = {}) {
            if (!options.skipQueueSnapshot) window.MathBankDocumentQueue?.remember();
            const previousTaskId = activeDocumentPoll?.taskId;
            const previousCreation = activeDocumentCreation;
            if (options.skipCancellation !== true && (previousTaskId || previousCreation)) {
                requestDocumentTaskCancellation(previousTaskId, previousCreation?.requestId
                    || window.currentDocumentClientRequestId, previousCreation?.documentType).catch(() => {});
            }
            if (previousCreation?.controller) previousCreation.controller.abort();
            activeDocumentCreation = null;
            if (typeof stopDocumentResultRetention === 'function') stopDocumentResultRetention();
            documentImportTaskGeneration += 1;
            stopCurrentDocumentPoll();
            window.currentPdfTaskId = null;
            window.currentDocumentClientRequestId = null;
            return documentImportTaskGeneration;
        }

        function isCurrentDocumentImportTask(generation) {
            return generation === documentImportTaskGeneration;
        }

        function isCurrentDocumentPoll(identity) {
            return activeDocumentPoll === identity &&
                isCurrentDocumentImportTask(identity.generation) &&
                window.currentPdfTaskId === identity.taskId;
        }

        function finishDocumentPoll(identity) {
            if (!isCurrentDocumentPoll(identity)) return false;
            clearInterval(identity.intervalId);
            activeDocumentPoll = null;
            return true;
        }

        function cancelCurrentImportTask() {
            return (async () => {
                const taskId = window.currentPdfTaskId;
                const requestId = activeDocumentCreation?.requestId || window.currentDocumentClientRequestId;
                const documentType = activeDocumentCreation?.documentType
                    || (window.currentPdfFile ? 'pdf' : window.currentDocxFile ? 'docx' : undefined);
                const generation = beginDocumentImportTask({ skipCancellation: true });
                appendImportLog('[USER] 已请求中止，正在等待本地服务确认。', 'info');
                window.MathBankDocumentImportSession?.update({ taskId, clientRequestId: requestId, phase: 'cancellation_pending' });
                const loadingState = document.getElementById('importLoadingState');
                if (loadingState) {
                    loadingState.classList.add('hidden');
                }
            
                const runBtn = document.getElementById('runParseBtn');
                if (runBtn) {
                    runBtn.disabled = false;
                    runBtn.innerHTML = '<i class="fa-solid fa-wand-magic-sparkles"></i> <span>开始解析</span>';
                }
            
                try {
                    const confirmation = await requestDocumentTaskCancellation(taskId, requestId, documentType);
                    if (!isCurrentDocumentImportTask(generation)) return;
                    const taskStatus = confirmation.task_status || confirmation.current_status;
                    const resolvedTaskId = confirmation.task_id || taskId;
                    if (['completed', 'error', 'interrupted'].includes(taskStatus) && resolvedTaskId) {
                        window.currentPdfTaskId = resolvedTaskId;
                        window.MathBankDocumentImportSession?.update({ phase: 'running', taskId: resolvedTaskId });
                        showToast(taskStatus === 'completed' ? '任务已完成，正在读取已完成的结果。' : '任务已停止，正在读取已保留的结果与继续入口。', 'info');
                        pollPdfTaskStatus(resolvedTaskId, generation);
                        return;
                    }
                    const pending = confirmation.cancellation_pending === true;
                    window.MathBankDocumentImportSession?.update({ phase: pending ? 'cancellation_pending' : 'cancelled', taskId });
                    appendImportLog(pending ? '本地服务已登记取消请求，正在等待任务停止。' : '本地服务已确认取消当前拆分任务。', 'info');
                    showToast(pending ? '已登记取消请求，后台停止状态待确认。' : '本地服务已确认取消当前拆分任务。', 'info');
                } catch (error) {
                    if (!isCurrentDocumentImportTask(generation)) return;
                    window.MathBankDocumentImportSession?.update({ phase: 'cancellation_pending', error: error.message });
                    appendImportLog(`取消尚未确认：${error.message}。可重新连接查看后台状态。`, 'warning');
                    showToast('已停止页面等待，但后台取消尚未确认；请重新连接查看状态。', 'warning');
                }
            })();
        }
        window.cancelCurrentImportTask = cancelCurrentImportTask;

        // 全局监听 ESC 键中止拆分流程
        window.addEventListener('keydown', function(e) {
            if (e.key === 'Escape' || e.keyCode === 27) {
                const loadingState = document.getElementById('importLoadingState');
                if (loadingState && !loadingState.classList.contains('hidden')) {
                    cancelCurrentImportTask();
                }
            }
        });

        function pollPdfTaskStatus(taskId, generation) {
            if (!isCurrentDocumentImportTask(generation)) return;
            let lastLog = '';
            const runBtn = document.getElementById('runParseBtn');

            stopCurrentDocumentPoll();
            window.currentPdfTaskId = taskId;
            const identity = { generation, taskId, intervalId: null, pending: false, failures: 0, nextPollAt: 0 };
            activeDocumentPoll = identity;
            window.MathBankDocumentImportSession?.update({ taskId, phase: 'running' });
            identity.intervalId = setInterval(() => {
                if (!isCurrentDocumentPoll(identity) || identity.pending || Date.now() < identity.nextPollAt) return;
                identity.pending = true;
                const previewOption = identity.previewedPdfReview ? '?include_pdf_preview=false' : '';
                fetchDocumentImportJson(`/api/tasks/${encodeURIComponent(taskId)}/status${previewOption}`)
                .then(async task => {
                    if (!isCurrentDocumentPoll(identity)) return;
                    if (identity.previewedPdfReview && ['completed', 'partial'].includes(task.status)
                            && window.activePdfCropSession && !window.activePdfCropSession.closed) {
                        return;  // Keep the crop's original field and generation until it closes.
                    }
                    if (identity.failures > 0) {
                        appendImportLog('已重新连接原任务，继续读取进度。', 'info');
                        document.getElementById('importLoadingText').textContent = task.log || '已重新连接，正在读取任务进度';
                    }
                    identity.failures = 0;
                    identity.nextPollAt = 0;
                    window.MathBankDocumentImportSession?.update({
                        taskId, phase: task.status, documentType: task.document_type,
                        canResume: task.can_resume === true, resumeAction: task.resume_action,
                        diagnostics: task.diagnostics || null, error: task.error || '', log: task.log || '', sourceAvailable: task.source_available === true,
                        projectId: task.project_id, projectRevision: task.project_revision,
                        projectRevisionReceipt: task.project_revision_receipt,
                        expiresAt: task.expires_at, partial: task.partial === true
                    });
                    if (['local_draft', 'ai_metadata'].includes(task.status)
                            || (task.status === 'source_verification'
                                && task.diagnostics?.pdf_local_draft?.persisted === true
                                && Array.isArray(task.data) && task.data.length > 0)) {
                        window.MathBankDocumentImportSession?.previewLocalDraft?.({...task, task_id: task.task_id || taskId});
                    }
                    if (task.progress !== undefined) {
                        document.getElementById('importProgressBar').style.width = `${task.progress}%`;
                    }
                    
                    if (task.log && task.log !== lastLog) {
                        lastLog = task.log;
                        appendImportLog(task.log, 'current');
                        document.getElementById('importLoadingText').textContent = task.log;
                        
                        const subText = document.getElementById('importSubLoadingText');
                        if (subText) {
                            if (task.document_type !== 'docx' && task.diagnostics?.pdf_figure_review?.status === 'running') {
                                subText.textContent = '首次正文稿已保留，正在对照原页核验配图；未通过的配图会保留待补。';
                            } else if (task.status === 'source_verification') {
                                subText.textContent = task.document_type === 'docx'
                                    ? '正在自动核验 Word 原文疑点，确认无误后不再提示。'
                                    : '正在对照原页核验疑点，未确认的内容保留说明，不改写已保存的本地正文。';
                            } else if (task.status === 'layout_analysis') {
                                subText.textContent = '正在对照原页提取配图并核对归属，不确定的图片将保留供人工核对...';
                            } else if (task.status === 'extracting_docx' || (task.log && task.log.includes('OMML'))) {
                                subText.textContent = '正在安全提取 OMML 公式与高清配图，不可靠的公式将保留预览图...';
                            } else if (task.status === 'ocr_extraction' || (task.log && task.log.includes('多模态'))) {
                                subText.textContent = Number(task.diagnostics?.pdf_extraction?.regional_pages) > 0
                                    ? '保留可靠原生文字，仅识别局部区域；复杂页面继续整页识别，请稍候...'
                                    : '正在通过多模态视觉引擎并行转译图文与公式，请稍候...';
                            } else if (task.status === 'local_draft') {
                                subText.textContent = '首次识图稿已保存，正在本地整理题干、原版答案和配图。';
                            } else if (task.status === 'ai_metadata') {
                                subText.textContent = '本地题稿已保留，正在匹配题型和教材分类；可继续校对题目。';
                            } else if (task.status === 'ai_splitting' || (task.log && task.log.includes('大模型') || task.log.includes('pdf-inspector') || task.log.includes('Word 原生'))) {
                                subText.textContent = '文本与公式已提取完毕，正在通过大模型进行题目切片与属性匹配...' +
                                    (Number.isSafeInteger(task.diagnostics?.pdf_splitting?.timeout_seconds)
                                        && task.diagnostics.pdf_splitting.timeout_seconds > 0 && task.diagnostics.pdf_splitting.timeout_seconds <= 7200
                                        ? `每次超时 ${task.diagnostics.pdf_splitting.timeout_seconds} 秒，可恢复失败最多重试一次，复用已提取内容。` : '');
                            } else if (task.status === 'completed') {
                                subText.textContent = task.partial === true && !task.data?.length
                                    ? '识图资料已保存，正在显示题卡尚未整理的原因...'
                                    : '拆解完成，正在呈现题目审查列表...';
                            }
                        }
                    }
                    
                    if (task.page_images && task.page_images.length > 0) {
                        window.pdfPageImages = task.page_images;
                        window.pdfPageNumbers = Array.isArray(task.page_numbers) ? task.page_numbers : [];
                    }
                    if (task.pdf_review_preview === true && window.MathBankDocumentImportSession?.previewPdfReview?.(task)) {
                        identity.previewedPdfReview = true;
                    }
                    if (task.document_type === 'pdf' || task.diagnostics?.pdf_figure_review) {
                        parsedSourceReviewReport = task.diagnostics || null;
                        renderPdfFigureReviewPanel(task.diagnostics || null);
                    }
                    
                    if (task.status === 'completed' || task.status === 'partial') {
                        if (identity.previewedPdfReview || (task.diagnostics?.pdf_partial_checkpoint?.version === 1
                                && task.diagnostics.pdf_partial_checkpoint.task_id === taskId)) {
                            // New saves may start while an earlier group is
                            // settling. Drain every current group; after the
                            // empty check merging stays synchronous so no new
                            // save can lose its receipt to a detached card.
                            while (parsedQuestionSaveInFlight.size || parsedBatchSaveInFlight) {
                                const saves = [...parsedQuestionSaveInFlight.values()];
                                if (parsedBatchSaveInFlight) saves.push(parsedBatchSaveInFlight);
                                await Promise.allSettled(saves);
                                if (!isCurrentDocumentPoll(identity)) return;
                            }
                        }
                        if (!finishDocumentPoll(identity)) return;
                        const activeField = identity.previewedPdfReview && document.activeElement;
                        const fieldSelector = activeField?.matches?.('.card-content-textarea') ? '.card-content-textarea'
                            : activeField?.matches?.('.card-answer-textarea') ? '.card-answer-textarea' : '';
                        const focusedCardId = fieldSelector && activeField.closest('[id^="parsed-card-"]')?.id;
                        const workingCopyRestore = task.diagnostics?.pdf_draft_restore?.working_copy === true;
                        const questions = window.MathBankDocumentImportSession?.mergeCompletion(task.data || [], {workingCopyRestore, taskId}) || task.data || [];
                        replaceParsedQuestions(questions, {saveDraft: !workingCopyRestore && questions.length > 0});
                        window.MathBankDocumentImportSession?.completed(task, questions);
                        if (typeof startDocumentResultRetention === 'function') startDocumentResultRetention(taskId);
                        const isWordTask = task.document_type === 'docx';
                        const documentLabel = isWordTask ? 'Word' : 'PDF';
                        const structureReview = pdfStructureReviewState(task.diagnostics, task);
                        appendImportLog(structureReview.localDraft
                            ? (parsedQuestionsData.length
                                ? `首次识图稿已保存，已在本地整理 ${parsedQuestionsData.length} 道题，可继续校对入库。` +
                                    (structureReview.incomplete ? '未归属原文可展开逐页校对。' : '')
                                : '原文件与逐页识图稿已保存；题卡尚未整理，请展开逐页工作稿核对原因。')
                            : structureReview.incomplete
                            ? `${documentLabel} 原文已保留，当前整理出 ${parsedQuestionsData.length} 道题；拆题尚未全部完成。`
                            : `${documentLabel} 试卷分析并拆解成功！共分析出 ${parsedQuestionsData.length} 道数学题。`, structureReview.incomplete ? 'warning' : 'success');
                        if (structureReview.incomplete) structureReview.lines.forEach(line => appendImportLog(line, 'warning'));
                        if (isWordTask && task.diagnostics) {
                            const report = task.diagnostics;
                            const converted = (report.omml_converted || 0) + (report.mtef_converted || 0);
                            const reviewCount = Number(report.word_extraction_review_count ?? report.review_required ?? 0);
                            appendImportLog(`Word 提取报告：${converted} 个公式已转换，${report.images_extracted || 0} 张图片已保留。` +
                                (reviewCount > 0 ? `仍有 ${reviewCount} 处提取疑点，可展开提取说明查看。` : ''), reviewCount > 0 ? 'warning' : 'info');
                            const structuralMathType = report.mtef_structural_converted || 0;
                            const annotatedMathType = report.mtef_annotation_converted || 0;
                            const compatibleMathType = report.mtef_compatibility_converted || 0;
                            if (structuralMathType || annotatedMathType || compatibleMathType) {
                                appendImportLog(`MathType 明细：${structuralMathType} 个按公式结构转换，${annotatedMathType} 个使用内嵌 LaTeX，${compatibleMathType} 个使用有限文本兼容。`, compatibleMathType > 0 ? 'warning' : 'info');
                            }
                            const restoredNumbers = report.numbering_converted || 0;
                            const restoredFormatting = (report.superscripts_converted || 0)
                                + (report.subscripts_converted || 0)
                                + (report.underlines_converted || 0)
                                + (report.text_styles_converted || 0);
                            if (restoredNumbers || restoredFormatting) {
                                appendImportLog(`Word 排版语义：已恢复 ${restoredNumbers} 个自动编号、${restoredFormatting} 处上下标/下划线/强调格式。`, 'info');
                            }
                            if (reviewCount > 0) {
                                showToast(`Word 仍有 ${reviewCount} 处提取疑点，可展开提取说明查看，不影响导入。`, 'warning');
                            }
                        }
                        appendSourceIntegrityLog(task.diagnostics);
                        
                        renderParsedQuestionsList(parsedQuestionsData, {diagnostics: task.diagnostics,
                            partial: task.partial === true, saveDraft: !workingCopyRestore});
                        renderSourceIntegrityReport(task.diagnostics);
                        window.MathBankDocumentQueue?.remember();
                        
                        document.getElementById('importLoadingState').classList.add('hidden');
                        document.getElementById('parsedQuestionsWrapper').classList.remove('hidden');
                        if (focusedCardId) {
                            const field = document.getElementById(focusedCardId)?.querySelector(fieldSelector);
                            field?.focus({preventScroll: true});
                            field?.setSelectionRange(activeField.selectionStart, activeField.selectionEnd,
                                activeField.selectionDirection);
                        }
                        
                        if (['pdf', 'docx'].includes(task.document_type) && task.generate_answers === true
                                && !window.MathBankDocumentImportSession?.isRestored()) {
                            processAsyncAnswerGeneration(parsedQuestionsData, parsedQuestionsGeneration);
                        }

                        runBtn.disabled = false;
                        runBtn.innerHTML = '<i class="fa-solid fa-wand-magic-sparkles"></i> <span>开始解析</span>';
                    } else if (task.status === 'cancelled') {
                        if (!finishDocumentPoll(identity)) return;
                        window.MathBankDocumentImportSession?.update({ phase: 'cancelled', canResume: false });
                        document.getElementById('importLoadingState').classList.add('hidden');
                        runBtn.disabled = false;
                        runBtn.innerHTML = '<i class="fa-solid fa-wand-magic-sparkles"></i> <span>开始解析</span>';
                    } else if (task.status === 'error' || task.status === 'interrupted') {
                        if (!finishDocumentPoll(identity)) return;
                        if (Array.isArray(task.data) && task.data.length
                                && task.diagnostics?.pdf_local_draft?.assembly === 'first_pass_blocks') {
                            const workingCopyRestore = task.diagnostics?.pdf_draft_restore?.working_copy === true;
                            const questions = window.MathBankDocumentImportSession?.mergeCompletion(task.data, {workingCopyRestore}) || task.data;
                            replaceParsedQuestions(questions, {saveDraft: !workingCopyRestore});
                            window.MathBankDocumentImportSession?.completed(task, questions);
                            renderParsedQuestionsList(parsedQuestionsData, {diagnostics: task.diagnostics,
                                partial: true, saveDraft: !workingCopyRestore});
                            renderSourceIntegrityReport(task.diagnostics);
                            document.getElementById('parsedQuestionsWrapper').classList.remove('hidden');
                        } else if (Array.isArray(task.data) && task.data.length && !parsedQuestionsData.length) {
                            replaceParsedQuestions(task.data);
                            renderParsedQuestionsList(parsedQuestionsData);
                            renderSourceIntegrityReport(task.diagnostics);
                            document.getElementById('parsedQuestionsWrapper').classList.remove('hidden');
                        }
                        window.MathBankDocumentImportSession?.update({ phase: task.status, canResume: task.can_resume === true });
                        const localDraft = Boolean(task.diagnostics?.pdf_local_draft);
                        appendImportLog(localDraft ? `本地题稿已保留，可继续校对入库。${task.error || ''}`
                            : `分析失败: ${task.error || '未知错误'}`, localDraft ? 'warning' : 'error');
                        const splittingSummary = pdfProjectParseReportSummary(task.diagnostics)
                            || ((task.diagnostics?.pdf_project_legacy_parse || task.diagnostics?.pdf_project_parse) ? '' : paperSplittingReportSummary(task.diagnostics?.pdf_splitting, task.diagnostics?.pdf_question_validation));
                        if (splittingSummary) {
                            appendImportLog(splittingSummary, 'info');
                            document.getElementById('importSubLoadingText').textContent =
                                (localDraft ? '首次识图稿与本地题卡已保留。' : '逐页提取已经完成，整卷拆题未完成。') + splittingSummary;
                        }
                        
                        const loadingIcon = document.querySelector('#importLoadingState .fa-circle-notch, #importLoadingState .fa-spinner');
                        if (loadingIcon) {
                            loadingIcon.classList.remove('fa-spinner', 'animate-spin');
                            loadingIcon.classList.add('fa-circle-exclamation', 'text-red-500');
                        }
                        const documentLabel = task.document_type === 'docx' ? 'Word' : 'PDF';
                        document.getElementById('importLoadingText').textContent = localDraft
                            ? `${documentLabel} 本地题稿已保留` : `${documentLabel} 试卷分析中断！`;

                        const loadingState = document.getElementById('importLoadingState');
                        let resetBtn = document.getElementById('resetImportBtn');
                        if (!resetBtn) {
                            resetBtn = document.createElement('button');
                            resetBtn.id = 'resetImportBtn';
                            resetBtn.className = 'mt-4 px-6 py-2.5 rounded-xl bg-gradient-to-r from-slate-500 to-slate-600 hover:from-slate-600 hover:to-slate-700 text-white font-bold text-xs shadow-lg transition-all active:scale-95 flex items-center space-x-2';
                            resetBtn.innerHTML = '<i class="fa-solid fa-arrow-rotate-left"></i><span>重置并重新开始</span>';
                            resetBtn.onclick = resetImportState;
                            loadingState.appendChild(resetBtn);
                        }
                        resetBtn.classList.remove('hidden');
                        
                        runBtn.disabled = false;
                        runBtn.innerHTML = '<i class="fa-solid fa-wand-magic-sparkles"></i> <span>开始解析</span>';
                        showToast(localDraft ? '本地题稿已保留，可继续校对；未完成的分类可手工选择。'
                            : `${documentLabel} 拆解分析失败: ${task.error || '未知错误'}`, localDraft ? 'warning' : 'error');
                    }
                })
                .catch(err => {
                    if (!isCurrentDocumentPoll(identity)) return;
                    identity.failures += 1;
                    const retryDelay = Math.min(15000, 1500 * Math.pow(2, Math.min(identity.failures, 4)));
                    identity.nextPollAt = Date.now() + retryDelay;
                    const missing = err.httpStatus === 404 || err.httpStatus === 410;
                    const authorizationRequired = err.httpStatus === 401 || err.httpStatus === 403;
                    appendImportLog(missing
                        ? `后台任务已不存在：${err.message}。当前校对内容已保留。`
                        : authorizationRequired
                        ? `本地授权校验未通过，请恢复页面授权；保留原任务并继续查询，不会重新上传：${err.message}`
                        : `任务状态待确认，第 ${identity.failures} 次连接失败；${retryDelay / 1000} 秒后继续连接原任务：${err.message}`, 'warning');
                    if (missing) {
                        finishDocumentPoll(identity);
                        window.MathBankDocumentImportSession?.update({ phase: 'missing', error: err.message });
                        document.getElementById('importLoadingText').textContent = '后台任务已不存在，校对内容已保留';
                        const icon = document.querySelector('#importLoadingState .fa-circle-notch, #importLoadingState .fa-spinner');
                        if (icon) icon.className = 'fa-solid fa-circle-exclamation text-amber-500 text-3xl';
                        runBtn.disabled = false;
                        runBtn.innerHTML = '<i class="fa-solid fa-wand-magic-sparkles"></i> <span>开始解析</span>';
                        showToast('后台确认任务不存在；已停止自动查询，当前校对内容仍保留。', 'warning');
                    } else {
                        window.MathBankDocumentImportSession?.update({ taskId, phase: 'reconnecting', error: err.message });
                        document.getElementById('importLoadingText').textContent = authorizationRequired
                            ? '本地授权待恢复；原任务与校对内容保留，继续查询原任务'
                            : `连接中断，任务状态待确认；${retryDelay / 1000} 秒后自动重连`;
                        const subText = document.getElementById('importSubLoadingText');
                        if (subText) subText.textContent = '继续查询原任务，已有题卡与人工修改保留。可取消等待；不会重新上传或新建解析任务。';
                    }
                })
                .finally(() => {
                    identity.pending = false;
                });
            }, 1500);
        }

        function renderImagesList() {
            const imagesListContainer = document.getElementById('importImagesList');
            const imagesCountName = document.getElementById('imagesCountName');
            const imagesFileIcon = document.getElementById('imagesFileIcon');
            
            if (!imagesListContainer || !imagesCountName || !imagesFileIcon) return;

            imagesListContainer.innerHTML = '';
            if (batchSelectedImages.length === 0) {
                imagesListContainer.classList.add('hidden');
                imagesCountName.textContent = "点击或多选拖入试卷引用的所有图片";
                imagesCountName.className = "text-xs text-slate-600 font-medium";
                imagesFileIcon.className = "fa-solid fa-images text-slate-400 text-xl mb-1.5";
                return;
            }

            imagesListContainer.classList.remove('hidden');
            imagesCountName.textContent = `已选择 ${batchSelectedImages.length} 张图片`;
            imagesCountName.className = "text-xs text-brand-600 font-bold";
            imagesFileIcon.className = "fa-solid fa-images text-brand-500 text-xl mb-1.5 animate-pulse";

            batchSelectedImages.forEach((file, index) => {
                const item = document.createElement('div');
                item.className = "relative group flex items-center justify-between bg-white border border-slate-200 rounded-lg px-2 py-0.5 text-[10px] text-slate-600 space-x-1.5 shrink-0 max-w-[140px]";
                const name = document.createElement('span');
                name.className = 'truncate font-semibold max-w-[90px]';
                name.textContent = file.name;
                name.dataset.tooltip = file.name;
                const removeButton = document.createElement('button');
                removeButton.type = 'button';
                removeButton.className = 'text-slate-400 hover:text-red-500 transition-colors';
                removeButton.dataset.tooltip = '移除';
                removeButton.setAttribute('aria-label', `移除图片 ${file.name}`);
                const icon = document.createElement('i');
                icon.className = 'fa-solid fa-circle-xmark';
                removeButton.appendChild(icon);
                item.append(name, removeButton);
                removeButton.addEventListener('click', (e) => {
                    e.stopPropagation();
                    batchSelectedImages.splice(index, 1);
                    renderImagesList();
                });
                imagesListContainer.appendChild(item);
            });
        }

        function clearAllImportInputs() {
            if (blockImportResetWhileSaving()) {
                return false;
            }
            window.MathBankDocumentQueue?.remember();
            window.MathBankDocumentImportSession?.clear();
            invalidateImportTextRead();
            setImportTextSourceFormat('tex');
            updateImportSourceView('empty');
            // 清空左侧输入栏
            const titleInput = document.getElementById('importPaperTitle');
            if (titleInput) titleInput.value = '';

            const latexTextarea = document.getElementById('importLatexContent');
            if (latexTextarea) {
                latexTextarea.value = '';
                latexTextarea.disabled = false;
            }

            const texFileInput = document.getElementById('texFileInput');
            if (texFileInput) texFileInput.value = '';

            const imagesFileInput = document.getElementById('imagesFileInput');
            if (imagesFileInput) imagesFileInput.value = '';

            // 重置 .tex 拖拽显示样式
            const texFileName = document.getElementById('texFileName');
            const texFileIcon = document.getElementById('texFileIcon');
            if (texFileName) {
                texFileName.textContent = "点击或拖放 .tex / .md / .pdf / .docx 试卷，多选加入队列";
                texFileName.className = "text-xs text-slate-600 font-medium";
            }
            if (texFileIcon) {
                texFileIcon.className = "fa-solid fa-file-pdf text-slate-400 text-xl mb-1.5";
            }

            // 清空批量配图
            batchSelectedImages = [];
            // 重置图片展示列表与状态
            renderImagesList();
            
            // 重置 PDF 状态
            window.currentPdfFile = null;
            window.currentDocxFile = null;
            window.currentTexDiagnostics = null;
            window.currentTexReadToken = null;
            window.pdfPageImages = [];
            window.pdfPageNumbers = [];
            window.currentPdfTaskId = null;
            window.activeCropQuestionIndex = null;
            window.tempCroppedPathsThisSession = [];
            
            const pdfRange = document.getElementById('pdfPageRange');
            if (pdfRange) pdfRange.value = '';
            const pdfRangeContainer = document.getElementById('pdfPageRangeContainer');
            if (pdfRangeContainer) pdfRangeContainer.classList.add('hidden');
            const texImagesSection = document.getElementById('texImagesSection');
            if (texImagesSection) texImagesSection.classList.remove('hidden');
            syncImportStep();
        }

        function resetImportState(showToastMessage = true) {
            if (blockImportResetWhileSaving()) {
                return false;
            }
            window.dismissPointPicker?.('import');
            beginDocumentImportTask();
            // 隐藏加载状态和结果视图
            document.getElementById('importLoadingState').classList.add('hidden');
            document.getElementById('parsedQuestionsWrapper').classList.add('hidden');

            // 显示占位视图
            document.getElementById('importPlaceholder').classList.remove('hidden');

            // 恢复加载状态的原始图标
            const loadingIcon = document.querySelector('#importLoadingState .fa-circle-notch, #importLoadingState .fa-spinner, #importLoadingState .fa-circle-exclamation');
            if (loadingIcon) {
                loadingIcon.className = 'fa-solid fa-circle-notch fa-spin text-brand-600 text-3xl inline-block';
            }

            // 重置加载文本
            document.getElementById('importLoadingText').textContent = '正在整理插图映射并预备上传...';

            // 隐藏重置按钮
            const resetBtn = document.getElementById('resetImportBtn');
            if (resetBtn) {
                resetBtn.classList.add('hidden');
            }

            // 清空日志控制台
            const consoleDiv = document.getElementById('importLogsConsole');
            consoleDiv.innerHTML = '<div>[SYSTEM] 准备就绪，等待上传图片...</div>';

            // 重置按钮状态
            const runBtn = document.getElementById('runParseBtn');
            runBtn.disabled = false;
            runBtn.innerHTML = '<i class="fa-solid fa-wand-magic-sparkles"></i> <span>开始解析</span>';

            // 清空解析结果数据
            replaceParsedQuestions([]);
            if (typeof updateSelectedCount === 'function') {
                updateSelectedCount();
            }

            // 清空右侧解析题目卡片 DOM
            const container = document.getElementById('parsedCardsContainer');
            if (container) {
                container.innerHTML = '';
            }
            const countBadge = document.getElementById('parsedCountBadge');
            if (countBadge) {
                countBadge.textContent = '共 0 题';
            }

            const shouldShow = (showToastMessage === true || typeof showToastMessage !== 'boolean');
            if (shouldShow) {
                showToast('已重置，可以重新开始拆解', 'success');
            }
        }

        function appendSafeImageBadge(container, imagePath) {
            if (!container) return;
            const safePath = window.MathBankSafe.safeImageUrl(imagePath);
            if (!safePath) return;

            let filename = safePath.split('/').pop() || '题目配图';
            try {
                filename = decodeURIComponent(filename.split('?')[0]);
            } catch (error) { }
            filename = window.MathBankSafe.sanitizePlainText(filename);

            const badge = document.createElement('div');
            badge.className = 'parsed-card-image-badge flex items-center space-x-1 px-2 py-0.5 bg-slate-100 border rounded-full text-[9px] font-semibold text-slate-500 hover:bg-white transition-colors cursor-pointer select-none';
            const icon = document.createElement('i');
            icon.className = 'fa-solid fa-image text-slate-400';
            const label = document.createElement('span');
            label.className = 'parsed-card-image-name';
            label.title = filename;
            label.textContent = filename;
            badge.append(icon, label);
            container.appendChild(badge);
        }

        function safeDuplicateImagePaths(paths) {
            if (!Array.isArray(paths)) return [];
            return Array.from(new Set(
                paths.map(path => window.MathBankSafe.safeImageUrl(path)).filter(Boolean)
            ));
        }

        function safeDuplicateTikzAssets(assets) {
            if (!Array.isArray(assets)) return [];
            return assets.map(asset => {
                if (!asset || typeof asset !== 'object') return null;
                return {
                    id: String(asset.id || ''),
                    tikz_code: String(asset.tikz_code || ''),
                    image_path: window.MathBankSafe.safeImageUrl(asset.image_path) || '',
                    reference_image_path: window.MathBankSafe.safeImageUrl(asset.reference_image_path) || ''
                };
            }).filter(Boolean);
        }

        function safePersistedTikzAssets(assets) {
            if (!Array.isArray(assets)) return [];
            return assets.map(asset => {
                if (!asset || typeof asset !== 'object') return null;
                return {
                    id: String(asset.id || ''),
                    tikz_code: String(asset.tikz_code || ''),
                    instruction: String(asset.instruction || ''),
                    image_path: window.MathBankSafe.safeImageUrl(asset.image_path) || '',
                    reference_image_path: window.MathBankSafe.safeImageUrl(asset.reference_image_path) || ''
                };
            }).filter(Boolean);
        }

        function collectTikzAssetImagePaths(...assetGroups) {
            const paths = [];
            assetGroups.forEach(assets => {
                if (!Array.isArray(assets)) return;
                assets.forEach(asset => {
                    if (!asset || typeof asset !== 'object') return;
                    paths.push(asset.image_path, asset.reference_image_path);
                });
            });
            return safeDuplicateImagePaths(paths);
        }

        function serializeQuestionDuplicateItem(item) {
            return JSON.stringify({
                content: String(item && item.content || ''),
                answer_markdown: String(item && item.answer_markdown || ''),
                review: String(item && item.review || ''),
                question_type: String(item && item.question_type || ''),
                image_paths: Array.isArray(item && item.image_paths) ? item.image_paths : [],
                content_tikz_assets: Array.isArray(item && item.content_tikz_assets)
                    ? item.content_tikz_assets
                    : [],
                answer_tikz_assets: Array.isArray(item && item.answer_tikz_assets)
                    ? item.answer_tikz_assets
                    : [],
                tikz_code: String(item && item.tikz_code || ''),
                tikz_reference_image_path: String(item && item.tikz_reference_image_path || ''),
                exclude_id: item && item.exclude_id ? Number(item.exclude_id) : null
            });
        }

        function buildParsedQuestionDuplicateItem(index, generation = parsedQuestionsGeneration) {
            const q = parsedQuestionsData[index];
            const card = document.getElementById(`parsed-card-${index}`);
            if (!q || !card) return null;
            const contentInput = card.querySelector('.card-content-textarea');
            const answerInput = card.querySelector('.card-answer-textarea');
            const typeInput = card.querySelector('.card-qtype');
            const contentAssets = safeDuplicateTikzAssets(q.content_tikz_assets);
            const answerAssets = safeDuplicateTikzAssets(q.answer_tikz_assets);
            const legacyReference = window.MathBankSafe.safeImageUrl(q.tikz_reference_image_path) || '';
            return {
                client_key: `parsed-${generation}-${index}`,
                content: contentInput ? contentInput.value : String(q.content || ''),
                answer_markdown: answerInput ? answerInput.value : String(q.answer_markdown || ''),
                review: String(q.review || ''),
                question_type: typeInput ? typeInput.value : String(q.question_type || ''),
                image_paths: safeDuplicateImagePaths([
                    ...(Array.isArray(q.image_paths) ? q.image_paths : []),
                    ...(window.MathBankImageAssets ? window.MathBankImageAssets.collect(contentInput ? contentInput.value : q.content) : []),
                    ...(window.MathBankImageAssets ? window.MathBankImageAssets.collect(answerInput ? answerInput.value : q.answer_markdown) : []),
                    ...(window.MathBankImageAssets ? window.MathBankImageAssets.collect(q.review) : []),
                    ...collectTikzAssetImagePaths(contentAssets, answerAssets),
                    legacyReference
                ]),
                content_tikz_assets: contentAssets,
                answer_tikz_assets: answerAssets,
                tikz_code: String(q.tikz_code || ''),
                tikz_reference_image_path: legacyReference,
                // Parsed paper items are always new drafts.  An AI-provided
                // numeric `id` may be a paper question number, never a local DB id.
                exclude_id: null
            };
        }

        function buildEditorQuestionDuplicateItem(editorSession) {
            const contentInput = document.getElementById('editContent');
            const answerInput = document.getElementById('editAnswerMarkdown');
            const reviewInput = document.getElementById('editReview');
            const typeInput = document.getElementById('editQType');
            const contentAssets = typeof TikzState !== 'undefined' && Array.isArray(TikzState.contentAssets)
                ? TikzState.contentAssets
                : [];
            const answerAssets = typeof TikzState !== 'undefined' && Array.isArray(TikzState.answerAssets)
                ? TikzState.answerAssets
                : [];
            return {
                client_key: 'editor-question',
                content: contentInput ? contentInput.value : '',
                answer_markdown: answerInput ? answerInput.value : '',
                review: reviewInput ? reviewInput.value : '',
                question_type: typeInput ? typeInput.value : '',
                image_paths: safeDuplicateImagePaths([
                    ...(window.MathBankImageAssets ? window.MathBankImageAssets.collect(contentInput ? contentInput.value : '') : []),
                    ...(window.MathBankImageAssets ? window.MathBankImageAssets.collect(answerInput ? answerInput.value : '') : []),
                    ...(window.MathBankImageAssets ? window.MathBankImageAssets.collect(reviewInput ? reviewInput.value : '') : []),
                    ...(typeof uploadedImages !== 'undefined' ? uploadedImages : []),
                    ...(typeof uploadedAnswerImages !== 'undefined' ? uploadedAnswerImages : []),
                    ...(typeof TikzState !== 'undefined' ? TikzState.referencePaths() : []),
                    ...collectTikzAssetImagePaths(contentAssets, answerAssets)
                ]),
                content_tikz_assets: safeDuplicateTikzAssets(contentAssets),
                answer_tikz_assets: safeDuplicateTikzAssets(
                    answerAssets
                ),
                tikz_code: contentAssets[0] ? String(contentAssets[0].tikz_code || '') : '',
                tikz_reference_image_path: contentAssets[0]
                    ? (window.MathBankSafe.safeImageUrl(contentAssets[0].reference_image_path) || '')
                    : '',
                exclude_id: editorSession && editorSession.questionId ? editorSession.questionId : null
            };
        }

        async function requestQuestionDuplicateCheck(items) {
            const controller = new AbortController();
            const timeoutId = setTimeout(() => controller.abort(), MathBankTimeouts.QUERY_MS);
            let response;
            try {
                response = await fetch('/api/questions/check-duplicates', {
                    method: 'POST',
                    headers: {
                        'Content-Type': 'application/json',
                        'X-Local-Token': localStorage.getItem('local_token') || ''
                    },
                    body: JSON.stringify({ items: items, max_candidates: 5 }),
                    signal: controller.signal
                });
            } catch (error) {
                if (error && error.name === 'AbortError') {
                    throw new Error(`查重超时（${MathBankTimeouts.QUERY_MS / 1000} 秒）`);
                }
                throw error;
            } finally {
                clearTimeout(timeoutId);
            }
            if (response.ok === false) {
                let message = `HTTP ${response.status}`;
                try {
                    const errorData = await response.json();
                    message = errorData.detail || errorData.message || message;
                } catch (error) { }
                const requestError = new Error(message);
                requestError.httpStatus = response.status;
                requestError.isValidationError = response.status >= 400 && response.status < 500;
                throw requestError;
            }
            const data = await response.json();
            if (!data || (data.status && data.status !== 'success')) {
                throw new Error((data && (data.detail || data.message)) || '查重服务返回了无效结果');
            }
            if (!Array.isArray(data.items)) {
                throw new Error('查重服务未返回题目结果');
            }
            return data;
        }

        function duplicateBatchMatchCount(result) {
            if (!result) return 0;
            if (Array.isArray(result.batch_matches)) return result.batch_matches.length;
            const count = Number(result.batch_matches || 0);
            return Number.isFinite(count) ? Math.max(0, count) : 0;
        }

        function duplicateResultHasSignal(result) {
            if (!result) return false;
            const level = String(result.level || '').toLowerCase();
            const clearLevels = new Set(['', 'none', 'clear', 'unique', 'no_match']);
            return !clearLevels.has(level) ||
                (Array.isArray(result.candidates) && result.candidates.length > 0) ||
                duplicateBatchMatchCount(result) > 0 ||
                result.needs_visual_review === true;
        }

        function duplicateResultIsExact(result) {
            const level = String(result && result.level || '').toLowerCase();
            return level.includes('exact') || level === 'duplicate' || level === 'same';
        }

        function duplicateResultBadge(result) {
            if (!duplicateResultHasSignal(result)) {
                return {
                    text: '未发现重复',
                    className: 'card-duplicate-badge hidden min-h-11 px-3 text-[9px] font-semibold rounded border focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-amber-400'
                };
            }
            if (duplicateResultIsExact(result)) {
                return {
                    text: '疑似已收录',
                    className: 'card-duplicate-badge min-h-11 px-3 text-[9px] font-semibold rounded border border-rose-200 bg-rose-50 text-rose-700 hover:bg-rose-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-rose-400 dark:border-rose-500/40 dark:bg-rose-500/15 dark:text-rose-200 dark:hover:bg-rose-500/25'
                };
            }
            if (result && result.needs_visual_review) {
                return {
                    text: '配图待核对',
                    className: 'card-duplicate-badge min-h-11 px-3 text-[9px] font-semibold rounded border border-amber-200 bg-amber-50 text-amber-700 hover:bg-amber-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-amber-400 dark:border-amber-500/40 dark:bg-amber-500/15 dark:text-amber-200 dark:hover:bg-amber-500/25'
                };
            }
            return {
                text: '可能重复',
                className: 'card-duplicate-badge min-h-11 px-3 text-[9px] font-semibold rounded border border-amber-200 bg-amber-50 text-amber-700 hover:bg-amber-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-amber-400 dark:border-amber-500/40 dark:bg-amber-500/15 dark:text-amber-200 dark:hover:bg-amber-500/25'
            };
        }

        function updateParsedDuplicateBadge(index) {
            const card = document.getElementById(`parsed-card-${index}`);
            if (!card) return;
            const badge = card.querySelector('.card-duplicate-badge');
            if (!badge) return;
            const result = parsedDuplicateResults.get(index);
            if (!result) {
                const isChecking = parsedDuplicateCheckStatus === 'checking';
                badge.textContent = isChecking ? '查重中' : '';
                badge.className = isChecking
                    ? 'card-duplicate-badge min-h-11 px-3 text-[9px] font-semibold rounded border border-slate-200 bg-slate-50 text-slate-500 dark:border-slate-600 dark:bg-slate-800 dark:text-slate-300'
                    : 'card-duplicate-badge hidden min-h-11 px-3 text-[9px] font-semibold rounded border focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-amber-400';
                badge.disabled = isChecking;
                badge.setAttribute('aria-busy', isChecking ? 'true' : 'false');
                badge.setAttribute('aria-label', isChecking ? '正在查重' : '');
                return;
            }
            const presentation = duplicateResultBadge(result);
            badge.textContent = presentation.text;
            badge.className = presentation.className;
            badge.disabled = false;
            badge.setAttribute('aria-busy', 'false');
            badge.setAttribute('aria-label', `${presentation.text}，点击查看查重依据`);
        }

        function updateParsedDuplicateSummary() {
            const summary = document.getElementById('parsedDuplicateSummary');
            const textNode = document.getElementById('parsedDuplicateSummaryText');
            const icon = document.getElementById('parsedDuplicateSummaryIcon');
            if (!summary || !textNode || !icon) return;

            if (!parsedDuplicateSummaryVisible) {
                summary.classList.add('hidden');
                summary.classList.remove('flex');
                return;
            }

            summary.classList.remove('hidden');
            summary.classList.add('flex');
            if (parsedQuestionsData.length === 0) {
                summary.classList.add('hidden');
                summary.classList.remove('flex');
                return;
            }
            if (parsedDuplicateCheckStatus === 'checking') {
                textNode.textContent = '正在为本批题目查重…';
                icon.className = 'fa-solid fa-spinner animate-spin text-slate-500';
                return;
            }
            if (parsedDuplicateCheckStatus === 'error') {
                textNode.textContent = '本次查重未完成；如继续保存，请稍后人工核对。';
                icon.className = 'fa-solid fa-triangle-exclamation text-amber-600';
                return;
            }
            if (parsedDuplicateCheckStatus === 'idle' || parsedDuplicateCheckStatus === 'stale') {
                textNode.textContent = parsedDuplicateCheckStatus === 'stale'
                    ? '题目已编辑，查重结果已失效；导入前将重新检查。'
                    : '等待查重。';
                icon.className = 'fa-solid fa-magnifying-glass text-slate-500';
                return;
            }

            let exactCount = 0;
            let possibleCount = 0;
            let clearCount = 0;
            parsedDuplicateResults.forEach(result => {
                if (!duplicateResultHasSignal(result)) clearCount += 1;
                else if (duplicateResultIsExact(result)) exactCount += 1;
                else possibleCount += 1;
            });
            let coverageNote = '';
            let completionLabel = '查重完成';
            let clearLabel = '未发现重复';
            if (parsedDuplicateIndexStatus && parsedDuplicateIndexStatus.ready === false) {
                const coverage = Number(parsedDuplicateIndexStatus.coverage || 0);
                const warning = String(parsedDuplicateIndexStatus.warning || '');
                const coveragePercent = Math.min(99, Math.floor(coverage * (coverage <= 1 ? 100 : 1)));
                coverageNote = warning
                    ? ` · ${warning}`
                    : ` · 索引覆盖 ${coveragePercent}%`;
                completionLabel = '查重完成（结果可能不完整）';
                clearLabel = '当前覆盖内未发现重复';
            }
            textNode.textContent = `${completionLabel}：疑似已收录 ${exactCount} 题，可能重复 ${possibleCount} 题，${clearLabel} ${clearCount} 题${coverageNote}`;
            icon.className = exactCount || possibleCount
                ? 'fa-solid fa-code-compare text-amber-600'
                : 'fa-solid fa-circle-check text-emerald-600';
        }

        function resetParsedDuplicateCheckState() {
            parsedDuplicateCheckSerial += 1;
            parsedDuplicateResults.clear();
            parsedDuplicateSnapshots.clear();
            parsedDuplicateCheckStatus = 'idle';
            parsedDuplicateIndexStatus = null;
            parsedDuplicateSummaryVisible = false;
            parsedDuplicateActiveIndices = [];
            const summary = document.getElementById('parsedDuplicateSummary');
            if (summary) {
                summary.classList.add('hidden');
                summary.classList.remove('flex');
            }
        }

        function invalidateParsedDuplicateCheck(index) {
            const hadVisibleCheck = parsedDuplicateCheckStatus !== 'idle' ||
                parsedDuplicateResults.size > 0 || parsedDuplicateSnapshots.size > 0;
            if (!hadVisibleCheck) return;
            parsedDuplicateCheckSerial += 1;
            parsedDuplicateResults.delete(index);
            parsedDuplicateSnapshots.delete(index);
            parsedDuplicateCheckStatus = 'stale';
            const affectedIndices = parsedDuplicateActiveIndices.length
                ? parsedDuplicateActiveIndices.slice()
                : [index];
            parsedDuplicateActiveIndices = [];
            affectedIndices.forEach(updateParsedDuplicateBadge);
            updateParsedDuplicateSummary();
        }

        async function precheckParsedQuestionDuplicates(options = {}) {
            const generation = parsedQuestionsGeneration;
            const showSummary = options.showSummary !== false;
            const indices = Array.isArray(options.indices)
                ? options.indices.slice()
                : parsedQuestionsData.map((q, index) => q && !q.saved ? index : -1).filter(index => index >= 0);
            const items = [];
            const localSnapshots = new Map();
            indices.forEach(index => {
                const item = buildParsedQuestionDuplicateItem(index, generation);
                if (!item) return;
                items.push(item);
                localSnapshots.set(index, serializeQuestionDuplicateItem(item));
            });
            if (items.length === 0) {
                return { ok: true, generation: generation, results: new Map() };
            }
            if (items.length > 500) {
                const error = new Error('单次最多查重 500 道题，请分批勾选');
                error.isValidationError = true;
                if (options.notifyFailure !== false) showToast(error.message, 'warning');
                return { ok: false, invalid: true, error: error, generation: generation };
            }

            const checkedIndexSet = new Set(indices);
            Array.from(parsedDuplicateResults.keys()).forEach(previousIndex => {
                if (checkedIndexSet.has(previousIndex)) return;
                const previousCard = document.getElementById(`parsed-card-${previousIndex}`);
                const previousBadge = previousCard && previousCard.querySelector('.card-duplicate-badge');
                if (previousBadge) {
                    previousBadge.textContent = '';
                    previousBadge.className = 'card-duplicate-badge hidden min-h-11 px-3 text-[9px] font-semibold rounded border focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-amber-400';
                    previousBadge.disabled = false;
                    previousBadge.setAttribute('aria-busy', 'false');
                    previousBadge.setAttribute('aria-label', '');
                }
            });
            parsedDuplicateResults.clear();
            parsedDuplicateSnapshots.clear();
            const requestSerial = ++parsedDuplicateCheckSerial;
            parsedDuplicateCheckStatus = 'checking';
            parsedDuplicateSummaryVisible = showSummary;
            parsedDuplicateActiveIndices = indices.slice();
            indices.forEach(updateParsedDuplicateBadge);
            updateParsedDuplicateSummary();

            try {
                const data = await requestQuestionDuplicateCheck(items);
                if (generation !== parsedQuestionsGeneration || requestSerial !== parsedDuplicateCheckSerial) {
                    return { ok: false, stale: true, generation: generation };
                }
                const currentItems = new Map();
                indices.forEach(index => {
                    const current = buildParsedQuestionDuplicateItem(index, generation);
                    if (current) currentItems.set(index, serializeQuestionDuplicateItem(current));
                });
                const snapshotsAreCurrent = indices.every(index =>
                    currentItems.get(index) === localSnapshots.get(index)
                );
                if (!snapshotsAreCurrent) {
                    parsedDuplicateCheckStatus = 'stale';
                    parsedDuplicateActiveIndices = [];
                    indices.forEach(updateParsedDuplicateBadge);
                    if (showSummary) updateParsedDuplicateSummary();
                    return { ok: false, stale: true, generation: generation };
                }

                const responseByKey = new Map(data.items.map(item => [String(item.client_key), item]));
                if (items.some(item => !responseByKey.has(String(item.client_key)))) {
                    throw new Error('查重结果与本批题目无法一一对应');
                }
                const currentResults = new Map();
                items.forEach(item => {
                    const index = Number(String(item.client_key).split('-').pop());
                    const result = responseByKey.get(String(item.client_key));
                    parsedDuplicateResults.set(index, result);
                    parsedDuplicateSnapshots.set(index, localSnapshots.get(index));
                    currentResults.set(index, result);
                    updateParsedDuplicateBadge(index);
                });
                parsedDuplicateCheckStatus = 'ready';
                parsedDuplicateIndexStatus = data.index || null;
                parsedDuplicateActiveIndices = [];
                if (showSummary) updateParsedDuplicateSummary();
                if (!showSummary && data.index && data.index.ready === false) {
                    const coverage = Math.min(99, Math.floor(Number(data.index.coverage || 0) * 100));
                    const warning = String(data.index.warning || '');
                    showToast(warning || `查重索引仍在构建，当前覆盖约 ${coverage}% 题库。`, 'warning');
                }
                return { ok: true, generation: generation, results: currentResults, index: data.index || null };
            } catch (error) {
                if (generation !== parsedQuestionsGeneration || requestSerial !== parsedDuplicateCheckSerial) {
                    return { ok: false, stale: true, generation: generation };
                }
                parsedDuplicateCheckStatus = 'error';
                parsedDuplicateActiveIndices = [];
                indices.forEach(updateParsedDuplicateBadge);
                if (showSummary) updateParsedDuplicateSummary();
                if (options.notifyFailure !== false) {
                    const message = error && error.isValidationError
                        ? `查重请求内容无效：${error.message}。请修正后重试。`
                        : `查重暂不可用：${error.message}。本次仍可继续导入。`;
                    showToast(message, 'warning');
                }
                return {
                    ok: false,
                    invalid: Boolean(error && error.isValidationError),
                    error: error,
                    generation: generation
                };
            }
        }

        function duplicateReasonLabel(reason) {
            const labels = {
                EXACT_CONTENT: '题干规范化后完全一致',
                EXACT_TEXT: '题干规范化后完全一致',
                SAFE_NORMALIZATION_ONLY: '差异仅来自空格或排版写法',
                HIGH_TEXT_SIMILARITY: '题干文本高度相似',
                SAME_MATH_STRUCTURE: '数学结构高度相似',
                SAME_IMAGES: '可见配图一致',
                IMAGE_REVIEW_REQUIRED: '配图仍需人工核对',
                VISUAL_SIGNATURE_PENDING: '配图指纹尚未完整，需人工核对',
                FIGURE_EXACT: '可见配图一致',
                FIGURE_DIFF: '题干相似，但可见配图不同',
                TIKZ_DIFF: '题干相似，但 TikZ 图形不同',
                TYPE_DIFF: '题型不同',
                OPTION_ORDER_CHANGED: '选项顺序已变化',
                CRITICAL_MATH_DIFF: '数字、符号或数学条件不同',
                CRITICAL_MATH_MATCH: '关键数学条件一致',
                NUMBER_CHANGED: '数字或区间端点不同，可能是变式题',
                RELATION_CHANGED: '等号或不等号等关系符不同',
                QUANTIFIER_CHANGED: '任意、存在等量词条件不同',
                VARIABLE_CHANGED: '变量或几何对象名称不同',
                OPERATOR_CHANGED: '运算符或幂、下标结构不同',
                MATH_STRUCTURE_CHANGED: '关键数学结构不同',
                OPTION_COUNT_DIFF: '选项数量不同',
                FIGURE_MISSING: '其中一题缺少可见配图',
                FIGURE_COUNT_DIFF: '可见配图数量不同',
                ANSWER_DIFF: '题干疑似相同，但答案或解析不同',
                BATCH_EXACT: '与本批其他题目完全一致',
                BATCH_SIMILAR: '与本批其他题目高度相似'
            };
            return labels[String(reason || '')] || window.MathBankSafe.sanitizePlainText(String(reason || ''));
        }

        function resetParsedDuplicateCandidateRendering() {
            parsedDuplicateCandidateRenderGeneration += 1;
            if (parsedDuplicateCandidateObserver) {
                parsedDuplicateCandidateObserver.disconnect();
                parsedDuplicateCandidateObserver = null;
            }
            parsedDuplicateCandidateRenderJobs = new WeakMap();
            parsedDuplicateCandidateFallbackQueue = [];
            parsedDuplicateCandidateFallbackFrame = null;
        }

        function drainParsedDuplicateCandidateFallbackQueue(generation) {
            if (generation !== parsedDuplicateCandidateRenderGeneration) return;
            parsedDuplicateCandidateFallbackFrame = null;
            const job = parsedDuplicateCandidateFallbackQueue.shift();
            if (job) job();
            if (parsedDuplicateCandidateFallbackQueue.length > 0) {
                parsedDuplicateCandidateFallbackFrame = window.requestAnimationFrame(() => {
                    drainParsedDuplicateCandidateFallbackQueue(generation);
                });
            }
        }

        function prepareParsedDuplicateCandidateRendering(root) {
            resetParsedDuplicateCandidateRendering();
            if (typeof window.IntersectionObserver !== 'function') return;
            const observer = new window.IntersectionObserver(entries => {
                entries.forEach(entry => {
                    if (!entry.isIntersecting && entry.intersectionRatio <= 0) return;
                    observer.unobserve(entry.target);
                    const job = parsedDuplicateCandidateRenderJobs.get(entry.target);
                    parsedDuplicateCandidateRenderJobs.delete(entry.target);
                    if (job) job();
                });
            }, {
                root: root,
                rootMargin: '120px 0px'
            });
            parsedDuplicateCandidateObserver = observer;
        }

        function scheduleParsedDuplicateCandidateRender(container, text) {
            if (!container) return;
            const generation = parsedDuplicateCandidateRenderGeneration;
            const render = () => {
                if (generation !== parsedDuplicateCandidateRenderGeneration) return;
                try {
                    window.renderQuestionPreviewContent(container, text, { includeImages: false });
                } catch (error) {
                    container.textContent = '题干渲染失败，请稍后重试。';
                } finally {
                    container.setAttribute('aria-busy', 'false');
                }
            };
            if (parsedDuplicateCandidateObserver) {
                parsedDuplicateCandidateRenderJobs.set(container, render);
                parsedDuplicateCandidateObserver.observe(container);
                return;
            }
            parsedDuplicateCandidateFallbackQueue.push(render);
            if (parsedDuplicateCandidateFallbackFrame === null) {
                parsedDuplicateCandidateFallbackFrame = window.requestAnimationFrame(() => {
                    drainParsedDuplicateCandidateFallbackQueue(generation);
                });
            }
        }

        function appendDuplicateCandidate(container, candidate) {
            if (!candidate || typeof candidate !== 'object') return;
            const row = document.createElement('div');
            row.className = 'rounded-xl border border-slate-200 bg-white p-3 dark:border-slate-700 dark:bg-slate-900/80';
            const title = document.createElement('div');
            title.className = 'flex flex-wrap items-center gap-2 text-[10px] font-bold text-slate-600 dark:text-slate-200';
            const seq = candidate.seq_num || candidate.id || '?';
            const source = window.MathBankSafe.sanitizePlainText(String(candidate.source || '来源未标注'));
            title.textContent = `已收录 #${seq} · ${source} · 相似度 ${Math.round(Number(candidate.score || 0) * 100)}%`;
            row.appendChild(title);
            if (candidate.content_truncated) {
                const details = document.createElement('details');
                details.className = 'mt-2 rounded-lg border border-slate-200 p-2 dark:border-slate-700';
                const summary = document.createElement('summary');
                summary.className = 'min-h-11 cursor-pointer py-3 text-[10px] font-bold text-brand-600 dark:text-brand-200';
                summary.textContent = '点击加载并渲染完整题干';
                const fullContent = document.createElement('div');
                fullContent.className = 'mt-2 break-words text-[11px] leading-5 text-slate-700 dark:text-slate-200';
                fullContent.textContent = '展开后加载完整题干…';
                let mathRendered = false;
                details.addEventListener('toggle', async () => {
                    if (!details.open || mathRendered) return;
                    mathRendered = true;
                    try {
                        if (!candidate.id) throw new Error('候选题标识缺失');
                        const response = await fetch(`/api/questions/${Number(candidate.id)}`);
                        if (!response.ok) throw new Error(`HTTP ${response.status}`);
                        const fullQuestion = await response.json();
                        window.renderQuestionPreviewContent(
                            fullContent,
                            String(fullQuestion.content || ''),
                            { includeImages: false }
                        );
                    } catch (error) {
                        mathRendered = false;
                        fullContent.textContent = '完整题干加载失败，请稍后重试。';
                    }
                });
                details.append(summary, fullContent);
                row.appendChild(details);
            } else {
                const renderedContent = document.createElement('div');
                renderedContent.className = 'mt-2 break-words text-[11px] leading-5 text-slate-700 dark:text-slate-200';
                renderedContent.setAttribute('aria-busy', 'true');
                renderedContent.textContent = '进入可见区域后自动渲染题干…';
                scheduleParsedDuplicateCandidateRender(
                    renderedContent,
                    String(candidate.content || '')
                );
                row.appendChild(renderedContent);
            }
            const imagePaths = Array.isArray(candidate.image_paths)
                ? candidate.image_paths.map(path => window.MathBankSafe.safeImageUrl(path)).filter(Boolean)
                : [];
            if (imagePaths.length) {
                const imageStrip = document.createElement('div');
                imageStrip.className = 'mt-3 flex flex-wrap gap-2';
                imagePaths.slice(0, 4).forEach((path, imageIndex) => {
                    const imageButton = document.createElement('button');
                    imageButton.type = 'button';
                    imageButton.className = 'flex min-h-11 min-w-11 items-center justify-center rounded-lg focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand-500';
                    imageButton.setAttribute('aria-label', `放大查看已收录候选题配图 ${imageIndex + 1}`);
                    const image = document.createElement('img');
                    image.src = path;
                    image.alt = '已收录候选题配图';
                    image.loading = 'lazy';
                    image.decoding = 'async';
                    image.setAttribute('data-safe-image-open', 'true');
                    image.className = 'h-20 w-24 rounded-lg border border-slate-200 bg-white object-contain dark:border-slate-700 dark:bg-slate-950';
                    imageButton.appendChild(image);
                    imageButton.addEventListener('click', event => {
                        if (event.target === imageButton) image.click();
                    });
                    imageStrip.appendChild(imageButton);
                });
                row.appendChild(imageStrip);
            }
            const reasons = Array.isArray(candidate.reasons) ? candidate.reasons.filter(Boolean) : [];
            if (reasons.length) {
                const reasonText = document.createElement('p');
                reasonText.className = 'mt-2 text-[9px] font-semibold text-amber-700 dark:text-amber-200';
                reasonText.textContent = reasons.map(duplicateReasonLabel).join(' · ');
                row.appendChild(reasonText);
            }
            container.appendChild(row);
        }

        function renderParsedDuplicateReview(entries, mode = 'inspect') {
            const list = document.getElementById('parsedDuplicateReviewList');
            if (!list) return;
            prepareParsedDuplicateCandidateRendering(list);
            list.textContent = '';
            entries.forEach(entry => {
                const section = document.createElement('section');
                section.className = 'rounded-2xl border border-amber-200/80 bg-amber-50/50 p-4 dark:border-amber-500/35 dark:bg-amber-500/10';
                const heading = document.createElement('h4');
                heading.className = 'text-xs font-bold text-slate-800 dark:text-slate-100';
                heading.textContent = entry.label;
                section.appendChild(heading);
                if (mode === 'batch' && Number.isInteger(entry.index)) {
                    const choice = document.createElement('label');
                    choice.className = 'flex min-h-11 cursor-pointer items-center gap-2 text-xs font-semibold text-amber-800 dark:text-amber-200';
                    const checkbox = document.createElement('input');
                    checkbox.type = 'checkbox';
                    checkbox.className = 'duplicate-keep-checkbox h-4 w-4';
                    checkbox.dataset.questionIndex = String(entry.index);
                    const caption = document.createElement('span');
                    caption.textContent = '保留并导入这道题';
                    choice.append(checkbox, caption);
                    section.appendChild(choice);
                    const draft = document.createElement('div');
                    draft.className = 'duplicate-current-question mb-2 break-words text-xs leading-6';
                    section.appendChild(draft);
                    const card = document.getElementById(`parsed-card-${entry.index}`);
                    const text = card?.querySelector('.card-content-textarea')?.value || parsedQuestionsData[entry.index]?.content || '';
                    window.renderQuestionPreviewContent(draft, text, { includeImages: true });
                }

                const result = entry.result || {};
                const candidates = Array.isArray(result.candidates) ? result.candidates : [];
                const batchMatches = Array.isArray(result.batch_matches) ? result.batch_matches : [];
                const meta = document.createElement('p');
                meta.className = 'mt-1 text-[10px] leading-5 text-slate-600 dark:text-slate-300';
                const visualNote = result.needs_visual_review ? '；配图需人工核对' : '';
                meta.textContent = `题库候选 ${candidates.length} 道，本批重复 ${batchMatches.length || duplicateBatchMatchCount(result)} 道${visualNote}`;
                section.appendChild(meta);

                candidates.forEach(candidate => appendDuplicateCandidate(section, candidate));
                batchMatches.forEach(match => {
                    const note = document.createElement('p');
                    note.className = 'mt-2 rounded-lg border border-indigo-100 bg-indigo-50 px-3 py-2 text-[10px] font-semibold text-indigo-700 dark:border-indigo-500/30 dark:bg-indigo-500/10 dark:text-indigo-200';
                    let targetLabel = '本批另一道题';
                    const targetKey = typeof match === 'string'
                        ? match
                        : String(match.client_key || match.other_client_key || '');
                    const targetIndex = Number(targetKey.split('-').pop());
                    if (Number.isInteger(targetIndex) && targetIndex >= 0) {
                        targetLabel = `本批第 ${targetIndex + 1} 题`;
                    }
                    note.textContent = `与${targetLabel}疑似重复，请一并核对。`;
                    section.appendChild(note);
                });
                list.appendChild(section);
            });
        }

        function openParsedDuplicateReviewModal(entries, mode = 'batch') {
            const modal = document.getElementById('parsedDuplicateReviewModal');
            if (!modal) return Promise.resolve('review');
            if (parsedDuplicateReviewResolver) {
                parsedDuplicateReviewResolver('review');
                parsedDuplicateReviewResolver = null;
            }
            renderParsedDuplicateReview(entries, mode);
            if (modal) modal.dataset.reviewMode = mode;
            const title = document.getElementById('parsedDuplicateReviewTitle');
            const returnBtn = document.getElementById('duplicateReviewReturnBtn');
            const skipBtn = document.getElementById('duplicateReviewSkipBtn');
            const independentBtn = document.getElementById('duplicateReviewIndependentBtn');
            if (title) title.textContent = mode === 'inspect' ? '查重依据' : '发现疑似已收录题目';
            if (returnBtn) returnBtn.textContent = mode === 'inspect' ? '关闭' : '返回审查';
            if (skipBtn) skipBtn.classList.toggle('hidden', mode !== 'batch');
            if (independentBtn) {
                independentBtn.classList.toggle('hidden', mode === 'inspect');
                independentBtn.textContent = mode === 'single' ? '仍作为独立题保存' : '导入勾选题目及其余非重复题';
            }

            modal.classList.remove('hidden');
            modal.classList.add('flex');
            modal.setAttribute('aria-hidden', 'false');
            window.MathBankModal.open(modal, {
                onEscape: () => closeParsedDuplicateReviewModal('review')
            });
            setTimeout(() => {
                modal.classList.remove('opacity-0');
                const surface = modal.querySelector('[data-modal-surface]');
                if (surface) {
                    surface.classList.remove('scale-95');
                    surface.classList.add('scale-100');
                }
            }, 20);
            return new Promise(resolve => {
                parsedDuplicateReviewResolver = resolve;
            });
        }

        function closeParsedDuplicateReviewModal(action = 'review') {
            const modal = document.getElementById('parsedDuplicateReviewModal');
            if (action === 'independent' && modal?.dataset.reviewMode === 'batch') {
                action = { action: 'selected', indices: Array.from(modal.querySelectorAll('.duplicate-keep-checkbox:checked'))
                    .map(input => Number(input.dataset.questionIndex)).filter(Number.isInteger) };
            }
            resetParsedDuplicateCandidateRendering();
            if (modal && !modal.classList.contains('hidden')) {
                window.MathBankModal.close(modal);
                modal.classList.add('opacity-0');
                modal.setAttribute('aria-hidden', 'true');
                const surface = modal.querySelector('[data-modal-surface]');
                if (surface) {
                    surface.classList.remove('scale-100');
                    surface.classList.add('scale-95');
                }
                setTimeout(() => {
                    modal.classList.add('hidden');
                    modal.classList.remove('flex');
                }, 200);
            }
            const resolve = parsedDuplicateReviewResolver;
            parsedDuplicateReviewResolver = null;
            if (resolve) resolve(action);
        }

        function parsedDuplicateReviewEntries(indices, results = parsedDuplicateResults) {
            return indices.map(index => ({
                index,
                label: `拆解结果第 ${index + 1} 题`,
                result: results.get(index) || parsedDuplicateResults.get(index) || {}
            }));
        }

        function openParsedDuplicateReview(index) {
            const result = parsedDuplicateResults.get(index);
            if (!result) return;
            openParsedDuplicateReviewModal(parsedDuplicateReviewEntries([index]), 'inspect');
        }

        function applySaveTimeDuplicateConflict(index, data) {
            const candidates = Array.isArray(data && data.candidates)
                ? data.candidates.map(candidate => ({
                    ...candidate,
                    level: 'exact',
                    score: 1,
                    reasons: ['EXACT_TEXT'],
                    needs_visual_review: true
                }))
                : [];
            const result = {
                client_key: `save-conflict-${index}`,
                snapshot_hash: String(data && data.snapshot_hash || ''),
                level: 'exact',
                candidates: candidates,
                batch_matches: [],
                needs_visual_review: true
            };
            parsedDuplicateResults.set(index, result);
            const currentItem = buildParsedQuestionDuplicateItem(index, parsedQuestionsGeneration);
            if (currentItem) {
                parsedDuplicateSnapshots.set(index, serializeQuestionDuplicateItem(currentItem));
            }
            parsedDuplicateCheckStatus = 'ready';
            parsedDuplicateSummaryVisible = true;
            updateParsedDuplicateBadge(index);
            updateParsedDuplicateSummary();
            return result;
        }

        function focusFirstParsedDuplicate(indices) {
            const firstIndex = indices[0];
            const card = document.getElementById(`parsed-card-${firstIndex}`);
            if (!card) return;
            card.scrollIntoView({ behavior: 'smooth', block: 'center' });
            card.classList.add('ring-2', 'ring-amber-400');
            setTimeout(() => card.classList.remove('ring-2', 'ring-amber-400'), 2200);
            const badge = card.querySelector('.card-duplicate-badge');
            if (badge) badge.focus({ preventScroll: true });
        }

        async function checkEditorDuplicateBeforeSave(editorSession) {
            const item = buildEditorQuestionDuplicateItem(editorSession);
            const localSnapshot = serializeQuestionDuplicateItem(item);
            try {
                const data = await requestQuestionDuplicateCheck([item]);
                const result = data.items.find(entry => String(entry.client_key) === item.client_key);
                if (!result) throw new Error('查重结果与当前题目无法对应');
                if (data.index && data.index.ready === false) {
                    const coverage = Math.min(99, Math.floor(Number(data.index.coverage || 0) * 100));
                    const warning = String(data.index.warning || '');
                    showToast(warning || `查重索引仍在构建，当前覆盖约 ${coverage}% 题库。`, 'warning');
                }
                let duplicateOverride = '';
                if (duplicateResultHasSignal(result)) {
                    const action = await openParsedDuplicateReviewModal([{
                        label: editorSession && editorSession.questionId ? '当前编辑题目' : '当前待录入题目',
                        result: result
                    }], 'single');
                    if (action !== 'independent') {
                        return { allowed: false, localSnapshot: localSnapshot };
                    }
                    duplicateOverride = 'independent';
                }
                const currentSnapshot = serializeQuestionDuplicateItem(
                    buildEditorQuestionDuplicateItem(editorSession)
                );
                if (currentSnapshot !== localSnapshot) {
                    showToast('题目在查重期间已发生变化，请重新保存以再次查重。', 'info');
                    return { allowed: false, localSnapshot: localSnapshot };
                }
                return {
                    allowed: true,
                    localSnapshot: localSnapshot,
                    duplicateOverride: duplicateOverride,
                    duplicateSnapshotHash: String(result.snapshot_hash || '')
                };
            } catch (error) {
                if (error && error.isValidationError) {
                    showToast(`查重请求内容无效：${error.message}。请修正后重试。`, 'warning');
                    return { allowed: false, checkFailed: true, localSnapshot: localSnapshot };
                }
                showToast(`查重暂不可用：${error.message}。本次将继续保存，请稍后人工核对。`, 'warning');
                return { allowed: true, checkFailed: true, localSnapshot: localSnapshot };
            }
        }

        function renderParsedKnowledgePoints(card, question, index) {
            const host = card.querySelector('.card-knowledge-points');
            if (!host) return;
            const labels = KnowledgePointState.normalize(question.knowledge_points);
            const warnings = (Array.isArray(question.knowledge_point_warnings) ? question.knowledge_point_warnings : [])
                .filter(item => typeof item === 'string');
            host.hidden = false;
            const current = () => card.isConnected !== false && parsedQuestionsData[index] === question && card.__sourceQuestion === question;
            const change = callback => {
                if (!current()) return;
                question.knowledge_points = callback(KnowledgePointState.normalize(question.knowledge_points));
                renderParsedKnowledgePoints(card, question, index);
                updateParsedSavedState(index);
                window.MathBankDocumentImportSession?.saveSoon();
            };
            let rows = host.querySelector('.mb-kp-card-rows');
            if (!rows) {
                const heading = knowledgePointNode('div', '', 'mb-kp-card-heading');
                const toggle = knowledgePointButton('选择知识点', () => openCardKnowledgePointPicker(toggle, {
                    current,
                    read: () => KnowledgePointState.normalize(question.knowledge_points),
                    write: value => { change(() => value); renderKnowledgePointPicker('import'); },
                    stem: () => card.querySelector('.card-content-textarea').value,
                    location: () => {
                        const values = parsedClassificationValues(card, question);
                        return {compulsory:values.category_compulsory, chapter:values.category_chapter, knowledge:values.category_knowledge};
                    }
                }));
                toggle.setAttribute('aria-haspopup','dialog');
                heading.append(knowledgePointNode('strong', '知识点分类'), toggle);
                rows = knowledgePointNode('div', '', 'mb-kp-card-rows');
                host.append(heading, rows);
            }
            rows.replaceChildren();
            labels.forEach(item => {
                const row = knowledgePointNode('div', '', 'flex flex-wrap items-center gap-2 text-[11px]');
                row.append(knowledgePointNode('span', item.name || item.code));
                const role = document.createElement('select'); role.className = 'glass-select text-[11px]';
                role.setAttribute('aria-label', (item.name || item.code) + '考查作用');
                [['main', '主要考查'], ['auxiliary', '辅助涉及']].forEach(([value, text]) => {
                    const option = knowledgePointNode('option', text); option.value = value; role.append(option);
                });
                role.value = item.role; role.addEventListener('change', () => change(items =>
                    items.map(point => point.code === item.code ? {...point, role: role.value} : point)));
                row.append(role);
                row.append(knowledgePointButton('移除', () => change(items => items.filter(point => point.code !== item.code))));
                if (item.evidence || item.reason) {
                    const details = document.createElement('details'); details.className = 'w-full text-slate-500';
                    details.append(knowledgePointNode('summary', '查看依据'));
                    if (typeof item.evidence === 'string') details.append(knowledgePointNode('p', item.evidence));
                    if (typeof item.reason === 'string') details.append(knowledgePointNode('p', item.reason));
                    row.append(details);
                }
                rows.append(row);
            });
            // A rejected extra suggestion does not require a teacher decision
            // when the card already has a grounded main point. Keep missing
            // coverage and cards without a main point visible.
            const discarded = [];
            const hasMain = labels.some(item => item.role === 'main');
            warnings.forEach(message => {
                if (hasMain && /^第\d+项AI知识点建议未采用[：:]/.test(message)) discarded.push(message);
                else rows.append(knowledgePointNode('p', message, 'text-[11px] text-amber-700'));
            });
            if (discarded.length) {
                const notes = knowledgePointNode('details', '', 'card-knowledge-discarded text-[11px] text-slate-500');
                notes.append(knowledgePointNode('summary', '查看未采用的知识点建议（' + discarded.length + ' 条）', 'cursor-pointer'));
                discarded.forEach(message => notes.append(knowledgePointNode('p', message)));
                rows.append(notes);
            }
        }

        function renderParsedQuestionsList(questions) {
            window.dismissPointPicker?.('import');
            const options = arguments.length > 1 && arguments[1] ? arguments[1] : {};
            const container = document.getElementById('parsedCardsContainer');
            container.innerHTML = '';
            document.getElementById('parsedCountBadge').textContent = `共 ${questions.length} 题`;

            if (questions.length === 0) {
                const review = pdfStructureReviewState(options.diagnostics || parsedSourceReviewReport, options);
                if (review.incomplete) {
                    const notice = document.createElement('div');
                    notice.className = 'document-project-manual-notice rounded-xl border border-amber-200 bg-amber-50 p-4 text-xs text-amber-800 whitespace-pre-wrap';
                    notice.textContent = (review.localDraft ? '首次识图稿已保存，部分原文尚需在本地整理。\n' : '拆题尚未完成，识别工作稿已保留。\n') +
                        review.lines.join('\n') + (review.localDraft ? '\n可展开逐页工作稿，校对后重新整理题卡。' : '\n可展开逐页识别工作稿，校对后再选择重新分析。');
                    container.appendChild(notice);
                    if (typeof updateSelectedCount === 'function') updateSelectedCount();
                    return;
                }
                container.innerHTML = '<div class="p-12 text-center text-slate-400 text-xs">AI 未能拆解出任何有效的题目，请检查原文是否包含清晰的题号与题目内容。</div>';
                if (typeof updateSelectedCount === 'function') updateSelectedCount();
                return;
            }

            questions.forEach((q, index) => {
                let qTypeOptionsHtml = '';
                if (window.systemMetadata && window.systemMetadata.question_types) {
                    window.systemMetadata.question_types.forEach(item => {
                        qTypeOptionsHtml += `<option value="${window.MathBankSafe.escapeAttribute(item.value)}" ${q.question_type === item.value ? 'selected' : ''}>${window.MathBankSafe.escapeText(item.label)}</option>`;
                    });
                } else {
                    qTypeOptionsHtml = `
                        <option value="single_choice" ${q.question_type === 'single_choice' ? 'selected' : ''}>单选题</option>
                        <option value="multi_choice" ${q.question_type === 'multi_choice' ? 'selected' : ''}>多选题</option>
                        <option value="fill_in_blank" ${q.question_type === 'fill_in_blank' ? 'selected' : ''}>填空题</option>
                        <option value="detailed_answer" ${q.question_type === 'detailed_answer' ? 'selected' : ''}>解答题</option>
                    `;
                }
                if (q.question_type === '') {
                    qTypeOptionsHtml = '<option value="" selected>-- 请确认题型 --</option>' + qTypeOptionsHtml;
                }

                let difficultyOptionsHtml = '';
                if (window.systemMetadata && window.systemMetadata.difficulties) {
                    window.systemMetadata.difficulties.forEach(item => {
                        difficultyOptionsHtml += `<option value="${window.MathBankSafe.escapeAttribute(item.value)}" ${q.difficulty === item.value ? 'selected' : ''}>${window.MathBankSafe.escapeText(item.label)}</option>`;
                    });
                } else {
                    difficultyOptionsHtml = `
                        <option value="easy_error" ${q.difficulty === 'easy_error' ? 'selected' : ''}>易错题</option>
                        <option value="normal" ${q.difficulty === 'normal' ? 'selected' : ''}>常规题</option>
                        <option value="challenge" ${q.difficulty === 'challenge' ? 'selected' : ''}>挑战题</option>
                        <option value="qiangji" ${q.difficulty === 'qiangji' ? 'selected' : ''}>强基题</option>
                    `;
                }
                if (q.difficulty === null) {
                    difficultyOptionsHtml = '<option value="" selected>-- 请确认难度 --</option>' + difficultyOptionsHtml;
                }

                const card = document.createElement('div');
                card.className = "import-question-card glass-card rounded-xl p-4 space-y-3 flex flex-col relative";
                card.id = `parsed-card-${index}`;
                card.__sourceQuestion = q;
                
                card.innerHTML = `
                    <!-- Card Top Configs Bar -->
                    <div class="grid grid-cols-2 sm:grid-cols-5 gap-2 border-b pb-3 shrink-0">
                        <div class="flex items-center space-x-2 select-none text-slate-700 text-xs font-bold">
                            <input type="checkbox" data-index="${index}" class="card-select-checkbox h-4 w-4 rounded border-slate-300 text-brand-600 focus:ring-brand-500 cursor-pointer transition-colors" ${q.saved ? 'disabled' : ((typeof q.document_import_selected === 'boolean' ? q.document_import_selected : q.classification_review?.required !== true) ? 'checked' : '')} onclick="event.stopPropagation()">
                            <span class="h-5 w-5 bg-brand-50 text-brand-600 rounded-full flex items-center justify-center text-[10px] font-bold border border-brand-100">${index + 1}</span>
                            <span>题型与难度</span>
                        </div>
                        <select class="card-qtype glass-select px-2 py-1.5 rounded-lg text-[10px] font-semibold">
                            ${qTypeOptionsHtml}
                        </select>
                        <select class="card-difficulty glass-select px-2 py-1.5 rounded-lg text-[10px] font-semibold">
                            ${difficultyOptionsHtml}
                        </select>
                        <input type="text" class="card-source glass-input px-2.5 py-1.5 rounded-lg text-[10px] font-semibold" placeholder="题目来源">
                        <!-- Success / Saved indicator -->
                        <div class="flex flex-wrap items-center justify-end gap-1.5">
                            <button type="button" onclick="openParsedDuplicateReview(${index})" class="card-duplicate-badge hidden min-h-11 px-3 text-[9px] font-semibold rounded border focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-amber-400"></button>
                            <span class="card-status-badge text-[10px] font-bold px-2 py-0.5 rounded ${q.saved ? 'bg-green-50 text-green-700 border border-green-200' : 'bg-slate-100 text-slate-500'}">${q.saved ? '已导入' : '待导入'}</span>
                        </div>
                    </div>

                    <!-- Curriculum linkage section -->
                    <div class="grid grid-cols-3 gap-2 border-b pb-3 shrink-0">
                        <select class="card-compulsory glass-select px-2 py-1.5 rounded-lg text-[10px] font-semibold">
                            <option value="">所有学段</option>
                        </select>
                        <select class="card-chapter glass-select px-2 py-1.5 rounded-lg text-[10px] font-semibold">
                            <option value="">所有章节</option>
                        </select>
                        <select class="card-knowledge glass-select px-2 py-1.5 rounded-lg text-[10px] font-semibold">
                            <option value="">所有小节</option>
                        </select>
                    </div>

                    <div class="card-knowledge-points rounded-lg border border-slate-200 p-3 space-y-2" aria-label="本题知识点分类"></div>

                    <!-- Body Content Split -->
                    <div class="grid grid-cols-1 md:grid-cols-2 gap-4 flex-1">
                        <!-- Left Side: Inputs -->
                        <div class="space-y-2 flex flex-col justify-start">
                            <div class="space-y-1">
                                <div class="flex items-center justify-between gap-2"><label class="text-[9px] font-bold text-slate-500 tracking-wider">题干编辑</label>${window.pdfPageImages?.length ? `<button type="button" onclick="openPdfCropModalForQuestion(${index}, {targetField:'content'})" class="text-[10px] font-semibold text-amber-700">题干截图</button>` : ''}</div>
                                <textarea class="card-content-textarea glass-input w-full h-24 p-2.5 rounded-lg font-mono text-[10px] resize-none custom-scrollbar"></textarea>
                            </div>
                            <div class="space-y-1">
                                <div class="flex items-center justify-between gap-2"><label class="text-[9px] font-bold text-slate-500 tracking-wider">答案与解析编辑</label>${window.pdfPageImages?.length ? `<button type="button" onclick="openPdfCropModalForQuestion(${index}, {targetField:'answer_markdown'})" class="text-[10px] font-semibold text-amber-700">答案截图</button>` : ''}</div>
                                <textarea class="card-answer-textarea glass-input w-full h-24 p-2.5 rounded-lg font-mono text-[10px] resize-none custom-scrollbar"></textarea>
                            </div>
                        </div>

                        <!-- Right Side: Realtime KaTeX Previews -->
                        <div class="border border-slate-200 rounded-xl bg-slate-50/60 p-3 overflow-y-auto max-h-56 space-y-2.5 text-xs font-serif leading-relaxed custom-scrollbar flex flex-col justify-start relative select-text">
                            <span class="absolute top-2 right-2 text-[8px] font-bold text-slate-400 bg-white/80 px-1.5 py-0.5 rounded border tracking-wider select-none">实时渲染</span>
                            <div class="card-content-preview border-b border-slate-200/60 pb-2 text-slate-800"></div>
                            <div class="card-answer-preview text-slate-700"></div>
                        </div>
                    </div>

                    <!-- Card Actions Footer -->
                    <div class="parsed-card-footer border-t border-slate-100 pt-3 shrink-0">
                        <div class="parsed-card-image-badges custom-scrollbar" id="card-images-badges-${index}" aria-label="本题配图文件"></div>
                        <div class="parsed-card-action-buttons">
                            ${window.pdfPageImages && window.pdfPageImages.length > 0 ? `
                                <button onclick="openPdfCropModalForQuestion(${index})" class="glass-btn text-amber-700 font-bold px-3 py-1.5 rounded-lg text-[10px] flex items-center space-x-1 shrink-0 whitespace-nowrap" title="查看 PDF 页面并拖拽框选截图">
                                    <i class="fa-solid fa-scissors"></i>
                                    <span>手动截图</span>
                                </button>
                            ` : ''}
                            <button onclick="generateSingleAnswer(${index})" class="card-solve-btn glass-btn text-indigo-700 font-bold px-3 py-1.5 rounded-lg text-[10px] flex items-center space-x-1 shrink-0" title="对本题单独调用 AI 生成详细解答与解析">
                                <i class="fa-solid fa-wand-magic-sparkles text-indigo-500"></i>
                                <span>${q.answer_markdown ? '重生成解析' : 'AI 生成解析'}</span>
                            </button>
                            <button onclick="saveParsedQuestion(${index})" class="card-save-btn px-4 py-1.5 rounded-lg text-[10px] flex items-center space-x-1 shrink-0 ${q.saved ? 'bg-emerald-50 text-emerald-700 font-bold border border-emerald-300 hover:bg-emerald-100' : 'glass-btn text-brand-700 font-bold'}">
                                <i class="fa-solid ${q.saved ? 'fa-rotate-right' : 'fa-file-arrow-up'}"></i>
                                <span>${q.saved ? '再次导入' : '导入此题'}</span>
                            </button>
                        </div>
                    </div>
                `;

                // Never interpolate AI/import values into attributes or textarea
                // HTML. Property assignment preserves LaTeX verbatim and prevents
                // attribute/textarea breakout payloads.
                card.querySelector('.card-source').value = window.MathBankSafe.sanitizePlainText(q.source || '');
                card.querySelector('.card-content-textarea').value = String(q.content || '');
                card.querySelector('.card-answer-textarea').value = String(q.answer_markdown || '');

                container.appendChild(card);
                if (q.assistant_batch_id) window.MathBankAssistantFiles?.addReviewField(card, q, index);
                renderParsedSourceReview(card, q, index);
                window.MathBankDocumentImportSession?.renderCandidate?.(card, q, index);
                setupCardCategoryLinkage(card, q);
                renderParsedKnowledgePoints(card, q, index);
                updateParsedClassificationReview(index);
                card.addEventListener('focusin', () => updateParsedClassificationReview(index));

                // Populate image badges
                const badgesContainer = document.getElementById(`card-images-badges-${index}`);
                const mappedImgs = Array.isArray(q.image_paths)
                    ? q.image_paths.map(path => window.MathBankSafe.safeImageUrl(path)).filter(Boolean)
                    : [];
                q.image_paths = Array.from(new Set(mappedImgs));
                q.image_paths.forEach(path => appendSafeImageBadge(badgesContainer, path));

                // Set up checkbox listener
                const selectCb = card.querySelector('.card-select-checkbox');
                selectCb.addEventListener('change', () => {
                    if (typeof updateSelectedCount === 'function') updateSelectedCount();
                });

                // Set up preview
                const textInput = card.querySelector('.card-content-textarea');
                const ansInput = card.querySelector('.card-answer-textarea');
                if (!window.pdfCropLastTargets) window.pdfCropLastTargets = new WeakMap();
                [[textInput, 'content'], [ansInput, 'answer_markdown']].forEach(([input, field]) => {
                    const rememberPosition = () => window.pdfCropLastTargets.set(q, {field, value: input.value,
                        start: input.selectionStart, end: input.selectionEnd});
                    for (const eventName of ['focus', 'click', 'select', 'keyup', 'input']) input.addEventListener(eventName, rememberPosition);
                });
                
                const triggerPreview = () => {
                    renderParsedCardPreview(card, textInput.value, ansInput.value);
                };
                const debouncedPreview = debounce(triggerPreview, 200);

                textInput.addEventListener('input', () => {
                    updateParsedSavedState(index);
                    invalidateParsedSourceReview(index);
                    invalidateParsedDuplicateCheck(index);
                    debouncedPreview();
                });
                ansInput.addEventListener('input', () => {
                    updateParsedSavedState(index);
                    invalidateParsedSourceReview(index);
                    invalidateParsedDuplicateCheck(index);
                    debouncedPreview();
                });
                const typeInput = card.querySelector('.card-qtype');
                if (typeInput) {
                    typeInput.addEventListener('change', () => invalidateParsedDuplicateCheck(index));
                }

                triggerPreview();
                card.addEventListener('change', () => updateParsedSavedState(index));
            });

            if (typeof updateSelectedCount === 'function') updateSelectedCount();
            if (options.saveDraft !== false) window.MathBankDocumentImportSession?.saveSoon();
        }

        function setupCardCategoryLinkage(card, q) {
            const compSelect = card.querySelector('.card-compulsory');
            const chapSelect = card.querySelector('.card-chapter');
            const knowSelect = card.querySelector('.card-knowledge');
            const preserveOutsideOption = (select, value) => {
                const opt = document.createElement('option');
                opt.value = value;
                opt.textContent = `${value}（不在当前目录）`;
                select.appendChild(opt);
            };
            const updateCompulsories = (selected = '', preserve = false) => {
                const tree = parsedClassificationCatalog();
                compSelect.innerHTML = '<option value="">-- 选择学段 --</option>';
                Object.keys(tree).forEach(c => {
                    const opt = document.createElement('option');
                    opt.value = c;
                    opt.textContent = c;
                    compSelect.appendChild(opt);
                });
                const valid = Object.prototype.hasOwnProperty.call(tree, selected);
                if (preserve && selected && !valid) preserveOutsideOption(compSelect, selected);
                compSelect.value = valid || preserve ? selected : '';
            };

            const updateChapters = (selected = '', preserve = false) => {
                const comp = compSelect.value;
                chapSelect.innerHTML = '<option value="">-- 选择章节 --</option>';
                knowSelect.innerHTML = '<option value="">-- 先选择章节 --</option>';
                knowSelect.disabled = true;
                const chapters = parsedClassificationCatalog()[comp];
                chapSelect.disabled = !chapters;
                if (chapters) {
                    Object.keys(chapters).forEach(ch => {
                        const opt = document.createElement('option');
                        opt.value = ch;
                        opt.textContent = ch;
                        chapSelect.appendChild(opt);
                    });
                }
                const valid = chapters && Object.prototype.hasOwnProperty.call(chapters, selected);
                if (preserve && selected && !valid) preserveOutsideOption(chapSelect, selected);
                chapSelect.value = valid || preserve ? selected : '';
            };

            const updateKnowledge = (selected = '', preserve = false) => {
                const comp = compSelect.value;
                const chap = chapSelect.value;
                knowSelect.innerHTML = '<option value="">-- 选择小节 (默认整章) --</option>';
                const knowledges = parsedClassificationCatalog()[comp]?.[chap];
                knowSelect.disabled = !Array.isArray(knowledges);
                if (Array.isArray(knowledges)) {
                    knowledges.forEach(k => {
                        const opt = document.createElement('option');
                        opt.value = k;
                        opt.textContent = k;
                        knowSelect.appendChild(opt);
                    });
                }
                const valid = Array.isArray(knowledges) && knowledges.includes(selected);
                if (preserve && selected && !valid) preserveOutsideOption(knowSelect, selected);
                knowSelect.value = valid || preserve ? selected : '';
            };

            const selectionChanged = () => {
                Object.assign(q, parsedClassificationValues(card, q));
                const index = parsedQuestionsData.indexOf(q);
                if (q.classification_review && index >= 0) {
                    q.classification_review.required = true;
                    if (!confirmParsedClassificationReview(index)) updateParsedClassificationReview(index);
                }
            };
            compSelect.addEventListener('change', () => {
                updateChapters();
                updateKnowledge();
                selectionChanged();
            });
            chapSelect.addEventListener('change', () => {
                updateKnowledge();
                selectionChanged();
            });
            knowSelect.addEventListener('change', selectionChanged);
            updateCompulsories(q.category_compulsory || '');
            updateChapters(q.category_chapter || '');
            updateKnowledge(q.category_knowledge || '');
            if (q.classification_review) {
                card.__classificationOptionsSignature = parsedClassificationCatalogSignature();
                // Refresh options without binding another set of listeners or
                // turning retained, now out-of-directory values into defaults.
                card.__refreshClassificationOptions = () => {
                    const values = card.__classificationOptionsSignature
                        ? parsedClassificationValues(card, q) : parsedClassificationValues(null, q);
                    updateCompulsories(values.category_compulsory, true);
                    updateChapters(values.category_chapter, true);
                    updateKnowledge(values.category_knowledge, true);
                    card.__classificationOptionsSignature = parsedClassificationCatalogSignature();
                };
            }
        }

        function renderParsedCardPreview(card, contentText, answerText) {
            const contentPrev = card.querySelector('.card-content-preview');
            const answerPrev = card.querySelector('.card-answer-preview');
            
            // Extract card index to find its image_paths dynamically
            const indexStr = card.id ? card.id.replace('parsed-card-', '') : '';
            const index = indexStr ? parseInt(indexStr) : null;
            const q = (index !== null && !isNaN(index)) ? parsedQuestionsData[index] : null;
            
            // For content
            if (!contentText.trim()) {
                contentPrev.innerHTML = '<span class="text-slate-400 italic text-[10px]">题干预览将在此实时渲染...</span>';
            } else {
                try {
                    let processedContent = contentText;
                    if (typeof window.cleanChoiceStemParentheses === 'function') {
                        processedContent = window.cleanChoiceStemParentheses(processedContent);
                    }
                    let html = parseMarkdownWithMath(processedContent, q?.image_layouts || {});
                    
                    // Lifecycle registration also contains answer/commentary images.
                    if (q && q.image_paths && q.image_paths.length > 0) {
                        const answerImagePaths = new Set(window.collectAnswerImagePaths(answerText));
                        let hasUnrenderedImage = false;
                        let imgHtml = '<div class="flex flex-wrap gap-2 mt-3 pt-2.5 border-t border-dashed border-slate-200/60">';
                        const promptImages = window.MathBankImageAssets.withoutReviewOnly(
                            q.image_paths, contentText, answerText, q.review
                        );
                        const privateReferences = new Set([q.tikz_reference_image_path,
                            ...(Array.isArray(q.content_tikz_assets) ? q.content_tikz_assets : []).map(asset => asset.reference_image_path),
                            ...(Array.isArray(q.answer_tikz_assets) ? q.answer_tikz_assets : []).map(asset => asset.reference_image_path)
                        ].map(path => window.MathBankSafe.safeImageUrl(path)).filter(Boolean));
                        promptImages.forEach(p => {
                            const safePath = window.MathBankSafe.safeImageUrl(p);
                            if (safePath && !privateReferences.has(safePath) && !answerImagePaths.has(safePath) && !html.includes(safePath)) {
                                hasUnrenderedImage = true;
                                imgHtml += `
                                    <div class="relative group border border-slate-200 rounded-lg overflow-hidden bg-white max-w-[120px] aspect-[4/3] flex items-center justify-center shadow-sm hover:shadow-sm transition-all duration-300">
                                        <img src="${window.MathBankSafe.escapeAttribute(safePath)}" class="max-h-full max-w-full object-contain cursor-zoom-in hover:scale-105 transition-transform duration-300" data-safe-image-open="true" title="点击在新标签页中查看大图">
                                    </div>`;
                            }
                        });
                        imgHtml += '</div>';
                        if (hasUnrenderedImage) {
                            html += imgHtml;
                        }
                    }
                    
                    contentPrev.innerHTML = window.MathBankSafe.sanitizeRichHtml(html);
                    contentPrev.parentElement.classList.toggle(
                        'card-image-options-preview', !!contentPrev.querySelector('.choices-has-images')
                    );
                    renderMathInElement(contentPrev, {
                        delimiters: [
                            {left: '$$', right: '$$', display: true},
                            {left: '$', right: '$', display: false},
                            {left: '\\(', right: '\\)', display: false},
                            {left: '\\[', right: '\\]', display: true}
                        ],
                        mathbankCache: true, throwOnError: false
                    });
                    if (typeof window.adaptChoicesGridLayout === 'function') {
                        window.adaptChoicesGridLayout(contentPrev);
                    }
                } catch(e) {
                    contentPrev.textContent = contentText;
                }
            }

            // For answer
            if (!answerText.trim()) {
                answerPrev.innerHTML = '<span class="text-slate-400 italic text-[10px]">解析预览将在此实时渲染...</span>';
            } else {
                try {
                    answerPrev.innerHTML = parseMarkdownWithMath(answerText, q?.image_layouts || {});
                    renderMathInElement(answerPrev, {
                        delimiters: [
                            {left: '$$', right: '$$', display: true},
                            {left: '$', right: '$', display: false},
                            {left: '\\(', right: '\\)', display: false},
                            {left: '\\[', right: '\\]', display: true}
                        ],
                        mathbankCache: true, throwOnError: false
                    });
                } catch(e) {
                    answerPrev.textContent = answerText;
                }
            }
            configureParsedPdfImageReplacement(card, q, index, contentText, answerText);
        }

        function validateParsedQuestionBeforeImport(index, options = {}) {
            const card = document.getElementById(`parsed-card-${index}`);
            const q = parsedQuestionsData[index];
            if (!card || !q) {
                options.onInvalid?.('题卡已不存在或尚未加载，请刷新题卡后重试。');
                return false;
            }
            const content = card.querySelector('.card-content-textarea')?.value.trim() || '';
            const questionType = card.querySelector('.card-qtype')?.value || '';
            const compulsory = card.querySelector('.card-compulsory')?.value || '';
            const chapter = card.querySelector('.card-chapter')?.value || '';
            // Refresh stale evidence labels without turning them into a save
            // gate. Content/category and duplicate checks remain in force.
            parsedQuestionNeedsSourceReview(index, q);
            updateParsedSourceReviewState(index);
            let message = '';
            let target = null;
            if (!content) {
                message = `第 ${index + 1} 题的题干内容不能为空！`;
                target = card.querySelector('.card-content-textarea');
            } else if (!questionType) {
                message = `请确认第 ${index + 1} 题的题型！`;
                target = card.querySelector('.card-qtype');
            } else if (q.difficulty === null && !card.querySelector('.card-difficulty')?.value) {
                message = `请选择第 ${index + 1} 题的难度，当前识图稿尚未分类！`;
                target = card.querySelector('.card-difficulty');
            } else if (parsedQuestionNeedsClassificationReview(index, q)) {
                updateParsedClassificationReview(index);
                const problem = parsedClassificationProblem(parsedClassificationValues(card, q));
                message = problem === 'catalog_pending' ? '教材目录尚未加载，请稍后再导入。'
                    : problem === 'compulsory' ? `请选择第 ${index + 1} 题在当前教材中的学段！`
                    : problem === 'chapter' ? `请选择第 ${index + 1} 题在当前教材中的所属章节！`
                    : problem === 'knowledge' ? `请重新选择第 ${index + 1} 题的小节，或按整章保留！`
                    : `请确认第 ${index + 1} 题的分类，可选择小节或按整章保留。`;
                target = problem === 'compulsory' ? card.querySelector('.card-compulsory')
                    : problem === 'chapter' ? card.querySelector('.card-chapter')
                    : problem === 'knowledge' ? card.querySelector('.card-knowledge')
                    : card.querySelector('.card-classification-confirm');
            } else if (!compulsory || !chapter) {
                message = `请选择第 ${index + 1} 题的学段与所属章节！`;
                target = !compulsory
                    ? card.querySelector('.card-compulsory')
                    : card.querySelector('.card-chapter');
            }
            if (!message) return true;
            options.onInvalid?.(message);
            if (options.notify !== false) showToast(message, 'warning');
            if (options.focus !== false && target) {
                target.scrollIntoView({ behavior: 'smooth', block: 'center' });
                target.focus();
            }
            return false;
        }

        function applyParsedAssetPathMap(rawMapping, generation, index, question) {
            if (!isParsedQuestionSaveContextCurrent(generation, index, question)
                    || !window.MathBankImageAssets) return;
            const mapping = window.MathBankImageAssets.normalizeMap(rawMapping);
            if (!Object.keys(mapping).length) return;
            const card = document.getElementById(`parsed-card-${index}`);
            if (!card) return;
            const content = card.querySelector('.card-content-textarea');
            const answer = card.querySelector('.card-answer-textarea');
            const mapped = window.MathBankImageAssets.mapRecord({
                ...question,
                content: content ? content.value : question.content,
                answer_markdown: answer ? answer.value : question.answer_markdown
            }, mapping);
            Object.assign(question, mapped);
            window.MathBankImageAssets.mapInput(content, mapping);
            window.MathBankImageAssets.mapInput(answer, mapping);
            const badges = document.getElementById(`card-images-badges-${index}`);
            if (badges) {
                badges.innerHTML = '';
                (question.image_paths || []).forEach(path => appendSafeImageBadge(badges, path));
            }
            if (typeof renderParsedCardPreview === 'function') {
                renderParsedCardPreview(card, mapped.content, mapped.answer_markdown);
            }
        }

        function captureParsedQuestionSaveSnapshot(index, q, card) {
            const field = name => String(card.querySelector(`.card-${name}`)?.value || '');
            const contentAssets = safePersistedTikzAssets(q.content_tikz_assets);
            const answerAssets = safePersistedTikzAssets(q.answer_tikz_assets);
            const duplicateItem = buildParsedQuestionDuplicateItem(index, parsedQuestionsGeneration);
            return {
                content: field('content-textarea').trim(), answer_markdown: field('answer-textarea').trim(),
                review: String(q.review || ''),
                question_type: field('qtype'), difficulty: field('difficulty'), source: field('source').trim(),
                category_compulsory: field('compulsory'), category_chapter: field('chapter'),
                category_knowledge: field('knowledge'),
                knowledge_points: KnowledgePointState.normalize(q.knowledge_points),
                sub_knowledge: typeof window.normalizeSubKnowledge === 'function' ? window.normalizeSubKnowledge(q.sub_knowledge) : [],
                image_paths: duplicateItem ? duplicateItem.image_paths : safeDuplicateImagePaths(q.image_paths),
                image_layouts: window.ImageLayoutTools?.normalize(q.image_layouts || {}) || {},
                figure_align: q.figure_align || 'right', figure_size: q.figure_size || 'auto',
                figure_align_custom: q.figure_align_custom === true,
                content_tikz_assets: contentAssets, answer_tikz_assets: answerAssets,
                tikz_code: String(contentAssets[0] ? (contentAssets[0].tikz_code || '') : (q.tikz_code || '')),
                tikz_reference_image_path: String(contentAssets[0]
                    ? (contentAssets[0].reference_image_path || '') : (q.tikz_reference_image_path || ''))
            };
        }


        function updateParsedSavedState(index) {
            const q = parsedQuestionsData[index];
            const card = document.getElementById(`parsed-card-${index}`);
            if (!q || !card || !q.savedSnapshot) return;
            const current = captureParsedQuestionSaveSnapshot(index, q, card);
            const previouslySaved = q.saved;
            q.saved = JSON.stringify(current) === JSON.stringify(q.savedSnapshot);
            q.modifiedAfterSave = !q.saved;
            Object.assign(q, current);
            const badge = card.querySelector('.card-status-badge');
            if (badge) {
                badge.textContent = q.saved ? '已导入' : '仍有修改待导入';
                badge.className = 'card-status-badge text-[10px] font-bold px-2 py-0.5 rounded border ' +
                    (q.saved ? 'text-emerald-700 border-emerald-200' : 'text-amber-700 border-amber-200');
            }
            const checkbox = card.querySelector('.card-select-checkbox');
            if (checkbox) {
                const wasDisabled = checkbox.disabled;
                checkbox.disabled = q.saved;
                if (q.saved) checkbox.checked = false;
                else if (wasDisabled) checkbox.checked = true;
                checkbox.classList.toggle('opacity-50', q.saved);
            }
            const save = card.querySelector('.card-save-btn');
            if (save && !parsedQuestionSaveInFlight.has(q)) {
                save.innerHTML = q.saved ? '<i class="fa-solid fa-rotate-right"></i> <span>再次导入</span>' : '<i class="fa-solid fa-file-arrow-up"></i> <span>导入此题</span>';
            }
            refreshDocumentResultRetention();
            window.MathBankDocumentImportSession?.saveSoon();
            if (previouslySaved !== q.saved) window.MathBankDocumentQueue?.rememberSoon?.();
            updateSelectedCount();
        }

        function saveParsedQuestion(index) {
            if (window.MathBankDocumentImportSession?.pdfReviewInProgress?.()) {
                showToast('题卡正在核验，可先校对，核验结束后入库。', 'info');
                return Promise.resolve(false);
            }
            const q = parsedQuestionsData[index];
            if (!q) return Promise.resolve(true);
            const options = arguments.length > 1 && arguments[1] ? arguments[1] : {};
            if (parsedBatchSaveInFlight && options.fromBatch !== true) {
                showToast('批量入库正在进行，请等待完成后再单独导入。', 'info');
                return Promise.resolve(false);
            }
            const existingSave = parsedQuestionSaveInFlight.get(q);
            if (existingSave) return existingSave;

            const saveGeneration = parsedQuestionsGeneration;
            const curriculumVersion = window.activeCurriculumVersion || '';
            const card = document.getElementById(`parsed-card-${index}`);
            if (!card) return Promise.reject(new Error('Card element not found'));
            const saveBtn = card.querySelector('.card-save-btn');
            const captureSaveSnapshot = () => captureParsedQuestionSaveSnapshot(index, q, card);

            const restoreButton = () => {
                if (!isParsedQuestionSaveContextCurrent(saveGeneration, index, q) || !saveBtn) return;
                saveBtn.disabled = Boolean(parsedBatchSaveInFlight);
                saveBtn.innerHTML = q.saved
                    ? '<i class="fa-solid fa-rotate-right"></i> <span>再次导入</span>'
                    : '<i class="fa-solid fa-file-arrow-up"></i> <span>导入此题</span>';
            };

            const saveOperation = (async () => {
                if (!validateParsedQuestionBeforeImport(index)) return false;
                let duplicateOverride = options.duplicateOverride || '';
                let duplicateSnapshotHash = options.duplicateSnapshotHash || '';
                let expectedLocalSnapshot = options.localSnapshot || '';

                if (!options.duplicateDecisionResolved && typeof precheckParsedQuestionDuplicates === 'function') {
                    if (saveBtn) {
                        saveBtn.disabled = true;
                        saveBtn.innerHTML = '<i class="fa-solid fa-spinner animate-spin"></i> <span>查重中...</span>';
                    }
                    const outcome = await precheckParsedQuestionDuplicates({
                        indices: [index],
                        showSummary: false,
                        notifyFailure: true
                    });
                    if (!isParsedQuestionSaveContextCurrent(saveGeneration, index, q)) return false;
                    if (outcome.stale) {
                        showToast(`第 ${index + 1} 题在查重期间已修改，请再次点击导入。`, 'info');
                        return false;
                    }
                    if (outcome.invalid) return false;
                    if (outcome.ok) {
                        const result = outcome.results.get(index);
                        expectedLocalSnapshot = parsedDuplicateSnapshots.get(index) || '';
                        duplicateSnapshotHash = String(result && result.snapshot_hash || '');
                        if (duplicateResultHasSignal(result)) {
                            const action = await openParsedDuplicateReviewModal(
                                parsedDuplicateReviewEntries([index], outcome.results),
                                'single'
                            );
                            if (action !== 'independent') {
                                focusFirstParsedDuplicate([index]);
                                return false;
                            }
                            duplicateOverride = 'independent';
                        }
                    }
                    // A failed check is explicitly allowed to continue without a
                    // fabricated snapshot or an implicit duplicate override.
                }

                if (!isParsedQuestionSaveContextCurrent(saveGeneration, index, q)) return false;
                if (!validateParsedQuestionBeforeImport(index)) return false;
                if (expectedLocalSnapshot) {
                    const currentItem = buildParsedQuestionDuplicateItem(index, saveGeneration);
                    if (!currentItem || serializeQuestionDuplicateItem(currentItem) !== expectedLocalSnapshot) {
                        showToast(`第 ${index + 1} 题的内容已变化，本次未保存，请重新导入。`, 'info');
                        return false;
                    }
                }

                const content = card.querySelector('.card-content-textarea').value.trim();
                const answer_markdown = card.querySelector('.card-answer-textarea').value.trim();
                const question_type = card.querySelector('.card-qtype').value;
                const difficulty = card.querySelector('.card-difficulty').value;
                const source = card.querySelector('.card-source').value.trim();
                const category_compulsory = card.querySelector('.card-compulsory').value;
                const category_chapter = card.querySelector('.card-chapter').value;
                const category_knowledge = card.querySelector('.card-knowledge').value;

                if (!content) {
                    showToast(`第 ${index + 1} 题的题干内容不能为空！`, 'warning');
                    throw new Error('Content empty');
                }
                if (!category_compulsory || !category_chapter) {
                    showToast(`请选择第 ${index + 1} 题的学段与所属章节！`, 'warning');
                    const compSelect = card.querySelector('.card-compulsory');
                    const chapSelect = card.querySelector('.card-chapter');
                    const targetSelect = !category_compulsory ? compSelect : chapSelect;
                    if (targetSelect) {
                        targetSelect.scrollIntoView({ behavior: 'smooth', block: 'center' });
                        targetSelect.classList.remove('border-slate-200');
                        targetSelect.classList.add('ring-2', 'ring-red-400', 'border-red-400');
                        setTimeout(() => {
                            targetSelect.classList.remove('ring-2', 'ring-red-400', 'border-red-400');
                            targetSelect.classList.add('border-slate-200');
                        }, 2500);
                        targetSelect.focus();
                    }
                    throw new Error('Curriculum empty');
                }

                if (saveBtn) {
                    saveBtn.disabled = true;
                    saveBtn.innerHTML = '<i class="fa-solid fa-spinner animate-spin"></i> <span>保存中...</span>';
                }
                const formData = new FormData();
                formData.append('content', content);
                formData.append('question_type', question_type);
                formData.append('category_compulsory', category_compulsory);
                formData.append('category_chapter', category_chapter);
                formData.append('category_knowledge', category_knowledge);
                if (curriculumVersion) formData.append('expected_version_code', curriculumVersion);
                formData.append('difficulty', difficulty);
                formData.append('source', source);
                formData.append('answer_markdown', answer_markdown);
                formData.append('image_layouts', JSON.stringify(window.ImageLayoutTools?.normalize(q.image_layouts || {}) || {}));
                formData.append('figure_align', q.figure_align || 'right');
                formData.append('figure_size', q.figure_size || 'auto');
                formData.append('figure_align_custom', String(q.figure_align_custom === true));
                formData.append('review', String(q.review || ''));
                formData.append('knowledge_points', JSON.stringify(KnowledgePointState.normalize(q.knowledge_points)));
                const parsedContentTikzAssets = safePersistedTikzAssets(q.content_tikz_assets);
                const parsedAnswerTikzAssets = safePersistedTikzAssets(q.answer_tikz_assets);
                const firstContentTikzAsset = parsedContentTikzAssets[0] || null;
                if (parsedContentTikzAssets.length > 0) {
                    formData.append('content_tikz_assets', JSON.stringify(parsedContentTikzAssets));
                }
                formData.append('answer_tikz_assets', JSON.stringify(parsedAnswerTikzAssets));
                formData.append('tikz_code', firstContentTikzAsset
                    ? String(firstContentTikzAsset.tikz_code || '')
                    : String(q.tikz_code || ''));
                formData.append('tikz_reference_image_path', firstContentTikzAsset
                    ? String(firstContentTikzAsset.reference_image_path || '')
                    : String(q.tikz_reference_image_path || ''));
                const currentDuplicatePayload = buildParsedQuestionDuplicateItem(index, saveGeneration);
                const safeImagePaths = currentDuplicatePayload
                    ? currentDuplicatePayload.image_paths
                    : safeDuplicateImagePaths(q.image_paths);
                formData.append('image_paths', JSON.stringify(safeImagePaths));
                if (duplicateSnapshotHash) {
                    formData.append('duplicate_snapshot_hash', duplicateSnapshotHash);
                }
                if (duplicateOverride === 'independent') {
                    formData.append('duplicate_override', 'independent');
                }
                const submittedSnapshot = captureSaveSnapshot();
                // The durable project draft and the create payload must hash
                // the same normalized relation array.
                q.knowledge_points = JSON.parse(JSON.stringify(submittedSnapshot.knowledge_points));
                const projectImport = window.MathBankDocumentImportSession?.isProject?.()
                    ? await window.MathBankDocumentImportSession.prepareQuestionImport(q, index) : null;
                if (!isParsedQuestionSaveContextCurrent(saveGeneration, index, q)) return false;
                if (JSON.stringify(captureSaveSnapshot()) !== JSON.stringify(submittedSnapshot)) {
                    showToast(`第 ${index + 1} 题在工程保存期间已修改，请重新点击导入。`, 'info');
                    return false;
                }
                if (projectImport) {
                    formData.append('import_project_id', projectImport.project_id);
                    formData.append('import_card_id', projectImport.card_id);
                    formData.append('import_draft_revision', String(projectImport.draft_revision));
                }

                const response = await fetch('/api/questions', {
                    method: 'POST',
                    body: formData
                });
                let data;
                try {
                    data = await response.json();
                } catch (error) {
                    throw new Error(`服务器返回错误 HTTP ${response.status || ''}`.trim());
                }
                if (response.ok === false) {
                    if (response.status === 409 && data && data.code === 'duplicate_review_required' &&
                        Array.isArray(data.candidates) && data.candidates.length > 0) {
                        applySaveTimeDuplicateConflict(index, data);
                        focusFirstParsedDuplicate([index]);
                    }
                    throw new Error(data.detail || data.message || `HTTP ${response.status}`);
                }
                if (data.status !== 'success') {
                    throw new Error(data.message || data.detail || '保存失败');
                }

                if (q.assistant_batch_id) window.MathBankAssistantFiles?.recordSaved(q);
                // The request may finish after a new paper has replaced this
                // index. The backend save remains valid, but stale callbacks
                // must never mutate the new import session or its card.
                if (!isParsedQuestionSaveContextCurrent(saveGeneration, index, q)) return true;
                if (typeof applyParsedAssetPathMap === 'function') {
                    applyParsedAssetPathMap(data.asset_path_map, saveGeneration, index, q);
                }
                const confirmedSnapshot = window.MathBankImageAssets
                    ? window.MathBankImageAssets.mapRecord(submittedSnapshot,
                        window.MathBankImageAssets.normalizeMap(data.asset_path_map))
                    : submittedSnapshot;
                const currentSnapshot = captureSaveSnapshot();
                if (projectImport && data.question?.id) q.saved_id = data.question.id;
                q.savedSnapshot = JSON.parse(JSON.stringify(confirmedSnapshot));
                q.saved = JSON.stringify(currentSnapshot) === JSON.stringify(confirmedSnapshot);
                q.modifiedAfterSave = !q.saved;
                Object.assign(q, currentSnapshot);
                // The request owns private reference assets, while this array
                // also feeds the import card's visible thumbnail fallback.
                const privateReferences = new Set([
                    ...currentSnapshot.content_tikz_assets.map(asset => asset.reference_image_path),
                    ...currentSnapshot.answer_tikz_assets.map(asset => asset.reference_image_path),
                    currentSnapshot.tikz_reference_image_path
                ].map(path => window.MathBankSafe.safeImageUrl(path)).filter(Boolean));
                q.image_paths = q.image_paths.filter(path => !privateReferences.has(path));
                if (typeof refreshDocumentResultRetention === 'function') refreshDocumentResultRetention();
                q.duplicateIndexWarning = String(data.warning || '');
                const statusBadge = card.querySelector('.card-status-badge');
                statusBadge.textContent = q.saved ? '已导入' : '仍有修改待导入';
                statusBadge.className = 'card-status-badge text-[10px] font-bold px-2 py-0.5 rounded border ' +
                    (q.saved ? 'bg-green-50 text-green-700 border-green-200 animate-pulse' : 'bg-amber-50 text-amber-700 border-amber-200');
                saveBtn.className = q.saved
                    ? 'card-save-btn px-4 py-1.5 rounded-lg bg-emerald-50 text-emerald-700 font-bold text-[10px] border border-emerald-300 hover:bg-emerald-100 transition-colors'
                    : 'card-save-btn glass-btn text-brand-700 font-bold px-4 py-1.5 rounded-lg text-[10px]';
                saveBtn.innerHTML = q.saved ? '<i class="fa-solid fa-rotate-right"></i> <span>再次导入</span>'
                    : '<i class="fa-solid fa-file-arrow-up"></i> <span>导入此题</span>';
                saveBtn.disabled = false;
                const cb = card.querySelector('.card-select-checkbox');
                if (cb) {
                    cb.disabled = q.saved;
                    cb.checked = !q.saved;
                    if (q.saved) cb.classList.add('opacity-50');
                    else cb.classList.remove('opacity-50');
                }
                if (typeof updateSelectedCount === 'function') updateSelectedCount();
                if (options.suppressToast !== true) {
                    if (data.warning) {
                        showToast(String(data.warning), 'warning');
                    } else {
                        showToast(q.saved ? `第 ${index + 1} 题导入成功！`
                            : `第 ${index + 1} 题已导入；保存期间的新修改仍待导入。`, q.saved ? 'success' : 'info');
                    }
                }
                if (options.suppressRefresh !== true) {
                    loadCategories();
                    loadQuestions();
                }
                window.MathBankDocumentImportSession?.saveSoon();
                if (!options.fromBatch) window.MathBankDocumentQueue?.remember();
                return true;
            })().catch(err => {
                if (isParsedQuestionSaveContextCurrent(saveGeneration, index, q)) {
                    if (!options.suppressToast && err.message !== 'Content empty' && err.message !== 'Curriculum empty') {
                        showToast(`第 ${index + 1} 题保存出错: ${err.message}`, 'error');
                    }
                }
                throw err;
            }).finally(restoreButton);

            const trackedSave = saveOperation.finally(() => {
                if (parsedQuestionSaveInFlight.get(q) === trackedSave) {
                    parsedQuestionSaveInFlight.delete(q);
                }
            });
            parsedQuestionSaveInFlight.set(q, trackedSave);
            return trackedSave;
        }

        function confirmClearAllParsed() {
            if (blockImportResetWhileSaving()) {
                return;
            }
            if (confirm('确定要清空输入的试卷源码及拆解出的所有草稿题目吗？\n清空后，当前列表中的草稿题目及文件映射将恢复初始状态。')) {
                if (typeof performOrphanedTempCropsCleanup === 'function') {
                    performOrphanedTempCropsCleanup();
                }
                clearAllImportInputs();
                resetImportState(true);
                showToast('已成功清空所有录入数据与拆解草稿！', 'info');
            }
        }

        function clearAllParsedSources() {
            const inputs = document.querySelectorAll('#parsedCardsContainer .card-source');
            if (inputs.length === 0) {
                showToast('当前拆解列表为空！', 'warning');
                return;
            }
            inputs.forEach(input => {
                input.value = '';
                input.dispatchEvent(new Event('change', { bubbles: true }));
            });
            window.MathBankDocumentImportSession?.saveSoon();
            showToast('已成功一键清空所有拆解题目的试卷标题来源！', 'success');
        }

        function getCheckedUnsavedIndices() {
            const indices = [];
            const checkboxes = document.querySelectorAll('.card-select-checkbox');
            checkboxes.forEach(cb => {
                const idx = parseInt(cb.getAttribute('data-index'), 10);
                const q = parsedQuestionsData[idx];
                if (q && !q.saved && cb.checked) {
                    indices.push(idx);
                }
            });
            return indices;
        }

        function updateSelectedCount() {
            const checkboxes = document.querySelectorAll('.card-select-checkbox');
            let unsavedCount = 0;
            let checkedCount = 0;
            
            checkboxes.forEach(cb => {
                const idx = parseInt(cb.getAttribute('data-index'), 10);
                const q = parsedQuestionsData[idx];
                if (q && !q.saved) {
                    unsavedCount++;
                    if (cb.checked) {
                        checkedCount++;
                    }
                }
            });
            
            const badge = document.getElementById('selectedCountBadge');
            if (badge) {
                badge.textContent = `已选 ${checkedCount} / ${unsavedCount} 题`;
            }
            
            const selectAllCb = document.getElementById('selectAllCheckbox');
            if (selectAllCb) {
                if (unsavedCount === 0) {
                    selectAllCb.checked = false;
                    selectAllCb.indeterminate = false;
                    selectAllCb.disabled = true;
                } else {
                    selectAllCb.disabled = false;
                    if (checkedCount === unsavedCount) {
                        selectAllCb.checked = true;
                        selectAllCb.indeterminate = false;
                    } else if (checkedCount === 0) {
                        selectAllCb.checked = false;
                        selectAllCb.indeterminate = false;
                    } else {
                        selectAllCb.checked = false;
                        selectAllCb.indeterminate = true;
                    }
                }
            }
            
            const btnText = document.getElementById('saveAllParsedBtnText');
            if (btnText) {
                btnText.textContent = checkedCount > 0 ? `导入选中 (${checkedCount})` : `导入选中题目`;
            }

            const saveAllBtn = document.getElementById('saveAllParsedBtn');
            if (saveAllBtn) {
                if (checkedCount === 0 || parsedBatchSaveInFlight) {
                    saveAllBtn.disabled = true;
                    saveAllBtn.className = "flex items-center space-x-1.5 px-4 py-2 rounded-xl bg-slate-100 text-slate-400 font-bold text-xs border border-slate-200 shadow-sm cursor-not-allowed transition-all";
                } else {
                    saveAllBtn.disabled = false;
                    saveAllBtn.className = "flex items-center space-x-1.5 px-4 py-2 rounded-xl bg-brand-600/80 hover:bg-brand-600 text-white font-bold text-xs backdrop-blur-sm border border-brand-500/20 shadow-sm transition-all active:scale-95 cursor-pointer";
                }
            }
            renderParsedImportOutcomes();
        }

        function renderParsedImportOutcomes() {
            const container = document.getElementById('parsedCardsContainer');
            if (!container) return;
            const entries = parsedQuestionsData.map((question, index) => ({index, outcome: question.import_outcome}))
                .filter(entry => ['success', 'failed', 'skipped'].includes(entry.outcome?.status));
            let report = document.getElementById('parsedBatchImportReport');
            if (!entries.length) { if (report) report.remove(); return; }
            if (!report) {
                report = document.createElement('details');
                report.id = 'parsedBatchImportReport';
                report.className = 'rounded-xl border border-slate-200 bg-slate-50 p-3 text-xs mb-3';
                report.open = true;
                container.insertBefore(report, container.firstChild);
            }
            report.replaceChildren();
            const summary = document.createElement('summary');
            const counts = status => entries.filter(entry => entry.outcome.status === status).length;
            summary.textContent = `入库处理记录：成功 ${counts('success')}，失败 ${counts('failed')}，跳过 ${counts('skipped')}`;
            summary.className = 'font-bold cursor-pointer';
            report.appendChild(summary);
            const labels = {success: '成功', failed: '失败', skipped: '跳过'};
            entries.forEach(({index, outcome}) => {
                const line = document.createElement('p');
                line.className = 'mt-2 whitespace-pre-wrap break-words';
                line.textContent = `第 ${index + 1} 题 · ${labels[outcome.status]}：${String(outcome.reason || '')}`;
                report.appendChild(line);
            });
        }

        function toggleSelectAllParsed(checked) {
            const checkboxes = document.querySelectorAll('.card-select-checkbox');
            checkboxes.forEach(cb => {
                const index = parseInt(cb.getAttribute('data-index'), 10);
                if (!cb.disabled) {
                    cb.checked = checked && !parsedQuestionNeedsClassificationReview(index);
                    updateParsedClassificationReview(index);
                }
            });
            updateSelectedCount();
        }

        function invertSelectParsed() {
            const checkboxes = document.querySelectorAll('.card-select-checkbox');
            checkboxes.forEach(cb => {
                const index = parseInt(cb.getAttribute('data-index'), 10);
                if (!cb.disabled) {
                    cb.checked = !cb.checked;
                }
            });
            updateSelectedCount();
        }

        async function runParsedSavePool(indices, worker, concurrency = 3) {
            const results = new Array(indices.length).fill(null);
            let pointer = 0;
            const workerCount = Math.min(Math.max(1, concurrency), indices.length);
            const workers = Array.from({ length: workerCount }, async () => {
                while (pointer < indices.length) {
                    const position = pointer++;
                    try {
                        results[position] = await worker(indices[position]);
                    } catch (error) {
                        results[position] = null;
                    }
                }
            });
            await Promise.all(workers);
            return results;
        }

        function saveAllParsedQuestions() {
            if (window.MathBankDocumentImportSession?.pdfReviewInProgress?.()) {
                showToast('题卡正在核验，可先校对，核验结束后入库。', 'info');
                return Promise.resolve(false);
            }
            if (parsedBatchSaveInFlight) return parsedBatchSaveInFlight;
            if (parsedQuestionSaveInFlight.size > 0) {
                showToast('仍有单题正在入库，请等待完成后再启动批量导入。', 'info');
                return Promise.resolve(false);
            }
            parsedQuestionsData.forEach((q, index) => updateParsedSavedState(index));
            const selectedIndices = getCheckedUnsavedIndices();
            const batchGeneration = parsedQuestionsGeneration;

            if (selectedIndices.length === 0) {
                const unsavedCount = parsedQuestionsData.filter(q => !q.saved).length;
                if (unsavedCount === 0) {
                    showToast('所有题目已成功导入！', 'info');
                } else {
                    showToast('请先勾选需要导入的题目！', 'warning');
                }
                return Promise.resolve(false);
            }
            if (selectedIndices.length > 500) {
                showToast('单次最多查重并导入 500 道题，请分批勾选。', 'warning');
                return Promise.resolve(false);
            }
            const setOutcome = (index, status, reason) => {
                if (batchGeneration !== parsedQuestionsGeneration || !parsedQuestionsData[index]) return;
                parsedQuestionsData[index].import_outcome = {status, reason: String(reason)};
            };
            const eligibleIndices = selectedIndices.filter(index => {
                delete parsedQuestionsData[index].import_outcome;
                let reason = '';
                const valid = validateParsedQuestionBeforeImport(index, {
                    notify: false, focus: false, onInvalid: message => { reason = message; }
                });
                if (!valid) setOutcome(index, 'skipped', reason || '题干、题型或分类待确认，未发起入库。');
                return valid;
            });
            updateSelectedCount();
            window.MathBankDocumentImportSession?.saveSoon();
            if (!eligibleIndices.length) {
                showToast(`本次跳过 ${selectedIndices.length} 道待确认题；题卡与修改已保留，请查看入库处理记录。`, 'warning');
                return Promise.resolve(false);
            }

            const mainBtn = document.getElementById('saveAllParsedBtn');
            if (!mainBtn) return Promise.resolve(false);
            const btnText = document.getElementById('saveAllParsedBtnText');
            const originalText = btnText ? btnText.textContent : '导入选中题目';
            const icon = mainBtn.querySelector('i');
            const originalIconClass = icon ? icon.className : 'fa-solid fa-cloud-arrow-up';

            const operation = (async () => {
                mainBtn.disabled = true;
                document.querySelectorAll('.card-save-btn').forEach(button => {
                    button.disabled = true;
                });
                if (btnText) btnText.textContent = '整批查重中...';
                if (icon) icon.className = 'fa-solid fa-spinner animate-spin';

                // Every batch click performs one fresh, current-DOM check before
                // any question-save POST is allowed to start.
                const outcome = await precheckParsedQuestionDuplicates({
                    indices: eligibleIndices,
                    notifyFailure: true
                });
                if (batchGeneration !== parsedQuestionsGeneration) return false;
                if (outcome.stale) {
                    eligibleIndices.forEach(index => setOutcome(index, 'skipped', '整批查重期间题卡已修改，本次未入库；请重新查重。'));
                    showToast('题目在整批查重期间已修改，请重新点击导入。', 'info');
                    return false;
                }
                if (outcome.invalid) {
                    eligibleIndices.forEach(index => setOutcome(index, 'skipped', outcome.error?.message || '查重准备未通过校验，本次未入库。'));
                    return false;
                }

                let indicesToSave = eligibleIndices.slice();
                const independentOverrideIndices = new Set();
                if (outcome.ok) {
                    const suspectIndices = eligibleIndices.filter(index =>
                        duplicateResultHasSignal(outcome.results.get(index))
                    );
                    if (suspectIndices.length > 0) {
                        const action = await openParsedDuplicateReviewModal(
                            parsedDuplicateReviewEntries(suspectIndices, outcome.results),
                            'batch'
                        );
                        if (batchGeneration !== parsedQuestionsGeneration) return false;
                        if (action === 'review') {
                            eligibleIndices.forEach(index => setOutcome(index, 'skipped', '本次选择先审查疑似重复题，尚未入库。'));
                            updateSelectedCount();
                            window.MathBankDocumentImportSession?.saveSoon();
                            focusFirstParsedDuplicate(suspectIndices);
                            return false;
                        }
                        if (action === 'skip') {
                            const suspectSet = new Set(suspectIndices);
                            indicesToSave = eligibleIndices.filter(index => !suspectSet.has(index));
                            suspectIndices.forEach(index => setOutcome(index, 'skipped', '疑似重复，按本次选择保留待审，未入库。'));
                            if (indicesToSave.length === 0) {
                                showToast('所选题目均需要审查，本次没有执行导入。', 'info');
                                focusFirstParsedDuplicate(suspectIndices);
                                return false;
                            }
                        } else if (action && action.action === 'selected') {
                            const keep = new Set(action.indices.filter(index => suspectIndices.includes(index)));
                            const suspects = new Set(suspectIndices);
                            indicesToSave = eligibleIndices.filter(index => !suspects.has(index) || keep.has(index));
                            suspectIndices.filter(index => !keep.has(index)).forEach(index =>
                                setOutcome(index, 'skipped', '疑似重复，本次未选择独立保留，未入库。'));
                            keep.forEach(index => independentOverrideIndices.add(index));
                            if (!indicesToSave.length) {
                                showToast('本次未选择需要保留的题目，未执行导入。', 'info');
                                return false;
                            }
                        } else if (action === 'independent') {
                            suspectIndices.forEach(index => independentOverrideIndices.add(index));
                        }
                    }
                }
                // When the check endpoint fails, outcome.ok is false and the
                // operation deliberately continues without claiming uniqueness.

                if (btnText) btnText.textContent = `批量入库中 (0/${indicesToSave.length})...`;
                showToast(`正在以最多 3 个并发任务导入 ${indicesToSave.length} 道题目，请稍候...`);
                let completedCount = 0;
                const results = await runParsedSavePool(indicesToSave, async index => {
                    if (batchGeneration !== parsedQuestionsGeneration) return false;
                    const result = outcome.ok ? outcome.results.get(index) : null;
                    let saved;
                    try {
                        saved = await saveParsedQuestion(index, {
                            fromBatch: true,
                            suppressRefresh: true,
                            suppressToast: true,
                            duplicateDecisionResolved: true,
                            duplicateOverride: independentOverrideIndices.has(index) ? 'independent' : '',
                            duplicateSnapshotHash: String(result && result.snapshot_hash || ''),
                            localSnapshot: outcome.ok ? (parsedDuplicateSnapshots.get(index) || '') : ''
                        });
                        if (batchGeneration !== parsedQuestionsGeneration) return false;
                        if (saved === true) {
                            setOutcome(index, 'success', parsedQuestionsData[index]?.modifiedAfterSave
                                ? '本次快照已入库；保存期间的新修改仍留在题卡，尚未入库。' : '本次快照已入库。');
                        } else {
                            let reason = '';
                            validateParsedQuestionBeforeImport(index, {notify: false, focus: false, onInvalid: message => {reason = message;}});
                            setOutcome(index, 'skipped', reason || '查重结果或题卡在保存前发生变化，未入库；请核对题卡及重复提示后重试。');
                        }
                    } catch (error) {
                        setOutcome(index, 'failed', `${error.message || '保存请求失败'}；题卡已保留，请核对后台结果后再决定重试。`);
                        saved = false;
                    }
                    completedCount += 1;
                    if (btnText && batchGeneration === parsedQuestionsGeneration) {
                        btnText.textContent = `批量入库中 (${completedCount}/${indicesToSave.length})...`;
                    }
                    return saved;
                }, 3);

                if (batchGeneration !== parsedQuestionsGeneration) return false;
                const successCount = results.filter(result => result === true).length;
                const failedCount = selectedIndices.filter(index => parsedQuestionsData[index]?.import_outcome?.status === 'failed').length;
                const skippedCount = selectedIndices.filter(index => parsedQuestionsData[index]?.import_outcome?.status === 'skipped').length;
                const fingerprintWarningCount = indicesToSave.filter(index =>
                    parsedQuestionsData[index] && parsedQuestionsData[index].duplicateIndexWarning
                ).length;
                const fingerprintWarningNote = fingerprintWarningCount > 0
                    ? `；其中 ${fingerprintWarningCount} 道题的查重指纹待后台补建`
                    : '';
                if (successCount > 0) {
                    loadCategories();
                    loadQuestions();
                }
                updateSelectedCount();
                parsedQuestionsData.forEach((q, index) => updateParsedSavedState(index));
                window.MathBankDocumentImportSession?.saveSoon();
                const remainingUnsavedCount = parsedQuestionsData.filter(q => !q.saved).length;
                if (remainingUnsavedCount === 0 && !failedCount && !skippedCount) {
                    showToast(`本次批量导入完成：成功 ${successCount}，失败 0，跳过 0${fingerprintWarningNote}。`, fingerprintWarningCount ? 'warning' : 'success');
                    // Keep the workspace until an explicit reset: an answer
                    // request or new source input can still arrive after save.
                    window.MathBankDocumentImportSession?.flush();
                } else {
                    showToast(`批量导入完成：成功 ${successCount}，失败 ${failedCount}，跳过 ${skippedCount}${fingerprintWarningNote}。逐题原因见入库处理记录；未入库题与新修改均已保留。`, 'warning');
                }
                return true;
            })().catch(error => {
                if (batchGeneration === parsedQuestionsGeneration) {
                    eligibleIndices.filter(index => !parsedQuestionsData[index]?.import_outcome).forEach(index =>
                        setOutcome(index, 'skipped', `批量准备未完成：${error.message || '未知错误'}；未发起本题入库，题卡已保留。`));
                    showToast(`批量导入时发生错误: ${error.message}`, 'error');
                }
                return false;
            }).finally(() => {
                if (parsedBatchSaveInFlight === operation) parsedBatchSaveInFlight = null;
                if (batchGeneration !== parsedQuestionsGeneration) return;
                mainBtn.disabled = false;
                document.querySelectorAll('.card-save-btn').forEach(button => {
                    button.disabled = false;
                });
                if (icon) icon.className = originalIconClass;
                if (btnText) btnText.textContent = originalText;
                updateSelectedCount();
                window.MathBankDocumentImportSession?.saveSoon();
                window.MathBankDocumentQueue?.remember();
            });
            parsedBatchSaveInFlight = operation;
            updateSelectedCount();
            return operation;
        }


        // ==========================================
        // LaTeX TITLE AUTO-EXTRACTION HELPERS
        // ==========================================
        function extractLatexBraceGroup(latex, start) {
            if (!latex || start < 0 || latex[start] !== '{') return null;
            let depth = 0;
            for (let i = start; i < latex.length; i++) {
                let slashCount = 0;
                for (let j = i - 1; j >= 0 && latex[j] === '\\'; j--) slashCount++;
                const escaped = slashCount % 2 === 1;
                if (latex[i] === '{' && !escaped) depth++;
                if (latex[i] === '}' && !escaped) {
                    depth--;
                    if (depth === 0) return {content: latex.slice(start + 1, i), end: i + 1};
                }
            }
            return null;
        }

        function findLatexCommandGroup(latex, commands) {
            for (const command of commands) {
                const pattern = new RegExp('\\\\' + command + '\\b', 'g');
                let match;
                while ((match = pattern.exec(latex)) !== null) {
                    let cursor = match.index + match[0].length;
                    while (cursor < latex.length && /\s/.test(latex[cursor])) cursor++;
                    const group = extractLatexBraceGroup(latex, cursor);
                    if (group) return {command, content: group.content};
                }
            }
            return null;
        }

        function extractTitleFromImportSource(source, format) {
            if (format !== 'markdown') return extractTitleFromLatex(source);
            const lines = String(source || '').slice(0, 1500).split(/\r?\n/);
            let fence = null;
            for (const line of lines) {
                const fenceMatch = line.match(/^ {0,3}(`{3,}|~{3,})([^\n]*)$/);
                if (fenceMatch) {
                    if (!fence) fence = {character: fenceMatch[1][0], length: fenceMatch[1].length};
                    else if (fence.character === fenceMatch[1][0]
                            && fenceMatch[1].length >= fence.length
                            && /^[ \t]*$/.test(fenceMatch[2])) fence = null;
                    continue;
                }
                if (fence) continue;
                const heading = line.match(/^\s{0,3}#\s+(.+?)\s*#*\s*$/);
                if (heading) return heading[1].replace(/\*\*([^*]+)\*\*/g, '$1').trim();
            }
            return '';
        }

        function extractTitleFromLatex(latex) {
            if (!latex) return "";
            const commandTitle = findLatexCommandGroup(latex, ['title', 'chead', 'lhead', 'rhead']);
            if (commandTitle) {
                const clean = cleanLatexFormatting(commandTitle.content);
                if (clean && !clean.includes('页') && !clean.includes('绝密')) return clean;
            }

            const topPart = latex.slice(0, 1500);
            const match = topPart.match(/\\begin\s*\{center\}([\s\S]*?)\\end\s*\{center\}/);
            if (match && match[1]) {
                let content = match[1].trim();
                content = content.replace(/\\(large|Large|LARGE|huge|Huge|small|bf|bfseries|it|itshape|sf|tt)/g, '');
                content = content.replace(/\\textbf\s*\{([^}]+)\}/g, '$1');
                content = content.replace(/\\heiti\s*\{([^}]+)\}/g, '$1');
                content = content.replace(/\\kt\s*\{([^}]+)\}/g, '$1');
                content = content.replace(/[\{\}]/g, '');
                
                const lines = content.split('\n').map(l => l.trim()).filter(l => l && !l.startsWith('%') && !l.includes('\\includegraphics') && !l.includes('\\chead') && !l.includes('\\lhead'));
                if (lines.length > 0) {
                    for (let line of lines) {
                        line = cleanLatexFormatting(line);
                        if (line.includes("中学") || line.includes("试卷") || line.includes("试题") || line.includes("考试") || line.includes("期") || line.includes("测试") || line.includes("年")) {
                            return line;
                        }
                    }
                    return cleanLatexFormatting(lines[0]);
                }
            }
            
            return "";
        }

        function cleanLatexFormatting(str) {
            if (!str) return "";
            let cleaned = str;
            for (let i = 0; i < 5; i++) {
                const next = cleaned
                    .replace(/\\text(?:bf|it|sf|tt)\s*\{([^{}]*)\}/g, '$1')
                    .replace(/\\(?:heiti|kt|kaishu|songti|fangsong)\s*\{([^{}]*)\}/g, '$1');
                if (next === cleaned) break;
                cleaned = next;
            }
            return cleaned
                .replace(/\\(large|Large|LARGE|huge|Huge|small|bf|bfseries|it|itshape|sf|tt)/g, '')
                .replace(/\\sffamily/g, '')
                .replace(/\\centering/g, '')
                .replace(/[\{\}]/g, '')
                .replace(/\\\\/g, '')
                .trim();
        }

        document.addEventListener('DOMContentLoaded', () => {
            setupRelatedQuestionPicker();
            setupImportFileHandlers();

            // ================== Shared on-demand multimodal TikZ workbench ==================
            const tikzWorkbenchState = {
                target: 'answer',
                referenceFile: null,
                referenceObjectUrl: '',
                referencePath: '',
                compiledPath: '',
                compiledCode: '',
                editingAssetId: null,
                caretStart: 0,
                caretEnd: 0,
                busy: false,
                editorSession: null
            };

            function setTikzWorkbenchStatus(text, tone = 'idle') {
                const status = document.getElementById('answerTikzWorkbenchStatus');
                if (!status) return;
                status.textContent = text;
                const tones = {
                    idle: 'bg-slate-100 text-slate-500',
                    busy: 'bg-indigo-50 text-indigo-700',
                    success: 'bg-emerald-50 text-emerald-700',
                    error: 'bg-red-50 text-red-700',
                    warning: 'bg-amber-50 text-amber-700'
                };
                status.className = `rounded-md px-2 py-1 text-[10px] font-semibold ${tones[tone] || tones.idle}`;
            }

            function setTikzWorkbenchBusy(isBusy, message = '') {
                tikzWorkbenchState.busy = isBusy;
                const loading = document.getElementById('answerTikzWorkbenchLoading');
                const loadingText = document.getElementById('answerTikzWorkbenchLoadingText');
                const generateButton = document.getElementById('generateAnswerTikzBtn');
                const compileButton = document.getElementById('compileTikzWorkbenchBtn');
                const insertButton = document.getElementById('insertAnswerTikzWorkbenchBtn');
                const source = document.getElementById('answerTikzWorkbenchCode');
                if (loading) {
                    loading.classList.toggle('hidden', !isBusy);
                    loading.classList.toggle('flex', isBusy);
                }
                if (loadingText && message) loadingText.textContent = message;
                for (const button of [generateButton, compileButton]) {
                    if (!button) continue;
                    button.disabled = isBusy;
                    button.setAttribute('aria-busy', String(isBusy));
                }
                if (insertButton) {
                    const compiledSourceIsCurrent = Boolean(
                        tikzWorkbenchState.compiledPath
                        && source
                        && source.value.trim() === tikzWorkbenchState.compiledCode
                    );
                    insertButton.disabled = isBusy || !compiledSourceIsCurrent;
                }
                if (isBusy) setTikzWorkbenchStatus(message || '处理中…', 'busy');
            }

            function resetTikzWorkbenchPreview() {
                tikzWorkbenchState.compiledPath = '';
                tikzWorkbenchState.compiledCode = '';
                const preview = document.getElementById('answerTikzWorkbenchPreviewImage');
                const placeholder = document.getElementById('answerTikzWorkbenchPlaceholder');
                const insertButton = document.getElementById('insertAnswerTikzWorkbenchBtn');
                if (preview) {
                    preview.src = '';
                    preview.classList.add('hidden');
                }
                if (placeholder) placeholder.classList.remove('hidden');
                if (insertButton) insertButton.disabled = true;
            }

            function clearTikzReference() {
                if (tikzWorkbenchState.referenceObjectUrl) {
                    URL.revokeObjectURL(tikzWorkbenchState.referenceObjectUrl);
                }
                tikzWorkbenchState.referenceFile = null;
                tikzWorkbenchState.referenceObjectUrl = '';
                tikzWorkbenchState.referencePath = '';
                const input = document.getElementById('answerTikzReferenceInput');
                const preview = document.getElementById('answerTikzReferencePreview');
                const previewWrap = document.getElementById('answerTikzReferencePreviewWrap');
                const placeholder = document.getElementById('answerTikzReferencePlaceholder');
                if (input) input.value = '';
                if (preview) preview.src = '';
                if (previewWrap) {
                    previewWrap.classList.add('hidden');
                    previewWrap.classList.remove('flex');
                }
                if (placeholder) placeholder.classList.remove('hidden');
            }

            function setTikzReferencePath(path, sourceLabel = '已载入题目参考图') {
                const safePath = window.MathBankSafe.safeImageUrl(path);
                if (!safePath) return;
                clearTikzReference();
                tikzWorkbenchState.referencePath = safePath;
                const preview = document.getElementById('answerTikzReferencePreview');
                const previewWrap = document.getElementById('answerTikzReferencePreviewWrap');
                const placeholder = document.getElementById('answerTikzReferencePlaceholder');
                if (preview) preview.src = safePath;
                if (previewWrap) {
                    previewWrap.classList.remove('hidden');
                    previewWrap.classList.add('flex');
                }
                if (placeholder) placeholder.classList.add('hidden');
                setTikzWorkbenchStatus(sourceLabel, 'success');
            }

            function setTikzReferenceFile(file) {
                if (!file) return;
                if (!String(file.type || '').startsWith('image/')) {
                    showToast('参考文件必须是图片。', 'error');
                    return;
                }
                const imageLimit = window.MathBankLimits?.image_upload_bytes || 10 * 1024 * 1024;
                if (file.size > imageLimit) {
                    showToast(`参考图不能超过 ${imageLimit / (1024 * 1024)}MB。`, 'error');
                    return;
                }
                clearTikzReference();
                resetTikzWorkbenchPreview();
                tikzWorkbenchState.referenceFile = file;
                tikzWorkbenchState.referenceObjectUrl = URL.createObjectURL(file);
                const preview = document.getElementById('answerTikzReferencePreview');
                const previewWrap = document.getElementById('answerTikzReferencePreviewWrap');
                const placeholder = document.getElementById('answerTikzReferencePlaceholder');
                if (preview) preview.src = tikzWorkbenchState.referenceObjectUrl;
                if (previewWrap) {
                    previewWrap.classList.remove('hidden');
                    previewWrap.classList.add('flex');
                }
                if (placeholder) placeholder.classList.add('hidden');
                setTikzWorkbenchStatus('已添加参考图，请生成绘图', 'success');
            }

            function tikzContextText() {
                const useContext = document.getElementById('answerTikzUseContext');
                if (useContext && !useContext.checked) return '';
                const content = document.getElementById('editContent').value.trim();
                const answer = document.getElementById('editAnswerMarkdown').value.trim();
                if (tikzWorkbenchState.target === 'content') {
                    return `【题干】\n${content || '暂无'}`;
                }
                return `【题干】\n${content || '暂无'}\n\n【当前解答】\n${answer || '暂无'}`;
            }

            function normalizedTikzAssets(target) {
                const assets = target === 'content'
                    ? TikzState.contentAssets
                    : TikzState.answerAssets;
                if (!Array.isArray(assets)) return [];
                return assets.filter(asset => {
                    return asset && typeof asset === 'object'
                        && typeof asset.id === 'string'
                        && window.MathBankSafe.safeImageUrl(asset.image_path)
                        && typeof asset.tikz_code === 'string'
                        && (!asset.reference_image_path || window.MathBankSafe.safeImageUrl(asset.reference_image_path));
                });
            }

            function normalizedContentTikzAssets() {
                return normalizedTikzAssets('content');
            }

            function normalizedAnswerTikzAssets() {
                return normalizedTikzAssets('answer');
            }

            function registerAutoTikzAsset(target, { tikzCode, imagePath, referenceImagePath }) {
                const safeImagePath = window.MathBankSafe.safeImageUrl(imagePath);
                const safeReferencePath = window.MathBankSafe.safeImageUrl(referenceImagePath);
                if (!tikzCode || !safeImagePath) return;
                const assets = target === 'content'
                    ? TikzState.contentAssets
                    : TikzState.answerAssets;
                const existingIndex = assets.findIndex(
                    asset => asset.image_path === safeImagePath
                );
                const asset = {
                    id: existingIndex >= 0
                        ? assets[existingIndex].id
                        : `tikz_${Date.now()}_${Math.random().toString(36).slice(2, 8)}`,
                    image_path: safeImagePath,
                    tikz_code: tikzCode,
                    instruction: ''
                };
                if (safeReferencePath) asset.reference_image_path = safeReferencePath;
                if (existingIndex >= 0) assets.splice(existingIndex, 1, asset);
                else assets.push(asset);
                const uploadedPaths = target === 'content' ? uploadedImages : uploadedAnswerImages;
                if (!uploadedPaths.includes(safeImagePath)) {
                    uploadedPaths.push(safeImagePath);
                }
                if (typeof renderIllustrationBadges === 'function') renderIllustrationBadges();
                if (target === 'content') window.renderContentTikzAssets();
                else window.renderAnswerTikzAssets();
            }

            window.registerAutoContentTikzAsset = function(payload) {
                registerAutoTikzAsset('content', payload);
            };

            window.registerAutoAnswerTikzAsset = function(payload) {
                registerAutoTikzAsset('answer', payload);
            };

            function renderTikzAssetCollection(target) {
                const isContent = target === 'content';
                const assets = normalizedTikzAssets(target);
                if (isContent) TikzState.contentAssets = assets;
                else TikzState.answerAssets = assets;
                const panel = document.getElementById(
                    isContent ? 'contentTikzAssetsPanel' : 'answerTikzAssetsPanel'
                );
                const list = document.getElementById(
                    isContent ? 'contentTikzAssetsList' : 'answerTikzAssetsList'
                );
                const count = document.getElementById(
                    isContent ? 'contentTikzAssetsCount' : 'answerTikzAssetsCount'
                );
                if (!panel || !list || !count) return;
                list.replaceChildren();
                count.textContent = `${assets.length} 幅`;
                panel.classList.toggle('hidden', assets.length === 0);

                assets.forEach((asset, index) => {
                    const safePath = window.MathBankSafe.safeImageUrl(asset.image_path);
                    const card = document.createElement('div');
                    card.className = `answer-tikz-asset-card${isContent ? ' content-tikz-asset-card' : ''}`;

                    const image = document.createElement('img');
                    image.src = safePath;
                    image.alt = `${isContent ? '题干' : '解答'} TikZ 插图 ${index + 1} 缩略图`;
                    image.loading = 'lazy';
                    image.decoding = 'async';

                    const label = document.createElement('span');
                    label.className = 'min-w-0 max-w-[140px]';
                    const labelTitle = document.createElement('span');
                    labelTitle.className = 'block truncate text-[11px] font-semibold';
                    labelTitle.textContent = `${isContent ? '题干' : '解答'} TikZ 绘图 ${index + 1}`;
                    const labelMeta = document.createElement('span');
                    labelMeta.className = 'mt-0.5 block truncate text-[9px] text-slate-500';
                    labelMeta.textContent = asset.reference_image_path
                        ? (isContent ? '已绑定题目参考图' : '已绑定解答参考图')
                        : '可继续编辑';
                    label.append(labelTitle, labelMeta);

                    const editButton = document.createElement('button');
                    editButton.type = 'button';
                    editButton.className = 'flex min-h-[44px] min-w-[44px] cursor-pointer items-center justify-center text-indigo-600 transition-colors hover:bg-indigo-50 focus:outline-none focus:ring-2 focus:ring-indigo-500/25';
                    editButton.setAttribute('aria-label', `修改${isContent ? '题干' : '解答'} TikZ 绘图 ${index + 1}`);
                    editButton.innerHTML = '<i class="fa-solid fa-pen" aria-hidden="true"></i>';
                    editButton.addEventListener('click', () => {
                        if (isContent) window.openContentTikzWorkbench(asset.id);
                        else window.openAnswerTikzWorkbench(asset.id);
                    });

                    const deleteButton = document.createElement('button');
                    deleteButton.type = 'button';
                    deleteButton.className = 'flex min-h-[44px] min-w-[44px] cursor-pointer items-center justify-center text-slate-400 transition-colors hover:bg-red-50 hover:text-red-600 focus:outline-none focus:ring-2 focus:ring-red-500/25';
                    deleteButton.setAttribute('aria-label', `删除${isContent ? '题干' : '解答'} TikZ 绘图 ${index + 1}`);
                    deleteButton.innerHTML = '<i class="fa-solid fa-xmark" aria-hidden="true"></i>';
                    deleteButton.addEventListener('click', () => {
                        if (isContent) window.deleteContentTikzAsset(asset.id);
                        else window.deleteAnswerTikzAsset(asset.id);
                    });

                    card.append(image, label, editButton, deleteButton);
                    list.appendChild(card);
                });
            }

            window.renderContentTikzAssets = function() {
                renderTikzAssetCollection('content');
            };

            window.renderAnswerTikzAssets = function() {
                renderTikzAssetCollection('answer');
            };

            window.openTikzWorkbench = function(target = 'answer', assetId = null) {
                const modal = document.getElementById('answerTikzWorkbenchModal');
                const surface = modal && modal.querySelector('[data-modal-surface]');
                const normalizedTarget = target === 'content' ? 'content' : 'answer';
                const targetInput = document.getElementById(
                    normalizedTarget === 'content' ? 'editContent' : 'editAnswerMarkdown'
                );
                if (!modal || !surface || !targetInput) return;

                const asset = assetId
                    ? normalizedTikzAssets(normalizedTarget).find(item => item.id === assetId)
                    : null;
                tikzWorkbenchState.editorSession = EditorState.snapshot();
                tikzWorkbenchState.target = normalizedTarget;
                tikzWorkbenchState.editingAssetId = asset ? asset.id : null;
                tikzWorkbenchState.caretStart = targetInput.selectionStart || 0;
                tikzWorkbenchState.caretEnd = targetInput.selectionEnd || tikzWorkbenchState.caretStart;
                clearTikzReference();
                resetTikzWorkbenchPreview();

                document.getElementById('answerTikzInstruction').value = asset ? (asset.instruction || '') : '';
                document.getElementById('answerTikzWorkbenchCode').value = asset ? asset.tikz_code : '';
                const targetLabel = normalizedTarget === 'content' ? '题干' : '解答';
                document.getElementById('answerTikzWorkbenchHeading').textContent = asset
                    ? `修改${targetLabel} TikZ 绘图`
                    : `新增${targetLabel} TikZ 绘图`;
                document.getElementById('tikzWorkbenchTargetBadge').textContent = asset
                    ? `修改${targetLabel}绘图`
                    : `新增到${targetLabel}`;
                document.getElementById('insertAnswerTikzWorkbenchLabel').textContent = asset
                    ? `更新${targetLabel}中的绘图`
                    : `新增到${targetLabel}当前光标位置`;
                document.getElementById('tikzWorkbenchDescription').textContent = asset
                    ? `修改当前${targetLabel}绘图；预览通过后只更新这一幅图。`
                    : `创建一幅新的${targetLabel}绘图；不会覆盖已有绘图。`;
                document.getElementById('tikzWorkbenchContextHint').textContent = normalizedTarget === 'content'
                    ? '向 AI 提供当前题干，用于校正点名和几何关系。'
                    : '向 AI 提供题干与已输入解答，用于校正点名和几何关系。';
                document.getElementById('tikzWorkbenchInsertHint').textContent = asset
                    ? `预览通过后只更新当前${targetLabel}绘图，不会新增副本。`
                    : `预览通过后新增到${targetLabel}当前光标位置，不会覆盖已有绘图。`;
                document.getElementById('tikzWorkbenchReferenceHint').textContent = normalizedTarget === 'content'
                    ? '如果该图由 OCR 自动生成，此处会直接载入当时的原题图。'
                    : '建议只截取几何插图区域，AI 将参考其拓扑、标注与实虚线。';

                if (asset && asset.reference_image_path) {
                    setTikzReferencePath(
                        asset.reference_image_path,
                        normalizedTarget === 'content' ? '已载入 OCR 原题参考图' : '已载入参考图'
                    );
                }

                if (asset) {
                    const safePath = window.MathBankSafe.safeImageUrl(asset.image_path);
                    if (safePath) {
                        const preview = document.getElementById('answerTikzWorkbenchPreviewImage');
                        document.getElementById('answerTikzWorkbenchPlaceholder').classList.add('hidden');
                        preview.src = safePath;
                        preview.classList.remove('hidden');
                        tikzWorkbenchState.compiledPath = safePath;
                        tikzWorkbenchState.compiledCode = asset.tikz_code;
                        document.getElementById('insertAnswerTikzWorkbenchBtn').disabled = false;
                        setTikzWorkbenchStatus(
                            asset.reference_image_path ? '已载入源码与参考图' : '已载入可编辑源码',
                            'success'
                        );
                    } else {
                        setTikzWorkbenchStatus('已载入源码，请编译预览', 'warning');
                    }
                } else {
                    setTikzWorkbenchStatus('等待输入', 'idle');
                }

                modal.classList.remove('hidden');
                modal.classList.add('flex');
                window.MathBankModal.open(modal, { onEscape: window.closeTikzWorkbench });
                requestAnimationFrame(() => {
                    modal.classList.remove('opacity-0');
                    surface.classList.remove('scale-95');
                    surface.classList.add('scale-100');
                });
            };

            window.openContentTikzWorkbench = function(assetId = null) {
                window.openTikzWorkbench('content', assetId);
            };

            window.openAnswerTikzWorkbench = function(assetId = null) {
                window.openTikzWorkbench('answer', assetId);
            };

            window.closeTikzWorkbench = function() {
                if (tikzWorkbenchState.busy) {
                    showToast('TikZ 正在生成或编译，请稍候。', 'info');
                    return;
                }
                const modal = document.getElementById('answerTikzWorkbenchModal');
                const surface = modal && modal.querySelector('[data-modal-surface]');
                if (!modal || modal.classList.contains('hidden')) return;
                window.MathBankModal.close(modal);
                modal.classList.add('opacity-0');
                if (surface) {
                    surface.classList.remove('scale-100');
                    surface.classList.add('scale-95');
                }
                setTimeout(() => {
                    modal.classList.add('hidden');
                    modal.classList.remove('flex');
                    clearTikzReference();
                }, 200);
            };

            async function renderTikzWorkbenchCode(tikzCode, { adjustLabels = false } = {}) {
                const formData = new FormData();
                formData.append('tikz_code', tikzCode);
                formData.append('context', tikzContextText());
                formData.append('review_labels', 'true');
                if (adjustLabels) formData.append('adjust_labels', 'true');
                const response = await fetch('/api/render_tikz', { method: 'POST', body: formData });
                const data = await response.json().catch(() => ({}));
                if (!response.ok || data.status !== 'success') {
                    throw new Error(data.detail || data.message || 'TikZ 编译失败');
                }
                if (!EditorState.isCurrent(tikzWorkbenchState.editorSession)) {
                    throw new Error('当前编辑题目已变更，本次绘图结果已丢弃。');
                }
                const source = document.getElementById('answerTikzWorkbenchCode');
                if (source.value.trim() !== tikzCode.trim()) {
                    throw new Error('源码在编译期间已修改，请重新预览。');
                }
                const safePath = window.MathBankSafe.safeImageUrl(data.image_path);
                if (!safePath) throw new Error('服务器返回了无效的预览图路径。');
                const compiledCode = data.tikz_code || tikzCode;
                if (data.tikz_code) source.value = compiledCode;

                const preview = document.getElementById('answerTikzWorkbenchPreviewImage');
                document.getElementById('answerTikzWorkbenchPlaceholder').classList.add('hidden');
                preview.src = `${safePath}?t=${Date.now()}`;
                preview.classList.remove('hidden');
                tikzWorkbenchState.compiledPath = safePath;
                tikzWorkbenchState.compiledCode = compiledCode.trim();
                document.getElementById('insertAnswerTikzWorkbenchBtn').disabled = false;
                if (data.label_collisions?.length) {
                    setTikzWorkbenchStatus(`${data.label_collisions.join('、')} 标注与线条重叠，请调整`, 'warning');
                } else if (data.circle_review?.status === 'unverified') {
                    setTikzWorkbenchStatus('编译成功，圆的几何条件待核对', 'warning');
                } else {
                    setTikzWorkbenchStatus(
                        tikzWorkbenchState.editingAssetId ? '编译成功，可更新' : '编译成功，可新增',
                        'success'
                    );
                }
                return safePath;
            }

            window.generateTikzWithAI = async function() {
                const instruction = document.getElementById('answerTikzInstruction').value.trim();
                const existingTikz = document.getElementById('answerTikzWorkbenchCode').value.trim();
                if (
                    !instruction
                    && !existingTikz
                    && !tikzWorkbenchState.referenceFile
                    && !tikzWorkbenchState.referencePath
                ) {
                    showToast('请输入绘图要求、添加参考图或填入 TikZ 源码。', 'error');
                    return;
                }
                setTikzWorkbenchBusy(true, 'AI 正在构造几何关系…');
                try {
                    const formData = new FormData();
                    formData.append('instruction', instruction);
                    formData.append('context', tikzContextText());
                    formData.append('existing_tikz', existingTikz);
                    if (tikzWorkbenchState.referenceFile) {
                        formData.append('reference_image', tikzWorkbenchState.referenceFile);
                    } else if (tikzWorkbenchState.referencePath) {
                        formData.append('reference_image_path', tikzWorkbenchState.referencePath);
                    }
                    const response = await fetch('/api/ai/draw_tikz', { method: 'POST', body: formData });
                    const data = await response.json().catch(() => ({}));
                    if (!response.ok || data.status !== 'success' || !data.tikz_code) {
                        throw new Error(data.detail || data.message || 'AI 未返回可用的 TikZ 源码');
                    }
                    if (!EditorState.isCurrent(tikzWorkbenchState.editorSession)) return;
                    if (data.reference_image_path) {
                        setTikzReferencePath(
                            data.reference_image_path,
                            '已保留新参考图，保存题目后将清理旧图'
                        );
                    }
                    document.getElementById('answerTikzWorkbenchCode').value = data.tikz_code;
                    document.getElementById('answerTikzSourceDetails').open = false;
                    setTikzWorkbenchBusy(true, '源码已生成，正在安全编译…');
                    await renderTikzWorkbenchCode(data.tikz_code, { adjustLabels: true });
                } catch (error) {
                    setTikzWorkbenchStatus('生成或编译失败', 'error');
                    showToast(error.message || 'AI TikZ 绘图失败', 'error');
                } finally {
                    setTikzWorkbenchBusy(false);
                }
            };

            window.compileTikzWorkbench = async function() {
                const tikzCode = document.getElementById('answerTikzWorkbenchCode').value.trim();
                if (!tikzCode) {
                    showToast('请先输入或生成 TikZ 源码。', 'error');
                    return;
                }
                setTikzWorkbenchBusy(true, '正在安全编译 TikZ…');
                try {
                    await renderTikzWorkbenchCode(tikzCode);
                } catch (error) {
                    setTikzWorkbenchStatus('编译失败', 'error');
                    document.getElementById('answerTikzSourceDetails').open = true;
                    showToast(error.message || 'TikZ 编译失败', 'error');
                } finally {
                    setTikzWorkbenchBusy(false);
                }
            };

            function insertMarkdownAtSavedCursor(textarea, markdown) {
                const start = Math.min(tikzWorkbenchState.caretStart, textarea.value.length);
                const end = Math.min(tikzWorkbenchState.caretEnd, textarea.value.length);
                const before = textarea.value.slice(0, start);
                const after = textarea.value.slice(end);
                const prefix = before && !before.endsWith('\n\n') ? (before.endsWith('\n') ? '\n' : '\n\n') : '';
                const suffix = after && !after.startsWith('\n\n') ? (after.startsWith('\n') ? '\n' : '\n\n') : '';
                const insertion = `${prefix}${markdown}${suffix}`;
                textarea.value = before + insertion + after;
                const nextPosition = before.length + insertion.length;
                textarea.setSelectionRange(nextPosition, nextPosition);
            }

            window.applyTikzWorkbench = function() {
                const tikzCode = document.getElementById('answerTikzWorkbenchCode').value.trim();
                const imagePath = window.MathBankSafe.safeImageUrl(tikzWorkbenchState.compiledPath);
                if (!imagePath || !tikzCode || tikzCode !== tikzWorkbenchState.compiledCode) {
                    showToast('源码已改动或尚未编译，请先点击“编译预览”。', 'error');
                    return;
                }
                if (!EditorState.isCurrent(tikzWorkbenchState.editorSession)) {
                    showToast('当前编辑题目已变更，请重新打开绘图工作台。', 'error');
                    return;
                }

                const instruction = document.getElementById('answerTikzInstruction').value.trim();
                const referencePath = window.MathBankSafe.safeImageUrl(
                    tikzWorkbenchState.referencePath
                );
                if (tikzWorkbenchState.target === 'content') {
                    const contentInput = document.getElementById('editContent');
                    if (!contentInput) return;
                    const editingIndex = TikzState.contentAssets.findIndex(
                        asset => asset.id === tikzWorkbenchState.editingAssetId
                    );
                    const assetId = editingIndex >= 0
                        ? TikzState.contentAssets[editingIndex].id
                        : `tikz_${Date.now()}_${Math.random().toString(36).slice(2, 8)}`;
                    const nextAsset = {
                        id: assetId,
                        image_path: imagePath,
                        tikz_code: tikzCode,
                        instruction: instruction
                    };
                    if (referencePath) nextAsset.reference_image_path = referencePath;

                    let oldPath = '';
                    if (editingIndex >= 0) {
                        oldPath = TikzState.contentAssets[editingIndex].image_path;
                        if (oldPath && contentInput.value.includes(oldPath)) {
                            contentInput.value = contentInput.value.split(oldPath).join(imagePath);
                        } else if (!contentInput.value.includes(imagePath)) {
                            insertMarkdownAtSavedCursor(contentInput, `![TikZ 几何图](${imagePath})`);
                        }
                        TikzState.contentAssets.splice(editingIndex, 1, nextAsset);
                    } else {
                        insertMarkdownAtSavedCursor(contentInput, `![TikZ 几何图](${imagePath})`);
                        TikzState.contentAssets.push(nextAsset);
                    }
                    if (!uploadedImages.includes(imagePath)) uploadedImages.push(imagePath);
                    contentInput.dispatchEvent(new Event('input'));
                    if (oldPath && oldPath !== imagePath) {
                        removeUploadedPathIfUnused(oldPath);
                    }
                    renderIllustrationBadges();
                    window.renderContentTikzAssets();
                    window.closeTikzWorkbench();
                    contentInput.focus({ preventScroll: true });
                    showToast(editingIndex >= 0
                        ? 'TikZ 绘图已更新，请保存题目。'
                        : '已新增一幅 TikZ 绘图到题干。');
                    return;
                }

                const answerInput = document.getElementById('editAnswerMarkdown');
                const editingIndex = TikzState.answerAssets.findIndex(
                    asset => asset.id === tikzWorkbenchState.editingAssetId
                );
                const assetId = editingIndex >= 0
                    ? TikzState.answerAssets[editingIndex].id
                    : `tikz_${Date.now()}_${Math.random().toString(36).slice(2, 8)}`;
                const nextAsset = {
                    id: assetId,
                    image_path: imagePath,
                    tikz_code: tikzCode,
                    instruction: instruction
                };
                if (referencePath) nextAsset.reference_image_path = referencePath;

                if (editingIndex >= 0) {
                    const oldPath = TikzState.answerAssets[editingIndex].image_path;
                    if (answerInput.value.includes(oldPath)) {
                        answerInput.value = answerInput.value.split(oldPath).join(imagePath);
                    } else {
                        insertMarkdownAtSavedCursor(answerInput, `![TikZ 几何图](${imagePath})`);
                    }
                    TikzState.answerAssets.splice(editingIndex, 1, nextAsset);
                } else {
                    insertMarkdownAtSavedCursor(answerInput, `![TikZ 几何图](${imagePath})`);
                    TikzState.answerAssets.push(nextAsset);
                }

                answerInput.dispatchEvent(new Event('input'));
                if (typeof window.syncAnswerImagesFromMarkdown === 'function') {
                    window.syncAnswerImagesFromMarkdown();
                }
                window.renderAnswerTikzAssets();
                window.closeTikzWorkbench();
                answerInput.focus({ preventScroll: true });
                showToast(editingIndex >= 0 ? 'TikZ 绘图已更新，请保存题目。' : '已新增一幅 TikZ 绘图到解答。');
            };

            function removeUploadedPathIfUnused(path, excludedAsset = null) {
                const safePath = window.MathBankSafe.safeImageUrl(path);
                if (!safePath) return;
                const content = document.getElementById('editContent').value;
                const answer = document.getElementById('editAnswerMarkdown').value;
                if (content.includes(safePath) || answer.includes(safePath)) return;
                const usedByContentAsset = normalizedContentTikzAssets().some(asset => {
                    return !(excludedAsset && excludedAsset.target === 'content' && asset.id === excludedAsset.id)
                        && (asset.image_path === safePath || asset.reference_image_path === safePath);
                });
                if (usedByContentAsset) return;
                const usedByAnswerAsset = normalizedAnswerTikzAssets().some(asset => {
                    return !(excludedAsset && excludedAsset.target === 'answer' && asset.id === excludedAsset.id)
                        && (asset.image_path === safePath || asset.reference_image_path === safePath);
                });
                if (usedByAnswerAsset) return;
                uploadedImages = uploadedImages.filter(item => item !== safePath);
            }

            window.deleteContentTikzAsset = function(assetId) {
                const asset = normalizedContentTikzAssets().find(item => item.id === assetId);
                if (!asset || !confirm('确定从题干中删除这幅 TikZ 绘图吗？')) return;
                const contentInput = document.getElementById('editContent');
                if (asset.image_path) {
                    const escapedPath = asset.image_path.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
                    contentInput.value = contentInput.value
                        .replace(new RegExp(`!\\[[^\\]]*\\]\\(${escapedPath}\\)`, 'g'), '')
                        .replace(/\n{3,}/g, '\n\n');
                }
                const referencePath = asset.reference_image_path;
                TikzState.contentAssets = TikzState.contentAssets.filter(item => item.id !== assetId);
                contentInput.dispatchEvent(new Event('input'));
                removeUploadedPathIfUnused(asset.image_path, { target: 'content', id: assetId });
                removeUploadedPathIfUnused(referencePath, { target: 'content', id: assetId });
                renderIllustrationBadges();
                window.renderContentTikzAssets();
                showToast('TikZ 绘图已从题干中移除。', 'info');
            };

            window.deleteAnswerTikzAsset = function(assetId) {
                const asset = normalizedAnswerTikzAssets().find(item => item.id === assetId);
                if (!asset || !confirm('确定从解答中删除这幅 TikZ 绘图吗？')) return;
                const answerInput = document.getElementById('editAnswerMarkdown');
                const escapedPath = asset.image_path.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
                answerInput.value = answerInput.value
                    .replace(new RegExp(`!\\[[^\\]]*\\]\\(${escapedPath}\\)`, 'g'), '')
                    .replace(/\n{3,}/g, '\n\n');
                TikzState.answerAssets = TikzState.answerAssets.filter(item => item.id !== assetId);
                answerInput.dispatchEvent(new Event('input'));
                if (typeof window.syncAnswerImagesFromMarkdown === 'function') window.syncAnswerImagesFromMarkdown();
                removeUploadedPathIfUnused(asset.image_path, { target: 'answer', id: assetId });
                removeUploadedPathIfUnused(asset.reference_image_path, { target: 'answer', id: assetId });
                renderIllustrationBadges();
                window.renderAnswerTikzAssets();
                showToast('TikZ 绘图已从解答中移除。', 'info');
            };

            const referenceInput = document.getElementById('answerTikzReferenceInput');
            const referenceDropZone = document.getElementById('answerTikzReferenceDropZone');
            const removeReferenceButton = document.getElementById('removeAnswerTikzReferenceBtn');
            const workbenchModal = document.getElementById('answerTikzWorkbenchModal');
            referenceInput.addEventListener('change', () => setTikzReferenceFile(referenceInput.files[0]));
            referenceDropZone.addEventListener('click', event => {
                if (!event.target.closest('#removeAnswerTikzReferenceBtn')) referenceInput.click();
            });
            referenceDropZone.addEventListener('keydown', event => {
                if (event.key === 'Enter' || event.key === ' ') {
                    event.preventDefault();
                    referenceInput.click();
                }
            });
            referenceDropZone.addEventListener('dragover', event => {
                event.preventDefault();
                referenceDropZone.classList.add('border-indigo-500', 'bg-indigo-50');
            });
            referenceDropZone.addEventListener('dragleave', () => {
                referenceDropZone.classList.remove('border-indigo-500', 'bg-indigo-50');
            });
            referenceDropZone.addEventListener('drop', event => {
                event.preventDefault();
                referenceDropZone.classList.remove('border-indigo-500', 'bg-indigo-50');
                setTikzReferenceFile(event.dataTransfer.files[0]);
            });
            removeReferenceButton.addEventListener('click', event => {
                event.stopPropagation();
                clearTikzReference();
                setTikzWorkbenchStatus('参考图已移除', 'idle');
            });
            workbenchModal.addEventListener('paste', event => {
                const imageItem = Array.from(event.clipboardData && event.clipboardData.items || [])
                    .find(item => item.type && item.type.startsWith('image/'));
                if (!imageItem) return;
                event.preventDefault();
                setTikzReferenceFile(imageItem.getAsFile());
            });
            document.getElementById('answerTikzWorkbenchCode').addEventListener('input', event => {
                if (event.target.value.trim() !== tikzWorkbenchState.compiledCode) {
                    document.getElementById('insertAnswerTikzWorkbenchBtn').disabled = true;
                    setTikzWorkbenchStatus('源码已修改，请重新编译', 'warning');
                }
            });
            window.renderAnswerTikzAssets();

            window.extractTikzCodeFromTextarea = function(textareaId) {
                const textarea = document.getElementById(textareaId);
                if (!textarea) return;
                
                let text = textarea.value;
                const tikzRegex = /(\\begin\s*\{\s*tikzpicture\s*\}[\s\S]*?\\end\s*\{\s*tikzpicture\s*\})/i;
                const match = text.match(tikzRegex);
                
                if (match) {
                    const tikzBlock = match[1].trim();
                    const isContent = (textareaId === 'editContent');

                    // Clear from textarea
                    text = text.replace(tikzRegex, '').trim();
                    textarea.value = text;
                    textarea.dispatchEvent(new Event('input'));
                    
                    if (typeof window.openTikzWorkbench === 'function') {
                        const editorSession = EditorState.snapshot();
                        const targetName = isContent ? '题干' : '解答';
                        showToast(`🎉 检测到${targetName}中的 TikZ 代码！已自动提取并开始编译。`, 'info');
                        setTimeout(() => {
                            if (!EditorState.isCurrent(editorSession)) return;
                            window.openTikzWorkbench(isContent ? 'content' : 'answer');
                            const workbenchCode = document.getElementById('answerTikzWorkbenchCode');
                            if (workbenchCode) workbenchCode.value = tikzBlock;
                            window.compileTikzWorkbench();
                        }, 200);
                    }
                }
            };
        });

        // 单题一键补全/重生成 AI 解答
        async function generateSingleAnswer(index) {
            const answerGeneration = parsedQuestionsGeneration;
            const q = parsedQuestionsData[index];
            if (!q) return;
            const card = document.getElementById(`parsed-card-${index}`);
            if (!card) return;
            const answerSnapshot = parsedSourceReviewSnapshot(index, q);
            const [answerContent] = JSON.parse(answerSnapshot);
            if (!answerContent.trim()) {
                showToast(`第 ${index + 1} 题的题干内容不能为空。`, 'warning');
                return;
            }
            const requestIsCurrent = () => isParsedQuestionSaveContextCurrent(
                answerGeneration,
                index,
                q
            );

            const btn = card.querySelector('.card-solve-btn');
            const answerTextarea = card.querySelector('.card-answer-textarea');
            const answerPrev = card.querySelector('.card-answer-preview');
            
            if (btn) {
                btn.disabled = true;
                btn.innerHTML = '<i class="fa-solid fa-spinner animate-spin"></i><span>AI 解答中...</span>';
            }
            if (answerPrev) {
                answerPrev.innerHTML = '<div class="flex items-center space-x-2 text-indigo-600 font-bold text-xs py-2"><i class="fa-solid fa-brain animate-bounce"></i><span>AI 正在深入推导解答步骤，请稍候...</span></div>';
            }

            try {
                const formData = new FormData();
                formData.append('content', answerContent);
                formData.append('question_type', q.question_type || 'detailed_answer');
                formData.append('stream', 'false');
                if (typeof systemPreferSolveModel !== 'undefined') {
                    formData.append('model', systemPreferSolveModel);
                }
                const thinkingToggle = document.getElementById('aiThinkingToggle');
                formData.append('thinking', thinkingToggle && thinkingToggle.checked ? 'enabled' : 'disabled');

                const res = await fetch('/api/ai/solve', {
                    method: 'POST',
                    headers: {
                        'X-Local-Token': localStorage.getItem('local_token') || ''
                    },
                    body: formData
                });
                if (!requestIsCurrent()) return;
                
                if (!res.ok) {
                    const err = await res.json();
                    if (!requestIsCurrent()) return;
                    throw new Error(err.message || `HTTP ${res.status}`);
                }

                const data = await res.json();
                if (!requestIsCurrent()) return;
                if (parsedSourceReviewSnapshot(index, q) !== answerSnapshot) {
                    showToast(`第 ${index + 1} 题在生成期间已修改，本次解答未覆盖当前内容。`, 'info');
                    renderCurrentParsedCardPreview(index);
                    return;
                }
                if (data.status === 'success' && data.solution) {
                    q.answer_markdown = data.solution;
                    if (answerTextarea) answerTextarea.value = data.solution;
                    updateParsedSavedState(index);
                    window.MathBankDocumentImportSession?.saveSoon();
                    invalidateParsedSourceReview(index);
                    invalidateParsedDuplicateCheck(index);
                    renderCurrentParsedCardPreview(index);
                    showToast(`第 ${index + 1} 题 AI 解析生成成功！`, 'success');
                } else {
                    throw new Error(data.message || '生成解答失败');
                }
            } catch (err) {
                if (!requestIsCurrent()) return;
                console.error(err);
                showToast(`生成第 ${index + 1} 题解答失败: ${err.message}`, 'error');
                renderCurrentParsedCardPreview(index);
            } finally {
                if (requestIsCurrent() && btn) {
                    btn.disabled = false;
                    btn.innerHTML = q.answer_markdown ? '<i class="fa-solid fa-wand-magic-sparkles text-indigo-500"></i><span>重生成解析</span>' : '<i class="fa-solid fa-wand-magic-sparkles text-indigo-500"></i><span>AI 生成解析</span>';
                }
            }
        }

        // 智能并发队列解答生成器
        async function processAsyncAnswerGeneration(questions, generation = parsedQuestionsGeneration) {
            if (!questions || questions.length === 0) return;
            const requestIsCurrent = () => generation === parsedQuestionsGeneration &&
                questions === parsedQuestionsData;
            if (!requestIsCurrent()) return;

            const needAnswersIndices = [];
            let skippedCount = 0;
            questions.forEach((q, idx) => {
                const [, currentAnswer] = JSON.parse(parsedSourceReviewSnapshot(idx, q));
                const ans = currentAnswer.trim();
                // 保留所有已有答案，包括 A、2 等简短原版答案。
                if (!ans) {
                    needAnswersIndices.push(idx);
                }
            });

            if (needAnswersIndices.length === 0) {
                if (!skippedCount) appendImportLog('试卷成功提取到所有原版参考答案/解析，无须额外推导。', 'success');
                return;
            }

            appendImportLog(`已开启 AI 自动解析，正在为 ${needAnswersIndices.length} 道题目并发推导解答步骤 (并发上限: 3)...`, 'info');

            // 对应卡片设置加载排队 UI
            needAnswersIndices.forEach(idx => {
                const card = document.getElementById(`parsed-card-${idx}`);
                if (card) {
                    const answerPrev = card.querySelector('.card-answer-preview');
                    if (answerPrev) {
                        answerPrev.innerHTML = '<div class="flex items-center space-x-1.5 text-indigo-600 font-bold text-[10px] py-1 animate-pulse"><i class="fa-solid fa-spinner animate-spin"></i><span>AI 队列排队中，准备推导解答...</span></div>';
                    }
                }
            });

            // 控制并发池 (Concurrency Limit: 3)
            const MAX_CONCURRENCY = 3;
            let finishedCount = 0;
            let failedCount = 0;
            let currentPointer = 0;

            async function worker() {
                while (currentPointer < needAnswersIndices.length) {
                    if (!requestIsCurrent()) return;
                    const taskIdx = needAnswersIndices[currentPointer++];
                    const q = questions[taskIdx];
                    if (!q) continue;
                    const answerSnapshot = parsedSourceReviewSnapshot(taskIdx, q);
                    const [answerContent, currentAnswer] = JSON.parse(answerSnapshot);
                    if (currentAnswer.trim() || !answerContent.trim()) {
                        skippedCount++;
                        renderCurrentParsedCardPreview(taskIdx);
                        continue;
                    }

                    const card = document.getElementById(`parsed-card-${taskIdx}`);
                    if (card) {
                        const answerPrev = card.querySelector('.card-answer-preview');
                        if (answerPrev) {
                            answerPrev.innerHTML = '<div class="flex items-center space-x-1.5 text-indigo-600 font-bold text-[10px] py-1"><i class="fa-solid fa-brain animate-bounce"></i><span>AI 正在深入推导解答...</span></div>';
                        }
                    }

                    try {
                        const formData = new FormData();
                        formData.append('content', answerContent);
                        formData.append('question_type', q.question_type || 'detailed_answer');
                        formData.append('stream', 'false');
                        if (typeof systemPreferSolveModel !== 'undefined') {
                            formData.append('model', systemPreferSolveModel);
                        }
                        const thinkingToggle = document.getElementById('aiThinkingToggle');
                        formData.append('thinking', thinkingToggle && thinkingToggle.checked ? 'enabled' : 'disabled');

                        const res = await fetch('/api/ai/solve', {
                            method: 'POST',
                            headers: {
                                'X-Local-Token': localStorage.getItem('local_token') || ''
                            },
                            body: formData
                        });
                        if (!requestIsCurrent()) return;

                        if (!res.ok) throw new Error(`HTTP ${res.status}`);
                        if (res.ok) {
                            const data = await res.json();
                            if (!requestIsCurrent()) return;
                            if (parsedSourceReviewSnapshot(taskIdx, q) !== answerSnapshot) {
                                skippedCount++;
                                appendImportLog(`第 ${taskIdx + 1} 题在生成期间已修改，本次解答未覆盖当前内容。`, 'warning');
                                renderCurrentParsedCardPreview(taskIdx);
                                continue;
                            }
                            if (data.status === 'success' && data.solution) {
                                q.answer_markdown = data.solution;
                                invalidateParsedDuplicateCheck(taskIdx);
                                finishedCount++;
                                appendImportLog(`[解答进度 ${finishedCount}/${needAnswersIndices.length}] 第 ${taskIdx + 1} 题 AI 解析生成完毕。`, 'success');
                                if (card) {
                                    const answerTextarea = card.querySelector('.card-answer-textarea');
                                    if (answerTextarea) answerTextarea.value = data.solution;
                                    updateParsedSavedState(taskIdx);
                                    window.MathBankDocumentImportSession?.saveSoon();
                                    invalidateParsedSourceReview(taskIdx);
                                    renderCurrentParsedCardPreview(taskIdx);
                                    const btn = card.querySelector('.card-solve-btn');
                                    if (btn) btn.innerHTML = '<i class="fa-solid fa-wand-magic-sparkles text-indigo-500"></i><span>重生成解析</span>';
                                }
                            } else {
                                throw new Error(data.message || '生成解答失败');
                            }
                        }
                    } catch (e) {
                        if (!requestIsCurrent()) return;
                        failedCount++;
                        appendImportLog(`第 ${taskIdx + 1} 题解析生成失败：${e.message}，可在题目卡片中重试。`, 'warning');
                        console.error(`第 ${taskIdx + 1} 题推导解答失败:`, e);
                        if (card) {
                            renderCurrentParsedCardPreview(taskIdx);
                        }
                    }
                }
            }

            const workers = [];
            for (let i = 0; i < Math.min(MAX_CONCURRENCY, needAnswersIndices.length); i++) {
                workers.push(worker());
            }
            await Promise.all(workers);
            if (!requestIsCurrent()) return;
            appendImportLog(`AI 解答生成结束：成功 ${finishedCount} 题，失败 ${failedCount} 题。${skippedCount ? `另有 ${skippedCount} 题因待核对或内容变化已暂缓。` : ''}`, failedCount || skippedCount ? 'warning' : 'success');
        }

        window.generateSingleAnswer = generateSingleAnswer;
        window.processAsyncAnswerGeneration = processAsyncAnswerGeneration;
        window.openParsedDuplicateReview = openParsedDuplicateReview;
        window.closeParsedDuplicateReviewModal = closeParsedDuplicateReviewModal;
        window.associateRelatedQuestion = associateRelatedQuestion;
        window.clearRelatedQuestion = clearRelatedQuestion;

        // Hand off only to an idle review area. A pending paper, queue review
        // or late local restore keeps ownership of the current editor.
        window.MathBankAssistantReview = {
            ready() {
                return !window.MathBankDocumentQueue?.active() && !window.currentPdfTaskId
                    && !window.MathBankDocumentImportSession?.isProject()
                    && window.MathBankDocumentQueueImport.ready(false)
                    && (!document.getElementById('importPaperTitle').value.trim()
                        || (parsedQuestionsData.length && parsedQuestionsData.every(q => q.saved)));
            },
            show(batch) {
                if (!this.ready()) throw new Error('请先完成当前试卷的校对，或清空当前导入区。');
                if (batch.version_code !== window.activeCurriculumVersion) {
                    throw new Error('教材版本已变化，请刷新页面后重试。');
                }
                beginDocumentImportTask({skipCancellation: true});
                window.MathBankDocumentImportSession.prepareNewImport();
                window.pdfPageImages = [];
                window.pdfPageNumbers = [];
                document.getElementById('importPaperTitle').value = batch.title;
                window.MathBankDocumentImportSession.showQuestions(batch.questions);
                window.MathBankDocumentImportSession.saveSoon();
                syncImportStep();
            },
        };

        // Queue review follows the same editor and import receipt path as a single document.
        window.MathBankDocumentQueueImport = {
            ready(allowUnsaved) {
                return !activeDocumentCreation && !activeDocumentPoll && !parsedBatchSaveInFlight
                    && !window.currentTexReadToken
                    && document.getElementById('importLoadingState').classList.contains('hidden')
                    && !window.currentPdfFile && !window.currentDocxFile && !batchSelectedImages.length
                    && !document.getElementById('importLatexContent').value.trim()
                    && !parsedQuestionSaveInFlight.size
                    && !(window.activePdfCropSession && !window.activePdfCropSession.closed)
                    && (allowUnsaved || !parsedQuestionsData.some(question => !question.saved));
            },
            options(kind) {
                if (kind === 'tex' || kind === 'markdown') return {};
                if (kind === 'docx') {
                    return {docx_verify_suspicions: String(selectedDocxSourceVerification())};
                }
                const engine = document.getElementById('pdfOcrEngine')?.value || 'existing';
                const provider = document.getElementById('pdfParseProvider')?.value || '';
                const model = document.getElementById('pdfParseModel')?.value.trim() || '';
                return {
                    pdf_strategy: selectedPdfStrategy(),
                    page_range: '',
                    pdf_verify_suspicions: String(document.getElementById('pdfVerifySuspicions')?.checked !== false),
                    pdf_ocr_engine: engine,
                    pdf_mineru_figures: engine === 'mineru' ? '' : document.getElementById('pdfMineruFigures')?.value || 'system',
                    whole_page_ocr_dpi: document.getElementById('pdfWholePageOcrDpi')?.value || '150',
                    pdf_parse_model: provider && model ? `${provider}/${model}` : '',
                };
            },
            snapshot() {
                parsedQuestionsData.forEach((question, index) => updateParsedSavedState(index));
                return window.MathBankDocumentImportSession.snapshotQueueReview();
            },
            show(job) {
                const session = window.MathBankDocumentImportSession;
                const task = job.task;
                session.prepareNewImport();
                beginDocumentImportTask({skipCancellation: true, skipQueueSnapshot: true});
                invalidateImportTextRead();
                window.currentPdfFile = null;
                window.currentDocxFile = null;
                window.currentPdfTaskId = job.taskId;
                window.currentDocumentClientRequestId = job.id;
                window.pdfPageImages = task.page_images || [];
                window.pdfPageNumbers = task.page_numbers || [];
                document.getElementById('importLatexContent').value = '';
                document.getElementById('texFileName').textContent = job.name;
                document.getElementById('importPaperTitle').value = job.title;
                window.currentTexDiagnostics = null;
                setImportTextSourceFormat(job.kind);
                updateImportSourceView(job.kind);
                document.getElementById('importSourceDetails').open = false;
                document.getElementById('texImagesSection').hidden = true;
                document.getElementById('importFileSummary').classList.add('hidden');
                document.getElementById('pdfPageRangeContainer').classList.add('hidden');
                document.getElementById('texFileIcon').className = 'fa-solid fa-file-circle-check text-brand-500 text-xl mb-1.5';
                const questions = JSON.parse(JSON.stringify(job.questions));
                session.begin({documentType: job.kind, taskId: job.taskId, clientRequestId: job.id,
                    phase: task.status, paperTitle: job.title, partial: task.partial === true,
                    diagnostics: task.diagnostics, canResume: task.can_resume, resumeAction: task.resume_action,
                    sourceAvailable: task.source_available, projectId: task.project_id, projectRevision: task.project_revision});
                session.showQuestions(questions);
                renderSourceIntegrityReport(task.diagnostics);
                session.completed(task, parsedQuestionsData);
                startDocumentResultRetention(job.taskId);
                document.getElementById('importPlaceholder').classList.add('hidden');
                document.getElementById('importLoadingState').classList.add('hidden');
                document.getElementById('parsedQuestionsWrapper').classList.remove('hidden');
            },
        };
