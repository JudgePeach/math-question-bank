"""Live-route regressions with generated pages and strict simulated model replies."""
import hashlib
import json
from types import SimpleNamespace

from PIL import Image, ImageDraw, ImageFont
import pymupdf as fitz
import pytest

from mathbank import pdf_source_verify as verify
from mathbank.content_locks import lock_visible_math, reconcile_visible_math
from mathbank.docx_source_verify import _locate_pages
from mathbank.import_formula_review import (
    FORMULA_REASON, finalize_formula_warnings, mark_formula_risks, pdf_detail_evidence,
)
from mathbank.pdf_figures import apply_pdf_layout_reviews, refresh_pdf_review_items
from mathbank.pdf_import_figures import review_suspect_crops, _render_text
from mathbank.pdf_figure_review import CHECKS, FRAME
from mathbank.pdf_raster_guard import propose_line_crop
from mathbank.task_manager import TaskCancelled


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    monkeypatch.setattr("requests.sessions.Session.request", lambda *a, **k: pytest.fail("unexpected network"))
    monkeypatch.setenv("OCR_PREFER_ENGINE", "siliconflow")
    monkeypatch.setenv("SILICONFLOW_API_KEY", "offline")
    monkeypatch.setenv("SILICONFLOW_OCR_MODEL", "deepseek-ai/DeepSeek-V4.1-Flash")


def _response(value, status=200):
    data = {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(value)}}],
            "usage": {"prompt_tokens": 12, "completion_tokens": 5, "total_tokens": 17}}
    return SimpleNamespace(status_code=status, json=lambda: data, close=lambda: None)


def _case(warning, original=r"已知 $x=[公式待核对]$，求平方。"):
    source = "1. 求和。\n2. " + original + "\n3. 求差。"
    questions = [{"content": text, "answer_markdown": ""} for text in ("求和。", original, "求差。")]
    diagnostics = reconcile_visible_math(questions, lock_visible_math(source, "sample")[1], source)
    messages = ["视觉检查未确认覆盖整页，请检查是否漏图。", warning]
    page = {"page_index": 0, "page_number": 1, "warnings": messages, "figures": [], "status": "checked"}
    layout = {"pages": [page], "page_texts": [source], "issues": [
        {"page_index": 0, "reason": "；".join(messages), "page_wide": True,
         "source_excerpt": source, "figure_ids": []}]}
    diagnostics["pdf_layout"] = {"review_pages": 1, "warnings": ["第 1 页：" + m for m in messages]}
    mark_formula_risks(questions, diagnostics, layout=layout)
    apply_pdf_layout_reviews(questions, layout, diagnostics)
    refresh_pdf_review_items(questions, layout, diagnostics)
    return questions, diagnostics, source


