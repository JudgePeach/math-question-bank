"""Exercise the real classroom dialog with an isolated library and saved paper."""

import json

from PIL import Image

from test_preview_browser import browser, pytestmark  # noqa: F401


def click_visible(browser, selector):
    center = browser.evaluate("""(() => {
        const button = document.querySelector(%s);
        const box = button.getBoundingClientRect();
        const x = Math.round(box.left + box.width / 2), y = Math.round(box.top + box.height / 2);
        return button.contains(document.elementFromPoint(x, y)) ? [x, y] : null;
    })()""" % json.dumps(selector))
    assert center, selector
    browser.command("mouse", "move", *map(str, center))
    browser.command("mouse", "down", "left")
    browser.command("mouse", "up", "left")


def drag(browser, start, end):
    browser.command("mouse", "move", *map(str, start))
    browser.command("mouse", "down", "left")
    browser.command("mouse", "move", *map(str, end))
    browser.command("mouse", "up", "left")


def draw_line(browser, selector, x=90, y=195):
    start = browser.evaluate(
        f"(() => {{const box = document.querySelector('{selector}').getBoundingClientRect();"
        f"return [Math.round(box.left + {x}), Math.round(box.top + {y})]}})()"
    )
    drag(browser, start, (start[0] + 75, start[1]))
    return start


def ink_count(browser, layer):
    return browser.evaluate(f"{layer}.querySelectorAll(':scope > g > polyline').length")


def assert_eraser_panel_layout(browser):
    assert browser.evaluate("""(() => {
        const panel = studioEraserOptions.getBoundingClientRect();
        const trigger = studioEraser.getBoundingClientRect();
        const up = button => {
            const transform = new DOMMatrixReadOnly(getComputedStyle(button, '::after').transform);
            return transform.b + transform.d < 0;
        };
        return studioInkOptions.hidden && !studioEraserOptions.hidden
            && studioEraser.getAttribute('aria-expanded') === 'true'
            && panel.left >= 0 && panel.right <= innerWidth && panel.top >= 0 && panel.bottom < trigger.top
            && Math.abs((panel.left + panel.right) - (trigger.left + trigger.right)) <= 2
            && up(studioPen) && up(studioEraser)
            && [...studioEraserOptions.querySelectorAll('.lesson-eraser-sample')].every(sample => {
                const style = getComputedStyle(sample);
                return style.backgroundColor === style.color;
            });
    })()""")


def screenshot_pixels(browser, path, points):
    browser.command("screenshot", str(path))
    viewport_width = browser.evaluate("innerWidth")
    with Image.open(path) as image:
        scale = image.width / viewport_width
        rgb = image.convert("RGB")
        return [rgb.getpixel((round(x * scale), round(y * scale))) for x, y in points]


def check_studio_fullscreen(browser):
    state = """[studioQuestion.textContent, studioStem.innerHTML, studioSolution.hidden,
        studioAnswer.innerHTML, studioInkSheet.querySelectorAll('polyline').length,
        studioAnswerInk.querySelectorAll('polyline').length, document.body.dataset.workspace]"""
    before = browser.evaluate(state)
    for entering in (True, False):
        click_visible(browser, "#studioFullscreen")
        condition = ("document.fullscreenElement === studioDialog.querySelector('.lesson-shell')"
                     if entering else "!document.fullscreenElement")
        browser.command("wait", "--fn", condition + " && studioFullscreen.textContent === "
                        + json.dumps("退出全屏" if entering else "全屏"))
        assert browser.evaluate("""studioDialog.open && studioDialog.contains(
            document.elementFromPoint(innerWidth / 2, innerHeight / 2))""")
        assert browser.evaluate(state) == before


