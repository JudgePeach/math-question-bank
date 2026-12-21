"""Exercise settings with fake profiles only. No installed client or live library is needed."""

import json
import os
from pathlib import Path
import subprocess
import sys
from functools import partial

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from mathbank import mcp_config as config, mcp_setup_api as api
from mathbank.paths import assistant_config_paths
from mathbank.server_control import LocalServerControl


URL = "http://127.0.0.1:8012"
ROUTE = "/api/settings/assistant"
PAYLOAD = {"client": "workbuddy", "action": "configure"}


@pytest.mark.parametrize("client", ["workbuddy", "antigravity", "claude_desktop", "claude_code", "codex"])
def test_profile_install_only_explicit_client_reversible_and_repeatable(client, tmp_path):
    path = assistant_config_paths(tmp_path, "darwin")[client]
    operate = partial(config.client_config, client, home=tmp_path, platform="darwin")
    assert operate()["state"] == "available" and not path.exists()
    assert operate("configure")["state"] == "configured"
    assert [p for p in tmp_path.rglob("*") if p.is_file()] == [path]
    raw = path.read_bytes()
    if os.name != "nt":
        assert path.stat().st_mode & 0o077 == 0
    installed = config._parse(raw.decode("utf-8"), client == "codex")[1]["mathbank"]
    assert installed["command"] == sys.executable and Path(installed["args"][-1]).is_absolute()
    assert installed["args"][0] == "-IBu" and installed["args"][1].endswith("mathbank_mcp.py")
    assert "env" not in installed and "url" not in installed
    assert operate("configure")["state"] == "configured" and path.read_bytes() == raw
    assert operate("remove")["state"] == "available"
    assert "mathbank" not in config._parse(path.read_text(encoding="utf-8"), client == "codex")[1]
    assert operate("remove")["state"] == "available"


@pytest.mark.parametrize("content", [
    '{"flag":true, "label": "\\u4e2d", "fraction":0.12345678901234567890123456789}',
    ' {  "mcpServers":{} , "项目":{"mcpServers":{"mathbank":1}} } ',
    '{"mcpServers":{"other":{"args":["x,y","}"], "env":{"TOKEN":"do not change"}}},"setting":false}',
    '{"mcpServers": {"other": {"headers":{"X":"{command}"}}}, "tail": [1, 2]}',
])
def test_json_only_modifies_the_requested_entry(content, tmp_path, monkeypatch):
    path = tmp_path / ".claude.json"
    path.write_bytes(b"\xef\xbb\xbf" + content.encode("utf-8") + b"\r\n")
    operate = partial(config.client_config, "claude_code", home=tmp_path)
    monkeypatch.setattr(config, "MCP_SCRIPT", tmp_path / '带 空格 " #test' / "server.py")
    original = json.loads(content)
    assert operate("configure")["state"] == "configured"
    installed = json.loads(path.read_bytes())
    assert installed["mcpServers"]["mathbank"]["args"][1] == str(config.MCP_SCRIPT)
    assert path.read_bytes().startswith(b"\xef\xbb\xbf")
    assert path.read_bytes().endswith(b"\r\n")
    if "fraction" in content:
        assert b"0.12345678901234567890123456789" in path.read_bytes()
    installed["extra"] = ["a later edit"]
    # A client can legitimately reformat JSON and add unrelated data.
    path.write_text(json.dumps(installed, ensure_ascii=False, sort_keys=True), encoding="utf-8")
    assert operate("remove")["state"] == "available"
    original.setdefault("mcpServers", {})
    original["extra"] = ["a later edit"]
    assert json.loads(path.read_bytes()) == original


def test_toml_maintains_comments_newlines_and_later_edits(tmp_path, monkeypatch):
    path = tmp_path / ".codex/config.toml"
    path.parent.mkdir()
    original = b'# preserve me\r\n[mcp_servers.other]\r\nargs = ["--flag"]\r\n'
    path.write_bytes(original)
    monkeypatch.setattr(config, "MCP_SCRIPT", tmp_path / 'space # " / 中文.py')
    operate = partial(config.client_config, "codex", home=tmp_path)
    operate("configure")
    assert path.read_bytes().startswith(original) and b"\n" not in path.read_bytes().replace(b"\r\n", b"")
    tail = b'[profiles.test]\r\nmodel = "demo"\r\n'
    path.write_bytes(path.read_bytes() + tail)
    operate("remove")
    assert path.read_bytes() == original + tail


