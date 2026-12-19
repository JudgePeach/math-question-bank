"""Compare six old routes over TCP with no external network or data."""
import argparse
import contextlib
import hashlib
import http.client
import io
import json
import os
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path
from PIL import Image

# Python only drives fixtures and imports the frozen server, never the Rust app.

ROOT=next(p for p in Path(__file__).resolve().parents if (p/"native/Cargo.toml").is_file())
LAB=ROOT/".system_generated/native-validation/p10-six-http-draft"
REV="7522ac3aa20f3cfe58eec81697a5934f3568fe8a"
PNG=io.BytesIO()
pic=Image.new("RGBA",(11,7),(45,70,250,200));pic.putpixel((2,4),(100,50,30,0));pic.save(PNG,format="PNG")
PNG=PNG.getvalue()
TIP={"version_code":" a ","compulsory":"必修第一册","chapter":"1. 集合与常用逻辑用语","knowledge":"","reference_section":" 原始参考文字 ","level":"chapter"}
def port():
    with socket.socket() as s:
        s.bind(("127.0.0.1",0))
        return s.getsockname()[1]
def clean_env():
    wanted={"SYSTEMROOT","WINDIR","TEMP","TMP","PATH","LOCALAPPDATA","APPDATA","USERPROFILE","USER","HOME"}
    return {**{k:v for k,v in os.environ.items() if k.upper() in wanted},"NO_PROXY":"127.0.0.1","PYTHONUTF8":"1","PYTHONDONTWRITEBYTECODE":"1"}
def call(p,method,path,body=None,ct=None,token=None,headers=None):
    merge=dict(headers or {})
    if isinstance(body,(dict,list)):
        body=json.dumps(body,ensure_ascii=False).encode();ct="application/json"
    if ct is not None:merge["Content-Type"]=ct
    if token:merge["X-Local-Token"]=token
    c=http.client.HTTPConnection("127.0.0.1",p,timeout=8)
    try:
        c.request(method,path,body,merge);r=c.getresponse();raw=r.read()
        media=r.getheader("content-type","").split(";")[0]
        return (r.status,media,json.loads(raw) if media=="application/json" and raw else raw,dict((k.lower(),v) for k,v in r.getheaders()))
    finally:c.close()
def multipart(files):
    boundary="mathbank-synthetic-http-validation"
    chunks=[]
    for field,name,body in files:
        line=f'--{boundary}\r\nContent-Disposition: form-data; name="{field}"'
        if name is not None:line+=f'; filename="{name}"\r\nContent-Type: application/octet-stream'
        chunks.extend([line.encode("utf8")+b"\r\n\r\n",body,b"\r\n"])
    return b"".join(chunks)+f"--{boundary}--\r\n".encode(),f"multipart/form-data; boundary={boundary}"
def ready(p,proc,log):
    for _ in range(200):
        if proc.poll() is not None:raise RuntimeError(log.read_text(encoding="utf8",errors="replace")[-4000:])
        try:
            r=call(p,"GET","/api/version")
            if r[0]==200:return r[2]
        except OSError:pass
        time.sleep(.12)
    raise TimeoutError(log)
def spawn(cmd,cwd,env,log):
    writer=log.open("wb")
    proc=subprocess.Popen(cmd,cwd=cwd,env=env,stdin=subprocess.DEVNULL,stdout=writer,stderr=subprocess.STDOUT)
    writer.close()
    return proc
