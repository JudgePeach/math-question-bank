"""Offline release checks. Review copyright and redistribution terms before rebasing hashes."""
from __future__ import annotations

import hashlib
import importlib.util
import json
from pathlib import Path

import pytest

from mathbank.paths import MOBILE_LINK_SOURCE, PROJECT_ROOT
from scripts import build_release


def reviewed_files(root):
    paths = [p for folder in ("static/lib", "templates/exam-zh")
             for p in (root / folder).rglob("*") if p.is_file() and not p.name.startswith(".")]
    return {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in paths}


def test_bundled_libraries_and_notices_reach_staging(tmp_path):
    # Real release file selection only. No runtime downloads, packaging or release steps.
    expected = json.loads((PROJECT_ROOT / "tests/fixtures/third_party_files.json").read_text(encoding="utf-8"))
    assert reviewed_files(PROJECT_ROOT) == expected
    stage = tmp_path / "payload"
    build_release.copy_app_files(stage, build_release.WINDOWS_LAUNCHER_NAME)
    assert reviewed_files(stage) == expected
    assert (stage / "LICENSE").read_bytes() == (PROJECT_ROOT / "LICENSE").read_bytes()
    assert not (stage / "mobile-link").exists()
    assert not (stage / "tests").exists()
    index = (stage / "static/lib/THIRD-PARTY-NOTICES.txt").read_text(encoding="utf-8")
    for path in expected:
        if path.endswith(".txt") and path != "static/lib/THIRD-PARTY-NOTICES.txt":
            if path.startswith("static/lib/"):
                assert path.removeprefix("static/lib/") in index
            else:
                assert path in index or path == "templates/exam-zh/LICENSE.txt"
    requirements = (stage / "requirements.txt").read_text(encoding="utf-8")
    for name in ("pymupdf", "certifi"):
        version = next(line.split("==")[1] for line in requirements.splitlines() if line.startswith(name + "=="))
        assert f"/{name}/{version}/#files" in index
    native = (stage / "static/lib/notices/RUST-NOTICES.txt").read_text(encoding="utf-8")
    for name in ("pdf-inspector", "pydantic-core"):
        version = next(line.split("==")[1] for line in requirements.splitlines() if line.startswith(name + "=="))
        assert f"{name.replace('-', '_')}-{version}.tar.gz" in native
    assert "Copyright 1990-2009 Adobe Systems Incorporated." in native
    assert "https://static.crates.io/crates/option-ext/option-ext-0.2.0.crate" in native
    assert "GNU AFFERO GENERAL PUBLIC LICENSE" in (stage / "static/lib/notices/PyMuPDF-MuPDF-AGPL.txt").read_text(encoding="utf-8")


@pytest.fixture
def notices():
    spec = importlib.util.spec_from_file_location("license_bundle", MOBILE_LINK_SOURCE / "scripts/license_bundle.py")
    package = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(package)
    return package


def test_mobile_web_catalog_reproducible_offline(notices):
    browser = notices.common()
    assert notices.encode(browser) == (MOBILE_LINK_SOURCE / "web/phone/licenses.json").read_bytes()
    assert browser["platform"] == "web"
    assert [row["name"] for row in browser["items"]] == ["KaTeX", "KaTeX 数学字体", "STIX Two Math"]
    assert "The STIX Fonts Project Authors" in browser["items"][2]["documents"][0]["text"]
    assert browser["project"]["documents"][0]["text"] == (PROJECT_ROOT / "LICENSE").read_text(encoding="utf-8")
    assert browser["items"][1]["documents"][0]["text"].count("with Reserved Font Name") == 12
    credits = json.loads((MOBILE_LINK_SOURCE / "licenses/go-credits.json").read_text(encoding="utf-8"))
    checksums = set(line.rsplit(" ", 1)[0] for line in (MOBILE_LINK_SOURCE / "go.sum").read_text().splitlines())
    for name, credit in credits.items():
        assert name + " " + credit["version"] in checksums and credit["notices"]
    assert {"LICENSE", "PATENTS"} <= set(credits["tailscale.com"]["notices"])
    assert "zstd/internal/xxhash/LICENSE.txt" in credits["github.com/klauspost/compress"]["notices"]
    assert "golang.org/x/mobile" in credits


def test_notice_collection_rejects_empty_unreviewed_or_missing_files(notices, tmp_path, monkeypatch):
    (tmp_path / "license_test.go").write_text("package example")
    with pytest.raises(ValueError, match="Missing dependency license"):
        notices.legal_files(tmp_path)
    (tmp_path / "LICENSE").write_bytes(b" ")
    with pytest.raises(ValueError, match="Empty"):
        notices.legal_files(tmp_path)
    (tmp_path / "LICENSE").write_text("unknown terms")
    with pytest.raises(ValueError, match="Unrecognized"):
        notices.classify(notices.legal_files(tmp_path)[0]["text"])
    (tmp_path / "inputs.json").write_bytes(b"{}")
    monkeypatch.setattr(notices, "LICENSES", tmp_path)
    with pytest.raises(ValueError, match="Review KaTeX"):
        notices.common()
