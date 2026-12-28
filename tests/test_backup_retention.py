"""Rolling retention and recoverability, using isolated stores and a simulated clock."""
from datetime import datetime, timezone
import gzip
import json
import os
from pathlib import Path
import shutil

import pytest

from mathbank import automatic_backup as auto
from mathbank import backup_retention as retention
from mathbank import incremental_backup as inc
from mathbank.backup import BackupStopped, create_full_backup, verify_full_backup
from test_incremental_backup import input_library  # noqa: F401


DAY = 86400
START = datetime(2026, 1, 1, tzinfo=timezone.utc).timestamp()


@pytest.fixture
def clock(monkeypatch):
    now = [START]

    class ControlledClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls.fromtimestamp(now[0], tz)

    monkeypatch.setattr(inc, "datetime", ControlledClock)
    return now


def capture(options, store):
    return Path(inc.create_incremental_backup(store=store, **options)["snapshot"])


def blocks(path):
    manifest, groups = inc.read_incremental_snapshot(path)
    return {h for h, _ in groups.objects(manifest["files"])}


def inventory(store):
    return {p.name for p in (store / "objects").glob("*/*")}


def retire(store, active, clock, **kwargs):
    return retention.prune_incremental(store, current=active.name,
                                      cutoff=clock[0]-retention.WINDOW, **kwargs)


def test_rolling_window_preserves_boundary_and_all_shared_blocks(input_library, clock):
    tmp, opts, _ = input_library
    repo = tmp / "points"
    old = capture(opts, repo)
    legacy = old.with_suffix("")
    legacy.write_bytes(gzip.decompress(old.read_bytes()))
    old.unlink()
    clock[0] += 8 * DAY
    (opts["uploads_dir"] / "unused.jpg").write_bytes(b"changed on day 9")
    second = capture(opts, repo)
    clock[0] += 22 * DAY
    (opts["uploads_dir"] / "carry.jpg").write_bytes(b"changed on day 31")
    latest = capture(opts, repo)
    assert retire(repo, latest, clock) == (0, 0)  # exactly 30 days
    assert legacy.is_file()
    outsider = repo / "objects" / "ff" / ("f"*64)
    outsider.parent.mkdir(exist_ok=True)
    outsider.write_bytes(b"unrelated file")
    before = inventory(repo)
    unique = blocks(legacy) - (blocks(second) | blocks(latest))
    assert unique and blocks(legacy) & blocks(second) - blocks(latest)
    clock[0] += 1
    assert retire(repo, latest, clock) == (1, len(unique))
    assert not legacy.exists() and outsider.read_bytes() == b"unrelated file"
    assert inventory(repo) == before - unique
    for p in (second, latest):
        assert verify_full_backup(p)["upload_file_count"] == 2
    assert retire(repo, latest, clock) == (0, 0)


def test_unchanged_point_gets_a_fresh_manifest_without_new_blocks(input_library, clock):
    tmp, opts, _ = input_library
    repo = tmp / "repo"
    first = capture(opts, repo)
    clock[0] += 29 * DAY
    assert Path(inc.create_incremental_backup(store=repo, reuse_after=clock[0]-30*DAY,
                                             **opts)["snapshot"]) == first
    clock[0] += 2 * DAY
    receipt = inc.create_incremental_backup(store=repo, reuse_after=clock[0]-30*DAY, **opts)
    second = Path(receipt["snapshot"])
    assert second != first and not receipt["reused_snapshot"]
    assert receipt["written_bytes"] == receipt["written_blocks"] == 0
    assert blocks(first) == blocks(second)
    assert retire(repo, second, clock) == (1, 0)
    assert verify_full_backup(second)["database"]["row_counts"]["questions"] == 4999


@pytest.mark.parametrize("failure", ["old", "live", "missing", "truncated", "corrupt", "unverified",
                                     "symlink", "newer_capture", "volume", "writer", "changed", "file_hash"])
