"""Point-in-time MathBank backups with deduplicated file blocks."""

from __future__ import annotations

from contextlib import ExitStack, contextmanager, nullcontext
from datetime import datetime, timezone
import gzip
import hashlib
from io import BytesIO
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile
import threading
import time
from uuid import uuid4
from zipfile import ZipFile
from zlib import error as CompressionError

from .asset_security import write_private_text_atomic
from .backup import (
    MAX_BACKUP_MEMBERS,
    MAX_BACKUP_UNCOMPRESSED_BYTES,
    MAX_LARGE_MANIFEST_BYTES,
    SUPPORTED_BACKUP_FORMAT_VERSIONS,
    _asset_warnings_from_manifest,
    _atomic_backup_zip,
    _backup_file_identity,
    _backup_manifest,
    _backup_upload_path,
    _encode_manifest,
    _fsync_directory,
    _snapshot_database,
    _validate_member_name,
    _validated_missing_uploads,
    backup_checkpoint,
    verify_full_backup,
)
from .content_sources import content_source_export_files
from .incremental_format import (
    BLOCK_BYTES, DATABASE_MEMBER, DIGEST, BlockMap, capture_pages, checked_object,
    compact_record, database_chunks, expand_record,
)
from .paths import DATA_BACKUP_DIR, DATABASE_FILE, INCREMENTAL_BACKUP_DIR, UPLOADS_DIR
from .storage_access import check_directory_access
from .tiered_storage import _safe_path, get_storage

METADATA_MEMBER = "metadata/custom_metadata.json"
SNAPSHOT_FORMAT = "mathbank-incremental-backup"
SNAPSHOT_NAME = re.compile(r"snapshot-[0-9]{8}T[0-9]{12}Z-[0-9a-f]{8}\.json(?:\.gz)?\Z")
MAX_SNAPSHOT_BYTES = MAX_LARGE_MANIFEST_BYTES + 80 * (
    MAX_BACKUP_MEMBERS + MAX_BACKUP_UNCOMPRESSED_BYTES // BLOCK_BYTES
)
READ_FLAGS = (os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
              | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0))
_DITTO = "/usr/bin/ditto"
_COMPRESS_BATCH = 48  # At most 12 MiB of new database data per batch.


@contextmanager
def _read_regular(path):
    before = path.lstat()
    if not stat.S_ISREG(before.st_mode):
        raise RuntimeError(f"备份资源不是普通文件：{path.name}")
    identity = _backup_file_identity(before)
    with os.fdopen(os.open(path, READ_FLAGS), "rb") as reader:
        if _backup_file_identity(os.fstat(reader.fileno())) != identity:
            raise RuntimeError(f"备份资源身份已变化：{path.name}")
        yield reader
        if (_backup_file_identity(os.fstat(reader.fileno())) != identity
                or _backup_file_identity(path.lstat()) != identity):
            raise RuntimeError(f"备份资源在读取期间变化：{path.name}")


def _store_root(store, *, create=False):
    store = Path(store).absolute()
    if store.resolve() != store:
        raise ValueError("增量备份目录不能经过符号链接")
    if create:
        check_directory_access(store, label="题库增量备份目录", require_subdirectory=True)
        store.mkdir(mode=0o700, exist_ok=True)
        for name in ("objects", "snapshots"):
            _safe_path(store, name).mkdir(mode=0o700, exist_ok=True)
    return store


def snapshot_time(name):
    """UTC publication time from a managed recovery point, independent of file mtime."""
    if not isinstance(name, str) or not SNAPSHOT_NAME.fullmatch(name):
        raise ValueError("增量快照名称无效")
    return datetime.strptime(name.split("-")[1], "%Y%m%dT%H%M%S%fZ").replace(
        tzinfo=timezone.utc
    ).timestamp()


