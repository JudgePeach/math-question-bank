"""Synthetic, independent PDFs: no access to teacher documents or a provider."""

from copy import deepcopy
import hashlib

import pymupdf as fitz
import pytest

from mathbank.pdf_layout import inspect_pdf_page
from mathbank.pdf_page_vision import _prompt_page_info, _validated_page
from mathbank.pdf_table_evidence import confirmed_table_reason
from mathbank.pdf_transcript_alignment import align_transcript
from mathbank.pdf_transcription_scopes import (
    align_witnessed_pages,
    begin_pdf_transcription_witness,
    finish_pdf_transcription_witness,
    finalize_pdf_transcription_snapshot,
)


@pytest.fixture
def document():
    with fitz.open() as pdf:
        yield pdf


def quotient(pdf, *, shift=0, digit="5", left="L", overlay=False, extra_bar=False):
    page = pdf.new_page(width=430, height=300)

    def draw(x, y, text):
        page.insert_text((x + shift, y + 3.4), text, fontsize=12, fontname="helv")

    def rule(x, y, end):
        page.draw_line((x + shift, y), (end + shift, y), width=0.6)

    # The top bar is over the last term only, not over the leading 3+.
    draw(78, 121, left)
    draw(90, 121, "=")
    rule(99, 120, 141)
    draw(100, 102, "3")
    draw(111, 102, "+")
    draw(129, 93, digit)
    rule(124, 102, 140)
    draw(129, 111, "7")
    draw(117, 129, "9")
    rule(112, 138, 128)
    draw(117, 147, "4")
    draw(143, 121, "=")
    draw(153, 121, "x")
    if overlay:
        page.draw_rect((127 + shift, 84, 137 + shift, 98), color=None, fill=(1, 1, 1))
    if extra_bar:
        rule(110, 115, 130)
    return page


def han_page(pdf, line, *, covered=False, duplicate=False):
    page = pdf.new_page(width=440, height=420)
    font = fitz.Font(fontname="china-s")
    page.insert_font(fontname="Han", fontbuffer=font.buffer)
    page.insert_text((40, 55), line, fontname="Han", fontsize=13)
    if duplicate:
        page.insert_text((40, 95), line, fontname="Han", fontsize=13)
    if covered:
        page.draw_rect((41, 36, 315, 60), color=None, fill=(1, 1, 1))
    return page


@pytest.mark.parametrize("left,shift,digit", [("L", 0, "5"), ("s", 47, "8"), ("T", 114, "1")])
def test_fraction_bars_determine_original_parenthesization(document, left, shift, digit):
    page = quotient(document, shift=shift, left=left, digit=digit)
    good = r"$@=\frac{3+\frac{N}{7}}{\frac{9}{4}}=x$".replace("@", left).replace("N", digit)
    assert align_transcript(page, good, {}) == (good, [])
    for pattern in (
        r"$@=\frac{\frac{3+N}{7}}{\frac{9}{4}}=x$",
        r"$@=\frac{\frac{3+\frac{N}{7}}{\frac{9}{4}}}{[公式待核对]}=x$",
        r"$@=\frac{\frac{3+\frac{N}{7}}{\frac{9}{4}}}=x$",
        r"$@=\frac{\frac{3+\frac{N}{7}}{7}}{\frac{9}{4}}=x$",
    ):
        bad = pattern.replace("@", left).replace("N", digit)
        revised, edits = align_transcript(page, bad, {})
        assert revised == good and len(edits) == 1 and edits[0]["kind"] == "fraction_bar_extent"
        assert align_transcript(page, revised, {}) == (good, [])


@pytest.mark.parametrize(
    "mode", ["digit", "overlay", "bar", "wrong", "duplicate", "rotated", "code", "unknown"]
)
def test_missing_or_competing_fraction_evidence_does_not_guess(document, mode):
    page = quotient(document, overlay=mode == "overlay", extra_bar=mode == "bar")
    bad = r"$L=\frac{\frac{3+5}{7}}{\frac{9}{4}}=x$"
    if mode == "digit":
        bad = bad.replace("5", "2")
    elif mode == "wrong":
        bad = bad.replace("L", "B")
    elif mode == "duplicate":
        bad += "\n" + bad
    elif mode == "rotated":
        page.set_rotation(90)
    elif mode == "code":
        bad = chr(96) + bad + chr(96)
    elif mode == "unknown":
        bad = bad.replace("5", "[公式待核对]")
    assert align_transcript(page, bad, {}) == (bad, [])


