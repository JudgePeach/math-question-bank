"""Default PDF math parentheses must render without rewriting Chinese prose."""
from copy import deepcopy
import os
import shutil
import subprocess

import pytest

from mathbank.paper_helper import build_latex_document


def sample():
    return [{"question": {"id": 1, "question_type": "detailed_answer",
        "content": r"正文（中文）。$（x+1）^2$；$\left（\dfrac{1}{x}\right）$；"
                   r"$x_{（1）}+\text{（条件）}$。",
        "answer_markdown": r"\[（a+b）=c\]"}, "score": 0}]


def source():
    return build_latex_document("括号验证", "", "quiz", sample(), include_answers=True,
                                show_secret=False, show_notice=False)


def test_parenthesis_math_codes_do_not_rewrite_question_or_prose():
    items = sample()
    original = deepcopy(items)
    tex = build_latex_document("括号验证", "", "quiz", items, include_answers=True,
                               show_secret=False, show_notice=False)
    assert items == original
    assert "正文（中文）" in tex
    assert r"$（x+1）^2$" in tex
    assert r"\left（\dfrac{1}{x}\right）" in tex
    assert r"\text{（条件）}" in tex
    assert r'\Umathcode"FF08=4 0 "0028' in tex
    assert r'\Udelcode"FF09=0 "0029' in tex


@pytest.mark.skipif(os.environ.get("MATHBANK_TEST_SYMBOL_NATIVE") != "1" or not shutil.which("xelatex"),
                    reason="Opt-in native XeLaTeX glyph check")
def test_real_pdf_has_all_math_and_text_parentheses(tmp_path):
    import pymupdf

    (tmp_path / "paper.tex").write_text(source(), encoding="utf-8")
    for _ in range(2):
        result = subprocess.run([shutil.which("xelatex"), "-no-shell-escape", "-halt-on-error",
            "-interaction=nonstopmode", "paper.tex"], cwd=tmp_path, capture_output=True,
            text=True, encoding="utf-8", errors="replace", timeout=120)
        log = result.stdout + result.stderr + (tmp_path / "paper.log").read_text(encoding="utf-8", errors="replace")
        assert result.returncode == 0, log[-7000:]
        assert "Missing character" not in log
    with pymupdf.open(tmp_path / "paper.pdf") as pdf:
        text = "".join(page.get_text() for page in pdf)
        assert "正文（中文）" in text and "（条件）" in text, text
        assert text.count("(") == 4 and text.count(")") == 4, text
        pdf[0].get_pixmap(matrix=pymupdf.Matrix(1.5, 1.5)).save(tmp_path / "parentheses.png")
