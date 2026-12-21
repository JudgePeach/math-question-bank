"""Fault injection at model and post-processing boundaries, with no network."""
from copy import deepcopy
from hashlib import sha256
import json
from uuid import uuid4

import pymupdf
import pytest

from mathbank.content_locks import lock_visible_math, reconcile_visible_math
from mathbank.import_integrity import ImportIntegrity, structural_gap, MISSING_FIGURE
from mathbank.pdf_fidelity import enforce_source_fields
from mathbank.source_metadata import inspect_source_structure

STEM = "已知函数 $f(x)=x+3$，回答下列问题。"
PARTS = ["（1）求 $f(2)$。", "（2）求 $f(3)$。", "（3）求 $f(4)$。"]
WHOLE = STEM+"\n"+"\n".join(PARTS)
DROP = WHOLE.replace(PARTS[1]+"\n", "")
SOURCE = "一、解答题\n1. "+WHOLE
CHOICE = "已知 $x=2$，求 $x+5$ 的结果。\n\\begin{choices}\n" + "".join(
    f"\\item ${n}$\n" for n in [6, 7, 8, 9]) + r"\end{choices}"


def check(source, body, answer="", kind="pdf", change=lambda d: None, enabled=True):
    audit = ImportIntegrity(source, kind=kind)
    cards = [{"content": body, "answer_markdown": answer}]
    d = reconcile_visible_math(cards, lock_visible_math(source, "test")[1], source)
    change(d)
    audit.prepare(cards, d, allow_restore=enabled)
    audit.finish(cards, d)
    return cards[0], d["import_integrity"]


@pytest.mark.parametrize("kind", ["pdf", "docx", "tex", "markdown"])
@pytest.mark.parametrize("missing", ["options", "subparts", "missing_answer"])
def test_exact_unit_recovery_needs_whole_source_reconciliation(kind, missing):
    if missing == "options":
        source, damaged = "一、单项选择题\n1. "+CHOICE, CHOICE.replace("\\item $8$\n", "")
    elif missing == "subparts":
        source, damaged = SOURCE, DROP
    else:
        source, damaged = "一、解答题\n1. "+STEM+"\n【解析】代入已知条件可得 $7$。", STEM
    card, report = check(source, damaged, kind=kind)
    expected = inspect_source_structure(source)["questions"][0]
    assert card["content"] == expected["content"]
    assert card["answer_markdown"] == expected["answer_markdown"]
    assert report["source_restores"] == report["initial_issues"]
    assert report["source_restores"][0]["code"] == missing
    assert not report["remaining"] and not report["unlocated_numbers"]
    assert "verified_by" not in card.get("source_review", {})
    assert "f(x)" not in json.dumps(report)


@pytest.mark.parametrize("case", ["disabled", "foreign", "multiple", "order", "condition", "duplicate", "code",
                                  "warning", "unowned", "extra", "ambiguous", "conflict"])
def test_no_local_repair_on_conflicting_or_weak_identity(case):
    source, body, answer = SOURCE, DROP, ""
    if case == "condition":
        body = DROP.replace("+3", "-3")
    elif case == "foreign":
        body = DROP.replace("f(4)", "f(5)")
    elif case == "order":
        body = STEM+"\n"+PARTS[2]+"\n"+PARTS[0]
    elif case == "multiple":
        body = STEM+"\n"+PARTS[0]
    elif case == "duplicate":
        source += "\n1. "+WHOLE
    elif case == "code":
        source = "```\n"+SOURCE+"\n```"
    elif case == "extra":
        body += "\n且 $x>0$"
    elif case == "ambiguous":
        source = SOURCE.replace(PARTS[1], PARTS[1]+"\n![图](/static/uploads/a.png)")
    elif case == "conflict":
        source += "\n【解析】原答案"
        answer = "不同答案"
    def change(d):
        if case == "warning":
            d["review_required"] = 1
        if case == "unowned":
            d["unmatched_source"].append({"page_index": 2, "reason": "unknown"})
    card, report = check(source, body, answer, change=change, enabled=case != "disabled")
    assert not report["source_restores"]
    assert card["content"] == body and card["answer_markdown"] == answer


@pytest.mark.parametrize("literal", [r"题干含 `如图所示` 的例子", "函数图像如图所示，![线段](/static/uploads/tmp/x.png)",
                                    r"如图，\begin{tikzpicture}A\end{tikzpicture}", "作出函数的图像。"])
