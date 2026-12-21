"""The reference protocol may shorten model output, never invent quotation evidence."""

from copy import deepcopy
import json

import pytest

from mathbank import source_metadata as metadata
from mathbank import pdf_metadata_transport as transport
from mathbank.pdf_exam_structure import numbered_transcript, record_joined_options
from test_pdf_exam_structure import _paper


def messages():
    rows = [
        {
            "id": f"s{i}",
            "content": f"问题{i}求出结果。\n\n"
            + r"求 $x=\begin{cases}1,&a>0\\"
            + "\n"
            + r"2,&a\leq0\end{cases}$ 的值。",
            "original_answer_context": f"解答{i}推导第一步。\n\n第二步求得结果。",
            "section_context": "计算题",
        }
        for i in range(1, 7)
    ]
    return [
        dict(role="system", content="instructions"),
        dict(
            role="user",
            content=json.dumps({"document_context": ["题目"], "metadata_items": rows, "split_groups": []}),
        ),
    ]


def plan():
    return {
        "source_basis": "first_pass_transcription",
        "_source_pages": [{"transcribed_markdown": "first"}],
        "groups": [],
    }


def test_short_form_transport_keeps_text_and_separators():
    original = messages()
    wire, refs = transport.compact_pdf_metadata(original, plan(), [], {}, [])
    before = json.loads(original[1]["content"])
    after = json.loads(wire[1]["content"])
    assert before["document_context"] == after["document_context"]
    for a, b in zip(before["metadata_items"], after["metadata_items"]):
        assert a["id"] == b["id"]
        for key in ("content", "original_answer_context"):
            assert "".join(part[1] for part in b[key]) == a[key]
        assert len(b["content"]) == 2 and all(k for k, _ in b["content"])
    assert set(refs.lines["s1"]) == {"Q1", "Q2", "A1", "A2"}
    assert not set(refs.lines["s1"]).intersection(refs.lines["s2"])


@pytest.mark.parametrize("change", ["unpaired", "native", "small", "exceeds"])
def test_no_alias_use_outside_shaped_edition(change, monkeypatch):
    original = messages()
    sample = plan()
    if change == "unpaired":
        sample["_source_pages"] = [{}]
    if change == "native":
        sample["source_basis"] = "native_pdf"
    if change == "small":
        x = json.loads(original[1]["content"])
        x["metadata_items"] = x["metadata_items"][:2]
        original[1]["content"] = json.dumps(x)
    if change == "exceeds":
        monkeypatch.setattr(transport, "MAX_METADATA_MESSAGE_CHARACTERS", 50)
    assert transport.compact_pdf_metadata(original, sample, [], {}, []) == (original, None)


def test_proof_expands_to_local_passages_with_role_and_goal_checks():
    _, refs = transport.compact_pdf_metadata(messages(), plan(), [], {}, [])
    points = [
        ["123", "main", ["Q1", "Q2"], ["Q1", "Q2"], "主目标"],
        ["456", "auxiliary", "A2", [], "实际方法"],
        ["789", "main", [2], "省略重复目标"],
        ["123", "main", "Q3", ["Q3"], "引用了隔壁题的句子"],
        ["123", "main", "Q2", ["A1"], "引用原答案作为目标"],
        ["123", "main", True, [], "布尔值"],
    ]
    obj = {"metadata": {"items": [{"id": "s1", "knowledge_points": points}], "splits": []}, "splits": []}
    result = transport.expand_pdf_metadata(obj, refs)
    assert set(result["metadata"]) == {"items"}
    p, q, r, *invalid = result["metadata"]["items"][0]["knowledge_points"]
    assert p["evidence"] == "问题1求出结果。" and p["target_evidence"] == [p["evidence"], r["evidence"]]
    assert q["evidence_source"] == "answer_markdown" and q["evidence"] == "第二步求得结果。"
    assert all("evidence" not in item for item in invalid)


@pytest.mark.parametrize("ids", [["s2", "bad"], ["s1", "s1"], [None], ["s6", 1]])
def test_identity_mismatch_is_not_a_text_retry(ids):
    _, refs = transport.compact_pdf_metadata(messages(), plan(), [], {}, [])
    with pytest.raises(metadata.SourceMetadataIdentityError):
        transport.expand_pdf_metadata({"metadata": {"items": [dict(id=v) for v in ids]}}, refs)


