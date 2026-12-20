"""Exercise a copied P10 executable and real WebView2 against its own new library.

The fixture generates two DOCX and two PDF files. Only IPC delivery is paused or
dropped; uploads, parsing, file retention, task status, and database writes are
the actual application. No provider is configured. Run with a development
MuPDF build and --mupdf-dll DLL to also require native PDF results.
"""
import argparse
from base64 import b64decode, b64encode
from contextlib import contextmanager
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import tempfile
import time
from urllib.request import urlopen

import pymupdf
from docx import Document
from PIL import Image

from .p10_pdf_window import evaluate, wait
from .p10_web import reserve_port
from .p10_word_ui import fixture


ROUTE = "/api/native-document-queue/"
FIRST, SECOND, THIRD, LAST = "01-first.docx", "02-pdf.pdf", "03-range.pdf", "04-lost.docx"
EDIT = "人工校对留存："
OLD = "原题保留基线 $8+4$。"
Q = lambda value: json.dumps(value, ensure_ascii=False)


def fixtures(root):
    original, _ = fixture(root)
    first = root / FIRST
    original.rename(first)
    last = root / LAST
    word = Document(first)
    word.paragraphs[0].runs[0].text = "1. 另一份合成试卷：根据图片计算 "
    word.save(last)
    for name, label in ((SECOND, "PDF ALPHA"), (THIRD, "PDF BETA")):
        with pymupdf.open() as document:
            for index in range(1, 5):
                page = document.new_page(width=400, height=300)
                page.insert_text((20, 40), f"{index}. {label} PAGE {index}: Explain one plus one.")
                if name==SECOND and index==2:
                    page.insert_image(pymupdf.Rect(30,75,175,175),filename=str(root/"fixture.png"))
            document.save(root / name)
    existing = root / "existing.png"
    Image.new("RGB", (9, 8), "orange").save(existing)
    return {name: b64encode((root / name).read_bytes()).decode() for name in (FIRST, SECOND, THIRD, LAST)}, b64encode(existing.read_bytes()).decode()


def installed(page):
    wait(lambda: evaluate(page, """Boolean(window.MathBankClient?.desktop &&
       window.__mathbankNativeOnly && window.MathBankDocumentQueue &&
       document.getElementById('documentQueueFiles'))"""))
    assert evaluate(page, r"""(() => {
      const original=window.fetch.bind(window);
      window.fixtureCalls=[];
      window.fixtureConfirm=false;
      window.confirm=()=>window.fixtureConfirm;
      window.fixtureRaw=original;
      window.fixtureRows=()=>[...document.querySelectorAll('#documentQueueList li')];
      window.fixtureRow=name=>fixtureRows().find(el=>el.querySelector('p')?.textContent.startsWith(name+' ·'));
      window.fixtureButton=(name,label)=>[...(fixtureRow(name)?.querySelectorAll('button')||[])]
        .find(el=>el.textContent.trim()===label);
      window.fixtureClick=(name,label)=>{
        const button=fixtureButton(name,label);
        if(!button||button.disabled)return false;
        button.click();return true;
      };
      window.fixtureStart=()=>{
        const button=document.getElementById('documentQueueStart');
        if(button.disabled)return false;
        button.click();return true;
      };
      window.fixtureFile=(base,name)=>new File([Uint8Array.from(atob(base), c=>c.charCodeAt(0))],name);
      window.fixtureAsset=async url=>{
        const response=await original(url);
        if(!response.ok)return {status:response.status};
        return {status:response.status,base:btoa(String.fromCharCode(...new Uint8Array(await response.arrayBuffer())))};
      };
      window.fetch=async(input,init)=>{
        const path=new URL(String(input?.url??input),location.href).pathname;
        const method=String(init?.method||input?.method||'GET').toUpperCase();
        const track=path.startsWith('/api/native-document-queue/') ||
          (path==='/api/questions'&&method==='POST') ||
          /^\/api\/(ai\/|ocr|native-engine\/|upload\/(docx|pdf)-task)/.test(path);
        let row;
        if(track){
          row={path,method,name:init?.body?.get?.('file')?.name||null,
            range:init?.body?.get?.('page_range')||null,
            strategy:init?.body?.get?.('pdf_strategy')||null};
          fixtureCalls.push(row);
          if(/^\/api\/(ai\/|ocr|native-engine\/)/.test(path))throw Error('fixture disallows providers');
        }
        const reply=await original(input,init);
        if(row){
          row.http=reply.status;
          row.body=await reply.clone().json().catch(()=>null);
          if(window.fixtureHoldFirst&&path.endsWith('/run')&&method==='POST'){
            window.fixtureHoldFirst=false;
            await new Promise(resolve=>window.fixtureRelease=resolve);
          }
          if(window.fixtureLoseLast&&row.name==='04-lost.docx'&&method==='POST'){
            window.fixtureLoseLast=false;
            row.ackDiscarded=true;
            throw Error('测试：本地任务已接收，界面回执在传递时丢失');
          }
          if(window.fixtureLoseSave&&path==='/api/questions'&&method==='POST'&&reply.ok){
            window.fixtureLoseSave=false;
            row.ackDiscarded=true;
            throw Error('测试：此题已提交，界面保存回执在传递时丢失');
          }
        }
        return reply;
      };
      document.getElementById('appNavImport').click();
      return document.body.dataset.workspace==='import';
    })()""")


