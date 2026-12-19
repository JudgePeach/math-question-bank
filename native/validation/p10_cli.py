"""Frozen source process versus a standalone native CLI on a synthetic bank."""
import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import struct
import sys
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[2]
REVISION = "7522ac3aa20f3cfe58eec81697a5934f3568fe8a"

FIXTURE = r"""
import base64, json, sqlite3
from pathlib import Path
from mathbank.database import Base, Question, KnowledgePoint, QuestionKnowledgePoint, SessionLocal, engine
from mathbank.paths import DATABASE_FILE

Base.metadata.create_all(engine)
db=SessionLocal()
p=KnowledgePoint(code="p10:synth",name="函数单调性",original_name="单调函数",source="synthetic")
p.aliases=["辨别递增"]
db.add(p)
for i in range(1,242):
    kind="custom_proof" if i%11==0 else "detailed_answer" if i%2 else "single_choice"
    diff="custom_level" if i%13==0 else "normal" if i%3 else "challenge"
    q=Question(id=i,display_order=242-i,content=f"合成题 {i}: 求函数 $f(x)=x^2$，给定区间证明。平行四边形▱，100%_。"
                 + (" ![图](/static/uploads/stem.png)" if i==1 else ""),
               source="合成题集甲" if i%3 else "合成题集乙", tags="删选" if i%19==0 else "统一",
               category_compulsory="必修一",category_chapter="第三章",category_knowledge="3.2",
               question_type=kind,difficulty=diff,answer_markdown="答案含换元" + (" ![解](/static/uploads/answer.png)" if i==1 else ""),
               review="教师评析，需核对",association_group_id="linked" if i in (1,3,5) else "")
    q.image_paths = ["/static/uploads/stem.png","/static/uploads/missing.png"] if i==1 else []
    db.add(q)
db.flush()
db.add_all([QuestionKnowledgePoint(question_id=i,point_code="p10:synth",role="main",status="confirmed",
    evidence=json.dumps({"excerpt":"给定区间证明"}),origin=json.dumps({"synthetic":True})) for i in (1,2,11)])
db.commit()
db.close()
engine.dispose()
with sqlite3.connect(DATABASE_FILE) as c:
    c.execute("PRAGMA user_version=16")
upload=Path("static/uploads");upload.mkdir(exist_ok=True,parents=True)
png=base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+a1ZkAAAAASUVORK5CYII=")
for n in ["stem","answer"]:
    (upload/(n+".png")).write_bytes(png)
"""