def test_uncertain_repository_is_left_intact(input_library, clock, monkeypatch, failure):
    tmp, opts, _ = input_library
    store = tmp / "points"
    expired = capture(opts, store)
    clock[0] += 31*DAY
    (opts["uploads_dir"] / "carry.jpg").write_bytes(b"today")
    latest = capture(opts, store)
    live = blocks(latest)
    candidate = inc._object_path(store, next(iter(live-blocks(expired))))
    current = latest
    confirm = lambda: None
    if failure == "old":
        expired.write_bytes(b"broken")
    elif failure == "live":
        latest.write_bytes(b"broken")
    elif failure == "missing":
        candidate.unlink()
    elif failure == "truncated":
        candidate.write_bytes(b"x")
    elif failure == "corrupt":
        candidate.write_bytes(b"wrong")
    elif failure == "unverified":
        current = expired
    elif failure == "symlink":
        outside = tmp / "elsewhere"
        expired.rename(outside)
        try:
            expired.symlink_to(outside)
        except OSError:
            pytest.skip("symlinks unavailable")
    elif failure == "newer_capture":
        data = json.loads(gzip.decompress(expired.read_bytes()))
        data["full_manifest"]["created_at"] = datetime.fromtimestamp(clock[0],timezone.utc).isoformat()
        expired.write_bytes(gzip.compress(json.dumps(data).encode()))
    elif failure == "file_hash":
        data = json.loads(gzip.decompress(latest.read_bytes()))
        data["full_manifest"]["files"][inc.DATABASE_MEMBER]["sha256"] = "f"*64
        latest.write_bytes(gzip.compress(json.dumps(data).encode()))
    elif failure == "volume":
        def confirm():
            raise OSError("simulated unmount")
    elif failure == "changed":
        def confirm():
            # Simulate another publisher between planning and the exclusive recheck.
            (latest.parent / latest.name.replace("snapshot-2026","snapshot-2027")).write_bytes(latest.read_bytes())
    before = inventory(store)
    if failure == "writer":
        with inc.repository_access(store), pytest.raises(OSError):
            retire(store, current, clock)
    else:
        with pytest.raises((ValueError, OSError, RuntimeError)):
            retire(store, current, clock, confirm=confirm)
    assert expired.exists() and latest.exists()
    assert inventory(store) == before
    assert not list(expired.parent.glob(".retiring-*"))


def test_interrupted_cleanup_rechecks_newly_reused_blocks(input_library, clock):
    tmp, opts, _ = input_library
    store = tmp / "points"
    old = capture(opts, store)
    old_blocks = blocks(old)
    clock[0] += 35*DAY
    (opts["uploads_dir"] / "carry.jpg").write_bytes(b"new image")
    latest = capture(opts, store)
    calls = []
    def stop_after_retiring():
        calls.append(1)
        if len(calls) == 2:
            raise BackupStopped()
    with pytest.raises(BackupStopped):
        retire(store, latest, clock, confirm=stop_after_retiring)
    assert not old.exists() and list(old.parent.glob(".retiring-*"))
    assert old_blocks.issubset(inventory(store))
    clock[0] += DAY
    (opts["uploads_dir"] / "carry.jpg").write_bytes(b"old-image")
    third = capture(opts, store)
    assert retire(store, third, clock) == (1,0)
    assert not list(old.parent.glob(".retiring-*"))
    for point in [latest, third]:
        assert verify_full_backup(point)["upload_file_count"] == 2


