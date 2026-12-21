"""Stable per-question contracts for the active Word and PDF upload paths."""
from copy import deepcopy
import json
from types import SimpleNamespace

import pytest

from mathbank import document_classification as classify
from mathbank.ai_knowledge_points import annotate_ai_knowledge_points
from mathbank.content_locks import lock_visible_math, reconcile_visible_math
from mathbank.document_questions import restore_source_anchors
from mathbank.docx_helper import _new_diagnostics
from mathbank.import_classification import normalize_import_classifications
from mathbank.import_formula_review import has_formula_gap, restore_math_escapes
from mathbank.source_metadata import prepare_word_source_metadata
from mathbank.task_manager import TaskCancelled


@pytest.mark.parametrize("wire,expected", [
    ("$AB\bot CD$", r"$AB\bot CD$"),
    ("在$\triangle ABC$中，求$\theta$。", r"在$\triangle ABC$中，求$\theta$。"),
    (r"$BC=\\sqrt{2}$", r"$BC=\sqrt{2}$"),
    ("$y=\frac{x}{2}$", r"$y=\frac{x}{2}$"),
    (r"$\begin{matrix}x\\sqrt\end{matrix}$", r"$\begin{matrix}x\\sqrt\end{matrix}$"),
    (r"$\text{\\sqrt}$", r"$\text{\\sqrt}$"),
    ("普通\t文字\nnext \bback", "普通\t文字\nnext \bback"),
])
def test_restore_only_visible_complete_math_commands(wire, expected):
    assert restore_math_escapes(wire) == expected
    assert restore_math_escapes(expected) == expected


@pytest.mark.parametrize("raw", ["[公式待核对]", r"$\dfrac{a}{}$", "已知 $x\uf0dc y$。",
                                 "$x\ufffd y$", r"$\frac{\(x\)}2$", "$X\triangle ABC$"])
def test_visible_unknowns_and_missing_operands_are_not_silent(raw):
    assert has_formula_gap(raw)
    assert not has_formula_gap("源码示例 " + chr(96) + raw + chr(96))


def test_paper_furniture_does_not_become_an_option_or_question():
    source = (
        "2026学年第一学期期末考试\n高一数学试卷\n考生须知：\n"
        "\\textbf{1}\\textbf{．本卷共4页满分150分，考试时间120分钟．}\n"
        "一 单项选择题\n1. 计算 $1+1$。\nA. 1 B. 2 C. 3 D. 4\n"
        "第 1 页 共 2 页\n获取最新试卷及全解析可关注公众号：示例数学\n"
        "## 二　填空题：本题共 $1$ 小题，每小题 $5$ 分，共 $5$ 分。\n"
        "2. 已知 $x=3$，则 $x^2=$ ____。\n"
        "\\textbf{三}\\textbf{､}\\textbf{解答题}\n3.（10分）已知函数 $f(x)=x$，求 $f(1)$。\n"
        "参考答案与解析\n1. B\n2. 9\n3. 代入得 $1$。\n"
    )
    plan = prepare_word_source_metadata(source, _new_diagnostics())
    assert plan["eligible"], plan["fallback_reasons"]
    assert plan["source"] == source
    assert [q["explicit_question_type"] for q in plan["questions"]] == [
        "single_choice", "fill_in_blank", "detailed_answer"]
    first, second, third = plan["questions"]
    assert first["content"].endswith("\\item 4\n\\end{choices}")
    assert "填空题" not in first["content"] and "解答题" not in second["content"]
    assert third["content"].startswith("已知函数") and third["answer_markdown"] == "代入得 $1$。"
    assert [q["source_number"] for q in plan["questions"]] == [1, 2, 3]


@pytest.mark.parametrize("extra", ["均满足 $a>0$", "、有一个未知数", "，共用下图", "，设参数为3", "，设$x=0$"])
def test_count_and_score_do_not_hide_a_shared_condition(extra):
    text = "一、解答题：本题共 $2$ 小题，共 $8$ 分" + extra + "\n1. 求 $x$。\n2. 求 $y$。"
    plan = prepare_word_source_metadata(text, _new_diagnostics())
    assert not plan["eligible"] and plan["source"] == text
    assert {lock.original for lock in lock_visible_math(text, "risk")[1]} >= {"$2$", "$8$", "$x$", "$y$"}


