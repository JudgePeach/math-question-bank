"""Stage only local P10 validation candidates, never installers, ZIPs, or releases.

Build host tooling may use Python. No Python file or runtime enters the candidate.
Use from the checkout: python -B -m native.packaging.candidate --help
"""
from __future__ import annotations

import argparse
import ast
import hashlib
import json
import os
from pathlib import Path
import plistlib
import re
import stat
import subprocess
import sys
import tempfile

from .binaries import BinaryError, inspect_binary, require

ROOT = Path(__file__).resolve().parents[2]
TARGETS = ("x86_64-pc-windows-msvc", "aarch64-apple-darwin", "x86_64-apple-darwin")
APP_ID = "local.mathbank.desktop-p10"
APP = "MathBank"
SCHEMA = "mathbank-p10-validation-candidate-v1"
MAX_BINARY = 512 * 1024 * 1024
WIN = TARGETS[0]
DLL_RUNTIMES = {"msvcp140.dll", "vcruntime140.dll", "vcruntime140_1.dll"}
WIN_SYSTEM = {
    "advapi32.dll","bcrypt.dll","bcryptprimitives.dll","combase.dll","comctl32.dll",
    "crypt32.dll","dwmapi.dll","gdi32.dll","imm32.dll","kernel32.dll","msimg32.dll",
    "ntdll.dll","ole32.dll","oleaut32.dll","secur32.dll","shell32.dll","shlwapi.dll",
    "ucrtbase.dll","user32.dll","version.dll","winhttp.dll","ws2_32.dll",
}
WIN_API_SET = re.compile(r"api-ms-win-(?:core|crt)-[a-z0-9-]+\.dll\Z")


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def json_bytes(data: dict) -> bytes:
    return (json.dumps(data, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode("utf8")


def file(path: Path, limit: int = MAX_BINARY, *, empty: bool = False) -> bytes:
    m = path.lstat()
    require(stat.S_ISREG(m.st_mode) and not getattr(m,"st_file_attributes",0) & 0x400,
            f"拒绝链接或非普通文件：{path.name}")
    require((0 if empty else 1) <= m.st_size <= limit, f"文件大小无效：{path.name}")
    # Refuse changed file identities before reading bytes.
    with path.open("rb") as stream:
        other = os.fstat(stream.fileno())
        require(os.path.samestat(m, other) and other.st_size == m.st_size,
                f"文件在验证期间改变：{path.name}")
        data = stream.read(limit+1)
    require(len(data) == m.st_size, f"读取期间文件大小改变：{path.name}")
    return data


def directory(path: Path) -> None:
    m = path.lstat()
    require(stat.S_ISDIR(m.st_mode) and not getattr(m, "st_file_attributes", 0) & 0x400,
            f"拒绝链接、接合点或非目录：{path.name}")


def official_version(root: Path = ROOT) -> str:
    # This is source metadata, not an import/initialization of the application.
    source = ast.parse(file(root/"mathbank/__init__.py", 16*1024).decode("utf8"))
    fields = [node.value for node in source.body if isinstance(node, ast.Assign)
              and any(isinstance(name, ast.Name) and name.id == "__version__" for name in node.targets)]
    require(len(fields) == 1 and isinstance(fields[0], ast.Constant) and
            isinstance(fields[0].value, str) and re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", fields[0].value),
            "官方版号格式无效")
    return fields[0].value


def candidate_config() -> str:
    config = json.loads(file(ROOT/"native/client/tauri.conf.json", 1 << 20))
    v = official_version()
    require(config.get("productName") == APP and config.get("identifier") == APP_ID,
            "工作树还是旧 lab/渲染探针，不允许标为 P10 桌面候选")
    require(config.get("version") == v, "Tauri 与当前正式版号不一致；不自动改版号")
    return v


def allowed_paths(target: str) -> tuple[str, str | None]:
    return (f"portable/{APP}.exe", None) if target == WIN else (
        f"{APP}.app/Contents/MacOS/{APP}", f"{APP}.app/Contents/Info.plist")


def info_plist(version: str, binary: dict) -> bytes:
    return plistlib.dumps({
        "CFBundleName": APP,
        "CFBundleDisplayName": APP,
        "CFBundleIdentifier": APP_ID,
        "CFBundleExecutable": APP,
        "CFBundlePackageType": "APPL",
        "CFBundleInfoDictionaryVersion": "6.0",
        "CFBundleShortVersionString": version,
        "CFBundleVersion": version,
        "LSMinimumSystemVersion": binary["minimum_os_version"],
        "NSHighResolutionCapable": True,
    }, sort_keys=True)


def validate_identity(binary: dict, target: str, version: str) -> None:
    if target == WIN:
        require(binary.get("version_resource") == {"file": version + ".0", "product": version + ".0"},
                "Windows PE 的 FileVersion/ProductVersion 不等于正式版号")
        # Microsoft VC/UCRT/WebView2 are platform prerequisites, never fetched
        # or silently copied from this host. MuPDF distribution requires explicit
        # licensing and a pinned redistributable before relaxing this gate.
        unknown = sorted(lib for lib in binary["imports"] if lib not in WIN_SYSTEM
                         and lib not in DLL_RUNTIMES and not WIN_API_SET.fullmatch(lib))
        require(not unknown, "Windows 新动态库依赖须单独验证来源与部署：" + ", ".join(unknown))


def inventory(root: Path, allowed: set[str]) -> dict:
    def walk(path: Path):
        directory(path)
        for item in path.iterdir():
            rel = item.relative_to(root).as_posix()
            m = item.lstat()
            require(not stat.S_ISLNK(m.st_mode) and not getattr(m, "st_file_attributes", 0) & 0x400,
                    f"包内有重解析点：{rel}")
            if stat.S_ISDIR(m.st_mode):
                require(any(p.startswith(rel + "/") for p in allowed), f"包内目录不在白名单：{rel}")
                yield from walk(item)
            else:
                require(rel in allowed, f"包内文件不在白名单：{rel}")
                yield rel, item

    entries = dict(walk(root))
    require(entries.keys() == allowed, "发行最小文件集不完整")
    results = []
    for rel, path in sorted(entries.items()):
        data = file(path)
        results.append({"path":rel, "bytes":len(data), "sha256":sha(data)})
    return results


def make_manifest(target: str, binary: dict, version: str, provenance: dict, entries: list[dict]) -> dict:
    return {
        "schema": SCHEMA, "package_kind": "local_validation_candidate", "distributable":False,
        "product": APP, "identifier":APP_ID, "official_app_version":version,
        "target":target, "binary":binary, "files":entries, "source":provenance,
        "platform_prerequisites": (["Microsoft Edge WebView2 Runtime", "Windows x64 system libraries"]
            + sorted(set(binary["imports"]) & DLL_RUNTIMES) if target == WIN else
            ["Apple system WebKit", "macOS SDK/OS deployment target"]),
        "runtime_python_included":False,"mupdf_included":False,"release_signature_applied":False,
        "runtime_native_verified":False,
    }


def stage(lab: Path, exe: Path, target: str, version: str, provenance: dict) -> dict:
    directory(lab)
    require(lab.name.startswith("p10-package-") and not list(lab.iterdir()),
            "只从空的 P10 包装隔离目录开始")
    original = file(exe)
    binary = inspect_binary(original,target)
    validate_identity(binary,target,version)
    real, plist = allowed_paths(target)
    output = lab/real
    output.parent.mkdir(parents=True)
    output.write_bytes(original)
    if plist:
        output.chmod(0o755)
        (lab/plist).write_bytes(info_plist(version,binary))
    package = inventory(lab, {item for item in (real,plist) if item})
    manifest = make_manifest(target,binary,version,provenance,package)
    (lab/"CANDIDATE-MANIFEST.json").write_bytes(json_bytes(manifest))
    return verify(lab)


def verify(lab: Path) -> dict:
    directory(lab)
    manifest = json.loads(file(lab/"CANDIDATE-MANIFEST.json", 1 << 20), object_pairs_hook=unique_json)
    target = manifest.get("target")
    require(target in TARGETS, "清单目标无效")
    version = official_version()
    real, plist = allowed_paths(target)
    allowed = {p for p in (real,plist,"CANDIDATE-MANIFEST.json") if p}
    entries = [i for i in inventory(lab,allowed) if i["path"]!="CANDIDATE-MANIFEST.json"]
    binary = inspect_binary(file(lab/real),target)
    validate_identity(binary,target,version)
    if plist:
        require(os.name=="nt" or (lab/real).stat().st_mode & stat.S_IXUSR, "macOS app 主程序不可执行")
        require(file(lab/plist,1<<20)==info_plist(version,binary), "Info.plist 与版本、入口或部署目标不符")
    provenance = manifest.get("source")
    require(isinstance(provenance,dict) and set(provenance)=={"git_head","source_date_epoch","dirty","cargo_lock_sha256","input_tree_sha256","rustc"} and
            re.fullmatch("[0-9a-f]{40}", str(provenance["git_head"])) and
            all(re.fullmatch("[0-9a-f]{64}",str(provenance[k])) for k in ("cargo_lock_sha256","input_tree_sha256")) and
            type(provenance["dirty"]) is bool and type(provenance["source_date_epoch"]) is int and
            0 < provenance["source_date_epoch"] < 2**32 and
            isinstance(provenance["rustc"],str) and provenance["rustc"].startswith("rustc "),
            "构建来源记录无效")
    expected = make_manifest(target,binary,version,provenance,entries)
    require(manifest==expected, "包装清单与文件、入口或依赖不符")
    return expected


def unique_json(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, "清单包含重复键")
        result[key] = value
    return result


def git(*args):
    return subprocess.check_output(["git","-C",ROOT,*args], text=True, encoding="utf8").strip()



def input_tree():
    # Only source and shipped public resources: no customer DB, config, image
    # uploads, local archives or generated front-end/webview caches.
    tracked = subprocess.check_output(
        ["git","-C",ROOT,"ls-files","-z","--cached","--others","--exclude-standard",
         "native/Cargo.toml","native/Cargo.lock","native/client","native/crates",
         "mathbank/__init__.py","mathbank/resources","static/index.html","static/js",
         "static/lib","static/css","static/favicon.png","static/favicon.ico",
         "static/favicon.svg","static/apple-touch-icon.png","LICENSE"]).split(b"\0")
    hashes = hashlib.sha256()
    for raw in sorted(set(tracked)-{b""}):
        relative = raw.decode("utf8")
        path = ROOT/relative
        parts = relative.split("/")
        require(all(part not in ("", ".", "..") for part in parts), "输入路径逃离工作树")
        if any(part.startswith(".") or part.lower() in ("uploads","test_uploads","web-dist","target","data_backup")
               for part in parts) or path.suffix.lower() in (".db",".sqlite",".sqlite3",".pem",".key",".pfx"):
            # Local files in source-named directories are not build evidence.
            continue
        for ancestor in path.parents:
            if ancestor == ROOT:
                break
            directory(ancestor)
        data = file(path,32<<20,empty=True)
        hashes.update(raw+b"\0"+hashlib.sha256(data).digest())
    return hashes.hexdigest()

def source_id(allow_dirty):
    dirty = bool(git("status","--porcelain","--untracked-files=all"))
    require(allow_dirty or not dirty, "工作树不干净；未提交的验证请显式 --dirty-validation，不能当干净构建")
    return {"git_head":git("rev-parse","HEAD"),"source_date_epoch":int(git("show","-s","--format=%ct","HEAD")),
            "dirty":dirty,"cargo_lock_sha256":sha(file(ROOT/"native/Cargo.lock", 4<<20)),
            "input_tree_sha256":input_tree(),
            "rustc":subprocess.check_output(["rustc","--version"],text=True,encoding="utf8").strip()}


def preflight(target):
    version = candidate_config()
    require(sys.platform == ("win32" if target == WIN else "darwin"),
            "须在真实目标平台构建与试运行，不以安装 cross target 代替")
    return version


def build(target: str, allow_dirty: bool) -> Path:
    version = preflight(target)
    provenance = source_id(allow_dirty)
    root = ROOT/"native/target"
    root.mkdir(exist_ok=True)
    directory(root)
    scratch = root/"p10-package-release"
    scratch.mkdir(exist_ok=True)
    directory(scratch)
    env = dict(os.environ, CARGO_INCREMENTAL="0", SOURCE_DATE_EPOCH=str(provenance["source_date_epoch"]))
    # Host rustflags, compiler wrapper and Tauri overrides cannot alter a
    # validation build unnoticed. Cargo.lock and cached dependencies are explicit.
    for key in ("RUSTFLAGS","CARGO_ENCODED_RUSTFLAGS","RUSTC_WRAPPER","RUSTC_WORKSPACE_WRAPPER","TAURI_CONFIG",
                "MATHBANK_MUPDF_SDK"):
        env.pop(key,None)
    subprocess.run(["cargo","build","--release","--offline","--locked","--target",target,
                    "--manifest-path",str(ROOT/"native/Cargo.toml"),"--target-dir",str(scratch),
                    "-p","mathbank-desktop","--bin","mathbank-desktop"],cwd=ROOT,env=env,check=True)
    require(source_id(allow_dirty)==provenance and candidate_config()==version,
            "构建时版本、提交、公开输入或 Cargo.lock 发生变化，不暂存候选")
    exe = scratch/target/"release"/("mathbank-desktop.exe" if target==WIN else "mathbank-desktop")
    lab = Path(tempfile.mkdtemp(prefix="p10-package-"))
    stage(lab,exe,target,version,provenance)
    return lab


def cli() -> int:
    options = argparse.ArgumentParser(description=__doc__)
    subs=options.add_subparsers(dest="operation",required=True)
    for action in ("inspect-binary","build"):
        cmd=subs.add_parser(action)
        cmd.add_argument("--target",required=True,choices=TARGETS)
        if action=="inspect-binary":
            cmd.add_argument("file",type=Path)
        else:
            cmd.add_argument("--dirty-validation",action="store_true")
    subs.add_parser("verify").add_argument("directory",type=Path)
    args=options.parse_args()
    try:
        if args.operation=="inspect-binary":
            print(json.dumps(inspect_binary(file(args.file),args.target),ensure_ascii=False,indent=2))
        elif args.operation=="build":
            print(f"本地候选包（未发版）：{build(args.target,args.dirty_validation)}")
        else:
            print(json.dumps(verify(args.directory),ensure_ascii=False,indent=2))
    except (BinaryError, OSError, ValueError, subprocess.CalledProcessError) as exc:
        print(f"P10 包装检查失败：{exc}",file=sys.stderr)
        return 1
    return 0


if __name__=="__main__":
    raise SystemExit(cli())