def test_draft_id_rejection_and_no_acceptance_of_body_changes(monkeypatch):
    msgs = messages()
    raw = json.loads(msgs[1]["content"])
    last = raw["metadata_items"].pop()
    raw["split_groups"] = [{"group_id": "test"}]
    msgs[1]["content"] = json.dumps(raw)
    cert = dict(route="metadata", _source_metadata_plan={})
    risk = dict(
        route="split",
        retain_transcribed_answer=True,
        retain_review_draft=True,
        question_ids=["s6"],
        id="test",
    )
    questions = [
        dict(row, answer_markdown=row["original_answer_context"]) for row in [*raw["metadata_items"], last]
    ]
    config = dict(plan(), _inspection=dict(questions=questions), groups=[cert, risk])
    monkeypatch.setattr(transport, "build_source_metadata_messages", lambda *a: messages())
    compact, refs = transport.compact_pdf_metadata(msgs, config, [cert, risk], {}, [])
    wire = json.loads(compact[1]["content"])
    assert not wire["split_groups"] and wire["metadata_items"][-1]["pending_visual_check"]
    response = {
        "metadata": {"items": [{"id": f"s{i}", "knowledge_points": []} for i in range(1, 7)], "splits": []}
    }
    expanded = transport.expand_pdf_metadata(deepcopy(response), refs)
    restored = expanded["splits"][0]["questions"][0]
    assert (
        restored["source_id"] == "s6"
        and restored["content"] == last["content"]
        and not restored["answer_markdown"]
    )
    for change in ("omitted", "rewritten", "extra_split"):
        updated = deepcopy(response)
        if change == "omitted":
            updated["metadata"]["items"].pop()
        if change == "rewritten":
            updated["metadata"]["items"][-1]["answer_markdown"] = "其他题的答案"
        if change == "extra_split":
            updated["splits"] = [{"group_id": "test"}]
        with pytest.raises(metadata.SourceMetadataIdentityError):
            transport.expand_pdf_metadata(updated, refs)


def test_repeated_full_source_inspection_is_private_and_does_not_alias(monkeypatch):
    calls = []
    orig = metadata._inspect_source_structure

    def inspect(*a, **k):
        calls.append(a[0])
        return orig(*a, **k)

    monkeypatch.setattr(metadata, "_inspect_source_structure", inspect)
    text = "1. 设 $a=2$，求 $a^2$。"
    with metadata.reuse_source_structure(text):
        one = metadata.inspect_source_structure(text)
        one["questions"][0]["id"] = "tampered"
        assert metadata.inspect_source_structure(text)["questions"][0]["id"] != "tampered"
        metadata.inspect_source_structure(text + "x")
        metadata.inspect_source_structure(text, inspect_ineligible=False)
    metadata.inspect_source_structure(text)
    assert calls == [text, text + "x", text, text]


@pytest.mark.parametrize("count", ["$2$", r"\(2\)", "2"])
def test_math_wrapped_counts_and_answer_lines_are_not_operands(count):
    ps = _paper()
    ps[0]["markdown"] = ps[0]["markdown"].replace("共2小题", f"共{count}小题")
    ps[1]["markdown"] = ps[1]["markdown"].replace(
        r"$x^2=$\underline{\qquad}", r"$x^2=$_____，以及 $\underline{\quad\quad}$"
    )
    values, n = numbered_transcript(ps)
    assert n == 4 and values[1].count(r"\fillin") == 2
    ps[0]["markdown"] = ps[0]["markdown"].replace(f"共{count}小题", r"共$1+1$小题")
    assert numbered_transcript(ps) is None


def test_option_note_must_match_an_actual_closed_fourth_option():
    ps = _paper()
    values, _ = numbered_transcript(ps)
    for page, value in zip(ps, values):
        page.update(transcribed_markdown=page["markdown"], markdown=value)
    note = "待核对：第（1）题在本页末仅见前三个选项，第四个选项未出现在本页。"
    layout = dict(
        pages=[
            dict(page_index=i, figures=[], status="checked", warnings=[note] if i == 0 else [])
            for i in range(3)
        ],
        issues=[dict(page_index=0, reason=note, figure_ids=[], page_wide=True)],
        diagnostics={},
        page_texts=values,
    )
    complete = {i: {"layout": {"page_complete": True}} for i in range(3)}
    for flag in ("wrong_number", "incomplete", "extra_issue", "no_fourth"):
        copied = deepcopy(layout)
        pages = deepcopy(ps)
        joint = deepcopy(complete)
        if flag == "incomplete":
            joint[0]["layout"]["page_complete"] = False
        if flag == "extra_issue":
            copied["pages"][0]["warnings"].append("缺图")
        if flag == "wrong_number":
            copied["pages"][0]["warnings"] = [note.replace("（1）", "（3）")]
        if flag == "no_fourth":
            pages[1]["markdown"] = pages[1]["markdown"].replace(r"\item $3$", "")
        assert not record_joined_options(pages, copied, joint)
    assert record_joined_options(ps, layout, complete)
    assert not layout["issues"] and layout["diagnostics"]["joined_option_notices"][0]["source_number"] == 1