def test_single_question_supports_pen_options_and_swept_partial_erasing(browser, tmp_path):
    browser.command("set", "viewport", "1440", "900")
    question = browser.evaluate(r"""
    (async () => {
        const form = new FormData();
        form.set('content', '已知 $f(x)=x^2$，求 $f(2)$。');
        form.set('answer_markdown', '代入得\n\n$$f(2)=\\frac{8}{2}=4.$$');
        form.set('question_type', 'detailed_answer');
        form.set('difficulty', 'medium');
        const res = await fetch('/api/questions', {method: 'POST', body: form});
        if (!res.ok) throw new Error(await res.text());
        const question = (await res.json()).question;
        selectWorkspace('bank', '题库管理');
        loadQuestions();
        return question;
    })()
    """)
    question_id = question["id"]
    card = f'#questionsList [data-id="{question_id}"]'
    browser.command("wait", card)
    browser.command("click", card)
    browser.command("wait", "--fn", "!studioFromBank.disabled")
    click_visible(browser, "#studioFromBank")
    browser.command("wait", "--fn", "studioStem.querySelector('.katex') && !studioReveal.disabled")
    assert browser.evaluate("studioNavigator.hidden && studioAnswer.childElementCount === 0")
    assert browser.evaluate("studioReading.clientWidth >= studioDialog.clientWidth - 12")
    browser.command("press", "ArrowRight")
    assert "已知" in browser.evaluate("studioStem.innerText")
    compact_size = browser.evaluate("parseFloat(getComputedStyle(studioStem).fontSize)")
    assert 21 <= compact_size <= 23
    click_visible(browser, "#studioFont")
    assert browser.evaluate("parseFloat(getComputedStyle(studioStem).fontSize)") > compact_size
    click_visible(browser, "#studioFont")
    assert browser.evaluate("parseFloat(getComputedStyle(studioStem).fontSize)") == compact_size

    click_visible(browser, "#studioPen")
    assert browser.evaluate("!studioInkOptions.hidden && studioPen.getAttribute('aria-expanded') === 'true'")
    click_visible(browser, '[data-pen-width="8"]')
    click_visible(browser, '[data-pen-color="#3182dc"]')
    start = draw_line(browser, "#studioInkSheet")
    assert browser.evaluate("studioInkOptions.hidden")
    assert browser.evaluate("studioInkSheet.querySelector('g polyline').points.numberOfItems") >= 3
    click_visible(browser, "#studioPen")
    browser.evaluate("""studioCustomColor.value = '#7c39b3';
        studioCustomColor.dispatchEvent(new Event('input', {bubbles:true})); true""")
    draw_line(browser, "#studioInkSheet", y=225)
    assert browser.evaluate("""[...studioInkSheet.querySelectorAll('g polyline')]
        .map(p => [p.getAttribute('stroke'), p.getAttribute('stroke-width')])""") == [
        ["#3182dc", "8"], ["#7c39b3", "8"],
    ]

    click_visible(browser, "#studioEraser")
    assert_eraser_panel_layout(browser)
    click_visible(browser, '[data-eraser-width="16"]')
    x, y = start
    sweep_x = x + 36
    browser.command("mouse", "move", str(sweep_x), str(y - 24))
    assert browser.evaluate("studioInkSheet.querySelector('circle').getAttribute('r')") == "8"
    drag(browser, (sweep_x, y - 24), (sweep_x, y + 56))
    assert ink_count(browser, "studioInkSheet") == 2
    points = [(x + 9, y), (sweep_x, y), (x + 65, y),
              (x + 9, y + 30), (sweep_x, y + 30), (sweep_x + 30, y + 30),
              (sweep_x, y + 17)]
    pixels = screenshot_pixels(browser, tmp_path / "partial-erase.png", points)
    blue, purple, paper = (49, 130, 220), (124, 57, 179), pixels[-1]
    assert pixels == [blue, paper, blue, purple, paper, purple, paper]

    click_visible(browser, "#studioInkUndo")
    assert screenshot_pixels(browser, tmp_path / "undo.png", [points[1], points[4]]) == [blue, purple]
    click_visible(browser, "#studioInkRedo")
    assert screenshot_pixels(browser, tmp_path / "redo.png", [points[1], points[4]]) == [paper, paper]
    browser.evaluate("changeTheme('folio', false); toggleDarkMode(); true")
    dark_pixels = screenshot_pixels(browser, tmp_path / "dark-erase.png", [points[0], points[1], points[-1]])
    assert dark_pixels[0] == blue
    assert dark_pixels[1] == dark_pixels[2] and max(dark_pixels[2]) < 100
    browser.evaluate("toggleDarkMode(); changeTheme('ocean', false); true")
    click_visible(browser, "#studioPen")
    drag(browser, (sweep_x, y - 6), (sweep_x, y + 6))
    assert screenshot_pixels(browser, tmp_path / "draw-over.png", [points[1], points[4]]) == [purple, paper]

    browser.command("click", "#studioReveal")
    assert browser.evaluate("""studioAnswer.querySelector('.katex-display') !== null
        && studioSolution.getBoundingClientRect().left >= studioReading.getBoundingClientRect().right
        && getComputedStyle(studioAnswer).fontSize === getComputedStyle(studioStem).fontSize""")
    assert ink_count(browser, "studioInkSheet") == 3
    draw_line(browser, "#studioAnswerInk")
    browser.command("click", "#studioReveal")
    assert browser.evaluate("studioSolution.hidden && !studioAnswer.hasChildNodes()")
    browser.command("click", "#studioReveal")
    assert ink_count(browser, "studioAnswerInk") == 1
    check_studio_fullscreen(browser)
    browser.command("click", "#studioInkClear")
    assert ink_count(browser, "studioInkSheet") + ink_count(browser, "studioAnswerInk") == 0
    browser.command("click", "#studioInkUndo")
    assert ink_count(browser, "studioInkSheet") + ink_count(browser, "studioAnswerInk") == 4
    click_visible(browser, "#studioFullscreen")
    browser.command("wait", "--fn", "!!document.fullscreenElement")
    click_visible(browser, "#studioClose")
    browser.command("wait", "--fn", "!document.fullscreenElement")
    assert browser.evaluate("""!studioDialog.open && document.activeElement === studioFromBank
        && document.querySelectorAll('.lesson-ink-sheet polyline').length === 0""")


