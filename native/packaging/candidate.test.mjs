import assert from "node:assert/strict";
import {fileURLToPath} from "node:url";
import {lstatSync,mkdtempSync,readFileSync,rmdirSync,symlinkSync,unlinkSync,writeFileSync} from "node:fs";
import {tmpdir} from "node:os";
import {join} from "node:path";
import {spawnSync} from "node:child_process";
import {test} from "node:test";
import {inspectBinary, WIN} from "./binaries.mjs";
import {hostTarget, stage, strictJson, verify} from "./candidate.mjs";
import {targetFor, verifyVolume} from "./installer.mjs";

const DARWIN = "aarch64-apple-darwin";
const VERSION = "3.1.1";
const origin = {git_head:"a".repeat(40), source_date_epoch:1766000000, dirty:false,
    cargo_lock_sha256:"b".repeat(64), input_tree_sha256:"c".repeat(64), rustc:"rustc 1.99.0"};
const manifest = "CANDIDATE-MANIFEST.json";
const appRoot = "MathBank.app";
const content = join(appRoot,"Contents");
const mac = join(content,"MacOS");

// Delete only these explicit synthetic items in the directory made by this
// test. No recursive deletion and no way to change another package.
function fixture(t, prefix = "p10-package-test-") {
    const root = mkdtempSync(join(tmpdir(),prefix));
    t.after(() => {
        for (const path of [join(mac,"MathBank"),join(content,"Info.plist"),join(content,"other"),
            join("portable","MathBank.exe"),manifest,"input","other","Applications"]) {
            try { unlinkSync(join(root,path)); }
            catch (error) { if (error.code !== "ENOENT") throw error; }
        }
        for (const path of [mac,content,appRoot,"portable","linked", ""]) {
            try { rmdirSync(join(root,path)); }
            catch (error) { if (error.code !== "ENOENT") throw error; }
        }
    });
    return root;
}
function syntheticPe(normal = "kernel32.dll", delayed = "imm32.dll") {
    const b = Buffer.alloc(4096);
    b.write("MZ"); b.writeUInt32LE(0x80,0x3c); b.write("PE\0\0",0x80);
    b.writeUInt16LE(0x8664,0x84); b.writeUInt16LE(1,0x86);
    b.writeUInt16LE(240,0x94); b.writeUInt16LE(2,0x96);
    const opt = 0x98, section = opt + 240;
    b.writeUInt16LE(0x20b,opt); b.writeUInt16LE(2,opt+68); b.writeUInt32LE(16,opt+108);
    b.writeBigUInt64LE(0x1_4000_0000n,opt+24);
    // Each RVA is a known offset within the synthetic section.
    const rva = pos => 0x1000 + pos - 0x200;
    b.writeUInt32LE(0x1000,section+12); b.writeUInt32LE(0xa00,section+16); b.writeUInt32LE(0x200,section+20);
    const setDir=(i,at,len)=>{
        b.writeUInt32LE(rva(at),opt+112+i*8); b.writeUInt32LE(len,opt+116+i*8);
    };
    setDir(1,0x200,40); b.writeUInt32LE(rva(0x300),0x20c); b.write(normal+"\0",0x300,"ascii");
    setDir(13,0x240,64); b.writeUInt32LE(1,0x240); b.writeUInt32LE(rva(0x380),0x244); b.write(delayed+"\0",0x380,"ascii");
    setDir(2,0x600,0x300);
    // Version resource type, name, language, content record.
    for (const [at,kind,next] of [[0x600,16,0x80000020],[0x620,1,0x80000040],[0x640,1033,0x60]]) {
        b.writeUInt16LE(1,at+14); b.writeUInt32LE(kind,at+16); b.writeUInt32LE(next,at+20);
    }
    b.writeUInt32LE(rva(0x700),0x660); b.writeUInt32LE(92,0x664);
    b.writeUInt16LE(92,0x700); b.writeUInt16LE(52,0x702);
    b.write("VS_VERSION_INFO\0",0x706,"utf16le");
    b.writeUInt32LE(0xfeef04bd,0x728);
    for (const offset of [0x730,0x738]) {
        b.writeUInt32LE(0x00030001,offset); b.writeUInt32LE(0x00010000,offset+4);
    }
    return b;
}
function syntheticMacho(path="/usr/lib/libSystem.B.dylib") {
    const len=Math.ceil((24+Buffer.byteLength(path)+1)/8)*8;
    const b=Buffer.alloc(32+24+len);
    const values=[0xfeedfacf,0x0100000c,0,2,2,24+len,0,0,0x32,24,1,13<<16,0,0,
        0xc,len,24,0,0,0];
    values.forEach((n,i)=>b.writeUInt32LE(n,i*4));
    b.write(path,80,"ascii");
    return b;
}

