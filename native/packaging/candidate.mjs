/** Local P10 candidate staging only; no installer, signing, or publication. */
import {execFileSync, spawnSync} from "node:child_process";
import {createHash} from "node:crypto";
import {constants, closeSync, fstatSync, lstatSync, mkdirSync, mkdtempSync, openSync, readSync,
    readdirSync, realpathSync, writeFileSync} from "node:fs";
import {tmpdir} from "node:os";
import {basename, dirname, join, resolve, extname, relative, sep} from "node:path";
import {fileURLToPath} from "node:url";
import {isDeepStrictEqual} from "node:util";
import {inspectBinary, requireCondition as check, TARGETS, WIN} from "./binaries.mjs";

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), "..", "..");
const APP = "MathBank", APP_ID = "local.mathbank.desktop-p10";
const SCHEMA = "mathbank-p10-validation-candidate-v1";
const MANIFEST = "CANDIDATE-MANIFEST.json";
const MAX_BINARY = 512 * 1024 * 1024;
const DLL_RUNTIMES = new Set(["msvcp140.dll", "vcruntime140.dll", "vcruntime140_1.dll"]);
const WIN_SYSTEM = new Set(("advapi32.dll bcrypt.dll bcryptprimitives.dll combase.dll comctl32.dll " +
    "crypt32.dll dwmapi.dll gdi32.dll imm32.dll kernel32.dll msimg32.dll ntdll.dll ole32.dll oleaut32.dll " +
    "secur32.dll shell32.dll shlwapi.dll ucrtbase.dll user32.dll version.dll winhttp.dll ws2_32.dll").split(" "));
const WIN_API_SET = /^api-ms-win-(?:core|crt)-[a-z0-9-]+\.dll$/;
const SHA256 = /^[0-9a-f]{64}$/;
const SEMVER = /^[0-9]+\.[0-9]+\.[0-9]+$/;
const utf8 = bytes => new TextDecoder("utf-8", {fatal: true}).decode(bytes);
const sha = bytes => createHash("sha256").update(bytes).digest("hex");
const pathKey = path => process.platform === "win32" ? path.toLowerCase() : path;
const plain = o => o !== null && typeof o === "object" && Object.getPrototypeOf(o) === Object.prototype;

function noRedirect(path) {
    check(pathKey(realpathSync.native(path)) === pathKey(resolve(path)), "拒绝经链接重定向的路径：" + basename(path));
}
function directory(path) {
    const meta = lstatSync(path);
    check(meta.isDirectory() && !meta.isSymbolicLink(), "拒绝链接、接合点或非目录：" + basename(path));
    noRedirect(path);
}
function file(path, limit = MAX_BINARY, {empty = false} = {}) {
    const first = lstatSync(path, {bigint:true});
    check(first.isFile() && !first.isSymbolicLink(), "拒绝链接或非普通文件：" + basename(path));
    check(first.size >= (empty ? 0n : 1n) && first.size <= BigInt(limit), "文件大小无效：" + basename(path));
    noRedirect(path);
    const fd = openSync(path, constants.O_RDONLY | (constants.O_NOFOLLOW || 0));
    try {
        const same = next => first.ino === next.ino && first.dev === next.dev && first.size === next.size &&
            first.mtimeNs === next.mtimeNs && first.ctimeNs === next.ctimeNs;
        check(same(fstatSync(fd,{bigint:true})), "文件在验证期间改变：" + basename(path));
        const data = Buffer.alloc(Number(first.size));
        let total = 0;
        while (total < data.length) {
            const count = readSync(fd, data, total, data.length-total, null);
            check(count > 0, "读取期间文件大小改变：" + basename(path));
            total += count;
        }
        check(readSync(fd,Buffer.alloc(1),0,1,null) === 0 && same(fstatSync(fd,{bigint:true})) &&
            same(lstatSync(path,{bigint:true})), "读取期间文件改变：" + basename(path));
        return data;
    } finally { closeSync(fd); }
}

