"""Windows-only real WebView2 answer-card regression on a copied executable."""
import argparse
from base64 import b64decode
from io import BytesIO
from contextlib import closing
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import tempfile
import time
from urllib.request import urlopen

from websockets.sync.client import connect


def wait(query, limit=30):
    end = time.monotonic() + limit
    while time.monotonic() < end:
        try:
            value = query()
            if value:
                return value
        except (OSError, ValueError):
            pass
        time.sleep(.1)
    raise AssertionError("isolated WebView2 operation timed out")


def command(endpoint, method, params=None, timeout=15):
    with connect(endpoint, open_timeout=5, max_size=32 << 20) as ws:
        ws.send(json.dumps({"id": 1, "method": method, "params": params or {}}))
        while True:
            result = json.loads(ws.recv(timeout=timeout))
            if result.get("id") == 1:
                assert "error" not in result, result
                return result["result"]


def evaluate(page, expression):
    result = command(page, "Runtime.evaluate", {
        "expression":expression, "awaitPromise":True, "returnByValue":True
    }, timeout=95)
    assert "exceptionDetails" not in result, result
    return result["result"].get("value")


def windows(pid):
    user32 = ctypes.windll.user32
    winenum = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    rows = []
    @winenum
    def collect(hwnd, _):
        owner = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value == pid and user32.IsWindowVisible(hwnd):
            title = ctypes.create_unicode_buffer(256)
            user32.GetWindowTextW(hwnd, title, len(title))
            if title.value:
                rows.append((hwnd, title.value))
        return True
    user32.EnumWindows(collect, 0)
    return rows


PREPARE = """
(async () => {
  const pause=()=>new Promise(r=>setTimeout(r,80));
  for(let i=0;i<100 && !(window.PaperStore && window.MathBankClient?.desktop);i++) await pause();
  const values=new FormData();
  values.set('content','合成答题卡预览：设 $x=1$，求 $x+1$。');
  values.set('question_type','detailed_answer'); values.set('difficulty','normal');
  values.set('answer_markdown','$2$');
  const create=await (await fetch('/api/questions',{method:'POST',body:values})).json();
  if (!create.question?.id) throw Error('cannot create isolated question');
  addToCart(create.question.id,12);
  document.getElementById('appNavPaper').click();
  updatePaperMeta('title','合成答题卡窗口验收');
  updatePaperMeta('paper_type','exam_19');
  for(let i=0;i<100&&!document.querySelector('.paper-answer-sheet-action:not(:disabled)');i++) await pause();
  if(!document.querySelector('.paper-answer-sheet-action:not(:disabled)')) throw Error('answer card UI missing');
  let beforeOpen=window.open;
  window.open=(...args)=>{const result=beforeOpen(...args); window.fixturePopupBlocked=result===null; return result;};
  const beforeFetch=window.fetch;
  window.fetch=async(...args)=>{
     const response=await beforeFetch(...args);
     if (String(args[0]).includes('/api/paper/export/pdf')){
        const bytes = response.ok ? new Uint8Array(await response.clone().arrayBuffer()) : [];
        const prefix = Array.from(bytes.slice(0,5));
        let chars='';
        for(let i=0;i<bytes.length;i+=32768) chars+=String.fromCharCode(...bytes.slice(i,i+32768));
        window.fixturePdfBase64=btoa(chars);
        window.fixturePdf={status:response.status,prefix,type:response.headers.get('content-type')};
     }
     return response;
  };
  return true;
})()
"""