@pytest.mark.parametrize(
    "full,missing",
    [
        ("因此圆柱的底面半径等于原来半径。", "面"),
        ("由题意得到两车经过隧道的时间。", "隧"),
        ("于是能够得到函数图象的对称中心。", "象"),
    ],
)
def test_one_omitted_han_character_has_a_real_visible_font_glyph(document, full, missing):
    page = han_page(document, full)
    before = full.replace(missing, "")
    result, edits = align_transcript(page, before, {})
    assert result == full and len(edits) == 1 and edits[0]["after"] == missing
    assert align_transcript(page, full, {}) == (full, [])


@pytest.mark.parametrize(
    "mode", ["missing_two", "covered", "duplicate", "repeated_text", "negation", "code", "short"]
)
def test_han_does_not_rewrite_ambiguous_or_protected_lines(document, mode):
    line = "因此圆柱的底面半径等于原来半径。"
    if mode == "negation":
        line = line.replace("等于", "不等于")
    if mode == "short":
        line = "证明此结论。"
    page = han_page(document, line, covered=mode == "covered", duplicate=mode == "duplicate")
    text = line.replace({"negation": "不", "missing_two": "底面", "short": "结"}.get(mode, "面"), "")
    if mode == "code":
        text = chr(96) + text + chr(96)
    if mode == "repeated_text":
        text += "\n" + text
    assert align_transcript(page, text, {}) == (text, [])


def test_repair_requires_a_real_witness_and_binds_raw_text_and_document_hash(document, tmp_path):
    line = "于是能够得到函数图象的对称中心。"
    page = han_page(document, line)
    image = tmp_path / "page.png"
    page.get_pixmap().save(image)
    doc_hash = hashlib.sha256(document.tobytes()).hexdigest()
    raw = line.replace("象", "")
    before = begin_pdf_transcription_witness(image, {"page_index": 0})
    witness = finish_pdf_transcription_witness(
        before, dict(markdown=raw, layout={"page_complete": True, "figures": []})
    )
    entry = dict(
        page_number=1, markdown="<!-- MATHBANK_PDF_PAGE:1 -->\n" + raw, origin="joint_vision", figures=[]
    )
    pages = [deepcopy(entry)]
    diag = {}

    def apply(joint):
        return align_witnessed_pages(
            document,
            pages,
            joint,
            diag,
            source_document_sha256=doc_hash,
            transcript_normalizer=lambda s: s,
            check_cancelled=lambda: None,
        )

    assert not apply({}) and pages == [entry]
    joint = {0: {"_transcription_witness": witness}}
    assert apply(joint) and pages[0]["unaligned_markdown"] == entry["markdown"]
    assert pages[0]["markdown"].endswith(line)
    bound = joint[0]["_transcription_witness"]

    def snapshot(sha=doc_hash, proof=bound):
        return finalize_pdf_transcription_snapshot(
            "\n" + line,
            diag,
            source_document_sha256=sha,
            source_pages=pages,
            layout_result={
                "pages": [{"page_index": 0, "status": "checked", "figures": [], "warnings": []}]
            },
            witnesses={0: proof},
            transcript_normalizer=lambda s: s,
            figure_assets={},
        )

    assert snapshot() is not None
    assert snapshot(proof=witness) is None and snapshot(sha="a" * 64) is None
    pages[0]["unaligned_markdown"] += "改写"
    assert snapshot() is None


def vector_page(pdf, *, left="P", right="R", shift=0):
    page = pdf.new_page(width=440, height=300)
    font = fitz.Font(fontname="china-s")
    page.insert_font(fontname="Embedded", fontbuffer=font.buffer)
    page.insert_text((100 + shift, 100), left + right + "=(3,8)", fontsize=12, fontname="Embedded")
    edge = 100 + shift + font.text_length(left + right, fontsize=12)
    page.draw_polyline(
        [
            (100 + shift, 87),
            (100 + shift, 86),
            (edge - 2, 86),
            (edge - 3, 85),
            (edge, 86.5),
            (edge - 3, 88),
            (edge - 2, 87),
            (100 + shift, 87),
        ],
        color=None,
        fill=(0, 0, 0),
    )
    return page


