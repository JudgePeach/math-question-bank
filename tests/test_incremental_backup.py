from contextlib import closing
import gzip
import json
import os
from pathlib import Path
import sqlite3
from zipfile import ZipFile

import pytest

from mathbank.backup import create_full_backup, verify_full_backup
from mathbank.incremental_backup import (
    BLOCK_BYTES,
    DATABASE_MEMBER,
    create_incremental_backup,
    list_incremental_backups,
    materialize_incremental_backup,
    seed_incremental_backup,
)


@pytest.fixture
def input_library(tmp_path, monkeypatch):
    monkeypatch.setattr("mathbank.tiered_storage.get_storage", lambda: None)
    monkeypatch.setattr("mathbank.incremental_backup.get_storage", lambda: None)
    tmp_path = tmp_path.resolve()
    uploads = tmp_path / "images"
    uploads.mkdir()
    (uploads / "carry.jpg").write_bytes(b"old-image")
    (uploads / "unused.jpg").write_bytes(b"later-unreferenced")
    db_path = tmp_path / "bank.db"
    with closing(sqlite3.connect(db_path)) as db, db:
        db.executescript("""
            PRAGMA user_version=1;
            CREATE TABLE questions (
                id INTEGER PRIMARY KEY, content TEXT NOT NULL,
                answer_markdown TEXT, image_paths TEXT
            );
            CREATE TABLE question_curriculums (id INTEGER PRIMARY KEY);
            CREATE TABLE papers (id INTEGER PRIMARY KEY);
            CREATE TABLE paper_questions (id INTEGER PRIMARY KEY);
        """)
        db.execute("INSERT INTO questions VALUES(1,'old stem','old answer',?)",
                   (json.dumps(["/static/uploads/carry.jpg", "/static/uploads/unused.jpg"]),))
        db.executemany("INSERT INTO questions VALUES(?, ?, NULL, '[]')",
                       ((i, f"question-{i}-" + ("example" * 100)) for i in range(2, 5000)))
    output = tmp_path / "archives"
    output.mkdir()
    params = {"database_path": db_path, "uploads_dir": uploads,
              "metadata_path": tmp_path / "custom_metadata.json"}
    return tmp_path, params, output


def test_seed_no_changes_and_increment_restore(input_library):
    tmp, options, output = input_library
    archive = create_full_backup(output_dir=output, retention=None, **options)
    store = tmp / "incremental"
    baseline = seed_incremental_backup(archive, store=store)
    assert baseline["written_bytes"] > 3 * BLOCK_BYTES
    same = create_incremental_backup(store=store, **options)
    assert same["written_bytes"] == same["written_blocks"] == 0
    assert same["snapshot"] == baseline["snapshot"] and same["snapshot_bytes"] == 0

    (options["uploads_dir"] / "carry.jpg").write_bytes(b"updated-image")
    (options["uploads_dir"] / "added.jpg").write_bytes(b"new-image")
    with closing(sqlite3.connect(options["database_path"])) as db, db:
        db.execute("UPDATE questions SET content='edited stem', image_paths=? WHERE id=1",
                   (json.dumps(["/static/uploads/carry.jpg"]),))
        db.execute("INSERT INTO questions VALUES(5000,'added stem', NULL, ?)",
                   (json.dumps(["/static/uploads/added.jpg"]),))
    delta = create_incremental_backup(store=store, **options)
    assert 0 < delta["written_bytes"] < baseline["written_bytes"]
    assert list_incremental_backups(store)[0] == Path(delta["snapshot"]).name
    for receipt, name, count, stem, carried in [
        (baseline, "baseline", 4999, "old stem", b"old-image"),
        (delta, "changed", 5000, "edited stem", b"updated-image"),
    ]:
        rebuilt = materialize_incremental_backup(Path(receipt["snapshot"]).name,
                                                  output / f"{name}.zip", store=store)
        manifest = verify_full_backup(rebuilt)
        assert manifest["database"]["row_counts"]["questions"] == count
        with ZipFile(rebuilt) as package:
            assert package.read("uploads/carry.jpg") == carried
            if name == "changed":
                assert package.read("uploads/added.jpg") == b"new-image"
                assert "uploads/unused.jpg" not in package.namelist()
            else:
                assert package.read("uploads/unused.jpg") == b"later-unreferenced"
            db_file = tmp / f"{name}.db"
            db_file.write_bytes(package.read(DATABASE_MEMBER))
        with closing(sqlite3.connect(db_file)) as restored:
            assert restored.execute("SELECT content FROM questions WHERE id=1").fetchone() == (stem,)
            assert restored.execute("SELECT COUNT(*) FROM questions").fetchone() == (count,)


