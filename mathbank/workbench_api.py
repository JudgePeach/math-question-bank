"""Workbench HTML, icons, editor formatting and local image uploads."""

import json
import os
import uuid
from pathlib import Path
from typing import Callable

from fastapi import APIRouter, File, Form, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse

from mathbank.asset_security import (
    InvalidImageError, MAX_SINGLE_IMAGE_BYTES, UploadTooLargeError, normalize_raster_image, read_stream_limited,
)
from mathbank.fraction_style import normalize_fraction_style
from mathbank.paper_layout import MAX_SOLUTION_LINES, SOLUTION_LINE_PX, paper_typography_css
from mathbank.paths import STATIC_CSS_DIR, STATIC_DIR, STATIC_JS_DIR
from mathbank.processing_limits import public_processing_limits
from mathbank.vector_figures import normalize_svg_upload


def create_workbench_router(
    *, local_token: str, server_instance_id: str, is_pdf_cloud_only: Callable[[], bool],
    uploads_dir: str | Path, upload_url_prefix: str,
) -> APIRouter:
    router = APIRouter()

    @router.get("/")
    def read_index():
        from mathbank.ui_settings import community_qa_enabled, render_qa_visibility

        index_path = str(STATIC_DIR / "index.html")
        if os.path.exists(index_path):
            with open(index_path, "r", encoding="utf-8") as f:
                html_content = f.read()
            qa_enabled = community_qa_enabled()
            html_content = render_qa_visibility(html_content, enabled=qa_enabled)

            # Inject dynamic cache-busting version parameter based on file mtime
            js_files = [
                "api.js", "assistant-setup.js", "mobile-link.js", "assistant-workspace.js", "knowledge-points.js", "editor.js", "ocr.js", "import.js", "document-import-session.js", "document-import-queue.js",
                "assistant-review.js", "paper.js", "paper-selection-review.js", "dashboard.js", "lesson-studio.js",
                "workspace.js", "qa-data.js", "qa.js",
            ]
            for js in js_files:
                js_path = str(STATIC_JS_DIR / js)
                mtime = int(os.path.getmtime(js_path)) if os.path.exists(js_path) else 0
                # Replace template version parameter
                html_content = html_content.replace(f"/static/js/{js}?v=1.0.1", f"/static/js/{js}?v={mtime}")
                # Also handle plain scripts references if they exist
                html_content = html_content.replace(f'src="/static/js/{js}"', f'src="/static/js/{js}?v={mtime}"')

            # Inject dynamic cache-busting version parameter for app.css and favicon assets
            for css in ("app.css", "workbench.css", "reading-room.css", "knowledge-points.css", "assistant-setup.css", "assistant-review.css", "mobile-link.css"):
                css_path = STATIC_CSS_DIR / css
                css_mtime = int(css_path.stat().st_mtime) if css_path.is_file() else 0
                html_content = html_content.replace(f'/static/css/{css}', f'/static/css/{css}?v={css_mtime}')

            fav_path = str(STATIC_DIR / "favicon.png")
            fav_mtime = int(os.path.getmtime(fav_path)) if os.path.exists(fav_path) else 0
            html_content = html_content.replace('/static/favicon.png', f'/static/favicon.png?v={fav_mtime}')

            # Inject the token and server_instance_id directly into index.html to bypass any cookie blocking policies
            token_script = f'<script>window.__localToken = "{local_token}"; window.__serverInstanceId = "{server_instance_id}"; window.__qaEnabled = {json.dumps(qa_enabled)}; window.__pdfCloudOnly = {json.dumps(is_pdf_cloud_only())}; window.__processingLimits = {json.dumps(public_processing_limits())}; window.__paperSolutionLines = {{px: {SOLUTION_LINE_PX}, max: {MAX_SOLUTION_LINES}}};</script>'
            html_content = html_content.replace(
                '<head>', f'<head>\n    {token_script}\n    <style>{paper_typography_css()}</style>',
            )
            html_content = html_content.replace('</body>', '<script src="/static/js/storage-status.js"></script></body>')

            res = HTMLResponse(content=html_content)
            res.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
            res.headers["Pragma"] = "no-cache"
            res.headers["Expires"] = "0"

            res.set_cookie(
                key="local_token",
                value=local_token,
                httponly=False,  # JavaScript must be able to read this cookie to send it back via headers
                samesite="lax",
                secure=False
            )
            return res
        return JSONResponse(
            content={"status": "error", "message": "static/index.html not found. Please create it."},
            status_code=404
        )

    @router.get("/favicon.ico", include_in_schema=False)
    def read_favicon():
        favicon_path = str(STATIC_DIR / "favicon.ico")
        if os.path.exists(favicon_path):
            res = FileResponse(favicon_path, media_type="image/x-icon")
            res.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
            res.headers["Pragma"] = "no-cache"
            res.headers["Expires"] = "0"
            return res
        favicon_png_path = str(STATIC_DIR / "favicon.png")
        if os.path.exists(favicon_png_path):
            res = FileResponse(favicon_png_path, media_type="image/png")
            res.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
            res.headers["Pragma"] = "no-cache"
            res.headers["Expires"] = "0"
            return res
        return JSONResponse(
            content={"status": "error", "message": "favicon not found."},
            status_code=404
        )

    @router.get("/favicon.svg", include_in_schema=False)
    def read_favicon_svg():
        svg_path = str(STATIC_DIR / "favicon.svg")
        if os.path.exists(svg_path):
            res = FileResponse(svg_path, media_type="image/svg+xml")
            res.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
            res.headers["Pragma"] = "no-cache"
            res.headers["Expires"] = "0"
            return res
        return JSONResponse(
            content={"status": "error", "message": "favicon.svg not found."},
            status_code=404
        )

    @router.get("/apple-touch-icon.png", include_in_schema=False)
    @router.get("/apple-touch-icon-precomposed.png", include_in_schema=False)
    def read_apple_touch_icon():
        for name in ["apple-touch-icon.png", "favicon.png"]:
            icon_path = str(STATIC_DIR / name)
            if os.path.exists(icon_path):
                res = FileResponse(icon_path, media_type="image/png")
                res.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
                res.headers["Pragma"] = "no-cache"
                res.headers["Expires"] = "0"
                return res
        return JSONResponse(
            content={"status": "error", "message": "apple touch icon not found."},
            status_code=404
        )

    @router.post("/api/format/fractions")
    def format_fraction_style(text: str = Form("", max_length=200000)):
        """Format an editor snapshot without reading or writing stored questions."""
        normalized = normalize_fraction_style(text)
        return {"text": normalized, "changed": normalized != text}

    @router.post("/api/upload")
    def upload_image(file: UploadFile = File(...)):
        try:
            raw = read_stream_limited(file.file, MAX_SINGLE_IMAGE_BYTES)
            # Only the editor accepts XML. Both branches validate the actual
            # bytes and store a generated passive image, never the source file.
            is_svg = (raw.startswith((b"\xff\xfe", b"\xfe\xff"))
                      or raw.removeprefix(b"\xef\xbb\xbf").lstrip().startswith(b"<"))
            normalized = normalize_svg_upload(raw) if is_svg else normalize_raster_image(raw)

            filename = f"{uuid.uuid4().hex}{normalized.extension}"
            filepath = os.path.join(uploads_dir, filename)

            with open(filepath, "wb") as f:
                f.write(normalized.data)

            relative_path = f"/{upload_url_prefix}/{filename}"
            return {
                "status": "success",
                "file_path": relative_path,
                "filename": file.filename,
                "vector": is_svg,
            }
        except UploadTooLargeError:
            return JSONResponse(
                content={"status": "error", "message": f"图片过大，请上传 {MAX_SINGLE_IMAGE_BYTES // (1024 * 1024)}MB 以内的文件。"},
                status_code=413,
            )
        except InvalidImageError as e:
            return JSONResponse(
                content={"status": "error", "message": f"图片上传失败: {str(e)}"},
                status_code=400,
            )
        except Exception as e:
            print(f"[Upload Error] {type(e).__name__}: {e}")
            return JSONResponse(
                content={"status": "error", "message": "文件上传失败，请检查文件后重试。"},
                status_code=500
            )

    return router
