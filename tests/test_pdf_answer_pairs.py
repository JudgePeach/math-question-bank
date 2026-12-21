"""Offline, synthetic PDF cards with disjoint keys, solutions and OCR damage."""
import pytest

from mathbank.content_locks import lock_visible_math, reconcile_visible_math
from mathbank.import_formula_review import restore_math_escapes
from mathbank.pdf_answer_pairs import check_answer_pairs
from mathbank.pdf_fidelity import audit_pdf_cards
from mathbank.pdf_hybrid_request import SourceHybridResult, _keep_paired_drafts

STEMS = [
    "已知一元方程的根，求实数甲。",
    "已知两个不同的正整数，求乙。",
    "若边长为一，则面积为\\fillin。",
    "若边长为二，则面积为\\fillin。",
]
ANSWERS = ["B", "C", "$1$", "$4$"]
DETAILS = ["由所给方程直接求解，选 B。", "代入两个正整数可得，选 C。",
           "边长的平方为 $1$。", "边长的平方为 $4$。"]


def fixture(change=lambda s: s):
    source = "\n".join(f"{i}. {stem}" for i, stem in enumerate(STEMS, 1))
    source += "\n参考答案与解析\n一、单项选择题（共10分）\n1. B　2. C\n二、填空题（共10分）\n3. $1$　4. $4$\n客观题简析\n"
    source += "\n".join(f"{i}. {detail}" for i, detail in enumerate(DETAILS, 1))
    source = change(source)
    cards = [dict(content=stem, answer_markdown=key+"\n\n"+detail,
                  question_type="single_choice" if i < 2 else "fill_in_blank")
             for i, (stem, key, detail) in enumerate(zip(STEMS, ANSWERS, DETAILS))]
    d = reconcile_visible_math(cards, lock_visible_math(source, "test")[1], source)
    pages = [dict(page_number=1, markdown=source, origin="joint_vision", figures=[])]
    return cards, source, d, pages, [1]


def test_validate_both_answer_ranges_without_synthetic_source_matches():
    cards, source, d, pages, numbers = fixture()
    matches = list(d["source_matches"])
    check_answer_pairs(cards, source, d, pages, numbers)
    pairs = d["pdf_answer_pairs"]["pairs"]
    assert len(pairs) == 4 and not d["unmatched_source"] and matches == d["source_matches"]
    for i, pair in enumerate(pairs):
        assert source[slice(*pair["key_range"])] == ANSWERS[i]
        assert source[slice(*pair["solution_range"])] == DETAILS[i]
    audit_pdf_cards(cards, d, pages)
    assert d["pdf_card_audit"]["located_answers"] == 4


def test_recover_only_missing_prefix_and_keep_conflict():
    args = fixture()
    cards, _, d, *_ = args
    cards[0]["answer_markdown"] = DETAILS[0]
    cards[1]["answer_markdown"] = "A\n\n"+DETAILS[1]
    check_answer_pairs(*args)
    assert cards[0]["answer_markdown"] == "B\n\n"+DETAILS[0]
    assert cards[1]["answer_markdown"].startswith("A")
    assert d["pdf_answer_pairs"]["conflicts"] == [2]
    assert cards[1]["source_review"]["required"] and d["unmatched_source"]


@pytest.mark.parametrize("change", [
    lambda s: s.replace("2. C", "1. C"),
    lambda s: s.replace("2. C", "2. C 另附条件"),
    lambda s: s.replace("客观题简析", "客观题简析\n客观题简析"),
    lambda s: s.replace("4. 边长", "2. 边长"),
    lambda s: "```\n"+s+"\n```",
])
def test_roster_ambiguity_cannot_certify(change):
    args = fixture(change)
    check_answer_pairs(*args)
    assert "pdf_answer_pairs" not in args[2]


def test_changed_page_and_competing_match_do_not_recover_answer():
    args = fixture()
    args[0][0]["answer_markdown"] = DETAILS[0]
    args[2]["source_matches"].append(dict(args[2]["source_matches"][0]))
    check_answer_pairs(*args)
    assert args[0][0]["answer_markdown"] == DETAILS[0]
    args = fixture()
    args[3][0]["markdown"] += "changed"
    check_answer_pairs(*args)
    assert "pdf_answer_pairs" not in args[2]


