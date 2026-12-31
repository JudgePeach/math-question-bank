"""Document uploads, request identities, recovery and task HTTP routes."""

import copy
from dataclasses import dataclass
from functools import partial
import hashlib
import json
import re
from typing import Callable, Optional
import uuid

from fastapi import APIRouter, File, Form, HTTPException, Response, UploadFile
from fastapi.responses import JSONResponse

from mathbank.ai_providers import resolve_text_provider
from mathbank.asset_security import MAX_PDF_BYTES, UploadTooLargeError, read_stream_limited
from mathbank.document_project_service import DocumentProjectService
from mathbank.document_projects import DocumentProjectError, DocumentProjectStore
from mathbank.document_task_store import DocumentTaskStore, DurableDocumentTasks
from mathbank.pdf_figures import PDF_STRATEGIES
from mathbank.task_manager import TaskQueueFull
from mathbank.tex_helper import MAX_TEX_BYTES
from mathbank.tex_project import IMAGE_EXTENSIONS, MAX_PROJECT_BYTES, pack_folder


PDF_MINERU_FIGURE_MODES = frozenset({"system", "mineru", "existing"})
PDF_OCR_ENGINES = frozenset({"existing", "mineru"})
PDF_OPTIONAL_SETTINGS = frozenset({"whole_page_ocr_dpi", "pdf_mineru_figures", "pdf_ocr_engine", "pdf_parse_model"})
TEXT_TYPES = {"tex", "markdown", "tex_project", "markdown_project"}


def _source_limit(document_type):
    if document_type in {"tex", "markdown"}:
        return MAX_TEX_BYTES
    if document_type in TEXT_TYPES:
        return MAX_PROJECT_BYTES
    return MAX_PDF_BYTES


def _valid_pdf_split_model(value):
    return isinstance(value, str) and (not value or bool(re.fullmatch(
        r"(?:DEEPSEEK|SILICONFLOW|BAILIAN|ATLASCLOUD|ZHONGZHAN_GPT|ZHONGZHAN_CLAUDE)/[A-Za-z0-9_.:/()\-]{1,160}", value
    )))


def _document_request_id(value):
    value = str(value or "").strip()
    if value and not re.fullmatch(r"[A-Za-z0-9_-]{8,100}", value):
        raise HTTPException(status_code=400, detail="文档请求标识格式无效。")
    return value


