"""Actual Windows UI checks for historic PDF drafts and opted-in Poppler text."""
import argparse
from base64 import b64encode
from contextlib import contextmanager
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
from urllib.request import urlopen

import pymupdf

from .p10_historic_documents import generate_fixture, snapshot
from .p10_pdf_window import evaluate, wait
from .p10_web import reserve_port


@contextmanager
def app(binary, lab, *, new, poppler=None):
    env = {k:v for k,v in os.environ.items() if not k.upper().startswith(("MATHBANK_", "WEBVIEW2_"))
           and not k.upper().endswith(("_API_KEY", "_TOKEN", "_BASE_URL"))}
    port = reserve_port()
    env["WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS"] = f"--remote-debugging-port={port} --disable-background-networking"
    if poppler:
        env["MATHBANK_POPPLER_BIN"] = str(poppler.resolve(strict=True))
    process = subprocess.Popen([binary, "--new-library" if new else "--library", lab], env=env,
                               cwd=binary.parent, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    page = None
    def endpoint():
        with urlopen(f"http://127.0.0.1:{port}/json/list", timeout=1) as response:
            return next((row["webSocketDebuggerUrl"] for row in json.load(response)
                         if row["type"] == "page" and "tauri.localhost" in row["url"]), None)
    try:
        page = wait(endpoint)
        wait(lambda: evaluate(page, "Boolean(window.MathBankClient?.desktop && window.MathBankDocumentQueue)"))
        evaluate(page, "window.confirm=()=>true; document.getElementById('appNavImport').click(); true")
        yield page
    finally:
        if process.poll() is None:
            try:
                if page:
                    evaluate(page, "window.MathBankClient.close(false); true")
                process.wait(8)
            except Exception:
                process.terminate()
                process.wait(8)


def historical(binary, temp):
    working = temp/"frozen history"
    working.mkdir()
    lab, _scripts, _args, _env, expected = generate_fixture(working)
    projects = lab/".system_generated/document_projects"
    before = snapshot(projects)
    # Opt-in is written by this driver only to the isolated generated library.
    (lab/".env").write_text("MATHBANK_NATIVE_HISTORIC_DOCS_READ=1\n", encoding="ascii")
    with app(binary, lab, new=False) as page:
        wait(lambda: evaluate(page, "Boolean(document.getElementById('nativeHistoricProjectRecovery'))"))
        evaluate(page, "document.getElementById('nativeHistoricProjectRecovery').open=true; true")
        wait(lambda: evaluate(page, """[...document.querySelectorAll('#nativeHistoricProjectRecovery button')]
             .filter(b=>b.textContent==='查看只读稿').length===2"""))
        assert evaluate(page, """(async()=>{
          const p=document.getElementById('nativeHistoricProjectRecovery');
          const buttons=[...p.querySelectorAll('button')].filter(b=>b.textContent==='查看只读稿');
          for(const b of buttons){
            b.click();
            for(let k=0;k<60&&b.disabled;k++)await new Promise(resolve=>setTimeout(resolve,50));
            const body=p.innerText;
            if(body.includes('手动保存的校对稿')) {
              return body.includes('老师逐页校对稿') && body.includes('保存 PDF 原件') &&
                body.includes('保存只读核对稿') && !body.includes('机器原稿，不能覆盖人工稿');
            }
          }
          return false;
        })()""")
        raw = (projects/expected["first"]/"source.bin").read_bytes()
        actual = evaluate(page, f"""(async()=>{{
          const response=await fetch('/api/document-projects/{expected["first"]}/source');
          const bytes=new Uint8Array(await response.arrayBuffer());
          return response.ok&&btoa(String.fromCharCode(...bytes))==={json.dumps(b64encode(raw).decode())};
        }})()""")
        assert actual and snapshot(projects) == before, "read-only view changed historical evidence"
    assert snapshot(projects) == before
    print("History GUI: manual draft and page corrections read via actual opt-in panel; no legacy files or mtimes changed.")


def poppler_reference(binary, temp, poppler):
    with pymupdf.open() as doc:
        for i in range(1, 4):
            page = doc.new_page()
            if i != 3:
                page.insert_text((70, 90), f"{i}. Portable reference text from original page {i}.")
        original = doc.tobytes()
    with app(binary, temp/"new isolated library", new=True, poppler=poppler) as page:
        encoded = json.dumps(b64encode(original).decode())
        evaluate(page, f"""(() => {{
          const selected=new DataTransfer();
          const bytes=Uint8Array.from(atob({encoded}), c=>c.charCodeAt(0));
          selected.items.add(new File([bytes],'portable-reference.pdf'));
          const input=document.getElementById('documentQueueFiles');
          input.files=selected.files;input.dispatchEvent(new Event('change',{{bubbles:true}}));
          return true;
        }})()""")
        wait(lambda: evaluate(page, "Boolean(document.querySelector('#documentQueueList li input')) && !MathBankDocumentQueue.active()"))
        evaluate(page, """const range=document.querySelector('#documentQueueList li input');
          range.value='2-3';range.dispatchEvent(new Event('input',{bubbles:true}));
          document.getElementById('documentQueueStart').click(); true""")
        wait(lambda: evaluate(page, """[...document.querySelectorAll('#documentQueueList li summary')]
            .some(node=>node.textContent.includes('核对 PDF 页文字')) && !MathBankDocumentQueue.active()"""))
        assert evaluate(page, """(() => {
          const row=document.querySelector('#documentQueueList li');
          const details=[...row.querySelectorAll('details')].find(d=>d.querySelector('summary').textContent.includes('核对 PDF 页文字'));
          details.open=true;
          return details.innerText.includes('原件第 2 页') && details.innerText.includes('text from original page 2') &&
             !details.innerText.includes('text from original page 1') &&
             ![...row.querySelectorAll('button')].some(b=>b.textContent==='查看题目');
        })()""")
        assert evaluate(page, """(() => {
          const row=document.querySelector('#documentQueueList li');
          window.recoveryFixturePanel=[...row.querySelectorAll('details')]
              .find(d=>d.querySelector('summary').textContent==='查看 PDF 选页恢复');
          if(!window.recoveryFixturePanel)return false;
          window.recoveryFixturePanel.open=true;
          return true;
        })()""")
        wait(lambda: evaluate(page, """Boolean(recoveryFixturePanel.querySelector('input[type=checkbox]'))"""))
        assert evaluate(page, """(() => {
          const boxes=recoveryFixturePanel.querySelectorAll('input[type=checkbox]');
          if(boxes.length!==1||!boxes[0].parentElement.textContent.includes('第 3 页'))return false;
          boxes[0].checked=true;
          [...recoveryFixturePanel.querySelectorAll('button')].find(b=>b.textContent==='重新核对所选页').click();
          return true;
        })()""")
        wait(lambda: evaluate(page, "recoveryFixturePanel.innerText.includes('请求回执已保存')"))
        assert evaluate(page, "recoveryFixturePanel.innerText.includes('原件第 3 页')")
        assert evaluate(page, "(async()=> (await (await fetch('/api/stats')).json()).total_count===0)()")
    print("Portable GUI + installed Poppler: page 2 shown verbatim; rechecked only page 3 as separate evidence; no cards or writes.")


def main(binary, poppler):
    with tempfile.TemporaryDirectory(prefix="MathBank 历史找回 ", ignore_cleanup_errors=True) as root:
        temp = Path(root)
        exe = Path(shutil.copy2(binary, temp/"MathBank.exe"))
        historical(exe, temp)
        if poppler:
            poppler_reference(exe, temp, poppler)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("binary", type=Path)
    parser.add_argument("--poppler-bin", type=Path)
    args = parser.parse_args()
    main(args.binary, args.poppler_bin)
