"""Actual XeLaTeX failures remain inspectable in the isolated browser UI."""

import base64
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
from unittest.mock import patch
import zipfile

import pytest
from PIL import Image, ImageDraw

from test_preview_browser import browser as source_browser
from mathbank.paths import SYSTEM_GENERATED_DIR


ROOT = Path(__file__).resolve().parents[1]
EVIDENCE = Path(os.environ.get("MATHBANK_PDF_EXPORT_EVIDENCE_DIR", "")) if os.environ.get(
    "MATHBANK_PDF_EXPORT_EVIDENCE_DIR") else SYSTEM_GENERATED_DIR / "test_artifacts" / "pdf-export-browser"
pytestmark = pytest.mark.skipif(
    os.environ.get("MATHBANK_TEST_BROWSER") != "1" or not shutil.which("xelatex"),
    reason="opt-in source-only browser and native XeLaTeX regression",
)


@pytest.fixture(scope="module")
def pdf_browser(tmp_path_factory):
    # The shared fixture copies only source/templates/static and creates its
    # own DB. Explicitly blank inherited provider keys as well as omitting .env.
    blank_keys = {key: "" for key in os.environ if "API_KEY" in key}
    blank_keys.update({key: "" for key in (
        "DEEPSEEK_API_KEY", "SILICONFLOW_API_KEY", "ALI_BAILIAN_API_KEY",
        "ZHONGZHAN_API_KEY", "ZHONGZHAN_GPT_API_KEY", "ZHONGZHAN_CLAUDE_API_KEY",
        "OPENAI_API_KEY",
    )})
    blank_keys["PREFER_PARSE_MODEL"] = "deepseek-flash"
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    with patch.dict(os.environ, blank_keys, clear=False):
        yield from source_browser.__wrapped__(tmp_path_factory)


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
    browser.evaluate(r"""(()=>{
      if(!window.__exportEvidenceFetch){
        window.__exportEvidenceFetch=window.fetch;
        window.fetch=async(...args)=>{
          const response=await window.__exportEvidenceFetch(...args);
          if(String(args[0]).startsWith('/api/paper/export/')){
            window.__lastExportEvidence={url:String(args[0]),status:response.status,
              data:await response.clone().json().catch(()=>null)};
          }
          return response;
        };
      }
      window.__lastExportEvidence=null;
      return true;
    })()""")
    return question


def _assert_core_error(text, question_id, bad_fragment):
    assert "卷面第 1 题" in text
    assert f"题库 ID {question_id}" in text
    assert bad_fragment in text
    assert "请核对这一处" in text


PDF_BUTTON = """button[onclick="exportPaperPdf('paper')"]"""


def _open_pdf_preview(browser):
    browser.command("scrollintoview", PDF_BUTTON)
    browser.settle()
    browser.command("click", PDF_BUTTON)
    browser.command("wait", "#paperPdfDialog[open]")


def _inspect_pdf_error(browser, filename, expected_text):
    _open_pdf_preview(browser)
    browser.command("wait", "#paperPdfDiagnostic:not([hidden])")
    text = browser.evaluate("document.getElementById('paperPdfDialog').innerText")
    assert expected_text in text
    assert browser.evaluate("document.getElementById('paperPdfDownload').hidden")
    assert browser.evaluate("document.getElementById('paperPdfDialog').scrollWidth <= document.getElementById('paperPdfDialog').clientWidth")
    browser.command("screenshot", str(EVIDENCE / filename))
    browser.command("click", "#paperPdfDialog [data-paper-dialog-close]")
    return text, browser.evaluate("window.__lastExportEvidence")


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

    _open_pdf_preview(browser)
    browser.command("wait", "#paperPdfDownload:not([hidden])")
    encoded = browser.evaluate("""(async()=>{
      const data = new Uint8Array(await (await fetch(document.getElementById('paperPdfFrame').src)).arrayBuffer());
      return btoa(Array.from(data, byte => String.fromCharCode(byte)).join(''));
    })()""")
    browser.command("click", "#paperPdfDialog [data-paper-dialog-close]")
    return base64.b64decode(encoded)


