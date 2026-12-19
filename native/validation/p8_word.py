"""Differential, source-ordered Word extraction on synthetic DOCX archives only.

Build p8_word_probe before running. Python is used only for fixture/oracle
creation, never by the document crate or the native source-preview operation.
"""
import argparse
import base64
import hashlib
import io
import json
import os
from pathlib import Path
import re
import struct
import subprocess
import sys
import tempfile
import zipfile
from xml.sax.saxutils import escape

from docx import Document
from docx.oxml import parse_xml
from PIL import Image

ROOT = Path(__file__).resolve().parents[2]
FROZEN = "7522ac3aa20f3cfe58eec81697a5934f3568fe8a"
WORD = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
MATH = "http://schemas.openxmlformats.org/officeDocument/2006/math"
REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PKG = "http://schemas.openxmlformats.org/package/2006/relationships"
DECL = f'xmlns:m="{MATH}" xmlns:w="{WORD}" xmlns:r="{REL}" xmlns:o="urn:schemas-microsoft-com:office:office" xmlns:v="urn:schemas-microsoft-com:vml"'
IMAGE = re.compile(r"!\[\]\([^\n)]+\)")


def digest(data):
    return hashlib.sha256(data).hexdigest()


def wrap_cmd(probe, *args, input_data):
    return subprocess.run([str(probe), *args], input=input_data, capture_output=True, check=True).stdout


def reference_env(run):
    frozen = run / "source"
    frozen.mkdir()
    archive = subprocess.check_output(["git", "archive", "--format=zip", FROZEN, "--", "mathbank"], cwd=ROOT)
    with zipfile.ZipFile(io.BytesIO(archive)) as z:
        z.extractall(frozen)
    # No current checkout or credentials in the reference interpreter; the actual
    # source file locations must resolve into this exact Git archive.
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(
        ("MATHBANK_", "PYTHON", "OPENAI_", "ANTHROPIC_", "PDF_OCR_"))}
    return frozen, dict(env, PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1")


def reference(run, source, env, file):
    assets = run / ("frozen-assets-" + file.stem)
    assets.mkdir()
    code = """import json,sys
from pathlib import Path
from mathbank import docx_helper
assert Path(docx_helper.__file__).resolve().is_relative_to(Path.cwd())
r=docx_helper.extract_docx_markdown(Path(sys.argv[1]).read_bytes(),output_dir=Path(sys.argv[2]))
print(json.dumps(dict(markdown=r["markdown"],success=r["success"],diagnostics=r["diagnostics"])))
"""
    return json.loads(subprocess.check_output([sys.executable, "-B", "-c", code, str(file), str(assets)],
                                              cwd=source, env=env))


def mt_char(c):
    return bytes((2, 0, 131)) + struct.pack("<H", ord(c))


def mt_line(data):
    return b"\x01\x00" + data + b"\0"


def mt_formula(data):
    return bytes((5, 1, 0, 6, 1)) + b"DSMT6\0\0" + mt_line(data) + b"\0"


def package(original, extra, rels):
    result = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(original)) as z, zipfile.ZipFile(result, "w", zipfile.ZIP_DEFLATED) as out:
        for name in z.namelist():
            value = z.read(name)
            if name == "word/_rels/document.xml.rels":
                value = value.replace(b"</Relationships>", rels.encode() + b"</Relationships>")
            if name == "[Content_Types].xml" and extra:
                value = value.replace(b"</Types>", b'<Default Extension="bin" ContentType="application/vnd.openxmlformats-officedocument.oleObject"/></Types>')
            out.writestr(name, value)
        for name, data in extra.items():
            out.writestr(name, data)
    return result.getvalue()


def run_text(s):
    return "<m:r><m:t>" + escape(s) + "</m:t></m:r>"


def slot(k, inside):
    return f"<m:{k}>{inside}</m:{k}>"


