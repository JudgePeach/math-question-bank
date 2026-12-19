"""Windows loopback acceptance for the two legacy streaming ZIP upload routes.

Run with an explicit newly built CLI: python -I -B native/validation/p10_share_upload.py PATH.
Only creates private synthetic app/test files around this run. No external service.
"""
import argparse
from contextlib import closing
import hashlib
import http.client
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
import uuid
import zipfile

ROOT = Path(__file__).resolve().parents[2]
BASE = "/api/library-transfer"
SYNC = BASE + "/import"
TASK = BASE + "/tasks/import"
BOUNDARY = "P10-test-boundary-3fcd8a3d"
CTYPE = "multipart/form-data; boundary=" + BOUNDARY
FILE = (f'--{BOUNDARY}\r\nContent-Disposition: form-data; name="file"; '
        'filename="synthetic.zip"\r\nContent-Type: application/zip\r\n\r\n').encode()
END = f"\r\n--{BOUNDARY}--\r\n".encode()
MIB = 1 << 20


def wait(fn, limit=15):
    until = time.monotonic() + limit
    while time.monotonic() < until:
        if result := fn():
            return result
        time.sleep(.025)
    raise AssertionError("timed out waiting for synthetic state")


def field(name, value):
    return (f'\r\n--{BOUNDARY}\r\nContent-Disposition: form-data; '
            f'name="{name}"\r\n\r\n{value}').encode()


def stream(path, fields, *, chunk=97 * 1024):
    yield FILE
    with path.open("rb") as source:
        while data := source.read(chunk):
            yield data
    yield from fields
    yield END


def padded_archive(base, target):
    # Keep the question contents byte-for-byte. JSON whitespace is legal and
    # allows an actual valid ZIP > 64MiB without inflating synthetic question
    # count, rewriting references, or allocating an equivalent buffer.
    with zipfile.ZipFile(base) as original, zipfile.ZipFile(target, "w", zipfile.ZIP_STORED) as out:
        manifest = json.loads(original.read("manifest.json"))
        size = 65 * MIB
        digest = hashlib.sha256()
        written = 0
        for name in original.namelist():
            if name == "manifest.json":
                continue
            with original.open(name) as src, out.open(name, "w") as dest:
                if name != "questions.json":
                    shutil.copyfileobj(src, dest, 64 * 1024)
                    continue
                while buf := src.read(64 * 1024):
                    digest.update(buf)
                    dest.write(buf)
                    written += len(buf)
                assert written < size
                whites = b" " * (64 * 1024)
                while written < size:
                    buf = whites[:size - written]
                    written += len(buf)
                    digest.update(buf)
                    dest.write(buf)
        row = next(item for item in manifest["files"] if item["name"] == "questions.json")
        row.update(size=written, sha256=digest.hexdigest())
        out.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False).encode())
    assert target.stat().st_size > 64 * MIB
    with target.open("rb") as file:
        return hashlib.file_digest(file,"sha256").hexdigest()


class Web:
    def __init__(self, port, library):
        self.port = port
        self.lib = library
        self.token = None

    def request(self, method, path, status, body=None, headers=None, chunked=False):
        hdr = dict(headers or {})
        if method not in ("GET","HEAD") and self.token:
            hdr["X-Local-Token"] = self.token
        if isinstance(body,dict):
            body = json.dumps(body,ensure_ascii=False).encode()
            hdr["Content-Type"]="application/json"
        with closing(http.client.HTTPConnection("127.0.0.1",self.port,timeout=90)) as conn:
            conn.request(method,path,body=body,headers=hdr,encode_chunked=chunked)
            reply=conn.getresponse()
            data=reply.read()
            assert reply.status == status, (method, path, reply.status, data[:200])
            return json.loads(data) if reply.getheader("Content-Type","").startswith("application/json") and data else data

    def count(self):
        return self.request("GET","/api/stats",200)["total_count"]

    def receipts(self):
        uri=(self.lib/"math_question_bank.db").as_uri()+"?mode=ro"
        with closing(sqlite3.connect(uri,uri=True)) as db:
            return dict(db.execute("select archive_sha256, question_count from library_import_receipts"))

    def task(self, id, target):
        def state():
            data=self.request("GET",f"{BASE}/tasks/{id}",200)
            if data["status"] in {"completed","failed","unknown","awaiting_confirmation"}:
                assert data["status"]==target, data
                return data
        return wait(state, 90)

    def send_file(self, path, archive, fields, status, chunked):
        headers={"Content-Type":CTYPE}
        if not chunked:
            headers["Content-Length"]=str(len(FILE) + archive.stat().st_size + sum(map(len,fields)) + len(END))
        return self.request("POST",path,status,stream(archive,fields),headers,chunked)

    def objects(self):
        directory = self.lib / ".system_generated/native-transfer-receiving"
        return list(directory.iterdir()) if directory.exists() else []

    def interrupted(self, archive=None):
        ident=str(uuid.uuid4())
        headers=(f"POST {TASK} HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\n"
                 f"X-Local-Token: {self.token}\r\nContent-Type: {CTYPE}\r\n"
                 "Transfer-Encoding: chunked\r\n\r\n").encode()
        count=self.count()
        receipts=self.receipts()
        with closing(socket.create_connection(("127.0.0.1",self.port),timeout=8)) as sock:
            sock.sendall(headers)
            def write(data):
                sock.sendall(f"{len(data):x}\r\n".encode()+data+b"\r\n")
            if archive:
                # Multer sees the closing delimiter but HTTP does NOT see its
                # terminal chunk. These complete-looking forms cannot commit.
                for buf in stream(archive,[field("client_request_id",ident)]):
                    write(buf)
                minimum=archive.stat().st_size
            else:
                write(FILE)
                for _ in range(48):
                    write(b"z"*(64*1024))
                minimum=2*MIB
            wait(lambda: any(p.stat().st_size>=minimum for p in self.objects() if p.exists()))
            sock.shutdown(socket.SHUT_RDWR)
        wait(lambda: not self.objects())
        self.request("GET",f"{BASE}/tasks/{ident}",404)
        assert not (self.lib/".system_generated/native-transfer"/ident).exists()
        assert self.count()==count and self.receipts()==receipts