def test_client_locations_are_fixed_and_distinct(tmp_path, monkeypatch):
    mac = assistant_config_paths(tmp_path, "darwin")
    assert mac["workbuddy"] == tmp_path / ".workbuddy/mcp.json"
    assert mac["antigravity"] == tmp_path / ".gemini/config/mcp_config.json"
    assert mac["claude_desktop"] == tmp_path / "Library/Application Support/Claude/claude_desktop_config.json"
    assert mac["claude_code"] == tmp_path / ".claude.json"
    assert mac["codex"] == tmp_path / ".codex/config.toml"
    monkeypatch.setenv("APPDATA", str(tmp_path / "AppData/Roaming"))
    assert assistant_config_paths(tmp_path, "win32")["claude_desktop"] == (
        tmp_path / "AppData/Roaming/Claude/claude_desktop_config.json")
    for key in ("other", "doubao"):
        assert config.client_config(key, home=tmp_path) == {"state": "manual"}
        with pytest.raises(config.SetupError):
            config.client_config(key, "configure", home=tmp_path)
    with pytest.raises(config.SetupError):
        config.client_config("cursor", home=tmp_path)
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("folder", [
    "Claude-Data/claude_pzs8sxrjxfjjc",
    "Claude-Data/anthropicpbc.claude_fnn82j28hfe8t",
    "Packages/Claude_pzs8sxrjxfjjc/LocalCache/Roaming/Claude",
    "Packages/AnthropicPBC.Claude_fnn82j28hfe8t/LocalCache/Roaming/Claude",
])
@pytest.mark.parametrize("existing", [False, True])
def test_windows_desktop_uses_only_installed_package_profile(tmp_path, monkeypatch, folder, existing):
    local = tmp_path / "Local"
    roaming = tmp_path / "Roaming"
    monkeypatch.setenv("APPDATA", str(roaming))
    monkeypatch.setenv("LOCALAPPDATA", str(local))
    actual = local / folder / "claude_desktop_config.json"
    actual.parent.mkdir(parents=True)
    previous = b'{"mcpServers":{"other":{"command":"keep me"}},"preferences":true}'
    if existing:
        actual.write_bytes(previous)
    operate = partial(config.client_config, "claude_desktop", home=tmp_path, platform="win32")
    assert operate()["target"] == "~/" + actual.relative_to(tmp_path).as_posix()
    assert operate("configure")["state"] == "configured"
    assert json.loads(actual.read_bytes())["mcpServers"]["mathbank"] == config.server_command()
    assert operate("remove")["state"] == "available"
    if existing:
        assert actual.read_bytes() == previous
    assert not roaming.exists()


def test_windows_desktop_ambiguous_or_redirected_does_not_write(tmp_path, monkeypatch):
    home = tmp_path / "profile"
    roaming, local = home / "Roaming", home / "Local"
    monkeypatch.setenv("APPDATA", str(roaming))
    monkeypatch.setenv("LOCALAPPDATA", str(local))
    original = roaming / "Claude/claude_desktop_config.json"
    second = local / "Claude-Data/claude_pzs8sxrjxfjjc/claude_desktop_config.json"
    for path in (original, second):
        path.parent.mkdir(parents=True)
        path.write_bytes(b"{}")
    for action in ("status", "configure", "remove"):
        with pytest.raises(config.SetupError, match="多个"):
            config.client_config("claude_desktop", action, home=home, platform="win32")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "elsewhere"))
    with pytest.raises(config.SetupError, match="用户目录"):
        config.client_config("claude_desktop", "configure", home=home, platform="win32")
    assert original.read_bytes() == second.read_bytes() == b"{}"
    assert not (tmp_path / "elsewhere").exists()


def test_manual_fields_and_generated_configs_follow_the_running_copy(tmp_path, monkeypatch):
    for folder in ("教师 甲/数学题库", "新位置/备课 乙"):
        root = tmp_path / folder
        executable = root / "python/python.exe"
        script = root / "scripts/mathbank_mcp.py"
        monkeypatch.setattr(sys, "executable", str(executable))
        monkeypatch.setattr(config, "MCP_SCRIPT", script)
        cmd = config.server_command()
        assert cmd == {"command": str(executable), "args": ["-IBu", str(script)]}
        for name in ("doubao", "workbuddy", "antigravity", "claude_code", "claude_desktop", "other", "codex"):
            entry = config._parse(config.manual_config(name), name == "codex")[1]["mathbank"]
            assert entry["command"] == cmd["command"] and entry["args"] == cmd["args"]


