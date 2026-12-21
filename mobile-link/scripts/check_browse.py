"""Phone question reading and combined search with a synthetic Android bridge only."""
import json
import os
import subprocess
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

root = Path(__file__).resolve().parents[1]
assets = root / "web" / "phone"
out = root / "build" / "check"
out.mkdir(parents=True, exist_ok=True)
config = dict(types=[dict(value="multi", label="多选题"), dict(value="long", label="解答题")],
              difficulty=[dict(value="hard", label="挑战题")], curriculum={},
              keyword_rules=dict(limit=8, length=64))
stems = [
    r"在平面直角坐标系 $xOy$ 中，已知椭圆 $C:\dfrac{x^2}{4}+y^2=1$，点 $A,B$ 分别为椭圆的左、右顶点。过点 $P(0,2)$ 作椭圆的两条切线，切点为 $M,N$，下列结论正确的是\paren"
    r"\begin{choices}\item $|AB|=4$\item $MN\parallel AB$\item $|MN|=2$\item 三角形 $PMN$ 是等边三角形\end{choices}",
    r"设 $a,b$ 为正数，且 $a+b=4$。求 $\dfrac{1}{a}+\dfrac{1}{b}$ 的最小值，并分别用基本不等式和函数的单调性说明理由，写出等号成立的条件。"
    r"若将 $4$ 换成正数 $t$，上述结论如何变化？",
    "第一行\n第二行\n第三行\n" + r"第四行 $\dfrac{x^{2}+1}{\sqrt{1+y^{2}}}$" + "\n第五行不应露出\n第六行",
    "第一行\n第二行\n第三行\n" + r"$$\sum_{i=1}^{n}\frac{1}{i^2}$$" + "\n下一行不应露出",
    "第一行\n第二行\n第三行\n第四行\n" + r"$\dfrac{1}{\dfrac{1}{x}+1}$ 第五行不应露出",
    "短题，求 $1+1$。",
    "已知点 A<sub>1</sub>，点 B<sup>2</sup>。" * 18,
    "过长题目摘要。" * 100,
    "完整题目由电脑按需提供。",
]
questions = [dict(id=i+1, seq_num=24-i, question_type="multi" if not i else "long", difficulty="hard",
                  source="圆锥曲线 · 切线与弦" if not i else "高三数学 · 专题练习", content=s,
                  images=[], image_count=0, knowledge_points=[], edit_revision="test",
                  answer_markdown=(r"选 A、B。切点的纵坐标均为 $\dfrac{1}{2}$，故 $|MN|=2\sqrt{3}$。" if not i else
                                   "" if i == 5 else r"测试解析 $x=2$。"),
                  review="两切点关于 $y$ 轴对称。" if not i else "") for i,s in enumerate(stems)]
for q in questions[-2:]:
    del q["edit_revision"]
    q["truncated"] = True

bridge = """
window.requests=[];
window.flow='edit';
window.retain=false;
const page=PAGE;
const host='desk.mobile-test.ts.net';
const pairing='a'.repeat(32);
window.MathBankAndroid={post(id,op,s){
 const p=JSON.parse(s),reply=d=>window.mbResponse(id,JSON.stringify(d));
 requests.push({op,...p});
 const status={state:'ready',protocol:1,pairing,scope:flow,route:'derp'};
 if(op==='restore')return reply({host,mode:'embedded',
   resume:sessionStorage.getItem('manualStop')!=='yes'});
 if(op==='background'){
   if('enabled' in p)retain=p.enabled;
   return reply({enabled:retain});
 }
 if(op==='state')return reply({state:'Running'});
 if(op==='api')return reply(p.home?{...status,home:page}:status);
 if(op==='library'){
   const {action,data}=p.body;
   if(action==='search'){
     const items=data.rules?.length?[page.items[data.rules[0].operator==='include'?0:1]]:page.items;
     return reply({...page,items,total:items.length});
   }
   if(action==='detail'){
     const q=page.items.find(q=>q.id===data.id);
     const ready=()=>reply({...q,edit_revision:'full',content:'按需取回的完整题干 '+q.id});
     if(data.id===9&&!window.tried){window.tried=true;return reply({error:'unavailable'})}
     if(data.id===8&&!window.finishDetail){window.finishDetail=ready;return}
     return ready();
   }
 }
 reply({});
}};
""".replace("PAGE", json.dumps(dict(items=questions, total=9, page=1, total_pages=1, config=config),ensure_ascii=False))

def track(label):
    children = {str(os.getpid())}
    rows = [r.strip().split(None, 2) for r in subprocess.check_output(
        ["ps", "-axo", "pid=,ppid=,comm="], text=True).splitlines() if r.strip()]
    for _ in range(5):
        children.update(pid for pid, ppid, _ in rows if ppid in children)
    with (out / "processes.log").open("a") as log:
        print("phone-browse", label, sorted(children), "isolated reading tests", file=log)


