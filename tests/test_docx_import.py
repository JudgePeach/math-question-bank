# tests/test_docx_import.py
# -*- coding: utf-8 -*-

import io
import struct
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path
import pytest
from PIL import Image
from fastapi.testclient import TestClient
from main import app, LOCAL_TOKEN, post_process_pdf_parsed_questions
from mathbank.omml_helper import (
    omml_element_to_latex,
    omml_to_latex,
    normalize_known_word_math_private_characters,
    normalize_word_formula_latex,
    normalize_word_linear_latex_boundaries,
)
from mathbank.docx_helper import extract_docx_markdown

from mathbank.mtef_helper import decode_mtef_formula, mtef_to_latex

client = TestClient(app)


@pytest.fixture(autouse=True)
def forbid_live_docx_model_requests(monkeypatch):
    def reject_request(*_args, **_kwargs):
        raise AssertionError("DOCX tests must not contact a live AI provider.")

    monkeypatch.setattr("requests.sessions.Session.request", reject_request)


def _mtef_header() -> bytes:
    return b"\x05\x01\x00\x07\x00DSMT7\x00\x00"


def _mtef_char(value: str, *, typeface: int = 3, mtcode: int | None = None) -> bytes:
    code = ord(value) if mtcode is None else mtcode
    return b"\x02\x00" + bytes([typeface + 128]) + struct.pack("<H", code)


def _mtef_line(*records: bytes, null: bool = False) -> bytes:
    if null:
        return b"\x01\x01"
    return b"\x01\x00" + b"".join(records) + b"\x00"


def _mtef_template(selector: int, variation: int, *children: bytes) -> bytes:
    assert 0 <= variation < 128
    return b"\x03\x00" + bytes([selector, variation, 0]) + b"".join(children) + b"\x00"


def _mtef_stream(*records: bytes) -> bytes:
    return _mtef_header() + b"".join(records) + b"\x00"


def test_mtef_decoder_fails_closed_instead_of_guessing():
    """未知 MTEF 二进制不得猜成 i、z 或特定题目公式。"""
    unknown = b"\x05\x01\x00\x07" + bytes(32)
    assert mtef_to_latex(unknown) == ""
    result = decode_mtef_formula(unknown)
    assert result.success is False
    assert result.warning


def test_mtef_decoder_accepts_explicit_latex_annotation():
    payload = b"\x05\x01\x00\x07 MathType LaTeX: \\dfrac{x+1}{2}\x00"
    result = decode_mtef_formula(payload)
    assert result.success is True
    assert result.confidence == "high"
    assert result.latex == "\\dfrac{x+1}{2}"


def test_mtef_decoder_restores_established_compatibility_rules():
    payload = _mtef_header() + b"WinAllCodePages cos x + 3 sin x\x00"
    result = decode_mtef_formula(payload)
    assert result.success is True
    assert result.confidence == "compatibility"
    assert result.latex == "\\cos x + 3\\sin x"


def test_mtef_structural_fraction_and_radical_are_not_guessed_from_32():
    radical = _mtef_template(
        10,
        0,
        _mtef_line(_mtef_char("3", typeface=8)),
        _mtef_line(null=True),
    )
    fraction = _mtef_template(
        11,
        0,
        _mtef_line(radical),
        _mtef_line(_mtef_char("2", typeface=8)),
    )
    result = decode_mtef_formula(_mtef_stream(_mtef_line(fraction)))
    assert result.success is True
    assert result.confidence == "structural"
    assert result.latex == r"\dfrac{\sqrt{3}}{2}"


def test_mtef_structural_plain_32_stays_plain_32():
    payload = _mtef_stream(
        _mtef_line(_mtef_char("3", typeface=8), _mtef_char("2", typeface=8))
    )
    result = decode_mtef_formula(payload)
    assert result.success is True
    assert result.confidence == "structural"
    assert result.latex == "32"


@pytest.mark.parametrize("selector,variation,mark,expected", [
    (31, 1, "", r"\overleftarrow{x}"), (31, 2, "", r"\vec{x}"),
    (31, 3, "", r"\overleftrightarrow{x}"),
    (31, 5, "", r"\underleftarrow{x}"), (31, 6, "", r"\underrightarrow{x}"),
    (31, 7, "", r"\underleftrightarrow{x}"),
    (14, 0x14, "←", r"\xleftarrow{x}"), (14, 0x24, "→", r"\xrightarrow{x}"),
    (14, 0x18, "←", r"\xleftarrow[{x}]{}"), (14, 0x28, "→", r"\xrightarrow[{x}]{}"),
    (0, 3, "", r"\left\langle x\right\rangle"), (6, 3, "", r"\left\lfloor x\right\rfloor"),
    (1, 2, "]", r"\left.x\right]"),
])
def test_mtef_template_marks_keep_direction_label_and_delimiter_boundaries(selector, variation, mark, expected):
    children = [_mtef_line(_mtef_char('x'))]
    if mark:
        children.append(_mtef_char(mark, typeface=6))
    result = decode_mtef_formula(_mtef_stream(_mtef_line(_mtef_template(selector, variation, *children))))
    assert result.success and result.confidence == 'structural'
    assert result.latex == expected


@pytest.mark.parametrize("selector,variation,mark", [
    (31, 9, ""), (31, 4, ""), (31, 0x12, ""),
    (14, 0x14, "→"), (14, 0x14, ""), (14, 0x24, "↔"), (14, 0x1C, "←"),
    (14, 0x25, "→"), (14, 0x26, "→"), (25, 1, ""), (25, 0, ""),
    (10, 1, ""), (10, 2, ""),
])
def test_mtef_template_ambiguity_never_defaults_to_a_different_formula(selector, variation, mark):
    children = [_mtef_line(_mtef_char('x'))]
    if mark:
        children.append(_mtef_char(mark, typeface=6))
    result = decode_mtef_formula(_mtef_stream(_mtef_line(_mtef_template(selector, variation, *children))))
    assert not result.success and not result.latex and result.warning


