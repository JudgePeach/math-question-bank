"""Regression tests for book and tabletop layouts using only synthetic phone data.

Run scripts/math.sh in an isolated source tree before running this file.
The window/hinge events are simulated. Real APK tests additionally use an AVD.
"""
from playwright.sync_api import sync_playwright, expect
from check_browse import assets, bridge, out, track

OUTER = (353, 735)
INNER = (719, 702)
ROTATED = (781, 640)


def exercise(pw, engine):
    browser = pw.webkit.launch() if engine == "webkit" else pw.chromium.launch(channel="chrome")
    try:
        page = browser.new_page(
            viewport={"width": OUTER[0], "height": OUTER[1]}, has_touch=True,
            is_mobile=True, device_scale_factor=2, reduced_motion="reduce",
        )
        track(engine + "-fold")
        page.set_default_timeout(4500)
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))

        def resource(route):
            name = route.request.url.removeprefix("https://fold.test/")
            path = (assets / name).resolve()
            if assets not in path.parents or not path.is_file():
                return route.abort()
            route.fulfill(path=path, headers={"Content-Security-Policy":
                "default-src 'none'; script-src 'self'; style-src 'self'; font-src 'self'; img-src 'self' data: blob:"})
        page.route("**/*", resource)
        page.add_init_script(bridge + """
          page.items[0].answer_markdown+='\\n'+'按等号成立条件分类讨论。'.repeat(35);
          page.items[1].answer_markdown='利用基本不等式。';
        """)
        page.goto("https://fold.test/index.html")
        page.evaluate("() => document.fonts.ready")
        find = page.locator
        panels = find(".bk-panes")
        work = find(".bk-work")
        current = find(".fold-current")
        catalog = find('[data-scene="home"]')

        def tap(name, within=None):
            (within or page).get_by_role("button", name=name, exact=True).first.tap()

        def resize(size):
            page.set_viewport_size({"width": size[0], "height": size[1]})
            page.evaluate("() => new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(done)))")
            page.wait_for_timeout(100)
            assert page.evaluate("document.documentElement.scrollWidth<=innerWidth+1"), (engine, size)

        def check_mode(expected):
            expect(work).to_have_attribute("data-mode", expected)
            assert page.evaluate("document.documentElement.scrollHeight<=innerHeight+1")
            assert panels.evaluate("""e=>e.children.length===2 && [...e.children].every(
                c=>c.clientHeight>50&&c.scrollWidth<=c.clientWidth+1)"""), (engine, expected)
            for box in find(".fold-strip button").all():
                rect = box.bounding_box()
                assert rect and rect["x"] >= 0 and rect["x"]+rect["width"] <= page.viewport_size["width"]+1

        def back():
            assert page.evaluate("window.mbBack('system')")

        def ink():
            return find("canvas").evaluate("""c=>{
                const a=c.getContext('2d').getImageData(0,0,c.width,c.height).data;
                let total=0,red=0,min=c.width,max=0;
                for(let i=0;i<a.length;i+=4){
                    if(a[i+3]<30)continue;
                    if(a[i]>a[i+2])red++;
                    const x=(i/4)%c.width;total++;min=Math.min(x,min);max=Math.max(x,max);
                }
                return [total,red,min/c.width,max/c.width]
            }""")

        def same_ink(reference):
            # Chrome can rasterize antialiased edges slightly differently after
            # a canvas is re-created. Require matching bounds and both colors.
            sample=ink()
            assert all(abs(x-y)<.003 for x,y in zip(reference[2:],sample[2:])), (reference,sample)
            assert all(abs(x-y)<x*.03 for x,y in zip(reference[:2],sample[:2])), (reference,sample)

        def draw(offset):
            box = find("canvas").bounding_box()
            assert box and box["width"] > 140 and box["height"] > 80
            x = box["x"]+box["width"]*.18
            y = box["y"]+box["height"]*offset
            page.mouse.move(x, y)
            page.mouse.down()
            page.mouse.move(x+64, y+14, steps=9)
            page.mouse.move(x+117, y-26, steps=12)
            page.mouse.up()
        expect(find(".bk-question")).to_have_count(9)
        expect(find(".fold-strip")).to_be_hidden()
        resize((792, 350))
        expect(find(".fold-strip")).to_be_hidden()
        resize(INNER)
        check_mode("browse")
        expect(current.locator("h2")).to_contain_text("第 24 题")
        expect(catalog.locator('[aria-current="true"]')).to_have_count(1)
        assert page.evaluate("!requests.some(x=>x.op==='library')")
        catalog.evaluate("n=>n.scrollTop=355")
        assert current.evaluate("n=>n.scrollTop")==0
        catalog.locator(".bk-stem").nth(1).tap()
        expect(current.locator("h2")).to_contain_text("第 23 题")
        current.locator(".bk-add").tap()
        expect(catalog.locator(".bk-add").nth(1)).to_have_attribute("aria-pressed", "true")
        expect(find('[data-tab="cart"] small')).to_have_text("1")
        tap("上一题", current)
        tap("题解对照")
        check_mode("solve")
        expect(find(".fold-solution .bk-reveal[open]")).to_have_count(1)
        assert current.locator(".bk-reveal").count()==0
        find(".fold-solution").evaluate("n=>n.scrollTop=210")
        assert current.evaluate("n=>n.scrollTop")==0
        assert find(".fold-solution").evaluate("n=>n.scrollTop")>=200
        for size in ((600, 615), (654, 686), (720, 735), ROTATED, (850, 925), INNER):
            resize(size)
            check_mode('solve')
        resize(OUTER)
        expect(find(".fold-strip")).to_be_hidden()
        expect(find(".bk-body h2")).to_contain_text("第 24 题")
        expect(find(".bk-reveal[open]")).to_have_count(1)
        resize(INNER)
        check_mode("solve")
        # Back on the very first frame of a fold must not merely switch
        # reading modes and leave a second Back necessary on the cover.
        page.set_viewport_size({"width":OUTER[0],"height":OUTER[1]})
        back()
        expect(catalog).to_be_visible()
        resize(INNER)
        check_mode('browse')
        catalog.locator('.bk-stem').first.tap()
        expect(current.locator('h2')).to_contain_text("第 24 题")
        print("PASS", engine, "independent scrolling, cart, four-line list and cover continuity")

        tap("双题对比")
        check_mode('compare')
        expect(find(".fold-fixed h2")).to_contain_text("第 24 题")
        catalog.locator(".bk-stem").nth(0).tap()
        expect(find(".bk-notice")).to_contain_text("已固定")
        catalog.locator(".bk-stem").nth(1).tap()
        expect(current.locator("h2")).to_contain_text("第 23 题")
        expect(current.get_by_role("button", name="上一题")).to_be_disabled()
        tap("下一题", current)
        expect(current.locator("h2")).to_contain_text("第 22 题")
        tap("换一题")
        expect(catalog).to_be_visible()
        catalog.get_by_label("搜索题库").fill("函数")
        tap("搜索", catalog)
        expect(find(".fold-fixed h2")).to_contain_text("第 24 题")
        catalog.locator(".bk-stem").nth(3).tap()
        expect(current.locator("h2")).to_contain_text("第 21 题")
        resize(OUTER)
        expect(find(".fold-fixed")).to_have_count(0)
        expect(find(".bk-body h2")).to_contain_text("第 21 题")
        resize(INNER)
        check_mode('compare')
        expect(find(".fold-fixed h2")).to_contain_text("第 24 题")
        tap("取消固定")
        check_mode('browse')
        expect(catalog.get_by_label("搜索题库")).to_have_value("函数")
        tap("清空搜索和筛选")
        check_mode('browse')
        print("PASS", engine, "pin, skip duplicate, change companion, search and restore")

        storage=page.evaluate("JSON.stringify([localStorage, sessionStorage])")
        tap("草稿纸")
        check_mode("pad")
        expect(current.locator(".bk-reveal")).to_be_hidden()
        draw(.36)
        initial = ink()
        assert initial[0]>100 and initial[1]==0, initial
        tap("红笔")
        draw(.65)
        assert ink()[1]>80
        tap("撤销")
        assert ink()[1]==0
        tap("重做")
        assert ink()[1]>80
        tap("橡皮")
        draw(.65)
        assert ink()[1]==0
        tap("撤销")
        a = ink()
        assert a[1]>80
        tap("下一题",current)
        assert ink()[0]==0
        draw(.5)
        tap("上一题",current)
        same_ink(a)
        resize(ROTATED)
        page.evaluate("window.mbTabletop(true)")
        page.wait_for_timeout(180)
        expect(find('.fold-stacked')).to_have_count(1)
        assert panels.evaluate("""p=>{
            const [a,b]=Array.from(p.children,e=>e.getBoundingClientRect());
            return a.bottom<innerHeight/2&&b.top>innerHeight/2
        }""")
        assert ink()[1]>10
        page.evaluate("window.mbTabletop(false)")
        resize(INNER)
        same_ink(a)
        resize(OUTER)
        expect(find("canvas")).to_have_count(0)
        resize(INNER)
        check_mode("pad")
        same_ink(a)
        page.once("dialog",lambda d:d.dismiss())
        tap("清空")
        same_ink(a)
        page.once("dialog",lambda d:d.accept())
        tap("清空")
        assert ink()[0]==0
        back()
        check_mode("browse")
        page.evaluate("window.mbTabletop(true)")
        check_mode("pad")
        expect(find('.fold-stacked')).to_have_count(1)
        page.evaluate("window.mbTabletop(false)")
        check_mode('browse')
        tap("切换上下分栏")
        expect(find('.fold-stacked')).to_have_count(1)
        tap("切换左右分栏")
        expect(find('.fold-stacked')).to_have_count(0)
        tap("单栏")
        expect(find(".fold-current")).to_have_count(0)
        tap("开启双栏")
        check_mode('browse')
        assert page.evaluate("JSON.stringify([localStorage, sessionStorage])")==storage
        print("PASS",engine,"pen, eraser, undo, redo, per-question sketch, rotation, hinge, clear and single-column")

        tap("录题")
        check_mode('editor')
        stem=find('textarea').first
        stem.fill('独立演算 $x^2+1$')
        expect(find('.fold-preview .katex').first).to_be_visible()
        page.evaluate('window.mbKeyboard(true)')
        resize((719,345))
        check_mode("editor")
        page.evaluate('window.mbKeyboard(false)')
        stem.blur()
        resize(OUTER)
        expect(stem).to_have_value('独立演算 $x^2+1$')
        resize(INNER)
        expect(find('.fold-preview .katex').first).to_be_visible()
        back()
        check_mode("browse")
        tap('草稿纸')
        draw(.4)
        assert ink()[0]>40
        page.evaluate("window.flow='read'")
        find('#ping').tap()
        expect(find(".bk-role").first).to_have_text("只读")
        expect(find('.bk-add,textarea,canvas,[data-tab=edit]')).to_have_count(0)
        tap("草稿纸")
        assert ink()[0]==0
        page.evaluate("window.flow='sample'")
        find('#ping').tap()
        expect(find('#bank')).to_be_empty()
        assert not page.evaluate("document.body.classList.contains('fold-wide')")
        assert not page.evaluate("""requests.some(r=>r.op==='library'&&!['detail','search','image'].includes(r.body.action))""")
        assert not errors, errors
        print("PASS",engine,"live preview, IME, draft, grant downgrade and no background mutation")
    except Exception:
        print("Errors", errors, "visible", page.locator('body').inner_text()[:220])
        page.screenshot(path=out/(engine+'-fold-failure.png'))
        raise
    finally:
        browser.close()


if __name__=="__main__":
    with sync_playwright() as playwright:
        for engine in ("chromium","webkit"):
            exercise(playwright,engine)
