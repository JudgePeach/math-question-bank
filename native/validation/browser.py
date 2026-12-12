"""Measure process startup, idle RSS and real bank rendering on a synthetic copy."""

import argparse
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

from .baseline import LAB, REVISION, checkout, write_json
from .measure import require, stats

SERVER = """
import sys, threading, uvicorn
server = uvicorn.Server(uvicorn.Config("main:app", host="127.0.0.1",
                         port=int(sys.argv[1]), log_level="warning"))
def stop():
    sys.stdin.readline()
    server.should_exit = True
threading.Thread(target=stop, daemon=True).start()
server.run()
"""


def health(process, url, deadline):
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    while time.monotonic() < deadline and process.poll() is None:
        try:
            with opener.open(url + "/healthz", timeout=2) as response:
                if json.load(response)["ready"]:
                    break
        except OSError:
            time.sleep(0.05)
    else:
        raise RuntimeError("isolated server did not start")
    with opener.open(url + "/api/version", timeout=5) as response:
        require(json.load(response)["current_version"] == "3.1.1", "unexpected version")


def load(page, url, size):
    page.goto(url, wait_until="domcontentloaded")
    page.evaluate("window.selectWorkspace('bank', '题库')")
    card = "#questionsList .bank-question-card"
    page.wait_for_selector(f"{card}[data-id='{size}'] .katex-html", state="visible")
    page.wait_for_function(
        """async selector => {
        const cards = [...document.querySelectorAll(selector)];
        if (cards.length !== 20 || cards.some(c => !c.querySelector('.katex-html'))) return false;
        await document.fonts.ready;
        return cards[0].offsetWidth > 0 && cards[0].offsetHeight > 0;
    }""",
        arg=card,
    )


def measure(run, size, count, channel):
    import psutil
    from playwright.sync_api import sync_playwright

    work = Path(tempfile.mkdtemp(prefix="browser-", dir=run))
    source = work / "source"
    checkout(source)
    uploads = Path("static/uploads")
    image = uploads / "0123456789abcdef0123456789abcdef.png"
    (source / uploads).mkdir(exist_ok=True, parents=True)
    shutil.copyfile(run / "source" / image, source / image)
    shutil.copyfile(run / str(size) / "bank.db", source / "math_question_bank.db")
    readings = {key: [] for key in ("ready_ms", "bank_ms", "rss_mib", "warm_page_ms", "search_ms")}
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.upper().startswith(
            ("MATHBANK_", "PYTHON", "OPENAI_", "ANTHROPIC_", "PDF_OCR_", "PYTEST_")
        )
    }
    with sync_playwright() as automation, (work / "service.log").open("wb") as log:
        browser = automation.chromium.launch(channel=channel, headless=True)
        for i in range(count):
            with socket.socket() as s:
                s.bind(("127.0.0.1", 0))
                port = s.getsockname()[1]
            url = f"http://127.0.0.1:{port}"
            page = browser.new_page(viewport={"width": 1440, "height": 950})
            page.route(
                "**/*", lambda r: r.continue_() if r.request.url.startswith(url + "/") else r.abort()
            )
            start = time.monotonic()
            proc = subprocess.Popen(
                [sys.executable, "-B", "-X", "utf8", "-c", SERVER, str(port)],
                stdin=subprocess.PIPE,
                stdout=log,
                stderr=log,
                cwd=source,
                env=env,
            )
            try:
                health(proc, url, start + 60)
                readings["ready_ms"].append(1000 * (time.monotonic() - start))
                load(page, url, size)
                readings["bank_ms"].append(1000 * (time.monotonic() - start))
                if i == 0:
                    page.screenshot(path=work / "bank.png")
                warm = time.monotonic()
                load(page, url, size)
                readings["warm_page_ms"].append((time.monotonic() - warm) * 1000)
                search = page.locator("#searchInput")
                search.fill("函数")
                begin = time.monotonic()
                search.press("Enter")
                page.wait_for_selector(
                    f"#questionsList [data-id='{size - 95}'] .katex-html", state="attached"
                )
                page.evaluate("new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))")
                readings["search_ms"].append((time.monotonic() - begin) * 1000)
                root = psutil.Process(proc.pid)
                service = next(
                    (child for child in root.children() if "python" in child.name().lower()), root
                )
                for _ in range(90):
                    if service.cpu_percent(interval=0.5) < 3:
                        break
                else:
                    raise RuntimeError("backend did not idle")
                readings["rss_mib"].append(service.memory_info().rss / 2**20)
                write_json(work / "browser.json", {k: stats(v) for k, v in readings.items()})
                print(work.name, i + 1, {k: round(v[-1], 1) for k, v in readings.items()}, flush=True)
            finally:
                page.close()
                proc.stdin.close()
                require(proc.wait(timeout=60) == 0, "unclean server exit")
        browser.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("run")
    parser.add_argument("--size", type=int, default=10000)
    parser.add_argument("--count", type=int, default=5)
    parser.add_argument("--channel", default="msedge" if os.name == "nt" else "chrome")
    args = parser.parse_args()
    require(
        re.fullmatch(r"p0-[a-z0-9_-]+", args.run)
        and args.count > 0
        and args.size >= 100
        and args.size % 5 == 0,
        "invalid run",
    )
    run = LAB / args.run
    require(json.loads((run / "source.json").read_text("utf-8"))["revision"] == REVISION, "revision")
    sys.path.insert(0, str(LAB / "qa-tools"))
    measure(run, args.size, args.count, args.channel)


if __name__ == "__main__":
    main()