@pytest.mark.parametrize("variation,mark,expected", [
    (0, "⏟", r"\underbrace{x}_{n}"), (1, "⏞", r"\overbrace{x}^{n}"),
    (0, "⏞", ""), (1, "⏟", ""), (1, "→", ""), (2, "⏟", ""),
])
def test_mtef_horizontal_brace_checks_the_source_glyph(variation, mark, expected):
    template = _mtef_template(24, variation, _mtef_line(_mtef_char("x")),
                              _mtef_line(_mtef_char("n")), _mtef_char(mark, typeface=6))
    result = decode_mtef_formula(_mtef_stream(_mtef_line(template)))
    assert result.success == bool(expected)
    assert result.latex == expected


def test_mtef_character_encoding_distinguishes_latin_p_from_pi():
    latin = decode_mtef_formula(_mtef_stream(_mtef_line(_mtef_char("p"))))
    greek = decode_mtef_formula(
        _mtef_stream(_mtef_line(_mtef_char("p", typeface=4, mtcode=0x03C0)))
    )
    assert latin.latex == "p"
    assert greek.latex == r"\pi"


def test_mtef_sequence_generically_separates_control_words_from_variables():
    cases = (
        (0x2229, "B", r"\cap B"),
        (0x2225, "n", r"\parallel n"),
        (0x2200, "z", r"\forall z"),
        (0x2203, "w", r"\exists w"),
    )
    for operator_code, variable, expected in cases:
        result = decode_mtef_formula(_mtef_stream(_mtef_line(
            _mtef_char("x", mtcode=operator_code),
            _mtef_char(variable),
        )))
        assert result.success is True
        assert result.latex == expected


def test_mtef_structural_superscript_uses_template_slots():
    superscript = _mtef_template(
        28,
        0,
        _mtef_line(null=True),
        _mtef_line(_mtef_char("2", typeface=8)),
    )
    result = decode_mtef_formula(
        _mtef_stream(_mtef_line(_mtef_char("x"), superscript))
    )
    assert result.latex == "x^{2}"


def test_mtef_equation_native_header_is_unwrapped_before_parsing():
    payload = _mtef_stream(_mtef_line(_mtef_char("x")))
    wrapper = struct.pack("<HIHI4I", 28, 0x00020000, 0, len(payload), 0, 0, 0, 0)
    result = decode_mtef_formula(wrapper + payload)
    assert result.success is True
    assert result.confidence == "structural"
    assert result.latex == "x"


def test_mtef_structural_parser_skips_realistic_definition_records():
    definitions = (
        b"\x13WinAllBasicCodePages\x00"
        b"\x11\x05Times New Roman\x00"
        b"\x08\x01\x00"
        b"\x0a"
    )
    payload = _mtef_header() + definitions + _mtef_line(_mtef_char("x")) + b"\x00"
    result = decode_mtef_formula(payload)
    assert result.success is True
    assert result.confidence == "structural"
    assert result.latex == "x"


def test_mtef_structural_matrix_fence_and_big_operator():
    matrix = (
        b"\x05\x00\x00\x01\x00\x02\x02\x00\x00"
        + _mtef_line(_mtef_char("1", typeface=8))
        + _mtef_line(_mtef_char("2", typeface=8))
        + _mtef_line(_mtef_char("3", typeface=8))
        + _mtef_line(_mtef_char("4", typeface=8))
        + b"\x00"
    )
    fenced_matrix = _mtef_template(1, 3, _mtef_line(matrix))
    lower = _mtef_line(
        _mtef_char("i"),
        _mtef_char("="),
        _mtef_char("1", typeface=8),
    )
    summation = _mtef_template(
        16,
        3,
        _mtef_line(fenced_matrix),
        _mtef_line(_mtef_char("n")),
        lower,
        _mtef_char("S", typeface=6, mtcode=0x2211),
    )
    result = decode_mtef_formula(_mtef_stream(_mtef_line(summation)))
    assert result.success is True
    assert result.confidence == "structural"
    assert result.latex == (
        r"\sum_{i=1}^{n}{\left(\begin{matrix}1 & 2 \\ 3 & 4\end{matrix}\right)}"
    )


def test_omml_to_latex_conversions():
    """测试 OMML 常见数学结构转换至 LaTeX 语法"""
    # 1. 分数
    frac_xml = """<m:oMath xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math"><m:f><m:num><m:r><m:t>a+b</m:t></m:r></m:num><m:den><m:r><m:t>c+d</m:t></m:r></m:den></m:f></m:oMath>"""
    assert "\\dfrac{a+b}{c+d}" in omml_to_latex(frac_xml)

    # 2. 根号
    rad_xml = """<m:oMath xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math"><m:rad><m:deg/><m:e><m:r><m:t>x^2+1</m:t></m:r></m:e></m:rad></m:oMath>"""
    assert "\\sqrt{x^2+1}" in omml_to_latex(rad_xml)

    # 3. 矢量箭头
    acc_xml = """<m:oMath xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math"><m:acc><m:accPr><m:chr m:val="→"/></m:accPr><m:e><m:r><m:t>AB</m:t></m:r></m:e></m:acc></m:oMath>"""
    assert "\\vec{AB}" in omml_to_latex(acc_xml)

    # 4. 方程数组：只有源 XML 的外层 m:d 才能添加花括号。
    cases_xml = """<m:oMath xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math"><m:eqArr><m:e><m:r><m:t>x+y=3</m:t></m:r></m:e><m:e><m:r><m:t>x-y=1</m:t></m:r></m:e></m:eqArr></m:oMath>"""
    assert "\\begin{aligned}" in omml_to_latex(cases_xml)
    assert "x+y=3 \\\\ x-y=1" in omml_to_latex(cases_xml)

    # 5. 上划线与下极限不得压平成普通文字。Word 的上划线写明 m:pos="top"；
    # 省略 m:pos 是 Word 的下划线（Office 默认 bot）。
    bar_xml = """<m:oMath xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math"><m:bar><m:barPr><m:pos m:val="top"/></m:barPr><m:e><m:r><m:t>x</m:t></m:r></m:e></m:bar></m:oMath>"""
    assert omml_to_latex(bar_xml) == "\\overline{x}"
    for bar_pr in ("", "<m:barPr/>", "<m:barPr><m:pos/></m:barPr>",
                   '<m:barPr><m:pos m:val="bot"/></m:barPr>'):
        underbar_xml = f"""<m:oMath xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math"><m:bar>{bar_pr}<m:e><m:r><m:t>x</m:t></m:r></m:e></m:bar></m:oMath>"""
        assert omml_to_latex(underbar_xml) == "\\underline{x}"
    limit_xml = """<m:oMath xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math"><m:limLow><m:e><m:r><m:t>lim</m:t></m:r></m:e><m:lim><m:r><m:t>x→0</m:t></m:r></m:lim></m:limLow></m:oMath>"""
    assert omml_to_latex(limit_xml) == "\\lim_{x\\to 0}"


