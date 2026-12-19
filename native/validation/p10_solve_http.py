"""Validate genuinely incremental old /api/ai/solve through a real native Axum process.

Only opens temporary native libraries and numeric loopback sockets. The fake
provider is the sole configured destination; the application is never a Python
subprocess. Run with an explicitly built native CLI executable.
"""
import argparse
from contextlib import closing, contextmanager
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import tempfile
import threading
import time
from urllib.parse import urlencode
import uuid


def request(port, method, url, fields=None, headers=None):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=8)
    hdr = dict(headers or {})
    if fields is not None:
        hdr["Content-Type"] = "application/x-www-form-urlencoded"
    conn.request(method, url, body=None if fields is None else urlencode(fields), headers=hdr)
    return conn, conn.getresponse()


def get(port, url):
    conn, reply = request(port, "GET", url)
    with closing(conn):
        body = reply.read()
        return reply.status, body


def wait(fn, seconds=8):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if result := fn():
            return result
        time.sleep(0.02)
    raise AssertionError("bounded wait expired")


@contextmanager
def mock():
    release = threading.Event()
    entered = threading.Event()
    state = []

    class Provider(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_POST(self):
            assert self.path == "/v1/chat/completions"
            assert self.headers["Authorization"] == "Bearer fixture-only"
            payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            assert payload["stream"] is True and payload["model"] == "fixture"
            state.append(payload)
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Connection", "close")
            self.end_headers()
            if "hold without tokens" in payload["messages"][1]["content"]:
                entered.set()
                release.wait(8)
                return
            for name, text in (("reasoning_content", "逐步推导"), ("content", "结论 $2$")):
                self.wfile.write(("data: " + json.dumps({"choices":[{"delta":{name:text}}]})
                                  + "\n\n").encode("ascii"))
                self.wfile.flush()
                if name == "reasoning_content":
                    assert release.wait(8), "client did not see a delta before provider release"
            self.wfile.write(b'data: {"choices":[{"finish_reason":"stop"}]}\n\ndata: [DONE]\n\n')
            self.wfile.flush()

    with ThreadingHTTPServer(("127.0.0.1", 0), Provider) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield server.server_port, state, release, entered
        finally:
            release.set()
            server.shutdown()
            thread.join(timeout=8)


@contextmanager
def app(binary, root, provider):
    with closing(socket.socket()) as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    # Construct a new marked library rather than ever opening an existing one.
    root.mkdir()
    (root / ".mathbank-native-library").write_bytes(b"mathbank-native-library-v1\n")
    (root / ".env").write_text(
        "MATHBANK_HOST=127.0.0.1\nPREFER_SOLVE_MODEL=ZHONGZHAN_GPT/fixture\n"
        f"ZHONGZHAN_GPT_API_KEY=fixture-only\nZHONGZHAN_GPT_BASE_URL=http://127.0.0.1:{provider}/v1\n",
        encoding="ascii",
    )
    env = {k: v for k, v in os.environ.items()
           if k.upper() in {"SYSTEMROOT", "WINDIR", "PATH", "TEMP", "TMP"}}
    proc = subprocess.Popen([str(binary), "serve", str(root), "--port", str(port)],
                            env=env, cwd=root, stdout=subprocess.DEVNULL)
    def available():
        if proc.poll() is not None:
            raise AssertionError("native server exited during startup")
        try:
            status, html = get(port, "/")
        except OSError:
            return None
        if status == 200:
            token = re.search(rb'"__localToken":"([^"]+)"', html).group(1).decode("ascii")
            instance = re.search(rb'"__serverInstanceId":"([^"]+)"', html).group(1).decode("ascii")
            return token, instance
    try:
        token, instance = wait(available)
        yield port, {"x-local-token":token, "x-mathbank-launch-id":instance}
        conn, reply = request(port, "POST", "/api/shutdown", headers={
            "x-local-token":token,"x-mathbank-launch-id":instance,
        })
        with closing(conn):
            assert reply.status == 200, reply.read()
        assert proc.wait(8) == 0
    finally:
        if proc.poll() is None:
            proc.terminate()
            proc.wait(8)


def run(binary):
    with tempfile.TemporaryDirectory(prefix="mathbank-p10-http-synthetic-") as tmp, mock() as provider:
        mock_port, calls, release, entered = provider
        with app(binary, Path(tmp) / "synthetic-library", mock_port) as (port, headers):
            path = "/api/ai/solve"
            conn, response = request(port, "POST", path, {"stream":"true"}, headers)
            with closing(conn):
                assert response.status == 422
                assert json.loads(response.read())["detail"][0]["loc"] == ["body","content"]
            ident = str(uuid.uuid4())
            fields = {"content":"计算 $1+1$","stream":"true","client_request_id":ident}
            conn, response = request(port, "POST", path, fields, headers)
            with closing(conn):
                assert response.status == 200
                assert response.getheader("Content-Type").startswith("text/event-stream")
                first = json.loads(response.readline().removeprefix(b"data: "))
                assert first["status"] == "processing" and first["reasoning"] == "逐步推导"
                assert response.readline() == b"\n" and not release.is_set()
                release.set()
                remainder = [json.loads(row.removeprefix(b"data: "))
                             for row in response.read().splitlines() if row]
                assert remainder[0]["content"] == "结论 $2$" and remainder[1:] == [{"status":"done"}]
            conn, same = request(port, "POST", path, fields, headers)
            with closing(conn):
                assert same.status == 409 and json.loads(same.read())["status"] == "error"
            assert len(calls) == 1
            release.clear()
            ident = str(uuid.uuid4())
            fields = {"content":"hold without tokens","stream":"true","client_request_id":ident}
            conn, response = request(port, "POST", path, fields, headers)
            assert response.status == 200 and entered.wait(3)
            # The provider is idle. Closing the HTTP body must stop native waiting
            # without requiring a provider delta or an automatic request resend.
            if conn.sock is not None:
                conn.sock.shutdown(socket.SHUT_RDWR)
            response.close()
            conn.close()
            def settled():
                status, data = get(port, f"/api/native-engine/ai/tasks/{ident}/status")
                return status == 200 and json.loads(data)["status"] == "cancelled"
            wait(settled, 5)
            conn, same = request(port, "POST", path, fields, headers)
            with closing(conn):
                assert same.status == 409
                same.read()
            assert len(calls) == 2 and not release.is_set()
            release.set()
    print("Native Axum old solve: preflight JSON, live deltas, actual disconnect, no duplicate provider calls.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("binary", type=Path)
    args = parser.parse_args()
    run(args.binary.resolve(strict=True))