def test_print_and_latex_pdf_share_title_hierarchy_and_subquestions(pdf_browser, tmp_path):
    import pymupdf

    browser = pdf_browser
    _put_question_on_paper(browser, r"""已知椭圆 $E:\frac{x^2}{4}+y^2=1$。
\begin{enumerate}
\item 求椭圆的焦点坐标；
\item 求经过焦点的弦长。
\begin{enumerate}
\item 先讨论焦点所在一侧。
\begin{enumerate}
\item 写出第一种情形；
\item[注] 保留题目自带标签；
\item 写出第二种情形。
\begin{enumerate}
\item 代入初值。
\end{enumerate}
\end{enumerate}
\item 再整理所得结果。
\begin{enumerate}[label={（\Alph*）},start=3]
\item 验证首项编号；
\item 验证后续编号。
\end{enumerate}
\end{enumerate}
\end{enumerate}""", "detailed_answer")
    browser.evaluate("""(() => {
        PaperStore.meta.title = '每日小练';
        PaperStore.meta.subtitle = '道虽远，行则将至';
        renderPaperCanvas();
        return true;
    })()""")
    browser.settle()
    web = browser.evaluate("""(() => {
        const page = document.querySelector('.paper-preview-page .a4-paper-sheet');
        const scale = page.offsetWidth / page.getBoundingClientRect().width * 0.75;
        const elements = ['.canvas-meta-title', '.paper-subject', '.canvas-meta-subtitle', '.paper-sec-block h3'];
        const label = page.querySelector('.paper-question-number');
        const parts = [...page.querySelectorAll('.paper-subquestion-number')];
        return {
            fonts: elements.map(s => parseFloat(getComputedStyle(page.querySelector(s)).fontSize) * .75),
            gutter: label.getBoundingClientRect().width * scale,
            labels: parts.map(element=>element.textContent),
            subquestionGap: (parts[1].getBoundingClientRect().top - parts[0].getBoundingClientRect().top) * scale,
            bodyLeading: parseFloat(getComputedStyle(page.querySelector('.paper-q-item')).lineHeight) * .75
        };
    })()""")
    assert web["fonts"] == pytest.approx([18, 14, 10.5, 11], abs=.02)
    assert web["gutter"] == pytest.approx(21, abs=.02)
    assert web["labels"] == ["（1）", "（2）", "（a）", "（i）", "（ii）", "A.", "（b）", "（C）", "（D）"]
    assert web["bodyLeading"] == pytest.approx(16.38 * 1.3, abs=.02)
    labeled_parts = (
        "（a）先讨论", "（i）写出第一种", "注保留题目自带标签", "（ii）写出第二种",
        "A.代入初值", "（b）再整理", "（C）验证首项", "（D）验证后续",
    )

    _open_pdf_preview(browser)
    browser.command("wait", "#paperPdfDownload:not([hidden])")
    encoded = browser.evaluate("""(async()=>{
      const data = new Uint8Array(await (await fetch(document.getElementById('paperPdfFrame').src)).arrayBuffer());
      return btoa(Array.from(data, byte => String.fromCharCode(byte)).join(''));
    })()""")
    with pymupdf.open(stream=base64.b64decode(encoded), filetype="pdf") as pdf:
        assert len(pdf) == 1
        page = pdf[0]
        spans = [span for block in page.get_text("dict")["blocks"] for line in block.get("lines", [])
                 for span in line["spans"]]
        title, subject, subtitle, section = [next(span for span in spans if text in span["text"])
                                            for text in ("每日小练", "数学", "道虽远，行则将至", "解答题")]
        assert [span["size"] for span in (title, subject, subtitle, section)] == pytest.approx(web["fonts"], abs=.03)
        assert "Hei" not in subject["font"] and "Bold" not in subject["font"]
        latex_text = "".join(page.get_text().split())
        assert "（1）" in latex_text
        assert all(part in latex_text for part in labeled_parts)
        assert page.search_for("已知椭圆")[0].x0 - section["bbox"][0] == pytest.approx(web["gutter"], abs=1)
        first = page.search_for("求椭圆的焦点坐标")[0]
        second = page.search_for("求经过焦点的弦长")[0]
        latex_subquestion_gap = second.y0 - first.y0
    browser.command("click", "#paperPdfDialog [data-paper-dialog-close]")

    browser.evaluate("""(() => {
        window.__paperPrintInvoked = false;
        window.print = () => { window.__paperPrintInvoked = true; };
        const style = document.createElement('style');
        style.id = 'paper-marker-fallback-fixture';
        style.textContent = '@media print {li::marker {content: normal !important;}}';
        document.head.appendChild(style);
        return true;
    })()""")
    button = 'button[onclick="printPaperLayout()"]'
    browser.command("scrollintoview", button)
    browser.settle()
    browser.command("click", button)
    browser.command("wait", "--fn", "window.__paperPrintInvoked === true")
    printed = tmp_path / "browser-paper.pdf"
    _print_chromium_page_to_pdf(browser, printed)
    with pymupdf.open(printed) as document:
        assert len(document) == 1
        page = document[0]
        printed_text = "".join(page.get_text().split())
        assert "（1）" in printed_text and "（2）" in printed_text
        assert all(part in printed_text for part in labeled_parts)
        first = page.search_for("求椭圆的焦点坐标")[0]
        second = page.search_for("求经过焦点的弦长")[0]
        assert second.y0 - first.y0 == pytest.approx(latex_subquestion_gap, abs=2.5)
        assert second.y0 - first.y0 == pytest.approx(web["subquestionGap"], abs=0.8)
    browser.evaluate("""window.dispatchEvent(new Event('afterprint'));
        document.getElementById('paper-marker-fallback-fixture').remove(); true""")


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