def test_omml_normalizes_verified_word_private_use_vertical_bar():
    private_bar_xml = """
    <m:oMath xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math">
      <m:r><m:t>B=\\left\\{x\\left&#xEC07;</m:t></m:r>
      <m:f>
        <m:num><m:r><m:t>x-3</m:t></m:r></m:num>
        <m:den><m:r><m:t>x</m:t></m:r></m:den>
      </m:f>
      <m:r><m:t>&lt;0\\right.\\right\\}，则 A\\capB=</m:t></m:r>
    </m:oMath>
    """
    assert omml_to_latex(private_bar_xml) == (
        r"B=\left\{x\left|\dfrac{x-3}{x}\lt 0\right.\right\}，则 A\cap B="
    )
    assert normalize_known_word_math_private_characters("\uec07x\uec08") == "|x|"


def test_omml_repairs_greedy_linear_control_words_without_touching_real_commands():
    diagnostics = {}
    normalized = normalize_word_linear_latex_boundaries(
        r"A\capB,\cupC,\sinx,\paralleln,\forallz,\existsw,\caption,\infty,\sinh",
        diagnostics,
    )
    assert normalized == (
        r"A\cap B,\cup C,\sin x,\parallel n,\forall z,\exists w,"
        r"\caption,\infty,\sinh"
    )
    assert diagnostics["control_word_boundaries_repaired"] == 6


def test_shared_word_formula_normalizer_covers_mathtype_output_too():
    diagnostics = {}
    normalized = normalize_word_formula_latex(
        "B=\\left\\{x\\left\uec07A\\capB=", diagnostics
    )
    assert normalized == r"B=\left\{x\left|A\cap B="
    assert diagnostics["private_use_symbols_converted"] == 1
    assert diagnostics["control_word_boundaries_repaired"] == 1


def test_shared_word_formula_normalizer_restores_mathtype_absolute_value_pair():
    diagnostics = {}
    normalized = normalize_word_formula_latex(
        "\\left\uec07z-z_{2025}\\right\uec08=1", diagnostics
    )
    assert normalized == r"\left|z-z_{2025}\right|=1"
    assert diagnostics["private_use_symbols_converted"] == 2
    assert "unsupported_math_tokens" not in diagnostics


def test_omml_unknown_private_use_character_is_visible_and_requires_review():
    unknown_xml = """
    <m:oMath xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math">
      <m:r><m:t>x&#xEC09;y</m:t></m:r>
    </m:oMath>
    """
    diagnostics = {}
    latex = omml_element_to_latex(ET.fromstring(unknown_xml), diagnostics)
    assert latex == r"xy"
    assert diagnostics["unsupported_omml_tags"] == ["privateUse:U+EC09"]


def test_unknown_character_marker_preserves_real_source_question_marks():
    diagnostics = {}
    original = "x?+2" + chr(0xEF0A) + "y"
    assert normalize_word_formula_latex(original, diagnostics) == r"x?+2y"
    assert diagnostics["unsupported_math_tokens"] == ["privateUse:U+EF0A"]
    assert normalize_word_formula_latex(r"\text{?}") == r"\text{?}"


def _create_mock_docx(paragraphs, tables=None) -> bytes:
    """在内存中生成一个用于测试的标准 .docx 字节流"""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        # 1. [Content_Types].xml
        ct = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
  <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
  <Default Extension="xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>
</Types>"""
        z.writestr("[Content_Types].xml", ct)

        # 2. word/document.xml
        p_xmls = []
        for p in paragraphs:
            p_xmls.append(f"""<w:p><w:r><w:t>{p}</w:t></w:r></w:p>""")

        tbl_xmls = []
        if tables:
            for tbl in tables:
                rows_xml = []
                for row in tbl:
                    cells_xml = "".join([f"<w:tc><w:p><w:r><w:t>{c}</w:t></w:r></w:p></w:tc>" for c in row])
                    rows_xml.append(f"<w:tr>{cells_xml}</w:tr>")
                tbl_xmls.append(f"<w:tbl>{''.join(rows_xml)}</w:tbl>")

        doc_xml = f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"
            xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math">
  <w:body>
    {"".join(p_xmls)}
    {"".join(tbl_xmls)}
  </w:body>
</w:document>"""
        z.writestr("word/document.xml", doc_xml)
        z.writestr("word/_rels/document.xml.rels", """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"/>""")

    return buf.getvalue()


def _create_docx_package(body_xml: str, rels_xml: str = "", assets=None) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", """<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="xml" ContentType="application/xml"/></Types>""")
        z.writestr("word/document.xml", f"""<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" xmlns:v="urn:schemas-microsoft-com:vml" xmlns:o="urn:schemas-microsoft-com:office:office"><w:body>{body_xml}</w:body></w:document>""")
        z.writestr("word/_rels/document.xml.rels", f"""<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">{rels_xml}</Relationships>""")
        for name, content in (assets or {}).items():
            z.writestr(name, content)
    return buf.getvalue()


