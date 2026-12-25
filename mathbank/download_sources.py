"""Download choices available before the desktop app or third-party libraries load."""

from __future__ import annotations

import os
from pathlib import Path
import re
import select
import subprocess
import sys
from urllib.parse import urlsplit


PYPI_SOURCES = {
    "pypi": ("PyPI 官方", "https://pypi.org/simple/"),
    "aliyun": ("阿里云", "https://mirrors.aliyun.com/pypi/simple/"),
    "huawei": ("华为云", "https://repo.huaweicloud.com/repository/pypi/simple/"),
    "sjtu": ("上海交通大学", "https://mirror.sjtu.edu.cn/pypi/web/simple/"),
    "nju": ("南京大学", "https://mirror.nju.edu.cn/pypi/web/simple/"),
    "tuna": ("清华大学", "https://pypi.tuna.tsinghua.edu.cn/simple/"),
}


def https_mirror(value: str) -> str:
    """Only accept credential-free mirror roots supplied by the local operator."""
    if len(value) <= 1024 and re.fullmatch(
        r"https://[a-zA-Z0-9.-]+(?::[0-9]{1,5})?(?:/[a-zA-Z0-9._~%+/-]*)?", value
    ):
        parsed = urlsplit(value)
        try:
            port = parsed.port
        except ValueError:
            port = 0
        if parsed.hostname and port != 0:
            return value.rstrip("/")
    raise ValueError("镜像地址须以 https:// 开头，不能包含账号、密码、查询参数或片段。")


def prompt_for_pypi() -> str:
    choices = ("auto", *PYPI_SOURCES, "custom", "offline")
    print("选择 Python 依赖下载源（本次启动有效）")
    sources = [f"{number} {item[0]}" for number, item in enumerate(PYPI_SOURCES.values(), 2)]
    print("  1 自动切换  " + "  ".join(sources[:3]))
    print("  " + "  ".join(sources[3:]))
    print("  8 自定义 HTTPS 源   9 离线安装包   0 退出")
    while True:
        try:
            choice = input("输入编号并回车 [1]：").strip() or "1"
            if choice == "0":
                raise KeyboardInterrupt
            if not choice.isascii() or not choice.isdecimal() or len(choice) != 1:
                continue
            selected = choices[int(choice) - 1]
            if selected == "custom":
                try:
                    return https_mirror(input("输入完整的 PyPI 索引地址（如 https://example.org/simple/）：").strip())
                except ValueError as exc:
                    print(exc)
                    continue
            return selected
        except EOFError:
            raise KeyboardInterrupt from None


def initial_pypi_choice() -> tuple[str, bool]:
    chosen = os.environ.get("MATHBANK_PYPI_SOURCE", "").strip()
    interactive = not chosen and sys.stdin is not None and sys.stdin.isatty() and os.environ.get("MATHBANK_NO_PAUSE") != "1"
    if interactive:
        print("默认优先使用离线包或已有 pip 设置。未配置源时依次尝试 PyPI、阿里云和南京大学。")
        print("按回车手动选源，5 秒后自动开始…", end="", flush=True)
        try:
            readable, _, _ = select.select([sys.stdin], [], [], 5)
        except (OSError, ValueError):
            readable, interactive = [], False
        print()
        if readable and sys.stdin.readline():
            return prompt_for_pypi(), True
    return chosen or "auto", interactive


def _has_pip_source(python: Path) -> bool:
    # Respect private indexes, --no-index and existing offline setups. Do not log
    # pip config output, which may contain private URLs or credentials.
    try:
        result = subprocess.run(
            [str(python), "-m", "pip", "config", "list"],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=10, check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return True
    return result.returncode != 0 or bool(re.search(
        rb"(?m)^[^=\n]+\.(?:index-url|extra-index-url|no-index|find-links)=", result.stdout
    ))


def pypi_attempts(choice: str, root: Path, python: Path) -> list[tuple[str, list[str]]]:
    offline = root / "离线安装包"
    if choice == "auto":
        attempts = []
        if any(offline.glob("*.whl")):
            attempts.append(("离线安装包", ["--no-index", "--find-links", str(offline)]))
        if _has_pip_source(python):
            return attempts + [("已有 pip 设置", [])]
        for key in ("pypi", "aliyun", "nju"):
            label, url = PYPI_SOURCES[key]
            attempts.append((label, ["--index-url", url]))
        return attempts
    if choice == "offline":
        return [("离线安装包", ["--no-index", "--find-links", str(offline)])]
    if choice in PYPI_SOURCES:
        label, url = PYPI_SOURCES[choice]
    else:
        label, url = "自定义镜像", https_mirror(choice) + "/"
    return [(label, ["--index-url", url])]


def pip_environment() -> dict[str, str]:
    # An explicit selection must not silently merge another index, trusted-host
    # exception or find-links location. Keep proxy, certificate and cache settings.
    keep = {"PIP_PROXY", "PIP_CERT", "PIP_CLIENT_CERT", "PIP_CACHE_DIR", "PIP_NO_CACHE_DIR"}
    environment = {name: value for name, value in os.environ.items()
                   if not name.startswith("PIP_") or name in keep}
    environment["PIP_CONFIG_FILE"] = os.devnull
    return environment
