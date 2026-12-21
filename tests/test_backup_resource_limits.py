"""Backup capacity, cancellation, pacing and transparent block compatibility."""
import hashlib
from io import BytesIO
import json
import os
from pathlib import Path
import subprocess
import threading
from types import SimpleNamespace
from zipfile import ZipFile

import pytest

import mathbank.automatic_backup as auto
import mathbank.backup as backup
import mathbank.incremental_backup as inc


def test_large_manifest_budget_tracks_verified_members_and_stays_bounded(tmp_path):
    names = [f"uploads/fixture-{i:05d}-{'a' * 34}.png" for i in range(41935)]
    files = {name: {"size": 10, "sha256": "1" * 64} for name in names}
    manifest = {"database": {"referenced_uploads": names}, "files": files}
    current = backup._encode_manifest(manifest)
    old = json.dumps(manifest, ensure_ascii=False, indent=2).encode()
    assert backup.MAX_MANIFEST_BYTES < len(current) < len(old) <= backup._manifest_limit(files)
    assert json.loads(current) == manifest
    assert backup._manifest_limit(["a" * 1000] * 100000) == 32 * 1024**2
    assert backup._manifest_limit(["database/bank.db"]) == 8 * 1024**2
    path = tmp_path / "limited.zip"
    with ZipFile(path, "w") as z:
        z.writestr("manifest.json", b" " * (backup.MAX_MANIFEST_BYTES + 1))
    with ZipFile(path) as z, pytest.raises(RuntimeError, match="备份成员超过读取上限"):
        backup._validated_manifest(z)


def test_automatic_work_is_paced_and_manual_reads_are_unaffected(monkeypatch):
    waits = []
    event = SimpleNamespace(is_set=lambda: False, wait=lambda pause: waits.append(pause))
    cpu = [0.0]
    wall = [0.0]
    monkeypatch.setattr(backup, "time", SimpleNamespace(
        thread_time=lambda: cpu[0], monotonic=lambda: wall[0]))
    with backup.background_backup(event):
        cpu[0] = wall[0] = .02
        backup.backup_checkpoint()
        assert waits == [pytest.approx(.02)]
        cpu[0] += .02
        wall[0] += .3
        backup.backup_checkpoint()
        assert len(waits) == 1
    cpu[0] += 1
    backup.backup_checkpoint()
    assert len(waits) == 1


def test_close_unwinds_staging_and_preserves_previous_zip(tmp_path, monkeypatch):
    worker = auto.AutomaticBackups(local=tmp_path)
    ready = threading.Event()
    def write(*, output_dir, retention):
        path = output_dir / "mathbank-backup-20260101T000000000000Z.zip"
        with backup._atomic_backup_zip(path) as archive:
            archive.writestr("staging", b"not ready")
            ready.set()
            worker.stop.wait(5)
        return path
    prior = tmp_path / "manual.zip"
    prior.write_bytes(b"old")
    monkeypatch.setattr(worker, "_run_incremental", lambda archive: None)
    monkeypatch.setattr(auto, "create_full_backup", write)
    result = []
    th = threading.Thread(target=lambda: result.append(worker.run_once()))
    th.start()
    assert ready.wait(5)
    worker.close()
    th.join(5)
    assert not th.is_alive() and result == [False]
    assert list(tmp_path.iterdir()) == [prior] and prior.read_bytes() == b"old"
    assert not worker.run_once()


def test_full_retry_backoff_does_not_block_daily_recovery(tmp_path, monkeypatch):
    now = [1800000000]
    worker = auto.AutomaticBackups(local=tmp_path, clock=lambda: now[0])
    daily, full = [], []
    monkeypatch.setattr(worker, "_run_incremental", lambda _disk: daily.append(now[0]))
    def fail(**_kwargs):
        full.append(now[0])
        raise OSError("not ready")
    monkeypatch.setattr(auto, "create_full_backup", fail)
    for delay in [300,600,1200,2400,3600,3600]:
        with pytest.raises(OSError):
            worker.run_once()
        now[0] += delay - 1
        assert not worker.run_once()
        now[0] += 1
    assert len(daily) == 12 and len(full) == 6
    monkeypatch.setattr(worker, "_create_full", lambda _local: None)
    worker.run_once()
    assert worker._full_failures == 0 and worker._full_retry_at == 0


@pytest.mark.parametrize("mode", ["system", "missing", "unsupported", "damaged"])
def test_transparent_chunks_verify_plaintext_and_fall_back(tmp_path, monkeypatch, mode):
    root = tmp_path.resolve() / "repo"
    block = b"abc12345" * (inc.BLOCK_BYTES // 8)
    data = block * 3 + b"end"
    if mode == "missing":
        monkeypatch.setattr(inc, "_can_compress", lambda: False)
    elif mode in ("unsupported", "damaged"):
        monkeypatch.setattr(inc, "_can_compress", lambda: True)
        def unsupported(*args, **kw):
            if mode == "unsupported":
                raise subprocess.CalledProcessError(1, "ditto")
            src, dest = map(Path, args[0][-2:])
            dest.mkdir()
            for path in src.iterdir():
                (dest / path.name).write_bytes(b"x" * path.stat().st_size)
        monkeypatch.setattr(inc.subprocess, "run", unsupported)
    writer = inc._SnapshotWriter(root)
    writer.add(inc.DATABASE_MEMBER, BytesIO(data))
    assert writer.written_blocks == 2
    pieces = writer.blocks[inc.DATABASE_MEMBER]
    assert len(pieces)==4 and pieces[0] == hashlib.sha256(block).hexdigest()
    assert b"".join(inc._object_path(root,h).read_bytes() for h in pieces) == data
    assert not list(root.glob(".pack-*"))
    path = inc._object_path(root, pieces[0])
    old = path.stat()
    repeat = inc._SnapshotWriter(root)
    repeat.add(inc.DATABASE_MEMBER, BytesIO(data))
    assert repeat.written_blocks == 0 and os.path.samestat(old,path.stat())
    path.write_bytes(b"damaged")
    with pytest.raises(RuntimeError, match="已保存增量块校验失败"):
        repeat.add("uploads/test.png", BytesIO(block))
