"""Thin incremental recovery points without deleting data shared by retained ones."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime
from itertools import groupby
import os
from pathlib import Path
import stat

from .backup import _backup_file_identity, _fsync_directory, backup_checkpoint
from .incremental_backup import (
    BLOCK_BYTES, READ_FLAGS, SNAPSHOT_NAME, _read_record, calendar_day, decode_snapshot,
    repository_access, snapshot_time, verified_chunks,
)
from .incremental_format import catalog_refs, checked_object
from .tiered_storage import _safe_path

DAY = 86400
WINDOW = 30 * DAY
DAILY_SLOTS = 7
WEEKLY_SLOTS = 3
_RETIRING = ".retiring-"
_RECLAIMED = ".reclaimed-"


def _plain(name):
    return name.removeprefix(_RETIRING).removeprefix(_RECLAIMED)


def retention_set(names, *, current, now, weekly=(), protected=()):
    """Select by local calendar date; absolute publication times remain UTC.

    A calendar week is stable across consecutive runs. Sliding seven-day
    buckets would discard yesterday's weekly winner every day before it
    ever reached the next bucket. Verified full ZIPs consume weekly slots.
    """
    today = calendar_day(now)
    floor = now - WINDOW
    weeks = {calendar_day(t).isocalendar()[:2] for t in weekly if t >= floor}
    free = max(0, WEEKLY_SLOTS - sum(t >= floor for t in weekly))
    days, older = {}, {}
    preferred = set(protected)
    for name in sorted(names, reverse=True):
        published = snapshot_time(name)
        if published < floor:
            continue
        date = calendar_day(published)
        if date > today:
            raise ValueError("恢复点来自未来日期，暂停轮转")
        if (today - date).days < DAILY_SLOTS:
            if date not in days or name == current or (name in preferred and days[date] != current):
                days[date] = name
        else:
            week = date.isocalendar()[:2]
            if week not in weeks and (week not in older or name == current):
                older[week] = name
    keep = set(days.values())
    keep.update(list(older.values())[:free])
    return keep


def retirement_candidates(names, *, current, cutoff, protected=(), weekly=(), verified_daily=()):
    active = {n for n in names if n == _plain(n)}
    keep = retention_set(active, current=current, now=cutoff + WINDOW,
                         weekly=weekly, protected=protected)
    # A legacy mirror may have captured a different hour on the same day.
    # Only an independently verified, newer point from that exact day may
    # displace it. The caller must recheck those identities in confirm().
    latest = {}
    for name in verified_daily:
        published = snapshot_time(name)
        day = calendar_day(published)
        if not 0 <= (calendar_day(cutoff + WINDOW) - day).days < DAILY_SLOTS:
            raise ValueError("跨仓库核对的恢复点超出每日保留范围")
        latest[day] = max(published, latest.get(day, published))
    for name in keep.copy():
        published = snapshot_time(name)
        if published < latest.get(calendar_day(published), published):
            keep.remove(name)
    return set(names) - keep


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

    def rename(self, name, to):
        os.rename(self._member(name), self._member(to),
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
        if not name.startswith(("snapshot-", _RETIRING, _RECLAIMED)):
            continue
        plain = _plain(name)
        if not SNAPSHOT_NAME.fullmatch(plain) or name not in (plain, _RETIRING + plain, _RECLAIMED + plain):
            raise ValueError("增量恢复点文件名异常，暂停清理")
        names.add(name)
    return names


def _inventory(folder, names):
    return {name: folder.state(name) for name in names}


def _plan(snapshots, objects, expired, kept, current):
    """Resolve indirect references before withdrawing anything.

    A reclaimed root has already released all its data. Its index shards
    may be partially gone, so only the direct shard list is needed.
    """
    def read(digest):
        with objects.child(digest[:2]) as bucket, bucket.read(digest) as stream:
            return stream.read(BLOCK_BYTES + 1)

    # Keeping a few decoded strings from every large JSON document pins many
    # allocator arenas. Compact the long-lived keys and release each document.
    candidates, catalogs, live, verified = set(), set(), {}, set()
    for name in sorted(expired) + sorted(kept):
        backup_checkpoint()
        with snapshots.read(name) as stream:
            if name.startswith(_RECLAIMED):
                record = _read_record(stream, name)
                catalogs.update(bytes.fromhex(key) for key, _ in catalog_refs(record))
                del record
                continue
            manifest, groups = decode_snapshot(stream, name, read)
        captured = datetime.fromisoformat(manifest["created_at"].replace("Z", "+00:00"))
        if captured.tzinfo is None or captured.timestamp() > snapshot_time(_plain(name)):
            raise ValueError("恢复点时间不一致，暂停清理")
        files = manifest["files"]
        if name in expired:
            catalogs.update(bytes.fromhex(key) for key, _ in groups.catalog)
            candidates.update(bytes.fromhex(digest) for digest, _ in groups.objects(files))
        else:
            for digest, length in groups.objects(files):
                if live.setdefault(bytes.fromhex(digest), length) != length:
                    raise ValueError("增量数据块长度记录冲突")
            if name == current:
                if manifest.get("assets_complete") is False:
                    raise ValueError("缺图恢复点不能作为自动清理依据")
                for member, entry in files.items():
                    for _ in verified_chunks(groups, member, entry, read):
                        pass
                verified.update(bytes.fromhex(key) for key, _ in groups.objects(files))
        del manifest, groups, files
    if not verified:
        raise ValueError("本轮增量恢复点为空，暂停清理")
    # Hash each additional live physical object exactly once.
    for digest, length in live.items():
        if digest not in verified:
            backup_checkpoint()
            checked_object(read, digest.hex(), length)
    candidates.difference_update(live, catalogs)
    catalogs.difference_update(live)
    return candidates, catalogs


def _buckets(objects, names):
    for prefix, group in groupby(sorted(names), key=lambda item: item[:1]):
        backup_checkpoint()
        with objects.child(prefix.hex()) as bucket:
            yield bucket, (digest.hex() for digest in group)


def _reclaim(objects, candidates):
    removed = 0
    for bucket, group in _buckets(objects, candidates):
        for digest in group:
            backup_checkpoint()
            try:
                bucket.state(digest)
                bucket.unlink(digest)
            except FileNotFoundError:
                continue
            removed += 1
        bucket.sync()
    return removed


def prune_incremental(store, *, current, cutoff, confirm=None, protected=(), weekly=(),
                      verified_daily=()):
    """Retire only unreachable data. Recheck every live root after interruptions."""
    if verified_daily and confirm is None:
        raise ValueError("跨仓库轮转需要复查已核验的恢复点")
    if confirm is None:
        def confirm():
            pass
    with _root(store) as root, root.child("snapshots") as snapshots:
        names = _names(snapshots)
        expired = retirement_candidates(names, current=current, cutoff=cutoff,
                                        protected=protected, weekly=weekly, verified_daily=verified_daily)
        if not expired:
            return 0, 0
        initial = _inventory(snapshots, names)
        kept = names - expired
        if (current not in kept or not set(protected).issubset(kept)
                or len({_plain(n) for n in names}) != len(names)):
            raise ValueError("缺少本轮有效的恢复点或清理记录冲突")
        with root.child("objects") as objects:
            candidates, catalogs = _plan(snapshots, objects, expired, kept, current)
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
                    if name == _plain(name):
                        snapshots.rename(name, _RETIRING + name)
                        name = _RETIRING + name
                    retiring[name] = snapshots.state(name)
                snapshots.sync()
                confirm()
                removed = _reclaim(objects, candidates)
                confirm()
                if catalogs:
                    # Index shards are themselves needed to plan data GC.
                    # Persist completion of that phase before releasing them.
                    for name, expected in list(retiring.items()):
                        if snapshots.state(name) != expected:
                            raise OSError("增量清理记录已变化")
                        if name.startswith(_RETIRING):
                            marked = _RECLAIMED + _plain(name)
                            snapshots.rename(name, marked)
                            del retiring[name]
                            retiring[marked] = snapshots.state(marked)
                    snapshots.sync()
                    confirm()
                    removed += _reclaim(objects, catalogs)
                    confirm()
                for name, expected in retiring.items():
                    if snapshots.state(name) != expected:
                        raise OSError("增量清理记录已变化")
                    snapshots.unlink(name)
                snapshots.sync()
                return len(expired), removed
