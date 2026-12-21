
from copy import deepcopy

import pymupdf as fitz
import pytest

from mathbank.pdf_fidelity import (
    clean_empty_fraction_wrappers, enforce_source_fields, protect_choice_grids, protect_pdf_card_text,
)
from mathbank.pdf_inspector_helper import _has_math_formula_loss
from mathbank.pdf_raster_guard import _clean_local_graph_frame


def _transcribed_pages(*texts):
    return [{"page_number": i, "origin": "joint_vision", "figures": [],
             "markdown": f"<!-- MATHBANK_PDF_PAGE:{i} -->\n{text}"}
            for i, text in enumerate(texts, 1)]


def test_pdf_card_repairs_are_bound_to_original_fields_across_physical_pages():
    from mathbank.content_locks import lock_visible_math, reconcile_visible_math
    from mathbank.pdf_source_verify import _source_baseline

    first = "（7）（本小题12分）\n求棱柱侧面与底面的夹角。"
    heading = "（8）（本小题13分）"
    footer = "第1页/共4页"
    body = "已知椭圆的离心率为 $e$，求长轴长度。"
    left = "![插图](/static/uploads/tmp/one.png)"
    right = "![插图](/static/uploads/tmp/two.png)"
    step = "建立空间坐标系 $O-xyz$，有 $PQ // y$ 轴。"
    answer = "解：根据棱柱的性质。\n" + left + "\n" + step + "\n" + right
    pages = _transcribed_pages(first + "\n" + heading + "\n" + footer, body,
        "（7）（本小题12分）\n" + answer + "\n第3页/共4页", "因此夹角为 $45^\\circ$。")
    source = _source_baseline(pages, [1, 2, 3, 4])["markdown"]
    damaged = answer.replace(" 轴。", "。") + "\n因此夹角为 $45^\\circ$。"
    cards = [{"content": first, "answer_markdown": damaged},
             {"content": heading + "\n\n第 1 页 ／ 共 4 页\n\n" + body, "answer_markdown": ""}]
    diagnostics = reconcile_visible_math(cards, lock_visible_math(source, "test")[1], source)
    frozen = deepcopy((pages, diagnostics["source_matches"]))
    protect_pdf_card_text(cards, source, diagnostics, pages, [1, 2, 3, 4])
    assert cards[0]["answer_markdown"] == damaged.replace("$PQ // y$。", "$PQ // y$轴。")
    assert cards[1]["content"] == heading + "\n\n" + body
    assert frozen == (pages, diagnostics["source_matches"])
    assert len(diagnostics["pdf_card_text_repairs"]) == 2
    before = deepcopy((cards, diagnostics))
    protect_pdf_card_text(cards, source, diagnostics, pages, [1, 2, 3, 4])
    assert before == (cards, diagnostics)


@pytest.mark.parametrize("text", [
    "题干\n第1页/共4页\n下面仍有正文。",
    "题干\n第2页/共4页", "题干\n第1页/共0页", "题干\n折到第1页/共4页",
    "题干\n$$\n第1页/共4页\n$$", "题干\n```\n第1页/共4页\n```",
    "题干\n第1页/共4页\n第1页/共4页", "题干\n\\begin{tabular}{c}\n第1页/共4页",
    "题干\n第1页/共4页的概率是多少？", "题干\n第1页",
])
def test_pdf_footer_requires_standalone_unique_page_tail(text):
    pages = _transcribed_pages(text)
    cards = [{"content": text}]
    proof = {"source_matches": [{"question_index": 0, "field": "content", "source_number": 9,
              "source_start": 1, "source_end": len(text)+1, "source_excerpt": text}]}
    protect_pdf_card_text(cards, "\n" + text, proof, pages, [1])
    assert cards == [{"content": text}]
    assert "pdf_card_text_repairs" not in proof


@pytest.mark.parametrize(("source", "candidate", "fixed"), [
    (r"直线平行于 $x$ 轴。", r"直线平行于 $x$。", r"直线平行于 $x$轴。"),
    (r"以 \(Oz\) 轴为旋转轴。", r"以 \(Oz\) 为旋转轴。", r"以 \(Oz\) 轴为旋转轴。"),
    (r"过 $P$ 作垂线交 $z$ 轴，设交点为 $M$。", r"过 $P$ 作垂线交 $z$，设交点为 $M$。",
     r"过 $P$ 作垂线交 $z$轴，设交点为 $M$。"),
    (r"直线平行于 $y$ 轴。", r"直线平行于 $x$。", None),
    (r"平行于 $x$ 轴。", r"垂直于 $x$。", None),
    (r"只给出 $x$。", r"只给出 $x$。", None),
    (r"给定 $x$轴。", r"给定 $x$轴。", None),
    (r"读作 `$x$轴。`", r"读作 `$x$。`", None),
    (r"（9）（本题10分）连结 $Ox$轴。", r"（8）（本题10分）连结 $Ox$。", None),
])
def test_axis_is_only_restored_from_same_formula_and_otherwise_unchanged_body(source, candidate, fixed):
    from mathbank.pdf_fidelity import _restore_axis_label
    assert _restore_axis_label(source, candidate, 9) == (fixed or candidate)


