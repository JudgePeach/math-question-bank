"""Offline differential of six P0 sharing endpoints, frozen FastAPI vs real Axum.

Only disposable synthetic labs under this audit directory. The legacy
application is extracted by Git commit; no local DB, configuration, or uploads.
Replay never manufactures background task receipts or alters timestamps.
"""
import argparse
from contextlib import contextmanager
from hashlib import sha256
import http.client
import io
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from urllib.parse import urlencode
from uuid import uuid4
from zipfile import ZipFile

REV = "7522ac3aa20f3cfe58eec81697a5934f3568fe8a"
ROOT = next(path for path in Path(__file__).resolve().parents if (path / ".git").exists())
OUT = ROOT / ".system_generated/native-validation/p10-share-diff-draft"
BASE = "/api/library-transfer"
TERMINAL = ("completed", "failed", "unknown", "interrupted")
RANK = {"queued":0,"running":1,"committing":2,**dict.fromkeys(TERMINAL,3),"awaiting_confirmation":3}
NO_NET = r"""
import ipaddress
from pathlib import Path
import socket
import sys
def guard(fn):
    def checked(sock, address):
        if not isinstance(address, tuple) or not ipaddress.ip_address(address[0]).is_loopback:
            raise AssertionError("Frozen fixture may only use numeric loopback")
        return fn(sock,address)
    return checked
socket.socket.connect = guard(socket.socket.connect)
socket.socket.connect_ex = guard(socket.socket.connect_ex)
socket.socket.bind = guard(socket.socket.bind)
sys.path.insert(0, str(Path.cwd()))
import uvicorn
import main
uvicorn.run(main.app, host="127.0.0.1",port=int(sys.argv[1]),access_log=False,log_level="warning")
"""