def check_toolbar(p, engine):
    """A native host has padded its WebView before it receives CSS insets."""
    session=p.context.new_cdp_session(p) if engine=="chromium" else None
    for w,h,top,side in [(353,520,33,0),(758,330,0,47),(390,510,48,0),(360,490,0,0)]:
        p.set_viewport_size({"width":w,"height":h})
        if session:
            session.send("Emulation.setSafeAreaInsetsOverride",{
                "insets":{"top":top,"left":side,"bottom":23}})
        p.evaluate("scrollTo(0,360)")
        p.evaluate("() => new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(done)))")
        geometry=p.evaluate("""() => {
            const tools=document.querySelector('.bk-toolbar');
            const rect=tools.getBoundingClientRect();
            const page=getComputedStyle(document.querySelector('.page'));
            return {offset:rect.top, padding:page.paddingTop, left:page.paddingLeft,
                    hit:tools.contains(document.elementFromPoint(innerWidth/2,1)),
                    nav:getComputedStyle(document.querySelector('.bk-nav')).paddingBottom};
        }""")
        assert abs(geometry["offset"])<1 and geometry["hit"],(engine,w,top,geometry)
        assert geometry["padding"]=="0px" and geometry["nav"]=="6px",(engine,w,geometry)
        assert geometry["left"] in ("12px","16px")
    if session:
        session.send("Emulation.setSafeAreaInsetsOverride",{"insets":{}})
        session.detach()
    p.set_viewport_size({"width":360,"height":792})
    p.evaluate("scrollTo(0,0)")