def js_json(page, path):
    return evaluate(page, "(async()=>{const r=await fixtureRaw(" + Q(path) +
                    ");return {http:r.status,body:await r.json()}})()")


def stat(page):
    reply = js_json(page, "/api/stats")
    assert reply["http"] == 200, reply
    return reply["body"]["total_count"]


def asset(page, url):
    assert re.fullmatch(r"/static/uploads/(?:tmp/)?[A-Za-z0-9_.-]+", url), url
    observed = evaluate(page, f"fixtureAsset({Q(url)})")
    assert observed["status"] == 200, (url, observed)
    return sha256(b64decode(observed["base"])).hexdigest()


def image_in(question):
    return re.search(r"/static/uploads/(?:tmp/)?[A-Za-z0-9_.-]+", question["content"]).group()


def seed(page, original_image):
    record = evaluate(page, rf"""(async()=>{{
      const img=new FormData();
      img.append('file',fixtureFile({Q(original_image)},'synthetic-existing.png'));
      const uploaded=await fixtureRaw('/api/upload',{{method:'POST',body:img}});
      const source=(await uploaded.json()).file_path;
      if(!uploaded.ok||!source)throw Error('initial synthetic image was not uploaded');
      const q=new FormData();
      q.set('content',{Q(OLD)}+'\n\n![]('+source+')');
      q.set('answer_markdown','$12$');q.set('question_type','detailed_answer');
      q.set('difficulty','normal');q.set('source','既存合成题');
      q.set('image_paths',JSON.stringify([source]));
      const saved=await fixtureRaw('/api/questions',{{method:'POST',body:q}});
      const body=await saved.json();if(!saved.ok||!body.question)throw Error(JSON.stringify(body));
      return body.question;
    }})()""")
    assert stat(page) == 1
    return record, asset(page, image_in(record))


def logs(page):
    return evaluate(page, "fixtureCalls")


def add(page, data):
    assert evaluate(page, f"""(() => {{
      const transfer=new DataTransfer();
      for(const [name,base] of Object.entries({Q(data)}))transfer.items.add(fixtureFile(base,name));
      const input=document.getElementById('documentQueueFiles');
      input.files=transfer.files;
      input.dispatchEvent(new Event('change',{{bubbles:true}}));return true;
    }})()""")
    wait(lambda: evaluate(page, "fixtureRows().length===4 && !MathBankDocumentQueue.active()"))
    assert not logs(page)
    assert evaluate(page, f"""(() => {{
      const row=fixtureRow({Q(THIRD)}), range=row.querySelector('input'), strategy=row.querySelector('select');
      if(strategy&&strategy.value!=='native_preferred')return false;
      range.value='3-4';range.dispatchEvent(new Event('input',{{bubbles:true}}));return true;
    }})()""")


