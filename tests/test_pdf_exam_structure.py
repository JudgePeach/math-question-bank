"""Conservation checks for teacher editions with parenthesized rosters."""
from copy import deepcopy

import pytest

from mathbank.document_questions import process_ocr_illustrations
from mathbank.pdf_exam_structure import numbered_transcript, repeated_answer_label
from mathbank.pdf_fidelity import clean_empty_fraction_wrappers
from mathbank.pdf_import_figures import restore_solution_slots
from mathbank.pdf_inspector_helper import native_text_quality_reasons
from mathbank.pdf_layout import _inline_math_images
from mathbank.source_metadata import inspect_source_structure


def _page(n, body):
    return {"page_number": n, "origin": "joint_vision", "markdown": f"<!-- MATHBANK_PDF_PAGE:{n} -->\n{body}"}


def _paper():
    return [
        _page(1, r"""一、选择题共2小题，每小题4分，共8分。在每小题列出的四个选项中，选出符合题目要求的一项。
（1）已知 $x=1$，则 $2x=$
\begin{choices}
\item $0$
\item $1$
\item $2$
\end{choices}
第1页/共3页"""),
        _page(2, r"""（D）$3$
(2) 若 $a>0$，则 $|a|=$
\begin{choices}\item $a$\item $-a$\item $2a$\item $0$\end{choices}
二、填空题共1小题，每小题5分，共5分。
（3）若 $x=3$，则 $x^2=$\underline{\qquad}。
三、解答题共1小题，共10分。
（4）（本小题10分）
（1）求 $2+3$。
（2）求 $5-1$。"""),
        _page(3, r"""## 参考答案
一、选择题（共2小题，共8分）
（1）C\qquad（2）A
二、填空题（共1小题，共5分）
（3）$9$
三、解答题（共1小题，共10分）
（4）（共10分）
解：（1）$2+3=5$。
（2）$5-1=4$。""")]


def test_paired_roster_keeps_page_positions_and_numbered_subparts():
    pages = _paper()
    original = deepcopy(pages)
    result, n = numbered_transcript(pages)
    assert pages == original and n == 4
    assert r"\item $3$" in result[1] and r"\item $3$" not in result[0]
    assert "第1页" not in result[0] and r"\fillin" in result[1]
    assert result[2].count("4．") == 1
    text = "\n\n".join(t.partition("\n")[2] for t in result)
    plan = inspect_source_structure(text)
    assert plan["eligible"], plan["fallback_reasons"]
    qs = plan["questions"]
    assert [q["source_number"] for q in qs] == [1, 2, 3, 4]
    assert [q["answer_markdown"] for q in qs[:3]] == ["C", "A", "$9$"]
    assert qs[0]["explicit_question_type"] == "single_choice"
    assert qs[0]["content"].count(r"\item") == 4
    assert "（1）求" in qs[3]["content"] and "（2）" in qs[3]["answer_markdown"]


@pytest.mark.parametrize("change", ["order", "gap", "native", "literal", "count", "answer", "score", "key", "repeat"])
def test_ambiguous_or_incomplete_edition_does_not_normalize(change):
    pages = _paper()
    if change == "order":
        pages.reverse()
    elif change == "gap":
        del pages[1]
    elif change == "native":
        pages[1]["origin"] = "native"
    elif change == "literal":
        pages[0]["markdown"] += "\n\N{GRAVE ACCENT}（4）\N{GRAVE ACCENT}"
    else:
        old, new = {
            "count": ("共2小题", "共3小题"), "answer": ("（2）A", "（3）A"),
            "score": ("共10分）\n解", "共9分）\n解"), "key": ("参考答案", "解题示例"),
            "repeat": ("（3）$9$", "（3）$9$\n（3）$7$"),
        }[change]
        pages[2]["markdown"] = pages[2]["markdown"].replace(old, new)
    assert numbered_transcript(pages) is None


