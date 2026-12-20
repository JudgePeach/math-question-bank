/** Optional real WebView2 test. Pass a MathBank.exe or mathbank-desktop.exe.
 *  Only starts an explicitly owned instance and an empty synthetic library.
 */
import assert from "node:assert/strict";
import {spawn} from "node:child_process";
import {promises as fs} from "node:fs";
import {createServer} from "node:net";
import {tmpdir} from "node:os";
import {join, resolve} from "node:path";
import {setTimeout as pause} from "node:timers/promises";

const supplied = process.argv[2];
assert.ok(supplied, "usage: node native/validation/p10_upstream_theme.mjs <MathBank.exe>");
const source = resolve(supplied);
const host = "127.0.0.1";
async function newPort() {
    const listener = createServer();
    await new Promise((ok, fail) => { listener.once("error", fail); listener.listen(0, host, ok); });
    const {port} = listener.address();
    await new Promise((ok, fail) => listener.close(err => err ? fail(err) : ok()));
    return port;
}

async function wait(fn, label) {
    for (let i = 0; i < 180; i++) {
        try { const value = await fn(); if (value) return value; } catch {}
        await pause(100);
    }
    throw new Error("timed out: " + label);
}

async function debug(port) {
    const url = await wait(async () => {
        const rows = await (await fetch(`http://${host}:${port}/json/list`)).json();
        return rows.find(row => row.type === "page" && row.url.includes("tauri.localhost"))?.webSocketDebuggerUrl;
    }, "owned WebView2 process");
    assert.equal(new URL(url).hostname, host);
    assert.equal(Number(new URL(url).port), port);
    const ws = new WebSocket(url);
    await new Promise((ok, fail) => { ws.addEventListener("open", ok, {once:true}); ws.addEventListener("error", fail, {once:true}); });
    const pending = new Map();
    let id = 0;
    ws.addEventListener("message", ({data}) => {
        const msg = JSON.parse(data);
        const callback = pending.get(msg.id);
        if (!callback) return;
        pending.delete(msg.id);
        if (msg.error) callback.fail(new Error(msg.error.message));
        else callback.ok(msg.result);
    });
    const call = (method, params = {}) => new Promise((ok, fail) => {
        const next = ++id;
        pending.set(next, {ok, fail});
        ws.send(JSON.stringify({id:next, method, params}));
    });
    const evaluate = async expression => {
        const result = await call("Runtime.evaluate", {expression, awaitPromise:true, returnByValue:true});
        if (result.exceptionDetails) throw new Error(result.exceptionDetails.exception?.description || result.exceptionDetails.text);
        return result.result.value;
    };
    return {ws, call, evaluate};
}

const dir = await fs.mkdtemp(join(tmpdir(), "mathbank-theme-regression-"));
const executable = join(dir, "MathBank-theme-fixture.exe");
await fs.copyFile(source, executable);
const port = await newPort();
const env = Object.fromEntries(Object.entries(process.env).filter(([key]) =>
    !/^(MATHBANK_|WEBVIEW2_|PYTHON|NODE)/i.test(key) && !/(_API_KEY|_TOKEN|_BASE_URL)$/i.test(key)));
