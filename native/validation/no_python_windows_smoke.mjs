// Validate an audited Windows candidate through the real desktop process, in an
// isolated copy. Node is only the test runner, not on the application's PATH.
import assert from 'node:assert/strict';
import { execFileSync, spawnSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { existsSync, readFileSync } from 'node:fs';
import {
    constants, copyFile, lstat, mkdir, mkdtemp, readFile, readdir, realpath, rm, writeFile,
} from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { basename, isAbsolute, join, resolve, sep } from 'node:path';
import { fileURLToPath } from 'node:url';

const packageTool = fileURLToPath(new URL('../packaging/candidate.mjs', import.meta.url));
const observerSource = fileURLToPath(new URL('./windows_smoke_process_trace.cs', import.meta.url));
const runtimeChild = /^(python|pypy|uvicorn|mathbank_python|node|pip)|^py(w)?\.exe$/i;
const encoded = script => Buffer.from(script, 'utf16le').toString('base64');
const traceScript = encoded(
    '$ErrorActionPreference="Stop";$ProgressPreference="SilentlyContinue";' +
    '$cfg=ConvertFrom-Json -InputObject $env:MATHBANK_SMOKE_TRACE;' +
    'Remove-Item Env:MATHBANK_SMOKE_TRACE;' +
    'try {$null=[Reflection.Assembly]::LoadFrom($cfg.observer);' +
    'exit ([WindowsSmokeProcessTrace]::Run($cfg.exe,$cfg.cwd,[string[]]@($cfg.args),$cfg.events,[bool]$cfg.gui))}' +
    'catch {[Console]::Error.WriteLine($_.Exception.GetBaseException().Message);exit 125}');
const powershell = env => join(env.SYSTEMROOT, 'System32', 'WindowsPowerShell', 'v1.0', 'powershell.exe');

function compileObserver(work, env) {
    const observer = join(work, 'WindowsSmokeProcessTrace.dll');
    const source = encoded('$ErrorActionPreference="Stop";' +
        'Add-Type -Path $env:MATHBANK_SMOKE_SOURCE -OutputAssembly $env:MATHBANK_SMOKE_ASSEMBLY');
    const compile = spawnSync(powershell(env), ['-NoLogo', '-NoProfile', '-NonInteractive',
        '-EncodedCommand', source], {
        cwd: work, env: { ...env, MATHBANK_SMOKE_SOURCE: observerSource, MATHBANK_SMOKE_ASSEMBLY: observer },
        encoding: 'utf8', timeout: 60000, windowsHide: true, maxBuffer: 128 * 1024,
    });
    assert.ifError(compile.error);
    assert.equal(compile.status, 0, compile.stderr || 'process observer compiler failed');
    assert(existsSync(observer), 'process observer library was not built');
    return observer;
}

async function hash(filename) {
    return createHash('sha256').update(await readFile(filename)).digest('hex');
}
async function exists(filename) {
    try { await lstat(filename); return true; }
    catch (error) { if (error.code !== 'ENOENT') throw error; return false; }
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
    env.MATHBANK_STARTUP_TRACE = '1';
    for (const key of ['HOME', 'USERPROFILE', 'APPDATA', 'LOCALAPPDATA', 'TMP', 'TEMP']) {
        env[key] = join(root, 'isolated-' + key.toLowerCase());
        await mkdir(env[key]);
    }
    assert.deepEqual(await readdir(env.PATH), []);
    return env;
}

function traceLaunch(exe, cwd, env, observer, args, events, gui) {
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
    const roots = rows.filter(row => row[0] === 'root' && /^MathBank\.exe$/i.test(row[2]));
    assert.equal(roots.length, 1);
    assert.deepEqual(rows.pop(), ['complete', String(expectedExit)], 'incomplete process start trace');
    assert(!rows.some(row => runtimeChild.test(row[2] ?? '')), 'unexpected runtime in process start trace');
    if (gui) {
        const ownership = rows.filter(row => row[0] === 'browser');
        assert.equal(ownership.length, 1, 'one verified WebView2 browser identity');
        const [_, pid, mode] = ownership[0];
        assert(/^(traced|brokered)$/.test(mode), 'browser attribution method');
        if (mode === 'traced') {
            assert(rows.some(row => row[0] === 'child' && row[1] === pid && /^msedgewebview2\.exe$/i.test(row[2])),
                'reported WebView2 was not observed in the test process tree');
        } else {
            assert(rows.some(row => row[0] === 'broker-tree' && row[1] === pid),
                'system-brokered WebView2 descendants were not inspected');
        }
        assert.deepEqual(rows.filter(row => /^(visible|close)$/.test(row[0])),
            [['visible', roots[0][1]], ['close', roots[0][1]]], 'owned visible window and close request');
        return mode;
    }
}

function recentTrace(events) {
    return existsSync(events) ? readFileSync(events, 'utf8').trim().split(/\r?\n/).slice(-32).join('\n') :
        '(observer did not start recording)';
}

function requireObserver(result, events, context) {
    if (result.error) {
        throw new Error(context + ': ' + result.error.message + '\n' + (result.stderr || '') + recentTrace(events),
            { cause: result.error });
    }
}

async function verifyObserver(root, env, observer) {
    const lab = join(root, 'observer-negative-control');
    await mkdir(lab);
    // This is a benign Windows executable, not Python. The trace must reject
    // its process name at creation even though it can exit between snapshots.
    await copyFile(join(env.SYSTEMROOT, 'System32', 'whoami.exe'), join(lab, 'py.exe'), constants.COPYFILE_EXCL);
    const events = join(lab, 'events.txt');
    const [runner, options, launch] = traceLaunch(join(env.SYSTEMROOT, 'System32', 'cmd.exe'),
        lab, env, observer, ['/d', '/c', 'py.exe'], events, false);
    const negative = spawnSync(runner, options, { ...launch, encoding: 'utf8', timeout: 35000, maxBuffer: 128 * 1024 });
    assert.ifError(negative.error);
    assert.equal(negative.status, 125, 'observer must refuse the short-lived canary');
    assert.match(negative.stderr, /Forbidden test descendant: py\.exe/i);
    const rows = traceRows(await readFile(events, 'utf8'));
    assert(rows.some(row => row[0] === 'child' && /^py\.exe$/i.test(row[2])), 'canary start event was not captured');
    assert(!rows.some(row => row[0] === 'complete'), 'forbidden descendant must not complete the trace');
}

function check(exe, cwd, env, observer, args, events, mustSucceed = true) {
    const [runner, options, launch] = traceLaunch(exe, cwd, env, observer, ['--check', ...args], events, false);
    const output = spawnSync(runner, options, {
        ...launch, encoding: 'utf8', timeout: 35000, maxBuffer: 128 * 1024,
    });
    requireObserver(output, events, 'desktop check observer');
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
    if (args[0] === '--new-library') {
        const diagnostic = output.stderr.split(/\r?\n/).find(line => line.startsWith('MathBank startup: WebView2 loader:'));
        assert(diagnostic, 'no runtime loader diagnostic from the actual candidate');
        console.log(diagnostic);
    }
    return report;
}

function gui(exe, cwd, env, observer, events, phase) {
    const [runner, options, launch] = traceLaunch(exe, cwd, env, observer, [], events, true);
    console.log('Checking real WebView2 ' + phase);
    const result = spawnSync(runner, options, {
        ...launch, encoding: 'utf8', timeout: 135000, maxBuffer: 128 * 1024,
    });
    requireObserver(result, events, 'desktop GUI observer');
    const evidence = result.status === 0 ? '' : recentTrace(events);
    assert.equal(result.status, 0, (result.stderr || 'desktop exit code') + '\n' + evidence);
    return verifyTrace(events, 0, true);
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
        const observer = compileObserver(work, env);
        await verifyObserver(work, env, observer);
        let run = 0;
        const eventFile = () => join(work, 'trace-' + ++run + '.txt');
        const binary = join(base, 'MathBank.exe');
        await copyFile(candidate, binary, constants.COPYFILE_EXCL);
        assert.equal(await hash(binary), digest);
        const library = join(base, 'MathBank-data');
        check(binary, base, env, observer, [], eventFile(), false);
        assert(!await exists(library), 'check-only must not create a new default library');
        const checked = [
            check(binary, base, env, observer, ['--new-library', library], eventFile()),
            check(binary, base, env, observer, ['--library', library], eventFile()),
            check(binary, base, env, observer, [], eventFile()),
        ];
        for (const result of checked) assert.equal(result.version.current_version, manifest.official_app_version);
        const unrelated = join(base, '已有 无关 目录');
        await mkdir(unrelated);
        const sentinel = join(unrelated, 'untouched.txt');
        await writeFile(sentinel, 'untouched', { flag: 'wx' });
        check(binary, base, env, observer, ['--library', unrelated], eventFile(), false);
        assert.deepEqual(await readdir(unrelated), ['untouched.txt']);
        assert.equal(await readFile(sentinel, 'utf8'), 'untouched');
        const portable = join(work, '首次启动 路径');
        await mkdir(portable);
        const portableApp = join(portable, 'MathBank.exe');
        await copyFile(binary, portableApp, constants.COPYFILE_EXCL);
        const browserAttribution = [
            gui(portableApp, portable, env, observer, eventFile(), 'first launch'),
            gui(portableApp, portable, env, observer, eventFile(), 'reopen'),
        ];
        assert((await lstat(join(portable, 'MathBank-data', 'math_question_bank.db'))).isFile());
        check(portableApp, portable, env, observer, [], eventFile());
        assert.deepEqual(await readdir(env.PATH), []);
        assert.equal(await hash(candidate), digest);
        console.log(JSON.stringify({ sha256: digest, restrictedPath: true, startupAndReopen: true,
            unrelatedFolderRefused: true, ownedWebView2: true, browserAttribution, descendantStartTrace: true,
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