def test_repeated_local_solution_step_must_be_literal_and_in_same_answer():
    claim = "本次得到 $x<1$ ，与条件矛盾，舍去；"
    source = "1. 求 $x$。\n【答案】" + claim + "\n同上，" + claim
    plan = prepare_word_source_metadata(source, _new_diagnostics())
    assert plan["eligible"]
    assert plan["questions"][0]["answer_markdown"].count(claim) == 2
    other = "1. 求 $x$。\n【答案】" + claim + "\n2. 求 $x$。\n【答案】同上，" + claim
    assert not prepare_word_source_metadata(other, _new_diagnostics())["eligible"]


@pytest.mark.parametrize("field", ["content", "answer_markdown"])
def test_lost_image_is_inserted_into_its_exact_source_field(field):
    uri = "/static/uploads/tmp/word_task_92.png"
    stem, answer = "观察图中三角形，求边长 $x$。", "由勾股定理可知 $x=5$。"
    q = {"content": stem, "answer_markdown": answer}
    full = {**q, field: q[field] + "\n![](" + uri + ")"}
    source = "1. " + full["content"] + "\n【答案】" + full["answer_markdown"]
    report = reconcile_visible_math([q], lock_visible_math(source, "paper")[1], source)
    assert q["source_review"]["required"]
    restore_source_anchors([q], source, report, [uri])
    assert q[field] == full[field] and q["referenced_images"] == [uri]
    assert "source_review" not in q and report["source_review_count"] == 0
    assert report["restored_image_anchors"][0]["fields"] == [field]


def test_scored_headings_bind_separate_solutions_and_recover_only_missing_figure():
    first = "/static/uploads/tmp/pdf_figure_a.png"
    second = "/static/uploads/tmp/pdf_figure_b.png"
    one, two = "![插图](" + first + ")", "![插图](" + second + ")"
    stem = "已知棱柱，求证两条直线垂直。\n（1）求长度。\n（2）计算夹角。"
    next_stem = "求椭圆的离心率以及直线的斜率。"
    solution = "（Ⅰ）连接顶点。\n" + one + "\n（Ⅱ）建立坐标系。\n" + two + "\n得证。"
    source = ("（11）（本小题 12 分）\n" + stem + "\n(12)（本小题13分）\n\n" + next_stem
              + "\n（11）（本小题12分）\n解：" + solution
              + "\n(12)(本小题13分)\n解：由椭圆方程得结论。")
    qs = [{"content": stem, "answer_markdown": solution.replace(two, "")},
          {"content": next_stem, "answer_markdown": "由椭圆方程得结论。"}]
    report = reconcile_visible_math(qs, lock_visible_math(source, "paper")[1], source)
    assert {(r["question_index"], r["field"], r["source_number"]) for r in report["source_matches"]} == {
        (i, field, i+11) for i in range(2) for field in ("content", "answer_markdown")}
    restore_source_anchors(qs, source, report, [first, second])
    assert qs[0]["answer_markdown"] == solution and qs[0]["referenced_images"] == [first, second]
    assert report["source_review_count"] == 0


@pytest.mark.parametrize("case", ["unregistered", "different_text", "second_owner", "repeated_source", "foreign"])
def test_never_reassign_images_by_file_order_or_a_shared_url(case):
    url = "/static/uploads/tmp/word_task_11.png"
    body = "根据图中函数图象的对称性确定 $x$ 的范围。"
    source = "1. " + body + "\n![](" + url + ")"
    qs = [{"content": body, "answer_markdown": ""}]
    if case == "different_text":
        qs[0]["content"] = body.replace("$x$", "$y$")
    if case == "second_owner":
        qs.append({"content": "无关题目。\n![](" + url + ")", "answer_markdown": ""})
    if case == "repeated_source":
        source += "\n2. 第二题。\n![](" + url + ")"
    if case == "foreign":
        qs[0]["content"] += "\n![](/static/uploads/tmp/other.png)"
    report = reconcile_visible_math(qs, lock_visible_math(source, "paper")[1], source)
    before = deepcopy(qs)
    restore_source_anchors(qs, source, report, [] if case == "unregistered" else [url])
    assert qs == before


