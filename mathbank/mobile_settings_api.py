"""Local settings for the optional phone service, never forwarded from mobile clients."""
from __future__ import annotations

import ipaddress
import re
import secrets
from typing import Literal
from urllib.parse import urlsplit

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, StrictBool, model_validator

from mathbank.mcp_setup_api import _local_browser
from mathbank.mobile_runtime import LinkError


class MobileCommand(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    action: Literal["status", "start", "stop", "auto", "mode", "open", "close", "allow", "deny", "grant", "revoke"]
    generation: str = ""
    mode: Literal["lan", "tailscale", "choose"] | None = None
    ip: str | None = None
    id: str | None = None
    scope: Literal["sample", "read", "paper", "edit", "ocr"] | None = None
    enabled: StrictBool | None = None

    @model_validator(mode="after")
    def validate_action(self):
        if self.generation and not re.fullmatch("[0-9a-f]{24}", self.generation):
            raise ValueError("Invalid session")
        if self.action == "mode" and self.mode == "lan":
            if not self.ip or str(ipaddress.IPv4Address(self.ip)) != self.ip:
                raise ValueError("Select a local IPv4 interface")
        if self.id is not None and not re.fullmatch("[0-9a-f]{32}", self.id):
            raise ValueError("Invalid device")
        fields = {"auto": {"enabled"}, "mode": {"mode", "ip"} if self.mode == "lan" else {"mode"},
                  "allow": {"id"}, "deny": {"id"}, "revoke": {"id"}, "grant": {"id", "scope"}}
        if set(self.options()) != fields.get(self.action, set()):
            raise ValueError("Invalid options")
        return self

    def options(self):
        return self.model_dump(exclude={"action", "generation"}, exclude_none=True)


def _public_state(data):
    """Omit internal node identifiers, tokens, paths and private keys from the browser."""
    state = data.get("state")
    if state is None:
        return data
    result = {k: state[k] for k in ("mode", "phase", "until", "address", "scanned") if k in state}
    result["choices"] = [{k: item[k] for k in ("ip", "label")} for item in state.get("choices", [])]
    for kind in ("devices", "pending"):
        result[kind] = []
        for d in state.get(kind, []):
            item = {k: d[k] for k in ("id", "name", "client", "account", "os", "scope", "lastSeen", "route", "code")
                    if k in d}
            item["channel"] = "lan" if d.get("node", "").startswith("lan:") else "tailscale"
            if d.get("last"):
                item["last"] = {k: d["last"][k] for k in ("bytes", "width", "height", "at", "id", "sha256")}
            result[kind].append(item)
    if state.get("until") and state.get("qr"):
        result["qr"] = state["qr"]
    if state.get("phase") == "login" and state.get("login"):
        login = urlsplit(state["login"])
        if login.scheme == "https" and login.netloc in ("login.tailscale.com", "controlplane.tailscale.com"):
            result["login"] = state["login"]
    return {**data, "state": result}


def create_mobile_settings_router(*, instance_id):
    router = APIRouter()

    @router.post("/api/settings/mobile-link")
    async def mobile_settings(request: Request, payload: MobileCommand):
        headers = {"Cache-Control": "no-store"}
        launch = request.headers.get("X-MathBank-Launch-ID", "")
        if (not _local_browser(request) or not launch.isascii()
                or not secrets.compare_digest(launch, instance_id)):
            return JSONResponse({"issue": "local"}, status_code=403, headers=headers)
        runtime = getattr(request.app.state, "mobile_link", None)
        if runtime is None:
            return JSONResponse({"enabled": False, "issue": "unsupported"}, headers=headers)
        try:
            data = await runtime.request(payload.action, payload.options(), generation=payload.generation)
        except LinkError as exc:
            return JSONResponse({"issue": str(exc)}, status_code=409, headers=headers)
        return JSONResponse(_public_state(data), headers=headers)
    return router
