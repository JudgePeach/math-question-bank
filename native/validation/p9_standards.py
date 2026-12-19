"""Offline page/excerpt parity and explicit loopback-only second-stage review."""
import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import hashlib
import json
import os
import sqlite3
import subprocess
import tempfile
import threading
import uuid
from pathlib import Path

from .p9_selection import FROZEN, ROOT


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--probe",type=Path,default=ROOT/"native/target/debug/examples"/("p9_selection_route"+(".exe" if os.name=="nt" else "")))
    binary=str(p.parse_args().probe.resolve())
    lab=ROOT/".system_generated/native-validation";lab.mkdir(exist_ok=True,parents=True)
    run=Path(tempfile.mkdtemp(dir=lab,prefix="p9-standards-"))
    target=run/".system_generated/native-validation/p5-p9-standards";target.mkdir(parents=True)
    (target/".mathbank-lab").write_text(FROZEN,encoding="ascii")
    def send(which,data):
        return json.loads(subprocess.check_output([binary,str(target),*([which] if which else [])],
                    input=(json.dumps(data)+"\n").encode(),timeout=20))
    cat=send("catalog",{})
    assert cat["status"]==200,cat
    cat=cat["body"]
    raw=subprocess.check_output(["git","show",FROZEN+":mathbank/resources/paper_curriculum_standards.json"],cwd=ROOT)
    expected=json.loads(raw)
    assert cat["catalog_sha256"]==hashlib.sha256(raw).hexdigest()
    assert len(cat["entries"])==len(expected["entries"])==162
    for real,oracle in zip(cat["entries"],expected["entries"]):
        assert real=={k:oracle.get(k) for k in real}
        assert hashlib.sha256(real["text"].encode()).hexdigest()==real["text_sha256"]
    ref=next(e for e in cat["entries"] if e["kind"]=="content" and "集合" in e["topics"])
    db=target/"math_question_bank.db"
    with sqlite3.connect(db) as c:
        for i in range(1,7):
            c.execute("INSERT INTO questions(id,display_order,content,question_type,difficulty,image_paths,tags,source,answer_markdown,usage_count) VALUES(?,?,?,'single_choice','normal','[]','','私人合成来源','SECRET_ANSWER',0)",
                      (i,i,f"<!-- MathBank source attribution:\nPRIVATE_NOTE\n-->\n\n已知集合 A 含 {i} 个元素，求其子集个数。"))
    state={"mode":"valid"}
    logs=[];errors=[]
    class Mock(BaseHTTPRequestHandler):
        def log_message(self,*_):
            pass
        def do_POST(self):
            try:
                assert self.client_address[0]=="127.0.0.1" and self.headers["Authorization"]=="Bearer test-only"
                data=self.rfile.read(int(self.headers["Content-Length"])).decode()
                assert not any(s in data for s in ["SECRET_ANSWER","PRIVATE_NOTE","私人合成来源","data:image"])
                payload=json.loads(json.loads(data)["messages"][1]["content"])
                if "candidates" in payload:
                    ids=[x["id"] for x in payload["candidates"]][:2]
                    out={"selected_ids":ids};logs.append("selection")
                else:
                    rows=payload["selected"];refs=payload["teacher_selected_references"]
                    assert len(refs)==1 and refs[0]["id"]==ref["id"] and refs[0]["text"]==ref["text"]
                    assert [r["question_id"] for r in rows]==state["selected"]
                    assert all(set(r)=={"question_id","question_type","stem"} for r in rows)
                    items=[{"question_id":r["question_id"],"target":"核对本题的集合表示与子集关系。",
                            "evidence":r["stem"][:13],"sources":[{"reference_id":ref["id"],"quote":ref["text"][:13]}]} for r in rows]
                    mode=state["mode"];logs.append(mode)
                    if mode=="omitted":items=items[:1]
                    if mode=="claim":items[0]["target"]="根据单题表现，学生已经达到水平三"
                    if mode=="spoof_ref":items[0]["sources"][0]["reference_id"]="invented"
                    if mode=="wrong_stem":items[0]["evidence"]="不在任何题干的句子"
                    if mode=="wrong_quote":items[0]["sources"][0]["quote"]="不在本条选摘中的语句"
                    if mode=="wrong_id":items[0]["question_id"]=123456
                    if mode=="stale":
                        with sqlite3.connect(db) as c:c.execute("UPDATE questions SET content=content||' 已改' WHERE id=?",(rows[0]["question_id"],))
                    out={"alignments":items}
                body=json.dumps({"choices":[{"finish_reason":"stop","message":{"role":"assistant","content":json.dumps(out,ensure_ascii=False)}}]}).encode()
                self.send_response(200);self.send_header("Content-Type","application/json");self.send_header("Content-Length",str(len(body)));self.end_headers();self.wfile.write(body)
            except Exception as e:
                errors.append(repr(e));self.send_error(500)
    server=ThreadingHTTPServer(("127.0.0.1",0),Mock);thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    try:
        (target/".env").write_text("DEEPSEEK_API_KEY=test-only\nDEEPSEEK_API_BASE=http://127.0.0.1:"+str(server.server_port)+"/v1\nPREFER_PARSE_MODEL=deepseek-flash\n",encoding="utf8")
        first=str(uuid.uuid4())
        selection=send(None,{"expected_version_code":"A","limit":2,"prompt":"选两道集合题","reference_mode":"none","request_id":first,
                             "allow_send_candidate_text":True,"model":"deepseek-flash"})
        assert selection["status"]==200,selection
        assert selection["body"]["standards_review_available"]
        state["selected"]=[q["id"] for q in selection["body"]["data"]]
        def review(**mods):
            packet={"selection_task_id":first,"request_id":str(uuid.uuid4()),"allow_send_standards_review":True,
                    "reference_ids":[ref["id"]],"catalog_sha256":cat["catalog_sha256"],"model":"deepseek-flash",**mods}
            return send("review",packet),packet
        assert len(logs)==1
        for mods in [dict(allow_send_standards_review=False),dict(request_id=first),dict(selection_task_id=str(uuid.uuid4())),
                     dict(reference_ids=["bogus"]),dict(catalog_sha256="unbound"),dict(reference_ids=[]),
                     dict(reference_ids=[ref["id"]]*2),dict(selected_ids=state["selected"])]:
            r,_=review(**mods)
            assert r["status"]>=400 and len(logs)==1,(mods,r)
        for mode in ["valid","omitted","claim","spoof_ref","wrong_stem","wrong_quote","wrong_id"]:
            state["mode"]=mode
            r,req=review();assert r["status"]==200,(mode,r,errors)
            result=r["body"];assert result["selection_task_id"]==first and result["selection_ids"]==state["selected"]
            assert result["original_selection_unchanged"] and result["model_calls"]==1
            assert result["status"]==("success" if mode=="valid" else "review_required")
            assert len(result["alignments"])==(2 if mode=="valid" else 1)
            if mode!="valid":assert len(result["unmatched_ids"])==1
            for item in result["alignments"]:
                meta=item["references"][0]
                assert meta["pdf_pages"]==ref["pdf_pages"] and meta["book_pages"]==ref["book_pages"]
                assert meta["text_sha256"]==ref["text_sha256"] and meta["source_sha256"]==ref["source_sha256"]
                assert meta["quote"]==ref["text"][:13]
            n=len(logs);replay=send("review",req)
            assert replay["status"]==409 and len(logs)==n
        state["mode"]="stale"
        r,_=review();assert r["status"]==409 and not errors,(r,errors)
        n=len(logs);r,_=review();assert r["status"]==409 and len(logs)==n
        assert len(logs)==9 and logs.count("selection")==1
    finally:
        server.shutdown();server.server_close();thread.join()
    report={"frozen_bundle":FROZEN,"verified_entries":162,"local_only_catalog":True,"loopback_model_requests":len(logs),
            "real_requests":0,"preflight_rejections":8,"independent_stages":True,"advisories":logs[1:],"automatic_retries":0}
    (run/"standards-report.json").write_text(json.dumps(report,indent=2),encoding="utf8")
    print(run.name,json.dumps(report))


if __name__=="__main__":
    main()
