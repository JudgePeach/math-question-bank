"""Link build and isolated networking contracts. No network or signing identity required."""
from contextlib import contextmanager
import importlib.util
import os

import pytest

from mathbank.paths import MOBILE_LINK_SOURCE
from scripts import build_mobile_link as builder


@pytest.fixture
def harness():
    spec = importlib.util.spec_from_file_location("check_desktop", MOBILE_LINK_SOURCE / "scripts/check_desktop.py")
    check = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(check)
    return check


def test_default_check_is_loopback_only(harness):
    assert harness.requested_address([]) == "127.0.0.1"
    app = harness.App.__new__(harness.App)
    app.ip = harness.requested_address([])
    app.require_adapter(["127.0.0.1"])
    for ips in ([], ["192.168.1.2"], ["192.168.1.2", "127.0.0.1"]):
        with pytest.raises(RuntimeError, match="adapter"):
            app.require_adapter(ips)
    app.ip = harness.requested_address(["--lan-ip", "192.168.1.2"])
    app.require_adapter(["10.0.0.1", "192.168.1.2"])
    with pytest.raises(RuntimeError, match="adapter"):
        app.require_adapter(["10.0.0.1"])
    for args in (["--lan", "192.168.1.2"], ["--lan-ip", "0.0.0.0"], ["--lan-ip", "::1"],
                 ["--lan-ip", "localhost"], ["--lan-ip", "224.0.0.1"]):
        with pytest.raises(SystemExit) as ex:
            harness.requested_address(args)
        assert ex.value.code == 2


def test_missing_fixture_never_switches_to_normal_worker(harness, tmp_path, monkeypatch):
    root = tmp_path / "source"
    for folder in ("static", "mathbank", "templates"):
        (root / folder).mkdir(parents=True)
    (root / "main.py").touch()
    real = root / "mobile-link/build/runtime" / harness.TARGET
    real.mkdir(parents=True)
    (real / "production").touch()
    monkeypatch.setattr(harness, "ROOT", root)

    @contextmanager
    def fail(target):
        raise RuntimeError("fixture unavailable")
        yield

    monkeypatch.setattr(builder, "loopback_fixture", fail)
    with pytest.raises(RuntimeError, match="fixture unavailable"):
        harness.App(tmp_path)
    assert not list((tmp_path / "题库 test").rglob("production"))


def test_loopback_output_is_temporary_and_separate(monkeypatch, tmp_path):
    def fake_build(targets, output, *, loopback):
        assert targets == ["macos-arm64"]
        assert loopback == (output != tmp_path)
        (output / targets[0]).mkdir()

    monkeypatch.setattr(builder, "_build", fake_build)
    builder.build(["macos-arm64"], tmp_path)
    with builder.loopback_fixture("macos-arm64") as fixture:
        assert fixture.is_dir() and fixture != tmp_path / "macos-arm64"
    assert not fixture.exists()
    assert (tmp_path / "macos-arm64").is_dir()


def test_identical_rebuild_preserves_file_but_changed_content_is_installed(tmp_path):
    staged, installed = tmp_path / "new", tmp_path / "current"
    installed.write_bytes(b"v1")
    staged.write_bytes(b"v1")
    os.utime(installed, (1_700_000_000, 1_700_000_000))
    before = installed.stat()
    builder._install(staged, installed)
    assert staged.exists()
    assert installed.stat().st_ino == before.st_ino
    assert installed.stat().st_mtime_ns == before.st_mtime_ns
    staged.write_bytes(b"v2")
    builder._install(staged, installed)
    assert installed.read_bytes() == b"v2"
    assert not staged.exists()


def test_web_math_assets_match_desktop_and_android(tmp_path):
    builder._sources(tmp_path)
    staged = tmp_path / "web/phone/math/stix"
    expected = {"math.css", "regular.woff2", "italic.woff2", "bold.woff2", "bold-italic.woff2"}
    assert {file.name for file in staged.iterdir()} == expected
    activity = (MOBILE_LINK_SOURCE / "android/src/MainActivity.kt").read_text(encoding="utf-8")
    for name in expected:
        assert (staged / name).read_bytes() == (builder.STATIC_DIR / "lib/fonts/stix" / name).read_bytes()
        assert f'"math/stix/{name}"' in activity
    assert 'href="math/stix/math.css"' in (tmp_path / "web/phone/index.html").read_text(encoding="utf-8")
