"""MCP classroom workflows. Every file is a disposable fixture."""
from __future__ import annotations

import base64
from functools import partial
import io
import itertools
import json
import sqlite3
import zipfile

from PIL import Image
import pytest

from mathbank import mcp_paper_drafts as drafts, mcp_tools as tools, mcp_workspace as workspace
from mathbank.agent_reads import AgentReader
from mathbank.mcp_papers import _match
from test_mcp_tools import call, library, ok, update  # noqa: F401


@pytest.fixture(autouse=True)
def exchange(tmp_path, monkeypatch):
    monkeypatch.setattr(workspace, "MCP_WORKSPACE_DIR", tmp_path / ".system_generated/assistant")


@pytest.fixture
def history(library):
    db = sqlite3.connect(library[0])
    try:
        db.executescript("""
        CREATE TABLE papers(id INTEGER PRIMARY KEY,title TEXT,subtitle TEXT,paper_type TEXT,total_score INTEGER,
                            created_at TEXT,metadata_json TEXT);
        CREATE TABLE paper_questions(id INTEGER PRIMARY KEY,paper_id INTEGER,question_id INTEGER,order_index INTEGER,score INTEGER);
        INSERT INTO papers VALUES
          (1,'函数周测_1','100%','quiz',15,'2026-10-10 15:59:59','{}'),
          (4,'周测2','几何','exam',8,'2026-10-10T16:00:00','{}'),
          (7,'周测3','无题','exam',0,'2026-10-11 16:00:00','{}');
        INSERT INTO paper_questions VALUES(1,1,12,1,10),(2,1,3,2,5),(3,4,3,1,8);
        UPDATE questions SET question_type='single_choice' WHERE id=3;
        UPDATE questions SET usage_count=3 WHERE id=9;
        """)
        db.execute("UPDATE papers SET metadata_json=? WHERE id=1",
                   (json.dumps({"private": "NEVER_RETURN", "question_overrides": {
                       "3": {"content_override": "DO_NOT_COPY"}}}),))
        db.commit()
    finally:
        db.close()
    return library


def test_saved_history_dates_order_overrides_and_live_ranks(history):
    before = history[0].read_bytes()
    rows = ok(history, "search_papers", query="周测", page_size=2)
    assert rows["total"] == 3 and rows["next_page"] == 2
    assert [p["paper_id"] for p in rows["items"]] == [7, 4]
    assert ok(history, "search_papers", query="%", page=4)["total"] == 1
    assert ok(history, "search_papers", query="_")["items"][0]["question_count"] == 2
    assert ok(history, "search_papers", paper_type="exam")["total"] == 2
    local = ok(history, "search_papers", since="2026-10-11", until="2026-10-11")
    assert [p["paper_id"] for p in local["items"]] == [4]
    result = ok(history, "get_paper", paper_id=1)
    assert result["total_score"] == 15 and result["has_content_overrides"]
    assert [(r["id"], r["seq_num"], r["paper_number"], r["score"]) for r in result["items"]] == [
        (3, 1, 1, 5), (12, 3, 2, 10)]
    assert result["items"][0]["has_content_override"] and not result["items"][1]["has_content_override"]
    assert "NEVER_RETURN" not in str(result) and "DO_NOT_COPY" not in str(result)
    assert "answer_markdown" not in str(result) and "review" not in result["items"][0]
    assert ok(history, "get_paper", paper_id=7)["items"] == []
    assert ok(history, "get_paper", paper_id=1, page=2, page_size=1)["items"][0]["paper_number"] == 2
    assert history[0].read_bytes() == before and not workspace.MCP_WORKSPACE_DIR.exists()
    update(history, "UPDATE papers SET metadata_json=? WHERE id=1", '{"section_order":["detailed_answer"]}')
    update(history, "UPDATE questions SET display_order=1 WHERE id=12")
    assert ok(history, "get_paper", paper_id=1)["items"][0]["seq_num"] == 1


@pytest.mark.parametrize(("scope", "expected"), [
    ({"used_in_papers": False}, {9}), ({"used_in_papers": True}, {3, 12}),
    ({"used_in_papers": False, "exclude_related": True}, set()),
    ({"exclude_paper_ids": [4]}, {9, 12}), ({"exclude_paper_ids": [4], "exclude_related": True}, {12}),
    ({"exclude_paper_ids": [1, 4]}, {9}), ({"exclude_paper_ids": [4], "exclude_ids": [12]}, {9}),
    ({"used_in_papers": True, "exclude_ids": [3]}, {12}),
    ({"exclude_ids": [3], "exclude_related": True}, {12}),
])
def test_exclusions_before_counts_pagination_sampling(history, scope, expected):
    page = ok(history, "search_questions", **scope, page_size=1)
    assert page["total"] == len(expected)
    assert ok(history, "get_statistics", **scope, group_by=["type"])["total"] == len(expected)
    assert {q["id"] for q in ok(history, "sample_questions", **scope, sample_size=20)["items"]} == expected
    assert {q["id"] for q in ok(history, "search_questions", **scope)["items"]} == expected


