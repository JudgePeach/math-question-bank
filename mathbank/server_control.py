"""Lifecycle and local request controls for one running MathBank server."""

import os
from pathlib import Path
import re
import secrets
import signal
import threading
import time
import uuid

from fastapi import Header, HTTPException, Request
from fastapi.responses import JSONResponse
from sqlalchemy.engine import Engine

from mathbank.asset_security import harden_private_path, write_private_text_atomic
from mathbank.health import readiness_report
from mathbank.paths import project_instance_id
from mathbank.pdf_inspector_helper import get_pdf_inspector_version


def load_or_create_local_token(state_dir: Path) -> str:
    state_dir.mkdir(parents=True, exist_ok=True)
    harden_private_path(state_dir, directory=True)
    token_file = state_dir / "local_token"
    if token_file.exists():
        try:
            harden_private_path(token_file)
            token = token_file.read_text(encoding="utf-8").strip()
            if len(token) >= 16:
                return token
        except Exception as e:
            print(f"[Security] Failed to read persistent token: {e}")

    token = secrets.token_hex(16)
    try:
        write_private_text_atomic(token_file, token)
    except Exception as e:
        print(f"[Security] Failed to write persistent token: {e}")
    return token


class LocalServerControl:
    def __init__(self, *, state_dir: Path, engine: Engine):
        self.engine = engine
        self.token = load_or_create_local_token(state_dir)
        # The launcher ID is also embedded in the local HTML template.
        launch_id = os.environ.get("MATHBANK_LAUNCH_ID", "").strip().lower()
        self.instance_id = launch_id if re.fullmatch(r"[0-9a-f]{32}", launch_id) else uuid.uuid4().hex
        self.shutdown_scheduled = threading.Event()
        self._shutdown_lock = threading.Lock()
        self.last_active_time = time.time()

    def external_storage_status(self):
        from mathbank.tiered_storage import storage_status
        return storage_status()

    async def security_and_heartbeat_middleware(self, request: Request, call_next):
        self.last_active_time = time.time()
        if request.method in ("POST", "PUT", "PATCH", "DELETE") and request.url.path != "/api/heartbeat":
            token = request.headers.get("X-Local-Token")
            if not token or not secrets.compare_digest(token, self.token):
                print(f"[Security Alert] Blocked {request.method} {request.url.path} - invalid local token")
                return JSONResponse(
                    status_code=403,
                    content={"status": "error", "message": "Forbidden: Invalid or missing local token."},
                )
        return await call_next(request)

    def api_heartbeat(self):
        self.last_active_time = time.time()
        return {"status": "success", "timestamp": self.last_active_time}

    def watchdog_loop(self):
        """Optional idle shutdown. The local app leaves this watchdog disabled."""
        # 1小时闲置超时 (3600秒)
        TIMEOUT_LIMIT = 3600
        while True:
            time.sleep(15) # 每 15 秒轻量巡检一次
            elapsed = time.time() - self.last_active_time
            if elapsed > TIMEOUT_LIMIT:
                print(f"[Watchdog] 检测到网页已关闭且超过 1 小时无任何动作 (已静默 {int(elapsed)} 秒)，正在自动安全关闭题库程序...")
                # 进程内触发 SIGINT，让 uvicorn 执行正常 lifespan 关闭。
                signal.raise_signal(signal.SIGINT)
                break

    def healthz(self):
        report = readiness_report(self.engine)
        report["server_instance_id"] = self.instance_id
        report["project_instance_id"] = project_instance_id()
        report["pdf_inspector_version"] = get_pdf_inspector_version()
        return JSONResponse(report, status_code=200 if report["ready"] else 503)

    def shutdown_server(
        self,
        x_mathbank_launch_id: str | None = Header(
            None, alias="X-MathBank-Launch-ID"
        ),
    ):
        if not x_mathbank_launch_id or not secrets.compare_digest(
            x_mathbank_launch_id, self.instance_id
        ):
            raise HTTPException(status_code=409, detail="Server instance changed")

        def stop_server():
            time.sleep(0.5)
            # Raising SIGINT inside this process lets uvicorn's installed handler
            # run its normal lifespan shutdown.  On Windows, os.kill(SIGINT) would
            # call TerminateProcess instead of delivering a cooperative console
            # control event.
            try:
                signal.raise_signal(signal.SIGINT)
            except Exception as exc:
                self.shutdown_scheduled.clear()
                print(f"[shutdown] Failed to raise cooperative SIGINT: {exc}")

        with self._shutdown_lock:
            if self.shutdown_scheduled.is_set():
                return {
                    "status": "already_stopping",
                    "message": "题库系统已在关闭中...",
                }
            self.shutdown_scheduled.set()
            worker = threading.Thread(target=stop_server, daemon=True)
            try:
                worker.start()
            except Exception:
                self.shutdown_scheduled.clear()
                raise

        return {"status": "success", "message": "题库系统正在关闭中..."}
