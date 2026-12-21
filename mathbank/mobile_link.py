"""The mobile operation dispatcher, durable receipts and legacy Mac adapter."""
from __future__ import annotations

import asyncio
import base64
from collections import OrderedDict
from contextlib import AsyncExitStack, asynccontextmanager
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import stat
import sys
import time

from fastapi import APIRouter, HTTPException, Request

from mathbank.asset_security import write_private_text_atomic
from mathbank.mobile_library import ACTIONS, LEVELS, LIMIT, Desktop, Refused, integer, key, paper_input
from mathbank.paths import MOBILE_LINK_DIR, MOBILE_LINK_SOURCE
from mathbank.mobile_components import safe_file
from mathbank.mobile_runtime import MobileRuntime

MUTATIONS = frozenset({"write", "paperSave", "draftSave", "ocr", "export", "upload"})
CHUNK = 384 * 1024


def _pack(data):
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()


def _put(path, data):
    write_private_text_atomic(path, _pack(data).decode())


def _read(path, fallback=None):
    if not path.exists():
        return fallback
    if path.is_symlink() or not path.is_file() or path.stat().st_size > LIMIT:
        raise Refused("storage")
    return json.loads(path.read_text(encoding="utf-8"))


class Owner:
    """One approved installation. Directory components only come from verified random IDs."""
    def __init__(self, root, pairing):
        self.pairing = key(pairing)
        self.root = root / "owners" / self.pairing

    def asset(self, ref):
        data = _read(self.root / "assets" / (key(ref) + ".json"))
        if not data or data["at"] < time.time() - 7 * 86400:
            raise Refused("asset")
        return data["path"]

    def remember_asset(self, path):
        ref = secrets.token_hex(16)
        _put(self.root / "assets" / (ref + ".json"), {"at": time.time(), "path": path})
        return "mb-image-" + ref

    def draft(self):
        return _read(self.root / "basket.json", {"revision": 0, "questions": []})

    def save_draft(self, data):
        current = self.draft()
        if integer(data.get("revision"), 0) != current["revision"]:
            raise Refused("draftConflict")
        draft = {**paper_input(data), "revision": current["revision"] + 1, "saved": int(time.time())}
        _put(self.root / "basket.json", draft)
        return draft


