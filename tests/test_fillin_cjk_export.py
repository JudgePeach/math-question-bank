"""XeTeX control-word boundaries for blanks followed directly by Han text."""
from copy import deepcopy
import os
import shutil
import subprocess

import pytest

from mathbank.fillin import normalize_fillin_cjk_boundaries
from mathbank.paper_helper import build_latex_document, clean_content_for_latex
from mathbank.tex_runtime import stage_exam_templates
from test_math_preview_regressions import run_preview_script


@pytest.mark.parametrize("source,expected", [
    (r"结果为\fillin后面继续汉字。", r"结果为\fillin{}后面继续汉字。"),
    (r"\fillin的值，\fillin时，\fillin所表示的数。", r"\fillin{}的值，\fillin{}时，\fillin{}所表示的数。"),
    (r"\fillin𠀀", r"\fillin{}𠀀"),
    (r"\fillin豈", r"\fillin{}豈"),
    (r"$x=\fillin后$", r"$x=\fillin{}后$"),
    (r"$\text{填写\fillin的值}$", r"$\text{填写\fillin{}的值}$"),
    (r"\begin{tabular}{cc}填写\fillin的值 & $x$\\\end{tabular}",
     r"\begin{tabular}{cc}填写\fillin{}的值 & $x$\\\end{tabular}"),
    (r"\\\fillin后", r"\\\fillin{}后"),
])
def test_cjk_boundary_is_invisible_and_idempotent(source, expected):
    assert normalize_fillin_cjk_boundaries(source) == expected
    assert normalize_fillin_cjk_boundaries(expected) == expected


@pytest.mark.parametrize("source", [
    r"\fillin 中文", r"\fillin{}中文", r"\fillin[width=2cm]中文",
    r"\fillin[width=2cm][$x^2$]中文", r"\fillin*中文", r"\fillin*[]中文",
    r"\fillin，中文", r"\fillin$y$", r"\fillin\text{中文}", r"\fillin2",
    r"\fillinCustom中文", r"\fillinsetup{type=math}", r"\fillincm", r"\filliné",
    r"\\fillin后", r"`\fillin后`", "```tex\n\\fillin后\n```", "~~~tex\n\\fillin后\n~~~",
    "\n    \\fillin后\n", r"\verb|\fillin后|", r"\Verb+\fillin后+",
    r"\lstinline{\fillin后}", r"\mintinline{tex}|\fillin后|", r"\detokenize{\fillin后}",
    r"\texttt{\fillin后}", r"\texttt{例{\fillin后}}", r"\url{https://example.test/\fillin后}",
    r"https://example.test/\fillin后", r"\path{images/\fillin后.png}",
    r"![示例](/static/uploads/\fillin后.png)", r"\includegraphics{\fillin后.png}",
    r"\begin{tikzpicture}\node {\fillin后};\end{tikzpicture}", r"\tikz{\node {\fillin后};}",
    r'<mathbank-math id="MBM_CJK_1">\fillin后</mathbank-math>',
    r'<img src="/static/uploads/\fillin后.png">', r"<code>\fillin后</code>",
    "% 示例 \\fillin后\n", r"<!-- \fillin后 -->",
])
def test_parameters_other_control_words_and_literals_remain_exact(source):
    assert normalize_fillin_cjk_boundaries(source) == source


def test_export_preserves_database_input_and_fixes_stems_answers_and_choices():
    items = [{"question": {"id": 1, "question_type": "fill_in_blank",
        "content": r"先填\fillin后继续；\fillin\underline{▲}\fillin的值。",
        "answer_markdown": r"填\fillin时的值。"}, "score": 5}]
    original = deepcopy(items)
    tex = build_latex_document("填空边界", "", "quiz", items, include_answers=True,
                               show_secret=False, show_notice=False)
    assert items == original
    assert r"先填\fillin{}后继续" in tex
    assert r"\fillin{}的值" in tex
    assert r"填\fillin{}时的值" in tex
    assert r"\item 填\fillin{}后继续" in clean_content_for_latex(
        r"\begin{choices}\item 填\fillin后继续\item $2$\end{choices}", "single_choice")
    mixed = r"`\fillin后`；填\fillin时继续。"
    result = clean_content_for_latex(mixed)
    assert r"`\fillin后`" in result and r"填\fillin{}时继续" in result


def test_browser_already_preserves_adjacent_cjk_text_and_blank():
    run_preview_script(r'''
const html=preprocessFormulaForKaTeX(String.raw`填\fillin后继续，另填\fillin时记录。`);
assert.deepEqual(parsedFormulas(html), [String.raw`\underline{\hspace{1.5cm}}`, String.raw`\underline{\hspace{1.5cm}}`]);
assert(html.includes('后继续') && html.includes('时记录'));
''')


@pytest.mark.skipif(os.environ.get("MATHBANK_TEST_FILLIN_NATIVE") != "1" or not shutil.which("xelatex"),
                    reason="Opt-in real XeLaTeX blank and CJK validation")
@pytest.mark.parametrize("include_answers", [False, True])
def test_native_export_keeps_cjk_suffixes_and_draws_blanks(tmp_path, include_answers):
    import pymupdf

    items = [{"question": {"id": 1, "question_type": "fill_in_blank",
        "content": r"甲项\fillin后继续；乙项\fillin的值；丙项\fillin[width=2cm][]时记录。",
        "answer_markdown": r"解析\fillin所表示的数。"}, "score": 5}]
    tex = build_latex_document("填空边界原生验证", "", "quiz", items, include_answers=include_answers,
                               show_secret=False, show_notice=False)
    stage_exam_templates(tmp_path)
    (tmp_path / "paper.tex").write_text(tex, encoding="utf-8")
    for _ in range(2):
        result = subprocess.run([shutil.which("xelatex"), "-no-shell-escape", "-halt-on-error",
            "-interaction=nonstopmode", "paper.tex"], cwd=tmp_path, capture_output=True,
            text=True, encoding="utf-8", errors="replace", timeout=90)
        log = result.stdout + result.stderr + (tmp_path / "paper.log").read_text(encoding="utf-8", errors="replace")
        assert result.returncode == 0, log[-7000:]
        assert "Undefined control sequence" not in log and "Missing character" not in log
    with pymupdf.open(tmp_path / "paper.pdf") as document:
        text = "".join(page.get_text() for page in document)
        assert all(suffix in text for suffix in ("后继续", "的值", "时记录")), text
        assert "width=2cm" not in text
        if include_answers:
            assert "所表示的数" in text
        segments = [segment for page in document for drawing in page.get_drawings() for segment in drawing["items"]
                    if segment[0] == 'l' and abs(segment[1].y - segment[2].y) < 0.1]
        for label, suffix in (("甲项", "后继续"), ("乙项", "的值"), ("丙项", "时记录")):
            row = document[0].search_for(label)[0]
            following = document[0].search_for(suffix)[0]
            length = sum(abs(segment[1].x - segment[2].x) for segment in segments
                if row.y0 <= segment[1].y <= row.y1 + 5
                and row.x1 <= min(segment[1].x, segment[2].x)
                and max(segment[1].x, segment[2].x) <= following.x0 + 1)
            assert length > 25, (label, length)
        document[0].get_pixmap(matrix=pymupdf.Matrix(1.5, 1.5)).save(tmp_path / "fillin-cjk.png")
