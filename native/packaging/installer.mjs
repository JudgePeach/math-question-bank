// Build a local, unsigned installer. No SDK downloads, upgrades, or uploads.
import { execFileSync, spawnSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import {
    constants, copyFileSync, existsSync, lstatSync, mkdirSync, mkdtempSync, readFileSync,
    readdirSync, readlinkSync, realpathSync, symlinkSync, writeFileSync
} from 'node:fs';
import { tmpdir } from 'node:os';
import { basename, dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { deepStrictEqual, equal, ok } from 'node:assert/strict';
import { build, hostTarget, verify } from './candidate.mjs';
import { WIN } from './binaries.mjs';

const script = fileURLToPath(import.meta.url);
const root = resolve(dirname(script), '../..');
const manifestFile = 'CANDIDATE-MANIFEST.json';
const hash = file => createHash('sha256').update(readFileSync(file)).digest('hex');
const copy = (from, to) => copyFileSync(from, to, constants.COPYFILE_EXCL);
const run = (command, args) => execFileSync(command, args, {
    cwd: root, stdio: ['ignore', 'inherit', 'inherit'], windowsHide: true
});

export function targetFor(kind, platform = process.platform, arch = process.arch) {
    if (kind === 'windows' && platform === 'win32' && arch === 'x64') return WIN;
    if (kind === 'dmg' && platform === 'darwin') {
        if (arch === 'arm64') return 'aarch64-apple-darwin';
        if (arch === 'x64') return 'x86_64-apple-darwin';
    }
    throw Error('请在 Windows x64 上使用 windows，或在原生 Apple Silicon / Intel Mac 上使用 dmg。');
}

function innoCompiler() {
    const candidates = ['ProgramFiles(x86)', 'ProgramFiles'].map(k => process.env[k])
        .filter(Boolean).map(dir => join(dir, 'Inno Setup 6', 'ISCC.exe'));
    const compiler = candidates.find(path => existsSync(path) && lstatSync(path).isFile());
    ok(compiler, '未找到已安装的 Inno Setup 6。不会下载或安装工具。');
    return compiler;
}

function windowsSetup(work, lab, manifest, compiler) {
    const version = manifest.official_app_version;
    const revision = manifest.source.git_head.slice(0, 7);
    const digest = manifest.files[0].sha256;
    equal(manifest.files[0].path, 'portable/MathBank.exe');
    const exe = join(work, 'MathBank.exe');
    copy(join(lab, manifest.files[0].path), exe);
    equal(hash(exe), digest);
    copy(join(root, 'static/favicon.ico'), join(work, 'MathBank.ico'));
    const iss = join(work, 'windows.iss');
    writeFileSync(iss, '\uFEFF' + readFileSync(join(dirname(script), 'windows.iss'), 'utf8'), {flag: 'wx'});
    run(compiler, ['/DVersion=' + version, '/DRevision=' + revision, '/DDigest=' + digest, iss]);
    const installer = join(work, 'MathBank-' + version + '-Windows-x64-Setup.exe');
    const log = join(work, 'verify.log');
    // InitializeSetup extracts to Inno's temporary directory and exits before any install.
    // Also pass an occupied destination, which PrepareToInstall always refuses.
    const result = spawnSync(installer, ['/VerifyMathBank', '/VERYSILENT', '/SUPPRESSMSGBOXES',
        '/NORESTART', '/NOICONS', '/DIR=' + work, '/LOG=' + log], {
        cwd: work, windowsHide: true, timeout: 60000, stdio: 'ignore'
    });
    if (result.error) throw result.error;
    equal(result.status, 1, '安装包校验模式未按预期退出');
    ok(readFileSync(log, 'utf8').includes('MathBank payload verified ' + digest), '内嵌程序校验失败');
    return installer;
}

// Compare only the intended payload. HFS+ can also create volume metadata at the root.
export function verifyVolume(folder, manifest) {
    const app = join(folder, 'MathBank.app');
    const content = join(app, 'Contents');
    const bin = join(content, 'MacOS');
    for (const dir of [app, content, bin]) ok(lstatSync(dir).isDirectory());
    deepStrictEqual(readdirSync(app), ['Contents']);
    deepStrictEqual(readdirSync(content).sort(), ['Info.plist', 'MacOS']);
    deepStrictEqual(readdirSync(bin), ['MathBank']);
    const allowed = ['MathBank.app/Contents/Info.plist', 'MathBank.app/Contents/MacOS/MathBank'];
    deepStrictEqual(manifest.files.map(f => f.path).sort(), allowed);
    for (const item of manifest.files) {
        const file = join(folder, item.path);
        const stat = lstatSync(file);
        ok(stat.isFile() && stat.size === item.bytes);
        equal(hash(file), item.sha256);
    }
    ok(lstatSync(join(bin, 'MathBank')).mode & 0o100, 'DMG 中的主程序不可执行');
    equal(readlinkSync(join(folder, 'Applications')), '/Applications');
    for (const entry of readdirSync(folder)) {
        ok(['MathBank.app', 'Applications', '.fseventsd', '.Trashes', '.Spotlight-V100',
            '.HFS+ Private Directory Data\r', '.DS_Store'].includes(entry), 'DMG 根目录存在意外文件');
    }
}

function diskImage(work, lab, manifest) {
    const stage = join(work, 'volume');
    const mount = join(work, 'mounted');
    mkdirSync(stage);
    mkdirSync(mount);
    // Only the two files in the verified app, never the checkout or the enclosing lab.
    mkdirSync(join(stage, 'MathBank.app/Contents/MacOS'), { recursive: true });
    for (const file of manifest.files) copy(join(lab, file.path), join(stage, file.path));
    symlinkSync('/Applications', join(stage, 'Applications'));
    verifyVolume(stage, manifest);
    const cpu = manifest.target === 'aarch64-apple-darwin' ? 'arm64' : 'x64';
    const image = join(work, 'MathBank-' + manifest.official_app_version + '-macOS-' + cpu + '.dmg');
    const hdi = args => run('/usr/bin/hdiutil', args);
    hdi(['create', '-volname', 'MathBank', '-fs', 'HFS+', '-format', 'UDZO', '-srcfolder', stage, image]);
    hdi(['verify', image]);
    hdi(['attach', '-readonly', '-nobrowse', '-noautoopen', '-mountpoint', mount, image]);
    try {
        verifyVolume(mount, manifest);
    } finally {
        hdi(['detach', mount]);
    }
    return image;
}

function main(kind) {
    const target = targetFor(kind);
    hostTarget(target);
    const compiler = target === WIN ? innoCompiler() : null;
    const lab = build(target);
    const manifest = verify(lab);
    equal(manifest.target, target);
    equal(manifest.source.dirty, false);
    const work = mkdtempSync(join(realpathSync(tmpdir()), 'MathBank-installer-'));
    const artifact = compiler ? windowsSetup(work, lab, manifest, compiler) : diskImage(work, lab, manifest);
    deepStrictEqual(verify(lab), manifest);
    const parent = join(root, 'Release_Output');
    if (!existsSync(parent)) mkdirSync(parent);
    ok(lstatSync(parent).isDirectory() && realpathSync(parent) === parent, '输出目录不能是链接或接合点');
    const output = mkdtempSync(join(parent, 'MathBank-' + manifest.official_app_version + '-' +
        manifest.source.git_head.slice(0, 7) + '-'));
    const sums = [];
    for (const src of [artifact, join(lab, manifestFile)]) {
        ok(lstatSync(src).isFile() && lstatSync(src).size > 0);
        const dest = join(output, basename(src));
        const digest = hash(src);
        copy(src, dest);
        equal(hash(dest), digest);
        sums.push(digest + '  ' + basename(src));
    }
    writeFileSync(join(output, 'SHA256SUMS.txt'), sums.join('\n') + '\n', {flag: 'wx'});
    console.log(join(output, basename(artifact)));
}

if (process.argv[1] && resolve(process.argv[1]) === script) {
    try {
        if (process.argv.length !== 3) throw Error('用法：node native/packaging/installer.mjs windows|dmg');
        main(process.argv[2]);
    } catch (error) {
        console.error('安装包构建未完成：' + error.message);
        process.exitCode = 1;
    }
}