def test_matching_all_three_by_three_graphs_against_brute_force():
    # Include empty, overlapping, identical and Hall-deficient sets.
    keys = range(3)
    for bits in range(1 << 9):
        pools = [[(key, key + 1) for key in keys if bits & (1 << (3 * i + key))] for i in keys]
        chosen = _match(pools, [1] * 3)
        flat = [x for group in chosen for x in group]
        assert len(flat) == len(set(flat))
        assert all(len(group) <= 1 and (not group or (group[0] - 1, group[0]) in pool)
                   for group, pool in zip(chosen, pools))
        best = max(len(set(choice) - {None}) for choice in itertools.product(
            *[[None] + [k for k, _ in pool] for pool in pools]))
        assert len(flat) == best


def test_plan_overlapping_groups_shortage_and_no_automatic_relaxation(library):
    before = library[0].read_bytes()
    spec = dict(groups=[dict(count=2, score=5, label="基础"), dict(count=1, score=12, knowledge_point_codes=["p1"])],
                seed="课堂", avoid_related=False)
    answer = ok(library, "plan_paper", **spec)
    assert answer == ok(library, "plan_paper", **spec)
    assert answer["complete"] and answer["total_score"] == 22 and answer["groups"][1]["ids"] == [3]
    assert set(answer["groups"][0]["ids"]) == {9, 12}
    assert answer["selection"]["scores"] == [5, 5, 12]
    assert [q["id"] for q in answer["items"]] == answer["selection"]["ids"]
    assert all("content" not in q and "answer_markdown" not in q for q in answer["items"])
    spec.pop("avoid_related")
    result = ok(library, "plan_paper", **spec)
    assert not result["complete"] and result["selected"] == 2
    assert result["groups"][0]["shortfall"] == 1 and result["groups"][0]["candidate_count"] == 3
    assert result["groups"][0]["distinct_count"] == 2 and "selection" not in result
    assert ok(library, "plan_paper", groups=[dict(count=3, source="根本不存在")])["selected"] == 0
    assert library[0].read_bytes() == before and not workspace.MCP_WORKSPACE_DIR.exists()


def test_plan_shared_variant_uses_matching_member_and_history(history):
    for seed in ("a", "b", "晚自习"):
        args = dict(groups=[dict(count=1, qtype="single_choice"),
                            dict(count=1, qtype="detailed_answer", has_answer=True)], seed=seed)
        result = ok(history, "plan_paper", **args)
        assert not result["complete"] and result["selected"] == 1
        result = ok(history, "plan_paper", **args, avoid_related=False)
        assert result["selection"]["ids"] == [3, 9]
    only = ok(history, "plan_paper", groups=[dict(count=3)], exclude_paper_ids=[4])
    assert [q["id"] for q in only["items"]] == [12]
    assert ok(history, "plan_paper", groups=[dict(count=2)], used_in_papers=False)["selected"] == 0
    assert ok(history, "plan_paper", groups=[dict(count=1)], avoid_related=False,
              used_in_papers=False)["selection"]["ids"] == [9]


@pytest.mark.parametrize(("name", "args"), [
    ("get_paper", {}), ("get_paper", {"paper_id": 0}), ("get_paper", {"paper_id": 99}),
    ("get_paper", {"draft_id": "../path"}), ("get_paper", {"draft_id": "a"*32, "paper_id": 1}),
    ("search_papers", {"since": "2026-04-31"}), ("search_papers", {"page_size": 21}),
    ("plan_paper", {"groups": []}), ("plan_paper", {"groups": [{"count": 1, "score": 101}]}),
    ("plan_paper", {"groups": [{"count": 100}, {"count": 1}]}),
    ("plan_paper", {"groups": [{"count": True}]}), ("plan_paper", {"groups": [{"count": 1, "sql": "select"}]}),
    ("plan_paper", {"groups": [{"count": 1}], "exclude_paper_ids": [3]}),
    ("search_questions", {"exclude_ids": [123]}), ("get_statistics", {"exclude_paper_ids": [4, 4]}),
    ("stage_paper", {"ids": [3, 3], "title": "草稿"}), ("stage_paper", {"ids": [3], "title": "x", "scores": [101]}),
    ("stage_paper", {"ids": [3], "title": "x", "scores": []}),
    ("stage_paper", {"ids": [3], "title": "x", "paper_type": "exam_19"}),
    ("stage_paper", {"ids": [3], "title": "x", "path": "/tmp/secret"}),
    ("export_paper", {"draft_id": "a"*32, "ids": [3]}), ("export_paper", {"ids": [3]}),
])
def test_invalid_inputs_fail_closed(history, name, args):
    result = call(history, name, **args)
    assert result["isError"] and "/tmp/secret" not in str(result)
    assert not workspace.MCP_WORKSPACE_DIR.exists()