class Link:
    def __init__(self, desktop, root=MOBILE_LINK_DIR):
        self.desktop = desktop
        self.root = Path(root)
        self.auth = secrets.token_hex(32)
        self.running = {}
        self.exports = OrderedDict()
        self.clients = set()
        self.closing = False
        self.gate = asyncio.Semaphore(6)

    def _file(self, owner, request_id):
        return owner.root / "requests" / (key(request_id) + ".json")

    def _recent_exports(self):
        cutoff = time.monotonic() - 1200
        while self.exports and next(iter(self.exports.values()))[0] < cutoff:
            self.exports.popitem(last=False)

    def _result(self, owner, request_id, level, digest=None):
        path = self._file(owner, request_id)
        meta = _read(path)
        if not meta:
            return None
        if level < ACTIONS[meta["action"]]:
            raise Refused("forbidden")
        if digest and not hmac.compare_digest(digest, meta["digest"]):
            raise Refused("conflict")
        if "result" in meta:
            if meta["action"] == "export" and "size" in meta["result"]:
                self._recent_exports()
                if path not in self.exports:
                    raise Refused("exportExpired")
            return meta["result"]
        if path not in self.running:
            # Never replay a write whose commit outcome may have been lost in a restart.
            return {"error": "unknown"}
        return {"pending": True}

    async def _perform(self, path, meta, owner, data):
        action = meta["action"]
        try:
            if action == "write":
                result = await self.desktop.write(data, owner)
            elif action == "draftSave":
                await self.desktop.basket([q["id"] for q in paper_input(data)["questions"]])
                result = owner.save_draft(data)
            elif action in ("upload", "ocr"):
                result = await self.desktop.upload(data, owner, action == "ocr")
            elif action in ("paperSave", "export"):
                result = await self.desktop.paper(action, data)
                if action == "export":
                    self._recent_exports()
                    self.exports[path] = (time.monotonic(), result)
                    while len(self.exports) > 4 or sum(len(v[1]) for v in self.exports.values()) > 48 << 20:
                        self.exports.popitem(last=False)
                    result = {"size": len(result), "sha256": hashlib.sha256(result).hexdigest(),
                              "ext": "pdf" if data["format"] == "pdf" else "docx"}
            else:
                raise Refused("invalid")
        except Refused as exc:
            result = exc.response
        except Exception as exc:
            print("[Mobile Link] operation failed:", action, type(exc).__name__)
            result = {"error": "unknown"}
        try:
            _put(path, {**meta, "result": result})
        except OSError:
            return {"error": "unknown"}
        return result

    async def dispatch(self, request):
        if not isinstance(request, dict) or self.closing:
            raise Refused("unavailable")
        owner = Owner(self.root, request.get("pairing"))
        level = LEVELS.get(request.get("scope"), 0)
        body = request.get("body")
        if not isinstance(body, dict) or level < 1:
            raise Refused("forbidden")
        action = body.get("action")
        data = body.get("data", {})
        if not isinstance(action, str) or not isinstance(data, dict):
            raise Refused("invalid")
        if action in ("receipt", "file"):
            rid = key(body.get("request"))
            result = self._result(owner, rid, level)
            if result is None:
                raise Refused("noReceipt")
            if action == "receipt":
                return result
            path = self._file(owner, rid)
            if path not in self.exports or level < 2:
                raise Refused("exportExpired")
            content = self.exports[path][1]
            start = integer(data.get("offset"), 0, len(content) - 1)
            return {"chunk": base64.b64encode(content[start:start + CHUNK]).decode()}
        if action not in ACTIONS or level < ACTIONS[action]:
            raise Refused("forbidden")
        if action == "draft":
            return owner.draft()
        if action not in MUTATIONS:
            return await self.desktop.read(action, data, owner)
        rid = key(body.get("request"))
        digest = hashlib.sha256(_pack([action, data])).hexdigest()
        cached = self._result(owner, rid, level, digest)
        if cached is not None:
            return cached
        if len(self.running) >= 4:
            raise Refused("busy")
        path = self._file(owner, rid)
        meta = {"action": action, "digest": digest, "at": int(time.time())}
        _put(path, meta)
        task = asyncio.create_task(self._perform(path, meta, owner, data))
        self.running[path] = task
        task.add_done_callback(lambda _: self.running.pop(path, None))
        done, _ = await asyncio.wait([task], timeout=1.5)
        return task.result() if done else {"pending": True}

    async def serve(self, reader, writer):
        session = asyncio.current_task()
        self.clients.add(session)
        try:
            async with self.gate:
                try:
                    header = await asyncio.wait_for(reader.readexactly(4), 3)
                    length = integer(int.from_bytes(header, "big"), 1, LIMIT)
                    body = json.loads(await asyncio.wait_for(reader.readexactly(length), 8))
                    if not isinstance(body, dict) or not isinstance(body.get("auth"), str) or not hmac.compare_digest(self.auth, body["auth"]):
                        raise Refused("forbidden")
                    result = await self.dispatch(body)
                    reply = _pack(result)
                    if len(reply) > LIMIT:
                        raise Refused("size")
                except Refused as exc:
                    reply = _pack(exc.response)
                except (asyncio.TimeoutError, asyncio.IncompleteReadError, ValueError, TypeError):
                    reply = _pack({"error": "invalid"})
                except Exception as exc:
                    print("[Mobile Link] local request failed:", type(exc).__name__)
                    reply = _pack({"error": "unavailable"})
                writer.write(len(reply).to_bytes(4, "big") + reply)
                await asyncio.wait_for(writer.drain(), 8)
        except (ConnectionError, asyncio.TimeoutError):
            pass
        finally:
            self.clients.discard(session)
            writer.close()

    def prepare_root(self):
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        info = safe_file(self.root, directory=True)
        if os.name != "nt":
            if info.st_uid != os.geteuid():
                raise PermissionError("Unsafe mobile application directory")
            self.root.chmod(0o700)

    async def finish(self):
        self.closing = True
        if self.clients:
            await asyncio.gather(*list(self.clients), return_exceptions=True)
        if self.running:
            await asyncio.gather(*list(self.running.values()), return_exceptions=True)
        self.exports.clear()

    @asynccontextmanager
    async def listening(self):
        self.prepare_root()
        endpoint, ticket = self.root / "link.sock", self.root / "session"
        if endpoint.is_symlink() or ticket.is_symlink():
            raise PermissionError("Unsafe mobile endpoint")
        if endpoint.exists():
            if not stat.S_ISSOCK(endpoint.lstat().st_mode):
                raise PermissionError("Unexpected mobile endpoint")
            # The desktop owns the project runtime lock during the entire lifespan.
            endpoint.unlink()
        server = await asyncio.start_unix_server(self.serve, str(endpoint), backlog=12)
        identity = endpoint.stat().st_ino
        try:
            endpoint.chmod(0o600)
            write_private_text_atomic(ticket, self.auth)
            yield self
        finally:
            self.closing = True
            server.close()
            await server.wait_closed()
            if ticket.is_file() and not ticket.is_symlink() and ticket.read_text() == self.auth:
                ticket.unlink()
            if endpoint.exists() and endpoint.lstat().st_ino == identity:
                endpoint.unlink()
            await self.finish()