def _tiny_png() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (2, 2), "white").save(buf, format="PNG")
    return buf.getvalue()


def test_docx_extract_markdown_with_tables():
    """测试 docx 提取段落与表格转换为 Markdown 和 LaTeX tabular"""
    docx_bytes = _create_mock_docx(
        paragraphs=["高中数学模拟试卷", "1. 已知集合 $A = {1, 2}$，求子集个数。"],
        tables=[
            [["类别", "数量"], ["甲", "10"], ["乙", "20"]]
        ]
    )

    res = extract_docx_markdown(docx_bytes)
    assert res["success"] is True
    assert "高中数学模拟试卷" in res["markdown"]
    assert "\\begin{tabular}" in res["markdown"]
    assert "类别 & 数量 \\\\" in res["markdown"]


def test_docx_recursively_keeps_hyperlinks_revisions_and_symbols():
    body = """
    <w:sdt><w:sdtContent><w:p>
        <w:r><w:t>普通文字</w:t></w:r>
        <w:hyperlink><w:r><w:t>链接文字</w:t></w:r></w:hyperlink>
        <w:ins><w:r><w:t>修订新增</w:t></w:r></w:ins>
        <w:del><w:r><w:delText>已删除</w:delText></w:r></w:del>
        <w:r><w:sym w:font="Symbol" w:char="F0B1"/></w:r>
    </w:p></w:sdtContent></w:sdt>
    """
    result = extract_docx_markdown(_create_docx_package(body))
    assert result["success"] is True
    assert "普通文字链接文字修订新增" in result["markdown"]
    assert "已删除" not in result["markdown"]
    assert "$\\pm$" in result["markdown"]
    assert result["diagnostics"]["symbols_converted"] == 1


def test_docx_reports_verified_private_math_character_conversion():
    body = """
    <w:p><m:oMath>
      <m:r><m:t>B=\\left\\{x\\left&#xEC07;</m:t></m:r>
      <m:f>
        <m:num><m:r><m:t>x-3</m:t></m:r></m:num>
        <m:den><m:r><m:t>x</m:t></m:r></m:den>
      </m:f>
      <m:r><m:t>&lt;0\\right.\\right\\}，则 A\\capB=</m:t></m:r>
    </m:oMath></w:p>
    """
    result = extract_docx_markdown(_create_docx_package(body))
    assert (
        r"$B=\left\{x\left|\dfrac{x-3}{x}\lt 0\right.\right\}，则 A\cap B=$"
        in result["markdown"]
    )
    assert result["diagnostics"]["omml_private_chars_converted"] == 1
    assert result["diagnostics"]["omml_control_words_repaired"] == 1
    assert result["diagnostics"]["review_required"] == 0


def test_docx_unknown_private_math_character_is_never_silently_preserved():
    body = """
    <w:p><m:oMath><m:r><m:t>x&#xEC09;y</m:t></m:r></m:oMath></w:p>
    """
    result = extract_docx_markdown(_create_docx_package(body))
    assert r"$xy$" in result["markdown"]
    assert "privateUse:U+EC09" in result["diagnostics"]["unsupported_omml_tags"]
    assert result["diagnostics"]["review_required"] == 1


def test_docx_restores_automatic_question_and_choice_numbering():
    body = """
    <w:p><w:pPr><w:numPr><w:ilvl w:val="0"/><w:numId w:val="11"/></w:numPr></w:pPr><w:r><w:t>第一道题</w:t></w:r></w:p>
    <w:p><w:pPr><w:numPr><w:ilvl w:val="0"/><w:numId w:val="11"/></w:numPr></w:pPr><w:r><w:t>第二道题</w:t></w:r></w:p>
    <w:p><w:pPr><w:numPr><w:ilvl w:val="0"/><w:numId w:val="12"/></w:numPr></w:pPr><w:r><w:t>选项甲</w:t></w:r></w:p>
    <w:p><w:pPr><w:numPr><w:ilvl w:val="0"/><w:numId w:val="12"/></w:numPr></w:pPr><w:r><w:t>选项乙</w:t></w:r></w:p>
    """
    numbering = """
    <w:numbering xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
      <w:abstractNum w:abstractNumId="1"><w:lvl w:ilvl="0"><w:start w:val="1"/><w:numFmt w:val="decimal"/><w:lvlText w:val="%1."/></w:lvl></w:abstractNum>
      <w:abstractNum w:abstractNumId="2"><w:lvl w:ilvl="0"><w:start w:val="1"/><w:numFmt w:val="upperLetter"/><w:lvlText w:val="%1."/></w:lvl></w:abstractNum>
      <w:num w:numId="11"><w:abstractNumId w:val="1"/></w:num>
      <w:num w:numId="12"><w:abstractNumId w:val="2"/></w:num>
    </w:numbering>
    """
    result = extract_docx_markdown(_create_docx_package(
        body, assets={"word/numbering.xml": numbering.encode("utf-8")}
    ))
    assert "1. 第一道题" in result["markdown"]
    assert "2. 第二道题" in result["markdown"]
    assert "A. 选项甲" in result["markdown"]
    assert "B. 选项乙" in result["markdown"]
    assert result["diagnostics"]["numbering_converted"] == 4
    assert result["diagnostics"]["review_required"] == 0


