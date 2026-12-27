"""Real cart-click scroll regressions in a disposable source-only app.

Run with MATHBANK_TEST_BROWSER=1 python3 -m pytest --noconftest
tests/test_paper_cart_scroll_browser.py. The shared fixture owns its own
database, server, uploads directory, and Chromium session.
"""

import json

import pytest

from test_preview_browser import browser, pytestmark  # noqa: F401


@pytest.fixture(scope="module")
def cart_scroll_questions(browser):
    # Persist only synthetic questions in the fixture's disposable database so
    # real server pagination, summary loading, and cart hydration remain active.
    return browser.evaluate(r"""
    (async () => {
        const questions = [];
        for (let index = 1; index <= 30; index++) {
            const type = ['single_choice', 'fill_in_blank', 'detailed_answer'][(index - 1) % 3];
            const fraction = String.raw`\dfrac{1+\dfrac{x^2+1}{x+1}}{\sqrt{1+\dfrac{x^4+1}{x^2+1}}}`;
            let content = `滚动回归第 ${index} 题：设函数 $f(x)=${fraction}$。` +
                '\n\n' + `已知 $a_${index}=${fraction}$，求满足条件的实数范围。` +
                '\n\n' + `请比较 $${fraction}$ 与 $${fraction}$ 的大小。`;
            if (type === 'single_choice') {
                content += String.raw`\begin{choices}\item $` + fraction +
                    String.raw`$\item $1$\item $2$\item $3$\end{choices}`;
            } else if (type === 'fill_in_blank') {
                content += String.raw`结果为\fillin。`;
            } else {
                content += '\n\n(1) 讨论定义域；(2) 说明结论的理由。';
            }
            const form = new FormData();
            Object.entries({content, question_type:type, difficulty:'normal',
                answer_markdown:'参考答案：$x=1$。'}).forEach(([key,value]) => form.set(key,value));
            const response = await fetch('/api/questions', {method:'POST', body:form});
            const payload = await response.json();
            if (!response.ok || !payload.question) throw new Error(JSON.stringify(payload));
            questions.push(payload.question);
        }
        return questions;
    })()
    """)


def _prepare(browser, questions, viewport):
    browser.command('set', 'viewport', *map(str, viewport))
    browser.evaluate("""
    (async () => {
        const questions = %s;
        PaperStore.cart = questions.slice(0, 15).map(q => ({id:q.id,score:5,solution_space:0}));
        PaperStore.questionsMap = Object.fromEntries(questions.map(q => [q.id,q]));
        PaperStore.filters.tab = 'all';
        Object.assign(PaperStore.meta, {paper_type:'exam', title:'组卷滚动回归',
            show_notice:false, show_secret:false, solution_space_default:'0'});
        Object.assign(PaperStore.streamPagination.all, {page:1});
        PaperStore.streamPagination.selected.page = 1;
        selectWorkspace('paper', '智能组卷');
        await renderPaperWorkspace();
        setPaperMobilePane('questions');
        return true;
    })()
    """ % json.dumps(questions))
    browser.command('wait', '--fn',
        '!PaperStore.cartQuestionLoad.loading && !PaperStore.streamPagination.all.loading'
        ' && document.querySelectorAll("#paperQuestionStream .paper-resource-card").length === 15')
    browser.settle()
    assert browser.evaluate("document.querySelectorAll('#paperQuestionStream .katex-error').length") == 0
    assert browser.evaluate("document.querySelectorAll('#paperQuestionStream .mfrac').length") >= 45


def _measure(browser, question_id):
    return browser.evaluate("""
    (() => {
        const stream = document.getElementById('paperQuestionStream');
        const sheet = document.getElementById('a4PaperPreviewSheet');
        const action = document.querySelector('[data-paper-question-id="%s"] .paper-cart-action');
        const rect = action.getBoundingClientRect();
        const bounds = stream.getBoundingClientRect();
        return {left:stream.scrollTop, right:sheet.scrollTop,
            outer:document.scrollingElement.scrollTop,
            cardTop:action.closest('.paper-resource-card').getBoundingClientRect().top - bounds.top,
            actionTop:rect.top - bounds.top,
            actionVisible:rect.top >= bounds.top && rect.bottom <= bounds.bottom,
            selected:action.classList.contains('is-selected'),
            page:PaperStore.streamPagination.all.page,
            mathErrors:stream.querySelectorAll('.katex-error').length};
    })()
    """ % question_id)