@pytest.mark.skipif(os.name != "posix", reason="external archive descriptor")
def test_current_instance_rotates_on_both_volumes_and_handles_offline_queue(input_library, clock, monkeypatch):
    tmp, opts, _ = input_library
    repo, folder, disk = tmp/"repo", tmp/"automatic", tmp/"disk"
    disk.mkdir()
    mount = [disk]
    worker = auto.AutomaticBackups(
        folder, volume_uuid="11111111-2222-4333-8444-555555555555",
        directory="backups", instance="this", incremental_store=repo,
        volume_provider=lambda _:mount[0], clock=lambda:clock[0])
    def create_full(output_dir,retention):
        p=create_full_backup(output_dir=output_dir,retention=retention,**opts)
        name = datetime.fromtimestamp(clock[0],timezone.utc).strftime("mathbank-backup-%Y%m%dT%H%M%S%fZ.zip")
        return p.rename(output_dir/name)
    monkeypatch.setattr(auto,"create_full_backup",create_full)
    monkeypatch.setattr(auto,"create_incremental_backup",lambda **kw:inc.create_incremental_backup(**opts,**kw))
    assert worker.run_once()
    checkpoint = folder/auto.DAILY_CHECKPOINT
    first = json.loads(checkpoint.read_bytes())["snapshot"]
    remote = disk / worker.directory
    external = remote / "incremental"
    assert (external/"snapshots"/first).exists()
    other = remote.parent/"other"
    shutil.copytree(remote,other)
    mount[0]=None
    clock[0]+=DAY
    (opts["uploads_dir"]/"carry.jpg").write_bytes(b"offline draft")
    assert worker.run_once()
    queued,=json.loads(checkpoint.read_bytes())["pending_external"]
    assert queued!=first
    clock[0]+=31*DAY
    (opts["uploads_dir"]/"carry.jpg").write_bytes(b"recent")
    assert worker.run_once()
    state=json.loads(checkpoint.read_bytes())
    assert state["pending_external"]==[state["snapshot"]]
    assert inc.list_incremental_backups(repo)==[state["snapshot"]]
    assert inc.list_incremental_backups(external)==[first]
    mount[0]=disk
    assert worker.run_once()
    for store in [repo,external]:
        assert inc.list_incremental_backups(store)==[state["snapshot"]]
        assert verify_full_backup(store/"snapshots"/state["snapshot"])["upload_file_count"]==2
    assert json.loads(checkpoint.read_bytes())["pending_external"]==[]
    assert inc.list_incremental_backups(other/"incremental")==[first]
    assert not list(remote.glob("*.zip*")) and not list(other.glob("*.zip*"))
    clock[0] += 7 * DAY
    assert worker.run_once()
    assert len(list(remote.glob("*.zip"))) == len(list(remote.glob("*.zip.sha256"))) == 1
    assert verify_full_backup(next(remote.glob("*.zip")))["upload_file_count"] == 2
    assert not list(remote.glob("*20260101*")) and inc.list_incremental_backups(other/"incremental") == [first]


def test_no_full_replacement_never_prunes_last_archive(tmp_path):
    root=tmp_path.resolve()
    old=root/"mathbank-backup-20260101T000000000000Z.zip"
    old.write_bytes(b"last good copy")
    worker=auto.AutomaticBackups(local=root,clock=lambda:START+40*DAY)
    worker._rotate(None,{old.name:(auto._state(old.lstat()),"opaque")},{})
    assert old.read_bytes()==b"last good copy"


def test_no_expiry_skips_decoding_and_block_io(input_library, clock, monkeypatch):
    tmp, opts, _ = input_library
    repo = tmp / "points"
    latest = capture(opts, repo)
    monkeypatch.setattr(retention, "decode_snapshot", lambda *_: pytest.fail("idle sweep opened a snapshot"))
    monkeypatch.setattr(retention._Folder, "read", lambda *_: pytest.fail("idle sweep read data"))
    assert retire(repo, latest, clock) == (0, 0)


def test_cleanup_recovers_from_failure_during_object_removal(input_library, clock, monkeypatch):
    tmp, opts, _ = input_library
    store = tmp / "points"
    old = capture(opts, store)
    clock[0] += 31*DAY
    (opts["uploads_dir"] / "carry.jpg").write_bytes(b"new image")
    (opts["uploads_dir"] / "unused.jpg").write_bytes(b"another image")
    latest = capture(opts, store)
    exclusive = blocks(old) - blocks(latest)
    assert len(exclusive) == 2
    original = retention._Folder.unlink
    def broken_after_unlink(folder, name):
        original(folder, name)
        raise OSError("interrupted after deletion")
    with monkeypatch.context() as m:
        m.setattr(retention._Folder, "unlink", broken_after_unlink)
        with pytest.raises(OSError, match="interrupted"):
            retire(store, latest, clock)
    assert inc.list_incremental_backups(store) == [latest.name]
    assert retire(store, latest, clock) == (1, 1)
    assert not (exclusive & inventory(store))
    assert verify_full_backup(latest)["upload_file_count"] == 2