def run(cli):
    shelf=ROOT/".system_generated/native-validation"
    shelf.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="p10-stream-share-",dir=shelf) as d:
        root=Path(d)
        fixture=root/"合成流式题库"
        fixture.mkdir()
        (fixture/".mathbank-native-library").write_bytes(b"mathbank-native-library-v1\n")
        frozen=shutil.copy2(cli,root/"mathbank-frozen-fixture.exe")
        # The running executable is a fixed copy from this invocation,
        # separately fingerprinted so a concurrent development build can't swap it.
        with open(frozen,"rb") as file:
            executable=hashlib.file_digest(file,"sha256").hexdigest()
        env={k:v for k,v in os.environ.items() if k.upper() in {"SYSTEMROOT","WINDIR","TEMP","TMP"}}
        sysroot=Path(env.get("SystemRoot",r"C:\Windows"))
        env["PATH"]=os.pathsep.join(map(str,[sysroot/"System32",sysroot]))
        with closing(socket.socket()) as sock:
            sock.bind(("127.0.0.1",0))
            port=sock.getsockname()[1]
        proc=subprocess.Popen([frozen,"serve",str(fixture),"--port",str(port)],cwd=root,
                              env=env,stdout=subprocess.DEVNULL)
        web=Web(port,fixture)
        try:
            def ready():
                if proc.poll() is not None:
                    raise AssertionError("isolated native server exited")
                try:
                    return web.request("GET","/healthz",200)
                except OSError:
                    return None
            wait(ready)
            html=web.request("GET","/",200)
            web.token=re.search(rb'"__localToken":"([^"]+)"',html).group(1).decode()
            saved=web.request("POST","/api/questions",200,{"content":"合成题 $a+b$","question_type":"detailed_answer",
                "answer_markdown":"原解析 $1+2=3$","difficulty":"normal","expected_version_code":"A"})
            q=saved["question"]["id"]
            export=str(uuid.uuid4())
            web.request("POST",BASE+"/tasks/export",202,{"client_request_id":export,"question_ids":[q]})
            web.task(export,"completed")
            small=root/"frozen-source.zip"
            small.write_bytes(web.request("GET",f"{BASE}/tasks/{export}/download",200))
            large=root/"large-valid.zip"
            digest=padded_archive(small,large)
            assert web.count()==1
            before={p.name for p in (fixture/".system_generated/native-transfer").iterdir()}
            for path in (SYNC,TASK):
                web.request("POST",path,413,headers={"Content-Type":CTYPE,"Content-Length":str(513*MIB+1)})
                web.request("POST",path,400,FILE+b"bad"+field("unknown_field","unsupported")+END,
                            {"Content-Type":CTYPE})
            bighead=(b"x"*(64*1024) for _ in range(22))
            web.request("POST",TASK,413,bighead,{"Content-Type":CTYPE},chunked=True)
            web.interrupted()
            web.interrupted(small)
            after={p.name for p in (fixture/".system_generated/native-transfer").iterdir()}
            assert before==after and web.count()==1 and web.receipts()=={}
            result=web.send_file(SYNC,large,[],200,False)
            assert result["status"]=="success" and result["imported_count"]==1
            assert result["archive_sha256"]==digest and web.count()==2 and web.receipts()=={digest:1}
            assert web.objects()==[]
            task=str(uuid.uuid4())
            fields=[field("client_request_id",task)]
            web.send_file(TASK,small,fields,202,True)
            state=web.task(task,"completed")
            assert state["result"]["imported_count"]==1 and web.count()==3
            replay=web.send_file(TASK,small,fields,200,True)
            assert replay["task_id"]==task and replay["status"]=="completed" and web.count()==3
            other=str(uuid.uuid4())
            bad_digest=[field("client_request_id",other),field("confirm_repeat_sha256","0"*64)]
            web.send_file(TASK,small,bad_digest,400,True)
            web.request("GET",f"{BASE}/tasks/{other}",404)
            repeated=str(uuid.uuid4())
            response=web.send_file(TASK,small,[field("client_request_id",repeated)],202,True)
            assert response["task_id"]==repeated
            waiting=web.task(repeated,"awaiting_confirmation")
            small_digest=hashlib.sha256(small.read_bytes()).hexdigest()
            assert waiting["error"]["archive_sha256"]==small_digest
            assert web.count()==3
            web.request("POST",f"{BASE}/tasks/{repeated}/confirm-import",202)
            web.task(repeated,"completed")
            assert web.count()==4 and web.objects()==[] and web.receipts()=={digest:1,small_digest:1}
            for ident in (task,repeated):
                assert not (fixture/".system_generated/native-transfer"/ident/"library.zip").exists()
        finally:
            if proc.poll() is None:
                proc.terminate()
                proc.wait(10)
    print("Windows true Axum ZIP upload: 65MiB committed + SHA matched; chunked task, replays/confirmation, incomplete bodies and caps passed.")
    print("Fixed validation executable SHA-256:",executable)


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("cli",type=Path)
    args=parser.parse_args()
    if os.name!="nt":
        raise SystemExit("Run this Windows acceptance driver on Windows.")
    run(args.cli.resolve(strict=True))
