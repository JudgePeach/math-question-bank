"""Exercise only the frozen synchronous share export and a fresh local Axum process.

Usage: python -B -m native.validation.p10_sync_export <fresh mathbank executable>
Python is the test driver. The launched Rust service's PATH contains only local OS
directories. The legacy comparison is a git-archived source copy on a separate
synthetic bank; all non-loopback connections are disabled in that comparison.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import http.client
import io
import json
import os
from pathlib import Path
import random
import re
import socket
import subprocess
import sys
import tempfile
import time
from urllib.parse import urlencode
from uuid import uuid4
import zipfile

from PIL import Image

from native.validation.p10_web import Bootstrap, reserve_port

ROOT = Path(__file__).resolve().parents[2]
BASELINE = "7522ac3aa20f3cfe58eec81697a5934f3568fe8a"
ROUTE = "/api/library-transfer/export"
CAP = 64 << 20

BASIC = [
    {"content":"合成题甲", "source": "家庭_100%乙", "question_type":"detailed_answer",
     "difficulty":"normal", "answer_markdown":"教师甲"},
    {"content":"合成题乙", "source": "家庭X1000乙", "question_type":"single_choice",
     "difficulty":"normal", "answer_markdown":"教师乙"},
]
OUT_OF_RANGE = ("Range", "bytes=10000000-")
FROZEN = r"""
import json,socket,threading
from pathlib import Path
original=socket.socket.connect
pair=socket.socketpair
state=threading.local()
def denied(*a,**k):
    raise AssertionError("External network is disabled")
def checked(sock,addr):
    if getattr(state,"pair",False) and addr[0] in ["127.0.0.1","::1"]:
        return original(sock,addr)
    return denied()
def localpair(*a,**k):
    state.pair=True
    try:return pair(*a,**k)
    finally:state.pair=False
socket.socket.connect=checked
socket.socket.connect_ex=denied
socket.socketpair=localpair
socket.create_connection=denied
from fastapi.testclient import TestClient
import main
from mathbank.database import Base, Question, SessionLocal, engine, get_db
Base.metadata.create_all(engine)
seed=json.loads(Path("cases.json").read_text(encoding="utf8"))
with SessionLocal() as db:
    for i,q in enumerate(seed["basic"],1):db.add(Question(id=i,**q))
    db.add(Question(id=3,content="旧缺图 ![ev](/static/uploads/missing.png)",source="缺图",question_type="detailed_answer",difficulty="normal"))
    db.commit()
def session():
    with SessionLocal() as db: yield db
main.app.dependency_overrides[get_db]=session
client=TestClient(main.app)
out={}
for name,case in seed["cases"].items():
    h={"X-Local-Token":main.LOCAL_TOKEN,**case["headers"]}
    response=client.post("/api/library-transfer/export",json=case["payload"],headers=h)
    out[name]={"status":response.status_code,"headers":dict(response.headers),"body":None}
    if response.headers.get("content-type","").startswith("application/json"):
        out[name]["body"]=response.json()
    else:
        Path(name+".bin").write_bytes(response.content)
