"""A4 answer handouts through the existing browser print action, without XeLaTeX."""

import json

from PIL import Image, ImageDraw
import pymupdf
import pytest

from test_paper_print_browser import _print_chromium_page_to_pdf
from test_preview_browser import browser, pytestmark  # noqa: F401


ANSWERS = '''button[onclick="printPaperLayout('answers')"]'''
QUESTIONS = 'button[onclick="printPaperLayout()"]'


def _add_questions(browser, rows, *, paper_type="quiz", section_order=()):
    payload = json.dumps([rows, paper_type, section_order], ensure_ascii=False)
    browser.evaluate(r"""(async () => {
        const [rows, paperType, sectionOrder] = FIXTURE;
        const cart = [];
        for (const row of rows) {
            const form = new FormData();
            Object.entries({difficulty: 'normal', ...row}).forEach(([key, value]) => form.set(key, value));
            const response = await fetch('/api/questions', {method: 'POST', body: form});
            const data = await response.json();
            if (!response.ok) throw Error(JSON.stringify(data));
            cart.push({id: data.question.id, score: 5, solution_space: 0});
        }
        PaperStore.meta = {...PaperStore.meta, title: '数学专题练习', subtitle: '',
            paper_type: paperType, section_order: sectionOrder, show_notice: false, show_secret: false};
        PaperStore.cart = cart;
        PaperStore.questionsMap = {};
        await renderPaperWorkspace();
        setPaperMobilePane('preview');
        window.__printCalls = 0;
        window.print = () => { window.__printCalls++; };
        return true;
    })()""".replace("FIXTURE", payload))


def _click_print(browser, button=ANSWERS):
    browser.command("scrollintoview", button)
    browser.settle()
    browser.command("click", button)


def _sample_figure(path):
    diagram = Image.new("RGB", (420, 170), "white")
    draw = ImageDraw.Draw(diagram)
    draw.polygon([(38, 149), (377, 149), (164, 18)], outline="#172554", width=4)
    draw.line([(164, 18), (164, 149)], fill="#1d4ed8", width=3)
    diagram.save(path)


