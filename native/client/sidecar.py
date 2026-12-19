"""Archived compatibility routes over inherited pipes, never a socket."""
import asyncio
import base64
from contextlib import asynccontextmanager
import io
import json
import os
from pathlib import Path
import sys
from urllib.parse import unquote, urlsplit

LAB = Path(__file__).resolve().parents[2] / ".system_generated" / "native-validation"
ROOT = Path.cwd().resolve()
MAX_FRAME = 96 * 1024 * 1024
MAX_BODY = 64 * 1024 * 1024
REVISION = "7522ac3aa20f3cfe58eec81697a5934f3568fe8a"
RUST_WRITER = ROOT.name.startswith("p5-")
_seen = {}


def refresh_settings(main):
    from dotenv import dotenv_values
    for path in (ROOT / "data_backup/custom_metadata.json", ROOT / ".env"):
        if not path.is_file() or path.is_symlink():
            continue
        stat = path.stat()
        stamp = stat.st_mtime_ns, stat.st_size, stat.st_ino
        if _seen.get(path) == stamp:
            continue
        if path.name == ".env":
            for key, value in dotenv_values(path, interpolate=False).items():
                if key.startswith(("DEEPSEEK_", "SILICONFLOW_", "ALI_BAILIAN_", "ZHONGZHAN_",
                                   "MINERU_", "OCR_PREFER_", "PREFER_", "MATHBANK_CLASSIFY_")):
                    os.environ[key] = value or ""
        else:
            main.METADATA_CACHE = json.loads(path.read_text(encoding="utf-8"))
        _seen[path] = stamp


def readonly_app():
    """Adapt only the pinned lab copy; never run its database startup hooks."""
    import sqlite3
    from unittest.mock import patch
    from sqlalchemy import event
    from mathbank import database, backup
    from mathbank.paths import DATABASE_FILE

    @event.listens_for(database.engine, "do_connect")
    def connect(_dialect, _record, _args, _kwargs):
        conn = sqlite3.connect(DATABASE_FILE.as_uri() + "?mode=ro", uri=True, check_same_thread=False)
        conn.execute("PRAGMA query_only=ON")
        return conn

    with database.engine.connect() as conn:
        if conn.exec_driver_sql("PRAGMA user_version").scalar_one() != 16:
            raise RuntimeError("native database not ready")
        try:
            conn.exec_driver_sql("UPDATE questions SET id=id WHERE 0")
        except Exception as exc:
            if getattr(exc.orig, "sqlite_errorcode", None) != sqlite3.SQLITE_READONLY:
                raise
        else:
            raise RuntimeError("compatibility database is writable")
    with patch.object(backup, "acquire_runtime_lock", return_value=None), \
            patch.object(database, "init_db", return_value=None):
        import main
    return main


@asynccontextmanager
async def lifespan(main):
    if RUST_WRITER:
        try:
            yield
        finally:
            main.DOCUMENT_TASKS.shutdown(wait=False)
    else:
        async with main.app.router.lifespan_context(main.app):
            yield


async def dispatch(main, payload):
    path = urlsplit(payload["path"])
    if RUST_WRITER:
        refresh_settings(main)
    if path.path == "/api/desktop/busy" and payload["method"] == "GET":
        from mathbank.tiered_storage import document_workers_busy
        busy = document_workers_busy(main.DOCUMENT_TASKS._records)
        return {"status": 200, "headers": {"content-type": "application/json"},
                "body": base64.b64encode(json.dumps({"busy": busy}).encode()).decode("ascii")}
    body = base64.b64decode(payload["body"], validate=True)
    if path.scheme or path.netloc or not path.path.startswith(("/api/", "/static/uploads/", "/healthz")):
        raise ValueError("unexpected resource")
    if len(body) > MAX_BODY:
        return error(413, "文件超过试用版传输上限")
    headers = [(k.lower().encode("ascii"), v.encode("latin1")) for k, v in payload["headers"].items()
               if k.lower() in {"content-type", "accept", "range", "if-none-match", "x-request-id",
                                "x-mathbank-launch-id", "x-filename", "x-upload-filename", "x-task-id",
                                "x-question-delete-revision"}]
    headers.extend([(b"host", b"localhost"), (b"content-length", str(len(body)).encode("ascii")),
                    (b"x-local-token", main.LOCAL_TOKEN.encode("ascii"))])
    scope = {
        "type": "http", "asgi": {"version": "3.0", "spec_version": "2.4"},
        "http_version": "1.1", "method": payload["method"], "headers": headers,
        "scheme": "http", "path": unquote(path.path), "raw_path": path.path.encode(),
        "query_string": path.query.encode(), "root_path": "",
        "client": ("127.0.0.1", 0), "server": ("localhost", 80),
    }
    if scope["path"].rstrip("/") == "/api/shutdown":
        return error(409, "请从桌面窗口退出")
    if RUST_WRITER and payload["method"] not in ("GET", "HEAD"):
        route = scope["path"].rstrip("/")
        if (route.startswith(("/api/library-transfer", "/api/config/", "/api/papers", "/api/knowledge-points"))
                or route in ("/api/paper/save", "/api/settings/save")
                or (route.startswith("/api/questions") and route != "/api/questions/check-duplicates")):
            return error(409, "此操作必须由原生题库处理")
    result = {}
    data = io.BytesIO()
    received = False
    finished = asyncio.Event()

    async def receive():
        nonlocal received
        if not received:
            received = True
            return {"type": "http.request", "body": body}
        await finished.wait()
        return {"type": "http.disconnect"}

    async def send(message):
        if message["type"] == "http.response.start":
            result["status"] = message["status"]
            result["headers"] = {
                k.decode("ascii"): v.decode("latin1") for k, v in message.get("headers", [])
                if k.lower() not in {b"set-cookie", b"connection", b"transfer-encoding"}
            }
        elif message["type"] == "http.response.body":
            chunk = message.get("body", b"")
            if data.tell() + len(chunk) > MAX_BODY:
                raise OverflowError()
            data.write(chunk)
            if not message.get("more_body", False):
                finished.set()

    await main.app(scope, receive, send)
    if not finished.is_set():
        raise RuntimeError("truncated response")
    result["body"] = base64.b64encode(data.getbuffer()).decode("ascii")
    return result