@pytest.mark.parametrize("mode", ["fixed", "false_positive", "uncertain", "still_missing", "changed", "invalid", "cancel"])
def test_marked_formula_requires_a_clean_draft_and_an_independent_page_verdict(mode, tmp_path, monkeypatch):
    qs, audit, source = _case("待核对：第2题的等式有一个公式无法辨认。")
    assert audit["source_review_count"] == 1 and not audit["unmatched_source"]
    assert FORMULA_REASON in qs[1]["source_review"]["reasons"]
    assert "source_review" not in qs[0] and "source_review" not in qs[2]
    monkeypatch.setattr(verify, "UPLOADS_DIR", tmp_path)
    (tmp_path / "tmp").mkdir()
    url = "/static/uploads/tmp/pdf_page_task_0.png"
    path = tmp_path / "tmp/pdf_page_task_0.png"
    with fitz.open() as pdf:
        page = pdf.new_page()
        page.insert_text((90, 90), "2. x = 3")
        page.get_pixmap().save(path)
        data = pdf.tobytes()
    pages = [{"markdown": source, "page_number": 1, "origin": "joint_vision", "figures": []}]
    key = {"id": "item_002", "source_number": 2, "source_pages": [1]}
    calls = []

    def post(config, payload, **kw):
        assert kw["retry_connection"] is False
        content = payload["messages"][0]["content"]
        calls.append(content[0]["text"])
        assert len([p for p in content if p["type"] == "image_url"]) == 4
        if mode == "cancel":
            raise TaskCancelled()
        if len(calls) == 2:
            assert "修正试卷提取错误" in calls[-1]
            patch = {"field": "content", "before": "[公式待核对]", "after": "3"}
            if mode == "still_missing":
                patch["after"] = "[公式待复核]"
            if mode == "changed":
                path.write_bytes(path.read_bytes() + b"changed")
            return _response({"items": [{**key, "patches": [patch], "evidence": "题干等式右侧清楚写着数字三。"}]})
        decision = "equivalent" if len(calls) == 3 or mode == "false_positive" else "different"
        if mode == "uncertain":
            decision = "uncertain"
        if len(calls) == 3:
            assert "x=3" in calls[-1] and '"patches"' not in calls[-1]
        checks = {k: True for k in verify._CHECKS}
        checks["math_and_conditions"] = decision == "equivalent"
        return _response({"items": [{**key, "id": "other" if mode == "invalid" else key["id"],
            "decision": decision, "checks": checks, "evidence": "已逐项对照本页等式与题干。"}]})

    monkeypatch.setattr(verify, "post_chat_completion", post)

    def run():
        return verify.verify_pdf_source_suspicions(qs, audit, [url], [1], source_pages=pages, pdf_bytes=data)

    if mode == "cancel":
        with pytest.raises(TaskCancelled):
            run()
        return
    report = run()
    finalize_formula_warnings(qs, audit)
    assert report["detail_pages"] == [1]
    if mode == "fixed":
        assert len(calls) == 3 and report["repaired"] == report["confirmed"] == 1
        assert qs[1]["content"] == "已知 $x=3$，求平方。"
        assert not audit["pdf_layout"]["warnings"]
        assert qs[1]["source_review"]["verification"]["detail_sha256"]["1"]
        assert "[公式待核对]" in pages[0]["markdown"]
    else:
        assert len(calls) <= 2 and report["pending"] == 1
        assert "[公式待核对]" in qs[1]["content"] and audit["pdf_layout"]["warnings"]


@pytest.mark.parametrize("warning", ["第2题配图缺失，公式不清。", "第2题和第3题的公式不清。", "第5题分式不清。", "图形缺失。"])
def test_unproven_page_issue_cannot_be_relabelled_as_one_formula(warning):
    qs, audit, source = _case(warning, "已知 $x=1$，求平方。")
    assert audit["unmatched_source"] and "pdf_scoped_formula_warnings" not in audit
    assert all(q["source_review"]["required"] for q in qs)


def test_high_resolution_is_not_requested_for_unaffected_pages():
    assert pdf_detail_evidence(b"invalid", [{"source_pages": [2]}], lambda: pytest.fail("unexpected render")) == {}


def test_word_does_not_include_a_fifth_page_just_for_the_next_section():
    pages = [{"page_number": i, "text": "11. 已知函数。" if i == 1 else "续页。"} for i in range(1, 5)]
    pages.append({"page_number": 5, "text": "第II 卷\n三､填空题（共3小题，每小题5分，共15分）\n12. 求值。"})
    card = {"source_number": 11, "inline_answer": True, "original": {"content": "11. 已知函数。"}}
    assert _locate_pages(card, pages) == [1, 2, 3, 4]
    pages[-1]["text"] = "故答案是3。\n" + pages[-1]["text"]
    assert _locate_pages(card, pages) == [1, 2, 3, 4, 5]


def _scan(path):
    image = Image.new("RGB", (1000, 1000), "white")
    draw = ImageDraw.Draw(image)
    font = ImageFont.load_default(size=16)
    for y in (40, 66, 92, 444, 800):
        draw.text((80, y), "This line of adjacent text is not inside the mathematical diagram.", font=font, fill="black")
    draw.line([(230, 390), (230, 245), (380, 245), (230, 390)], fill="black", width=3)
    draw.line([(485, 237), (530, 390), (640, 390), (485, 237)], fill="black", width=3)
    draw.text((470, 215), "P", fill="black", font=font)
    draw.text((207, 386), "A", fill="black", font=font)
    image.save(path)


