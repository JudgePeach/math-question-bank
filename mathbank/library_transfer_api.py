"""Sharing ZIP uploads, downloads and the lifecycle of durable transfer jobs."""

import datetime
import hashlib
import os
import shutil
import tempfile
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, ContextManager, Optional

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from sqlalchemy.orm import Session
from starlette.background import BackgroundTask

from mathbank.asset_lifecycle import ASSET_LIFECYCLE_LOCK, serialize_asset_lifecycle
from mathbank.asset_security import harden_private_path
from mathbank.backup import backup_asset_warnings
from mathbank.database import get_db
from mathbank.incremental_backup import create_incremental_backup
from mathbank.library_transfer import (
    MAX_ARCHIVE_BYTES as MAX_LIBRARY_ARCHIVE_BYTES,
    MAX_QUESTIONS as MAX_LIBRARY_QUESTIONS,
    export_library_zip, import_library_zip, prepare_library_import,
    preview_library_questions, select_library_question_ids,
)
from mathbank.library_transfer_tasks import (
    LibraryTransferTasks, RepeatLibraryImport, SynchronousImportInProgress,
    TransferTaskConflict, TransferTaskError, TransferTaskQueueFull,
    log_transfer_error, normalize_transfer_task_id, transfer_error,
)
from mathbank.library_transfer_upload import create_library_transfer_upload_router
from mathbank.storage_access import check_database_write_access, check_directory_access


@dataclass(kw_only=True, repr=False)
class LibraryTransferService:
    state_dir: Path
    backup_dir: Path
    database_path: Path
    uploads_dir: Path
    metadata_lock: ContextManager
    get_active_version_code: Callable[[], str]
    post_commit_export: Callable[[], None]
    schedule_database_export: Callable[..., None]
    _tasks: Optional[LibraryTransferTasks] = field(init=False, default=None)
    _lock: threading.Lock = field(init=False, default_factory=threading.Lock)

    @property
    def started(self) -> bool:
        with self._lock:
            return self._tasks is not None

    def tasks(self) -> LibraryTransferTasks:
        with self._lock:
            if self._tasks is None:
                self._tasks = LibraryTransferTasks(
                    self.state_dir / "library_transfer_tasks",
                    run_import=self._run_import, run_export=self._run_export,
                    lookup_import=_lookup_library_import,
                )
            return self._tasks

    def recover(self):
        """Load durable receipts before accepting requests, without replaying writes."""
        if (self.state_dir / "library_transfer_tasks").is_dir():
            self.tasks()

    def close(self):
        """Drain accepted jobs while they can still consult the current manager."""
        with self._lock:
            tasks = self._tasks
        if tasks is not None:
            tasks.close()
            with self._lock:
                if self._tasks is tasks:
                    self._tasks = None

    def check_import_storage(self, prepared):
        # Do this before capturing the recovery point or writing any destination images or SQL.
        # A readonly input image directory is sufficient for export/text-only ZIPs.
        check_database_write_access(self.database_path)
        if prepared.summary["image_count"]:
            check_directory_access(self.uploads_dir, label="题目图片目录（static/uploads）")

    def backup(self):
        try:
            recovery = create_incremental_backup(
                database_path=self.database_path, uploads_dir=self.uploads_dir,
                metadata_path=self.backup_dir / "custom_metadata.json",
                store=self.backup_dir / "incremental", allow_missing_uploads=True,
            )
            return Path(recovery["snapshot"])
        except Exception as exc:
            raise TransferTaskError("backup", "导入前自动备份失败，尚未导入题目。请检查备份目录、存储空间和现有图片。") from exc

    def _run_import(self, directory, progress, *, confirm_repeat_sha256=None):
        from mathbank.database import SessionLocal

        archive = directory / "input.zip"
        with prepare_library_import(archive, workspace_dir=directory / "prepared", progress=progress) as prepared:
            # The upload, validation and fingerprint preparation hold neither lock.
            # Keep a consistent backup and import under the mutation locks.
            progress("waiting")
            with ASSET_LIFECYCLE_LOCK, self.metadata_lock:
                self.tasks().check_import(
                    prepared.archive_sha256, confirm_repeat_sha256, current_task_id=directory.name,
                )
                self.check_import_storage(prepared)
                import_version = self.get_active_version_code()
                progress("backup")
                backup_path = self.backup()
                backup_warnings = backup_asset_warnings(backup_path)
                progress("backup", current=1, total=1, result={
                    "backup_path": str(backup_path), "active_version_code": import_version,
                    "backup_warnings": backup_warnings,
                })
                with SessionLocal() as db:
                    result = import_library_zip(
                        db, archive, uploads_dir=self.uploads_dir, active_version=import_version,
                        prepared=prepared, progress=progress,
                    )
        try:
            self.post_commit_export()
        except Exception as exc:
            # A derived export failure must never invite a second append.
            log_transfer_error("post-commit", "import", "database_export", exc)
        return {"imported_count": result["imported_count"], "image_count": result["image_count"],
                "backup_path": str(backup_path), "active_version_code": import_version,
                "backup_warnings": backup_warnings}

    def _run_export(self, directory, payload, progress):
        from mathbank.database import SessionLocal

        progress("waiting")
        with ASSET_LIFECYCLE_LOCK, self.metadata_lock, SessionLocal() as db:
            result = export_library_zip(
                db, directory / "library.zip", uploads_dir=self.uploads_dir,
                source_keywords=payload.get("source_keywords", []), question_ids=payload.get("question_ids"),
                active_version=self.get_active_version_code(), progress=progress,
            )
        return {"question_count": result["question_count"], "image_count": result["image_count"],
                "download_url": f"/api/library-transfer/tasks/{directory.name}/download"}


