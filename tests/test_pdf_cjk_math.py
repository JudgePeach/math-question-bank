"""CJK punctuation in math uses a real CJK font, preserving authored text."""
from copy import deepcopy
import os

import pytest

from mathbank.paper_helper import build_latex_document, compile_tex_to_pdf


PUNCTUATION = "，。；：！？、"
CONTENT = (r"正文，。；：！？、（中文）。$x，y。z；a：b！c？d、e$；"
           r"$x_{，}+y^{；}+\frac{a，b}{c：d}$；"
           r"$\left（\frac{x}{y}\right）+\text{（中文，条件）}$；"
           r"$a,b;c:d!e?$；$点_{中文}$；结果\fillin后继续。")
ANSWER = r"\[a，b。c；d：e！f？g、h\]"


def sample():
    return [{"question": {"id": 1, "question_type": "fill_in_blank",
                         "content": CONTENT, "answer_markdown": ANSWER}, "score": 5}]


@pytest.mark.parametrize("paper_type", ["exam", "quiz", "exam_19"])
def test_export_assigns_cjk_math_font_without_rewriting_text(paper_type):
    items = sample()
    original = deepcopy(items)
    tex = build_latex_document("标点验证", "", paper_type, items, include_answers=True,
                               show_secret=False, show_notice=False)
    assert items == original
    assert "math-font = stix," in tex
    assert tex.index(r"\PassOptionsToPackage{CJKmath=true}{xeCJK}") < tex.index(r"\documentclass")
    assert r"$x，y。z；a：b！c？d、e$" in tex
    assert r"$x_{，}+y^{；}+\frac{a，b}{c：d}$" in tex
    assert r"\text{（中文，条件）}" in tex
    assert r"$a,b;c:d!e?$" in tex
    assert ANSWER in tex
    assert r'\Umathcode"FF08=4 0 "0028' in tex
    assert r'\Udelcode"FF09=0 "0029' in tex
    assert r"结果\fillin{}后继续" in tex
    assert r"\tracinglostchars=3" in tex


@pytest.mark.skipif(os.environ.get("MATHBANK_TEST_SYMBOL_NATIVE") != "1",
                    reason="Opt-in native XeLaTeX CJK math glyph validation")
@pytest.mark.parametrize("paper_type", ["exam", "quiz", "exam_19"])
def test_native_pdf_preserves_punctuation_glyphs_styles_and_math_fonts(tmp_path, paper_type):
    import pymupdf

    tex = build_latex_document("标点验证", "", paper_type, sample(), include_answers=True,
                               show_secret=False, show_notice=False)
    pdf, log = compile_tex_to_pdf(tex)
    assert pdf, log[-7000:]
    assert "Missing character" not in log
    (tmp_path / f"{paper_type}.pdf").write_bytes(pdf)
    with pymupdf.open(stream=pdf, filetype="pdf") as document:
        spans = [span for page in document for block in page.get_text("dict")["blocks"]
                 for line in block.get("lines", []) for span in line["spans"]]
        text = "".join(span["text"] for span in spans)
        for char in PUNCTUATION:
            # Prose, inline math and the displayed answer all keep each glyph.
            assert text.count(char) >= 3, (char, text)
            glyph_spans = [s for s in spans if char in s["text"]]
            assert all("Fandol" in s["font"] for s in glyph_spans), glyph_spans
        comma_spans = [s for s in spans if "，" in s["text"]]
        assert min(s["size"] for s in comma_spans) < max(s["size"] for s in comma_spans) * .85
        assert any("STIXTwoMath" in s["font"] and "𝑥" in s["text"] for s in spans), spans
        assert "正文，。；：！？、（中文）。" in text
        assert "（中文，条件）" in text
        assert "后继续" in text and "中文" in text
        assert "(" in text and ")" in text
        document[0].get_pixmap(matrix=pymupdf.Matrix(1.5, 1.5)).save(tmp_path / f"{paper_type}.png")