@pytest.mark.parametrize('viewport', [(1600, 1000), (375, 812)])
def test_cart_clicks_keep_math_question_reading_position(browser, cart_scroll_questions, viewport, tmp_path):
    _prepare(browser, cart_scroll_questions, viewport)
    targets = browser.evaluate("PaperStore.bankQuestions.slice(9, 11).map(q=>q.id)")
    evidence = []
    for question_id in targets:
        # Put a real lower-page button in the reading viewport before clicking;
        # subsequent remove/re-add clicks happen without another scroll command.
        browser.evaluate("""
        (() => {
            const stream=document.getElementById('paperQuestionStream');
            const action=document.querySelector('[data-paper-question-id="%s"] .paper-cart-action');
            stream.scrollTop += action.getBoundingClientRect().top - stream.getBoundingClientRect().top - 70;
            document.getElementById('a4PaperPreviewSheet').scrollTop = 160;
            return true;
        })()
        """ % question_id)
        browser.settle()
        for selected in (True, False, True):
            before = _measure(browser, question_id)
            assert before['left'] > 500 and before['actionVisible'], before
            browser.command('click', f'[data-paper-question-id="{question_id}"] .paper-cart-action')
            browser.command('wait', '--fn', f'isInCart({question_id}) === {str(selected).lower()}')
            browser.settle()
            after = _measure(browser, question_id)
            evidence.append({'question':question_id, 'selected':selected, 'before':before, 'after':after})
            (tmp_path / f'cart-scroll-{viewport[0]}.json').write_text(json.dumps(evidence, indent=2))
            assert abs(after['left'] - before['left']) <= 2, evidence[-1]
            # The added score input may wrap mobile controls onto another row;
            # the question card itself must retain its viewport anchor.
            assert after['actionVisible'] and abs(after['cardTop'] - before['cardTop']) <= 2, evidence[-1]
            assert after['right'] == before['right'] and after['outer'] == before['outer'], evidence[-1]
            assert after['selected'] == selected and after['page'] == 1 and not after['mathErrors'], evidence[-1]


@pytest.mark.parametrize('viewport', [(1600, 1000), (375, 812)])
def test_page_and_tab_navigation_still_reset_only_question_list(browser, cart_scroll_questions, viewport):
    _prepare(browser, cart_scroll_questions, viewport)
    browser.evaluate("document.getElementById('a4PaperPreviewSheet').scrollTop=160; true")
    right = browser.evaluate("document.getElementById('a4PaperPreviewSheet').scrollTop")
    outer = browser.evaluate("document.scrollingElement.scrollTop")
    next_page = '#paperQuestionStream nav button:last-child[onclick="window.changePaperStreamPage(\'all\', 2)"]'
    browser.command('scrollintoview', next_page)
    browser.settle()
    assert browser.evaluate("document.getElementById('paperQuestionStream').scrollTop") > 500
    browser.command('click', next_page)
    browser.command('wait', '--fn', '!PaperStore.streamPagination.all.loading && PaperStore.streamPagination.all.page === 2')
    browser.settle()
    assert browser.evaluate("document.getElementById('paperQuestionStream').scrollTop") == 0
    assert browser.evaluate("document.getElementById('a4PaperPreviewSheet').scrollTop") == right
    assert browser.evaluate("document.scrollingElement.scrollTop") == outer

    # Focus the visible tab first, then scroll down using real keyboard input.
    # Enter activates that same focused tab while its header is off screen.
    tab = '#paperQuestionStream button[onclick="switchPaperStreamTab(\'selected\')"]'
    browser.command('focus', tab)
    browser.evaluate("document.getElementById('paperQuestionStream').scrollTop=1200; true")
    assert browser.evaluate("document.getElementById('paperQuestionStream').scrollTop") > 500
    browser.command('press', 'Enter')
    browser.command('wait', '--fn', "PaperStore.filters.tab === 'selected' && !PaperStore.cartQuestionLoad.loading")
    browser.settle()
    assert browser.evaluate("document.getElementById('paperQuestionStream').scrollTop") == 0
    assert browser.evaluate("document.getElementById('a4PaperPreviewSheet').scrollTop") == right
    assert browser.evaluate("document.scrollingElement.scrollTop") == outer


