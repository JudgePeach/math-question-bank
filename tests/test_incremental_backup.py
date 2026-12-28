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
    from mathbank import incremental_backup as inc

    class ControlledClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls.fromtimestamp(clock[0], tz)

    monkeypatch.setattr(inc, "datetime", ControlledClock)
    monkeypatch.setattr(automatic, "create_full_backup",
                        lambda **kw: pytest.fail("weekly ZIP must use the actual historical point"))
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
    assert not list(local.glob("*.zip"))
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
    assert not list(archive_dir.glob("*.zip"))

    clock[0] = start + automatic.FULL_INTERVAL
    worker.run_once()
    weekly, = archive_dir.glob("*.zip")
    assert verify_full_backup(weekly)["database"]["row_counts"]["questions"] == 4999
    with ZipFile(weekly) as package:
        restored = tmp / "weekly.db"
        restored.write_bytes(package.read(DATABASE_MEMBER))
    with closing(sqlite3.connect(restored)) as db:
        assert db.execute("SELECT content FROM questions WHERE id=1").fetchone() == ("old stem",)
    assert before["snapshot"] not in list_incremental_backups(snapshot_store)
    assert latest["snapshot"] in list_incremental_backups(snapshot_store)
    assert before["snapshot"] not in list_incremental_backups(store)
    assert json.loads(checkpoint.read_text())["pending_external"] == []


def _many_figures(options):
    names = [f"figure-{i}.png" for i in range(160)]
    for name in names:
        (options["uploads_dir"] / name).write_bytes(name.encode())
    (options["uploads_dir"] / names[0]).write_bytes(b"X" * (BLOCK_BYTES + 1))
    with closing(sqlite3.connect(options["database_path"])) as db, db:
        db.execute("UPDATE questions SET image_paths=? WHERE id=1",
                   (json.dumps(["/static/uploads/" + name for name in names]),))
    return names


@pytest.mark.parametrize("size", [512, 4096, 8192, 65536])
def test_sparse_page_changes_and_independent_restore_after_shrink(input_library, size):
    from mathbank import incremental_backup as inc
    tmp, opts, output = input_library
    store = tmp / "points"
    with closing(sqlite3.connect(opts["database_path"])) as db:
        db.execute(f"PRAGMA page_size={size}")
        db.execute("VACUUM")
        assert db.execute("PRAGMA page_size").fetchone()[0] == size
    base = create_incremental_backup(store=store, **opts)
    with closing(sqlite3.connect(opts["database_path"])) as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("UPDATE questions SET content='new stem' WHERE id=1")
        db.commit()
        second = create_incremental_backup(store=store, **opts)
        db.execute("DELETE FROM questions WHERE id>15")
        db.commit()
        db.execute("VACUUM")
        third = create_incremental_backup(store=store, **opts)
    assert 0 < second["written_bytes"] <= size * 4
    old, point, small = [Path(r["snapshot"]) for r in (base, second, third)]
    _, before = inc.read_incremental_snapshot(old)
    _, after = inc.read_incremental_snapshot(point)
    assert after.pages["size"] == size
    assert set(after[DATABASE_MEMBER]) & set(before[DATABASE_MEMBER])
    old.unlink()
    for root, expected in [(point, 4999), (small, 15)]:
        dest = output / (root.name + ".zip")
        materialize_incremental_backup(root.name, dest, store=store)
        with ZipFile(dest) as z:
            path = tmp / "check.db"
            path.write_bytes(z.read(DATABASE_MEMBER))
        with closing(sqlite3.connect(path)) as check:
            assert check.execute("PRAGMA integrity_check").fetchone() == ("ok",)
            assert check.execute("SELECT count(*) FROM questions").fetchone() == (expected,)
            assert check.execute("SELECT content FROM questions WHERE id = 1").fetchone() == ("new stem",)