@pytest.mark.skipif(os.name != "nt", reason="Windows directory junction")
def test_windows_config_rejects_directory_junction(tmp_path):
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    target = tmp_path / ".workbuddy"
    subprocess.run(["cmd.exe", "/d", "/c", "mklink", "/J", str(target), str(outside)],
                   check=True, capture_output=True, timeout=10)
    try:
        with pytest.raises(config.SetupError):
            config.client_config("workbuddy", "configure", home=tmp_path)
        assert not list(outside.iterdir())
    finally:
        target.rmdir()


@pytest.mark.parametrize(("client", "name"), [("codex", "CODEX_HOME"), ("claude_code", "CLAUDE_CONFIG_DIR")])
def test_custom_profile_is_never_used_as_write_path(tmp_path, monkeypatch, client, name):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setenv(name, str(tmp_path / "custom"))
    with pytest.raises(config.SetupError):
        config.client_config(client, "configure")
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize(("key", "raw"), [
    ("codex", b'[mcp_servers.mathbank]\ncommand="mine"\n'),
    ("codex", b"mcp_servers = {foo = 2}\n"),
    ("codex", b"bad toml!"),
    ("workbuddy", b'{"mcpServers":{"mathbank":{"command":"unrelated"}}}'),
    ("workbuddy", b'{"mcpServers":{"MathBank":{}}}'),
    ("workbuddy", b'{"mcpServers":{"mathbank":null}}'),
    ("workbuddy", b'{"unknown":42,"unknown":17}'),
    ("workbuddy", b'{"mcpServers":[]}'),
    ("workbuddy", b'{"mcpServers":{},}'),
    ("workbuddy", b'{"mcpServers":null}'),
    ("workbuddy", b'{"value": NaN}'),
    ("workbuddy", b"\xff\xfe"),
])
def test_refuse_conflicting_invalid_and_ambiguous_configs(tmp_path, key, raw):
    path = assistant_config_paths(tmp_path, "darwin")[key]
    path.parent.mkdir()
    path.write_bytes(raw)
    with pytest.raises(config.SetupError):
        config.client_config(key, "configure", home=tmp_path)
    assert path.read_bytes() == raw


def test_remove_cannot_erase_modified_entry(tmp_path):
    operate = partial(config.client_config, "antigravity", home=tmp_path)
    operate("configure")
    path = tmp_path / ".gemini/config/mcp_config.json"
    current = json.loads(path.read_bytes())
    current["mcpServers"]["mathbank"]["args"].append("changed")
    data = json.dumps(current).encode()
    path.write_bytes(data)
    assert operate()["state"] == "conflict"
    with pytest.raises(config.SetupError):
        operate("remove")
    assert path.read_bytes() == data


def test_keep_readonly_files_and_do_not_accumulate_json_on_repeated_edits(tmp_path):
    path = tmp_path / ".claude.json"
    original = b'{"mcpServers":{"other": {"command": "other"}}}'
    path.write_bytes(original)
    operate = partial(config.client_config, "claude_code", home=tmp_path)
    path.chmod(0o400)
    try:
        with pytest.raises(config.SetupError):
            operate("configure")
        assert path.read_bytes() == original
    finally:
        path.chmod(0o600)
    for _ in range(3):
        operate("configure")
        operate("remove")
        assert path.read_bytes() == original


def test_concurrent_edits_and_large_configs_unchanged(tmp_path, monkeypatch):
    path = tmp_path / ".claude.json"
    path.write_bytes(b'{"new":true}')
    with pytest.raises(config.SetupError):
        config._commit(path, tmp_path, b"{}", b"updated")
    monkeypatch.setattr(config, "MAX_CONFIG_BYTES", 5)
    with pytest.raises(config.SetupError):
        config.client_config("claude_code", "configure", home=tmp_path)
    assert list(tmp_path.iterdir()) == [path] and path.read_bytes() == b'{"new":true}'


@pytest.mark.parametrize("kind", ["directory", "symlink", "hardlink"])
def test_never_follow_profile_links(tmp_path, kind):
    other = tmp_path / "other"
    other.mkdir()
    path = other / "mcp.json"
    path.write_bytes(b'{"unrelated":1}')
    wb = tmp_path / ".workbuddy"
    try:
        if kind == "directory":
            wb.symlink_to(other, target_is_directory=True)
        else:
            wb.mkdir()
            if kind == "hardlink":
                os.link(path, wb / "mcp.json")
            else:
                (wb / "mcp.json").symlink_to(path)
    except OSError:
        pytest.skip("symlinks unavailable for this user")
    with pytest.raises(config.SetupError):
        config.client_config("workbuddy", "configure", home=tmp_path)
    assert path.read_bytes() == b'{"unrelated":1}'