OK = [
    [], ["-q","函数","-n","2"], ["-q函数","-n2"], ["-an2","-q=函数"], ["--que","函数","--lim=2"],
    ["--format=json"],
    ["--format=json","-q","函数","--query","▱","-n","2","--limit=3"],
    ["--format=json","--ids","1,3","--ids","999","--profile","evidence"],
    ["--format=json","--seq-nums","#241","--seq-nums","239,#999"],
    ["--format=json","--ids","00001","--profile","candidate","--no-seq-num"],
    ["--ids","1,19,999","--no-seq-num"], ["--assets","--seq-nums","241","--format","json"],
    ["--assets","--ids","1,2,999"], ["--assets","--ids","1","--format","json","--no-seq-num"],
    ["--capabilities","--format","json"], ["--capabilities"], ["--catalog","-q","辨别递增"],
    ["--catalog","--knowledge-query","#p10:synth","--format","json","--version-code","a"],
    ["--catalog","--format=json","--page","2147483648","-n","1"],
    ["--format=json","--knowledge-point","p10:synth","--knowledge-mode","all","--knowledge-role","all",
     "--compulsory","必修一","--chapter","第三章","--knowledge","3.2","--profile","evidence"],
    ["--format=json","--source","集乙","-t","custom_proof","-d","custom_level","-n","3","--sort","asc"],
    ["--include","content= 100%_ ","--include","answer_markdown=换元",
     "--exclude","tags=删选","--exclude","missing.png","--format","json","-n","2"],
    ["--format=json","-r1","--limit=-1","-a"], ["--format=json","-n","-1"],
    ["--format=json","-n","113","--page","2"], ["--format=json","-n","113","--page","9999999999"],
    ["--format=json","--page","9999999999","-n","9"], ["--format=json","-q","不存在的题干"],
    ["--format=json","-q","1"], ["--format=json","-n","３","--page","２"],
    ["--format=json","--assets","--ids","1","--page","1","--sort=desc","--source="],
    ["--format=json","--capabilities","--page","1","--sort=desc","--source="],
]
INVALID = [
    (["--"],"ArgumentError"), (["--bogus"],"ArgumentError"), (["--sort","bogus"],"ArgumentError"),
    (["--type","--source","甲"],"ArgumentError"), (["--page","bogus"],"ArgumentError"),
    (["--profile","bogus"],"ArgumentError"), (["--knowledge-role","auxiliary"],"ArgumentError"),
    (["--knowledge-po"],"ArgumentError"), (["--knowledge","--source"],"ArgumentError"),
    (["--format","unrecognized"],"ArgumentError"), (["--ids","1","--seq-nums","2"],"ArgumentError"),
    (["--catalog","--assets"],"ArgumentError"), (["--capabilities=1"],"ArgumentError"),
    (["--ids","1,1"],"ValueError"), (["--ids","1,+2"],"ValueError"),
    (["--ids","0"],"ValueError"), (["--ids","9999999999999999999"],"ValueError"),
    (["--ids","1","-q","x"],"ValueError"), (["-a","--profile","candidate"],"ValueError"),
    (["-n","-1","--page","2"],"ValueError"), (["--assets"],"ValueError"),
    (["--catalog","--include","甲"],"ValueError"), (["--include","id=1"],"ValueError"),
    (["--include","content=" + "字"*65],"ValueError"), (["--page","0"],"ValueError"),
    (["--related-to","-1"],"ValueError"),(["--related-to","9223372036854775808"],"ValueError"), (["--capabilities","--limit","5"],"ValueError"),
    (["--catalog","-n","101"],"ValueError"), (["--version-code","invalid"],"ValueError"),
]

def execute(args, *, cwd, env):
    p=subprocess.run(args,cwd=cwd,env=env,encoding="utf-8",capture_output=True,timeout=70)
    return p.returncode,p.stdout,p.stderr


def snapshot(bank):
    return {p.name:hashlib.sha256(p.read_bytes()).hexdigest()
            for p in bank.glob("math_question_bank.db*") if p.is_file()}


def windows_imports(path):
    """Inspect the PE import table of the staged Windows executable."""
    b=path.read_bytes()
    if b[:2]!=b"MZ":
        return []
    def u16(pos):
        return struct.unpack_from("<H",b,pos)[0]
    def u32(pos):
        return struct.unpack_from("<I",b,pos)[0]
    header=u32(0x3c)
    assert b[header:header+4]==b"PE\0\0"
    nt=header+24
    directory={0x10b:96,0x20b:112}[u16(nt)]
    import_rva=u32(nt+directory+8)
    sections=nt+u16(header+20)
    def offset(rva):
        for i in range(u16(header+6)):
            section=sections+i*40
            va=u32(section+12)
            size=u32(section+16)
            if va<=rva<va+size:
                return u32(section+20)+rva-va
        raise AssertionError(f"Import RVA {rva:#x} was outside the PE image")
    if import_rva==0:
        return []
    pos=offset(import_rva)
    found=[]
    while any(b[pos:pos+20]):
        at=offset(u32(pos+12))
        found.append(b[at:b.index(0,at)].decode("ascii"))
        pos+=20
    assert found
    return sorted(found,key=str.casefold)