def test_docx_preserves_run_scripts_underlined_blank_and_emphasis():
    body = """
    <w:p>
      <w:r><w:t>x</w:t></w:r>
      <w:r><w:rPr><w:vertAlign w:val="superscript"/></w:rPr><w:t>2</w:t></w:r>
      <w:r><w:t>+a</w:t></w:r>
      <w:r><w:rPr><w:vertAlign w:val="subscript"/></w:rPr><w:t>1</w:t></w:r>
      <w:r><w:t>，答案：</w:t></w:r>
      <w:r><w:rPr><w:u w:val="single"/></w:rPr><w:t xml:space="preserve">      </w:t></w:r>
    </w:p>
    <w:p>
      <w:r><w:rPr><w:b/></w:rPr><w:t>重点</w:t></w:r>
      <w:r><w:rPr><w:i/></w:rPr><w:t>条件</w:t></w:r>
      <w:r><w:rPr><w:u w:val="single"/></w:rPr><w:t>AB</w:t></w:r>
    </w:p>
    """
    result = extract_docx_markdown(_create_docx_package(body))
    assert "x$^{2}$+a$_{1}$，答案：\\fillin" in result["markdown"]
    assert r"\textbf{重点}" in result["markdown"]
    assert r"\textit{条件}" in result["markdown"]
    assert r"\underline{AB}" in result["markdown"]
    assert result["diagnostics"]["superscripts_converted"] == 1
    assert result["diagnostics"]["subscripts_converted"] == 1
    assert result["diagnostics"]["underlines_converted"] == 2


def test_docx_keeps_text_inside_word_text_box():
    body = """
    <w:p><w:r><w:pict><w:txbxContent>
      <w:p><w:r><w:t>文本框中的题目条件</w:t></w:r></w:p>
    </w:txbxContent></w:pict></w:r></w:p>
    """
    result = extract_docx_markdown(_create_docx_package(body))
    assert "文本框中的题目条件" in result["markdown"]


def _alternate_content(choice: str, fallback: str) -> str:
    return (
        '<mc:AlternateContent xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006" '
        'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
        f'<mc:Choice Requires="a">{choice}</mc:Choice>'
        f'<mc:Fallback>{fallback}</mc:Fallback></mc:AlternateContent>'
    )


@pytest.mark.parametrize("location", ["inline", "body", "table", "drawing"])
def test_docx_alternate_image_representations_are_extracted_once(tmp_path, location):
    modern = '<w:r><w:drawing><a:blip r:embed="modern"/></w:drawing></w:r>'
    legacy = '<w:r><w:pict><v:shape><v:imagedata r:id="legacy"/></v:shape></w:pict></w:r>'
    if location == "body":
        body = _alternate_content(f"<w:p>{modern}</w:p>", f"<w:p>{legacy}</w:p>")
    elif location == "drawing":
        body = '<w:p><w:r><w:drawing>' + _alternate_content(
            '<a:blip r:embed="modern"/>', '<v:imagedata r:id="legacy"/>'
        ) + '</w:drawing></w:r></w:p>'
    else:
        body = '<w:p><w:r><w:t>如图</w:t></w:r>' + _alternate_content(modern, legacy) + '</w:p>'
        if location == "table":
            body = f"<w:tbl><w:tr><w:tc>{body}</w:tc></w:tr></w:tbl>"
    result = extract_docx_markdown(_create_docx_package(
        body,
        '<Relationship Id="modern" Target="media/modern.png"/>'
        '<Relationship Id="legacy" Target="media/legacy.png"/>',
        {"word/media/modern.png": _tiny_png(),
         "word/media/legacy.png": b"unreadable fallback" if location == "drawing" else _tiny_png()},
    ), output_dir=tmp_path)
    assert result["success"] is True
    assert result["markdown"].count("![](") == 1
    assert result["image_count"] == len(result["image_paths"]) == 1
    assert len(list(tmp_path.iterdir())) == 1
    assert result["diagnostics"]["review_required"] == 0


@pytest.mark.parametrize("formula, expected_reviews", [("x+1", 0), ("x&#xEC09;y", 1)])
def test_docx_native_formula_does_not_parse_its_legacy_ole_fallback(tmp_path, formula, expected_reviews):
    body = '<w:p>' + _alternate_content(
        f'<m:oMath><m:r><m:t>{formula}</m:t></m:r></m:oMath>',
        '<w:r><w:object><v:shape><v:imagedata r:id="preview"/></v:shape>'
        '<o:OLEObject ProgID="Equation.3" r:id="equation"/></w:object></w:r>',
    ) + '</w:p>'
    result = extract_docx_markdown(_create_docx_package(
        body,
        '<Relationship Id="preview" Target="media/preview.png"/>'
        '<Relationship Id="equation" Target="embeddings/formula.bin"/>',
        {"word/media/preview.png": _tiny_png(), "word/embeddings/formula.bin": b"unsupported"},
    ), output_dir=tmp_path)
    assert result["success"] is True
    assert result["diagnostics"]["omml_converted"] == 1
    assert result["diagnostics"]["review_required"] == expected_reviews
    assert result["diagnostics"]["mtef_fallback_images"] == 0
    assert "MathType" not in result["markdown"]
    assert result["image_paths"] == []
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("valid_fallback", [True, False])
def test_docx_unsupported_drawing_uses_only_its_raster_fallback(tmp_path, valid_fallback):
    body = '<w:p>' + _alternate_content(
        '<w:r><w:drawing><a:blip r:embed="vector"/></w:drawing></w:r>',
        '<w:r><w:pict><v:shape><v:imagedata r:id="preview"/></v:shape></w:pict></w:r>',
    ) + '</w:p>'
    result = extract_docx_markdown(_create_docx_package(
        body,
        '<Relationship Id="vector" Target="media/vector.svg"/>'
        '<Relationship Id="preview" Target="media/preview.png"/>',
        {"word/media/vector.svg": b'<svg xmlns="http://www.w3.org/2000/svg"/>',
         "word/media/preview.png": _tiny_png() if valid_fallback else b"bad image"},
    ), output_dir=tmp_path)
    assert result["success"] is True
    assert result["image_count"] == (1 if valid_fallback else 0)
    assert result["diagnostics"]["review_required"] == (0 if valid_fallback else 1)
    assert result["diagnostics"]["images_unavailable"] == (0 if valid_fallback else 1)
    assert all("vector.svg" not in warning for warning in result["diagnostics"]["warnings"])


