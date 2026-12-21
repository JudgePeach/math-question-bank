(() => {
    'use strict';

    const get = name => document.getElementById('studio' + name);
    const dialog = get('Dialog');
    const shell = dialog.querySelector('.lesson-shell');
    const reading = get('Reading');
    const solution = get('Solution');
    const sheets = ['InkSheet', 'AnswerInk'].map(name => {
        const layer = get(name);
        const [defs, content, cursor] = layer.children;
        return {layer, defs, content, cursor};
    });
    const modes = [...dialog.querySelectorAll('[data-ink-mode]')];
    const inkOptions = modes.filter(button => button.hasAttribute('aria-controls')).map(button => ({
        button, panel: document.getElementById(button.getAttribute('aria-controls')),
    }));
    const inkOptionsOpen = () => inkOptions.some(({panel}) => !panel.hidden);
    const customColor = get('CustomColor');
    const [penWidths, penColors, eraserWidths] = ['pen-width', 'pen-color', 'eraser-width'].map(name =>
        [...dialog.querySelectorAll(`[data-${name}]`)]
    );
    let penWidth = Number(dialog.querySelector('[data-pen-width][aria-pressed=true]').dataset.penWidth);
    let penColor = dialog.querySelector('[data-pen-color][aria-pressed=true]').dataset.penColor;
    let eraserWidth = Number(dialog.querySelector('[data-eraser-width][aria-pressed=true]').dataset.eraserWidth);
    let lesson = null;
    let pending = null;
    let stroke = null;
    let nextInkId = 0;

    function currentInk() {
        return lesson?.ink.get(lesson.index);
    }

    function endStroke() {
        for (const {cursor} of sheets) cursor.setAttribute('hidden', '');
        if (!stroke) return;
        const {sheet: {layer}, pointer} = stroke;
        stroke = null;
        if (layer.hasPointerCapture(pointer)) layer.releasePointerCapture(pointer);
    }

    function updateInkTools() {
        const ink = currentInk();
        dialog.classList.toggle('lesson-ready', Boolean(lesson?.item));
        modes.forEach(button => { button.disabled = button !== get('Select') && !lesson?.item; });
        get('InkUndo').disabled = !lesson?.item || !ink?.past.length;
        get('InkRedo').disabled = !lesson?.item || !ink?.future.length;
        get('InkClear').disabled = !lesson?.item || !ink?.marks.length;
    }

    function svgNode(sheet, tag, attributes = {}) {
        const node = document.createElementNS(sheet.layer.namespaceURI, tag);
        for (const [key, value] of Object.entries(attributes)) node.setAttribute(key, value);
        return node;
    }

    function maskPenStroke(pen, erase) {
        // Each prior pen stroke keeps its own mask. Ink added later paints over the erased area.
        const {sheet, node, bounds} = pen;
        const id = node.id + '-mask';
        let mask = sheet.defs.querySelector('#' + id);
        if (!mask) {
            const {left, top, right, bottom} = bounds;
            const area = {x: left, y: top, width: right - left, height: bottom - top};
            mask = svgNode(sheet, 'mask', {id, maskUnits: 'userSpaceOnUse', ...area});
            mask.append(svgNode(sheet, 'rect', {...area, fill: 'white'}));
            sheet.defs.append(mask);
            node.setAttribute('mask', `url(#${id})`);
        }
        mask.append(svgNode(sheet, 'use', {href: '#' + erase.node.id}));
    }

    function renderInk() {
        for (const {content, defs} of sheets) {
            content.replaceChildren();
            defs.replaceChildren();
        }
        for (const mark of currentInk()?.marks || []) {
            if (mark.targets) {
                mark.sheet.defs.append(mark.node);
                for (const pen of mark.targets) maskPenStroke(pen, mark);
            } else {
                mark.node.removeAttribute('mask');
                mark.sheet.content.append(mark.node);
            }
        }
        updateInkTools();
    }

    function rememberInk(ink) {
        ink.past.push(ink.marks);
        if (ink.past.length > 32) ink.past.shift();
        ink.future.length = 0;
    }

    function addInk(ink, mark) {
        rememberInk(ink);
        ink.marks = [...ink.marks, mark];
        get('Status').textContent = '';
        updateInkTools();
    }

    function selectOption(buttons, selected) {
        buttons.forEach(button => button.setAttribute('aria-pressed', String(button === selected)));
    }

    function showInkOptions(mode = '') {
        for (const {button, panel} of inkOptions) {
            const expanded = button.dataset.inkMode === mode;
            panel.hidden = !expanded;
            button.setAttribute('aria-expanded', String(expanded));
        }
    }

    function setMode(mode, showOptions = false) {
        endStroke();
        dialog.dataset.inkMode = mode;
        selectOption(modes, modes.find(button => button.dataset.inkMode === mode));
        showInkOptions(showOptions && mode !== 'select' ? mode : '');
    }

    for (const button of modes) {
        button.addEventListener('click', () => setMode(button.dataset.inkMode, button.getAttribute('aria-expanded') !== 'true'));
    }
    for (const button of penWidths) {
        button.addEventListener('click', () => {
            penWidth = Number(button.dataset.penWidth);
            selectOption(penWidths, button);
        });
    }
    for (const button of penColors) {
        button.addEventListener('click', () => {
            penColor = button.dataset.penColor;
            selectOption(penColors, button);
            customColor.parentElement.classList.remove('lesson-color-selected');
        });
    }
    for (const event of ['click', 'input', 'change']) {
        customColor.addEventListener(event, () => {
            penColor = customColor.value;
            selectOption(penColors);
            customColor.parentElement.classList.add('lesson-color-selected');
            customColor.parentElement.style.setProperty('--ink-sample', penColor);
        });
    }
    for (const button of eraserWidths) {
        button.addEventListener('click', () => {
            eraserWidth = Number(button.dataset.eraserWidth);
            selectOption(eraserWidths, button);
        });
    }
    dialog.addEventListener('pointerdown', event => {
        if (inkOptionsOpen() && !event.target.closest('.lesson-ink-options, button[data-ink-mode]')) showInkOptions();
    });

    function sheetPoint(layer, event) {
        const box = layer.getBoundingClientRect();
        const pane = layer.closest('.lesson-reading').getBoundingClientRect();
        return [
            Math.max(pane.left, Math.min(pane.right, event.clientX)) - box.left,
            Math.max(pane.top, Math.min(pane.bottom, event.clientY)) - box.top,
        ].map(value => Math.round(value * 10) / 10);
    }

    function sweepBounds([x1, y1], [x2, y2], padding) {
        return {
            left: Math.min(x1, x2) - padding, top: Math.min(y1, y2) - padding,
            right: Math.max(x1, x2) + padding, bottom: Math.max(y1, y2) + padding,
        };
    }

    function eraseInk(from, to) {
        const {ink, mark, sheet} = stroke;
        const sweep = sweepBounds(from, to, mark.width / 2);
        for (const pen of ink.marks) {
            if (pen.sheet !== sheet || pen.targets || mark.targets.has(pen)) continue;
            const {left, top, right, bottom} = pen.bounds;
            if (sweep.left > right || sweep.right < left || sweep.top > bottom || sweep.bottom < top) continue;
            if (!mark.targets.size) {
                sheet.defs.append(mark.node);
                addInk(ink, mark);
            }
            mark.targets.add(pen);
            maskPenStroke(pen, mark);
        }
    }

    function showEraserCursor(sheet, [x, y], width) {
        sheet.cursor.setAttribute('cx', x);
        sheet.cursor.setAttribute('cy', y);
        sheet.cursor.setAttribute('r', width / 2);
        sheet.cursor.removeAttribute('hidden');
    }

    function extendInk(pos) {
        const {mark, sheet, last} = stroke;
        if (stroke.count >= 3000 || (last[0] === pos[0] && last[1] === pos[1])) return;
        const point = sheet.layer.createSVGPoint();
        [point.x, point.y] = pos;
        mark.node.points.appendItem(point);
        stroke.last = pos;
        stroke.count++;
        if (mark.targets) {
            eraseInk(last, pos);
        } else {
            const {bounds} = mark;
            const radius = mark.width / 2 + 1;
            bounds.left = Math.min(bounds.left, pos[0] - radius);
            bounds.top = Math.min(bounds.top, pos[1] - radius);
            bounds.right = Math.max(bounds.right, pos[0] + radius);
            bounds.bottom = Math.max(bounds.bottom, pos[1] + radius);
        }
    }

    for (const sheet of sheets) {
        const {layer, cursor} = sheet;
        layer.addEventListener('pointerdown', event => {
            const mode = dialog.dataset.inkMode;
            if (!lesson?.item || event.button !== 0 || !event.isPrimary || stroke || mode === 'select') return;
            let ink = currentInk();
            if (!ink) {
                ink = {marks: [], past: [], future: []};
                lesson.ink.set(lesson.index, ink);
            }
            const erasing = mode === 'eraser';
            if (!erasing && ink.marks.filter(mark => !mark.targets).length >= 200) {
                get('Status').textContent = '本题已写满 200 笔，可清空批注后继续。';
                return;
            }
            event.preventDefault();
            layer.setPointerCapture(event.pointerId);
            const pos = sheetPoint(layer, event);
            const width = erasing ? eraserWidth : penWidth;
            const point = pos.join(',');
            const node = svgNode(sheet, 'polyline', {
                id: 'studio-ink-' + ++nextInkId, points: point + ' ' + point,
                stroke: erasing ? 'black' : penColor, 'stroke-width': width,
                'stroke-linecap': 'round', 'stroke-linejoin': 'round', fill: 'none',
            });
            const mark = {sheet, node, width};
            stroke = {sheet, pointer: event.pointerId, ink, mark, last: pos, count: 2};
            if (erasing) {
                mark.targets = new Set();
                showEraserCursor(sheet, pos, width);
                eraseInk(pos, pos);
            } else {
                mark.bounds = sweepBounds(pos, pos, width / 2 + 1);
                sheet.content.append(node);
                addInk(ink, mark);
            }
        });
        layer.addEventListener('pointermove', event => {
            const active = stroke?.pointer === event.pointerId;
            const erasing = dialog.dataset.inkMode === 'eraser' && (active || event.pointerType !== 'touch');
            if (!active && !erasing) return;
            const pos = sheetPoint(layer, event);
            if (erasing) showEraserCursor(sheet, pos, active ? stroke.mark.width : eraserWidth);
            if (active) extendInk(pos);
        });
        layer.addEventListener('pointerleave', () => cursor.setAttribute('hidden', ''));
        layer.addEventListener('pointerup', event => {
            if (stroke?.pointer !== event.pointerId) return;
            extendInk(sheetPoint(layer, event));
            endStroke();
        });
        for (const type of ['pointercancel', 'lostpointercapture']) {
            layer.addEventListener(type, event => {
                if (stroke?.pointer === event.pointerId) endStroke();
            });
        }
    }

    for (const [button, from, to] of [['InkUndo', 'past', 'future'], ['InkRedo', 'future', 'past']]) {
        get(button).addEventListener('click', () => {
            endStroke();
            const ink = currentInk();
            if (!ink?.[from].length) return;
            ink[to].push(ink.marks);
            ink.marks = ink[from].pop();
            get('Status').textContent = '';
            renderInk();
        });
    }
    get('InkClear').addEventListener('click', () => {
        endStroke();
        const ink = currentInk();
        if (!ink?.marks.length) return;
        rememberInk(ink);
        ink.marks = [];
        get('Status').textContent = '';
        renderInk();
    });

    function setAnswerVisible(visible) {
        endStroke();
        showInkOptions();
        solution.hidden = !visible;
        dialog.classList.toggle('lesson-split', visible);
        get('Reveal').setAttribute('aria-expanded', String(visible));
        if (!visible) get('Answer').replaceChildren();
    }

    function update() {
        if (!lesson) return;
        const {entries, index, item} = lesson;
        get('Prev').disabled = index === 0;
        get('Next').disabled = index === entries.length - 1;
        get('Position').textContent = (index + 1) + ' / ' + entries.length;
        const hasAnswer = Boolean(item?.answer_markdown?.trim()
            || item?.answer_tikz_assets?.some(row => window.MathBankSafe.safeImageUrl(row.image_path)));
        const reveal = get('Reveal');
        reveal.disabled = !hasAnswer;
        reveal.querySelector('span').textContent = item && !hasAnswer ? '暂无解析'
            : (solution.hidden ? '答案分栏' : '收起答案');
        updateInkTools();
    }

    function paperStemItem(item, entry) {
        const content = entry?.contentOverride ?? item.content;
        if (content === item.content) return item;
        const safe = window.MathBankSafe.safeImageUrl;
        const originalInline = new Set(window.MathBankImageAssets.spans(item.content).map(image => safe(image.path)));
        // Inline figures removed from the paper must not return as detached images.
        return {...item, content, image_paths:(item.image_paths || []).filter(path => !originalInline.has(safe(path)))};
    }
    window.lessonPaperStemItem = paperStemItem;

    async function load(index) {
        const run = lesson;
        const entry = run?.entries[index];
        if (!entry) return;
        pending?.abort();
        const controller = pending = new AbortController();
        run.index = index;
        run.item = null;
        setAnswerVisible(false);
        renderInk();
        reading.scrollTop = 0;
        get('Question').textContent = entry.number ? `第 ${entry.number} 题` : '正在读题…';
        get('Stem').replaceChildren();
        get('Meta').textContent = entry.type || '';
        get('Status').textContent = '正在读题…';
        get('Retry').hidden = true;
        const current = get('QuestionList').querySelector('[aria-current]');
        current?.removeAttribute('aria-current');
        const button = get('QuestionList').children[index]?.firstElementChild;
        button?.setAttribute('aria-current', 'true');
        button?.scrollIntoView({block: 'nearest', inline: 'nearest'});
        update();
        try {
            const response = await fetch('/api/questions/' + entry.id, {signal: controller.signal});
            if (!response.ok) throw new Error(response.status === 404 ? '这道题已不在题库中。' : '未能读取这道题。');
            const item = await response.json();
            if (pending !== controller || lesson !== run || !dialog.open) return;
            if (item.id !== entry.id) throw new Error('读取的题目与讲题顺序不符。');
            window.renderReadOnlyQuestionStem(get('Stem'), paperStemItem(item, entry));
            const number = entry.number ?? item.seq_num;
            get('Question').textContent = number ? `第 ${number} 题` : '题目';
            get('Meta').textContent = entry.type || getTypeText(item.question_type) || '';
            get('Status').textContent = '';
            run.item = item;
        } catch (error) {
            if (controller.signal.aborted || pending !== controller) return;
            get('Status').textContent = error.message;
            get('Retry').hidden = false;
        } finally {
            if (pending === controller) { pending = null; update(); }
        }
    }

    function present() {
        dialog.showModal();
        load(lesson.index);
    }

    function start(entries, origin, title, opener) {
        if (!entries.length || dialog.open) return;
        lesson = {entries, origin, opener, index: 0, item: null, ink: new Map()};
        get('Origin').textContent = title;
        get('Navigator').hidden = origin === 'bank';
        dialog.classList.toggle('lesson-paper', origin !== 'bank');
        const list = get('QuestionList');
        list.replaceChildren();
        if (origin !== 'bank') {
            entries.forEach(({number, type}, index) => {
                const row = document.createElement('li');
                const button = document.createElement('button');
                button.type = 'button';
                button.textContent = String(number);
                button.setAttribute('aria-label', `第 ${number} 题` + (type ? `，${type}` : ''));
                button.addEventListener('click', () => {
                    if (index !== lesson.index) load(index);
                });
                row.append(button);
                list.append(row);
            });
        }
        setMode('select');
        present();
    }

    async function exit() {
        const run = lesson;
        if (!run) return;
        if (inStudioFullscreen()) {
            // Finish leaving the top layer before restoring focus to the opener.
            await leaveStudioFullscreen();
            if (lesson !== run) return;
        }
        pending?.abort();
        pending = null;
        lesson = null;
        setMode('select');
        renderInk();
        dialog.close();
        setAnswerVisible(false);
        get('Stem').replaceChildren();
        get('QuestionList').replaceChildren();
        if (run?.opener?.isConnected) run.opener.focus({preventScroll: true});
    }

    function reveal() {
        if (!lesson?.item || get('Reveal').disabled) return;
        if (!solution.hidden) {
            setAnswerVisible(false);
            update();
            return;
        }
        const item = lesson.item;
        const answer = get('Answer');
        setAnswerVisible(true);
        window.renderReadOnlyQuestionAnswer(answer, item);
        solution.scrollTop = 0;
        update();
    }

    window.openPaperLesson = start;
    get('FromBank').addEventListener('click', event => {
        const id = Number(window.EditorState.questionId);
        if (!Number.isSafeInteger(id) || id <= 0 || window.EditorState.mode !== 'question') return;
        start([{id}], 'bank', '题库单题', event.currentTarget);
    });
    get('Prev').addEventListener('click', () => load(lesson.index - 1));
    get('Next').addEventListener('click', () => load(lesson.index + 1));
    get('Retry').addEventListener('click', () => load(lesson.index));
    get('Reveal').addEventListener('click', reveal);
    get('Close').addEventListener('click', exit);
    dialog.addEventListener('cancel', event => {
        event.preventDefault();
        if (inStudioFullscreen()) leaveStudioFullscreen();
        else if (!inkOptionsOpen()) exit();
        else {
            showInkOptions();
            modes.find(button => button.dataset.inkMode === dialog.dataset.inkMode)?.focus();
        }
    });
    dialog.addEventListener('keydown', event => {
        if (lesson?.origin === 'bank' || event.altKey || event.ctrlKey || event.metaKey || event.shiftKey || event.isComposing) return;
        if (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight') return;
        if (event.target.closest('.lesson-ink-options,input,textarea,select,[contenteditable=true]') || window.getSelection()?.toString()) return;
        event.preventDefault();
        load(lesson.index + (event.key === 'ArrowRight' ? 1 : -1));
    });
    get('Font').addEventListener('click', () => {
        endStroke();
        const large = dialog.classList.toggle('lesson-large');
        get('Font').setAttribute('aria-pressed', String(large));
        window.adaptChoicesGridLayout?.(get('Stem'));
        if (!solution.hidden) window.adaptChoicesGridLayout?.(get('Answer'));
    });
    // Keep the classroom above the modal backdrop. A dialog itself cannot enter fullscreen.
    const inStudioFullscreen = () => document.fullscreenElement === shell;
    function leaveStudioFullscreen() {
        if (inStudioFullscreen()) return document.exitFullscreen().catch(() => {});
    }
    function updateFullscreenButton() {
        const active = inStudioFullscreen();
        get('Fullscreen').setAttribute('aria-pressed', String(active));
        get('Fullscreen').textContent = active ? '退出全屏' : '全屏';
    }
    const fullscreenError = '当前浏览器未允许全屏。';
    get('Fullscreen').hidden = !document.fullscreenEnabled || !shell.requestFullscreen;
    get('Fullscreen').addEventListener('click', async () => {
        if (!dialog.open) return;
        if (get('Status').textContent === fullscreenError) get('Status').textContent = '';
        try {
            if (inStudioFullscreen()) await document.exitFullscreen();
            else {
                await shell.requestFullscreen();
                if (!dialog.open) leaveStudioFullscreen();
            }
        } catch {
            if (dialog.open && !get('Status').textContent) get('Status').textContent = fullscreenError;
        }
    });
    document.addEventListener('fullscreenchange', updateFullscreenButton);
})();