def test_no_history_does_not_silently_allow_reuse(library):
    assert not ok(library, "get_capabilities")["saved_papers_available"]
    assert call(library, "search_papers")["isError"]
    assert call(library, "plan_paper", groups=[{"count": 1}], used_in_papers=False)["isError"]
    assert ok(library, "plan_paper", groups=[{"count": 1}], exclude_ids=[3])["selection"]["ids"] == [12]


def test_paper_staging_replay_digest_web_loading_and_student_export(history, monkeypatch):
    before = history[0].read_bytes()
    monkeypatch.setattr(drafts, "AgentReader", partial(AgentReader, history[0], uploads_dir=history[1]))
    result = ok(history, "plan_paper", groups=[dict(count=1, source="题集", score=12),
                                              dict(count=1, source="讲义A")])
    selected = result["selection"]
    assert selected["ids"] == [12, 3]
    for bad in ({"ids": [3, 12]}, {"scores": [5, 5]}, {"selection_sha256": "b"*64}):
        assert call(history, "stage_paper", title="课堂", **{**selected, **bad})["isError"]
    args = dict(title="课堂", **selected, solution_space_lines=[4, 0])
    staged = ok(history, "stage_paper", **args)
    key = staged["draft_id"]
    assert staged["seq_nums"] == [1, 3] and staged["total_score"] == 17
    assert staged == ok(history, "stage_paper", **args)
    assert len(workspace.records("paper_drafts")) == 1
    stored = workspace.manifest("paper_drafts", key)
    assert "seq_nums" not in stored["paper"] and "证明" not in str(stored)
    assert drafts.browser_draft(key)["questions"] == [
        {"id": 3, "score": 5, "solution_space_lines": 0},
        {"id": 12, "score": 12, "solution_space_lines": 4}]
    assert [q["id"] for q in ok(history, "get_paper", draft_id=key)["items"]] == [3, 12]
    assert ok(history, "search_papers")["total"] == 3
    student = ok(history, "export_paper", draft_id=key, format="tex")
    assert student["seq_nums"] == [1, 3] and student["edition"] == "student"
    with zipfile.ZipFile(student["local_path"]) as z:
        assert "完整答案" not in z.read("试卷正文.tex").decode()
    assert history[0].read_bytes() == before
    update(history, "UPDATE questions SET usage_count=usage_count+1, display_order=99 WHERE id=3")
    assert [item["seq_num"] for item in ok(history, "get_paper", draft_id=key)["items"]] == [3, 2]
    assert drafts.browser_draft(key)["questions"][0]["id"] == 3
    update(history, "UPDATE questions SET answer_markdown='已纠正' WHERE id=3")
    assert call(history, "export_paper", title="练习", **selected)["isError"]
    assert call(history, "export_paper", draft_id=key)["isError"]
    assert call(history, "get_paper", draft_id=key)["isError"]
    with pytest.raises(workspace.WorkspaceError, match="变动"):
        drafts.browser_draft(key)
    assert len(workspace.records("exports")) == 1


def test_cancelled_removed_tampered_or_deleted_draft(library):
    args = dict(seq_nums=[1], title="练习")
    assert tools.call_tool("stage_paper", args, reader_factory=partial(AgentReader, library[0]),
                           cancelled=lambda: True)["isError"]
    key = ok(library, "stage_paper", **args)["draft_id"]
    record = workspace.folder("paper_drafts", key) / "record.json"
    orig = record.read_bytes()
    draft = json.loads(orig)
    draft["paper"]["scores"][0] = 88
    record.write_bytes(workspace.encode(draft))
    assert call(library, "export_paper", draft_id=key)["isError"]
    record.write_bytes(orig)
    update(library, "DELETE FROM questions WHERE id=3")
    assert call(library, "export_paper", draft_id=key)["isError"]
    workspace.remove("paper_drafts", key)
    assert call(library, "get_paper", draft_id=key)["isError"]


