"""Compare original paper UI routes with the native runtime using only synthetic banks.

Build: cargo build --locked --manifest-path native/Cargo.toml -p mathbank-api --example p10_paper_contract
Use normal PATH for the baseline comparison. With --raster supply a component-only
PATH containing XeLaTeX and pdftocairo (no Pandoc); the Rust executable is started
by absolute path and works without Python on its PATH. Python is a test harness only.
"""
from __future__ import annotations

import argparse
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from urllib.parse import unquote
from xml.etree import ElementTree as ET
import zipfile

import pymupdf

ROOT = Path(__file__).resolve().parents[2]
LABS = ROOT / ".system_generated/native-validation"
BASELINE = "7522ac3aa20f3cfe58eec81697a5934f3568fe8a"
SMOKE = r"""
import json
import socket
import threading
from pathlib import Path

def no_network(*args, **kwargs):
    raise RuntimeError("outbound disabled in frozen paper fixture")

original_connect=socket.socket.connect
original_pair=socket.socketpair
pair_scope=threading.local()
def restricted_connect(sock,address):
    if getattr(pair_scope,"inside_socketpair",False):
        assert isinstance(address,tuple) and address[0] in {"127.0.0.1","::1"}
        return original_connect(sock,address)
    return no_network()
def local_socketpair(*args,**kwargs):
    pair_scope.inside_socketpair=True
    try:
        return original_pair(*args,**kwargs)
    finally:
        pair_scope.inside_socketpair=False

socket.socket.connect = restricted_connect
socket.socketpair = local_socketpair
socket.socket.connect_ex = no_network
socket.create_connection = no_network

from fastapi.testclient import TestClient
import main
from mathbank.latex_diagnostics import build_local_latex_diagnostic
from mathbank.database import Base, SessionLocal, Question, engine, get_db

cases = json.loads(Path('native-requests.json').read_text(encoding='utf-8'))
Base.metadata.create_all(engine)
with SessionLocal() as db:
    db.add(Question(id=1, **{k:v for k,v in cases["question"].items() if k!="expected_version_code"}))
    db.commit()

def session():
    with SessionLocal() as db:
        yield db

main.app.dependency_overrides[get_db]=session
main.explain_latex_compile_error=build_local_latex_diagnostic
client=TestClient(main.app)
headers={"X-Local-Token":main.LOCAL_TOKEN}
out={}

def record(method,path,payload,key):
    r=client.request(method,path,json=payload,headers=headers)
    obj={"status":r.status_code,"content_type":r.headers.get('content-type'),
         "headers":list(r.headers.items()),"file":None,"body":None}
    if r.headers.get('content-type','').startswith("application/json"):
        obj['body']=r.json()
    else:
        ext={"application/zip":"zip","application/pdf":"pdf"}.get(r.headers['content-type'],"docx")
        obj['file']=f"{key}.{ext}"
        Path(obj['file']).write_bytes(r.content)
    out[key]=obj
    assert r.status_code==(400 if key=="missing" else 200),(key,r.status_code,r.text[:400])

record("GET","/api/runtime/pandoc/status",None,"pandoc_status")
for key,route,extra in [
    ("tex","tex",{}),("bundle","bundle",{}),("pdf","pdf",{}),("sheet","pdf",{"target":"sheet"}),
    ("word_bundle","word",{}),("word_student","word",{"as_single_docx":True}),
    ("word_teacher","word",{"as_single_docx":True,"include_answers":True}),
]:
    record("POST",f"/api/paper/export/{route}",{**cases["payload"],**extra},key)
id=dict(out["tex"]["headers"])["x-export-preflight-id"]
record("GET",f"/api/paper/export/preflight/{id}",None,"preflight")
record("POST","/api/paper/export/tex",{"questions":[{"id":987654}]},"missing")
Path("legacy-result.json").write_text(json.dumps(out,ensure_ascii=False),encoding='utf-8')
"""

NS = {
    "w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main",
    "m": "http://schemas.openxmlformats.org/officeDocument/2006/math",
}


def docx(body: bytes, teacher: bool) -> dict:
    with zipfile.ZipFile(io.BytesIO(body)) as z:
        assert z.testzip() is None
        doc = ET.fromstring(z.read("word/document.xml"))
        text = "".join(e.text or "" for e in doc.findall(".//w:t", NS))
        assert ("P10PRIVATE42" in text) == teacher
        return {
            "native": len(doc.findall(".//m:oMath", NS)),
            "images": len(doc.findall(".//w:drawing", NS)),
            "tables": len(doc.findall(".//w:tbl", NS)),
        }


def pdf(body: bytes, pages: int, teacher: bool, size: tuple[int, int]) -> None:
    with pymupdf.open(stream=body, filetype="pdf") as d:
        assert len(d) == pages
        texts = "\n".join(p.get_text() for p in d)
        assert ("P10PRIVATE42" in texts) == teacher
        for p in d:
            assert "\ufffd" not in p.get_text()
            assert abs(p.rect.width-size[0]) < 1 and abs(p.rect.height-size[1]) < 1
            p.get_pixmap()


def headers(out):
    return {k.lower(): v for k, v in out["headers"]}


