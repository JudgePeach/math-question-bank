"""Verify MathBank's math excerpt clipping in the real offline browser."""

import json

from test_preview_browser import browser, pytestmark  # noqa: F401


def test_sidebar_math_excerpt_reserves_space_for_the_ellipsis(browser):
    ids = browser.evaluate(r"""
    (async () => {
        const proof = String.raw`在三角形中，已知 $AB=4$，$AC=5$，且 $\angle BAC=\dfrac{\pi}{3}$。由余弦定理得到 $BC=\sqrt{21}$。再分别计算三个内角的余弦值，并说明结果。`;
        const draft = {id: 'math-excerpt-draft', question_type: 'detailed_answer',
            content: proof + '最后写出完整的推导过程与结论。'};
        localStorage.setItem('mathbank_local_drafts', JSON.stringify([draft]));
        const questions = [
            proof,
            String.raw`求 $\dfrac{\sqrt{1+x^2}}{\sqrt{2}}$ 的值。`,
            '写出完整的推导过程，并说明所用条件。'.repeat(12),
        ];
        const ids = [];
        for (const content of questions) {
            const body = new FormData();
            body.set('content', content);
            body.set('question_type', 'detailed_answer');
            body.set('difficulty', 'medium');
            const response = await fetch('/api/questions', {method: 'POST', body});
            if (!response.ok) throw new Error(await response.text());
            ids.push((await response.json()).question.id);
        }
        return ids;
    })()
    """)
    browser.command("click", "#appNavBank")
    browser.evaluate("changeTheme('folio', false); setBankSplitRatio(34); loadQuestions(); true")
    proof, short, prose = [f'#questionsList [data-id="{question_id}"]' for question_id in ids]
    browser.command("wait", "--fn", f"!!document.querySelector({json.dumps(proof)})")
    browser.settle()

    def excerpt(selector):
        return browser.evaluate(r"""(() => {
            const host = document.querySelector(""" + json.dumps(selector) + r""");
            const content = host.querySelector('.sidebar-question-excerpt-content');
            const marker = host.querySelector('.sidebar-question-excerpt-ellipsis');
            if (!content || !marker) return null;
            const body = content.getBoundingClientRect();
            const ellipsis = marker.getBoundingClientRect();
            return {
                height: content.clientHeight,
                fullHeight: content.scrollHeight,
                clamp: getComputedStyle(content).webkitLineClamp,
                overflow: getComputedStyle(content).overflow,
                markerVisible: ellipsis.width > 0,
                mark: getComputedStyle(marker, '::before').content,
                gap: ellipsis.left - body.right,
                formulas: [...content.querySelectorAll('.katex annotation')].map(el => el.textContent),
            };
        })()""")

    def assert_truncated(state):
        assert state["markerVisible"] and state["mark"] == '"…"', state
        assert state["gap"] > 0 and state["overflow"] == "hidden", state
        assert state["clamp"] == "none" and state["fullHeight"] > state["height"], state
        assert r"BC=\sqrt{21}" in state["formulas"], state

    narrow_state = excerpt(proof)
    assert_truncated(narrow_state)
    short_state = excerpt(short)
    assert short_state["formulas"] and not short_state["markerVisible"], short_state
    prose_state = excerpt(prose)
    assert prose_state["clamp"] == "2" and not prose_state["markerVisible"], prose_state

    # A wider list has room for the complete proof. Narrowing it again must
    # restore the marker without recreating the card or changing the source.
    browser.evaluate("setBankSplitRatio(72); true")
    browser.settle()
    wide_state = excerpt(proof)
    assert not wide_state["markerVisible"], wide_state
    assert wide_state["formulas"] == narrow_state["formulas"]

    browser.command("set", "viewport", "375", "900")
    browser.evaluate("closeBankDetail(); true")
    browser.settle()
    assert_truncated(excerpt(proof))
    browser.command("click", f"{proof} .bank-open-question")
    browser.command("wait", "--fn", r"""
        [...document.querySelectorAll('#paperContent .katex annotation')]
            .some(el => el.textContent === String.raw`BC=\sqrt{21}`)
        && document.getElementById('paperContent').textContent.includes('并说明结果')
    """)
    browser.command("click", ".bank-detail-back")
    browser.command("click", "#sidebarTab-drafts")
    browser.settle()
    assert_truncated(excerpt('#questionsList [data-draft-id="math-excerpt-draft"]'))
