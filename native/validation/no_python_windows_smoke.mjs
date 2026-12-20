// Validate an audited Windows candidate through the real desktop process, in an
// isolated copy. Node is only the test runner, not on the application's PATH.
import assert from 'node:assert/strict';
import { execFileSync, spawn, spawnSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import {
    constants, copyFile, lstat, mkdir, mkdtemp, readFile, readdir, realpath, rm, writeFile,
} from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { basename, isAbsolute, join, resolve, sep } from 'node:path';
import { setTimeout as delay } from 'node:timers/promises';
import { fileURLToPath } from 'node:url';

const packageTool = fileURLToPath(new URL('../packaging/candidate.mjs', import.meta.url));
const forbidden = ['python.exe', 'python3.exe', 'pythonw.exe', 'py.exe', 'pypy.exe',
    'uvicorn.exe', 'node.exe', 'pip.exe'];
const runtimeChild = /^(python|pypy|uvicorn|mathbank_python|node|pip)|^py\.exe$/i;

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
    const parts = [join(env.SYSTEMROOT, 'System32'), env.SYSTEMROOT];
    env.PATH = parts.join(';');
    env.PATHEXT = '.COM;.EXE;.BAT;.CMD';
    for (const key of ['HOME', 'USERPROFILE', 'APPDATA', 'LOCALAPPDATA', 'TMP', 'TEMP']) {
        env[key] = join(root, 'isolated-' + key.toLowerCase());
        await mkdir(env[key]);
    }
    for (const folder of parts) {
        for (const name of forbidden) assert(!await exists(join(folder, name)), 'restricted PATH: ' + name);
    }
    return env;
}

function check(exe, cwd, env, args, mustSucceed = true) {
    const output = spawnSync(exe, ['--check', ...args], {
        cwd, env, encoding: 'utf8', windowsHide: true, timeout: 35000, maxBuffer: 128 * 1024,
    });
    if (output.error) throw output.error;
    assert(Number.isInteger(output.status), 'check process exited without a status');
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
    const exe = join(env.SYSTEMROOT, 'System32', 'WindowsPowerShell', 'v1.0', 'powershell.exe');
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
        Buffer.from(source, 'utf16le').toString('base64')], {
        env, encoding: 'utf8', timeout: 10000, windowsHide: true, maxBuffer: 32 * 1024,
    }));
}

async function gui(exe, cwd, env) {
    const child = spawn(exe, [], { cwd, env, stdio: 'ignore' });
    let exited;
    const done = new Promise(ok => {
        child.once('exit', (code, signal) => { exited = { code, signal }; ok(exited); });
        child.once('error', error => { exited = { error }; ok(exited); });
    });
    const observed = new Set();
    const remember = status => {
        for (const row of status.rows) {
            if (row.ProcessId !== child.pid) observed.add(row.Name.toLowerCase());
        }
    };
    try {
        await eventually(() => {
            if (exited) throw new Error('desktop exited before it became ready');
            const state = probeOwnedWindow(child.pid, env);
            remember(state);
            return state.visible && state.native;
        }, 50000, 'isolated desktop window with owned WebView2 did not appear');
        assert(![...observed].some(name => runtimeChild.test(name)), 'unexpected runtime among test children');
        const close = probeOwnedWindow(child.pid, env, true);
        remember(close);
        assert(close.closing, 'could not close the owned desktop window');
        await eventually(() => exited, 15000, 'isolated desktop did not close normally');
        assert.equal(exited.code, 0, 'desktop exit code');
        assert(![...observed].some(name => runtimeChild.test(name)), 'unexpected runtime among test children');
    } finally {
        if (!exited && child.pid) child.kill(); // only this test's child, never a user's process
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
        const binary = join(base, 'MathBank.exe');
        await copyFile(candidate, binary, constants.COPYFILE_EXCL);
        assert.equal(await hash(binary), digest);
        const library = join(base, 'MathBank-data');
        check(binary, base, env, [], false);
        assert(!await exists(library), 'check-only must not create a new default library');
        const checked = [
            check(binary, base, env, ['--new-library', library]),
            check(binary, base, env, ['--library', library]),
            check(binary, base, env, []),
        ];
        for (const result of checked) assert.equal(result.version.current_version, manifest.official_app_version);
        const unrelated = join(base, '已有 无关 目录');
        await mkdir(unrelated);
        const sentinel = join(unrelated, 'untouched.txt');
        await writeFile(sentinel, 'untouched', { flag: 'wx' });
        check(binary, base, env, ['--library', unrelated], false);
        assert.deepEqual(await readdir(unrelated), ['untouched.txt']);
        assert.equal(await readFile(sentinel, 'utf8'), 'untouched');
        const portable = join(work, '首次启动 路径');
        await mkdir(portable);
        const portableApp = join(portable, 'MathBank.exe');
        await copyFile(binary, portableApp, constants.COPYFILE_EXCL);
        await gui(portableApp, portable, env);
        await gui(portableApp, portable, env);
        assert((await lstat(join(portable, 'MathBank-data', 'math_question_bank.db'))).isFile());
        check(portableApp, portable, env, []);
        assert.equal(await hash(candidate), digest);
        console.log(JSON.stringify({ sha256: digest, restrictedPath: true, startupAndReopen: true,
            unrelatedFolderRefused: true, ownedWebView2: true, descendantSnapshot: 'observational',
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
