"""Prepare the pinned, per-user Go and Kotlin tooling on Apple silicon. No system installs."""
from __future__ import annotations

import argparse
import hashlib
import os
import platform
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CACHE = Path(os.environ.get("MC", "~/.cache/mathbank-link")).expanduser().resolve()
MAVEN = "https://repo.maven.apache.org/maven2/"
GO = "go1.27.5.darwin-arm64.tar.gz"
JARS = [
    ("org.jetbrains", "annotations", "13.0", "ace2a10dc8e2d5fd34925ecac03e4988b2c0f851650c94b8cef49ba1bd111478"),
    ("org.jetbrains.kotlin", "kotlin-compiler-embeddable", "2.2.21", "9588fa696ac5507af764fd5660df6894185e12704ec1bc3f5cb772af4987f295"),
    ("org.jetbrains.kotlin", "kotlin-daemon-embeddable", "2.2.21", "91c0673c22e44b054ae0314d323860ebe1f3aff3f0ebc74fff82c4733dde09be"),
    ("org.jetbrains.kotlin", "kotlin-reflect", "1.6.10", "3277ac102ae17aad10a55abec75ff5696c8d109790396434b496e75087854203"),
    ("org.jetbrains.kotlin", "kotlin-script-runtime", "2.2.21", "2b1519b427b514d1536c1b425674b03fe914af637924028e9959c6625442df51"),
    ("org.jetbrains.kotlin", "kotlin-stdlib", "2.2.21", "6558a3d233da56a20934b32159f9db5f86ed5816ef098f78a2c223dc6abb79dd"),
    ("org.jetbrains.kotlinx", "kotlinx-coroutines-core-jvm", "1.8.0", "9860906a1937490bf5f3b06d2f0e10ef451e65b95b269f22daf68a3d1f5065c5"),
    ("com.google.zxing", "core", "3.5.4", "71de5d89341b5fcf5dd89da7f44e84d825d0e084cdf3ec77c9abe26b0f0ceb13"),
]


def fetch(url: str, path: Path, expected: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=path.parent) as d:
        candidate = path
        if not path.is_file():
            candidate = Path(d) / "download"
            subprocess.run(["curl", "-fsSL", "--proto", "=https", "--retry", "3", "--max-time", "300",
                            url, "-o", str(candidate)], check=True)
        digest = hashlib.sha256()
        with candidate.open("rb") as f:
            while part := f.read(1024 * 1024):
                digest.update(part)
        if digest.hexdigest() != expected:
            raise RuntimeError(f"Check failed for {path.name}")
        if candidate != path:
            candidate.replace(path)
    return path


def main() -> None:
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--mac-only", action="store_true")
    args = cli.parse_args()
    if platform.system() != "Darwin" or platform.machine() != "arm64":
        raise SystemExit("This script targets Apple silicon.")
    os.umask(0o077)
    CACHE.mkdir(parents=True, exist_ok=True)
    go = CACHE / "go/bin/go"
    if not go.is_file():
        archive = fetch("https://dl.google.com/go/" + GO, CACHE / "download" / GO,
                        "fc3e42ad253316ca380b8c79650e5949a2070035240bcba14020400eef19d2b0")
        subprocess.run(["tar", "-xzf", str(archive), "-C", str(CACHE)], check=True)
    env = dict(os.environ, PATH=f"{go.parent}:{os.environ['PATH']}", GOPATH=str(CACHE/"gopath"),
               GOCACHE=str(CACHE/"go-cache"), GOBIN=str(CACHE/"bin"), GOTOOLCHAIN="local")
    for cmd in [["version"], ["mod", "download"], ["mod", "verify"]]:
        subprocess.run([go, *cmd], cwd=ROOT, env=env, check=True)
    if args.mac_only:
        return
    for group, artifact, version, digest in JARS:
        jar = f"{artifact}-{version}.jar"
        dest = "download/zxing.jar" if group == "com.google.zxing" else "kotlin/" + jar
        fetch(MAVEN + f"{group.replace('.', '/')}/{artifact}/{version}/{jar}", CACHE / dest, digest)
    fetch("https://dl.google.com/dl/android/maven2/com/android/tools/r8/8.13.17/r8-8.13.17.jar",
          CACHE / "download/r8.jar", "d31fd0dc751d48740009cdd9a485126acb1d0d14c59b9f05579479940f4adf74")
    subprocess.run([go, "install", "golang.org/x/mobile/cmd/gobind", "golang.org/x/mobile/cmd/gomobile"],
                   cwd=ROOT, env=env, check=True)
    print("Verified compiler dependencies. Android SDK 35, build tools 35.0.0, NDK 28c and JDK 17 required.")


if __name__ == "__main__":
    main()