def run(binary, *, strict):
    lab=ROOT/".system_generated/native-validation";lab.mkdir(parents=True,exist_ok=True)
    record=Path(tempfile.mkdtemp(prefix="p10-cli-",dir=lab))
    bank=record/"冻结源码 合成题库";bank.mkdir()
    with zipfile.ZipFile(io.BytesIO(subprocess.check_output(
        ["git","archive","--format=zip",REVISION,"--","mathbank","scripts/search_questions.py"],cwd=ROOT))) as z:
        z.extractall(bank)
    fixture_env={k:v for k,v in os.environ.items() if not k.upper().startswith(
        ("MATHBANK_","PYTHON","OPENAI_","ANTHROPIC_","PDF_OCR_"))}
    fixture_env["PYTHONUTF8"]="1"
    subprocess.run([sys.executable,"-B","-c",FIXTURE],cwd=bank,env=fixture_env,check=True)
    detached=record/"standalone";detached.mkdir()
    executable=detached/binary.name
    shutil.copy2(binary,executable)
    unrelated=record/"no-runtime";unrelated.mkdir()
    isolated_env={k:v for k,v in fixture_env.items() if k.upper() not in ("PATH","PYTHONUTF8")}
    isolated_env["PATH"]=str(unrelated)
    imports=windows_imports(executable) if os.name=="nt" else []
    assert all(not re.search(r"python|node\.dll",value,re.I) for value in imports),imports
    assert all("mupdf" not in n.lower() for n in imports), "For this standalone comparison, build the default CLI without the optional MuPDF feature."
    before=snapshot(bank)
    mismatch=[]
    def check(ok, case, left=None, right=None):
        if not ok:
            mismatch.append((case,left,right))
    def old(argv):
        return execute([sys.executable,"-B","-m","scripts.search_questions",*argv],cwd=bank,env=fixture_env)
    def new(argv, root=bank):
        return execute([executable,"search",root,*argv],cwd=unrelated,env=isolated_env)
    for args in OK:
        expected=old(args);actual=new(args)
        check(expected[0]==0 and actual[0]==0 and not actual[2],args,expected[0],actual[0])
        if expected[0]==actual[0]==0:
            if expected[1].startswith("{"):
                a,b=json.loads(expected[1]),json.loads(actual[1])
                if a!=b:
                    # Record the first divergent leaf, not the full output.
                    def difference(a,b,path=""):
                        if isinstance(a,dict) and isinstance(b,dict):
                            if set(a)!=set(b):
                                return path,sorted(a.keys()-b.keys()),sorted(b.keys()-a.keys())
                            return next((r for k in a if (r:=difference(a[k],b[k],path+"."+k))),None)
                        if isinstance(a,list) and isinstance(b,list):
                            if len(a)!=len(b):
                                return path,len(a),len(b)
                            return next((d for i,(left,right) in enumerate(zip(a,b)) if (d:=difference(left,right,path+f"[{i}]"))),None)
                        return None if a==b else (path,a,b)
                    check(False,args,difference(a,b))
            elif args==["--capabilities"]:
                prefix="## 题库读取能力\n\n"
                fence=chr(96)*3
                check(actual[1].startswith(prefix) and json.loads(actual[1].split(fence)[1][4:])==
                      json.loads(expected[1].split(fence)[1][4:]),args)
            else:
                if expected[1]!=actual[1]:
                    import difflib
                    check(False,args,"\n".join(list(difflib.unified_diff(expected[1].splitlines(),actual[1].splitlines()))[:12]))
    for args,kind in INVALID:
        expected=old(["--format=json",*args]);actual=new(["--format=json",*args])
        def shape(result):
            try:
                j=json.loads(result[1]);return result[0], j.get("status"),j.get("error",{}).get("type"),j.get("error",{}).get("message"),result[2]
            except ValueError:
                return result
        left,right=shape(expected),shape(actual)
        check(left[:3]==(2,"error",kind),["oracle",*args],left,None)
        check(left==right,["errors",*args],left,right)
    for args in (["--nope"],["-n","0"],["--assets"],["--version-code","invalid"]):
        exp=old(args);act=new(args)
        check(exp[0]==act[0]==2 and not act[1] and exp[2].splitlines()[-1].split(": error:",1)[-1]==
              act[2].splitlines()[-1].split(": error:",1)[-1],["human_error",*args],exp[2],act[2])
    for flags in (["-h"],["--help"]):
        expected=old(flags)
        for route in (["search",*flags],["search",bank,*flags]):
            actual=execute([executable,*route],cwd=unrelated,env=isolated_env)
            missing=sorted(set(re.findall(r"(?<![-\w])--[\w-]+",expected[1]))-set(re.findall(r"(?<![-\w])--[\w-]+",actual[1])))
            check(not missing and actual[0]==0 and not actual[2] and "只读" in actual[1],["help",flags],missing)
    for flags in (["--help"],[]):
        status,out,err=execute([executable,*flags],cwd=unrelated,env=isolated_env)
        check((status==0 and "search" in out and not err) if flags else status==2,["root help",*flags])
    help_code,help_out,help_err=execute([executable,"serve","--help"],cwd=unrelated,env=isolated_env)
    check(help_code==0 and "--port" in help_out and "回环" in help_out and not help_err,["serve help"])
    for invalid in (["--port","0"],["--port","65536"],["--port","abc"],["--port"],["--port","80","--port","82"]):
        code,out,err=execute([executable,"serve",bank,*invalid],cwd=unrelated,env=isolated_env)
        check(code==2 and not out and bool(err),["serve rejects",*invalid],code)
    empty=record/"没有数据库";empty.mkdir()
    status,out,err=new(["--format=json"],root=empty)
    check(status==2 and not err and '"FileNotFoundError"' in out,["missing_db"],status,(out,err))
    check(not (empty/"math_question_bank.db").exists(),["missing_db never created"])
    locked=record/"native-lock-fixture"
    locked.mkdir()
    command=[executable,"test-lock",locked]
    rejected=execute(command,cwd=unrelated,env=isolated_env)
    check(rejected[0]==2 and not (locked/".system_generated").exists(),["unmarked fixture untouched"])
    (locked/".native-lock-fixture").touch()
    with subprocess.Popen(command,cwd=unrelated,env=isolated_env,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE) as proc:
        try:
            first=json.loads(proc.stdout.readline())
            assert first["event"]=="lock_acquired"
            # Do not run a competing operation against the user's actual bank.
            busy=subprocess.run(command,input=b"",env=isolated_env,cwd=unrelated,capture_output=True,timeout=10)
            check(busy.returncode==3,["busy fixture return code"],3,busy.returncode)
            proc.stdin.write(b"\n");proc.stdin.flush()
            assert json.loads(proc.stdout.readline())["event"]=="lock_released"
            assert proc.wait(5)==0
        finally:
            if proc.poll() is None:
                proc.terminate()
    db_marker=locked/"math_question_bank.db"
    db_marker.write_bytes(b"synthetic existing-bank marker")
    guarded=execute(command,cwd=unrelated,env=isolated_env)
    check(guarded[0]==2 and db_marker.read_bytes()==b"synthetic existing-bank marker",["existing fixture database untouched"])

    check(snapshot(bank)==before,["fixture bytes unchanged"],before,snapshot(bank))
    report={"cases_success":len(OK),"cases_error":len(INVALID),"questions":241,"path_has_no_runtime":True,
            "win32_imports":imports,"source_revision":REVISION,"database_family_unchanged":snapshot(bank)==before,"mismatches":mismatch}
    (record/"cli-report.json").write_text(json.dumps(report,ensure_ascii=True,indent=2),encoding="utf-8")
    print(record.name, len(mismatch), "mismatches", f"on {len(OK)} successful + {len(INVALID)} JSON rejection cases", flush=True)
    for row in mismatch[:12]:
        print(json.dumps(row,ensure_ascii=True,default=str))
    if strict and mismatch:
        raise SystemExit(1)


if __name__=="__main__":
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--binary",type=Path,default=ROOT/"native/target/debug"/("mathbank.exe" if os.name=="nt" else "mathbank"))
    cli.add_argument("--observe",action="store_true",help="record divergences without failing")
    args=cli.parse_args()
    run(args.binary.resolve(),strict=not args.observe)
