"""Exercise the upstream picker on a copied native exe and a new synthetic library only."""
import argparse
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from urllib.request import urlopen
from .p10_pdf_window import wait, evaluate, command
from .p10_web import reserve_port
def run(binary):
    with tempfile.TemporaryDirectory(prefix="MathBank 知识点验收 ", ignore_cleanup_errors=True) as root:
        temp=Path(root)
        exe=Path(shutil.copy2(binary,temp/"MathBank-test.exe"))
        env={k:v for k,v in os.environ.items() if not k.startswith(("MATHBANK_","WEBVIEW2_")) and not k.upper().endswith(("_API_KEY","_TOKEN","_BASE_URL"))}
        port=reserve_port()
        env["WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS"]=f"--remote-debugging-port={port} --disable-background-networking"
        proc=subprocess.Popen([exe,"--new-library",temp/"synthetic"],cwd=temp,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        endpoint=None
        try:
            def target():
                with urlopen(f"http://127.0.0.1:{port}/json/list",timeout=1) as resp:
                    return next((x["webSocketDebuggerUrl"] for x in json.load(resp) if x["type"]=="page" and "tauri.localhost" in x["url"]),None)
            endpoint=wait(target)
            def ev(js):
                return evaluate(endpoint,js)
            def same(js):
                value=ev(js)
                assert value, (js,value)
                return value
            wait(lambda:ev("Boolean(window.MathBankClient?.desktop && window.activeCurriculumVersion==='A' && window.KnowledgePointState && typeof knowledgePointMatchesQuery==='function' && document.querySelector('#editKnowledgePointPicker .mb-kp-toggle'))"))
            assert ev("loadKnowledgePointCatalog().then(points=>points.length)") >= 632
            payload={
                "content":"已知等比数列的首项为 $2$，公比为 $3$，求通项和前五项和。",
                "question_type":"detailed_answer","difficulty":"easy_error","category_compulsory":"选修二",
                "category_chapter":"4. 数列","category_knowledge":"4.3 等比数列","tags":"合成知识点回归",
                "knowledge_points":json.dumps([dict(code="1796",role="main",status="suggested",
                    scope=["第(1)问"],origin="ai_classification",evidence_source="content",
                    evidence="求通项",reason="直接考查通项公式")],ensure_ascii=False)
            }
            ev("selectWorkspace('bank','题库管理');true")
            seeded=ev("""(async()=>{const f=new FormData();Object.entries(%s).forEach(([k,v])=>f.set(k,v));
                  const res=await fetch('/api/questions',{method:'POST',body:f});const r=await res.json();
                  if (!res.ok || !r.question) throw Error(JSON.stringify(r)); await loadQuestions();return r.question;})()"""%json.dumps(payload,ensure_ascii=False))
            qid=seeded["id"]
            wait(lambda:ev("!!document.querySelector('#questionsList [data-id=\"%d\"]')"%qid))
            ev("document.querySelector('#questionsList [data-id=\"%d\"]').click();true"%qid)
            wait(lambda:ev(f"EditorState.questionId==={qid}&&!questionDetailLoading"))
            before=ev("KnowledgePointState.snapshot()")
            same("!document.getElementById('editPointsFromPreview').disabled")
            ev("document.getElementById('editPointsFromPreview').click();true")
            wait(lambda:ev("Boolean(document.querySelector('#mb-kp-picker-edit')?.open && document.querySelector('#mb-kp-picker-edit .mb-kp-option'))"))
            same("document.getElementById('editorSection').dataset.panel==='classification'&&!isEditorModified()")
            ev("document.querySelector('#mb-kp-picker-edit .mb-kp-stem-toggle').click();true")
            wait(lambda:ev("Boolean(document.querySelector('#mb-kp-picker-edit .mb-kp-stem .katex'))"))
            ev("document.querySelector('#mb-kp-picker-edit .mb-kp-disclosure').click();true")
            same("document.querySelector('#mb-kp-picker-edit .mb-kp-list').innerText.includes('直接考查通项公式')")
            ev("document.querySelector('#mb-kp-picker-edit .mb-kp-remove').click();true")
            same("isEditorModified()&&!KnowledgePointState.snapshot().length")
            ev("document.querySelector('#mb-kp-picker-edit .mb-kp-undo').click();true")
            assert ev("KnowledgePointState.snapshot()") == before
            same("!isEditorModified()")
            def search(query):
                ev("""(()=>{const i=document.querySelector('#mb-kp-picker-edit input[type=search]');
                   i.value=%s;i.dispatchEvent(new Event('input',{bubbles:true}));return true})()"""%json.dumps(query,ensure_ascii=False))
            search("通项　 等比")
            hits=ev("[...document.querySelectorAll('#mb-kp-picker-edit .mb-kp-option')].map(b=>b.dataset.code)")
            assert "1796" in hits and "1797" in hits and "1803" not in hits, hits
            search("等比 前n项和公式")
            ev("""document.querySelector('#mb-kp-picker-edit input[type=search]').dispatchEvent(
              new KeyboardEvent('keydown',{key:'Enter',bubbles:true}));true""")
            assert ev("KnowledgePointState.snapshot().map(row=>row.code)")==["1796","1803"]
            command(endpoint,"Emulation.setDeviceMetricsOverride",{"width":375,"height":812,"deviceScaleFactor":1,"mobile":False})
            wait(lambda:ev("innerWidth===375"))
            ev("document.querySelector('#mb-kp-picker-edit .mb-kp-review').click();true")
            ev("""document.querySelector('#mb-kp-picker-edit [data-code="1796"].mb-kp-choice .mb-kp-role:nth-child(2)').click();true""")
            same("KnowledgePointState.snapshot()[0].role==='auxiliary' && document.documentElement.scrollWidth<=innerWidth+1")
            command(endpoint,"Emulation.clearDeviceMetricsOverride")
            wait(lambda:ev("innerWidth>740"))
            ev("document.querySelector('#mb-kp-picker-edit .mb-kp-done').click();true")
            same("isEditorModified() && document.activeElement.matches('#editKnowledgePointPicker .mb-kp-toggle')")
            assert len(ev(f"fetch('/api/questions/{qid}').then(r=>r.json())")["knowledge_points"])==1
            ev("document.getElementById('saveQuestionBtn').click();true")
            wait(lambda:ev("!isQuestionSaveInFlight()&&!isEditorModified()"))
            saved=ev(f"fetch('/api/questions/{qid}').then(r=>r.json())")
            points={point["code"]:point for point in saved["knowledge_points"]}
            assert points["1796"]=={**before[0],"role":"auxiliary"} and points["1803"]["role"]=="main", points
            assert saved["category_knowledge"]==payload["category_knowledge"] and saved["tags"]==payload["tags"]
            print("真实 WebView2：预览快捷入口、公式题干、依据、撤销、词序无关搜索、窄屏主辅切换和明确保存均通过。",flush=True)
            ev("""(()=>{selectWorkspace('import','导入中心');replaceParsedQuestions([1,2,3].map(i=>({
                content:'第'+i+'道合成测试',answer_markdown:'',question_type:'detailed_answer',
                difficulty:'normal',category_compulsory:'选修二',category_chapter:'4. 数列',
                category_knowledge:'4.3 等比数列',image_paths:[],nativeQueueSaved:i===3})));
              renderParsedQuestionsList(parsedQuestionsData);
              importPlaceholder.classList.add('hidden');parsedQuestionsWrapper.classList.remove('hidden');return true;})()""")
            same("document.querySelector('#parsed-card-2 .card-knowledge-points button').disabled")
            ev("document.querySelector('#parsed-card-0 .card-knowledge-points button').click();true")
            wait(lambda:ev("""Boolean(document.querySelector('#mb-kp-picker-import .mb-kp-option[data-code="1796"]'))"""))
            ev("""document.querySelector('#mb-kp-picker-import .mb-kp-option[data-code="1796"]').click();
                document.querySelector('#mb-kp-picker-import .mb-kp-role:nth-child(2)').click();true""")
            same("parsedQuestionsData[0].knowledge_points[0].role==='auxiliary' && document.querySelector('#parsed-card-0 .card-knowledge-points select').value==='auxiliary'")
            ev("window.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape'}));true")
            same("!document.querySelector('#mb-kp-picker-import')")
            ev("document.querySelector('#parsed-card-1 .card-knowledge-points button').click();true")
            wait(lambda:ev("Boolean(document.querySelector('#mb-kp-picker-import .mb-kp-option'))"))
            same("""(()=>{const old=document.querySelector('#mb-kp-picker-import .mb-kp-option');
                renderParsedQuestionsList(parsedQuestionsData);old.click();
                return !document.querySelector('#mb-kp-picker-import')&&!parsedQuestionsData[1].knowledge_points?.length;})()""")
            assert ev("KnowledgePointState.snapshot()")==saved["knowledge_points"]
            assert ev("fetch('/api/stats').then(r=>r.json()).then(r=>r.total_count)")==1
            print("真实导入审查：无标签题卡可新增，过期题卡点击无效果，已入库队列题卡不可改，不额外入库。",flush=True)
        finally:
            if proc.poll() is None:
                try:
                    if endpoint:
                        evaluate(endpoint,"window.confirm=()=>true; window.MathBankClient.close(false);true")
                    proc.wait(6)
                except Exception:
                    proc.terminate()
                    proc.wait(6)
if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path, help="the exact Windows portable or debug executable to validate")
    args = parser.parse_args()
    if os.name != "nt":
        raise SystemExit("WebView2 validation runs on Windows.")
    run(args.binary.resolve(strict=True))
