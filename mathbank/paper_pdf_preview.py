"""Keep bounded, immutable PDF previews for page views and downloads."""

from collections import OrderedDict
from threading import BoundedSemaphore, Lock
from uuid import uuid4

import pymupdf


_MAX_DOCUMENTS = 6
_MAX_BYTES = 128 * 1024 * 1024
_documents: OrderedDict[str, bytes] = OrderedDict()
_lock = Lock()
_render_lock = Lock()

compile_slot = BoundedSemaphore(1)


def publish(pdf: bytes) -> dict:
    if len(pdf) > _MAX_BYTES:
        raise ValueError("PDF 体积过大，请使用 LaTeX PDF 导出。")
    with _render_lock, pymupdf.open(stream=pdf, filetype="pdf") as document:
        pages = [[page.rect.width, page.rect.height] for page in document]
    preview_id = uuid4().hex
    with _lock:
        _documents[preview_id] = pdf
        while len(_documents) > _MAX_DOCUMENTS or sum(map(len, _documents.values())) > _MAX_BYTES:
            _documents.popitem(last=False)
    return {"id": preview_id, "pages": pages}


def get_pdf(preview_id: str) -> bytes:
    with _lock:
        pdf = _documents[preview_id]
        _documents.move_to_end(preview_id)
        return pdf


def render_page(preview_id: str, number: int) -> bytes:
    pdf = get_pdf(preview_id)
    with _render_lock, pymupdf.open(stream=pdf, filetype="pdf") as document:
        if not 1 <= number <= document.page_count:
            raise IndexError(number)
        page = document[number - 1]
        scale = min(2, 1600 / max(page.rect.width, page.rect.height))
        return page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), alpha=False).tobytes("png")
