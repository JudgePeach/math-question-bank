"""Local client setup. No client configuration, command or path comes from the browser."""

from __future__ import annotations

import json
import os
from pathlib import Path
import stat
import sys
import tempfile
import threading

try:
    import tomllib
except ModuleNotFoundError:  # portable Python 3.10
    import tomli as tomllib

from mathbank.paths import MCP_SCRIPT, assistant_config_paths, windows_claude_package_configs


MAX_CONFIG_BYTES = 4 * 1024 * 1024
_EDIT_LOCK = threading.Lock()
_MANUAL = {"doubao", "other"}
_TOML_START = "# MathBank MCP begin"
_TOML_END = "# MathBank MCP end"


class SetupError(Exception):
    """A diagnostic safe to display without any client file contents."""


def server_command():
    # Do not resolve the venv executable symlink to the system interpreter.
    return {"command": str(Path(sys.executable).absolute()), "args": ["-IBu", str(MCP_SCRIPT)]}


def _entry(client):
    command = server_command()
    if client in ("workbuddy", "claude_code"):
        command["type"] = "stdio"
    return command


def _json(value):
    return json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False)


def _toml_block():
    command = server_command()
    args = json.dumps(command["args"], ensure_ascii=False)
    return (f"{_TOML_START}\n[mcp_servers.mathbank]\n"
            f"command = {_json(command['command'])}\nargs = {args}\n{_TOML_END}\n")


def manual_config(client):
    if client == "codex":
        return _toml_block()
    return _json({"mcpServers": {"mathbank": _entry(client)}})


