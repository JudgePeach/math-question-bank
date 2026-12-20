// Runs the actual native entry points using only a fresh synthetic library.
// This is headless, not a clean-room runtime/GUI/platform certification.
import assert from 'node:assert/strict';
import { spawn, spawnSync } from 'node:child_process';
import { mkdtempSync, mkdirSync, readFileSync, readdirSync, realpathSync, rmSync, writeFileSync } from 'node:fs';
import { createServer } from 'node:net';
import { tmpdir } from 'node:os';
import { basename, delimiter, dirname, join, resolve } from 'node:path';
import { setTimeout as pause } from 'node:timers/promises';

const [application, cli] = process.argv.slice(2).map(arg => realpathSync(resolve(arg)));
assert.ok(application && cli,'usage: native-entry-smoke.mjs <desktop> <mathbank CLI>');
const tempParent = realpathSync(process.env.RUNNER_TEMP || tmpdir());
const temp = mkdtempSync(join(tempParent,'MathBank 合成入口 '));
const library = join(temp,'新题库');
const foreign = join(temp,'已有目录');
const profile = join(temp,'独立配置');
mkdirSync(foreign);
mkdirSync(profile);
const sentinel = join(foreign,'retain.txt');
writeFileSync(sentinel,'unchanged');
const windows = process.env.SystemRoot || process.env.SYSTEMROOT;
const sysPath = process.platform === 'win32' ? [join(windows,'System32'), windows] : ['/usr/bin','/bin'];
const env = {PATH:sysPath.join(delimiter), HOME:profile, USERPROFILE:profile, APPDATA:profile,
    LOCALAPPDATA:profile, TMPDIR:temp, TEMP:temp, TMP:temp,
    ...(windows ? {SYSTEMROOT:windows,WINDIR:windows} : {})};

function check(args, expected = true) {
    const run = spawnSync(application,['--check',...args],{cwd:temp,env,
        timeout:30_000,encoding:'utf8',windowsHide:true});
    assert.ifError(run.error);
    if (!expected) {
        assert.ok(Number.isInteger(run.status) && run.status !== 0, 'unregistered directory was accepted');
        return null;
    }
    assert.equal(run.status,0,'desktop check failed');
    const reply = JSON.parse(run.stdout);
    assert.equal(reply.health.ready,true);
    assert.equal(reply.health.checks.schema_version,16);
    return reply;
}

async function freePort() {
    const server = createServer();
    await new Promise((ok, fail) => server.once('error',fail).listen(0,'127.0.0.1',ok));
    const {port} = server.address();
    await new Promise((ok, fail) => server.close(err => err ? fail(err) : ok()));
    return port;
}

let child, exit;
try {
    check(['--library',foreign],false);
    check(['--new-library',foreign],false);
    assert.deepEqual(readdirSync(foreign),['retain.txt']);
    assert.equal(readFileSync(sentinel,'utf8'),'unchanged');
    const initial = check(['--new-library',library]);
    assert.equal(check(['--library',library]).health.project_instance_id,initial.health.project_instance_id);
    const origin = 'http://127.0.0.1:' + await freePort();
    child = spawn(cli,['serve',library,'--port',new URL(origin).port],{
        cwd:temp,env,windowsHide:true,stdio:'ignore',
    });
    exit = new Promise(resolve => {
        child.once('error',error => resolve({error}));
        child.once('exit',(code,signal) => resolve({code,signal}));
    });
    const get = (path, init) => fetch(origin + path,{
        ...init, redirect:'error',signal:AbortSignal.timeout(2500),
    });
    const response = async (path, status, init) => {
        const result = await get(path,init);
        assert.equal(result.status,status,path);
        return result;
    };
    let health;
    for (let n=0;n<100 && !health;n++) {
        try {
            const reply = await get('/healthz');
            if (reply.ok) health = await reply.json();
        } catch {
            if (child.exitCode !== null || child.signalCode !== null) break;
            await pause(100);
        }
    }
    assert.equal(health?.project_instance_id,initial.health.project_instance_id,'unrelated/unready server');
    assert.equal(health?.checks.schema_version,16);
    assert.equal(health?.ready,true);
    const version = await (await response('/api/version',200)).json();
    assert.equal(version.current_version,initial.version.current_version);
    assert.equal(version.server_instance_id,health.server_instance_id);
    const page = await response('/',200);
    assert.match(page.headers.get('content-security-policy'),/frame-ancestors 'none'/);
    assert.equal(page.headers.get('cache-control'),'no-store');
    const html = await page.text();
    const bootstrap = html.match(/Object\.assign\(window,(\{[^\n]*\})\);/);
    const token = JSON.parse(bootstrap?.[1] ?? '{}').__localToken;
    assert.ok(/^[0-9a-f]{32}$/.test(token),'missing synthetic instance token');
    await (await response('/static/js/knowledge-points.js',200)).arrayBuffer();
    await (await response('/static/css/knowledge-points.css',200)).arrayBuffer();
    await (await response('/static/.env',404)).arrayBuffer();
    await (await response('/api/stats',403,{headers:{'Sec-Fetch-Site':'cross-site'}})).arrayBuffer();
    const request = {
        method:'POST',
        headers:{'Content-Type':'application/x-www-form-urlencoded'},
        body:new URLSearchParams({content:'合成题干 $x+1=2$',answer_markdown:'$x=1$',
            question_type:'detailed_answer',difficulty:'normal'}),
    };
    await (await response('/api/questions',403,request)).arrayBuffer();
    request.headers['X-Local-Token'] = token;
    await (await response('/api/questions',403,{
        ...request,headers:{...request.headers,Origin:'http://wrong.invalid'},
    })).arrayBuffer();
    const saved = await (await response('/api/questions',200,request)).json();
    assert.ok(Number.isInteger(saved.question?.id),'explicit write not recorded');
    const stats = await (await response('/api/stats',200)).json();
    assert.equal(stats.total_count,1);
    const stop = id => ({method:'POST',headers:{'X-Local-Token':token,'X-MathBank-Launch-Id':id}});
    await (await response('/api/shutdown',409,stop('wrong-instance'))).arrayBuffer();
    await (await response('/api/shutdown',200,stop(health.server_instance_id))).arrayBuffer();
    const ended = await Promise.race([exit,pause(6000, {timeout:true}, {ref:false})]);
    assert.deepEqual(ended,{code:0,signal:null},'native web command did not close normally');
    assert.equal(check(['--library',library]).health.project_instance_id,initial.health.project_instance_id);
    console.log('Native entry smoke: isolated create/reopen, existing-directory protection, shared assets,',
        'same-origin/token gating, one explicit write, and instance-bound shutdown.');
} finally {
    if (child?.pid && child.exitCode === null && child.signalCode === null) {
        child.kill(); // Only the child created for this synthetic test.
        await Promise.race([exit,pause(3000)]);
    }
    const resolved = realpathSync(temp);
    assert.equal(dirname(resolved).toLowerCase(),tempParent.toLowerCase());
    assert.ok(basename(resolved).startsWith('MathBank 合成入口 '));
    rmSync(resolved,{recursive:true,force:true,maxRetries:4,retryDelay:100});
}
