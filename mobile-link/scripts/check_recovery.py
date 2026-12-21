"""UI state tests, using synthetic Android bridge responses only on a reserved origin."""
import json
from playwright.sync_api import sync_playwright, expect
from lab import root, out, track

with sync_playwright() as playwright:
    browser=playwright.chromium.launch(channel='chrome')
    try:
        page=browser.new_page(viewport={'width':375,'height':780})
        track('recovery')
        page.set_default_timeout(5000)
        files=root/'web/phone'
        def resource(route):
            name=route.request.url.removeprefix('https://link-ui.test/')
            if name not in ['index.html','logo.png','app.js','ui.css','about.js','about.css','crop.js','crop.css','bank.js','bank.css','fold.js','fold.css']:
                route.abort()
            else:
                route.fulfill(path=files/name)
        page.route('**/*',resource)
        page.add_init_script("""
            window.ops=[];
            window.flow='changed';
            window.MathBankAndroid={post(id,op,payload){
                const data=JSON.parse(payload);
                ops.push(data.op||op);
                const response=op==='api'?(flow==='version'?{state:'idle',protocol:2}:{error:flow}):
                    op==='state'?{state:'Running'}:op==='host'?{host:data.host}:{};
                queueMicrotask(()=>window.mbResponse(id,JSON.stringify(response)));
            }};
        """)
        page.goto("https://link-ui.test/index.html")
        page.locator('#embedded').click()
        page.locator('#begin').click()
        page.locator('#host').fill('desk.mobile-test.ts.net')
        page.locator('#connect').click()
        expect(page.locator('#forget')).to_be_visible()
        page.screenshot(path=out/'identity-changed.png')
        page.evaluate("window.mbResume()")
        assert page.evaluate("ops.filter(op=>op==='status').length") == 1
        page.once('dialog',lambda d:d.dismiss())
        page.locator('#forget').click()
        assert 'forget' not in page.evaluate("ops")
        page.once('dialog',lambda d:d.accept())
        page.locator('#forget').click()
        expect(page.locator('#host')).to_have_value('')
        page.evaluate("window.flow='version'")
        page.locator('#host').fill('desk.mobile-test.ts.net')
        page.locator('#connect').click()
        expect(page.locator('#error')).to_contain_text("通信版本")
        assert page.locator('#forget').is_hidden()
        page.evaluate("window.flow='connection'")
        page.locator('#retry').click()
        expect(page.locator('#pairHelp')).to_contain_text("2 秒后")
        expect(page.locator('#pairHelp')).to_contain_text("4 秒后")
        page.evaluate("window.flow='certificate';window.mbResume()")
        expect(page.locator('#error')).to_contain_text("证书")
        assert page.evaluate("ops.filter(op=>op==='upload'||op==='pair').length")==0
        print("PASS: changed identity, explicit forget, protocol mismatch, network retry, certificate halt")
    finally:
        browser.close()
