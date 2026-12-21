"""Verified full backups and restores for MathBank persistent data."""

from __future__ import annotations

import datetime as dt
import hashlib
import hmac
import json
import os
import re
import shutil
import sqlite3
import stat
import tempfile
import threading
import time
import unicodedata
import uuid
import zipfile
from contextlib import closing, contextmanager, nullcontext
from pathlib import Path, PurePosixPath
from typing import Any

from mathbank import __version__
from mathbank.asset_security import (
    SAFE_IMAGE_EXTENSIONS, fsync_writable_file, harden_private_path, replace_file_atomic,
)
from mathbank.storage_access import check_directory_access
from mathbank.content_sources import (
    CONTENT_SOURCES_JSON_NAME, CONTENT_SOURCES_NOTICE_NAME, CONTENT_SOURCES_PATH,
    content_source_export_files, validate_content_sources,
)
from mathbank.question_assets import embedded_question_assets, structured_question_assets
from mathbank.paths import (
    DATA_BACKUP_DIR,
    DATABASE_FILE,
    FULL_BACKUP_DIR,
    PRE_RESTORE_BACKUP_DIR,
    SYSTEM_GENERATED_DIR,
    UPLOADS_DIR,
)


BACKUP_FORMAT_VERSION = 2
MISSING_UPLOAD_BACKUP_FORMAT_VERSION = 3
SUPPORTED_BACKUP_FORMAT_VERSIONS = frozenset({1, BACKUP_FORMAT_VERSION, MISSING_UPLOAD_BACKUP_FORMAT_VERSION})
DEFAULT_RETENTION = 10
MAX_BACKUP_UNCOMPRESSED_BYTES = 10 * 1024 * 1024 * 1024
MAX_BACKUP_MEMBERS = 100_000
MAX_MANIFEST_BYTES = 8 * 1024 * 1024
MAX_LARGE_MANIFEST_BYTES = 32 * 1024 * 1024
MAX_MEMBER_NAME_BYTES = 4096
MAX_CONTENT_SOURCE_BYTES = 1024 * 1024
BACKUP_BUSY_TIMEOUT_SECONDS = 10.0
BACKUP_BUSY_RETRY_SECONDS = 0.05
BACKUP_PAGES_PER_STEP = 256
# Python 3.10 exposes backup progress statuses, but not these named constants.
_SQLITE_BUSY_CODES = frozenset({getattr(sqlite3, "SQLITE_BUSY", 5), getattr(sqlite3, "SQLITE_LOCKED", 6)})
_CONTENT_SOURCE_MEMBERS = frozenset({CONTENT_SOURCES_JSON_NAME, CONTENT_SOURCES_NOTICE_NAME})
_automatic_backup_lock = threading.Lock()
_UPLOAD_URL_PATTERN = re.compile(
    r"/static/uploads/[A-Za-z0-9][A-Za-z0-9_.\-/]*"
)
_SAFE_UPLOAD_COMPONENT = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")


class BackupBusyError(TimeoutError):
    """A continuous SQLite lock prevented a complete backup snapshot."""

    backup_busy = True


class BackupStopped(Exception):
    """Normal service shutdown interrupted unpublished background work."""


_worker = threading.local()


@contextmanager
def background_backup(stop):
    """Pace the automatic worker only. Manual and pre-write backups stay synchronous."""
    previous = getattr(_worker, "budget", None)
    _worker.budget = (stop, time.thread_time(), time.monotonic())
    try:
        yield
    finally:
        _worker.budget = previous


def backup_checkpoint():
    budget = getattr(_worker, "budget", None)
    if budget is None:
        return
    stop, cpu_start, wall_start = budget
    if stop.is_set():
        raise BackupStopped()
    cpu = time.thread_time() - cpu_start
    if cpu < 0.016:
        return
    # Target half of one core during a CPU-bound phase. Time already spent
    # waiting for storage counts as a break. Never slow foreground threads.
    pause = min(0.040, 2 * cpu - (time.monotonic() - wall_start))
    if pause > 0 and stop.wait(pause):
        raise BackupStopped()
    _worker.budget = (stop, time.thread_time(), time.monotonic())


def _backup_count_tables(schema_version: int) -> set[str]:
    """Use the archive's schema, so new code can still back up old databases."""

    tables = {"questions", "question_curriculums", "papers", "paper_questions"}
    if schema_version >= 6:
        tables.add("question_fingerprints")
    if schema_version >= 11:
        tables.add("question_sub_knowledge")
    if schema_version >= 12:
        tables.update({
            "knowledge_points", "knowledge_point_curriculums", "question_knowledge_points",
        })
    if schema_version >= 13:
        tables.update({"question_source_labels", "question_references"})
    if schema_version >= 14:
        tables.add("document_import_receipts")
    if schema_version >= 16:
        tables.add("library_import_receipts")
    return tables


class RuntimeLock:
    """A held cross-platform advisory lock released by :meth:`close`."""

    def __init__(self, handle, platform_name: str):
        self._handle = handle
        self._platform_name = platform_name

    def close(self) -> None:
        if self._handle is None:
            return
        handle, self._handle = self._handle, None
        try:
            _unlock_runtime_file(handle, self._platform_name)
        except OSError:
            # Closing the descriptor releases both flock and msvcrt locks; a
            # late unlock error must not misreport a completed restore.
            pass
        finally:
            handle.close()

    def __enter__(self) -> "RuntimeLock":
        return self

    def __exit__(self, _exc_type, _exc, _traceback) -> None:
        self.close()


class RuntimeLockError(RuntimeError):
    """Raised when another MathBank server owns the runtime lock."""


def _lock_runtime_file(handle, platform_name: str) -> None:
    handle.seek(0)
    if platform_name == "nt":
        import msvcrt

        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl

        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)