@pytest.mark.parametrize("width,paper_type", [(1600, "quiz"), (375, "exam_19")])
def test_answer_print_matches_paper_numbers_and_paginates(browser, tmp_path, width, paper_type):
    browser.command("set", "viewport", str(width), "900")
    uploads = browser.root / "static" / "uploads"
    diagram = f"/static/uploads/answer-diagram-{width}.png"
    tikz = f"/static/uploads/answer-tikz-{width}.png"
    _sample_figure(uploads / diagram.split("/")[-1])
    _sample_figure(uploads / tikz.split("/")[-1])
    paragraphs = [f"推导步骤{i:03}，由递推关系计算下一项并记录该步结果。" for i in range(1, 65)]
    detailed_answer = "\n\n".join([
        r"解答过程示例。由 $a_n=\frac{n(n+1)}2$ 可得：",
        r"$$\frac{a_{n+1}}{a_n}=\frac{n+2}{n}$$",
        r"\begin{enumerate}\item 先检查初始项。\item 再求递推关系。\end{enumerate}",
        "| 项次 | 数值 |\n| --- | --- |\n| 初始项 | $a_1=1$ |",
        f"![解析三角形]({diagram})",
        *paragraphs,
        "得到最终递推结论。",
    ])
    rows = [
        {"content": f"本卷选择题题干 {width}", "question_type": "single_choice", "answer_markdown": "选择答案为甲。"},
        {"content": f"本卷填空题题干 {width}", "question_type": "fill_in_blank"},
        {"content": f"本卷解答题题干 {width}", "question_type": "detailed_answer",
         "answer_markdown": detailed_answer, "review": "教师评析专用文字",
         "answer_tikz_assets": json.dumps([
             {"id": f"answer-figure-{index}", "image_path": path,
              "tikz_code": r"\begin{tikzpicture}\draw (0,0)--(1,1);\end{tikzpicture}"}
             for index, path in enumerate((diagram, tikz), start=1)
         ])},
    ]
    if paper_type == "quiz":
        rows.append({"content": "本卷自定义题干", "question_type": "拓展题", "answer_markdown": "拓展题的参考结果。"})
    _add_questions(browser, rows, paper_type=paper_type, section_order=["detailed_answer", "fill_in_blank", "single_choice"])
    original_title = browser.evaluate("document.title")
    if width == 375:
        browser.evaluate("document.documentElement.classList.add('dark'); document.body.classList.add('dark'); true")

    _click_print(browser)
    browser.command("wait", "--fn", "window.__printCalls === 1")
    assert browser.evaluate("document.title") == "数学专题练习 - 答案与解析"
    assert browser.evaluate("""(() => {
        const output = document.getElementById('paperPrintOutput');
        const printNumbers = [...output.querySelectorAll('[data-paper-answer-number]')].map(el => el.dataset.paperAnswerNumber);
        const paperNumbers = [...document.querySelectorAll('#a4PaperPreviewSheet .paper-question-number')]
            .map(el => el.textContent.replace('.', ''));
        return printNumbers.join(',') === paperNumbers.join(',')
            && getComputedStyle(output).visibility === 'hidden'
            && output.querySelectorAll('.katex').length >= 3
            && output.querySelectorAll('img').length === 2
            && [...output.querySelectorAll('img')].every(img => img.naturalWidth > 0)
            && !output.querySelector('button, .solution-space-zone, .paper-q-item');
    })()""")
    expected_numbers = [1, 2, 3, 4] if paper_type == "quiz" else [1, 12, 15]
    assert browser.evaluate("[...document.querySelectorAll('[data-paper-answer-number]')].map(el => +el.dataset.paperAnswerNumber)") == expected_numbers

    printed = tmp_path / "答案与解析.pdf"
    _print_chromium_page_to_pdf(browser, printed)
    with pymupdf.open(printed) as pdf:
        assert len(pdf) >= 2
        assert all(page.rect.width == pytest.approx(595.28, abs=1) for page in pdf)
        assert all(page.rect.height == pytest.approx(841.89, abs=1) for page in pdf)
        page_texts = ["".join(page.get_text().split()) for page in pdf]
        assert all(page_texts)
        text = "".join(page_texts)
        for phrase in ("数学专题练习", "答案与解析", "选择答案为甲", "暂无答案与解析", "先检查初始项",
                       "（1）", "（2）", "项次", "得到最终递推结论"):
            assert phrase in text
        if paper_type == "quiz":
            answer_order = ["解答过程示例", "暂无答案与解析", "选择答案为甲", "拓展题的参考结果"]
        else:
            answer_order = ["选择答案为甲", "暂无答案与解析", "解答过程示例"]
        offsets = [text.index(answer) for answer in answer_order]
        assert offsets == sorted(offsets)
        assert "题干" not in text and "教师评析专用文字" not in text
        assert all(text.count(f"推导步骤{i:03}") == 1 for i in range(1, 65))
        assert sum("推导步骤" in page_text for page_text in page_texts) > 1
        assert sum(len(page.get_image_info()) for page in pdf) == 2
        math_colors = set()
        for page in pdf:
            pixmap = page.get_pixmap(matrix=pymupdf.Matrix(0.5, 0.5))
            assert pixmap.pixel(10, 10) == (255, 255, 255)
            for x0, y0, x1, y1, *_ in page.get_text("blocks"):
                assert x0 >= 69 and x1 <= page.rect.width - 69
                assert y0 >= 69 and y1 <= page.rect.height - 69
            math_colors.update(span["color"] for block in page.get_text("dict")["blocks"]
                               for line in block.get("lines", []) for span in line["spans"]
                               if span["font"].startswith("KaTeX"))
        assert math_colors == {0x0F172A}

    assert browser.evaluate("""(() => {
        window.dispatchEvent(new Event('afterprint'));
        return !document.getElementById('paperPrintOutput') && !document.documentElement.classList.contains('printing-paper');
    })()""")
    assert browser.evaluate("document.title") == original_title
    _click_print(browser, QUESTIONS)
    browser.command("wait", "--fn", "window.__printCalls === 2")
    assert browser.evaluate("""(() => {
        const output = document.getElementById('paperPrintOutput');
        const ok = output.querySelector('.paper-print-page') && !output.querySelector('[data-paper-answer-number]')
            && !output.textContent.includes('选择答案为甲');
        window.dispatchEvent(new Event('afterprint'));
        return Boolean(ok);
    })()""")
    browser.evaluate("document.documentElement.classList.remove('dark'); document.body.classList.remove('dark'); true")


def test_answer_print_rejects_missing_figure_and_can_retry(browser):
    diagram = browser.root / "static" / "uploads" / "print-missing-answer.png"
    _sample_figure(diagram)
    _add_questions(browser, [{"content": "需要核对解析配图的题目", "question_type": "detailed_answer",
                             "answer_markdown": f"解析。\n\n![](/static/uploads/{diagram.name})"}])
    diagram.unlink()
    _click_print(browser)
    browser.command("wait", "--text", "第 1 题的解析配图无法加载，请核对后再打印。")
    assert browser.evaluate("window.__printCalls === 0 && !document.getElementById('paperPrintOutput')")
    _sample_figure(diagram)
    _click_print(browser)
    browser.command("wait", "--fn", "window.__printCalls === 1")
    browser.evaluate("window.dispatchEvent(new Event('afterprint')); true")


@pytest.mark.parametrize("placement", ["display", "choices"])
def test_answer_print_reports_an_oversized_formula_without_truncating_it(browser, placement):
    formula = "+".join(f"a_{{{index}}}" for index in range(70))
    answer = f"$${formula}$$" if placement == "display" else (
        "\\begin{choices}\n" + f"\\item ${formula}$\n" + "\\item 乙\n\\item 丙\n\\item 丁\n\\end{choices}"
    )
    _add_questions(browser, [{"content": f"需要调整解析公式宽度的题目 {placement}", "question_type": "detailed_answer",
                             "answer_markdown": answer}], paper_type="exam_19")
    _click_print(browser)
    browser.command("wait", "--text", "第 15 题的解析有公式或表格超出 A4 正文范围，请调整后再打印。")
    assert browser.evaluate("window.__printCalls === 0 && !document.getElementById('paperPrintOutput')")
