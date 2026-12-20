"""Run the opt-in Axum CLI against throwaway data with Python/Node absent from its PATH.

Python is the test driver, not a byte or process supplied to either app.
The driver uses one private directory and closes only the process it creates.
"""
import argparse
from html.parser import HTMLParser
from hashlib import sha256
import http.client
import io
import json
import os
from pathlib import Path
import re
import shutil
import socket
import sqlite3
import subprocess
import tempfile
import time
from urllib.parse import urlencode
from urllib.request import urlopen
from uuid import uuid4
from zipfile import ZipFile, ZIP_STORED


class Bootstrap(HTMLParser):
    def __init__(self):
        super().__init__()
        self.token = None

    def handle_data(self, data):
        if data.startswith("Object.assign(window,") and data.endswith(");"):
            self.token = json.loads(data[21:-2])["__localToken"]


def reserve_port():
    with socket.socket() as connection:
        connection.bind(("127.0.0.1", 0))
        return connection.getsockname()[1]


def browser_smoke(edge, temp, port, identifier, env):
    # Optional test-driver dependency, never part of the candidate runtime.
    from websockets.sync.client import connect
    profile = Path(temp) / "browser"
    proc = subprocess.Popen([edge, "--headless=new", "--no-first-run", "--disable-background-networking",
                            "--disable-sync", "--disable-extensions", "--remote-debugging-port=0",
                            "--user-data-dir=" + str(profile), f"http://127.0.0.1:{port}/"],
                           cwd=temp, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        debug = profile / "DevToolsActivePort"
        for _ in range(150):
            if debug.exists():
                break
            assert proc.poll() is None, "Edge exited"
            time.sleep(.1)
        debug_port = int(debug.read_text().splitlines()[0])
        pages = json.load(urlopen(f"http://127.0.0.1:{debug_port}/json/list", timeout=5))
        endpoint = next(p["webSocketDebuggerUrl"] for p in pages
                        if p["type"] == "page" and p["url"].startswith(f"http://127.0.0.1:{port}/"))
        browser_endpoint = json.load(urlopen(f"http://127.0.0.1:{debug_port}/json/version", timeout=5))["webSocketDebuggerUrl"]
        scenario = Path(__file__).with_name("p10_browser_driver.js").read_text(encoding="utf8")
        with connect(endpoint, open_timeout=10) as session:
            # The socket can become available while Chromium is still swapping
            # out the about:blank execution context for the local page.
            for command in range(1, 7):
                session.send(json.dumps({"id":command,"method":"Runtime.evaluate","params":{
                    "expression":f"({scenario})({identifier})","awaitPromise":True,"returnByValue":True}}))
                while True:
                    message = json.loads(session.recv(timeout=35))
                    if message.get("id") == command:
                        break
                if not message.get("error",{}).get("message","").startswith(("Execution context","Cannot find context")):
                    break
                time.sleep(.4)
            assert "error" not in message, message
            response = message["result"]
            assert "exceptionDetails" not in response, response["result"]
            assert response["result"]["value"] == {"core":"ready","cart":True,"formula":True,"offline_assets":True}
        with connect(browser_endpoint, open_timeout=10) as browser:
            browser.send(json.dumps({"id":2,"method":"Browser.close"}))
        proc.wait(timeout=10)
        time.sleep(.5)
    finally:
        if proc.poll() is None:
            proc.terminate()
            proc.wait(timeout=10)


def open_large_download(port, path):
    return urlopen(f"http://127.0.0.1:{port}{path}", timeout=30)


def share_upload_gate(port, token, launch_id):
    """Keep three incomplete (and never committed) requests at the splice point."""
    route = "/api/library-transfer/tasks/import"
    content_type = "multipart/form-data; boundary=MathBankLocalUnitTestForm"
    body = (b"--MathBankLocalUnitTestForm\r\n"
            b"Content-Disposition: form-data; name=\"file\"; filename=\"unit.zip\"\r\n"
            b"Content-Type: application/zip\r\n\r\nPK" + b"z" * 8192)
    holders = []
    try:
        for _ in range(3):
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            holders.append(conn)
            conn.putrequest("POST", route)
            conn.putheader("Content-Type", content_type)
            conn.putheader("X-Local-Token", token)
            conn.putheader("Content-Length", str(1 << 20))
            conn.endheaders(body)
        for _ in range(30):
            with closing_connection(port) as conn:
                conn.request("POST", route, body=b"", headers={
                    "Content-Type":content_type,"X-Local-Token":token})
                reply=conn.getresponse()
                reply.read()
                if reply.status==503:
                    assert reply.getheader("Retry-After")=="2"
                    break
            time.sleep(.03)
        else:
            raise AssertionError("three pending receipts did not reserve the bounded upload gate")
        with closing_connection(port) as conn:
            conn.request("GET","/healthz")
            reply=conn.getresponse()
            assert reply.status==200 and json.loads(reply.read())["ready"]
        with closing_connection(port) as conn:
            conn.request("POST","/api/shutdown",headers={"X-Local-Token":token,
                         "X-MathBank-Launch-Id":launch_id})
            reply=conn.getresponse()
            assert reply.status==409
            reply.read()
    finally:
        for conn in holders:
            conn.close()
    # The caller still tests that it can subsequently shut down its own server.
    time.sleep(.35)


def closing_connection(port):
    from contextlib import closing
    return closing(http.client.HTTPConnection("127.0.0.1", port, timeout=5))


def run(desktop, cli, libraries, edge):
    with tempfile.TemporaryDirectory(prefix="MathBank P10 网页 ",ignore_cleanup_errors=True) as temp:
        path = Path(temp).resolve() / "合成题库"
        # Exercise a copied executable, not a development launcher. A supplied
        # SDK DLL is for local QA only; never published from this test.
        stage = Path(temp) / "program"
        stage.mkdir()
        # MathBank.exe and mathbank.exe are the same filename on Windows.
        # Keep distinct roles even when the packaged desktop uses that name.
        desktop, cli = [Path(shutil.copy2(binary, stage / (label + binary.suffix)))
                        for binary,label in ((desktop,"desktop-program"),(cli,"cli-program"))]
        if libraries is not None:
            shutil.copy2(libraries.absolute() / "mupdfcpp64.dll", stage)
        env = dict(os.environ)
        for name in list(env):
            if name.upper().startswith(("MATHBANK_", "PYTHON", "NODE", "NPM")) or "_API_KEY" in name.upper():
                del env[name]
        system = Path(env.get("SystemRoot", r"C:\Windows"))
        env["PATH"] = os.pathsep.join(map(str, [system / "System32",system] if os.name == "nt" else []))
        subprocess.run([desktop, "--new-library", path, "--check"], cwd=temp, env=env,
                       capture_output=True, check=True, timeout=30)
        for forbidden in ["python.exe", "pip.exe", "node.exe", "main.py", "mathbank"]:
            assert not (path / forbidden).exists()
        port = reserve_port()
        process = subprocess.Popen([cli,"serve",path,"--port",str(port)], cwd=temp, env=env,
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        token = None
        launch_id = None
        checked = []

        def call(method, uri, status, data=None, headers=None):
            connection = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
            try:
                merged = {"X-Local-Token": token} if token and method not in ("GET","HEAD") else {}
                if isinstance(data,dict):
                    data = json.dumps(data).encode("utf8")
                    merged["Content-Type"] = "application/json"
                merged.update(headers or {})
                connection.request(method, uri, body=data, headers=merged)
                response = connection.getresponse()
                blob = response.read()
                assert response.status == status, (method, uri, response.status, blob[:200])
                checked.append((method,uri,status))
                if response.getheader("Content-Type","").startswith("application/json") and blob:
                    blob = json.loads(blob)
                return blob, dict(response.getheaders())
            finally:
                connection.close()

        try:
            for attempt in range(120):
                try:
                    health,_ = call("GET","/healthz",200)
                    break
                except OSError:
                    if attempt == 119 or process.poll() is not None:
                        raise
                    time.sleep(.1)
            assert health["ready"] and health["checks"]["schema_version"] == 16
            version,_ = call("GET","/api/version",200)
            assert version["current_version"] == "3.1.1"
            assert version["project_instance_id"] == health["project_instance_id"]
            launch_id = version["server_instance_id"]
            assert re.fullmatch(r"[a-f0-9]{32}", launch_id) and launch_id == health["server_instance_id"]
            index, headers = call("GET","/",200)
            bootstrap = Bootstrap()
            bootstrap.feed(index.decode())
            assert re.fullmatch(r"[0-9a-f]{32}", bootstrap.token or "")
            assert "frame-ancestors 'none'" in headers["content-security-policy"]
            call("GET","/static/js/client.js",200)
            call("GET","/static/.env",404)
            icons = {
                "/favicon.ico":("favicon.ico","image/x-icon"),
                "/favicon.svg":("favicon.svg","image/svg+xml"),
                "/apple-touch-icon.png":("apple-touch-icon.png","image/png"),
                "/apple-touch-icon-precomposed.png":("apple-touch-icon.png","image/png"),
            }
            frozen = "7522ac3aa20f3cfe58eec81697a5934f3568fe8a"
            root = Path(__file__).resolve().parents[2]
            for uri, (icon, kind) in icons.items():
                icon_bytes = subprocess.check_output(["git","show",f"{frozen}:static/{icon}"],cwd=root)
                asset, meta = call("GET",uri,200)
                # A Windows Git checkout may use CRLF in the textual SVG; the
                # frozen Git blob is LF. Binary assets still compare bytewise.
                if icon.endswith(".svg"):
                    asset = asset.replace(b"\r\n",b"\n")
                assert asset == icon_bytes and meta["content-type"] == kind, (
                    uri, meta["content-type"], len(asset), len(icon_bytes)
                )
                assert meta["cache-control"] == "no-cache, no-store, must-revalidate"
                assert meta["pragma"] == "no-cache" and meta["expires"] == "0"
                assert call("HEAD",uri,405)[1]["allow"] == "GET"
            assert call("GET","/api/storage/status",200)[0] == {
                "enabled":False,"configured":False,"error":None
            }
            call("GET","/api/questions",403,headers={"Host":"wrong.invalid"})
            call("GET","/api/questions",403,headers={"Sec-Fetch-Site":"cross-site"})
            call("POST","/api/format/fractions",403,{"text":"safe"})
            token = bootstrap.token
            call("POST","/api/format/fractions",403,{"text":"safe"}, {"Origin":"http://wrong.invalid"})
            assert call("POST","/api/format/fractions",200,{"text":"safe"})[0]["text"] == "safe"
            sample = {"content":"合成原生题目 $x+1=2$", "question_type":"detailed_answer",
                      "difficulty":"normal", "answer_markdown":"$x=1$"}
            payload = urlencode(sample).encode("utf8")
            saved,_ = call("POST","/api/questions", 200, payload,
                           {"Content-Type":"application/x-www-form-urlencoded"})
            identifier = saved["question"]["id"]
            call("GET",f"/api/questions/{identifier}",200)
            if edge is not None:
                browser_smoke(edge, temp, port, identifier, env)
            call("GET","/api/stats",200)
            call("GET","/api/agent/capabilities",200)
            call("GET",f"/api/agent/questions/{identifier}?include_answers=false",200)
            call("GET",f"/api/agent/questions/batch?ids={identifier}%2C99999",200)
            call("GET",f"/api/agent/assets?ids={identifier}",200)
            call("GET",f"/api/agent/questions/{identifier}/assets",200)
            call("GET","/api/agent/questions?q=%E5%90%88%E6%88%90",200)
            call("GET","/api/agent/knowledge-points?limit=1",200)
            call("GET","/api/agent/questions?page=0",422)
            call("POST","/api/paper/save",200,{"title":"合成卷", "paper_type":"quiz",
                                              "questions":[{"id":identifier,"score":0}]})
            call("GET","/api/papers",200)
            tex,headers = call("POST","/api/paper/export/tex",200,{"title":"合成卷","paper_type":"quiz",
                                              "questions":[{"id":identifier,"score":0}]})
            assert isinstance(tex, bytes) and headers["content-type"] == "application/zip"
            assert "filename*=utf-8" in headers["content-disposition"]
            with ZipFile(io.BytesIO(tex)) as archive:
                assert b"x+1=2" in archive.read("试卷正文.tex")
                assert b"x+1=2" in archive.read("参考答案与解析.tex")
            call("GET","/api/runtime/pandoc/status",200)
            task_id = str(uuid4())
            call("POST","/api/library-transfer/tasks/export",202,{"client_request_id":task_id,"question_ids":[identifier]})
            task_uri=f"/api/library-transfer/tasks/{task_id}"
            for attempt in range(100):
                task,_=call("GET",task_uri,200)
                if task["status"]=="completed":
                    break
                assert task["status"] in ("queued","running"),task["status"]
                time.sleep(.05)
            assert task["status"]=="completed"
            download=task_uri+"/download"
            archive, info=call("GET",download,200)
            assert archive.startswith(b"PK") and info["content-length"]==str(len(archive))
            assert info["content-disposition"]==f'attachment; filename="MathBank-1questions-{task_id}.zip"'
            small, info=call("GET",download,206,headers={"Range":"bytes=0-3"})
            assert small==archive[:4] and info["content-range"]==f"bytes 0-3/{len(archive)}"
            call("GET",download,416,headers={"Range":f"bytes={len(archive)}-"})
            # Real export above validates normal operation. Grow its verified
            # test fixture to exercise the >64 MiB browser transport separately.
            state_dir=path/".system_generated"/"native-transfer"/task_id
            archive_path=state_dir/"library.zip"
            with ZipFile(archive_path,"a",compression=ZIP_STORED) as zf, zf.open("synthetic-size-fixture.bin","w") as file:
                block=b"Q"*(1024*1024)
                for _ in range(66):
                    file.write(block)
            with archive_path.open("rb") as file:
                expected=sha256()
                for block in iter(lambda:file.read(64*1024),b""):
                    expected.update(block)
            state_file=state_dir/"state.json"
            state=json.loads(state_file.read_text(encoding="utf8"))
            state["result"]["archive_sha256"]=expected.hexdigest()
            state_file.write_text(json.dumps(state),encoding="utf8")
            with open_large_download(port,download) as response:
                assert int(response.headers["Content-Length"])==archive_path.stat().st_size > (64<<20)
                actual=sha256()
                for block in iter(lambda:response.read(64*1024),b""):
                    actual.update(block)
                assert actual.digest()==expected.digest()
                checked.append(("GET",download,200))
            projects,_=call("GET","/api/document-projects",200)
            assert projects=={"projects":[]} and not (path/".system_generated"/"document_projects").exists()
            legacy_project=f"/api/document-projects/{uuid4()}"
            call("GET",legacy_project,404)
            call("GET",legacy_project+"/source",404)
            call("POST","/api/upload/docx-task",501)
            # A detached synthetic catalog in this throwaway library. The
            # status route must not initialize a catalog, write WAL or hydrate.
            tiered = path/".system_generated"/"tiered_storage"
            tiered.mkdir()
            config = tiered/"config.json"
            config.write_text(json.dumps({"enabled":True,"volume_uuid":str(uuid4()),"cache_seconds":90}),encoding="utf8")
            assert call("GET","/api/storage/status",200)[0]["error"] == "TieredStorageError"
            assert list(tiered.iterdir()) == [config], "read-only status initialized a missing catalog"
            catalog = tiered/"catalog.sqlite"
            database = sqlite3.connect(catalog)
            try:
                database.executescript("""CREATE TABLE meta(key TEXT PRIMARY KEY,value TEXT);
                    INSERT INTO meta VALUES('schema','1');
                    CREATE TABLE entries(path TEXT PRIMARY KEY,state TEXT);
                    INSERT INTO entries VALUES('synthetic-private-path','retired'),('other-fixture','backed');""")
            finally:
                database.close()
            before = catalog.read_bytes()
            storage,_=call("GET","/api/storage/status",200)
            assert storage == {"enabled":True,"external_connected":False,"last_error":None,
                               "catalog_counts":{"retired":1,"backed":1},"cache_seconds":90,"automatic_eviction":False}
            assert catalog.read_bytes() == before and set(tiered.iterdir()) == {config,catalog}
            share_upload_gate(port,token,launch_id)
            call("POST","/api/shutdown",409,headers={"X-MathBank-Launch-Id":"stale"})
            assert call("POST","/api/shutdown",200,headers={"X-MathBank-Launch-Id":launch_id})[0] == {
                "status":"success","message":"题库系统正在关闭中..."
            }
            assert process.wait(timeout=15) == 0
            print(json.dumps({"requests": len(checked), "scope":"synthetic isolated Axum actual socket",
                              "desktop_schema":16,"browser":edge is not None,"version":version["current_version"]}))
        finally:
            if process.poll() is None:
                process.terminate()
                process.communicate(timeout=10)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--desktop",type=Path,required=True)
    parser.add_argument("--cli",type=Path,required=True)
    parser.add_argument("--sdk-library-dir",type=Path)
    parser.add_argument("--edge",type=Path,help="optionally test a separate headless Edge with the same local server")
    args = parser.parse_args()
    run(args.desktop.absolute(),args.cli.absolute(),args.sdk_library_dir,args.edge)


if __name__ == "__main__":
    main()