def test_docx_alternate_text_box_keeps_its_text_once():
    text_box = ('<w:r><w:pict><w:txbxContent><w:p><w:r>'
                '<w:t>文本框中的条件</w:t></w:r></w:p></w:txbxContent></w:pict></w:r>')
    result = extract_docx_markdown(_create_docx_package(
        '<w:p>' + _alternate_content(text_box, text_box) + '</w:p>'
    ))
    assert result["markdown"] == "文本框中的条件"
    assert result["diagnostics"]["review_required"] == 0


def test_mathtype_failure_keeps_preview_image_and_review_marker(tmp_path):
    body = """
    <w:p><w:r><w:object>
      <v:shape><v:imagedata r:id="rIdPreview"/></v:shape>
      <o:OLEObject ProgID="Equation.DSMT4" r:id="rIdOle"/>
    </w:object></w:r></w:p>
    """
    rels = """
    <Relationship Id="rIdPreview" Target="media/equation.png"/>
    <Relationship Id="rIdOle" Target="embeddings/equation1.bin"/>
    """
    package = _create_docx_package(
        body,
        rels,
        {
            "word/media/equation.png": _tiny_png(),
            "word/embeddings/equation1.bin": b"\x05\x01\x00\x07" + bytes(32),
        },
    )
    result = extract_docx_markdown(
        package,
        output_dir=tmp_path,
        url_prefix="/static/test_uploads/tmp",
        asset_prefix="word_test",
    )
    assert result["success"] is True
    assert "[公式待核对]" not in result["markdown"]
    assert "![](" in result["markdown"]
    assert result["diagnostics"]["mtef_fallback_images"] == 1
    assert result["diagnostics"]["review_required"] == 1
    assert len(list(tmp_path.glob("word_test_*.png"))) == 1


def test_docx_mathtype_compatibility_formula_is_converted_without_review_marker():
    body = """
    <w:p><w:r><w:object>
      <o:OLEObject ProgID="Equation.DSMT4" r:id="rIdOle"/>
    </w:object></w:r></w:p>
    """
    rels = '<Relationship Id="rIdOle" Target="embeddings/equation1.bin"/>'
    package = _create_docx_package(
        body,
        rels,
        {
            "word/embeddings/equation1.bin": (
                _mtef_header() + b"WinAllCodePages cos x + 3 sin x\x00"
            ),
        },
    )
    result = extract_docx_markdown(package)
    assert result["success"] is True
    assert "$\\cos x + 3\\sin x$" in result["markdown"]
    assert "[公式待核对]" not in result["markdown"]
    assert result["diagnostics"]["mtef_converted"] == 1
    assert result["diagnostics"]["mtef_compatibility_converted"] == 1
    assert result["diagnostics"]["mtef_structural_converted"] == 0


@pytest.mark.parametrize("valid", [True, False])
def test_docx_tabbed_mathtype_interval_converts_or_preserves_preview(valid, tmp_path):
    payload = bytes.fromhex(
        (Path(__file__).parent / "fixtures/mtef/tabbed_interval.hex").read_text()
    )
    if not valid:
        payload = payload[:-12]
    body = """
    <w:p><w:r><w:t>当</w:t></w:r><w:r><w:object>
      <v:shape><v:imagedata r:id="rIdPreview"/></v:shape>
      <o:OLEObject ProgID="Equation.DSMT4" r:id="rIdOle"/>
    </w:object></w:r><w:r><w:t>时，求根的个数。</w:t></w:r></w:p>
    """
    rels = """
    <Relationship Id="rIdPreview" Target="media/equation.png"/>
    <Relationship Id="rIdOle" Target="embeddings/equation.bin"/>
    """
    result = extract_docx_markdown(_create_docx_package(body, rels, {
        "word/embeddings/equation.bin": payload,
        "word/media/equation.png": _tiny_png(),
    }), output_dir=tmp_path, url_prefix="/static/test_uploads/tmp")
    assert result["success"]
    assert "APG_APAPAE" not in result["markdown"]
    assert result["diagnostics"]["mtef_compatibility_converted"] == 0
    if valid:
        assert r"$\dfrac{1}{2}\le m<\dfrac{3}{4}$" in result["markdown"]
        assert result["diagnostics"]["mtef_structural_converted"] == 1
        assert result["diagnostics"]["review_required"] == 0
    else:
        assert "[公式待核对]" not in result["markdown"]
        assert "![](" in result["markdown"]
        assert result["diagnostics"]["mtef_fallback_images"] == 1
        assert result["diagnostics"]["review_required"] == 1
        assert len(result["image_paths"]) == 1


def test_docx_mathtype_normalizes_private_bar_and_structurally_separates_cap():
    payload = _mtef_stream(_mtef_line(
        _mtef_char("x"),
        _mtef_char("\uec07"),
        _mtef_char("A"),
        _mtef_char("x", mtcode=0x2229),
        _mtef_char("B"),
    ))
    body = """
    <w:p><w:r><w:object>
      <o:OLEObject ProgID="Equation.DSMT4" r:id="rIdOle"/>
    </w:object></w:r></w:p>
    """
    rels = '<Relationship Id="rIdOle" Target="embeddings/equation1.bin"/>'
    package = _create_docx_package(
        body,
        rels,
        {"word/embeddings/equation1.bin": payload},
    )
    result = extract_docx_markdown(package)
    assert result["success"] is True
    assert r"$x|A\cap B$" in result["markdown"]
    assert "\uec07" not in result["markdown"]
    assert result["diagnostics"]["mtef_private_chars_converted"] == 1
    # The MTEF renderer now emits the boundary correctly at source, so the
    # defensive post-normalizer has nothing left to repair.
    assert result["diagnostics"]["mtef_control_words_repaired"] == 0