@pytest.mark.parametrize("left,right,shift", [("P", "R", 0), ("M", "N", 70)])
def test_vector_case_requires_both_endpoints_and_all_coordinates(document, left, right, shift):
    page = vector_page(document, left=left, right=right, shift=shift)
    text = r"$\vec{" + left.lower() + right + "}=(3,8)$"
    result, edits = align_transcript(page, text, {})
    assert result == text.replace(left.lower() + right, left + right)
    assert len(edits) == 1 and edits[0]["kind"] == "vector_label_case"
    wrong = text.replace("3,8", "3,9")
    assert align_transcript(page, wrong, {}) == (wrong, [])


def simple_grid(pdf, *, missing=False, embedded=False):
    page = pdf.new_page(width=350, height=250)
    xs = [30, 110, 190, 270]
    ys = [40, 80, 120, 160]
    for x in xs:
        for y in ys[:-1]:
            if missing and y == 80 and x == 110:
                continue
            page.draw_rect((x, y, x + 0.5, y + 40), color=None, fill=(0, 0, 0))
    for y in ys:
        for x in xs[:-1]:
            page.draw_rect((x, y, x + 80, y + 0.5), color=None, fill=(0, 0, 0))
    if embedded:
        page.insert_font(fontname="Han", fontbuffer=fitz.Font(fontname="china-s").buffer)
    for i, row in enumerate([["A", "B", "C"], ["11", "23", "34"], ["15", "14", "29"]]):
        for j, value in enumerate(row):
            page.insert_text(
                (xs[j] + 10, ys[i] + 23), value, fontsize=11, fontname="Han" if embedded else "helv"
            )
    return page


def table_result():
    return dict(
        figures=[],
        warnings=[],
        page_complete=True,
        markdown=r"""\begin{tabular}{|c|c|c|}
\hline A & B & C \\
\hline 11 & 23 & 34 \\
\hline 15 & 14 & 29 \\
\hline
\end{tabular}""",
        ignored_candidates=[{"id": "p1_vector_001", "reason": "formula/table_border"}],
    )


def test_compound_ignore_reason_needs_exact_visible_table(document):
    page = simple_grid(document)
    info = inspect_pdf_page(page, 0)
    (candidate,) = info["candidates"]
    assert candidate["_grid_digest"] and "_grid_digest" not in repr(_prompt_page_info(info))
    source = table_result()
    assert _validated_page(source, info)["layout"]["page_complete"]
    assert source == table_result()
    for change in ("number", "extra", "raster", "unknown", "id", "incomplete"):
        raw, detail = deepcopy(source), deepcopy(info)
        if change == "number":
            raw["markdown"] = raw["markdown"].replace("23", "32")
        if change == "extra":
            raw["markdown"] += raw["markdown"]
        if change == "raster":
            detail["candidates"][0]["type"] = "raster"
        if change == "unknown":
            raw["ignored_candidates"][0]["reason"] = "formula/other"
        if change == "id":
            raw["ignored_candidates"][0]["id"] = "p1_vector_002"
        if change == "incomplete":
            raw["page_complete"] = False
        assert confirmed_table_reason(raw, detail) is raw
        assert not _validated_page(raw, detail)["layout"]["page_complete"]


def test_missing_grid_edge_does_not_accept_auxiliary_tag(document):
    page = simple_grid(document, missing=True)
    info = inspect_pdf_page(page, 0)
    assert not any(c.get("_grid_digest") for c in info["candidates"])
    assert not _validated_page(table_result(), info)["layout"]["page_complete"]


def test_visible_answer_gap_is_not_an_unreadable_operand(document):
    page = document.new_page(width=390, height=350)
    font = fitz.Font(fontname="china-s")
    page.insert_font(fontname="Han", fontbuffer=font.buffer)
    page.insert_text((20, 70), "（8）求下面算式的值 W=", fontname="Han", fontsize=13)
    for index, letter in enumerate("ABCD"):
        page.insert_text((24, 110 + 40 * index), f"（{letter}）{index}", fontname="Han", fontsize=13)
    source = (
        "（8）求下面算式的值 $W=$ [公式待核对]\n"
        + r"\begin{choices}\item $0$\item $1$\item $2$\item $3$\end{choices}"
    )
    fixed, patches = align_transcript(page, source, {})
    assert len(patches) == 1 and "[公式待核对]" not in fixed
    for bad in (
        source.replace("（8）", "（5）"),
        source.replace("算式", "数列"),
        source.replace("=$ [公式待核对]", "=[公式待核对]$"),
        source.replace(r"\item $2$", ""),
    ):
        assert align_transcript(page, bad, {}) == (bad, [])
    page.draw_rect((185, 57, 198, 67), color=None, fill=(0, 0, 0))
    assert align_transcript(page, source, {}) == (source, [])


