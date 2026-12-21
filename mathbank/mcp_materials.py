"""Teacher-selected source material for the host assistant. No model or remote calls."""
from __future__ import annotations

import base64
from concurrent.futures import ThreadPoolExecutor
import hashlib
from contextlib import contextmanager
from io import BytesIO
import math
from pathlib import Path
import re
import threading
from typing import NamedTuple

from PIL import Image, ImageOps

from mathbank import mcp_workspace as workspace
from mathbank.asset_security import InvalidImageError, normalize_raster_image
from mathbank.mcp_tools import IMAGE_LIMIT
from mathbank.mcp_workspace import WorkspaceError
from mathbank.pdf_layout import (
    MAX_FIGURE_AREA_RATIO, inspect_pdf_page, refine_pdf_material_box, scan_background_candidate_ids,
)
from mathbank.processing_limits import LIMITS
from mathbank.vector_figures import isolated_pdf_drawing, pdf_figure, vector_svg

TEXT_CHUNK = 16000
MAX_TEXT = 1_000_000
MAX_FIGURES = 100
MAX_SIDE = 2100
SOURCE_KINDS = {"pdf", "docx", "txt", "md", "tex", "png", "jpg", "jpeg", "webp"}
_PDF_LOCK = threading.Lock()


def source_limit(kind):
    if kind not in SOURCE_KINDS:
        raise WorkspaceError("请选择 PDF、Word (.docx)、图片、Markdown、TeX 或文本。")
    if kind in {"txt", "tex", "md"}:
        return LIMITS.text_source_bytes
    if kind in {"pdf", "docx"}:
        return LIMITS.document_upload_bytes
    return LIMITS.image_upload_bytes


@contextmanager
def _pdf_document(raw, *, expected_pages=None):
    import pymupdf
    try:
        with _PDF_LOCK, pymupdf.open(stream=raw, filetype="pdf") as document:
            # The app validated its configured page limit at handoff. A stdio
            # process does not load the application's .env or provider keys.
            if expected_pages is not None and len(document) != expected_pages:
                raise WorkspaceError("PDF 页数已变化，请重新选择材料。")
            limit = LIMITS.pdf_pages if expected_pages is None else expected_pages
            if not document.is_pdf or document.needs_pass or not 1 <= len(document) <= limit:
                raise WorkspaceError(f"请选择未加密、1 至 {LIMITS.pdf_pages} 页的 PDF。")
            yield document
    except WorkspaceError:
        raise
    except Exception:
        raise WorkspaceError("无法读取 PDF，请检查原件或改用单页图片。") from None


def _pdf_scale(sheet):
    import pymupdf
    width, height = sheet.rect.width, sheet.rect.height
    if not (1 <= width <= 40000 and 1 <= height <= 40000):
        raise WorkspaceError("PDF 页尺寸异常。")
    zoom = min(3.0, MAX_SIDE / max(width, height))
    bounds = (sheet.rect * pymupdf.Matrix(zoom, zoom)).irect
    return zoom, (bounds.width, bounds.height)


def _pdf_image(sheet):
    import pymupdf
    zoom, _ = _pdf_scale(sheet)
    pix = sheet.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), colorspace=pymupdf.csRGB, alpha=False)
    return Image.frombytes("RGB", (pix.width, pix.height), pix.samples), zoom


def _pdf_source(item):
    raw = workspace.read_file(workspace.folder("materials", item["id"]) / "source")
    if "sha256" in item and hashlib.sha256(raw).hexdigest() != item["sha256"]:
        raise WorkspaceError("PDF 原件已变化，请重新选择材料。")
    return raw


def _pdf_candidates(sheet):
    """Only public, outward-rounded regions. Never infer a question from a box."""
    result = {"vector_candidates": [], "raster_candidates": []}
    try:
        info = inspect_pdf_page(sheet, sheet.number)
        backgrounds = scan_background_candidate_ids(info)
        for candidate in info["candidates"]:
            if candidate["id"] in backgrounds:
                continue
            a, b, x, y = candidate["bbox"]
            result[candidate["type"] + "_candidates"].append({
                "id": candidate["id"], "box": [math.floor(a), math.floor(b), math.ceil(x), math.ceil(y)]})
    except (ValueError, RuntimeError, OverflowError):
        pass
    return result