def test_docx_keeps_plain_word_32_and_structurally_converts_mathtype_fraction():
    radical = _mtef_template(
        10,
        0,
        _mtef_line(_mtef_char("3", typeface=8)),
        _mtef_line(null=True),
    )
    fraction = _mtef_template(
        11,
        0,
        _mtef_line(radical),
        _mtef_line(_mtef_char("2", typeface=8)),
    )
    payload = _mtef_stream(_mtef_line(fraction))
    native_header = struct.pack("<HIHI4I", 28, 0x00020000, 0, len(payload), 0, 0, 0, 0)
    body = """
    <w:p>
      <w:r><w:t>普通 Word 数字 32；MathType 公式：</w:t></w:r>
      <w:r><w:object><o:OLEObject ProgID="Equation.DSMT4" r:id="rIdOle"/></w:object></w:r>
    </w:p>
    """
    rels = '<Relationship Id="rIdOle" Target="embeddings/equation1.bin"/>'
    package = _create_docx_package(
        body,
        rels,
        {"word/embeddings/equation1.bin": native_header + payload},
    )
    result = extract_docx_markdown(package)
    assert "普通 Word 数字 32" in result["markdown"]
    assert r"$\dfrac{\sqrt{3}}{2}$" in result["markdown"]
    assert result["diagnostics"]["mtef_structural_converted"] == 1
    assert result["diagnostics"]["mtef_compatibility_converted"] == 0
    assert result["diagnostics"]["review_required"] == 0


def test_table_grid_span_and_special_characters_are_preserved():
    body = """
    <w:tbl><w:tr>
      <w:tc><w:tcPr><w:gridSpan w:val="2"/></w:tcPr><w:p><w:r><w:t>A &amp; B，占 50%</w:t></w:r></w:p></w:tc>
    </w:tr></w:tbl>
    """
    result = extract_docx_markdown(_create_docx_package(body))
    assert "\\multicolumn{2}" in result["markdown"]
    assert r"A \& B，占 50\%" in result["markdown"]


def test_table_vertical_merge_generates_multirow_without_review_warning():
    body = """
    <w:tbl>
      <w:tr>
        <w:tc><w:tcPr><w:vMerge w:val="restart"/></w:tcPr><w:p><w:r><w:t>类别</w:t></w:r></w:p></w:tc>
        <w:tc><w:p><w:r><w:t>10</w:t></w:r></w:p></w:tc>
      </w:tr>
      <w:tr>
        <w:tc><w:tcPr><w:vMerge/></w:tcPr><w:p/></w:tc>
        <w:tc><w:p><w:r><w:t>20</w:t></w:r></w:p></w:tc>
      </w:tr>
    </w:tbl>
    """
    result = extract_docx_markdown(_create_docx_package(body))
    assert r"\multirow{2}{*}{类别} & 10 \\" in result["markdown"]
    assert r"\cline{2-2}" in result["markdown"]
    assert "\n & 20 \\\\" in result["markdown"]
    assert result["diagnostics"]["tables_review_required"] == 0
    assert result["diagnostics"]["review_required"] == 0


def test_table_plain_text_escapes_all_latex_special_characters_without_breaking_styles():
    body = r"""
    <w:tbl><w:tr><w:tc><w:p>
      <w:r><w:rPr><w:b/></w:rPr><w:t>编号_A</w:t></w:r>
      <w:r><w:t xml:space="preserve"> &amp; 50% $5 {x} 2^3 a~b C:\tmp</w:t></w:r>
    </w:p></w:tc></w:tr></w:tbl>
    """
    result = extract_docx_markdown(_create_docx_package(body))
    markdown = result["markdown"]
    assert r"\textbf{编号\_A}" in markdown
    assert r"\& 50\% \textdollar{}5 \{x\} 2\textasciicircum{}3" in markdown
    assert r"a\textasciitilde{}b C:\textbackslash{}tmp" in markdown


def test_docx_rejects_abnormal_decompression_ratio():
    package = _create_docx_package(
        "<w:p><w:r><w:t>测试</w:t></w:r></w:p>",
        assets={"word/media/suspicious.bin": bytes(11 * 1024 * 1024)},
    )
    result = extract_docx_markdown(package)
    assert result["success"] is False
    assert "压缩比异常" in result["error"]


def test_word_temp_preview_keeps_its_formula_review_anchor():
    url = "/static/test_uploads/tmp/word_task_formula.png"
    questions = [{
        "content": f"已知 [公式待核对]\n![MathType 公式待核对]({url})",
        "answer_markdown": "",
        "referenced_images": [url],
    }]
    result = post_process_pdf_parsed_questions(questions, "Word 试卷")
    assert result[0]["image_paths"] == [url]
    assert "[公式待核对]" in result[0]["content"]
    assert f"![MathType 公式待核对]({url})" in result[0]["content"]


def test_document_postprocess_preserves_image_options_and_reading_order():
    # Asset names and referenced_images deliberately disagree with A/B/C/D order.
    paths = [f"/static/test_uploads/tmp/word_option_{name}.png" for name in ("z", "b", "x", "a")]
    content = "图象只可能是\n\\begin{choices}\n" + "\n".join(
        f"\\item ![{label}]({path})" for label, path in zip("ABCD", paths)
    ) + "\n\\end{choices}"
    questions = [{"content": content, "answer_markdown": "", "referenced_images": paths[::-1] + paths}]

    result = post_process_pdf_parsed_questions(questions, "图片选项试卷")[0]

    assert result["content"] == content
    assert result["image_paths"] == paths


