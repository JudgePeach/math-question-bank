"""Exercise the actual Mac shell entry point with local fixture archives."""
from __future__ import annotations

import hashlib
import io
import os
from pathlib import Path
import subprocess
import tarfile

import pytest

from scripts import local_launcher as launcher


ENTRY = Path(__file__).resolve().parents[1] / "启动题库系统.command"


def executable(path, source):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/bash\n" + source, encoding="utf-8")
    path.chmod(0o755)
    return path


@pytest.fixture
def mac_entry(tmp_path):
    if os.name == "nt":
        pytest.skip("POSIX shell and descriptor lock")
    root = tmp_path / "测试 题库"
    root.mkdir()
    entry = root / ENTRY.name
    # No production mirror override. Substitute tools only in the disposable copy.
    archive = tmp_path / "fixture.tar.gz"
    body = b'#!/bin/bash\nif [ "$1" = "-IB" ]; then exit 0; fi\necho "managed $*"\n'
    with tarfile.open(archive, "w:gz") as output:
        info = tarfile.TarInfo("python/bin/python3")
        info.mode, info.size = 0o755, len(body)
        output.addfile(info, io.BytesIO(body))
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    executable(tmp_path / "curl", '''
echo "$@" >> "$FIXTURES/requests"
while [ "$1" != "--output" ]; do shift || exit 1; done
case "$FAILURE" in
  download) echo partial > "$2"; exit 22 ;;
  corrupt) echo invalid > "$2" ;;
  *) /bin/cp "$FIXTURES/fixture.tar.gz" "$2" ;;
esac
''')
    executable(tmp_path / "uname", 'echo "$MACHINE"')
    executable(tmp_path / "sysctl", 'echo "$ARM64"')
    original = ENTRY.read_text(encoding="utf-8")
    script = original
    for name, path in (("uname", "/usr/bin/uname"), ("curl", "/usr/bin/curl"), ("sysctl", "/usr/sbin/sysctl")):
        script = script.replace(path, f'"$FIXTURES/{name}"')
    import re
    script, count = re.subn(r"SHA256=[a-f0-9]{64}", "SHA256=" + digest, script)
    assert count == 2
    entry.write_text(script, encoding="utf-8")

    def start(**env):
        return subprocess.Popen(
            ["/bin/bash", str(entry)], cwd=tmp_path, text=True,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            env={"PATH": "/usr/bin:/bin", "FIXTURES": str(tmp_path), "MATHBANK_NO_PAUSE": "1",
                 "MACHINE": "arm64", "ARM64": "0", **env},
        )
    return root, start


def finished(process, *, success=True):
    output, _ = process.communicate(timeout=20)
    assert (process.returncode == 0) is success, output
    return output


def test_working_project_venv_never_bootstraps(mac_entry, tmp_path):
    root, start = mac_entry
    executable(root / "venv/bin/python", 'if [ "$3" != "--check-mac-venv" ]; then echo "existing $*"; fi')
    assert "existing -B -m scripts.local_launcher" in finished(start(FAILURE="download"))
    assert not (tmp_path / "requests").exists()
    assert not (root / ".system_generated").exists()


@pytest.mark.parametrize("machine,arm64,expected", [
    ("arm64", "1", "aarch64"), ("x86_64", "0", "x86_64"), ("x86_64", "1", "aarch64"),
])
def test_first_launch_serializes_download_and_reuses_cache(mac_entry, tmp_path, machine, arm64, expected):
    root, start = mac_entry
    options = {"MACHINE": machine, "ARM64": arm64}
    windows = [start(**options), start(**options)]
    outputs = [finished(process) for process in windows]
    assert all("managed -B -m scripts.local_launcher" in output for output in outputs)
    assert sum("Python 3.15.3" in output for output in outputs) == 1
    assert "managed" in finished(start(FAILURE="download", **options))
    requests = (tmp_path / "requests").read_text().splitlines()
    assert len(requests) == 1
    assert f"{expected}-apple-darwin-install_only_stripped.tar.gz" in requests[0]
    assert "--proto =https --proto-redir =https" in requests[0]
    assert not list((root / ".system_generated/runtime").glob(".python.*"))


@pytest.mark.parametrize("failure,message", [("corrupt", "校验失败"), ("download", "下载 Python 失败")])
def test_failed_download_preserves_existing_files_and_allows_retry(mac_entry, failure, message):
    root, start = mac_entry
    old = executable(root / "venv/bin/python", "exit 1")
    before = old.read_bytes()
    output = finished(start(FAILURE=failure), success=False)
    assert message in output and "managed" not in output
    assert old.read_bytes() == before
    runtime = root / ".system_generated/runtime"
    assert not list(runtime.glob("cpython-*")) and not list(runtime.glob(".python.*"))
    assert "managed" in finished(start())


def test_legacy_environment_restored_on_dependency_failure(tmp_path, monkeypatch):
    monkeypatch.setattr(launcher.sys, "platform", "darwin")
    monkeypatch.setattr(launcher, "configured_port", lambda *_: (8000, True))
    monkeypatch.setattr(launcher, "existing_service_ready", lambda: False)
    monkeypatch.setattr(launcher, "port_in_use", lambda: False)
    monkeypatch.setattr(launcher, "_check_startup_storage", lambda *_: None)
    monkeypatch.setattr(launcher, "environment_works", lambda *_: False)
    old = tmp_path / "venv"
    old.mkdir()
    (old / "keep").write_text("old")
    monkeypatch.setattr(launcher, "run_checked", lambda *_: old.mkdir())
    def fail(*_):
        raise launcher.LauncherError("pip failed")
    monkeypatch.setattr(launcher, "ensure_dependencies", fail)
    with pytest.raises(launcher.LauncherError, match="pip failed"):
        launcher.run_launcher(tmp_path)
    assert (old / "keep").read_text() == "old"


def test_mac_repairs_missing_pip_and_uses_wheels(tmp_path, monkeypatch):
    monkeypatch.delenv("MATHBANK_PORTABLE_RUNTIME", raising=False)
    monkeypatch.setattr(launcher.sys, "platform", "darwin")
    monkeypatch.setattr(launcher, "environment_works", lambda *_: False)
    (tmp_path / "requirements.txt").write_text("example==1.0")
    commands = []
    monkeypatch.setattr(launcher, "run_checked", lambda cmd, *_: commands.append(cmd))
    python = tmp_path / "venv/bin/python"
    launcher.ensure_dependencies(tmp_path, python)
    assert commands[0] == [str(python), "-m", "ensurepip", "--upgrade"]
    assert commands[1][:4] == [str(python), "-m", "pip", "install"]
    assert "--only-binary=:all:" in commands[1]