def _lookup_library_import(archive_sha256):
    from mathbank.database import LibraryImportReceipt, SessionLocal

    with SessionLocal() as db:
        return db.get(LibraryImportReceipt, archive_sha256) is not None


def _receive_library_archive(file, archive):
    if Path(file.filename or "").suffix.lower() != ".zip":
        raise HTTPException(status_code=400, detail="请选择本题库导出功能生成的 ZIP 分享包。")
    digest, size = hashlib.sha256(), 0
    with archive.open("xb") as output:
        harden_private_path(archive)
        while chunk := file.file.read(1024 * 1024):
            size += len(chunk)
            if size > MAX_LIBRARY_ARCHIVE_BYTES:
                raise HTTPException(status_code=413, detail="题库分享包不能超过 512 MiB，请按来源分批导出。")
            digest.update(chunk)
            output.write(chunk)
        output.flush()
        os.fsync(output.fileno())
    return digest.hexdigest()


def _transfer_task_http_error(exc):
    if isinstance(exc, TransferTaskConflict):
        return HTTPException(status_code=409, detail=str(exc))
    if isinstance(exc, TransferTaskQueueFull):
        return HTTPException(status_code=503, detail=str(exc), headers={"Retry-After": "2"})
    if isinstance(exc, ValueError):
        return HTTPException(status_code=400, detail=str(exc))
    log_transfer_error("request", "sharing", "submission", exc)
    error = transfer_error(exc)
    return HTTPException(status_code=500, detail=error["message"])


def _library_import_conflict_response(exc):
    if isinstance(exc, RepeatLibraryImport):
        return JSONResponse(exc.details(), status_code=409, headers={"Cache-Control": "no-store"})
    if isinstance(exc, SynchronousImportInProgress):
        return JSONResponse({"code": "import_in_progress", "detail": str(exc)}, status_code=409,
                            headers={"Cache-Control": "no-store"})
    if exc.active_task_id:
        return JSONResponse(
            {"detail": str(exc), "active_task_id": exc.active_task_id, "code": "active_import"},
            status_code=409, headers={"Cache-Control": "no-store"},
        )
    raise _transfer_task_http_error(exc) from exc



