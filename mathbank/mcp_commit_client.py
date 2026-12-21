"""Narrow loopback bridge to the running library. No host, URL or credential in tool input."""
from __future__ import annotations

import http.client
from http.cookies import SimpleCookie
import json
import secrets

from pydantic import Field

from mathbank.mcp_intake import Token
from mathbank.mcp_tools import Arguments
from mathbank.mcp_workspace import WorkspaceError
from mathbank.paths import SYSTEM_GENERATED_DIR, project_instance_id
from mathbank.server_config import configured_host, server_port


class Preview(Arguments):
    batch_id: Token = Field(description="submit_questions 返回的待审批次编号")


class Commit(Preview):
    preview_token: str = Field(pattern=r"^[a-f0-9]{64}$", description="同一批次最近一次 preview_import 的预检码")


COMMIT_TOOLS = {
    "preview_import": (Preview, "检查选项、填空、配图标记、分类及库内和批内重复。blocked 按批内题号说明原因，只有通过项才会生成预检码。需运行本机题库。"),
    "commit_import": (Commit, "只在用户明确要求入库时调用。使用预检码在正式题库新增通过检查的题，跳过待核对项。重试复用原批次，禁止绕过查重。"),
}


def _address():
    port = server_port(default=None)
    if port is None:
        try:
            state = SYSTEM_GENERATED_DIR / "launcher-settings.json"
            if state.is_symlink() or state.stat().st_size > 8192:
                raise ValueError
            port = json.loads(state.read_text(encoding="utf-8-sig"))["port"]
        except (ValueError, OSError, TypeError, KeyError):
            port = 8000
    if type(port) is not int or not 1 <= port <= 65535:
        raise WorkspaceError("本地端口设置无效，请重新启动题库。")
    return ("::1" if configured_host() in ("::", "::1") else "127.0.0.1"), port


def _reply(connection, method, path, body=None, headers=None):
    connection.request(method, path, body=body, headers=headers or {})
    response = connection.getresponse()
    raw = response.read(1024 * 1024 + 1)
    if len(raw) > 1024 * 1024 or response.status not in (200, 400, 409, 422, 503):
        raise WorkspaceError("本机题库未能处理请求，请检查题库版本和批次状态。")
    return response, raw


def send_import(args, cancelled):
    """No proxies or redirects. Verify the same instance before sending just the batch reference."""
    committing = isinstance(args, Commit)
    sent = False
    connection = None
    try:
        host, port = _address()
        literal = f"[{host}]" if ":" in host else host
        origin = f"http://{literal}" + (f":{port}" if port != 80 else "")
        connection = http.client.HTTPConnection(host, port, timeout=10)
        _, raw = _reply(connection, "GET", "/healthz")
        health = json.loads(raw)
        if health.get("ready") is not True or health.get("project_instance_id") != project_instance_id():
            raise WorkspaceError("本机端口没有运行这份题库，请用本目录的启动器打开题库。")
        # Use only the cookie returned by this server. Never forward a local
        # credential to a different listener, and never include it in results.
        response, _ = _reply(connection, "GET", "/")
        cookie = SimpleCookie(response.getheader("set-cookie", ""))
        token = cookie["local_token"].value
        if not token or not secrets.compare_digest(
                token, (SYSTEM_GENERATED_DIR / "local_token").read_text().strip()):
            raise WorkspaceError("本机服务与这份题库不匹配。")
        if not connection.sock or cancelled():
            raise WorkspaceError("连接已结束，请重新预检。")
        connection.sock.settimeout(600)
        body = {"batch_id": args.batch_id}
        if committing:
            body["preview_token"] = args.preview_token
        sent = True
        reply, raw = _reply(connection, "POST", "/api/settings/assistant/import", json.dumps(body).encode(),
                            {"X-Local-Token": token, "X-MathBank-Launch-ID": health["server_instance_id"],
                             "Content-Type": "application/json", "Origin": origin})
        result = json.loads(raw)
        if reply.status != 200:
            detail = result.get("detail")
            raise WorkspaceError(detail if isinstance(detail, str) else "入库未完成，请核对原批次后重试。")
        if result.get("batch_id") != args.batch_id:
            raise ValueError
        return result
    except WorkspaceError:
        raise
    except (OSError, ValueError, KeyError, TypeError, AttributeError, http.client.HTTPException):
        if sent and committing:
            raise WorkspaceError("尚未收到入库回执，请先用 get_submission_status 查询原批次，切勿新建批次重试。") from None
        raise WorkspaceError("请先启动这份本机题库，保持服务运行后再用原批次预检或入库。") from None
    finally:
        if connection:
            connection.close()