def test_main_evidence_may_repeat_once_as_targets_but_never_join_a_gap():
    _, references = transport.compact_pdf_metadata(messages(), plan(), [], {}, [])
    raw = {
        "metadata": {
            "items": [
                {
                    "id": "s1",
                    "knowledge_points": [
                        ["501", "main", ["Q1"], "题干直接的目标", ""],
                        ["502", "main", ["Q1", "Q2"], ["Q2"], "两处原文"],
                        ["503", "auxiliary", [1, 2], "原解步骤"],
                        ["504", "main", ["Q2", "Q1"], ["Q1"], "逆序"],
                        ["505", "main", ["Q1", "Q3"], ["Q1"], "跨题引用"],
                    ],
                }
            ],
            "splits": [],
        }
    }
    result = transport.expand_pdf_metadata(raw, references)
    a, b, c, d, e = result["metadata"]["items"][0]["knowledge_points"]
    assert "splits" not in result["metadata"]
    assert a["evidence"] == "问题1求出结果。" and a["target_evidence"] == [a["evidence"]]
    assert b["evidence"] == references.texts["s1"]["content"]
    assert c["evidence"] == references.texts["s1"]["answer_markdown"]
    assert "evidence" not in d and "evidence" not in e
    assert (
        transport._continuous_quote(
            ["Q1", "Q2"], references.lines["s1"], {"content": b["evidence"].replace("\n\n", "省略行")}
        )
        is None
    )


def test_explicit_spacing_and_nonempty_underlines_are_distinct():
    ps = _paper()
    ps[1]["markdown"] = ps[1]["markdown"].replace(
        r"$x^2=$\underline{\qquad}",
        r"$x^2=$\underline{\hspace{5em}}，$\underline{\hspace{2cm}}$，\underline{注意}",
    )
    pages, _ = numbered_transcript(ps)
    assert pages[1].count(r"\fillin") == 2 and r"\underline{注意}" in pages[1]


def test_spurious_page_warning_is_not_broadcast_to_neighbours():
    from mathbank.import_formula_review import mark_formula_risks

    first = "1．求数列通项。\n2． 给定以下数列。"
    second = "判断下列结论是否正确。\n3． 求集合。"
    whole = first + "\n\n" + second
    spans = [0, first.index("2．"), whole.index("3．"), len(whole)]
    diag = dict(
        source_matches=[
            dict(
                question_index=i,
                source_number=i + 1,
                field="content",
                source_start=a,
                source_end=b,
                source_excerpt=whole[a:b],
            )
            for i, (a, b) in enumerate(zip(spans, spans[1:]))
        ]
    )
    warning = "待核对：第（2）题在本页末结束，后续设问在下页。"
    for message, kept in [
        (warning, False),
        (warning + "图未能看清。", True),
        (warning.replace("（2）", "（1）"), True),
    ]:
        layout = {
            "pages": [{"page_index": 0, "warnings": [message], "status": "checked"}, {"page_index": 1}],
            "page_texts": [first, second],
            "issues": [{"page_index": 0, "reason": message}],
        }
        cards = [dict(content=whole[a:b]) for a, b in zip(spans, spans[1:])]
        mark_formula_risks(cards, deepcopy(diag), layout=layout)
        assert bool(layout["issues"]) == kept
        if not kept:
            assert [i for i, q in enumerate(cards) if q.get("source_review", {}).get("required")] == [1]


@pytest.mark.parametrize("choice_slot,expected", [("（", ""), ("（ ）", "（ ）"), ("（楼层）", "（楼层）")])
def test_choice_slot_is_removed_only_when_unpaired_at_choice_boundary(choice_slot, expected):
    pages = _paper()
    pages[0]["markdown"] = pages[0]["markdown"].replace(
        "则 $2x=$", "则 $2x=$" + choice_slot + "\n![插图](/static/uploads/tmp/sample.png)"
    )
    texts, count = numbered_transcript(pages)
    assert count == 4 and "则 $2x=$" + expected + "\n![插图]" in texts[0]


