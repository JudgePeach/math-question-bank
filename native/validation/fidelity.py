"""Compare the small native probes against known input and Python's original decoders."""

import argparse
import hashlib
import json
import os
import subprocess
import tempfile
from pathlib import Path

import pymupdf
from docx import Document
from docx.oxml import parse_xml

from mathbank.mtef_helper import decode_mtef_formula
from mathbank.omml_helper import omml_to_latex
from mathbank.paths import PROJECT_ROOT

from .baseline import LAB, write_json
from .measure import require, stats


def word(directory, invoke):
    namespace = 'xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math"'

    def text(value):
        return f"<m:r><m:t>{value}</m:t></m:r>"

    def fraction(num, den):
        return f"<m:f><m:num>{num}</m:num><m:den>{den}</m:den></m:f>"

    power = f"<m:sSup><m:e>{text('x')}</m:e><m:sup>{text('2')}</m:sup></m:sSup>"
    sub = f"<m:sSub><m:e>{text('a')}</m:e><m:sub>{text('n')}</m:sub></m:sSub>"
    doc = Document()
    expected = []
    for expr in [power, sub, fraction(power, text("2")), fraction(sub, fraction(text("1"), text("2")))]:
        xml = f"<m:oMath {namespace}>{expr}</m:oMath>"
        doc.add_paragraph()._p.append(parse_xml(xml))
        expected.append(omml_to_latex(xml))
    doc.save(directory / "fixture.docx")
    payload = bytes.fromhex((PROJECT_ROOT / "tests/fixtures/mtef/tabbed_interval.hex").read_text())
    (directory / "fixture.mtef").write_bytes(payload)
    reference = decode_mtef_formula(payload)
    require(reference.success and reference.confidence == "structural", "original MTEF")
    observed = invoke(directory, "docx")
    require(observed == {"omml": expected, "mtef": reference.latex}, f"Word mismatch: {observed}")
    return observed


def pdf(directory, invoke):
    fixture = directory / "fixture.pdf"
    with pymupdf.open() as document:
        page = document.new_page(width=480, height=280)
        page.insert_text((20, 42), "1. Find x: 2x + 3 = 7.")
        page.draw_line((10, 120), (320, 200), color=(1, 0, 0))
        page = document.new_page(width=400, height=320)
        page.draw_circle((125, 120), 85, color=(0, 0, 1))
        page.insert_text((20, 260), "2. Find the area.")
        page.set_rotation(90)
        with pymupdf.open(
            PROJECT_ROOT / "tests/fixtures/pdf_source_scopes/supported_cm_script.pdf"
        ) as example:
            document.insert_pdf(example)
        document.save(fixture)
    with pymupdf.open(fixture) as document:
        expected = []
        for page in document:
            image = page.get_pixmap(alpha=False)
            expected.append(
                dict(
                    width=image.width,
                    height=image.height,
                    text=page.get_text().strip(),
                    sha256=hashlib.sha256(image.samples).hexdigest(),
                )
            )
    observed = invoke(directory, "pdf")
    require(expected == observed, f"PDF mismatch: {observed} != {expected}")
    return observed


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--sdk", type=Path, default=Path(pymupdf.__file__).parent / "mupdf-devel")
    parser.add_argument("--word-only", action="store_true")
    args = parser.parse_args()
    LAB.mkdir(parents=True, exist_ok=True)
    run = Path(tempfile.mkdtemp(prefix="fidelity-", dir=LAB))
    target = PROJECT_ROOT / "native/target"
    sdk = args.sdk.resolve()
    env = dict(os.environ, MATHBANK_MUPDF_SDK=str(sdk))
    if os.name == "nt":
        env["PATH"] = str(sdk.parent) + os.pathsep + env["PATH"]
    cargo = [
        "cargo",
        "build",
        "--locked",
        "--manifest-path",
        "native/validation/documents/Cargo.toml",
        "--target-dir",
        str(target),
    ]
    if not args.word_only:
        cargo.extend(["--features", "mupdf"])
    subprocess.run(cargo, cwd=PROJECT_ROOT, env=env, check=True)
    suffix = ".exe" if os.name == "nt" else ""

    def invoke(directory, command):
        binary = target / "debug" / ("mathbank-document-probe" + suffix)
        return json.loads(
            subprocess.check_output([binary, command], env=env, cwd=directory, timeout=30)
        )

    report = {"word": word(run, invoke)}
    if not args.word_only:
        report["pdf"] = pdf(run, invoke)
        subprocess.run(
            ["cargo", "build", "--locked", "--manifest-path", "native/desktop/Cargo.toml", "--target-dir", target],
            cwd=PROJECT_ROOT,
            check=True,
        )
        raw = subprocess.check_output(
            [target / "debug" / ("mathbank-render-probe" + suffix)], cwd=run, timeout=45
        )
        render = json.loads(raw)
        require(render["ok"] and len(render["samples_ms"]) == 20, "offline rendering failed")
        report["render"] = {**render, "samples_ms": stats(render["samples_ms"])}
    write_json(run / "results.json", report)
    print(run.name, report)


if __name__ == "__main__":
    main()
