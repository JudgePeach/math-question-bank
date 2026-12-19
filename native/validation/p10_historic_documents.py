"""Compare the explicitly enabled Windows historical reads with frozen ASGI.

Never opens an existing library. Only imports a small archived source subset,
creates synthetic PDFs, and starts the actual Rust/Axum loopback server. No
document task, hydration or provider is configured or run.
"""
import argparse
from contextlib import closing
import hashlib
import http.client
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import time

REV = "7522ac3aa20f3cfe58eec81697a5934f3568fe8a"
ROOT = Path(__file__).resolve().parents[2]
FROZEN_FILES = (
    "document_project_api", "document_project_service", "document_projects",
    "windows_file_lock", "tiered_storage", "paths", "asset_security", "processing_limits",
)
RUNNER = r"""
import asyncio
import hashlib
import json
import sys
import time
from pathlib import Path
sys.path.insert(0,sys.argv[1])
from fastapi import FastAPI
from fastapi.testclient import TestClient
from mathbank.document_project_api import register_document_project_routes
from mathbank.document_project_service import DocumentProjectService
from mathbank.document_projects import DocumentProjectStore
from mathbank.asset_security import resolve_upload_asset
from mathbank import windows_file_lock

root = Path(sys.argv[2])
projects = root / ".system_generated/document_projects"
if sys.argv[3] == "hold":
    p = projects / ".locks" / (sys.argv[4] + "." + sys.argv[5])
    with p.open("r+b") as f:
        windows_file_lock.lock(f.fileno(), shared=False)
        try:
            print("ready", flush=True)
            sys.stdin.readline()
        finally:
            windows_file_lock.unlock(f.fileno())
    sys.exit()

# A complete, one-page synthetic PDF with an ordinary xref.
objects = [
    b"<< /Type /Catalog /Pages 2 0 R >>",
    b"<< /Type /Pages /Count 1 /Kids [3 0 R] >>",
    b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] /Contents 4 0 R >>",
    b"<< /Length 22 >>\nstream\n0 0 m 100 100 l S\n\n\n\n\nendstream",
]
pdf = b"%PDF-1.4\n"
offsets = []
for i,obj in enumerate(objects,1):
    offsets.append(len(pdf))
    pdf += str(i).encode()+b" 0 obj\n"+obj+b"\nendobj\n"
xref = len(pdf)
pdf += b"xref\n0 5\n0000000000 65535 f \n"
pdf += b"".join(("%010d 00000 n \n" % o).encode() for o in offsets)
pdf += b"trailer\n<< /Size 5 /Root 1 0 R >>\nstartxref\n"+str(xref).encode()+b"\n%%EOF\n"
now = time.time()-120
store = DocumentProjectStore(projects, clock=lambda:now)
settings = {"paper_title":"合成档案", "generate_answers":False,"page_range":None,"pdf_strategy":"native_preferred"}
first = store.create(pdf, "历史练习 % # 甲.pdf",settings,{"synthetic":True})["project_id"]
store.save_stage(first,"synthetic",{"tag":"stage"},hashlib.sha256(pdf).hexdigest())
store.save_draft(first,{"questions":[{"content":"合成私有稿 $x^2$"}],"paperTitle":"当前试卷标题"},0)
now -= 120
second=store.create(pdf,"较早的练习.pdf",{},{"synthetic":True})["project_id"]
now -= 8*86400
expired=store.create(pdf,"不要列出过期练习.pdf",{},{"synthetic":True})["project_id"]
now = time.time()
uploads = root/"static/uploads"
uploads.mkdir(parents=True,exist_ok=True)
(uploads/"fixture.png").write_bytes(b"synthetic image header bytes; only the size is recorded")
store.register_assets(first,["/static/uploads/fixture.png","/static/uploads/missing.png"])
def resolve(url):
    return resolve_upload_asset(url, uploads_dir=uploads, url_prefix="static/uploads", require_file=False)
class NoRuntime:
    def snapshot(self, _):
        raise AssertionError("fixture must not read live task state")
svc = DocumentProjectService(store, NoRuntime(), asset_resolver=resolve)
app = FastAPI()
active = False
def never(*args):
    raise AssertionError("fixture called a writer or provider")
register_document_project_routes(app, get_service=lambda: svc if active else None,
                                 dispatch_project=never, release_assets=never)
client=TestClient(app)
path="/api/document-projects"
assert client.get(path).json()=={"projects":[]}
assert client.get(path+"/"+first+"/source").status_code==404
active=True
listed=client.get(path)
assert listed.status_code==200
assert [x["project_id"] for x in listed.json()["projects"]]==[first,second]
source=client.get(path+"/"+first+"/source")
assert source.status_code==200 and source.content==pdf
expired_src=client.get(path+"/"+expired+"/source")
assert expired_src.status_code==200 and expired_src.content==pdf
print(json.dumps({"list":listed.json(),"source_sha256":hashlib.sha256(source.content).hexdigest(),
    "source_headers":dict(source.headers),"first":first,"second":second,"expired":expired},
    ensure_ascii=True))
"""