def test_label_above_two_diagrams_and_question_text_below(tmp_path):
    path = tmp_path / "page.png"
    _scan(path)
    proposed = propose_line_crop(path, [180, 240, 676, 477])
    assert proposed and proposed["line_groups"] == 2
    left, top, right, bottom = proposed["bbox"]
    assert left < 207 and top < 217 and right > 640 and 390 < bottom < 444
    assert not propose_line_crop(path, [0, 700, 200, 850])


@pytest.mark.parametrize("mode", ["accept", "reject", "unknown", "replace", "missing", "tamper", "cancel", "native"])
def test_crops_must_match_the_actual_slot_and_png_before_adoption(tmp_path, mode):
    work = tmp_path / "tmp"
    work.mkdir()
    path = work / "pdf_page_task_0.png"
    _scan(path)
    original = "/static/uploads/tmp/pdf_figure_task_0_p1-f1_a.png"
    Image.new("RGB", (100, 100), "white").save(work / original.split("/")[-1])
    source = "6. 如图所示，计算面积。\n[插图待补: 图1]\n7. 不应获得这幅图。"
    figure = {"id": "p1-f1", "slot_id": "p1-s1", "page_index": 0, "image_path": original, "attached": True,
        "bbox": [180, 240, 676, 477], "anchor_before": source.split("\n7.")[0], "anchor_after": "",
        "review_required": True, "raster_guard": {"status": "suspect"}, "review_reasons": ["图框待核对"]}
    if mode == "native":
        source = source.replace("\n[插图待补: 图1]", "")
        figure.update(anchor_before=source.split("\n7.")[0], slot_id="")
    figures = [] if mode == "missing" else [figure]
    text = _render_text(source, figures)
    warnings = (["待核对：1 幅插图占位尚未绑定有效图框，已保留占位，请对照原页补图。"]
                if mode == "missing" else ["图框待核对"])
    layout = {"page_texts": [text], "diagnostics": {}, "issues": [],
              "pages": [{"page_index": 0, "status": "checked", "figures": figures, "warnings": warnings,
                         "source": "native" if mode == "native" else "ocr"}]}
    calls, assets = [], []

    def post(config, payload, **kw):
        row = json.loads(payload["messages"][-1]["content"][0]["text"].split("输入资料JSON：\n")[1])
        record = row["figures"][0]
        calls.append(row["stage"])
        if mode == "unknown":
            raise TimeoutError("private")
        if mode == "cancel":
            raise TaskCancelled()
        if mode == "tamper":
            (work / assets[0].split("/")[-1]).write_bytes(b"bad")
        identity = {k: record[k] for k in ("id", "slot_id")}
        if row["stage"] == "relocate":
            entry = {**identity, "decision": "located", "bbox": [188, 202, 660, 410], "evidence": "图在第六题下方。"}
        else:
            accepted = mode in {"accept", "missing", "native"} or mode == "replace" and row["stage"] == "recheck"
            entry = {**identity, "crop_sha256": record["crop_sha256"],
                "decision": "accepted" if accepted else "rejected",
                "evidence": "已按题号、点名与原页逐一比较。", "checks": {k: accepted for k in CHECKS}}
        return _response({"frame": FRAME, "source_sha256": row["source_sha256"], "figures": [entry]})

    with fitz.open() as pdf:
        page = pdf.new_page(width=440, height=440)
        page.insert_image(page.rect, filename=str(path))

        def run():
            review_suspect_crops(layout, [source], [path], document=pdf, task_id="task", output_dir=work,
                url_prefix="/static/uploads", uploads_dir=tmp_path, register_asset=assets.append, semaphore=None,
                progress=lambda message: None, post=post, check_cancelled=lambda: None)
        if mode == "cancel":
            with pytest.raises(TaskCancelled):
                run()
            assert layout["page_texts"] == [text]
            return
        run()
    stats = layout["diagnostics"]["crop_review"]
    assert "private" not in str(stats)
    if mode in {"accept", "replace", "missing", "native"}:
        assert stats["status"] == "completed"
        current = layout["pages"][0]["figures"][0]
        url = current["image_path"]
        assert not layout["pages"][0]["warnings"]
        assert url in assets and current["slot_id"] == ("" if mode == "native" else "p1-s1") and original != url
        assert layout["page_texts"][0].count(url) == 1 and url in layout["page_texts"][0].split("\n7.")[0]
        assert not current["review_required"]
        assert hashlib.sha256((work / url.split("/")[-1]).read_bytes()).hexdigest() == current["crop_review"]["crop_sha256"]
        assert calls == {"accept": ["first"], "native": ["first"], "replace": ["first", "relocate", "recheck"],
                         "missing": ["relocate", "recheck"]}[mode]
    else:
        assert layout["page_texts"] == [text]
        if mode == "unknown":
            assert calls == ["first"]
        assert layout["pages"][0]["figures"][0]["review_required"]