def test_inline_preview_updates_edited_stem_and_space_and_downloads_its_pdf(pdf_browser):
    import pymupdf

    browser = pdf_browser
    first = _put_question_on_paper(browser, "初始题目 FIRSTMARK", "detailed_answer")
    second = _put_question_on_paper(browser, "后续题目 SECONDMARK", "detailed_answer")
    browser.evaluate("""(async() => {
      PaperStore.cart.unshift({id: FIRST, score: 10, solution_space: 0});
      await renderPaperWorkspace();
      return true;
    })()""".replace("FIRST", str(first["id"])))
    browser.command("click", "#paperPreviewMode")
    browser.command("wait", "#paperLivePreviewDownload:not([hidden])")
    old = browser.evaluate("document.getElementById('paperLivePreviewDownload').getAttribute('href')")
    assert browser.evaluate("document.querySelectorAll('#paperLivePreviewPages img').length") == 1
    assert browser.evaluate("""(() => {
      const buttons = [...document.querySelectorAll('.paper-document-actions > button')].filter(button=>button.offsetHeight);
      return buttons.every(button=>button.offsetHeight <= 34)
        && !document.getElementById('paperExportPreflightStatus');
    })()""")

    browser.evaluate("""(() => {
      const original = window.fetch;
      window.fetch = async (...args) => {
        const response = await original(...args);
        if (args[0] === '/api/paper/preview' && !window.__heldPreview) {
          window.__heldPreview = true;
          await new Promise(resolve=>{ window.__releaseStalePreview = resolve; });
        }
        return response;
      };
      return true;
    })()""")
    browser.command("click", "#paperLivePreviewRefresh")
    browser.command("wait", "--fn", "!!window.__releaseStalePreview")
    browser.command("click", "#paperEditMode")
    editor = f'.paper-q-item[data-qid="{first["id"]}"] [data-paper-question-edit]'
    browser.command("scrollintoview", editor)
    browser.settle()
    browser.command("hover", f'.paper-q-item[data-qid="{first["id"]}"]')
    browser.command("click", editor)
    browser.command("fill", "#paperQuestionContent", "修改后的题目 REVISEDMARK")
    browser.command("click", "#paperQuestionForm [type=submit]")
    browser.evaluate(f"setQuestionSolutionSpace({first['id']},30);true")
    browser.command("click", "#paperPreviewMode")
    assert browser.evaluate("!document.getElementById('paperLivePreviewDownload').hasAttribute('href')")
    browser.evaluate("window.__releaseStalePreview(); true")
    browser.command("wait", "--fn", (
        "!document.getElementById('paperLivePreviewDownload').hidden && "
        "document.getElementById('paperLivePreviewDownload').getAttribute('href') !== " + json.dumps(old)
    ))
    browser.command("wait", "--fn", "document.querySelector('#paperLivePreviewPages img')?.naturalWidth > 0")
    sources = browser.evaluate("""(() => ({
      pdf: document.getElementById('paperLivePreviewDownload').href,
      pages: [...document.querySelectorAll('#paperLivePreviewPages img')].map(image=>image.src)
    }))()""")
    data = browser.evaluate("""(async()=>{
      const paths = PATHS;
      return Promise.all(paths.map(async path => {
        const response = await fetch(path);
        if (!response.ok) throw Error(response.status);
        const bytes = new Uint8Array(await response.arrayBuffer());
        return btoa(Array.from(bytes, byte=>String.fromCharCode(byte)).join(''));
      }));
    })()""".replace("PATHS", json.dumps([sources["pdf"], *sources["pages"]])))
    with pymupdf.open(stream=base64.b64decode(data[0]), filetype="pdf") as document:
        assert len(document) == len(sources["pages"]) == 2
        assert "REVISEDMARK" in document[0].get_text() and "FIRSTMARK" not in document[0].get_text()
        assert "SECONDMARK" in document[1].get_text()
        for page, raster in zip(document, data[1:]):
            scale = min(2, 1600 / max(page.rect.width, page.rect.height))
            expected = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), alpha=False)
            rendered = pymupdf.Pixmap(base64.b64decode(raster))
            assert rendered.digest == expected.digest

    browser.command("set", "viewport", "375", "900")
    assert browser.evaluate("""(() => {
        const preview = document.getElementById('paperLivePreview');
        return !preview.hidden && preview.clientHeight > 200 && preview.scrollWidth <= preview.clientWidth;
    })()""")
    browser.command("screenshot", str(EVIDENCE / "inline-pdf-preview-mobile.png"))
    browser.command("set", "viewport", "1600", "1100")
    browser.command("click", "#paperEditMode")
    browser.evaluate("suspendPaperLivePreview();true")


