"""Original Word picker -> local preview -> confirmed review in real WebView2."""
import argparse
from base64 import b64encode
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
from urllib.request import urlopen

from docx import Document
from docx.oxml import parse_xml
from PIL import Image, ImageDraw

from .p10_pdf_window import evaluate, wait
from .p10_web import reserve_port
from .p8_word import FROZEN, reference, reference_env


def fixture(temp):
    png = temp / "fixture.png"
    image = Image.new("RGB", (44, 29), "white")
    ImageDraw.Draw(image).line([(3, 24), (39, 24), (20, 4), (3, 24)], fill="navy", width=2)
    image.save(png)
    doc = Document()
    question = doc.add_paragraph("1. 合成题干：根据图片计算 ")
    question._p.append(parse_xml(
        '<m:oMath xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math">'
        '<m:r><m:t>x+1</m:t></m:r></m:oMath>'
    ))
    question.add_run("。").add_picture(str(png))
    doc.add_paragraph("【答案】已知结果为 3。")
    doc.add_paragraph("2. 第二道题：说明理由。")
    path = temp / "fixture.docx"
    doc.save(path)
    return path, sha256(png.read_bytes()).hexdigest()


CREATE_FIXTURE = """
(() => {
  window.fixtureCalls=[];
  window.fixtureInstall=(bytes,name)=>{
    const route=document.getElementById('texFileInput'), data=new DataTransfer();
    data.items.add(new File([Uint8Array.from(atob(bytes),ch=>ch.charCodeAt(0))],name));
    route.files=data.files;route.dispatchEvent(new Event('change',{bubbles:true}));
  };
  const track=async(fn,input,init)=>{
    const reply=await fn(input,init), path=String(input.url||input);
    if(path.includes('/api/')){
      const row={path,status:reply.status,method:init?.method||input.method||'GET'};
      if(path.includes('/api/import/word-') || (path==='/api/questions'&&row.method==='POST')){
        row.body=await reply.clone().json();
        if(window.fixtureHold && path.endsWith('/word-source')){
           window.fixtureRelease=null;
           await new Promise(resolve=>{window.fixtureRelease=resolve;});
        }
      }
      window.fixtureCalls.push(row);
    }
    return reply;
  };
  const fetch=window.fetch.bind(window), client=window.MathBankClient;
  window.fetch=(...args)=>track(fetch,...args);
  window.MathBankClient={...client,fetch:(...args)=>track(client.fetch,...args)};
  window.fixtureConfirm=false;
  window.confirm=()=>window.fixtureConfirm;
  window.fixturePanel=document.getElementById('nativeDocumentPreview');
  window.fixtureButton=prefix=>[...window.fixturePanel.querySelectorAll('button')].find(b=>b.textContent.startsWith(prefix));
  window.fixtureClickStart=()=>document.getElementById('runParseBtn').click();
  document.getElementById('appNavImport').click();
  return true;
})()
"""


