"""Verify actual Windows P9 synthetic artifacts; pass --word to use isolated Word COM.

First run cargo run --locked --manifest-path native/Cargo.toml -p mathbank-paper
--example p9_artifacts. Only opens that example's identified synthetic files.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

import pymupdf

BASE = Path(__file__).resolve().parents[2] / ".system_generated/native-validation"
BASELINE = b"7522ac3aa20f3cfe58eec81697a5934f3568fe8a"
NS = {
    "w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main",
    "m": "http://schemas.openxmlformats.org/officeDocument/2006/math",
    "wp": "http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing",
}


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def verified_xml(path):
    with zipfile.ZipFile(path) as archive:
        assert archive.testzip() is None
        for name in archive.namelist():
            assert not any(s in name.lower() for s in ("vbaproject", "activex", "embeddings/"))
            if name.endswith(".rels"):
                rels = ET.fromstring(archive.read(name))
                assert all(r.get("TargetMode") != "External" for r in rels)
        doc = ET.fromstring(archive.read("word/document.xml"))
        assert not doc.findall(".//w:instrText", NS)
        return doc


def inspect_doc(path):
    doc = verified_xml(path)
    text = "".join(e.text or "" for e in doc.findall(".//w:t", NS))
    assert ("TEACHER-ONLY" in text) == ("teacher" in path.name)
    if path.name.startswith("mixed-"):
        assert all(f"QMARK{n:02}" in text for n in range(1, 25))
        assert ("FINALANSWER" in text) == ("teacher" in path.name)
        assert ("FILLPRIVATE" in text) == ("teacher" in path.name)
    eqs = doc.findall(".//m:oMath", NS)
    assert eqs and doc.findall(".//m:f", NS), "missing editable fraction"
    assert any(e.get("{" + NS["m"] + "}val") == "⏜" for e in doc.findall(".//m:chr", NS)), "missing editable arc"
    assert doc.findall(".//m:sSup", NS) and doc.findall(".//m:sSub", NS), "missing diagonal fraction shape"
    assert doc.findall(".//w:tbl", NS) and len(doc.findall(".//w:drawing", NS)) >= 2
    size = doc.find(".//w:pgSz", NS).attrib
    assert [size["{" + NS["w"] + "}" + k] for k in ["w", "h"]] == ["11906", "16838"]
    return {"editable_omml": len(eqs), "images": len(doc.findall(".//w:drawing", NS)),
            "tables": len(doc.findall(".//w:tbl", NS)),
            "image_boxes_cm": [[round(int(e.attrib[k]) / 360000, 2) for k in ["cx", "cy"]]
                               for e in doc.findall(".//wp:extent", NS)]}


def proof(pdf, out, pages_expected=None):
    with pymupdf.open(stream=pdf, filetype="pdf") as doc:
        if pages_expected:
            assert len(doc) == pages_expected
        result = {"pages": len(doc), "sizes_pt": [], "page_png_sha256": []}
        for i, page in enumerate(doc):
            assert page.get_text().strip() and "\ufffd" not in page.get_text()
            pix = page.get_pixmap(matrix=pymupdf.Matrix(1.2, 1.2), alpha=False)
            image = out.parent / f"{out.name}-{i + 1}.png"
            pix.save(str(image))
            result["sizes_pt"].append([round(v, 2) for v in page.rect.br])
            result["page_png_sha256"].append(sha(image))
        return result


def inspect_mixed_pdf(data, path):
    with pymupdf.open(stream=data, filetype="pdf") as d:
        assert len(d) >= 2
        pages = [page.get_text() for page in d]
        all_text = "".join(pages)
        assert all(f"QMARK{n:02}" in all_text for n in range(1, 25))
        teacher = "teacher" in path.name
        assert ("FINALANSWER" in pages[-1]) == teacher
        assert ("FILLPRIVATE" in all_text) == teacher and ("TEACHER-ONLY" in all_text) == teacher
        assert "QMARK24" in pages[-1]
        for page in d:
            for word in page.get_text("words"):
                rect = pymupdf.Rect(word[:4])
                assert page.rect.contains(rect), "text outside page"
            for img in page.get_image_info():
                assert page.rect.contains(pymupdf.Rect(img["bbox"])), "image outside page"
    return proof(data, path)


def inspect_word(folder, word_files):
    import win32com.client

    app = win32com.client.DispatchEx("Word.Application")
    results = {}
    try:
        app.Visible = False
        app.DisplayAlerts = 0
        app.AutomationSecurity = 3  # msoAutomationSecurityForceDisable
        for path in word_files:
            # inspect_doc has rejected active content and external relationships.
            before = sha(path)
            doc = app.Documents.Open(FileName=str(path), ConfirmConversions=False,
                                     ReadOnly=True, AddToRecentFiles=False, Visible=False,
                                     OpenAndRepair=False, NoEncodingDialog=True)
            try:
                doc.Repaginate()
                eqs = doc.OMaths
                assert eqs.Count >= 1
                # Access the editable Word math object tree (not just XML).
                nonempty = sum(bool(eqs.Item(i).Range.Text.strip()) for i in range(1, eqs.Count + 1))
                assert nonempty == eqs.Count
                result = {"version": str(app.Version), "pages": doc.ComputeStatistics(2),
                          "math_objects": eqs.Count, "nonempty_math_objects": nonempty,
                          "tables": doc.Tables.Count, "inline_shapes": doc.InlineShapes.Count}
                if path.name == "symbols.docx":
                    assert result["math_objects"] + result["inline_shapes"] == 114
                else:
                    assert result["tables"] >= 1 and result["inline_shapes"] >= 2
                pdf = folder / f"{path.stem}.word-proof.pdf"
                doc.ExportAsFixedFormat(str(pdf), 17, OpenAfterExport=False)
                result["render"] = proof(pdf.read_bytes(), pdf.with_suffix(""), result["pages"])
                if path.name.startswith("mixed-"):
                    result["mixed_boundary"] = inspect_mixed_pdf(pdf.read_bytes(), pdf.with_suffix(""))
                results[path.name] = result
            finally:
                doc.Close(SaveChanges=0)
            assert sha(path) == before, "read-only proof must not change the original"
    finally:
        app.Quit(SaveChanges=0)
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("lab")
    parser.add_argument("--word", action="store_true")
    args = parser.parse_args()
    assert re.fullmatch(r"p5-paper-[a-f0-9]{32}", args.lab)
    root = (BASE / args.lab).resolve(strict=True)
    assert root.parent == BASE.resolve() and (root / ".mathbank-lab").read_bytes() == BASELINE
    out = root / "proofs"
    out.mkdir(exist_ok=True)
    results = {"windows_word": None, "pdf": {}, "docx": {}}
    with zipfile.ZipFile(root / "bundle.zip") as archive:
        assert archive.testzip() is None
        for name, count in [("试卷正文", 1), ("参考答案与解析", None), ("答题卡", 2)]:
            data = archive.read(name + ".pdf")
            with pymupdf.open(stream=data, filetype="pdf") as d:
                text = "".join(p.get_text() for p in d)
                assert ("TEACHER-ONLY" in text) == (name == "参考答案与解析")
            results["pdf"][name] = proof(data, out / name, count)
    word_files = [root / n for n in ["student.docx", "teacher.docx"]]
    if (root / "mixed-student.docx").exists():
        word_files.extend([root / "mixed-student.docx", root / "mixed-teacher.docx"])
        for role in ["mixed-student", "mixed-teacher"]:
            results["pdf"][role] = inspect_mixed_pdf((root / (role + ".pdf")).read_bytes(), out / role)
    for path in word_files:
        assert path.resolve().parent == root
        results["docx"][path.name] = inspect_doc(path)
    symbols = root / "symbols.docx"
    if symbols.exists():
        doc = verified_xml(symbols)
        word_files.append(symbols)
        native = len(doc.findall(".//m:oMath", NS))
        raster = len(doc.findall(".//w:drawing", NS))
        assert native + raster == 114
        results["school_math_fixture"] = {"native": native, "raster": raster,
            "pdf": proof((root / "symbols.pdf").read_bytes(), out / "school-symbols")}
    if args.word:
        results["windows_word"] = inspect_word(out, word_files)
    result_file = out / "results.json"
    result_file.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf8")
    print(json.dumps(results, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
