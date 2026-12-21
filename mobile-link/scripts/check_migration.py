"""Mac-only private regression with the pre-integration helper and a synthetic grant."""
import hashlib
import json
from pathlib import Path
import secrets
import shutil
import subprocess
import sys
import tempfile
import urllib.parse
import urllib.request

from check_desktop import App, ROOT

OLD = Path("mobile-link/build/试用/MathBank Link.app/Contents/MacOS/MathBankPrivateNode")


def migrate(work):
    assert sys.platform == "darwin"
    app = App(work)
    helper = app.root / OLD
    helper.parent.mkdir(parents=True)
    shutil.copy2(ROOT / OLD, helper)
    app.profile.mkdir(mode=0o700, parents=True)
    state = app.profile / "paired-devices.json"
    first, second = secrets.token_hex(16), secrets.token_hex(16)
    # Two independent device identities, no production credentials.
    devices = {secrets.token_hex(32): {"id": first, "node": "lan:" + secrets.token_hex(32),
               "name": "QA Android", "user": "lan", "client": "Android"},
               secrets.token_hex(32): {"id": second, "node": "test-node", "user": "test-user",
               "name": "QA Web", "client": "Web"}}
    state.write_text(json.dumps(devices), encoding="utf-8")
    state.chmod(0o600)
    with app.running():
        legacy = subprocess.Popen([str(helper), "--app"], cwd=app.root, stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                  env={"HOME": str(app.home), "PATH": "/usr/bin:/bin"})
        print("legacy isolated PID", legacy.pid, flush=True)
        try:
            url = urllib.parse.urlsplit(legacy.stdout.readline().decode().strip())
            assert url.hostname == "127.0.0.1" and len(url.fragment) == 64
            def owner(action="status", data=None):
                request = urllib.request.Request("http://" + url.netloc + "/admin/" + action,
                     data=json.dumps(data).encode() if data else None,
                     headers={"X-Link-Admin": url.fragment, "Content-Type": "application/json"})
                with app.opener.open(request, timeout=4) as response:
                    return json.load(response)
            assert owner()["library"] and owner()["phase"] == "choose"
            assert owner("grant", {"id": first, "scope": "paper"})["ok"]
            assert owner("grant", {"id": second, "scope": "read"})["ok"]
            before = hashlib.sha256(state.read_bytes()).hexdigest()
            assert app.http("/api/settings/mobile-link", {"action": "start"})["issue"] == "occupied"
            assert legacy.poll() is None and owner()["library"]
            assert hashlib.sha256(state.read_bytes()).hexdigest() == before
        finally:
            legacy.stdin.close()
            legacy.wait(timeout=12)
            legacy.stdout.close()
        result = app.admin("start")
        assert {d["id"]: d["scope"] for d in result["state"]["devices"]} == {first: "paper", second: "read"}
        app.admin("stop")
        assert hashlib.sha256(state.read_bytes()).hexdigest() == before
    # A different project path on the same account requires fresh approval.
    app.root = app.root.rename(work / "另一份题库")
    with app.running():
        result = app.admin("start")
        assert [d["scope"] for d in result["state"]["devices"]] == ["sample", "sample"]
        app.admin("stop")
        assert hashlib.sha256(state.read_bytes()).hexdigest() == before
    print("PASS old app granted LAN & private / conflict / takeover / paired file unchanged / new project sample")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(dir="/private/tmp", prefix="mbl.") as testdir:
        migrate(Path(testdir))
