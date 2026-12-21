from datetime import datetime, timezone
import os
from pathlib import Path
from zipfile import BadZipFile

import pytest

from mathbank import automatic_backup as backup


VOLUME = "01234567-89ab-4cde-8111-123456789abc"
NOW = datetime(2026, 11, 20, 12, tzinfo=timezone.utc).timestamp()


def name(hour):
    return f"mathbank-backup-20261120T{hour:02}0000000000Z.zip"


def snapshot(local, hour):
    local.mkdir(parents=True, exist_ok=True)
    path = local / name(hour)
    path.write_bytes(f"verified:{hour}".encode())
    return path


def files(root):
    return sorted(path.name for path in root.glob("*.zip"))


@pytest.fixture(autouse=True)
def fake_verifier(monkeypatch):
    def verify(path):
        if not Path(path).read_bytes().startswith(b"verified:"):
            raise BadZipFile()
        return {}
    monkeypatch.setattr(backup, "verify_full_backup", verify)
    monkeypatch.setattr(backup.AutomaticBackups, "_run_incremental", lambda self, archive: None)



def test_local_rotation_keeps_three_verified_and_ignores_legacy(tmp_path):
    local = tmp_path / "snapshots" / "automatic"
    legacy = snapshot(local.parent, 0)
    for hour in range(1, 6):
        snapshot(local, hour)
    bad = local / name(6)
    bad.write_bytes(b"bad zip")
    backup.AutomaticBackups(local, clock=lambda: NOW).run_once()
    assert files(local) == [name(hour) for hour in (3, 4, 5, 6)]
    assert legacy.is_file() and bad.is_file()


def test_daily_creation_uses_automatic_directory_without_manual_pruning(tmp_path, monkeypatch):
    local = tmp_path / "automatic"
    calls = []

    def create(**kwargs):
        calls.append(kwargs)
        return snapshot(kwargs["output_dir"], 11)

    monkeypatch.setattr(backup, "create_full_backup", create)
    worker = backup.AutomaticBackups(local, clock=lambda: NOW)
    worker.run_once()
    worker.run_once()
    assert calls == [{"output_dir": local, "retention": None}]



@pytest.fixture
def mounted(tmp_path):
    if os.name != "posix":
        pytest.skip("macOS-style mount descriptor simulation")
    local = tmp_path / "automatic"
    drive = tmp_path / "disk"
    drive.mkdir()
    state = {"mounted": None}
    worker = backup.AutomaticBackups(local, volume_uuid=VOLUME, directory="backups", instance="test",
                                    volume_provider=lambda _uuid: state["mounted"], clock=lambda: NOW)
    return worker, local, drive, state


def test_offline_queue_reconnect_and_union_retention(mounted):
    worker, local, drive, state = mounted
    for hour in (1, 2, 3, 4):
        snapshot(local, hour)
    worker.run_once()
    assert files(local) == [name(hour) for hour in (2, 3, 4)]
    assert list(drive.iterdir()) == []
    state["mounted"] = drive
    worker.run_once()
    remote = drive / worker.directory
    assert files(remote) == [name(hour) for hour in (2, 3, 4)]
    assert files(local) == []
    for hour in (2, 3, 4):
        with (remote / name(hour)).open("rb") as stream:
            assert (remote / (name(hour) + ".sha256")).read_text().strip() == backup._digest(stream)
    # An unrelated installation under the same external parent is not rotated.
    foreign = snapshot(remote.parent / "foreign", 0)
    state["mounted"] = None
    snapshot(local, 5)
    worker.run_once()
    assert files(local) == [name(5)]
    state["mounted"] = drive
    worker.run_once()
    assert files(remote) == [name(hour) for hour in (3, 4, 5)]
    assert not (remote / (name(2) + ".sha256")).exists()
    assert foreign.is_file() and not files(local)


def test_bad_readback_preserves_local_and_retries(mounted, monkeypatch):
    worker, local, drive, state = mounted
    original = snapshot(local, 2)
    state["mounted"] = drive
    copyfileobj = backup.shutil.copyfileobj
    monkeypatch.setattr(backup.shutil, "copyfileobj", lambda _src, dst, _length: dst.write(b"bad copy"))
    worker.run_once()
    remote = drive / worker.directory
    assert original.is_file()
    assert not list(remote.iterdir())
    monkeypatch.setattr(backup.shutil, "copyfileobj", copyfileobj)
    worker.run_once()
    assert not original.exists()
    assert files(remote) == [name(2)]


def test_interrupted_publication_backfills_a_receipt_without_overwriting_conflict(mounted):
    worker, local, drive, state = mounted
    original = snapshot(local, 2)
    conflict = snapshot(local, 3)
    remote = drive / worker.directory
    destination = snapshot(remote, 2)
    bad = remote / name(3)
    bad.write_bytes(b"other bytes")
    state["mounted"] = drive
    worker.run_once()
    assert original.is_file() and conflict.is_file() and bad.read_bytes() == b"other bytes"
    bad.unlink()
    worker.run_once()
    assert not original.exists() and not conflict.exists()
    assert destination.is_file() and (remote / (name(2) + ".sha256")).exists()


def test_disconnect_after_publish_keeps_the_internal_copy(mounted, monkeypatch):
    worker, local, drive, state = mounted
    original = snapshot(local, 2)
    state["mounted"] = drive
    publish = backup.ArchiveVolume.publish

    def unplug(archive, filename, write, expected=None):
        publish(archive, filename, write, expected=expected)
        if filename.endswith(".sha256"):
            state["mounted"] = None

    monkeypatch.setattr(backup.ArchiveVolume, "publish", unplug)
    worker.run_once()
    assert original.is_file()
    assert files(drive / worker.directory) == [name(2)]


def test_invalid_configuration_falls_back_and_does_not_write_local_marker(tmp_path, monkeypatch):
    marker = tmp_path / "private-id"
    monkeypatch.setattr(backup, "AUTOMATIC_BACKUP_ID", marker)
    monkeypatch.setenv("MATHBANK_AUTO_BACKUP_VOLUME_UUID", "not-a-uuid")
    assert backup.AutomaticBackups.from_environment().volume_uuid is None
    assert not marker.exists()
