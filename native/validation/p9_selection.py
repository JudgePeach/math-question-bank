"""Exercise the opt-in offline planner through the actual native request dispatcher.

Read the same synthetic schema-16 rows with the Python planner from the frozen Git
tree. This checker never invokes the original paid/remote selection workflow.
"""
import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[2]
FROZEN = "7522ac3aa20f3cfe58eec81697a5934f3568fe8a"
TYPES = ["single_choice", "multi_choice", "fill_in_blank", "detailed_answer"]


def fixture(db):
    with sqlite3.connect(db) as c:
        c.execute("PRAGMA foreign_keys=ON")
        for code, name in [("p9a", "函数"), ("p9b", "空间几何"), ("p9c", "正弦定理"), ("p9d", "图形")]:
            c.execute("INSERT INTO knowledge_points(code,name,original_name,source) VALUES(?,?,?,'test')",
                      (code,name,name))
        for i in range(1, 511):
            typ = TYPES[(i-1)%4] if i <= 260 else "major" if i <= 404 else "custom_" + str(i%11)
            source = f"2025年新高考一卷第{i}题" if i<=19 else f"合成来源{i%5}"
            tag = "函数" if i%9==0 else "统计" if i%13==0 else ""
            stem = f"合成题 {i}，求值。" if i % 7 != 0 else f"数列 {i}，求和。"
            kind = i % 4
            if i in (65,69,73):  # Same stem & whitespace, then a distinct legacy diagram.
                stem = " 共同  题干 " if i == 65 else "<!-- MathBank source attribution:\n合成来源\n-->\n\n共同题干"
            figures = json.dumps(["/static/uploads/0123456789abcdef0123456789abcdef.png"] if i == 73 else [])
            c.execute("""INSERT INTO questions(id,display_order,content,question_type,difficulty,source,
                 category_compulsory,category_chapter,category_knowledge,tags,usage_count,image_paths,tikz_code,answer_markdown)
                 VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                      (i,511-i,stem,typ,"normal" if i%3 else "challenge",source,"必修一" if i%4 else "必修二",
                       "函数" if i%17==0 else "", "椭圆" if i%19==0 else "",tag,i%17,figures,"",f"答{i}"))
            if i%3==0:
                c.execute("""INSERT INTO question_knowledge_points(question_id,point_code,role,status,position)
                           VALUES(?,?,'main',?,0)""",(i,["p9a","p9b","p9c"][i//3%3], "confirmed" if i%2==0 else "suggested"))
            if i%4==0:
                c.execute("""INSERT INTO question_knowledge_points(question_id,point_code,role,status,position)
                           VALUES(?,'p9d','auxiliary','confirmed',1)""",(i,))


CASES = [
    {"prompt":"抽取五道函数单选题。"},
    {"prompt":"选十二道题，不要单选题、填空题", "exclude_ids":[504,506,508]},
    {"prompt":"六道复习题，选做过的旧题"},
    {"prompt":"三道数列题，不要重做旧题"},
    {"prompt":"二道单选，三道填空", "difficulty":"normal"},
    {"prompt":"共19道整卷", "reference_mode":"recent_gaokao","reference_key":"2025:national_1"},
    {"prompt":"5道解三角形题"},
    {"prompt":"函数与三角函数，抽取6道题"},
    {"prompt":"自定义题型配额", "type_counts":{"major":19,**{f"custom_{i}":1 for i in range(11)}}},
    {"prompt":"解答题", "compulsory":"必修一","difficulty":"normal","limit":6},
    {"prompt":"5道题","knowledge_point_codes":["p9a"],"knowledge_point_status":"confirmed"},
    {"prompt":"5道题", "knowledge_point_codes":["p9d"],"knowledge_point_role":"all"},
    {"prompt":"6道题", "search_rules":[{"field":"tags","operator":"exclude","keyword":"函数"}],"keyword":"数列"},
    {"prompt":"2道单选题","keyword":"共同","exclude_ids":[504]},
    {"prompt":"8道题","type_counts":{"missing":5,"multi_choice":3}},
    {"prompt":"抽取五道选择题，不要已抽过的旧题"},
    {"prompt":"抽取5道题","keyword":"这段文字在所有题干均不存在"},
]

ORACLE = r"""
import json,sys,re
from pathlib import Path
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from mathbank import paper_selection as s
from mathbank.database import Question
from mathbank.knowledge_points import apply_knowledge_point_filters
from mathbank.question_search import apply_question_search,apply_question_search_rules
from mathbank.paper_selection_ai import selection_summary
assert Path(s.__file__).resolve().is_relative_to(Path.cwd())
engine=create_engine("sqlite:///"+sys.argv[1])
db=sessionmaker(bind=engine)()
results=[]
for v in json.load(sys.stdin):
    req=s.parse_selection_request(v);prompt=v["prompt"]
    scope=[] if re.search(r"整卷|全卷|高考卷|仿真卷|其中",prompt) else req["topics"]
    q=db.query(Question)
    if req["question_type"]:q=q.filter(Question.question_type==req["question_type"])
    elif req["question_types"]:q=q.filter(Question.question_type.in_(req["question_types"]))
    if req["excluded_question_types"]:q=q.filter(~Question.question_type.in_(req["excluded_question_types"]))
    if v.get("difficulty"):q=q.filter(Question.difficulty==v["difficulty"])
    for k in ["compulsory","chapter","knowledge"]:
        if v.get(k):q=q.filter(getattr(Question,"category_"+k)==v[k])
    q=apply_knowledge_point_filters(q,v.get("knowledge_point_codes",[]),role_scope=v.get("knowledge_point_role","main"),status_scope=v.get("knowledge_point_status","all"))
    q=apply_question_search(q,v.get("keyword",""))
    q=apply_question_search_rules(q,v.get("search_rules",[]))
    refs=s.build_reference_context(db,"none" if v.get("reference_mode","none")=="none" else v.get("reference_key"))
    counts=req["type_counts"] or None
    if not counts and not req["question_type"] and not req["question_types"] and not scope and re.search(r"整卷|全卷|高考卷|仿真卷",prompt):
        full=next((v for v in refs["references"] if v["complete"] and v["question_count"]==req["limit"]),None)
        if full:counts=full["type_counts"]
    candidates=s.collect_candidates(q,limit=req["limit"],topics=scope,excluded_ids=req["excluded_ids"],review=req["review"],type_counts=counts)
    select=s.select_local_candidates(candidates,req["limit"],topics=scope,review=req["review"],type_counts=counts)
    results.append(dict(ids=[q.id for q in select],topics=req["topics"],summary=selection_summary(select,requested=req["limit"],candidate_count=len(candidates),type_counts=counts),reference=refs))
print(json.dumps(results))
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--probe",type=Path,default=ROOT / "native/target/debug/examples" / ("writer_probe" + (".exe" if os.name == "nt" else "")))
    args = parser.parse_args()
    lab = ROOT / ".system_generated/native-validation"
    lab.mkdir(parents=True, exist_ok=True)
    run = Path(tempfile.mkdtemp(dir=lab, prefix="p9-selection-"))
    isolated = run / ".system_generated/native-validation/p5-selection"
    isolated.mkdir(parents=True)
    (isolated / ".mathbank-lab").write_text(FROZEN,encoding="ascii")
    probe = str(args.probe.resolve())
    subprocess.run([probe, str(isolated)],input=b"",check=True)
    db = isolated / "math_question_bank.db"
    fixture(db)
    cases = [dict(reference_mode="none",**{}) | v for v in CASES]
    failures = [({"limit":True},400),({"limit":31},400),({"exclude_ids":[True]},400),({"type_counts":{"single_choice":-1}},400),
                ({"expected_version_code":"B"},409),({"unrecognized_scope":1},400),
                ({"include_sub_knowledge":True},400),({"reference_key":"unknown","reference_mode":"recent_gaokao"},400),
                ({"prompt":"只要函数，不要导数"},400)]
    def request(payload):
        return {"method":"POST","path":"/api/paper/local-select","body":payload}
    def checksum():
        with sqlite3.connect(f"{db.as_uri()}?mode=ro",uri=True) as c:
            h=hashlib.sha256()
            for line in c.iterdump():
                h.update(line.encode())
            return h.hexdigest()
    before=checksum()
    lines = b"".join((json.dumps(request(p),ensure_ascii=True)+"\n").encode() for p in cases+[v for v,_ in failures])
    native = [json.loads(line) for line in subprocess.check_output([probe,str(isolated)],input=lines).splitlines()]
    assert checksum()==before
    assert len(native)==len(cases)+len(failures)
    source=run/"source"
    with zipfile.ZipFile(io.BytesIO(subprocess.check_output(["git","archive","--format=zip",FROZEN,"--","mathbank"],cwd=ROOT))) as z:
        z.extractall(source)
    env={k:v for k,v in os.environ.items() if not k.upper().startswith(("PYTHON","MATHBANK_","OPENAI_","ANTHROPIC_","PDF_OCR_"))}
    env["PYTHONUTF8"]="1"
    oracle = json.loads(subprocess.check_output([sys.executable,"-B","-c",ORACLE,str(db)],input=json.dumps(cases).encode(),cwd=source,env=env))
    for i,(expected,reply) in enumerate(zip(oracle,native)):
        assert reply["status"]==200,(i,reply)
        r=reply["body"]; ids=[q["id"] for q in r["data"]]
        assert ids==expected["ids"],(i,ids,expected["ids"])
        assert [q["seq_num"] for q in r["data"]]==[511-i for i in ids],i
        assert r["selection_plan"]["topics"]==expected["topics"]
        actual=dict(r["selection_summary"]);actual.pop("type_shortfalls",None)
        assert actual==expected["summary"],(i,actual,expected["summary"])
        assert r["reference_profile"]==expected["reference"],i
        assert r["selection_reading"]["model_calls"]==0
        assert all(s["basis"]=="local_unreviewed" and not s["text_complete"] for s in r["selection_reading"]["selected"])
    for (v,code),r in zip(failures,native[len(cases):]):
        assert r["status"]==code,(v,r)
    report=dict(rows=510,success_comparisons=len(cases),rejected_cases=len(failures),db_unchanged=checksum()==before,model_calls=0,revision=FROZEN)
    (run/"selection-report.json").write_text(json.dumps(report,indent=2),encoding="utf-8")
    print(run.name,json.dumps(report))


if __name__=="__main__":
    main()
