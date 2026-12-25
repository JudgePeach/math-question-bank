"""Exercise the actual Mac shell entry point with local fixture archives."""
from __future__ import annotations

import hashlib
import io
import os
from pathlib import Path
import re
import shutil
import subprocess
import tarfile

import pytest

from scripts import local_launcher as launcher
from mathbank import download_sources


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
    # Substitute tools only in the disposable copy. Keep the actual URL selection.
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
  fallback)
    case "$3" in
      https://github.com/*) exit 28 ;;
      https://registry.npmmirror.com/*) echo invalid > "$2" ;;
      *) /bin/cp "$FIXTURES/fixture.tar.gz" "$2" ;;
    esac ;;
  *) /bin/cp "$FIXTURES/fixture.tar.gz" "$2" ;;
esac
''')
    executable(tmp_path / "uname", 'echo "$MACHINE"')
    executable(tmp_path / "sysctl", 'echo "$ARM64"')
    original = ENTRY.read_text(encoding="utf-8")
    script = original
    for name, path in (("uname", "/usr/bin/uname"), ("curl", "/usr/bin/curl"), ("sysctl", "/usr/sbin/sysctl")):
        script = script.replace(path, f'"$FIXTURES/{name}"')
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


def test_bootstrap_falls_back_on_network_and_digest_errors(mac_entry, tmp_path):
    _, start = mac_entry
    output = finished(start(FAILURE="fallback", LANG="zh_CN.UTF-8"))
    assert "校验失败" in output and "「南京大学」" in output and "「GitHub 官方」" in output
    requests = (tmp_path / "requests").read_text().splitlines()
    assert len(requests) == 3
    for line, host in zip(requests, ("github.com", "registry.npmmirror.com", "mirror.nju.edu.cn")):
        assert f"https://{host}/" in line and "3.15.3%2B20261215" in line
        assert "--proto =https --proto-redir =https" in line
        assert "--globoff" in line and "--progress-bar" not in line


@pytest.mark.parametrize("choice,host", [
    ("github", "github.com/astral-sh/python-build-standalone/releases/download"),
    ("npmmirror", "registry.npmmirror.com/-/binary/python-build-standalone"),
    ("nju", "mirror.nju.edu.cn/github-release/astral-sh/python-build-standalone"),
    ("https://school.example.org:8443/python/", "school.example.org:8443/python"),
])
def test_manual_runtime_uses_only_the_selected_source(mac_entry, tmp_path, choice, host):
    _, start = mac_entry
    finished(start(FAILURE="download", MATHBANK_PYTHON_SOURCE=choice), success=False)
    requests = (tmp_path / "requests").read_text().splitlines()
    assert len(requests) == 1
    assert f"https://{host}/20261215/cpython-" in requests[0]


@pytest.mark.parametrize("source", [
    "http://example.com/", "https://username:secret@example.com/", "https://example.com/?key=secret",
    "https://example.com/#value", "file:///tmp/file", "--insecure", "https://example.com/a b",
    "https://example.com/$(echo secret)", "https://example.com/\nignored",
])
def test_invalid_mirror_never_downloads_or_prints_secret(mac_entry, tmp_path, source):
    _, start = mac_entry
    output = finished(start(MATHBANK_PYTHON_SOURCE=source), success=False)
    assert "secret" not in output and not (tmp_path / "requests").exists()
    with pytest.raises(ValueError):
        download_sources.https_mirror(source)


def test_offline_runtime_is_checked_and_original_is_preserved(mac_entry, tmp_path):
    root, start = mac_entry
    archive = root / "离线安装包/cpython-3.15.3+20261215-aarch64-apple-darwin-install_only_stripped.tar.gz"
    archive.parent.mkdir()
    archive.write_bytes(b"bad")
    assert "校验失败" in finished(start(MATHBANK_PYTHON_SOURCE="offline"), success=False)
    assert archive.read_bytes() == b"bad"
    shutil.copyfile(tmp_path / "fixture.tar.gz", archive)
    assert "managed" in finished(start())
    assert archive.is_file() and not (tmp_path / "requests").exists()


def test_macos_wheel_hashes_cover_every_shared_pin_including_markers():
    root = ENTRY.parent
    expected = [line for line in (root / "requirements.txt").read_text().splitlines()
                if line.strip() and not line.startswith("#")]
    lock = (root / "mathbank/resources/macos-wheels.txt").read_text(encoding="utf-8")
    actual = []
    for line in lock.replace(chr(92) + "\n", "").splitlines():
        if not line or line.startswith("#"):
            continue
        pin, *hashes = line.split(" --hash=sha256:")
        assert hashes and all(re.fullmatch("[a-f0-9]{64}", item.strip()) for item in hashes)
        actual.append(pin)
    assert actual == expected


@pytest.mark.parametrize("choice", [*download_sources.PYPI_SOURCES, "https://school.example.org:8443/simple/"])
def test_pypi_selection_is_isolated_and_locked(tmp_path, monkeypatch, choice):
    monkeypatch.setattr(launcher.sys, "platform", "darwin")
    monkeypatch.setattr(launcher, "environment_works", lambda *_: True)
    monkeypatch.setenv("MATHBANK_PYPI_SOURCE", choice)
    monkeypatch.delenv("MATHBANK_PORTABLE_RUNTIME", raising=False)
    monkeypatch.setenv("PIP_EXTRA_INDEX_URL", "https://other.example.org/simple")
    monkeypatch.setenv("PIP_TRUSTED_HOST", "other.example.org")
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.invalid")
    (tmp_path / "requirements.txt").write_text("example==1.0")
    calls = []
    monkeypatch.setattr(launcher, "run_checked", lambda *args: calls.append(args))
    launcher.ensure_dependencies(tmp_path, tmp_path / "venv/bin/python")
    command, _, _, env = calls[0]
    url = download_sources.PYPI_SOURCES.get(choice, ("", choice))[1]
    assert len(calls) == 2 and command[command.index("--index-url") + 1] == url
    assert "--require-hashes" in command and "--only-binary=:all:" in command
    assert command[command.index("--progress-bar") + 1] == "on"
    assert command[command.index("-r") + 1] == str(tmp_path / "mathbank/resources/macos-wheels.txt")
    assert command[command.index("-c") + 1] == str(tmp_path / "requirements.txt")
    assert env["PIP_CONFIG_FILE"] == os.devnull and "PIP_EXTRA_INDEX_URL" not in env
    assert env["HTTPS_PROXY"] == os.environ["HTTPS_PROXY"] and "PIP_TRUSTED_HOST" not in env
    assert os.environ["PIP_TRUSTED_HOST"] == "other.example.org"


def test_pypi_auto_fallback_and_import_check_before_stamp(tmp_path, monkeypatch):
    monkeypatch.setattr(launcher.sys, "platform", "darwin")
    monkeypatch.delenv("MATHBANK_PORTABLE_RUNTIME", raising=False)
    monkeypatch.setattr(download_sources, "initial_pypi_choice", lambda: ("auto", False))
    monkeypatch.setattr(download_sources, "_has_pip_source", lambda _: False)
    monkeypatch.setattr(launcher, "environment_works", lambda *_: True)
    (tmp_path / "requirements.txt").write_text("example==1.0")
    stamp = tmp_path / ".system_generated/requirements.sha256"
    stamp.parent.mkdir()
    calls = []
    def run(command, *_):
        assert not stamp.exists()
        if "--index-url" in command:
            calls.append(command[command.index("--index-url") + 1])
            if len(calls) < 3:
                raise launcher.LauncherError("download failed")
        else:
            assert launcher.IMPORT_CHECK in command
    monkeypatch.setattr(launcher, "run_checked", run)
    launcher.ensure_dependencies(tmp_path, tmp_path / "venv/bin/python")
    assert calls == [download_sources.PYPI_SOURCES[key][1] for key in ("pypi", "aliyun", "nju")]
    assert stamp.is_file()
    monkeypatch.setattr(download_sources, "initial_pypi_choice", lambda: pytest.fail("ready install prompted"))
    launcher.ensure_dependencies(tmp_path, tmp_path / "venv/bin/python")


@pytest.mark.parametrize("setting", [":env:.index-url", "global.no-index", "install.find-links", "global.extra-index-url"])
def test_auto_respects_preconfigured_pip_sources_without_leaking_values(tmp_path, monkeypatch, capsys, setting):
    config = (setting + "='https://secret@example.invalid/simple'\n").encode()
    monkeypatch.setattr(subprocess, "run", lambda *_a, **_kw: subprocess.CompletedProcess([], 0, config))
    result = download_sources.pypi_attempts("auto", tmp_path, Path("python"))
    assert result == [("已有 pip 设置", [])]
    assert "secret" not in capsys.readouterr().out
    assert download_sources.pypi_attempts("offline", tmp_path, Path("python")) == [
        ("离线安装包", ["--no-index", "--find-links", str(tmp_path / "离线安装包")])
    ]