@contextmanager
def repository_access(store, *, pruning=False, reading=False):
    """Guard publication and reconstruction against retiring their shared blocks.

    Planning a cleanup takes no exclusive lock. Commit is nonblocking, so a
    running import or restore takes priority. External macOS volumes pass a
    pinned directory descriptor instead of a path.
    """
    if os.name == "posix":
        import fcntl
        flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
        fd = os.open(".", flags, dir_fd=store) if isinstance(store, int) else os.open(store, flags)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB if pruning else fcntl.LOCK_SH)
            yield
        finally:
            os.close(fd)
        return

    # Windows has no flock on directory handles. Use a private byte-range lock.
    import msvcrt
    path = _safe_path(store, ".retention.lock")
    try:
        fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_BINARY, 0o600)
    except PermissionError:
        if not reading:
            raise
        # Read-only copies of a repository must still be restorable.
        yield
        return
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError("增量仓库锁无效")
        msvcrt.locking(fd, msvcrt.LK_NBLCK if pruning else msvcrt.LK_LOCK, 1)
        try:
            yield
        finally:
            msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
    finally:
        os.close(fd)


def _object_path(store, digest):
    if not isinstance(digest, str) or not DIGEST.fullmatch(digest):
        raise ValueError("增量块的 SHA-256 无效")
    return _safe_path(store, f"objects/{digest[:2]}/{digest}")


def _publish_bytes(destination, data, *, verify=False):
    fd, name = tempfile.mkstemp(prefix=".incremental-", dir=destination.parent)
    temp = Path(name)
    try:
        with os.fdopen(fd, "wb") as writer:
            writer.write(data)
            writer.flush()
            os.fsync(writer.fileno())
        if verify:
            with _read_regular(temp) as source:
                if source.read(len(data) + 1) != data:
                    raise RuntimeError("增量恢复点写入后校验失败")
        os.link(temp, destination)
        _fsync_directory(destination.parent)
    finally:
        temp.unlink(missing_ok=True)


def _put_block(store, digest, block, *, packed=None):
    destination = _object_path(store, digest)
    created = False
    if not destination.exists():
        destination.parent.mkdir(mode=0o700, exist_ok=True)
        try:
            if packed is None:
                _publish_bytes(destination, block)
            else:
                os.link(packed, destination, follow_symlinks=False)
                packed.unlink()
                _fsync_directory(destination.parent)
        except FileExistsError:
            pass  # A concurrent backup may already have published the same block.
        else:
            created = True
    with _read_regular(destination) as reader:
        if reader.read(BLOCK_BYTES + 1) != block:
            raise RuntimeError(f"已保存增量块校验失败：{digest}")
    return created


def _can_compress():
    return sys.platform == "darwin" and hasattr(stat, "UF_COMPRESSED") and os.access(_DITTO, os.X_OK)


def _compressed_candidates(folder, pending):
    """Filesystem compression is optional. No dependency or new on-disk encoding.

    Stage only newly created SQLite chunks. ditto must not clone the
    uncompressed input, and an unsupported volume simply keeps plain blocks.
    """
    source, dest = folder / "raw", folder / "packed"
    source.mkdir(mode=0o700)
    for digest, content in pending.items():
        path = source / digest
        with path.open("xb") as stream:
            os.chmod(path, 0o600)
            stream.write(content)
    subprocess.run([_DITTO, "--noclone", "--hfsCompression", str(source), str(dest)],
                   stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                   check=True, timeout=30)
    candidates = {}
    for digest, content in pending.items():
        path = _safe_path(dest, digest)
        meta = path.lstat()
        if (not stat.S_ISREG(meta.st_mode) or meta.st_nlink != 1 or meta.st_mode & 0o077
                or not getattr(meta, "st_flags", 0) & getattr(stat, "UF_COMPRESSED", 0)
                or meta.st_size != len(content)
                or meta.st_blocks * 512 >= len(content)):
            continue
        with _read_regular(path) as reader:
            if reader.read(BLOCK_BYTES + 1) != content:
                continue
            os.fsync(reader.fileno())
        candidates[digest] = path
    return candidates