@pytest.fixture
def local_app(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    control = LocalServerControl(state_dir=tmp_path / "state", engine=None)
    app = FastAPI()
    app.middleware("http")(control.security_and_heartbeat_middleware)
    app.include_router(api.create_mcp_setup_router())
    monkeypatch.setattr(api, "client_config", partial(config.client_config, home=home, platform="darwin"))
    monkeypatch.setattr(api, "check_server", lambda: {"tools": 22, "prompts": 5, "read_only": False})
    return app, {"Origin": URL, "X-Local-Token": control.token}, home


def test_only_loopback_same_origin_token_requests_can_change_profiles(local_app):
    app, headers, home = local_app
    client = TestClient(app, base_url=URL, client=("127.0.0.1", 6000))
    assert client.get(ROUTE).status_code == 405
    for invalid in ({"Origin": "https://example.org"}, {"Origin": ""}, {"X-Local-Token": ""},
                    {"Sec-Fetch-Site": "cross-site"}, {"X-Forwarded-For": "127.0.0.1"},
                    {"Host": "example.org", "Origin": "http://example.org"}):
        assert client.post(ROUTE, headers={**headers, **invalid}, json=PAYLOAD).status_code == 403
    for ip in ("192.168.1.100", "2001:db8::12"):
        remote = TestClient(app, base_url=URL, client=(ip, 6001))
        assert remote.post(ROUTE, headers=headers, json=PAYLOAD).status_code == 403
    for extra in ({"path": "/tmp"}, {"command": "other"}, {"client": "../x"}, {"client": "cursor"}):
        assert client.post(ROUTE, headers=headers, json={**PAYLOAD, **extra}).status_code == 422
    assert not list(home.iterdir())
    assert client.post(ROUTE, headers=headers, json=PAYLOAD).json()["state"] == "configured"
    assert (home / ".workbuddy/mcp.json").is_file()


def test_no_secret_leak_or_config_change_on_failed_check(local_app, monkeypatch):
    app, headers, home = local_app
    client = TestClient(app, base_url=URL, headers=headers, client=("127.0.0.1", 6000))
    path = home / ".claude.json"
    original = b'{"token":"PRIVATE_CREDENTIAL", "other":true}'
    path.write_bytes(original)

    def fail():
        raise config.SetupError("probe failed")

    monkeypatch.setattr(api, "check_server", fail)
    for action in ("status", "check", "configure"):
        response = client.post(ROUTE, json={"action": action, "client": "claude_code"})
        assert response.status_code == (200 if action == "status" else 409)
        assert "PRIVATE_CREDENTIAL" not in response.text and "no-store" in response.headers["cache-control"]
    assert path.read_bytes() == original


def test_probe_uses_real_isolated_entry_and_does_not_load_dotenv(tmp_path, monkeypatch):
    import shutil
    from test_agent_reads import SCHEMA
    import sqlite3
    root = tmp_path / "隔离 环境"
    source = Path(__file__).resolve().parents[1]
    shutil.copytree(source / "mathbank", root / "mathbank", ignore=shutil.ignore_patterns("__pycache__", "*.db*", ".env*"))
    (root / "scripts").mkdir()
    script = root / "scripts/mathbank_mcp.py"
    shutil.copy2(source / "scripts/mathbank_mcp.py", script)
    monkeypatch.setattr(config, "MCP_SCRIPT", script)
    monkeypatch.setattr(api, "PROJECT_ROOT", root)
    monkeypatch.setenv("API_SECRET_EXAMPLE", "test")
    run = subprocess.run

    def limited(args, **kwargs):
        assert args == [sys.executable, "-IBu", str(script)]
        assert "API_SECRET_EXAMPLE" not in kwargs["env"]
        return run(args, **kwargs)

    monkeypatch.setattr(subprocess, "run", limited)
    db = root / "math_question_bank.db"
    with pytest.raises(config.SetupError):
        api.check_server()
    assert not db.exists()
    conn = sqlite3.connect(db)
    conn.executescript(SCHEMA)
    conn.close()
    before = db.read_bytes()
    assert api.check_server() == {"tools": 22, "prompts": 5, "read_only": False}
    assert before == db.read_bytes()
