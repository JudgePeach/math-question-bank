"""Run native/Python contract checks in disposable directories on each target OS."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import subprocess
import tempfile
import warnings
from dataclasses import asdict
from pathlib import Path
from unittest.mock import patch

from mathbank import backup, paths, processing_timeouts, server_config
from mathbank.ai_timeouts import resolve_ai_timeouts
from mathbank.library_transfer import FORMAT_VERSION
from mathbank.processing_limits import LIMIT_SPECS, resolve_processing_limits
from mathbank.question_duplicates import FINGERPRINT_VERSION
from mathbank.ui_settings import community_qa_enabled
from native.validation.baseline import LAB, write_json
from native.validation.measure import require


def run_native(binary, root, command, env, code=0):
    result = subprocess.run(
        [binary, command, root],
        cwd=root.parent,
        env=env,
        input=b"",
        capture_output=True,
        timeout=10,
        check=False,
    )
    require(result.returncode == code, f"{command} exited {result.returncode} instead of {code}")
    for value in [b"PRIVATE_SENTINEL", str(root).encode()]:
        require(value not in result.stdout + result.stderr, "diagnostic disclosure")
    return result


def check_policy(binary, root, env, values):
    result = run_native(binary, root, "inspect", {**env, **values})
    got = json.loads(result.stdout)
    with warnings.catch_warnings(record=True) as messages:
        warnings.simplefilter("always")
        expected = {**asdict(resolve_processing_limits(values)), **asdict(resolve_ai_timeouts(values))}
    with patch.dict(os.environ, values, clear=True):
        expected["qa_enabled"] = community_qa_enabled()
    expected["invalid_keys"] = [str(m.message).split()[0] for m in messages]
    require(got["policy"] == expected, f"policy mismatch for {list(values)}")
    require(
        got["ai_seconds"] == [expected["request_seconds"], expected["document_seconds"]], "AI budget"
    )
    require(
        got["slots"]
        == [
            expected["document_workers"] + expected["document_queue"],
            expected["pdf_ocr_workers"],
            min(4, expected["pdf_ocr_workers"]),
        ],
        "slots",
    )
    return got


def config_cases(binary, root, env):
    got = check_policy(binary, root, env, {})
    require(got["desktop"] is None, "unexpected desktop listener")
    require(got["project_instance_id"] == paths.project_instance_id(root), "instance id")
    for key, relative in got["paths"].items():
        require(relative == getattr(paths, key).relative_to(paths.PROJECT_ROOT).as_posix(), key)
    require(
        got["backup_versions"] == sorted(backup.SUPPORTED_BACKUP_FORMAT_VERSIONS), "backup versions"
    )
    require(got["share_version"] == FORMAT_VERSION, "share version")
    require(got["fingerprint_version"] == FINGERPRINT_VERSION, "fingerprint version")
    for key, seconds in got["processing_seconds"].items():
        require(seconds == getattr(processing_timeouts, key + "_TIMEOUT_SECONDS"), key)
    cases = [{}]
    for key, _, low, high, _ in LIMIT_SPECS.values():
        cases.extend({key: str(v)} for v in [low, high, low - 1, high + 1, "１２", "PRIVATE_SENTINEL"])
    for key in ["MATHBANK_AI_REQUEST_TIMEOUT_SECONDS", "MATHBANK_DOCUMENT_AI_TIMEOUT_SECONDS"]:
        cases.extend(
            {key: value}
            for value in ["60", "7200", " 1200 ", "59", "7201", "1e3", "0" * 100, "PRIVATE_SENTINEL"]
        )
    cases.extend({"MATHBANK_QA_ENABLED": value} for value in [" off ", "False", "NO", "0", "yes"])
    for values in cases[1:]:
        check_policy(binary, root, env, values)
    file = root / ".env"
    file.write_text(
        'export MATHBANK_HOST="192.168.2.3" # local\nMATHBANK_PORT=8012\n'
        "MATHBANK_DOCUMENT_QUEUE='0' # empty queue\nOTHER=PRIVATE_SENTINEL\n",
        encoding="utf-8-sig",
    )
    for overrides in [
        {},
        {"MATHBANK_HOST": "::", "MATHBANK_PORT": "65535"},
        {"MATHBANK_HOST": "localhost", "MATHBANK_DOCUMENT_QUEUE": "32"},
    ]:
        with patch.dict(os.environ, overrides, clear=True):
            web = dict(
                host=server_config.configured_host(env_file=file),
                port=server_config.server_port(env_file=file),
            )
        response = json.loads(run_native(binary, root, "inspect", {**env, **overrides}).stdout)
        require(response["web"] == web and response["desktop"] is None, "web opt-in")
        require(
            response["policy"]["document_queue"] == int(overrides.get("MATHBANK_DOCUMENT_QUEUE", 0)),
            "file priority",
        )
    invalid = [
        "MATHBANK_HOST=PRIVATE_SENTINEL",
        'MATHBANK_HOST="0.0.0.0',
        "MATHBANK_HOST=",
        "MATHBANK_PORT=0",
        "MATHBANK_PORT=65536",
        "MATHBANK_PORT=88888",
        "MATHBANK_PORT=１２",
    ]
    for line in invalid:
        file.write_text(line, encoding="utf-8")
        run_native(binary, root, "inspect", env, code=2)
    return len(cases) + 3 + len(invalid)


def lock_cases(binary, root, env):
    path = root / ".system_generated/runtime.lock"
    run_native(binary, root, "test-lock", env, code=2)
    require(not path.exists(), "probe created an unmarked lock")
    (root / ".native-lock-fixture").touch()
    with backup.acquire_runtime_lock(path):
        result = run_native(binary, root, "test-lock", env, code=3)
        require(json.loads(result.stderr)["reason"] == "busy", "unexpected lock error")

    for interrupt in (False, True):
        proc = subprocess.Popen(
            [binary, "test-lock", root],
            cwd=root.parent,
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        try:
            require(json.loads(proc.stdout.readline())["event"] == "lock_acquired", "lock acquisition")
            try:
                with backup.acquire_runtime_lock(path):
                    raise AssertionError("Python acquired Rust's lock")
            except backup.RuntimeLockError:
                pass
            if interrupt:
                proc.terminate()
                proc.wait(timeout=10)
            else:
                out, _ = proc.communicate(input=b"\n", timeout=10)
                require(proc.returncode == 0 and json.loads(out)["event"] == "lock_released", "release")
        finally:
            if proc.poll() is None:
                proc.terminate()
                proc.wait(timeout=10)
        with backup.acquire_runtime_lock(path):
            pass
    require(path.read_bytes() == b"\0", "lock contents changed")
    require(not (root / "math_question_bank.db").exists(), "unexpected database")


def source_digest(native):
    digest = hashlib.sha256()
    files = [native / "Cargo.lock", native / "Cargo.toml", Path(__file__)]
    for pattern in ("*/Cargo.toml", "*/src/**/*.rs"):
        files.extend((native / "crates").glob(pattern))
    for path in sorted(files, key=lambda p: p.relative_to(native).as_posix()):
        digest.update(path.relative_to(native).as_posix().encode() + b"\0")
        digest.update(hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).digest())
    return digest.hexdigest()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--release", action="store_true")
    args = parser.parse_args()
    native = paths.PROJECT_ROOT / "native"
    rust = subprocess.check_output(["rustc", "-vV"], text=True).splitlines()
    host = next(line.removeprefix("host: ") for line in rust if line.startswith("host: "))
    if platform.system() == "Darwin":
        require(
            host
            == {"arm64": "aarch64-apple-darwin", "x86_64": "x86_64-apple-darwin"}.get(
                platform.machine()
            ),
            "Rust and Python must run on the same Mac architecture",
        )
        translated = subprocess.run(
            ["sysctl", "-in", "sysctl.proc_translated"], capture_output=True, check=False
        )
        require(translated.stdout.strip() != b"1", "Rosetta cannot certify Intel hardware")
    build = ["cargo", "build", "--locked", "-p", "mathbank-cli", "--target-dir", str(native / "target")]
    if args.release:
        build.append("--release")
    subprocess.run(build, cwd=native, check=True)
    profile = "release" if args.release else "debug"
    binary = native / "target" / profile / ("mathbank.exe" if os.name == "nt" else "mathbank")
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("MATHBANK_", "PDF_OCR_"))}
    LAB.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="题库 Mixed Case ", dir=LAB) as directory:
        root = Path(directory)
        count = config_cases(binary, root, env)
        lock_cases(binary, root, env)
    report = dict(
        system=platform.system(),
        architecture=platform.machine(),
        profile=profile,
        rust=rust[0],
        host=host,
        source_sha256=source_digest(native),
        configuration_cases=count,
        locks=["python_first", "rust_first", "interrupted"],
    )
    write_json(LAB / f"p1-{platform.system()}-{platform.machine()}-{profile}.json", report)
    print(json.dumps(report))


if __name__ == "__main__":
    main()
