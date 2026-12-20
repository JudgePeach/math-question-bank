"""Compare the explicitly enabled Windows historical reads with frozen ASGI.

Never opens an existing library. Only imports a small archived source subset,
creates synthetic PDFs and saved teacher edits, and starts the actual Rust/Axum
loopback server. No document worker, hydration or provider is configured or run.
"""
import argparse
from contextlib import closing
from copy import deepcopy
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
store.save_baseline(first,{"questions":[{"content":"机器原稿，不能覆盖人工稿。"}],"paperTitle":"机器标题"})
store.save_draft(first,{
    "questions":[{"content":"合成私有稿 $x^2$\n![图](/static/uploads/fixture.png)",
        "answer_markdown":"老师补的答案 $x=2$。", "review":"人工说明 <b>文本</b>。",
        "source":"合成卷", "question_type":"detailed_answer", "difficulty":"normal",
        "category_compulsory":"必修一", "category_chapter":"图形", "category_knowledge":"",
        "source_number":7, "project_card_id":"fixture-saved-7",
        "saved":True, "saved_id":125,
        "image_paths":["/static/uploads/fixture.png","/static/uploads/missing.png"],
        "image_layouts":{"/static/uploads/fixture.png":{"align":"left","size":"small",
            "layout_internal_marker":"DO-NOT-PROJECT-FIXTURE-NESTED"}},
        "document_import_source_edited":True, "document_import_selected":False,
        "savedSnapshot":{"contents":"DO-NOT-PROJECT-FIXTURE-SNAPSHOT"}}],
    "paperTitle":"当前试卷标题", "pageImages":["/static/uploads/fixture.png"],
    "pageNumbers":[9], "page_edits":[{"page_number":9,"markdown":"老师逐页校对稿 $y=1$。",
        "renderer_case":"DO-NOT-PROJECT-FIXTURE-PAGE"}],
    "diagnostics":{"internal_summary":"DO-NOT-PROJECT-FIXTURE-DIAGNOSTIC"}},0)
store.sync_task(first,{"task_id":"synthetic-stopped-worker","status":"interrupted",
    "project_id":first,"document_type":"pdf","error":"DO-NOT-PROJECT-FIXTURE-TASK",
    "data":[{"content":"机器续跑结果，不能替换人工稿。"}],
    "pdf_source_pages":[{"page_number":9,"markdown":"未经教师确认的旧文字。"}]})
now -= 120
second=store.create(pdf,"较早的练习.pdf",{},{"synthetic":True})["project_id"]
store.save_baseline(second,{"questions":[{"content":"只有已保存的机器基线。"}],"paperTitle":"对应第二份试卷"})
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
    def snapshot(self, task):
        assert task == "synthetic-stopped-worker"
        return None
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
details={}
for project in (first,second,expired):
    got=client.get(path+"/"+project)
    assert got.status_code==200, got.text
    details[project]=got.json()