def create_library_transfer_router(service: LibraryTransferService) -> APIRouter:
    router = APIRouter()
    upload_router = create_library_transfer_upload_router(
        lambda: service.state_dir / "library_transfer_uploads",
    )

    @router.post("/api/library-transfer/preview")
    def preview_library_transfer(payload: dict, db: Session = Depends(get_db)):
        """Read one compact page for the sharing selector, without full answers."""
        if set(payload) - {"filters", "question_ids", "page", "page_size"}:
            raise HTTPException(status_code=400, detail="题目预览参数无效")
        if "question_ids" in payload and not isinstance(payload["question_ids"], list):
            raise HTTPException(status_code=400, detail="勾选题目须为 ID 列表")
        try:
            return preview_library_questions(
                db, filters=payload.get("filters"), question_ids=payload.get("question_ids"),
                page=payload.get("page", 1), page_size=payload.get("page_size", 10),
                active_version=service.get_active_version_code(),
            )
        except (ValueError, TypeError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/api/library-transfer/select-ids")
    def select_library_transfer_ids(payload: dict, db: Session = Depends(get_db)):
        """Read only stable IDs when selecting all results across pages."""
        if set(payload) - {"filters"}:
            raise HTTPException(status_code=400, detail="全选筛选结果参数无效")
        try:
            ids = select_library_question_ids(
                db, filters=payload.get("filters"), active_version=service.get_active_version_code(),
            )
            return {"ids": ids, "total": len(ids)}
        except (ValueError, TypeError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/api/library-transfer/export")
    @serialize_asset_lifecycle
    def export_library_transfer(payload: dict, db: Session = Depends(get_db)):
        """Download a self-contained sharing archive from one database snapshot."""
        if set(payload) - {"source_keywords", "question_ids"}:
            raise HTTPException(status_code=400, detail="题库分享导出参数无效")
        if "question_ids" in payload and not isinstance(payload["question_ids"], list):
            raise HTTPException(status_code=400, detail="勾选题目须为 ID 列表")
        workspace = None
        try:
            transfer_root = service.state_dir / "library_transfer"
            transfer_root.mkdir(parents=True, exist_ok=True)
            workspace = Path(tempfile.mkdtemp(prefix="export-", dir=transfer_root))
            archive = workspace / "library.zip"
            summary = export_library_zip(
                db, archive, uploads_dir=service.uploads_dir,
                source_keywords=payload.get("source_keywords", []),
                question_ids=payload.get("question_ids"),
                active_version=service.get_active_version_code(),
            )
            timestamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
            return FileResponse(
                archive, media_type="application/zip",
                filename=f"MathBank-{summary['question_count']}questions-{timestamp}.zip",
                headers={"Cache-Control": "no-store"},
                background=BackgroundTask(shutil.rmtree, workspace, ignore_errors=True),
            )
        except Exception as exc:
            if workspace is not None:
                shutil.rmtree(workspace, ignore_errors=True)
            if isinstance(exc, ValueError):
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            raise HTTPException(status_code=500, detail="题库分享包生成失败，请检查图片文件和本地存储空间。") from exc

    @upload_router.post("/api/library-transfer/tasks/import")
    def start_library_import_task(
        file: UploadFile = File(...), client_request_id: str = Form(...),
        confirm_repeat_sha256: Optional[str] = Form(None),
    ):
        try:
            task_id = normalize_transfer_task_id(client_request_id)
            tasks = service.tasks()
            with tasks.upload_workspace() as workspace:
                archive = workspace / "upload.zip"
                digest = _receive_library_archive(file, archive)
                result, created = tasks.submit_import(task_id, archive, digest,
                                                      confirm_repeat_sha256=confirm_repeat_sha256, retain_repeat=True)
            return JSONResponse(result, status_code=202 if created else 200, headers={"Cache-Control": "no-store"})
        except HTTPException:
            raise
        except TransferTaskConflict as exc:
            return _library_import_conflict_response(exc)
        except Exception as exc:
            raise _transfer_task_http_error(exc) from exc
        finally:
            try:
                file.file.close()
            except OSError:
                pass

    @router.post("/api/library-transfer/tasks/{task_id}/confirm-import")
    def confirm_library_import_task(task_id: str):
        try:
            result, created = service.tasks().confirm_repeat(task_id)
            return JSONResponse(result, status_code=202 if created else 200, headers={"Cache-Control": "no-store"})
        except FileNotFoundError as exc:
            raise HTTPException(status_code=410, detail="分享包暂存已失效，请重新选择并上传 ZIP。") from exc
        except TransferTaskConflict as exc:
            return _library_import_conflict_response(exc)
        except Exception as exc:
            raise _transfer_task_http_error(exc) from exc

    @router.delete("/api/library-transfer/tasks/{task_id}/confirm-import", status_code=204)
    def cancel_library_import_confirmation(task_id: str):
        try:
            service.tasks().cancel_repeat(task_id)
        except Exception as exc:
            raise _transfer_task_http_error(exc) from exc

    @router.post("/api/library-transfer/tasks/export")
    def start_library_export_task(payload: dict):
        try:
            if set(payload) - {"client_request_id", "source_keywords", "question_ids"}:
                raise ValueError("题库分享导出参数无效")
            task_id = normalize_transfer_task_id(payload.get("client_request_id"))
            options = {key: value for key, value in payload.items() if key != "client_request_id"}
            if "question_ids" in options:
                ids = options["question_ids"]
                if (not isinstance(ids, list) or not 0 < len(ids) <= MAX_LIBRARY_QUESTIONS
                        or any(type(value) is not int or not 1 <= value <= 2**63 - 1 for value in ids)
                        or len(set(ids)) != len(ids)):
                    raise ValueError("勾选题目须为不重复的正整数 ID 列表")
            keywords = options.get("source_keywords", [])
            if (not isinstance(keywords, list) or len(keywords) > 50
                    or any(not isinstance(value, str) or not value.strip() or len(value) > 200 for value in keywords)):
                raise ValueError("来源筛选最多支持 50 个非空关键词")
            result, created = service.tasks().submit_export(task_id, options)
            return JSONResponse(result, status_code=202 if created else 200, headers={"Cache-Control": "no-store"})
        except Exception as exc:
            raise _transfer_task_http_error(exc) from exc

    @router.get("/api/library-transfer/tasks/{task_id}")
    def get_library_transfer_task(task_id: str):
        try:
            result = service.tasks().get(task_id)
        except Exception as exc:
            raise _transfer_task_http_error(exc) from exc
        if result is None:
            raise HTTPException(status_code=404, detail="未找到题库分享任务")
        return JSONResponse(result, headers={"Cache-Control": "no-store"})

    @router.get("/api/library-transfer/tasks/{task_id}/download")
    def download_library_transfer_task(task_id: str):
        try:
            archive, summary = service.tasks().download(task_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="未找到题库分享任务") from exc
        except FileNotFoundError as exc:
            raise HTTPException(status_code=410, detail="导出文件已不存在，请重新导出") from exc
        except Exception as exc:
            raise _transfer_task_http_error(exc) from exc
        return FileResponse(
            archive, media_type="application/zip",
            filename=f"MathBank-{summary.get('question_count', 0)}questions-{task_id}.zip",
            headers={"Cache-Control": "no-store"},
        )

    @upload_router.post("/api/library-transfer/import")
    def import_library_transfer(
        background_tasks: BackgroundTasks,
        file: UploadFile = File(...),
        confirm_repeat_sha256: Optional[str] = Form(None),
        db: Session = Depends(get_db),
    ):
        """Validate and append; a previously imported archive needs confirmation."""
        workspace = None
        try:
            transfer_root = service.state_dir / "library_transfer"
            transfer_root.mkdir(parents=True, exist_ok=True)
            workspace = Path(tempfile.mkdtemp(prefix="import-", dir=transfer_root))
            archive = workspace / "library.zip"
            digest = _receive_library_archive(file, archive)
            tasks = service.tasks()
            # Invalid packages must fail before any backup or destination write.
            with tasks.reserve_synchronous_import(digest, confirm_repeat_sha256), \
                    prepare_library_import(archive, workspace_dir=workspace) as prepared:
                with ASSET_LIFECYCLE_LOCK, service.metadata_lock:
                    if prepared.archive_sha256 != digest:
                        raise ValueError("分享包在接收后发生变化，请重新选择文件。")
                    service.check_import_storage(prepared)
                    import_version = service.get_active_version_code()
                    backup_path = service.backup()
                    backup_warnings = backup_asset_warnings(backup_path)
                    result = import_library_zip(
                        db, archive, uploads_dir=service.uploads_dir, active_version=import_version,
                        prepared=prepared,
                    )
            # The module has committed. Follow-up exports cannot turn a successful
            # append into an error that invites an accidental second import.
            service.schedule_database_export(background_tasks, operation="library_transfer")
            return {
                "status": "success", "imported_count": result["imported_count"],
                "image_count": result["image_count"], "backup_path": str(backup_path),
                "active_version_code": import_version,
                "backup_warnings": backup_warnings,
            }
        except HTTPException:
            raise
        except TransferTaskConflict as exc:
            return _library_import_conflict_response(exc)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:
            log_transfer_error("synchronous", "import", "importing", exc)
            error = transfer_error(exc)
            raise HTTPException(status_code=500, detail=error["message"]) from exc
        finally:
            if workspace is not None:
                shutil.rmtree(workspace, ignore_errors=True)
            try:
                file.file.close()
            except OSError:
                pass

    router.include_router(upload_router)
    return router