def test_math_escaped_control_byte_and_mismatched_label_leave_surrounding_source():
    from mathbank.import_formula_review import restore_math_escapes

    text = "曲线 $G:\\(\x05dfrac{y}{4}+\x0crac{x}{2}=7\x05)的图象，$v\neq 0$。"
    assert restore_math_escapes(text) == r"曲线 $G:\dfrac{y}{4}+\frac{x}{2}=7$的图象，$v\neq 0$。"
    assert restore_math_escapes(r"$T(-\(\sqrt{7},3)$") == r"$T(-\sqrt{7},3)$"
    for bad in (r"$T(-\(\sqrt{7},3$", r"\(\sqrt{5}\)", chr(96) + text + chr(96), "独立文字\x05angle Q"):
        assert restore_math_escapes(bad) == bad


def test_unmatched_inline_closer_repairs_only_a_bounded_labelled_equation(document):
    page = han_page(document, "试验文字，说明此题的方程。")
    broken = r"设双曲线 $D:$\frac{x^2}{9}-\frac{y^2}{4}=1\) 的离心率为 $e$。"
    corrected = r"设双曲线 $D:\frac{x^2}{9}-\frac{y^2}{4}=1$ 的离心率为 $e$。"
    result, edits = align_transcript(page, broken, {})
    assert result == corrected and len(edits) == 1
    for s in [
        broken.replace("{9}", "{9"),
        broken.replace("=1", ""),
        broken.replace("D:", "未知"),
        chr(96) + broken + chr(96),
    ]:
        assert align_transcript(page, s, {}) == (s, [])


def test_spurious_division_around_one_factor_needs_proven_duplicate(document):
    page = quotient(document)
    expected = r"$L=\frac{3+\frac{5}{7}}{\frac{9}{4}}=x$"
    source = r"$L=\frac{\frac{3}{7}+\frac{5}{7}}{\frac{9}{4}}=x$"
    assert align_transcript(page, source, {})[0] == expected
    altered = source.replace("{3}{7}", "{3}{6}")
    assert align_transcript(page, altered, {}) == (altered, [])


def test_table_wrap_requires_matching_cell_values(document):
    page = simple_grid(document)
    info = inspect_pdf_page(page, 0)
    raw = table_result()
    raw.update(ignored_candidates=[])
    assert confirmed_table_reason(raw, info)["ignored_candidates"] == [
        dict(id="p1_vector_001", reason="table_border")
    ]
    raw["markdown"] = raw["markdown"].replace("A & B & C", r"A & B & \\ & & C")
    assert confirmed_table_reason(raw, info)["ignored_candidates"]
    raw["markdown"] = raw["markdown"].replace("C", "D")
    assert not confirmed_table_reason(raw, info)["ignored_candidates"]


def test_orphan_fraction_command_before_another_inline_equality(document):
    page = quotient(document, shift=60, left="V")
    clean = r"$V=\frac{3+\frac{5}{7}}{\frac{9}{4}}$ $=x$"
    malformed = r"$V=\dfrac{\frac{3+\frac{5}{7}}{\frac{9}{4}}}$ $=x$"
    fixed, patches = align_transcript(page, malformed, {})
    assert len(patches) == 1 and fixed.replace(r"\dfrac", r"\frac") == clean
    for other in [malformed.replace("$=x$", "$+x$"), malformed.replace("5", "6")]:
        assert align_transcript(page, other, {}) == (other, [])


def test_unambiguous_nested_math_break_and_single_control_symbol():
    from mathbank.import_formula_review import restore_math_escapes

    assert restore_math_escapes("$\text{∠}XYZ=45^\\circ$") == r"$\angle XYZ=45^\circ$"
    assert restore_math_escapes("正文\text{∠}保留") == "正文\text{∠}保留"