def test_paper_only_edit_survives_reopen_and_download_matches_preview(pdf_browser, tmp_path):
    browser = pdf_browser
    original = r"原题文字：计算 $x^2+1$ 的值。"
    revised = r"本卷题文：计算 $\frac{x^2+1}{2}$ 的值。"
    question = _put_question_on_paper(browser, original, "detailed_answer")
    qid = question["id"]
    edit = f'.paper-q-item[data-qid="{qid}"] [data-paper-question-edit]'
    browser.command("scrollintoview", edit)
    browser.settle()
    browser.command("hover", f'.paper-q-item[data-qid="{qid}"]')
    browser.command("click", edit)
    browser.command("fill", "#paperQuestionContent", revised)
    browser.command("click", "#paperQuestionForm [type=submit]")
    browser.command("wait", "--fn", f"document.querySelector('.paper-q-item[data-qid=\"{qid}\"]').innerText.includes('本卷题文')")
    assert browser.evaluate(f"JSON.parse(localStorage.mathbank_paper_cart)[0].content_override") == revised
    assert browser.evaluate(f"fetch('/api/questions/{qid}').then(r=>r.json()).then(q=>q.content)") == original
    assert browser.evaluate(f"""(() => {{
      updatePaperQuestionScore({qid}, '0');
      return PaperStore.cart[0].score === 0
        && document.querySelector('.paper-preview-actions').innerText.includes('总分: 0 分');
    }})()""")
    browser.evaluate("updateGlobalSolutionSpace(28); true")

    paper = browser.evaluate("""(async()=>{
      await savePaperToDb();
      const records = await fetch('/api/papers').then(r=>r.json());
      const id = Math.max(...records.data.map(record=>record.id));
      const saved = await fetch('/api/papers/' + id).then(r=>r.json());
      await loadSavedPaper(id);
      return saved.data;
    })()""")
    assert paper["questions"][0]["content_override"] == revised
    assert paper["questions"][0]["score"] == 0
    assert browser.evaluate("PaperStore.cart[0].score") == 0
    assert paper["questions"][0]["solution_space"] == 28
    assert paper["solution_space_default"] == 28
    assert browser.evaluate("PaperStore.cart[0].content_override") == revised

    _open_pdf_preview(browser)
    browser.command("wait", "#paperPdfDownload:not([hidden])")
    preview_bytes = browser.evaluate("""(async()=>{
      const {src} = document.getElementById('paperPdfFrame');
      if (document.getElementById('paperPdfDownload').href !== src) throw Error('Different PDF URLs');
      if (document.getElementById('paperPdfOpen').href !== src) throw Error('Different fallback PDF URL');
      return Array.from(new Uint8Array(await (await fetch(src)).arrayBuffer()));
    })()""")
    downloaded = tmp_path / "成品试卷.pdf"
    browser.command("download", "#paperPdfDownload", str(downloaded))
    assert downloaded.read_bytes() == bytes(preview_bytes)
    assert downloaded.read_bytes().startswith(b"%PDF-")
    if shutil.which("pdftotext") and shutil.which("pdfinfo"):
        text = subprocess.check_output(["pdftotext", str(downloaded), "-"], text=True)
        assert "本卷题文" in text and "原题文字" not in text
        info = subprocess.check_output(["pdfinfo", str(downloaded)], text=True)
        pages = next(int(line.split()[-1]) for line in info.splitlines() if line.startswith("Pages:"))
        assert pages >= 2
    browser.command("screenshot", str(EVIDENCE / "compiled-paper-preview.png"))
    browser.command("click", "#paperPdfDialog [data-paper-dialog-close]")
    browser.command("wait", "--fn", "!document.getElementById('paperPdfFrame').hasAttribute('src')")

    for target in ("tex", "word"):
        archive = browser.evaluate("""(async()=>{
          const response = await fetch('/api/paper/export/TARGET', {
            method: 'POST', headers: {'Content-Type': 'application/json'},
            body: JSON.stringify(PAYLOAD)
          });
          if (!response.ok) throw Error(await response.text());
          const bytes = new Uint8Array(await response.arrayBuffer());
          return btoa(Array.from(bytes, byte => String.fromCharCode(byte)).join(''));
        })()""".replace("TARGET", target).replace("PAYLOAD", json.dumps({**paper, "as_single_docx": True})))
        with zipfile.ZipFile(io.BytesIO(base64.b64decode(archive))) as zf:
            names = [name for name in zf.namelist() if name.endswith(".tex")] if target == "tex" else ["word/document.xml"]
            assert names
            for name in names:
                text = zf.read(name).decode("utf-8")
                assert "本卷题文" in text and "原题文字" not in text

    browser.command("scrollintoview", edit)
    browser.settle()
    browser.command("hover", f'.paper-q-item[data-qid="{qid}"]')
    browser.command("click", edit)
    browser.command("click", "#paperQuestionReset")
    browser.command("click", "#paperQuestionForm [type=submit]")
    assert browser.evaluate("PaperStore.cart[0].content_override === undefined")


