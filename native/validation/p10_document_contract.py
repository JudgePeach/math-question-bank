"""Verify P10 old routes against frozen handlers; no main.py or server startup.

Run: python -I -B native/validation/p10_document_contract.py
Fixtures record literal ASGI responses, not hand-transcribed expectations.
"""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

REVISION = "7522ac3aa20f3cfe58eec81697a5934f3568fe8a"
ROOT = Path(__file__).resolve().parents[2]
GOLDEN = ROOT / "native/crates/api/tests/support/p10_document_contract.json"
MODULES = ("asset_security", "processing_limits", "tex_helper", "markdown_helper", "content_locks",
           "question_assets", "settings_api", "paths", "ai_providers", "ai_timeouts",
           "classification_policy", "mineru_api", "pdf_mineru_source", "pdf_fidelity")
RUNNER = r"""
import ast
import json
from pathlib import Path
import sys
sys.path.insert(0, sys.argv[1])
from dotenv import load_dotenv
from fastapi import FastAPI, File, UploadFile
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
from mathbank.asset_security import read_stream_limited, UploadTooLargeError
from mathbank.markdown_helper import decode_and_prepare_markdown, MAX_MARKDOWN_BYTES
from mathbank.tex_helper import decode_and_prepare_tex, MAX_TEX_BYTES
from mathbank.settings_api import create_settings_router

root = Path(sys.argv[1])
app = FastAPI()
frozen = ast.parse((root / "legacy_main.py").read_text(encoding="utf-8"))
names = {"upload_tex_source", "upload_markdown_source"}
selected = [node for node in frozen.body if isinstance(node, ast.FunctionDef) and node.name in names]
assert {node.name for node in selected} == names
exec(compile(ast.Module(body=selected, type_ignores=[]), "legacy_main.py:isolated-handlers", "exec"))
app.include_router(create_settings_router(get_env_file=lambda: root / ".env"))
client = TestClient(app)
inputs = {
    "tex_wrong": ("/api/upload/tex-source", [("file", ("exam.md", b"x"))]),
    "markdown_empty": ("/api/upload/markdown-source", [("file", ("exam.md", b""))]),
    "markdown_missing": ("/api/upload/markdown-source", [("other", ("exam.md", b"x"))]),
    "tex_over": ("/api/upload/tex-source", [("file", ("exam.tex", b"x" * ((5 << 20) + 1)))]),
    "tex_bad_encoding": ("/api/upload/tex-source", [("file", ("exam.tex", b"\xff"))]),
    "markdown_over": ("/api/upload/markdown-source", [("file", ("exam.md", b"x" * ((5 << 20) + 1)))]),
    "markdown_last": ("/api/upload/markdown-source", [
        ("file", ("skip.txt", b"")), ("ignored", ("NOT_USED.md", b"# ignored")),
        ("file", ("exam.MD", "# 模拟考试\n1. 已知 $x$。\n".encode())),
    ]),
}
response = lambda r: {"status": r.status_code, "body": r.json()}
sources = {case: response(client.post(url, files=files)) for case, (url, files) in inputs.items()}
initial = (
    "# synthetic settings\nexport ZHONGZHAN_API_KEY='synthetic-fallback' # old relay name\n"
    "ZHONGZHAN_BASE_URL=https://example.invalid/v1\nZHONGZHAN_OCR_MODEL=legacy-ocr\n"
    "ZHONGZHAN_CLAUDE_API_PROTOCOL=' Responses ' # explicit\n"
    "DEEPSEEK_API_KEY=short\nDEEPSEEK_OCR_MODEL=keep-ocr\n"
    "DEEPSEEK_CLASSIFY_MODEL=old-classifier\nMATHBANK_CLASSIFY_MODE=' PRECISE '\n"
    "MATHBANK_CLASSIFY_PRECISE_MAX_TOKENS=10024 # cap\nSILICONFLOW_OCR_MODEL=\n"
    "MINERU_API_TOKEN=synthetic-token\nMINERU_PDF_FIGURES=TrUe\n"
)
(root / ".env").write_text(initial, encoding="utf-8")
load_dotenv(root / ".env", override=True, interpolate=False)
get = lambda: response(client.get("/api/settings"))
post = lambda data: response(client.post("/api/settings/save", data=data))
settings = {"read": get()}
for case, data in (
    ("bad_protocol", {"zhongzhan_gpt_api_protocol":"unknown"}),
    ("bad_mode", {"classify_quality":"unknown"}),
    ("bad_token", {"mineru_api_token":"bad # token"}),
    ("bad_toggle", {"mineru_pdf_figures":"unknown"}),
    ("newline", {"prefer_draw_model":"bad\nline"}),
    ("save", {"zhongzhan_gpt_key":"synt••••back", "prefer_solve_model":" synthetic-solve (high) ",
        "mineru_api_token":"••••••••", "mineru_pdf_figures":"OFF"}),
):
    settings[case] = post(data)
settings["after"] = get()
print(json.dumps({"sources":sources, "settings":settings, "initial_settings":initial}, ensure_ascii=True))
"""


def run():
    parser = argparse.ArgumentParser()
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="mathbank-frozen-contract-") as tmp:
        root = Path(tmp)
        pkg = root / "mathbank"
        pkg.mkdir()
        (pkg / "__init__.py").touch()

        def archive(source, dest):
            dest.write_bytes(subprocess.check_output(["git", "show", f"{REVISION}:{source}"], cwd=ROOT))

        archive("main.py", root / "legacy_main.py")
        for name in MODULES:
            archive(f"mathbank/{name}.py", pkg / f"{name}.py")
        env = {k: v for k, v in os.environ.items()
               if k.upper() in {"SYSTEMROOT", "WINDIR", "PATH", "TEMP", "TMP", "HOME"}}
        out = subprocess.check_output([sys.executable, "-I", "-B", "-c", RUNNER, tmp],
                                      cwd=tmp, env=env)
    expected = {"source_commit": REVISION, **json.loads(out)}
    if args.write:
        GOLDEN.write_text(json.dumps(expected, ensure_ascii=False, indent=2) + "\n",
                          encoding="utf-8", newline="\n")
    assert json.loads(GOLDEN.read_text(encoding="utf-8")) == expected
    print(f"{len(expected['sources'])} source and {len(expected['settings'])} settings responses match frozen ASGI.")


if __name__ == "__main__":
    run()
