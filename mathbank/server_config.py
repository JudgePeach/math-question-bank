"""Bind settings shared by desktop and foreground launchers.

The opt-in host setting follows Arlen-LT's proposal in PR #28.
"""

import ipaddress
import os
import shlex

from mathbank.paths import ENV_FILE


def launch_setting(name, *, env_file=ENV_FILE):
    if name in os.environ:
        return os.environ[name]
    # Desktop launchers can run before python-dotenv is available.
    value = None
    try:
        for line in env_file.read_text(encoding="utf-8-sig").splitlines():
            key, sep, raw = line.strip().removeprefix("export ").partition("=")
            if sep and key.strip() == name:
                try:
                    parts = shlex.split(raw, comments=True)
                except ValueError:
                    raise ValueError(f"{name} 配置格式无效。") from None
                if len(parts) > 1:
                    raise ValueError(f"{name} 配置格式无效。")
                value = parts[0] if parts else ""
    except FileNotFoundError:
        pass
    except (OSError, UnicodeError):
        raise ValueError(f"无法读取 {name} 的启动配置。") from None
    return value


def configured_host(*, env_file=ENV_FILE):
    host = launch_setting("MATHBANK_HOST", env_file=env_file)
    if host is None:
        return "127.0.0.1"
    host = host.strip()
    if host == "localhost":
        return host
    try:
        return str(ipaddress.ip_address(host))
    except ValueError:
        raise ValueError("MATHBANK_HOST 必须是有效的监听 IP 地址或 localhost。") from None


def probe_host(host):
    return {"0.0.0.0": "127.0.0.1", "::": "::1"}.get(host, host)


def server_port(*, env_file=ENV_FILE, default=8000):
    raw = launch_setting("MATHBANK_PORT", env_file=env_file)
    if raw is None:
        return default
    if not (1 <= len(raw) <= 5 and raw.isascii() and raw.isdecimal() and 1 <= int(raw) <= 65535):
        raise ValueError("MATHBANK_PORT 必须是 1 至 65535 的整数。")
    return int(raw)