def test_separate_stems_count_only_with_unmodified_bound_ranges(tmp_path):
    from mathbank.pdf_transcription_scopes import (
        begin_pdf_transcription_witness,
        finish_pdf_transcription_witness,
        finalize_pdf_transcription_snapshot,
    )
    from mathbank.pdf_hybrid_plan import (
        PdfHybridPlanError,
        build_pdf_snapshot_hybrid_plan,
        require_pdf_snapshot_hybrid_plan,
    )
    from test_pdf_exam_structure import _page

    title = "一、选择题共1小题，共5分。\n"
    detail = "二、解答题共5小题，共50分。\n"
    exercises = [
        ("", ""),
        ("求正方形边长为 $3$ 时的面积。", "由面积公式，得 $3^2=9$。"),
        ("计算半径为 $4$ 的圆的周长。", r"圆的周长为 $8\pi$。"),
        ("写出两个奇数相加的结果的奇偶性。", "两奇数之和是偶数。"),
        ("在等边三角形中求每一个内角的度数。", r"三个角相等，所以每个角为 $60^\circ$。"),
        ("判断函数 $f(x)=x^3$ 在实数集上的单调性。", "由立方函数的性质，知函数严格递增。"),
    ]
    stems = [f"（{i}）（本小题10分）\n{s}" for i, (s, _) in enumerate(exercises, 1)]
    answers = [f"（{i}）（共10分）\n解：{a}" for i, (_, a) in enumerate(exercises, 1)]
    stems[0] = (
        r"（1）若 $a=1$，则 $a+1=$"
        + "\n"
        + r"\begin{choices}\item $1$\item $2$\item $3$\item $4$\end{choices}"
        + "\n"
        + detail
    )
    answers[0] = "（1）B\n" + detail
    pages = [
        _page(1, "\n".join([title] + stems)),
        _page(2, "参考答案\n" + title + "\n".join(answers[:5])),
        _page(3, answers[-1] + "\n" + "由此得出结论。" * 13),
    ]
    texts, count = numbered_transcript(pages)
    assert count == 6
    witnesses = {}
    layout = dict(pages=[], page_texts=texts, issues=[])
    message = "插图所在位置待核对。"
    for i, (page, text) in enumerate(zip(pages, texts)):
        nav = tmp_path / f"nav{i}.png"
        nav.write_bytes(b"synthetic page")
        ticket = begin_pdf_transcription_witness(str(nav), {"page_index": i})
        raw = page["markdown"]
        witnesses[i] = finish_pdf_transcription_witness(
            ticket, dict(markdown=raw.partition("\n")[2], layout=dict(page_complete=True, figures=[]))
        )
        page.update(markdown=text, transcribed_markdown=raw)
        layout["pages"].append(
            dict(
                page_index=i,
                page_number=i + 1,
                rotation=0,
                status="checked",
                figures=[],
                warnings=[message] if i == 2 else [],
            )
        )
    layout["issues"].append(dict(page_index=2, page_wide=True, figure_ids=[], reason=message))
    settings = dict(
        source="\n\n".join(text[text.index("\n") :] for text in texts),
        diagnostics={"pdf_numbered_exam": {"paired_questions": count}},
        source_document_sha256="c" * 64,
        source_pages=pages,
        layout_result=layout,
    )

    def build(threshold):
        snapshot = finalize_pdf_transcription_snapshot(
            **settings, witnesses=witnesses, transcript_normalizer=lambda v: v, figure_assets={}
        )
        return build_pdf_snapshot_hybrid_plan(
            **settings,
            source_review_evidence=snapshot,
            task_id="review",
            generation=0,
            min_metadata_source_characters=0,
            min_metadata_source_fraction=threshold,
        )

    plan = build(0)
    assert plan["mode"] == "hybrid" and plan["groups"][-1]["retain_review_draft"]
    policy = plan["reuse_policy"]
    left, right = plan["groups"][-1]["owned_ranges"][0]
    assert policy["retained_stem_characters"] == right - left and "retained_answer_characters" not in policy
    assert policy["metadata_source_fraction"] < policy["preserved_source_fraction"] < 1
    cutoff = policy["preserved_source_fraction"]
    assert build(cutoff)["mode"] == "hybrid" and build(cutoff + 0.001)["mode"] == "original"
    policy["retained_stem_characters"] += 1
    with pytest.raises(PdfHybridPlanError):
        require_pdf_snapshot_hybrid_plan(plan, task_id="review", generation=0)
    layout["issues"] = []
    assert build(cutoff)["mode"] == "original"