def test_escaped_cases_only_with_matching_end_inside_math():
    raw = "$\x08egin{cases}x=1,\\\\ y=2.\n\\end{cases}$"
    assert restore_math_escapes(raw) == raw.replace("\x08", r"\b")
    for s in (raw.strip("$"), "`"+raw+"`", raw.replace("end{cases}", "end{array}"), raw[:-1]):
        assert restore_math_escapes(s) == s
    assert restore_math_escapes("$n \ne 0$") == "$n \ne 0$"


def test_final_audit_requires_correct_number_and_embedded_image():
    cards, source, d, pages, _ = fixture()
    url = "/static/uploads/tmp/p.png"
    pages[0]["figures"] = [dict(attached=True, image_path=url)]
    cards[0].update(image_paths=[url], pdf_source_figures=[dict(image_path=url)])
    d["pdf_numbered_exam"] = {"paired_questions": 4}
    cards[-1]["answer_markdown"] = ""
    d["source_matches"].append(dict(question_index=0, field="answer_markdown", source_number=4))
    audit_pdf_cards(cards, d, pages)
    result = d["pdf_card_audit"]
    assert result["unreferenced_figures"] == 1
    assert {i["code"] for i in result["issues"]} == {"figure_reference", "answer_number", "missing_answer"}


@pytest.mark.parametrize("risk", ["ok", "figure", "combined", "untrusted", "changed"])
def test_scoped_failure_preserves_only_isolated_pairs(risk):
    question = dict(id="b", source_number=2, content="求未知量。", answer_markdown="解答乙。",
                    raw_answer="2． 解答乙。", explicit_question_type="detailed_answer",
                    source_range=[10, 15], answer_source_range=[40, 50])
    original = dict(id="a", content="甲", answer_markdown="解答甲。")
    report = {"failed_group_ids": ["failed"]}
    group = dict(id="failed", route="split", question_ids=["b"], figure_ids=[],
                 reasons=["pdf_snapshot_page_requires_review"], owned_ranges=[[10, 15], [40, 50]])
    plan = {"_inspection": {"eligible": True, "questions": [original, question]},
            "_source_pages": [{"transcribed_markdown": "raw"}], "groups": [dict(id="ok", route="metadata"), group]}
    result = SourceHybridResult([dict(original)], frozenset({0}), True)
    if risk == "figure":
        group["figure_ids"].append("x")
    elif risk == "combined":
        group["question_ids"].append("c")
    elif risk == "untrusted":
        plan["_source_pages"] = [{}]
    elif risk == "changed":
        result.questions[0]["content"] = "另题"
    out = _keep_paired_drafts(plan, result, report)
    if risk == "ok":
        assert out.partial and len(out.questions) == 2 and out.questions[1]["source_review"]["required"]
        assert out.questions[0] is result.questions[0] and report["paired_draft_numbers"] == [2]
    else:
        assert out is result


def test_administrative_sentences_and_numbered_answer_appendix_are_not_stems():
    from mathbank.content_locks import _source_parts
    source = """注意事项：
1. 答题前，请将自己的学校、姓名等填写在答题卡上。
2. 回答选择题时，选出每小题答案后，用 2B 铅笔把答题卡上对应题目的答案标号涂黑。
3. 回答非选择题时，将答案写在答题卡上。
一、解答题
1. 请计算 $x$。
数学参考答案及多维细目表
1. 解：由条件求得 $x=2$。
## 多维细目表
\\begin{tabular}{c}题型\\end{tabular}"""
    parts = _source_parts(source, [])
    assert [p.number for p in parts if p.field == "content"] == [1]
    answers = [p for p in parts if p.field == "answer_markdown"]
    assert len(answers) == 1 and "细目表" not in answers[0].text
    assert "答题前" not in next(p.text for p in parts if p.field == "content")
    extra = source.replace("学校、姓名等填写在答题卡上。", "学校、姓名等填写在答题卡上。已知 $a=1$。")
    assert any("已知" in p.text and p.field == "content" for p in _source_parts(extra, []))


