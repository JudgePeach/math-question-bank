"""Frozen FastAPI FileResponse vs real local Rust share download.

Run with --desktop and --cli pointing to built native binaries. Uses the
exact frozen route function, with only its task store replaced by a synthetic
ZIP fixture. There is no import of legacy main.py or contact with a real bank.
"""
from __future__ import annotations

import argparse
import ast
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import time
from zipfile import ZIP_STORED, ZipFile, ZipInfo

from .p10_web import Bootstrap, reserve_port

FROZEN="788dc8fbb140714fd3ef720f73c6dc1f46bcf6a1"
ROOT=Path(__file__).resolve().parents[2]
ID="cc009a35-2cf5-4f78-87af-2f2bf7853333"
ROUTE=f"/api/library-transfer/tasks/{ID}/download"
STAMP=1700000000


def sha(data):
    return hashlib.sha256(data).hexdigest()


def collect(status, headers, content):
    keys=["content-type","content-length","content-range","content-disposition","accept-ranges",
          "etag","last-modified","cache-control","allow"]
    headers={k.lower():v for k,v in headers.items()}
    h={k:headers[k] for k in keys if k in headers}
    if h.get("content-type","").startswith("multipart/byteranges"):
        marker=h["content-type"].split("boundary=")[-1].encode()
        assert re.fullmatch(b"[0-9a-f]{26}",marker)
        assert int(h["content-length"])==len(content)
        content=content.replace(b"--"+marker,b"--BOUNDARY")
        h["content-type"]="multipart/byteranges; boundary=BOUNDARY"
    return status,h,content


def frozen(archive):
    import fastapi
    from fastapi import FastAPI, HTTPException
    from fastapi.responses import FileResponse
    from fastapi.testclient import TestClient
    import starlette

    assert fastapi.__version__=="0.141.1" and starlette.__version__=="1.6.0"
    source=subprocess.check_output(["git","-C",ROOT,"show",f"{FROZEN}:main.py"]).decode("utf8")
    route=next(n for n in ast.parse(source).body
               if isinstance(n,ast.FunctionDef) and n.name=="download_library_transfer_task")

    class Fixture:
        def download(self, identifier):
            assert identifier==ID
            return archive,{"question_count":1}

    app=FastAPI()
    exec(compile(ast.Module(body=[route],type_ignores=[]),"frozen-share-download","exec"),{
        "app":app,"FileResponse":FileResponse,"HTTPException":HTTPException,
        "_library_transfer_tasks":Fixture,
    })

    def request(method,headers):
        with TestClient(app) as client:
            reply=client.request(method,ROUTE,headers=headers)
            return collect(reply.status_code,reply.headers,reply.content)
    return request


def samples(etag, modified):
    return {
        "full":{}, "single":{"Range":"bytes=0-19"},
        "suffix":{"Range":"bytes=-21"}, "open":{"Range":"bytes=65530-"},
        "multipart":{"Range":"bytes=65530-65550,0-4,120-133"},
        "multipart_chunked":{"Range":"bytes=0-70000,123000-"},
        "overlap_adjacent":{"Range":"bytes=1-10,3-15,16-21"},
        "mixed_invalid":{"Range":"bytes=xx-bb,7-20,,"},
        "range_case_spaces":{"Range":"Bytes = 35 - 39 "},
        "invalid_units":{"Range":"things=0-1"}, "empty_items":{"Range":"bytes=a-b,,"},
        "missing_equals":{"Range":"bytes"}, "reversed":{"Range":"bytes=9-8"},
        "unsatisfiable":{"Range":"bytes=10000000-"}, "zero_suffix":{"Range":"bytes=-0"},
        "part_unsatisfiable":{"Range":"bytes=1-3,10000000-"},
        "cap":{"Range":"bytes="+",".join(["1-3"]*101)},
        "own_etag":{"Range":"bytes=9-12","If-Range":etag},
        "own_date":{"Range":"bytes=9-12","If-Range":modified},
        "wrong_validator":{"Range":"bytes=9-12","If-Range":'"stale"'},
        "weak_etag":{"Range":"bytes=9-12","If-Range":"W/"+etag},
        "if_none_match":{"If-None-Match":etag},
    }


def verify(old, native, zip_bytes):
    os_,h1,body=old("GET",{})
    ns,h2,got=native("GET",{})
    assert os_==ns==200 and body==got==zip_bytes
    assert h2["etag"]=='"'+sha(zip_bytes)+'"' and h1["etag"]!=h2["etag"]
    tested={}
    for first,second in zip(samples(h1["etag"],h1["last-modified"]).items(),
                            samples(h2["etag"],h2["last-modified"]).items()):
        key,oh=first
        assert key==second[0]
        old_status,old_headers,old_body=old("GET",oh)
        status,headers,data=native("GET",second[1])
        assert status==old_status and data==old_body,(key,status,old_status,sha(data),sha(old_body))
        for name,value in old_headers.items():
            if name!="etag":
                assert headers.get(name)==value,(key,name,headers,value)
        tested[key]={"status":status,"body_sha256":sha(data),"bytes":len(data)}
    one=old("HEAD",{}); two=native("HEAD",{})
    assert one[0]==two[0]==405 and one[1]["allow"]==two[1]["allow"]=="GET" and one[2]==two[2]==b""
    tested["head"]={"status":405,"allow":"GET","empty":True}
    # A weak/mismatched or pre-migration metadata tag must never accidentally
    # splice bytes into an existing local copy. Full response is the safe retry.
    status,_,data=native("GET",{"Range":"bytes=9-12","If-Range":h1["etag"]})
    assert status==200 and data==zip_bytes
    tested["legacy_etag_on_native"]={"status":status,"bytes":len(data)}
    return tested