def test_equivalent_scored_headers_share_receipt_without_consuming_real_numbers():
    from mathbank.content_locks import lock_visible_math, reconcile_visible_math
    source = "（7）（本小题 12 分）\n求 $12$ 的平方。\n（7）（本小题 $12$ 分）\n解：得 $144$。"
    locks = lock_visible_math(source, "test")[1]
    assert [entry.original for entry in locks] == ["$12$", "$144$"]
    cards = [{"content": "求 $12$ 的平方。", "answer_markdown": "解：得 $144$。"}]
    report = reconcile_visible_math(cards, locks, source)
    assert [(m["source_number"], m["field"]) for m in report["source_matches"]] == [
        (7, "content"), (7, "answer_markdown")]
    assert not report["source_review_count"]
    for value in ("$12+1$", "$x$", "$12.0$"):
        assert lock_visible_math("（7）（本小题 " + value + " 分）", "test")[1][0].original == value


@pytest.mark.parametrize("damage", ["competing", "different_page", "changed", "truncated", "wrong_owner"])
def test_pdf_card_repairs_abstain_on_unproven_source(damage):
    source = "\n5. 过点 $P$ 作垂线交于 $x$轴。\n第1页/共3页"
    pages = _transcribed_pages(source[1:])
    match = {"source_start": 1, "source_end": len(source), "field": "content", "question_index": 0,
             "source_number": 5, "source_excerpt": source[1:]}
    report = {"source_matches": [match]}
    card = {"content": source[1:].replace("轴", "")}
    if damage == "competing":
        report["source_matches"].append({**match, "question_index": 1})
    if damage == "different_page":
        pages[0]["page_number"] = 2
    if damage == "changed":
        match["source_excerpt"] += "另一个条件"
    if damage == "truncated":
        pages[0]["truncated"] = True
    if damage == "wrong_owner":
        card["content"] = card["content"].replace("5.", "8.")
    before = deepcopy(card)
    protect_pdf_card_text([card], source, report, pages, [1])
    assert card == before and "pdf_card_text_repairs" not in report


def test_nested_empty_fraction_unwraps_only_complete_operand():
    original = r'$\tan(\alpha+\beta)=\dfrac{\frac{2+3}{1-2\cdot3}}{}=-1$'
    expected = r'$\tan(\alpha+\beta)=\frac{2+3}{1-2\cdot3}=-1$'
    assert clean_empty_fraction_wrappers(original) == (expected, 1, 0)
    invalid = r'$\frac{x+1}{}$'
    assert clean_empty_fraction_wrappers(invalid) == (invalid, 0, 1)
    fenced = '~~~latex\n' + original + '\n~~~'
    assert clean_empty_fraction_wrappers(fenced) == (fenced, 0, 0)


def test_corrupt_option_table_with_floating_labels_uses_visual_route():
    document = '|1. A. B. C.|一、选择 下列关于|函数|\n|---|---|---|\n|D.|||\n||内容|'
    assert _has_math_formula_loss(document)
    assert not _has_math_formula_loss(document.replace('|D.|||', '|D.|22||'))


def test_original_inline_answer_and_its_distinct_solution_are_preserved():
    original = '4. 已知函数对其定义域内任意的实数满足以下条件。\n\n【答案】 1\n\n【解析】 分段结论不等于答案栏。\n\n【标注】解析法'
    edited = {'content': '已知函数对其定义域内任意的实数满足以下条件。', 'answer_markdown': '【答案】 分段结论'}
    assert enforce_source_fields([edited], original, {'pages': []})['answer_blocks_restored'] == 1
    assert edited['answer_markdown'] == '【答案】 1\n\n【解析】 分段结论不等于答案栏。'
    unrelated = {'content': '设两条直线相交，计算所夹的锐角。', 'answer_markdown': '保留旧值'}
    enforce_source_fields([unrelated], original, {'pages': []})
    assert unrelated['answer_markdown'] == '保留旧值'
    assert enforce_source_fields([edited, dict(edited)], original, {'pages': []})['answer_blocks_restored'] == 0