@dataclass(kw_only=True, repr=False)
class DocumentTaskService:
    """Operate on the application's existing task manager and document sources."""

    tasks: DurableDocumentTasks
    store: Optional[DocumentTaskStore]
    inputs: dict[str, bytes]
    projects: Optional[DocumentProjectStore]
    cloud_only: bool
    get_curriculum: Callable[[], dict]
    get_project_service: Callable[[], Optional[DocumentProjectService]]
    dispatch_project: Callable
    run_pdf: Callable
    run_docx: Callable
    run_text: Callable
    delete_temp_assets: Callable[[list], int]

    def _curriculum_sha256(self):
        # Directory order determines classification priority, so its order is part
        # of this stable serialization rather than sorting the textbook keys away.
        return hashlib.sha256(json.dumps(self.get_curriculum(), ensure_ascii=False,
            separators=(",", ":")).encode("utf-8")).hexdigest()

    def _source_store(self, document_type):
        return None if self.cloud_only and document_type == "pdf" else self.store

    def register_input(self, task_id, content, document_type, filename, **options):
        from mathbank.tiered_storage import get_storage
        storage = get_storage()
        if storage:
            storage.save_received(content, filename, document_type)
        store = self._source_store(document_type)
        if store is None:
            self.inputs[task_id] = content
            source = {"sha256": hashlib.sha256(content).hexdigest(), "bytes": len(content)}
        else:
            source = store.source(task_id, content)
        return {**source, "document_type": document_type, "filename": filename, "options": options,
                "curriculum_sha256": self._curriculum_sha256()}

    def read_source(self, task_id, task):
        source = task.get("document_input")
        if (not isinstance(source, dict) or type(source.get("bytes")) is not int
                or not 0 <= source["bytes"] <= _source_limit(source.get("document_type"))
                or not isinstance(source.get("sha256"), str)):
            raise HTTPException(status_code=409, detail="原文档恢复记录不完整，请重新上传。")
        try:
            store = self._source_store(source.get("document_type"))
            content = store.source(task_id) if store is not None else self.inputs[task_id]
        except (OSError, KeyError, ValueError):
            raise HTTPException(status_code=409, detail="恢复所需的原文档已不可用，请重新上传。")
        if len(content) != source["bytes"] or hashlib.sha256(content).hexdigest() != source["sha256"]:
            raise HTTPException(status_code=409, detail="原文档已变化，未发送任何识别请求。")
        return content

    def _status_payload(self, task_id, task):
        result = {key: value for key, value in task.items()
                  if key not in {"pdf_resume_state", "pdf_split_resume_state", "docx_resume_state", "document_input", "retained_at"}}
        result["task_id"] = task_id
        project_id = task.get("project_id")
        if project_id and self.projects and not self.cloud_only:
            try:
                metadata = self.projects.get(project_id)
                result.update(project_id=project_id, project_revision=metadata["revision"],
                    expires_at=metadata["expires_at"], retention_days=7)
                revision_receipt = self.get_project_service().validated_initial_revision_receipt(project_id)
                if revision_receipt is not None:
                    result["project_revision_receipt"] = revision_receipt
                if result.get("data"):
                    result["data"] = self.get_project_service().question_ids(project_id, result["data"])
            except DocumentProjectError:
                result["project_warning"] = "本地工程暂不可用，已有任务结果仍保留。"
        source_matches = (task.get("diagnostics") or {}).get("source_matches", [])
        occurrences = {}
        for index, question in enumerate(result.get("data") or []):
            scopes = sorted((str(row.get("field", "")), row["source_start"], row["source_end"])
                            for row in source_matches if row.get("question_index") == index
                            and type(row.get("source_start")) is int and type(row.get("source_end")) is int)
            identity = json.dumps(scopes or [question.get("content", ""), question.get("answer_markdown", "")], ensure_ascii=False)
            digest = hashlib.sha256(identity.encode()).hexdigest()
            occurrence = occurrences.get(digest, 0)
            occurrences[digest] = occurrence + 1
            question["import_item_id"] = question.get("project_card_id") or f"{task_id}:{digest}:{occurrence}"
        store = self._source_store(task.get("document_type"))
        result["source_available"] = bool(task.get("document_input")) and (
            store.has_source(task_id) if store is not None else task_id in self.inputs)
        pdf_partial_resume = self._can_resume_cloud_pdf_partial(task_id, task)
        pdf_split_resume = self._can_retry_pdf_split(task_id, task)
        result["can_resume"] = result["source_available"] and (
            pdf_partial_resume or pdf_split_resume or (task.get("status") in {"error", "interrupted"}
            and not (self.cloud_only and task.get("document_type") == "pdf")))
        if result["can_resume"] and pdf_split_resume:
            result["resume_action"] = "retry_split"
        if result["can_resume"]:
            result["recovery_message"] = ("已保留源码。手动重试可能再次调用拆题模型。"
                if task.get("document_type") in TEXT_TYPES else "已保留文档及成功阶段，可继续处理；不会重新识别已完成页面。")
        return result

    def _can_resume_cloud_pdf_partial(self, task_id, task):
        from mathbank.pdf_partial import resumable_checkpoint
        return (self.cloud_only and task.get("status") in {"completed", "error", "interrupted"}
                and resumable_checkpoint({**task, "task_id": task_id}))

    def _restart_cloud_pdf_partial(self, task_id):
        # The original manager only restarts error/interrupted jobs.  This narrow
        # branch admits a completed partial page receipt, under the same task lock.
        # A running/queued duplicate can never transition back to pending.
        with self.tasks._lock:
            record = self.tasks._records.get(task_id)
            if (record is None or record.future is not None
                    or not self._can_resume_cloud_pdf_partial(task_id, record.state)):
                raise ValueError("该 PDF 补做任务已在处理或当前不能继续。")
            if record.state.get("status") == "completed":
                record.state["status"] = "interrupted"
            self.tasks.restart(task_id)

    def _can_retry_pdf_split(self, task_id, task):
        from mathbank.pdf_partial import source_binding

        state = task.get("pdf_split_resume_state")
        return bool(self.cloud_only and task.get("document_type") == "pdf"
                    and task.get("status") == "error" and isinstance(state, dict)
                    and state.get("task_id") == task_id
                    and state.get("binding") == source_binding(task.get("document_input") or {}))

    def _request_task_id(self, request_id):
        with self.tasks._lock:
            return next((task_id for task_id, record in self.tasks._records.items()
                         if record.state.get("client_request_id") == request_id), None)

    def queue_upload(self, content, filename, document_type, client_request_id, options, function, call_args):
        """One request identity owns one immutable upload and one dispatch."""
        with self.tasks._request_lock:
            if client_request_id:
                previous_id = self._request_task_id(client_request_id)
                previous = self.tasks.snapshot(previous_id) if previous_id else None
                if previous is not None:
                    source = previous.get("document_input") or {}
                    if (source.get("sha256") != hashlib.sha256(content).hexdigest()
                            or source.get("bytes") != len(content) or source.get("filename") != filename
                            or source.get("document_type") != document_type or source.get("options") != options):
                        raise HTTPException(status_code=409, detail="本次上传标识已绑定其他文件或设置，请重新选择文件。")
                    return {"status": "success", "task_id": previous_id, "client_request_id": client_request_id,
                            **({"project_id":previous["project_id"]} if previous.get("project_id") else {})}
            project_id = None
            if document_type == "pdf" and self.projects and not self.cloud_only:
                digest = hashlib.sha256(content).hexdigest()
                existing = next((row for row in self.projects.find_existing(digest)
                                 if row.get("options") == options), None)
                if existing:
                    project_id = existing["project_id"]
                    self.projects.touch(project_id)
                    live = self.tasks.snapshot(existing.get("task_id")) if existing.get("task_id") else None
                    if live:
                        return {"status":"success","task_id":existing["task_id"],"project_id":project_id,
                                "reused_project":True,"client_request_id":client_request_id}
                    return {**self.dispatch_project(project_id),"reused_project":True,
                            "client_request_id":client_request_id}
            task_id = str(uuid.uuid4())
            if document_type == "pdf" and self.projects and not self.cloud_only:
                try:
                    project = self.projects.create(content, filename, options,
                        copy.deepcopy(self.get_curriculum()), task_id)
                    project_id = project["project_id"]
                except DocumentProjectError as exc:
                    raise HTTPException(400, str(exc)) from exc
            source_input = self.register_input(task_id, content, document_type, filename, **options)
            try:
                self.tasks.create(task_id, status="pending", document_type=document_type, temp_assets=[],
                    log="任务已排队，正在准备提取题目与配图...", client_request_id=client_request_id,
                    document_input=source_input, **({"project_id":project_id} if project_id else {}))
                if self.tasks.request_cancelled(client_request_id):
                    self.tasks.cancel(task_id)
                else:
                    try:
                        self.tasks.submit(task_id, function, task_id, content, filename, *call_args)
                    except ValueError:
                        if not self.tasks.is_cancelled(task_id):
                            raise
            except TaskQueueFull as exc:
                self.tasks.remove(task_id)
                self.inputs.pop(task_id, None)
                raise HTTPException(status_code=429, detail=str(exc)) from exc
            return {"status": "success", "task_id": task_id, "client_request_id": client_request_id,
                    **({"project_id":project_id,"project_revision":0,"expires_at":project["expires_at"]} if project_id else {})}

    def find_by_request(self, client_request_id: str):
        request_id = _document_request_id(client_request_id)
        if not request_id:
            raise HTTPException(status_code=400, detail="缺少文档请求标识。")
        task_id = self._request_task_id(request_id)
        task = self.tasks.snapshot(task_id) if task_id else None
        if task is not None:
            return self._status_payload(task_id, task)
        if self.tasks.request_cancelled(request_id):
            return {"status": "cancelled", "client_request_id": request_id, "can_resume": False}
        raise HTTPException(status_code=404, detail="尚未找到本次上传任务，请稍后重新连接。")

    def cancel_by_request(self, payload: dict):
        request_id = _document_request_id(payload.get("client_request_id"))
        if not request_id:
            raise HTTPException(status_code=400, detail="缺少文档请求标识。")
        records = self.tasks.cancel_by_request(request_id, document_type=payload.get("document_type"))
        if any(record and record.get("status") in {"completed", "error"} for record in records):
            return {"status": "success", "cancelled": False, "task_status": records[0]["status"],
                    "task_id": records[0].get("task_id")}
        return {"status": "success", "cancelled": bool(records), "cancellation_pending": not bool(records)}

    def resume(self, task_id: str):
        task = self.tasks.snapshot(task_id)
        if not task or not task.get("document_input"):
            raise HTTPException(status_code=404, detail="没有可继续处理的原文档。")
        pdf_partial_resume = self._can_resume_cloud_pdf_partial(task_id, task)
        split_retry = task.get("pdf_split_resume_state") if self._can_retry_pdf_split(task_id, task) else None
        if task.get("status") not in {"error", "interrupted"} and not pdf_partial_resume:
            raise HTTPException(status_code=409, detail="该任务当前不能继续处理。")
        if self.cloud_only and task.get("document_type") == "pdf" and not (pdf_partial_resume or split_retry):
            raise HTTPException(status_code=409, detail="PDF 已恢复原版处理流程，请重新上传试卷。")
        source = task["document_input"]
        content = self.read_source(task_id, task)
        if source.get("curriculum_sha256") != self._curriculum_sha256():
            raise HTTPException(status_code=409, detail="教材目录已变化，请保留原结果与原文件，重新上传后按当前教材分类。")
        options = source.get("options")
        kind = source.get("document_type")
        if kind in TEXT_TYPES:
            if (task.get("document_type") != kind or not isinstance(source.get("filename"), str)
                    or not isinstance(options, dict) or set(options) != {"paper_title"}
                    or not isinstance(options["paper_title"], str)):
                raise HTTPException(status_code=409, detail="原文档解析设置不完整，请重新上传。")
            return self._resubmit(task_id, self.run_text, content, source["filename"],
                                   document_type=kind, paper_title=options["paper_title"])
        option_names = ({"generate_answers", "page_range", "pdf_strategy", "pdf_verify_suspicions", "paper_title"}
                        if source.get("document_type") == "pdf" else
                        {"generate_answers", "docx_verify_suspicions", "paper_title"})
        optional = PDF_OPTIONAL_SETTINGS if source.get("document_type") == "pdf" else frozenset()
        if (source.get("document_type") not in {"pdf", "docx"} or not isinstance(options, dict)
                or set(options) - optional != option_names or not isinstance(source.get("filename"), str)):
            raise HTTPException(status_code=409, detail="原文档解析设置不完整，请重新上传。")
        if (type(options.get("generate_answers")) is not bool or not isinstance(options.get("paper_title"), str)
                or (source["document_type"] == "pdf" and (
                    type(options.get("pdf_verify_suspicions")) is not bool
                    or options.get("pdf_strategy") not in PDF_STRATEGIES
                    or type(options.get("whole_page_ocr_dpi", 150)) is not int
                    or options.get("whole_page_ocr_dpi", 150) not in {150, 300}
                    or options.get("pdf_mineru_figures", "system") not in PDF_MINERU_FIGURE_MODES
                    or options.get("pdf_ocr_engine", "existing") not in PDF_OCR_ENGINES
                    or not _valid_pdf_split_model(options.get("pdf_parse_model", ""))
                    or (options.get("page_range") is not None and not isinstance(options["page_range"], str))))
                or (source["document_type"] == "docx" and type(options.get("docx_verify_suspicions")) is not bool)):
            raise HTTPException(status_code=409, detail="原文档解析设置无效，请重新上传。")
        options = dict(options)
        options.pop("paper_title", None)
        function = self.run_pdf if source["document_type"] == "pdf" else self.run_docx
        checkpoint = (task.get("pdf_resume_state") if source["document_type"] == "pdf"
                      else task.get("docx_resume_state") or task.get("docx_source_cache"))
        if split_retry:
            options["split_retry"] = split_retry
        return self._resubmit(task_id, function, content, source["filename"], pdf_partial_resume,
                              **options, resume_state=checkpoint)

    def _resubmit(self, task_id, function, content, filename, pdf_partial_resume=False, **options):
        try:
            if pdf_partial_resume:
                self._restart_cloud_pdf_partial(task_id)
            else:
                self.tasks.restart(task_id)
            self.tasks.submit(task_id, function, task_id, content, filename, **options)
        except TaskQueueFull as exc:
            self.tasks.fail(task_id, str(exc))
            raise HTTPException(status_code=429, detail=str(exc))
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc))
        return {"status": "success", "task_id": task_id}

    def get_status(self, task_id: str, include_pdf_preview: bool = True):
        task = self.tasks.snapshot(task_id)
        if not task:
            return JSONResponse(
                content={"status": "error", "message": "未找到对应的任务 ID！"},
                status_code=404
            )
        if not include_pdf_preview and task.get("status") == "source_verification" and task.get("pdf_review_preview"):
            task.pop("data", None)
        return self._status_payload(task_id, task)

    def cancel(self, task_id: str):
        current = self.tasks.snapshot(task_id)
        if current is None:
            return JSONResponse(
                content={"status": "error", "message": "未找到对应的任务 ID！"},
                status_code=404
            )

        current_status = current.get("status")
        if current_status in {"completed", "error"}:
            # Never delete assets belonging to a task that already produced a
            # result.  The previous behavior reported success and could remove
            # completed PDF crop files after a late ESC/click.
            return JSONResponse(
                content={
                    "status": "error",
                    "message": "任务已结束，无法再中止。",
                    "task_status": current_status,
                },
                status_code=409,
            )
        if current_status == "cancelled":
            return {
                "status": "success",
                "message": "任务已中止。",
                "task_status": "cancelled",
            }

        task = self.tasks.cancel(task_id)
        if task is None:  # Defensive race guard; records are not normally removed here.
            return JSONResponse(
                content={"status": "error", "message": "未找到对应的任务 ID！"},
                status_code=404,
            )
        if task.get("status") != "cancelled":
            # The worker may have completed between the snapshot above and the
            # atomic cancel call.  Never delete assets from that completed result.
            return JSONResponse(
                content={
                    "status": "error",
                    "message": "任务已结束，无法再中止。",
                    "task_status": task.get("status"),
                },
                status_code=409,
            )
        if task.get("pdf_review_preview") and task.get("data"):
            return {"status": "success", "message": "已停止核验，当前题卡及原页仍可校对。",
                    "task_status": "cancelled"}
        removed = self.delete_temp_assets(list(task.get("temp_assets", [])))
        return {
            "status": "success",
            "message": f"任务已成功中止，已清理 {removed} 个临时资产",
            "task_status": "cancelled",
        }


