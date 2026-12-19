"""Offline P8 PDF cross-engine oracle, with freshly generated, non-user PDFs only.

    python -B native/validation/p8_pdf_fidelity.py
PyMuPDF is an independent API reference and source of matching development headers,
not a production runtime. No environment configuration or live provider is read.
"""
from __future__ import annotations

import base64
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile

from PIL import Image
import pymupdf as fitz


def create_fixture():
    doc = fitz.open()
    p = doc.new_page(width=320, height=210)
    p.insert_text((0.375, 31.5), "1. Find x: 2x + 3 = 7.")
    p.insert_text((23.25, 60), "A. two    B. three")
    p = doc.new_page(width=390, height=250)
    p.insert_text((35, 63), "Answer: A.")
    p.insert_text((35, 100), "2. Find the radius.")
    p.draw_circle((150, 135), 28, color=(0.2, 0.3, 0.8), width=2)
    p.set_cropbox(fitz.Rect(12, 16, 365, 225))
    p.set_rotation(90)
    scratch = fitz.open()
    s = scratch.new_page(width=200, height=90)
    s.insert_text((10, 45), "3. Scanned only: x = 4.")
    pixels = s.get_pixmap().tobytes("png")
    scratch.close()
    p = doc.new_page(width=300, height=200)
    p.insert_image(fitz.Rect(9, 13, 209, 103), stream=pixels)
    p = doc.new_page(width=300, height=210)
    p.insert_text((17, 40), "4. Find x = + = 7.")
    p.insert_text((17, 85), "a", fontsize=18)
    p.insert_text((27, 77), "2", fontsize=10)
    p.set_rotation(180)
    p = doc.new_page(width=310, height=220)
    p.insert_text((20, 35), "5. 求面积", fontname="china-s")
    p.draw_line((20, 70), (195, 70), color=(0, 0.6, 0), width=2)
    p.draw_line((35, 75), (35, 135), color=(0, 0, 0), width=1)
    p.set_rotation(270)
    # Rejected by the engine's geometry limit; the following physical page survives.
    doc.new_page(width=40000, height=210)
    p = doc.new_page(width=300, height=220)
    p.insert_text((10, 20), "7. After a failed page.")
    result = doc.tobytes()
    doc.close()
    return result


def digest(data):
    return hashlib.sha256(data).hexdigest()


