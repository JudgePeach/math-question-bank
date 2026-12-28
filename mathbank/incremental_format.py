"""Content-addressed SQLite page packs and shared upload indexes for v2 recovery points.

Each root names its own immutable objects. No parent snapshot, journal, or
mutable offset index is needed for reading, mirroring or collecting a point.
"""

from __future__ import annotations

import hashlib
import json
import re
import struct
import tempfile
import zlib

from .backup import (
    MAX_BACKUP_MEMBERS, MAX_BACKUP_UNCOMPRESSED_BYTES, MAX_LARGE_MANIFEST_BYTES,
    backup_checkpoint,
)
from .paths import DATABASE_FILE

BLOCK_BYTES = 256 * 1024
DATABASE_MEMBER = f"database/{DATABASE_FILE.name}"
DIGEST = re.compile(r"[0-9a-f]{64}\Z")
_PAGE = struct.Struct(">I")
# Worst-case deflate overhead for an incompressible pack fits in this margin.
_PACK_LIMIT = BLOCK_BYTES - 1024
_INLINE_IMAGES = 16
_CATALOG_LIMIT = MAX_LARGE_MANIFEST_BYTES + 80 * (
    MAX_BACKUP_MEMBERS + MAX_BACKUP_UNCOMPRESSED_BYTES // BLOCK_BYTES
)


def _inflate(data, limit):
    inflater = zlib.decompressobj()
    try:
        raw = inflater.decompress(data, limit + 1)
    except zlib.error as error:
        raise ValueError("增量对象解压失败") from error
    if len(raw) > limit or not inflater.eof or inflater.unused_data:
        raise ValueError("增量对象截断、超限或含多余数据")
    return raw


def _ref(digest, size):
    if (not isinstance(digest, str) or not DIGEST.fullmatch(digest)
            or type(size) is not int or not 0 < size <= BLOCK_BYTES):
        raise ValueError("增量对象引用无效")


def checked_object(read, digest, length):
    _ref(digest, length)
    raw = read(digest)
    if len(raw) != length or hashlib.sha256(raw).hexdigest() != digest:
        raise RuntimeError(f"增量块校验失败：{digest}")
    return raw


def _page_size(header):
    if len(header) < 100 or not header.startswith(b"SQLite format 3\0"):
        raise ValueError("增量数据库缺少 SQLite 页头")
    value = int.from_bytes(header[16:18], "big")
    return 65536 if value == 1 else value


def _page_count(size, page):
    if (type(page) is not int or not 512 <= page <= 65536 or page & (page - 1)
            or type(size) is not int or not 0 < size <= MAX_BACKUP_UNCOMPRESSED_BYTES
            or size % page):
        raise ValueError("增量数据库页大小或文件长度无效")
    return size // page


def _capacity(page):
    return _PACK_LIMIT // (page + _PAGE.size)


def validate_pages(layout, size):
    """Each pack contains (zero-based page number, page bytes) records.
    A root's bitmap selects live records without rewriting the other pages.
    """
    page = layout["size"]
    remaining = _page_count(size, page)
    packs = layout["packs"]
    if not isinstance(packs, list) or len(packs) > remaining:
        raise ValueError("增量数据库页包数量无效")
    digests = set()
    for digest, length, count, mask in packs:
        _ref(digest, length)
        if (digest in digests or type(count) is not int or not 1 <= count <= _capacity(page)
                or type(mask) is not int or not 0 < mask < 1 << count
                or mask.bit_count() * 2 < count):
            raise ValueError("增量数据库页包引用无效")
        digests.add(digest)
        remaining -= mask.bit_count()
    if remaining:
        raise ValueError("增量数据库页面数量不匹配")


def _records(read, ref, page):
    digest, length, count, mask = ref
    step = page + _PAGE.size
    raw = _inflate(checked_object(read, digest, length), count * step)
    if len(raw) != count * step:
        raise ValueError("增量数据库页包长度不匹配")
    for slot in range(count):
        if mask & (1 << slot):
            start = slot * step
            yield slot, _PAGE.unpack_from(raw, start)[0], raw[start + _PAGE.size:start + step]


def _mark(seen, number):
    if number >= len(seen) or seen[number]:
        raise ValueError("增量数据库页号重复或越界")
    seen[number] = 1


def capture_pages(source, previous, read, put):
    """Compare validated prior packs with the private online SQLite snapshot."""
    size = source.seek(0, 2)
    source.seek(0)
    page = _page_size(source.read(100))
    count = _page_count(size, page)
    reused = bytearray(count)
    packs = []
    if previous and previous["size"] == page:
        for ref in previous["packs"]:
            backup_checkpoint()
            selected = 0
            numbers = []
            for slot, number, content in _records(read, ref, page):
                if number < count:
                    source.seek(number * page)
                    if source.read(page) == content:
                        selected |= 1 << slot
                        numbers.append(number)
            # Repack sparse survivors. A live root can never require more
            # than twice as many stored pages as its database contains.
            if len(numbers) * 2 >= ref[2]:
                for number in numbers:
                    _mark(reused, number)
                packs.append([*ref[:3], selected])

    checksum = hashlib.sha256()
    pending = bytearray()
    source.seek(0)
    for number in range(count):
        if number % 64 == 0:
            backup_checkpoint()
        data = source.read(page)
        if len(data) != page:
            raise ValueError("增量备份期间数据库快照被截断")
        checksum.update(data)
        if not reused[number]:
            pending.extend(_PAGE.pack(number))
            pending.extend(data)
        if len(pending) + page + _PAGE.size > _PACK_LIMIT or (pending and number + 1 == count):
            n = len(pending) // (page + _PAGE.size)
            packed = zlib.compress(pending, 3)
            digest = put(packed, n * page)
            packs.append([digest, len(packed), n, (1 << n) - 1])
            pending.clear()
    if source.read(1):
        raise ValueError("增量备份期间数据库快照增长")
    return {"size": size, "sha256": checksum.hexdigest()}, {"size": page, "packs": packs}


