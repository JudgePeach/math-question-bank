"""Private, bounded exchange between the desktop UI and local stdio clients.

Published folders are immutable except for per-question save receipts. Neither
the browser nor an assistant supplies a filesystem path.
"""
from __future__ import annotations

from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import tempfile
from datetime import datetime, timezone
from uuid import uuid4

from mathbank.paths import MCP_WORKSPACE_DIR


KINDS = ("materials", "batches", "exports", "paper_drafts", "carts", "corrections")
KEY = re.compile(r"[a-f0-9]{32}")
MAX_RECORDS = 100
MAX_DATA = 128 * 1024 * 1024
MAX_STORAGE = 1024 * 1024 * 1024
MAX_META = 1024 * 1024
MAX_PDF_PAGES_PER_READ = 12
MAX_SUBMISSION = 20
MAX_PDF_SUBMISSION = 25


class WorkspaceError(ValueError):
    """Safe, user-facing error without raw file or DB diagnostics."""


def _check(path: Path, *, directory=False):
    info = path.lstat()
    check = stat.S_ISDIR if directory else stat.S_ISREG
    if (not check(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
            or not directory and info.st_nlink != 1):
        raise WorkspaceError("助手文件位置异常，请检查本机目录。")
    return info


def _parent(kind, create=False):
    if kind not in KINDS:
        raise WorkspaceError("助手记录类别无效。")
    root = MCP_WORKSPACE_DIR
    for path in (root.parent, root, root / kind):
        if create:
            path.mkdir(mode=0o700, exist_ok=True)
        _check(path, directory=True)
    return root / kind


def check_temp_directory(path):
    """Require a real upload directory before extracting review images."""
    _check(path.parent, directory=True)
    _check(path, directory=True)


def folder(kind, key):
    if not isinstance(key, str) or not KEY.fullmatch(key):
        raise WorkspaceError("请使用题库提供的完整编号。")
    path = _parent(kind) / key
    _check(path, directory=True)
    return path


def read_file(path, limit=MAX_DATA):
    before = _check(path)
    if before.st_size > limit:
        raise WorkspaceError("助手文件超过允许大小。")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0) | getattr(os, "O_NONBLOCK", 0)
    with os.fdopen(os.open(path, flags), "rb") as stream:
        info = os.fstat(stream.fileno())
        if not os.path.samestat(info, before) or not stat.S_ISREG(info.st_mode):
            raise WorkspaceError("助手文件已变化，请重试。")
        data = stream.read(limit + 1)
    if len(data) != before.st_size:
        raise WorkspaceError("助手文件已变化，请重试。")
    return data


def write_new(path, data):
    if len(data) > MAX_DATA:
        raise WorkspaceError("文件过大，请减少页数或分批处理。")
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
    with os.fdopen(os.open(path, flags, 0o600), "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def manifest(kind, key):
    try:
        item = json.loads(read_file(folder(kind, key) / "record.json", MAX_META))
    except FileNotFoundError:
        raise WorkspaceError("找不到该记录，可能已移除或来自另一份题库。") from None
    except (ValueError, RecursionError):
        raise WorkspaceError("助手记录暂不可读。") from None
    if not isinstance(item, dict) or item.get("id") != key or item.get("kind") != kind:
        raise WorkspaceError("助手记录校验失败。")
    return item


def saved_indices(key):
    """Receipts are published after a successful browser save or server transaction."""
    return {int(p.stem) for p in folder("batches", key).glob("*.saved") if re.fullmatch(r"[0-9]{1,3}", p.stem)}


def batch_status(count, saved):
    if any(not 0 <= n < count for n in saved):
        raise WorkspaceError("批次题数与保存回执不一致，请核对原批次。")
    n = len(saved)
    return {"saved": n, "status": "saved" if n == count else ("partial" if n else "pending_review")}


def summary(item):
    result = {k: item[k] for k in ("kind", "id", "title", "created", "size", "count", "version_code",
                                  "format", "filename", "sha256", "material_id", "total_score", "paper_type", "expires") if k in item}
    if item["kind"] == "batches":
        result.update(batch_status(item["count"], saved_indices(item["id"])))
    return result


def records(kind):
    try:
        dirs = list(_parent(kind).iterdir())
    except FileNotFoundError:
        return []
    rows = []
    for path in dirs:
        if KEY.fullmatch(path.name):
            try:
                rows.append(summary(manifest(kind, path.name)))
            except (OSError, ValueError, KeyError):
                continue
    return sorted(rows, key=lambda row: row["created"], reverse=True)


@contextmanager
def staging(kind):
    parent = _parent(kind, True)
    path = Path(tempfile.mkdtemp(dir=parent, prefix=".pending-"))
    try:
        yield path
    finally:
        if path.exists():
            shutil.rmtree(path, ignore_errors=True)


def publish(path, kind, metadata, *, key=None):
    parent = _parent(kind)
    key = key or uuid4().hex
    if path.parent != parent or not KEY.fullmatch(key):
        raise WorkspaceError("助手记录编号无效。")
    size = sum(_check(p).st_size for p in path.iterdir())
    rows = records(kind)
    if len(rows) >= MAX_RECORDS or size + sum(r["size"] for r in rows) > MAX_STORAGE:
        raise WorkspaceError("助手暂存区已满，请在题库中下载或清理不再需要的记录。")
    item = dict(metadata, id=key, kind=kind, size=size, created=datetime.now(timezone.utc).isoformat())
    data = encode(item)
    if len(data) > MAX_META:
        raise WorkspaceError("本次内容过长，请分批提交。")
    write_new(path / "record.json", data)
    try:
        os.rename(path, parent / key)
    except OSError:
        if kind in {"batches", "paper_drafts", "corrections"} and (parent / key).is_dir():
            previous = manifest(kind, key)
            if previous["sha256"] == item["sha256"]:
                return summary(previous)
        raise
    return summary(item)


def remove(kind, key):
    path = folder(kind, key)
    trash = path.with_name(".removed-" + uuid4().hex)
    os.rename(path, trash)
    shutil.rmtree(trash)


def export_path(item):
    name = item["filename"]
    if (not isinstance(name, str) or Path(name).name != name or name in (".", "..")
            or re.search(r'[/\\:\x00-\x1f]', name) or Path(name).suffix not in (".pdf", ".zip", ".docx", ".md")):
        raise WorkspaceError("导出文件名无效。")
    return folder("exports", item["id"]) / name


def exported_bytes(key):
    item = manifest("exports", key)
    data = read_file(export_path(item))
    if hashlib.sha256(data).hexdigest() != item["sha256"]:
        raise WorkspaceError("导出文件发生变化，请重新导出。")
    return item["filename"], data