def test_docx_image_only_options_keep_label_order_through_task(monkeypatch, tmp_path):
    import re
    import main

    body = '<w:p><w:r><w:t>6. 下列图象可能正确的是</w:t></w:r></w:p><w:p>'
    rels = []
    assets = {}
    for label, color in zip("ABCD", ("red", "green", "blue", "black")):
        image = io.BytesIO()
        Image.new("RGB", (160, 140), color).save(image, format="PNG")
        assets[f"word/media/{label}.png"] = image.getvalue()
        rels.append(f'<Relationship Id="r{label}" Target="media/{label}.png" Type="image"/>')
        body += (
            f'<w:r><w:t>{label}. </w:t></w:r>'
            f'<w:r><w:pict><v:shape><v:imagedata r:id="r{label}"/></v:shape></w:pict></w:r>'
        )
    body += '</w:p>'
    expected_paths = []

    def split_extracted_word(source, _generate_answers, **_kwargs):
        # Stand in only for AI; exercise real DOCX extraction and task postprocessing.
        options = re.findall(r'([A-D])\.\s*(!\[\]\(([^)]+)\))', source)
        assert [option[0] for option in options] == list("ABCD")
        expected_paths.extend(option[2] for option in options)
        for (_, _, path), color in zip(options, ("red", "green", "blue", "black")):
            with Image.open(tmp_path / Path(path).name) as image:
                assert image.getpixel((0, 0)) == Image.new("RGB", (1, 1), color).getpixel((0, 0))
        return [{
            "content": "图象可能正确的是\\begin{choices}" + ''.join(
                "\\item " + option[1] for option in options
            ) + "\\end{choices}",
            "answer_markdown": "",
            "referenced_images": expected_paths[::-1],
        }]

    monkeypatch.setattr(main, "TMP_UPLOAD_DIR", str(tmp_path))
    monkeypatch.setattr(main, "parse_paper_text_internal", split_extracted_word)
    task_id = "word-image-options-regression"
    main.DOCUMENT_TASKS.create(task_id, document_type="docx", temp_assets=[])
    try:
        main.run_docx_parsing_task(task_id, _create_docx_package(body, ''.join(rels), assets), "图片选项.docx")
        task = main.DOCUMENT_TASKS.snapshot(task_id)
        assert task["status"] == "completed", task
        question = task["data"][0]
        assert question["image_paths"] == expected_paths
        assert re.findall(r'\\item !\[\]\(([^)]+)\)', question["content"]) == expected_paths
    finally:
        main.DOCUMENT_TASKS.remove(task_id)


def test_document_postprocess_keeps_table_body_answer_and_reused_image_anchors():
    paths = [f"/static/test_uploads/tmp/word_{part}.png" for part in ("table", "body", "answer", "extra")]
    content = (
        "\\begin{tabular}{cc}\n甲 & ![表内图](" + paths[0] + ") \\\\\n\\end{tabular}\n\n"
        "先看图 ![正文图](" + paths[1] + ")，再根据图判断。\n\n"
        "![题末复用](" + paths[0] + ")"
    )
    answer = "解答中的图：![解答图](" + paths[2] + ")"
    questions = [{"content": content, "answer_markdown": answer, "referenced_images": [paths[3], paths[1]]}]

    result = post_process_pdf_parsed_questions(questions, "混合插图")[0]

    assert result["content"] == content
    assert result["answer_markdown"] == answer
    assert result["image_paths"] == paths


def test_docx_upload_task_api_validation(monkeypatch):
    """测试 docx-task 接口对格式与任务排队生命周期的校验"""
    from unittest.mock import Mock
    import main

    submit = Mock()
    monkeypatch.setattr(main.DOCUMENT_TASKS, "submit", submit)
    headers = {"X-Local-Token": LOCAL_TOKEN}

    # 1. 拒绝非 .docx 后缀
    bad_res = client.post(
        "/api/upload/docx-task",
        headers=headers,
        files={"file": ("test.pdf", b"%PDF-1.4", "application/pdf")}
    )
    assert bad_res.status_code == 400
    assert "必须为 .docx" in bad_res.json()["message"]

    # 2. 拒绝仅修改后缀、但内容不是 ZIP/DOCX 的伪文件
    fake_docx_res = client.post(
        "/api/upload/docx-task",
        headers=headers,
        files={"file": ("fake.docx", b"not-a-zip", "application/vnd.openxmlformats-officedocument.wordprocessingml.document")},
    )
    assert fake_docx_res.status_code == 400
    assert "不是有效的 Word DOCX" in fake_docx_res.json()["message"]

    # 3. 正常接收 .docx 并返回 task_id
    docx_bytes = _create_mock_docx(["2026年浙江名校联考数学试题"])
    ok_res = client.post(
        "/api/upload/docx-task",
        headers=headers,
        files={"file": ("2026_exam.docx", docx_bytes, "application/vnd.openxmlformats-officedocument.wordprocessingml.document")}
    )
    assert ok_res.status_code == 200
    task_id = ok_res.json()["task_id"]
    assert task_id is not None

    try:
        submit.assert_called_once()
        assert submit.call_args.args[0] == task_id
        assert submit.call_args.args[1] is main.run_docx_parsing_task

        # 4. 轮询状态接口；此测试只验证排队，不运行付费模型任务。
        status_res = client.get(f"/api/tasks/{task_id}/status")
        assert status_res.status_code == 200
        assert status_res.json()["status"] == "pending"
    finally:
        main.DOCUMENT_TASKS.remove(task_id)


def test_duplicate_office_formulas_reuse_conversion_but_keep_diagnostics(monkeypatch):
    from mathbank import docx_helper
    original = docx_helper.omml_element_to_latex
    calls = []

    def counted(elem, diag):
        calls.append(elem)
        return original(elem, diag)

    monkeypatch.setattr(docx_helper, "omml_element_to_latex", counted)
    entry = r'<w:p><m:oMath><m:r><m:t>A\capB=1</m:t></m:r></m:oMath></w:p>'
    data = _create_docx_package(entry * 5 + entry.replace("=1", "=2"))
    for n in [1, 2]:
        result = extract_docx_markdown(data, include_source_review_evidence=True)
        assert result["success"] and result["diagnostics"]["omml_converted"] == 6
        assert result["diagnostics"]["omml_control_words_repaired"] == 6
        assert len(calls) == 2 * n
        assert result["markdown"].count("=1") == 5 and result["markdown"].count("=2") == 1
        assert "_converted_formulas" not in result["diagnostics"]