@asynccontextmanager
async def mobile_service(app, **kwargs):
    if sys.platform not in ("darwin", "win32"):
        yield
        return
    service = Link(Desktop(app, **kwargs))
    async with AsyncExitStack() as stack:
        # The legacy Mac app can continue to serve its paired devices during
        # migration. Its optional socket is not needed by the integrated worker.
        legacy = False
        if sys.platform == "darwin" and MOBILE_LINK_SOURCE.is_dir():
            try:
                await stack.enter_async_context(service.listening())
                legacy = True
            except (OSError, ValueError) as exc:
                print("[Mobile Link] Legacy socket unavailable:", type(exc).__name__)
        if not legacy:
            stack.push_async_callback(service.finish)
        try:
            runtime = MobileRuntime(service)
        except (OSError, ValueError, RuntimeError) as exc:
            print("[Mobile Link] Settings unavailable:", type(exc).__name__)
            yield
            return
        app.state.mobile_link = runtime
        stack.push_async_callback(runtime.close)
        runtime.begin()
        try:
            yield
        finally:
            app.state.mobile_link = None


def draft_router(root=MOBILE_LINK_DIR):
    router = APIRouter()

    @router.post("/api/mobile-link/drafts")
    def drafts(request: Request):
        # Desktop session token is checked by the regular write middleware.
        if not request.client or request.client.host not in ("127.0.0.1", "::1", "testclient"):
            raise HTTPException(status_code=403, detail="仅本机可载入手机选题")
        origin = request.headers.get("origin")
        if origin and origin != f"{request.url.scheme}://{request.headers.get('host','')}":
            raise HTTPException(status_code=403, detail="需要同源请求")
        results = []
        for file in (Path(root) / "owners").glob("*/basket.json"):
            if not re.fullmatch("[a-f0-9]{32}", file.parent.name) or file.is_symlink() or file.parent.is_symlink():
                continue
            try:
                raw = _read(file)
                results.append({**paper_input(raw), "saved": int(raw["saved"])})
            except (OSError, Refused, KeyError, ValueError, TypeError):
                continue
        return {"items": sorted(results, key=lambda item: item["saved"], reverse=True)}

    return router