def test_incomplete_capture_and_damaged_block_do_not_publish(input_library):
    tmp, options, output = input_library
    store = tmp / "incremental"
    receipt = create_incremental_backup(store=store, **options)
    name = Path(receipt["snapshot"]).name
    (options["uploads_dir"] / "carry.jpg").unlink()
    with pytest.raises(FileNotFoundError):
        create_incremental_backup(store=store, **options)
    assert list_incremental_backups(store) == [name]

    with gzip.open(receipt["snapshot"], "rt", encoding="utf-8") as source:
        snapshot = json.load(source)
    digest, = snapshot["blocks"]["uploads/carry.jpg"]
    (store / "objects" / digest[:2] / digest).write_bytes(b"bad-image")
    destination = output / "restore.zip"
    with pytest.raises(RuntimeError, match="增量块校验失败"):
        materialize_incremental_backup(name, destination, store=store)
    assert not destination.exists()


def test_seed_rejects_a_back_up_with_missing_images(input_library):
    tmp, options, output = input_library
    (options["uploads_dir"] / "carry.jpg").unlink()
    incomplete = create_full_backup(output_dir=output, retention=None, allow_missing_uploads=True, **options)
    with pytest.raises(ValueError, match="含缺图"):
        seed_incremental_backup(incomplete, store=tmp / "incremental")


@pytest.mark.parametrize("mirror", [
    pytest.param(False, id="local"),
    pytest.param(True, id="external", marks=pytest.mark.skipif(
        os.name != "posix", reason="External volumes use POSIX directory descriptors",
    )),
])
def test_daily_incremental_and_weekly_full_recovery(input_library, monkeypatch, mirror):
    from datetime import datetime, timezone
    from mathbank import automatic_backup as automatic

    tmp, options, _ = input_library
    volume = tmp / "disk"
    volume.mkdir()
    start = datetime(2026, 11, 27, 2, tzinfo=timezone.utc).timestamp()
    clock = [start]
    mounted = [None]
    created = []

    def create_full(output_dir, retention):
        created.append(clock[0])
        archive = create_full_backup(output_dir=output_dir, retention=retention, **options)
        expected_time = datetime.fromtimestamp(clock[0], timezone.utc)
        return archive.rename(output_dir / f"mathbank-backup-{expected_time:%Y%m%dT%H%M%S%fZ}.zip")

    monkeypatch.setattr(automatic, "create_full_backup", create_full)
    monkeypatch.setattr(automatic, "create_incremental_backup",
                        lambda **kwargs: create_incremental_backup(**options, **kwargs))
    local = tmp / "automatic"
    store = tmp / "incremental"
    volume_uuid = "11111111-2222-4333-8444-555555555555" if mirror else None
    worker = automatic.AutomaticBackups(local, volume_uuid=volume_uuid,
                                        directory="backups", instance="test", incremental_store=store,
                                        clock=lambda: clock[0], volume_provider=lambda _uuid: mounted[0])
    worker.run_once()
    checkpoint = local / automatic.DAILY_CHECKPOINT
    before = json.loads(checkpoint.read_text())
    assert before["pending_external"] == ([before["snapshot"]] if mirror else [])
    assert len(list(local.glob("*.zip"))) == 1
    assert len(list_incremental_backups(store)) == 1
    assert verify_full_backup(store / "snapshots" / before["snapshot"])["upload_file_count"] == 2

    if mirror:
        mounted[0] = volume
        native_publish = automatic.ArchiveVolume.publish

        def disk_failure(archive, name, write, expected=None):
            if name == before["snapshot"]:
                raise OSError("外盘不可写")
            return native_publish(archive, name, write, expected=expected)

        with monkeypatch.context() as context:
            context.setattr(automatic.ArchiveVolume, "publish", disk_failure)
            assert worker.run_once()  # A verified local recovery point survives failed mirroring.
        assert json.loads(checkpoint.read_text())["pending_external"] == before["pending_external"]
        remote = volume / worker.directory
        remote_store = remote / "incremental"
        assert list_incremental_backups(remote_store) == []
        worker.run_once()
        after = json.loads(checkpoint.read_text())
        assert after["pending_external"] == []
        first_remote = remote_store / "snapshots" / before["snapshot"]
        assert first_remote.is_file()
        assert verify_full_backup(first_remote)["database"]["row_counts"]["questions"] == 4999
        archive_dir, snapshot_store = remote, remote_store
    else:
        assert not list(volume.iterdir())
        archive_dir, snapshot_store = local, store

    clock[0] = start + automatic.DAILY_INTERVAL
    with closing(sqlite3.connect(options["database_path"])) as db, db:
        db.execute("UPDATE questions SET content='day two' WHERE id=1")
    worker.run_once()
    worker.run_once()
    assert len(list_incremental_backups(snapshot_store)) == 2
    latest = json.loads(checkpoint.read_text())
    assert latest["snapshot"] != before["snapshot"]
    assert verify_full_backup(snapshot_store / "snapshots" / latest["snapshot"])["database"]["row_counts"]["questions"] == 4999
    assert created == [start]
    assert len(list(archive_dir.glob("*.zip"))) == 1

    clock[0] = start + automatic.FULL_INTERVAL
    worker.run_once()
    assert created == [start, clock[0]]
    assert len(list(archive_dir.glob("*.zip"))) == 2
    assert json.loads(checkpoint.read_text())["pending_external"] == []