def test_no_spurious_missing_figure(literal):
    assert not check("1. "+literal, literal)[1]["remaining"]


def test_answer_image_does_not_replace_missing_stem_picture():
    q, report = check("1. 如图，已知三角形的面积。", "如图，已知三角形的面积。", "![解答](/static/uploads/answer.png)")
    assert report["remaining"][0]["code"] == "missing_figure"
    assert MISSING_FIGURE in q["source_review"]["reasons"]


@pytest.mark.parametrize("kind", ["docx", "pdf"])
def test_final_validation_invalidates_changed_verified_answer_only(kind):
    cards = [dict(content=STEM, answer_markdown="8")]
    audit = ImportIntegrity("1. "+STEM, kind=kind)
    diag = {kind+"_source_verification": dict(confirmed=1, pending=0, repaired=1)}
    audit.prepare(cards, diag)
    digest = sha256(json.dumps(cards[0], sort_keys=True, ensure_ascii=False,
                              separators=(",", ":") if kind=="docx" else None).encode()).hexdigest()
    q = cards[0]
    q["source_review"] = dict(required=False, verified_by="vision", verification={"verified_output_sha256": digest},
                              repair={"status": "confirmed"})
    audit.finish(cards, diag)
    assert not q["source_review"]["required"]
    q["answer_markdown"] = "9"
    audit.finish(cards, diag)
    assert q["source_review"]["required"] and "verified_by" not in q["source_review"]
    assert q["answer_markdown"] == "9"
    assert diag[kind+"_source_verification"] == dict(confirmed=0, pending=1, repaired=0)


def test_identical_chinese_prefix_cannot_move_answer_between_different_formulas():
    source = "1. 已知函数对其定义域内任意的实数满足 $f(x)>2$。\n【答案】甲\n【解析】详细推导。"
    q = dict(content="已知函数对其定义域内任意的实数满足 $f(x)<2$。", answer_markdown="乙")
    enforce_source_fields([q], source, {"pages":[]})
    assert q["answer_markdown"] == "乙"


def test_bad_ocr_cannot_overwrite_verified_math():
    source = "1. "+STEM+"\n【答案】甲\n【解析】$\\therefor\\left[公式待核对\\right]$ 可知。"
    q = dict(content=STEM, answer_markdown=r"【答案】甲 【解析】$\therefore$ 可知。")
    original = deepcopy(q)
    enforce_source_fields([q], source, {"pages":[]})
    assert q == original


def test_structural_check_ignores_reflow_math_and_literal_examples():
    assert structural_gap(SOURCE, WHOLE.replace("\n", " ")) is None
    assert structural_gap(SOURCE, DROP) == "subparts"
    assert structural_gap("```\n"+SOURCE+"\n```", DROP) is None
    assert structural_gap("1. $x=1\n(1)x=3\n(2)x=4$", "$x=1$") is None