def review(page, name, phrase, prefix=None):
    wait(lambda: evaluate(page, f"fixtureClick({Q(name)},'查看题目')"))
    return wait(lambda: evaluate(page, f"""(() => {{
      const content=document.querySelector('#parsed-card-0 .card-content-textarea')?.value;
      if(!content||!content.includes({Q(phrase)})||MathBankDocumentQueue.active())return null;
      {"if(!content.startsWith(" + Q(prefix) + "))return null;" if prefix else ""}
      return {{content,source:document.querySelector('#parsed-card-0 .card-source')?.value,
        answer:document.querySelector('#parsed-card-0 .card-answer-textarea')?.value}};
    }})()"""))


def one_save(page, *, drop_ack=True):
    wait(lambda: evaluate(page, """Boolean([...document.querySelector('#parsed-card-0 .card-compulsory').options]
       .find(option=>option.value))"""))
    assert evaluate(page, """(() => {
      const card=document.getElementById('parsed-card-0');
      for(const cls of ['card-qtype','card-difficulty','card-compulsory','card-chapter']){
        const select=card.querySelector('.'+cls);
        if(!select.value)select.value=[...select.options].find(option=>option.value).value;
        select.dispatchEvent(new Event('change',{bubbles:true}));
      }
      return true;
    })()""")
    wait(lambda: evaluate(page, """(() => {
      const card=document.getElementById('parsed-card-0');
      const picker=card?.querySelector('.mb-kp-card-heading > button');
      if(!picker||picker.disabled||!picker.offsetWidth)return false;
      if(picker.getAttribute('aria-expanded')!=='true')picker.click();
      const panel=document.getElementById(picker.getAttribute('aria-controls'));
      return Boolean(panel&&!panel.hidden&&picker.getAttribute('aria-expanded')==='true');
    })()"""))
    if drop_ack:
        assert evaluate(page, "window.fixtureLoseSave=true")
    assert evaluate(page, """(() => {
      document.querySelector('#parsed-card-0 .card-save-btn').click();return true;
    })()""")
    saved = wait(lambda: evaluate(page, "fixtureCalls.find(row=>row.path==='/api/questions'&&row.method==='POST'&&row.body)"))
    assert saved["http"] == 200 and saved["body"]["status"] == "success", saved
    assert bool(saved.get("ackDiscarded")) is drop_ack, saved
    return saved["body"]["question"]


def wait_knowledge_locked(page):
    wait(lambda: evaluate(page, """(() => {
      const card=document.getElementById('parsed-card-0');
      const picker=card.querySelector('.mb-kp-card-heading > button');
      const panel=document.getElementById(picker?.getAttribute('aria-controls'));
      return card?.querySelector('.card-save-btn')?.disabled &&
        picker?.disabled && picker.getAttribute('aria-expanded')!=='true' && !panel;
    })()"""))


def counts(library):
    path = library / "math_question_bank.db"
    with sqlite3.connect(path.as_uri() + "?mode=ro", uri=True) as connection:
        return connection.execute("SELECT COUNT(*) FROM questions").fetchone()[0]


def age_existing_asset(library, url):
    # Deliberately test outside both ordinary and temporary startup grace
    # periods. This only changes the mtime of a generated source fixture.
    uploads=(library/"static"/"uploads").resolve(strict=True)
    assert url.startswith("/static/uploads/")
    file=(library/url.removeprefix("/")).resolve(strict=True)
    assert file.is_relative_to(uploads) and file.is_file()
    seconds=time.time()-7200
    os.utime(file,(seconds,seconds))