def scenario(page, path, image_sha, baseline, interface):
    raw = path.read_bytes()
    encoded = json.dumps(b64encode(raw).decode())
    wait(lambda: evaluate(page, "Boolean(window.__mathbankNativeOnly && window.MathBankClient && document.getElementById('nativeDocumentPreview'))"))
    assert evaluate(page, CREATE_FIXTURE)
    assert evaluate(page, f"""fixtureInstall({encoded},'合成试卷.docx');
      document.getElementById('importPaperTitle').value='人工填写的 Word 来源';
      window.currentDocxFile.name==='合成试卷.docx'""")
    if baseline:
        evaluate(page, "fixtureClickStart(); true")
        assert wait(lambda: evaluate(page,
             "fixtureCalls.find(row=>row.path==='/api/upload/docx-task')"))["status"] == 501
        print("Baseline: normal Word import called the unported legacy route (501).")
        return

    assert evaluate(page, """(() => {
      const visible=id=>!!document.getElementById(id).getClientRects().length;
      return !visible('docxVerifySuspicions') && !visible('importGenerateAnswers') &&
        document.getElementById('importFileSummary').textContent.includes('不调用 AI');
    })()""")
    # A late result must never be associated with a newly selected document.
    evaluate(page, "window.fixtureHold=true; fixtureClickStart(); true")
    wait(lambda: evaluate(page, "Boolean(window.fixtureRelease)"))
    evaluate(page, """fixtureInstall('bm90IGEgZG9jeA==','损坏的试卷.docx');
      window.fixtureHold=false; fixtureRelease(); true""")
    wait(lambda: evaluate(page, "!fixtureButton('读取并核对').disabled"))
    assert evaluate(page, """fixtureButton('把支持的 Word').hidden &&
      fixtureButton('送入题卡').hidden && !fixturePanel.innerText.includes('合成题干')""")
    evaluate(page, "fixtureClickStart(); true")
    wait(lambda: evaluate(page, "fixtureCalls.some(row=>row.path.endsWith('/word-source')&&row.status===422)"))
    assert evaluate(page, """fixtureButton('把支持的 Word').hidden &&
      Boolean(fixturePanel.querySelector('[role=status]').textContent.trim())""")

    evaluate(page, f"fixtureInstall({encoded},'合成试卷.docx'); fixtureClickStart(); true")
    expected_src = wait(lambda: evaluate(page, """fixtureButton('把支持的 Word').hidden ? null :
      fixtureCalls.filter(row=>row.path.endsWith('/word-source')).at(-1)?.body?.extraction"""))
    assert expected_src["source_sha256"] == sha256(raw).hexdigest()
    assert all(text in expected_src["markdown"] for text in ("合成题干", "$x+1$", "第二道题"))
    assert expected_src["assets"][0]["sha256"] == image_sha
    assert expected_src["reviews"] == []
    assert evaluate(page, """fixturePanel.open && fixturePanel.innerText.includes('来自「上传试卷文件」') &&
      fixturePanel.querySelector('input[type=file]').files.length===0""")

    evaluate(page, "fixtureButton('把支持的 Word').click(); true")
    assert evaluate(page, "!fixtureCalls.some(row=>row.path.endsWith('/word-draft'))")
    evaluate(page, "fixtureConfirm=true; fixtureButton('把支持的 Word').click(); true")
    draft = wait(lambda: evaluate(page, """fixtureButton('送入题卡').hidden ? null :
      fixtureCalls.find(row=>row.path.endsWith('/word-draft')).body"""))
    assert draft["status"] == "success" and not draft["saved"]
    assert draft["model_requests"] == 0 and draft["images_copied"] == 1
    rows = draft["draft"]["questions"]
    assert len(rows) == 2 and rows[0]["source"] == "人工填写的 Word 来源"
    assert "$x+1$" in rows[0]["content"] and "结果为 3" in rows[0]["answer_markdown"]
    assert str(image_sha) in rows[0]["source_review"]["source_excerpt"]
    assert len(rows[0]["image_paths"]) == 1 and "/tmp/" in rows[0]["image_paths"][0]
    assert evaluate(page, "(async()=> (await fetch(" + json.dumps(rows[0]["image_paths"][0]) + ")).ok)()")

    evaluate(page, "fixtureConfirm=false; fixtureButton('送入题卡').click(); true")
    assert evaluate(page, "!document.getElementById('parsed-card-0')")
    evaluate(page, "fixtureConfirm=true; fixtureButton('送入题卡').click(); true")
    assert evaluate(page, """(() => {
      const first=document.getElementById('parsed-card-0'), second=document.getElementById('parsed-card-1');
      return Boolean(first&&second&&!document.getElementById('parsedQuestionsWrapper').classList.contains('hidden')&&
        first.querySelector('.card-content-textarea').value.includes('$x+1$')&&
        first.querySelector('.card-answer-textarea').value.includes('结果为 3'));
    })()""")
    assert evaluate(page, "(async()=> (await (await fetch('/api/stats')).json()).total_count===0)()")
    assert evaluate(page, r"""fixtureCalls.filter(row=>row.path.endsWith('/word-draft')).length===1 &&
      !fixtureCalls.some(row=>/\/api\/(upload\/docx-task|tasks\/|ai\/|ocr|native-engine\/)/.test(row.path))""")
    wait(lambda: evaluate(page, """Boolean([...document.querySelector('#parsed-card-0 .card-compulsory').options]
        .find(option=>option.value))"""))
    assert evaluate(page, """(() => {
      const card=document.getElementById('parsed-card-0');
      for(const cls of ['card-qtype','card-difficulty','card-compulsory','card-chapter']){
        const select=card.querySelector('.'+cls);
        if(!select.value) select.value=[...select.options].find(option=>option.value).value;
        select.dispatchEvent(new Event('change',{bubbles:true}));
      }
      card.querySelector('.card-save-btn').click();
      return true;
    })()""")
    response = wait(lambda: evaluate(page,
        "fixtureCalls.find(row=>row.path==='/api/questions'&&row.method==='POST')"))
    assert response["status"] == 200 and response["body"]["status"] == "success", response
    saved_id = response["body"]["question"]["id"]
    saved = evaluate(page, f"(async()=>await (await fetch('/api/questions/{int(saved_id)}')).json())()")
    assert saved["source"] == "人工填写的 Word 来源" and "$x+1$" in saved["content"], saved
    assert "/tmp/" not in saved["content"] and "/static/uploads/" in saved["content"]
    assert evaluate(page, "(async()=> (await (await fetch('/api/stats')).json()).total_count===1)()")
    print(f"{interface}: modal approvals, stale and malformed inputs, two cards, OMML, image and title; exactly one explicit save, no model requests.")