def seed(root):
    with sqlite3.connect(root/"math_question_bank.db",timeout=15) as c:
        c.execute("PRAGMA foreign_keys=ON")
        # Explicit complete/incomplete labels and noise; no institutional copy.
        for i in range(1,20):
            c.execute("INSERT INTO questions(id,content,source,question_type,difficulty,display_order) VALUES(?,?,?,?,?,?)",
                (100+i,f"合成整卷题干({i})",f"2025年新高考一卷第{i}题","single_choice" if i<7 else "custom_type" if i<10 else "detailed_answer","normal" if i%2 else "合成难度",i))
        for i,label in enumerate(["2024年北京卷第3题","2024年北京卷第4题","2023年浙江卷第1题","2021年北京卷第1题","2025年全国一卷模拟第1题","2025年新高考二卷"]):
            c.execute("INSERT INTO questions(id,content,source,question_type,difficulty,display_order) VALUES(?,?,?,?,?,?)",
                (150+i,f"合成稀疏题干({i})",label,"single_choice",None,40+i))
        for code,name,origin,aliases in [("p10six:1","烧录合成原点","Erzählung",["Maße","相邻资料"]),("p10six:2","烧录另一点","合成标识",["测试别名"])]:
            c.execute("INSERT INTO knowledge_points(code,name,original_name,source,aliases) VALUES(?,?,?,'test',?)",(code,name,origin,json.dumps(aliases,ensure_ascii=False)))
        for i in [101,102,104,106,115,119,150]:
            c.execute("INSERT INTO question_knowledge_points(question_id,point_code,role,status,position) VALUES(?,?,'main','confirmed',0)",(i,"p10six:1"))
        c.execute("INSERT INTO question_knowledge_points(question_id,point_code,role,status,position) VALUES(105,'p10six:2','auxiliary','suggested',0)")
def files(root):
    directory=root/"static/uploads"
    return {p.relative_to(directory).as_posix():hashlib.sha256(p.read_bytes()).hexdigest() for p in directory.rglob("*") if p.is_file()}
def db_state(root):
    with sqlite3.connect(root/"math_question_bank.db") as c:
        new=c.execute("SELECT code,name,original_name,source,aliases FROM knowledge_points WHERE name LIKE '联测原创%' ORDER BY name").fetchall()
        paths=c.execute("SELECT p.name,c.version_code,c.compulsory,c.chapter,c.knowledge,c.reference_section,c.level FROM knowledge_point_curriculums c JOIN knowledge_points p ON c.point_code=p.code WHERE p.name LIKE '联测原创%' ORDER BY p.name,c.id").fetchall()
        counts=[c.execute(f"SELECT count(*) FROM {k}").fetchone()[0] for k in ["questions","question_knowledge_points","knowledge_points","knowledge_point_curriculums"]]
        return {"new":[(*r[1:4],json.loads(r[4])) for r in new],"paths":paths,"counts":counts,"foreign_key_errors":c.execute("PRAGMA foreign_key_check").fetchall()}
def derives(root):
    paths=[(p.name,hashlib.sha256(p.read_bytes()).hexdigest()) for p in (root/"data_backup").glob("*") if p.is_file()]
    return dict(paths)
def make_old(root):
    root.mkdir()
    with zipfile.ZipFile(io.BytesIO(subprocess.check_output(["git","archive","--format=zip",REV,"--","main.py","mathbank","static/index.html","templates"],cwd=ROOT))) as z:
        z.extractall(root)
    (root/"static/uploads").mkdir(parents=True)