def test_layout_only_draft_requires_image_and_independent_prose_and_digit_coverage(document):
    from mathbank.pdf_transcript_alignment import supports_layout_review_draft

    line = "因为两个平面互相垂直，所以可以选用图中的坐标系证明结论。"
    page = han_page(document, line)
    page.insert_text((40, 90), "P(3,5), Q(7,9)", fontsize=12)
    page.insert_text((40, 410), "第2页/共4页", fontname="Han", fontsize=10)
    path = "/static/uploads/tmp/test.png"
    figure = dict(attached=True, image_path=path, native_box=True)
    layout = dict(page_complete=False, notes=["待核对：原文插图位置与上下文字的关系。"])
    original = line + "\n$P(3,5), Q(7,9)$\n![示意图](" + path + ")"

    def check(text=original, image=figure, info=layout):
        return supports_layout_review_draft(page, text, [image], info)

    assert check()
    for altered in (
        original.replace("垂直", "平行"),
        original.replace("7", "1"),
        original.replace(path, path + "x"),
        original + "\n[公式待核对]",
        original + "\n" + line,
    ):
        assert not check(altered)
    for change in (
        dict(attached=False),
        dict(native_box=False),
        dict(review_required=True),
        dict(review_reasons=["疑似裁去标签"]),
    ):
        assert not check(image=dict(figure, **change))
    assert not check(info=dict(layout, notes=["图文位置有误，缺失一个公式。"]))
    assert not check(info=dict(layout, notes=[]))
    assert not check(info=dict(layout, notes=["暂时无法辨认数字。"]))
    assert not check(info=dict(layout, page_complete=True))
    page.insert_text((30, 140), "5")
    assert not check()


@pytest.mark.parametrize("field", ["pdf_aligned_formula_focus", "pdf_transcript_alignment"])
def test_private_adjustment_diagnostics_cannot_be_replaced_after_snapshot(tmp_path, field):
    from test_pdf_transcription_scopes import snapshot, verify

    evidence = snapshot(tmp_path)
    assert verify(evidence)["status"] == "ready"
    evidence[1][field] = {"0": "altered"}
    assert verify(evidence)["status"] == "uncertain"


@pytest.mark.parametrize(
    "scenario", ["unique", "same-name", "triangle", "hidden", "wrong-label", "literal"]
)
def test_geometry_marks_require_unique_visible_open_angle_and_label(document, scenario):
    marker = "△" if scenario == "triangle" else "∠"
    page = han_page(
        document, marker + "RQP", duplicate=scenario == "same-name", covered=scenario == "hidden"
    )
    text = r"$\triangle RQP$"
    if scenario == "literal":
        text = chr(96) + text + chr(96)
    if scenario == "wrong-label":
        text = text.replace("RQP", "RSP")
    value, edits = align_transcript(page, text, {})
    if scenario == "unique":
        assert value == r"$\angle RQP$" and [e["kind"] for e in edits] == ["angle_glyph"]
        assert align_transcript(page, value, {}) == (value, [])
        assert align_transcript(page, text + text, {}) == (text + text, [])
    else:
        assert value == text and not edits


@pytest.mark.parametrize(
    "case", ["all", "first", "without-bars", "other", "extra", "wrong", "label", "twice", "hidden"]
)
def test_absent_verticals_require_both_sides_and_all_operands(document, case):
    page = han_page(document, "设函数")

    def put(x, y, t):
        page.insert_text((x, y), t, fontname="Han", fontsize=12)

    put(36, 130, "V=")
    for x, a, b in [(52, "8", "3"), (83, "4", "9")]:
        if case != "without-bars":
            put(x, 130, "|")
        put(x + 12, 122, a)
        put(x + 12, 139, b)
        page.draw_line((x + 9, 127), (x + 21, 127), color=(0, 0, 0), width=0.5)
        if case != "without-bars" and not (x == 83 and case == "first"):
            put(x + 23, 130, "|")
    put(114, 130, "=x")
    raw = r"$V=\frac{8}{3}\frac{4}{9}=x$"
    if case == "extra":
        put(90, 140, "1")
    if case == "hidden":
        page.draw_rect((52, 115, 58, 135), fill=(1, 1, 1), color=None)
    if case == "wrong":
        raw = raw.replace("8", "6")
    if case == "other":
        raw = raw.replace("}{3}", "}{3} +")
    if case == "label":
        raw = raw.replace("V=", "W=")
    if case == "twice":
        raw += "\n" + raw
    result, edits = align_transcript(page, raw, {})
    if case == "all":
        assert result == r"$V=\left|\frac{8}{3}\right|\left|\frac{4}{9}\right|=x$"
        assert len(edits) == 1 and edits[0]["kind"] == "absolute_value_bars"
        assert align_transcript(page, result, {}) == (result, [])
    else:
        assert result == raw and not edits


