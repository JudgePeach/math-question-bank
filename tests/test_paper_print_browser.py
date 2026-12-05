"""Print the editable A4 sheets and compare the real Chromium and XeLaTeX output."""

import base64
import json
import subprocess

from PIL import Image, ImageDraw
import pytest

from test_pdf_export_browser import pdf_browser, pytestmark  # noqa: F401


def _put_question_on_paper(browser, content, question_type="fill_in_blank", **figure_settings):
    question = browser.evaluate(r"""(async()=>{
      const form=new FormData();
      Object.entries({content:CONTENT,question_type:QUESTION_TYPE,difficulty:'normal',...FIGURE_SETTINGS})
        .forEach(([key,value])=>form.set(key,value));
      const response=await fetch('/api/questions',{method:'POST',body:form});
      const data=await response.json();if(!response.ok)throw Error(JSON.stringify(data));
      const question=data.question;
      PaperStore.meta={...PaperStore.meta,title:'PDF导出错误浏览器验收',subtitle:'',paper_type:'quiz',
        show_notice:false,show_secret:false};
      PaperStore.cart=[{id:question.id,score:5,solution_space:0}];
      PaperStore.questionsMap={[question.id]:question};
      selectWorkspace('paper','组卷排版');await renderPaperWorkspace();
      if(typeof setPaperMobilePane==='function')setPaperMobilePane('preview');
      return question;
    })()""".replace("FIGURE_SETTINGS", json.dumps(figure_settings))
          .replace("QUESTION_TYPE", json.dumps(question_type)).replace("CONTENT", json.dumps(content, ensure_ascii=False)))
    browser.command("wait", "--fn", "!PaperStore.cartQuestionLoad.loading && !!document.querySelector(\"button[onclick=\\\"exportPaperPdf('paper')\\\"]\")")
    return question


def _print_chromium_page_to_pdf(browser, printed):
    cdp = browser.command("get", "cdp-url")
    endpoint = next(value for value in cdp.values() if isinstance(value, str) and value.startswith("ws"))
    # The CLI's PDF shortcut forces Letter. Ask this same Chromium page to
    # honor the physical paper size declared by the production print styles.
    script = r"""
    const fs = require('node:fs');
    const [endpoint, pageUrl, filename] = process.argv.slice(2);
    const socket = new WebSocket(endpoint);
    let counter = 0;
    function send(method, params, sessionId) {
        const id = ++counter;
        return new Promise((resolve, reject) => {
            function onMessage(event) {
                const reply = JSON.parse(event.data);
                if (reply.id !== id) return;
                socket.removeEventListener('message', onMessage);
                if (reply.error) reject(new Error(reply.error.message));
                else resolve(reply.result);
            }
            socket.addEventListener('message', onMessage);
            socket.send(JSON.stringify({id, method, params, sessionId}));
        });
    }
    socket.addEventListener('open', async () => {
        try {
            const targets = await send('Target.getTargets', {});
            const target = targets.targetInfos.find(item => item.type === 'page' && item.url === pageUrl);
            if (!target) throw new Error('Printed page was not found');
            const {sessionId} = await send('Target.attachToTarget', {targetId: target.targetId, flatten: true});
            const {data} = await send('Page.printToPDF', {
                preferCSSPageSize: true, printBackground: true, displayHeaderFooter: false
            }, sessionId);
            fs.writeFileSync(filename, Buffer.from(data, 'base64'));
        } catch (error) {
            console.error(error);
            process.exitCode = 1;
        } finally {
            socket.close();
        }
    });
    """
    subprocess.run(
        ["node", "-", endpoint, browser.evaluate("location.href"), str(printed)],
        input=script, text=True, check=True, timeout=20,
    )