@pytest.mark.parametrize("variant", ["complete", "duplicate", "conflict", "image", "wrong_stem", "bare", "code"])
def test_four_nonempty_choices_can_still_be_truncated(variant):
    from mathbank.pdf_fidelity import enforce_source_fields
    stem = "已知不同两点的坐标，判断下列结论。"
    env = "\n\\begin{choices}\n\\item $x=2$\n\\item $y=3$\n\\item $M$ 在第二象限内\n\\item $N$ 的横坐标为 $-3$\n\\end{choices}"
    source = "1. "+stem+env
    output = stem+env.replace(" 在第二象限内", "").replace(" 的横坐标为 $-3$", "")
    if variant == "duplicate":
        source += "\n2. "+stem+env
    if variant == "conflict":
        output = output.replace("$M$", "$P$")
    if variant == "wrong_stem":
        output = output.replace("不同", "相同")
    if variant == "image":
        source = source.replace("横坐标", "![图](/static/uploads/a.png)横坐标")
    if variant == "bare":
        output = output.replace("$M$", "M")
    if variant == "code":
        source = "```tex\n"+source+"\n```"
    card = dict(content=output, question_type="multi_choice")
    report = enforce_source_fields([card], source, {"pages": []})
    if variant == "complete":
        assert card["content"] == stem+env
        assert report["choice_tails_restored"][0]["options"] == ["C", "D"]
        assert not any(enforce_source_fields([card], source, {"pages": []}).values())
    else:
        assert card["content"] == output


def test_backspace_choice_list_requires_balanced_visible_environment():
    raw = "\x08egin{choices}\n\\item $a$\n\\item $b$\n\\item $c$\n\\item $d$\n\\end{choices}"
    assert restore_math_escapes(raw) == raw.replace("\x08", r"\b")
    for s in (raw[:-3], "```\n"+raw+"\n```", raw.replace("end{choices}", "end{cases}")):
        assert restore_math_escapes(s) == s
    assert restore_math_escapes("共 $\text{3}$ 题") == r"共 $\text{3}$ 题"


@pytest.mark.parametrize("variation", ["same", "different", "position", "figure", "short", "unrelated"])
def test_only_identical_footer_rasters_are_grouped(variation):
    import pymupdf
    from mathbank.pdf_import_figures import group_repeated_margin_warning
    doc = pymupdf.open()
    warning = "原生位图被判为非配图，请对照本页确认没有遗漏图片。"
    layout = {"pages": [], "issues": [], "diagnostics": {}}
    joints = {}
    for i in range(3 if variation == "short" else 4):
        page = doc.new_page(width=500, height=500)
        pix = pymupdf.Pixmap(pymupdf.csRGB, (0, 0, 100, 20), False)
        pix.clear_with(125 if i == 3 and variation == "different" else 60)
        page.insert_image(pymupdf.Rect(385, 470, 485, 490), pixmap=pix)
        candidate = {"id": str(i), "type": "raster", "bbox": [770, 940, 970, 980]}
        if i == 2 and variation == "position":
            candidate["bbox"][0] = 772
        layout["pages"].append({"page_index": i, "status": "checked", "warnings": [warning],
                                "candidates": [candidate], "figures": []})
        layout["issues"].append({"page_index": i, "reason": warning})
        joints[i] = {"layout": {"ignored_candidates": [{"id": str(i), "reason": "decoration"}]}}
    if variation == "figure":
        layout["pages"][0]["figures"].append({"candidate_ids": ["0"]})
    if variation == "unrelated":
        layout["issues"][0]["reason"] = "其他警告"
    group_repeated_margin_warning(layout, doc, joints, lambda: None)
    assert bool(layout["issues"]) == (variation != "same")
    if variation == "same":
        assert len(layout["diagnostics"]["notes"]) == 1
    doc.close()


def test_coordinate_cases_restore_only_paired_missing_row_separators():
    raw = r"$\begin{cases}x_{3}=1,\y_{3}=0,\z_{3}=\dfrac{u^2-1}{2u},\end{cases}$"
    correct = raw.replace(r",\y", r",\\y").replace(r",\z", r",\\z")
    assert restore_math_escapes(raw) == correct
    assert restore_math_escapes(correct) == correct
    for other in (raw.replace("y_{3}", "y_{4}"), raw.replace("z_{3}", "cos"), raw.replace("1,", "1"),
                  raw.replace("{2u}", "{2u"), "`"+raw+"`", raw.replace("cases", "matrix")):
        assert restore_math_escapes(other) == other
