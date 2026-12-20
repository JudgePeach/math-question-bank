"""Real WebView2 check of image-source review only, leaving the existing OCR route alone."""
import argparse
from base64 import b64encode
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
from urllib.request import urlopen

from PIL import Image, ImageDraw

from .p10_pdf_window import evaluate, wait
from .p10_web import reserve_port


def fixture():
    image = Image.new("RGB", (480, 225), "white")
    draw = ImageDraw.Draw(image)
    draw.text((30, 26), "Source image only: x^2 + 1", fill="black")
    draw.polygon([(224, 170), (330, 67), (400, 170)], outline="navy", width=4)
    png, jpg = BytesIO(), BytesIO()
    image.save(png, format="PNG")
    image.save(jpg, format="JPEG", quality=92)
    return png.getvalue(), jpg.getvalue()


def launch(exe, temp, begin, exercise):
    lab = temp / "synthetic"
    port = reserve_port()
    env = {k: v for k, v in os.environ.items() if not k.startswith(("MATHBANK_", "WEBVIEW2_"))
           and not k.upper().endswith(("_API_KEY", "_TOKEN", "_BASE_URL"))}
    env["WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS"] = (
        f"--remote-debugging-port={port} --disable-background-networking"
    )
    with subprocess.Popen([exe, "--new-library" if begin else "--library", lab],
                          cwd=temp, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as proc:
        doc = None
        def endpoint():
            with urlopen(f"http://127.0.0.1:{port}/json/list", timeout=1) as resp:
                return next((row["webSocketDebuggerUrl"] for row in json.load(resp)
                             if row["type"] == "page" and "tauri.localhost" in row["url"]), None)
        try:
            doc = wait(endpoint)
            wait(lambda: evaluate(doc, "Boolean(window.MathBankClient?.desktop && document.getElementById('nativeOcrSourceReview'))"))
            exercise(doc, lab)
        finally:
            if proc.poll() is None:
                try:
                    if doc:
                        evaluate(doc, "window.MathBankClient.close(false); true")
                    proc.wait(6)
                except Exception:
                    proc.terminate()
                    proc.wait(6)


def check_ui(doc, lab, png, jpg):
    png64, jpg64 = [b64encode(raw).decode() for raw in (png, jpg)]
    digest = sha256(png).hexdigest()
    cache = lab / ".system_generated/native-ocr-sources"
    assert evaluate(doc, """(() => {
      document.getElementById('appNavImport').click();
      const panel=document.getElementById('nativeOcrSourceReview');
      panel.querySelector('summary').click();
      window.ocrSourceStatus=()=>panel.querySelector('[role=status]').textContent;
      window.ocrSourceButton=prefix=>Array.from(panel.querySelectorAll('button')).find(b=>b.textContent.startsWith(prefix));
      window.ocrSelect=(bytes,name)=>{
        const choose=panel.querySelector('input'), data=new DataTransfer();
        data.items.add(new File([Uint8Array.from(atob(bytes),c=>c.charCodeAt(0))],name));
        choose.files=data.files;
        choose.dispatchEvent(new Event('change',{bubbles:true}));
        ocrSourceButton('核对原图').click();
      };
      return panel.open && panel.textContent.includes('不识字');
    })()""")
    evaluate(doc, f"ocrSelect('{jpg64}','source.jpg'); true")
    wait(lambda: evaluate(doc, "ocrSourceStatus().includes('已核验 JPG · 480 × 225')"))
    assert not cache.exists()
    evaluate(doc, f"ocrSelect('{png64}','source.png'); true")
    wait(lambda: evaluate(doc, f"ocrSourceStatus().includes('{digest}') && ocrSourceStatus().includes('未写入文件')"))
    assert not cache.exists()
    wait(lambda: evaluate(doc, """document.querySelector('#nativeOcrSourceReview img').naturalWidth===480"""))
    evaluate(doc, "window.confirm=()=>false; ocrSourceButton('保留逐字节原图').click(); true")
    assert not cache.exists()
    evaluate(doc, "window.confirm=()=>true; ocrSourceButton('保留逐字节原图').click(); true")
    wait(lambda: evaluate(doc, "ocrSourceStatus().includes('完整字节保留') && !ocrSourceButton('另存保留').hidden"))
    assert (cache / (digest + ".raster")).read_bytes() == png
    assert evaluate(doc, """(() => {
      const client=window.MathBankClient;
      window.MathBankClient={...client, save:async(blob,name)=>{
        window.ocrDownloaded=[name,btoa(String.fromCharCode(...new Uint8Array(await blob.arrayBuffer())))];
        return true;
      }};
      ocrSourceButton('另存保留').click();
      return true;
    })()""")
    assert wait(lambda: evaluate(doc, "window.ocrDownloaded")) == ["OCR-原图.png", png64]
    assert evaluate(doc, "(async()=> (await (await fetch('/api/stats')).json()).total_count===0)()")


def check_reopen(doc, lab, png):
    digest = sha256(png).hexdigest()
    assert evaluate(doc, f"""(async()=>{{
      const r=await window.MathBankClient.fetch('/api/import/ocr-source/{digest}');
      const bytes=new Uint8Array(await r.arrayBuffer());
      return r.ok && r.headers.get('cache-control')==='private, no-store'
          && r.headers.get('content-disposition').startsWith('attachment;')
          && btoa(String.fromCharCode(...bytes))==='{b64encode(png).decode()}';
    }})()""")
    assert (lab / ".system_generated/native-ocr-sources" / (digest + ".raster")).read_bytes() == png
    assert evaluate(doc, "(async()=> (await (await fetch('/api/stats')).json()).total_count===0)()")


def main(binary):
    with tempfile.TemporaryDirectory(prefix="MathBank 原图核对 ", ignore_cleanup_errors=True) as area:
        temp = Path(area)
        exe = Path(shutil.copy2(binary, temp / "MathBank-OCR-Proof.exe"))
        png, jpg = fixture()
        launch(exe, temp, True, lambda doc, lab: check_ui(doc, lab, png, jpg))
        launch(exe, temp, False, lambda doc, lab: check_reopen(doc, lab, png))
    print("WebView2: PNG/JPEG displayed, preflight kept nothing, explicit retention/reopen and download bytes match; no recognized text or questions.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("binary", type=Path)
    main(parser.parse_args().binary)