def run(desktop,cli):
    with tempfile.TemporaryDirectory(prefix="MathBank 范围 穿透 ",ignore_cleanup_errors=True) as tmp:
        pool=Path(tmp)
        target=pool/"program";target.mkdir()
        desktop=Path(shutil.copy2(desktop,target/desktop.name))
        cli=Path(shutil.copy2(cli,target/cli.name))
        bank=pool/"隔离题库"
        env={k:v for k,v in os.environ.items() if not (k.upper().startswith(("MATHBANK_","PYTHON","NODE","NPM")) or "_API_KEY" in k.upper())}
        windows=Path(env.get("SYSTEMROOT",r"C:\Windows"))
        env["PATH"]=os.pathsep.join(map(str,[windows/"System32",windows] if os.name=="nt" else []))
        subprocess.run([desktop,"--new-library",bank,"--check"],cwd=tmp,env=env,check=True,
                       timeout=30,capture_output=True)
        port=reserve_port()
        server=subprocess.Popen([cli,"serve",bank,"--port",str(port)],cwd=tmp,env=env,
                                stdout=subprocess.PIPE,stderr=subprocess.PIPE)
        boot=Bootstrap()
        launch=None

        def call(method,path,headers=None,body=None):
            connection=http.client.HTTPConnection("127.0.0.1",port,timeout=10)
            try:
                h=dict(headers or {})
                if method=="POST" and boot.token:
                    h["X-Local-Token"]=boot.token
                if isinstance(body,dict):
                    h["Content-Type"]="application/json"
                    body=json.dumps(body).encode()
                connection.request(method,path,body,headers=h)
                reply=connection.getresponse()
                return reply.status,dict(reply.getheaders()),reply.read()
            finally:
                connection.close()

        try:
            for attempt in range(120):
                try:
                    status,_,raw=call("GET","/healthz")
                    assert status==200 and json.loads(raw)["ready"]
                    break
                except OSError:
                    if attempt==119 or server.poll() is not None:
                        raise
                    time.sleep(.1)
            launch=json.loads(call("GET","/api/version")[2])["server_instance_id"]
            boot.feed(call("GET","/")[2].decode("utf8"))
            status,_,raw=call("POST","/api/questions",body={
                "content":"范围测试合成题 $x^2$","question_type":"detailed_answer","difficulty":"normal",
            })
            assert status==200,(status,raw)
            q=json.loads(raw)["question"]["id"]
            status,_,raw=call("POST","/api/library-transfer/tasks/export",
                              body={"client_request_id":ID,"question_ids":[q]})
            assert status==202,(status,raw)
            task=f"/api/library-transfer/tasks/{ID}"
            for _ in range(100):
                receipt=json.loads(call("GET",task)[2])
                if receipt["status"]=="completed":
                    break
                assert receipt["status"] in ("queued","running"),receipt["status"]
                time.sleep(.05)
            else:
                raise RuntimeError("synthetic export did not complete")
            state_dir=bank/".system_generated/native-transfer"/ID
            archive=state_dir/"library.zip"
            with ZipFile(archive,"w",compression=ZIP_STORED) as z:
                name=ZipInfo("synthetic.bin",date_time=(2023,11,14,0,0,0))
                z.writestr(name,bytes(range(256))*600)
            os.utime(archive,(STAMP,STAMP))
            content=archive.read_bytes()
            packet=state_dir/"state.json"
            state=json.loads(packet.read_text(encoding="utf8"))
            state["result"]["archive_sha256"]=sha(content)
            packet.write_text(json.dumps(state),encoding="utf8")

            old=frozen(archive)
            def native(method,headers):
                return collect(*call(method,ROUTE,headers=headers))
            evidence=verify(old,native,content)
            status,_,_=call("POST","/api/shutdown",headers={"X-MathBank-Launch-Id":launch})
            assert status==200 and server.wait(timeout=15)==0
            print(json.dumps({"baseline":FROZEN,"tests":len(evidence),"cases":evidence},ensure_ascii=False))
        finally:
            if server.poll() is None:
                server.terminate()
                server.communicate(timeout=10)


if __name__=="__main__":
    args=argparse.ArgumentParser(description=__doc__)
    args.add_argument("--desktop",type=Path,required=True)
    args.add_argument("--cli",type=Path,required=True)
    a=args.parse_args()
    run(a.desktop.resolve(strict=True),a.cli.resolve(strict=True))