@pytest.mark.parametrize("width", [1600, 375])
def test_browser_pdf_uses_the_editors_pages_with_formula_and_figure(pdf_browser, tmp_path, width):
    import pymupdf

    browser = pdf_browser
    browser.command("set", "viewport", str(width), "1000")
    image_path = browser.root / "static" / "uploads" / "paper-print-diagram.png"
    diagram = Image.new("RGB", (260, 140), "white")
    ImageDraw.Draw(diagram).polygon(((20, 115), (225, 115), (110, 22)), outline="black", width=3)
    diagram.save(image_path)
    choice = _put_question_on_paper(
        browser, r"""选择卷面样例：求 $\frac{x^2+1}{2}$。
\begin{choices}
\item 甲
\item 乙
\item 丙
\item 丁
\end{choices}""", "single_choice",
    )
    written = _put_question_on_paper(
        browser, "解答卷面样例：结合图形证明结论。\n\n![](/static/uploads/paper-print-diagram.png)", "detailed_answer",
    )
    last = _put_question_on_paper(browser, r"续页卷面样例：完成等式 $x^2=4$。", "detailed_answer")
    browser.evaluate("""(async()=>{
      PaperStore.meta.title = '卷面直出验收';
      PaperStore.cart = ITEMS;
      await renderPaperWorkspace();
      window.__paperPrintInvoked = false;
      window.print = () => { window.__paperPrintInvoked = true; };
      return true;
    })()""".replace("ITEMS", json.dumps([
        {"id": choice["id"], "score": 5, "solution_space": 0},
        {"id": written["id"], "score": 12, "solution_space_lines": 48},
        {"id": last["id"], "score": 12, "solution_space": 0},
    ])))
    print_button = 'button[onclick="printPaperLayout()"]'
    browser.command("scrollintoview", print_button)
    browser.settle()
    browser.command("click", print_button)
    browser.command("wait", "--fn", "window.__paperPrintInvoked === true")
    layout = browser.evaluate("""(() => {
      const pageInfo = page => ({
        ids: Array.from(page.querySelectorAll('.paper-q-item'), item => Number(item.dataset.qid)),
        choiceColumns: Array.from(page.querySelectorAll('.choices-grid'), grid => grid.dataset.choiceColumns),
        formulaCount: page.querySelectorAll('.katex').length,
        imageCount: page.querySelectorAll('img').length
      });
      return {
        editing: Array.from(document.querySelectorAll('#a4PaperPreviewSheet .paper-preview-page > .a4-paper-sheet'), pageInfo),
            printing: Array.from(document.querySelectorAll('#paperPrintOutput .a4-paper-sheet'), pageInfo),
            printedSpace: Array.from(document.querySelectorAll('#paperPrintOutput [data-solution-line-px]:not([data-solution-line-px="0"]), #paperPrintOutput .paper-solution-continuation'),
                zone => parseFloat(zone.style.height))
      };
    })()""")
    assert layout["printing"] == layout["editing"]
    assert len(layout["printing"]) >= 2
    row_px = browser.evaluate("window.__paperSolutionLines.px")
    assert sum(layout["printedSpace"]) == pytest.approx(48 * row_px, abs=.03)
    assert all(space / row_px == pytest.approx(round(space / row_px), abs=.001) for space in layout["printedSpace"])
    assert sum(page["formulaCount"] for page in layout["printing"]) >= 2
    assert sum(page["imageCount"] for page in layout["printing"]) == 1
    assert browser.evaluate("getComputedStyle(document.querySelector('#a4PaperPreviewSheet .choices-grid')).rowGap") == '0px'
    positions = browser.evaluate("""Array.from(
      document.querySelectorAll('#a4PaperPreviewSheet .paper-preview-page > .a4-paper-sheet'), page => {
        const paper = page.getBoundingClientRect();
        const scale = page.offsetWidth / paper.width * 0.75;
        return Array.from(page.querySelectorAll('img'), image => {
          const box = image.getBoundingClientRect();
          return [(box.left - paper.left) * scale, (box.top - paper.top) * scale,
            (box.right - paper.left) * scale, (box.bottom - paper.top) * scale];
        });
      }
    )""")
    printed = tmp_path / "卷面排版.pdf"
    _print_chromium_page_to_pdf(browser, printed)
    labels = {
        choice["id"]: "选择卷面样例",
        written["id"]: "解答卷面样例",
        last["id"]: "续页卷面样例",
    }
    with pymupdf.open(printed) as pdf:
        assert len(pdf) == len(layout["printing"])
        for page_number, (page, expected) in enumerate(zip(pdf, layout["printing"]), start=1):
            assert abs(page.rect.width - 595.28) < 1 and abs(page.rect.height - 841.89) < 1
            text = page.get_text()
            actual_ids = [qid for qid, label in labels.items() if label in text]
            assert actual_ids == expected["ids"]
            images = page.get_image_info()
            assert len(images) == expected["imageCount"]
            for image, bounds in zip(images, positions[page_number - 1]):
                assert image["bbox"] == pytest.approx(bounds, abs=2)
            assert f"第{page_number}页" in "".join(text.split())
            assert "改题文" not in text and "作答留白" not in text
            assert all(page.rect.contains(pymupdf.Rect(block[:4])) for block in page.get_text("blocks"))
    browser.evaluate("window.dispatchEvent(new Event('afterprint')); true")
    assert browser.evaluate("!document.getElementById('paperPrintOutput')")
    browser.command("set", "viewport", "1600", "1100")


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


