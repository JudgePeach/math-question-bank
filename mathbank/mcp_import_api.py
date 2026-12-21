"""Server-owned preview and create-only transaction for a submitted assistant batch."""
from __future__ import annotations

from contextlib import suppress
import hashlib
import json
from pathlib import Path
import secrets

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import Field
from sqlalchemy import text
from sqlalchemy.orm import Session

from mathbank import mcp_workspace as workspace
from mathbank.asset_lifecycle import ASSET_LIFECYCLE_LOCK
from mathbank.backup import backup_asset_warnings
from mathbank.database import DocumentImportReceipt, get_db
from mathbank.knowledge_points import normalize_question_points
from mathbank.mcp_commit_client import Preview
from mathbank.mcp_setup_api import _local_browser
from mathbank.mcp_workspace import WorkspaceError
from mathbank.mcp_workspace_api import prepare_cards, _receipt
from mathbank.question_duplicate_api import inspect_question_duplicates
from mathbank.question_ordering import sequence_mapping
from mathbank.question_write_api import stage_question_creation
from mathbank.question_write_assets import rollback_question_asset_promotions
from mathbank.storage_access import check_database_write_access, check_directory_access


class ImportRequest(Preview):
    preview_token: str | None = Field(None, pattern=r"^[a-f0-9]{64}$")


def _digest(value):
    return hashlib.sha256(workspace.encode(value)).hexdigest()


def _recorded(db, key, cards):
    # This prefix cannot coincide with a UUID document project. The same
    # unique key and deletion tombstone protect against lost acknowledgements.
    rows = db.query(DocumentImportReceipt).filter_by(project_id="mcp:" + key).all()
    receipts = {}
    for receipt in rows:
        index = int(receipt.card_id)
        if not 0 <= index < len(cards) or receipt.payload_sha256 != _digest(cards[index]):
            raise WorkspaceError("该批次与原入库回执不一致，请核对后重新提交。")
        receipts[index] = receipt.question_id
    return receipts


def _classification_issue(row, metadata, db):
    def matches(field, group):
        return row.get(field) and any(v.get("value") == row[field] for v in metadata.get(group, []))

    if not matches("question_type", "question_types") or not matches("difficulty", "difficulties"):
        return "请核对题型和难度"
    book, chapter, section = row["category_compulsory"], row["category_chapter"], row["category_knowledge"]
    chapters = metadata["curriculum"].get(book, {})
    if not book or not chapter or chapter not in chapters or (section and section not in chapters[chapter]):
        return "请核对教材册、章节和小节"
    try:
        normalize_question_points(row["knowledge_points"], db)
    except ValueError:
        return "请核对知识点编码"
    return ""


def _preflight(db, assets, cards, metadata, manifest, instance_id):
    # A malformed draft must not block a sound card as a batch duplicate.
    blocked = [{"number": row["assistant_index"] + 1, "reason": row["assistant_format_issue"],
                "level": "none", "existing_seq_nums": [], "same_batch_numbers": []}
               for row in cards if row.get("assistant_format_issue")]
    cards = [row for row in cards if not row.get("assistant_format_issue")]
    if not cards:
        return [], blocked, None
    duplicate = inspect_question_duplicates(
        {"items": cards}, db, uploads_dir=assets.uploads_dir, upload_url_prefix=assets.upload_url_prefix,
    )
    if len(duplicate["items"]) != len(cards):
        raise WorkspaceError("查重结果不完整，未写入。")
    ready = []
    for row, detail in zip(cards, duplicate["items"]):
        number = row["assistant_index"] + 1
        reason = _classification_issue(row, metadata, db)
        if not reason and not duplicate["index"]["ready"]:
            reason = "查重索引暂不完整，请稍后重试或在网页核对"
        if not reason and (detail["level"] != "none" or detail["needs_visual_review"]
                           or detail["batch_matches"] or detail["candidates"]):
            reason = "存在疑似重复或相近题，请在网页核对"
        if reason:
            blocked.append({"number": number, "reason": reason, "level": detail["level"],
                            "existing_seq_nums": [item["seq_num"] for item in detail["candidates"]],
                            "same_batch_numbers": [cards[match["other_index"]]["assistant_index"] + 1
                                                   for match in detail["batch_matches"]]})
        else:
            ready.append((row, detail["snapshot_hash"]))
    blocked.sort(key=lambda item: item["number"])
    signature = _digest({"batch": manifest, "instance": instance_id,
                         "ready": [(row["assistant_index"], fingerprint) for row, fingerprint in ready],
                         "blocked": blocked, "catalog": _digest(metadata)}) if ready else None
    return ready, blocked, signature


def _create(db, row, original, snapshot, version, assets, promotions):
    fields = {field: row[field] for field in ("content", "answer_markdown", "review", "question_type",
              "difficulty", "category_compulsory", "category_chapter", "category_knowledge", "source")}
    question, _, conflict = stage_question_creation(
        db, **fields, assets=assets, asset_promotions=promotions, asset_path_map={}, active_version=version,
        knowledge_points=json.dumps(row["knowledge_points"], ensure_ascii=False),
        image_paths=json.dumps(row["image_paths"]), duplicate_snapshot_hash=snapshot, strict_fingerprint=True,
    )
    if conflict is not None:
        raise WorkspaceError("题目或查重结果已变动，本批写入已撤销。请重新预检。")
    db.add(DocumentImportReceipt(project_id="mcp:" + row["assistant_batch_id"], card_id=str(row["assistant_index"]),
                                 draft_revision=1, payload_sha256=_digest(original), question_id=question.id))
    return question.id


