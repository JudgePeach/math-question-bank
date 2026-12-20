// Validate an audited Windows candidate through the real desktop process, in an
// isolated copy. Node is only the test runner, not on the application's PATH.
import assert from 'node:assert/strict';
import { execFileSync, spawn, spawnSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { readFileSync } from 'node:fs';
import {
    constants, copyFile, lstat, mkdir, mkdtemp, readFile, readdir, realpath, rm, writeFile,
} from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { basename, isAbsolute, join, resolve, sep } from 'node:path';
import { setTimeout as delay } from 'node:timers/promises';
import { fileURLToPath } from 'node:url';

const packageTool = fileURLToPath(new URL('../packaging/candidate.mjs', import.meta.url));
const observer = fileURLToPath(new URL('./windows_smoke_process_trace.cs', import.meta.url));
const runtimeChild = /^(python|pypy|uvicorn|mathbank_python|node|pip)|^py(w)?\.exe$/i;
const encoded = script => Buffer.from(script, 'utf16le').toString('base64');
const traceScript = encoded(
    '$ErrorActionPreference="Stop";' +
    '$cfg=ConvertFrom-Json -InputObject $env:MATHBANK_SMOKE_TRACE;' +
    'Remove-Item Env:MATHBANK_SMOKE_TRACE;' +
    'try {Add-Type -Path $cfg.observer;' +
    'exit ([WindowsSmokeProcessTrace]::Run($cfg.exe,$cfg.cwd,[string[]]@($cfg.args),$cfg.events,[bool]$cfg.gui))}' +
    'catch {[Console]::Error.WriteLine($_.Exception.GetBaseException().Message);exit 125}');
const powershell = env => join(env.SYSTEMROOT, 'System32', 'WindowsPowerShell', 'v1.0', 'powershell.exe');

async function hash(filename) {
    return createHash('sha256').update(await readFile(filename)).digest('hex');
}
async function exists(filename) {
    try { await lstat(filename); return true; }
    catch (error) { if (error.code !== 'ENOENT') throw error; return false; }
}
async function eventually(action, ms, context) {
    const end = Date.now() + ms;
    let last;
    do {
        try { const result = await action(); if (result) return result; }
        catch (error) { last = error; }
        await delay(150);
    } while (Date.now() < end);
    throw new Error(context, last ? { cause: last } : undefined);
}

async function isolatedEnvironment(root) {
    const ambient = Object.fromEntries(Object.entries(process.env).map(([k, v]) => [k.toUpperCase(), v]));
    const keep = ['SYSTEMROOT', 'WINDIR', 'COMSPEC', 'SYSTEMDRIVE', 'PROCESSOR_ARCHITECTURE',
        'NUMBER_OF_PROCESSORS', 'PROGRAMFILES', 'PROGRAMFILES(X86)', 'PROGRAMDATA'];
    const env = Object.fromEntries(keep.filter(k => ambient[k]).map(k => [k, ambient[k]]));
    assert(isAbsolute(env.SYSTEMROOT ?? ''), 'Windows system root is required');
    // The executable loader may search System32 even without a PATH entry.
    // Use a genuinely empty PATH directory and attest actual process starts,
    // rather than trying to remove host launchers or asserting none exist.
    env.PATH = join(root, 'empty-path');
    await mkdir(env.PATH);
    env.PATHEXT = '.COM;.EXE;.BAT;.CMD';
    for (const key of ['HOME', 'USERPROFILE', 'APPDATA', 'LOCALAPPDATA', 'TMP', 'TEMP']) {
        env[key] = join(root, 'isolated-' + key.toLowerCase());
        await mkdir(env[key]);
    }
    assert.deepEqual(await readdir(env.PATH), []);
    return env;
}

function traceLaunch(exe, cwd, env, args, events, gui) {
    return [powershell(env), ['-NoLogo', '-NoProfile', '-NonInteractive', '-EncodedCommand', traceScript], {
        cwd, env: { ...env, MATHBANK_SMOKE_TRACE: JSON.stringify({ observer, exe, cwd, args, events, gui }) },
        windowsHide: true,
    }];
}

function traceRows(text) {
    return text.trim().split(/\r?\n/).map(line => line.split('\t'));
}

function verifyTrace(events, expectedExit, gui = false) {
    const rows = traceRows(readFileSync(events, 'utf8'));
    assert.equal(rows.filter(row => row[0] === 'root' && /^MathBank\.exe$/i.test(row[2])).length, 1);
    assert.deepEqual(rows.pop(), ['complete', String(expectedExit)], 'incomplete process start trace');
    assert(!rows.some(row => runtimeChild.test(row[2] ?? '')), 'unexpected runtime in process start trace');
    if (gui) assert(rows.some(row => row[0] === 'child' && /^msedgewebview2\.exe$/i.test(row[2])),
        'WebView2 startup was not observed in the test process tree');
}

async function verifyObserver(root, env) {
    const lab = join(root, 'observer-negative-control');
    await mkdir(lab);
    // This is a benign Windows executable, not Python. The trace must reject
    // its process name at creation even though it can exit between snapshots.
    await copyFile(join(env.SYSTEMROOT, 'System32', 'whoami.exe'), join(lab, 'py.exe'), constants.COPYFILE_EXCL);
    const events = join(lab, 'events.txt');
    const [runner, options, launch] = traceLaunch(join(env.SYSTEMROOT, 'System32', 'cmd.exe'),
        lab, env, ['/d', '/c', 'py.exe'], events, false);
    const negative = spawnSync(runner, options, { ...launch, encoding: 'utf8', timeout: 35000, maxBuffer: 128 * 1024 });
    assert.ifError(negative.error);
    assert.equal(negative.status, 125, 'observer must refuse the short-lived canary');
    assert.match(negative.stderr, /Forbidden test descendant: py\.exe/i);
    const rows = traceRows(await readFile(events, 'utf8'));
    assert(rows.some(row => row[0] === 'child' && /^py\.exe$/i.test(row[2])), 'canary start event was not captured');
    assert(!rows.some(row => row[0] === 'complete'), 'forbidden descendant must not complete the trace');
}

function check(exe, cwd, env, args, events, mustSucceed = true) {
    const [runner, options, launch] = traceLaunch(exe, cwd, env, ['--check', ...args], events, false);
    const output = spawnSync(runner, options, {
        ...launch, encoding: 'utf8', timeout: 35000, maxBuffer: 128 * 1024,
    });
    if (output.error) throw output.error;
    assert(Number.isInteger(output.status), 'check process exited without a status');
    assert.notEqual(output.status, 125, output.stderr || 'check process trace failed');
    verifyTrace(events, output.status);
    if (!mustSucceed) {
        assert.notEqual(output.status, 0, 'unrelated/absent library must be refused');
        return null;
    }
    assert.equal(output.status, 0, 'isolated desktop check failed');
    const report = JSON.parse(output.stdout);
    assert.equal(report.health?.ready, true, 'isolated library health');
    return report;
}

function probeOwnedWindow(pid, env, close = false) {
    const exe = powershell(env);
    assert(Number.isSafeInteger(pid) && pid > 0);
    const source = '[Console]::OutputEncoding=[Text.Encoding]::UTF8;' +
        '$ErrorActionPreference="Stop";$ProgressPreference="SilentlyContinue";' +
        '$app=[Diagnostics.Process]::GetProcessById(' + pid + ');$app.Refresh();' +
        '$all=@(Get-CimInstance Win32_Process -Property ProcessId,ParentProcessId,Name);' +
        '$set=[Collections.Generic.HashSet[int]]::new();[void]$set.Add(' + pid + ');' +
        'do{$n=$set.Count;foreach($p in $all){if($set.Contains([int]$p.ParentProcessId))' +
        '{[void]$set.Add([int]$p.ProcessId)}}}while($n -ne $set.Count);' +
        '$rows=@($all|Where-Object {$set.Contains([int]$_.ProcessId)}|Select-Object ProcessId,Name);' +
        '$native=[bool]($rows|Where-Object {$_.Name -eq "msedgewebview2.exe"}|Select-Object -First 1);' +
        '$visible=($app.MainWindowHandle -ne [IntPtr]::Zero -and $app.MainWindowTitle -eq "MathBank");' +
        '$closing=$false;' +
        (close ? 'if($visible -and $native){$app.Refresh();' +
            'if($app.MainWindowHandle -ne [IntPtr]::Zero -and $app.MainWindowTitle -eq "MathBank")' +
            '{$closing=$app.CloseMainWindow()}};' : '') +
        'ConvertTo-Json -Compress -InputObject @{rows=$rows;visible=$visible;closing=$closing;native=$native}';
    return JSON.parse(execFileSync(exe, ['-NoLogo', '-NoProfile', '-NonInteractive', '-EncodedCommand',
        encoded(source)], {
        env, encoding: 'utf8', timeout: 10000, windowsHide: true, maxBuffer: 32 * 1024,
    }));
}

async function gui(exe, cwd, env, events) {
    const [runner, options, launch] = traceLaunch(exe, cwd, env, [], events, true);
    const child = spawn(runner, options, { ...launch, stdio: ['ignore', 'ignore', 'pipe'] });
    let traceError = '';
    child.stderr.setEncoding('utf8').on('data', chunk => { traceError = (traceError + chunk).slice(-8192); });
    let exited;
    const done = new Promise(ok => {
        child.once('exit', (code, signal) => { exited = { code, signal }; ok(exited); });
        child.once('error', error => { exited = { error }; ok(exited); });
    });
    const observed = new Set();
    let rootPid;
    const remember = status => {
        for (const row of status.rows) {
            if (row.ProcessId !== rootPid) observed.add(row.Name.toLowerCase());
        }
    };
    try {
        await eventually(async () => {
            if (exited) throw new Error(traceError || 'desktop exited before it became ready');
            if (!rootPid) {
                const rows = traceRows(await readFile(events, 'utf8'));
                const row = rows.find(x => x[0] === 'root' && /^MathBank\.exe$/i.test(x[2]));
                if (!row) return false;
                rootPid = Number(row[1]);
                assert(Number.isSafeInteger(rootPid) && rootPid > 0);
            }
            const state = probeOwnedWindow(rootPid, env);
            remember(state);
            return state.visible && state.native;
        }, 50000, 'isolated desktop window with owned WebView2 did not appear');
        assert(![...observed].some(name => runtimeChild.test(name)), 'unexpected runtime among test children');
        const close = probeOwnedWindow(rootPid, env, true);
        remember(close);
        assert(close.closing, 'could not close the owned desktop window');
        await eventually(() => exited, 15000, 'isolated desktop did not close normally');
        assert.equal(exited.code, 0, traceError || 'desktop exit code');
        verifyTrace(events, 0, true);
        assert(![...observed].some(name => runtimeChild.test(name)), 'unexpected runtime among test children');
    } finally {
        // Killing only this trace helper also ends the debuggees it created.
        if (!exited && child.pid) child.kill();
        await done;
    }
}

async function main() {
    assert.equal(process.platform, 'win32', 'This check requires actual Windows and WebView2');
    assert.equal(process.argv.length, 3, 'usage: node no_python_windows_smoke.mjs <candidate-directory>');
    const pack = resolve(process.argv[2]);
    const verify = execFileSync(process.execPath, [packageTool, 'verify', pack], {
        encoding: 'utf8', windowsHide: true, timeout: 30000, maxBuffer: 128 * 1024,
    });
    const manifest = JSON.parse(verify);
    assert.equal(manifest.target, 'x86_64-pc-windows-msvc');
    assert.equal(manifest.runtime_python_included, false);
    const candidate = join(pack, 'portable', 'MathBank.exe');
    const digest = manifest.files.find(entry => entry.path === 'portable/MathBank.exe')?.sha256;
    assert.match(digest ?? '', /^[a-f0-9]{64}$/);
    const temp = await realpath(tmpdir());
    const work = await mkdtemp(join(temp, 'MathBank-native-smoke-'));
    try {
        const base = join(work, '隔离 汉字 路径');
        await mkdir(base);
        const env = await isolatedEnvironment(work);
        await verifyObserver(work, env);
        let run = 0;
        const eventFile = () => join(work, 'trace-' + ++run + '.txt');
        const binary = join(base, 'MathBank.exe');
        await copyFile(candidate, binary, constants.COPYFILE_EXCL);
        assert.equal(await hash(binary), digest);
        const library = join(base, 'MathBank-data');
        check(binary, base, env, [], eventFile(), false);
        assert(!await exists(library), 'check-only must not create a new default library');
        const checked = [
            check(binary, base, env, ['--new-library', library], eventFile()),
            check(binary, base, env, ['--library', library], eventFile()),
            check(binary, base, env, [], eventFile()),
        ];
        for (const result of checked) assert.equal(result.version.current_version, manifest.official_app_version);
        const unrelated = join(base, '已有 无关 目录');
        await mkdir(unrelated);
        const sentinel = join(unrelated, 'untouched.txt');
        await writeFile(sentinel, 'untouched', { flag: 'wx' });
        check(binary, base, env, ['--library', unrelated], eventFile(), false);
        assert.deepEqual(await readdir(unrelated), ['untouched.txt']);
        assert.equal(await readFile(sentinel, 'utf8'), 'untouched');
        const portable = join(work, '首次启动 路径');
        await mkdir(portable);
        const portableApp = join(portable, 'MathBank.exe');
        await copyFile(binary, portableApp, constants.COPYFILE_EXCL);
        await gui(portableApp, portable, env, eventFile());
        await gui(portableApp, portable, env, eventFile());
        assert((await lstat(join(portable, 'MathBank-data', 'math_question_bank.db'))).isFile());
        check(portableApp, portable, env, [], eventFile());
        assert.deepEqual(await readdir(env.PATH), []);
        assert.equal(await hash(candidate), digest);
        console.log(JSON.stringify({ sha256: digest, restrictedPath: true, startupAndReopen: true,
            unrelatedFolderRefused: true, ownedWebView2: true, descendantStartTrace: true,
            forbiddenCanaryRejected: true, systemRuntimeAbsenceClaim: false,
            installerRun: false, cleanMachineClaim: false }));
    } finally {
        const fixed = await realpath(work);
        // Delete only the checked temp directory this process created.
        assert.equal(fixed, work);
        assert(fixed.toLowerCase().startsWith(temp.toLowerCase() + sep) &&
            basename(fixed).startsWith('MathBank-native-smoke-'));
        await rm(fixed, { recursive: true, force: false, maxRetries: 5, retryDelay: 200 });
    }
}

main().catch(error => {
    console.error(error);
    process.exitCode = 1;
});
