"""Control exactly one bundled Link worker from an active desktop library.

The anonymous pipes belong to this process tree. No locally accessible management
port, reusable desktop token, proxy target or credential-bearing URL is needed.
"""
from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import os
import re
import secrets
import subprocess
import sys

from mathbank import mobile_components as components
from mathbank.asset_security import write_private_text_atomic
from mathbank.mobile_library import LIMIT, Refused
from mathbank.paths import PROJECT_ROOT, mobile_link_profile

FRAME_LIMIT = LIMIT + 16384
TIMEOUT = 8.0


class LinkError(Exception):
    """A stable error code, never a raw path or the process output."""


def _read_frame(pipe):
    length = int.from_bytes(pipe.read(4), "big")
    if not 2 <= length <= FRAME_LIMIT:
        raise ValueError("invalid frame")
    data = pipe.read(length)
    if len(data) != length:
        raise EOFError
    frame = json.loads(data)
    if not isinstance(frame, dict):
        raise ValueError("invalid message")
    return frame


def _write_frame(pipe, frame):
    data = json.dumps(frame, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()
    if len(data) > FRAME_LIMIT:
        raise ValueError("invalid frame")
    pipe.write(len(data).to_bytes(4, "big") + data)
    pipe.flush()


def _environment():
    # In particular, do not forward .env, API keys, TS_AUTHKEY or compiler overrides.
    keep = {"HOME", "TMPDIR", "TEMP", "TMP", "USERPROFILE", "LOCALAPPDATA", "APPDATA",
            "SYSTEMROOT", "WINDIR", "SYSTEMDRIVE", "PROGRAMDATA", "LANG", "LC_ALL", "TZ"}
    env = {k: v for k, v in os.environ.items() if k.upper() in keep}
    if sys.platform == "win32":
        env["PATH"] = os.path.join(os.environ["SystemRoot"], "System32")
    else:
        env["PATH"] = "/usr/bin:/bin:/usr/sbin:/sbin"
        # The old AppKit wrapper supplied the BSD name of the wireless adapter.
        if sys.platform == "darwin":
            try:
                ports = subprocess.run(["/usr/sbin/networksetup", "-listallhardwareports"],
                                       timeout=2, capture_output=True, env=env, check=True).stdout
                match = re.search(rb"Wi-Fi\s*\n[^\n]*?\b(en[0-9]+)\b", ports)
                if match:
                    env["MB_LINK_WIFI"] = match.group(1).decode("ascii")
            except (OSError, subprocess.SubprocessError):
                pass
    return env


def _spawn(base, target):
    try:
        executable = components.verify_component(base, target)
    except FileNotFoundError:
        raise LinkError("missingComponent") from None
    except (OSError, ValueError):
        raise LinkError("integrity") from None
    return subprocess.Popen(
        [str(executable), "--managed"], cwd=PROJECT_ROOT, env=_environment(),
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, close_fds=True,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )


class Worker:
    """One generation, with independent admin acknowledgements and concurrent phone calls."""
    def __init__(self, process, link):
        self.process = process
        self.link = link
        self.generation = secrets.token_hex(12)
        self.writing = asyncio.Lock()
        self.seq = 0
        self.waiting = {}
        self.calls = set()
        self.closing = False
        self.reader = None
        self.cleanup = None

    async def _send(self, frame):
        async with self.writing:
            if self.closing:
                raise LinkError("disconnected")
            await asyncio.to_thread(_write_frame, self.process.stdin, frame)

    async def _phone(self, frame):
        try:
            async with self.link.gate:
                if self.closing:
                    return
                try:
                    result = await self.link.dispatch(frame)
                    if len(json.dumps(result, ensure_ascii=False, separators=(",", ":"),
                                      allow_nan=False).encode()) > LIMIT:
                        result = {"error": "size"}
                except Refused as exc:
                    result = exc.response
                except (TypeError, ValueError, RecursionError):
                    result = {"error": "invalid"}
                except Exception:
                    result = {"error": "unavailable"}
                await self._send({"kind": "reply", "seq": frame["seq"], "body": result})
        except (LinkError, OSError, ValueError):
            return  # An accepted mutation keeps its receipt. It is never resubmitted.

    async def _read(self):
        try:
            while not self.closing:
                frame = await asyncio.to_thread(_read_frame, self.process.stdout)
                kind, seq = frame.get("kind"), frame.get("seq", 0)
                if type(seq) is not int or seq < 0:
                    break
                if kind == "library" and seq:
                    if len(self.calls) >= 8:
                        await self._send({"kind": "reply", "seq": seq, "body": {"error": "busy"}})
                        continue
                    call = asyncio.create_task(self._phone(frame))
                    self.calls.add(call)
                    call.add_done_callback(self.calls.discard)
                elif kind in ("ready", "state"):
                    future = self.waiting.get(seq)
                    if future and not future.done():
                        future.set_result(frame)
                else:
                    break
        except (EOFError, OSError, ValueError, RecursionError, LinkError):
            pass
        finally:
            self.closing = True
            for future in self.waiting.values():
                if not future.done():
                    future.set_result({"error": "disconnected"})
            # On invalid data or EOF, the worker must release the network even
            # if the settings page has closed and no more polls arrive.
            await self._begin_shutdown()

    async def _ask(self, seq, frame):
        response = self.waiting[seq] = asyncio.get_running_loop().create_future()
        try:
            await self._send(frame)
            return await response
        finally:
            self.waiting.pop(seq, None)

    async def start(self, project):
        self.reader = asyncio.create_task(self._read())
        reply = await self._ask(0, {"kind": components.PROTOCOL, "project": project})
        if reply.get("kind") != "ready" or reply.get("error"):
            raise LinkError(reply.get("error") or "launch")

    async def control(self, action, options):
        self.seq += 1
        reply = await self._ask(self.seq, {"kind": "admin", "seq": self.seq, "action": action, "options": options})
        if reply.get("kind") != "state" or not isinstance(reply.get("state"), dict):
            raise LinkError("disconnected")
        return reply

    def _begin_shutdown(self):
        self.closing = True
        if self.cleanup is None:
            self.cleanup = asyncio.create_task(self._reap())
        return self.cleanup

    async def _reap(self):
        # Waiting for stdout EOF first would hang forever on a wedged process.
        # Even stdin.close can block behind a stalled writer, so start the
        # bounded wait concurrently. Normal stop is always by pipe EOF.
        close_input = asyncio.create_task(asyncio.to_thread(self.process.stdin.close))
        try:
            await asyncio.to_thread(self.process.wait, timeout=8)
        except subprocess.TimeoutExpired:
            # Popen owns this exact unreaped child. Never signal an external
            # app, recorded PID, process group or another library.
            if self.process.poll() is None:
                self.process.kill()
            await asyncio.to_thread(self.process.wait, timeout=5)
        finally:
            with contextlib.suppress(OSError):
                await close_input
            with contextlib.suppress(OSError):
                await asyncio.to_thread(self.process.stdout.close)

    async def close(self):
        await self._begin_shutdown()
        if self.reader:
            await self.reader
        if self.calls:
            await asyncio.gather(*list(self.calls), return_exceptions=True)


class MobileRuntime:
    """The opt-in belongs to this user and this project. No auto-pair or implicit grant."""
    def __init__(self, link):
        self.link = link
        self.target = components.native_target()
        self.base = components.runtime_root()
        # Mac: keep exactly the pre-integration NewLibrary(directory) hash.
        self.project = hashlib.sha256(os.path.normcase(str(link.root)).encode("utf-8")).hexdigest()
        self.profile = mobile_link_profile(sys.platform)
        self.preference = self.profile / ("auto-" + self.project + ".json")
        self.auto = self._opted_in()
        self.worker = None
        self.issue = ""
        self.lock = asyncio.Lock()
        self.closing = False
        self.startup = None
        self.operations = set()

    def _opted_in(self):
        try:
            components.safe_file(self.profile, directory=True)
            return (components.safe_file(self.preference).st_size <= 256 and
                    json.loads(self.preference.read_bytes()) == {"project": self.project, "enabled": True})
        except (ValueError, OSError):
            return False

    def _set_auto(self, value):
        if not value and not self.auto:
            return
        components.safe_file(self.profile, directory=True)
        if self.preference.exists() or self.preference.is_symlink():
            components.safe_file(self.preference)
        write_private_text_atomic(self.preference, json.dumps({"project": self.project, "enabled": value}))
        self.auto = value

    def begin(self):
        if self.auto:
            self.startup = asyncio.create_task(self.request("start"))

    def _off(self):
        if not self.target:
            reason = "unsupported"
        elif not (self.base / self.target / components.MANIFEST).is_file():
            reason = "missingComponent"
        else:
            reason = self.issue
            if sys.platform == "darwin" and reason in ("", "occupied"):
                reason = "occupied" if self._mac_profile_busy() else ""
        return {"enabled": False, "autoStart": self.auto, "issue": reason}

    def _mac_profile_busy(self):
        # Check the original process lock without opening any device or
        # credential records, creating files, or assuming a PID is ours.
        import fcntl
        try:
            components.safe_file(self.profile, directory=True)
            path = self.profile / "running.lock"
            components.safe_file(path)
            with path.open("rb") as lock:
                try:
                    fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
                except BlockingIOError:
                    return True
        except (OSError, ValueError):
            pass
        return False

    async def _stop(self):
        worker, self.worker = self.worker, None
        if worker:
            await worker.close()

    async def request(self, action, options=None, *, generation=""):
        # Do not lose an in-flight Popen handle if the tab or HTTP caller goes
        # away during startup. Track it until the service owns the new child.
        operation = asyncio.create_task(self._control(action, options or {}, generation))
        self.operations.add(operation)
        operation.add_done_callback(self.operations.discard)
        return await asyncio.shield(operation)

    async def _control(self, action, options, generation):
        # Serialize local control only. In-flight library requests continue on the reader.
        async with self.lock:
            if self.closing:
                raise LinkError("stopping")
            if self.worker and self.worker.closing:
                await self._stop()
                self.issue = "disconnected"
            if action not in ("start", "status") and generation != (self.worker.generation if self.worker else ""):
                raise LinkError("stale")
            if action == "stop":
                await self._stop()
                self.issue = ""
            if action in ("stop", "auto"):
                value = action == "auto" and options["enabled"]
                if value and not self.worker:
                    raise LinkError("inactive")
                try:
                    await asyncio.to_thread(self._set_auto, value)
                except (ValueError, OSError):
                    raise LinkError("preference") from None
                action = "status"
            try:
                if action == "start" and not self.worker:
                    if not self.target:
                        return self._off()
                    self.issue = ""
                    self.link.prepare_root()
                    process = await asyncio.to_thread(_spawn, self.base, self.target)
                    self.worker = Worker(process, self.link)
                    await asyncio.wait_for(self.worker.start(self.project), TIMEOUT)
                if action == "start":
                    action = "status"
                if not self.worker:
                    if action != "status":
                        raise LinkError("inactive")
                    return self._off()
                reply = await asyncio.wait_for(self.worker.control(action, options or {}), TIMEOUT)
                return {"enabled": True, "autoStart": self.auto, "generation": self.worker.generation,
                        "issue": reply.get("error", ""), "state": reply["state"]}
            except (LinkError, OSError, ValueError, asyncio.TimeoutError, subprocess.SubprocessError) as exc:
                if isinstance(exc, LinkError) and str(exc) == "inactive":
                    raise
                await self._stop()
                self.issue = str(exc) if isinstance(exc, LinkError) else "launch"
                return self._off()

    async def close(self):
        if self.startup:
            await self.startup
        self.closing = True
        if self.operations:
            await asyncio.gather(*list(self.operations), return_exceptions=True)
        async with self.lock:
            await self._stop()