Path("cases-result.json").write_text(json.dumps(out,ensure_ascii=False),encoding="utf8")
"""


def transport_env(clean_path: bool) -> dict:
    env = {k:v for k,v in os.environ.items()
           if not (k.upper().startswith(("MATHBANK_", "PYTHON", "NODE", "NPM")) or "_API_KEY" in k.upper())}
    if clean_path:
        system = Path(env.get("SystemRoot", r"C:\Windows"))
        env["PATH"] = os.pathsep.join(map(str, [system/"System32", system] if os.name == "nt" else []))
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def parse_zip(data: bytes) -> dict:
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        assert archive.testzip() is None
        manifest = json.loads(archive.read("manifest.json"))
        entries = {n["name"] for n in manifest["files"]}
        assert {"content_sources.json","CONTENT_SOURCES.txt","questions.json"} <= entries
        for entry in manifest["files"]:
            bytes_ = archive.read(entry["name"])
            assert len(bytes_) == entry["size"]
            assert hashlib.sha256(bytes_).hexdigest() == entry["sha256"]
        questions = [(q.get("id",q.get("original_id")),q["content"],q["source"],q.get("answer_markdown"))
                     for q in json.loads(archive.read("questions.json"))]
        return {"version":manifest["format_version"],"count":manifest["question_count"],"questions":questions,"assets":manifest["image_count"]}


def disposition(headers, count):
    assert re.fullmatch(rf'attachment; filename="MathBank-{count}questions-\d{{8}}T\d{{6}}Z.zip"',headers["content-disposition"])
    assert headers["cache-control"] == "no-store"


def check_ranges(name, status, headers, body):
    if name == "single":
        assert status==206 and re.fullmatch(r"bytes 0-3/\d+",headers["content-range"])
        assert body == b"PK\x03\x04"
    if name == "multi":
        assert status==206 and headers["content-type"].startswith("multipart/byteranges; boundary=")
        assert b"Content-Range: bytes 0-3/" in body and b"Content-Range: bytes 12-15/" in body
    if name == "stale":
        assert status==200; parse_zip(body)
    if name == "range_unsat":
        assert status==416 and re.fullmatch(r"bytes \*/\d+",headers["content-range"]) and not body
    if name == "range_bad":
        assert status==400 and b"range" in body.lower()


def wait_until(predicate, seconds=15):
    deadline=time.monotonic()+seconds
    while time.monotonic()<deadline:
        if predicate():return True
        time.sleep(.03)
    return False


def run(binary: Path, proof_dir: Path):
    with tempfile.TemporaryDirectory(prefix="MathBank同步-",ignore_cleanup_errors=True) as temporary:
        work=Path(temporary).resolve()
        bank=work/".system_generated/native-validation/p5-p10-sync"
        bank.mkdir(parents=True)
        (bank/".mathbank-lab").write_text(BASELINE,encoding="utf8")
        port=reserve_port()
        process=subprocess.Popen([binary,"serve",bank,"--port",str(port)],cwd=work,env=transport_env(True),
                                 stdout=subprocess.DEVNULL,stderr=subprocess.PIPE)
        token=None
        launch=None

        def start(method, uri, data=None, headers=None):
            con=http.client.HTTPConnection("127.0.0.1",port,timeout=160)
            h=dict(headers or {})
            if token and method not in ["GET","HEAD"]:
                h["X-Local-Token"]=token
            if isinstance(data,(dict,list)):
                h["Content-Type"]="application/json"
                data=json.dumps(data,ensure_ascii=False).encode("utf8")
            con.request(method,uri,body=data,headers=h)
            return con,con.getresponse()

        def call(method,uri,data=None,headers=None):
            con,r=start(method,uri,data,headers)
            try:return r.status,{k.lower():v for k,v in r.getheaders()},r.read()
            finally:con.close()

        def save(q):
            status,_,body=call("POST","/api/questions",urlencode(q),{"Content-Type":"application/x-www-form-urlencoded"})
            assert status==200,(status,body[:300])
            return json.loads(body)["question"]["id"]

        try:
            def ready():
                try:return call("GET","/healthz")[0]==200
                except OSError:return False
            assert wait_until(ready,20), "native web server not ready"
            launch=json.loads(call("GET","/api/version")[2])["server_instance_id"]
            html=call("GET","/")[2]
            bootstrap=Bootstrap();bootstrap.feed(html.decode("utf8"));token=bootstrap.token
            assert token and re.fullmatch(r"[0-9a-f]{32}",token)
            ids=[save(q) for q in BASIC]
            assert ids==[1,2],ids
            uploads=bank/"static/uploads"
            absent=uploads/"missing.png"
            Image.new("RGB",(12,12),(200,160,128)).save(absent)
            assert save({"content":"旧缺图 ![ev](/static/uploads/missing.png)","source":"缺图","question_type":"detailed_answer",
                         "difficulty":"normal","image_paths":json.dumps(["/static/uploads/missing.png"])})==3
            absent.unlink()
            cases={
                "selected":{"payload":{"question_ids":[2,1],"source_keywords":None},"headers":{}},
                "source":{"payload":{"source_keywords":[" _100% ", "_100%"]},"headers":{}},
                "absent":{"payload":{"question_ids":[3]},"headers":{}},
                "mixed":{"payload":{"question_ids":[1],"source_keywords":["家庭"]},"headers":{}},
                "unknown":{"payload":{"question_ids":[1],"client_request_id":"ignored?"},"headers":{}},
                "empty":{"payload":{"question_ids":[]},"headers":{}},
                "not_array":{"payload":{"question_ids":None},"headers":{}},
                "list":{"payload":[1],"headers":{}},
                "missing":{"payload":{"question_ids":[1,98,99]},"headers":{}},
                "no_match":{"payload":{"source_keywords":["not-present"]},"headers":{}},
                "single":{"payload":{"question_ids":[1]},"headers":{"Range":"bytes=0-3"}},
                "multi":{"payload":{"question_ids":[1]},"headers":{"Range":"bytes=0-3,12-15"}},
                "stale":{"payload":{"question_ids":[1]},"headers":{"Range":"bytes=0-3","If-Range":"\"stale\""}},
                "range_unsat":{"payload":{"question_ids":[1]},"headers":dict([OUT_OF_RANGE])},
                "range_bad":{"payload":{"question_ids":[1]},"headers":{"Range":"other=1-5"}},
            }
            native={k:call("POST",ROUTE,case["payload"],case["headers"]) for k,case in cases.items()}
            legacy=work/"legacy";legacy.mkdir()
            with zipfile.ZipFile(io.BytesIO(subprocess.check_output(["git","archive","--format=zip",BASELINE],cwd=ROOT))) as z:
                z.extractall(legacy)
            seed={"basic":BASIC,"cases":cases}
            (legacy/"cases.json").write_text(json.dumps(seed,ensure_ascii=False),encoding="utf8")
            subprocess.run([sys.executable,"-B","-c",FROZEN],cwd=legacy,env=transport_env(False),
                           stdout=subprocess.DEVNULL,check=True,timeout=100)
            old=json.loads((legacy/"cases-result.json").read_text(encoding="utf8"))
            for k,(status,headers,data) in native.items():
                assert status==old[k]["status"],(k,status,old[k]["status"],data[:400])
                if status in (200,206): disposition(headers,2 if k=="selected" else 1)
                if k in ("selected","source"):
                    sample=parse_zip(data);assert sample==parse_zip((legacy/f"{k}.bin").read_bytes()),(k,sample)
                    assert [q[0] for q in sample["questions"]]==([2,1] if k=="selected" else [1])
                if k in ("single","multi","range_unsat","range_bad","stale"):
                    check_ranges(k,status,headers,data)
                    check_ranges(k,old[k]["status"],old[k]["headers"],(legacy/f"{k}.bin").read_bytes())
                if k=="absent":
                    for result in [json.loads(data),old[k]["body"]]:
                        assert "导出图片不存在或超过安全大小" in result["detail"]
                if k in ("missing","mixed","empty","not_array","unknown","no_match"):
                    assert json.loads(data)["detail"]==old[k]["body"]["detail"],(k,data,old[k]["body"])
            uploads=bank/"static/uploads"
            rng=random.Random(42)
            image_ids=[]
            for i in range(9):
                p=uploads/f"synthetic-{i:02}.png"
                img=Image.frombytes("RGB",(1680,1680),rng.randbytes(1680*1680*3))
                img.save(p,compress_level=0)
                image_ids.append(save({"content":f"大件题 {i+3} ![合成图](/static/uploads/{p.name})","source":"large",
                    "question_type":"detailed_answer","difficulty":"normal","image_paths":json.dumps([f"/static/uploads/{p.name}"])}))

            scratch=bank/".system_generated/native-web-share"
            # Abort the real request after the first anonymous file appears on
            # Windows. The Rust unit test injects a deterministic mid-generation
            # cancellation even on filesystems where anonymous files have no names.
            victim=socket.create_connection(("127.0.0.1",port),timeout=10)
            payload=json.dumps({"question_ids":image_ids}).encode("ascii")
            victim.sendall((f"POST {ROUTE} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n"
                f"X-Local-Token: {token}\r\nContent-Type: application/json\r\nContent-Length: {len(payload)}\r\n\r\n").encode("ascii")+payload)
            saw_work=wait_until(lambda:scratch.is_dir() and any(scratch.iterdir()),3)
            victim.shutdown(socket.SHUT_RDWR);victim.close()
            assert wait_until(lambda:scratch.is_dir() and not any(scratch.iterdir()),45),"canceled generation spilled files"

            con,response=start("POST",ROUTE,{"question_ids":image_ids})
            assert response.status==200,(response.status,response.read()[:200])
            length=int(response.getheader("Content-Length"))
            assert length>CAP, length
            assert response.getheader("Cache-Control")=="no-store"
            assert response.read(4)==b"PK\x03\x04"
            response.close();con.close()
            assert wait_until(lambda:not any(scratch.iterdir()),40),"aborted download spilled files"

            con,response=start("POST",ROUTE,{"question_ids":image_ids})
            assert response.status==200
            target=work/"verified-large.zip"
            sha=hashlib.sha256()
            with target.open("wb") as output:
                while block:=response.read(65536):
                    output.write(block);sha.update(block)
            out_headers={k.lower():v for k,v in response.getheaders()};con.close()
            disposition(out_headers,9)
            assert out_headers["etag"]=='"'+sha.hexdigest()+'"'
            assert target.stat().st_size == length
            with zipfile.ZipFile(target) as zf:
                assert zf.testzip() is None
                manifest=json.loads(zf.read("manifest.json"))
                assert manifest["question_count"]==manifest["image_count"]==9
                for img in [e for e in manifest["files"] if e["name"].startswith("assets/")]:
                    path=bank/img["path"].lstrip("/")
                    assert hashlib.sha256(path.read_bytes()).hexdigest() == img["sha256"] == hashlib.sha256(zf.read(img["name"])).hexdigest()
            assert wait_until(lambda:not any(scratch.iterdir()),10)
            out={"legacy_statuses":{k:v[0] for k,v in native.items()},"large_zip_bytes":length,
                 "large_zip_sha256":sha.hexdigest(),"generation_abort_saw_windows_scratch":saw_work,
                 "cleanup_after_partial_body":True,"clean_path":True,"reported_at":datetime.now(timezone.utc).isoformat()}
            name=proof_dir/f"p10-sync-proof-{uuid4().hex}.json"
            name.write_text(json.dumps(out,ensure_ascii=False,indent=2),encoding="utf8")
            print(json.dumps({"receipt":name.name,**out},ensure_ascii=False))
        finally:
            if process.poll() is None:
                if token and launch:
                    try:call("POST","/api/shutdown",{},{"X-MathBank-Launch-ID":launch})
                    except OSError:pass
                try:process.wait(timeout=10)
                except subprocess.TimeoutExpired:process.terminate();process.wait(timeout=10)


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("binary",type=Path)
    a=p.parse_args()
    proof=ROOT/".system_generated/native-validation"
    proof.mkdir(parents=True,exist_ok=True)
    run(a.binary.resolve(strict=True),proof)
