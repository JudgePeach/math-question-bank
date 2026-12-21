"""Playwright owner UI and Link subprocess. Only --lan-ip uses a real adapter."""
from pathlib import Path
import base64
import os
import subprocess
import tempfile

from playwright.sync_api import sync_playwright, expect
from check_desktop import App, Phone, requested_address


def check_connection_methods(page):
    intro = page.locator("#linkIntro")
    methods = intro.get_by_role("list", name="手机连接方式")
    items = methods.get_by_role("listitem")
    expect(items).to_have_count(2)
    expect(intro.get_by_role("heading")).to_have_text(["局域网直连", "跨网连接"])
    note = intro.get_by_role("note")
    expect(note).to_contain_text("首次配对")
    first, second = [item.bounding_box() for item in items.all()]
    shared = note.bounding_box()
    if page.viewport_size["width"] > 720:
        assert abs(first["y"] - second["y"]) <= 1 and first["x"] < second["x"]
    else:
        assert first["y"] + first["height"] <= second["y"]
    assert shared["y"] >= max(row["y"] + row["height"] for row in (first, second))
    assert abs(shared["width"] - methods.bounding_box()["width"]) <= 1


def check(app, engine, folder):
    with sync_playwright() as pw:
        channel = os.environ.get("MATHBANK_TEST_CHANNEL", "chrome")
        browser = getattr(pw, engine).launch(**({"channel": channel} if engine == "chromium" else {}))
        try:
            def children(pid):
                if os.name == "posix":
                    command = ["pgrep", "-P", str(pid)]
                else:
                    command = ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
                               f"(Get-CimInstance Win32_Process -Filter 'ParentProcessId={pid}').ProcessId"]
                result = subprocess.run(command, capture_output=True, text=True)
                return [int(value) for value in result.stdout.split() if value.isdigit()]

            # This test script owns the app process and the browser driver.
            drivers = [pid for pid in children(os.getpid()) if pid != app.pid]
            print("link-settings", engine, "driver / browser", [(pid, children(pid)) for pid in drivers], flush=True)
            page = browser.new_page(viewport={"width": 1440, "height": 940})
            page.set_default_timeout(12000)
            errors, saves = [], []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.on("request", lambda r: saves.append(r.url) if r.url.endswith("/settings/save") else None)
            page.route("**/api/version/check-update", lambda r: r.fulfill(json={"has_update": False}))
            page.goto(app.url)
            locate = lambda name: page.locator("#" + name)
            click = lambda name: locate(name).click()

            def screenshot(name):
                if folder:
                    page.screenshot(path=Path(folder) / (engine + "-" + name + ".png"))

            def layout(width, height):
                page.set_viewport_size({"width": width, "height": height})
                page.wait_for_timeout(140)
                overflow = page.evaluate("""() => ['settingsForm','settingsScrollableBody','settings-tab-mobile',
                    'linkActive','linkGrant','linkIntro'].map(id=>{ const e=document.getElementById(id);
                    return [id,e.scrollWidth-e.clientWidth]}).filter(row=>row[1]>1)""")
                assert not overflow, (width, overflow)

            click("appNavSettings")
            locate("settingsDeepseekKey").fill("test-unsaved")
            click("btn-settings-mobile")
            expect(locate("linkStatus")).to_have_text("已关闭")
            expect(locate("btnSettingsSave")).to_be_hidden()
            for width in (1440, 1024, 820, 768, 390, 320):
                layout(width, 860)
                check_connection_methods(page)
                if width == 1440:
                    screenshot("off")
                    if folder:
                        page.locator("#settingsModal > .glass-modal").screenshot(
                            path=Path(folder) / (engine + "-settings.png"))
            layout(1440, 920)
            click("linkToggle")
            expect(locate("linkStatus")).to_have_text("待选择")
            assert not locate("linkAuto").is_checked()
            click("linkAuto")
            expect(locate("linkAuto")).to_be_checked()
            network = locate("linkNetwork")
            app.require_adapter(network.locator("option").evaluate_all("items => items.map(item => item.value)"))
            network.select_option(app.ip)
            expect(network).to_have_value(app.ip)
            click("linkLan")
            expect(locate("linkStatus")).to_have_text("局域网已开启")
            expect(locate("linkQR")).to_be_visible()
            page.wait_for_function("document.querySelector('#linkQR').naturalWidth>0")
            rendered = locate("linkQR").screenshot()
            phone = Phone(app.work, base64.b64encode(rendered).decode(), app.ip)
            screenshot("pair")
            click("linkZoom")
            expect(locate("linkLargeQR")).to_be_visible()
            page.keyboard.press("Escape")
            expect(locate("linkLargeQR")).to_be_hidden()
            expect(locate("settingsModal")).to_be_visible()
            click("linkZoom")
            reply = phone.call("pair")
            expect(locate("linkPending")).to_contain_text(reply["code"][:3] + " " + reply["code"][3:])
            expect(locate("linkQR")).to_be_hidden()
            expect(locate("linkLargeQR")).to_be_hidden()
            assert locate("linkLargeQR").get_attribute("src") is None
            locate("linkPending").get_by_role("button", name="允许", exact=True).click()
            expect(locate("linkDevices")).to_contain_text("仅演示")
            assert phone.call()["scope"] == "sample"
            locate("linkDevices").get_by_role("button", name="题库权限").click()
            locate("linkScope").select_option("ocr")
            expect(locate("linkScopeHelp")).to_contain_text("费用")
            locate("linkScope").select_option("paper")
            for width in (1440, 1024, 820, 768, 390, 320):
                layout(width, 844)
                if width == 390:
                    screenshot("narrow")
            layout(1440, 920)
            screenshot("permissions")
            assert locate("linkScope").input_value() == "paper"
            click("linkSave")
            expect(locate("linkDevices")).to_contain_text("查题和组卷")
            assert phone.call()["scope"] == "paper"
            click("linkInvite")
            expect(locate("linkQR")).to_be_visible()
            click("btn-settings-api")
            expect(locate("settingsDeepseekKey")).to_have_value("test-unsaved")
            assert locate("linkQR").get_attribute("src") is None
            expect(locate("btnSettingsSave")).to_be_visible()
            click("btn-settings-mobile")
            expect(locate("linkDevices")).to_contain_text("查题和组卷")
            page.keyboard.press("Escape")
            expect(locate("settingsModal")).to_be_hidden()
            assert locate("linkQR").get_attribute("src") is None
            assert phone.library("search", {"page": 1})["total"] == 0
            click("appNavSettings")
            click("btn-settings-mobile")
            expect(locate("linkDevices")).to_contain_text("查题和组卷")
            page.evaluate("""() => {
                document.documentElement.classList.add('theme-folio','dark');
                document.body.classList.add('dark');
            }""")
            layout(1280, 830)
            screenshot("dark")
            page.once("dialog", lambda dialog: dialog.accept())
            locate("linkDevices").get_by_role("button", name="撤销").click()
            expect(locate("linkDevices")).to_be_empty()
            phone.call(status=403)
            page.once("dialog", lambda dialog: dialog.accept())
            click("linkPause")
            expect(locate("linkStatus")).to_have_text("待选择")
            assert phone.closed()
            page.once("dialog", lambda dialog: dialog.accept())
            click("linkToggle")
            expect(locate("linkStatus")).to_have_text("已关闭")
            assert not app.admin()["autoStart"]
            assert not errors and not saves, (errors, saves)
            print("PASS", engine, "phone settings + LAN + six widths + permissions + stop", flush=True)
        except Exception:
            if 'page' in locals():
                if folder:
                    page.screenshot(path=Path(folder) / (engine + "-failure.png"))
                print("UI errors:", errors, flush=True)
            raise
        finally:
            browser.close()


if __name__ == "__main__":
    ip = requested_address()
    with tempfile.TemporaryDirectory() as directory:
        with App(Path(directory), ip).running() as app:
            check(app, os.environ.get("MATHBANK_TEST_ENGINE", "chromium"), os.environ.get("MATHBANK_LINK_SHOTS"))
