"""Verify the actual license text, navigation and non-network Android path on synthetic data."""
import json
import zipfile
from playwright.sync_api import sync_playwright, expect
from check_browse import assets, bridge, out, root, track


def exercise(pw, engine, android):
    apk = root / "build/phone/MathBank-Link.apk"
    if android:
        with zipfile.ZipFile(apk) as z:
            bundle = json.loads(z.read("assets/licenses.json"))
    else:
        bundle = json.loads((assets / "licenses.json").read_text())
    assert bundle["platform"] == ("android" if android else "web")
    browser = pw.webkit.launch() if engine == "webkit" else pw.chromium.launch(channel="chrome")
    try:
        p = browser.new_page(viewport={"width": 360, "height": 750}, has_touch=True,
                             is_mobile=True, device_scale_factor=1, reduced_motion="reduce")
        track(engine + ("-android-about" if android else "-web-about"))
        p.set_default_timeout(5000)
        errors, network = [], []
        p.on("pageerror", lambda exc: errors.append(str(exc)))

        def route(r):
            key = r.request.url.removeprefix("https://offline.test/")
            network.append(key)
            if not android and key == "v1/status":
                return r.fulfill(json={"protocol":1,"state":"idle"})
            if not android and key == "licenses.json" and network.count(key) == 1:
                return r.fulfill(status=503, content_type="application/json", body="{}")
            file = (assets / key).resolve()
            if assets not in file.parents or not file.is_file():
                return r.abort()
            csp = "default-src 'none'; img-src 'self' data: blob:; script-src 'self'; style-src 'self'; font-src 'self'"
            if not android:
                csp += "; connect-src 'self'"
            r.fulfill(path=file,headers={"Content-Security-Policy":csp})

        p.route("**/*", route)
        if android:
            p.add_init_script(bridge.replace("requests.push({op,...p});",
                "requests.push({op,...p});if(op==='licenses')return reply("+json.dumps(bundle,ensure_ascii=False)+");"))
        p.goto("https://offline.test/index.html")
        if android:
            expect(p.locator(".bk-question")).to_have_count(9)
            p.locator(".bk-question .bk-detail").first.tap()
            expect(p.locator(".bk-reveal[open]")).to_have_count(1)
        assert "licenses.json" not in network
        p.locator("#aboutOpen").tap()
        if not android:
            expect(p.locator(".about-empty")).to_contain_text("暂时无法读取")
            p.get_by_role("button", name="重新读取").tap()
        expect(p.locator(".about-groups .about-row")).to_have_count(len(bundle["items"]))
        expect(p.locator(".about-summary")).to_contain_text(bundle["version"])
        assert network.count("licenses.json") == (0 if android else 2)
        entry = p.get_by_label("搜索组件或许可证")
        entry.fill("无此组件")
        expect(p.locator(".about-empty")).to_be_visible()
        entry.fill("")
        for w,h in [(320,655),(353,720),(600,573),(719,690),(786,360)]:
            p.set_viewport_size({"width":w,"height":h})
            p.wait_for_timeout(135)
            assert p.evaluate("""() => {
                const targets=['#aboutPage','.about-index','.about-box'];
                return targets.every(q=>document.querySelector(q).scrollWidth<=document.querySelector(q).clientWidth+1);
            }""")
        p.set_viewport_size({"width":390,"height":830})
        p.wait_for_timeout(150)
        p.locator(".about-index").evaluate("e=>e.scrollTop=0")
        p.screenshot(path=out/("about-"+engine+"-"+bundle["platform"]+".png"))
        for i,record in enumerate([bundle["project"],*bundle["items"]]):
            row=p.locator(".about-row").nth(i)
            row.scroll_into_view_if_needed()
            row.click()
            expect(p.locator(".about-name")).to_have_text(record["name"])
            docs=p.locator(".about-doc pre")
            assert docs.all_text_contents()==[doc["text"] for doc in record["documents"]],record["name"]
            assert p.locator(".about-detail").evaluate("e=>e.scrollWidth<=e.clientWidth+1")
            p.locator("#aboutBack").tap()
        entry.fill("katex")
        p.locator(".about-groups .about-row").last.click()
        expect(p.locator(".about-doc pre")).to_contain_text("Reserved Font Name")
        if android:
            p.evaluate("window.mbBack('system')")
        else:
            p.evaluate("history.back()")
        expect(entry).to_have_value("katex")
        expect(p.locator(".about-index")).to_be_visible()
        p.locator("#aboutBack").tap()
        expect(p.locator("#aboutPage")).to_be_hidden()
        assert not p.locator(".page").evaluate("e => e.inert")
        p.locator("#aboutOpen").tap()
        expect(entry).to_have_value("katex")
        assert network.count("licenses.json") == (0 if android else 2)
        p.locator("#aboutBack").tap()
        if android:
            assert p.evaluate("requests.filter(r=>r.op==='licenses').length")==1
            assert not p.evaluate("requests.some(r=>['write','upload','ocr'].includes(r.body?.action))")
            expect(p.locator(".bk-reveal[open]")).to_have_count(1)
        assert not errors,errors
        print("PASS",engine,bundle["platform"],len(bundle["items"]),"components and project, full text, search, resize, back")
    finally:
        browser.close()


if __name__ == "__main__":
    with sync_playwright() as pw:
        for name in ("chromium","webkit"):
            for native in (True,False):
                exercise(pw,name,native)
