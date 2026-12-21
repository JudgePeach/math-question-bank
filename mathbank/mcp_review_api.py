"""Local teacher decisions for cart handoff and reversible, field-limited question corrections."""
from __future__ import annotations

from pathlib import Path
import secrets
from typing import Literal

from fastapi import APIRouter, BackgroundTasks, Depends, Request
from fastapi.responses import JSONResponse
from pydantic import Field
from sqlalchemy import bindparam, func, text
from sqlalchemy.orm import Session

from mathbank import mcp_workspace as ws
from mathbank.agent_reads import AgentReader
from mathbank.asset_lifecycle import ASSET_LIFECYCLE_LOCK
from mathbank.backup import backup_asset_warnings
from mathbank.database import DocumentImportReceipt, PaperQuestion, Question, get_db
from mathbank.mcp_cart import CartAction, cart_action
from mathbank.mcp_corrections import (
    MAX_CHANGES, RECEIPT_PREFIX, digest, load_proposal, review_state, revision, validate_update,
)
from mathbank.mcp_intake import Token
from mathbank.mcp_paper_drafts import Hash
from mathbank.mcp_setup_api import _local_browser
from mathbank.mcp_tools import Arguments, Number
from mathbank.question_duplicate_service import (
    exact_duplicate_ids, fingerprint_for_question, index_status, upsert_question_fingerprint,
)
from mathbank.question_ordering import sequence_mapping
from mathbank.question_references import extract_references, extract_source_labels, sync_question_references
from mathbank.storage_access import check_database_write_access
from mathbank.tiered_storage import readable_path


class Decision(Arguments):
    action: Literal["list", "review", "apply", "undo", "remove"]
    proposal_id: Token | None = None
    review_token: Hash | None = None
    numbers: list[Number] | None = Field(None, min_length=1, max_length=MAX_CHANGES)
    confirmed: bool = False
    forget_undo: bool = False


def _rows(db, ids):
    # Use the exact SQLite column representation seen by AgentReader, not ORM-normalized dates or lists.
    query = text("SELECT * FROM questions WHERE id IN :ids").bindparams(bindparam("ids", expanding=True))
    return {row["id"]: dict(row) for row in db.execute(query, {"ids": ids}).mappings()}


def _receipts(db, key):
    rows = db.query(DocumentImportReceipt).filter_by(project_id=RECEIPT_PREFIX + key).all()
    return {entry.card_id: (entry.question_id, entry.payload_sha256) for entry in rows}


def _review(db, record, instance_id):
    entries = record["proposal"]["items"]
    ids = [entry["id"] for entry in entries]
    rows = _rows(db, ids)
    receipts = _receipts(db, record["id"])
    state = review_state(record, rows, sequence_mapping(db, ids), receipts, detail=True)
    usage = dict(db.query(PaperQuestion.question_id, func.count(func.distinct(PaperQuestion.paper_id)))
                 .filter(PaperQuestion.question_id.in_(ids)).group_by(PaperQuestion.question_id).all())
    for item in state["items"]:
        item["paper_count"] = usage.get(item["id"], 0) if item["status"] != "deleted" else 0
    state["review_token"] = digest([instance_id, record["sha256"], state["items"], receipts])
    return state, rows


def _protect_links(old, new, fields):
    # Do not silently rebind citations or resolve unrelated questions during a reversible correction.
    if "source" in fields and extract_source_labels(old["source"]) != extract_source_labels(new["source"]):
        raise ws.WorkspaceError("涉及原书题号索引的来源调整，请在题库编辑页单独核对。")
    for field in set(fields).intersection({"content", "answer_markdown", "review"}):
        def labels(value):
            return [(r["book_key"], r["label_key"], r["text"]) for r in extract_references(value or "")]
        if labels(old[field]) != labels(new[field]):
            raise ws.WorkspaceError("涉及原书交叉引用的改动，请在题库编辑页单独核对。")


def _prepare(db, entry, original, undo, metadata, assets):
    previous, target = ("after", "before") if undo else ("before", "after")
    changes = entry[target]
    if (any(original[k] != v for k, v in entry[previous].items())
            or revision({**original, **changes}) != entry[target + "_revision"]):
        raise ws.WorkspaceError("原题与校订记录不一致，请重新读取。")
    if not undo:
        validate_update(original, changes, types={i["value"] for i in metadata["question_types"]},
                        levels={i["value"] for i in metadata["difficulties"]})
    _protect_links(original, {**original, **changes}, changes)
    question = db.get(Question, entry["id"])
    if not question:
        raise ws.WorkspaceError("原题已不存在。")
    # Only the explicitly allowed scalar fields are touched. No asset promotion,
    # reclassification, reordering, re-association or orphan cleanup is needed.
    for field, value in changes.items():
        setattr(question, field, value)
    if {"content", "question_type", "answer_markdown", "review"}.intersection(changes):
        fp = fingerprint_for_question(question, uploads_dir=assets.uploads_dir,
                                      url_prefix=assets.upload_url_prefix, readable_asset=readable_path)
        if not undo and ("content" in changes or "question_type" in changes):
            if any(not sig for sig in fp.visible_image_signatures):
                raise ws.WorkspaceError("配图尚未就绪，请稍后核对。")
            if exact_duplicate_ids(db, fp, exclude_id=question.id):
                raise ws.WorkspaceError("新题干与库内其他题重复，请核对原题。")
        upsert_question_fingerprint(db, question, fp)
    if {"content", "answer_markdown", "review"}.intersection(changes):
        sync_question_references(db, question)
    db.flush()
    if revision(_rows(db, [question.id])[question.id]) != entry[target + "_revision"]:
        raise ws.WorkspaceError("写入校验不一致，操作已撤销。")