def run():
    root = Path(__file__).resolve().parents[2]
    fixture = create_fixture()
    pdf_b64 = base64.b64encode(fixture).decode("ascii")
    def req(op, **kw):
        return dict(operation=op, pdf_base64=pdf_b64, **kw)
    requests = [
        req("split", page_indices=[0, 1]),
        req("split"),
        req("inspect", page_indices=[2, 4]),
    ]
    cases = []
    with fitz.open(stream=fixture, filetype="pdf") as doc:
        expected_lines = {}
        for index in [0, 1, 2, 3, 4, 6]:
            p = doc[index]
            expected_lines[index] = [
                ("".join(span["text"] for span in line["spans"]),
                 list(fitz.Rect(line["bbox"]) * p.rotation_matrix))
                for b in p.get_text("dict")["blocks"] if b["type"] == 0
                for line in b["lines"]
            ]
            for dpi, clip in [(72, None), (144, [17.25, 22.5, 150.75, 110.25])]:
                matrix = fitz.Matrix(dpi / 72, dpi / 72)
                # Crop the independently rendered whole page pixels; the reference
                # never calls MuPDF's clipping with the candidate rectangle.
                full = p.get_pixmap(matrix=matrix, alpha=False)
                img = Image.frombytes("RGB", (full.width, full.height), full.samples)
                if clip is not None:
                    box = (fitz.Rect(clip) * matrix).irect
                    img = img.crop((box.x0-full.x, box.y0-full.y, box.x1-full.x, box.y1-full.y))
                cases.append((index, dpi, clip, img.size, digest(img.tobytes())))
                requests.append(req("render", page_index=index, dpi=dpi, **({"bbox": clip} if clip else {})))
    requests += [
        req("render", page_index=1, bbox=[-1, 0, 10, 10]),
        req("render", page_index=0, dpi=301),
        req("split", page_indices=[1, 0]),
    ]
    with tempfile.TemporaryDirectory(prefix="mathbank-p8-pdf-") as d:
        work = Path(d)
        (work/"requests.json").write_text(json.dumps(requests), encoding="utf-8")
        sdk = Path(fitz.__file__).resolve().parent / "mupdf-devel"
        env = {k:v for k,v in os.environ.items() if not k.upper().startswith("MATHBANK_") and
               not k.upper().endswith(("_API_KEY","_TOKEN","_BASE_URL"))}
        env.update(MATHBANK_P8_PDF_SYNTHETIC=str(work), MATHBANK_MUPDF_SDK=str(sdk))
        if os.name == "nt":
            env["PATH"] = str(sdk.parent) + os.pathsep + env["PATH"]
        subprocess.run(["cargo","test","--offline","--locked","--manifest-path","native/Cargo.toml",
            "-p","mathbank-document","--features","mupdf","--test","p8_pdf",
            "synthetic_cross_engine_exchange","--","--ignored"],cwd=root,env=env,check=True,timeout=180)
        replies = json.loads((work/"replies.json").read_bytes())
    first, all_pages, cached, *rest = replies
    assert first["document_sha256"] == digest(fixture)
    assert first["cache_hits"] == [] and all_pages["cache_hits"] == [0,1] and cached["cache_hits"] == [2,4]
    assert all_pages["status"] == "partial" and all_pages["failures"] == [{"page_index":5,"code":"PDF_PAGE_EXTRACTION_FAILED"}]
    pages = {p["page_index"]: p for p in all_pages["pages"]}
    for index, expected in expected_lines.items():
        got = pages[index]["lines"]
        assert len(got) == len(expected), (index, len(got), len(expected))
        for row, (text, bbox) in zip(got, expected):
            assert row["text"] == text, (index, row["text"], text)
            assert max(abs(a-b) for a,b in zip(row["bbox"],bbox)) < 0.001, (index,row["bbox"],bbox)
    assert "no_native_text" in pages[2]["quality_reasons"] and pages[2]["figures"][0]["kind"] == "image"
    assert "empty_math_operand" in pages[3]["quality_reasons"]
    assert "offset_small_glyph_script_geometry" in pages[3]["quality_reasons"]
    assert any(f["kind"] == "vector" for f in pages[4]["figures"])
    questions = all_pages["questions"]
    assert [q["number"] for q in questions] == [1,2,4,5,7]
    assert questions[0]["content"] == "1. Find x: 2x + 3 = 7.\nA. two    B. three\nAnswer: A."
    for q in questions:
        source=q["source"]
        excerpt="\n".join(line["text"] for span in source["spans"] for line in
            pages[span["page_index"]]["lines"][span["first_line"]:span["end_line"]])
        assert q["content"] == excerpt and source["text_sha256"] == digest(excerpt.encode("utf-8"))
        assert not source["original_verified"] and q["review_required"]
    for (index,dpi,clip,size,sha),reply in zip(cases,rest):
        assert reply["document_sha256"] == digest(fixture)
        png = base64.b64decode(reply["png_base64"], validate=True)
        assert reply["png_sha256"] == digest(png)
        with Image.open(io.BytesIO(png)) as img:
            assert img.size == size and digest(img.convert("RGB").tobytes()) == sha, (index,dpi,clip,size,img.size)
    assert [x.get("error") for x in rest[len(cases):]] == ["PDF_CROP_OUTSIDE_PAGE","PDF_INVALID_DPI","PDF_INVALID_PAGE_SELECTION"]
    print(f"MuPDF {all_pages['mupdf_version']}: {len(expected_lines)} physical page text/coordinate checks, "
          f"{len(cases)} exact RGB comparisons (full/cropped/rotated), {len(questions)} source-bound drafts; "
          "scan/math/vector review, partial failure and cache resume passed. Zero model requests.")


if __name__ == "__main__":
    run()