def verify_dashboard(page, evidence):
    geometry=evaluate(page,"""(() => {
      const rect=id=>{const r=document.getElementById(id).getBoundingClientRect();
        return {x:r.x,width:r.width,right:r.right};};
      return {width:innerWidth,nav:rect('appNavigation'),shell:rect('appContentShell'),
        first:document.body.firstElementChild?.id,aboutVisible:!!document.getElementById('nativeCompatibilityNote')?.getClientRects().length,
        openText:document.body.innerText.includes('部分 OCR 流程尚未兼容'),
        directNotice:[...document.body.children].some(el => el.tagName==='P' && el.textContent.includes('不启动 Python')),
        label:document.body.innerText.includes('原生候选版')};
    })()""")
    assert geometry["first"]=="appNavigation" and not any(geometry[key] for key in
        ("aboutVisible","openText","directNotice","label")), geometry
    nav,shell=geometry["nav"],geometry["shell"]
    assert abs(nav["x"])<1 and nav["width"]>0 and abs(nav["right"]-shell["x"])<1, geometry
    assert abs(geometry["width"]-shell["right"])<1 and shell["width"]>geometry["width"]*.7, geometry
    if evidence:
        (evidence/"dashboard-after.json").write_text(json.dumps(geometry,indent=2),encoding="utf-8")
        (evidence/"dashboard-after.png").write_bytes(b64decode(command(page,"Page.captureScreenshot",{"format":"png"})["data"]))
    assert evaluate(page,"""(() => {
      document.getElementById('appNavSettings').click();
      document.getElementById('btn-settings-about').click();
      const note=document.querySelector('#settings-tab-about > #nativeCompatibilityNote');
      return Boolean(note?.getClientRects().length &&
        note.textContent.includes('部分 OCR 流程尚未兼容') &&
        note.textContent.includes('不会覆盖旧库或自动重发') && !note.hasAttribute('role'));
    })()"""), "native limits and library guidance remain available under About"
    if evidence:
        (evidence/"settings-about.png").write_bytes(b64decode(command(page,"Page.captureScreenshot",{"format":"png"})["data"]))
    assert evaluate(page,"""(() => {
      document.querySelector('#settingsModal button[onclick="closeSettingsModal()"]').click();
      document.getElementById('appNavImport').click();
      const panel=document.getElementById('nativeDocumentPreview');
      panel.querySelector('summary').click();
      const button=[...panel.querySelectorAll('button')].find(el=>el.textContent==='读取并核对');
      button.click();
      const status=panel.querySelector('[role="status"]');
      return document.body.dataset.workspace==='import' && !!status?.getClientRects().length &&
        status.textContent==='先选择一份文件。' && !button.disabled;
    })()"""), "the local import action still shows its real feedback"
    print(f"Dashboard: nav at x={nav['x']}, workspace {shell['width']}px; About guidance and visible import error verified.",flush=True)