TREE = {"必修一": {"1. 集合": ["1.1 集合的概念"], "2. 函数": ["2.1 函数的概念"]}}
BODY = "已知集合 $A$ 有三个元素，求其子集数目。"


def _cards():
    data = [dict(content=BODY, answer_markdown="", question_type="detailed_answer", difficulty="normal",
                 category_compulsory="必修一", category_chapter="1. 集合", category_knowledge="不在目录"),
            dict(content="求函数的定义域。", answer_markdown="", question_type="detailed_answer", difficulty="normal",
                 category_compulsory="必修一", category_chapter="2. 函数", category_knowledge="2.1 函数的概念")]
    normalize_import_classifications(data, TREE)
    return data


@pytest.mark.parametrize("mode", ["ok", "wrong_parent", "extra", "duplicate", "foreign_id", "edited", "unknown",
                                  "disabled", "cancel", "bad_evidence", "untrusted_review", "catalog_changed"])
def test_one_scoped_placement_request_or_safe_abstention(mode, monkeypatch):
    cards = _cards()
    if mode == "untrusted_review":
        cards = json.loads(json.dumps(cards))
    saved = deepcopy(cards)
    diagnostics, calls = {}, []
    tree = deepcopy(TREE)
    monkeypatch.setenv("PREFER_PARSE_MODEL", "SILICONFLOW/deepseek-ai/DeepSeek-V4.1-Flash")
    monkeypatch.setenv("SILICONFLOW_API_KEY", "not-a-real-key")

    def post(provider, payload, **kwargs):
        calls.append(1)
        assert kwargs["retry_connection"] is kwargs["allow_redirects"] is False
        request = json.loads(payload["messages"][1]["content"])
        assert len(request["items"]) == 1 and request["items"][0]["content"] == BODY
        if mode == "cancel":
            raise TaskCancelled()
        if mode == "unknown":
            raise TimeoutError("private detail")
        if mode == "edited":
            cards[0]["content"] = "新题文"
        if mode == "catalog_changed":
            tree["必修一"]["1. 集合"].append("1.2 子集")
        row = dict(id="Q1", location="L2" if mode == "wrong_parent" else "L1", difficulty="normal",
                   question_type="detailed_answer", quote="未知引文" if mode == "bad_evidence" else "求其子集数目",
                   reason="题目要求计算子集数")
        if mode == "extra":
            row["content"] = "替换失败"
        if mode == "foreign_id":
            row["id"] = "Q2"
        data = {"items": [row] * (2 if mode == "duplicate" else 1)}
        return SimpleNamespace(status_code=200, json=lambda: {"choices": [
            {"finish_reason": "stop", "message": {"content": json.dumps(data)}}]})

    def run():
        classify.complete_placements(cards, diagnostics, get_curriculum=lambda: tree,
            check_cancelled=lambda: None, enabled=mode != "disabled", post=post)

    if mode == "cancel":
        with pytest.raises(TaskCancelled):
            run()
    else:
        run()
    assert len(calls) == (0 if mode in {"disabled", "untrusted_review"} else 1)
    assert "private detail" not in json.dumps(diagnostics)
    assert cards[1] == saved[1]
    if mode == "ok":
        assert cards[0]["category_knowledge"] == "1.1 集合的概念"
        assert not cards[0]["classification_review"]["required"]
        assert cards[0]["classification_review"]["confirmed_by"] == "ai"
        assert cards[0]["content"] == saved[0]["content"]
        assert diagnostics["import_classification"]["review_required"] == 0
    else:
        if mode == "edited":
            saved[0]["content"] = "新题文"
        assert cards == saved


def test_corrected_tags_never_cite_superseded_draft():
    old, new = r"求$<B DC$。", r"求$\angle BDC$。"
    question = {"content": old, "answer_markdown": "", "knowledge_points": [
        dict(code="alpha", role="main", evidence_source="content", evidence=old, target_evidence=old, reason="求角")]}
    annotate_ai_knowledge_points(question, [{"code": "alpha", "name": "角度"}])
    question.update(content=new, source_review={"required": False, "verified_by": "vision",
        "repair": {"status": "confirmed", "history": [{"patches": [
            {"field": "content", "before": old, "after": new}]}]}})
    classify.revalidate_corrected_points([question])
    assert question["knowledge_points"][0]["evidence"] == new
    assert question["knowledge_points"][0]["target_evidence"] == new
    question["content"] = "不再含原依据"
    classify.revalidate_corrected_points([question])
    assert not question["knowledge_points"]


