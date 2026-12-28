"""Daily incremental recovery points and periodic full snapshots."""
from __future__ import annotations

from contextlib import ExitStack, contextmanager
from datetime import datetime, timezone
import hashlib
import itertools
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import stat
import threading
import time
import uuid
from zipfile import BadZipFile
from zlib import error as CompressionError

from .asset_security import write_private_text_atomic
from .backup import (
    BackupStopped, background_backup, backup_checkpoint, create_full_backup, verify_full_backup,
)
from .backup_retention import DAILY_SLOTS, WEEKLY_SLOTS, WINDOW, prune_incremental, retention_set
from .incremental_backup import (
    BLOCK_BYTES, SNAPSHOT_NAME as INCREMENTAL_SNAPSHOT_NAME, _object_path, _read_regular,
    calendar_day, create_incremental_backup, list_incremental_backups, materialize_incremental_backup,
    read_incremental_snapshot, repository_access, snapshot_time,
)
from .paths import AUTOMATIC_BACKUP_DIR, AUTOMATIC_BACKUP_ID, INCREMENTAL_BACKUP_DIR
from .tiered_storage import _mkdir_on_volume, _safe_path, mounted_volume


RETENTION = WEEKLY_SLOTS
DAILY_INTERVAL = 24 * 60 * 60
FULL_INTERVAL = 7 * DAILY_INTERVAL
DAILY_CHECKPOINT = "incremental-checkpoint.json"
SNAPSHOT_NAME = re.compile(r"mathbank-backup-(\d{8}T\d{12}Z)\.zip\Z")
READ_FLAGS = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)


def _state(info):
    if not stat.S_ISREG(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
        raise OSError("自动备份必须是普通文件")
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _digest(stream):
    digest = hashlib.sha256()
    for block in iter(lambda: stream.read(1024 * 1024), b""):
        backup_checkpoint()
        digest.update(block)
    return digest.hexdigest()


def _snapshot_time(name):
    match = SNAPSHOT_NAME.fullmatch(name)
    if match:
        try:
            return datetime.strptime(match[1], "%Y%m%dT%H%M%S%fZ").replace(tzinfo=timezone.utc).timestamp()
        except ValueError:
            pass
    return None


class ArchiveVolume:
    """Keep external IO relative to the mounted directory, including on eject."""

    def __init__(self, volume, mount, identity, descriptor):
        self.volume = volume
        self.mount = mount
        self.identity = identity
        self.fd = descriptor

    def confirm(self):
        current = self.mount.lstat()
        if ((current.st_dev, current.st_ino) != self.identity or self.volume() != self.mount):
            raise OSError("外置备份盘的挂载状态已变化")

    def state(self, name):
        return _state(os.stat(name, dir_fd=self.fd, follow_symlinks=False))

    def read(self, name):
        self.state(name)
        return os.fdopen(os.open(name, READ_FLAGS | os.O_NONBLOCK, dir_fd=self.fd), "rb")

    def publish(self, name, write, expected=None):
        # The pending name is private to this installation's single worker.
        pending = "." + name + ".pending"
        self.remove(pending)
        try:
            fd = os.open(pending, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=self.fd)
            with os.fdopen(fd, "wb") as stream:
                write(stream)
                stream.flush()
                os.fsync(stream.fileno())
            if expected:
                with self.read(pending) as stream:
                    if _digest(stream) != expected:
                        raise OSError("外盘备份 SHA-256 不一致")
            # No replacement of an existing snapshot, even with the same name.
            os.link(pending, name, src_dir_fd=self.fd, dst_dir_fd=self.fd, follow_symlinks=False)
        finally:
            self.remove(pending)
        os.fsync(self.fd)

    def remove(self, name):
        try:
            os.unlink(name, dir_fd=self.fd)
        except FileNotFoundError:
            pass

    @contextmanager
    def subdirectory(self, name, *, create=True):
        if not re.fullmatch(r"[a-z0-9_-]+", name):
            raise ValueError("外盘归档子目录无效")
        if create:
            try:
                os.mkdir(name, mode=0o700, dir_fd=self.fd)
            except FileExistsError:
                pass
            else:
                os.fsync(self.fd)
        fd = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=self.fd)
        try:
            if os.fstat(fd).st_dev != self.identity[0]:
                raise OSError("增量备份目录与登记外盘不一致")
            yield ArchiveVolume(self.volume, self.mount, self.identity, fd)
        finally:
            os.close(fd)


