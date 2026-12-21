"""Verify fast mobile reads, invalidation and compatibility on disposable data."""
from pathlib import Path
import os
import time
from playwright.sync_api import expect, sync_playwright
from lab import cfg, admin, track, host

fixture = Path(os.environ["MATHBANK_LINK_FIXTURE"]).resolve()
assert str(fixture).startswith("/private/tmp/mbl.") and fixture.name == "mobile-link"
assert cfg["web"].startswith("127.0.0.1:") and admin()["library"]
admin("open")

with sync_playwright() as pw:
    browser = pw.webkit.launch(proxy={"server": "http://" + cfg["web"]})
    p = browser.new_page(viewport={"width":390, "height":844}, has_touch=True, is_mobile=True,
                         ignore_https_errors=True)
    p.set_default_timeout(8500)
    track("speed-guards")
    errors = []
    p.on("pageerror", lambda exc: errors.append(str(exc)))
    p.add_init_script("""
        window.actions=[];
        const oldFetch=window.fetch.bind(window);
        window.fetch=async (path,options)=>{
          if(path==='/v1/library'){
            const b=JSON.parse(options.body);
            actions.push(b.action);
            if(b.action==='image'&&window.pauseFigure)await window.pauseFigure;
          }else if(path==='/v1/status')actions.push('status');
          return oldFetch(path,options);
        };
        const clock=Date.now;
        window.jump=0;
        Date.now=()=>clock()+window.jump;
    """)
    def tap(label):
        p.get_by_role("button", name=label, exact=True).first.tap()
    def calls():
        return p.evaluate("actions.slice()")
    def wait(expression):
        deadline = time.monotonic()+8
        while time.monotonic()<deadline:
            if p.evaluate(expression):
                return
            p.wait_for_timeout(50)
        raise AssertionError((expression,calls()))
    def home():
        expect(p.locator(".bk-question")).to_have_count(12)
    def picture():
        wait("""() => {
            const i=document.querySelector('.bk-body .bk-picture');
            return i&&i.complete&&!i.hidden&&i.naturalWidth>0;
        }""")
    def back():
        p.evaluate("window.mbBack('button')")
        home()
    quick = p.locator(".bk-question .bk-stem")
    device = None
    try:
        p.goto("https://"+host+"/")
        p.locator("#request").tap()
        expect(p.locator("#number")).to_be_visible()
        code = p.locator("#number").inner_text().replace(" ", "")
        device = next(v for v in admin()["pending"] if v["client"]=="Web" and v["code"]==code)
        admin("allow", device["id"])
        admin("grant", device["id"], "read")
        home()
        p.reload()
        home()
        assert calls()[0]=="status" and not {"config","search"}.intersection(calls()), calls()
        wait("actions.includes('image')")
        quick.first.tap()
        picture()
        back()
        quick.first.tap()
        picture()
        back()
        assert calls().count("image")==1 and "detail" not in calls(), calls()
        print("PASS first screen, reused detail and image")
        p.evaluate("window.jump=30000")
        quick.first.tap()
        picture()
        back()
        assert calls().count("detail")==1 and calls().count("image")==1, calls()
        # A tap while a speculative image is pending must reuse its promise.
        p.evaluate("()=>{window.pauseFigure=new Promise(done=>window.finishFigure=done)}")
        tap("刷新")
        wait("actions.filter(a=>a==='image').length===2")
        quick.first.tap()
        expect(p.locator(".bk-body h2")).to_be_visible()
        p.evaluate("window.finishFigure()")
        picture()
        back()
        assert calls().count("search")==1 and calls().count("image")==2, calls()
        print("PASS expired detail with inline figure, explicit refresh and in-flight coalescing")
        query = p.get_by_role("searchbox",name="搜索题库")
        query.focus()
        query.evaluate("""input=>{
            input.dispatchEvent(new Event('compositionstart'));
            input.value='集合';
            input.dispatchEvent(new InputEvent('input',{data:'集',isComposing:true}));
        }""")
        p.wait_for_timeout(500)
        assert calls().count("search")==1, calls()
        query.evaluate("input=>input.dispatchEvent(new Event('compositionend'))")
        wait("actions.filter(a=>a==='search').length===2")
        tap("搜索")
        expect(p.locator(".bk-meta span")).to_contain_text("16,067")
        assert calls().count("search")==2, calls()
        tap("搜索")
        home()
        assert calls().count("search")==2, calls()
        p.evaluate("window.dispatchEvent(new Event('offline'))")
        tap("搜索")
        home()
        assert calls().count("search")==3, calls()
        print("PASS IME, debounced exact search, reuse and offline reset")
        assert not set(calls())-{"image","detail","status","search"}, calls()
        assert not p.evaluate("Object.keys(localStorage).some(k=>k.startsWith('bank.'))")
        # Verify the order and count over the *whole* synthetic database. At
        # least 34,967 consecutive newest questions are excluded by the second
        # rule, so filtering only the current twelve cannot satisfy this test.
        query.fill("")
        p.locator(".bk-filter summary").tap()
        for field,mode,term in (("content","include","集合"),("source","exclude","合成练习 · 1")):
            tap("＋ 添加条件")
            p.get_by_label("匹配字段").last.select_option(field)
            p.get_by_label("匹配方式").last.select_option(mode)
            p.get_by_label("条件关键词").last.fill(term)
        tap("应用筛选")
        matches=[i for i in range(134967,0,-1) if i%7==2 and (134967-i)%12 not in (0,4)
                 and not str(i).startswith("1")]
        expect(p.locator(".bk-meta span")).to_contain_text(f"{len(matches):,}")
        for offset in (0,12):
            if offset:
                tap("下一页")
            expect(p.locator(".bk-question strong").first).to_contain_text(f"第 {matches[offset]} 题")
            assert [int(s.split()[1]) for s in p.locator(".bk-question strong").all_text_contents()] == matches[offset:offset+12]
        p.locator(".bk-applied button").last.tap()
        expect(p.locator(".bk-meta span")).to_contain_text("16,067")
        before=len(calls())
        tap("展开题目")
        tap("显示答案")
        expect(p.locator(".bk-solution").first).to_contain_text("交集")
        assert not {"detail","write","ocr"}.intersection(calls()[before:]), calls()
        print("PASS whole-library include/exclude, pagination, removal and inline answer",len(matches))
        admin("grant",device["id"],"sample")
        p.locator("#ping").tap()
        expect(p.locator("#bank")).to_be_hidden()
        expect(p.locator("#bank")).to_be_empty()
        p.evaluate("window.mbBack('system')")
        expect(p.locator(".bk-body")).to_have_count(0)
        assert not errors,errors
        print("PASS grant downgrade and no persistent read cache")
    finally:
        browser.close()
        if device:
            admin("revoke", device["id"])