test("parse PE32+, ordinary/delayed imports and VS_VERSION_INFO without executing", () => {
    assert.deepEqual(inspectBinary(syntheticPe(),WIN),{
        format:"PE32+",arch:"x86_64",subsystem:"Windows GUI",imports:["imm32.dll","kernel32.dll"],
        version_resource:{file:"3.1.1.0",product:"3.1.1.0"},
    });
    assert.throws(()=>inspectBinary(syntheticPe("python311.dll"),WIN),/Python/);
    assert.throws(()=>inspectBinary(syntheticPe("kernel32.dll","mupdfcpp64.dll"),WIN),/MuPDF/);
    assert.throws(()=>inspectBinary(syntheticPe().subarray(0,0x75),WIN),/PE/);
    const wrong = syntheticPe();
    wrong.writeUInt16LE(0xaa64,0x84);
    assert.throws(()=>inspectBinary(wrong,WIN),/x64/);
    const signed=syntheticPe();
    signed.writeUInt32LE(0x900,0x98+112+4*8);
    assert.throws(()=>inspectBinary(signed,WIN,{packageCheck:true}),/证书表/);
});

test("Mach-O minimum target and dylib checks are independent of host OS", () => {
    assert.deepEqual(inspectBinary(syntheticMacho(),DARWIN), {
        format:"Mach-O64",arch:"aarch64",subsystem:"macOS",minimum_os_version:"13.0.0",imports:["/usr/lib/libSystem.B.dylib"],
    });
    assert.throws(()=>inspectBinary(syntheticMacho(),"x86_64-apple-darwin"),/CPU/);
    assert.throws(()=>inspectBinary(syntheticMacho("@rpath/libOther.dylib"),DARWIN),/非系统/);
    assert.throws(()=>inspectBinary(syntheticMacho("/usr/lib/libpython3.dylib"),DARWIN),/Python/);
    assert.throws(()=>hostTarget(DARWIN,"win32","arm64"),/真实目标/);
    assert.throws(()=>hostTarget(WIN,"win32","x64",{PROCESSOR_ARCHITEW6432:"ARM64"}),/仿真/);
});

test("stage refuses a pre-existing directory and permits only exact v1 file manifest", t => {
    const input=fixture(t,"p10-input-test-"), output=fixture(t);
    writeFileSync(join(input,"input"),syntheticPe());
    const value=stage(output,join(input,"input"),WIN,VERSION,origin);
    assert.equal(value.files[0].path,"portable/MathBank.exe");
    assert.equal(value.distributable,false);
    assert.equal(value.runtime_native_verified,false);
    assert.deepEqual(verify(output,VERSION),value);
    assert.throws(()=>stage(output,join(input,"input"),WIN,VERSION,origin),/不会覆盖/);
    writeFileSync(join(output,"other"),"no");
    assert.throws(()=>verify(output,VERSION),/不在白名单/);
    unlinkSync(join(output,"other"));
    writeFileSync(join(output,manifest),JSON.stringify({...value,distributable:true}));
    assert.throws(()=>verify(output,VERSION),/包装清单/);
    writeFileSync(join(output,manifest),JSON.stringify(value));
    const original = readFileSync(join(output,"portable","MathBank.exe"));
    original[original.length-1] ^= 1;
    writeFileSync(join(output,"portable","MathBank.exe"),original);
    assert.throws(()=>verify(output,VERSION),/包装清单/);
});

