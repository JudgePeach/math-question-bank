"""Source-only server using Docker's bind/data settings; no production data."""
import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys
import time

import requests

from test_ai_responses import FINAL, gateway


ROOT = Path(__file__).resolve().parents[1]


def copy_source(destination):
    destination.mkdir()
    shutil.copy2(ROOT / "main.py", destination / "main.py")
    for name in ("mathbank", "static", "templates"):
        shutil.copytree(ROOT / name, destination / name,
                        ignore=shutil.ignore_patterns("uploads", "test_uploads", "__pycache__", "*.pyc", ".env*", "*.db*"))
    (destination / "scripts").mkdir()
    for name in ("__init__.py", "serve.py"):
        shutil.copy2(ROOT / "scripts" / name, destination / "scripts" / name)


def test_foreground_server_persists_settings_images_and_restarts(tmp_path):
    source, data = tmp_path / "app", tmp_path / "data"
    copy_source(source)
    data.mkdir()
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    environment = {key: value for key, value in os.environ.items()
                   if not key.startswith(("MATHBANK_", "ZHONGZHAN_")) and key != "PYTHONPATH"}
    environment.update(MATHBANK_DATA_DIR=str(data), MATHBANK_HOST="0.0.0.0", MATHBANK_PORT=str(port))
    url = f"http://127.0.0.1:{port}"
    session = requests.Session()
    session.trust_env = False
    events = [{"type": "response.output_text.delta", "delta": "答案：$x=2$"},
              {"type": "response.completed", "response": FINAL}]
    with gateway(events) as (upstream, received):
        for turn in range(2):
            with (tmp_path / f"server-{turn}.log").open("w", encoding="utf-8") as log:
                process = subprocess.Popen([sys.executable, "-B", "-m", "scripts.serve"],
                                           cwd=source, env=environment, stdout=log, stderr=subprocess.STDOUT)
                try:
                    deadline = time.monotonic() + 40
                    while True:
                        assert process.poll() is None, (tmp_path / f"server-{turn}.log").read_text(encoding="utf-8")
                        try:
                            if session.get(url + "/healthz", timeout=1).json().get("ready"):
                                break
                        except requests.RequestException:
                            pass
                        assert time.monotonic() < deadline, (tmp_path / f"server-{turn}.log").read_text(encoding="utf-8")
                        time.sleep(0.1)
                    html = session.get(url + "/", timeout=5).text
                    assert 'id="settingsZhongzhanGptProtocol"' in html
                    assert "settingsCodexKey" not in html
                    token = json.loads(re.search(r'window\.__localToken\s*=\s*("[^"]+")', html).group(1))
                    session.headers["X-Local-Token"] = token
                    version = session.get(url + "/api/version", timeout=5).json()
                    if turn == 0:
                        result = session.post(url + "/api/settings/save", data={
                            "zhongzhan_gpt_api_protocol": "responses", "zhongzhan_gpt_key": upstream["ZHONGZHAN_GPT_API_KEY"], "zhongzhan_gpt_base_url": upstream["ZHONGZHAN_GPT_BASE_URL"],
                            "zhongzhan_gpt_ocr_model": "custom-vision:high", "prefer_solve_model": "ZHONGZHAN_GPT/custom:high",
                        }, timeout=5)
                        assert result.status_code == 200, result.text
                        # New fields must survive old clients and masked saves.
                        result = session.post(url + "/api/settings/save", data={
                            "zhongzhan_gpt_key": "••••••••", "zhongzhan_gpt_base_url": upstream["ZHONGZHAN_GPT_BASE_URL"],
                            "zhongzhan_gpt_ocr_model": "custom-vision:high", "prefer_solve_model": "ZHONGZHAN_GPT/custom:high"}, timeout=5)
                        assert result.status_code == 200
                        from PIL import Image
                        Image.new("RGB", (5, 7), "red").save(data / "static/uploads/synthetic.png")
                    settings = session.get(url + "/api/settings", timeout=5).json()
                    assert "••••" in settings["zhongzhan_gpt_key"]
                    assert settings["zhongzhan_gpt_api_protocol"] == "responses"
                    assert settings["zhongzhan_gpt_base_url"] == upstream["ZHONGZHAN_GPT_BASE_URL"]
                    expected_ocr = "custom:high" if turn and os.getenv("MATHBANK_TEST_SETTINGS_BROWSER") == "1" else "custom-vision:high"
                    assert settings["zhongzhan_gpt_ocr_model"] == expected_ocr
                    assert session.get(url + "/static/uploads/synthetic.png", timeout=5).status_code == 200
                    assert session.get(url + "/static/js/api.js", timeout=5).status_code == 200
                    if turn == 0 and os.getenv("MATHBANK_TEST_SETTINGS_BROWSER") == "1":
                        result = subprocess.run(["node", str(ROOT / "tests/relay_settings_browser.cjs"), url],
                                                capture_output=True, text=True, encoding="utf-8", timeout=60)
                        assert result.returncode == 0, result.stdout + result.stderr
                    for stream in ("false", "true"):
                        answer = session.post(url + "/api/ai/solve", data={"content": "求解", "stream": stream}, timeout=5)
                        assert answer.status_code == 200, answer.text
                        assert "答案：" in answer.text
                        if stream == "false":
                            assert answer.json()["status"] == "success"
                        else:
                            assert '"status": "done"' in answer.text
                    for bad in ("https://user:password@example.test/v1", "https://example.test/v1?token=private"):
                        assert session.post(url + "/api/settings/save", data={"zhongzhan_gpt_base_url": bad}, timeout=5).status_code == 400
                    stopped = session.post(url + "/api/shutdown", headers={"X-MathBank-Launch-ID": version["server_instance_id"]}, timeout=5)
                    assert stopped.status_code == 200
                    process.wait(timeout=30)
                    assert process.returncode == 0
                finally:
                    if process.poll() is None:
                        process.terminate()
                        process.wait(timeout=10)
    assert len(received) == 4
    assert (data / "math_question_bank.db").is_file()
    assert (data / ".env").is_file()
    assert not (source / "math_question_bank.db").exists()
    assert not (source / ".env").exists()


def test_existing_solve_route_contracts_in_source_only_copy(tmp_path):
    source = tmp_path / "app"
    copy_source(source)
    (source / "tests").mkdir()
    for name in ("conftest.py", "test_ai_thinking_policy.py"):
        shutil.copy2(ROOT / "tests" / name, source / "tests" / name)
    env = {key: value for key, value in os.environ.items()
           if not key.startswith(("MATHBANK_", "ZHONGZHAN_")) and key != "PYTHONPATH"}
    result = subprocess.run([sys.executable, "-B", "-m", "pytest", "tests/test_ai_thinking_policy.py",
                             "-k", "solve_route", "-q"], cwd=source, env=env, capture_output=True,
                            text=True, encoding="utf-8", timeout=60)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "4 passed" in result.stdout