@contextmanager
def open_app(exe, library, new=False, sdk_directory=None):
    env = {key: value for key,value in os.environ.items() if not key.upper().startswith(("MATHBANK_","WEBVIEW2_","PYTHON","NODE"))
           and not key.upper().endswith(("_API_KEY","_TOKEN","_BASE_URL"))}
    windows = Path(env.get("SystemRoot", r"C:\Windows"))
    env["PATH"] = os.pathsep.join(str(p) for p in ([sdk_directory] if sdk_directory else []) + [windows/"System32",windows])
    port = reserve_port()
    env["WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS"] = f"--remote-debugging-port={port} --disable-background-networking"
    app = subprocess.Popen([exe, "--new-library" if new else "--library", library], cwd=exe.parent, env=env,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    endpoint = None
    validated = False
    def page_endpoint():
        with urlopen(f"http://127.0.0.1:{port}/json/list", timeout=1) as response:
            return next((row["webSocketDebuggerUrl"] for row in json.load(response)
                         if row["type"]=="page" and "tauri.localhost" in row.get("url","")), None)
    try:
        endpoint = wait(page_endpoint)
        installed(endpoint)
        yield endpoint
        validated = True
    finally:
        if app.poll() is None:
            try:
                if endpoint:
                    try:
                        evaluate(endpoint, "fixtureConfirm=true; MathBankClient.close(false); true")
                    except (OSError, AssertionError):
                        # The page may disappear before CDP returns the JS
                        # reply; the process still has to exit successfully.
                        pass
                rc=app.wait(8)
                if validated:
                    assert rc==0, rc
            except Exception:
                if app.poll() is None:
                    app.terminate()
                    app.wait(8)
                if validated:
                    raise


def phase_one(page, docs, existing_png, mupdf):
    original, old_digest = seed(page, existing_png)
    add(page, docs)
    assert evaluate(page, "fixtureConfirm=false; fixtureStart()")
    assert not logs(page), "cancelled confirmation must not upload"
    assert evaluate(page, "fixtureConfirm=true; fixtureHoldFirst=true; fixtureStart()")
    wait(lambda: evaluate(page, "Boolean(window.fixtureRelease)"))
    assert evaluate(page, """(() => {
      const pause=document.getElementById('documentQueuePause');
      if(pause.disabled)return false;
      pause.click();fixtureRelease();return true;
    })()""")
    wait(lambda: evaluate(page, "!MathBankDocumentQueue.active()"))
    assert [r["name"] for r in logs(page) if r["name"]] == [FIRST]
    card = review(page, FIRST, "合成题干")
    assert "$x+1$" in card["content"] and "结果为 3" in card["answer"], card
    assert evaluate(page, f"""(() => {{
      const input=document.querySelector('#parsed-card-0 .card-content-textarea');
      input.value={Q(EDIT)}+input.value;input.dispatchEvent(new Event('input',{{bubbles:true}}));return true;
    }})()""")
    queue_asset = image_in(card)
    queue_digest = asset(page, queue_asset)

    assert evaluate(page, "fixtureLoseLast=true; fixtureStart()")
    wait(lambda: evaluate(page, "!MathBankDocumentQueue.active() && fixtureCalls.some(r=>r.ackDiscarded)"), 50)
    all_uploads = [r for r in logs(page) if r["name"]]
    assert [r["name"] for r in all_uploads] == [FIRST, SECOND, THIRD, LAST], all_uploads
    assert all_uploads[2]["range"] == "3-4" and all_uploads[2]["strategy"] == "native_preferred", all_uploads[2]
    lost = all_uploads[-1]
    assert lost["http"] in (200, 201, 202) and lost["ackDiscarded"], lost
    assert evaluate(page, f"Boolean(fixtureButton({Q(LAST)},'重连原任务'))")
    receipts = {r["name"]: r["path"] for r in all_uploads}
    assert all(re.fullmatch(re.escape(ROUTE)+r"[0-9a-f-]{36}", x) for x in receipts.values())
    first_status = js_json(page, receipts[FIRST])
    assert first_status["body"]["status"] == "completed" and len(first_status["body"]["data"]) == 2
    assert js_json(page, lost["path"])["body"]["status"] == "queued"
    for name in (SECOND, THIRD):
        response = js_json(page, receipts[name])
        assert response["http"] == 200 and response["body"]["document_type"]=="pdf", response
        result=response["body"]
        if mupdf:
            assert result["status"] in ("completed","partial") and result["data"], result
            contents="\n".join(row["content"] for row in result["data"])
            if name == SECOND:
                assert result["status"]=="partial",result
                assert any(row["page_number"]==2 for row in result["diagnostics"]["native_pdf_review_pages"]),result
                assert "PAGE 1" in contents and "PAGE 2" not in contents,contents
            else:
                assert result["page_numbers"] == [3,4], result
                assert "PAGE 3" in contents and "PAGE 4" in contents and "PAGE 2" not in contents, contents
        else:
            assert result["status"] == "error" and not result["data"], result
            assert any(term in str(result) for term in ("MuPDF","MUPDF","PDF 组件")), result
    assert not any(r["path"]=="/api/questions" and r["method"]=="POST" for r in logs(page))
    assert stat(page) == 1
    print("WebView2: actual Word/PDF receipt order, pause-after-current, page option, no automatic write, and a lost receipt after durable acceptance.", flush=True)
    return original,old_digest,queue_asset,queue_digest,receipts


def phase_two(page, witness, docs):
    original,old_digest,queue_asset,queue_digest,receipts = witness
    wait(lambda: evaluate(page, "fixtureRows().length===4"))
    assert stat(page)==1
    assert asset(page,image_in(original))==old_digest
    assert asset(page,queue_asset)==queue_digest, "in-review figure must survive process restart"
    for name in (SECOND,THIRD,LAST):
        original_bytes=evaluate(page,f"fixtureAsset({Q(receipts[name]+'/source')})")
        assert original_bytes=={"status":200,"base":docs[name]}, name
    assert js_json(page,receipts[LAST])["body"]["status"]=="queued"
    try:
        wait(lambda: evaluate(page, f"fixtureClick({Q(LAST)},'重连原任务')"),5)
    except AssertionError as e:
        actual=evaluate(page,"fixtureRows().map(li=>({row:li.textContent,buttons:[...li.querySelectorAll('button')].map(b=>[b.textContent,b.disabled])}))")
        raise AssertionError(("reconnect action not available after restart",actual)) from e
    wait(lambda: evaluate(page, "!MathBankDocumentQueue.active()"))
    assert evaluate(page, "fixtureConfirm=true; fixtureStart()")
    wait(lambda: evaluate(page, "!MathBankDocumentQueue.active()"))
    assert not any(r["name"] for r in logs(page)), "reconnect resent original upload"
    assert any(r["path"]==receipts[LAST] and r["method"]=="GET" for r in logs(page))
    assert any(r["path"]==receipts[LAST]+"/run" and r["method"]=="POST" for r in logs(page))
    other=review(page,LAST,"另一份合成试卷")
    assert not other["content"].startswith(EDIT)
    first=review(page,FIRST,"合成题干",EDIT)
    assert image_in(first)==queue_asset and "$x+1$" in first["content"]
    assert asset(page,image_in(first))==queue_digest
    assert stat(page)==1

    saved=one_save(page)
    assert saved["id"]!=original["id"] and saved["content"].startswith(EDIT), saved
    assert asset(page,image_in(saved))==queue_digest
    assert stat(page)==2
    after=js_json(page,receipts[FIRST])
    assert after["body"]["saved_cards"]["0"]==saved["id"],after
    wait(lambda: evaluate(page, "parsedQuestionSaveInFlight.size===0"))
    review(page,FIRST,"合成题干",EDIT)
    wait_knowledge_locked(page)
    assert len([r for r in logs(page) if r["path"]=="/api/questions" and r["method"]=="POST"])==1
    print("WebView2 restart: original task UUID recovered without re-upload; rows, edited draft and aged figures survived; exactly one explicit save, although its reply was also discarded.",flush=True)
    return saved


def baseline_run(page, docs, existing_png):
    seed(page,existing_png)
    assert evaluate(page, f"""(() => {{
      const transfer=new DataTransfer(), input=document.getElementById('documentQueueFiles');
      transfer.items.add(fixtureFile({Q(docs[FIRST])},{Q(FIRST)}));
      input.files=transfer.files;input.dispatchEvent(new Event('change',{{bubbles:true}}));return true;
    }})()""")
    wait(lambda: evaluate(page, "fixtureRows().length===1 && !MathBankDocumentQueue.active()"))
    assert evaluate(page, "fixtureConfirm=true; fixtureStart()")
    reply=wait(lambda: evaluate(page, "fixtureCalls.find(r=>r.path==='/api/upload/docx-task'&&r.body)"))
    assert reply["http"]==501, reply
    assert stat(page)==1
    print("Baseline (prior native portable): the actual batch Word picker called the unfinished route (501), not a local draft.",flush=True)


def run(binary, mupdf_dll, baseline):
    with tempfile.TemporaryDirectory(prefix="MathBank 队列验证 ",ignore_cleanup_errors=True) as directory:
        root = Path(directory)
        exe = Path(shutil.copy2(binary,root/"MathBank.exe"))
        sdk = None
        if mupdf_dll:
            shutil.copy2(mupdf_dll,root/mupdf_dll.name)
            sdk = root
        docs,existing_png = fixtures(root)
        library = root/"isolated-library"
        with open_app(exe,library,new=True,sdk_directory=sdk) as page:
            if baseline:
                baseline_run(page,docs,existing_png)
                return
            witness=phase_one(page,docs,existing_png,bool(mupdf_dll))
        assert counts(library)==1
        original,_,queue_url,_,_=witness
        age_existing_asset(library,queue_url)
        age_existing_asset(library,image_in(original))
        with open_app(exe,library,sdk_directory=sdk) as page:
            saved=phase_two(page,witness,docs)
        assert counts(library)==2
        with open_app(exe,library,sdk_directory=sdk) as page:
            assert stat(page)==2
            original,old_digest,*_,receipts=witness
            assert asset(page,image_in(original))==old_digest
            actual=js_json(page,"/api/questions/"+str(saved["id"]))
            assert actual["http"]==200 and actual["body"]["content"]==saved["content"],actual
            assert js_json(page,receipts[FIRST])["body"]["saved_cards"]["0"]==saved["id"]
            review(page,FIRST,"合成题干",EDIT)
            wait_knowledge_locked(page)
            assert not any(r["method"]=="POST" for r in logs(page)), "restart dispatched a write"
            # This separate card receives a regular success reply. The controls
            # must lock without reselecting the queue card or polling its task.
            review(page,LAST,"另一份合成试卷")
            fresh=one_save(page,drop_ack=False)
            wait_knowledge_locked(page)
            assert fresh["id"] not in (original["id"],saved["id"])
            assert stat(page)==3 and len([row for row in logs(page)
                if row["path"]=="/api/questions" and row["method"]=="POST"])==1
            print("WebView2: received reply locks the current knowledge-point controls; a lost reply locks only after rechecking the original receipt.",flush=True)
        assert counts(library)==3
        print(f"PASS ({'MuPDF SDK' if mupdf_dll else 'default portable'}): three real launches, SQL count 1→1→2→3; no model or automatic/repeated database write.")


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary",type=Path)
    parser.add_argument("--mupdf-dll",type=Path,help="Test an opted-in development build with its supplied MuPDF DLL")
    parser.add_argument("--baseline",action="store_true",help="Show the old 29f68f8 portable still calls the unfinished batch route")
    args=parser.parse_args()
    if args.baseline and args.mupdf_dll:
        parser.error("--baseline is for the old default portable")
    run(args.binary,args.mupdf_dll,args.baseline)
