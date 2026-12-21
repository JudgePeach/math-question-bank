"""Opt-in Playwright regression. Both the app and assistant profiles are disposable."""

import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import time
import urllib.request
import uuid

import pytest


ROOT = Path(__file__).resolve().parents[1]
pytestmark = pytest.mark.skipif(os.environ.get("MATHBANK_TEST_MCP_BROWSER") != "1",
                                reason="optional local Playwright and browser engines")


@pytest.fixture
def assistant_app(tmp_path):
    root = tmp_path / "临时 MathBank"
    home = tmp_path / "isolated-account"
    root.mkdir()
    home.mkdir()
    for directory in ("mathbank", "templates", "static"):
        shutil.copytree(ROOT / directory, root / directory,
                        ignore=shutil.ignore_patterns("__pycache__", "uploads", "test_uploads", "*.pyc", "*.db*", ".env*"))
    shutil.copy2(ROOT / "main.py", root)
    (root / "scripts").mkdir()
    shutil.copy2(ROOT / "scripts" / "mathbank_mcp.py", root / "scripts")
    wb = home / ".workbuddy" / "mcp.json"
    wb.parent.mkdir()
    wb.write_text('{"mcpServers":{"fixture":{"env":{"secret":"DO_NOT_SHOW"}}}}', encoding="utf-8")
    env = dict(os.environ, HOME=str(home), USERPROFILE=str(home), APPDATA=str(home / "AppData/Roaming"),
               LOCALAPPDATA=str(home / "AppData/Local"),
               CODEX_HOME=str(home / ".codex"))
    env.pop("CLAUDE_CONFIG_DIR", None)
    env.pop("PYTHONPATH", None)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    url = f"http://127.0.0.1:{port}"
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    launch_id = env["MATHBANK_LAUNCH_ID"] = uuid.uuid4().hex
    with (root / "server.log").open("wb") as log:
        server = subprocess.Popen(
            [os.environ.get("MATHBANK_TEST_PYTHON", sys.executable), "-B", "-m", "uvicorn",
             "main:app", "--host", "127.0.0.1", "--port", str(port)],
            cwd=root, env=env, stdout=log, stderr=subprocess.STDOUT,
        )
        print("assistant-browser", launch_id[:8], "isolated app PID", server.pid, flush=True)
        try:
            deadline = time.monotonic() + 45
            while time.monotonic() < deadline and server.poll() is None:
                try:
                    with opener.open(url + "/healthz", timeout=1) as response:
                        health = json.load(response)
                    if health["ready"] and health["server_instance_id"] == launch_id:
                        break
                except (OSError, ValueError):
                    pass
                time.sleep(.1)
            else:
                pytest.fail((root / "server.log").read_text(encoding="utf-8", errors="replace")[-1200:])
            yield url, wb
        finally:
            if server.poll() is None:
                try:
                    token = (root / ".system_generated" / "local_token").read_text().strip()
                    req = urllib.request.Request(url + "/api/shutdown", data=b"", headers={
                        "X-Local-Token": token, "X-MathBank-Launch-ID": launch_id})
                    with opener.open(req, timeout=3):
                        pass
                    server.wait(timeout=10)
                except (OSError, subprocess.TimeoutExpired):
                    server.terminate()
                    server.wait(timeout=10)


