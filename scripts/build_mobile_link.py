"""Compile only the private MathBank communications worker, with no user state or GUI."""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from mathbank import mobile_components as components
from mathbank.paths import MOBILE_LINK_SOURCE, MOBILE_LINK_BUILD, STATIC_DIR, mobile_link_toolchain

PLATFORMS = {"macos-arm64": ("darwin", "arm64"), "macos-x86_64": ("darwin", "amd64"),
             "windows-x64": ("windows", "amd64")}
TAGS = "ts_omit_logtail,ts_omit_portmapper,ts_omit_webclient,mb_component"
_TEST_ADAPTER = b"mb-qa-loopback"


def _sources(destination):
    """Stage explicit web assets so old test and embedded math files can never enter the worker."""
    files = ["go.mod", "go.sum", "web/web.go"]
    files += ["web/phone/" + n for n in (
        "index.html", "app.js", "about.js", "about.css", "bank.js", "fold.js", "fold.css", "crop.js", "ui.css", "bank.css", "crop.css", "logo.png")]
    files += ["web/desk/" + n for n in ("index.html", "app.js", "ui.css")]
    for directory in ("cmd/desk", "internal/access", "internal/lan", "internal/probe", "internal/tail"):
        files.extend(p.relative_to(MOBILE_LINK_SOURCE).as_posix()
                     for p in (MOBILE_LINK_SOURCE / directory).glob("*.go")
                     if not p.name.endswith("_test.go") and not p.name.startswith((".", "_")))
    for name in files:
        src = MOBILE_LINK_SOURCE / name
        components.safe_file(src)
        (destination / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, destination / name)
    katex = STATIC_DIR / "lib" / "katex"
    math = destination / "web" / "phone" / "math"
    (math / "fonts").mkdir(parents=True)
    for name in ("katex.min.js", "katex.min.css"):
        shutil.copyfile(katex / name, math / name)
    for path in (katex / "fonts").glob("KaTeX_*.woff2"):
        components.safe_file(path)
        shutil.copyfile(path, math / "fonts" / path.name)
    (math / "stix").mkdir()
    for name in ("math.css", "regular.woff2", "italic.woff2", "bold.woff2", "bold-italic.woff2"):
        path = STATIC_DIR / "lib/fonts/stix" / name
        components.safe_file(path)
        shutil.copyfile(path, math / "stix" / name)
    src = (STATIC_DIR / "js" / "editor.js").read_text(encoding="utf-8")
    symbols = src[src.index("function createMathMLSymbol("):src.index("function transformExamZhParenForPreview(")]
    if not (math / "fonts" / "KaTeX_Main-Regular.woff2").is_file() or "registerSchoolMathSymbols(katex)" not in symbols:
        raise RuntimeError("Incomplete mobile math assets")
    with (math / "katex.min.js").open("a", encoding="utf-8", newline="\n") as stream:
        stream.write("\n;(function(){\n" + symbols + "\n})();\n")


def _generate_notices(target, output, *extra, env=None):
    helper = MOBILE_LINK_SOURCE / "scripts/license_bundle.py"
    components.safe_file(helper)
    subprocess.run([sys.executable, "-I", "-B", str(helper), target, str(output), *extra],
                   env=env, check=True)


def build(targets, output=MOBILE_LINK_BUILD):
    _build(targets, output, loopback=False)


@contextlib.contextmanager
def loopback_fixture(target):
    """Keep test-only workers out of both the runtime and release directories."""
    with tempfile.TemporaryDirectory(prefix="mb-link-check-") as folder:
        base = Path(folder)
        _build([target], base, loopback=True)
        yield base / target


def _install(source, destination):
    # Preserve the existing file (including macOS metadata) on identical
    # rebuilds. A different executable must still receive its own signature.
    try:
        current = components.safe_file(destination)
    except FileNotFoundError:
        pass
    else:
        incoming = source.stat()
        if (current.st_size == incoming.st_size and current.st_mode == incoming.st_mode
                and destination.read_bytes() == source.read_bytes()):
            return
    os.replace(source, destination)


def _build(targets, output, *, loopback):
    tags = TAGS + (",mb_loopback" if loopback else "")
    go = shutil.which("go")
    tools = {}
    if not go and sys.platform == "darwin":
        cache = mobile_link_toolchain()
        candidate = cache / "go/bin/go"
        if candidate.is_file():
            go = str(candidate)
            tools = {"GOPATH": str(cache / "gopath"), "GOCACHE": str(cache / "go-cache")}
    if not go:
        raise RuntimeError("请在构建机安装 Go 1.27.5，并把 go 加入 PATH。使用便携包无需安装 Go。")
    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="mb-link-") as folder:
        src = Path(folder)
        _sources(src)
        _generate_notices("web", src / "web/phone/licenses.json")
        for target in targets:
            os_name, arch = PLATFORMS[target]
            env = dict(os.environ, GOOS=os_name, GOARCH=arch, CGO_ENABLED="0",
                       GOFLAGS="", GOENV="off", GOWORK="off", GOTOOLCHAIN="local", **tools)
            with tempfile.TemporaryDirectory(dir=output) as work:
                dest = Path(work) / target
                dest.mkdir()
                binary = dest / components.binary_name(target)
                print("Building MathBank Link", target, flush=True)
                subprocess.run([go, "build", "-mod=readonly", "-tags", tags, "-trimpath", "-buildvcs=false",
                                "-ldflags=-s -w -buildid=", "-o", str(binary), "./cmd/desk"],
                               cwd=src, check=True, env=env)
                if os_name == "darwin":
                    if sys.platform != "darwin":
                        raise RuntimeError("请在 Mac 上为 macOS 通信组件签名和验签。")
                    subprocess.run(["/usr/bin/codesign", "--force", "--sign", "-", str(binary)], check=True)
                    subprocess.run(["/usr/bin/codesign", "--verify", "--strict", str(binary)], check=True)
                data = binary.read_bytes()
                if (_TEST_ADAPTER in data) != loopback:
                    raise RuntimeError("Incorrect network adapter for this Link build")
                if any(v in data for v in (b"mobile-test.ts.net", b"MB_SMOKE_HOME", b"X-Local-Token",
                                           b"__localToken", b"/api/shutdown", str(Path.home()).encode())):
                    raise RuntimeError("Unexpected private or lab data in worker")
                _generate_notices("desktop", dest / components.NOTICES, "--binary", str(binary),
                                  "--go", str(go), env=env)
                notices = (dest / components.NOTICES).read_bytes()
                manifest = {"target": target, "protocol": components.PROTOCOL,
                            "sha256": hashlib.sha256(data).hexdigest(), "notices": hashlib.sha256(notices).hexdigest()}
                (dest / components.MANIFEST).write_text(json.dumps(manifest, sort_keys=True), encoding="ascii")
                components.verify_component(Path(work), target)
                root = output / target
                root.mkdir(exist_ok=True)
                components.safe_file(root, directory=True)
                for name in (binary.name, components.NOTICES, components.MANIFEST):
                    _install(dest / name, root / name)
                components.verify_component(output, target)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("targets", nargs="*", help="macos-arm64, macos-x86_64, windows-x64 or all")
    chosen = cli.parse_args().targets or [components.native_target()]
    if chosen == ["all"]:
        chosen = list(PLATFORMS)
    if not set(chosen) <= set(PLATFORMS):
        cli.error("Unsupported build target")
    build(chosen)