def _unlock_runtime_file(handle, platform_name: str) -> None:
    handle.seek(0)
    if platform_name == "nt":
        import msvcrt

        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
    else:
        import fcntl

        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def acquire_runtime_lock(
    lock_path: Path | None = None, *, platform_name: str | None = None
) -> RuntimeLock:
    """Acquire the lock shared by the server and destructive restore CLI."""

    target = Path(lock_path or (SYSTEM_GENERATED_DIR / "runtime.lock"))
    target.parent.mkdir(parents=True, exist_ok=True)
    handle = target.open("a+b")
    harden_private_path(target)
    try:
        handle.seek(0, os.SEEK_END)
        if handle.tell() == 0:
            handle.write(b"\0")
            handle.flush()
            os.fsync(handle.fileno())
    except Exception:
        handle.close()
        raise
    selected_platform = platform_name or os.name
    try:
        _lock_runtime_file(handle, selected_platform)
    except OSError as exc:
        handle.close()
        raise RuntimeLockError(
            "题库服务仍在运行；请完全关闭服务后再执行恢复。"
        ) from exc
    return RuntimeLock(handle, selected_platform)


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _snapshot_database(source_path: Path, target_path: Path) -> dict[str, Any]:
    if not source_path.is_file():
        raise FileNotFoundError(f"数据库文件不存在: {source_path}")
    target_path.parent.mkdir(parents=True, exist_ok=True)
    busy_since = None

    def progress(status, _remaining, _total):
        nonlocal busy_since
        # Do not sleep with a live SQLite read transaction.
        budget = getattr(_worker, "budget", None)
        if budget is not None and budget[0].is_set():
            raise BackupStopped()
        if status not in _SQLITE_BUSY_CODES:
            # Successful page copies reset the lock budget. Large, progressing
            # databases do not have a total-duration limit.
            busy_since = None
            return
        now = time.monotonic()
        if busy_since is None:
            busy_since = now
        if now - busy_since >= BACKUP_BUSY_TIMEOUT_SECONDS:
            raise BackupBusyError("数据库持续被其他写入操作占用，自动备份未完成；请稍后重试。")

    # SQLite's connection busy handler must not delay the backup progress
    # callback and consume an unbounded portion of its lock-wait budget.
    with closing(sqlite3.connect(source_path, timeout=0)) as source, closing(
        sqlite3.connect(target_path, timeout=0)
    ) as target:
        source.backup(target, pages=BACKUP_PAGES_PER_STEP, progress=progress,
                      sleep=BACKUP_BUSY_RETRY_SECONDS)
        # A source in WAL mode can copy that persistent journal setting to the
        # snapshot.  Convert the target back to a standalone database so no
        # unarchived -wal/-shm sidecar is required for recovery.
        journal_mode = str(target.execute("PRAGMA journal_mode=DELETE").fetchone()[0])
        if journal_mode.lower() != "delete":
            raise RuntimeError(
                f"数据库快照无法转换为独立日志模式: {journal_mode}"
            )
        integrity = target.execute("PRAGMA integrity_check").fetchone()
        if not integrity or integrity[0] != "ok":
            raise RuntimeError(f"数据库快照完整性检查失败: {integrity}")
        foreign_key_errors = target.execute("PRAGMA foreign_key_check").fetchall()
        if foreign_key_errors:
            raise RuntimeError(f"数据库快照包含外键异常: {foreign_key_errors[:5]}")
        schema_version = int(target.execute("PRAGMA user_version").fetchone()[0])
        table_names = {
            row[0]
            for row in target.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
        required_count_tables = _backup_count_tables(schema_version)
        missing_required_tables = required_count_tables - table_names
        if missing_required_tables:
            raise RuntimeError(
                "数据库结构不完整，缺少备份必需表: "
                + ", ".join(sorted(missing_required_tables))
            )
        counts = {}
        for table_name in sorted(required_count_tables):
            if table_name in table_names:
                counts[table_name] = int(
                    target.execute(f'SELECT COUNT(*) FROM "{table_name}"').fetchone()[0]
                )
        referenced_uploads = sorted(_database_upload_references(target))
    for suffix in ("-wal", "-shm"):
        sidecar = Path(f"{target_path}{suffix}")
        if suffix == "-wal" and sidecar.exists() and sidecar.stat().st_size:
            raise RuntimeError(f"数据库快照仍依赖未归档 WAL: {sidecar}")
        sidecar.unlink(missing_ok=True)
    return {
        "schema_version": schema_version,
        "row_counts": counts,
        "referenced_upload_count": len(referenced_uploads),
        "referenced_uploads": referenced_uploads,
        "structured_upload_references": True,
    }


def _upload_archive_name(reference: str, *, url_prefix: str) -> str:
    if not isinstance(reference, str) or not reference.strip():
        raise RuntimeError("插图引用为空")
    normalized = reference.strip()
    prefix = "/" + url_prefix.strip("/") + "/"
    if (
        not normalized.startswith(prefix)
        or "\\" in normalized
        or "\x00" in normalized
        or "?" in normalized
        or "#" in normalized
    ):
        raise RuntimeError(f"非法的上传插图引用: {reference}")
    relative = normalized[len(prefix) :]
    parts = PurePosixPath(relative).parts
    if (
        not parts
        or PurePosixPath(relative).as_posix() != relative
        or any(
            part in {"", ".", "..", "tmp"}
            or part.startswith(".")
            or not _SAFE_UPLOAD_COMPONENT.fullmatch(part)
            for part in parts
        )
        or PurePosixPath(relative).suffix.lower() not in SAFE_IMAGE_EXTENSIONS
    ):
        raise RuntimeError(f"非法的上传插图引用: {reference}")
    member_name = f"uploads/{relative}"
    _validate_member_name(member_name)
    return member_name


def _database_upload_references(
    connection: sqlite3.Connection, *, url_prefix: str = "/static/uploads",
    include_structured: bool = True,
) -> set[str]:
    """Return safe raster members referenced by structured or legacy fields."""

    columns = {
        row[1]
        for row in connection.execute('PRAGMA table_info("questions")').fetchall()
    }
    if not columns:
        return set()

    references: set[str] = set()
    requested_columns = ["image_paths", "content", "answer_markdown", "review"]
    if include_structured:
        requested_columns.extend(("content_tikz_assets", "answer_tikz_assets", "tikz_reference_image_path"))
    selected_columns = [name for name in requested_columns if name in columns]
    if not selected_columns:
        return references
    query_columns = ", ".join(f'"{name}"' for name in selected_columns)
    # A snapshot can contain hundreds of MiB of text. Keep only the current
    # question and the unique file names, never all answers in Python memory.
    for index, row in enumerate(connection.execute(
        f'SELECT id, {query_columns} FROM "questions"'
    )):
        if index % 128 == 0:
            backup_checkpoint()
        question_id = row[0]
        values_by_column = dict(zip(selected_columns, row[1:]))
        if "image_paths" in values_by_column:
            raw_value = values_by_column["image_paths"]
            try:
                image_paths = json.loads(raw_value or "[]")
            except (TypeError, json.JSONDecodeError) as exc:
                raise RuntimeError(
                    f"题目 {question_id} 的 image_paths JSON 已损坏"
                ) from exc
            if not isinstance(image_paths, list):
                raise RuntimeError(f"题目 {question_id} 的 image_paths 不是数组")
            for value in image_paths:
                try:
                    references.add(
                        _upload_archive_name(value, url_prefix=url_prefix)
                    )
                except RuntimeError as exc:
                    raise RuntimeError(
                        f"题目 {question_id} 包含无效插图引用"
                    ) from exc
        for reference in embedded_question_assets(values_by_column.get("review") or ""):
            references.add(_upload_archive_name(reference, url_prefix=url_prefix))
        if include_structured:
            try:
                for reference in structured_question_assets(
                    values_by_column.get("content_tikz_assets"),
                    values_by_column.get("answer_tikz_assets"),
                    legacy_reference=values_by_column.get("tikz_reference_image_path") or "",
                ):
                    references.add(_upload_archive_name(reference, url_prefix=url_prefix))
            except (ValueError, TypeError, RuntimeError) as exc:
                raise RuntimeError(f"题目 {question_id} 包含无效 Native 插图引用") from exc
        for field_name in ("content", "answer_markdown"):
            text = values_by_column.get(field_name)
            if not isinstance(text, str):
                continue
            search_prefix = "/" + url_prefix.strip("/") + "/"
            pattern = (
                _UPLOAD_URL_PATTERN
                if search_prefix == "/static/uploads/"
                else re.compile(re.escape(search_prefix) + r"[A-Za-z0-9][A-Za-z0-9_.\-/]*")
            )
            for match in pattern.finditer(text):
                references.add(
                    _upload_archive_name(match.group(0), url_prefix=url_prefix)
                )
    return references


def _copy_all_files(source_dir: Path, target_dir: Path) -> int:
    """Copy a raw tree for disaster evidence, including unreferenced files."""

    target_dir.mkdir(parents=True, exist_ok=True)
    if not source_dir.exists():
        return 0
    count = 0
    for source in sorted(source_dir.rglob("*")):
        if source.is_symlink():
            raise RuntimeError(f"上传目录含符号链接，已拒绝备份: {source}")
        if not source.is_file():
            continue
        relative = source.relative_to(source_dir)
        target = target_dir / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
        count += 1
    return count


def _backup_file_identity(info):
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def _write_backup_member(archive, name, source, source_stat):
    if not stat.S_ISREG(source_stat.st_mode):
        raise RuntimeError(f"备份引用的文件不是普通文件: {name}")
    identity = _backup_file_identity(source_stat)
    flags = (
        os.O_RDONLY | getattr(os, "O_BINARY", 0)
        | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    )
    info = zipfile.ZipInfo.from_file(source, name, strict_timestamps=False)
    info.compress_type = archive.compression
    if name.startswith("uploads/") and info.compress_type == zipfile.ZIP_DEFLATED:
        # JPEG / PNG already contain compressed image streams. Preserve the
        # stronger compression for SQLite, where it saves much more space.
        if hasattr(info, "compress_level"):
            info.compress_level = 1
        else:  # Python 3.10–3.12
            info._compresslevel = 1
    digest = hashlib.sha256()
    size = 0
    with os.fdopen(os.open(source, flags), "rb") as stream:
        if identity != _backup_file_identity(os.fstat(stream.fileno())):
            raise RuntimeError(f"文件在备份期间变化: {name}")
        with archive.open(info, "w") as target:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                backup_checkpoint()
                size += len(chunk)
                if size > source_stat.st_size:
                    raise RuntimeError(f"文件在备份期间变化: {name}")
                digest.update(chunk)
                target.write(chunk)
        if size != source_stat.st_size or identity != _backup_file_identity(os.fstat(stream.fileno())):
            raise RuntimeError(f"文件在备份期间变化: {name}")
    return {"size": size, "sha256": digest.hexdigest()}


def _backup_upload_path(root, member_name):
    relative = PurePosixPath(member_name).relative_to("uploads")
    source = root.joinpath(*relative.parts)
    current = root
    for part in relative.parts:
        current = current / part
        if current.is_symlink():
            raise RuntimeError(f"插图路径不能经过符号链接: {source}")
    try:
        source.resolve(strict=False).relative_to(root)
    except ValueError as exc:
        raise RuntimeError(f"插图路径越出上传目录: {source}") from exc
    return source


def _write_referenced_uploads(
    archive: zipfile.ZipFile, source_dir: Path, references: set[str], *, allow_missing_uploads: bool = False,
) -> tuple[dict[str, dict[str, Any]], list[str]]:
    """Archive only the safe production raster files named by the database."""

    from mathbank.tiered_storage import get_storage

    root = source_dir.resolve()
    storage = get_storage()
    files = {}
    missing = []
    with (storage.hydrate_batch() if storage else nullcontext()) as hydrate:
        for member_name in sorted(references):
            source = _backup_upload_path(root, member_name)
            # External failures are not historical missing images.
            if hydrate is not None:
                hydrate(source)
            try:
                files[member_name] = _write_backup_member(archive, member_name, source, source.lstat())
            except FileNotFoundError:
                # Distinguish a vanished source from output or symlink errors.
                _backup_upload_path(root, member_name)
                try:
                    source.lstat()
                except FileNotFoundError:
                    if allow_missing_uploads:
                        missing.append(member_name)
                        continue
                    raise RuntimeError(f"备份缺少数据库引用的上传图片: {member_name}") from None
                raise
    return files, missing


def _manifest_files(payload_dir: Path) -> dict[str, dict[str, Any]]:
    files: dict[str, dict[str, Any]] = {}
    for path in sorted(payload_dir.rglob("*")):
        if not path.is_file():
            continue
        archive_name = path.relative_to(payload_dir).as_posix()
        files[archive_name] = {
            "size": path.stat().st_size,
            "sha256": _sha256_file(path),
        }
    return files


@contextmanager
def _atomic_backup_zip(output_path, *, verify=None):
    temp_path = output_path.with_suffix(output_path.suffix + ".tmp")
    try:
        with zipfile.ZipFile(
            temp_path,
            "w",
            compression=zipfile.ZIP_DEFLATED,
            compresslevel=6,
        ) as archive:
            yield archive
        temp_path.chmod(0o600)
        fsync_writable_file(temp_path)
        backup_checkpoint()
        if verify is not None:
            verify(temp_path)
        backup_checkpoint()
        replace_file_atomic(temp_path, output_path)
        _fsync_directory(output_path.parent)
    finally:
        try:
            temp_path.unlink(missing_ok=True)
        except OSError:
            # Antivirus scanners can briefly retain an owned temporary file.
            # Deferred cleanup must not hide the original write failure.
            pass


def _write_zip_atomic(
    payload_dir: Path,
    index_name: str,
    index: dict[str, Any],
    output_path: Path,
) -> None:
    with _atomic_backup_zip(output_path) as archive:
        archive.writestr(index_name, json.dumps(index, ensure_ascii=False, indent=2).encode("utf-8"))
        for path in sorted(payload_dir.rglob("*")):
            if path.is_file():
                archive.write(path, path.relative_to(payload_dir).as_posix())


def _prune_backups(output_dir: Path, retention: int | None) -> None:
    if retention is None or retention <= 0:
        return
    backups = sorted(
        output_dir.glob("mathbank-backup-*.zip"),
        key=lambda path: path.stat().st_mtime,
        reverse=True,
    )
    for old_backup in backups[retention:]:
        old_backup.unlink(missing_ok=True)


def _backup_manifest(now, database_info, files, upload_count, metadata_included, missing_uploads=()):
    manifest = {
        "format": "mathbank-full-backup",
        "format_version": BACKUP_FORMAT_VERSION,
        "app_version": __version__,
        "created_at": now.isoformat().replace("+00:00", "Z"),
        "database": database_info,
        "upload_file_count": upload_count,
        "metadata_included": metadata_included,
        "content_sources_included": True,
        "secrets_included": False,
        "files": files,
    }
    if missing_uploads:
        manifest["database"] = {**database_info, "missing_uploads": list(missing_uploads)}
        manifest["format_version"] = MISSING_UPLOAD_BACKUP_FORMAT_VERSION
        manifest["assets_complete"] = False
    return manifest


def create_full_backup(
    *,
    output_dir: Path | None = None,
    database_path: Path | None = None,
    uploads_dir: Path | None = None,
    metadata_path: Path | None = None,
    retention: int | None = DEFAULT_RETENTION,
    allow_missing_uploads: bool = False,
) -> Path:
    """Create an atomic, verified archive without including API secrets."""

    if type(allow_missing_uploads) is not bool:
        raise TypeError("allow_missing_uploads 必须为布尔值")
    output_dir = (output_dir or FULL_BACKUP_DIR).resolve()
    database_path = (database_path or DATABASE_FILE).resolve()
    uploads_dir = (uploads_dir or UPLOADS_DIR).resolve()
    metadata_path = (metadata_path or (DATA_BACKUP_DIR / "custom_metadata.json")).resolve()
    if output_dir.is_relative_to(uploads_dir):
        raise RuntimeError("完整备份目录不能位于上传目录内部")
    if metadata_path.is_file() and metadata_path.name != "custom_metadata.json":
        raise RuntimeError("完整备份只允许归档 custom_metadata.json 元数据")
    check_directory_access(output_dir, label="完整备份目录（data_backup/snapshots）", require_subdirectory=True)
    output_dir.chmod(0o700)

    now = dt.datetime.now(dt.timezone.utc)
    timestamp = now.strftime("%Y%m%dT%H%M%S%fZ")
    output_path = output_dir / f"mathbank-backup-{timestamp}.zip"

    with (
        _atomic_backup_zip(output_path, verify=verify_full_backup) as archive,
        tempfile.TemporaryDirectory(
            prefix=".mathbank-backup-", dir=output_dir, ignore_cleanup_errors=True,
        ) as temp,
    ):
        payload_dir = Path(temp) / "payload"
        payload_dir.mkdir()
        database_info = _snapshot_database(
            database_path,
            payload_dir / "database" / DATABASE_FILE.name,
        )
        metadata_included = metadata_path.is_file()
        if metadata_included:
            metadata_target = payload_dir / "metadata" / metadata_path.name
            metadata_target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(metadata_path, metadata_target)

        # One scoped catalog snapshot accompanies the archive, not each row.
        source_files = content_source_export_files()
        if set(source_files) != _CONTENT_SOURCE_MEMBERS:
            raise RuntimeError("资料来源声明文件不完整")
        for name, data in source_files.items():
            if not isinstance(data, bytes) or len(data) > MAX_CONTENT_SOURCE_BYTES:
                raise RuntimeError("资料来源声明文件大小无效")
            (payload_dir / name).write_bytes(data)

        files, missing_uploads = _write_referenced_uploads(
            archive, uploads_dir, set(database_info["referenced_uploads"]),
            allow_missing_uploads=allow_missing_uploads,
        )
        upload_count = len(files)
        for path in sorted(payload_dir.rglob("*")):
            if path.is_file():
                name = path.relative_to(payload_dir).as_posix()
                files[name] = _write_backup_member(archive, name, path, path.stat())
        manifest = _backup_manifest(now, database_info, files, upload_count, metadata_included, missing_uploads)
        archive.writestr("manifest.json", _encode_manifest(manifest))

    _prune_backups(output_dir, retention)
    return output_path


def create_full_backup_if_due(
    *,
    minimum_interval_seconds: int = 24 * 60 * 60,
    output_dir: Path | None = None,
    retention: int = DEFAULT_RETENTION,
) -> Path | None:
    """Create at most one automatic full backup per interval."""

    output_dir = (output_dir or FULL_BACKUP_DIR).resolve()
    with _automatic_backup_lock:
        output_dir.mkdir(parents=True, exist_ok=True)
        existing = []
        for path in output_dir.glob("mathbank-backup-*.zip"):
            try:
                existing.append((path.stat().st_mtime, path))
            except OSError:
                continue
        existing.sort(key=lambda item: item[0], reverse=True)
        now_timestamp = dt.datetime.now().timestamp()
        for modified_at, candidate in existing:
            age = now_timestamp - modified_at
            if age >= minimum_interval_seconds:
                break
            try:
                verify_full_backup(candidate)
            except Exception:
                # Never delete a user's archive here, but an invalid file must
                # not suppress creation of the next verified automatic backup.
                continue
            return None
        return create_full_backup(output_dir=output_dir, retention=retention)


def _validate_member_name(name: str) -> str:
    if not isinstance(name, str) or not name or "\x00" in name or "\\" in name:
        raise RuntimeError(f"备份包含不安全路径: {name}")
    if len(name.encode("utf-8")) > MAX_MEMBER_NAME_BYTES:
        raise RuntimeError("备份成员路径过长")
    canonical = name[:-1] if name.endswith("/") else name
    path = PurePosixPath(canonical)
    parts = canonical.split("/")
    if (
        not canonical
        or path.is_absolute()
        or path.as_posix() != canonical
        or any(part in {"", ".", ".."} or ":" in part for part in parts)
    ):
        raise RuntimeError(f"备份包含不安全路径: {name}")
    return canonical


def _validated_archive_files(
    archive: zipfile.ZipFile,
) -> dict[str, zipfile.ZipInfo]:
    infos = archive.infolist()
    if len(infos) > MAX_BACKUP_MEMBERS:
        raise RuntimeError("备份文件数量超过安全上限")

    total_size = 0
    collision_keys: set[str] = set()
    file_infos: dict[str, zipfile.ZipInfo] = {}
    for info in infos:
        canonical = _validate_member_name(info.filename)
        collision_key = unicodedata.normalize("NFC", canonical).casefold()
        if collision_key in collision_keys:
            raise RuntimeError(f"备份中存在重复或跨平台冲突路径: {info.filename}")
        collision_keys.add(collision_key)

        unix_mode = (info.external_attr >> 16) & 0xFFFF
        file_type = stat.S_IFMT(unix_mode)
        if file_type not in {0, stat.S_IFREG, stat.S_IFDIR}:
            raise RuntimeError(f"备份包含不支持的特殊文件: {info.filename}")
        if info.flag_bits & 0x1:
            raise RuntimeError(f"备份包含加密成员，无法安全验证: {info.filename}")
        if info.file_size < 0:
            raise RuntimeError(f"备份成员大小无效: {info.filename}")
        total_size += info.file_size
        if total_size > MAX_BACKUP_UNCOMPRESSED_BYTES:
            raise RuntimeError("备份解压后体积超过安全上限")
        if info.is_dir():
            continue
        file_infos[canonical] = info

    file_names = set(file_infos)
    for name in file_names:
        parts = name.split("/")
        for index in range(1, len(parts)):
            if "/".join(parts[:index]) in file_names:
                raise RuntimeError(f"备份路径同时被声明为文件和目录: {name}")
    return file_infos


def _read_member_limited(
    archive: zipfile.ZipFile, info: zipfile.ZipInfo, limit: int
) -> bytes:
    if info.file_size > limit:
        raise RuntimeError(f"备份成员超过读取上限: {info.filename}")
    with archive.open(info, "r") as source:
        data = source.read(limit + 1)
        if len(data) > limit or source.read(1):
            raise RuntimeError(f"备份成员超过读取上限: {info.filename}")
    return data


def _hash_archive_member(
    archive: zipfile.ZipFile, info: zipfile.ZipInfo, *, copy_to=None,
) -> tuple[int, str]:
    digest = hashlib.sha256()
    size = 0
    with archive.open(info, "r") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            backup_checkpoint()
            size += len(chunk)
            if size > info.file_size:
                raise RuntimeError(f"备份成员实际大小异常: {info.filename}")
            digest.update(chunk)
            if copy_to is not None:
                copy_to.write(chunk)
    return size, digest.hexdigest()


def _manifest_limit(members) -> int:
    """Size large manifests by actual ZIP inventory, not untrusted JSON counts.

    Each asset name occurs in both files and referenced_uploads. Leave room
    for the existing pretty-printed v2/v3 files and keep the 8 MiB small-archive
    bound. Only validated regular members count towards the larger allowance.
    """
    budget = 64 * 1024 + sum(192 + 2 * len(name.encode("utf-8")) for name in members)
    return min(MAX_LARGE_MANIFEST_BYTES, max(MAX_MANIFEST_BYTES, budget))


def _encode_manifest(manifest) -> bytes:
    data = json.dumps(manifest, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if len(data) > MAX_MANIFEST_BYTES and len(data) > _manifest_limit(manifest["files"]):
        raise RuntimeError("完整备份清单过大，未发布不完整的备份")
    return data


def _validated_manifest(
    archive: zipfile.ZipFile,
) -> tuple[dict[str, Any], dict[str, zipfile.ZipInfo]]:
    file_infos = _validated_archive_files(archive)
    manifest_info = file_infos.get("manifest.json")
    if manifest_info is None:
        raise RuntimeError("备份缺少 manifest.json")
    try:
        limit = (MAX_MANIFEST_BYTES if manifest_info.file_size <= MAX_MANIFEST_BYTES
                 else _manifest_limit(file_infos))
        manifest = json.loads(
            _read_member_limited(archive, manifest_info, limit).decode(
                "utf-8"
            )
        )
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise RuntimeError("备份 manifest.json 无效") from exc
    if not isinstance(manifest, dict):
        raise RuntimeError("备份清单必须是 JSON 对象")
    if manifest.get("format") != "mathbank-full-backup":
        raise RuntimeError("不是 MathBank 完整备份")
    format_version = manifest.get("format_version")
    if (
        type(format_version) is not int
        or format_version not in SUPPORTED_BACKUP_FORMAT_VERSIONS
    ):
        raise RuntimeError("备份格式版本不受支持")
    if manifest.get("secrets_included") is not False:
        raise RuntimeError("备份清单未明确排除敏感密钥")

    files = manifest.get("files")
    if not isinstance(files, dict) or len(files) > MAX_BACKUP_MEMBERS - 1:
        raise RuntimeError("备份文件清单无效")
    expected_names = set(files) | {"manifest.json"}
    if set(file_infos) != expected_names:
        raise RuntimeError("备份内容与文件清单不一致")

    database_name = f"database/{DATABASE_FILE.name}"
    if database_name not in files:
        raise RuntimeError("备份缺少数据库快照")
    upload_names = []
    metadata_names = []
    for name, expected in files.items():
        _validate_member_name(name)
        if name.startswith("uploads/"):
            upload_names.append(name)
        elif name.startswith("metadata/"):
            metadata_names.append(name)
        elif name in _CONTENT_SOURCE_MEMBERS:
            pass
        elif name != database_name:
            raise RuntimeError(f"备份包含未知持久化资源: {name}")
        if not isinstance(expected, dict):
            raise RuntimeError(f"备份文件清单项无效: {name}")
        expected_size = expected.get("size")
        expected_hash = expected.get("sha256")
        if (
            type(expected_size) is not int
            or expected_size < 0
            or not isinstance(expected_hash, str)
            or len(expected_hash) != 64
            or any(char not in "0123456789abcdef" for char in expected_hash)
        ):
            raise RuntimeError(f"备份文件校验信息无效: {name}")
        if file_infos[name].file_size != expected_size:
            raise RuntimeError(f"备份文件大小不匹配: {name}")
        if name in _CONTENT_SOURCE_MEMBERS and expected_size > MAX_CONTENT_SOURCE_BYTES:
            raise RuntimeError("备份资料来源声明过大")

    source_members = _CONTENT_SOURCE_MEMBERS.intersection(files)
    if source_members and source_members != _CONTENT_SOURCE_MEMBERS:
        raise RuntimeError("备份资料来源声明文件不完整")
    if "content_sources_included" in manifest and (
        type(manifest["content_sources_included"]) is not bool
        or manifest["content_sources_included"] != bool(source_members)
    ):
        raise RuntimeError("备份资料来源声明与文件不一致")

    database_manifest = manifest.get("database")
    strict_upload_manifest = (
        format_version >= 2
        and isinstance(database_manifest, dict)
        and "referenced_uploads" in database_manifest
    )
    for name in upload_names:
        # Early v2 archives were emitted before referenced_uploads became the
        # strict-v2 discriminator and can contain the old directory sentinel.
        if name == "uploads/.gitkeep" and not strict_upload_manifest:
            continue
        relative = name.removeprefix("uploads/")
        parts = PurePosixPath(relative).parts
        if (
            not parts
            or any(
                part == "tmp"
                or part.startswith(".")
                or not _SAFE_UPLOAD_COMPONENT.fullmatch(part)
                for part in parts
            )
            or PurePosixPath(relative).suffix.lower() not in SAFE_IMAGE_EXTENSIONS
        ):
            raise RuntimeError(f"备份包含非法上传资源: {name}")

    upload_count = manifest.get("upload_file_count")
    if type(upload_count) is not int or upload_count != len(upload_names):
        raise RuntimeError("备份上传文件计数不一致")
    metadata_included = manifest.get("metadata_included")
    if type(metadata_included) is not bool or metadata_included != bool(metadata_names):
        raise RuntimeError("备份元数据声明与文件不一致")
    if metadata_names and metadata_names != ["metadata/custom_metadata.json"]:
        raise RuntimeError("备份包含非法元数据文件")
    _validated_missing_uploads(manifest)
    return manifest, file_infos


def _validated_missing_uploads(manifest: dict[str, Any]) -> set[str]:
    """Validate v3's explicit missing-asset declaration without weakening v1/v2."""
    database = manifest.get("database")
    if not isinstance(database, dict):
        raise RuntimeError("备份数据库清单无效")
    missing = database.get("missing_uploads")
    if manifest["format_version"] < MISSING_UPLOAD_BACKUP_FORMAT_VERSION:
        if "missing_uploads" in database or "assets_complete" in manifest:
            raise RuntimeError("旧版备份不支持缺失图片声明")
        return set()
    if (manifest.get("assets_complete") is not False
            or database.get("structured_upload_references") is not True
            or not isinstance(database.get("referenced_uploads"), list)
            or not isinstance(missing, list) or not 0 < len(missing) < MAX_BACKUP_MEMBERS
            or any(not isinstance(name, str) for name in missing)
            or missing != sorted(set(missing))):
        raise RuntimeError("备份缺失图片声明无效")
    for name in missing:
        if (not name.startswith("uploads/")
                or _upload_archive_name("/static/" + name, url_prefix="/static/uploads") != name):
            raise RuntimeError("备份缺失图片路径无效")
    if any(name in manifest["files"] for name in missing):
        raise RuntimeError("备份图片不能同时声明为已归档和缺失")
    return set(missing)


def _asset_warnings_from_manifest(manifest: dict[str, Any]) -> list[dict[str, Any]]:
    missing = _validated_missing_uploads(manifest)
    if not missing:
        return []
    count = len(missing)
    return [{
        "code": "missing_existing_images", "missing_count": count,
        "message": f"原有题库有 {count} 张图片缺失，备份已记录缺失清单；题目原文与图片引用均已保留。",
    }]


def backup_asset_warnings(archive_path: Path) -> list[dict[str, Any]]:
    """Read asset warnings from an already verified local backup.

    This checks the manifest structure and archive inventory, not every hash or
    the embedded database again. Untrusted archives must first be passed to
    verify_full_backup; this helper is for summaries after successful creation.
    """
    from .incremental_backup import is_incremental_snapshot, read_incremental_snapshot

    if is_incremental_snapshot(archive_path):
        manifest, _ = read_incremental_snapshot(archive_path)
    else:
        with zipfile.ZipFile(archive_path, "r") as archive:
            manifest, _ = _validated_manifest(archive)
    return _asset_warnings_from_manifest(manifest)


@contextmanager
def restore_archive_input(path):
    """Resolve a ZIP or stage the complete archive for an incremental recovery point."""
    from .incremental_backup import is_incremental_snapshot, reconstructed_snapshot

    if is_incremental_snapshot(path):
        with reconstructed_snapshot(path) as archive:
            yield archive
    else:
        yield Path(path)


def verify_full_backup(archive_path: Path) -> dict[str, Any]:
    """Verify paths, hashes, sizes and SQLite integrity without restoring."""

    from .incremental_backup import is_incremental_snapshot

    if is_incremental_snapshot(archive_path):
        with restore_archive_input(archive_path) as archive:
            return verify_full_backup(archive)
    archive_path = Path(archive_path).resolve()
    with zipfile.ZipFile(archive_path, "r") as archive:
        manifest, file_infos = _validated_manifest(archive)
        files = manifest["files"]
        database_name = f"database/{DATABASE_FILE.name}"

        def check_member(name, *, copy_to=None):
            expected = files[name]
            actual_size, actual_hash = _hash_archive_member(archive, file_infos[name], copy_to=copy_to)
            if actual_size != expected["size"]:
                raise RuntimeError(f"备份文件大小不匹配: {name}")
            if not hmac.compare_digest(actual_hash, expected["sha256"]):
                raise RuntimeError(f"备份文件校验失败: {name}")

        for name in files:
            if name != database_name:
                check_member(name)

        if CONTENT_SOURCES_JSON_NAME in files:
            try:
                catalog = json.loads(_read_member_limited(
                    archive, file_infos[CONTENT_SOURCES_JSON_NAME], MAX_CONTENT_SOURCE_BYTES
                ).decode("utf-8"))
                validate_content_sources(catalog)
                notice = _read_member_limited(
                    archive, file_infos[CONTENT_SOURCES_NOTICE_NAME], MAX_CONTENT_SOURCE_BYTES
                ).decode("utf-8")
                if not notice.strip():
                    raise ValueError("来源说明为空")
            except (UnicodeError, ValueError, RecursionError) as exc:
                raise RuntimeError("备份资料来源声明格式无效") from exc

        with tempfile.TemporaryDirectory(prefix="mathbank-verify-", ignore_cleanup_errors=True) as temp:
            database_copy = Path(temp) / DATABASE_FILE.name
            # Decompress the database just once. Never open the temporary copy
            # with SQLite until the complete byte count and SHA have matched.
            with database_copy.open("xb") as output:
                check_member(database_name, copy_to=output)
            with closing(sqlite3.connect(database_copy)) as connection:
                integrity = connection.execute("PRAGMA integrity_check").fetchone()
                if not integrity or integrity[0] != "ok":
                    raise RuntimeError(f"备份数据库损坏: {integrity}")
                violations = connection.execute("PRAGMA foreign_key_check").fetchall()
                if violations:
                    raise RuntimeError(f"备份数据库关系异常: {violations[:5]}")
                schema_version = int(
                    connection.execute("PRAGMA user_version").fetchone()[0]
                )
                database_manifest = manifest.get("database")
                if not isinstance(database_manifest, dict):
                    raise RuntimeError("备份数据库清单无效")
                if database_manifest.get("schema_version") != schema_version:
                    raise RuntimeError("备份数据库版本与清单不一致")
                table_names = {
                    row[0]
                    for row in connection.execute(
                        "SELECT name FROM sqlite_master WHERE type='table'"
                    ).fetchall()
                }
                row_counts = database_manifest.get("row_counts")
                required_tables = _backup_count_tables(schema_version)
                if not isinstance(row_counts, dict) or set(row_counts) != required_tables:
                    raise RuntimeError("备份数据库行数清单无效")
                if not required_tables.issubset(table_names):
                    raise RuntimeError("备份数据库缺少必要数据表")
                for table_name, expected_count in row_counts.items():
                    if type(expected_count) is not int or expected_count < 0:
                        raise RuntimeError("备份数据库行数清单无效")
                    actual_count = int(
                        connection.execute(
                            f'SELECT COUNT(*) FROM "{table_name}"'
                        ).fetchone()[0]
                    )
                    if actual_count != expected_count:
                        raise RuntimeError(f"备份数据库行数不匹配: {table_name}")
                from mathbank.db_migrations import (
                    LATEST_SCHEMA_VERSION,
                    V6_QUESTION_FINGERPRINT_COLUMNS,
                    V6_QUESTION_FINGERPRINT_INDEXES,
                    V7_QUESTION_FINGERPRINT_COLUMNS,
                    V7_QUESTION_FINGERPRINT_INDEXES,
                    _validate_library_import_receipts,
                    _validate_question_fingerprint_schema,
                )

                if 6 <= schema_version <= LATEST_SCHEMA_VERSION:
                    from sqlalchemy import create_engine

                    validation_engine = create_engine(
                        f"sqlite:///{database_copy.resolve().as_posix()}"
                    )
                    try:
                        with validation_engine.connect() as validation_connection:
                            _validate_question_fingerprint_schema(
                                validation_connection,
                                expected_columns=(
                                    V6_QUESTION_FINGERPRINT_COLUMNS
                                    if schema_version == 6
                                    else (
                                        V7_QUESTION_FINGERPRINT_COLUMNS
                                        if schema_version == 7
                                        else None
                                    )
                                ),
                                expected_indexes=(
                                    V6_QUESTION_FINGERPRINT_INDEXES
                                    if schema_version == 6
                                    else (
                                        V7_QUESTION_FINGERPRINT_INDEXES
                                        if schema_version == 7
                                        else None
                                    )
                                ),
                            )
                            if schema_version >= 16:
                                _validate_library_import_receipts(validation_connection)
                            if schema_version >= 11:
                                from mathbank.db_migrations import _validate_sub_knowledge_schema
                                _validate_sub_knowledge_schema(validation_connection)
                            if schema_version >= 12:
                                from mathbank.db_migrations import _validate_knowledge_point_schema
                                _validate_knowledge_point_schema(validation_connection)
                            if schema_version >= 13:
                                from mathbank.db_migrations import _validate_question_reference_schema
                                _validate_question_reference_schema(validation_connection)
                    finally:
                        validation_engine.dispose()
                if "structured_upload_references" in database_manifest and database_manifest["structured_upload_references"] is not True:
                    raise RuntimeError("备份 Native 插图引用声明无效")
                # Older v1/v2 writers did not capture Native-only references.
                # Verify their documented legacy scope without inventing bytes
                # that were never archived; new writers explicitly bind all.
                referenced_uploads = _database_upload_references(
                    connection, include_structured=database_manifest.get("structured_upload_references") is True
                )
                missing_uploads = referenced_uploads - set(file_infos)
                declared_missing = _validated_missing_uploads(manifest)
                if missing_uploads != declared_missing:
                    preview = ", ".join(sorted(missing_uploads - declared_missing)[:5])
                    raise RuntimeError(f"备份缺少数据库引用的上传图片: {preview}")
                expected_reference_count = database_manifest.get(
                    "referenced_upload_count", len(referenced_uploads)
                )
                if (
                    type(expected_reference_count) is not int
                    or expected_reference_count < 0
                ):
                    raise RuntimeError("备份插图引用计数无效")
                if expected_reference_count != len(referenced_uploads):
                    raise RuntimeError("备份插图引用计数与数据库不一致")
                declared_references = database_manifest.get("referenced_uploads")
                strict_upload_manifest = (
                    manifest["format_version"] >= 2
                    and "referenced_uploads" in database_manifest
                )
                if strict_upload_manifest:
                    if (
                        not isinstance(declared_references, list)
                        or declared_references != sorted(referenced_uploads)
                    ):
                        raise RuntimeError("备份插图引用清单与数据库不一致")
                    archived_uploads = {
                        name for name in file_infos if name.startswith("uploads/")
                    }
                    if archived_uploads != referenced_uploads - declared_missing:
                        raise RuntimeError("备份包含未被数据库引用的上传资源")
                manifest["_verified_referenced_uploads"] = sorted(referenced_uploads)
    return manifest


def _safe_extract(
    archive: zipfile.ZipFile,
    destination: Path,
    expected_files: dict[str, dict[str, Any]],
    selected_names: set[str] | None = None,
) -> None:
    file_infos = _validated_archive_files(archive)
    if set(file_infos) != set(expected_files) | {"manifest.json"}:
        raise RuntimeError("恢复期间备份内容发生变化")
    destination.mkdir(parents=True, exist_ok=False)
    destination_root = destination.resolve()
    selected_names = selected_names or set(expected_files)
    if not selected_names.issubset(expected_files):
        raise RuntimeError("恢复文件选择超出已验证清单")
    for name in sorted(selected_names):
        expected = expected_files[name]
        info = file_infos[name]
        target = destination.joinpath(*PurePosixPath(name).parts)
        try:
            target.resolve(strict=False).relative_to(destination_root)
        except ValueError as exc:
            raise RuntimeError(f"备份解压路径越界: {name}") from exc
        target.parent.mkdir(parents=True, exist_ok=True)
        digest = hashlib.sha256()
        written = 0
        try:
            with archive.open(info, "r") as source, target.open("xb") as output:
                for chunk in iter(lambda: source.read(1024 * 1024), b""):
                    written += len(chunk)
                    if written > expected["size"]:
                        raise RuntimeError(f"恢复文件大小异常: {name}")
                    digest.update(chunk)
                    output.write(chunk)
                output.flush()
                os.fsync(output.fileno())
        except Exception:
            target.unlink(missing_ok=True)
            raise
        if written != expected["size"] or not hmac.compare_digest(
            digest.hexdigest(), expected["sha256"]
        ):
            target.unlink(missing_ok=True)
            raise RuntimeError(f"恢复文件校验失败: {name}")


def _absolute_path(path: Path) -> Path:
    """Return an absolute path without hiding a symlink at the final component."""

    return Path(os.path.abspath(os.fspath(path)))


def _remove_restore_path(path: Path) -> None:
    if path.is_symlink() or path.is_file():
        path.unlink(missing_ok=True)
    elif path.is_dir():
        shutil.rmtree(path)


def _validate_restore_target(path: Path, *, directory: bool) -> None:
    if path.is_symlink():
        raise RuntimeError(f"恢复目标不能是符号链接: {path}")
    if not path.exists():
        return
    if directory and not path.is_dir():
        raise RuntimeError(f"恢复目录目标类型异常: {path}")
    if not directory and not path.is_file():
        raise RuntimeError(f"恢复文件目标类型异常: {path}")


def _fsync_directory(path: Path) -> None:
    try:
        descriptor = os.open(path, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(descriptor)
    except OSError:
        pass
    finally:
        os.close(descriptor)


def _check_database_can_be_replaced(database_path: Path) -> None:
    """Fail quickly when another process currently owns a write transaction."""

    try:
        with closing(sqlite3.connect(database_path, timeout=0)) as connection:
            connection.execute("PRAGMA busy_timeout=0")
            connection.execute("BEGIN EXCLUSIVE")
            connection.execute("ROLLBACK")
    except sqlite3.OperationalError as exc:
        error_code = getattr(exc, "sqlite_errorcode", None)
        if error_code in _SQLITE_BUSY_CODES or "locked" in str(
            exc
        ).lower():
            raise RuntimeError(
                "数据库当前正被占用；请完全关闭题库服务后再执行恢复。"
            ) from exc
        # A malformed database is precisely when disaster recovery is needed.
    except sqlite3.DatabaseError:
        pass


def _create_raw_recovery_archive(
    *,
    output_dir: Path,
    database_path: Path,
    uploads_dir: Path,
    metadata_path: Path,
) -> Path:
    """Capture raw resources before any SQLite API can mutate WAL sidecars."""

    from mathbank.tiered_storage import get_storage
    storage = get_storage()
    if storage:
        storage.hydrate_all(uploads_dir)

    output_dir.mkdir(parents=True, exist_ok=True)
    output_dir.chmod(0o700)
    timestamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    output_path = output_dir / f"mathbank-raw-pre-restore-{timestamp}.zip"
    with tempfile.TemporaryDirectory(prefix=".mathbank-raw-", dir=output_dir,
                                     ignore_cleanup_errors=True) as temp:
        payload = Path(temp) / "payload"
        payload.mkdir()
        if database_path.exists():
            target = payload / "database" / database_path.name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(database_path, target)
        for suffix in ("-wal", "-shm"):
            sidecar = Path(f"{database_path}{suffix}")
            _validate_restore_target(sidecar, directory=False)
            if sidecar.exists():
                target = payload / "database" / f"{database_path.name}{suffix}"
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(sidecar, target)
        _copy_all_files(uploads_dir, payload / "uploads")
        if metadata_path.is_file():
            target = payload / "metadata" / metadata_path.name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(metadata_path, target)
        recovery_manifest = {
            "format": "mathbank-raw-pre-restore",
            "created_at": dt.datetime.now(dt.timezone.utc)
            .isoformat()
            .replace("+00:00", "Z"),
            "capture_stage": "before-current-database-sqlite-probe",
            "files": _manifest_files(payload),
        }
        _write_zip_atomic(payload, "recovery.json", recovery_manifest, output_path)
    return output_path


def _restore_full_backup_unlocked(
    archive_path: Path,
    *,
    database_path: Path | None = None,
    uploads_dir: Path | None = None,
    metadata_path: Path | None = None,
    safety_backup_dir: Path | None = None,
    content_sources_dir: Path | None = None,
) -> Path:
    """Restore a verified backup; callers must ensure the app is stopped."""

    archive_path = Path(archive_path).resolve()
    database_path = _absolute_path(database_path or DATABASE_FILE)
    uploads_dir = _absolute_path(uploads_dir or UPLOADS_DIR)
    metadata_path = _absolute_path(
        metadata_path or (DATA_BACKUP_DIR / "custom_metadata.json")
    )
    safety_backup_dir = _absolute_path(safety_backup_dir or PRE_RESTORE_BACKUP_DIR)
    content_sources_dir = _absolute_path(
        content_sources_dir or (database_path.parent / "restored_content_sources")
    )

    _validate_restore_target(database_path, directory=False)
    _validate_restore_target(uploads_dir, directory=True)
    _validate_restore_target(metadata_path, directory=False)
    _validate_restore_target(content_sources_dir, directory=True)
    # This is recovered historical documentation, never a program resource.
    if content_sources_dir.resolve().is_relative_to(CONTENT_SOURCES_PATH.parent.resolve()):
        raise RuntimeError("恢复资料来源声明不能写入当前程序资源目录")
    if any(parent.is_symlink() for parent in content_sources_dir.parents):
        raise RuntimeError("恢复资料来源声明目录不能经过符号链接")
    if database_path.is_relative_to(uploads_dir) or metadata_path.is_relative_to(
        uploads_dir
    ):
        raise RuntimeError("数据库或元数据文件不能位于待替换的上传目录内")
    if safety_backup_dir.is_relative_to(uploads_dir):
        raise RuntimeError("恢复前安全备份目录不能位于待替换的上传目录内")
    if content_sources_dir.is_relative_to(uploads_dir):
        raise RuntimeError("恢复资料来源声明目录不能位于待替换的上传目录内")
    if archive_path.is_relative_to(uploads_dir):
        raise RuntimeError("待恢复压缩包不能位于即将被替换的上传目录内")

    database_path.parent.mkdir(parents=True, exist_ok=True)
    uploads_dir.parent.mkdir(parents=True, exist_ok=True)
    metadata_path.parent.mkdir(parents=True, exist_ok=True)

    # SQLite may delete or rewrite -wal/-shm merely by opening a damaged main
    # database.  Capture byte-for-byte recovery evidence before the lock probe
    # or the verified online snapshot opens the current database in any way.
    raw_candidate = _create_raw_recovery_archive(
        output_dir=safety_backup_dir,
        database_path=database_path,
        uploads_dir=uploads_dir,
        metadata_path=metadata_path,
    )
    try:
        manifest = verify_full_backup(archive_path)
        from mathbank.db_migrations import LATEST_SCHEMA_VERSION

        restore_schema_version = int(
            manifest.get("database", {}).get("schema_version", 0)
        )
        if restore_schema_version > LATEST_SCHEMA_VERSION:
            raise RuntimeError(
                f"恢复包数据库版本 {restore_schema_version} 高于当前程序支持的 "
                f"{LATEST_SCHEMA_VERSION}，请先升级 MathBank 再恢复。"
            )
    except Exception:
        try:
            raw_candidate.unlink()
            _fsync_directory(raw_candidate.parent)
        except OSError as cleanup_error:
            print(
                "[Restore Warning] 恢复包验证失败，且候选原始恢复包清理失败 "
                f"(type={type(cleanup_error).__name__}): {raw_candidate}"
            )
        raise
    for warning in _asset_warnings_from_manifest(manifest):
        print(f"[Restore Warning] 恢复包原有 {warning['missing_count']} 张图片缺失；"
              "将保留题目原文及图片引用，缺失图片仍需补回。")
    try:
        if database_path.exists():
            _check_database_can_be_replaced(database_path)
    except Exception as probe_error:
        print(
            "[Restore Warning] 当前数据库探测失败，恢复已停止；"
            f"候选原始恢复包已保留: {raw_candidate} "
            f"(type={type(probe_error).__name__})"
        )
        raise

    try:
        safety_backup = create_full_backup(
            output_dir=safety_backup_dir,
            database_path=database_path,
            uploads_dir=uploads_dir,
            metadata_path=metadata_path,
            retention=None,
        )
    except Exception as safety_error:
        safety_backup = raw_candidate
        print(
            "[Restore Warning] 当前数据库无法生成已验证安全备份；"
            f"已改为保留原始灾难恢复包: {safety_backup} "
            f"(type={type(safety_error).__name__})"
        )
    else:
        try:
            raw_candidate.unlink()
            _fsync_directory(raw_candidate.parent)
        except OSError as cleanup_error:
            print(
                "[Restore Warning] 已创建标准安全备份，但候选原始恢复包清理失败 "
                f"(type={type(cleanup_error).__name__}): {raw_candidate}"
            )
    with tempfile.TemporaryDirectory(prefix=".mathbank-restore-", dir=database_path.parent,
                                     ignore_cleanup_errors=True) as temp:
        extracted = Path(temp) / "extracted"
        restore_names = set(manifest["files"])
        database_manifest = manifest["database"]
        strict_upload_manifest = (
            manifest["format_version"] >= 2
            and "referenced_uploads" in database_manifest
        )
        if not strict_upload_manifest:
            restore_names = {
                name for name in restore_names if not name.startswith("uploads/")
            }
            restore_names.update(manifest["_verified_referenced_uploads"])
        with zipfile.ZipFile(archive_path, "r") as archive:
            _safe_extract(
                archive,
                extracted,
                manifest["files"],
                restore_names,
            )

        staged_database = extracted / "database" / DATABASE_FILE.name
        staged_uploads = extracted / "uploads"
        metadata_names = [
            name for name in manifest["files"] if name.startswith("metadata/")
        ]
        staged_metadata = extracted / metadata_names[0] if metadata_names else None
        token = uuid.uuid4().hex
        database_temp = database_path.with_name(
            f".{database_path.name}.restore-new-{token}"
        )
        uploads_temp = uploads_dir.with_name(
            f".{uploads_dir.name}.restore-new-{token}"
        )
        metadata_temp = metadata_path.with_name(
            f".{metadata_path.name}.restore-new-{token}"
        )
        sources_target = sources_temp = None
        shutil.copy2(staged_database, database_temp)
        database_temp.chmod(0o600)
        uploads_temp.mkdir(mode=0o700)
        if staged_uploads.is_dir():
            shutil.copytree(staged_uploads, uploads_temp, dirs_exist_ok=True)
        if manifest.get("metadata_included"):
            if staged_metadata is None or not staged_metadata.is_file():
                raise RuntimeError("备份声明包含元数据，但暂存文件不存在")
            shutil.copy2(staged_metadata, metadata_temp)
            metadata_temp.chmod(0o600)

        old_database = database_path.with_name(
            f".{database_path.name}.restore-old-{token}"
        )
        old_uploads = uploads_dir.with_name(f".{uploads_dir.name}.restore-old-{token}")
        old_metadata = metadata_path.with_name(
            f".{metadata_path.name}.restore-old-{token}"
        )
        wal_path = Path(f"{database_path}-wal")
        shm_path = Path(f"{database_path}-shm")
        old_wal = Path(f"{old_database}-wal")
        old_shm = Path(f"{old_database}-shm")
        for sidecar in (wal_path, shm_path):
            _validate_restore_target(sidecar, directory=False)

        originals = [
            (database_path, old_database),
            (wal_path, old_wal),
            (shm_path, old_shm),
            (uploads_dir, old_uploads),
            (metadata_path, old_metadata),
        ]
        moved_originals: list[tuple[Path, Path]] = []
        installed: list[Path] = []
        committed = False
        try:
            if CONTENT_SOURCES_JSON_NAME in manifest["files"]:
                content_sources_dir.mkdir(parents=True, exist_ok=True)
                sources_target = content_sources_dir / safety_backup.stem
                if sources_target.exists() or sources_target.is_symlink():
                    raise RuntimeError("恢复资料来源声明目标已存在")
                sources_temp = content_sources_dir / f".restore-new-{token}"
                sources_temp.mkdir(mode=0o700)
                for name in sorted(_CONTENT_SOURCE_MEMBERS):
                    shutil.copy2(extracted / name, sources_temp / name)
                    (sources_temp / name).chmod(0o600)
                    fsync_writable_file(sources_temp / name)
                _fsync_directory(sources_temp)
            for current, old in originals:
                if current.exists():
                    os.replace(current, old)
                    moved_originals.append((current, old))
            os.replace(database_temp, database_path)
            installed.append(database_path)
            os.replace(uploads_temp, uploads_dir)
            installed.append(uploads_dir)
            if manifest.get("metadata_included"):
                os.replace(metadata_temp, metadata_path)
                installed.append(metadata_path)
            if sources_temp is not None:
                os.replace(sources_temp, sources_target)
                installed.append(sources_target)
            for parent in {
                database_path.parent,
                uploads_dir.parent,
                metadata_path.parent,
                content_sources_dir,
            }:
                _fsync_directory(parent)
            committed = True
        except Exception as restore_error:
            rollback_errors = []
            for target in reversed(installed):
                try:
                    _remove_restore_path(target)
                except OSError as exc:
                    rollback_errors.append(f"移除新目标 {target}: {exc}")
            for current, old in reversed(moved_originals):
                if old.exists():
                    try:
                        os.replace(old, current)
                    except OSError as exc:
                        rollback_errors.append(f"恢复旧目标 {current}: {exc}")
            if rollback_errors:
                details = "; ".join(rollback_errors)
                raise RuntimeError(
                    f"恢复失败且自动回滚未完整完成；旧数据副本已保留。{details}"
                ) from restore_error
            raise
        finally:
            if committed:
                for _current, old in moved_originals:
                    try:
                        _remove_restore_path(old)
                    except OSError:
                        # A leftover hidden old path is safer than deleting live data.
                        pass
            for staged in (database_temp, uploads_temp, metadata_temp, sources_temp):
                if staged is None:
                    continue
                try:
                    _remove_restore_path(staged)
                except OSError:
                    pass

    return safety_backup


def restore_full_backup(
    archive_path: Path,
    *,
    database_path: Path | None = None,
    uploads_dir: Path | None = None,
    metadata_path: Path | None = None,
    safety_backup_dir: Path | None = None,
    runtime_lock_path: Path | None = None,
    content_sources_dir: Path | None = None,
) -> Path:
    """Restore with the shared process lock and preserve historical notices.

    An archive's source statements are saved byte-for-byte under
    ``content_sources_dir / safety_backup.stem``; the default documentation
    directory is next to the target database. The current program catalog is
    never replaced. The return value remains the pre-restore backup Path.
    """

    with acquire_runtime_lock(runtime_lock_path), restore_archive_input(archive_path) as archive:
        return _restore_full_backup_unlocked(
            archive,
            database_path=database_path,
            uploads_dir=uploads_dir,
            metadata_path=metadata_path,
            safety_backup_dir=safety_backup_dir,
            content_sources_dir=content_sources_dir,
        )