def test_shared_catalog_mirrors_and_restores_multiblock_images(input_library):
    from mathbank import incremental_backup as inc, automatic_backup as auto
    tmp, opts, _ = input_library
    store = tmp / "points"
    names = _many_figures(opts)
    first = Path(create_incremental_backup(store=store, **opts)["snapshot"])
    with closing(sqlite3.connect(opts["database_path"])) as db, db:
        db.execute("UPDATE questions SET content='revised' WHERE id=2")
    second = Path(create_incremental_backup(store=store, **opts)["snapshot"])
    (opts["uploads_dir"] / names[3]).write_bytes(b"new")
    third = Path(create_incremental_backup(store=store, **opts)["snapshot"])
    roots = [json.loads(gzip.decompress(p.read_bytes())) for p in (first, second, third)]
    a, b, c = roots
    assert a["version"] == 2 and a["catalog"] == b["catalog"]
    assert "referenced_uploads" not in a["full_manifest"]["database"]
    assert not any(k.startswith("uploads/") for k in a["blocks"])
    assert sum(x != y for x, y in zip(b["catalog"], c["catalog"])) == 1
    assert verify_full_backup(third)["upload_file_count"] == len(names)
    if os.name == "posix":
        disk = tmp / "disk"
        disk.mkdir()
        worker = auto.AutomaticBackups(tmp / "automatic", volume_uuid="11111111-2222-4333-8444-555555555555",
                                       incremental_store=store, volume_provider=lambda _: disk)
        with worker.external() as archive:
            assert worker._mirror_incremental(archive, third.name)
        remote = disk / worker.directory / "incremental" / "snapshots" / third.name
        assert verify_full_backup(remote)["files"] == inc.read_incremental_snapshot(third)[0]["files"]


@pytest.mark.parametrize("target", ["page", "catalog", "overlap", "overflow", "missing_page"])
def test_v2_corrupt_pack_map_or_catalog_cannot_install(input_library, target):
    from mathbank import incremental_backup as inc
    from mathbank.backup import restore_full_backup
    from hashlib import sha256
    import zlib
    tmp, opts, output = input_library
    store = tmp / "points"
    _many_figures(opts)
    point = Path(create_incremental_backup(store=store, **opts)["snapshot"])
    root = json.loads(gzip.decompress(point.read_bytes()))
    ref = root["pages"]["packs"][0]
    if target in ("page", "catalog"):
        key = ref[0] if target == "page" else root["catalog"][0][0][0]
        obj = inc._object_path(store, key)
        obj.write_bytes(b"!" * obj.stat().st_size)
    else:
        if target == "missing_page":
            ref[-1] -= 1
        else:
            raw = bytearray(zlib.decompress(inc._object_path(store, ref[0]).read_bytes()))
            if target == "overlap":
                raw[:4] = (1).to_bytes(4, "big")
            else:
                raw.extend(b"extra")
            data = zlib.compress(raw)
            ref[0], ref[1] = sha256(data).hexdigest(), len(data)
            inc._put_block(store, ref[0], data)
        point.write_bytes(gzip.compress(json.dumps(root).encode()))
    original = opts["database_path"].read_bytes()
    with pytest.raises((ValueError, RuntimeError)):
        restore_full_backup(point, **opts, safety_backup_dir=output, runtime_lock_path=tmp / "lock")
    assert opts["database_path"].read_bytes() == original
    assert not list(output.iterdir())


def test_plain_and_gzip_v1_interoperate_with_v2(input_library):
    import hashlib
    from mathbank import incremental_backup as inc
    tmp, opts, output = input_library
    store = tmp / "points"
    zip_file = create_full_backup(output_dir=output, retention=None, **opts)
    with ZipFile(zip_file) as z:
        manifest = json.loads(z.read("manifest.json"))
        chains = {}
        for name in manifest["files"]:
            data = z.read(name)
            chains[name] = []
            for pos in range(0, len(data), BLOCK_BYTES):
                block = data[pos:pos + BLOCK_BYTES]
                digest = hashlib.sha256(block).hexdigest()
                dest = inc._object_path(store, digest)
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(block)
                chains[name].append(digest)
    (store / "snapshots").mkdir()
    record = json.dumps({"format": inc.SNAPSHOT_FORMAT, "version": 1, "block_bytes": BLOCK_BYTES,
                         "blocks": chains, "full_manifest": manifest}).encode()
    for ext in ("json", "json.gz"):
        path = store / "snapshots" / ("snapshot-20250101T000000000000Z-abcdef00." + ext)
        path.write_bytes(gzip.compress(record) if ext.endswith("gz") else record)
        assert verify_full_backup(path)["files"] == manifest["files"]
    current = Path(create_incremental_backup(store=store, **opts)["snapshot"])
    assert inc.read_incremental_snapshot(current)[1].pages
    assert verify_full_backup(current)["files"] == manifest["files"]