def _render_both_paper_pdfs(browser, printed):
    browser.evaluate("""(() => {
        window.__paperPrintInvoked = false;
        window.print = () => { window.__paperPrintInvoked = true; };
        return true;
    })()""")
    button = 'button[onclick="printPaperLayout()"]'
    browser.command("scrollintoview", button)
    browser.command("click", button)
    browser.command("wait", "--fn", "window.__paperPrintInvoked === true")
    _print_chromium_page_to_pdf(browser, printed)
    browser.evaluate("window.dispatchEvent(new Event('afterprint'));true")

    encoded = browser.evaluate("""(async () => {
        const { meta, cart } = PaperStore;
        const response = await fetch('/api/paper/export/pdf', {
            method: 'POST', headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({...meta, questions:cart, target:'paper'})
        });
        if (!response.ok) throw Error(await response.text());
        const data = new Uint8Array(await response.arrayBuffer());
        return btoa(Array.from(data, byte => String.fromCharCode(byte)).join(''));
    })()""")
    return base64.b64decode(encoded)


def test_paper_keeps_a_near_fit_terminal_formula_on_its_latex_line(pdf_browser, tmp_path):
    import pymupdf

    browser = pdf_browser
    stem = (r"设椭圆 $C:\frac{x^2}{a^2}+\frac{y^2}{b^2}=1$（$a>b>0$）的离心率为 "
            r"$\frac{2\sqrt{2}}{3}$，下顶点为 $A$，右顶点为 $B$，$\lvert AB\rvert=\sqrt{10}$。")
    followup = "\n" + r"""\begin{enumerate}
\item 求椭圆 $C$ 的标准方程；
\item 写出下一步结论。
\end{enumerate}"""
    question = _put_question_on_paper(browser, stem + followup, "detailed_answer")
    baseline_delta = """(() => {
        const prose = document.querySelector('.paper-stem-paragraph');
        const walker = document.createTreeWalker(prose, NodeFilter.SHOW_TEXT);
        const tops = [];
        const range = document.createRange();
        while (walker.nextNode()) {
            const node = walker.currentNode;
            if (node.parentElement.closest('.katex')) continue;
            for (const char of ['设', '。']) {
                const index = node.data.indexOf(char);
                if (index < 0) continue;
                range.setStart(node, index);
                range.setEnd(node, index + 1);
                tops.push(range.getBoundingClientRect().top);
            }
        }
        if (tops.length !== 2) throw Error('Expected the visible start and end of the stem');
        return tops[1] - tops[0];
    })()"""
    browser.settle()
    assert browser.evaluate(baseline_delta) == pytest.approx(0, abs=.5)
    printed = tmp_path / "terminal-formula-web.pdf"
    compiled = _render_both_paper_pdfs(browser, printed)
    with pymupdf.open(printed) as web, pymupdf.open(stream=compiled, filetype="pdf") as tex:
        assert len(web) == len(tex) == 1
        web_gap = web[0].search_for("求椭圆")[0].y0 - web[0].search_for("设椭圆")[0].y0
        tex_gap = tex[0].search_for("求椭圆")[0].y0 - tex[0].search_for("设椭圆")[0].y0
        assert web_gap == pytest.approx(tex_gap, abs=3)
    # Long prose can still wrap, with the ending punctuation following the math.
    browser.evaluate("""(() => {
        const [id, content] = INPUT;
        PaperStore.questionsMap[id].content = content;
        renderPaperCanvas();
        return true;
    })()""".replace("INPUT", json.dumps([question["id"], ("较长的题干说明，" * 28) + stem + followup])))
    browser.settle()
    assert browser.evaluate(baseline_delta) > 10

    long_formula = "试写下列行内等式 $x=" + "y+" * 80 + "z$。"
    browser.evaluate("""(() => {
        const [id, content] = INPUT;
        PaperStore.questionsMap[id].content = content;
        renderPaperCanvas();
        return true;
    })()""".replace("INPUT", json.dumps([question["id"], long_formula])))
    browser.settle()
    assert browser.evaluate("""(() => {
        const stem = document.querySelector('.paper-stem-paragraph');
        const bases = [...stem.querySelectorAll('.katex-html > .base')];
        const first = bases[0].getBoundingClientRect();
        const last = bases.at(-1).getBoundingClientRect();
        const punctuation = stem.querySelector('.paper-math-ending').lastElementChild.getBoundingClientRect();
        return last.top - first.top > first.height
            && punctuation.top < last.bottom && punctuation.bottom > last.top
            && stem.scrollWidth <= stem.clientWidth + 1;
    })()""")