def _pdf_pages(item, start, count, cancelled):
    pages, images, total = [], [], 0
    pending = None

    def append(meta, encoded):
        nonlocal total
        if cancelled():
            raise WorkspaceError("已取消材料读取。")
        data, mime, _ = encoded.result()
        if total + len(data) > IMAGE_LIMIT:
            return False
        total += len(data)
        pages.append(meta)
        images.append({"type": "image", "mimeType": mime, "data": base64.b64encode(data).decode("ascii")})
        return True

    # Only the detached PIL pixels go to the encoder. MuPDF stays on the
    # lock-owning thread; at most one preceding page can be in flight.
    with (_pdf_document(_pdf_source(item), expected_pages=item["count"]) as document,
          ThreadPoolExecutor(max_workers=1, thread_name_prefix="mcp-page") as encoder):
        for number in range(start, min(len(document) + 1, start + count)):
            if cancelled():
                raise WorkspaceError("已取消材料读取。")
            sheet = document[number - 1]
            image, _ = _pdf_image(sheet)
            if pending and not append(*pending):
                break
            job = encoder.submit(_encode_image, image)
            pending = ({"page": number, "width": image.width, "height": image.height,
                        **_pdf_candidates(sheet)}, job)
        else:
            if pending:
                append(*pending)
    next_page = start + len(pages)
    return {**workspace.summary(item), "unit": "pdf_pages", "pages": pages,
            "next_page": next_page if next_page <= item["count"] else None}, images


def _word(raw, stage):
    from mathbank.docx_helper import extract_docx_markdown
    result = extract_docx_markdown(raw, output_dir=stage, url_prefix="/figures")
    if not result.get("success"):
        raise WorkspaceError("Word 正文提取失败，请检查文件或改用 PDF。")
    text, figures = result["markdown"], []
    for i, url in enumerate(dict.fromkeys(result["image_paths"]), 1):
        if i > MAX_FIGURES:
            raise WorkspaceError("Word 插图过多，请分卷处理。")
        asset = stage / Path(url).name
        normalized = normalize_raster_image(workspace.read_file(asset))
        workspace.write_new(stage / f"figure-{i}", normalized.data)
        asset.unlink()
        figures.append(i)
        text = re.sub(r"!\[[^\]\n]*\]\(" + re.escape(url) + r"\)", f"[[图{i}]]", text)
        text = text.replace(url, f"[[图{i}]]")
    return text, len(figures), bool(result.get("diagnostics", {}).get("review_required"))


def create_material(raw, kind, title):
    if not raw or len(raw) > source_limit(kind):
        raise WorkspaceError("没有收到内容或材料超过容量限制。")
    title = title.strip() or "待录材料"
    if len(title) > 120 or any(ord(ch) < 32 for ch in title):
        raise WorkspaceError("材料标题请使用不超过 120 字的单行文字。")
    with workspace.staging("materials") as stage:
        meta = {"title": title, "format": kind, "figures": 0, "count": 1}
        if kind == "pdf":
            with _pdf_document(raw) as document:
                meta["count"] = len(document)
            meta["sha256"] = hashlib.sha256(raw).hexdigest()
            workspace.write_new(stage / "source", raw)
        elif kind in ("docx", "txt", "md", "tex"):
            if kind == "docx":
                try:
                    text, meta["figures"], meta["needs_review"] = _word(raw, stage)
                except InvalidImageError:
                    raise WorkspaceError("Word 含有无法安全读取的图片，请改用 PDF。") from None
            else:
                try:
                    text = raw.decode("utf-8-sig")
                except UnicodeError:
                    raise WorkspaceError("请使用 UTF-8 编码的文本。") from None
            if not text.strip() or "\x00" in text or len(text) > MAX_TEXT:
                raise WorkspaceError("材料正文为空、含无效字符或超过 100 万字，请分段处理。")
            meta["count"] = math.ceil(len(text) / TEXT_CHUNK)
            workspace.write_new(stage / "source", text.encode())
        else:
            try:
                image = normalize_raster_image(raw)
            except InvalidImageError:
                raise WorkspaceError("图片无法读取或尺寸过大。") from None
            workspace.write_new(stage / "source", image.data)
        summary = workspace.publish(stage, "materials", meta)
        return dict(summary, figures=meta["figures"], needs_review=meta.get("needs_review", False))