@pytest.mark.parametrize(
    "scenario",
    ["one", "covered", "two", "different_header", "labels", "broken", "duplicate", "numeric_column"],
)
def test_tabular_digit_read_per_cell_without_assuming_arithmetic_totals(document, scenario):
    page = simple_grid(document, missing=scenario == "broken", embedded=True)
    info = inspect_pdf_page(page, 0)
    original = table_result()["markdown"]
    raw = original.replace("23", "88")
    if scenario == "two":
        raw = raw.replace("14", "41")
    if scenario == "different_header":
        raw = raw.replace("A &", "X &")
    if scenario == "labels":
        raw = raw.replace("88", "八八")
    if scenario == "covered":
        page.draw_rect((118, 90, 151, 110), color=None, fill=(1, 1, 1))
    if scenario == "duplicate":
        raw += "\n" + raw
    if scenario == "numeric_column":
        raw = raw.replace("11 & 88", "88 & 11")
    value, edits = align_transcript(page, raw, {}, page_info=_prompt_page_info(info))
    if scenario == "one":
        assert value == original and edits[0]["kind"] == "numeric_table_cell"
        assert edits[0]["before"] == "88" and edits[0]["after"] == "23"
    else:
        assert value == raw and not edits


@pytest.mark.parametrize("mode", ["normal", "ink", "no-repeat", "different", "overlap", "both", "prefix"])
def test_external_sign_only_when_all_repeated_originals_have_visible_empty_gaps(document, mode):
    page = han_page(document, "关于两个系数的说明")

    def put(x, y, t):
        page.insert_text((x, y), t, fontname="Han", fontsize=12)

    beginnings = [101] if mode == "no-repeat" else [101, 191]
    for y in beginnings:
        put(43, y, "=")
        put(59.2, y - 8, "9")
        put(57, y + 9, "-a")
        page.draw_line((52, y - 3), (73, y - 3), color=(0, 0, 0), width=0.6)
    raw = r"$P=-\frac{9}{-a}$"
    if mode != "no-repeat":
        raw += r" 以及 $Q=\frac{9}{-a}$"
    if mode == "ink":
        page.draw_line((49.8, 98), (51.6, 98), color=(0, 0, 0), width=0.6)
    if mode == "overlap":
        put(66, 96, "6")
    if mode == "different":
        raw = raw.replace("9", "8")
    if mode == "both":
        raw = raw.replace("Q=", "Q=-")
    if mode == "prefix":
        raw = raw.replace("P=", "P+")
    result, edits = align_transcript(page, raw, {})
    if mode == "normal":
        assert result == raw.replace("P=-", "P=") and edits[0]["kind"] == "fraction_outer_sign"
    else:
        assert result == raw and not edits


def test_only_move_unprinted_machine_note_to_an_existing_formula_review(document):
    line = "用下面的计算过程可以说明两个向量平行，所以只需验证下式。"
    page = han_page(document, line)
    page.insert_text((28, 110), "X=1234", fontsize=12)
    text = line + "\n" + r"$X=1234$"
    note = "（两个字符疑为同一个符号，[公式待核对]）"
    hint = dict(notes=["待核对：等式中符号的位置不明，记为[公式待核对]。"], page_complete=True)
    after, edits = align_transcript(page, text + note, {}, layout=hint)
    assert after == text and edits[0]["kind"] == "formula_review_note"
    for raw, info in [
        (text + note, {}),
        (text + note, dict(hint, page_complete=False)),
        (text + note.replace("疑为", "表示"), hint),
        (text.replace("平行", "垂直") + note, hint),
        (text + note + note, hint),
    ]:
        assert align_transcript(page, raw, {}, layout=info) == (raw, [])
    page.insert_text((28, 150), note, fontname="Han", fontsize=12)
    assert align_transcript(page, text + note, {}, layout=hint) == (text + note, [])


def test_conflicting_repair_may_not_overwrite_bound_formula():
    from mathbank.pdf_source_verify import _keeps_aligned_math

    original = r"$w=\frac{3}{-b}$"
    confirmed = dict(content="题文", answer_markdown="算得" + original)
    item = dict(source_pages=[2, 3], original=confirmed, output=confirmed)
    key = hashlib.sha256(original.encode()).hexdigest()
    report = {"pdf_transcript_alignment": [dict(page_number=3, formula_sha256=key)]}
    changed = dict(confirmed, answer_markdown="算得" + original.replace("=", "=-"))
    assert not _keeps_aligned_math(item, changed, report)
    assert _keeps_aligned_math(item, dict(confirmed, content="原版题文"), report)
    assert _keeps_aligned_math(dict(item, source_pages=[1]), changed, report)
    assert _keeps_aligned_math(item, changed, {})