def _decide(db, request, settings, service, assets, instance_id, background):
    if request.action == "list":
        return {"items": ws.records("corrections")}
    if not request.proposal_id:
        raise ws.WorkspaceError("请选择一份校订建议。")
    key = request.proposal_id
    writing = request.action in {"apply", "undo"}
    if Path(db.get_bind().url.database).resolve() != service.database_path.resolve():
        raise ws.WorkspaceError("当前题库实例已变化。")
    if writing:
        check_database_write_access(service.database_path)
    db.execute(text("BEGIN IMMEDIATE" if writing else "BEGIN"))
    record = load_proposal(key)
    state, rows = _review(db, record, instance_id)
    if request.action == "review":
        db.rollback()
        return state
    if not request.confirmed or not secrets.compare_digest(state["review_token"], request.review_token or ""):
        raise ws.WorkspaceError("请重新查看当前校订内容，勾选后确认。")
    if request.action == "remove":
        db.rollback()
        if request.numbers:
            raise ws.WorkspaceError("移除暂存只能按整批操作。")
        if not request.forget_undo and any(item["applied"] and not item["reverted"] for item in state["items"]):
            raise ws.WorkspaceError("仍有已应用的校订，移除前请确认不再需要本批一键撤回。")
        ws.remove("corrections", key)
        return {"removed": True}
    numbers = request.numbers or []
    if not numbers or len(set(numbers)) != len(numbers) or max(numbers) > state["count"]:
        raise ws.WorkspaceError("请逐题勾选本批中的有效题目。")
    undo = request.action == "undo"
    if any(state["items"][n-1]["status"] != ("applied" if undo else "pending") for n in numbers):
        raise ws.WorkspaceError("勾选项已经变化、已处理或已删除，本批未写入。")
    entries = record["proposal"]["items"]
    if not undo and any({"content", "question_type"}.intersection(entries[n-1]["after"]) for n in numbers):
        if not index_status(db)["ready"]:
            raise ws.WorkspaceError("查重索引尚未就绪，请稍后再试。")
    try:
        checkpoint = service.backup()
        warnings = backup_asset_warnings(checkpoint)
    except Exception:
        raise ws.WorkspaceError("无法建立并核验写入前的增量恢复点，本批未写入。") from None
    metadata = settings.get_metadata()
    for n in sorted(numbers):
        entry = entries[n-1]
        _prepare(db, entry, rows[entry["id"]], undo, metadata, assets)
        db.add(DocumentImportReceipt(project_id=RECEIPT_PREFIX + key, card_id=f"{request.action}:{n}",
                                     payload_sha256=record["sha256"], question_id=entry["id"],
                                     draft_revision=2 if undo else 1))
    db.flush()
    if load_proposal(key) != record:
        raise ws.WorkspaceError("校订记录已变化，操作已撤销。")
    # Receipt and question always commit together. Never resubmit an ambiguous write.
    response = {"proposal_id": key, "action": request.action, "numbers": sorted(numbers),
                "recovery_point": Path(checkpoint).name, "backup_warnings": warnings}
    try:
        db.commit()
    except Exception:
        db.rollback()
        receipts = _receipts(db, key)
        if not all(receipts.get(f"{request.action}:{n}") == (
                record["proposal"]["items"][n-1]["id"], record["sha256"]) for n in numbers):
            raise ws.WorkspaceError("提交结果尚未确认，请刷新原批次核对，不要重复提交。") from None
    try:
        service.schedule_database_export(background, operation="mcp_correction_" + request.action)
    except Exception:
        response["warning"] = "原题已更新，派生文件刷新暂未启动。"
    return response


def create_mcp_review_router(*, settings, service, get_assets, instance_id):
    router = APIRouter(prefix="/api/settings/assistant")
    headers = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}

    def local(request):
        return _local_browser(request) and secrets.compare_digest(
            request.headers.get("X-MathBank-Launch-ID", ""), instance_id)

    def error(message, code=409):
        return JSONResponse({"detail": message}, status_code=code, headers=headers)

    @router.post("/cart")
    def assistant_cart(request: Request, payload: CartAction):
        if not local(request):
            return error("请从当前本机题库打开选题篮。", 403)
        try:
            def reader(**kwargs):
                return AgentReader(service.database_path, uploads_dir=service.uploads_dir, **kwargs)
            return JSONResponse(cart_action(payload, reader_factory=reader), headers=headers)
        except ws.WorkspaceError as exc:
            return error(str(exc))
        except Exception:
            return error("选题篮暂时无法读取，请刷新列表核对。", 503)

    @router.post("/corrections")
    def assistant_corrections(request: Request, payload: Decision, background_tasks: BackgroundTasks,
                              db: Session = Depends(get_db)):
        if not local(request):
            return error("请从当前本机题库审核校订建议。", 403)
        with ASSET_LIFECYCLE_LOCK, settings.write_lock:
            try:
                result = _decide(db, payload, settings, service, get_assets(), instance_id, background_tasks)
                return JSONResponse(result, headers=headers)
            except ws.WorkspaceError as exc:
                db.rollback()
                return error(str(exc))
            except Exception:
                db.rollback()
                return error("操作未确认，请刷新这一批建议核对结果，勿重复提交。", 503)

    return router