def _raster(item, page, figure, *, page_metadata=None):
    path = workspace.folder("materials", item["id"])
    if not 1 <= page <= item["count"]:
        raise WorkspaceError("页码或文本段号超出材料范围。")
    if figure is not None:
        if not 1 <= figure <= item["figures"]:
            raise WorkspaceError("材料没有对应的 Word 插图。")
        data = workspace.read_file(path / f"figure-{figure}")
    elif item["format"] == "pdf":
        with _pdf_document(_pdf_source(item), expected_pages=item["count"]) as document:
            sheet = document[page - 1]
            image, _ = _pdf_image(sheet)
            if page_metadata is not None:
                page_metadata.update(_pdf_candidates(sheet))
            return image
    elif item["format"] in ("docx", "txt", "md", "tex"):
        raise WorkspaceError("该材料是文字。Word 插图请指定 figure 编号。")
    else:
        data = workspace.read_file(path / "source")
    with Image.open(BytesIO(data)) as original:
        if original.width * original.height > LIMITS.image_pixels:
            raise WorkspaceError("图片像素数超过限制。")
        image = ImageOps.exif_transpose(original)
        image.thumbnail((MAX_SIDE, MAX_SIDE))
        return image.convert("RGBA" if "A" in image.getbands() else "RGB")


def _encode_image(image):
    out = BytesIO()
    image.save(out, format="PNG")
    if out.tell() <= IMAGE_LIMIT:
        return out.getvalue(), "image/png", ".png"
    out = BytesIO()
    rgb = Image.new("RGB", image.size, "white")
    rgb.paste(image, mask=image.getchannel("A") if "A" in image.getbands() else None)
    rgb.save(out, format="JPEG", quality=88)
    if out.tell() > IMAGE_LIMIT:
        raise WorkspaceError("图片过大，请缩小原图后重试。")
    return out.getvalue(), "image/jpeg", ".jpg"


def _pixel_box(size, box):
    width, height = size
    x0, y0, x1, y1 = box
    pixels = (int(x0 * width / 1000), int(y0 * height / 1000),
              math.ceil(x1 * width / 1000), math.ceil(y1 * height / 1000))
    if (not (0 <= x0 < x1 <= 1000 and 0 <= y0 < y1 <= 1000)
            or pixels[2] - pixels[0] < 3 or pixels[3] - pixels[1] < 3):
        raise WorkspaceError("配图裁切范围无效，请检查左、上、右、下四个坐标。")
    return pixels


class _PDFCrop(NamedTuple):
    data: bytes
    mime: str
    suffix: str
    svg: bytes | None
    pixels: tuple[int, int, int, int]
    size: tuple[int, int]
    isolated_form: bool