class _SnapshotWriter:
    def __init__(self, store):
        self.store = _store_root(store, create=True)
        self.files = {}
        self.blocks = {}
        self.written_blocks = 0
        self.written_bytes = 0
        self.stored_bytes = 0
        self.pages = None
        self.total_bytes = 0
        self.compress = _can_compress()

    def _read(self, digest):
        return _read_object(self.store, digest)

    def _put(self, data, logical_bytes=None):
        if not 0 < len(data) <= BLOCK_BYTES:
            raise ValueError("增量备份数据块大小无效")
        digest = hashlib.sha256(data).hexdigest()
        self._add_block(digest, data, logical_bytes=logical_bytes)
        return digest

    def add_database(self, reader):
        prior = list_incremental_backups(self.store)
        previous = None
        if prior:
            # Only the latest page layout is a reuse hint. Never trust a
            # changed byte or depend on the prior root to restore this one.
            try:
                _, previous = _load_snapshot(self.store, prior[0])
            except (OSError, RuntimeError, ValueError, TypeError, KeyError, EOFError, CompressionError):
                pass
        entry, self.pages = capture_pages(reader, previous.pages if previous else None,
                                         self._read, self._put)
        self.total_bytes += entry["size"]
        self.files[DATABASE_MEMBER] = entry
        self.blocks[DATABASE_MEMBER] = [pack[0] for pack in self.pages["packs"]]

    def _add_block(self, digest, block, packed=None, logical_bytes=None):
        if _put_block(self.store, digest, block, packed=packed):
            self.written_blocks += 1
            self.written_bytes += logical_bytes if logical_bytes is not None else len(block)
            self.stored_bytes += len(block)

    def _flush_database(self, pending):
        if not pending:
            return
        backup_checkpoint()
        with ExitStack() as stack:
            try:
                folder = stack.enter_context(tempfile.TemporaryDirectory(dir=self.store, prefix=".pack-"))
                ready = _compressed_candidates(Path(folder), pending)
                if not ready:
                    self.compress = False
            except (OSError, subprocess.SubprocessError):
                self.compress = False
                ready = {}
            for digest, content in pending.items():
                self._add_block(digest, content, ready.get(digest))
        pending.clear()

    def add(self, name, reader):
        _validate_member_name(name)
        if name in self.files or len(self.files) >= MAX_BACKUP_MEMBERS - 1:
            raise RuntimeError("增量备份文件清单无效")
        size = 0
        checksum = hashlib.sha256()
        blocks = []
        pending = {}
        for block in iter(lambda: reader.read(BLOCK_BYTES), b""):
            backup_checkpoint()
            size += len(block)
            self.total_bytes += len(block)
            if self.total_bytes > MAX_BACKUP_UNCOMPRESSED_BYTES:
                raise RuntimeError("增量备份超过完整备份容量上限")
            checksum.update(block)
            block_hash = hashlib.sha256(block).hexdigest()
            blocks.append(block_hash)
            if (name == DATABASE_MEMBER and self.compress and len(block) >= 16384
                    and not _object_path(self.store, block_hash).exists()):
                pending[block_hash] = block
                if len(pending) >= _COMPRESS_BATCH:
                    self._flush_database(pending)
            else:
                self._add_block(block_hash, block)
        self._flush_database(pending)
        self.files[name] = {"size": size, "sha256": checksum.hexdigest()}
        self.blocks[name] = blocks

    def finish(self, manifest, *, reuse_after=None):
        if self.files != manifest["files"]:
            raise RuntimeError("增量备份文件与完整清单不一致")
        _encode_manifest(manifest)
        record = {"format": SNAPSHOT_FORMAT, "version": 2, "block_bytes": BLOCK_BYTES,
                  **compact_record(manifest, self.blocks, self.pages, self._put)}
        receipt = {"warnings": _asset_warnings_from_manifest(manifest),
                   "question_count": manifest["database"]["row_counts"]["questions"],
                   "upload_count": manifest["upload_file_count"], "written_blocks": self.written_blocks,
                   "written_bytes": self.written_bytes, "stored_bytes": self.stored_bytes}
        if not self.written_blocks:
            prior = list_incremental_backups(self.store)
            if prior and (reuse_after is None or snapshot_time(prior[0]) >= reuse_after):
                try:
                    previous, previous_blocks = _load_snapshot(self.store, prior[0])
                except (OSError, RuntimeError, ValueError, TypeError, KeyError, EOFError, CompressionError):
                    pass  # A damaged manifest need not block a fresh recovery point.
                else:
                    stable_fields = ("format", "format_version", "database", "files", "upload_file_count",
                                     "metadata_included", "content_sources_included", "secrets_included")
                    same_manifest = all(previous.get(key) == manifest.get(key) for key in stable_fields)
                    if same_manifest and previous_blocks == self.blocks and previous_blocks.pages == self.pages:
                        return {**receipt, "snapshot": str(self.store / "snapshots" / prior[0]),
                                "snapshot_bytes": 0, "reused_snapshot": True}

        now = datetime.now(timezone.utc)
        name = f"snapshot-{now:%Y%m%dT%H%M%S%fZ}-{uuid4().hex[:8]}.json.gz"
        snapshot = _safe_path(self.store, f"snapshots/{name}")
        encoded = json.dumps(record, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        if len(encoded) > MAX_SNAPSHOT_BYTES:
            raise RuntimeError("增量清单超过容量上限")
        compressed = gzip.compress(encoded, compresslevel=3, mtime=0)
        decoded, groups = decode_snapshot(BytesIO(compressed), name, self._read)
        if decoded != manifest or groups != self.blocks or groups.pages != self.pages:
            raise RuntimeError("增量恢复点与原始快照不一致")
        _publish_bytes(snapshot, compressed, verify=True)
        return {**receipt, "snapshot": str(snapshot), "snapshot_bytes": len(compressed), "reused_snapshot": False}


def seed_incremental_backup(archive, *, store=INCREMENTAL_BACKUP_DIR):
    """Import one verified full ZIP so its content can be reused immediately."""
    archive = Path(archive)
    saved_identity = _backup_file_identity(archive.lstat())
    manifest = verify_full_backup(archive)
    manifest.pop("_verified_referenced_uploads", None)
    if manifest.get("assets_complete") is False or manifest["database"].get("missing_uploads"):
        raise ValueError("含缺图的完整备份不能作为增量基线")
    writer = _SnapshotWriter(store)
    with repository_access(writer.store), _read_regular(archive) as source, ZipFile(source) as package:
        if _backup_file_identity(os.fstat(source.fileno())) != saved_identity:
            raise RuntimeError("完整备份在验证后发生变化")
        for name in manifest["files"]:
            with package.open(name) as reader:
                if name == DATABASE_MEMBER:
                    # Random reads against a deflated ZipExtFile can replay the
                    # entire stream per page. Keep one private, seekable copy.
                    with tempfile.TemporaryFile() as db:
                        while chunk := reader.read(BLOCK_BYTES):
                            backup_checkpoint()
                            db.write(chunk)
                        writer.add_database(db)
                else:
                    writer.add(name, reader)
        return writer.finish(manifest)


# One service owns the library's runtime lock. Serialise the scheduled worker
# and pre-write callers too, including the first capture after midnight.
_DAILY_LOCK = threading.Lock()
_DAILY_RECEIPT = ".daily.json"


def calendar_day(timestamp):
    return datetime.fromtimestamp(timestamp).date()


def _library_id(database, uploads, metadata):
    database = Path(database).resolve()
    info = database.stat()
    return hashlib.sha256(json.dumps([
        str(database), info.st_dev, info.st_ino, str(Path(uploads).resolve()), str(Path(metadata).resolve())
    ]).encode()).hexdigest()


def _bucket_state(store):
    """Detect disappearing/renamed objects without loading the full file index."""
    root = _safe_path(store, "objects")
    digest = hashlib.sha256()
    for path in sorted(root.iterdir()):
        if re.fullmatch("[a-f0-9]{2}", path.name):
            info = path.lstat()
            if not stat.S_ISDIR(info.st_mode):
                raise ValueError("增量对象目录异常")
            digest.update(repr((path.name, _backup_file_identity(info))).encode())
    return digest.hexdigest()


def _daily_root(store, name):
    with _read_regular(_safe_path(store, f"snapshots/{name}")) as stream:
        checksum = hashlib.sha256()
        while chunk := stream.read(BLOCK_BYTES):
            checksum.update(chunk)
        return checksum.hexdigest()


def _reuse_daily(store, identity, now, allow_missing):
    marker = _safe_path(store, _DAILY_RECEIPT)
    try:
        with _read_regular(marker) as stream:
            data = json.loads(stream.read(8192))
        name = data["name"]
        published = snapshot_time(name)
        if (data["library"] != identity or calendar_day(published) != calendar_day(now)
                or published > now or type(data["question_count"]) is not int
                or type(data["upload_count"]) is not int or not isinstance(data["warnings"], list)
                or (data["warnings"] and not allow_missing)
                or data["sha256"] != _daily_root(store, name)):
            return None
    except (OSError, RuntimeError, ValueError, KeyError, TypeError, OverflowError, RecursionError):
        return None
    buckets = _bucket_state(store)
    if buckets != data.get("buckets"):
        # A collector or another writer touched the repository. Recheck the
        # original point once, then use the cheap path again.
        manifest, groups = _load_snapshot(store, name)
        for member, entry in manifest["files"].items():
            for _ in verified_chunks(groups, member, entry, lambda key: _read_object(store, key)):
                pass
        data["buckets"] = buckets
        write_private_text_atomic(marker, json.dumps(data))
    return {"snapshot": str(store / "snapshots" / name), "written_bytes": 0,
            "written_blocks": 0, "stored_bytes": 0, "snapshot_bytes": 0,
            "reused_snapshot": True, "shared_daily": True, "warnings": data["warnings"],
            "question_count": data["question_count"], "upload_count": data["upload_count"]}


def create_incremental_backup(*, store=INCREMENTAL_BACKUP_DIR, database_path=DATABASE_FILE,
                              uploads_dir=UPLOADS_DIR, metadata_path=DATA_BACKUP_DIR / "custom_metadata.json",
                              allow_missing_uploads=False, reuse_after=None, daily=False, clock=time.time):
    """Manual snapshots are exact. Daily callers share the first verified point."""
    with _DAILY_LOCK if daily else nullcontext():
        store = _store_root(store, create=True)
        with repository_access(store):
            if daily:
                now = clock()
                identity = _library_id(database_path, uploads_dir, metadata_path)
                prior = _reuse_daily(store, identity, now, allow_missing_uploads)
                if prior:
                    return prior
                reuse_after = datetime.fromtimestamp(now).replace(
                    hour=0, minute=0, second=0, microsecond=0).timestamp()
            writer = _SnapshotWriter(store)
            receipt = _capture(writer, database_path, uploads_dir, metadata_path,
                               allow_missing_uploads, reuse_after)
            if daily:
                name = Path(receipt["snapshot"]).name
                marker = {key: receipt[key] for key in ("warnings", "question_count", "upload_count")}
                marker.update(name=name, library=identity, sha256=_daily_root(store, name),
                              buckets=_bucket_state(store))
                write_private_text_atomic(_safe_path(store, _DAILY_RECEIPT), json.dumps(marker))
                receipt["shared_daily"] = False
            return receipt


def _capture(writer, database_path, uploads_dir, metadata_path, allow_missing_uploads, reuse_after):
    now = datetime.now(timezone.utc)
    uploads_dir = Path(uploads_dir).resolve()
    metadata_path = Path(metadata_path)
    reference = get_storage()
    missing = []
    with tempfile.TemporaryDirectory(prefix="mathbank-incremental-") as temp:
        snapshot = Path(temp) / DATABASE_FILE.name
        database = _snapshot_database(Path(database_path).resolve(), snapshot)
        with _read_regular(snapshot) as source:
            writer.add_database(source)
        for name, data in content_source_export_files().items():
            writer.add(name, BytesIO(data))
        if metadata_path.exists() or metadata_path.is_symlink():
            with _read_regular(metadata_path) as source:
                writer.add(METADATA_MEMBER, source)
        source_context = (reference.readable_batch(include_retained=True, strict_parent=True)
                          if reference else nullcontext(lambda path: path))
        with source_context as readable:
            for name in database["referenced_uploads"]:
                logical_path = _backup_upload_path(uploads_dir, name)
                source_path = readable(logical_path)
                try:
                    source_path.lstat()
                except FileNotFoundError:
                    if not allow_missing_uploads or source_path != logical_path:
                        raise
                    missing.append(name)
                    continue
                with _read_regular(source_path) as source:
                    writer.add(name, source)
    manifest = _backup_manifest(now, database, writer.files,
                                database["referenced_upload_count"] - len(missing),
                                METADATA_MEMBER in writer.files, missing)
    return writer.finish(manifest, reuse_after=reuse_after)


def _read_object(store, digest):
    with _read_regular(_object_path(store, digest)) as reader:
        return reader.read(BLOCK_BYTES + 1)


def _load_snapshot(store, name):
    if not isinstance(name, str) or not SNAPSHOT_NAME.fullmatch(name):
        raise ValueError("增量快照名称无效")
    with _read_regular(_safe_path(store, f"snapshots/{name}")) as source:
        return decode_snapshot(source, name, lambda digest: _read_object(store, digest))


def _read_record(source, name):
    """Apply the same bounded decoder to local and volume-pinned snapshot files."""
    if name.endswith(".gz"):
        with gzip.GzipFile(fileobj=source) as compressed:
            raw = compressed.read(MAX_SNAPSHOT_BYTES + 1)
    else:
        raw = source.read(MAX_SNAPSHOT_BYTES + 1)
    if len(raw) > MAX_SNAPSHOT_BYTES:
        raise ValueError("增量快照清单过大")
    record = json.loads(raw)
    if (not isinstance(record, dict) or record["format"] != SNAPSHOT_FORMAT
            or type(record["version"]) is not int or record["version"] not in (1, 2)
            or record["block_bytes"] != BLOCK_BYTES):
        raise ValueError("增量快照格式不受支持")
    return record


def decode_snapshot(source, name, read):
    record = _read_record(source, name)
    if record["version"] == 2:
        manifest, blocks = expand_record(record, read)
    else:
        manifest, blocks = record["full_manifest"], BlockMap(record["blocks"])
    files = manifest["files"]
    if (len(files) >= MAX_BACKUP_MEMBERS or set(files) != set(blocks)
            or DATABASE_MEMBER not in files or "manifest.json" in files
            or manifest.get("format") != "mathbank-full-backup"
            or manifest.get("format_version") not in SUPPORTED_BACKUP_FORMAT_VERSIONS
            or manifest.get("secrets_included") is not False):
        raise ValueError("增量快照文件清单无效")
    missing = _validated_missing_uploads(manifest)
    uploads = {name for name in files if name.startswith("uploads/")}
    if manifest.get("upload_file_count") != len(uploads):
        raise ValueError("增量快照图片数量与文件清单不一致")
    references = manifest["database"].get("referenced_uploads")
    if references is not None and set(references) != uploads | missing:
        raise ValueError("增量快照图片引用与文件清单不一致")
    total = 0
    for index, (member, entry) in enumerate(files.items()):
        if index % 256 == 0:
            backup_checkpoint()
        _validate_member_name(member)
        size = entry["size"]
        if type(size) is not int or size < 0 or not DIGEST.fullmatch(entry["sha256"]):
            raise ValueError("增量快照文件校验信息无效")
        total += size
        if total > MAX_BACKUP_UNCOMPRESSED_BYTES:
            raise ValueError("增量快照超过完整备份容量上限")
        if member == DATABASE_MEMBER and blocks.pages:
            continue
        member_blocks = blocks[member]
        if (not isinstance(member_blocks, list)
                or len(member_blocks) != (size + BLOCK_BYTES - 1) // BLOCK_BYTES
                or any(not isinstance(digest, str) or not DIGEST.fullmatch(digest) for digest in member_blocks)):
            raise ValueError(f"增量块数量与文件不一致：{member}")
    return manifest, blocks


def verified_chunks(blocks, member, metadata, read):
    """One reconstruction path for the verifier, collector and ZIP exporter."""
    remaining = metadata["size"]
    checksum = hashlib.sha256()
    if member == DATABASE_MEMBER and blocks.pages:
        chunks = database_chunks(blocks.pages, remaining, read)
    else:
        chunks = (checked_object(read, digest, min(remaining, BLOCK_BYTES))
                  for digest in blocks[member])
    for chunk in chunks:
        backup_checkpoint()
        remaining -= len(chunk)
        checksum.update(chunk)
        yield chunk
    if remaining or checksum.hexdigest() != metadata["sha256"]:
        raise RuntimeError(f"重建文件校验失败：{member}")


def is_incremental_snapshot(path):
    return bool(SNAPSHOT_NAME.fullmatch(Path(path).name))


def read_incremental_snapshot(path):
    """Read a manifest from its own repository and resolve its block inventory."""
    path = Path(path).absolute()
    if path.parent.name != "snapshots":
        raise ValueError("请从增量仓库的 snapshots 目录选择恢复点")
    return _load_snapshot(_store_root(path.parent.parent), path.name)


@contextmanager
def reconstructed_snapshot(path):
    path = Path(path).absolute()
    if path.parent.name != "snapshots":
        raise ValueError("请从增量仓库的 snapshots 目录选择恢复点")
    with tempfile.TemporaryDirectory(prefix="mathbank-recovery-") as temp:
        destination = Path(temp).resolve() / "recovered.zip"
        yield materialize_incremental_backup(path.name, destination, store=path.parent.parent)


def materialize_incremental_backup(snapshot_name, output_path, *, store=INCREMENTAL_BACKUP_DIR,
                                   require_complete=False):
    """Reconstruct and verify a native full ZIP without accessing the live library."""
    store = _store_root(store)
    with repository_access(store, reading=True):
        return _materialize(store, snapshot_name, output_path, require_complete)


def _materialize(store, snapshot_name, output_path, require_complete):
    manifest, blocks = _load_snapshot(store, snapshot_name)
    if require_complete and manifest.get("assets_complete") is False:
        raise ValueError("不能将缺图的增量恢复点作为独立周备份")
    output_path = Path(output_path).absolute()
    if output_path.resolve() != output_path or output_path.exists():
        raise ValueError("请指定尚不存在的完整备份输出路径")
    with tempfile.TemporaryDirectory(prefix=".incremental-restore-", dir=output_path.parent) as temp:
        verified_zip = Path(temp) / "verified.zip"
        with _atomic_backup_zip(verified_zip, verify=verify_full_backup) as archive:
            for name, metadata in manifest["files"].items():
                with archive.open(name, "w", force_zip64=metadata["size"] >= 2 * 1024 ** 3) as writer:
                    for block in verified_chunks(blocks, name, metadata, lambda h: _read_object(store, h)):
                        writer.write(block)
            archive.writestr("manifest.json", _encode_manifest(manifest))
        os.link(verified_zip, output_path)
        _fsync_directory(output_path.parent)
    return output_path


def list_incremental_backups(store=INCREMENTAL_BACKUP_DIR):
    path = _safe_path(_store_root(store), "snapshots")
    if not path.is_dir():
        return []
    names = [entry.name for entry in path.iterdir() if SNAPSHOT_NAME.fullmatch(entry.name)
             and entry.is_file() and not entry.is_symlink()]
    return sorted(names, reverse=True)
