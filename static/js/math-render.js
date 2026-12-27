// KaTeX auto-render owns delimiter parsing, escaping, macro scope and errors.
// Only memoize its final, explicitly opted-in calls on empty, detached spans.
(() => {
    'use strict';

    const engine = window.katex;
    if (!engine || typeof engine.render !== 'function') return;
    const render = engine.render;
    const entries = new Map();
    const maxEntries = 384;
    const maxElements = 24000;
    let elements = 0;
    const supported = new Set([
        'mathbankCache', 'delimiters', 'ignoredTags', 'ignoredClasses', 'errorCallback',
        'preProcess', 'displayMode', 'throwOnError', 'macros', 'trust',
    ]);

    // auto-render passes the TeX *after* preProcess (including the A4
    // displaystyle prefix). Never share custom options or a macro environment.
    engine.render = function (tex, target, options) {
        if (options?.mathbankCache !== true || options.throwOnError !== false
                || typeof tex !== 'string' || tex.length > 2048
                || !target || target.parentNode || target.localName !== 'span' || target.firstChild
                || (options.trust !== undefined && options.trust !== false)
                || !options.macros || Object.keys(options.macros).length
                || Object.keys(options).some(key => !supported.has(key))) {
            return render.apply(this, arguments);
        }
        const key = (options.displayMode ? 'D' : 'I') + tex;
        const cached = entries.get(key);
        if (cached) {
            entries.delete(key);
            entries.set(key, cached);
            target.appendChild(cached.root.cloneNode(true));
            return;
        }

        const result = render.apply(this, arguments);
        const root = target.firstElementChild;
        // A definition may change the interpretation of subsequent formulas
        // in this pass. It must always run, even if it produces no visible text.
        if (!root || target.childNodes.length !== 1 || Object.keys(options.macros).length
                || !root.matches('.katex, .katex-display') || root.querySelector('.katex-error')) return result;
        const size = 1 + root.getElementsByTagName('*').length;
        if (size > 800) return result;
        while (entries.size >= maxEntries || elements + size > maxElements) {
            const oldest = entries.keys().next().value;
            elements -= entries.get(oldest).size;
            entries.delete(oldest);
        }
        // Store only the engine's pristine DOM. Never cache HTML strings,
        // surrounding question text, reference buttons or post-layout changes.
        entries.set(key, {root: root.cloneNode(true), size});
        elements += size;
        return result;
    };

    window.addEventListener('pagehide', () => {
        entries.clear();
        elements = 0;
    });
})();