def test_seven_daily_points_three_verified_weekly_archives_in_six_weeks(input_library, clock, monkeypatch):
    """Simulate six weeks with a daily point and an extra pre-import capture."""
    tmp, opts, _ = input_library
    store = tmp / "repo"
    worker = auto.AutomaticBackups(tmp / "automatic", clock=lambda: clock[0], incremental_store=store)
    monkeypatch.setattr(auto, "create_incremental_backup",
                        lambda **kwargs: inc.create_incremental_backup(**opts, **kwargs))
    # Keep the original SQLite fixture and use a changing figure for the deltas.
    points = []
    for day in range(43):
        clock[0] = START + day * (DAY + 1)
        (opts["uploads_dir"] / "carry.jpg").write_bytes(f"day {day}".encode())
        assert worker.run_once()
        state = json.loads((worker.local / auto.DAILY_CHECKPOINT).read_text())
        points.append(state["snapshot"])
        if day in (3, 15, 27, 36, 42):
            clock[0] += 100
            (opts["uploads_dir"] / "carry.jpg").write_bytes(f"import {day}".encode())
            receipt = inc.create_incremental_backup(store=store, daily=True, clock=lambda: clock[0], **opts)
            assert receipt["shared_daily"] and Path(receipt["snapshot"]).name == points[-1]
        assert len(inc.list_incremental_backups(store)) + len(list(worker.local.glob("*.zip"))) <= 10
    active = inc.list_incremental_backups(store)
    assert active == points[:-8:-1]
    archives = sorted(worker.local.glob("*.zip"))
    assert len(archives) == 3
    for previous, archive in zip((21, 28, 35), archives):
        assert auto._snapshot_time(archive.name) == inc.snapshot_time(points[previous])
        assert verify_full_backup(archive)["database"]["row_counts"]["questions"] == 4999
        from zipfile import ZipFile
        with ZipFile(archive) as package:
            assert package.read("uploads/carry.jpg") == f"day {previous}".encode()
    refs = set().union(*(blocks(store / "snapshots" / name) for name in active))
    assert refs == inventory(store)
    for name in active:
        assert verify_full_backup(store / "snapshots" / name)["database"]["row_counts"]["questions"] == 4999


