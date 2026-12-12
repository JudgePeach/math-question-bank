'use strict';
(async () => {
    const root = document.querySelector('main');
    const formulas = [String.raw`\frac{a+b}{2}`, String.raw`\sqrt{x^2+1}`, String.raw`\int_0^1 x\,dx`];
    const result = {ok: false, samples_ms: []};
    try {
        for (let i = 0; i < 21; ++i) {
            const start = performance.now();
            root.replaceChildren();
            for (let j = 0; j < 30; ++j) {
                const row = root.appendChild(document.createElement('p'));
                row.textContent = `第 ${j + 1} 题：`;
                katex.render(formulas[j % 3], row.appendChild(document.createElement('span')),
                    {trust: false, throwOnError: true});
            }
            const height = root.offsetHeight;
            await document.fonts.ready;
            const ms = performance.now() - start;
            if (i) result.samples_ms.push(ms);
            else result.first_ms = ms;
            const rows = [...root.querySelectorAll('.katex-html')];
            if (rows.length !== 30 || height < 300 || rows.some(el => el.offsetWidth < 4 || el.offsetHeight < 4)
                || root.querySelectorAll('math mfrac').length !== 10) throw Error('layout');
        }
        result.fonts = [...document.fonts].filter(f => f.status === 'loaded').map(f => f.family);
        result.ok = result.fonts.includes('KaTeX_Main') && result.fonts.includes('KaTeX_Math');
    } catch (e) {
        result.error = e.message;
    }
    await window.__TAURI__.core.invoke('report', {result});
})();
