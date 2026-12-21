"""Generate offline notices from the *built* Go program and the reviewed UI/JAR inputs.

Run on the build machine only. The bundle contains legal texts, package names,
versions and public project URLs. Never serialize go env, build settings or paths.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import xml.etree.ElementTree as ET

LINK = Path(__file__).resolve().parents[1]
SOURCE = LINK.parent
LICENSES = LINK / "licenses"
KATEX = SOURCE / "static/lib/katex"
STIX = SOURCE / "static/lib/fonts/stix"
STIX_ASSETS = ("math.css", "regular.woff2", "italic.woff2", "bold.woff2", "bold-italic.woff2")
TOOLS = Path(os.environ.get("MC", "~/.cache/mathbank-link")).expanduser()
ANDROID = "{http://schemas.android.com/apk/res/android}"
LEGAL = re.compile(r"(?:licen[cs]e|copying|copyright|authors|patents|notice)(?:\.(?:md|txt|rst))?$", re.I)
JARS = {
    "kotlin": ("kotlin/kotlin-stdlib-2.2.21.jar", "6558a3d233da56a20934b32159f9db5f86ed5816ef098f78a2c223dc6abb79dd"),
    "zxing": ("download/zxing.jar", "71de5d89341b5fcf5dd89da7f44e84d825d0e084cdf3ec77c9abe26b0f0ceb13"),
}
SUBLICENSES = {
    "github.com/klauspost/compress": ("internal/snapref/LICENSE", "zstd/internal/xxhash/LICENSE.txt"),
}


def read(path: Path) -> str:
    if path.is_symlink() or not path.is_file() or not 0 < path.stat().st_size <= 2 << 20:
        raise ValueError(f"Missing or unsafe notice: {path.name}")
    value = path.read_bytes().decode("utf-8")
    if not value.strip() or "\x00" in value:
        raise ValueError(f"Empty or invalid notice: {path.name}")
    return value


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def check_inputs():
    locked = json.loads(read(LICENSES / "inputs.json"))
    inputs = [KATEX / file for file in ("katex.min.js", "katex.min.css", "LICENSE.txt", "OFL.txt")]
    inputs += list((KATEX / "fonts").glob("*.woff2")) + list(LICENSES.glob("*/*.txt"))
    inputs += [STIX / file for file in (*STIX_ASSETS, "OFL.txt", "FONTLOG.txt")]
    if any(p.is_symlink() for p in inputs) or {
        p.relative_to(SOURCE).as_posix(): digest(p) for p in inputs
    } != locked:
        raise ValueError("Review KaTeX, fonts and pinned third-party notices before updating licenses/inputs.json")


def document(name, text):
    return {"label": name, "text": text}


def entry(name, version, license_name, purpose, source, documents, group):
    if not documents or any(not d["text"].strip() for d in documents):
        raise ValueError(f"No legal text for {name}")
    return {"name": name, "version": version, "license": license_name, "purpose": purpose,
            "source": source, "documents": documents, "group": group}


def common():
    check_inputs()
    identity = ET.parse(LINK / "android/AndroidManifest.xml").getroot().attrib
    project = entry("MathBank 主项目", "AGPLv3", "GNU AGPL v3",
                    "题库主项目的软件许可。题目、配图及第三方组件各有权利归属。此处的仓库地址不代表包含当前试用版源码。",
                    "https://github.com/JudgePeach/math-question-bank",
                    [document("LICENSE", read(SOURCE / "LICENSE"))], "项目许可")
    math = [
        entry("KaTeX", "0.16.8", "MIT", "本地数学公式渲染。手机端另附 MathBank 的中学数学符号适配。",
              "https://github.com/KaTeX/KaTeX/tree/v0.16.8",
              [document("LICENSE", read(KATEX / "LICENSE.txt"))], "数学排版"),
        entry("KaTeX 数学字体", "0.16.8", "SIL Open Font License 1.1",
              "随 KaTeX 分发的 WOFF2 字体。保留原始字形、版权和保留字体名。",
              "https://github.com/KaTeX/KaTeX/tree/v0.16.8/src/fonts",
              [document("OFL 1.1 · 字体版权与保留名称", read(KATEX / "OFL.txt"))], "数学排版"),
        entry("STIX Two Math", "2.12 b168", "SIL Open Font License 1.1",
              "数学公式用字。MathBank 将原字体制成四种 WOFF2 子集，适配正斜体和粗体字符映射。",
              "https://github.com/stipub/stixfonts",
              [document("OFL 1.1", read(STIX / "OFL.txt")), document("FONTLOG", read(STIX / "FONTLOG.txt"))],
              "数学排版"),
    ]
    return {"schema": 1, "platform": "web", "version": identity[ANDROID + "versionName"],
            "project": project, "items": math}


def classify(value):
    s = " ".join(value.lower().split())
    if "redistribution and use in source and binary forms" in s:
        if "neither the name" in s or "names of its contributors" in s:
            return "BSD-3-Clause"
        if "redistributions in binary form" in s:
            return "BSD-2-Clause"
    if "apache license" in s and "version 2.0" in s:
        return "Apache-2.0"
    if "permission is hereby granted" in s and "without restriction" in s:
        return "MIT"
    if "permission to use, copy, modify, and distribute" in s and "with or without fee" in s:
        return "ISC"
    raise ValueError("Unrecognized Go license. Review before building.")


def legal_files(directory):
    files = [p for p in directory.iterdir() if LEGAL.fullmatch(p.name)]
    if not any(p.stem.lower() in ("license", "licence", "copying") for p in files):
        raise ValueError(f"Missing dependency license for {directory.name}")
    return [document(p.name, read(p)) for p in sorted(files)]


def go_notices(binary, go=None):
    """Use module paths and versions from the final executable, never all of go.mod."""
    settings = dict(os.environ, GOWORK="off", GOPROXY="off", GOTOOLCHAIN="local", GOENV="off", GOFLAGS="")
    if go is None and (TOOLS / "go/bin/go").is_file():
        # android.sh exports these values for its children only. Use the same
        # toolchain on a subsequent, independent check_artifacts.py invocation.
        go = str(TOOLS / "go/bin/go")
        settings.setdefault("GOPATH", str(TOOLS / "gopath"))
    go = go or shutil.which("go") or "go"

    def output(*args):
        return json.loads(subprocess.check_output(
            [go, *args], env=settings,
            cwd=LINK, encoding="utf-8",
        ))

    info = output("version", "-m", "-json", str(Path(binary).resolve()))
    env = output("env", "-json", "GOMODCACHE", "GOROOT", "GOVERSION")
    if info["GoVersion"] != env["GOVERSION"]:
        raise ValueError("Use the same Go SDK that built the program")
    cache, sdk = Path(env["GOMODCACHE"]), Path(env["GOROOT"])
    locked = set(read(LINK / "go.sum").splitlines())
    docs = legal_files(sdk)
    for path in sorted((sdk / "src/vendor/golang.org/x").iterdir()):
        if path.is_dir():
            for f in legal_files(path):
                docs.append(document("vendor/golang.org/x/" + path.name + "/" + f["label"], f["text"]))
    items = [entry("Go", info["GoVersion"], "BSD-3-Clause", "Go 运行时、标准库及随附的扩展包。",
                   "https://go.dev/", docs, "运行环境")]
    credits = json.loads(read(LICENSES / "go-credits.json"))
    seen = set()
    for dep in info["Deps"]:
        module, version = dep["Path"], dep["Version"]
        if module == "mathbank.local/link" and info["Path"] == "gobind/gobind":
            continue
        if (dep.get("Replace") or module in seen or not re.fullmatch(r"[a-zA-Z0-9./_-]+", module)
                or ".." in module or module.startswith("/") or not re.fullmatch(r"v[0-9A-Za-z.+_-]+", version)
                or f"{module} {version} {dep.get('Sum', '')}" not in locked):
            raise ValueError(f"Unverified module {module}. Review go.sum and its license.")
        seen.add(module)
        escaped = re.sub("[A-Z]", lambda m: "!" + m[0].lower(), module + "@" + version)
        directory = cache / escaped
        if not directory.resolve().is_relative_to(cache.resolve()):
            raise ValueError(f"Invalid module cache entry: {module}")
        docs = legal_files(directory)
        license_text = next(rec["text"] for rec in docs if Path(rec["label"]).stem.lower() in ("license","copying","licence"))
        label = classify(license_text)
        credit = credits.get(module)
        if not credit or credit["version"] != version:
            raise ValueError(f"Refresh reviewed attribution and nested licenses for {module} {version}")
        extra = [document(sub, read(directory / sub)) for sub in SUBLICENSES.get(module, ())]
        texts = {doc["label"]: hashlib.sha256(doc["text"].encode()).hexdigest() for doc in docs + extra}
        if credit.get("notices") != texts:
            raise ValueError(f"Unreviewed or missing notices for {module} {version}")
        if credit["lines"]:
            docs.append(document("上游源文件署名", "\n".join(credit["lines"])))
        docs.extend(extra)
        if module in {"github.com/klauspost/compress", "gvisor.dev/gvisor"}:
            label = "BSD / Apache-2.0 / MIT"
        name, group, purpose = module, "Go 依赖", "编译进本版本的 Go 模块。"
        url = "https://pkg.go.dev/" + module + "@" + version
        if module == "tailscale.com":
            name, group = "Tailscale · tsnet", "跨网连接"
            url = "https://github.com/tailscale/tailscale/tree/" + version
            purpose = "内置的 Tailscale 客户端组件。代码许可与托管服务的使用条款分别适用。"
        elif module == "github.com/tailscale/wireguard-go":
            group, purpose = "跨网连接", "WireGuard 协议的 Go 实现。"
        row = entry(name, version, label, purpose, url, docs, group)
        row["module"] = module
        items.append(row)
    if not {"tailscale.com", "github.com/tailscale/wireguard-go"} <= seen:
        raise ValueError("Missing Tailscale or WireGuard in build metadata")
    if info["Path"] == "gobind/gobind" and "golang.org/x/mobile" not in seen:
        raise ValueError("Missing the generated Android bridge dependency")
    return items


def android(binary, *, go=None, kotlin=None, zxing=None, ndk=None):
    data = common()
    data["platform"] = "android"
    for name, path in (("zxing", zxing), ("kotlin", kotlin)):
        jar, expected = JARS[name]
        if digest(Path(path) if path else TOOLS / jar) != expected:
            raise ValueError(f"Unreviewed {name} JAR, update notice and digest together")
    lib = LICENSES / "kotlin"
    kotlin_docs = [document(f, read(lib / f)) for f in
                   ("COPYRIGHT.txt", "LICENSE.txt", "NOTICE.txt", "threetenbp_license.txt", "boost_LICENSE.txt")]
    kotlin_docs.insert(1, document("标准库中的第三方代码",
        "Kotlin/JVM standard library · Apache-2.0\n"
        "Collections — Derived from GWT, (C) 2007-08 Google Inc. (Apache-2.0)\n"
        "UnsignedJVM — Derived from Guava's UnsignedLongs, (C) 2011 The Guava Authors (Apache-2.0)\n"
        "Time — ThreeTen backport, Stephen Colebourne & Michael Nascimento Santos (BSD-3-Clause)\n"
        "MathJVM — Derived from boost special math functions, Copyright Eric Ford & Hubert Holin 2001 (BSL-1.0)\n"
        "https://github.com/JetBrains/kotlin/blob/v2.2.21/license/README.md"))
    data["items"].extend([
        entry("Kotlin 标准库", "2.2.21", "Apache-2.0 / BSD-3-Clause / BSL-1.0",
              "安卓界面的 Kotlin/JVM 运行库。保留上游项目声明，编译器本身不随应用分发。",
              "https://github.com/JetBrains/kotlin/tree/v2.2.21/license", kotlin_docs, "安卓组件"),
        entry("ZXing Core", "3.5.4", "Apache-2.0", "本机二维码识别。保留上游完整许可和声明，其中也列有该项目其他子模块。",
              "https://github.com/zxing/zxing/tree/zxing-3.5.4",
              legal_files(LICENSES / "zxing"), "安卓组件"),
    ])
    sdk = Path(os.environ.get("ANDROID_HOME", TOOLS / "sdk"))
    ndk = Path(ndk or os.environ.get("ANDROID_NDK_HOME") or sdk / "ndk/28.2.13676358")
    if "Pkg.Revision = 28.2.13676358" not in read(ndk / "source.properties"):
        raise ValueError("Review notices for changed Android NDK")
    text = read(ndk / "NOTICE.toolchain")
    marker = text.index("The compiler_rt library")
    start = text.rindex("The LLVM Project is under the Apache License", 0, marker)
    end = text.index("The LLVM Project is under the Apache License", marker)
    data["items"].append(entry("Android NDK", "r28c", "NDK NOTICE / LLVM Exceptions",
        "原生桥接编译所用 NDK 的声明及 compiler-rt 许可。上游声明涵盖完整开发包，不表示所有工具都随应用分发。",
        "https://developer.android.com/ndk/", [document("NDK NOTICE", read(ndk / "NOTICE")),
        document("compiler-rt · NOTICE.toolchain", text[start:end])], "安卓组件"))
    data["items"].extend(go_notices(binary, go))
    order = ["跨网连接", "数学排版", "安卓组件", "运行环境", "Go 依赖"]
    data["items"].sort(key=lambda row: (order.index(row["group"]), row.get("module") != "tailscale.com", row["name"].casefold()))
    return data


def plain(items):
    chunks = []
    for row in items:
        heading = f"{row['name']} {row['version']}\n{row['license']}\n{row['source']}"
        if row.get("module") and row["module"] != row["name"]:
            heading += "\n" + row["module"] + " " + row["version"]
        chunks.append(heading + "\n" + row["purpose"] + "\n\n" + "\n\n".join(
            doc["label"] + "\n" + doc["text"] for doc in row["documents"]))
    return ("\n\n" + "-" * 72 + "\n\n").join(chunks).encode("utf-8") + b"\n"


def encode(data):
    raw = (json.dumps(data, ensure_ascii=False, separators=(",", ":")) + "\n").encode()
    if len(raw) > 2 << 20 or str(Path.home()).encode() in raw or b"__localToken" in raw:
        raise ValueError("Invalid notice bundle")
    return raw


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target", choices=["web", "desktop", "android"])
    parser.add_argument("output", type=Path)
    parser.add_argument("--binary", type=Path)
    parser.add_argument("--go")
    parser.add_argument("--kotlin")
    parser.add_argument("--zxing")
    parser.add_argument("--ndk")
    opt = parser.parse_args()
    if opt.target == "web":
        payload = encode(common())
    elif opt.target == "desktop":
        payload = plain(common()["items"] + go_notices(opt.binary, opt.go))
    else:
        payload = encode(android(opt.binary, go=opt.go, kotlin=opt.kotlin, zxing=opt.zxing, ndk=opt.ndk))
    opt.output.write_bytes(payload)
