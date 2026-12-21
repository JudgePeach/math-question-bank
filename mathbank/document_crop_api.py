"""Crop a PDF task page, restoring retained project pages from the local source when needed."""

import math
import uuid
from pathlib import Path
from typing import Callable

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from PIL import Image

from mathbank.asset_security import resolve_upload_asset
from mathbank.document_projects import DocumentProjectError
from mathbank.document_task_api import DocumentTaskService
from mathbank.processing_limits import LIMITS


def _crop_coordinates(payload):
    ymin = float(payload.get("ymin", 0))
    xmin = float(payload.get("xmin", 0))
    ymax = float(payload.get("ymax", 0))
    xmax = float(payload.get("xmax", 0))
    coordinates = (ymin, xmin, ymax, xmax)
    if not all(math.isfinite(value) for value in coordinates):
        raise ValueError("裁剪坐标必须是有限数值。")
    if not (
        0 <= ymin < ymax <= 100
        and 0 <= xmin < xmax <= 100
    ):
        raise ValueError("裁剪坐标必须位于 0–100，且框选区域不能为空。")

    return xmin, ymin, xmax, ymax


def _page_image(task_id, page_index, task, projects, project_id, *, temp_dir, uploads_dir, upload_url_prefix):
    selected_numbers = task.get("page_numbers")
    img_filename = f"pdf_page_{task_id}_{page_index}.png"
    img_filepath = temp_dir / img_filename
    if project_id and isinstance(selected_numbers, list) and page_index + 1 in selected_numbers:
        page_images = task.get("page_images") or []
        local_index = selected_numbers.index(page_index + 1)
        if local_index < len(page_images):
            img_filepath = resolve_upload_asset(page_images[local_index], uploads_dir=uploads_dir,
                url_prefix=upload_url_prefix, require_file=False)
    if project_id and not img_filepath.is_file():
        # Regenerate pixels from the saved original PDF, with zero AI calls.
        import pymupdf as fitz
        with fitz.open(stream=projects.load_source(project_id), filetype="pdf") as document:
            if page_index >= len(document):
                raise ValueError("页码越界。")
            pixmap = document[page_index].get_pixmap(matrix=fitz.Matrix(2, 2))
            img_filepath = temp_dir / img_filename
            pixmap.save(str(img_filepath))
            projects.register_assets(project_id, [f"/{upload_url_prefix}/tmp/{img_filename}"])
    return img_filepath


def create_document_crop_router(
    *, get_service: Callable[[], DocumentTaskService], uploads_dir: str | Path, upload_url_prefix: str,
) -> APIRouter:
    router = APIRouter()
    temp_dir = Path(uploads_dir) / "tmp"

    def crop(payload, service, project_id=None):
        try:
            if not isinstance(payload, dict):
                raise ValueError("裁剪参数格式不正确。")
            try:
                task_id = str(uuid.UUID(str(payload.get("task_id", ""))))
            except (ValueError, AttributeError) as exc:
                raise ValueError("任务 ID 格式不正确。") from exc
            task = service.tasks.snapshot(task_id)
            if project_id:
                metadata = service.projects.get(project_id)
                task = service.projects.load_task(project_id)
                task_id = metadata.get("task_id") or project_id
                task = {**task, "document_type": "pdf"}
            if not task or task.get("document_type") != "pdf":
                return JSONResponse(
                    content={"status": "error", "message": "未找到对应的 PDF 任务！"},
                    status_code=404,
                )
            if not project_id and task.get("status") in {"cancelled", "error"}:
                raise ValueError("已取消或失败的 PDF 任务不能再裁剪。")
            page_index = int(payload.get("page_index", 0))
            selected_numbers = task.get("page_numbers")
            if page_index < 0 or (
                isinstance(selected_numbers, list) and page_index + 1 not in selected_numbers
            ) or (selected_numbers is None and page_index >= LIMITS.pdf_pages):
                raise ValueError("页码越界。")
            xmin, ymin, xmax, ymax = _crop_coordinates(payload)

            img_filepath = _page_image(
                task_id, page_index, task, service.projects, project_id,
                temp_dir=temp_dir, uploads_dir=uploads_dir, upload_url_prefix=upload_url_prefix,
            )
            if not img_filepath.is_file() or img_filepath.is_symlink():
                return JSONResponse(
                    content={"status": "error", "message": "未找到对应的 PDF 页面图片！"},
                    status_code=404
                )

            with Image.open(img_filepath) as img:
                img.load()
                w, h = img.size

                # Convert percentage to pixels.
                left = max(0, min((xmin / 100.0) * w, w - 1))
                top = max(0, min((ymin / 100.0) * h, h - 1))
                right = max(left + 1, min((xmax / 100.0) * w, w))
                bottom = max(top + 1, min((ymax / 100.0) * h, h))
                cropped = img.crop((left, top, right, bottom))

            crop_filename = f"pdf_crop_{task_id}_{uuid.uuid4().hex[:12]}.png"
            crop_filepath = temp_dir / crop_filename
            from io import BytesIO
            preview = BytesIO()
            cropped.save(preview, format="PNG")
            data = preview.getvalue()
            if project_id or task.get("document_input"):
                try:
                    import pymupdf as fitz
                    from .vector_figures import pdf_figure
                    source = (service.projects.load_source(project_id) if project_id
                              else service.read_source(task_id, task))
                    with fitz.open(stream=source, filetype="pdf") as document:
                        page = document[page_index]
                        rect = page.rect
                        clip = fitz.Rect(left/w*rect.width, top/h*rect.height,
                                         right/w*rect.width, bottom/h*rect.height)
                        data = pdf_figure(page, clip, data)
                except Exception:
                    pass  # A retained raster page can outlive the original.
            crop_filepath.write_bytes(data)

            img_url = f"/{upload_url_prefix}/tmp/{crop_filename}"
            if project_id:
                service.projects.register_assets(project_id, [img_url])
                service.tasks.add_temp_asset(task_id, img_url)
            elif not service.tasks.add_temp_asset(task_id, img_url):
                crop_filepath.unlink(missing_ok=True)
                raise ValueError("任务记录已过期，无法登记裁剪图片。")
            return {"status": "success", "image_path": img_url}
        except ValueError as e:
            return JSONResponse(
                content={"status": "error", "message": f"手动裁剪失败: {str(e)}"},
                status_code=400,
            )
        except Exception as e:
            return JSONResponse(
                content={"status": "error", "message": f"手动裁剪失败: {str(e)}"},
                status_code=500
            )

    @router.post("/api/ai/manual-crop-pdf")
    def manual_crop_pdf(payload: dict):
        """Crop locally, including retained projects whose runtime task expired."""
        service = get_service()
        project_id = payload.get("project_id") if isinstance(payload, dict) else None
        if project_id:
            try:
                if not service.projects:
                    raise DocumentProjectError("本地工程未启用。")
                with service.projects.operation(project_id):
                    service.projects.touch(project_id)
                    return crop(payload, service, project_id)
            except DocumentProjectError as exc:
                return JSONResponse({"status": "error", "message": str(exc)}, status_code=409)
        return crop(payload, service)

    return router