def test_inline_score_and_fillin_width_do_not_trigger_visual_calls():
    source = r"15.（$13$ 分）已知 $a>0$，则 $a$ 的最小整数值为\underline{\hspace{3cm}}。"
    output = r"已知 $a>0$，则 $a$ 的最小整数值为\fillin。"
    locks = lock_visible_math(source, "numbers")[1]
    assert [m.original for m in locks] == ["$a>0$", "$a$"]
    assert not reconcile_visible_math([{"content": output}], locks, source)["source_review_count"]
    not_a_blank = source.replace(r"\hspace{3cm}", r"x\hspace{3cm}")
    assert reconcile_visible_math([{"content": output}], locks, not_a_blank)["source_review_count"] == 1


def test_watermark_on_a_formula_is_scoped_but_a_missing_figure_is_not():
    qs, report, _ = _case("待核对：第2题等式中的字母受水印遮挡，公式无法读清。")
    assert report["source_review_count"] == 1 and FORMULA_REASON in qs[1]["source_review"]["reasons"]
    _, report, _ = _case("第2题等式中的字母受水印遮挡，另有配图未提取。")
    assert report["source_review_count"] == 3


def test_approval_does_not_survive_reapplication_of_a_protected_source_answer():
    from mathbank.source_review_repair import output_hash
    verified = {"content": "计算和。", "answer_markdown": "$1$"}
    q = {**verified, "answer_markdown": "$2$", "source_review": {
        "required": False, "verified_by": "vision", "repair": {"status": "confirmed"},
        "verification": {"decision": "equivalent", "verified_output_sha256": output_hash(verified)}}}
    audit = {"pdf_source_verification": {"repaired": 1, "confirmed": 1, "pending": 0}}
    finalize_formula_warnings([q], audit)
    assert q["source_review"]["required"] and "verified_by" not in q["source_review"]
    assert "previous_verification" in q["source_review"] and q["answer_markdown"] == "$2$"
    assert audit["pdf_source_verification"] == {"repaired": 0, "confirmed": 0, "pending": 1}


def test_ambiguous_native_anchor_is_never_given_a_fictitious_slot():
    from mathbank.pdf_import_figures import _review_slots
    page = {"source": "native", "page_index": 0,
            "figures": [{"id": "p1-f1", "anchor_before": "如图", "slot_id": "", "attached": True}]}
    assert _review_slots(page, "1. 如图。2. 如图。") == ({}, {})
    page["figures"].append({"id": "p1-f2", "anchor_before": "如图", "slot_id": "", "attached": True})
    assert _review_slots(page, "1. 如图。") == ({}, {})