// Node lstat/canonical checks catch links and junctions. Windows exposes
// additional reparse types not represented as symlinks; check those explicitly
// on the fixed, small package path set with stock PowerShell, never following
// a link or interpolating a supplied pathname into executable code.
function checkWindowsAttributes(paths) {
    if (process.platform !== "win32") return;
    const powershell = join(process.env.SystemRoot || "C:\\Windows", "System32", "WindowsPowerShell", "v1.0", "powershell.exe");
    const script = "$ErrorActionPreference='Stop'; foreach ($p in (ConvertFrom-Json -InputObject $env:MATHBANK_PACK_PATHS)) { " +
        "$e=Get-Item -LiteralPath $p -Force; if (($e.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0) { exit 7 } }; exit 0";
    const encoded = Buffer.from(script,"utf16le").toString("base64");
    const result = spawnSync(powershell, ["-NoProfile","-NonInteractive","-EncodedCommand",encoded],
        {env:{...process.env, MATHBANK_PACK_PATHS:JSON.stringify(paths)}, timeout:10_000, windowsHide:true, stdio:"ignore"});
    check(result.status === 0, "拒绝 Windows 重解析点或无法核验文件属性");
}

// JSON.parse alone silently accepts duplicate object names. Check every
// object in this small manifest (including escaped spellings) before parsing.
export function strictJson(b) {
    const source = utf8(b);
    let at = 0;
    const white = () => { while (/[ \t\r\n]/.test(source[at] || "")) at++; };
    const fail = () => { throw new Error("清单不是有效 JSON 或包含重复键"); };
    const take = c => { if (source[at++] !== c) fail(); };
    const str = () => {
        if (source[at] !== '"') fail();
        const start = at++;
        while (at < source.length) {
            const char = source[at++];
            if (char === '"') return JSON.parse(source.slice(start, at));
            if (char === "\\") at++;
        }
        fail();
    };
    function value(depth) {
        if (depth > 64) fail();
        white();
        if (source[at] === "{") {
            at++; white();
            const keys = new Set();
            if (source[at] === "}") { at++; return; }
            for (;;) {
                const key = str();
                if (keys.has(key)) fail();
                keys.add(key); white(); take(":"); value(depth + 1); white();
                if (source[at] === "}") { at++; return; }
                take(","); white();
            }
        }
        if (source[at] === "[") {
            at++; white();
            if (source[at] === "]") { at++; return; }
            for (;;) {
                value(depth + 1); white();
                if (source[at] === "]") { at++; return; }
                take(",");
            }
        }
        if (source[at] === '"') { str(); return; }
        const literal = /(?:true|false|null|-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?)/y;
        literal.lastIndex = at;
        if (!literal.test(source)) fail();
        at = literal.lastIndex;
    }
    value(0); white();
    if (at !== source.length) fail();
    return JSON.parse(source);
}