def test_saved_and_editing_papers_follow_printed_numbers_and_conceal_answers_on_switch(browser):
    browser.command("set", "viewport", "1440", "900")
    paper = browser.evaluate(r"""
    (async () => {
        const cart = [];
        for (const [type, content, answer] of [
            ['detailed_answer', '原题计算 $3+5$。', '代入计算得 $8$。'],
            ['single_choice', '选择 $1+1$ 的结果。\n\nA. $1$\n\nB. $2$\n\nC. $3$\n\nD. $4$', '答案为 B。'],
        ]) {
            const form = new FormData();
            for (const [key, value] of Object.entries({content, question_type: type, answer_markdown: answer, difficulty: 'medium'})) form.set(key, value);
            const res = await fetch('/api/questions', {method:'POST', body:form});
            if (!res.ok) throw new Error(await res.text());
            const question = (await res.json()).question;
            cart.push({id: question.id, score: 5});
        }
        cart[0].content_override = '本卷题文，求 $3+5$。';
        const meta = {title: '试讲样例', paper_type: 'exam_19'};
        const response = await fetch('/api/paper/save', {
            method:'POST', headers: {'Content-Type':'application/json'}, body: JSON.stringify({...meta, questions: cart})
        });
        if (!response.ok) throw new Error(await response.text());
        const {paper_id} = await response.json();
        selectWorkspace('paper', '智能组卷');
        await loadSavedPaper(paper_id);
        return paper_id;
    })()
    """)
    browser.command("wait", "--fn", "!studioFromPaper.disabled")
    numbers = browser.evaluate("[...document.querySelectorAll('.paper-question-number')].map(n => parseInt(n.textContent))")
    assert numbers == [1, 15]
    click_visible(browser, "#studioFromPaper")
    browser.command("wait", "--fn", "!studioPen.disabled")
    assert browser.evaluate("[...studioQuestionList.querySelectorAll('button')].map(b => Number(b.textContent))") == numbers
    browser.command("click", "#studioReveal")
    assert "答案为 B" in browser.evaluate("studioAnswer.innerText")
    check_studio_fullscreen(browser)
    browser.command("click", '#studioQuestionList button[aria-label^="第 15 题"]')
    browser.command("wait", "--fn", "studioStem.textContent.includes('本卷题文')")
    assert browser.evaluate("studioSolution.hidden && !studioAnswer.hasChildNodes()")
    browser.command("click", "#studioPen")
    draw_line(browser, "#studioInkSheet")
    browser.command("press", "ArrowLeft")
    browser.command("wait", "--fn", "studioStem.textContent.includes('选择')")
    assert ink_count(browser, "studioInkSheet") == 0
    browser.command("click", "#studioNext")
    browser.command("wait", "--fn", "!studioPen.disabled")
    assert ink_count(browser, "studioInkSheet") == 1
    click_visible(browser, "#studioPrev")
    browser.command("wait", "--fn", "studioDialog.open && studioQuestion.textContent === '第 1 题' && !studioPen.disabled")
    assert ink_count(browser, "studioInkSheet") == 0
    browser.command("click", "#studioNext")
    browser.command("wait", "--fn", "!studioPen.disabled && studioStem.textContent.includes('本卷题文')")
    assert ink_count(browser, "studioInkSheet") == 1
    click_visible(browser, "#studioClose")

    browser.evaluate("PaperStore.cart = PaperStore.cart.slice(1); openSavedPapersModal().then(() => true)")
    cart_before = browser.evaluate("JSON.stringify(PaperStore.cart)")
    click_visible(browser, f'.saved-paper-lesson-action[onclick="presentSavedPaper({paper}, this)"]')
    browser.command("wait", "--fn", "studioDialog.open && !studioPen.disabled")
    assert browser.evaluate("studioOrigin.textContent") == "试讲样例"
    check_studio_fullscreen(browser)
    browser.command("click", "#studioNext")
    browser.command("wait", "--fn", "studioDialog.open && studioStem.textContent.includes('本卷题文') && !studioPen.disabled")
    browser.command("set", "viewport", "375", "760")
    browser.command("click", "#studioReveal")
    assert browser.evaluate("""studioSolution.getBoundingClientRect().top >= studioReading.getBoundingClientRect().bottom
        && studioDialog.scrollWidth === studioDialog.clientWidth
        && studioReveal.getBoundingClientRect().bottom <= innerHeight
        && studioAnswer.querySelector('.katex') !== null""")
    click_visible(browser, "#studioPen")
    assert browser.evaluate("""!studioInkOptions.hidden && studioInkOptions.getBoundingClientRect().right <= innerWidth
        && studioInkOptions.getBoundingClientRect().top > 0
        && getComputedStyle(studioAnswer).fontSize === '18px'""")
    click_visible(browser, "#studioEraser")
    assert_eraser_panel_layout(browser)
    click_visible(browser, "#studioClose")
    assert browser.evaluate("JSON.stringify(PaperStore.cart)") == cart_before