def test_inline_role_order_student_projection_missing_shared_and_size_limit(library, monkeypatch):
    for i, name in enumerate(("body", "answer", "review", "private")):
        file = library[1] / (name + ".png")
        Image.new("RGB", (11 + i, 14)).save(file)
        file.write_bytes(file.read_bytes() + b"PRIVATE_TRAILER")
    update(library, "UPDATE questions SET content=?,answer_markdown=?,review=?,tikz_reference_image_path=? WHERE id=3",
           "题干![](/static/uploads/lost.png)![](/static/uploads/body.png)",
           "答案![](/static/uploads/answer.png)![](/static/uploads/body.png)",
           "评析![](/static/uploads/review.png)", "/static/uploads/private.png")
    update(library, "UPDATE questions SET content=? WHERE id=9", "![](/static/uploads/body.png)")
    result = call(library, "get_questions", ids=[3, 9], image_roles=["content", "review", "answer"])
    roles = result["structuredContent"]["images"]
    assert [(r["id"], r["role"], r["index"], r.get("image_number")) for r in roles] == [
        (3, "content", 1, None), (3, "content", 2, 1), (3, "review", 1, 2),
        (3, "answer", 1, 3), (3, "answer", 2, 1), (9, "content", 1, 4)]
    assert roles[0]["status"] == "missing" and not result["structuredContent"]["images_complete"]
    assert "private.png" not in str(result)
    for row in roles[1:]:
        single = call(library, "get_question_images", id=row["id"], role=row["role"], index=row["index"])
        assert single["content"][1] == result["content"][row["image_number"]]
    for data, width in zip(result["content"][1:], [11, 13, 12, 11], strict=True):
        raw = base64.b64decode(data["data"])
        assert b"PRIVATE_TRAILER" not in raw
        with Image.open(io.BytesIO(raw)) as im:
            assert im.width == width
    safe = ok(library, "get_questions", ids=[3], profile="student", image_roles=["content"])
    assert all(s not in str(safe) for s in ("答案", "评析", "review", "'answer'", "answer.png", "private.png", "local_path"))
    assert set(safe["items"][0]) == {"id", "seq_num", "source", "question_type", "content", "revision_sha256",
                                     "assets", "image_count", "has_images"}
    assert safe["items"][0]["image_count"] == 2
    assert "images" not in ok(library, "get_questions", ids=[3])
    assert call(library, "get_questions", ids=[3], profile="student", image_roles=["answer"])["isError"]
    assert call(library, "get_questions", ids=[3], image_roles=["reference"])["isError"]
    assert call(library, "get_questions", ids=[3], image_roles=["answer", "answer"])["isError"]
    size = len(base64.b64decode(result["content"][1]["data"]))
    monkeypatch.setattr(tools, "IMAGE_LIMIT", size)
    compact = call(library, "get_questions", ids=[3, 9], image_roles=["content"])
    assert len(compact["content"]) == 2 and compact["structuredContent"]["images"][-1]["status"] == "deferred"


def test_image_filter_checks_references_not_files_or_answer_only_images(library, monkeypatch):
    update(library, "UPDATE questions SET image_paths=?,answer_markdown=? WHERE id=3",
           '["/static/uploads/solution.png"]', "解答![](/static/uploads/solution.png)")
    update(library, "UPDATE questions SET content=?,tikz_reference_image_path=?,image_paths=? WHERE id=9",
           "代码 `![](/static/uploads/inline.png)`", "/static/uploads/ref.png", '["/static/uploads/ref.png"]')
    update(library, "UPDATE questions SET content=? WHERE id=12", "图![](/static/uploads/missing.png)")

    def forbidden(*args):
        pytest.fail("Filtering must not access files")

    monkeypatch.setattr(AgentReader, "_assets", forbidden)
    assert ok(library, "get_statistics", has_content_images=False)["total"] == 2
    assert ok(library, "search_questions", has_content_images=True)["items"][0]["id"] == 12
    assert ok(library, "plan_paper", groups=[dict(count=1, has_content_images=True)])["selection"]["ids"] == [12]
    update(library, "UPDATE questions SET image_paths=? WHERE id=3", '["legacy.png"]')
    update(library, "UPDATE questions SET content_tikz_assets=? WHERE id=9", '[{"image_path":"tikz.png"}]')
    assert ok(library, "sample_questions", has_content_images=True, sample_size=2)["total"] == 3