function officialVersion(root = ROOT) {
    const runtime = utf8(file(join(root,"native","crates","api","src","native_runtime.rs"),1<<20));
    const ids = [...runtime.matchAll(/^pub const VERSION:\s*&str\s*=\s*"([\d.]+)"\s*;/gm)];
    check(ids.length === 1 && SEMVER.test(ids[0][1]), "Rust 官方版号格式无效");
    return ids[0][1];
}
function config(root = ROOT) {
    const value = strictJson(file(join(root,"native","client","tauri.conf.json"),1<<20));
    const version = officialVersion(root);
    check(value.productName === APP && value.identifier === APP_ID, "拒绝将 lab/渲染探针标为桌面候选");
    check(value.version === version, "Tauri 与 Rust 官方版号不一致；不自动改版号");
    return version;
}
function paths(target) {
    return target === WIN ? ["portable/MathBank.exe", null]
        : ["MathBank.app/Contents/MacOS/MathBank","MathBank.app/Contents/Info.plist"];
}
function plistBytes(v, binary) {
    const values = {CFBundleName:APP, CFBundleDisplayName:APP, CFBundleIdentifier:APP_ID,
        CFBundleExecutable:APP, CFBundlePackageType:"APPL", CFBundleInfoDictionaryVersion:"6.0",
        CFBundleShortVersionString:v, CFBundleVersion:v, LSMinimumSystemVersion:binary.minimum_os_version,
        NSHighResolutionCapable:true};
    const lines = Object.keys(values).sort().flatMap(key => [
        "\t<key>" + key + "</key>",
        typeof values[key] === "boolean" ? "\t<true/>" : "\t<string>" + values[key] + "</string>",
    ]);
    return Buffer.from(['<?xml version="1.0" encoding="UTF-8"?>',
        '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">',
        '<plist version="1.0">', "<dict>", ...lines, "</dict>", "</plist>", ""].join("\n"));
}
function validateIdentity(binary, target, version) {
    if (target !== WIN) return;
    check(isDeepStrictEqual(binary.version_resource, {file:version+".0", product:version+".0"}),
        "Windows PE FileVersion/ProductVersion 不等于正式版号");
    const unknown = binary.imports.filter(dll => !WIN_SYSTEM.has(dll) && !DLL_RUNTIMES.has(dll) && !WIN_API_SET.test(dll));
    check(unknown.length === 0, "Windows 新动态库依赖须单独验证来源与部署：" + unknown.join(", "));
}
function inventory(root, allowed) {
    const entries = new Map(), candidates = [root];
    function walk(path, prefix) {
        directory(path);
        for (const item of readdirSync(path,{withFileTypes:true})) {
            const name = prefix + item.name, local = join(path,item.name);
            candidates.push(local);
            check(!item.isSymbolicLink(), "包内有重解析点：" + name);
            if (item.isDirectory()) {
                check(allowed.some(p => p.startsWith(name+"/")), "包内目录不在白名单：" + name);
                walk(local,name+"/");
            } else {
                check(item.isFile() && allowed.includes(name), "包内文件不在白名单：" + name);
                entries.set(name,local);
            }
        }
    }
    walk(root,"");
    check(entries.size === allowed.length && allowed.every(p=>entries.has(p)), "发行最小文件集不完整");
    checkWindowsAttributes(candidates);
    return [...entries.keys()].sort().map(path => {
        const data = file(entries.get(path),path.endsWith(".exe") || path.endsWith("/MathBank") ? MAX_BINARY : 1<<20);
        return {path,bytes:data.length,sha256:sha(data)};
    });
}
function make(target,binary,version,provenance,entries) {
    return {schema:SCHEMA,package_kind:"local_validation_candidate",distributable:false,
        product:APP,identifier:APP_ID,official_app_version:version,target,binary,files:entries,source:provenance,
        platform_prerequisites:target === WIN ? ["Microsoft Edge WebView2 Runtime","Windows x64 system libraries",
            ...binary.imports.filter(d=>DLL_RUNTIMES.has(d))] : ["Apple system WebKit","macOS SDK/OS deployment target"],
        runtime_python_included:false,mupdf_included:false,release_signature_applied:false,runtime_native_verified:false};
}
function provenanceValid(p) {
    return plain(p) && Object.keys(p).sort().join(",") ===
        "cargo_lock_sha256,dirty,git_head,input_tree_sha256,rustc,source_date_epoch" &&
        typeof p.git_head === "string" && /^[0-9a-f]{40}$/.test(p.git_head) &&
        typeof p.cargo_lock_sha256 === "string" && SHA256.test(p.cargo_lock_sha256) &&
        typeof p.input_tree_sha256 === "string" && SHA256.test(p.input_tree_sha256) &&
        typeof p.dirty === "boolean" && Number.isInteger(p.source_date_epoch) && p.source_date_epoch > 0 &&
        p.source_date_epoch < 2**32 && typeof p.rustc === "string" && p.rustc.length <= 512 &&
        p.rustc.startsWith("rustc ") && !/[\r\n]/.test(p.rustc);
}
export function verify(lab, version = officialVersion()) {
    lab = resolve(lab);
    directory(lab);
    checkWindowsAttributes([lab,join(lab,MANIFEST)]);
    const manifest = strictJson(file(join(lab,MANIFEST),1<<20));
    check(plain(manifest) && TARGETS.includes(manifest.target), "清单目标无效");
    const target = manifest.target;
    const [real, plist] = paths(target);
    const entries = inventory(lab,[real,plist,MANIFEST].filter(Boolean)).filter(row=>row.path!==MANIFEST);
    const data = file(join(lab,real)), recorded = entries.find(row=>row.path===real);
    check(data.length === recorded.bytes && sha(data) === recorded.sha256, "可执行文件在检查期间改变");
    const binary = inspectBinary(data,target,{packageCheck:true});
    validateIdentity(binary,target,version);
    if (plist) {
        check(process.platform === "win32" || (lstatSync(join(lab,real)).mode & 0o100), "macOS app 主程序不可执行");
        const bytes = file(join(lab,plist),1<<20);
        const row = entries.find(row=>row.path===plist);
        check(row.bytes === bytes.length && row.sha256 === sha(bytes) && bytes.equals(plistBytes(version,binary)),
            "Info.plist 与版本、入口或部署目标不符");
    }
    check(provenanceValid(manifest.source), "构建来源记录无效");
    const expected = make(target,binary,version,manifest.source,entries);
    check(isDeepStrictEqual(manifest,expected), "包装清单与文件、入口或依赖不符");
    return expected;
}