def test_rendering_font_loss_cannot_override_an_intact_word_formula():
    from mathbank.docx_source_verify import _protect_native_formulas, _unreadable_render
    from mathbank.source_review_repair import RepairStopped
    answer = r"判别式 $\Delta\ge 0$，故 $a^2+b\ge 0$，近似值为 $x=1�$。"
    item = dict(original={"content": "1. 求参数。", "answer_markdown": "【解析】" + answer},
                output={"content": "求参数。", "answer_markdown": answer})
    fixed = {**item["output"], "answer_markdown": answer.replace("1�", "1.1")}
    _protect_native_formulas(item, fixed)
    dropped = {**fixed, "answer_markdown": fixed["answer_markdown"].replace(r"\ge 0", "0")}
    with pytest.raises(RepairStopped, match="Word 原生"):
        _protect_native_formulas(item, dropped)
    assert _unreadable_render(item, {"evidence": "第4页对应位置只见菱形替换字符。"})
    assert not _unreadable_render(item, {"evidence": "可以明确看见原式为1.1。"})


def test_hybrid_retains_the_whole_labelled_answer_for_a_local_glyph_risk(tmp_path):
    from io import BytesIO
    import zipfile
    import hashlib
    from mathbank.docx_helper import extract_docx_markdown
    from mathbank.word_hybrid_plan import build_word_hybrid_plan
    from mathbank.source_metadata import SourceMetadataIdentityError
    from test_word_hybrid_safety import W, paragraph, reply_for, Response, call

    answer = "2\n\n【解析】因为 $x=2$，代入 $f(x)=x�$，由题得结果。"
    lines = ["一、解答题", "1. 计算 $1+2$。", "【答案】3", "2. 计算函数值。", "【答案】2",
             answer.split("\n\n")[1], "3. 求正数 $x$ 满足 $x^2=9$ 的值。", "【答案】3"]
    raw = BytesIO()
    with zipfile.ZipFile(raw, "w") as archive:
        archive.writestr("[Content_Types].xml", "<Types/>")
        archive.writestr("word/document.xml", f'<w:document xmlns:w="{W}"><w:body>' +
                         "".join(map(paragraph, lines)) + "</w:body></w:document>")
    blob = raw.getvalue()
    native = extract_docx_markdown(blob, output_dir=tmp_path, include_source_asset_evidence=True,
                                   include_source_review_evidence=True)
    plan = build_word_hybrid_plan(native["markdown"], native["diagnostics"], task_id="independent-hybrid",
        generation=3, source_document_sha256=hashlib.sha256(blob).hexdigest(),
        source_review_evidence=native["_source_review_evidence"], asset_evidence=native["_source_asset_evidence"],
        min_metadata_source_characters=0)
    assert plan["mode"] == "hybrid", plan["global_reasons"]

    def response(payload, *, conflict=False, extra=False):
        group = json.loads(payload["messages"][1]["content"])["split_groups"][0]
        assert group["retained_answer_context"] == answer
        assert "【解析】" not in group["source_markdown"]
        reply = reply_for(plan, payload)
        reply["splits"][0]["questions"][0]["answer_markdown"] = "其他题的答案" if conflict else ""
        # A complete response nested exactly one level too deep.
        nested = {"metadata": {**reply["metadata"], "splits": reply["splits"]}}
        if extra:
            nested["metadata"]["content"] = "模型伪造的题文"
        return Response(nested)

    result, audit = call(plan, lambda p, payload, **kw: response(payload))
    assert len(result.questions) == 3 and audit["word_hybrid"]["calls"] == 1
    assert result.questions[1]["answer_markdown"] == "[EXTRACTED_ORIGINAL]" + answer
    assert result.preserved_indices == {0, 2}
    for change in [{"conflict": True}, {"extra": True}]:
        with pytest.raises(SourceMetadataIdentityError):
            call(plan, lambda p, payload, **kw: response(payload, **change))


