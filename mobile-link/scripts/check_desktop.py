"""Exercise desktop pairing on loopback. Only --lan-ip uses a real adapter.

The default compiles a temporary worker from source and fails closed if the
fixture cannot be built. No real profile, database, model or external login.
"""
from __future__ import annotations

import argparse
import base64
import contextlib
import datetime
import hashlib
import http.client
import io
import ipaddress
import json
import os
from pathlib import Path
import platform
import secrets
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parents[2]
TARGET = "windows-x64" if sys.platform == "win32" else "macos-" + platform.machine()
PYTHON = os.environ.get("MATHBANK_TEST_PYTHON", sys.executable)
LOOPBACK = "127.0.0.1"


def requested_address(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--lan-ip", type=ipaddress.IPv4Address, metavar="IP",
                        help="Test the prebuilt worker on this exact local adapter. May prompt the OS firewall.")
    ip = parser.parse_args(argv).lan_ip
    if ip is None:
        return LOOPBACK
    if ip.is_loopback or ip.is_unspecified or ip.is_multicast or ip.is_reserved:
        parser.error("Choose a specific local LAN adapter, or omit --lan-ip for loopback.")
    return str(ip)


def until(check, timeout=15):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        result = check()
        if result:
            return result
        time.sleep(.1)
    raise RuntimeError("Timed out waiting for test state")


class App:
    def __init__(self, work, ip=LOOPBACK):
        self.work = work
        self.ip = ip
        self.home = work / "empty"
        self.root = work / "题库 test"
        self.root.mkdir()
        self.home.mkdir()
        self.profile = self.home / ("Library/Application Support" if sys.platform == "darwin" else "") / "MathBank Link"
        for name in ("mathbank", "static", "templates"):
            shutil.copytree(ROOT / name, self.root / name, ignore=shutil.ignore_patterns(
                "uploads", "test_uploads", "__pycache__", "*.pyc", "*.db*", ".env*", "mobile-link"))
        shutil.copy2(ROOT / "main.py", self.root / "main.py")
        target = self.root / "mathbank/resources/mobile-link" / TARGET
        if ip == LOOPBACK:
            sys.path.insert(0, str(ROOT))
            try:
                from scripts.build_mobile_link import loopback_fixture
                with loopback_fixture(TARGET) as source:
                    shutil.copytree(source, target)
            finally:
                sys.path.pop(0)
        else:
            source = ROOT / "mobile-link" / "build" / "runtime" / TARGET
            shutil.copytree(source, target)
        print("link-qa network", "loopback only" if ip == LOOPBACK else "explicit LAN adapter", flush=True)
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        self.generation = ""

    def http(self, path, data=None, status=200, extra=None):
        headers = {"Origin": self.url, "X-MathBank-Launch-ID": self.instance,
                   "X-Local-Token": self.token, "Content-Type": "application/json", **(extra or {})}
        req = urllib.request.Request(self.url + path,
                                     data=None if data is None else json.dumps(data).encode(), headers=headers)
        try:
            res = self.opener.open(req, timeout=24)
        except urllib.error.HTTPError as e:
            res = e
        with res:
            if res.status != status:
                raise AssertionError((path, res.status, status))
            return json.load(res)

    def admin(self, action="status", **options):
        data = self.http("/api/settings/mobile-link", {"action": action, "generation": self.generation, **options})
        if data.get("issue"):
            raise RuntimeError((action, data["issue"]))
        self.generation = data.get("generation", "")
        return data

    def require_adapter(self, available):
        # Check before changing mode. Never fall back to the first interface.
        if self.ip not in available or (self.ip == LOOPBACK and available != [LOOPBACK]):
            raise RuntimeError("The requested Link test adapter is unavailable")

    def ready(self):
        def check():
            state = self.admin().get("state", {})
            return state if state.get("phase") == "ready" else None
        return until(check)

    @contextlib.contextmanager
    def running(self):
        self.token = ""
        self.instance = secrets.token_hex(16)
        env = {k: v for k, v in os.environ.items() if k.upper() in {
            "SYSTEMROOT", "SYSTEMDRIVE", "PROGRAMDATA", "WINDIR", "PATH", "TMP", "TEMP", "TMPDIR", "LANG"}}
        env.update({name: str(self.home) for name in ("HOME", "LOCALAPPDATA", "APPDATA", "USERPROFILE")})
        env.update(MATHBANK_LAUNCH_ID=self.instance, PYTHONUTF8="1")
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        self.url = f"http://127.0.0.1:{port}"
        # Embedded Windows Python has a fixed _pth. Prefer our disposable tree.
        script = ("import sys,os;sys.path.insert(0,os.getcwd());import uvicorn;"
                  "uvicorn.run('main:app',host='127.0.0.1',port=" + str(port) + ")")
        with (self.work / "server.log").open("ab") as log:
            process = subprocess.Popen([PYTHON, "-B", "-u", "-c", script],
                                       stdout=log, stderr=subprocess.STDOUT, env=env, cwd=self.root)
            self.pid = process.pid
            print("link-qa", TARGET, self.instance[:7], "app PID", process.pid, flush=True)
            try:
                def check():
                    if process.poll() is not None:
                        raise RuntimeError((self.work / "server.log").read_text(errors="replace")[-900:])
                    try:
                        info = self.http("/healthz")
                        return info["ready"] and info["server_instance_id"] == self.instance
                    except OSError:
                        return False
                until(check, 45)
                self.token = (self.root / ".system_generated/local_token").read_text().strip()
                yield self
            finally:
                if process.poll() is None:
                    try:
                        self.http("/api/shutdown", {})
                        process.wait(timeout=20)
                    finally:
                        if process.poll() is None:
                            process.terminate()
                            process.wait(timeout=5)
                print("link-qa stopped", process.pid, flush=True)