def test_missing_or_wrong_option_is_not_guessed():
    pages = _paper()
    pages[1]["markdown"] = pages[1]["markdown"].replace("（D）", "（B）")
    texts, _ = numbered_transcript(pages)
    assert "（B）$3$" in texts[1] and r"\item $3$" not in texts[1]
    assert not inspect_source_structure("\n\n".join(texts))["eligible"]


def test_repeated_label_needs_physical_single_row_and_exact_values():
    src = "参考答案\n二、填空题\n（8）$\\dfrac{\\pi}{6}$\n（8）$3$（答案不唯一）\n（9）$0$"
    blocks = [{"text": "（8）π", "bbox": [10, 20, 100, 60]},
              {"text": "6　3（答案不唯一）", "bbox": [95, 40, 200, 80]}]
    result = repeated_answer_label(src, {"text_blocks": blocks})
    assert result.count("（8）") == 1 and r"$\dfrac{\pi}{6}$　$3$" in result
    assert repeated_answer_label(src, {"text_blocks": blocks*2}) == src
    assert repeated_answer_label(src, {"text_blocks": [blocks[0],dict(blocks[1], text="6 4（答案不唯一）")]}) == src
    blocks[1]["bbox"][1] = 62
    assert repeated_answer_label(src, {"text_blocks": blocks}) == src


def test_distribution_table_is_not_a_multi_question_answer_table():
    from mathbank.source_metadata import _distribution_table
    table = r"""所以分布列为
\begin{tabular}{|c|c|c|}
\hline $X$ & 0 & 1 \\
\hline $P$ & 0.2 & 0.8 \\
\hline \end{tabular}
求得数学期望为 $0.8$。"""
    assert _distribution_table(table)
    assert not _distribution_table(table.replace("$X$", "题号"))
    assert not _distribution_table(table.replace("0.2", "A"))
    assert not _distribution_table(table + table)
    assert not _distribution_table(table.replace("& 1", "& 1 & 2"))


def test_ocr_escapes_preserve_genuine_literals_and_fraction_operands():
    source = "$P(m,n)(n\neq 0)$，$A(-\\(\x08ackslash sqrt{3}\\),0)$"
    assert process_ocr_illustrations(source) == r"$P(m,n)(n\neq 0)$，$A(-\sqrt{3},0)$"
    raw = r"示例 $\begin{choices}\item $2$\item $3$\end{choices}$"
    assert process_ocr_illustrations(raw) == raw.replace(r"$\begin", r"\begin").removesuffix("$")
    assert process_ocr_illustrations(chr(96)+raw+chr(96)) == chr(96)+raw+chr(96)
    inner = r"\dfrac{\sqrt{3}\times\dfrac{1}{2}}{\frac{3}{4}}"
    assert clean_empty_fraction_wrappers(r"$\frac{"+inner+r"}{}$") == ("$"+inner+"$", 1, 0)
    broken = r"$\frac{" + inner.replace("{1}{2}", "{1}{}") + r"}{}$"
    assert clean_empty_fraction_wrappers(broken)[0] == broken


def test_font_failure_needs_multiple_math_signals():
    assert native_text_quality_reasons("数列中 *k* Î **Z**，且 *a* Î [0,1]，有 $a<1$。")
    assert native_text_quality_reasons("已知 *a* Î **R**，函数在 (−¥,0) 上有 x=1。")
    assert not native_text_quality_reasons("法国 Île de France，开销 ¥100，令 x=3。")