def test_image_and_answer_rows_match_at_page_edge_and_manual_break_can_be_removed(pdf_browser, tmp_path):
    import pymupdf

    browser = pdf_browser
    browser.command("set", "viewport", "1600", "1100")
    figure = Image.new("RGB", (960, 640), "white")
    ImageDraw.Draw(figure).polygon([(120, 535), (120, 95), (845, 535)], outline="black", width=6)
    figure.save(browser.root / "static/uploads/boundary-triangle.png")
    first = _put_question_on_paper(browser, r"基础练习。已知 $a+b=7$，$ab=10$，求 $a^2+b^2$ 的值。", "detailed_answer")
    second = _put_question_on_paper(
        browser, r"直角三角形中，$\angle A=90^\circ$，$AB=3$，$AC=4$，求 $BC$ 的长。"
        "\n\n![](/static/uploads/boundary-triangle.png)",
        "detailed_answer", figure_align="bottom_right", figure_align_custom="true",
    )
    third = _put_question_on_paper(browser, r"后续练习。若 $f(x)=x^2-2x$，求函数 $f(x)$ 的最小值。", "detailed_answer")
    cart = [
        {"id": first["id"], "score": 5, "solution_space_lines": 23},
        {"id": second["id"], "score": 12, "solution_space_lines": 0},
        {"id": third["id"], "score": 8, "solution_space_lines": 0},
    ]
    browser.evaluate("""(async () => {
        PaperStore.meta.title = '几何与代数小练';
        PaperStore.meta.subtitle = '换页对照';
        PaperStore.cart = ITEMS;
        await renderPaperWorkspace();
        return true;
    })()""".replace("ITEMS", json.dumps(cart)))

    def check_pages(step, expected):
        browser.settle()
        assert browser.evaluate("""[...a4PaperPreviewSheet.querySelectorAll('.a4-paper-sheet')].map(page =>
            [...page.querySelectorAll('.paper-q-item')].map(item=>Number(item.dataset.qid)))""") == expected
        printed = tmp_path / f"{step}.pdf"
        compiled = _render_both_paper_pdfs(browser, printed)
        with pymupdf.open(printed) as web, pymupdf.open(stream=compiled, filetype="pdf") as tex:
            for doc in (web, tex):
                assert len(doc) == len(expected)
                for page, ids in zip(doc, expected):
                    text = "".join(page.get_text().split())
                    for q, stem in zip(cart, ("基础练习", "直角三角形", "后续练习")):
                        assert (stem in text) == (q["id"] in ids)
                    assert "插入分页" not in text and "手动分页" not in text
                    images = page.get_image_info()
                    assert len(images) == int(second["id"] in ids)
                    if images:
                        box = pymupdf.Rect(images[0]["bbox"])
                        assert box.y0 > page.search_for("直角三角形")[0].y1
                        assert box.y1 < page.rect.height - 71

    first_id, second_id, third_id = (entry["id"] for entry in cart)
    before = [[first_id, second_id], [third_id]]
    after = [[first_id], [second_id, third_id]]
    check_pages("fits", before)
    lines = f'[data-paper-solution-lines="{first_id}"]'
    button = f'[data-paper-break-after="{first_id}"]'
    browser.command("click", lines)
    browser.command("press", "Enter")
    browser.settle()
    assert browser.evaluate("PaperStore.cart[0].solution_space_lines") == 24
    check_pages("automatic", after)
    browser.command("click", button)
    check_pages("automatic-and-forced", after)
    browser.command("click", lines)
    browser.command("press", "Backspace")
    browser.settle()
    assert browser.evaluate("PaperStore.cart[0].solution_space_lines") == 23
    check_pages("forced", after)
    browser.command("click", button)
    check_pages("restored", before)

    # The first card's answer rows continue on page 2. A further line of
    # text would use the trailing clearance required by the problem box.
    browser.evaluate("""(() => {
        Object.assign(PaperStore.meta, {paper_type:'exam', show_notice:true, show_secret:true});
        PaperStore.cart[0].solution_space_lines = 48;
        renderPaperCanvas();
        return true;
    })()""")
    check_pages("continued-rows", [[first_id], [second_id], [third_id]])
    browser.command("scrollintoview", button)
    browser.command("click", button)
    check_pages("break-after-continued-rows", [[first_id], [], [second_id, third_id]])
    assert browser.evaluate("""a4PaperPreviewSheet.querySelectorAll('.a4-paper-sheet')[1]
        .querySelector('.paper-solution-continuation').offsetHeight > 0""")

    # After 17 rows on the first question, the second picture and its
    # seven-centimetre area still fit. No gap-only page before the break.
    browser.evaluate("""(() => {
        Object.assign(PaperStore.meta, {paper_type:'quiz', show_notice:false, show_secret:false});
        const [first, second] = PaperStore.cart;
        delete first.page_break_after;
        first.solution_space_lines = 17;
        delete second.solution_space_lines;
        second.solution_space = '7.0';
        second.page_break_after = true;
        renderPaperCanvas();
        return true;
    })()""")
    check_pages("embedded-figure-before-break", before)
    assert not browser.evaluate("!!a4PaperPreviewSheet.querySelector('.paper-solution-continuation')")