def _safe_target(path, home):
    # Reject redirected config directories as well as final symlinks, junctions
    # and non-regular files. A different profile must be set up in the client.
    if not path.is_absolute() or not path.is_relative_to(home) or ".." in path.parts:
        raise SetupError("配置不在当前用户目录，请改用手动配置。")
    current = home
    for name in path.relative_to(home).parts:
        current /= name
        try:
            info = current.lstat()
        except FileNotFoundError:
            break
        if (stat.S_ISLNK(info.st_mode)
                or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
            raise SetupError("配置路径包含链接，请在助手内手动配置。")
        if current == path:
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise SetupError("配置文件类型异常，请改用手动配置。")
        elif not stat.S_ISDIR(info.st_mode):
            raise SetupError("配置目录不可用，请改用手动配置。")


def _windows_desktop_target(standard, home):
    """Use the installed profile, never create speculative MSIX folders or edit two profiles."""
    candidates = (standard, *windows_claude_package_configs(home))
    for path in candidates:
        _safe_target(path, home)
    found = [p for p in candidates if p.is_file()]
    if not found:
        found = [p for p in candidates if p.parent.is_dir()]
    if len(found) > 1:
        raise SetupError("检测到多个 Claude Desktop 配置位置，请在客户端确认当前目录并手动合并。")
    return found[0] if found else standard


def _read(path, home):
    _safe_target(path, home)
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        handle = os.fdopen(os.open(path, flags), "rb")
    except FileNotFoundError:
        return None
    with handle:
        info = os.fstat(handle.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise SetupError("该配置文件无法安全读取。")
        data = handle.read(MAX_CONFIG_BYTES + 1)
        if len(data) > MAX_CONFIG_BYTES:
            raise SetupError("配置文件过大，请改用手动配置。")
        return data


def _commit(path, home, previous, updated):
    if len(updated) > MAX_CONFIG_BYTES:
        raise SetupError("配置文件过大，请改用手动配置。")
    _safe_target(path, home)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    _safe_target(path, home)
    if previous is not None and not (path.stat().st_mode & stat.S_IWUSR and os.access(path, os.W_OK)):
        raise SetupError("助手配置为只读，请在助手内手动配置。")
    fd, name = tempfile.mkstemp(prefix=".mathbank-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(updated)
            stream.flush()
            os.fsync(stream.fileno())
        if _read(path, home) != previous:
            raise SetupError("助手刚刚更新了配置，请关闭助手后重试。")
        if previous is not None:
            os.replace(name, path)
        elif os.name == "nt":
            # Windows rename fails if a competing writer created the file.
            # It also works on volumes without hard-link support.
            os.rename(name, path)
        else:
            os.link(name, path)
    finally:
        Path(name).unlink(missing_ok=True)
    if _read(path, home) != updated:
        raise SetupError("配置已发生变化，请重新检查。")


def _unique(pairs):
    result = dict(pairs)
    if len(pairs) != len(result):
        raise ValueError("Duplicate key")
    return result


def _invalid(_):
    raise ValueError("Invalid constant")


_DECODER = json.JSONDecoder(object_pairs_hook=_unique, parse_constant=_invalid)


def _space(text, pos):
    while pos < len(text) and text[pos].isspace():
        pos += 1
    return pos


def _member(text, start, name):
    """Locate a member in a pre-validated JSON object without rewriting any other values."""
    pos = _space(text, start + 1)
    last_comma = None
    while text[pos] != "}":
        key, colon = _DECODER.raw_decode(text, pos)
        value_start = _space(text, _space(text, colon) + 1)
        _, end = _DECODER.raw_decode(text, value_start)
        after = _space(text, end)
        if key == name:
            if text[after] == ",":
                return pos if last_comma is not None else start + 1, value_start, after + 1
            return last_comma if last_comma is not None else start + 1, value_start, after
        last_comma = after
        pos = _space(text, after + 1) if text[after] == "," else after
    raise ValueError("Missing key")


def _edit_json(text, current, entry, remove, eol):
    start = _space(text, 0)
    if "mcpServers" in current:
        _, start, _ = _member(text, start, "mcpServers")
        key, value, others = "mathbank", entry, current["mcpServers"]
    else:
        key, value, others = "mcpServers", {"mathbank": entry}, current
    if remove:
        first, _, last = _member(text, start, key)
        return text[:first] + text[last:]
    # Insert before the first member, preserving unrelated settings (including
    # escaped strings, large numbers and nested objects) byte for byte.
    indent = "    " if key == "mathbank" else "  "
    inserted = eol + indent + _json(key) + ": " + _json(value).replace("\n", eol + indent)
    return text[:start + 1] + inserted + ("," if others else eol + indent[:-2]) + text[start + 1:]


def _parse(text, codex):
    value = tomllib.loads(text) if codex else _DECODER.decode(text)
    if not isinstance(value, dict):
        raise ValueError("Invalid root")
    servers = value.get("mcp_servers" if codex else "mcpServers", {})
    if not isinstance(servers, dict):
        raise ValueError("Invalid servers")
    return value, servers


def _inspect(client, raw, action):
    codex = client == "codex"
    text = (raw or b"").decode("utf-8-sig")
    if not codex and not text.strip():
        text = "{}"
    current, servers = _parse(text, codex)
    entry = _entry(client)
    eol = "\r\n" if "\r\n" in text else "\n"
    block = _toml_block().replace("\n", eol)
    exists = "mathbank" in servers
    if any(k.casefold() == "mathbank" and k != "mathbank" for k in servers):
        return "conflict", None
    if exists and (servers["mathbank"] != entry or (codex and text.count(block) != 1)):
        return "conflict", None
    if action == "status" or exists == (action == "configure"):
        return ("configured" if exists else "available"), None
    remove = action == "remove"
    if codex:
        if not remove and (_TOML_START in text or _TOML_END in text):
            raise SetupError("配置中已有其他 MathBank 标记，请手动检查。")
        if remove:
            updated = text.replace(block, "", 1)
        else:
            updated = text + (eol if text and not text.endswith("\n") else "") + block
    else:
        updated = _edit_json(text, current, entry, remove, eol)

    # Parse the proposed file before publishing. In particular, reject TOML
    # inline tables and trailing subtables that would change meaning on edit.
    expected = dict(current)
    expected_servers = dict(servers)
    if remove:
        expected_servers.pop("mathbank")
    else:
        expected_servers["mathbank"] = entry
    server_key = "mcp_servers" if codex else "mcpServers"
    expected[server_key] = expected_servers
    verified, _ = _parse(updated, codex)
    if codex and not expected_servers and server_key not in verified:
        expected.pop(server_key)
    if verified != expected:
        raise SetupError("无法只改动 MathBank 这一项，请使用手动配置。")
    prefix = b"\xef\xbb\xbf" if raw and raw.startswith(b"\xef\xbb\xbf") else b""
    return ("available" if remove else "configured"), prefix + updated.encode("utf-8")


def client_config(client, action="status", *, home=None, platform=None):
    if action not in ("status", "configure", "remove"):
        raise SetupError("未知操作。")
    if client in _MANUAL:
        if action != "status":
            raise SetupError("请在助手的连接器设置中管理此连接。")
        return {"state": "manual"}
    # A custom client home is not a trusted file destination. Do not update
    # an unused default profile or interpret a path from the application .env.
    if home is None:
        if client == "codex" and os.environ.get("CODEX_HOME") and Path(os.environ["CODEX_HOME"]) != Path.home() / ".codex":
            raise SetupError("当前使用自定义 CODEX_HOME，请将下方配置合并到对应的 config.toml。")
        if client == "claude_code" and os.environ.get("CLAUDE_CONFIG_DIR"):
            raise SetupError("当前使用自定义 CLAUDE_CONFIG_DIR，请在 Claude Code 中手动添加本地服务。")
    home = Path(home or Path.home())
    platform = platform or sys.platform
    path = assistant_config_paths(home, platform).get(client)
    if path is None:
        raise SetupError("不支持该助手。")
    try:
        with _EDIT_LOCK:
            if client == "claude_desktop" and platform == "win32":
                path = _windows_desktop_target(path, home)
            raw = _read(path, home)
            state, updated = _inspect(client, raw, action)
            if state == "conflict" and action != "status":
                raise SetupError("已存在不同的同名配置，已保留原内容。请在助手内核对。")
            if updated is not None:
                _commit(path, home, raw, updated)
            return {"state": state, "target": "~/" + path.relative_to(home).as_posix()}
    except (ValueError, RecursionError, OverflowError):
        raise SetupError("配置格式无法安全合并，原文件已保留。请在助手内手动配置。") from None
    except (OSError, RuntimeError):
        raise SetupError("无法访问配置文件，请检查权限、退出助手后重试或手动配置。") from None