test("unsupported DLL is not accepted by stage", t => {
    const input=fixture(t,"p10-input-test-"), output=fixture(t);
    writeFileSync(join(input,"input"),syntheticPe("rogue-fixture.dll"));
    assert.throws(()=>stage(output,join(input,"input"),WIN,VERSION,origin),/新动态库/);
});

test("Mac v1 .app layout, immutable manifest, and XML version are verified",t=>{
    const input=fixture(t,"p10-input-test-"), output=fixture(t);
    writeFileSync(join(input,"input"),syntheticMacho());
    const value=stage(output,join(input,"input"),DARWIN,VERSION,origin);
    assert.deepEqual(verify(output,VERSION),value);
    const p=join(output,content,"Info.plist");
    writeFileSync(p,readFileSync(p,"utf8").replace("13.0.0","14.0.0"));
    assert.throws(()=>verify(output,VERSION),/Info.plist/);
});

test("duplicate manifest keys (including escaped equivalents) and root link rejected",t=>{
    assert.throws(()=>strictJson(Buffer.from('{"source":{"d":1,"\\u0064":2}}')),/重复/);
    assert.deepEqual(strictJson(Buffer.from('{"source":{"x":[{},false,null,-2.5e+3]}}')),
        {source:{x:[{},false,null,-2500]}});
    const source=fixture(t,"p10-target-"), container=fixture(t,"p10-link-");
    symlinkSync(source,join(container,"linked"),process.platform === "win32" ? "junction":"dir");
    assert.ok(lstatSync(join(container,"linked")).isSymbolicLink());
    assert.throws(()=>verify(join(container,"linked"),VERSION),/链接/);
    if (process.platform !== "win32") unlinkSync(join(container,"linked"));
});

test("build refuses a different host before running cargo", () => {
    const other=process.platform === "win32" ? DARWIN : WIN;
    const tool=fileURLToPath(new URL("./candidate.mjs",import.meta.url));
    const result=spawnSync(process.execPath,[tool,"build","--target",other],{encoding:"utf8",timeout:4000});
    assert.equal(result.status,1);
    assert.match(result.stderr,/真实目标/);
    assert.equal(result.stdout,"");
});

test("installer selection requires the matching native OS and CPU", () => {
    assert.equal(targetFor("windows", "win32", "x64"), WIN);
    assert.equal(targetFor("dmg", "darwin", "arm64"), DARWIN);
    assert.equal(targetFor("dmg", "darwin", "x64"), "x86_64-apple-darwin");
    for (const pair of [["windows","win32","arm64"],["dmg","win32","x64"],
        ["dmg","linux","x64"],["windows","darwin","x64"],["dmg","darwin","ia32"]]) {
        assert.throws(() => targetFor(...pair), /Apple Silicon/);
    }
});

test("DMG verification checks app bytes, inventory and Applications link", t => {
    const input=fixture(t,"p10-input-test-"), volume=fixture(t);
    writeFileSync(join(input,"input"),syntheticMacho());
    const manifest=stage(volume,join(input,"input"),DARWIN,VERSION,origin);
    unlinkSync(join(volume,"CANDIDATE-MANIFEST.json"));
    const executable=join(volume,mac,"MathBank");
    const extra=join(volume,content,"other");
    writeFileSync(extra,"unexpected");
    assert.throws(()=>verifyVolume(volume,manifest),/other/);
    unlinkSync(extra);
    writeFileSync(executable,Buffer.alloc(syntheticMacho().length));
    assert.throws(()=>verifyVolume(volume,manifest),/equal/);
    writeFileSync(executable,syntheticMacho());
    // Windows does not have the POSIX /Applications link or executable bit.
    if (process.platform !== "win32") {
        symlinkSync("/Applications",join(volume,"Applications"));
        verifyVolume(volume,manifest);
        writeFileSync(join(volume,"other"),"unexpected");
        assert.throws(()=>verifyVolume(volume,manifest),/意外文件/);
    }
});