def _pdf_crop(item, page, box) -> _PDFCrop:
    """Use the same locked original and exact preview pixels for reading and staging."""
    import pymupdf
    if not 1 <= page <= item["count"]:
        raise WorkspaceError("页码超出材料范围。")
    with _pdf_document(_pdf_source(item), expected_pages=item["count"]) as document:
        sheet = document[page - 1]
        zoom, size = _pdf_scale(sheet)
        pixels = _pixel_box(size, box)
        # A whole page remains an ordinary raster, as with an omitted box.
        region = (box[2] - box[0]) * (box[3] - box[1]) <= MAX_FIGURE_AREA_RATIO * 1_000_000
        prose = []
        if region:
            try:
                adjusted, prose = refine_pdf_material_box(sheet, box)
                pixels = _pixel_box(size, adjusted)
            except (ValueError, RuntimeError, OverflowError):
                pass  # Missing geometry cannot invalidate an otherwise valid crop.
        clip = pymupdf.Rect(*(v / zoom for v in pixels)) & sheet.rect
        # Render only the selected pixels. Fall back to the original full
        # page if the renderer rounds any of the four device edges differently.
        pix = sheet.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), clip=clip,
                               colorspace=pymupdf.csRGB, alpha=False)
        if tuple(pix.irect) == pixels:
            crop = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
        else:
            crop = _pdf_image(sheet)[0].crop(pixels)
        data, mime, suffix = _encode_image(crop)
        svg = None
        isolated_form = False
        if region and suffix == ".png":
            # The page pixmap rounds up at its far edges. Invert the actual
            # rendering scale, not a second normalized or derotated rectangle.
            drawing = isolated_pdf_drawing(sheet, clip, zoom, None, prose) if prose else None
            if drawing and len(drawing[0]) <= IMAGE_LIMIT:
                paired, pixels = drawing
                isolated_form = True
            else:
                paired = pdf_figure(sheet, clip, data)
            if len(paired) <= IMAGE_LIMIT:
                svg = vector_svg(paired)
                if svg:
                    data = paired
        return _PDFCrop(data, mime, suffix, svg, pixels, size, isolated_form)


def read_material(material_id, page, figure, *, box=None, prefer_svg=False, page_count=1,
                  cancelled=lambda: False):
    item = workspace.manifest("materials", material_id)
    if not 1 <= page <= item["count"]:
        raise WorkspaceError("页码或文本段号超出材料范围。")
    if page_count != 1:
        if item["format"] != "pdf" or figure is not None or box is not None or prefer_svg:
            raise WorkspaceError("连续读取仅适用于 PDF 整页，请单独预览配图。")
        return _pdf_pages(item, page, page_count, cancelled)
    result = {**workspace.summary(item), "page": page, "figure_count": item["figures"],
              "needs_review": item.get("needs_review", False),
              "next_page": page + 1 if page < item["count"] else None}
    if box is not None or prefer_svg:
        if item["format"] != "pdf" or figure is not None or box is None:
            raise WorkspaceError("预览配图请指定 PDF 页码和图框，不能同时指定 Word 插图编号。")
        crop = _pdf_crop(item, page, box)
        data, mime = (crop.svg, "image/svg+xml") if prefer_svg and crop.svg else (crop.data, crop.mime)
        x0, y0, x1, y1 = crop.pixels
        result.update(unit="image", figure=None, box=box, pixel_box=list(crop.pixels),
                      page_width=crop.size[0], page_height=crop.size[1], has_vector=bool(crop.svg),
                      width=x1-x0, height=y1-y0, isolated_form=crop.isolated_form)
        return result, {"type": "image", "mimeType": mime, "data": base64.b64encode(data).decode("ascii")}
    if figure is None and item["format"] in ("docx", "txt", "md", "tex"):
        full = workspace.read_file(workspace.folder("materials", material_id) / "source").decode()
        result["text"] = full[(page - 1) * TEXT_CHUNK:page * TEXT_CHUNK]
        result["unit"] = "text_chunk"
        return result, None
    image = _raster(item, page, figure, page_metadata=result)
    data, mime, _ = _encode_image(image)
    result.update(width=image.width, height=image.height, figure=figure, unit="image")
    return result, {"type": "image", "mimeType": mime, "data": base64.b64encode(data).decode("ascii")}


def crop_material(item, ref):
    if item["format"] == "pdf" and ref.figure is None and ref.box is not None:
        crop = _pdf_crop(item, ref.page, ref.box)
        return crop.data, crop.suffix
    image = _raster(item, ref.page, ref.figure)
    if ref.box is not None:
        image = image.crop(_pixel_box(image.size, ref.box))
    data, _, suffix = _encode_image(image)
    return data, suffix
