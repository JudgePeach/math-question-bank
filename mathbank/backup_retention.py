"""Retire expired incremental points without deleting data shared by retained ones."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime
import hashlib
from itertools import groupby
import os
from pathlib import Path
import stat

from .backup import _backup_file_identity, _fsync_directory, backup_checkpoint
from .incremental_backup import (
    BLOCK_BYTES, READ_FLAGS, SNAPSHOT_NAME, decode_snapshot, repository_access, snapshot_time,
)
from .tiered_storage import _safe_path

WINDOW = 30 * 24 * 60 * 60
_RETIRING = ".retiring-"


class _Folder:
    """Use directory-relative IO on POSIX, including the pinned external volume."""

    def __init__(self, path, fd=None):
        self.path = path
        self.fd = fd
        self.identity = self._identity()

    def _identity(self):
        st = os.fstat(self.fd) if self.fd is not None else self.path.lstat()
        if (not stat.S_ISDIR(st.st_mode)
                or getattr(st, "st_file_attributes", 0) & 0x400):
            raise ValueError("增量仓库目录异常")
        return st.st_dev, st.st_ino

    def names(self):
        return os.listdir(self.fd if self.fd is not None else self.path)

    def _member(self, name):
        # Names passed by the collector are fixed components, validated
        # recovery point names or strict SHA-256 digests.
        if not name or name in (".", "..") or "/" in name or "\\" in name:
            raise ValueError("非法的备份仓库成员")
        return name if self.fd is not None else _safe_path(self.path, name)

    @contextmanager
    def child(self, name):
        path = self._member(name)
        fd = None
        try:
            if self.fd is not None:
                fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY, dir_fd=self.fd)
            child = _Folder(path, fd)
            if child.identity[0] != self.identity[0]:
                raise ValueError("增量仓库跨越挂载点")
            yield child
        finally:
            if fd is not None:
                os.close(fd)

    def state(self, name):
        return _identity(os.stat(self._member(name), dir_fd=self.fd, follow_symlinks=False))

    @contextmanager
    def read(self, name):
        expected = self.state(name)
        fd = os.open(self._member(name), READ_FLAGS, dir_fd=self.fd)
        with os.fdopen(fd, "rb") as stream:
            if _identity(os.fstat(fd)) != expected:
                raise OSError("恢复点读取前已变化")
            yield stream
            if _identity(os.fstat(fd)) != expected or self.state(name) != expected:
                raise OSError("恢复点读取期间已变化")

    def retire(self, name):
        os.rename(self._member(name), self._member(_RETIRING + name),
                  src_dir_fd=self.fd, dst_dir_fd=self.fd)

    def unlink(self, name):
        os.unlink(self._member(name), dir_fd=self.fd)

    def sync(self):
        if self.fd is not None:
            os.fsync(self.fd)
        else:
            _fsync_directory(self.path)


def _identity(st):
    if not stat.S_ISREG(st.st_mode) or getattr(st, "st_file_attributes", 0) & 0x400:
        raise ValueError("增量仓库含异常文件")
    return _backup_file_identity(st)


@contextmanager
def _root(store):
    if isinstance(store, int):
        yield _Folder(None, store)
        return
    path = Path(store).absolute()
    if path.resolve() != path:
        raise ValueError("增量备份目录不能经过符号链接")
    if os.name != "posix":
        yield _Folder(path)
        return
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY)
    try:
        yield _Folder(path, fd)
    finally:
        os.close(fd)


def _names(folder):
    names = set()
    for name in folder.names():
        if not name.startswith(("snapshot-", _RETIRING)):
            continue
        plain = name.removeprefix(_RETIRING)
        if not SNAPSHOT_NAME.fullmatch(plain):
            raise ValueError("增量恢复点文件名异常，暂停清理")
        names.add(name)
    return names


def _inventory(folder, names):
    return {name: folder.state(name) for name in names}


def _verify_current(objects, manifest, groups):
    """Read the replacement once, checking both block and assembled file digests."""
    if manifest.get("assets_complete") is False:
        raise ValueError("缺图恢复点不能作为自动清理依据")
    verified = set()
    for member, chain in groups.items():
        expected = manifest["files"][member]
        remaining = expected["size"]
        checksum = hashlib.sha256()
        for digest in chain:
            backup_checkpoint()
            with objects.child(digest[:2]) as bucket, bucket.read(digest) as stream:
                raw = stream.read(BLOCK_BYTES + 1)
            if len(raw) != min(remaining, BLOCK_BYTES) or hashlib.sha256(raw).hexdigest() != digest:
                raise ValueError("本轮恢复点的数据块校验失败，暂停清理")
            remaining -= len(raw)
            checksum.update(raw)
            verified.add(digest)
        if remaining or checksum.hexdigest() != expected["sha256"]:
            raise ValueError("本轮恢复点的文件校验失败，暂停清理")
    if not verified:
        raise ValueError("本轮增量恢复点为空，暂停清理")
    return verified


def _plan(snapshots, objects, expired, kept, current, cutoff):
    # Decode one bounded record at a time. Store only distinct block names
    # and lengths. Never infer reachability from file ages or directory order.
    candidates, live, replacement = set(), {}, set()
    for name in sorted(expired) + sorted(kept):
        backup_checkpoint()
        with snapshots.read(name) as stream:
            manifest, groups = decode_snapshot(stream, name)
        if name in expired:
            # Seeding from an older ZIP can make created_at earlier than the
            # publication time, but a recently captured point must never expire.
            captured = datetime.fromisoformat(manifest["created_at"].replace("Z", "+00:00"))
            if captured.tzinfo is None or captured.timestamp() >= cutoff:
                raise ValueError("恢复点时间不一致，暂停清理")
            for chain in groups.values():
                candidates.update(chain)
        else:
            if name == current:
                replacement = _verify_current(objects, manifest, groups)
            for member, chain in groups.items():
                size = manifest["files"][member]["size"]
                for digest in chain:
                    length = min(size, BLOCK_BYTES)
                    if live.setdefault(digest, length) != length:
                        raise ValueError("增量数据块长度记录冲突")
                    size -= length
        del manifest, groups
    candidates.difference_update(live)
    for digest in replacement:
        live.pop(digest)
    return candidates, live


def _buckets(objects, names):
    for prefix, group in groupby(sorted(names), key=lambda item: item[:2]):
        backup_checkpoint()
        with objects.child(prefix) as bucket:
            yield bucket, group


def prune_incremental(store, *, current, cutoff, confirm=lambda: None):
    """Remove only blocks referenced by expired points and by no live point.

    A crash between withdrawing a manifest and reclaiming its blocks leaves
    an explicit retirement record. Another pass must recheck *all* live
    references before finishing that cleanup.
    """
    with _root(store) as root, root.child("snapshots") as snapshots:
        names = _names(snapshots)
        expired = {n for n in names if snapshot_time(n.removeprefix(_RETIRING)) < cutoff}
        if not expired:
            return 0, 0
        initial = _inventory(snapshots, names)
        kept = names - expired
        if (current not in kept or any(n.startswith(_RETIRING) for n in kept)
                or any(_RETIRING + n in initial for n in expired)):
            raise ValueError("缺少本轮有效的恢复点或清理记录冲突")
        with root.child("objects") as objects:
            candidates, live = _plan(snapshots, objects, expired, kept, current, cutoff)
            # Any missing or truncated live object, bad manifest, unavailable
            # volume or concurrent publication aborts before any retirement.
            for bucket, names in _buckets(objects, live):
                for digest in names:
                    if bucket.state(digest)[2] != live[digest]:
                        raise ValueError("保留的恢复点缺少完整数据块")
            with repository_access(store, pruning=True):
                confirm()
                with _root(store) as now, now.child("snapshots") as check, now.child("objects") as blocks:
                    if (now.identity != root.identity or check.identity != snapshots.identity
                            or blocks.identity != objects.identity or _inventory(check, _names(check)) != initial):
                        raise OSError("增量仓库在清理期间变化")
                retiring = {}
                for name in sorted(expired):
                    backup_checkpoint()
                    if snapshots.state(name) != initial[name]:
                        raise OSError("待清理恢复点已变化")
                    if not name.startswith(_RETIRING):
                        snapshots.retire(name)
                        name = _RETIRING + name
                    retiring[name] = snapshots.state(name)
                snapshots.sync()
                confirm()
                removed = 0
                for bucket, names in _buckets(objects, candidates):
                    changed = False
                    for digest in names:
                        backup_checkpoint()
                        try:
                            bucket.state(digest)
                            bucket.unlink(digest)
                        except FileNotFoundError:
                            continue  # Prior cleanup stopped after removing this object.
                        changed = True
                        removed += 1
                    if changed:
                        bucket.sync()
                confirm()
                for name, expected in retiring.items():
                    if snapshots.state(name) != expected:
                        raise OSError("增量清理记录已变化")
                    snapshots.unlink(name)
                snapshots.sync()
                return len(expired), removed