class Phone:
    """An independent TLS client using the existing Android LAN QR and HTTP protocol."""
    def __init__(self, work, png, selected):
        from cryptography import x509
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import ed25519
        from PIL import Image
        import zxingcpp

        code = zxingcpp.read_barcode(Image.open(io.BytesIO(base64.b64decode(png))))
        if not code or not code.text.startswith("MBL1|"):
            raise RuntimeError("Invalid test QR")
        _, address, self.invite, public = code.text.split("|")
        self.ip, port = address.split(":")
        if self.ip != selected:
            raise RuntimeError("Unexpected address in Link test QR")
        self.port = int(port)
        self.key = secrets.token_hex(32)
        desktop = x509.load_der_x509_certificate(base64.urlsafe_b64decode(public + "==="))
        pub = desktop.public_key().public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
        self.host = "mb-" + hashlib.sha256(pub).hexdigest()[:16] + ".lan"
        self.context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        self.context.minimum_version = ssl.TLSVersion.TLSv1_3
        self.context.load_verify_locations(cadata=desktop.public_bytes(serialization.Encoding.PEM).decode())
        key = ed25519.Ed25519PrivateKey.generate()
        name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "QA mobile")])
        now = datetime.datetime.now(datetime.timezone.utc)
        cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
                .serial_number(x509.random_serial_number()).not_valid_before(now - datetime.timedelta(days=1))
                .not_valid_after(now + datetime.timedelta(days=1)).sign(key, None))
        temporary = work / "qa.pem"
        temporary.write_bytes(cert.public_bytes(serialization.Encoding.PEM) +
                              key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                                serialization.NoEncryption()))
        self.context.load_cert_chain(str(temporary))
        temporary.unlink()

    def call(self, path="status", body=None, *, status=200, home=False):
        with socket.create_connection((self.ip, self.port), timeout=10) as sock:
            with self.context.wrap_socket(sock, server_hostname="desktop.mathbank.invalid") as conn:
                request = http.client.HTTPConnection(self.host)
                request.sock = conn
                headers = {"X-Link-Device": self.key, "X-MathBank-Link": "1",
                           "Content-Type": "application/octet-stream"}
                if home:
                    headers["X-Link-Home"] = "1"
                if path == "pair":
                    headers["X-Link-Invite"] = self.invite
                request.request("POST" if path in ("pair", "library") else "GET", "/v1/" + path,
                                body=json.dumps(body, ensure_ascii=False).encode() if body else None, headers=headers)
                result = request.getresponse()
                assert result.status == status, (path, result.status)
                return json.loads(result.read())

    def library(self, action, data=None, rid=None):
        return self.call("library", {"action": action, "request": rid or secrets.token_hex(16), "data": data or {}})

    def closed(self):
        try:
            with socket.create_connection((self.ip, self.port), timeout=.5):
                return False
        except OSError:
            return True