def test_solution_slot_needs_physical_header_and_unambiguous_text():
    body = "（9）（本小题10分）\n解：建立空间直角坐标系 $Oxyz$。\n故命题成立。"
    figure = dict(slot="图1", bbox=[600, 300, 800, 440], candidate_ids=["v1"],
                  review_required=False, review_reason="")
    raw = dict(markdown=body, figures=[figure], page_complete=True, warnings=[])
    info = dict(candidates=[dict(id="v1",type="vector",bbox=[600,300,800,440])],text_blocks=[
        dict(text="（9）（本小题10分）",bbox=[20,100,200,120]),
        dict(text="解：建立空间直角坐标系Oxyz。",bbox=[120,305,480,320])])
    fixed = restore_solution_slots(raw, info)
    assert fixed["figures"][0]["review_required"] and fixed["markdown"].count("[插图待补: 图1]") == 1
    assert not raw["figures"][0]["review_required"] and raw["markdown"] == body
    for other in [dict(info, text_blocks=info["text_blocks"]*2), dict(info,warnings=["缺图"]),
                  dict(info, candidates=[dict(info["candidates"][0],bbox=[0,0,60,70])])]:
        assert restore_solution_slots(raw, other) == raw
    for other in [dict(raw,markdown=body.replace("（9）","（8）")),dict(raw,markdown=body+"\n"+body.splitlines()[1]),
                  dict(raw,page_complete=False)]:
        assert restore_solution_slots(other, info) == other


def test_complete_nested_fraction_and_nul_ocr_commands():
    text = "取 $x=\x00frac{√{3}}{2}$，$y=\x00sin x$，$z=\x00unknown$。"
    result = process_ocr_illustrations(text)
    assert r"$x=\frac{\sqrt{3}}{2}$" in result and r"$y=\sin x$" in result
    assert "\x00unknown" in result
    assert process_ocr_illustrations("普通文本\x00frac{1}{2}") == "普通文本\x00frac{1}{2}"


def test_carrier_mask_requires_real_placeholder_and_narrow_ink():
    from io import BytesIO
    from types import SimpleNamespace
    from PIL import Image, ImageDraw
    item = dict(number=1,width=2,height=2,bpc=1,bbox=(40,40,140,56),transform=(100,0,0,16,40,40))
    item["has-mask"] = True
    def check(height, letters):
        mask = Image.new("L",(600,100))
        ImageDraw.Draw(mask).rectangle((0,41,385,41+height),fill=255)
        data = BytesIO()
        mask.save(data,format="PNG")
        page = SimpleNamespace(rotation=0,get_images=lambda:[(11,12,2,2)],
            parent=SimpleNamespace(xref_get_key=lambda ref,k:("int",{"Width":"600","Height":"100","Length":"90"}[k])),
            get_text=lambda mode: [(40,43,92,53,letters)] if mode=="words" else
                {"blocks":[dict(item,type=1,mask=data.getvalue())]})
        return _inline_math_images(page,[item])
    assert check(5,"\uf0f0"*3) == {1}
    assert check(45,"\uf0f0"*3) == set()
    assert check(5,"ABC") == set()


