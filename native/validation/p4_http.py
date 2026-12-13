"""Exercise the real browser transport and lazy cards on a synthetic bank."""
import argparse
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time

from .baseline import LAB, PROJECT_ROOT
from .browser import SERVER, health
from .desktop import prepare
from .measure import require


def check(page, url, width, expected):
    page.set_viewport_size({"width": width, "height": 900})
    page.goto(url, wait_until="domcontentloaded")
    require(page.evaluate("window.MathBankClient.desktop === false"), "browser transport")
    page.evaluate("window.selectWorkspace('bank', '题库')")
    cards = page.locator("#questionsList .bank-question-card")
    cards.first.locator(".katex-html").first.wait_for(state="attached")
    require(cards.count() == 20, "first page")
    page.wait_for_function("document.querySelector('#questionsList .bank-question-card img')?.naturalWidth > 0")
    cards.last.scroll_into_view_if_needed()
    cards.last.locator(".katex-html").first.wait_for(state="attached")
    page.evaluate("""() => {
      const field = document.getElementById('searchInput');
      field.dispatchEvent(new CompositionEvent('compositionstart'));
      field.value = '函数';
      field.dispatchEvent(new InputEvent('input', {bubbles:true,isComposing:true}));
    }""")
    with page.expect_response(lambda r: "/api/questions?" in r.url and "%E5%87%BD%E6%95%B0" in r.url) as result:
        page.evaluate("""() => {
          const field = document.getElementById('searchInput');
          field.dispatchEvent(new CompositionEvent('compositionend'));
          field.dispatchEvent(new KeyboardEvent('keydown', {key:'Enter'}));
        }""")
    require(result.value.status == 200 and result.value.json() == expected, "browser search")
    page.wait_for_function("!document.querySelector('#questionsList[aria-busy=true]')")
    page.evaluate("""() => {
        const field = document.getElementById('editAnswerMarkdown');
        field.value = '$x^2+77$';
        field.dispatchEvent(new Event('input', {bubbles:true}));
    }""")
    page.wait_for_function("""['answerPreview','paperAnalysisContent'].every(id =>
        document.querySelector('#'+id+' .katex')?.textContent.includes('77'))""")
    require(page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1"), "page overflow")
    print(f"{width}px HTTP, sidebar, math and preview passed", flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("run")
    parser.add_argument("--channel", default="msedge")
    args = parser.parse_args()
    require(bool(re.fullmatch(r"p0-[a-zA-Z0-9_-]+", args.run)), "P0 run name")
    from playwright.sync_api import sync_playwright

    db = (LAB / args.run / "10000/bank.db").resolve(strict=True)
    require(db.is_relative_to(LAB.resolve()), "P0 fixture path")
    expected = json.loads(db.with_name("api.json").read_text(encoding="utf-8"))["/api/questions?page=1&q=函数"]
    root = prepare()
    for name in ("main.py", "static/index.html", "static/js/api.js", "static/js/client.js",
                 "static/js/editor.js", "static/js/paper.js"):
        shutil.copyfile(PROJECT_ROOT / name, root / name)
    shutil.copyfile(db, root / "math_question_bank.db")
    image = "static/uploads/0123456789abcdef0123456789abcdef.png"
    (root / image).parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(db.parents[1] / "source" / image, root / image)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    url = f"http://127.0.0.1:{port}"
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("MATHBANK_", "PYTHON"))}
    with sync_playwright() as driver, (root / "http.log").open("wb") as log:
        browser = driver.chromium.launch(channel=args.channel, headless=True)
        process = subprocess.Popen([sys.executable, "-B", "-X", "utf8", "-c", SERVER, str(port)],
                                   cwd=root, stdin=subprocess.PIPE, stdout=log, stderr=log, env=env)
        try:
            health(process, url, time.monotonic() + 60)
            for width in (1440, 375):
                page = browser.new_page()
                page.set_default_timeout(12000)
                page.route("**/*", lambda r: r.continue_() if r.request.url.startswith(url + "/") else r.abort())
                check(page, url, width, expected)
                page.screenshot(path=root / f"browser-{width}.png")
                page.close()
        finally:
            browser.close()
            process.stdin.close()
            process.wait(timeout=60)


if __name__ == "__main__":
    main()
