"""Only synthetic profiles, isolated child processes and an in-memory ASGI client."""
import asyncio
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from mathbank import mobile_components as components, mobile_runtime as runtime
from mathbank.mobile_link import Link
from mathbank.mobile_settings_api import create_mobile_settings_router
from mathbank.paths import mobile_link_profile
from mathbank.server_control import LocalServerControl

BASE = "http://127.0.0.1:8307"
ENDPOINT = "/api/settings/mobile-link"


def test_admin_requires_a_current_local_same_origin_tab(tmp_path):
    calls = []

    async def request(action, options, *, generation):
        calls.append((action, options, generation))
        return {"enabled": True, "state": {"mode": "lan", "phase": "ready", "until": 0,
                "devices": [{"name": "test", "node": "lan:SECRET", "user": "SECRET", "project": "SECRET",
                             "scope": "read"}], "qr": "SECRET", "secret": "SECRET",
                "login": "https://example.invalid/SECRET", "choices": [{"label": "Wi-Fi", "ip": "192.168.1.2",
                                                                        "iface": "SECRET"}]}}

    app = FastAPI()
    control = LocalServerControl(state_dir=tmp_path, engine=None)
    app.state.mobile_link = SimpleNamespace(request=request)
    app.middleware("http")(control.security_and_heartbeat_middleware)
    app.include_router(create_mobile_settings_router(instance_id=control.instance_id))
    valid = {"Origin": BASE, "X-Local-Token": control.token, "X-MathBank-Launch-ID": control.instance_id}
    with TestClient(app, base_url=BASE, client=("127.0.0.1", 5155)) as client:
        assert client.get(ENDPOINT).status_code == 405
        for bad in ({"X-Local-Token": "wrong"}, {"X-MathBank-Launch-ID": "stale"}, {"Origin": ""},
                    {"Sec-Fetch-Site": "cross-site"}, {"Origin": "http://localhost:8307"},
                    {"X-Forwarded-For": "127.0.0.1"}, {"Forwarded": "for=127.0.0.1"},
                    {"Host": "other.local", "Origin": "http://other.local"}):
            assert client.post(ENDPOINT, json={"action": "start"}, headers={**valid, **bad}).status_code == 403
        for bad in ({"action": "start", "path": "program"}, {"action": "status", "url": "http://localhost"},
                    {"action": "start", "env": {}}, {"action": "mode", "mode": "lan", "ip": "localhost"},
                    {"action": "mode", "mode": "tailscale", "ip": "127.0.0.1"},
                    {"action": "auto", "enabled": "false"}, {"action": "grant", "id": "x", "scope": "edit"},
                    {"action": "grant", "id": "a"*32, "scope": "admin"}, {"action": "revoke"},
                    {"action": "mode"}, {"action": "library"}, {"action": "stop", "generation": "old"}):
            assert client.post(ENDPOINT, json=bad, headers=valid).status_code == 422, bad
        assert not calls
        response = client.post(ENDPOINT, json={"action": "status"}, headers=valid)
        assert response.status_code == 200 and response.headers["Cache-Control"] == "no-store"
        assert "SECRET" not in response.text
        assert response.json()["state"]["devices"][0]["channel"] == "lan"
    with TestClient(app, base_url=BASE, client=("192.168.1.9", 5155)) as remote:
        assert remote.post(ENDPOINT, json={"action": "open"}, headers=valid).status_code == 403
    assert calls == [("status", {}, "")]


def test_pipe_bounds_and_environment(monkeypatch):
    for secret in ("TS_AUTHKEY", "TS_LOGIN_SERVER", "MATHBANK_LAUNCH_ID", "OPENAI_API_KEY",
                   "HTTP_PROXY", "PYTHONPATH", "MATHBANK_LINK_FIXTURE", "DYLD_INSERT_LIBRARIES"):
        monkeypatch.setenv(secret, "private-helper-test")
    monkeypatch.setattr(runtime.subprocess, "run", lambda *a, **kw: SimpleNamespace(stdout=b""))
    assert "private-helper-test" not in runtime._environment().values()
    for malformed in (b"", b"\xff"*4, b"\0\0\0\2[]", b"\0\0\0\3{}"):
        with pytest.raises((ValueError, EOFError)):
            runtime._read_frame(io.BytesIO(malformed))
    stream = io.BytesIO()
    runtime._write_frame(stream, {"body": "中文\n测试"})
    stream.seek(0)
    assert runtime._read_frame(stream) == {"body": "中文\n测试"}