def test_stroked_table_stays_in_its_actual_option_if_splitter_omits_it():
    stem = '下列关于变量之间的关系符合函数定义的是'
    source = '1. ' + stem + '。\n' + r'\begin{choices}' + '\n' + r'\item 1 \item 2 \item 3 \item 错版表格' + '\n' + r'\end{choices}'
    layout = {'pages': [{'page_index': 0, 'figures': [], 'candidates': [1]}], 'page_texts': [source]}
    with fitz.open() as document:
        page = document.new_page(width=595, height=800)
        page.insert_text((30, 80), '1.', fontsize=12)
        page.insert_text((47, 80), stem, fontname='china-s', fontsize=12)
        page.insert_text((48, 180), 'D.', fontsize=12)
        for row in range(2):
            for col in range(3):
                x, y = 60 + 60 * col, 170 + 23 * row
                page.draw_rect((x, y, x+60, y+23), width=0.5)
        protect_choice_grids(layout, document, crop=lambda page, box, id: '/static/uploads/tmp/x.png',
                             check_cancelled=lambda: None)
    assert '![选项表格](/static/uploads/tmp/x.png)' in layout['page_texts'][0]
    assert layout['pages'][0]['figures'][0]['option'] == 'D'
    cards = [{'content': stem + '\nA.   1\nB.    2\nC.    3\nD.    错版表格'}]
    assert enforce_source_fields(cards, layout['page_texts'][0], layout)['choice_tables_restored'] == 1
    assert 'D.     ![选项表格]' in cards[0]['content'] or (
        cards[0]['content'].splitlines()[-1].startswith('D.') and '/static/uploads/tmp/x.png' in cards[0]['content'])
    assert 'C.    3' in cards[0]['content']


def test_unique_scanned_graph_reframes_only_with_no_neighbor_content_loss():
    graph = {'bbox': (390, 195, 620, 274), 'labels': 5, 'core_bbox': (393, 200, 590, 272)}
    original = (370, 205, 600, 310)
    evidence = {'figures': [graph], 'large_components': 1,
                'text_rows': [(100, 288, 823, 302)], 'significant_components': [graph['core_bbox']]}
    assert _clean_local_graph_frame(evidence, original, allow_relocation=False) == graph
    evidence['significant_components'].append((450, 285, 500, 310))
    assert _clean_local_graph_frame(evidence, original, allow_relocation=False) is None


def test_number_only_page_requires_ink_free_body_outside_owned_footer():
    from mathbank.pdf_blank_pages import is_confirmed_number_only_page

    with fitz.open() as document:
        page = document.new_page(width=595, height=800)
        page.draw_rect((0, 0, 595, 25), color=None, fill=(.91, .95, .99))
        page.insert_text((294, 780), "1", fontsize=12)
        assert is_confirmed_number_only_page(page)
        page.draw_line((25, 460), (65, 460), color=(.95, .95, .95))
        assert not is_confirmed_number_only_page(page)


def test_right_axis_unit_keeps_adjacent_glyph_but_not_prose_below():
    from mathbank.pdf_raster_guard import _right_label_continuation

    core = (360, 260, 542, 354)
    near = [(551, 316, 567, 331)]
    continuation = (568, 317, 582, 331)
    unrelated = (568, 370, 589, 390)
    assert _right_label_continuation(near, [*near, continuation, unrelated], core, 14) == [
        *near, continuation,
    ]


def test_proven_graph_unit_can_extend_the_side_without_consuming_prose():
    from mathbank.pdf_raster_guard import _clean_local_graph_frame

    graph = {"bbox": (389, 194, 635, 274), "labels": 6, "core_bbox": (391, 200, 589, 272)}
    old = (393, 206, 598, 313)
    evidence = {"figures": [graph], "large_components": 1,
                "text_rows": [(104, 286, 823, 300)], "significant_components": [graph["core_bbox"]]}
    assert _clean_local_graph_frame(evidence, old, allow_relocation=False) == graph


def test_dropped_choice_set_is_restored_only_with_exact_unique_stem():
    stem = r"已知半径为 1，所求为 $x+\dfrac{1}{a_n}$"
    options = (
        r"\begin{choices}" "\n" r"\item $1$" "\n" r"\item $2$" "\n"
        r"\item $3$" "\n" r"\item $\dfrac{8\pi}{3}$" "\n" r"\end{choices}"
    )
    source = "7. " + stem + "\n" + options
    candidate = {"question_type": "single_choice", "content": stem.replace(r"\dfrac", r"\frac")}
    other = {"question_type": "single_choice", "content": candidate["content"].replace("半径为 1", "半径为 2")}
    report = enforce_source_fields([candidate, other], source, {"pages": []})
    assert report["choice_blocks_restored"] == 1 and candidate["content"].endswith(options)
    assert r"\begin{choices}" not in other["content"]
    # A second source stem with a different option set is ambiguous.
    duplicate = source + "\n\n" + "8. " + stem + "\n" + options.replace(r"\dfrac{8\pi}{3}", r"\dfrac{9\pi}{3}")
    candidate["content"] = stem
    assert not enforce_source_fields([candidate], duplicate, {"pages": []}).get("choice_blocks_restored")