assert details[first]["can_resume"] and details[first]["revision"]==1
assert details[first]["draft"]["questions"][0]["content"].startswith("合成私有稿")
assert "机器续跑结果" in details[first]["latest_result"][0]["content"]
assert details[second]["has_baseline"] and not details[second]["has_draft"]
assert not details[expired]["draft"]["questions"]
print(json.dumps({"list":listed.json(),"source_sha256":hashlib.sha256(source.content).hexdigest(),
    "source_headers":dict(source.headers),"first":first,"second":second,"expired":expired,"details":details},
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


def generate_fixture(work):
    """Populate a fresh synthetic-only directory from the frozen Python store."""
    assert work.is_dir() and not any(work.iterdir()), "fixture root must be empty"
    env = {k: v for k, v in os.environ.items() if k.upper() in {"SYSTEMROOT", "WINDIR", "PATH", "TEMP", "TMP"}}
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
    return lab, scripts, args, env, expected


def projected_reference(detail):
    projected = {key: deepcopy(detail["draft"].get(key, []))
                 for key in ("paperTitle", "questions", "pageImages", "pageNumbers", "page_edits")}
    for question in projected["questions"]:
        question.pop("savedSnapshot", None)
        for layout in question.get("image_layouts", {}).values():
            layout.pop("layout_internal_marker", None)
    for edit in projected["page_edits"]:
        edit.pop("renderer_case", None)
    return projected


def run(binary):
    shelf = ROOT / ".system_generated/native-validation"
    shelf.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(prefix="p10-historic-docs-", dir=shelf) as work:
        work = Path(work)
        lab, scripts, args, env, expected = generate_fixture(work)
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
            snapshots = {}
            rows_by_id = {row["project_id"]:row for row in expected["list"]["projects"]}
            for ident, origin in ((first,"saved"),(second,"baseline"),(expired,"empty")):
                state, headers, body=fetch(port,f"{path}/{ident}")
                detail = json.loads(body)
                assert state==200, (state, detail)
                assert headers["cache-control"]=="private, no-store"
                assert headers["x-content-type-options"]=="nosniff"
                assert detail["project_id"]==ident and detail["draft_origin"]==origin
                assert detail["read_only"] is True and detail["can_resume"] is False
                assert detail["draft"]==projected_reference(expected["details"][ident]), detail
                assert not {"task","latest_result","source_pages","diagnostics"} & detail.keys()
                assert b"DO-NOT-PROJECT-FIXTURE" not in body and "机器续跑结果".encode() not in body
                for field, value in rows_by_id.get(ident, {}).items():
                    assert detail[field]==value, (field, detail, value)
                snapshots[ident] = body
            assert fetch(port,f"{path}/not-a-project")[0]==400
            assert fetch(port,f"{path}/00000000-0000-0000-0000-000000000000")[0]==404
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
                assert fetch(port,f"{path}/{first}")[0]==409
            finally:
                hold.communicate("\n",timeout=8)
            assert fetch(port,f"{path}/{first}/source")[0]==200
            assert fetch(port,f"{path}/{first}")[2]==snapshots[first]
            assert snapshot(projects)==before
            # The chosen receipt is authoritative. An unreadable edit cannot
            # make a different machine baseline appear to be the teacher draft.
            manifest=json.loads((projects/first/"manifest.json").read_text(encoding="utf-8"))
            chosen = projects/first/manifest["draft"]["file"]
            replacement = chosen.with_name("kept-draft.copy")
            chosen.rename(replacement)
            try:
                assert fetch(port,f"{path}/{first}")[0]==409
                raw = replacement.read_bytes()
                changed = bytes([raw[0] ^ 1]) + raw[1:]
                chosen.write_bytes(changed)
                state, _, body=fetch(port,f"{path}/{first}")
                assert state==409 and "机器原稿".encode() not in body
                assert chosen.read_bytes()==changed
            finally:
                replacement.replace(chosen)
            assert fetch(port,f"{path}/{first}")[2]==snapshots[first]
            # It is safe to read the retained draft even when an unrelated
            # process snapshot is missing. No old background task is inspected.
            worker = projects/first/manifest["task"]["file"]
            held = worker.with_name("kept-task.copy")
            worker.rename(held)
            try:
                assert fetch(port,f"{path}/{first}")[2]==snapshots[first]
            finally:
                held.rename(worker)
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
                assert fetch(port,f"{path}/{second}")[0]==409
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
            assert fetch(port,f"{path}/{second}")[0]==409 and not lock.exists()
            _, _, body=fetch(port,path)
            assert any(row["project_id"]==second and row["status"]=="corrupt"
                       for row in json.loads(body)["projects"])
        finally:
            if proc.poll() is None:
                proc.terminate()
                proc.wait(8)
    print("Frozen historical listing, exact PDF and approved saved/baseline/empty drafts, "
          "cross-process lock, opt-in, reparse/tamper refusal, no reads of old tasks or writes/hydration.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("binary", type=Path, nargs="?")
    parser.add_argument("--generate-only", action="store_true", help="stage an explicitly enabled synthetic library for a separate GUI check")
    opts = parser.parse_args()
    if os.name != "nt":
        raise SystemExit("Run this Windows acceptance test on Windows.")
    if bool(opts.binary) == opts.generate_only:
        parser.error("provide a binary for differential tests or only --generate-only")
    if opts.generate_only:
        shelf = ROOT / ".system_generated/native-validation"
        shelf.mkdir(exist_ok=True, parents=True)
        lab, _, _, _, expected = generate_fixture(Path(tempfile.mkdtemp(prefix="p10-historic-gui-", dir=shelf)))
        (lab/".env").write_text("MATHBANK_NATIVE_HISTORIC_DOCS_READ=1\n", encoding="ascii")
        print(json.dumps({"library": str(lab), "saved_project":expected["first"], "baseline_project":expected["second"]}, ensure_ascii=False))
    else:
        run(opts.binary.resolve(strict=True))