def test_windows_profile_and_mac_legacy_path(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    monkeypatch.setenv("APPDATA", str(tmp_path / "roaming"))
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    assert mobile_link_profile("win32") == tmp_path / "local/MathBank Link"
    assert mobile_link_profile("darwin") == tmp_path / "Library/Application Support/MathBank Link"


@pytest.fixture
def fake_install(tmp_path, monkeypatch):
    root = tmp_path / "题库 项目" / ".system_generated/mobile-link"
    home = tmp_path / "profile"
    base = tmp_path / "runtime"
    component = base / "windows-x64"
    component.mkdir(parents=True)
    (component / components.MANIFEST).write_text("{}")
    monkeypatch.setattr(components, "native_target", lambda: "windows-x64")
    monkeypatch.setattr(components, "runtime_root", lambda: base)
    monkeypatch.setattr(runtime, "mobile_link_profile", lambda platform: home)
    return root, home


def test_default_disabled_and_missing_binary_is_nonfatal(fake_install, monkeypatch):
    root, home = fake_install

    async def exercise():
        manager = runtime.MobileRuntime(Link(None, root))
        assert manager.project == hashlib.sha256(os.path.normcase(str(root)).encode()).hexdigest()
        manager.begin()
        assert not manager.startup and not manager.worker and not home.exists() and not root.exists()
        assert not (await manager.request("status"))["enabled"]
        assert (await manager.request("start"))["issue"] == "missingComponent"
        assert not manager.worker
        with pytest.raises(runtime.LinkError, match="inactive"):
            await manager.request("auto", {"enabled": True})
        await manager.close()
    monkeypatch.setattr(runtime.subprocess, "Popen", lambda *a, **k: pytest.fail("unexpected launch"))
    asyncio.run(exercise())


# Only a fake *parent* can send these commands, no HTTP or network connection.
STUB = r"""
import sys,json
def read():
    data=sys.stdin.buffer.read(4)
    if len(data)<4:sys.exit(0)
    return json.loads(sys.stdin.buffer.read(int.from_bytes(data,"big")))
def send(**obj):
    b=json.dumps(obj).encode()
    sys.stdout.buffer.write(len(b).to_bytes(4,"big")+b)
    sys.stdout.buffer.flush()
hello=read()
assert hello["kind"]=="mathbank-link-1" and sorted(hello)==["kind","project"]
send(kind="ready")
while True:
    msg=read()
    if msg["action"]=="open":
        send(kind="library",seq=7,pairing="1"*32,scope="read",body={"action":"config"})
        result=read()
        assert result["kind"]=="reply" and result["seq"]==7 and result["body"]=={"version":"A"}
    send(kind="state",seq=msg["seq"],state={"phase":"choose","mode":"choose"})
"""


def test_restart_recovers_consent_per_project_and_reaps_child(fake_install, monkeypatch):
    root, home = fake_install
    home.mkdir()
    processes = []

    def fake_spawn(*args):
        p = subprocess.Popen([sys.executable, "-IB", "-c", STUB], cwd=home,
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        print("mobile-runtime-isolated-pipe", p.pid)
        processes.append(p)
        return p

    async def read(action, data, owner):
        assert action == "config" and owner.pairing == "1" * 32
        return {"version": "A"}

    async def exercise():
        monkeypatch.setattr(runtime, "_spawn", fake_spawn)
        link = Link(SimpleNamespace(read=read), root)
        manager = runtime.MobileRuntime(link)
        try:
            first, second = await asyncio.gather(manager.request("start"), manager.request("start"))
            token = first["generation"]
            assert token == second["generation"] and len(processes) == 1
            assert (await manager.request("open", generation=token))["enabled"]
            assert (await manager.request("auto", {"enabled": True}, generation=token))["autoStart"]
            assert not runtime.MobileRuntime(Link(None, root / "other")).auto
        finally:
            await manager.close()
        assert processes[-1].returncode == 0
        manager = runtime.MobileRuntime(link)
        try:
            manager.begin()
            await manager.startup
            current = (await manager.request("status"))["generation"]
            assert len(processes) == 2 and current != token
            with pytest.raises(runtime.LinkError, match="stale"):
                await manager.request("stop", generation=token)
            assert not (await manager.request("stop", generation=current))["autoStart"]
            assert processes[-1].returncode == 0
        finally:
            await manager.close()
        assert not runtime.MobileRuntime(link).auto

    asyncio.run(exercise())


def test_malformed_autostart_never_creates_a_process(fake_install):
    root, home = fake_install
    home.mkdir()
    manager = runtime.MobileRuntime(Link(None, root))
    for raw in (b"bad", b'{"enabled":true}', b'{"enabled":true,"project":"different"}', b"x" * 4096):
        manager.preference.write_bytes(raw)
        assert runtime.MobileRuntime(Link(None, root)).auto is False
        assert manager.preference.read_bytes() == raw