def exercise(app):
    from PIL import Image

    with app.running():
        assert app.admin() == {"enabled": False, "autoStart": False, "issue": ""}
        for header in ({"Origin": "https://example.invalid"}, {"X-Local-Token": "bad"},
                       {"X-Forwarded-Host": "localhost"}, {"X-MathBank-Launch-ID": "0" * 32}):
            app.http("/api/settings/mobile-link", {"action": "start"}, 403, extra=header)
        assert not app.profile.exists()
        assert not (app.root / ".system_generated/mobile-link").exists()
        state = app.admin("start")["state"]
        assert state["phase"] == "choose" and not state["devices"]
        app.require_adapter([choice["ip"] for choice in state["choices"]])
        app.admin("mode", mode="lan", ip=app.ip)
        active = app.ready()
        phone = Phone(app.work, active["qr"], app.ip)
        pair = phone.call("pair")
        request = app.admin()["state"]["pending"][0]
        assert pair["state"] == "pending" and request["code"] == pair["code"]
        assert "qr" not in app.admin()["state"]
        identity = request["id"]
        app.admin("allow", id=identity)
        assert phone.call()["scope"] == "sample"
        phone.call("library", {"action": "config"}, status=403)
        app.admin("grant", id=identity, scope="edit")
        config = phone.library("config")
        rid = secrets.token_hex(16)
        photo = io.BytesIO()
        Image.new("RGB", (117, 49), "blue").save(photo, format="PNG")
        upload = phone.library("upload", {"image": base64.b64encode(photo.getvalue()).decode()})
        payload = dict(content="若 $x+2=5$，求 $x$。", answer_markdown="$3$", version_code=config["version"],
                       difficulty="normal", question_type="fill_in_blank", images=[upload["ref"]])
        question = phone.library("write", payload, rid)
        assert "id" in question, question.get("error")
        assert phone.library("write", payload, rid) == question
        assert phone.call(home=True)["home"]["total"] == 1
        assert config["keyword_rules"] == {"limit": 8, "length": 64}
        rules = [{"field": "content", "operator": "include", "keyword": "求"},
                 {"field": "answer_markdown", "operator": "exclude", "keyword": "4"}]
        assert phone.library("search", {"rules": rules})["total"] == 1
        rules[-1]["keyword"] = "3"
        assert phone.library("search", {"rules": rules})["total"] == 0
        draft = {"title": "手机联测", "questions": [{"id": question["id"], "score": 6}], "revision": 0}
        assert phone.library("draftSave", draft)["revision"] == 1
        assert app.http("/api/mobile-link/drafts", {})["items"][0]["title"] == draft["title"]
        assert phone.library("ocr").get("error") == "forbidden"
        app.admin("close")
        assert app.admin("auto", enabled=True)["autoStart"]
        previous = app.generation
        print("PASS TLS / QR / approval / uploads / write once / draft / prefetch / OCR denied", flush=True)
    assert phone.closed()
    with app.running():
        state = app.ready()
        assert "qr" not in state and state["until"] == 0 and state["devices"][0]["id"] == identity
        assert phone.call()["scope"] == "edit" and phone.library("receipt", rid=rid) == question
        app.http("/api/settings/mobile-link", {"action": "stop", "generation": previous}, 409)
        app.admin("grant", id=identity, scope="read")
        assert phone.library("write", payload, rid)["error"] == "forbidden"
        app.admin("revoke", id=identity)
        phone.call(status=403)
        assert not app.admin("stop")["autoStart"]
        assert phone.closed()
        print("PASS restart / rejoin / permissions / receipts / stale tab / downgrade / revoke / stop", flush=True)


if __name__ == "__main__":
    ip = requested_address()
    with tempfile.TemporaryDirectory() as work:
        exercise(App(Path(work), ip))