def create_document_task_routers(
    *, get_service: Callable[[], DocumentTaskService],
) -> tuple[APIRouter, APIRouter]:
    """Keep project routes between resume and source downloads in the application."""
    upload_router = APIRouter()
    task_router = APIRouter()

    @upload_router.post("/api/upload/text-task")
    def upload_text_task(
        file: Optional[UploadFile] = File(None),
        files: Optional[list[UploadFile]] = File(None),
        client_request_id: str = Form(""),
        paper_title: str = Form(""),
    ):
        request_id = _document_request_id(client_request_id)
        title = paper_title.strip()
        try:
            if file is None:
                if not files or not any((part.filename or "").lower().endswith(".tex") for part in files):
                    raise ValueError("请选择含 .tex 文件的工程文件夹。")
                kind, filename = "tex_project", (title or "LaTeX 工程") + ".zip"
                content = pack_folder(files)
            else:
                filename = (file.filename or "").replace("\\", "/").rsplit("/", 1)[-1]
                kind = {"tex": "tex", "md": "markdown", "zip": "tex_project"}.get(
                    filename.rpartition(".")[2].lower())
                if not kind or "." not in filename:
                    raise ValueError("请选择 .tex、.md 或 LaTeX 工程 ZIP。")
                if files:
                    if kind == "tex_project" or len(files) > 20 or not all(
                            (part.filename or "").lower().endswith(IMAGE_EXTENSIONS) for part in files):
                        raise ValueError("单份源码可附带最多 20 张 PNG、JPEG、GIF 或 WebP 图片。")
                    kind += "_project"
                    filename += ".zip"
                    content = pack_folder([file, *files])
                else:
                    content = read_stream_limited(file.file, _source_limit(kind))
                if not content:
                    raise ValueError("试卷文件为空。")
        except UploadTooLargeError as exc:
            raise HTTPException(413, "文件超限，请检查源码、配图和工程总大小。") from exc
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        service = get_service()
        return service.queue_upload(content, filename, kind, request_id, {"paper_title": title},
                                    service.run_text, (kind, title))

    @upload_router.post("/api/upload/pdf-task")
    def upload_pdf_task(
        file: UploadFile = File(...),
        generate_answers: str = Form("false"),
        page_range: Optional[str] = Form(None),
        pdf_strategy: str = Form("native_preferred"),
        pdf_verify_suspicions: bool = Form(True),
        client_request_id: str = Form(""),
        paper_title: str = Form(""),
        whole_page_ocr_dpi: int = Form(150),
        pdf_mineru_figures: str = Form("system"),
        pdf_ocr_engine: str = Form("existing"),
        pdf_parse_model: str = Form(""),
    ):
        try:
            from mathbank.mineru_api import mineru_api_token

            client_request_id = _document_request_id(client_request_id)
            if pdf_strategy not in PDF_STRATEGIES:
                return JSONResponse(content={"status": "error", "message": "不支持的 PDF 解析策略。"}, status_code=400)
            if (whole_page_ocr_dpi not in {150, 300} or pdf_mineru_figures not in PDF_MINERU_FIGURE_MODES
                    or pdf_ocr_engine not in PDF_OCR_ENGINES or not _valid_pdf_split_model(pdf_parse_model)):
                raise HTTPException(status_code=400, detail="PDF 识图分辨率、配图方式、转录方式或拆题模型无效。")
            if pdf_strategy != "layout_aware":
                whole_page_ocr_dpi, pdf_mineru_figures, pdf_ocr_engine = 150, "system", "existing"
            if (pdf_mineru_figures == "mineru" or pdf_ocr_engine == "mineru") and not mineru_api_token():
                raise HTTPException(status_code=400, detail="请在 API 设置中填写 MinerU API Token。")
            if pdf_parse_model and not resolve_text_provider(pdf_parse_model).api_key:
                raise HTTPException(status_code=400, detail="所选拆题 API 尚未配置凭证，请检查 API 设置。")
            generate_answers_bool = generate_answers.lower() in ("true", "1", "yes")

            # 验证文件扩展名
            filename = file.filename or ""
            if not filename.lower().endswith(".pdf"):
                return JSONResponse(
                    content={"status": "error", "message": "上传文件格式不正确，必须为 .pdf 格式！"},
                    status_code=400
                )

            # Incremental cap avoids loading an arbitrarily large multipart file.
            try:
                content = read_stream_limited(file.file, MAX_PDF_BYTES)
            except UploadTooLargeError:
                return JSONResponse(
                    content={"status": "error", "message": f"PDF 文件过大，请上传 {MAX_PDF_BYTES // (1024 * 1024)}MB 以内的试卷文件！"},
                    status_code=413
                )
            if not content.lstrip().startswith(b"%PDF-"):
                return JSONResponse(
                    content={"status": "error", "message": "文件内容不是有效的 PDF 文档！"},
                    status_code=400,
                )

            options = dict(
                generate_answers=generate_answers_bool, page_range=page_range, pdf_strategy=pdf_strategy,
                pdf_verify_suspicions=bool(pdf_verify_suspicions) if pdf_strategy == "layout_aware" else False,
                paper_title=paper_title.strip())
            visual_options = {}
            if whole_page_ocr_dpi != 150:
                visual_options["whole_page_ocr_dpi"] = whole_page_ocr_dpi
            if pdf_mineru_figures != "system":
                visual_options["pdf_mineru_figures"] = pdf_mineru_figures
            if pdf_ocr_engine != "existing":
                visual_options["pdf_ocr_engine"] = pdf_ocr_engine
            if pdf_parse_model:
                visual_options["pdf_parse_model"] = pdf_parse_model
            options.update(visual_options)
            service = get_service()
            worker = partial(service.run_pdf, **visual_options) if visual_options else service.run_pdf
            return service.queue_upload(content, filename, "pdf", client_request_id, options,
                worker, (generate_answers_bool, page_range, pdf_strategy, options["pdf_verify_suspicions"]))
        except HTTPException:
            raise
        except Exception as e:
            return JSONResponse(
                content={"status": "error", "message": f"创建 PDF 解析任务失败: {str(e)}"},
                status_code=500
            )

    @upload_router.post("/api/upload/docx-task")
    def upload_docx_task(
        file: UploadFile = File(...),
        generate_answers: str = Form("false"),
        docx_verify_suspicions: str = Form("true"),
        client_request_id: str = Form(""),
        paper_title: str = Form(""),
    ):
        try:
            client_request_id = _document_request_id(client_request_id)
            generate_answers_bool = generate_answers.lower() in ("true", "1", "yes")

            # 验证文件扩展名
            filename = file.filename or ""
            if not filename.lower().endswith(".docx"):
                return JSONResponse(
                    content={"status": "error", "message": "上传文件格式不正确，必须为 .docx 格式！"},
                    status_code=400
                )

            try:
                content = read_stream_limited(file.file, MAX_PDF_BYTES)
            except UploadTooLargeError:
                return JSONResponse(
                    content={"status": "error", "message": f"Word 文件过大，请上传 {MAX_PDF_BYTES // (1024 * 1024)}MB 以内的试卷文件！"},
                    status_code=413
                )
            if len(content) < 4 or content[:4] != b"PK\x03\x04":
                return JSONResponse(
                    content={"status": "error", "message": "文件内容不是有效的 Word DOCX 压缩包！"},
                    status_code=400,
                )

            options = dict(
                generate_answers=generate_answers_bool,
                docx_verify_suspicions=docx_verify_suspicions.lower() in ("true", "1", "yes"),
                paper_title=paper_title.strip())
            service = get_service()
            return service.queue_upload(content, filename, "docx", client_request_id, options,
                service.run_docx, (generate_answers_bool, options["docx_verify_suspicions"]))
        except HTTPException:
            raise
        except Exception as e:
            return JSONResponse(
                content={"status": "error", "message": f"创建 Word 解析任务失败: {str(e)}"},
                status_code=500
            )

    @upload_router.get("/api/tasks/by-request/{client_request_id}/status")
    def get_document_task_by_request(client_request_id: str):
        return get_service().find_by_request(client_request_id)

    @upload_router.post("/api/tasks/cancel-by-request")
    def cancel_document_task_by_request(payload: dict):
        return get_service().cancel_by_request(payload)

    @upload_router.post("/api/tasks/{task_id}/resume")
    def resume_document_task(task_id: str):
        return get_service().resume(task_id)

    @task_router.get("/api/tasks/{task_id}/source")
    def download_document_source(task_id: str):
        from urllib.parse import quote
        service = get_service()
        task = service.tasks.snapshot(task_id)
        if not task or not task.get("document_input"):
            raise HTTPException(status_code=404, detail="没有可下载的原文档。")
        content = service.read_source(task_id, task)
        source = task["document_input"]
        filename = str(source.get("filename") or ("原文档.pdf" if source.get("document_type") == "pdf" else "原文档.docx"))
        filename = filename.replace("\\", "/").rsplit("/", 1)[-1]
        media_type = {
            "pdf": "application/pdf",
            "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            "tex": "application/x-tex", "markdown": "text/markdown",
            "tex_project": "application/zip", "markdown_project": "application/zip",
        }.get(source.get("document_type"), "application/octet-stream")
        return Response(content=content, media_type=media_type,
                        headers={"Content-Disposition": "attachment; filename*=UTF-8''" + quote(filename, safe="")})

    @task_router.get("/api/tasks/{task_id}/status")
    def get_pdf_task_status(task_id: str, include_pdf_preview: bool = True):
        return get_service().get_status(task_id, include_pdf_preview)

    @task_router.post("/api/tasks/{task_id}/retain")
    def retain_document_task(task_id: str):
        if get_service().tasks.retain(task_id):
            return {"status": "success"}
        raise HTTPException(status_code=404, detail="任务已过期或不可续期；已生成图片仍可通过原地址恢复。")

    @task_router.post("/api/tasks/{task_id}/cancel")
    def cancel_pdf_task(task_id: str):
        return get_service().cancel(task_id)

    @task_router.post("/api/ai/clear-temp-crops")
    def clear_temp_crops(payload: dict):
        """物理删除传递来的未入库临时裁剪图片路径"""
        try:
            paths = payload.get("paths", [])
            if not isinstance(paths, list):
                raise ValueError("paths 必须是数组。")
            removed_count = get_service().delete_temp_assets(paths)
            return {"status": "success", "message": f"成功物理清除 {removed_count} 张废弃插图图片。"}
        except Exception as e:
            return JSONResponse(
                content={"status": "error", "message": f"清理临时插图出错: {str(e)}"},
                status_code=500
            )

    return upload_router, task_router