def samples(probe):
    orig = Document()
    png = io.BytesIO()
    pic = Image.new("RGB", (23, 14), (235, 246, 223))
    pic.putpixel((0, 0), (0, 0, 0))
    pic.save(png, format="PNG")
    png_data = png.getvalue()
    orig.add_paragraph("1. 已知 A & B，求以下各式。")
    x, two, y = run_text("x"), run_text("2"), run_text("y")
    power = slot("sSup", slot("e", x) + slot("sup", two))
    fraction = slot("f", slot("num", power) + slot("den", y))
    slope = slot("f", '<m:fPr><m:type m:val="skw"/></m:fPr>' + slot("num", x) + slot("den", y))
    cubert = slot("rad", slot("deg", run_text("3")) + slot("e", x))
    styles = '<m:r><m:rPr><m:sty m:val="p"/></m:rPr><m:t>i</m:t></m:r>'
    accents = slot("acc", '<m:accPr><m:chr m:val="⏜"/></m:accPr>' + slot("e", run_text("AB")))
    matrix = slot("m", slot("mr", slot("e", x) + slot("e", two)) + slot("mr", slot("e", two) + slot("e", y)))
    delim = slot("d", slot("e", x) + slot("e", y))
    indexed = slot("sSubSup", slot("e", x) + slot("sub", run_text("i")) + slot("sup", two))
    total = slot("nary", '<m:naryPr><m:chr m:val="∑"/></m:naryPr>' + slot("sub", run_text("i=1")) + slot("sup", run_text("n")) + slot("e", x))
    formulas = [power, fraction, slope, cubert, accents, matrix, delim, indexed, styles, total, run_text("α≤β")]
    for f in formulas:
        orig.add_paragraph()._p.append(parse_xml(f'<m:oMath {DECL}>{f}</m:oMath>'))
    orig.add_paragraph("A. 表中的数据")
    table = orig.add_table(rows=2, cols=2)
    for cell, text in zip([cell for row in table.rows for cell in row.cells], ["x & y", "数值", "1", "2"]):
        cell.text = text
    table.cell(1, 1).paragraphs[0]._p.append(parse_xml(f'<m:oMath {DECL}>{fraction}</m:oMath>'))
    orig.add_paragraph("B. 观察原图")
    p = orig.add_paragraph("图前")
    p.add_run().add_picture(io.BytesIO(png_data))
    p.add_run("图后")
    orig.add_paragraph("【答案】B")
    stream = bytes.fromhex((ROOT / "tests/fixtures/mtef/tabbed_interval.hex").read_text())
    realole = wrap_cmd(probe, "wrap-synthetic-mtef", input_data=stream)
    assert realole.startswith(bytes.fromhex("d0cf11e0a1b11ae1"))

    def object_add(doc, rid, preview="", title="Equation.DSMT4"):
        p = doc.add_paragraph()
        p._p.append(parse_xml(f'<w:r {DECL}><w:object>{preview}<o:OLEObject ProgID="{title}" r:id="{rid}"/></w:object></w:r>'))

    def rel(rid, path, ty="oleObject"):
        return f'<Relationship Id="{rid}" Type="{REL}/{ty}" Target="{path}"/>'

    p_before = orig.add_paragraph("【解析】")
    assert p_before.text
    object_add(orig, "ridReal")
    raw2 = mt_formula(bytes((3, 0, 10, 1, 0)) + mt_line(mt_char("x")) + mt_line(mt_char("3")) + b"\0")
    object_add(orig, "ridDirect")
    orig.add_paragraph("2. 保留前后题号与原始排序。")
    buff = io.BytesIO()
    orig.save(buff)
    golden = package(buff.getvalue(), {"word/embeddings/real.bin": realole, "word/embeddings/direct.bin": raw2},
                     rel("ridReal", "embeddings/real.bin") + rel("ridDirect", "embeddings/direct.bin"))

    review = Document()
    review.add_paragraph("1. BEFORE")
    bad_omml = slot("f", slot("num", x) + slot("den", '<m:unverified><m:r><m:t>Q</m:t></m:r></m:unverified>'))
    review.add_paragraph()._p.append(parse_xml(f'<m:oMath {DECL}>{bad_omml}</m:oMath>'))
    bad_ole = bytes([3, 1, 1, 3, 2, 1, 0])
    object_add(review, "bad", '<v:shape><v:imagedata r:id="preview"/></v:shape>')
    review.add_paragraph("2. AFTER")
    buff = io.BytesIO()
    review.save(buff)
    negative = package(buff.getvalue(), {"word/embeddings/bad.bin": bad_ole, "word/media/preview.png": png_data},
                       rel("bad", "embeddings/bad.bin") + rel("preview", "media/preview.png", "image"))
    return golden, negative, png_data, realole, raw2


