"""MCP proposes edits in a private workspace. Only the teacher's browser can approve them."""
from __future__ import annotations

from collections import Counter
import hashlib
import re

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from mathbank import mcp_workspace as ws
from mathbank.agent_reads import _revision
from mathbank.fillin import normalize_fillin_macro
from mathbank.mcp_intake import Token
from mathbank.mcp_paper_drafts import Hash
from mathbank.mcp_question_format import TEXT_FIELDS, format_issue
from mathbank.mcp_tools import Arguments, Number
from mathbank.question_assets import image_reference_spans, image_search_spans


MAX_CHANGES = 20
RECEIPT_PREFIX = "mce:"


class Changes(BaseModel):
    # Preserve surrounding TeX whitespace. Missing means untouched, null is never a deletion.
    model_config = ConfigDict(extra="forbid", strict=True)
    content: str | None = Field(None, min_length=1, max_length=50000)
    answer_markdown: str | None = Field(None, max_length=50000)
    review: str | None = Field(None, max_length=8000)
    source: str | None = Field(None, max_length=500)
    tags: str | None = Field(None, max_length=1000)
    question_type: str | None = Field(None, min_length=1, max_length=100)
    difficulty: str | None = Field(None, min_length=1, max_length=100)


class Correction(Arguments):
    id: Number = Field(description="get_questions 返回的原题稳定 ID，不能用网页题号代替")
    revision_sha256: Hash = Field(description="从同次 get_questions 原样复制的修订值")
    changes: Changes = Field(description="仅写需要修改的字段，每个字段给出完整新值。保持各处图片引用及顺序")
    reason: str = Field(min_length=1, max_length=600, description="给教师的校订理由和核验依据，不写入题文或评析")


class ProposeCorrections(Arguments):
    title: str = Field("原题校订", min_length=1, max_length=100)
    items: list[Correction] = Field(min_length=1, max_length=MAX_CHANGES)


class CorrectionStatus(Arguments):
    proposal_id: Token


CORRECTION_TOOLS = {
    "propose_corrections": (ProposeCorrections,
        "仅按教师要求为 1–20 道已有题提交校订建议。先读原题核对，按稳定 ID、修订值和字段完整新值提交。"
        "不直接改库。由教师在「系统设置 → AI 助手接入 → 原题校订」对照、勾选、应用或撤回。"),
    "get_correction_status": (CorrectionStatus, "按校订编号查询每道题的待审、已应用、已撤回、已变化或已删除状态，不执行修改。"),
}


def digest(value):
    return hashlib.sha256(ws.encode(value)).hexdigest()


def revision(row):
    # Paper use and display renumbering do not change what a teacher is reviewing.
    return _revision({k: v for k, v in row.items() if k not in {"display_order", "usage_count"}})


def _image_references(value):
    return ([url for _, _, url in image_reference_spans(value, local_only=False)],
            [url for _, _, url in image_reference_spans(value, local_only=False, tex_comments=False)],
            [value[a:b] for a, b in image_search_spans(value)],
            re.findall(r"(?i)static/(?:test_)?uploads/[^\s)\]}>\x22']+|<img\b|!\[|\\includegraphics\b", value))


def validate_update(row, changes, *, types, levels):
    if not changes or set(changes) - set(Changes.model_fields):
        raise ws.WorkspaceError("请只提交需要校订的字段。")
    for field, value in changes.items():
        if value is None or re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", value):
            raise ws.WorkspaceError("校订不能使用 null 或不可见控制字符。")
        if field in TEXT_FIELDS:
            if "[[图" in value or _image_references(value) != _image_references(row.get(field) or ""):
                raise ws.WorkspaceError("请原样保留这个字段的配图引用和次序。增删、替换、移动图片请用网页编辑。")
    if "question_type" in changes and changes["question_type"] not in types:
        raise ws.WorkspaceError("题型不在本题库可用范围内。")
    if "difficulty" in changes and changes["difficulty"] not in levels:
        raise ws.WorkspaceError("难度不在本题库可用范围内。")
    if "content" in changes or "question_type" in changes:
        merged = {**row, **changes}
        if not merged["content"].strip():
            raise ws.WorkspaceError("题干不能为空。")
        issue = format_issue({**{k: merged.get(k) or "" for k in TEXT_FIELDS},
                              "question_type": merged["question_type"], "figures": []})
        if issue:
            raise ws.WorkspaceError(issue)


def load_proposal(key):
    item = ws.manifest("corrections", key)
    try:
        body = item["proposal"]
        if (digest(body) != item["sha256"] or key != body["request_sha256"][:32]
                or item["title"] != body["title"] or item["count"] != len(body["items"])
                or not 1 <= len(body["items"]) <= MAX_CHANGES):
            raise ValueError
        ids = set()
        for change in body["items"]:
            if (type(change["id"]) is not int or change["id"] <= 0 or change["id"] in ids
                    or not change["after"] or change["before"].keys() != change["after"].keys()
                    or any(v is not None and not isinstance(v, str) for v in change["before"].values())
                    or not isinstance(change["reason"], str)):
                raise ValueError
            Changes.model_validate(change["after"])
            ids.add(change["id"])
        return item
    except (KeyError, TypeError, ValueError, AttributeError, ValidationError):
        raise ws.WorkspaceError("校订记录已损坏或不完整，请重新核对。") from None