@pytest.mark.parametrize("kind", ["pdf", "docx", "markdown", "tex"])
def test_worker_calls_shared_guard_on_model_omission(kind, monkeypatch):
    import main
    from mathbank import document_docx_worker, document_text_api, pdf_native_regions, pdf_page_vision
    from test_markdown_import import _question
    monkeypatch.setattr("requests.sessions.Session.request", lambda *a, **k: pytest.fail("Unexpected network"))
    calls = []
    def parse(*a, **kw):
        calls.append(1)
        return [_question(DROP, source="测试卷")]
    monkeypatch.setattr(main, "parse_paper_text_internal", parse)
    if kind in {"tex", "markdown"}:
        from types import SimpleNamespace
        monkeypatch.setenv("PREFER_PARSE_MODEL", "BAILIAN/qwen3.7-max")
        monkeypatch.setenv("ALI_BAILIAN_API_KEY", "fake")
        def post(*a, **kw):
            packet = json.dumps({"questions": parse()})
            return SimpleNamespace(json=lambda: {"choices":[{"finish_reason":"stop","message":{"content":packet}}]})
        monkeypatch.setattr(document_text_api, "post_chat_completion", post)
        packet = document_text_api.parse_text_paper({"title":"测试","diagnostics":{}, "model_source":SOURCE},
                                                    kind, "", {}, main.get_current_curriculum)
        cards, report = packet["questions"], packet["tex_diagnostics"]
    else:
        task_id = str(uuid4())
        main.DOCUMENT_TASKS.create(task_id, document_type=kind, temp_assets=[])
        try:
            if kind == "docx":
                monkeypatch.setattr(document_docx_worker, "extract_docx_markdown", lambda *a, **kw: {
                    "success": True, "markdown": SOURCE, "diagnostics": {}, "image_paths": [], "image_count": 0})
                main.run_docx_parsing_task(task_id, b"fixture", "synthetic.docx", docx_verify_suspicions=False)
            else:
                with pymupdf.open() as pdf:
                    pdf.new_page()
                    data = pdf.tobytes()
                monkeypatch.setattr("mathbank.document_pdf_worker.inspect_and_extract_pdf", lambda *a, **kw: {
                    "pdf_type": "scanned", "pages":[{"page_index":0,"needs_ocr":True,"markdown":""}]})
                monkeypatch.setattr(pdf_native_regions, "plan_pdf_regions", lambda *a, **kw: None)
                monkeypatch.setattr(pdf_page_vision, "request_pdf_page", lambda *a, **kw: {
                    "markdown": SOURCE, "layout":{"figures":[],"page_complete":True,"ignored_candidates":[],"notes":[]},
                    "usage": {}, "visual_calls":1})
                main.run_pdf_parsing_task(task_id, data, "synthetic.pdf", pdf_strategy="layout_aware",
                                          pdf_verify_suspicions=False)
            t = main.DOCUMENT_TASKS.snapshot(task_id)
            assert t["status"] == "completed", t.get("error")
            cards, report = t["data"], t["diagnostics"]
        finally:
            main.DOCUMENT_TASKS.remove(task_id)
    assert calls == [1] and len(cards) == 1
    assert PARTS[1] in cards[0]["content"]
    assert report["import_integrity"]["source_restores"][0]["code"] == "subparts"


@pytest.mark.parametrize("mode", ["cycle", "duplicate", "partial", "changed", "same", "reversed", "with_image"])
def test_answer_recovery_needs_closed_cycle_of_verbatim_solutions_and_exact_stems(mode):
    a = "已知正整数 $x=3$，求它的平方。"
    b = "已知正整数 $y=5$，求它的立方。"
    first, second = "直接代入平方公式得到 $9$。", "由立方的定义可得 $125$。"
    if mode == "with_image":
        first += "\n![图](/static/uploads/tmp/a.png)"
    if mode == "same":
        second = first
    source = f"一、解答题\n1. {a}\n【解析】{first}\n2. {b}\n【解析】{second}"
    audit = ImportIntegrity(source, kind="pdf")
    rows = [dict(content=a,answer_markdown=second),dict(content=b,answer_markdown=first)]
    if mode == "duplicate":
        rows[1]["answer_markdown"] = second
    if mode == "partial":
        rows[0]["answer_markdown"] += "补写。"
    if mode == "changed":
        rows[0]["content"] = a.replace("3", "6")
    if mode == "reversed":
        rows.reverse()
    d = reconcile_visible_math(rows, lock_visible_math(source, "cycle")[1], source)
    before = [r["answer_markdown"] for r in rows]
    audit.prepare(rows, d)
    audit.finish(rows, d)
    changes = d["import_integrity"]["source_restores"]
    if mode == "cycle":
        assert [r["answer_markdown"] for r in rows] == [first,second]
        assert [r["code"] for r in changes] == ["answer_order","answer_order"]
    else:
        assert [r["answer_markdown"] for r in rows] == before and not changes


@pytest.mark.parametrize("letters", ["ABD", "ABC", "BDA", "ABF"])
def test_printed_choice_labels_must_identify_the_omitted_slot(letters):
    source = "一、单项选择题\n1. "+CHOICE
    stem = CHOICE.partition("\n")[0]
    damaged = stem+"\n"+"\n".join(f"{label}. ${v}$" for label, v in zip(letters, (6,7,9)))
    card, report = check(source, damaged)
    assert bool(report["source_restores"]) == (letters == "ABD")
    assert card["content"] == (CHOICE if letters == "ABD" else damaged)


@pytest.mark.parametrize("source", ["（已知参数大于零）设函数。", "（$x>0$）求表达式。", "（保留两位小数）求结果。"])
def test_text_cleanup_cannot_strip_mathematical_conditions_as_a_source(source):
    from mathbank.document_text_api import _prepare_source_text_and_images
    q = dict(content=source, answer_markdown="", referenced_images=[])
    _prepare_source_text_and_images([q], "自编", {}, "tex", {})
    assert q["content"] == source and q["source"] == "自编"