@pytest.mark.parametrize("change", ["valid", "no_key", "no_baseline", "additional", "wrong_page", "missing_image"])
def test_formula_with_independent_layout_issue_never_certifies_whole_card(tmp_path, monkeypatch, change):
    from mathbank.pdf_review_plan import retain_layout_reviews
    qs, d, source = _case("待核对：第2题的等式有一个公式无法辨认。")
    r = qs[1]["source_review"]
    reason = "原页还有未确认的图形区域，请检查是否漏图。"
    r["reasons"].append("PDF 第 1 页："+reason)
    d["pdf_review_items"][0]["reasons"].append(reason)
    if change == "additional":
        r["reasons"].append("答案归属不清")
    if change != "no_key":
        d["unmatched_source"].append({"page_index": 1 if change=="wrong_page" else 0, "scope":"possible_questions",
            "reason":reason, "affected_questions":[{"question_index":1,"source_number":2}]})
    if change == "missing_image":
        qs[1]["content"] += "![图](/static/uploads/tmp/not_here.png)"
    monkeypatch.setattr(verify, "UPLOADS_DIR", tmp_path)
    (tmp_path/"tmp").mkdir()
    Image.new("RGB", (60,80), "white").save(tmp_path/"tmp/pdf_page_card_0.png")
    keys = {"id":"item_002","source_number":2,"source_pages":[1]}
    calls = []
    def post(provider, payload, **kwargs):
        calls.append(payload)
        if len(calls) == 2:
            return _response({"items":[{**keys,"patches":[{"field":"content","before":"[公式待核对]","after":"3"}],
                                       "evidence":"原页可清楚读到数字三。"}]})
        equivalent = len(calls) == 3
        return _response({"items":[{**keys,"checks":{k:equivalent or k!="math_and_conditions" for k in verify._CHECKS},
            "decision":"equivalent" if equivalent else "different","evidence":"核对过原件的公式及数字。"}]})
    monkeypatch.setattr(verify, "post_chat_completion", post)
    pages = None if change == "no_baseline" else [{"page_number":1,"markdown":source,"figures":[],"origin":"joint_vision"}]
    report = verify.verify_pdf_source_suspicions(qs, d, ["/static/uploads/tmp/pdf_page_card_0.png"], [1], source_pages=pages)
    d["pdf_source_verification"] = report
    retain_layout_reviews(qs, d)
    assert qs[1]["source_review"]["required"] and not qs[1]["source_review"].get("verified_by")
    assert not report["confirmed"]
    if change == "valid":
        assert report["text_repaired"] == report["layout_pending"] == 1
        assert len(calls) == 3 and "$x=3$" in qs[1]["content"]
    else:
        assert not calls and "[公式待核对]" in qs[1]["content"]


@pytest.mark.parametrize("variation", ["exact", "other", "two_rows", "rotation", "unrelated"])
def test_targeted_detail_requires_single_row_and_correct_heading(variation):
    from mathbank.pdf_review_plan import option_detail
    candidate = {"source_pages":[1],"source_number":3,"formula_focus":{"fields":["content"],"source_fields":["content"]},
        "output":r"\begin{choices}\item 1\item $x$[公式待核对]\item 3\item 4\end{choices}"}
    with fitz.open() as pdf:
        p = pdf.new_page(width=595,height=842)
        p.insert_text((43,100), "2." if variation=="other" else "3.")
        p.insert_text((64,157), "A.                      B.                      C.                      D.")
        if variation == "two_rows":
            p.insert_text((64,257), "A.                      B.                      C.                      D.")
        if variation == "rotation":
            p.set_rotation(90)
        if variation == "unrelated":
            candidate["formula_focus"]["fields"] = ["answer_markdown"]
        clip = option_detail(p, [candidate])
        assert (clip is not None) == (variation == "exact")
        if clip:
            assert clip.y0 < 157 < clip.y1 and clip.height < 75


def test_isolated_vector_band_respects_neighbouring_prose(tmp_path):
    from mathbank.pdf_raster_guard import propose_isolated_diagram
    image = Image.new("L", (900, 1200), 245)
    ink = ImageDraw.Draw(image)
    for y in (290, 568):
        for x in range(70, 700, 20):
            ink.rectangle((x,y,x+8,y+10),fill=0)
    ink.ellipse((110,325,310,525),outline=0,width=3)
    ink.line((94,425,346,425),fill=0,width=3)
    ink.line((210,315,210,544),fill=0,width=3)
    path = tmp_path/"band.png"
    image.save(path)
    box = propose_isolated_diagram(path, [95,240,390,445])
    assert box and box["isolated_band"] and 250 < box["bbox"][1] < 263 and 453 < box["bbox"][3] < 470
    ink.ellipse((510,325,710,525),outline=0,width=3)
    other = tmp_path/"other.png"
    image.save(other)
    assert propose_isolated_diagram(other, [95,240,390,445]) is None