def _mirror_file(archive, name, checksum, write):
    try:
        with archive.read(name) as source:
            if _digest(source) != checksum:
                raise OSError("外盘增量对象校验失败")
    except FileNotFoundError:
        archive.publish(name, write, expected=checksum)


class AutomaticBackups:
    def __init__(self, local=AUTOMATIC_BACKUP_DIR, *, volume_uuid=None, directory="MathBank/automatic-backups",
                 instance=None, volume_provider=mounted_volume, clock=time.time,
                 incremental_store=INCREMENTAL_BACKUP_DIR):
        self.local = Path(local)
        self.incremental_store = Path(incremental_store)
        self.volume_uuid = str(uuid.UUID(volume_uuid)) if volume_uuid else None
        relative = Path(directory)
        if relative.is_absolute() or not relative.parts or ".." in relative.parts:
            raise ValueError("外置备份目录必须是盘内相对路径")
        self.directory = relative / (instance or "local")
        self.volume_provider = volume_provider
        self.clock = clock
        self.stop = threading.Event()
        self._work = threading.Lock()
        self._full_failures = 0
        self._full_retry_at = 0
        self.local_cache = {}
        self.remote_cache = {}
        self.last_error = None
        self.incremental_error = None
        self.local_recovery_ready = False
        self._next_prune = {}
        self._pending_external = ()
        self._weekly_times = ()

    @classmethod
    def from_environment(cls):
        volume = os.environ.get("MATHBANK_AUTO_BACKUP_VOLUME_UUID", "").strip()
        if not volume or os.name != "posix" or not Path("/usr/sbin/diskutil").is_file():
            return cls()
        try:
            uuid.UUID(volume)
            if AUTOMATIC_BACKUP_ID.is_symlink():
                raise OSError("自动备份标识不能是符号链接")
            try:
                instance = uuid.UUID(AUTOMATIC_BACKUP_ID.read_text(encoding="ascii").strip()).hex
            except FileNotFoundError:
                instance = uuid.uuid4().hex
                write_private_text_atomic(AUTOMATIC_BACKUP_ID, instance + "\n")
            return cls(volume_uuid=volume, instance=instance,
                       directory=os.environ.get("MATHBANK_AUTO_BACKUP_DIRECTORY", "").strip()
                       or "MathBank/automatic-backups")
        except (OSError, ValueError):
            print("[Auto Backup] 外置备份配置无效，本机备份继续启用。")
            return cls()

    @contextmanager
    def external(self):
        if not self.volume_uuid:
            yield None
            return
        def resolve():
            mount = self.volume_provider(self.volume_uuid)
            return Path(mount) if mount else None
        mount = resolve()
        if mount is None:
            yield None
            return
        info = mount.lstat()
        identity = info.st_dev, info.st_ino
        target = _safe_path(mount, self.directory)
        _mkdir_on_volume(mount, target, identity)
        descriptor = os.open(target, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            if os.fstat(descriptor).st_dev != info.st_dev or not os.path.samestat(os.fstat(descriptor), target.lstat()):
                raise OSError("外置备份目录的磁盘标识已变化")
            backup = ArchiveVolume(resolve, mount, identity, descriptor)
            backup.confirm()
            yield backup
        finally:
            os.close(descriptor)

    def _local_snapshots(self):
        selected = {}
        for path in self.local.iterdir():
            if _snapshot_time(path.name) is None:
                continue
            try:
                original = _state(path.lstat())
                prior = self.local_cache.get(path.name)
                if prior and prior[0] == original:
                    sha = prior[1]
                else:
                    manifest = verify_full_backup(path)
                    if manifest.get("assets_complete") is False:
                        continue
                    with os.fdopen(os.open(path, READ_FLAGS), "rb") as stream:
                        sha = _digest(stream)
                    if _state(path.lstat()) != original:
                        continue
                selected[path.name] = original, sha
            except (OSError, ValueError, RuntimeError, sqlite3.Error, BadZipFile):
                continue
        self.local_cache = selected.copy()
        return selected

    def _remote_snapshots(self, archive):
        selected = {}
        for name in os.listdir(archive.fd):
            if name.startswith(".") and name.endswith(".pending"):
                pending_zip = name[1:-8].removesuffix(".sha256")
                if _snapshot_time(pending_zip) is not None:
                    archive.remove(name)
                continue
            if _snapshot_time(name) is None:
                continue
            try:
                original = archive.state(name)
                with archive.read(name + ".sha256") as stream:
                    sha = stream.read(66).decode("ascii").strip()
                if not re.fullmatch(r"[a-f0-9]{64}", sha):
                    continue
                record = original, sha
                if self.remote_cache.get(name) != record:
                    with archive.read(name) as stream:
                        if _digest(stream) != sha or _state(os.fstat(stream.fileno())) != original:
                            continue
                selected[name] = record
            except (OSError, ValueError):
                continue
        self.remote_cache = selected.copy()
        return selected

    def _transfer(self, archive, name, record, remote):
        path = self.local / name
        original, sha = record
        if remote:
            if remote[1] != sha or archive.state(name) != remote[0]:
                raise OSError("外盘有不同内容的同名备份")
        else:
            try:
                remote_state = archive.state(name)
            except FileNotFoundError:
                def copy(stream):
                    with os.fdopen(os.open(path, READ_FLAGS), "rb") as source:
                        if _state(os.fstat(source.fileno())) != original:
                            raise OSError("内盘备份已变化")
                        shutil.copyfileobj(source, stream, 1024 * 1024)
                archive.publish(name, copy, expected=sha)
                remote_state = archive.state(name)
            else:
                # Resume a copy interrupted after publishing the ZIP but before its receipt.
                with archive.read(name) as existing:
                    if _digest(existing) != sha or _state(os.fstat(existing.fileno())) != remote_state:
                        raise OSError("外盘有不同内容的同名备份")
            receipt = name + ".sha256"
            archive.remove(receipt)
            archive.publish(receipt, lambda stream: stream.write((sha + "\n").encode("ascii")))
            remote = remote_state, sha
        archive.confirm()
        os.fsync(archive.fd)
        if archive.state(name) != remote[0] or _state(path.lstat()) != original:
            raise OSError("备份在校验后发生变化，已保留本机副本")
        path.unlink()
        print(f"[Auto Backup] 已校验并迁出 {name}")
        return remote

    def _prune_local(self, local, keep):
        for name in set(local) - keep:
            path = self.local / name
            if _state(path.lstat()) == local[name][0]:
                path.unlink()

    def _rotate(self, archive, local, remote):
        cutoff = self.clock() - WINDOW
        recent = [name for name in local.keys() | remote.keys() if _snapshot_time(name) >= cutoff]
        keep = set(sorted(recent, reverse=True)[:RETENTION])
        if not keep:
            return  # Never drop the last verified full archive on a failed replacement.
        if archive:
            for name in sorted(keep & local.keys(), reverse=True):
                if self.stop.is_set():
                    return
                remote[name] = self._transfer(archive, name, local[name], remote.get(name))
                del local[name]
            os.fsync(archive.fd)
            archive.confirm()
            if any(archive.state(name) != remote[name][0] for name in keep):
                raise OSError("保留的外盘备份已变化，暂停轮转")
            for name in set(remote) - keep:
                if archive.state(name) == remote[name][0]:
                    archive.remove(name)
                    archive.remove(name + ".sha256")
            os.fsync(archive.fd)
            self.remote_cache = {name: remote[name] for name in keep}
        if not self.stop.is_set():
            self._prune_local(local, keep)
        return keep

    def _mirror_incremental(self, archive, name):
        with repository_access(self.incremental_store, reading=True):
            return self._copy_point(archive, name)

    def _copy_point(self, archive, name):
        snapshot = _safe_path(self.incremental_store, f"snapshots/{name}")
        with _read_regular(snapshot) as source:
            manifest, blocks = read_incremental_snapshot(snapshot)
            encoded = source.read()
        if manifest.get("assets_complete") is False:
            raise ValueError("每日增量恢复点缺少图片")
        block_ids = sorted({digest for digest, _ in blocks.objects(manifest["files"])})
        with archive.subdirectory("incremental") as remote, repository_access(remote.fd):
            with remote.subdirectory("objects") as objects:
                for prefix, digests in itertools.groupby(block_ids, key=lambda digest: digest[:2]):
                    if self.stop.is_set():
                        return False
                    with objects.subdirectory(prefix) as bucket:
                        for digest in digests:
                            backup_checkpoint()
                            def copy(stream):
                                with _read_regular(_object_path(self.incremental_store, digest)) as source:
                                    block = source.read(BLOCK_BYTES + 1)
                                if not 0 < len(block) <= BLOCK_BYTES or hashlib.sha256(block).hexdigest() != digest:
                                    raise OSError("本机增量块校验失败")
                                stream.write(block)

                            _mirror_file(bucket, digest, digest, copy)
            archive.confirm()
            with remote.subdirectory("snapshots") as snapshots:
                checksum = hashlib.sha256(encoded).hexdigest()
                _mirror_file(snapshots, name, checksum, lambda stream: stream.write(encoded))
            archive.confirm()
        return True

    def _run_incremental(self, archive):
        checkpoint = _safe_path(self.local, DAILY_CHECKPOINT)
        if checkpoint.is_file():
            with _read_regular(checkpoint) as source:
                state = json.load(source)
            if (type(state["captured_at"]) not in (int, float)
                    or not INCREMENTAL_SNAPSHOT_NAME.fullmatch(state["snapshot"])
                    or not isinstance(state["pending_external"], list)
                    or any(not INCREMENTAL_SNAPSHOT_NAME.fullmatch(name) for name in state["pending_external"])):
                raise ValueError("每日增量备份回执无效")
        else:
            state = {"captured_at": 0, "snapshot": None, "pending_external": []}
        local_snapshot = (_safe_path(self.incremental_store, f"snapshots/{state['snapshot']}")
                          if state["snapshot"] else None)
        now = self.clock()
        cutoff = now - WINDOW
        if (not (local_snapshot and local_snapshot.is_file())
                or calendar_day(state["captured_at"]) != calendar_day(now)
                or calendar_day(snapshot_time(state["snapshot"])) != calendar_day(now)):
            receipt = create_incremental_backup(store=self.incremental_store, daily=True, clock=self.clock)
            name = Path(receipt["snapshot"]).name
            if snapshot_time(name) < cutoff:
                raise ValueError("增量备份未生成最近 30 天内的恢复点")
            state.update(captured_at=self.clock(), snapshot=name, receipt=receipt)
            if self.volume_uuid and name not in state["pending_external"]:
                state["pending_external"].append(name)
            write_private_text_atomic(checkpoint, json.dumps(state, ensure_ascii=False))
            print(f"[Auto Backup] 已验证每日增量恢复点: {name}，新增对象 {receipt['stored_bytes']} 字节")
        self.local_recovery_ready = True
        # Do not request a copy of a retired snapshot after a long disconnect.
        eligible = retention_set(state["pending_external"], current=state["snapshot"],
                                 now=now, weekly=self._weekly_times)
        recent = [name for name in state["pending_external"] if name in eligible]
        if recent != state["pending_external"]:
            state["pending_external"] = recent
            write_private_text_atomic(checkpoint, json.dumps(state, ensure_ascii=False))
        self._pending_external = tuple(recent)
        if archive:
            for name in tuple(state["pending_external"]):
                if self.stop.is_set() or not self._mirror_incremental(archive, name):
                    return
                state["pending_external"].remove(name)
                state["last_mirrored"] = name
                write_private_text_atomic(checkpoint, json.dumps(state, ensure_ascii=False))
                print(f"[Auto Backup] 已验证外盘增量恢复点: {name}")
        self._pending_external = tuple(state["pending_external"])
        return state["snapshot"]

    def _prune_points(self, current, archive, local, remote, keep):
        """Count verified ZIPs only while their original files are accessible."""
        now = self.clock()
        self._weekly_times = tuple(_snapshot_time(name) for name in keep)

        def confirm():
            if archive:
                archive.confirm()
            for name in keep:
                if archive and name in remote:
                    if archive.state(name) != remote[name][0]:
                        raise OSError("外盘周备份已变化")
                elif _state((self.local / name).lstat()) != local[name][0]:
                    raise OSError("本机周备份已变化")

        if self._pending_external:
            eligible = retention_set(self._pending_external, current=current,
                                     now=now, weekly=self._weekly_times)
            pending = [name for name in self._pending_external if name in eligible]
            if len(pending) != len(self._pending_external):
                checkpoint = _safe_path(self.local, DAILY_CHECKPOINT)
                with _read_regular(checkpoint) as source:
                    state = json.load(source)
                state["pending_external"] = pending
                write_private_text_atomic(checkpoint, json.dumps(state, ensure_ascii=False))
                self._pending_external = tuple(pending)

        for where in ("本机", "外盘"):
            if self.stop.is_set() or now < self._next_prune.get(where, 0):
                continue
            try:
                if where == "本机":
                    removed, blocks = prune_incremental(
                        self.incremental_store, current=current, cutoff=now - WINDOW,
                        protected=self._pending_external, weekly=self._weekly_times, confirm=confirm)
                elif archive:
                    with archive.subdirectory("incremental", create=False) as repository:
                        removed, blocks = prune_incremental(
                            repository.fd, current=current, cutoff=now - WINDOW,
                            weekly=self._weekly_times, confirm=confirm)
                else:
                    continue
            except (OSError, RuntimeError, ValueError, TypeError, KeyError, AttributeError,
                    EOFError, CompressionError, RecursionError) as exc:
                self._next_prune[where] = now + 3600
                print(f"[Auto Backup] {where}增量清理暂停（{type(exc).__name__}），稍后重试。")
            else:
                if removed:
                    # A change of calendar day must not leave an eleventh point.
                    self._next_prune[where] = 0
                    print(f"[Auto Backup] {where}已清理 {removed} 个轮转恢复点、{blocks} 个独占块。")

    def run_once(self):
        with self._work, background_backup(self.stop):
            try:
                return self._run_once()
            except BackupStopped:
                return False

    def close(self):
        # Let temporary ZIPs, SQLite snapshots and .pending files unwind
        # before the service releases its single-instance lock.
        self.stop.set()
        with self._work:
            pass

    def _run_once(self):
        if self.stop.is_set():
            return False
        self.local_recovery_ready = False
        self.local.mkdir(parents=True, exist_ok=True, mode=0o700)
        if self.local.resolve() != self.local.absolute():
            raise OSError("自动备份目录不能是符号链接")
        local = self._local_snapshots()
        errors = (OSError, RuntimeError, ValueError)
        with ExitStack() as stack:
            try:
                archive = stack.enter_context(self.external())
                remote = self._remote_snapshots(archive) if archive else {}
            except errors as exc:
                self._report_external_error(exc)
                archive, remote = None, {}
            current = None
            self._weekly_times = tuple(_snapshot_time(name) for name in local.keys() | remote.keys())
            try:
                current = self._run_incremental(archive)
            except (OSError, RuntimeError, ValueError, TypeError, KeyError, EOFError, sqlite3.Error, CompressionError) as exc:
                error = type(exc).__name__
                if self.incremental_error != error:
                    self.incremental_error = error
                    print(f"[Auto Backup] 每日增量恢复点未完成（{error}），将在后台重试。")
            else:
                self.incremental_error = None
            # A faulty weekly archive must not keep compressing the whole
            # library every minute. Daily recovery and mirroring still run.
            recent = max(self._weekly_times, default=0)
            promotion = self._weekly_source(recent) if current else None
            if promotion or (not current and not self.local_recovery_ready and self.clock() - recent >= FULL_INTERVAL):
                if self.clock() < self._full_retry_at:
                    return False
                try:
                    if self.stop.is_set():
                        return False
                    if promotion:
                        self._promote_weekly(local, promotion)
                    else:
                        # Emergency fallback if the incremental store is unavailable.
                        self._create_full(local)
                except BackupStopped:
                    raise
                except Exception:
                    self._full_failures = min(5, self._full_failures + 1)
                    delay = min(3600, 300 * 2 ** (self._full_failures - 1))
                    self._full_retry_at = self.clock() + delay
                    print(f"[Auto Backup] 完整备份将在 {delay // 60} 分钟后重试，保留已有恢复点。")
                    raise
            self._full_failures = 0
            self._full_retry_at = 0
            if self.stop.is_set():
                return False
            try:
                keep = self._rotate(archive, local, remote)
            except errors as exc:
                if not archive:
                    raise
                self._report_external_error(exc)
                self._rotate(None, self._local_snapshots(), {})
            else:
                if archive or not self.volume_uuid:
                    self.last_error = None
                if current and self.local_recovery_ready:
                    self._prune_points(current, archive, local, remote, keep or set())
        return self.local_recovery_ready

    def _report_external_error(self, exc):
        error = type(exc).__name__
        if self.last_error != error:
            self.last_error = error
            print(f"[Auto Backup] 外置备份暂不可用，保留本机副本（{error}）。")

    def _weekly_source(self, recent):
        """Promote a point leaving the daily window without rereading the live bank."""
        now = self.clock()
        today = calendar_day(now)
        if recent and (today - calendar_day(recent)).days < DAILY_SLOTS + 7:
            return None
        for name in list_incremental_backups(self.incremental_store):
            published = snapshot_time(name)
            if published < now - WINDOW:
                break
            date = calendar_day(published)
            if (today - date).days >= DAILY_SLOTS:
                if not recent or (date - calendar_day(recent)).days >= 7:
                    return name
                break
        return None

    def _promote_weekly(self, local, source):
        stamp = source.split("-")[1]
        path = self.local / f"mathbank-backup-{stamp}.zip"
        materialize_incremental_backup(source, path, store=self.incremental_store, require_complete=True)
        self._record_full(local, path)

    def _create_full(self, local):
        path = create_full_backup(output_dir=self.local, retention=None)
        self._record_full(local, path)

    def _record_full(self, local, path):
        original = _state(path.lstat())
        with os.fdopen(os.open(path, READ_FLAGS), "rb") as stream:
            sha = _digest(stream)
        if _state(path.lstat()) != original:
            raise OSError("新备份在验证后发生变化")
        local[path.name] = self.local_cache[path.name] = original, sha
        print(f"[Auto Backup] 已创建并验证定期完整备份: {path.name}")

    def poll(self):
        while not self.stop.wait(60):
            try:
                self.run_once()
            except Exception as exc:
                error = type(exc).__name__
                if self.last_error != error:
                    self.last_error = error
                    print(f"[Auto Backup] 定期完整备份未完成（{error}），将在后台重试。")
