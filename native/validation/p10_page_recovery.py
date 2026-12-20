"""Recover a real budget-omitted PDF page through local Axum and Poppler."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
from urllib.error import HTTPError
from uuid import uuid4

import pymupdf

from .p10_queue_interrupt import instance


def fixture():
    with pymupdf.open() as pdf:
        for page_number in range(1, 13):
            page = pdf.new_page(width=1000, height=800)
            page.insert_text((20, 18), f"Original sheet page {page_number}", fontsize=5)
            for line in range(100):
                page.insert_text(
                    (20, 28 + line * 7),
                    f"Line {line + 1:03d} of page {page_number:02d}: " +
                    "Synthetic reference sentence with verified original line. " * 4,
                    fontsize=5,
                )
        return pdf.tobytes(deflate=True)


def run(desktop, cli, poppler):
    poppler = poppler.resolve(strict=True)
    assert poppler.is_dir() and (poppler / "pdftotext.exe").is_file()
    with tempfile.TemporaryDirectory(prefix="MathBank PDF 页恢复 ", ignore_cleanup_errors=True) as directory:
        root = Path(directory)
        lab = root / "synthetic"
        desktop = Path(shutil.copy2(desktop, root / "MathBank.exe"))
        cli = Path(shutil.copy2(cli, root / "mathbank-cli.exe"))
        env = {k:v for k, v in os.environ.items()
               if not k.upper().startswith(("MATHBANK_", "PYTHON", "NODE"))
               and not k.upper().endswith(("_API_KEY", "_TOKEN", "_BASE_URL"))}
        windows = Path(env.get("SystemRoot", r"C:\Windows"))
        env["PATH"] = os.pathsep.join(str(path) for path in (windows / "System32", windows))
        env["MATHBANK_POPPLER_BIN"] = str(poppler)
        subprocess.run([desktop, "--check", "--new-library", lab], cwd=root, env=env,
                       capture_output=True, check=True, timeout=30)
        original = fixture()
        id = str(uuid4())
        api = "/api/native-document-queue/" + id
        recovery = api + "/recover-pages"
        path = lab / ".system_generated/native-document-queue" / id
        multipart = (
            b'--Fixture\r\nContent-Disposition: form-data; name="file"; filename="long-fixture.pdf"\r\n'
            b'Content-Type: application/pdf\r\n\r\n' + original +
            b'\r\n--Fixture\r\nContent-Disposition: form-data; name="page_range"\r\n\r\n1-12'
            b'\r\n--Fixture--\r\n'
        )
        token = str(uuid4())
        with instance(cli, lab, env) as (_, request):
            assert request(api, method="POST", body=multipart,
                           content_type="multipart/form-data; boundary=Fixture")["task_id"] == id
            first = request(api + "/run", method="POST")
            omitted = first["diagnostics"]["native_pdf_text_omitted_pages"]
            included = first["diagnostics"]["native_pdf_text_pages"]
            assert first["status"] == "partial" and not first["data"] and included and omitted
            page = omitted[-1]
            assert request(recovery)["eligible_pages"] == omitted
            old_result = (path / "result.json").read_bytes()
            assert not (path / "recoveries").exists()
            try:
                request(recovery, method="POST", content_type="application/json",
                        body=json.dumps({"request_id":token, "page_numbers":[1]}).encode())
            except HTTPError as exc:
                assert exc.code == 422 and not (path / "recoveries").exists()
            else:
                raise AssertionError("page that was already read was not refused")
            payload = json.dumps({"request_id":token, "page_numbers":[page]}).encode()
            result = request(recovery, method="POST", content_type="application/json", body=payload)
            assert result["status"] == "finished" and result["read_only"]
            assert result["result"]["diagnostics"]["native_pdf_text_omitted_pages"] == []
            assert result["result"]["diagnostics"]["model_requests"] == 0
            pages = result["result"]["diagnostics"]["native_pdf_text_pages"]
            assert len(pages) == 1 and pages[0]["page_number"] == page
            assert f"Original sheet page {page}" in pages[0]["text"]
            assert "Synthetic reference sentence" in pages[0]["text"] and result["result"]["data"] == []
            assert request(api)["page_numbers"] == list(range(1, 13))
            assert request("/api/stats")["total_count"] == 0
        with instance(cli, lab, env) as (_, request):
            assert request(recovery + "/" + token) == result
            assert request(recovery, method="POST", content_type="application/json", body=payload) == result
            assert request(api + "/source") == original
            assert request("/api/stats")["total_count"] == 0
            assert (path / "result.json").read_bytes() == old_result
        print(f"Poppler/Axum recovered text from budget-omitted original page {page}; original receipt, source and zero writes verified after restart.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("desktop", type=Path)
    parser.add_argument("cli", type=Path)
    parser.add_argument("poppler", type=Path)
    options = parser.parse_args()
    run(options.desktop, options.cli, options.poppler)