@pytest.mark.parametrize("fault", ["none", "uncited", "missing-line", "negation", "repeated", "covered"])
def test_middle_inserted_character_needs_full_physical_line_and_specific_warning(document, fault):
    native = "由比例关系可得圆锥的底面半径等于原线段的长度。"
    page = han_page(document, native, duplicate=fault == "repeated", covered=fault == "covered")
    inserted = "不" if fault == "negation" else "高"
    text = native.replace("底面半径", "底面" + inserted + "半径")
    note = "请核对“底面" + inserted + "半径”的字形。"
    if fault == "uncited":
        note = "原文中有一个字看不清。"
    if fault == "missing-line":
        text = text.replace("长度", "宽度")
    result, edits = align_transcript(page, text, {}, layout=dict(notes=[note]))
    if fault == "none":
        assert result == native and [e["kind"] for e in edits] == ["extra_cjk_glyph"]
    else:
        assert (result, edits) == (text, [])


def test_coverage_check_keeps_split_page_incomplete_and_rejects_missing_glyphs(document):
    from mathbank.pdf_transcript_alignment import supports_layout_review_draft

    native = "因为圆柱的高与底面半径相等，所以体积可以根据下面的公式来计算。"
    page = han_page(document, native)
    page.insert_text((50, 100), "8675", fontsize=12)
    text = native + "\n$8675$"
    layout = dict(page_complete=False, notes=["最后一题有后续，本页内容已完整转录。"])
    assert supports_layout_review_draft(page, text, [], layout)
    assert layout["page_complete"] is False
    assert not supports_layout_review_draft(page, text.replace("高", ""), [], layout)
    assert not supports_layout_review_draft(page, text.replace("8", "2"), [], layout)
    assert not supports_layout_review_draft(
        page, text, [], dict(layout, notes=layout["notes"] + ["漏图。"])
    )
    assert not supports_layout_review_draft(
        page, text, [], layout, dict(candidates=[dict(type="vector", bbox=[0, 12, 120, 170])])
    )


def test_root_geometry_complete_set_must_account_for_every_glyph_and_stroke(document):
    from mathbank.pdf_fraction_alignment import confirmed_radical_candidates
    from mathbank.pdf_transcript_alignment import _traced

    page = document.new_page(width=300, height=300)
    page.insert_text((62, 61), "8", fontsize=11)
    path = [(52, 56), (54, 55), (56, 59), (61, 50), (69, 50)]
    for a, b in zip(path, path[1:]):
        page.draw_line(a, b, color=(0, 0, 0), width=0.5)
    info = {"candidates": [dict(type="vector", bbox=[v * 1000 / 300 for v in (52, 50, 69, 59)])]}

    def check(text, original=info):
        return confirmed_radical_candidates(page, text, original, _traced(page))

    source = r"$\sqrt{8}$"
    assert check(source) == 1
    assert not check(source + source) and not check(r"$\sqrt{9}$")
    assert not check(source, dict(candidates=info["candidates"] * 2))
    page.draw_line((55, 51), (61, 57), color=(0, 0, 0), width=0.5)
    assert not check(source)


def test_angle_linebreak_noise_is_only_removed_with_printed_label_and_separator(document):
    page = han_page(document, "得∠RQP=∠XZY")
    source = "$\nb\n∠RQP=\nb\n∠XZY$"
    result, edits = align_transcript(page, source, {})
    assert result == r"$\angle RQP=\angle XZY$" and len(edits) == 2
    original = r"$b∠RQP=b∠XZY$"
    assert align_transcript(page, original, {}) == (original, [])


def test_bare_relation_parenthesis_keeps_innermost_literal_math():
    from mathbank.import_formula_review import restore_math_escapes

    assert restore_math_escapes(r"$p=5\(x>3)$") == r"$p=5(x>3)$"
    for raw in [r"$p=5\(x>3\)$", r"正文 \(a>b\)", r"$p=5\(x>3$", r"$\text{5\(x>3)}$"]:
        assert restore_math_escapes(raw) == raw


