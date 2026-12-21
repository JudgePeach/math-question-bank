"""Teacher-only local material selection, review handoff and file downloads."""
from __future__ import annotations

import hashlib
from pathlib import Path
import re
import sqlite3
from typing import Literal
from urllib.parse import quote, unquote
from uuid import uuid4

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from mathbank import mcp_workspace as workspace
from mathbank.agent_reads import AgentReadError, AgentReader
from mathbank.asset_security import normalize_raster_image
from mathbank.mcp_intake import Token
from mathbank.mcp_materials import create_material, source_limit
from mathbank.mcp_paper_drafts import browser_draft
from mathbank.mcp_question_format import FORMAT_GUIDE, MARKER, TEXT_FIELDS, format_issue
from mathbank.mcp_setup_api import _local_browser
from mathbank.mcp_tools import IMAGE_LIMIT
from mathbank.mcp_workspace import WorkspaceError
from mathbank.vector_figures import rebind_vector

_PRIVATE = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}


class WorkspaceAction(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    action: Literal["list", "review", "saved", "download", "remove"]
    kind: Literal["materials", "batches", "exports", "paper_drafts"]
    id: Token | None = None
    index: int | None = Field(None, ge=0, lt=workspace.MAX_PDF_SUBMISSION)


def _error(message, status=400):
    return JSONResponse({"detail": message}, status_code=status, headers=_PRIVATE)


def prepare_cards(key, tmp, prefix, version, *, batch=None, skip=(), temporary_paths=None):
    item = batch or workspace.manifest("batches", key)
    if item["version_code"] != version:
        raise WorkspaceError("此批题目按其他教材整理，请切回对应教材后再取回校对。")
    saved = workspace.saved_indices(key).union(skip)
    root = workspace.folder("batches", key)
    workspace.check_temp_directory(tmp)
    created, questions = [], []
    try:
        for index, original in enumerate(item["questions"]):
            if index in saved:
                continue
            row = dict(original)
            issue = format_issue(original)
            if issue:
                row["assistant_format_issue"] = issue
                row["document_import_selected"] = False
            urls = []
            for n, figure in enumerate(row.pop("figures"), 1):
                if not re.fullmatch(rf"{index}-{n}\.(?:png|jpg)", figure["name"]):
                    raise WorkspaceError("题卡配图引用无效。")
                data = workspace.read_file(root / figure["name"], IMAGE_LIMIT)
                if hashlib.sha256(data).hexdigest() != figure["sha256"]:
                    raise WorkspaceError("题卡配图已变化，请重新提交。")
                # Only materialize normalized, local images on an explicit teacher action.
                image = normalize_raster_image(data)
                name = uuid4().hex + image.extension
                workspace.write_new(tmp / name, rebind_vector(data, image.data, limit=IMAGE_LIMIT))
                created.append(tmp / name)
                urls.append(f"/{prefix}/tmp/{name}")

            def resolve_marker(match):
                n = int(match[1])
                return f"![配图]({urls[n - 1]})" if n <= len(urls) else match[0]

            for field in TEXT_FIELDS:
                row[field] = MARKER.sub(resolve_marker, row[field])
            row.update(image_paths=urls, assistant_batch_id=key, assistant_index=index)
            questions.append(row)
        if not questions:
            raise WorkspaceError("这批题目均已收到保存回执。")
        if temporary_paths is not None:
            temporary_paths.extend(created)
        return {"title": item["title"], "version_code": version, "questions": questions}
    except Exception:
        for path in created:
            path.unlink(missing_ok=True)
        raise


def _receipt(key, index):
    item = workspace.manifest("batches", key)
    if index is None or index >= item["count"]:
        raise WorkspaceError("题卡编号无效。")
    try:
        workspace.write_new(workspace.folder("batches", key) / f"{index}.saved", b"saved")
    except FileExistsError:
        pass
    return workspace.summary(item)


def create_mcp_workspace_router(*, temp_upload_dir, upload_url_prefix, active_version):
    router = APIRouter(prefix="/api/settings/assistant")

    @router.post("/material")
    async def assistant_material(request: Request):
        if not _local_browser(request, content_type="application/octet-stream"):
            return _error("请在安装题库的电脑上从本机地址选择材料。", 403)
        try:
            kind = request.headers.get("X-Material-Type", "")
            title = unquote(request.headers.get("X-Material-Title", ""), errors="strict")
            limit = source_limit(kind)
            if int(request.headers.get("content-length", "0")) > limit:
                return _error("文件过大，请拆分后重试。", 413)
            raw = bytearray()
            async for chunk in request.stream():
                if len(raw) + len(chunk) > limit:
                    return _error("文件过大，请拆分后重试。", 413)
                raw.extend(chunk)
            result = await run_in_threadpool(create_material, bytes(raw), kind, title)
            return JSONResponse(result, headers=_PRIVATE)
        except WorkspaceError as exc:
            return _error(str(exc))
        except (ValueError, OSError, RuntimeError):
            return _error("材料保存失败，请检查格式和本地可用空间。")

    @router.post("/workspace")
    def assistant_workspace(request: Request, payload: WorkspaceAction):
        if not _local_browser(request):
            return _error("请使用启动器打开本机题库。", 403)
        action, kind, key = payload.action, payload.kind, payload.id
        try:
            if action == "list":
                result = {"items": workspace.records(kind)}
                if kind == "materials":
                    result["format_guide"] = FORMAT_GUIDE
                elif kind == "batches" and result["items"]:
                    with AgentReader(include_reference_images=False) as reader:
                        restored = reader.assistant_saved_indices([row["id"] for row in result["items"]])
                    for row in result["items"]:
                        recorded = restored.get(row["id"], {})
                        if recorded:
                            saved = workspace.saved_indices(row["id"]).union(recorded)
                            row.update(workspace.batch_status(row["count"], saved), deleted=sum(recorded.values()))
            elif key is None:
                return _error("缺少记录编号。")
            elif action == "remove":
                workspace.remove(kind, key)
                result = {"removed": True}
            elif action == "review" and kind == "batches":
                with AgentReader(include_reference_images=False) as reader:
                    recorded = reader.assistant_saved_indices([key]).get(key, {})
                result = prepare_cards(key, Path(temp_upload_dir), upload_url_prefix, active_version(), skip=recorded)
            elif action == "review" and kind == "paper_drafts":
                result = browser_draft(key)
            elif action == "saved" and kind == "batches":
                result = _receipt(key, payload.index)
            elif action == "download" and kind == "exports":
                name, data = workspace.exported_bytes(key)
                disposition = "attachment; filename*=UTF-8''" + quote(name, safe="")
                return Response(data, media_type="application/octet-stream",
                                headers={**_PRIVATE, "Content-Disposition": disposition})
            else:
                return _error("该记录不支持此操作。")
            return JSONResponse(result, headers=_PRIVATE)
        except WorkspaceError as exc:
            return _error(str(exc))
        except (OSError, ValueError, TypeError, KeyError, IndexError, sqlite3.Error, AgentReadError):
            return _error("记录已移除或暂时无法读取，请刷新后重试。", 409)

    return router