@pytest.mark.parametrize("case", ["complete", "reversed", "page_partial", "no_source", "has_figure",
                                    "edge", "shared", "conflict", "not_numbered", "false_gap"])
def test_only_a_proven_omitted_question_is_recovered_in_order(case):
    from mathbank.document_questions import recover_interior_questions
    first, last = "已知集合，求元素个数。", "给出数列，求其通项。"
    stem, answer = "已知 $x=8$，求 $x+2$。", "代入可得 $10$。"
    if case == "has_figure":
        stem += "\n![](/static/uploads/tmp/img.png)"
    if case == "shared":
        stem += "参考第1题的函数。"
    source = "一、解答题\n1. " + first + "\n2. " + stem + "\n【解析】" + answer + "\n3. " + last
    if case == "no_source":
        source = "一、解答题\n1. " + first + "\n3. " + last
    if case == "conflict":
        source = source.replace("3. ", "2. ")
    if case == "not_numbered":
        source = source.replace("2. ", "")
    if case == "edge":
        source = source.replace("3. " + last, "3. " + last + "\n4. 求未知量。")
    if case == "false_gap":
        source = source.replace("2. ", "2. 待补充\n")
    rows = [{"content": first, "answer_markdown": ""}, {"content": last, "answer_markdown": ""}]
    if case == "reversed":
        rows.reverse()
    audit = reconcile_visible_math(rows, lock_visible_math(source, "paper")[1], source)
    if case == "page_partial":
        audit["pdf_question_validation"] = {"rejected_count": 1}
    old = deepcopy(rows)
    added = recover_interior_questions(rows, source, audit, lambda: TREE)
    if case == "complete":
        assert added == {1} and len(rows) == 3
        assert rows[1]["content"] == stem and rows[1]["answer_markdown"] == answer
        assert rows[1]["classification_review"]["required"]
        assert not audit["unmatched_source"] and audit["recovered_source_questions"] == [2]
        assert [m["question_index"] for m in audit["source_matches"] if m["field"] == "content"] == [0, 1, 2]
    else:
        assert not added and rows == old


@pytest.mark.parametrize("mode", ["same", "altered", "wrong_quote", "auxiliary"])
def test_multiple_target_quotes_still_require_each_exact_match(mode):
    targets = ["求函数的最大值", "求函数的最小值"]
    if mode == "wrong_quote":
        targets[1] = "求模型编造的结论"
    question = {"content": "（1）求函数的最大值。\n（2）求函数的最小值。",
        "knowledge_points": [{"code": "alpha", "role": "auxiliary" if mode == "auxiliary" else "main",
          "evidence_source": "content", "evidence": targets if mode != "altered" else targets[::-1],
          "target_evidence": targets, "reason": "两问均涉及函数最值"}]}
    annotate_ai_knowledge_points(question, [{"code": "alpha", "name": "函数最值"}])
    if mode == "same":
        assert question["knowledge_points"][0]["evidence"] == targets[0]
        assert question["knowledge_points"][0]["target_evidence"] == targets
    else:
        assert not question["knowledge_points"]


def test_metadata_only_title_uses_original_heading_before_first_question():
    from mathbank.document_questions import extract_title_from_latex
    title = "2026学年第一学期期末考试"
    assert extract_title_from_latex("\\textbf{" + title + "}\n高一数学试卷\n1. 已知集合。") == title + " 高一数学试卷"
    assert extract_title_from_latex("1. 这是题目正文。\n" + title + "\n高一数学试卷") == ""


def test_missing_character_cannot_be_erased_instead_of_restored():
    from mathbank.source_review_repair import apply_patches, RepairStopped
    key = {"id": "item_1", "source_number": 1, "source_pages": [2]}
    output = {"content": "已知 $x=[公式待核对]$。", "answer_markdown": ""}
    with pytest.raises(RepairStopped, match="仅删除"):
        apply_patches({**key, "original": output, "output": output}, {**key,
            "evidence": "尝试直接删去疑点标记。",
            "patches": [{"field": "content", "before": "$x=[公式待核对]$", "after": "$x=$"}]})
