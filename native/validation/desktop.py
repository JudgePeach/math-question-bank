"""Create and run a desktop lab from an archived, tracked source revision."""
import argparse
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
    args = [binary, root, sys.executable]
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
        if other.returncode != 1 or b"already open" not in other.stderr:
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
    parser.add_argument("--reuse")
    parser.add_argument("--native-writer", action="store_true", help="Use a fresh Rust-owned P5 lab")
    parser.add_argument("--prepare-only", action="store_true")
    parser.add_argument("--release", action="store_true")
    parser.add_argument("--validate", action="store_true")
    parser.add_argument("--lifecycle", action="store_true")
    args = parser.parse_args()
    if args.reuse and not re.fullmatch(r"p[45]-[a-z0-9_-]{8}", args.reuse):
        parser.error("expected a lab name")
    if args.reuse and args.native_writer and not args.reuse.startswith("p5-"):
        parser.error("cannot change the writer on a P4 lab")
    if (args.validate or args.lifecycle) and (args.reuse or args.prepare_only):
        parser.error("validation always uses a fresh lab")
    if args.lifecycle and (args.validate or sys.platform != "win32" or args.release):
        parser.error("lifecycle uses the regular Windows debug binary")
    root = LAB / args.reuse if args.reuse else prepare(args.native_writer)
    print(root.name, flush=True)
    if not args.prepare_only:
        target = PROJECT_ROOT / "native" / "target" / ("release" if args.release else "debug")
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
                probe = subprocess.run([binary, root, sys.executable], text=True, capture_output=True, timeout=180)
                print(probe.stdout, flush=True)
                if probe.returncode or f"pass-{phase}" not in probe.stdout.splitlines():
                    raise SystemExit(f"desktop {phase} failed ({probe.returncode})")
            return
        raise SystemExit(subprocess.call([binary, root, sys.executable]))


if __name__ == "__main__":
    main()