def test_projection_revalidates_both_transcripts_and_seals_retained_answer(tmp_path):
    from mathbank.pdf_transcription_scopes import (
        begin_pdf_transcription_witness, finish_pdf_transcription_witness, finalize_pdf_transcription_snapshot)
    from mathbank.pdf_hybrid_plan import (
        PdfHybridPlanError, build_pdf_snapshot_hybrid_plan, require_pdf_snapshot_hybrid_plan)
    from mathbank.source_hybrid_request import _bound_answer

    pages = _paper()
    texts, count = numbered_transcript(pages)
    witnesses = {}
    layout = {"pages": [], "page_texts": texts}
    for i, (page, text) in enumerate(zip(pages, texts)):
        image = tmp_path / f"page-{i}.png"
        image.write_bytes(b"synthetic navigation")
        ticket = begin_pdf_transcription_witness(image, {"page_index":i})
        raw = page["markdown"]
        witnesses[i] = finish_pdf_transcription_witness(ticket, {
            "markdown": raw.partition("\n")[2], "layout":{"page_complete":True,"figures":[]}})
        page.update(markdown=text, transcribed_markdown=raw)
        layout["pages"].append({"page_index":i,"page_number":i+1,"rotation":0,"status":"checked",
                                "figures":[], "warnings":["题干页图位需核对"] if i == 0 else []})
    source = "\n\n".join(text[text.index("\n"):] for text in texts)
    settings = dict(source=source,diagnostics={"pdf_numbered_exam":{"paired_questions":count}},
                    source_document_sha256="a"*64,source_pages=pages,layout_result=layout)

    def snapshot():
        return finalize_pdf_transcription_snapshot(
            **settings,witnesses=witnesses,transcript_normalizer=lambda s:s,figure_assets={})

    evidence = snapshot()
    assert evidence is not None
    plan = build_pdf_snapshot_hybrid_plan(**settings, source_review_evidence=evidence,
        task_id="pair",generation=0,min_metadata_source_characters=0)
    assert plan["mode"] == "hybrid"
    require_pdf_snapshot_hybrid_plan(plan, task_id="pair", generation=0)
    group = plan["groups"][0]
    assert group["route"] == "split" and group["retain_transcribed_answer"] is True
    assert _bound_answer(group, {q["id"]:q for q in plan["_inspection"]["questions"]})["answer_markdown"] == "C"
    group["retain_transcribed_answer"] = False
    with pytest.raises(PdfHybridPlanError):
        require_pdf_snapshot_hybrid_plan(plan,task_id="pair",generation=0)
    before = pages[2]["transcribed_markdown"]
    pages[2]["transcribed_markdown"] = before.replace("（1）C","（1）B")
    assert snapshot() is None
    pages[2]["transcribed_markdown"] = before
    pages[1]["markdown"] += "changed"
    assert snapshot() is None


def test_double_escaped_choice_lines_and_inline_blanks():
    pages = _paper()
    pages[1]["markdown"] = pages[1]["markdown"].replace(r"$x^2=$\underline{\qquad}",r"$x^2=\underline{\qquad}$")
    pages[1]["markdown"] = pages[1]["markdown"].replace(r"\begin{choices}", r"\n\begin{choices}").replace(
        r"\item", r"\n\item").replace(r"\end{choices}", r"\n\end{choices}")
    result, _ = numbered_transcript(pages)
    assert r"\n\item" not in result[1] and r"$x^2=$\fillin" in result[1]
    assert process_ocr_illustrations(r"$A(-\(√{2},0\))$") == r"$A(-\sqrt{2},0)$"


def test_one_explicit_formula_marker_scopes_a_cross_page_answer():
    from mathbank.import_formula_review import mark_formula_risks
    first = "1． 求值。\n2． 判断。\n参考答案\n1． 由正弦定理\n"
    second = "$a=[公式待核对]$。\n2． 正确。"
    source = first.strip()+"\n\n"+second
    splits = [0,source.index("2． 判断"),source.index("1． 由正"),source.index("2． 正确"),len(source)]
    matches = [{"question_index":i%2,"source_number":i%2+1,"field":"content" if i<2 else "answer_markdown",
                "source_start":a,"source_end":b,"source_excerpt":source[a:b]}
               for i,(a,b) in enumerate(zip(splits,splits[1:]))]
    msg = "待核对：分式的分母无法辨认，已标[公式待核对]。"

    def check(message, rows, body=second):
        layout = {"pages":[{"page_index":0},{"page_index":1,"warnings":[message],"status":"checked"}],
                  "issues":[{"page_index":1,"reason":message}],"page_texts":[first,body]}
        cards = [{"content":"求值。","answer_markdown":"$a=[公式待核对]$。"},{"content":"判断。"}]
        mark_formula_risks(cards,{"source_matches":rows},layout=layout)
        return layout, cards

    layout, cards = check(msg, matches)
    assert not layout["issues"]
    assert cards[0]["source_review"]["formula_focus"]["hints"][0]["page"] == 2
    assert "source_review" not in cards[1]
    assert check(msg+"另有缺图。",matches)[0]["issues"]
    assert check(msg,matches+[matches[2]])[0]["issues"]
    assert check(msg,matches,second+"[公式待核对]")[0]["issues"]
    assert check(msg,matches,second.replace("a=", "b="))[0]["issues"]