def fetch(port, path):
    with closing(http.client.HTTPConnection("127.0.0.1", port, timeout=9)) as conn:
        conn.request("GET", path)
        response = conn.getresponse()
        return response.status, dict(response.getheaders()), response.read()


def snapshot(projects):
    return {str(p.relative_to(projects)): (p.stat().st_mtime_ns, hashlib.sha256(p.read_bytes()).hexdigest())
            for p in projects.rglob("*") if p.is_file()}


def run(binary):
    shelf = ROOT / ".system_generated/native-validation"
    shelf.mkdir(exist_ok=True, parents=True)
    env = {k: v for k, v in os.environ.items()
           if k.upper() in {"SYSTEMROOT", "WINDIR", "PATH", "TEMP", "TMP"}}
    with tempfile.TemporaryDirectory(prefix="p10-historic-docs-", dir=shelf) as work:
        work = Path(work)
        lab = work / "native-library"
        lab.mkdir()
        (lab / ".mathbank-native-library").write_bytes(b"mathbank-native-library-v1\n")
        scripts = work / "frozen"
        package = scripts / "mathbank"
        package.mkdir(parents=True)
        (package / "__init__.py").touch()
        for module in FROZEN_FILES:
            (package / (module + ".py")).write_bytes(subprocess.check_output(
                ["git", "show", f"{REV}:mathbank/{module}.py"], cwd=ROOT))
        args = [sys.executable,"-I","-B","-c",RUNNER,str(scripts),str(lab)]
        expected = json.loads(subprocess.check_output([*args,"generate"],cwd=scripts,env=env))
        first, second, expired = (expected[k] for k in ("first","second","expired"))
        projects = lab / ".system_generated/document_projects"
        before = snapshot(projects)
        with closing(socket.socket()) as sock:
            sock.bind(("127.0.0.1",0))
            port = sock.getsockname()[1]
        # A process override alone must NOT enable access to archived PDFs.
        proc = subprocess.Popen([str(binary),"serve",str(lab),"--port",str(port)],cwd=lab,
            env={**env,"MATHBANK_NATIVE_HISTORIC_DOCS_READ":"1"},stdout=subprocess.DEVNULL)
        path = "/api/document-projects"
        try:
            end = time.monotonic()+12
            while time.monotonic() < end:
                if proc.poll() is not None:
                    raise AssertionError("native server could not open synthetic library")
                try:
                    if fetch(port,"/healthz")[0]==200:
                        break
                except OSError:
                    pass
                time.sleep(0.03)
            else:
                raise AssertionError("native server did not become ready")
            state, _, body=fetch(port,path)
            assert state==200 and json.loads(body)=={"projects":[]}
            assert fetch(port,f"{path}/{first}")[0]==404
            assert fetch(port,f"{path}/{first}/source")[0]==404
            assert snapshot(projects)==before
            (lab/".env").write_text("MATHBANK_NATIVE_HISTORIC_DOCS_READ=1\n",encoding="ascii")
            state, _, body=fetch(port,path)
            assert state==200 and json.loads(body)==expected["list"], (state, body, expected["list"])
            assert fetch(port,f"{path}/{first}")[0]==501   # not a fake read-only detail
            assert fetch(port,f"{path}/not-a-project/source")[0]==400
            assert fetch(port,f"{path}/00000000-0000-0000-0000-000000000000/source")[0]==404
            state, headers, body=fetch(port,f"{path}/{first}/source")
            assert state==200 and hashlib.sha256(body).hexdigest()==expected["source_sha256"]
            assert body==(projects/first/"source.bin").read_bytes()
            for field in ("content-type","content-disposition","x-content-type-options","cache-control"):
                assert headers[field]==expected["source_headers"][field], (field, headers, expected["source_headers"])
            assert fetch(port,f"{path}/{expired}/source")[0]==200 # no expiry renewal
            assert snapshot(projects)==before
            # A genuine frozen Windows byte-lock denies a simultaneous Rust
            # source read, but neither side changes bytes or expiry.
            hold=subprocess.Popen([*args,"hold",first,"lease"],cwd=scripts,env=env,
                                  stdout=subprocess.PIPE,stdin=subprocess.PIPE,text=True)
            try:
                assert hold.stdout.readline().strip()=="ready"
                assert fetch(port,f"{path}/{first}/source")[0]==409
            finally:
                hold.communicate("\n",timeout=8)
            assert fetch(port,f"{path}/{first}/source")[0]==200
            assert snapshot(projects)==before
            # A reparse point to an identical, otherwise valid retained project
            # is still not part of this trusted hierarchy. Both paths are in
            # this synthetic sandbox; never point a test link at live data.
            good=projects/second
            displaced=projects/"moved-project-copy"
            outside=work/"synthetic-other-root"
            shutil.copytree(good,outside)
            good.rename(displaced)
            pwsh = r"""
            $ErrorActionPreference='Stop'
            $p=[Environment]::GetEnvironmentVariable('MATHBANK_FIXTURE_LINK')
            $t=[Environment]::GetEnvironmentVariable('MATHBANK_FIXTURE_TARGET')
            New-Item -ItemType Junction -Path $p -Target $t | Out-Null
            """
            subprocess.run(["powershell","-NoProfile","-NonInteractive","-Command",pwsh],
                           cwd=work,env={**env,"MATHBANK_FIXTURE_LINK":str(good),
                                        "MATHBANK_FIXTURE_TARGET":str(outside)},check=True,timeout=10)
            try:
                assert good.lstat().st_file_attributes & 0x400
                assert fetch(port,f"{path}/{second}/source")[0]==409
                _, _, body=fetch(port,path)
                assert any(row["project_id"]==second and row["status"]=="corrupt"
                           for row in json.loads(body)["projects"])
                assert (outside/"source.bin").is_file()
            finally:
                # rmdir removes only the junction, never its target.
                if good.lstat().st_file_attributes & 0x400:
                    good.rmdir()
                displaced.rename(good)
            assert snapshot(projects)==before
            # Tampered bytes, even with the same length, and missing local bytes
            # never reach the response and never get hydrated.
            src=projects/second/"source.bin"
            data=src.read_bytes()
            src.write_bytes(data[:-1]+b"x")
            assert fetch(port,f"{path}/{second}/source")[0]==409
            assert src.read_bytes()==data[:-1]+b"x"
            src.rename(src.with_name("kept-source.copy"))
            assert fetch(port,f"{path}/{second}/source")[0]==409 and not src.exists()
            # If a half-created historical project lacks established locks the
            # read path may report a corrupt row, never initializes lock files.
            lock=projects/".locks"/f"{second}.lock"
            moved=lock.with_name("kept-lock.copy")
            lock.rename(moved)
            assert fetch(port,f"{path}/{second}/source")[0]==409 and not lock.exists()
            _, _, body=fetch(port,path)
            assert any(row["project_id"]==second and row["status"]=="corrupt"
                       for row in json.loads(body)["projects"])
        finally:
            if proc.poll() is None:
                proc.terminate()
                proc.wait(8)
    print("Frozen historical listing, exact PDF and headers, cross-process lock, opt-in, reparse refusal, no writes/hydration, corrupt preservation.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("binary", type=Path)
    opts = parser.parse_args()
    if os.name != "nt":
        raise SystemExit("Run this Windows acceptance test on Windows.")
    run(opts.binary.resolve(strict=True))