def test_inline_image_limit_preserves_indices(library):
    paths = [f"/static/uploads/figure{n}.png" for n in range(10)]
    for n in range(10):
        Image.new("RGB", (12 + n, 5)).save(library[1] / f"figure{n}.png")
    update(library, "UPDATE questions SET image_paths=? WHERE id=3", json.dumps(paths))
    response = call(library, "get_questions", ids=[3], image_roles=["content"])
    assert len(response["content"]) == 9
    images = response["structuredContent"]["images"]
    assert len(images) == 10 and [m["status"] for m in images[-2:]] == ["deferred", "deferred"]
    assert ok(library, "get_question_images", id=3, index=images[9]["index"])["width"] == 21


def test_student_and_single_stem_never_probe_teacher_files(library, monkeypatch):
    from mathbank import tiered_storage
    for name in ("body", "solution", "teacher", "reference"):
        Image.new("RGB", (8, 9)).save(library[1] / (name + ".png"))
    update(library, "UPDATE questions SET content=?,answer_markdown=?,review=?,tikz_reference_image_path=? WHERE id=3",
           "![](/static/uploads/body.png)", "![](/static/uploads/solution.png)",
           "![](/static/uploads/teacher.png)", "/static/uploads/reference.png")
    seen = []

    def record(path):
        seen.append(path.name)
        return path

    monkeypatch.setattr(tiered_storage, "readable_path", record)
    monkeypatch.setattr(tools, "readable_path", record)
    student = ok(library, "get_questions", ids=[3], profile="student", image_roles=["content"])
    assert student["images_complete"]
    assert ok(library, "get_question_images", id=3, role="content")["width"] == 8
    assert set(seen) == {"body.png"}


def test_compact_candidates_keep_ids_and_revisions_without_truncating_silently(library):
    update(library, "UPDATE questions SET content=?,source=? WHERE id=3", "长题" * 300, "意外的长来源" * 60)
    for tool, args in (("search_questions", {}), ("sample_questions", {"sample_size": 2, "seed": "abc"})):
        full = ok(library, tool, **args)
        compact = ok(library, tool, **args, compact=True)
        assert compact["compact"] and full["total"] == compact["total"]
        assert len(json.dumps(compact)) < len(json.dumps(full))
        for left, right in zip(full["items"], compact["items"], strict=True):
            for field in ("id", "seq_num", "revision_sha256", "has_images", "has_answer", "question_type"):
                assert left[field] == right[field]
            if right["id"] == 3:
                assert right["source_truncated"] and right["content_truncated"]
                assert len(right["source"]) == 180 and len(right["content_preview"]) == 160
    catalog = {t["name"]: t for t in tools.list_tools()}
    assert {"title", "ids", "selection_sha256"} <= set(catalog["stage_paper"]["inputSchema"]["properties"])
    assert "title" in catalog["stage_paper"]["inputSchema"]["required"]
    assert "groups" in catalog["plan_paper"]["inputSchema"]["required"]
    assert "count" in catalog["plan_paper"]["inputSchema"]["$defs"]["Quota"]["required"]


def test_standard_template_rejects_extra_custom_type(library):
    questions = ["single_choice"] * 8 + ["multi_choice"] * 3 + ["fill_in_blank"] * 3 + ["detailed_answer"] * 5
    db = sqlite3.connect(library[0])
    try:
        db.executemany("INSERT INTO questions(id,question_type,content) VALUES(?,?,'课堂练习')",
                       enumerate(questions + ["custom"], 20))
        db.commit()
    finally:
        db.close()
    args = dict(title="标准测试", paper_type="exam_19")
    assert ok(library, "stage_paper", **args, ids=list(range(20, 39)))["count"] == 19
    assert call(library, "export_paper", **args, ids=list(range(20, 40)))["isError"]
    assert call(library, "stage_paper", **args, ids=list(range(20, 40)))["isError"]


def test_saved_partial_exam_19_reports_the_printed_number_even_on_later_pages(history):
    update(history, "UPDATE papers SET paper_type='exam_19' WHERE id=1")
    update(history, "UPDATE questions SET question_type='fill_in_blank' WHERE id=3")
    update(history, "UPDATE questions SET question_type='detailed_answer' WHERE id=12")
    first = ok(history, "get_paper", paper_id=1, page_size=1)
    last = ok(history, "get_paper", paper_id=1, page_size=1, page=2)
    assert [p["items"][0]["paper_number"] for p in (first, last)] == [12, 15]
    assert [p["items"][0]["seq_num"] for p in (first, last)] == [1, 3]