def test_real_pdf_missing_glyph_shows_diagnostics_and_preserves_source(pdf_browser):
    browser = pdf_browser
    content = "浏览器缺字回归：在△ABC中，∠ACB=90°，特殊字符🦄需要核对。"
    question = _put_question_on_paper(browser, content)
    text, evidence = _inspect_pdf_error(browser, "missing-glyph-preview.png", "PDF 导出缺字")
    _assert_core_error(text, question["id"], "特殊字符🦄需要核对")
    assert "不要直接删除" in text
    diagnostic = evidence["data"]["diagnostic"]
    assert evidence["status"] == 400
    assert diagnostic["ai_used"] is False
    assert diagnostic["kind"] == "missing_glyph"
    assert diagnostic["character"] == "🦄"
    stored = browser.evaluate(f"fetch('/api/questions/{question['id']}').then(r=>r.json())")
    assert stored["content"] == content
    assert not (browser.root / ".env").exists()


def test_real_bundle_missing_glyph_keeps_an_inspectable_error_panel(pdf_browser):
    browser = pdf_browser
    content = "浏览器归档缺字回归：在△ABC中，∠ACB=90°，归档缺字🦄请核对。"
    question = _put_question_on_paper(browser, content)
    browser.command("snapshot", "-i")
    selector = 'button[onclick="exportPaperBundle()"]'
    browser.command("scrollintoview", selector)
    browser.settle()
    browser.command("click", selector)
    browser.command("wait", "--fn", "!!document.querySelector('#paperCompileErrorPanel[role=alert]') && !!window.__lastExportEvidence")
    observed = browser.evaluate("({text:document.getElementById('paperCompileErrorPanel').innerText,evidence:__lastExportEvidence})")
    _assert_core_error(observed["text"], question["id"], "归档缺字🦄请核对")
    assert "不要直接删除" in observed["text"]
    assert observed["evidence"]["status"] == 400
    assert observed["evidence"]["data"]["diagnostic"]["ai_used"] is False
    assert "试卷正文" in observed["evidence"]["data"]["message"]
    browser.command("scrollintoview", "#paperCompileErrorPanel")
    browser.settle()
    browser.command("screenshot", str(EVIDENCE / "bundle-missing-glyph-panel.png"))
    assert browser.evaluate("(()=>{const r=document.getElementById('paperCompileErrorPanel').getBoundingClientRect();return r.width>0&&r.height>0&&getComputedStyle(document.getElementById('paperCompileErrorPanel')).display!=='none';})()")
    assert browser.evaluate(f"fetch('/api/questions/{question['id']}').then(r=>r.json()).then(q=>q.content)") == content


def test_real_undefined_command_without_api_still_displays_source_evidence(pdf_browser):
    browser = pdf_browser
    content = r"浏览器无API回归：求值 $\doesnotexist{x}$。"
    question = _put_question_on_paper(browser, content)
    text, evidence = _inspect_pdf_error(browser, "no-api-undefined-command-preview.png", "doesnotexist")
    _assert_core_error(text, question["id"], r"\doesnotexist{x}")
    assert "试卷拆解模型未配置" in text
    assert evidence["data"]["diagnostic"]["ai_used"] is False
    assert evidence["data"]["diagnostic"]["command"] == r"\doesnotexist"
    assert browser.evaluate(f"fetch('/api/questions/{question['id']}').then(r=>r.json()).then(q=>q.content)") == content