def test_unchanged_formulas_survive_cart_score_reorder_and_question_edits(browser, cart_scroll_questions):
    _prepare(browser, cart_scroll_questions, (1600, 1000))
    result = browser.evaluate(r"""
    (async () => {
        const store = PaperStore;
        const q = store.bankQuestions.find(q=>q.question_type==='detailed_answer' && !isInCart(q.id));
        const card = document.querySelector(`[data-paper-question-id="${q.id}"]`);
        const sheet = document.querySelector('#a4PaperPreviewSheet');
        const refs = [...document.querySelectorAll('#paperQuestionStream .katex,#a4PaperPreviewSheet .katex')];
        const retained = () => refs.every(n=>n.isConnected);
        const before = store.cart.reduce((sum,x)=>sum+x.score,0);
        card.querySelector('.paper-cart-action').click();
        const target = sheet.querySelector(`[data-qid="${q.id}"]`);
        const formula = target.querySelector('.katex');
        const added = retained() && card.isConnected && card.dataset.inCart==='true';
        const edit = value => {
            const input = card.querySelector('.paper-score-pill input');
            input.value = String(value);
            input.dispatchEvent(new Event('change',{bubbles:true}));
            return [sheet.querySelector('.paper-exam-summary').textContent.match(/满分 (\d+) 分/)[1],
                target.querySelector('.paper-written-points')?.textContent || '',
                JSON.parse(localStorage.mathbank_paper_cart).at(-1).score];
        };
        const zero = edit(0), positive = edit(12);
        const saved = retained() && formula.isConnected && sheet.querySelector('[data-paper-cart-total]')
            .textContent.includes(String(before + 12));
        movePaperQuestion(store.cart.length-1,'up');
        const moved = retained() && formula.isConnected;
        const item = store.cart.find(item=>item.id===q.id);
        item.content_override = String.raw`只改本卷 $z^{2026}$ 与 $x+1$。`;
        renderPaperCanvas();
        const changed = retained() && !formula.isConnected && sheet.querySelector(`[data-qid="${q.id}"] annotation`)
            .textContent === String.raw`\displaystyle z^{2026}`;
        card.querySelector('.paper-cart-action').click();
        await MathBankBrowserChecks.settle();
        const removed = retained() && !isInCart(q.id) && card.dataset.inCart==='false'
            && !sheet.querySelector(`[data-qid="${q.id}"]`);
        return {added,zero,positive,saved,moved,changed,removed,before,errors:sheet.querySelectorAll('.katex-error').length};
    })()
    """)
    assert result['zero'] == [str(result['before']), '', 0], result
    assert result['positive'] == [str(result['before'] + 12), '（12\xa0分）', 12], result
    assert all(result[key] for key in ['added', 'saved', 'moved', 'changed', 'removed']), result
    assert result['errors'] == 0


def test_formula_reuse_preserves_display_mathml_and_macro_effects(browser):
    result = browser.evaluate(r"""
    (() => {
        const render = (source, useCache, paper=false) => {
            const host = document.createElement('div');
            host.textContent = source;
            renderMathInElement(host, {delimiters:[
                {left:'$$',right:'$$',display:true},{left:'$',right:'$',display:false}],
                preProcess:t=>paper?'\\displaystyle '+t:t, mathbankCache:useCache, throwOnError:false});
            return host;
        };
        const source = String.raw`$x^2$，$$x^2$$，$\frac{1}{2}+\parallelogram$。`;
        const inputs = [source, String.raw`$\gdef\abc{3}$ 和 $\abc+x$`,
            String.raw`$\gdef\abc{4}$ 和 $\abc+x$`, String.raw`$\nonexistentmacro$`];
        for(const text of inputs) {
            for(const paper of [false,true]) {
                const expected = render(text,false,paper).innerHTML;
                const first = render(text,true,paper);
                if(first.innerHTML!==expected) return false;
                first.querySelector('span').textContent='changed';
                if(render(text,true,paper).innerHTML!==expected) return false;
            }
        }
        return true;
    })()
    """)
    assert result


def test_repeated_page_measurement_is_independent_of_previous_top_trim(browser):
    browser.command('set', 'viewport', '1600', '1000')
    # Simulate the global reduced-motion duration, including on elements that
    # otherwise have no transition. A previous negative top margin must not be
    # read halfway through its reset during re-measurement.
    metrics = browser.evaluate(r"""
    (async () => {
        const style = document.createElement('style');
        style.textContent = '.paper-page-block { transition-duration: 0.01ms !important }';
        document.head.append(style);
        try {
            const store = PaperStore;
            store.cart = [];
            store.questionsMap = {};
            Object.assign(store.meta,{paper_type:'exam',show_secret:false,show_notice:false,
                solution_space_default:0, title:'分页边界',subtitle:''});
            for (let id=1;id<=18;id++) {
                store.cart.push({id,score:5,solution_space:0});
                const content = String.raw`已知 $a_{${id}}=\dfrac{1+\dfrac{x^2+${id}}{x+1}}{\sqrt{1+\dfrac{x^4+1}{x^2+1}}}$，且 $b_{${id}}=\sqrt{x^2+1}$，求 $a_{${id}}+b_{${id}}$ 的范围并比较它与 $\dfrac{x^2+1}{x+1}$ 的大小。`;
                store.questionsMap[id]={id,content,question_type:'detailed_answer',difficulty:'normal'};
            }
            renderPaperCanvas();
            await MathBankBrowserChecks.settle();
            const sheet=document.getElementById('a4PaperPreviewSheet');
            const pages=()=>[...sheet.querySelectorAll('.a4-paper-sheet')].map(page=>
                [...page.querySelectorAll('.paper-q-item')].map(q=>Number(q.dataset.qid)));
            const samples=[pages()];
            for(let i=0;i<6;i++) {
                updatePaperQuestionScore(18, i%2 ? 5 : 6);
                samples.push(pages());
            }
            return samples;
        } finally {style.remove();}
    })()
    """)
    assert len(metrics[0]) >= 2 and sum(metrics[0], []) == list(range(1, 19)), metrics
    assert all(pages == metrics[0] for pages in metrics), metrics