export function stage(lab, exe, target, version, provenance) {
    lab = resolve(lab);
    directory(lab);
    check(basename(lab).startsWith("p10-package-") && readdirSync(lab).length === 0,
        "只从空的 P10 包装隔离目录开始；不会覆盖文件");
    checkWindowsAttributes([lab,resolve(exe)]);
    check(provenanceValid(provenance), "构建来源记录无效");
    const original = file(resolve(exe));
    const binary = inspectBinary(original,target,{packageCheck:true});
    validateIdentity(binary,target,version);
    const [real, plist] = paths(target);
    const artifact = join(lab,real);
    mkdirSync(dirname(artifact),{recursive:true});
    writeFileSync(artifact,original,{flag:"wx",mode:0o755});
    if (plist) writeFileSync(join(lab,plist),plistBytes(version,binary),{flag:"wx"});
    const entries = inventory(lab,[real,plist].filter(Boolean));
    const manifest = make(target,binary,version,provenance,entries);
    writeFileSync(join(lab,MANIFEST),JSON.stringify(manifest,null,2)+"\n",{flag:"wx"});
    return verify(lab,version);
}

function git(...args) {
    return execFileSync("git",["-C",ROOT,...args],{maxBuffer:16<<20,windowsHide:true});
}
function inputTree(allowDirty) {
    const tracked = utf8(git("ls-files","-z","--cached","--others","--exclude-standard",
        "native/Cargo.toml","native/Cargo.lock","native/client","native/crates","native/packaging",
        "mathbank/resources","static/index.html","static/js","static/lib","static/css",
        "static/favicon.png","static/favicon.ico","static/favicon.svg","static/apple-touch-icon.png","LICENSE")).split("\0");
    const deleted = allowDirty ? new Set(utf8(git("ls-files","-z","--deleted")).split("\0")) : new Set();
    const hash = createHash("sha256");
    for (const raw of [...new Set(tracked.filter(Boolean))].sort((a,b)=>Buffer.compare(Buffer.from(a),Buffer.from(b)))) {
        const parts = raw.split("/");
        check(parts.every(part=>part && part !== "." && part !== ".." && !/[\\:]/.test(part)), "输入路径逃离工作树");
        if (parts.some(part=>part.startsWith(".") || ["uploads","test_uploads","web-dist","target","data_backup"].includes(part.toLowerCase())) ||
            [".db",".sqlite",".sqlite3",".pem",".key",".pfx",".py",".pyc"].includes(extname(raw).toLowerCase())) continue;
        const path = join(ROOT,...parts);
        const rel = relative(ROOT,path);
        check(rel && rel.split(sep)[0] !== "..", "输入路径逃离工作树");
        if (deleted.has(raw)) {
            // A deliberate un-staged deletion in dirty-validation is part of
            // its snapshot, not a fault or a reason to ignore another path.
            let missing = false;
            try { lstatSync(path); } catch (error) { if (error.code !== "ENOENT") throw error; missing = true; }
            check(missing, "待删除文件在验证期间改变");
            hash.update(raw+"\0").update(Buffer.from([0]));
            continue;
        }
        for (let ancestor = dirname(path); ancestor !== ROOT; ancestor = dirname(ancestor)) directory(ancestor);
        const data = file(path,32<<20,{empty:true});
        hash.update(raw+"\0","utf8").update(Buffer.from([1])).update(createHash("sha256").update(data).digest());
    }
    return hash.digest("hex");
}
function sourceId(allowDirty) {
    const dirty = utf8(git("status","--porcelain","--untracked-files=all")).trim() !== "";
    check(allowDirty || !dirty, "工作树不干净；未提交的验证请显式 --dirty-validation");
    return {git_head:utf8(git("rev-parse","HEAD")).trim(),
        source_date_epoch:Number(utf8(git("show","-s","--format=%ct","HEAD")).trim()), dirty,
        cargo_lock_sha256:sha(file(join(ROOT,"native","Cargo.lock"),4<<20)), input_tree_sha256:inputTree(allowDirty),
        rustc:utf8(execFileSync("rustc",["--version"],{cwd:ROOT,windowsHide:true})).trim()};
}
export function hostTarget(target, platform=process.platform, architecture=process.arch, environment=process.env) {
    const arches = {[WIN]:"x64","x86_64-apple-darwin":"x64","aarch64-apple-darwin":"arm64"};
    check(TARGETS.includes(target) && architecture === arches[target] &&
        platform === (target === WIN ? "win32" : "darwin"),
    "须在真实目标系统和架构构建，不使用 cross target");
    if (target === WIN) check(!environment.PROCESSOR_ARCHITEW6432 ||
        /^AMD64$/i.test(environment.PROCESSOR_ARCHITEW6432), "不能在异架构 Windows 仿真下签收构建");
    else if (platform === process.platform && platform === "darwin") {
        const translated = spawnSync("/usr/sbin/sysctl",["-n","sysctl.proc_translated"],{encoding:"utf8"});
        check(translated.status !== 0 || translated.stdout.trim() !== "1", "不能用 Rosetta 作为原生 Intel 构建宿主");
    }
}
export function build(target, allowDirty = false) {
    hostTarget(target);
    const version = config();
    const provenance = sourceId(allowDirty);
    check(provenanceValid(provenance), "构建来源记录无效");
    const targetRoot = join(ROOT,"native","target");
    mkdirSync(targetRoot,{recursive:true});
    directory(targetRoot);
    const scratch = join(targetRoot,"p10-package-release");
    mkdirSync(scratch,{recursive:true});
    directory(scratch);
    const env = Object.fromEntries(Object.entries(process.env).filter(([key]) =>
        !/^(RUSTFLAGS$|RUSTC$|CARGO_ENCODED_RUSTFLAGS$|RUSTC_WRAPPER$|RUSTC_WORKSPACE_WRAPPER$|TAURI_CONFIG$|MATHBANK_MUPDF_SDK$|CARGO_BUILD_RUSTFLAGS$|CARGO_TARGET_.*_RUSTFLAGS$|CARGO_PROFILE_RELEASE_)/i.test(key)));
    const result = spawnSync("cargo",["build","--release","--offline","--locked","--target",target,
        "--manifest-path",join(ROOT,"native","Cargo.toml"),"--target-dir",scratch,
        "-p","mathbank-desktop","--bin","mathbank-desktop"],{
        cwd:ROOT, env:{...env,CARGO_INCREMENTAL:"0",SOURCE_DATE_EPOCH:String(provenance.source_date_epoch)},
        stdio:["ignore",2,2],windowsHide:true,
    });
    if (result.error) throw result.error;
    check(result.status === 0, "Cargo 构建失败");
    check(isDeepStrictEqual(sourceId(allowDirty),provenance) && config() === version,
        "构建时版本、提交、公开输入或 Cargo.lock 发生变化，不暂存候选");
    const lab = mkdtempSync(join(realpathSync.native(tmpdir()),"p10-package-"));
    const exe = join(scratch,target,"release",target === WIN ? "mathbank-desktop.exe":"mathbank-desktop");
    stage(lab,exe,target,version,provenance);
    return lab;
}

