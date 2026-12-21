"""Reviewed desktop components. This module also runs in the stdlib-only release builder."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import platform
import stat
import sys

from mathbank.paths import MOBILE_LINK_BUNDLE, MOBILE_LINK_BUILD, MOBILE_LINK_SOURCE

TARGETS = {"macos": ("macos-arm64", "macos-x86_64"), "windows-x64": ("windows-x64",)}
BUNDLE_PREFIX = "mathbank/resources/mobile-link"
PROTOCOL = "mathbank-link-1"
MANIFEST = "component.json"
NOTICES = "THIRD-PARTY-NOTICES.txt"


def native_target():
    if sys.platform == "darwin":
        return {"arm64": "macos-arm64", "x86_64": "macos-x86_64"}.get(platform.machine().lower())
    if sys.platform == "win32" and sys.maxsize > 2**32:
        return "windows-x64"
    return None


def binary_name(target):
    return "MathBankPrivateNode.exe" if target == "windows-x64" else "MathBankPrivateNode"


def bundle_files(platform_name):
    return {f"{BUNDLE_PREFIX}/{target}/{name}" for target in TARGETS[platform_name]
            for name in (binary_name(target), MANIFEST, NOTICES)}


def safe_file(path: Path, *, directory=False):
    info = path.lstat()
    if (not (stat.S_ISDIR if directory else stat.S_ISREG)(info.st_mode)
            or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
        raise ValueError("Invalid mobile component path")
    return info


def check_binary(blob: bytes, target: str):
    if target == "windows-x64":
        offset = int.from_bytes(blob[60:64], "little")
        if not blob.startswith(b"MZ") or blob[offset:offset + 6] != b"PE\x00\x00\x64\x86":
            raise ValueError("Expected Windows x64 executable")
    else:
        cpu = {"macos-x86_64": 0x01000007, "macos-arm64": 0x0100000C}[target]
        if blob[:8] != b"\xcf\xfa\xed\xfe" + cpu.to_bytes(4, "little"):
            raise ValueError("Unexpected Mac executable architecture")


def verify_component(base: Path, target: str):
    """No caller-selected path, executable name or network fallback."""
    root = base / target
    safe_file(base, directory=True)
    safe_file(root, directory=True)
    path = root / binary_name(target)
    if safe_file(root / MANIFEST).st_size > 1024 or not 0 < safe_file(root / NOTICES).st_size <= 4 << 20:
        raise ValueError("Invalid component manifest")
    if not 1 << 20 <= safe_file(path).st_size <= 96 << 20:
        raise ValueError("Invalid mobile component size")
    meta = json.loads((root / MANIFEST).read_bytes())
    blob = path.read_bytes()
    check_binary(blob, target)
    if meta != {"target": target, "protocol": PROTOCOL, "sha256": hashlib.sha256(blob).hexdigest(),
                "notices": hashlib.sha256((root / NOTICES).read_bytes()).hexdigest()}:
        raise ValueError("Mobile component integrity check failed")
    if target.startswith("macos-") and os.name == "posix" and not os.access(path, os.X_OK):
        raise PermissionError("Non-executable mobile component")
    return path


def runtime_root():
    if MOBILE_LINK_BUNDLE.exists() or MOBILE_LINK_BUNDLE.is_symlink():
        return MOBILE_LINK_BUNDLE
    if (MOBILE_LINK_SOURCE / "go.mod").is_file():
        return MOBILE_LINK_BUILD
    return MOBILE_LINK_BUNDLE