CHINESE_MATH = r'在$\angle AOB$的外部$和\angle BOD$的内部分别作射线$OE、OF$。'


def test_stix_pdf_keeps_chinese_math_on_narrow_screen(pdf_browser, tmp_path):
    import pymupdf

    browser = pdf_browser
    browser.command("set", "viewport", "375", "900")
    try:
        question = _put_question_on_paper(browser, CHINESE_MATH)
        compiled = _render_both_paper_pdfs(browser, tmp_path / "stix-printed.pdf")
        with pymupdf.open(stream=compiled, filetype="pdf") as pdf:
            spans = [span for page in pdf for block in page.get_text("dict")["blocks"]
                     for line in block.get("lines", []) for span in line["spans"]]
            assert all(any(c in s["text"] and "Fandol" in s["font"] for s in spans) for c in "和、")
            assert any("𝐴" in s["text"] and "STIXTwoMath" in s["font"] for s in spans)
        assert browser.evaluate(f"fetch('/api/questions/{question['id']}').then(r=>r.json()).then(q=>q.content)") == CHINESE_MATH
    finally:
        browser.command("set", "viewport", "1600", "1100")


@pytest.fixture
def legacy_math_template(tmp_path_factory):
    # The current CJKmath setting handles both characters. Exercise the real
    # diagnostic and retry path separately with a legacy class in a private
    # TeX search directory, keeping the default app and its PDF cache intact.
    directory = tmp_path_factory.mktemp("legacy-tex")
    original = ROOT / "templates/exam-zh/exam-zh.cls"
    (directory / "exam-zh.cls").write_bytes(original.read_bytes() + b"\n\\xeCJKsetup{CJKmath=false}\n")
    inputs = str(directory) + os.pathsep + os.environ.get("TEXINPUTS", "")
    with patch.dict(os.environ, {"TEXINPUTS": inputs}):
        yield from pdf_browser.__wrapped__(tmp_path_factory)


def test_chinese_math_boundary_example_on_narrow_screen_and_corrected_export(legacy_math_template):
    browser = legacy_math_template
    content = CHINESE_MATH
    browser.command('set', 'viewport', '375', '900')
    question = _put_question_on_paper(browser, content)
    try:
        text, evidence = _inspect_pdf_error(browser, "chinese-math-boundary-mobile.png", "修改示例")
        report = evidence["data"]["diagnostic"]
        assert report["character"] == "和"
        assert report["repair_example"]["before"] == r'$和\angle BOD$'
        assert report["repair_example"]["after"] == r'和$\angle BOD$'
        assert "数学字体" in text
        assert "三角形使用" not in text
        assert browser.evaluate(f"fetch('/api/questions/{question['id']}').then(r=>r.json()).then(q=>q.content)") == content
        # A separate synthetic question checks the example's actual compile
        # result, without rewriting the failing question or user data.
        fixed = content.replace(report['repair_example']['before'], report['repair_example']['after'])
        corrected = _put_question_on_paper(browser, fixed)
        status = browser.evaluate("""fetch('/api/paper/export/pdf', {method:'POST', headers:{'Content-Type':'application/json'},
          body:JSON.stringify({title:'修正样例',paper_type:'quiz',questions:[{id:QUESTION_ID,score:5}],show_secret:false,show_notice:false})
        }).then(r=>({status:r.status,type:r.headers.get('content-type')}))""".replace('QUESTION_ID', str(corrected['id'])))
        # The same user fragment also contains a Chinese enumeration comma
        # inside math. Fixing the first failure must not promise all are fixed.
        assert status['status'] == 400
        second = browser.evaluate("""fetch('/api/paper/export/pdf', {method:'POST', headers:{'Content-Type':'application/json'},
          body:JSON.stringify({title:'修正样例',paper_type:'quiz',questions:[{id:QUESTION_ID,score:5}],show_secret:false,show_notice:false})
        }).then(r=>r.json())""".replace('QUESTION_ID', str(corrected['id'])))['diagnostic']
        assert second['character'] == '、'
        assert second['repair_example']['before'] == '$OE、OF$'
        assert second['repair_example']['after'] == '$OE$、$OF$'
        fixed = fixed.replace(second['repair_example']['before'], second['repair_example']['after'])
        final_question = _put_question_on_paper(browser, fixed)
        status = browser.evaluate("""fetch('/api/paper/export/pdf', {method:'POST', headers:{'Content-Type':'application/json'},
          body:JSON.stringify({title:'修正样例',paper_type:'quiz',questions:[{id:QUESTION_ID,score:5}],show_secret:false,show_notice:false})
        }).then(r=>({status:r.status,type:r.headers.get('content-type')}))""".replace('QUESTION_ID', str(final_question['id'])))
        assert status['status'] == 200 and 'application/pdf' in status['type']
    finally:
        browser.command('set', 'viewport', '1600', '1100')