def run(pw,engine):
    browser = pw.webkit.launch() if engine=="webkit" else pw.chromium.launch(channel="chrome")
    try:
        p=browser.new_page(viewport={"width":360, "height":792}, has_touch=True, is_mobile=True,
                           device_scale_factor=2, reduced_motion="reduce")
        track(engine)
        errors=[]
        p.on("pageerror",lambda e: errors.append(str(e)))
        def resource(route):
            name=route.request.url.removeprefix("https://phone.test/")
            path=(assets/name).resolve()
            if assets not in path.parents or not path.is_file():
                return route.abort()
            route.fulfill(path=path,headers={"Content-Security-Policy":
                "default-src 'none'; script-src 'self'; style-src 'self'; font-src 'self'; img-src 'self' data: blob:"})
        p.route("**/*",resource)
        p.add_init_script(bridge)
        p.set_default_timeout(4500)
        p.goto("https://phone.test/index.html")
        cards=p.locator(".bk-question")
        first=cards.first
        expect(cards).to_have_count(len(stems))
        p.evaluate("() => document.fonts.ready")
        def shot(name):
            p.evaluate("() => new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(done)))")
            p.screenshot(path=out/(engine+"-"+name+".png"))
        def back():
            return p.evaluate("window.mbBack('system')")
        def click(label,area=None):
            (area or p).get_by_role("button",name=label,exact=True).first.tap()
        def no_overflow():
            assert p.evaluate("document.documentElement.scrollWidth<=innerWidth+1")
        assert p.locator(".bk-stem .katex .mathnormal").first.evaluate("""async n => {
            await document.fonts.ready;
            return getComputedStyle(n).fontFamily.startsWith('"STIX Two Math"') &&
                [...document.fonts].filter(f => f.family.includes('STIX Two Math') && f.status === 'loaded').length >= 2;
        }""")
        p.locator("#path").tap()
        expect(p.locator("#routeInfo")).to_contain_text("无法读取题目")
        assert back()
        expect(p.locator("#routeInfo")).to_be_hidden()
        click("连接设置")
        expect(p.locator("#hold")).to_have_attribute("aria-checked","false")
        p.locator("#hold").tap()
        expect(p.locator("#hold")).to_have_attribute("aria-checked","true")
        click("返回题库")
        for width in (320,360,390,430,768,360):
            p.set_viewport_size({"width":width,"height":792})
            no_overflow()
            assert p.locator(".bk-stem .bk-math").nth(5).evaluate("n=>n.clientHeight<50")
            # Compare against a naturally sized four-line copy, with either a
            # tall fraction or a display formula on the boundary, then a tall fifth.
            heights=p.locator(".bk-stem .bk-math").evaluate_all(r"""nodes=>nodes.slice(2,5).map((node,i)=>{
                const expected=node.cloneNode(true);
                expected.style.webkitLineClamp='unset';
                if(i<2)expected.lastChild.remove();
                else expected.textContent='第一行\n第二行\n第三行\n第四行';
                node.after(expected);
                const h=[node.clientHeight,expected.clientHeight];
                expected.remove();
                return h;
            })""")
            assert all(abs(a-b)<=1 for a,b in heights),(engine,width,heights)
            # Wrapping a whole long sum in an inline-block would count its
            # many internal rows as a single line and defeat the clamp.
            lines=first.locator(".bk-stem .bk-math").evaluate(r"""n=>{
                const probe=n.cloneNode();
                probe.append('第一行\n第二行\n第三行\n');
                const formula=document.createElement('span');
                formula.className='bk-eq';
                katex.render('x_1+x_2+'.repeat(24)+'x_3',formula);
                probe.append(formula);
                n.after(probe);
                const count=probe.clientHeight/parseFloat(getComputedStyle(probe).lineHeight);
                probe.remove();
                return count;
            }""")
            assert abs(lines-4)<.08,(engine,width,lines)
            if width==360:
                shot("home")
                first.evaluate("e=>e.scrollIntoView()")
                shot("four")
                cards.nth(2).evaluate("e=>e.scrollIntoView()")
                shot("formulas")
                p.evaluate("scrollTo(0,0)")
        click("展开题目",first)
        expect(first.locator(".bk-full")).to_contain_text("等边三角形")
        expect(first.locator(".bk-solution")).to_be_empty()
        click("显示答案",first)
        expect(first.locator(".bk-solution")).to_contain_text("选 A、B")
        expect(first.locator(".bk-solution")).to_contain_text("教师评析")
        first.evaluate("e=>e.scrollIntoView()")
        shot("expand")
        click("详情",first)
        expect(p.locator(".bk-reveal[open]")).to_have_count(1)
        shot("detail")
        check_toolbar(p,engine)
        click("下一题")
        expect(p.locator(".bk-reveal[open]")).to_have_count(1)
        assert back()
        expect(first.locator(".bk-solution")).to_be_visible()
        assert back()
        expect(first.locator(".bk-solution")).to_be_hidden()
        assert back()
        expect(p.locator(".bk-expanded")).to_have_count(0)
        assert not p.evaluate("requests.some(r=>r.body?.action==='detail')")
        click("展开题目",cards.nth(5))
        expect(cards.nth(5)).to_contain_text("暂无答案")
        click("收起题目",cards.nth(5))
        click("展开题目",cards.nth(7))
        click("收起题目",cards.nth(7))
        p.evaluate("finishDetail()")
        expect(cards.nth(7).locator(".bk-full")).to_be_empty()
        click("展开题目",cards.nth(7))
        expect(cards.nth(7)).to_contain_text("按需取回的完整题干")
        click("展开题目",cards.nth(8))
        click("重新读取",cards.nth(8))
        expect(cards.nth(8)).to_contain_text("按需取回的完整题干")
        p.locator(".bk-filter summary").tap()
        click("＋ 添加条件")
        click("应用筛选")
        expect(p.locator(".bk-rule-error")).to_contain_text("空白条件")
        p.get_by_label("匹配字段").first.select_option("content")
        p.get_by_label("条件关键词").first.fill("椭圆")
        click("＋ 添加条件")
        p.get_by_label("匹配字段").last.select_option("source")
        p.get_by_label("匹配方式").last.select_option("exclude")
        p.get_by_label("条件关键词").last.fill("模拟卷")
        expect(p.locator(".bk-rule-error")).to_have_count(0)
        p.get_by_label("条件关键词").last.blur()
        p.locator(".bk-filter").evaluate("e=>e.scrollIntoView()")
        shot("rules")
        click("应用筛选")
        expect(cards).to_have_count(1)
        expect(first).to_contain_text("第 24 题")
        assert p.evaluate("requests.filter(r=>r.body?.action==='search').at(-1).body.data.rules") == [
            dict(field="content",operator="include",keyword="椭圆"),
            dict(field="source",operator="exclude",keyword="模拟卷")]
        p.locator(".bk-filter summary").tap()
        p.get_by_label("匹配方式").first.select_option("exclude")
        click("应用筛选")
        expect(first).to_contain_text("第 23 题")
        p.locator(".bk-applied button").last.tap()
        expect(p.locator(".bk-applied button")).to_have_count(1)
        p.locator(".bk-filter summary").tap()
        for _ in range(7):
            click("＋ 添加条件")
        expect(p.locator(".bk-new-rule")).to_be_disabled()
        for width in (320,360,390,430,768):
            p.set_viewport_size({"width":width,"height":792})
            no_overflow()
        # Return to the outer display for the single-column inline controls.
        p.set_viewport_size({"width":360,"height":792})
        click("重置")
        expect(cards).to_have_count(len(stems))
        click("展开题目",first)
        click("显示答案",first)
        p.evaluate("window.mbSuspend();window.flow='sample'")
        before=p.evaluate("requests.length")
        p.evaluate("window.dispatchEvent(new Event('online'))")
        assert p.evaluate("requests.length")==before
        p.evaluate("window.mbResume()")
        expect(p.locator("#bank")).to_be_empty()
        assert not p.evaluate("Object.keys(localStorage).some(k=>k.startsWith('bank.'))")
        # Native manual stop wins over an unflushed WebView preference.
        p.evaluate("sessionStorage.setItem('manualStop','yes');localStorage.setItem('link.connect','yes')")
        p.reload()
        expect(p.locator('#begin')).to_have_text('重新连接上次电脑')
        assert p.evaluate("requests.map(row=>row.op)")==["restore"]
        assert not errors,errors
        print("PASS",engine,"list, answers, details, pending/cancel/retry, rules, cache, downgrade")
    finally:
        browser.close()

if __name__=="__main__":
    with sync_playwright() as pw:
        for name in ("chromium","webkit"):
            run(pw,name)