def error(status, detail):
    body = json.dumps({"detail": detail}, ensure_ascii=False).encode()
    return {"status": status, "headers": {"content-type": "application/json"},
            "body": base64.b64encode(body).decode("ascii")}


async def serve(main, pipe):
    from mathbank.ui_settings import community_qa_enabled
    from mathbank.paper_layout import paper_typography_css, SOLUTION_LINE_PX, MAX_SOLUTION_LINES
    output = asyncio.Lock()
    pending = set()

    async def reply(message):
        frame = json.dumps(message, separators=(",", ":"), ensure_ascii=False).encode() + b"\n"
        async with output:
            await asyncio.to_thread(pipe.write, frame)
            await asyncio.to_thread(pipe.flush)

    async def process(message):
        try:
            response = await dispatch(main, message)
        except OverflowError:
            response = error(413, "响应超过试用版传输上限")
        except Exception:
            response = error(500, "本地处理异常，请核对保存状态后再操作")
        await reply({"id": message["id"], "response": response})

    async with lifespan(main):
        await reply({"startup": {
            "__mathbankDesktop": True,
            "__mathbankWriter": "rust" if RUST_WRITER else "python",
            "__serverInstanceId": main.SERVER_INSTANCE_ID, "__qaEnabled": community_qa_enabled(),
            "__pdfCloudOnly": main.PDF_CLOUD_ONLY, "__processingLimits": main.public_processing_limits(),
            "__paperSolutionLines": {"px": SOLUTION_LINE_PX, "max": MAX_SOLUTION_LINES},
            "__paperCss": paper_typography_css(), "__versionCode": main.get_active_version_code(),
        }})
        while line := await asyncio.to_thread(sys.stdin.buffer.readline, MAX_FRAME + 1):
            if len(line) > MAX_FRAME or not line.endswith(b"\n"):
                break
            message = json.loads(line)
            if len(pending) >= 32:
                await reply({"id": message["id"], "response": error(503, "请稍后重试")})
                continue
            task = asyncio.create_task(process(message))
            pending.add(task)
            task.add_done_callback(pending.discard)
        await asyncio.gather(*pending, return_exceptions=True)


def start():
    if (ROOT.parent != LAB.resolve() or not ROOT.name.startswith(("p4-", "p5-"))
            or (ROOT / ".mathbank-lab").read_text(encoding="ascii") != REVISION
            or any((ROOT / part).resolve() != ROOT / part for part in
                   ("main.py", "mathbank", "static", "math_question_bank.db", ".system_generated", "data_backup", ".env"))):
        raise SystemExit("Invalid desktop lab")
    pipe = os.fdopen(os.dup(sys.stdout.fileno()), "wb")
    os.dup2(sys.stderr.fileno(), sys.stdout.fileno())
    sys.path.insert(0, str(ROOT))
    if RUST_WRITER:
        main = readonly_app()
    else:
        import main
    from mathbank.paths import PROJECT_ROOT
    if PROJECT_ROOT.resolve() != ROOT or main.IS_TESTING:
        raise SystemExit("Unexpected service root")
    with pipe:
        asyncio.run(serve(main, pipe))


if __name__ == "__main__":
    start()
