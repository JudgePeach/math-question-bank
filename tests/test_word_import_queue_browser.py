"""Actual IndexedDB and question writes in a source-only disposable app."""
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import time
import urllib.request

import pytest

ROOT = Path(__file__).resolve().parents[1]
pytestmark = pytest.mark.skipif(os.environ.get("MATHBANK_TEST_BROWSER") != "1", reason="opt-in Playwright queue regression")


def test_word_queue_browser(tmp_path):
    root = tmp_path / "app"
    root.mkdir()
    shutil.copy2(ROOT / "main.py", root / "main.py")
    for directory in ("mathbank", "templates", "static"):
        shutil.copytree(ROOT / directory, root / directory,
            ignore=shutil.ignore_patterns("__pycache__", "uploads", "test_uploads", "*.pyc"))
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    env = os.environ.copy()
    for key in ("PYTHONPATH", "MATHBANK_DATA_DIR"):
        env.pop(key, None)
    url = f"http://127.0.0.1:{port}"
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    options = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
    with (tmp_path / "server.log").open("w", encoding="utf-8") as log:
        server = subprocess.Popen([sys.executable, "-B", "-m", "uvicorn", "main:app", "--host", "127.0.0.1", "--port", str(port)],
                                  cwd=root, env=env, stdout=log, stderr=subprocess.STDOUT, **options)
        try:
            for _ in range(200):
                try:
                    with opener.open(url + "/healthz", timeout=1) as response:
                        if json.load(response).get("ready"):
                            break
                except (OSError, ValueError):
                    pass
                if server.poll() is not None:
                    pytest.fail((tmp_path / "server.log").read_text(encoding="utf-8"))
                time.sleep(0.1)
            else:
                pytest.fail("Isolated app did not become ready")
            result = subprocess.run([shutil.which("node") or "node", str(ROOT / "tests/word_import_queue_browser.cjs"), url, str(tmp_path)],
                                    env=env, capture_output=True, text=True, encoding="utf-8", timeout=150)
            assert result.returncode == 0, result.stdout + result.stderr
        finally:
            server.terminate()
            try:
                server.wait(timeout=10)
            except subprocess.TimeoutExpired:
                server.kill()
                server.wait(timeout=5)