def _stage(reader, args, cancelled):
    ids = [c.id for c in args.items]
    if len(set(ids)) != len(ids):
        raise ws.WorkspaceError("同一题只提交一次，请合并该题要修改的字段。")
    request_hash = digest(args.model_dump(exclude_unset=True))
    key = request_hash[:32]
    try:
        ws.folder("corrections", key)
    except FileNotFoundError:
        pass
    else:
        existing = load_proposal(key)
        if existing["proposal"]["request_sha256"] != request_hash:
            raise ws.WorkspaceError("校订编号冲突，请核对已有记录。")
        return existing
    rows = {r["id"]: r for r in reader._rows_by_id(ids)}
    caps = reader.capabilities()
    types = {item["value"] for item in caps["question_types"]}
    levels = {item["value"] for item in caps["difficulties"]}
    entries = []
    for number, change in enumerate(args.items, 1):
        old = rows.get(change.id)
        if old is None or _revision(old) != change.revision_sha256:
            raise ws.WorkspaceError(f"第 {number} 项原题已变化或不存在，请重新读取后核对。")
        values = change.changes.model_dump(exclude_unset=True)
        if "content" in values and values["content"] is not None:
            values["content"] = normalize_fillin_macro(values["content"])
        if any(v is None for v in values.values()):
            raise ws.WorkspaceError(f"第 {number} 项请省略不变的字段，不传 null。")
        after = {k: v for k, v in values.items() if v != old.get(k)}
        try:
            validate_update(old, after, types=types, levels=levels)
        except ws.WorkspaceError as exc:
            raise ws.WorkspaceError(f"第 {number} 项：{exc}") from None
        entries.append({"id": change.id, "reason": change.reason, "before": {k: old.get(k) for k in after},
                        "after": after, "before_revision": revision(old),
                        "after_revision": revision({**old, **after})})
    body = {"title": args.title, "items": entries, "request_sha256": request_hash}
    with ws.staging("corrections") as stage:
        if cancelled():
            raise ws.WorkspaceError("已取消暂存。")
        ws.publish(stage, "corrections", {"title": args.title, "count": len(entries), "proposal": body,
                                         "sha256": digest(body)}, key=key)
    return load_proposal(key)


def review_state(record, rows, sequences, receipts, *, detail=False):
    """Shared projection of authoritative transactional receipts, including deletion tombstones."""
    result = []
    for i, entry in enumerate(record["proposal"]["items"], 1):
        qid = entry["id"]
        row = rows.get(qid)
        applied, undone = receipts.get(f"apply:{i}"), receipts.get(f"undo:{i}")
        for ack in (applied, undone):
            if ack and (ack[0] not in (qid, None) or ack[1] != record["sha256"]):
                raise ws.WorkspaceError("校订记录与正式回执不一致，不能继续。")
        if undone and not applied:
            raise ws.WorkspaceError("校订回执不完整。")
        state = "reverted" if undone else "applied" if applied else "pending"
        current = revision(row) if row else None
        if not row or any(ack and ack[0] is None for ack in (applied, undone)):
            state = "deleted"
        elif current != entry["after_revision" if state == "applied" else "before_revision"]:
            state = "conflict"
        item = dict(number=i, id=qid, seq_num=sequences.get(qid) if state != "deleted" else None,
                    status=state, fields=sorted(entry["after"]), applied=bool(applied), reverted=bool(undone))
        if detail:
            item.update(before=entry["before"], after=entry["after"], reason=entry["reason"],
                        context=(row["content"] if row and state != "deleted" else "")[:1200],
                        source=(row["source"] if row and state != "deleted" else "") or "")
        result.append(item)
    return {"proposal_id": record["id"], "title": record["title"], "count": len(result), "items": result,
            "counts": dict(Counter(item["status"] for item in result))}


def correction_tool(reader, args, cancelled):
    record = _stage(reader, args, cancelled) if isinstance(args, ProposeCorrections) else load_proposal(args.proposal_id)
    ids = [entry["id"] for entry in record["proposal"]["items"]]
    rows = {row["id"]: row for row in reader._rows_by_id(ids)}
    receipts = {}
    if reader._has("document_import_receipts"):
        receipts = {card: (qid, sha) for card, qid, sha in reader._execute(
            "SELECT card_id,question_id,payload_sha256 FROM document_import_receipts WHERE project_id=?",
            (RECEIPT_PREFIX + record["id"],))}
    result = review_state(record, rows, reader._number(ids), receipts)
    result["next"] = ("只提交建议不会改动原题。请到「系统设置 → AI 助手接入 → 原题校订」核对前后内容，"
                      "由教师勾选应用或撤回。conflict 请重新读取原题，deleted 不可恢复。")
    return result