def run(binary, baseline, evidence):
    with tempfile.TemporaryDirectory(prefix="MathBank 答题卡验证 ", ignore_cleanup_errors=True) as directory:
        temp=Path(directory)
        lab=temp/"synthetic"
        binary=Path(shutil.copy2(binary, temp/"MathBank-test.exe"))
        with closing(socket.socket()) as sock:
            sock.bind(("127.0.0.1", 0))
            port=sock.getsockname()[1]
        env={k:v for k,v in os.environ.items() if not k.startswith(("MATHBANK_","WEBVIEW2_")) and
             not k.upper().endswith(("_API_KEY","_TOKEN","_BASE_URL"))}
        env["WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS"]=f"--remote-debugging-port={port} --disable-background-networking"
        proc=subprocess.Popen([binary, "--new-library", lab], cwd=temp, env=env,
                              stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        def targets():
            with urlopen(f"http://127.0.0.1:{port}/json/list",timeout=1) as reply:
                return json.load(reply)
        try:
            main=wait(lambda:next((page["webSocketDebuggerUrl"] for page in targets()
                if page["type"]=="page" and page.get("url","").startswith(("http://tauri.localhost","https://tauri.localhost"))
                and "/paper-preview/" not in page["url"]),None))
            wait(lambda:evaluate(main,"Boolean(window.MathBankClient?.desktop && window.PaperStore)"))
            if not baseline:
                wait(lambda:any(title=="MathBank" for _,title in windows(proc.pid)))
                wait(lambda:evaluate(main,"Boolean(document.getElementById('nativeDocumentPreview'))"))
                if evidence:
                    evidence.mkdir(parents=True,exist_ok=True)
                verify_dashboard(main,evidence)
            assert evaluate(main,PREPARE)
            def click_and_wait(kind="sheet"):
                selector = ".paper-answer-sheet-action" if kind=="sheet" else "button[onclick=\"exportPaperPdf('paper')\"]"
                evaluate(main,f"window.fixturePdf=null; document.querySelector({json.dumps(selector)}).click(); true")
                result=wait(lambda:evaluate(main,"window.fixturePdf"),80)
                assert result=={"status":200,"prefix":[37,80,68,70,45],"type":"application/pdf"},result
            click_and_wait()
            if baseline:
                assert evaluate(main,"window.fixturePopupBlocked === true")
                assert len(windows(proc.pid)) == 1, windows(proc.pid)
                print("Baseline: real answer-card button rendered PDF; window.open returned null; only main window exists.")
                return
            from PIL import Image
            import pymupdf

            def find_view(suffix):
                return next((page for page in targets() if page["type"]=="page" and
                    re.search(r"/paper-preview/\d+/"+re.escape(suffix)+r"$",page["url"])),None)

            def verify_figure(kind, phase):
                suffix = "answer-sheet.pdf" if kind=="sheet" else "paper.pdf"
                label = "答题卡 PDF 预览" if kind=="sheet" else "试卷 PDF 预览"
                visible=wait(lambda:next(((handle,title) for handle,title in windows(proc.pid)
                    if title.endswith(label)),None))
                view=wait(lambda:find_view(suffix))
                assert len(windows(proc.pid))==2, windows(proc.pid)
                endpoint=view["webSocketDebuggerUrl"]
                raw=b64decode(evaluate(main,"window.fixturePdfBase64"))
                with pymupdf.open(stream=raw,filetype="pdf") as pdf:
                    page=pdf[0]
                    dpi=(page.rect.width,page.rect.height)
                    if kind=="sheet":
                        assert len(pdf)==2 and dpi[0]>1100 and dpi[1]>830, (len(pdf), dpi)
                        assert "答题卡" in page.get_text()
                    else:
                        assert dpi[0]<630 and dpi[1]>800, dpi

                def image():
                    response=command(endpoint,"Page.captureScreenshot",{"format":"png"})
                    png=b64decode(response["data"])
                    pic=Image.open(BytesIO(png)).convert("RGB")
                    # Inspect well inside the PDF viewport, excluding the PDF
                    # toolbar, scroll bar and outside edge of the white page.
                    w,h=pic.size
                    middle=pic.crop((w//10,h//10,9*w//10,9*h//10))
                    samples=middle.tobytes()
                    dark = white = pink = 0
                    for red,green,blue in zip(samples[::3],samples[1::3],samples[2::3]):
                        dark += max(red,green,blue)<95
                        white += min(red,green,blue)>242
                        pink += red>170 and red-green>55 and red-blue>25
                    if dark>500 and white>len(samples)*.10 and (kind!="sheet" or pink>400):
                        if evidence:
                            print(f"{phase}: viewport {w}x{h}; dark={dark}, white={white}, pink={pink}",flush=True)
                        return png
                    if evidence:
                        (evidence/f"{phase}-last-incomplete.png").write_bytes(png)
                    return None

                png=wait(image,25)
                if evidence:
                    (evidence/f"{phase}.png").write_bytes(png)
                    (evidence/f"{phase}.pdf").write_bytes(raw)
                # The preview is an owned native window, not an in-page tab.
                user32=ctypes.WinDLL("user32",use_last_error=True)
                user32.PostMessageW.argtypes=(wintypes.HWND,wintypes.UINT,wintypes.WPARAM,wintypes.LPARAM)
                user32.PostMessageW.restype=wintypes.BOOL
                assert user32.PostMessageW(visible[0],0x0010,0,0)
                wait(lambda:not any(hwnd==visible[0] for hwnd,_ in windows(proc.pid)))
                wait(lambda:find_view(suffix) is None)
                assert evaluate(main,"document.body.dataset.workspace==='paper' && Boolean(window.PaperStore.cart.length)")
                return view["url"]

            first=verify_figure("sheet","answer-card-first")
            click_and_wait()
            assert verify_figure("sheet","answer-card-reopened") != first
            click_and_wait("paper")
            verify_figure("paper","regular-paper")
            assert evaluate(main,"""
              (async()=>{
                let res=await fetch('/api/paper/export/tex',{method:'POST',headers:{'Content-Type':'application/json'},
                  body:JSON.stringify({title:'合成导出验收',paper_type:'exam_19',questions:window.PaperStore.cart})});
                let bytes=new Uint8Array(await res.arrayBuffer());
                return res.ok && bytes[0]===80 && bytes[1]===75 && window.open('about:blank','_blank')===null;
              })()
            """)
            print("Fixed: A3 answer card visible in a separate window, close/reopen passed; parent, A4 paper and TeX export unaffected.")
        finally:
            if proc.poll() is None:
                # Only the fixture process and windows carrying that exact PID.
                try:
                    evaluate(main,"window.MathBankClient.close(false); true")
                    proc.wait(timeout=6)
                except Exception:
                    proc.terminate()
                    proc.wait(timeout=6)


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("binary",type=Path)
    parser.add_argument("--baseline",action="store_true")
    parser.add_argument("--evidence",type=Path)
    args=parser.parse_args()
    if os.name != "nt":
        raise SystemExit("This probe exercises real Windows WebView2.")
    run(args.binary.resolve(strict=True),args.baseline,args.evidence)