def test_written_paper_uses_latex_paragraph_starts_and_can_split_line_end_math(pdf_browser, tmp_path):
    import pymupdf

    browser = pdf_browser
    stem = r"""首段文字说明平面内点和直线的关系，可依照下面给出的规则记录数据并比较两次测量所得的数值，最后核对这些量是否满足以下条件。

以下先列出关系式。\[x=y\]续接正文丁。

再看下一条关系。\[u=v\]

后起段落己。\\续行文字庚。\par\noindent 无缩进辛。

（1）记录：测量数据中存在横、纵坐标均为整数的测试点 $P$，相邻两次差值均不超过 $\sqrt{\frac{a^2+b^2}{2}}-200$ 个单位，最后保存记录；
（2）记录：测量数据中存在横、纵坐标均为整数的测试点 $Q$，其到原点的距离小于 $\sqrt{a^2+b^2}$，再复核其落在指定范围内的条件和计算过程，记录对应结果。"""
    _put_question_on_paper(browser, stem, "detailed_answer")
    browser.settle()
    printed = tmp_path / "written-paragraphs-web.pdf"
    compiled = _render_both_paper_pdfs(browser, printed)
    with pymupdf.open(printed) as web, pymupdf.open(stream=compiled, filetype="pdf") as tex:
        assert len(web) == len(tex) == 1
        for page in (web[0], tex[0]):
            indents = {
                "首段文字": 21, "以下先列出": 21, "续接正文": 0, "再看下一条": 21,
                "后起段落": 21, "续行文字": 0, "无缩进": 0, "200": 0,
            }
            for text, indent in indents.items():
                assert page.search_for(text)[0].x0 == pytest.approx(72 + indent, abs=1)

            # The short root and the closing comma are on the preceding line.
            limit = page.search_for("距离小于")[0]
            assert any(mark.x0 > limit.x1 + 20 and abs(mark.y0 - limit.y0) < 1
                       for mark in page.search_for("，"))