def _transaction(db, request, instance_id, settings, service, assets, background, temporary):
    key = request.batch_id
    manifest = workspace.manifest("batches", key)
    originals = manifest["questions"]
    if (_digest(originals) != manifest.get("cards_sha256") or len(originals) != manifest["count"]
            or not 1 <= len(originals) <= workspace.MAX_PDF_SUBMISSION):
        raise WorkspaceError("批次题卡不完整或已变动，未写入。")
    version = settings.get_active_version_code()
    settings.require_expected_curriculum_version(manifest["version_code"])
    if request.preview_token:
        # Only the application instance owning this database may write.
        if Path(db.get_bind().url.database).resolve() != service.database_path.resolve():
            raise WorkspaceError("运行题库与写入目标不一致。")
        check_database_write_access(service.database_path)
        db.execute(text("BEGIN IMMEDIATE"))
    else:
        db.execute(text("BEGIN"))
    recorded = _recorded(db, key, originals)
    already = workspace.saved_indices(key).union(recorded)
    pending = []
    if len(already) < len(originals):
        pending = prepare_cards(key, Path(assets.temp_upload_dir), assets.upload_url_prefix, version,
                                batch=manifest, skip=already, temporary_paths=temporary)["questions"]
    ready, blocked, token = _preflight(db, assets, pending, settings.get_metadata(), manifest, instance_id)
    result = {"batch_id": key, "total": len(originals), "already_saved": len(already), "blocked": blocked,
              "web_saved_numbers": sorted(i+1 for i in already.difference(recorded)),
              "ready_numbers": [row["assistant_index"] + 1 for row, _ in ready], "created_count": 0,
              "status": "ready" if ready else ("needs_review" if blocked else "saved")}
    if not request.preview_token and ready:
        result.update(preview_token=token, next="用户已要求入库时，原样提交 batch_id 和 preview_token。只新增 ready_numbers 所列题目。")
    created = {}
    if request.preview_token and ready:
        if not secrets.compare_digest(request.preview_token, token):
            raise WorkspaceError("预检结果已变动，请重新运行 preview_import，未新增题目。")
        if any(row["image_paths"] for row, _ in ready):
            check_directory_access(service.uploads_dir, label="题目图片目录")
        try:
            recovery = service.backup()
            result["backup_warnings"] = backup_asset_warnings(recovery)
        except Exception:
            raise WorkspaceError("入库前增量备份失败，本批未写入。请检查空间和备份目录。") from None
        promotions = []
        committing = False
        try:
            for row, snapshot in ready:
                i = row["assistant_index"]
                created[i] = _create(db, row, originals[i], snapshot, version, assets, promotions)
            db.flush()
            committing = True
            db.commit()
        except Exception:
            db.rollback()
            if committing:
                # An exception after SQLite COMMIT is not proof of rollback.
                actual = _recorded(db, key, originals)
                if not all(actual.get(i) == qid for i, qid in created.items()):
                    if not any(i in actual for i in created):
                        rollback_question_asset_promotions(promotions)
                    raise WorkspaceError("提交结果异常，请查询原批次回执后再决定。") from None
            else:
                rollback_question_asset_promotions(promotions)
                raise
        result.update(created_count=len(created), status="partial" if blocked else "saved",
                      recovery_point=Path(recovery).name)
        try:
            service.schedule_database_export(background, operation="mcp_import")
        except Exception:
            result["warning"] = "已入库，派生文件刷新暂未启动。"
    else:
        db.rollback()
    # The successful transaction is authoritative, even when projection fails.
    receipts = {**recorded, **created}
    result.update(saved=len(already) + len(created), remaining=len(originals) - len(already) - len(created))
    sequences = {}
    try:
        sequences = sequence_mapping(db, [qid for qid in receipts.values() if qid is not None])
        if request.preview_token:
            for index in receipts:
                _receipt(key, index)
    except Exception:
        result["warning"] = "已有正式入库回执。显示题号或待审列表同步失败，请用原批次查询。"
    result["receipts"] = [{"number": i + 1, "id": qid, "seq_num": sequences.get(qid),
                           "deleted": qid is None} for i, qid in sorted(receipts.items())]
    return result


def create_mcp_import_router(*, settings, service, get_assets, instance_id):
    router = APIRouter()

    @router.post("/api/settings/assistant/import")
    def assistant_import(request: Request, payload: ImportRequest, background_tasks: BackgroundTasks,
                         db: Session = Depends(get_db)):
        headers = {"Cache-Control": "no-store"}
        if (not _local_browser(request) or not secrets.compare_digest(
                request.headers.get("X-MathBank-Launch-ID", ""), instance_id)):
            return JSONResponse({"detail": "请连接当前本机题库实例。"}, status_code=403, headers=headers)
        temporary = []
        with ASSET_LIFECYCLE_LOCK, settings.write_lock:
            try:
                result = _transaction(db, payload, instance_id, settings, service, get_assets(),
                                      background_tasks, temporary)
                return JSONResponse(result, headers=headers)
            except WorkspaceError as exc:
                db.rollback()
                return JSONResponse({"detail": str(exc)}, status_code=409, headers=headers)
            except HTTPException:
                db.rollback()
                return JSONResponse({"detail": "请核对当前教材、题文与查重状态后重试。"}, status_code=409, headers=headers)
            except Exception:
                db.rollback()
                return JSONResponse({"detail": "入库未确认，请查询原批次状态，检查材料和本机存储。"},
                                    status_code=503, headers=headers)
            finally:
                for path in temporary:
                    with suppress(OSError):
                        path.unlink(missing_ok=True)
    return router