def database_chunks(layout, size, read):
    """Bound RAM while restoring a sparse page map in logical SQLite file order."""
    page = layout["size"]
    seen = bytearray(_page_count(size, page))
    with tempfile.TemporaryFile() as db:
        for ref in layout["packs"]:
            backup_checkpoint()
            for _, number, content in _records(read, ref, page):
                _mark(seen, number)
                if number == 0 and _page_size(content) != page:
                    raise ValueError("增量数据库与 SQLite 页头不一致")
                db.seek(number * page)
                db.write(content)
        if 0 in seen:
            raise ValueError("增量数据库缺页")
        db.seek(0)
        while chunk := db.read(BLOCK_BYTES):
            backup_checkpoint()
            yield chunk


class BlockMap(dict):
    """Expanded per-file references, including the physical sizes needed by GC."""

    def __init__(self, blocks, pages=None, catalog=()):
        super().__init__(blocks)
        self.pages = pages
        self.catalog = catalog
        if pages:
            self[DATABASE_MEMBER] = [ref[0] for ref in pages["packs"]]

    def objects(self, files):
        yield from self.catalog
        for member, chain in self.items():
            if member == DATABASE_MEMBER and self.pages:
                for digest, size, _, _ in self.pages["packs"]:
                    yield digest, size
            else:
                remaining = files[member]["size"]
                for digest in chain:
                    yield digest, min(BLOCK_BYTES, remaining)
                    remaining -= BLOCK_BYTES


def compact_record(manifest, blocks, pages, put):
    """Shard by a stable path hash so one added figure does not shift all records."""
    files = manifest["files"].copy()
    db = manifest["database"].copy()
    root = {"full_manifest": {**manifest, "files": files, "database": db},
            "blocks": blocks.copy(), "pages": pages}
    root["blocks"].pop(DATABASE_MEMBER)
    if manifest["upload_file_count"] <= _INLINE_IMAGES:
        return root
    if "referenced_uploads" in db:
        del db["referenced_uploads"]
        root["derive_references"] = True
    buckets = {}
    for name in sorted(manifest["files"]):
        if name.startswith("uploads/"):
            entry = files.pop(name)
            chain = root["blocks"].pop(name)
            key = hashlib.sha256(name.encode()).digest()[0]
            row = [name, entry["size"], entry["sha256"]]
            if chain != [entry["sha256"]]:
                row.append(chain)
            buckets.setdefault(key, []).append(row)
    root["catalog"] = []
    for _, rows in sorted(buckets.items()):
        backup_checkpoint()
        raw = json.dumps(rows, ensure_ascii=False, separators=(",", ":")).encode()
        payload = zlib.compress(raw, 6)
        parts = []
        for i in range(0, len(payload), BLOCK_BYTES):
            chunk = payload[i:i + BLOCK_BYTES]
            parts.append([put(chunk), len(chunk)])
        root["catalog"].append(parts)
    return root


def catalog_refs(root):
    shards = root.get("catalog", [])
    if not isinstance(shards, list) or len(shards) > 256:
        raise ValueError("增量配图索引分片数无效")
    total = 0
    for parts in shards:
        if not isinstance(parts, list) or not parts:
            raise ValueError("增量配图索引分片无效")
        for digest, length in parts:
            _ref(digest, length)
            total += length
            if total > _CATALOG_LIMIT:
                raise ValueError("增量配图索引超过容量上限")
            yield digest, length


def expand_record(root, read):
    manifest = root["full_manifest"]
    files = manifest["files"]
    blocks = root["blocks"]
    pages = root["pages"]
    if not isinstance(pages, dict) or DATABASE_MEMBER in blocks:
        raise ValueError("增量数据库页索引无效")
    validate_pages(pages, files[DATABASE_MEMBER]["size"])
    refs = list(catalog_refs(root))
    remaining = _CATALOG_LIMIT
    for parts in root.get("catalog", []):
        backup_checkpoint()
        raw = _inflate(b"".join(checked_object(read, *part) for part in parts), remaining)
        remaining -= len(raw)
        rows = json.loads(raw)
        if not isinstance(rows, list) or not rows or len(rows) + len(files) >= MAX_BACKUP_MEMBERS:
            raise ValueError("增量配图索引长度无效")
        for row in rows:
            if not isinstance(row, list) or len(row) not in (3, 4):
                raise ValueError("增量配图索引条目无效")
            name, size, digest = row[:3]
            if not isinstance(name, str) or not name.startswith("uploads/") or name in files or name in blocks:
                raise ValueError("增量配图索引名称重复或无效")
            files[name] = {"size": size, "sha256": digest}
            blocks[name] = row[3] if len(row) == 4 else [digest]
    if root.get("derive_references"):
        db = manifest["database"]
        names = [name for name in files if name.startswith("uploads/")]
        db["referenced_uploads"] = sorted(names + db.get("missing_uploads", []))
    return manifest, BlockMap(blocks, pages, refs)