@pytest.mark.parametrize(
    ("record_count", "figure_pages"), [(53, [2, 3]), (69, [3, 3])],
    ids=["figures-on-separate-pages", "stem-tail-moves-with-first-figure"],
)
def test_long_stem_and_two_figures_continue_on_both_paper_pdfs(pdf_browser, tmp_path, record_count, figure_pages):
    import pymupdf

    browser = pdf_browser
    uploads = browser.root / "static" / "uploads"
    for name in ("diagram-one.png", "diagram-two.png"):
        image = Image.new("RGB", (900, 900), "white")
        drawing = ImageDraw.Draw(image)
        for offset in range(150, 851, 100):
            drawing.line((150, offset, 850, offset), fill="#dbe5ee", width=2)
            drawing.line((offset, 150, offset, 850), fill="#dbe5ee", width=2)
        edge = "#18486f"
        if name == "diagram-one.png":
            drawing.polygon(((250, 650), (750, 650), (450, 250)), outline=edge, width=8)
            drawing.line((450, 250, 450, 650), fill="#a65b2b", width=5)
            for label, point in (("A", (452, 216)), ("B", (217, 695)), ("C", (765, 695)), ("D", (456, 695))):
                drawing.text(point, label, fill=edge, font_size=37)
        else:
            drawing.ellipse((250, 250, 750, 750), outline=edge, width=8)
            drawing.line((250, 500, 750, 500), fill="#a65b2b", width=5)
            drawing.ellipse((491, 491, 509, 509), fill=edge)
            for label, point in (("E", (205, 505)), ("O", (468, 518)), ("F", (765, 505))):
                drawing.text(point, label, fill=edge, font_size=37)
        image.save(uploads / name)

    first = _put_question_on_paper(
        browser, r"预备题。计算 $3^2+4^2$，并说明勾股定理的适用条件。", "detailed_answer",
    )
    observations = [
        r"从点 $A$ 向直线 $BC$ 作垂线，记垂足为 $D$。",
        r"将线段 $BD$ 与 $DC$ 记入表中，核对两段之和。",
        r"取圆心 $O$，沿同一直线选取圆上的点 $E$ 和 $F$。",
        r"用坐标检验各点间距离，并记录结论成立的条件。",
    ]
    rows = [f"记录{index:02d}。{observations[(index - 1) % len(observations)]}"
            for index in range(1, record_count + 1)]
    rows.append(r"长题末段。参照图一的垂足与图二的直径，证明 $AD^2=BD\cdot DC$ 成立的条件。")
    long = _put_question_on_paper(
        browser, "\n\n".join([*rows, "![图一](/static/uploads/diagram-one.png)", "![图二](/static/uploads/diagram-two.png)"]),
        "detailed_answer", figure_align="bottom_right", figure_align_custom="true", figure_size="large",
    )
    last = _put_question_on_paper(browser, "后续题。写下一条能推广到一般三角形的结论。", "detailed_answer")
    browser.evaluate("""(async () => {
        PaperStore.meta.title = '长题图文跨页对照';
        PaperStore.meta.subtitle = '几何探究样卷';
        PaperStore.cart = ITEMS;
        await renderPaperWorkspace();
        const images = [...a4PaperPreviewSheet.querySelectorAll('img')];
        images.forEach(image => { image.loading = 'eager'; });
        await Promise.all(images.map(image => image.decode()));
        return true;
    })()""".replace("ITEMS", json.dumps([
        {"id": first["id"], "score": 5, "solution_space_lines": 28},
        {"id": long["id"], "score": 12, "solution_space_lines": 2},
        {"id": last["id"], "score": 5, "solution_space": 0},
    ])))
    preview_layout = """Array.from(a4PaperPreviewSheet.querySelectorAll('.a4-paper-sheet'), page => ({
        expanded: page.dataset.paperPageExpanded,
        labels: [...page.textContent.matchAll(/记录\\d{2}|长题末段|后续题/g)].map(match => match[0]),
        figures: [...page.querySelectorAll('img')].map(image => image.getAttribute('src')),
    }))"""
    browser.settle()
    wide = browser.evaluate(preview_layout)
    assert all(page["expanded"] == "false" for page in wide)
    assert [name for page in wide for name in page["figures"]] == [
        "/static/uploads/diagram-one.png", "/static/uploads/diagram-two.png",
    ]
    browser.command("set", "viewport", "375", "812")
    browser.settle()
    assert browser.evaluate(preview_layout) == wide
    browser.command("set", "viewport", "1600", "1100")
    browser.settle()
    assert browser.evaluate(preview_layout) == wide

    printed, compiled = tmp_path / "browser-print.pdf", tmp_path / "xelatex.pdf"
    compiled.write_bytes(_render_both_paper_pdfs(browser, printed))
    expected_records = [list(range(1, 4)), list(range(4, 37)), list(range(37, record_count + 1)), []]
    for path in (printed, compiled):
        with pymupdf.open(path) as pdf:
            text_by_page = ["".join(page.get_text().split()) for page in pdf]
            text = "".join(text_by_page)
            actual_image_pages = [index for index, page in enumerate(pdf) for _ in page.get_image_info()]
            assert len(pdf) == 4 and text.count("长题末段") == 1
            assert all(text.count(f"记录{index:02d}") == 1 for index in range(1, record_count + 1))
            records = [[idx for idx in range(1, record_count + 1) if f"记录{idx:02d}" in page] for page in text_by_page]
            assert records == expected_records
            if path == printed:
                assert records == [[int(label[2:]) for label in page["labels"] if label.startswith("记录")] for page in wide]
            assert actual_image_pages == figure_pages
            last_stem = pdf[figure_pages[0]].search_for("长题末段")[0]
            first_figure = pymupdf.Rect(pdf[figure_pages[0]].get_image_info()[0]["bbox"])
            second_figure = pymupdf.Rect(pdf[figure_pages[1]].get_image_info()[-1]["bbox"])
            assert last_stem.y1 < first_figure.y0
            assert second_figure.y1 + 30 < pdf[3].search_for("后续题")[0].y0
            body_bounds = pymupdf.Rect(71, 71, 525, 771)
            assert body_bounds.contains(first_figure) and body_bounds.contains(second_figure)
            assert all(f"第{index}页" in page_text for index, page_text in enumerate(text_by_page, 1))
