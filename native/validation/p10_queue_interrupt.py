"""Actually stop an isolated Axum process midway through local Word work."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
from urllib.request import Request, urlopen
from uuid import uuid4

from docx import Document
from PIL import Image, ImageDraw

from .p10_pdf_window import wait
from .p10_web import Bootstrap, reserve_port


def source():
    doc = Document()
    p = doc.add_paragraph("1. 逐张核对合成示意图。")
    for i in range(12):
        png = BytesIO()
        image = Image.new("RGB", (3072, 2048), (240, 230, 220+i))
        ImageDraw.Draw(image).rectangle((300, 300, 1000+i, 800), fill="navy")
        image.save(png, format="PNG")
        png.seek(0)
        p.add_run().add_picture(png)
    doc.add_paragraph("2. 第二道合成题没有配图。")
    data = BytesIO()
    doc.save(data)
    return data.getvalue()


@contextmanager
def instance(cli, lab, env):
    port = reserve_port()
    base = f"http://127.0.0.1:{port}"
    child = subprocess.Popen([cli, "serve", lab, "--port", str(port)], cwd=cli.parent, env=env,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    def ready():
        with urlopen(base+"/healthz", timeout=1) as reply:
            return json.load(reply)["ready"]
    try:
        wait(ready)
        bootstrap = Bootstrap()
        with urlopen(base, timeout=2) as reply:
            bootstrap.feed(reply.read().decode())
        assert bootstrap.token
        def request(path, *, method="GET", body=None, content_type=None):
            headers = {"X-Local-Token": bootstrap.token}
            if content_type:
                headers["Content-Type"] = content_type
            with urlopen(Request(base+path, method=method, data=body, headers=headers), timeout=75) as reply:
                raw = reply.read()
                return json.loads(raw) if reply.headers["Content-Type"].startswith("application/json") else raw
        yield child, request
    finally:
        if child.poll() is None:
            child.terminate()
            child.wait(8)


def run(desktop, cli):
    with tempfile.TemporaryDirectory(prefix="MathBank 队列中断验证 ", ignore_cleanup_errors=True) as root:
        root = Path(root)
        lab = root/"synthetic"
        desktop = Path(shutil.copy2(desktop, root/"MathBank.exe"))
        cli = Path(shutil.copy2(cli, root/"mathbank-cli.exe"))
        env = {k:v for k,v in os.environ.items() if not k.upper().startswith(("MATHBANK_", "PYTHON", "NODE"))
               and not k.upper().endswith(("_API_KEY", "_TOKEN", "_BASE_URL"))}
        windows = Path(env.get("SystemRoot", r"C:\Windows"))
        env["PATH"] = os.pathsep.join(map(str, (windows/"System32", windows)))
        subprocess.run([desktop, "--check", "--new-library", lab], env=env, cwd=root,
                       capture_output=True, check=True, timeout=30)
        original = source()
        request_id = str(uuid4())
        task = "/api/native-document-queue/"+request_id
        state = lab/".system_generated/native-document-queue"/request_id
        multipart = (b'--Fixture\r\nContent-Disposition: form-data; name="file"; filename="original.docx"\r\n'
                     b'Content-Type: application/vnd.openxmlformats-officedocument.wordprocessingml.document\r\n\r\n'
                     +original+b'\r\n--Fixture--\r\n')
        with instance(cli, lab, env) as (process, request):
            assert request(task, method="POST", body=multipart, content_type="multipart/form-data; boundary=Fixture")["task_id"] == request_id
            assert request(task)["status"] == "queued"
            with ThreadPoolExecutor(1) as thread:
                outstanding = thread.submit(request, task+"/run", method="POST")
                start = time.monotonic()
                while not (state/"started").is_file():
                    assert not outstanding.done() and time.monotonic()-start < 12, "worker never started"
                    time.sleep(.002)
                assert not (state/"result.json").exists(), "worker finished before stop"
                process.terminate()
                process.wait(8)
                # A hard stop changes the connection, not the durable acceptance.
                assert outstanding.exception(timeout=10) is not None
            assert not (state/"result.json").exists() and sha256((state/"source.bin").read_bytes()).digest() == sha256(original).digest()
        with instance(cli, lab, env) as (_, request):
            stopped = request(task)
            assert stopped["status"] == "interrupted" and stopped["can_retry_local"] and stopped["data"] == []
            assert request(task+"/source") == original and request("/api/stats")["total_count"] == 0
            assert request(task)["status"] == "interrupted" and not (state/"result.json").exists()
            result = request(task+"/run", method="POST")
            assert result["status"] == "completed" and len(result["data"]) == 2 and result["saved_cards"] == {}, result.get("error")
            assert request(task)["data"] == result["data"] and request("/api/stats")["total_count"] == 0
        print("Stopped the actual local worker after its durable start and before result. Restart observed interrupted; explicit retry alone yielded two unsaved cards with the original ID.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("desktop", type=Path)
    parser.add_argument("cli", type=Path)
    options = parser.parse_args()
    run(options.desktop, options.cli)