const usage = "node native/packaging/candidate.mjs build --target <target> [--dirty-validation]\n" +
    "node native/packaging/candidate.mjs verify <directory>\n" +
    "node native/packaging/candidate.mjs inspect-binary --target <target> <file>";
export function cli(args) {
    const [op,...params] = args;
    if (!op || op === "--help" || op === "-h") { console.log(usage); return; }
    if (op === "verify") {
        check(params.length === 1 && !params[0].startsWith("--"),usage);
        console.log(JSON.stringify(verify(params[0]),null,2));
        return;
    }
    const positional = [];
    let target, dirty = false;
    for (let i=0;i<params.length;i++) {
        const arg = params[i];
        if (arg === "--target" && target === undefined) target = params[++i];
        else if (arg === "--dirty-validation" && op === "build" && !dirty) dirty = true;
        else { check(!arg.startsWith("--"),usage); positional.push(arg); }
    }
    check(TARGETS.includes(target),usage);
    if (op === "build") {
        check(!positional.length,usage);
        console.log(build(target,dirty));
    } else if (op === "inspect-binary") {
        check(positional.length === 1,usage);
        checkWindowsAttributes([resolve(positional[0])]);
        console.log(JSON.stringify(inspectBinary(file(resolve(positional[0])),target),null,2));
    } else throw new Error(usage);
}
if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
    try { cli(process.argv.slice(2)); }
    catch (error) { console.error("P10 包装检查失败：" + error.message); process.exitCode = 1; }
}