def compare(cli,desktop,observe):
    run=Path(tempfile.mkdtemp(prefix="six-",dir=LAB));print(run.name,flush=True)
    old=run/"frozen";new=run/"native";make_old(old)
    # Preserve the exact tested PE even if a concurrent Cargo build overwrites its target.
    staged=run/"program";staged.mkdir()
    suffix=".exe" if os.name=="nt" else ""
    cli,desktop=[Path(shutil.copy2(p,staged/(role+suffix))) for p,role in [(cli,"native-cli"),(desktop,"desktop-initializer")]]
    native_env=clean_env()
    sysroot=Path(native_env.get("SYSTEMROOT",r"C:\Windows"));native_env["PATH"]=os.pathsep.join(str(p) for p in [sysroot/"System32",sysroot])
    subprocess.run([desktop,"--new-library",new,"--check"],env=native_env,cwd=run,capture_output=True,timeout=35,check=True)
    old_port,new_port=port(),port();assert old_port!=new_port
    fixed_launch="a1"*16
    oldenv=clean_env();oldenv["MATHBANK_LAUNCH_ID"]=fixed_launch
    # Nothing inside real user data and no provider settings. Full startup lets
    # us observe actual background export scheduling and middleware.
    legacy=spawn([sys.executable,"-B","-m","uvicorn","main:app","--host","127.0.0.1","--port",str(old_port)],old,oldenv,run/"old.log")
    native=spawn([cli,"serve",new,"--port",str(new_port)],run,native_env,run/"native.log")
    results={};differences=[]
    def match(name,old_result,new_result):
        results[name]={"old":old_result,"native":new_result}
        if old_result!=new_result:differences.append(name)
    try:
        v1=ready(old_port,legacy,run/"old.log");v2=ready(new_port,native,run/"native.log")
        p1=call(old_port,"GET","/")[2].decode();p2=call(new_port,"GET","/")[2].decode()
        tok1=re.search(r'window\.__localToken\s*=\s*"([0-9a-f]{32})"',p1).group(1)
        tok2=re.search(r'"__localToken"\s*:\s*"([0-9a-f]{32})"',p2).group(1)
        assert re.fullmatch("[0-9a-f]{32}",tok1) and re.fullmatch("[0-9a-f]{32}",tok2) and tok1!=tok2
        assert v1["server_instance_id"]==fixed_launch
        assert re.fullmatch("[0-9a-f]{32}",v2["server_instance_id"])
        for v,p in [(v1,old),(v2,new)]:
            expected_hash=hashlib.sha256(os.path.normcase(str(p.resolve())).encode()).hexdigest()
            if os.name!="nt":expected_hash=hashlib.sha256(str(p.resolve()).encode()).hexdigest()
            assert v["project_instance_id"]==expected_hash
        def request(side,method,path,body=None,ct=None,auth=True):
            return call([old_port,new_port][side],method,path,body,ct,[tok1,tok2][side] if auth else None)
        def pair(name,method,path,body=None,ct=None,auth=True):
            out=[request(i,method,path,body,ct,auth) for i in (0,1)]
            match(name,out[0][:3],out[1][:3])
            return out
        for mode,flag in [("loose",False),("git_marker",True)]:
            if flag:
                (old/".git").mkdir();(new/".git").mkdir()
            out=[request(i,"GET","/api/version") for i in (0,1)]
            for i,res in enumerate(out):
                assert res[2]["is_git_repo"]==flag and res[2]["server_instance_id"]==[v1,v2][i]["server_instance_id"]
                assert res[2]["current_version"]=="3.1.1"
            def norm(r):
                return r[:2]+({**r[2],"server_instance_id":"verified-run-id","project_instance_id":"verified-dir-hash"},)
            match("version_"+mode,*map(norm,out))
        pair("reference_empty","GET","/api/paper/reference-exams")
        for p in (old,new):seed(p)
        pair("reference_complete_partial","GET","/api/paper/reference-exams")
        before=[db_state(p) for p in (old,new)]
        for auth in [False,True,False]:
            t0=time.time(); raw=[request(i,"POST","/api/heartbeat",auth=auth) for i in (0,1)]
            for result in raw:
                assert isinstance(result[2]["timestamp"],float) and t0-0.15<=result[2]["timestamp"]<=time.time()+0.15
            def hb(r):return r[:2]+({**r[2],"timestamp":"float-in-wall-clock-window"},)
            match("heartbeat_"+str(auth)+str(len(results)),*map(hb,raw))
        pair("knowledge_requires_token","POST","/api/knowledge-points",{"name":"联测原创未授权"},auth=False)
        # Determine a real chapter from the exact frozen fixture's A bundle.
        cur=json.loads((old/"mathbank/resources/curriculums/A.json").read_text(encoding="utf8"))
        comp=next(iter(cur));ch=next(iter(cur[comp]));section=cur[comp][ch][0];chapter={**TIP,"compulsory":comp,"chapter":ch}
        granted=[
            {"name":" 联测原创第一点 ","aliases":[" 入口别名 ","第二个别名"],"curriculum_paths":[chapter],"expected_version_code":" a "},
            {"name":"联测原创第二点","paths":[{**chapter,"knowledge":section,"level":"leaf"}]},
            {"name":"联测原创第三点","unused":"old ignored keys","curriculum_paths":[{**chapter,"reference_section":""}]},
        ]
        derives_before=[derives(p) for p in (old,new)]
        for i,payload in enumerate(granted):
            both=[request(j,"POST","/api/knowledge-points",payload) for j in (0,1)]
            def point(r):
                if r[0]!=200:return r[:3]
                code=r[2]["code"];assert re.fullmatch(r"local:[0-9a-f]{32}",code)
                return r[:2]+({**r[2],"code":f"new-point-{i}"},)
            match(f"knowledge_create_{i}",*map(point,both))
        refused={
            "bad_body":[], "wrong_version":{"name":"联测原创禁止","expected_version_code":"B"},
            "missing_name":{}, "blank_name":{"name":" "},"too_long_name":{"name":"x"*201},"aliases_type":{"name":"联测原创禁止","aliases":"bad"},
            "alias_type":{"name":"联测原创禁止","aliases":[123]},"repeat_alias":{"name":"联测原创禁止","aliases":["x"," x "]},
            "ambiguous_existing":{"name":"联测原创禁止","aliases":["测试别名"]},"unicode_fold":{"name":"联测原创禁止","aliases":["MASSE"]},
            "paths_shape":{"name":"联测原创禁止","paths":"bad"}, "wrong_level":{"name":"联测原创禁止","paths":[{**chapter,"level":"missing"}]},
            "wrong_section":{"name":"联测原创禁止","paths":[{**chapter,"knowledge":"没有的小节","level":"leaf"}]},
            "wrong_chapter":{"name":"联测原创禁止","paths":[{**chapter,"chapter":"不存在"}]},
            "wrong_reference_type":{"name":"联测原创禁止","paths":[{**chapter,"reference_section":1}]},
            "repeat_path":{"name":"联测原创禁止","paths":[chapter,chapter]},
        }
        for name,payload in refused.items():pair("knowledge_"+name,"POST","/api/knowledge-points",payload)
        states=[db_state(p) for p in (old,new)]
        # Catalogue boot may differ; compare exact new rows and count deltas,
        # with separate foreign-key readback proving rejected writes left no row.
        for j,r in enumerate(states):r["counts"]=[n-o for n,o in zip(r["counts"],before[j]["counts"])]
        match("knowledge_database",*states)
        time.sleep(.4)
        def derived_summary(p, prior):
            manifest=derives(p)
            return sorted(k for k,value in manifest.items() if prior.get(k)!=value)
        match("derived_files",*[derived_summary(p,derives_before[j]) for j,p in enumerate([old,new])])
        for p in [old,new]:
            derived=p/"data_backup/questions_backup.json"
            if derived.is_file():
                records=json.loads(derived.read_text(encoding="utf8"))
                assert len(records)==25
                assert {"id","content"}<=set(records[0]) and "合成整卷题干" in records[0]["content"]
        images_cases=[
            ("upload_normal","/api/upload",[("file","原图.css",PNG)]),
            ("upload_requires_token","/api/upload",[("file","未授权.png",PNG)]),
            ("upload_last_matching","/api/upload",[("file","首个.png",PNG),("file","终稿.png",PNG)]),
            ("upload_ignores_other","/api/upload",[("extra","另外.png",PNG),("file","指定.png",PNG)]),
            ("upload_absent","/api/upload",[("anything","忽略.png",PNG)]),
            ("upload_plain_field","/api/upload",[("file",None,b"hello")]),
            ("upload_invalid","/api/upload",[("file","损坏.png",b"not a raster")]),
            ("upload_empty","/api/upload",[("file","空.png",b"")]),
            ("batch_normal","/api/upload/batch",[("files","Windows\\题干.fake",PNG),("files","unix/解析.png",PNG)]),
            ("batch_ignores_other","/api/upload/batch",[("extra","忽略.png",PNG),("files","有效.png",PNG)]),
            ("batch_names_trim","/api/upload/batch",[("files","  题干.PNG ",PNG)]),
            ("batch_unicode_fold","/api/upload/batch",[("files","Maße.png",PNG),("files","MASSE.png",PNG)]),
            ("batch_duplicate","/api/upload/batch",[("files","题目.png",PNG),("files","题目.png",PNG)]),
            ("batch_normalized_bad","/api/upload/batch",[("files","好.png",PNG),("files","坏.png",b"bad")]),
            ("batch_missing","/api/upload/batch",[("file","误用了单数.png",PNG)]),
            ("batch_count","/api/upload/batch",[("files",f"小图{i}.png",PNG) for i in range(21)]),
        ]
        for label,uri,parts in images_cases:
            data,ct=multipart(parts)
            fs0=[files(p) for p in [old,new]]; values=[]
            for i in (0,1):
                res=request(i,"POST",uri,data,ct,auth="requires_token" not in label)
                fs1=files([old,new][i]);added=set(fs1)-set(fs0[i])
                st,media,body,_=res
                count=len(added); fingerprints=[]
                if st==200:
                    entries=body.get("mapping") or {body["filename"]:body["file_path"]}
                    normalized={}
                    for name,path in entries.items():
                        assert re.fullmatch(r"/static/uploads/[0-9a-f]{32}\.png",path)
                        leaf=path.rsplit("/",1)[1];assert leaf in added
                        got=request(i,"GET",path,auth=False)
                        assert got[0]==200 and got[1]=="image/png"
                        with Image.open(io.BytesIO(got[2])) as actual:
                            actual.load(); assert actual.format=="PNG" and actual.size==(11,7)
                            pix=actual.convert("RGBA").tobytes()
                            assert pix==pic.tobytes()
                            fingerprints.append((name,hashlib.sha256(pix).hexdigest()))
                        normalized[name]="/static/uploads/<verified-uuid>.png"
                    body={**body,**({"mapping":normalized} if "mapping" in body else {"file_path":next(iter(normalized.values()))})}
                    assert count==len(entries)
                elif count:results[label+"_non_atomic"]=repr(added)
                values.append((st,media,body,count,sorted(fingerprints)))
            match(label,*values)
        # Lossless PNG re-encoding need not emit identical compression or
        # removal of different ancillary metadata; exact decoded RGBA verified.
    finally:
        for s,i,p in [(legacy,0,old_port),(native,1,new_port)]:
            if s.poll() is None:
                with contextlib.suppress(Exception):
                    reply=(v1 if i==0 else v2)
                    call(p,"POST","/api/shutdown",token=(tok1 if i==0 else tok2),headers={"X-Mathbank-Launch-Id":reply["server_instance_id"]})
                    s.wait(timeout=4)
                if s.poll() is None:s.terminate();s.wait(timeout=6)
    summary={"revision":REV,"native_binary_sha256":hashlib.sha256(cli.read_bytes()).hexdigest(),"compared":len(results),"differences":differences,"results":results}
    (run/"summary.json").write_text(json.dumps(summary,ensure_ascii=False,indent=2,default=lambda b: b[:512].decode("utf8","replace") if isinstance(b,bytes) else str(b)),encoding="utf8")
    print(f"{len(results)} cases, {len(differences)} differences",flush=True)
    for k in differences:print(k,str(results[k])[:450],flush=True)
    if differences and not observe:raise SystemExit(1)
if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--cli",type=Path,required=True)
    p.add_argument("--desktop",type=Path,required=True)
    p.add_argument("--observe",action="store_true")
    a=p.parse_args();compare(a.cli.resolve(),a.desktop.resolve(),a.observe)