def test_day_is_shared_across_restarts_imports_and_scheduled_runs(input_library, clock, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from datetime import timedelta
    from threading import Barrier

    tmp, opts, _ = input_library
    store = tmp / "repo"
    captures = []
    actual = inc._snapshot_database

    def snapshot(*args):
        captures.append(clock[0])
        return actual(*args)

    monkeypatch.setattr(inc, "_snapshot_database", snapshot)
    monkeypatch.setattr(auto, "create_incremental_backup",
                        lambda **kwargs: inc.create_incremental_backup(**opts, **kwargs))

    def daily():
        return inc.create_incremental_backup(store=store, **opts, daily=True, clock=lambda: clock[0])

    clock[0] = datetime.fromtimestamp(START).replace(hour=23, minute=59).timestamp()
    barrier = Barrier(2)

    def caller():
        barrier.wait()
        return daily()

    with ThreadPoolExecutor(max_workers=2) as pool:
        a, b = list(pool.map(lambda _: caller(), range(2)))
    assert len(captures) == 1 and a["shared_daily"] != b["shared_daily"]
    assert a["snapshot"] == b["snapshot"]
    (opts["uploads_dir"] / "carry.jpg").write_bytes(b"second")
    for _ in range(2):
        worker = auto.AutomaticBackups(tmp / "automatic", incremental_store=store, clock=lambda: clock[0])
        assert worker.run_once()
        assert daily()["snapshot"] == a["snapshot"]
    assert len(captures) == 1
    clock[0] += timedelta(minutes=2).total_seconds()
    assert worker.run_once()
    point = daily()
    assert point["shared_daily"] and point["snapshot"] != a["snapshot"]
    assert len(captures) == len(inc.list_incremental_backups(store)) == 2
    assert verify_full_backup(point["snapshot"])["files"]["uploads/carry.jpg"]["size"] == 6


def test_stale_daily_receipt_cannot_skip_missing_block_or_promote_missing_assets(input_library, clock):
    tmp, opts, _ = input_library
    store = tmp / "points"

    def daily(**kwargs):
        return inc.create_incremental_backup(store=store, **opts, daily=True, clock=lambda: clock[0], **kwargs)

    (opts["uploads_dir"] / "unused.jpg").unlink()
    point = daily(allow_missing_uploads=True)
    assert point["warnings"][0]["missing_count"] == 1
    assert daily(allow_missing_uploads=True)["warnings"] == point["warnings"]
    with pytest.raises(FileNotFoundError):
        daily()
    (opts["uploads_dir"] / "unused.jpg").write_bytes(b"fixed")
    strict = daily()
    assert strict["snapshot"] != point["snapshot"]
    key, = inc.read_incremental_snapshot(strict["snapshot"])[1]["uploads/carry.jpg"]
    inc._object_path(store, key).unlink()
    with pytest.raises(FileNotFoundError):
        daily()


def test_weekly_failure_keeps_source_and_retry_does_not_resnapshot(input_library, clock, monkeypatch):
    tmp, opts, _ = input_library
    store = tmp / "repo"
    monkeypatch.setattr(auto, "create_incremental_backup",
                        lambda **kwargs: inc.create_incremental_backup(**opts, **kwargs))
    worker = auto.AutomaticBackups(tmp / "automatic", incremental_store=store, clock=lambda: clock[0])
    assert worker.run_once()
    first, = inc.list_incremental_backups(store)
    clock[0] += 7 * DAY
    (opts["uploads_dir"] / "carry.jpg").write_bytes(b"today")
    with monkeypatch.context() as context:
        def unavailable(*args, **kw):
            raise OSError("full")
        context.setattr(auto, "materialize_incremental_backup", unavailable)
        with pytest.raises(OSError, match="full"):
            worker.run_once()
    assert first in inc.list_incremental_backups(store)
    assert not list(worker.local.glob("*.zip"))
    clock[0] += 301
    monkeypatch.setattr(inc, "_snapshot_database", lambda *_: pytest.fail("duplicate daily capture"))
    assert worker.run_once()
    assert first not in inc.list_incremental_backups(store)
    weekly, = worker.local.glob("*.zip")
    assert verify_full_backup(weekly)["files"]["uploads/carry.jpg"]["size"] == len(b"old-image")


def test_weekly_fallback_and_utc_name_use_calendar_days_and_one_combined_limit():
    def name(stamp):
        return datetime.fromtimestamp(stamp, timezone.utc).strftime("snapshot-%Y%m%dT%H%M%S%fZ-12345678.json.gz")
    now = datetime(2026, 12, 27, 16).timestamp()
    points = [name(now-d*DAY-extra) for d in range(34) for extra in (0, 1800)]
    daily = {name(now-d*DAY) for d in range(7)}
    for count in range(4):
        weekly = [now - n*7*DAY for n in range(1, count+1)]
        keep = retention.retention_set(points, current=points[0], now=now, weekly=weekly)
        assert daily.issubset(keep)
        assert len(keep)+count == 10
        assert all(inc.snapshot_time(p) >= now-30*DAY for p in keep)
        assert len({inc.calendar_day(inc.snapshot_time(p)).isocalendar()[:2] for p in keep - daily}) == 3-count


def test_interrupted_catalog_removal_resumes_and_preserves_live_shards(input_library, clock, monkeypatch):
    from test_incremental_backup import _many_figures

    tmp, opts, _ = input_library
    store = tmp / "points"
    names = _many_figures(opts)
    old = capture(opts, store)
    clock[0] += 31 * DAY
    for n in names[:8]:
        (opts["uploads_dir"] / n).write_bytes(b"new")
    live = capture(opts, store)
    old_indexes = set(inc.read_incremental_snapshot(old)[1].catalog)
    live_indexes = set(inc.read_incremental_snapshot(live)[1].catalog)
    removed = {digest for digest, _ in old_indexes - live_indexes}
    assert len(removed) > 1 and old_indexes & live_indexes
    unlink = retention._Folder.unlink

    def crash(folder, name):
        unlink(folder, name)
        if name in removed:
            raise OSError("shutdown")

    with monkeypatch.context() as context:
        context.setattr(retention._Folder, "unlink", crash)
        with pytest.raises(OSError, match="shutdown"):
            retire(store, live, clock)
    assert list(old.parent.glob(".reclaimed-*"))
    assert verify_full_backup(live)["upload_file_count"] == len(names)
    assert retire(store, live, clock) == (1, len(removed)-1)
    assert inventory(store) == blocks(live)
    assert not list(old.parent.glob(".reclaimed-*"))


def test_incomplete_daily_cannot_displace_verified_weekly_archive(input_library, clock):
    tmp, opts, _ = input_library
    store = tmp / "points"
    (opts["uploads_dir"] / "unused.jpg").unlink()
    point = Path(inc.create_incremental_backup(store=store, allow_missing_uploads=True, **opts)["snapshot"])
    clock[0] += 7 * DAY
    worker = auto.AutomaticBackups(tmp / "automatic", incremental_store=store, clock=lambda: clock[0])
    worker.local.mkdir()
    with pytest.raises(ValueError, match="缺图"):
        worker._promote_weekly({}, point.name)
    assert point.exists() and not list(worker.local.iterdir())


def test_same_size_corruption_in_a_noncurrent_survivor_stops_reclamation(input_library, clock):
    tmp, opts, _ = input_library
    repo = tmp / "points"
    old = capture(opts, repo)
    clock[0] += 31 * DAY
    (opts["uploads_dir"] / "carry.jpg").write_bytes(b"yesterday")
    middle = capture(opts, repo)
    clock[0] += DAY
    (opts["uploads_dir"] / "carry.jpg").write_bytes(b"today")
    new = capture(opts, repo)
    key, = inc.read_incremental_snapshot(middle)[1]["uploads/carry.jpg"]
    inc._object_path(repo, key).write_bytes(b"X" * len(b"yesterday"))
    before = inventory(repo)
    with pytest.raises(RuntimeError, match="校验失败"):
        retire(repo, new, clock)
    assert old.exists() and inventory(repo) == before


def test_future_dates_prevent_accidental_rotation_after_clock_change(input_library, clock):
    tmp, opts, _ = input_library
    repo = tmp / "points"
    old = capture(opts, repo)
    clock[0] += 32 * DAY
    (opts["uploads_dir"] / "carry.jpg").write_bytes(b"future")
    new = capture(opts, repo)
    clock[0] -= DAY
    with pytest.raises(ValueError, match="未来日期"):
        retire(repo, new, clock)
    assert old.exists() and new.exists()


def test_already_verified_newer_daily_version_can_retire_an_older_mirror(input_library, clock):
    tmp, opts, _ = input_library
    store = tmp / "points"
    yesterday = capture(opts, store)
    clock[0] += DAY
    (opts["uploads_dir"] / "unused.jpg").write_bytes(b"first")
    morning = capture(opts, store)
    clock[0] += 30
    (opts["uploads_dir"] / "unused.jpg").write_bytes(b"second")
    newer = capture(opts, tmp / "second")
    assert verify_full_backup(newer)["database"]["row_counts"]["questions"] == 4999
    with pytest.raises(ValueError):
        retire(store, morning, clock, verified_daily=[newer.name], confirm=lambda: newer.stat())
    assert morning.exists()
    def changed():
        raise OSError("newer copy changed")
    with pytest.raises(OSError, match="newer copy"):
        retire(store, yesterday, clock, verified_daily=[newer.name], confirm=changed)
    assert morning.exists()
    assert retire(store, yesterday, clock, verified_daily=[newer.name],
                  confirm=lambda: newer.stat())[0] == 1
    assert inc.list_incremental_backups(store) == [yesterday.name]
    assert verify_full_backup(yesterday)["upload_file_count"] == 2