def run(binary, baseline, cli, edge):
    with tempfile.TemporaryDirectory(prefix="MathBank Word 验证 ", ignore_cleanup_errors=True) as root:
        temp = Path(root)
        path, image_sha = fixture(temp)
        src, env = reference_env(temp)
        oracle = reference(temp, src, env, path)
        assert oracle["success"] and all(s in oracle["markdown"] for s in ("合成题干", "x+1", "第二道题"))
        assert any(p.is_file() and sha256(p.read_bytes()).hexdigest() == image_sha
                   for p in (temp / "frozen-assets-fixture").rglob("*")), "frozen Word image changed"
        print(f"Frozen {FROZEN}: offline Word extraction preserved source text, formula and PNG bytes.", flush=True)
        exe = Path(shutil.copy2(binary, temp / "MathBank.exe"))
        env = {k: v for k, v in os.environ.items() if not k.startswith(("MATHBANK_", "WEBVIEW2_"))
               and not k.upper().endswith(("_API_KEY", "_TOKEN", "_BASE_URL"))}
        port = reserve_port()
        env["WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS"] = (
            f"--remote-debugging-port={port} --disable-background-networking"
        )
        if cli and edge:
            web(temp, env, exe, cli, edge, path, image_sha)
            return
        proc = subprocess.Popen([exe, "--new-library", temp / "synthetic"], cwd=temp,
                                env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        page = None
        def endpoint():
            with urlopen(f"http://127.0.0.1:{port}/json/list", timeout=1) as resp:
                return next((row["webSocketDebuggerUrl"] for row in json.load(resp)
                             if row["type"] == "page" and "tauri.localhost" in row["url"]), None)
        try:
            page = wait(endpoint)
            scenario(page, path, image_sha, baseline, "WebView2")
        finally:
            if proc.poll() is None:
                try:
                    if page:
                        evaluate(page, "window.fixtureConfirm=true; window.MathBankClient.close(false); true")
                    proc.wait(6)
                except Exception:
                    proc.terminate()
                    proc.wait(6)


def web(temp, env, desktop, cli, edge, path, image_sha):
    env = {k: v for k, v in env.items() if not k.startswith("WEBVIEW2_")}
    system = Path(env.get("SystemRoot", r"C:\Windows"))
    env["PATH"] = os.pathsep.join(str(p) for p in (system / "System32", system))
    lab = temp / "synthetic-web"
    subprocess.run([desktop, "--new-library", lab, "--check"], cwd=temp, env=env, check=True,
                   capture_output=True, timeout=30)
    cli = Path(shutil.copy2(cli, temp / "mathbank-cli.exe"))
    port = reserve_port()
    base = f"http://127.0.0.1:{port}"
    server = subprocess.Popen([cli, "serve", lab, "--port", str(port)], cwd=temp, env=env,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    browser, page = None, None
    profile = temp / "browser"
    def ready():
        with urlopen(base + "/healthz", timeout=1) as resp:
            return json.load(resp).get("ready")
    try:
        wait(ready)
        browser = subprocess.Popen([edge, "--headless=new", "--no-first-run", "--disable-background-networking",
                                   "--disable-sync", "--disable-extensions", "--remote-debugging-port=0",
                                   "--user-data-dir=" + str(profile), base + "/"], cwd=temp, env=env,
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        def endpoint():
            debug = int((profile / "DevToolsActivePort").read_text().splitlines()[0])
            with urlopen(f"http://127.0.0.1:{debug}/json/list", timeout=1) as resp:
                return next((row["webSocketDebuggerUrl"] for row in json.load(resp)
                             if row["type"] == "page" and row["url"].startswith(base)), None)
        page = wait(endpoint)
        scenario(page, path, image_sha, False, "Edge/Axum")
    finally:
        try:
            if page and server.poll() is None:
                evaluate(page, """(async()=> (await fetch('/api/shutdown',{method:'POST',
                  headers:{'X-MathBank-Launch-Id':window.__serverInstanceId}})).status)()""")
                server.wait(5)
        finally:
            for process in (browser,server):
                if process and process.poll() is None:
                    process.terminate()
                    process.wait(6)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("binary", type=Path)
    parser.add_argument("--baseline", action="store_true")
    parser.add_argument("--cli", type=Path)
    parser.add_argument("--edge", type=Path)
    args = parser.parse_args()
    if bool(args.cli) != bool(args.edge) or (args.baseline and args.cli):
        parser.error("--cli and --edge must be supplied together and not with --baseline")
    run(args.binary, args.baseline, args.cli, args.edge)