def test_local_setup_without_overwriting_settings(assistant_app):
    from playwright.sync_api import sync_playwright, expect

    url, wb = assistant_app
    engine = os.environ.get("MATHBANK_TEST_ENGINE", "chromium")
    with sync_playwright() as pw:
        browser = getattr(pw, engine).launch(executable_path=os.environ.get("MATHBANK_TEST_BROWSER_PATH"))
        try:
            page = browser.new_page(viewport={"width": 1440, "height": 960})
            page.set_default_timeout(10000)
            errors, saves = [], []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.on("request", lambda r: saves.append(r.url) if r.url.endswith("/settings/save") else None)
            page.route("**/api/version/check-update", lambda r: r.fulfill(json={"has_update": False}))
            page.goto(url)
            page.locator("#appNavSettings").click()
            page.locator("#settingsDeepseekKey").fill("preserve-unsaved")
            page.locator("#btn-settings-assistant").click()
            state = page.locator("#assistantState")
            feedback = page.locator("#assistantFeedback")
            expect(state).to_have_text("未配置")
            expect(page.locator("#btnSettingsSave")).to_be_hidden()
            assert "DO_NOT_SHOW" not in page.locator("#settings-tab-assistant").text_content()
            page.locator("#assistantCheck").click()
            expect(feedback).to_contain_text("请点击「一键配置」")
            assert "mathbank" not in json.loads(wb.read_bytes())["mcpServers"]
            page.locator("#assistantConfigure").click()
            expect(state).to_have_text("已配置")
            expect(feedback).to_contain_text("22 个工具")
            servers = json.loads(wb.read_text(encoding="utf-8"))["mcpServers"]
            assert servers["mathbank"]["type"] == "stdio" and "fixture" in servers
            page.locator("#assistantCheck").click()
            expect(feedback).to_contain_text("请在助手内提问")
            page.once("dialog", lambda dialog: dialog.accept())
            page.locator("#assistantRemove").click()
            expect(state).to_have_text("未配置")
            assert list(json.loads(wb.read_text(encoding="utf-8"))["mcpServers"]) == ["fixture"]
            page.locator('[data-client="antigravity"]').click()
            expect(page.locator("#assistantGuide")).to_contain_text(".gemini/config/mcp_config.json")
            page.locator("#assistantConfigure").click()
            expect(state).to_have_text("已配置")
            ag = wb.parents[1] / ".gemini/config/mcp_config.json"
            assert json.loads(ag.read_bytes())["mcpServers"]["mathbank"]["args"] == servers["mathbank"]["args"]
            page.once("dialog", lambda dialog: dialog.accept())
            page.locator("#assistantRemove").click()
            expect(state).to_have_text("未配置")
            assert not json.loads(ag.read_bytes())["mcpServers"]
            for client in ("codex", "claude_code", "claude_desktop"):
                page.locator(f'[data-client="{client}"]').click()
                expect(page.locator("#settings-tab-assistant")).to_have_attribute("aria-busy", "false")
                expect(state).to_have_text("未配置")
                page.locator("#assistantConfigure").click()
                expect(state).to_have_text("已配置")
                page.once("dialog", lambda dialog: dialog.accept())
                page.locator("#assistantRemove").click()
                expect(state).to_have_text("未配置")
            page.locator('[data-client="doubao"]').click()
            expect(page.locator('[data-client="doubao"]')).to_have_attribute("aria-pressed", "true")
            expect(state).to_have_text("手动接入")
            expect(page.locator("#assistantConfigure")).to_be_hidden()
            expect(page.locator("#assistantFields button")).to_have_count(4)
            command = page.locator("#assistantCommand").text_content()
            script = page.locator("#assistantArg1").text_content()
            assert command == servers["mathbank"]["command"]
            expected = Path(os.environ.get("MATHBANK_TEST_PYTHON", sys.executable)).absolute()
            # /tmp can be an alias of /private/tmp. Keep the venv directory
            # distinction even when two venv launchers link to the same Python.
            assert Path(command).is_absolute() and Path(command).parent.samefile(expected.parent)
            assert Path(command).samefile(expected)
            assert script == servers["mathbank"]["args"][1]
            assert Path(script) == (wb.parents[2] / "临时 MathBank/scripts/mathbank_mcp.py").resolve()
            expect(page.locator("#assistantGuide")).to_contain_text("本机题库位置")
            page.locator('[data-copy="assistantArg1"]').click()
            expect(page.locator('[data-copy="assistantArg1"]')).to_have_text("已复制")
            for width in (375, 768, 1280):
                page.set_viewport_size({"width": width, "height": 800})
                page.evaluate("document.documentElement.classList.toggle('dark')")
                for client in ("doubao", "antigravity", "codex", "claude_code", "claude_desktop", "other", "workbuddy"):
                    page.locator(f'[data-client="{client}"]').click()
                    expect(page.locator("#settings-tab-assistant")).to_have_attribute("aria-busy", "false")
                    assert page.evaluate("""() => ['settingsForm','settingsScrollableBody','settings-tab-assistant']
                        .every(id=>{ const e = document.getElementById(id); return e.scrollWidth <= e.clientWidth+1; })""")
            page.locator("#btn-settings-api").click()
            expect(page.locator("#settingsDeepseekKey")).to_have_value("preserve-unsaved")
            expect(page.locator("#btnSettingsSave")).to_be_visible()
            page.keyboard.press("Escape")
            expect(page.locator("#settingsModal")).to_be_hidden()
            assert not errors and not saves, (errors, saves)
        finally:
            browser.close()