def test_real_risk_and_conserved_draft_may_share_one_identity_checked_request(monkeypatch):
    msgs = messages()
    raw = json.loads(msgs[1]["content"])
    last = raw["metadata_items"].pop()
    raw["split_groups"] = [dict(group_id="review"), dict(group_id="other", source_markdown="仍须完整拆题")]
    msgs[1]["content"] = json.dumps(raw)
    groups = [
        dict(route="metadata", _source_metadata_plan={}),
        dict(
            route="split",
            id="review",
            question_ids=["s6"],
            retain_transcribed_answer=True,
            retain_review_draft=True,
        ),
        dict(route="split", id="other", question_ids=["s7"]),
    ]
    questions = [
        dict(row, answer_markdown=row["original_answer_context"]) for row in [*raw["metadata_items"], last]
    ]
    questions.append(dict(id="s7"))
    cfg = dict(plan(), groups=groups, _inspection=dict(questions=questions))
    wire, ref = transport.compact_pdf_metadata(msgs, cfg, groups, {}, [])
    sent = json.loads(wire[1]["content"])
    assert sent["split_groups"] == [raw["split_groups"][1]]
    assert [r["id"] for r in sent["metadata_items"]] == ["s" + str(n) for n in range(1, 7)]
    other = dict(group_id="other", questions=[dict(source_id="s7", content="须保留的原响应")])
    reply = {"metadata": {"items": [dict(id="s" + str(n)) for n in range(1, 7)]}, "splits": [other]}
    expanded = transport.expand_pdf_metadata(deepcopy(reply), ref)
    assert expanded["splits"][0] == other and expanded["splits"][1]["group_id"] == "review"
    reply["splits"].append(dict(group_id="review", questions=[]))
    with pytest.raises(metadata.SourceMetadataIdentityError):
        transport.expand_pdf_metadata(reply, ref)


def test_reference_response_header_alias_only_for_clean_exact_envelope():
    wire, refs = transport.compact_pdf_metadata(messages(), plan(), [], {}, [])
    expected = [dict(id=key, question_type="fill_in_blank") for key in refs.lines]
    payload = dict(metadata_items=expected, split_groups=[])
    assert transport.expand_pdf_metadata(payload, refs) == dict(metadata=dict(items=expected), splits=[])
    for corrupt in (
        json.loads(wire[1]["content"]),
        dict(payload, splits=[]),
        dict(payload, split_groups=[{}]),
        dict(payload, metadata_items=[dict(row, content="echo") for row in expected]),
    ):
        assert "metadata" not in transport.expand_pdf_metadata(corrupt, refs)
    with pytest.raises(metadata.SourceMetadataIdentityError):
        transport.expand_pdf_metadata(dict(payload, metadata_items=expected + [expected[0]]), refs)


def test_answer_page_with_unknown_secondary_warning_keeps_entire_issue():
    from mathbank.import_formula_review import _answer_page_targets

    source = "2． 应用公式求面积。\n3． 因此结果为平方和。"
    matches = {
        1: [dict(field="answer_markdown", source_number=2, source_excerpt="2． 应用公式求面积。")],
        2: [
            dict(
                field="answer_markdown",
                source_number=3,
                source_excerpt="3． 因此结果为平方和。\n（续下页）",
            )
        ],
    }
    page = dict(warnings=["视觉检查未确认覆盖整页，请检查是否漏图。"])
    report = {"pdf_radical_candidates": {"3": 2}, "pdf_numbered_exam": {"paired_questions": 5}}
    notices = ["第（3）题后续在下页，本页已完整转录。", "第(2)题的上标需检查。"]

    def check(messages=notices, data=report, links=matches):
        return _answer_page_targets(
            messages, page, links, {1: {3}, 2: {3, 4}}, {1: {2}, 2: {3}}, 3, data, source
        )

    assert set(check()) == {1, 2}
    for unsafe in ("第（2）题疑似漏图。", "第8题正文公式。", "尚有另一段未完成。", "第2题表格未核实。"):
        assert not check(notices + [unsafe])
    assert not check(data={"pdf_numbered_exam": {"paired_questions": 5}})
    assert not check(links={2: matches[2]})


@pytest.mark.parametrize(
    "note",
    [
        "待核对：第(1)题本页仅见(A)(B)(C)三个选项，(D)项本页未出现，按跨页例外处理。",
        "待核对：第（1）题本页仅见（A）（B）（C）三项，选项（D）未在本页出现；按跨页规则未补写。",
    ],
)
def test_choice_notice_alternate_wording_cannot_hide_an_additional_issue(note):
    from mathbank.pdf_exam_structure import _OPTION_NOTICE

    assert _OPTION_NOTICE.fullmatch(note)[1] == "1"
    for wrong in (note.replace("A", "D"), note + "图未显示", note.replace("D", "B")):
        assert not _OPTION_NOTICE.fullmatch(wrong)