def JSON(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()


def copied_source(root):
    raw = subprocess.check_output(["git", "archive", "--format=zip", REV, "main.py", "mathbank",
                                   "static", "templates", "scripts"], cwd=ROOT)
    with ZipFile(io.BytesIO(raw)) as z:
        for entry in z.infolist():
            part = PurePosixPath(entry.filename)
            assert not part.is_absolute() and ".." not in part.parts
            assert not {".env", "math_question_bank.db"} & set(part.parts)
            assert part.parts[:2] != ("static", "uploads") or entry.is_dir() or part.name == ".gitkeep"
            assert not ((entry.external_attr >> 16) & 0o170000 == 0o120000)
        z.extractall(root)


def child_env(native):
    env = {k: v for k, v in os.environ.items()
           if not k.upper().startswith(("MATHBANK_", "PYTHON", "NODE", "NPM"))
           and not any(w in k.upper() for w in ("_API_KEY", "_TOKEN", "_BASE_URL"))}
    if native:
        sysroot = Path(env.get("SystemRoot", r"C:\Windows"))
        env["PATH"] = os.pathsep.join(map(str, (sysroot / "System32", sysroot))) if os.name=="nt" else ""
    return env


class Side:
    def __init__(self, root, port, process):
        self.root, self.port, self.process = root, port, process
        self.token = None
        self.launch = None

    def request(self, method, url, data=None, media=None, raw=False, extra=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=20)
        try:
            headers = dict(extra or {})
            if method not in ("GET", "HEAD") and self.token:
                headers["X-Local-Token"] = self.token
            if data is not None:
                headers["Content-Type"] = media or "application/json"
                if isinstance(data, dict):
                    data = JSON(data)
            conn.request(method, url, body=data, headers=headers)
            response = conn.getresponse()
            blob = response.read(8 << 20)
            assert len(blob) < 8 << 20
            if raw:
                return response.status, blob
            ct = response.getheader("Content-Type","").split(";")[0]
            body = (json.loads(blob) if ct=="application/json" and blob else
                    blob.decode("utf-8", errors="replace") if blob else None)
            return dict(code=response.status, content_type=ct, body=body,
                        **{"cache_control":response.getheader("Cache-Control"),
                           "retry_after":response.getheader("Retry-After")})
        finally:
            conn.close()

    def select(self, method, suffix, data=None):
        return self.request(method, BASE + suffix, data)

    def wait(self, task, expected):
        seen = []
        for _ in range(160):
            state = self.select("GET", f"/tasks/{task}")
            body = state["body"]
            assert state["code"] == 200 and body["task_id"] == task, state
            label = (body["status"], body["stage"])
            if seen:
                assert RANK[label[0]] >= RANK[seen[-1][0]], (seen, label)
            if not seen or seen[-1]!=label:
                seen.append(label)
            if label[0] in expected:
                if label[0]=="completed":
                    assert label[1]=="completed"
                return state, seen
            assert label[0] in {"running","queued","committing"}, seen
            time.sleep(.06)
        raise AssertionError(f"task did not reach {expected}: {seen}")


@contextmanager
def boot(root, binary, temp, label):
    with socket.socket() as s:
        s.bind(("127.0.0.1",0))
        port=s.getsockname()[1]
    command = ([binary,"serve",root,"--port",str(port)] if binary else
               [sys.executable,"-I","-B","-X","utf8","-c",NO_NET,str(port)])
    with (temp / (label+".log")).open("w+b") as log:
        proc = subprocess.Popen(command,cwd=root,env=child_env(bool(binary)),stdout=log,stderr=log,
                                creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
        side=Side(root,port,proc)
        try:
            for _ in range(180):
                if proc.poll() is not None:
                    log.seek(0)
                    raise AssertionError(log.read().decode("utf-8","replace")[-4000:])
                try:
                    health=side.request("GET","/healthz")
                    if health["code"]==200 and health["body"]["ready"]:
                        break
                except OSError:
                    pass
                time.sleep(.1)
            else:
                raise AssertionError("isolated service not ready")
            side.launch=health["body"]["server_instance_id"]
            status, raw=side.request("GET","/",raw=True)
            assert status==200
            m=re.search(rb'(?:"__localToken":\s*"|window\.__localToken\s*=\s*")([A-Fa-f\d]+)"',raw)
            assert m, "legacy or Axum local token missing"
            side.token=m[1].decode()
            yield side
        finally:
            if proc.poll() is None:
                try:
                    side.request("POST","/api/shutdown",extra={"X-MathBank-Launch-ID":side.launch or ""})
                    proc.wait(timeout=8)
                except (OSError,subprocess.TimeoutExpired):
                    proc.terminate()
                    proc.wait(timeout=8)


def multipart(task, archive):
    boundary = "mathbank-isolated-fixed"
    body=(f'--{boundary}\r\nContent-Disposition: form-data; name="client_request_id"\r\n\r\n{task}\r\n'
          f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="frozen.zip"\r\n'
          'Content-Type: application/zip\r\n\r\n').encode()+archive+f'\r\n--{boundary}--\r\n'.encode()
    return body, "multipart/form-data; boundary="+boundary


def normalize(value, root, key=None):
    # Preserve all keys, discriminants, statuses, result members and headers.
    # Exact UUIDs are sent to both sides and transfer archive digests are literal.
    if key in ("created_at","updated_at"):
        assert type(value) in (int,float) and 0<value<=time.time()+3
        return "<timestamp>"
    if key=="stage_timings":
        assert isinstance(value, dict) and all(type(t) in (int,float) and t>=0 for t in value.values())
        return {stage:"<elapsed>" for stage in value}
    if key=="backup_path" and isinstance(value,str):
        path=Path(value)
        if path.is_absolute():
            # Redact only the individual temp root and timestamp suffix, not a
            # different directory/file format or a missing backup report.
            path = path.resolve().relative_to(root.resolve()).as_posix()
        path = re.sub(r"\d{8}[_T]?\d{6}(?:\d{6})?Z?", "<timestamp>", str(path))
        return re.sub(r"\b[a-f0-9]{32}\b", "<uuid>", path).replace("\\", "/")
    if isinstance(value,dict):
        return {k:normalize(v,root,k) for k,v in value.items()}
    if isinstance(value,list):
        return [normalize(v,root) for v in value]
    return value


def differences(a,b,path=""):
    if a==b:
        return []
    if isinstance(a,dict) and isinstance(b,dict):
        out=[]
        for key in sorted(a.keys()|b.keys()):
            loc=path + "." + key if path else key
            if key not in a:
                out.append(f"{loc}: only Axum")
            elif key not in b:
                out.append(f"{loc}: only frozen")
            else:
                out.extend(differences(a[key],b[key],loc))
        return out
    if isinstance(a,list) and isinstance(b,list) and len(a)==len(b):
        return [w for n,(x,y) in enumerate(zip(a,b)) for w in differences(x,y,f"{path}[{n}]")]
    return [f"{path}: {a!r} != {b!r}"]


def scenario(old, native):
    sides=(old,native)
    cases=[]
    trace={}
    def compare(name,method,suffix,data=None,pair=None):
        responses=pair or [s.select(method,suffix,data) for s in sides]
        if name not in {"seed"}:
            for side,item in zip(sides,responses):
                body=item["body"]
                if isinstance(body,dict) and "task_id" in body and "created_at" in body and "updated_at" in body:
                    assert body["created_at"]<=body["updated_at"], (name,body)
            a,b=[normalize(r,s.root) for s,r in zip(sides,responses)]
            cases.append(dict(name=name,method=method,path=suffix,frozen=a,axum=b,diff=differences(a,b)))
        return responses

    for label, content, source, point in [
        ("A","合成 $x_1$ 100%_","来源_甲","1136"),
        ("B","合成 $y$","来源乙","1015"),
        ("C","合成 $z$","来源_甲",None),
    ]:
        form={"content":content,"source":source,"question_type":"detailed_answer","difficulty":"normal",
              "answer_markdown":"禁止出现在分享预览的合成答案","review":"合成备注"}
        if point:
            form["knowledge_points"]=json.dumps([{"code":point,"role":"main","status":"confirmed"}])
        results=[s.request("POST","/api/questions",urlencode(form).encode(),
                           "application/x-www-form-urlencoded") for s in sides]
        assert all(r["code"]==200 for r in results), results
        assert len({r["body"]["question"]["id"] for r in results})==1,results
        if label=="A": first=results[0]["body"]["question"]["id"]
        if label=="C": last=results[0]["body"]["question"]["id"]

    for name,payload in (
        ("default",{}),("ordered_missing",{"question_ids":[last,999999,first],"page_size":2}),
        ("empty_selection",{"question_ids":[]}),("page_past_end",{"page":5,"page_size":1}),
        ("literal_wildcards",{"filters":{"search":"%_"}}),
        ("knowledge_points",{"filters":{"knowledge_point_codes":["1136"]}}),
        ("sources_order",{"filters":{"source_keywords":["来源_甲","来源乙"]},"page":2,"page_size":1}),
        ("bad_page",{"page":True}),("oversize_page",{"page_size":21}),
        ("mixed_filters",{"filters":{},"question_ids":[first]}),
        ("null_selection",{"question_ids":None}),("duplicate_selection",{"question_ids":[first,first]}),
        ("unknown_key",{"bad":True}),
    ):
        rr=compare("preview_"+name,"POST","/preview",payload)
        assert all("禁止出现在分享预览的合成答案" not in str(r["body"]) for r in rr)

    for name,payload in (
        ("default",{}),("literal_wildcards",{"filters":{"search":"%_"}}),
        ("literal_underscore",{"filters":{"source_keywords":["_"]}}),
        ("knowledge_any",{"filters":{"knowledge_point_codes":["1136","1015"]}}),
        ("knowledge_all",{"filters":{"knowledge_point_codes":["1136","1015"],"knowledge_point_mode":"all"}}),
        ("unknown_mode",{"filters":{"knowledge_point_mode":"bad"}}),
        ("unknown_filter",{"filters":{"fake":False}}),("unknown_key",{"question_ids":[first]}),
        ("empty_knowledge_code",{"filters":{"knowledge_point_codes":[""]}}),
    ):
        compare("select_"+name,"POST","/select-ids",payload)

    task=str(uuid4())
    first_payload={"client_request_id":task,"question_ids":[first,last]}
    rr=compare("export_accept","POST","/tasks/export",first_payload)
    assert all(r["code"]==202 and r["body"]["task_id"]==task and r["body"]["stage"]=="queued" for r in rr),rr
    states=[]
    for s,label in zip(sides,("frozen","axum")):
        final,trace[label+"_export"]=s.wait(task,{"completed"})
        assert final["body"]["result"]["question_count"]==2,final
        states.append(final)
    compare("export_completed","GET",f"/tasks/{task}",pair=states)
    compare("export_same_intent","POST","/tasks/export",first_payload)
    compare("export_reordered_members","POST","/tasks/export",{"question_ids":[first,last],"client_request_id":task})
    compare("export_changed_intent","POST","/tasks/export",{"client_request_id":task,"question_ids":[last]})
    compare("export_missing_id","POST","/tasks/export",{"question_ids":[first]})
    for case, bad in [
        ("no_ids",{"question_ids":[]}),
        ("boolean_id",{"question_ids":[True]}),
        ("invalid_keywords",{"source_keywords":["  "]}),
    ]:
        invalid = str(uuid4())
        reply = compare("export_"+case,"POST","/tasks/export",{"client_request_id":invalid,**bad})
        for side,response,key in zip(sides,reply,("frozen","axum")):
            if response["code"]==202:
                end,trace[key+"_invalid_export_"+case]=side.wait(invalid,{"failed"})
                assert end["body"]["error"], end
    compare("get_missing","GET",f"/tasks/{uuid4()}")
    compare("get_invalid","GET","/tasks/not-a-uuid")

    status,archive=old.request("GET",f"{BASE}/tasks/{task}/download",raw=True)
    assert status==200 and ZipFile(io.BytesIO(archive)).testzip() is None
    actual_digest=sha256(archive).hexdigest()

    def staged(task_id):
        payload,media=multipart(task_id,archive)
        return [s.request("POST",f"{BASE}/tasks/import",payload,media) for s in sides]

    # A real first import in each engine is the prerequisite. The same ZIP
    # bytes are submitted to both and again under different observed UUIDs.
    seed=str(uuid4())
    assert all(r["code"]==202 for r in staged(seed))
    for s in sides:
        assert s.wait(seed,{"completed"})[0]["body"]["result"]["imported_count"]==2

    for action in ("delete","confirm"):
        pending=str(uuid4())
        replies=staged(pending)
        assert [r["code"] for r in replies]==[409,202] or [r["code"] for r in replies]==[409,409], replies
        states=[]
        for s,key in zip(sides,("frozen","axum")):
            final,trace[key+"_"+action+"_staged"]=s.wait(pending,{"awaiting_confirmation"})
            assert final["body"]["error"]["archive_sha256"]==actual_digest,final
            states.append(final)
        compare(f"{action}_staged_view","GET",f"/tasks/{pending}",pair=states)
        suffix=f"/tasks/{pending}/confirm-import"
        if action=="delete":
            rr=compare("delete_live","DELETE",suffix)
            assert all(r["code"]==204 and r["body"] is None for r in rr),rr
            compare("get_after_delete","GET",f"/tasks/{pending}")
            compare("delete_replay","DELETE",suffix)
            compare("confirm_after_delete","POST",suffix)
            # No direct state mutation: upload the same proven package under the
            # cancelled UUID. Old Python may offer a fresh confirmation; Rust
            # must retain its tombstone and never reaccept that UUID.
            compare("reupload_cancelled_uuid","POST","/tasks/import",pair=staged(pending))
            views=compare("get_after_cancelled_uuid_reupload","GET",f"/tasks/{pending}")
            if views[1]["code"]==200:
                assert views[1]["body"]["status"]=="failed", views[1]
            else:
                assert views[1]["code"]==404, views[1]
            compare("delete_after_cancelled_uuid_reupload","DELETE",suffix)
        else:
            rr=compare("confirm_live","POST",suffix)
            assert all(r["code"]==202 for r in rr),rr
            states=[]
            for s,key in zip(sides,("frozen","axum")):
                final,trace[key+"_confirmed"]=s.wait(pending,{"completed"})
                assert final["body"]["result"]["imported_count"]==2,final
                states.append(final)
            compare("get_completed_import","GET",f"/tasks/{pending}",pair=states)
            compare("confirm_replay","POST",suffix)
            compare("delete_accepted","DELETE",suffix)
            # Any duplicate submission under the same task would append two
            # more. The same stable-ID list must remain exactly 3+2+2.
            final=compare("select_after_confirm","POST","/select-ids",{})
            assert all(r["body"]["total"]==7 for r in final),final
    unknown=str(uuid4())
    compare("delete_unknown","DELETE",f"/tasks/{unknown}/confirm-import")
    compare("confirm_unknown","POST",f"/tasks/{unknown}/confirm-import")
    return cases,trace


def candidate_contract(cases):
    """Stop on regressions without hiding the specifically documented differences."""
    by_name = {case["name"]:case for case in cases}
    assert len(by_name)==len(cases)
    for name in ("export_completed", "export_same_intent", "export_reordered_members"):
        axum=by_name[name]["axum"]
        assert axum["code"]==200
        state=axum["body"]
        assert state["result"]["download_url"]==f"{BASE}/tasks/{state['task_id']}/download"
    assert by_name["reupload_cancelled_uuid"]["axum"]["code"]==409
    assert by_name["get_after_cancelled_uuid_reupload"]["axum"]["code"]==404

    for case in cases:
        name=case["name"]
        for detail in case["diff"]:
            field=detail.split(": ",1)[0]
            if (field=="cache_control" and case["frozen"]["cache_control"] is None
                    and case["axum"]["cache_control"]=="no-store"):
                continue
            if name in {"export_completed","export_same_intent","export_reordered_members",
                        "get_completed_import","confirm_replay"}:
                if field in {"body.current","body.total"} or field.startswith("body.stage_timings."):
                    continue
            if name in {"get_completed_import","confirm_replay"} and field=="body.result.backup_path":
                continue
            if name in {"reupload_cancelled_uuid","get_after_cancelled_uuid_reupload"}:
                # Old Python restages the cancelled ID; a Rust tombstone must
                # continue rejecting. Exact status invariants asserted above.
                continue
            raise AssertionError(f"unexpected candidate wire difference: {name}: {detail}")

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cli",type=Path,required=True)
    parser.add_argument("--strict",action="store_true",help="fail on any observed wire mismatch")
    parser.add_argument("--assert-candidate",action="store_true",help="allow only documented candidate differences")
    args=parser.parse_args()
    binary=args.cli.resolve(strict=True)
    OUT.mkdir(parents=True,exist_ok=True)
    assert OUT.resolve().is_relative_to(ROOT.resolve())
    with tempfile.TemporaryDirectory(prefix="lab-",dir=OUT,ignore_cleanup_errors=True) as directory:
        temp=Path(directory)
        legacy=temp/"legacy"
        legacy.mkdir()
        copied_source(legacy)
        lab=temp/"native"
        lab.mkdir(parents=True)
        (lab/".mathbank-native-library").write_bytes(b"mathbank-native-library-v1\n")
        (lab/".env").write_text("MATHBANK_HOST=127.0.0.1\n",encoding="ascii")
        cli=Path(shutil.copy2(binary,temp/binary.name))
        binary_hash=sha256(cli.read_bytes()).hexdigest()
        with boot(legacy,None,temp,"legacy") as old, boot(lab,cli,temp,"axum") as native:
            cases,trace=scenario(old,native)
    result={"reference_commit":REV,"native_binary_sha256":binary_hash,
            "witnesses":len(cases),"matches":sum(not c["diff"] for c in cases),
            "body_status_matches":sum(all(c["frozen"][k]==c["axum"][k] for k in ("code","body")) for c in cases),
            "cases":cases,"trace":trace}
    (OUT/"results.json").write_bytes(JSON(result))
    for case in cases:
        status="MATCH" if not case["diff"] else "DIFF "+str(len(case["diff"]))
        print(f"{case['name']:28} {case['frozen']['code']} / {case['axum']['code']}  {status}")
    if args.assert_candidate:
        candidate_contract(cases)
    if args.strict and any(x["diff"] for x in cases):
        return 1
    return 0


if __name__=="__main__":
    raise SystemExit(main())
