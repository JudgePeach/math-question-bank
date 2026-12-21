"""Dispatch retained document projects and coordinate cleanup of their assets."""

import copy
from dataclasses import dataclass
from pathlib import Path
from threading import Event
import uuid

from fastapi import HTTPException

from mathbank.asset_lifecycle import AssetLifecycleError, quarantine_asset, serialize_asset_lifecycle
from mathbank.asset_security import AssetSecurityError, resolve_upload_asset
from mathbank.document_task_api import DocumentTaskService, PDF_OPTIONAL_SETTINGS
from mathbank.question_write_assets import QuestionWriteAssets
from mathbank.task_manager import TaskQueueFull


@dataclass(frozen=True)
class DocumentProjectRuntime:
    documents: DocumentTaskService
    assets: QuestionWriteAssets

    @serialize_asset_lifecycle
    def delete_task_assets(self, paths: list) -> int:
        """Retain task files recoverably so old drafts and result URLs still work."""
        removed = 0
        tmp_root = Path(self.assets.temp_upload_dir).resolve()
        # Old clients/databases may still contain durable references into tmp.
        # Keep them in place for exports and full backups as well as HTTP reads.
        from mathbank.database import SessionLocal
        try:
            with SessionLocal() as db:
                referenced = self.assets.referenced_question_assets(db)
            if self.documents.projects:
                for url in self.documents.projects.referenced_assets():
                    try:
                        referenced.add(resolve_upload_asset(url, uploads_dir=self.assets.uploads_dir,
                            url_prefix=self.assets.upload_url_prefix, require_file=False))
                    except AssetSecurityError:
                        pass
        except Exception as exc:
            print(f"[Storage Retention] Could not verify task image references; kept files ({type(exc).__name__}).")
            return 0
        for url in paths or []:
            try:
                full_path = resolve_upload_asset(
                    str(url),
                    uploads_dir=self.assets.uploads_dir,
                    url_prefix=self.assets.upload_url_prefix,
                    require_file=False,
                )
            except AssetSecurityError:
                continue
            if full_path.parent != tmp_root or full_path in referenced:
                continue
            if full_path.is_file():
                try:
                    removed += int(quarantine_asset(
                        str(url), uploads_dir=self.assets.uploads_dir,
                        url_prefix=self.assets.upload_url_prefix, reason="document-task-expired-or-cancelled",
                    ))
                except (OSError, AssetLifecycleError):
                    pass
        return removed

    def restore_asset(self, url):
        """Old task TTL may have retired pixels before the project was adopted."""
        path = resolve_upload_asset(url, uploads_dir=self.assets.uploads_dir,
                                   url_prefix=self.assets.upload_url_prefix, require_file=False)
        if not path.exists():
            from mathbank.asset_lifecycle import restore_asset
            restore_asset(path, uploads_dir=self.assets.uploads_dir)
        return path

    def dispatch(self, project_id, analyze=False):
        service = self.documents.get_project_service()
        if not service:
            raise HTTPException(404,"本地工程服务未启用。")
        metadata = self.documents.projects.touch(project_id)
        previous = self.documents.projects.load_task(project_id)
        old_task_id = metadata.get("task_id")
        live = self.documents.tasks.snapshot(old_task_id) if old_task_id else None
        if live and old_task_id in service.active_task_ids():
            raise HTTPException(409,"该工程仍在处理中，请等待当前任务结束。")
        draft = self.documents.projects.get_draft(project_id).get("payload") or {}
        state = service.checkpoint(project_id,analyze=analyze)
        content = self.documents.projects.load_source(project_id)
        options = dict(metadata["options"])
        task_id = str(uuid.uuid4())
        if state:
            from mathbank.pdf_task_resume import prepare_pdf_checkpoint, seal_pdf_checkpoint
            state = prepare_pdf_checkpoint(state,task_id=state["task_id"],
                document_sha256=metadata["source_sha256"],page_indices=state["page_indices"],
                strategy=state["strategy"],verify_suspicions=state["verify_suspicions"],
                resolve_asset=self.restore_asset)
            old_namespace = state.get("source_namespace") or state["task_id"].replace("-", "")[:16]
            state["run"] -= 1  # The worker, rather than this validation, owns the next run number.
            state.update(task_id=task_id,source_namespace=old_namespace)
            if analyze:
                state.pop("accepted_split",None)
                state.pop("split_input",None)
                state["page_edits"] = copy.deepcopy(draft.get("page_edits") or [])
                state["analyze_local_only"] = True
                state["force_structure"] = True
            state = seal_pdf_checkpoint(state,assets=[],resolve_asset=self.restore_asset)
        source_input = self.documents.register_input(task_id,content,"pdf",metadata["filename"],**options)
        self.documents.projects.bind_task(project_id,task_id)
        carried_assets = []
        for url in previous.get("temp_assets") or []:
            if state and url not in state.get("assets", {}):
                path = resolve_upload_asset(url, uploads_dir=self.assets.uploads_dir,
                    url_prefix=self.assets.upload_url_prefix, require_file=False)
                if path.name.startswith(("pdf_page_", "pdf_detail_", "pdf_ocr300_")) and not path.is_file():
                    # Failed registration of an obsolete navigation/detail cache
                    # is not part of the sealed source and can be rendered anew.
                    continue
            carried_assets.append(url)
        base = dict(project_id=project_id,document_type="pdf",document_input=source_input,
                    temp_assets=carried_assets,
                    diagnostics=copy.deepcopy(previous.get("diagnostics") or {}),
                    pdf_source_pages=copy.deepcopy(previous.get("pdf_source_pages") or []))
        if state:
            base["pdf_resume_state"] = state
        pending_fragment_source = bool(state
            and state.get("transcription_protocol") == "mathbank.pdf-page-fragments.v2"
            and any(str(index) not in state.get("pages", {})
                for index in state["page_indices"]
                if index not in state.get("blank_page_indices", [])))
        if draft.get("questions") and not analyze and not pending_fragment_source:
            restored_diagnostics = copy.deepcopy(draft.get("diagnostics") or previous.get("diagnostics") or {})
            restored_diagnostics["pdf_draft_restore"] = {"working_copy": True}
            restored_partial = draft.get("partial")
            if type(restored_partial) is not bool:
                restored_partial = previous.get("partial")
            if type(restored_partial) is not bool:
                local_draft = restored_diagnostics.get("pdf_local_draft") or {}
                restored_partial = bool(restored_diagnostics.get("pdf_project_partial")
                    or local_draft.get("status") in {"manual", "partial"}
                    or local_draft.get("unresolved_ranges") or local_draft.get("manual_reasons"))
            self.documents.tasks.create(task_id,**base)
            self.documents.tasks.complete(task_id,data=draft["questions"],log="已恢复本地校对稿，可继续编辑或入库。",
                partial=restored_partial,
                page_images=draft.get("pageImages") or previous.get("page_images") or [],
                page_numbers=draft.get("pageNumbers") or previous.get("page_numbers") or [],
                diagnostics=restored_diagnostics)
        else:
            self.documents.tasks.create(task_id,status="pending",log="正在复用本地工程中的已完成阶段...",**base)
            try:
                self.documents.tasks.submit(task_id,self.documents.run_pdf,task_id,content,metadata["filename"],
                    generate_answers=options.get("generate_answers",False),page_range=options.get("page_range"),
                    pdf_strategy=options.get("pdf_strategy","layout_aware"),
                    pdf_verify_suspicions=options.get("pdf_verify_suspicions",True),resume_state=state,
                    **{key: value for key, value in options.items() if key in PDF_OPTIONAL_SETTINGS})
            except TaskQueueFull as exc:
                self.documents.tasks.fail(task_id,"当前任务较多，工程已保留，请稍后继续。")
                raise HTTPException(429,str(exc)) from exc
        return {"status":"success","task_id":task_id,"project_id":project_id,
                "project_revision":metadata["revision"],"expires_at":metadata["expires_at"]}

    @serialize_asset_lifecycle
    def release_assets(self, urls):
        """Purge only owned page/detail caches; question figures remain recoverable."""
        if not urls:
            return {"deleted":0,"retained_figures":0}
        from mathbank.database import SessionLocal
        try:
            protected = self.documents.projects.referenced_assets() if self.documents.projects else set()
            with SessionLocal() as db:
                referenced = self.assets.referenced_question_assets(db)
            with self.documents.tasks._lock:
                for record in self.documents.tasks._records.values():
                    if record.future is not None:
                        protected.update(record.state.get("temp_assets") or [])
        except Exception:
            return {"deleted":0,"retained":len(urls or []),"cleanup_pending":True}
        deleted = 0
        figures = []
        for url in set(urls or []):
            if url in protected:
                continue
            try:
                path = resolve_upload_asset(url,uploads_dir=self.assets.uploads_dir,url_prefix=self.assets.upload_url_prefix,require_file=False)
                if path.parent != Path(self.assets.temp_upload_dir).resolve() or path in referenced:
                    continue
                if path.name.startswith(("pdf_page_","pdf_detail_","pdf_ocr300_")) and path.is_file() and not path.is_symlink():
                    path.unlink()
                    deleted += 1
                else:
                    figures.append(url)
            except (AssetSecurityError,OSError):
                continue
        if figures:
            self.delete_task_assets(figures)
        return {"deleted":deleted,"retained_figures":len(figures)}

    def maintain(self, stop: Event):
        while not stop.is_set():
            try:
                service = self.documents.get_project_service()
                if service:
                    result = self.documents.projects.cleanup(active_task_ids=service.active_task_ids())
                    self.release_assets(result.get("temp_assets") or [])
            except Exception as exc:
                print(f"[Document Projects] Cache cleanup deferred ({type(exc).__name__}).")
            stop.wait(60)
