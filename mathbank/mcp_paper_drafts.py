"""Shared MCP paper inputs and revision-bound handoff to the teacher's browser."""
from __future__ import annotations

import hashlib
import re
from typing import Annotated, Literal

from pydantic import Field

from mathbank import mcp_workspace as workspace
from mathbank.agent_reads import AgentReader
from mathbank.curriculums import DEFAULT_QUESTION_TYPES
from mathbank.mcp_tools import Arguments, Number
from mathbank.mcp_workspace import WorkspaceError
from mathbank.paper_layout import MAX_SOLUTION_LINES
from mathbank.question_types import paper_type_order

Hash = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
PaperType = Literal["quiz", "exam", "exam_19"]
MAX_PAPER_SIZE = 100


class PaperInput(Arguments):
    title: str = Field(min_length=1, max_length=80, description="试卷标题，使用普通文字")
    subtitle: str = Field("", max_length=120)
    ids: list[Number] | None = Field(None, min_length=1, max_length=MAX_PAPER_SIZE, description="库内稳定 ID，和 seq_nums 二选一")
    seq_nums: list[Number] | None = Field(None, min_length=1, max_length=MAX_PAPER_SIZE, description="本次网页题号，请先核对")
    paper_type: PaperType = Field("quiz", description="小测、试卷、标准 19 题试卷")
    scores: list[int] | None = Field(None, max_length=MAX_PAPER_SIZE, description="按输入顺序的分值，默认每题 5 分")
    solution_space_lines: list[int] | None = Field(None, max_length=MAX_PAPER_SIZE, description="对应每题的留白行数")
    revision_sha256: list[Hash] | None = Field(None, max_length=MAX_PAPER_SIZE, description="可选，按输入顺序核对每题的修订哈希")
    selection_sha256: Hash | None = Field(None, description="可选，原样传 plan_paper 的整组选题校验值，核对题目、顺序及分值")
    show_secret: bool = False
    show_notice: bool = False


def selection_hash(items, scores):
    return hashlib.sha256(workspace.encode([
        [item["id"], item["paper_revision_sha256"], score] for item, score in zip(items, scores)
    ])).hexdigest()


def read_selection(reader, args, *, profile, max_score=100):
    """Keep preview, draft, web adoption and export on the same validation rules."""
    if (args.ids is None) == (args.seq_nums is None):
        raise WorkspaceError("请提供 ids 或 seq_nums 中的一项。")
    if not args.title or re.search(r"[\x00-\x1f\x7f]", args.title + args.subtitle):
        raise WorkspaceError("请提供试卷标题，标题和副标题只接受单行文字。")
    count = len(args.ids or args.seq_nums)
    for values in (args.scores, args.solution_space_lines, args.revision_sha256):
        if values is not None and len(values) != count:
            raise WorkspaceError("分值、留白行数和版本校验值应与题目数量一致。")
    scores = args.scores if args.scores is not None else [5] * count
    if any(not 0 <= score <= max_score for score in scores):
        raise WorkspaceError(f"每题分值应为 0 到 {max_score} 的整数。")
    if any(not 0 <= n <= MAX_SOLUTION_LINES for n in args.solution_space_lines or []):
        raise WorkspaceError(f"每题留白应为 0 到 {MAX_SOLUTION_LINES} 行。")
    items = reader.get_questions(ids=args.ids, seq_nums=args.seq_nums, profile=profile, include_paper_revision=True)["items"]
    if len(items) != count:
        raise WorkspaceError("所选题目已删除或不存在，请重新核对。")
    if ((args.revision_sha256 and args.revision_sha256 != [q["revision_sha256"] for q in items])
            or (args.selection_sha256 and args.selection_sha256 != selection_hash(items, scores))):
        raise WorkspaceError("所选题目的内容、顺序或分值已变动，请重新取题核对。")
    types = reader.metadata.get("question_types") or DEFAULT_QUESTION_TYPES
    order = paper_type_order([q["question_type"] for q in items], args.paper_type, types)
    if args.paper_type == "exam_19" and (count != 19 or [
            sum(q["question_type"] == k for q in items) for k in order] != [8, 3, 3, 5]):
        raise WorkspaceError("标准 19 题卷须为单选 8、多选 3、填空 3、解答 5。其他组合请选择 exam 或 quiz。")
    data = []
    for i, item in enumerate(items):
        entry = {"question": item, "score": scores[i]}
        if args.solution_space_lines is not None:
            entry["solution_space_lines"] = args.solution_space_lines[i]
        data.append(entry)
    data.sort(key=lambda entry: order.index(entry["question"]["question_type"]))
    return data, types


def draft_input(key):
    item = workspace.manifest("paper_drafts", key)
    try:
        payload = item["paper"]
        digest = hashlib.sha256(workspace.encode(payload)).hexdigest()
        if digest[:32] != key or digest != item["sha256"]:
            raise ValueError
        paper = PaperInput.model_validate(payload)
        if (not paper.ids or not paper.scores or not paper.selection_sha256 or paper.seq_nums
                or item["title"] != paper.title or item["count"] != len(paper.ids)
                or item["total_score"] != sum(paper.scores) or item["paper_type"] != paper.paper_type):
            raise ValueError
        return paper
    except (ValueError, KeyError, TypeError):
        raise WorkspaceError("助手选题记录校验失败，请重新暂存。") from None


def stage_paper(reader, args, cancelled):
    data, _ = read_selection(reader, args, profile="candidate")
    questions = [entry["question"] for entry in data]
    scores = [entry["score"] for entry in data]
    # Store only stable references, never full questions, answers, file paths or a volatile sequence.
    payload = args.model_dump(exclude={"seq_nums", "revision_sha256"}, exclude_none=True)
    payload.update(ids=[q["id"] for q in questions], scores=scores, selection_sha256=selection_hash(questions, scores))
    if args.solution_space_lines is not None:
        payload["solution_space_lines"] = [entry["solution_space_lines"] for entry in data]
    digest = hashlib.sha256(workspace.encode(payload)).hexdigest()
    key = digest[:32]
    if cancelled():
        raise WorkspaceError("已取消暂存。")
    try:
        workspace.folder("paper_drafts", key)
    except FileNotFoundError:
        with workspace.staging("paper_drafts") as stage:
            if cancelled():
                raise WorkspaceError("已取消暂存。")
            workspace.publish(stage, "paper_drafts", {
                "title": args.title, "count": len(questions), "total_score": sum(scores),
                "paper_type": args.paper_type, "paper": payload, "sha256": digest,
            }, key=key)
    draft_input(key)
    return {"draft_id": key, "title": args.title, "count": len(questions), "total_score": sum(scores),
            "seq_nums": [q["seq_num"] for q in questions], "status": "staged",
            "next": "在「试卷记录」刷新记录，选择「助手选题」后点「载入选题」。尚未写入正式试卷或改变当前选题篮。"}


def browser_draft(key):
    """Validate before adoption. The paper editor loads the full questions via its usual route."""
    paper = draft_input(key)
    with AgentReader(include_reference_images=False) as reader:
        data, _ = read_selection(reader, paper, profile="candidate")
    for entry in data:
        entry["id"] = entry.pop("question")["id"]
    return {"title": paper.title, "subtitle": paper.subtitle, "paper_type": paper.paper_type,
            "show_notice": paper.show_notice, "show_secret": paper.show_secret, "questions": data}