def compare_result(root, native, legacy):
    statuses = {}
    for name in ["tex", "bundle", "pdf", "sheet", "word_bundle", "word_student", "word_teacher", "preflight", "missing"]:
        a, b = native[name], legacy[name]
        assert a["status"] == b["status"], name
        assert a["content_type"] == b["content_type"], name
        ha, hb = headers(a), headers(b)
        if name in ["tex", "bundle", "preflight"]:
            # Both formats persist/retrieve equivalent keys, not raw source/document hashes.
            if name == "preflight":
                ra, rb = [v["body"]["preflight"] for v in (a, b)]
                assert ra["status"] == rb["status"] == "passed"
                assert list(ra["source_sha256"]) == list(rb["source_sha256"]) == ["paper", "answers"]
            else:
                assert re.fullmatch(r"[a-f0-9]{32}", ha["x-export-preflight-id"])
                assert re.fullmatch(r"[a-f0-9]{32}", hb["x-export-preflight-id"])
        if name in ["tex", "bundle", "word_bundle", "word_student", "word_teacher"]:
            assert unquote(ha["content-disposition"]) == unquote(hb["content-disposition"]), name
        if name in ["pdf", "sheet"]:
            kind = "paper" if name == "pdf" else "sheet"
            for h in [ha,hb]:
                assert re.fullmatch(rf'inline; filename="{kind}_\d{{8}}_\d{{6}}\.pdf"', h["content-disposition"])
        if name in ["word_bundle", "word_student", "word_teacher"]:
            for h in [ha,hb]:
                assert int(h["x-word-native-formulas"]) > 0
                assert h["x-word-fallback-formulas"] == h["x-word-failed-formulas"] == "0"
                assert h["x-word-missing-images"] == h["x-word-answer-card-omitted"] == "0"
        if a["file"]:
            asrc = (root / a["file"]).read_bytes()
            bsrc = (root / "frozen" / b["file"]).read_bytes()
            if name in ["tex", "bundle", "word_bundle"]:
                with zipfile.ZipFile(io.BytesIO(asrc)) as az, zipfile.ZipFile(io.BytesIO(bsrc)) as bz:
                    common={k for k in bz.namelist() if k.endswith((".pdf",".tex",".docx")) or k=="export-preflight.json"}
                    assert common <= set(az.namelist())
                    assert az.testzip() is None and bz.testzip() is None
                    if name in ("tex", "bundle"):
                        for ar in [az, bz]:
                            assert b"P10PRIVATE42" not in ar.read("试卷正文.tex") and b"P10PRIVATE42" in ar.read("参考答案与解析.tex")
                    if name == "bundle":
                        for ar in [az, bz]:
                            pdf(ar.read("试卷正文.pdf"),1,False,(595,842))
                            pdf(ar.read("参考答案与解析.pdf"),1,True,(595,842))
            elif name in ["pdf", "sheet"]:
                for data in (asrc, bsrc):
                    pdf(data,1 if name=="pdf" else 2,False,(595 if name=="pdf" else 1191,842))
            elif name.startswith("word"):
                assert docx(asrc, "teacher" in name) == docx(bsrc, "teacher" in name)
        statuses[name]=a["status"]
    assert native["history"]["body"]["preflight"]["old_fixture"]
    assert native["pandoc_status"]["body"]["pandoc"]["status"] == legacy["pandoc_status"]["body"]["pandoc"]["status"] == "ready"
    return statuses


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("binary",type=Path)
    p.add_argument("--raster",action="store_true")
    p.add_argument("--component-path")
    a=p.parse_args()
    env=os.environ.copy()
    if a.component_path is not None:
        env["PATH"]=a.component_path
        env.pop("MATHBANK_PANDOC_PATH",None)
    if a.raster:
        assert a.component_path, "--raster requires an explicit component-only PATH"
        for key in ("ProgramFiles","LOCALAPPDATA"):
            env.pop(key,None)
    rust=subprocess.check_output([str(a.binary.resolve()), *(["--raster"] if a.raster else [])],cwd=ROOT,env=env).decode("utf-8").strip()
    lab=rust.removeprefix("LAB=")
    assert re.fullmatch(r"paper-contract-[0-9a-f]{32}",lab),rust
    root=LABS/lab
    current=json.loads((root/"contract.json").read_text(encoding="utf-8"))
    if a.raster:
        assert current["pandoc_status"]["body"]["pandoc"]["available"] is False
        assert current["editable_without_pandoc"]["status"]==503
        assert current["install"]["status"]==409
        for name in ["word_student","word_teacher"]:
            f=current[name]
            stat=docx((root/f["file"]).read_bytes(), "teacher" in name)
            assert stat["native"]==0 and stat["images"]>=1 and stat["tables"]==1
            assert int(headers(f)["x-word-fallback-formulas"])==stat["images"]
        result={"native_word_without_pandoc":"passed","manual_install":409}
    else:
        frozen=root/"frozen"
        frozen.mkdir()
        source=subprocess.check_output(["git","archive","--format=zip",BASELINE],cwd=ROOT)
        with zipfile.ZipFile(io.BytesIO(source)) as z:
            z.extractall(frozen)
        (frozen/"native-requests.json").write_text(json.dumps(current,ensure_ascii=False),encoding="utf-8")
        subprocess.run([sys.executable,"-B","-c",SMOKE],cwd=frozen,env={**env,"PYTHONIOENCODING":"utf-8"},check=True,timeout=180)
        old=json.loads((frozen/"legacy-result.json").read_text(encoding="utf-8"))
        result=compare_result(root,current,old)
    result["lab"]=lab
    (root/"comparison.json").write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding="utf-8")
    print(json.dumps(result,ensure_ascii=False))


if __name__=="__main__":
    main()
