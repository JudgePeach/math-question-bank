"""Live native paper selection against a loopback-only fake provider; no real keys.

Verifies candidate membership, complete stem and disclosure budgets, exact quotas,
lost-response non-replay, and edits during the provider wait on a synthetic lab.
"""
import argparse
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import tempfile
import threading
import uuid

from .p9_selection import ROOT, FROZEN


def synthetic(db):
    with sqlite3.connect(db) as c:
        for i in range(1,73):
            kind = "customA" if i%2 else "customB"
            image = '["/static/uploads/0123456789abcdef0123456789abcdef.png"]' if i in (67,68) else "[]"
            stem = ("<!-- MathBank source attribution:\nPRIVATE-SOURCE-MUST-NOT-LEAVE\n-->\n\n"
                    + f"合成文字题 {i}，第一问计算；第二问解释。end-{i}")
            if i == 70:
                stem = "太长" * 12500
            if i in (69,71):
                stem += "，见图。"
            c.execute("""INSERT INTO questions(id,display_order,content,question_type,difficulty,image_paths,
              tags,source,answer_markdown,review,usage_count) VALUES(?,?,?,?,?,?,?,?,?,?,0)""",
              (i,i,stem,kind,"normal",image,"元数据不应外发","PRIVATE-SOURCE-MUST-NOT-LEAVE","SECRET-ANSWER","SECRET-REVIEW"))


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--probe",type=Path,default=ROOT/"native/target/debug/examples"/("p9_selection_route"+(".exe" if os.name=="nt" else "")))
    args=p.parse_args()
    lab=ROOT/".system_generated/native-validation"
    lab.mkdir(exist_ok=True,parents=True)
    run=Path(tempfile.mkdtemp(dir=lab,prefix="p9-selection-ai-"))
    target=run/".system_generated/native-validation/p5-paper-review"
    target.mkdir(parents=True)
    (target/".mathbank-lab").write_text(FROZEN,encoding="ascii")
    probe=str(args.probe.resolve())
    subprocess.run([probe,str(target)],input=b"",check=True)
    db=target/"math_question_bank.db"
    synthetic(db)
    behavior={"mode":"ok"}
    calls=[]
    errors=[]

    class Mock(BaseHTTPRequestHandler):
        def log_message(self,*_):
            pass

        def do_POST(self):
            try:
                assert self.client_address[0]=="127.0.0.1" and self.path.endswith("/chat/completions")
                assert self.headers.get("Authorization")=="Bearer synthetic-loopback-only"
                raw=self.rfile.read(int(self.headers["Content-Length"])).decode("utf8")
                body=json.loads(raw)
                assert len(body["messages"])==2
                packet=json.loads(body["messages"][1]["content"])
                rows=packet["candidates"];limit=packet["requested"]
                assert 0<len(rows)<=36 and sum(len(r["stem"]) for r in rows)<=180000
                assert all(0<len(r["stem"])<=24000 and r["full_text_provided"] for r in rows)
                assert all(set(r)=={"id","question_type","stem","full_text_provided"} for r in rows)
                assert all(r["stem"].endswith("end-"+str(r["id"])) or "已改" in r["stem"] for r in rows)
                assert not any(x in raw for x in ("PRIVATE-SOURCE","SECRET-ANSWER","SECRET-REVIEW","元数据不应外发","/static/uploads/","data:image/"))
                assert not {67,68,69,70,71}.intersection(r["id"] for r in rows)
                assert body.get("stream",False) is False
                bytype={}
                for r in rows:
                    bytype.setdefault(r["question_type"],[]).append(r["id"])
                ids=[v for k,n in packet["type_counts"].items() for v in bytype[k][-n:]] if packet["type_counts"] else [r["id"] for r in rows][-limit:]
                assert len(ids)==limit
                mode=behavior["mode"]
                calls.append({"id_order":ids,"sent":len(rows),"mode":mode,"body_sha256":hashlib.sha256(raw.encode()).hexdigest()})
                if mode=="drop":
                    self.close_connection=True
                    return
                if mode=="stale":
                    with sqlite3.connect(db) as c:
                        c.execute("UPDATE questions SET content=content||' 已改' WHERE id=?",(ids[0],))
                if mode=="quota":
                    ids=bytype["customA"][:2]
                if mode=="duplicate":
                    ids=[ids[0]]*limit
                if mode=="unknown":
                    ids[0]=999999999
                if mode=="short":
                    ids=ids[:1]
                content="unrecognized output" if mode=="malformed" else json.dumps({"selected_ids":ids})
                response={"choices":[{"finish_reason":"stop","message":{"role":"assistant","content":content}}]}
                data=json.dumps(response).encode()
                self.send_response(200);self.send_header("Content-Type","application/json");self.send_header("Content-Length",str(len(data)));self.end_headers();self.wfile.write(data)
            except Exception as exc:
                errors.append(repr(exc))
                self.send_error(500)
    server=ThreadingHTTPServer(("127.0.0.1",0),Mock)
    thread=threading.Thread(target=server.serve_forever,daemon=True)
    thread.start()
    try:
        (target/".env").write_text("DEEPSEEK_API_KEY=synthetic-loopback-only\nDEEPSEEK_API_BASE=http://127.0.0.1:"+str(server.server_port)+"/v1\nPREFER_PARSE_MODEL=deepseek-flash\n",encoding="utf8")
        def post(**changes):
            req={"expected_version_code":"A","request_id":str(uuid.uuid4()),"allow_send_candidate_text":True,
                 "reference_mode":"none","prompt":"按相近主题组卷","type_counts":{"customA":1,"customB":1},"model":"deepseek-flash",**changes}
            reply=json.loads(subprocess.check_output([probe,str(target)],input=(json.dumps(req)+"\n").encode(),timeout=20))
            assert not errors,errors
            return reply,req
        r,ok=post()
        assert r["status"]==200,r
        result=r["body"]
        assert [q["id"] for q in result["data"]]==calls[0]["id_order"]
        assert result["selection_engine"]=="native_ai_text_only" and not result["fallback"]
        assert result["task_id"]==ok["request_id"]
        assert result["selection_reading"]["model_calls"]==1
        assert result["selection_reading"]["withheld"]["image_or_unrendered_geometry"]==4
        assert result["selection_reading"]["withheld"]["over_stem_limit"]==1
        for mode,expected in [("unknown",422),("malformed",422),("duplicate",422),("quota",422),("short",422),("stale",409),("drop",None)]:
            behavior["mode"]=mode;n=len(calls);r,req=post()
            assert len(calls)==n+1,(mode,len(calls))
            assert (r["status"]==expected if expected else r["status"]>=400), (mode,r)
            assert "data" not in r["body"]
            replay,_=post(**req)
            assert replay["status"]==409 and len(calls)==n+1, (mode,replay)
        n=len(calls)
        for change in [dict(allow_send_candidate_text=False),dict(request_id="invalid"),dict(expected_version_code="B"),dict(type_counts={"never":3})]:
            r,_=post(**change)
            assert r["status"]>=400 and len(calls)==n
        behavior["mode"]="ok"
        r,_=post(type_counts={"customA":15,"customB":15})
        assert r["status"]==200,r
        assert calls[-1]["sent"]==36 and len(r["body"]["data"])==30
    finally:
        server.shutdown();server.server_close();thread.join()
    report={"loopback_calls":len(calls),"real_calls":0,"cases":[c["mode"] for c in calls],
            "largest_complete_text_packet":max(c["sent"] for c in calls),"invalid_and_stale_selections_returned":0,
            "automatic_resends":0,"version":FROZEN}
    (run/"selection-ai-report.json").write_text(json.dumps(report,indent=2),encoding="utf8")
    print(run.name,json.dumps(report))


if __name__=="__main__":
    main()