@pytest.mark.parametrize("fault", ["none", "single", "duplicate", "covered", "opposite"])
def test_repeated_term_needs_two_distinct_confirmed_physical_rows(document, fault):
    left = "下面可以利用切线的性质求出所求参数。"
    right = "请结合左侧切线的特征选出正确结果。"
    if fault == "opposite":
        left, right = [s.replace("切线", "非线") for s in (left, right)]
    page = han_page(document, left, covered=fault == "covered", duplicate=fault == "duplicate")
    if fault != "single":
        page.insert_text((40, 149), right, fontname="Han", fontsize=13)
    original = left if fault == "single" else left + "\n" + right
    raw = original.replace("切线", "线性").replace("非线", "线性")
    value, edits = align_transcript(page, raw, {})
    if fault == "none":
        assert value == original and [e["kind"] for e in edits] == ["repeated_ink_term"] * 2
    else:
        assert value == raw and not edits


@pytest.mark.parametrize("mode", ["normal", "problem", "mixed", "separate", "hidden", "ambiguous"])
def test_step_annotations_require_aligned_answer_rows(document, mode):
    page = han_page(document, "解答分步")
    for y, letters, num in [
        (103, "由已知条件", "3"),
        (141, "根据所求结果", "5"),
        (179, "综上可以得到", "8"),
    ]:
        page.insert_text((50, y), letters, fontname="Han", fontsize=12)
        page.insert_text((270, y), "………" + num + "分", fontname="Han", fontsize=12)
    if mode == "hidden":
        page.draw_rect((269, 125, 336, 145), color=None, fill=(1, 1, 1))
    s = "由已知条件 ………3分\n根据所求结果\n综上可以得到 ………8分"
    if mode == "mixed":
        s = s.replace("根据所求结果", "完全不同的内容")
    if mode == "separate":
        s = s.replace("根据所求结果", "根据所求结果\n……5分")
    if mode == "ambiguous":
        s = s.replace("根据所求结果", "根据所求结果\n根据所求结果")
    fixed, edits = align_transcript(page, s, {}, answer_page=mode != "problem")
    if mode == "normal":
        assert fixed == s.replace("根据所求结果", "根据所求结果 ………5分")
        assert [e["kind"] for e in edits] == ["score_annotation"]
        assert align_transcript(page, fixed, {}, answer_page=True) == (fixed, [])
    else:
        assert fixed == s and not edits


def test_nested_empty_escape_only_before_known_command_within_math():
    from mathbank.import_formula_review import restore_math_escapes

    raw = r"$z\( \)in(3,+\( \)infty), k\( \)geqslant 2$"
    assert restore_math_escapes(raw) == r"$z\in(3,+\infty), k\geqslant 2$"
    assert restore_math_escapes(r"$p=m\alpha\(m\in\mathbb{Z})$") == r"$p=m\alpha(m\in\mathbb{Z})$"
    for safe in [r"正文 \( \)in", r"$z\( \)inner$", r"$z\(x\)in$", r"$\text{a\( \)ln}$"]:
        assert restore_math_escapes(safe) == safe


@pytest.mark.parametrize("case", ["printed", "short", "math", "real_dash", "repeated", "covered"])
def test_dash_between_chinese_chars_requires_a_whole_verified_han_run(document, case):
    native = "现在可以得到唯一正确结论。"
    if case == "short":
        native = "唯一结论"
    if case == "real_dash":
        native = native.replace("一", "－")
    page = han_page(document, native, covered=case == "covered", duplicate=case == "repeated")
    text = native.replace("一", "－")
    if case == "math":
        text = text.replace("－", "$-$")
    fixed, edits = align_transcript(page, text, {})
    if case == "printed":
        assert fixed == native and [r["kind"] for r in edits] == ["horizontal_glyph"]
    else:
        assert fixed == text and not edits


def test_score_line_veto_checks_original_number_and_page_before_model_revision():
    from mathbank.pdf_source_verify import _keeps_aligned_math

    row = "所以代入后可得正确结论。………5分"
    body = dict(content="题干", answer_markdown="由此知道\n" + row)
    item = dict(source_pages=[3], original=body, output=body)
    report = dict(
        pdf_transcript_alignment=[dict(page_number=3, line_sha256=hashlib.sha256(row.encode()).hexdigest())]
    )
    assert not _keeps_aligned_math(item, dict(body, answer_markdown=row.replace("5", "8")), report)
    assert _keeps_aligned_math(item, dict(body, answer_markdown="解：\n" + row), report)
