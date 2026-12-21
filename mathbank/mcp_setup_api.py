"""Local settings operations only. MCP tools are never served over this HTTP API."""

import ipaddress
import json
import os
import re
import subprocess
import threading
from typing import Literal

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict

from mathbank.mcp_config import SetupError, client_config, manual_config, server_command
from mathbank.mcp_prompts import examples, list_prompts
from mathbank.mcp_server import LEGACY
from mathbank.mcp_tools import list_tools
from mathbank.paths import PROJECT_ROOT
from mathbank.processing_timeouts import RUNTIME_PROBE_TIMEOUT_SECONDS


_PROBE_LOCK = threading.Lock()


class SetupRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    client: Literal["workbuddy", "doubao", "antigravity", "codex", "claude_desktop", "claude_code", "other"]
    action: Literal["status", "check", "configure", "remove"]


def _local_browser(request, *, content_type="application/json"):
    """The normal POST token check runs first. Additionally reject LAN and forwarded requests."""
    try:
        if not request.client or not ipaddress.ip_address(request.client.host).is_loopback:
            return False
    except ValueError:
        return False
    headers = request.headers
    if (any(k == "forwarded" or k.startswith("x-forwarded-") for k in headers)
            or headers.get("sec-fetch-site", "same-origin") != "same-origin"
            or headers.get("content-type", "").split(";")[0].strip().lower() != content_type):
        return False
    host = headers.get("host", "").lower()
    if not re.fullmatch(r"(?:localhost|127\.0\.0\.1|\[::1\])(?::[0-9]{1,5})?", host):
        return False
    return headers.get("origin") == f"{request.scope['scheme']}://{host}"


def check_server():
    """Check our own interpreter and script, never launch commands read from another app."""
    if not _PROBE_LOCK.acquire(blocking=False):
        raise SetupError("正在检测本机服务，请稍后重试。")
    try:
        command = server_command()
        messages = [
            {"id": 1, "method": "initialize", "params": {"protocolVersion": LEGACY[0],
             "capabilities": {}, "clientInfo": {"name": "mathbank-check", "version": "1"}}},
            {"method": "notifications/initialized"},
            {"id": 2, "method": "tools/list"},
            {"id": 4, "method": "prompts/list"},
            {"id": 3, "method": "tools/call", "params": {"name": "get_capabilities", "arguments": {}}},
        ]
        frames = "".join(json.dumps({"jsonrpc": "2.0", **msg}) + "\n" for msg in messages)
        # Do not forward the application's dotenv credentials to the probe.
        env = {key: os.environ[key] for key in ("SYSTEMROOT", "WINDIR", "TEMP", "TMP", "HOME",
                                               "USERPROFILE", "LANG", "LC_ALL") if key in os.environ}
        result = subprocess.run(
            [command["command"], *command["args"]], cwd=PROJECT_ROOT, env=env, input=frames.encode(),
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=RUNTIME_PROBE_TIMEOUT_SECONDS,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), check=True,
        )
        replies = [json.loads(line) for line in result.stdout.splitlines()]
        if len(replies) != 4 or any(r["jsonrpc"] != "2.0" or "error" in r for r in replies):
            raise ValueError
        results = {r["id"]: r["result"] for r in replies}
        names = [(t["name"], t["annotations"]["readOnlyHint"]) for t in results[2]["tools"]]
        expected = [(t["name"], t["annotations"]["readOnlyHint"]) for t in list_tools()]
        if (results[1]["protocolVersion"] != LEGACY[0] or results[1]["serverInfo"]["name"] != "mathbank"
                or names != expected or results[4]["prompts"] != list_prompts()):
            raise ValueError
        if results[3].get("isError") or results[3]["structuredContent"]["query_read_only"] is not True:
            raise SetupError("服务已启动，但题库暂不可读。请确认题库已初始化且文件可读。")
        return {"tools": len(names), "prompts": len(results[4]["prompts"]), "read_only": False}
    except (OSError, ValueError, TypeError, AttributeError, KeyError, subprocess.SubprocessError):
        raise SetupError("本机检测未通过。请检查题库目录和运行环境，重新启动题库后再试。") from None
    finally:
        _PROBE_LOCK.release()


def create_mcp_setup_router():
    router = APIRouter()

    @router.post("/api/settings/assistant")
    def assistant_setup(request: Request, payload: SetupRequest):
        headers = {"Cache-Control": "no-store"}
        if not _local_browser(request):
            return JSONResponse({"detail": "请在安装题库的电脑上，通过启动器打开本机页面。"},
                                status_code=403, headers=headers)
        client, action = payload.client, payload.action
        try:
            probe = check_server() if action in ("check", "configure") else None
            try:
                state = client_config(client, "status" if action == "check" else action)
            except SetupError as exc:
                if action not in ("status", "check"):
                    raise
                state = {"state": "blocked", "warning": str(exc)}
            return JSONResponse({**state, "probe": probe, "manual": manual_config(client),
                                 "server": server_command(), "examples": examples()}, headers=headers)
        except SetupError as exc:
            return JSONResponse({"detail": str(exc)}, status_code=409, headers=headers)

    return router