def compare(run, probe, route):
    source, env = reference_env(run)
    data, negative, png, ole, mtef = samples(probe)
    report = {"frozen_revision": FROZEN, "cases": []}
    for name, binary in [("ordered", data), ("unverified", negative)]:
        file = run / (name + ".docx")
        file.write_bytes(binary)
        observed = json.loads(wrap_cmd(probe, input_data=binary))
        via_route = json.loads(wrap_cmd(route, input_data=binary))
        assert via_route == {"status": "success", "extraction": observed}
        oracle = reference(run, source, env, file)
        assert oracle["success"], oracle["diagnostics"]
        assert observed["source_sha256"] == digest(binary)
        with zipfile.ZipFile(io.BytesIO(binary)) as z:
            assert observed["document_xml"].encode("utf-8") == z.read("word/document.xml")
        rawxml = observed["document_xml"].encode()
        for a in observed["assets"]:
            recovered = base64.b64decode(a["data_base64"], validate=True)
            assert digest(recovered) == a["sha256"] and len(recovered) == a["bytes"]
        def inspect(blocks):
            for b in blocks:
                if b["kind"] == "table":
                    for row in b["rows"]:
                        for cell in row:
                            yield from inspect(cell["blocks"])
                elif b["kind"] == "paragraph":
                    for s in b["spans"]:
                        start, end = s["xml_range"]
                        assert 0 <= start < end <= len(rawxml)
                        yield s
        spans = list(inspect(observed["blocks"]))
        assert all(a["xml_range"][0] <= b["xml_range"][0] for a,b in zip(spans, spans[1:]))
        formulas = [s for s in spans if s["kind"] == "equation"]
        image_refs = [s for s in spans if s["kind"] == "image"]
        assert len(image_refs) == 1 and image_refs[0]["sha256"] == digest(png)
        if name == "ordered":
            assert observed["status"] == "ok", observed["reviews"]
            assert {a["sha256"] for a in observed["assets"]} == set(map(digest, [png, ole, mtef]))
            assert len(formulas) == 14 and sum(s["source"] == "mtef" for s in formulas) == 2
            assert oracle["diagnostics"]["omml_converted"] == 12 and oracle["diagnostics"]["mtef_structural_converted"] == 2
            # Different asset URLs are transport details; all other Markdown,
            # including punctuation, labels, table separators and math, must match.
            expected = IMAGE.sub("[ORIGINAL-IMAGE]", oracle["markdown"])
            actual = IMAGE.sub("[ORIGINAL-IMAGE]", observed["markdown"])
            if actual != expected:
                import difflib
                raise AssertionError("\n".join(difflib.unified_diff(expected.splitlines(), actual.splitlines(), "frozen", "native")))
        else:
            assert observed["status"] == "review_required" and not formulas
            assert [d["code"] for d in observed["reviews"]] == ["omml_not_converted", "object_not_converted"]
            assert oracle["diagnostics"]["review_required"] >= 2 and oracle["diagnostics"]["mtef_fallback_images"] == 1
            for d in observed["reviews"]:
                a,b = d["xml_range"]
                assert b"unverified" in rawxml[a:b] or b'r:id="bad"' in rawxml[a:b]
            assert observed["markdown"].index("BEFORE") < observed["markdown"].index("[Word source review 1]") < observed["markdown"].index("word-asset:") < observed["markdown"].index("AFTER")
        report["cases"].append({"name": name, "status": observed["status"], "sha256": digest(binary),
                                "equations": len(formulas), "image_spans":len(image_refs), "assets":len(observed["assets"]),
                                "reviews": [d["code"] for d in observed["reviews"]]})
    return report


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--probe", type=Path, default=ROOT / "native/target/debug/examples" / ("p8_word_probe" + (".exe" if os.name == "nt" else "")))
    p.add_argument("--route", type=Path, default=ROOT / "native/target/debug/examples" / ("p8_word_route" + (".exe" if os.name == "nt" else "")))
    args = p.parse_args()
    lab = ROOT / ".system_generated/native-validation"
    lab.mkdir(parents=True, exist_ok=True)
    run = Path(tempfile.mkdtemp(dir=lab, prefix="p8-word-"))
    report = compare(run, args.probe.resolve(), args.route.resolve())
    (run / "word-report.json").write_text(json.dumps(report, indent=2),encoding="utf-8")
    print(json.dumps(dict(run=run.name, **report), ensure_ascii=True))


if __name__ == "__main__":
    main()