env.PATH = `${env.SystemRoot}\\System32;${env.SystemRoot}`;
env.WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS = `--remote-debugging-port=${port} --disable-background-networking`;
const child = spawn(executable, ["--new-library", join(dir, "synthetic")], {cwd:dir, env, stdio:"ignore"});
const closed = new Promise(resolveClose => child.on("exit", resolveClose));
let page;
try {
    page = await debug(port);
    const {evaluate, call} = page;
    await call("Page.enable");
    const ready = () => wait(() => evaluate("document.readyState === 'complete' && document.body?.dataset.workspace === 'dashboard' && !!window.MathBankThemes && currentThemeName.textContent.length > 0 && !!window.MathBankClient?.desktop"), "desktop dashboard and theme");
    const measured = () => evaluate("({theme:[...document.body.classList].find(x=>x.startsWith('theme-')),dark:document.body.classList.contains('dark'),visible:dashboardWeekBars.getClientRects().length>0,button:dashboardOpenBank.getClientRects().length>0,display:currentThemeName.textContent,stored:localStorage.getItem('theme-color'),browserColor:document.querySelector('meta[name=theme-color]').content,pressed:themeDropdownMenu.querySelectorAll('button[aria-pressed=true]').length})");
    const reload = async () => { await call("Page.reload"); await pause(350); await ready(); };
    const viewport = async width => {
        await call("Emulation.setDeviceMetricsOverride", {width,height:900,deviceScaleFactor:1,mobile:false});
        await pause(80);
    };
    await viewport(1440);
    await ready();
    assert.deepEqual(await measured(), {theme:"theme-ocean",dark:false,visible:true,button:true,display:"深海蓝",stored:null,browserColor:"#f5f7fb",pressed:1});
    assert.equal(await evaluate("document.body.firstElementChild.id"), "appNavigation");
    assert.equal(await evaluate("document.body.innerText.includes('原生候选版')"), false);
    assert.equal(await evaluate("document.querySelector('#appNavigation').getBoundingClientRect().left"), 0);

    await evaluate("themeDropdownBtn.click(); themeDropdownMenu.querySelector('button[onclick*=crimson]').click()");
    assert.equal(await evaluate("themeDropdownMenu.hidden && document.activeElement === themeDropdownBtn"), true);
    assert.deepEqual(await measured(), {theme:"theme-crimson",dark:false,visible:false,button:false,display:"朱砂红",stored:"crimson",browserColor:"#eeece7",pressed:1});
    await evaluate("window.toggleDarkMode(); true");
    await reload();
    assert.equal((await measured()).theme, "theme-crimson");
    assert.equal((await measured()).dark, true);
    await evaluate("localStorage.setItem('theme-color','__proto__'); true");
    await reload();
    assert.equal((await measured()).theme, "theme-ocean");
    assert.equal((await measured()).dark, true);
    assert.equal((await measured()).stored, "__proto__");
    await evaluate("window.toggleDarkMode(); localStorage.removeItem('theme-color'); true");
    await reload();
    assert.equal((await measured()).stored, null);
    assert.equal((await measured()).theme, "theme-ocean");

    const date = await evaluate(`(async()=> {
        const original = window.fetch; const clock = Date.now;
        try {
            Date.now = () => Date.parse('2026-01-31T16:00:00Z');
            window.fetch = async (path, ...args) => path === '/api/stats'
                ? new Response(JSON.stringify({total_count:10,easy_error_count:0,normal_count:10,daily_adds:{'2026-01-31':4,'2026-02-01':6}}), {headers:{'content-type':'application/json'}})
                : original(path, ...args);
            await window.loadDashboardData();
            return [dashboardWeekRange.textContent,[...dashboardWeekBars.children].slice(-2).map(el=>el.getAttribute('aria-label')),dashboardMonthAdditions.textContent];
        } finally {window.fetch=original;Date.now=clock;}
    })()`);
    assert.deepEqual(date, ["1/26 – 2/1", ["2026-01-31 入库 4 题","2026-02-01 入库 6 题"], "6"]);

    for (const theme of ["ocean","obsidian","violet","emerald","amber"]) {
        await evaluate(`changeTheme('${theme}', true); true`);
        for (const width of [1440, 375]) {
            await viewport(width);
            const layout = await evaluate(`(() => {
                const el = name => document.querySelector('.dashboard-' + name);
                const r = name => el(name).getBoundingClientRect();
                const header = r('header'), stats = r('stat-grid'), tasks = r('task-panel'), tools = r('quick-panel');
                return [getComputedStyle(el('header')).backgroundColor,
                    getComputedStyle(el('stat-grid')).backgroundColor,
                    Math.abs(header.bottom-stats.top)<1 && header.width===stats.width,
                    getComputedStyle(el('stat-grid')).gridTemplateColumns.split(' ').length,
                    tasks.right<=tools.left && tools.top===tasks.top, tools.top>=tasks.bottom,
                    el('shell').scrollWidth<=el('shell').clientWidth,
                    getComputedStyle(el('quick-actions').querySelector('i')).color===('rgb('+getComputedStyle(document.body).getPropertyValue('--brand-500-rgb').trim()+')')];
            })()`);
            assert.deepEqual(layout, ["rgb(20, 36, 57)","rgb(255, 255, 255)",true,width===1440?4:2,
                width===1440,width===375,true,true], theme+" width "+width);
        }
    }

    await viewport(1440);
    await evaluate("changeTheme('ocean', false); dashboardOpenBank.click(); true");
    await wait(() => evaluate("document.body.dataset.workspace==='bank' && appLocationName.textContent==='题库管理'"), "dashboard bank CTA");
    assert.equal(await evaluate("document.activeElement === document.querySelector('.bank-filter-toggle')"), true,
        "the guarded shared dashboard navigation focuses the bank filter");
    const ids = await evaluate(`(async()=>{
        const ids=[];
        for (const text of ['合成甲：计算 $3+4$。','合成乙：求 $11-3$。']) {
            const body=new FormData(); body.set('content',text); body.set('question_type','detailed_answer'); body.set('difficulty','normal');
            const response=await fetch('/api/questions',{method:'POST',body});
            if (!response.ok) throw Error(await response.text());
            ids.push((await response.json()).question.id);
        }
        await window.loadQuestions(); return ids;
    })()`);
    const selectors = ids.map(id => `#questionsList [data-id="${id}"]`);
    await wait(() => evaluate(`Boolean(document.querySelector('${selectors[0]}'))`), "synthetic bank rows");
    await evaluate(`document.querySelector('${selectors[0]}').click(); true`);
    await wait(() => evaluate(`Boolean(document.querySelector('${selectors[0]}.active'))`), "selected synthetic question");
    for (const theme of ["ocean","obsidian","violet","emerald","amber","crimson"]) {
        const state = await evaluate(`(async()=>{
            changeTheme('${theme}',false);
            const active=document.querySelector('${selectors[0]}'), idle=document.querySelector('${selectors[1]}');
            await Promise.allSettled([active,idle].flatMap(el=>el.getAnimations().map(a=>a.finished)));
            const colors=getComputedStyle(active), bg=el=>getComputedStyle(el).backgroundColor;
            return [bg(active),bg(idle),bg(appNavigation),bg(bankWorkspaceSection),bg(previewSection),colors.borderTopColor,
                'rgba('+colors.getPropertyValue('--brand-50-rgb').trim()+', 0.94)',
                'rgba('+colors.getPropertyValue('--brand-500-rgb').trim()+', 0.3)'];
        })()`);
        if (theme === "crimson") {
            assert.deepEqual(state.slice(0,4), ["rgb(245, 243, 237)","rgb(251, 250, 247)","rgb(247, 246, 242)","rgb(238, 236, 231)"]);
        } else {
            assert.deepEqual(state.slice(0,6), [state[6],"rgba(255, 255, 255, 0.9)","rgb(255, 255, 255)",
                "rgb(245, 247, 251)","rgb(255, 255, 255)",state[7]], theme);
        }
    }
    await evaluate("changeTheme('ocean',false); true");
    for (const width of [1440, 375]) {
        await viewport(width);
        for (const target of ["Dashboard","Bank","Import","Paper","Records","Qa"]) {
            if (target === "Qa" && await evaluate("window.__qaEnabled===false")) continue;
            await evaluate(`document.getElementById('appNav${target}').click(); true`);
            await wait(() => evaluate(`document.body.dataset.workspace==='${target.toLowerCase()}'`), target);
            const style = await evaluate(`(async()=>{
                const current=document.querySelector('.app-nav-item[aria-current="page"]');
                await Promise.allSettled(current.getAnimations().map(anim=>anim.finished));
                return [current.id, getComputedStyle(current).backgroundColor, getComputedStyle(document.querySelector('.app-topbar')).backgroundColor,
                    appLocationName.textContent===currentWorkspaceName.textContent];
            })()`);
            assert.equal(style[0], "appNav"+target);
            assert.equal(style[1], "rgba(224, 242, 254, 0.78)");
            assert.match(style[2], /^rgba?\(255, 255, 255(?:,|\))/);
            assert.equal(style[3], true);
        }
    }
    console.log("WebView2 theme alignment passed: fresh/deep-blue, saved vermilion/dark, invalid/reset, UTC+8 crossover, six palettes and all visible workspaces at 1440/375.");
} finally {
    if (page && child.exitCode === null) {
        void page.evaluate("MathBankClient.close(false); true").catch(()=>{});
        await Promise.race([closed, pause(1200)]);
    }
    if (child.exitCode === null) { child.kill(); await closed; }
    page?.ws.close();
    // Avoid touching a caller-supplied path. The synthetic WebView profile
    // stays in its uniquely generated OS temporary directory for diagnostics.
}
