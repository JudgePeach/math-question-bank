"""Create and run a desktop lab from an archived, tracked source revision."""
import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from .baseline import LAB, PROJECT_ROOT, REVISION, checkout


def prepare(native_writer=False):
    LAB.mkdir(parents=True, exist_ok=True)
    root = Path(tempfile.mkdtemp(dir=LAB, prefix="p5-" if native_writer else "p4-"))
    checkout(root)
    (root / ".mathbank-lab").write_text(REVISION, encoding="ascii")
    return root


def windows_lifecycle(root, binary):
    """Send WM_CLOSE only to this test's own Tauri process."""
    import ctypes
    import json
    from ctypes import wintypes

    user = ctypes.WinDLL("user32", use_last_error=True)
    callback = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user.GetWindowThreadProcessId.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.DWORD))
    user.IsWindowVisible.argtypes = (wintypes.HWND,)
    user.GetWindowTextW.argtypes = (wintypes.HWND, wintypes.LPWSTR, ctypes.c_int)
    user.PostMessageW.argtypes = (wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
    args = [binary, "--library", root]
    process = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    windows = []

    @callback
    def find(handle, _):
        pid = wintypes.DWORD()
        user.GetWindowThreadProcessId(handle, ctypes.byref(pid))
        if pid.value == process.pid and user.IsWindowVisible(handle):
            title = ctypes.create_unicode_buffer(256)
            user.GetWindowTextW(handle, title, len(title))
            if "MathBank" in title.value:
                windows.append(handle)
        return True

    deadline = time.monotonic() + 60
    while not windows and process.poll() is None and time.monotonic() < deadline:
        user.EnumWindows(find, 0)
        time.sleep(0.1)
    if not windows:
        raise RuntimeError("desktop window did not become visible")
    try:
        other = subprocess.run(args, capture_output=True, timeout=15)
        if other.returncode != 1 :
            raise RuntimeError("second instance was not rejected")
    finally:
        deadline = time.monotonic() + 30
        while process.poll() is None and time.monotonic() < deadline:
            windows.clear()
            user.EnumWindows(find, 0)
            if windows:
                user.PostMessageW(windows[0], 0x0010, 0, 0)
            try:
                process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                continue
    if process.poll() != 0:
        raise RuntimeError("normal close failed")
    width, height, maximized = json.loads((root / ".system_generated/window.json").read_text())
    if width < 840 or height < 580 or not isinstance(maximized, bool):
        raise RuntimeError("window state was not persisted")
    print("single instance, normal window close and window state passed")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--reuse")
    source.add_argument("--restore", type=Path, help="Restore a backup into a new, isolated Rust-owned library")
    parser.add_argument("--native-writer", action="store_true", help="Use a fresh Rust-owned P5 lab")
    parser.add_argument("--prepare-only", action="store_true")
    parser.add_argument("--release", action="store_true")
    parser.add_argument("--validate", action="store_true")
    parser.add_argument("--lifecycle", action="store_true")
    parser.add_argument("--mupdf-sdk", type=Path, help="Optional matching Windows native SDK; for an already built --features mupdf executable")
    args = parser.parse_args()
    if args.mupdf_sdk is not None:
        sdk=args.mupdf_sdk.resolve()
        if sys.platform!="win32" or not (sdk/"include/mupdf/fitz.h").is_file() or not (sdk.parent/"mupdfcpp64.dll").is_file():
            parser.error("expected installed Windows MuPDF SDK with sibling mupdfcpp64.dll")
        os.environ["PATH"]=str(sdk.parent)+os.pathsep+os.environ.get("PATH","")

    if args.reuse and not re.fullmatch(r"p[45]-[a-z0-9_-]{8}", args.reuse):
        parser.error("expected a lab name")
    if args.reuse and not args.prepare_only and not args.reuse.startswith("p5-"):
        parser.error("P10 cannot launch a Python P4 library; use the historical binary for that experiment")
    if args.reuse and args.native_writer and not args.reuse.startswith("p5-"):
        parser.error("cannot change the writer on a P4 lab")
    if (args.validate or args.lifecycle) and (args.reuse or args.restore or args.prepare_only):
        parser.error("validation always uses a fresh lab")
    if args.lifecycle and (args.validate or sys.platform != "win32" or args.release):
        parser.error("lifecycle uses the regular Windows debug binary")
    target = PROJECT_ROOT / "native" / "target" / ("release" if args.release else "debug")
    if args.restore:
        cli = target / ("mathbank.exe" if sys.platform == "win32" else "mathbank")
        report = json.loads(subprocess.check_output(
            [cli, "restore-copy", PROJECT_ROOT, args.restore.absolute()], encoding="utf8"))
        if report["schema_version"] != 16:
            parser.error(f"restored {report['lab']}, older database requires a separate migrate-copy step")
        if not re.fullmatch(r"p5-[0-9a-f]{8}", report["lab"]):
            parser.error("invalid restore destination")
        root = LAB / report["lab"]
        if root.resolve().parent != LAB.resolve() or (root / "main.py").exists():
            parser.error("unexpected restore destination")
        checkout(root)
        if report["missing_upload_count"]:
            print(f"Warning: {report['missing_upload_count']} referenced image(s) missing in backup", file=sys.stderr)
    else:
        root = LAB / args.reuse if args.reuse else prepare(args.native_writer or not args.prepare_only)
    print(root.name, flush=True)
    if not args.prepare_only:
        binary = target / ("mathbank-desktop.exe" if sys.platform == "win32" else "mathbank-desktop")
        if args.lifecycle:
            return windows_lifecycle(root, binary)
        if args.validate:
            from PIL import Image
            uploads = root / "static" / "uploads"
            uploads.mkdir(parents=True, exist_ok=True)
            Image.new("RGB", (37, 19), "white").save(uploads / "0123456789abcdef0123456789abcdef.png")
            binary = target / "examples" / ("desktop_probe.exe" if sys.platform == "win32" else "desktop_probe")
            (root / ".desktop-validation").touch()
            for phase in ("first", "reopen"):
                probe = subprocess.run([binary, "--library", root], text=True, capture_output=True, timeout=180)
                print(probe.stdout, flush=True)
                if probe.returncode or f"pass-{phase}" not in probe.stdout.splitlines():
                    raise SystemExit(f"desktop {phase} failed ({probe.returncode})")
            return
        raise SystemExit(subprocess.call([binary, "--library", root]))


if __name__ == "__main__":
    main()
