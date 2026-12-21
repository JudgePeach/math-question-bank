"""Exercise real codecs, archive boundaries and the image representation chosen by clients."""

from io import BytesIO
from operator import xor
from functools import reduce
from pathlib import Path
import struct
from zipfile import ZipFile

from docx import Document
from lxml import etree as ET
from PIL import Image
import pymupdf as fitz
import pytest
from starlette.applications import Starlette
from starlette.routing import Mount
from starlette.testclient import TestClient

from mathbank.asset_lifecycle import RetainedUploadStaticFiles
from mathbank.asset_security import AssetSecurityError, resolve_upload_asset, validate_raster_image
from mathbank.docx_helper import extract_docx_markdown
from mathbank.pdf_layout import crop_pdf_figure
from mathbank.vector_figures import (
    attach_word_vector, file_vector, from_svg, latex_figures, passive_svg, rebind_vector, vector_svg,
)
from mathbank.word_metafile import line_metafile


SVG = b'<svg xmlns="http://www.w3.org/2000/svg" width="120" height="100"><path d="M10 90L110 90L60 10Z" stroke="black" fill="none"/></svg>'


def _docx(tmp_path, data, extension, *, preview=False):
    base = Document()
    base.add_paragraph("1. 计算面积。")
    stream = BytesIO()
    Image.new("RGB", (20, 20), (255, 0, 0)).save(stream, format="PNG")
    base.add_picture(BytesIO(stream.getvalue()))
    buffer = BytesIO()
    base.save(buffer)
    with ZipFile(buffer) as z:
        files = {name: z.read(name) for name in z.namelist()}
    rels = ET.fromstring(files["word/_rels/document.xml.rels"])
    rel = next(row for row in rels if row.get("Type").endswith("/image"))
    if preview:
        new = ET.SubElement(rels, rel.tag, Id="rVector", Type=rel.get("Type"))
        files["word/document.xml"] = files["word/document.xml"].replace(
            b'<a:blip r:embed="' + rel.get("Id").encode() + b'"/>',
            b'<a:blip r:embed="' + rel.get("Id").encode() + b'"><a:extLst><a:ext uri="svg">'
            b'<asvg:svgBlip xmlns:asvg="http://schemas.microsoft.com/office/drawing/2016/SVG/main" '
            b'r:embed="rVector"/></a:ext></a:extLst></a:blip>')
        rel = new
    rel.set("Target", "media/graphic." + extension)
    files["word/_rels/document.xml.rels"] = ET.tostring(rels)
    files["word/media/graphic." + extension] = data
    out = BytesIO()
    with ZipFile(out, "w") as z:
        for name, blob in files.items():
            z.writestr(name, blob)
    return extract_docx_markdown(out.getvalue(), output_dir=tmp_path)


@pytest.mark.parametrize("preview", [True, False])
def test_docx_svg_keeps_exactly_one_anchor_and_survives_word_round_trip(tmp_path, preview):
    result = _docx(tmp_path, SVG, "svg", preview=preview)
    assert result["success"] and result["image_count"] == 1
    assert result["markdown"].count("![](") == 1
    path = tmp_path / Path(result["image_paths"][0]).name
    assert path.suffix == ".png" and file_vector(path)
    validate_raster_image(path.read_bytes())
    doc = Document()
    run = doc.add_paragraph("1. 计算面积。").add_run()
    attach_word_vector(run, run.add_picture(str(path)), path)
    out = BytesIO()
    doc.save(out)
    with ZipFile(out) as word:
        assert word.read("word/document.xml").count(b"svgBlip") == 1
        assert len([name for name in word.namelist() if name.endswith(".svg")]) == 1
    again = extract_docx_markdown(out.getvalue(), output_dir=tmp_path)
    assert again["image_count"] == again["diagnostics"]["vector_figures"] == 1


@pytest.mark.parametrize("component", [
    b"<script/>", b'<foreignObject/>', b'<image href="file:///a"/>',
    b'<path onload="go()"/>', b'<use href="https://example.invalid/a"/>',
    b'<use id="a" href="#a"/>', b'<path fill="url(https://example.invalid/a)"/>',
    b'<style/>', b'<g style="display:none"/>', b'<animate/>',
])
def test_external_and_active_content_only_use_existing_png(tmp_path, component):
    raw = SVG.replace(b"</svg>", component + b"</svg>")
    assert from_svg(raw) is None
    result = _docx(tmp_path, raw, "svg", preview=True)
    assert result["image_count"] == 1
    path = tmp_path/Path(result["image_paths"][0]).name
    assert file_vector(path) is None
    with Image.open(path) as im:
        assert im.getpixel((0, 0)) == (255, 0, 0)
    with pytest.raises(AssetSecurityError):
        resolve_upload_asset("/static/uploads/test.svg", uploads_dir=tmp_path, url_prefix="static/uploads")


def test_svg_is_derived_only_for_image_requests_and_does_not_change_raster(tmp_path):
    uploads = tmp_path/"uploads"
    uploads.mkdir()
    data = from_svg(SVG)
    path = uploads/"figure.png"
    path.write_bytes(data)
    app = Starlette(routes=[Mount("/static", app=RetainedUploadStaticFiles(
        directory=tmp_path, uploads_dir=uploads, url_prefix="static/uploads"))])
    with TestClient(app) as client:
        url = "/static/uploads/figure.png"
        png = client.get(url)
        assert png.content == data and png.headers["content-type"] == "image/png"
        headers = {"Accept": "image/svg+xml,image/*", "Sec-Fetch-Dest": "image"}
        picture = client.get(url, headers=headers)
        assert picture.headers["content-type"] == "image/svg+xml"
        assert picture.content == vector_svg(data)
        assert "sandbox" in picture.headers["content-security-policy"]
        assert picture.headers["etag"] != png.headers["etag"]
        assert client.get(url, headers={**headers, "If-None-Match":picture.headers["etag"]}).status_code == 304
        assert client.get(url, headers={**headers, "Sec-Fetch-Dest":"document"}).content == data
        assert client.head(url, headers=headers).headers["content-length"] == str(len(picture.content))
    assert path.read_bytes() == data
    assert vector_svg(data[:100] + b"!" + data[101:]) is None
    assert vector_svg(data[:-1] + b"!") is None


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
def test_ink_and_labels_without_other_question_or_image_references(tmp_path, rotation):
    with fitz.open() as doc:
        p = doc.new_page(width=300, height=300)
        p.insert_text((10, 22), "Adjacent question")
        p.draw_line((96, 135), (204, 135), width=1, dashes="[6 6] 0")
        p.insert_text((116, 120), "B")
        p.insert_text((50, 250), "Correct answer is C")
        p.set_rotation(rotation)
        original = doc.tobytes()
        url = crop_pdf_figure(p, [250, 250, 750, 750], tmp_path, "/static/uploads", "proof")
        assert p.rotation == rotation and "Adjacent" in p.get_text()
        assert original and len(doc) == 1
    path = tmp_path / Path(url).name
    svg = file_vector(path)
    assert svg and b"data-text" not in svg and b"stroke-dasharray" not in svg
    assert svg.count(b"<use") == 1 and svg.count(b"M") >= 9
    sources, figures = latex_figures(
        [r"\includegraphics{images/" + path.name + "}\n% " + r"\includegraphics{" + path.name + "}"], [path])
    assert len(figures) == 1 and "images/mb-" in sources[0] and sources[0].endswith(path.name+"}")
    with fitz.open(stream=next(iter(figures.values())), filetype="pdf") as pdf:
        assert not pdf[0].get_images()
        assert sum(len(seg["items"]) for seg in pdf[0].get_drawings()) >= 9


def _metafile(ext):
    pack = struct.pack
    pts = (10, 90, 110, 90, 60, 10)
    if ext == "emf":
        return (pack("<II8i4IHH3I4i", 1,88,0,0,120,100,0,0,3048,2540,0x464d4520,0x10000,
                     160,3,1,0,0,0,0,1000,1000,254,254)
                + pack("<II4iI6i",3,52,10,10,110,90,3,*pts) + pack("<5I",14,20,0,0,20))
    head = pack("<IHhhhhHI",0x9ac6cdd7,0,0,0,120,100,72,0)
    head += pack("<H",reduce(xor,struct.unpack("<10H",head)))
    return (head + pack("<HHHIHIH",1,9,0x300,32,0,10,0) + pack("<IHhh",5,0x20B,0,0)
            + pack("<IHhh",5,0x20C,100,120) + pack("<IHH6h",10,0x0324,3,*pts) + pack("<IH",3,0))


@pytest.mark.parametrize("extension", ["wmf", "emf"])
def test_metafile_lines_work_without_office(tmp_path, monkeypatch, extension):
    monkeypatch.setenv("MATHBANK_SOFFICE_PATH", str(tmp_path/"absent"))
    data = _metafile(extension)
    assert line_metafile(data[:-1], "." + extension) is None
    result = _docx(tmp_path, data, extension)
    assert result["image_count"] == 1
    assert file_vector(tmp_path/Path(result["image_paths"][0]).name)


@pytest.mark.parametrize("axis", ["H", "V"])
def test_monotone_sampled_dash_keeps_phase_and_rejects_reversal(axis):
    def draw(coords):
        raw = (f'<svg xmlns="http://www.w3.org/2000/svg" width="120" height="120">'
               f'<path d="M5 5{axis}{coords}" fill="none" stroke="black" '
               'stroke-dasharray="4.5,3" stroke-dashoffset="1"/></svg>')
        return passive_svg(raw.encode())
    assert draw(" ".join(str(i/4) for i in range(21, 421))) == draw("105")
    with pytest.raises(ValueError):
        draw("80 45 105")


def test_vector_rebinding_requires_intact_source_and_matching_normalized_raster():
    from mathbank.asset_security import normalize_raster_image
    paired = from_svg(SVG)
    clean = normalize_raster_image(paired).data
    assert vector_svg(rebind_vector(paired, clean, limit=1_000_000)) == vector_svg(paired)
    assert rebind_vector(paired + b"trailing", clean, limit=1_000_000) == clean
    assert rebind_vector(paired, clean, limit=len(clean)) == clean
    other = normalize_raster_image(from_svg(SVG.replace(b"60 10", b"60 65"))).data
    assert rebind_vector(paired, other, limit=1_000_000) == other


def test_unsupported_dash_is_never_solid_and_scanned_content_stays_raster(tmp_path):
    assert from_svg(SVG.replace(b"<path ", b'<path stroke-dasharray="2,3" ')) is None
    with fitz.open() as doc:
        page = doc.new_page(width=200, height=200)
        page.insert_image(fitz.Rect(30, 30, 60, 60), stream=from_svg(SVG))
        page.draw_rect(fitz.Rect(40, 40, 80, 80))
        url = crop_pdf_figure(page,[100,100,500,500],tmp_path,"/static/uploads","mixed")
        assert not file_vector(tmp_path/Path(url).name)


def test_native_group_uses_one_image_instead_of_orphaned_label_text(tmp_path, monkeypatch):
    from mathbank import docx_source_evidence
    monkeypatch.setattr(docx_source_evidence, "find_docx_renderer", lambda: pytest.fail("unexpected renderer"))
    w = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    wp = "http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing"
    a = "http://schemas.openxmlformats.org/drawingml/2006/main"
    g = "http://schemas.microsoft.com/office/word/2010/wordprocessingGroup"
    s = "http://schemas.microsoft.com/office/word/2010/wordprocessingShape"
    group = f'''<w:document xmlns:w="{w}" xmlns:wp="{wp}" xmlns:a="{a}" xmlns:wpg="{g}" xmlns:wps="{s}">
      <w:body><w:p><w:r><w:t>1. 求面积。</w:t><w:drawing><wp:inline>
      <wp:extent cx="1524000" cy="1270000"/><a:graphic><a:graphicData uri="{g}">
      <wpg:wgp><wpg:grpSpPr><a:xfrm><a:chOff x="10" y="10"/><a:chExt cx="120" cy="100"/>
      </a:xfrm></wpg:grpSpPr><wps:wsp><wps:spPr><a:xfrm><a:off x="25" y="40"/>
      <a:ext cx="85" cy="55"/></a:xfrm><a:prstGeom prst="line"/><a:ln w="12700">
      <a:prstDash val="dash"/></a:ln></wps:spPr></wps:wsp>
      <wps:wsp><wps:spPr><a:xfrm><a:off x="10" y="10"/><a:ext cx="30" cy="30"/></a:xfrm>
      <a:prstGeom prst="rect"/><a:ln><a:noFill/></a:ln></wps:spPr>
      <wps:txbx><w:txbxContent><w:p><w:r><w:t>A</w:t></w:r></w:p></w:txbxContent></wps:txbx>
      <wps:bodyPr/></wps:wsp></wpg:wgp></a:graphicData></a:graphic>
      </wp:inline></w:drawing></w:r></w:p></w:body></w:document>'''
    stream = BytesIO()
    with ZipFile(stream, "w") as z:
        z.writestr("word/document.xml", group)
        z.writestr("[Content_Types].xml", '<Types/>')
        z.writestr("word/_rels/document.xml.rels", "<Relationships/>")
    result = extract_docx_markdown(stream.getvalue(), output_dir=tmp_path)
    assert result["image_count"] == result["diagnostics"]["vector_figures"] == 1
    assert result["diagnostics"]["review_required"] and not result["diagnostics"]["images_unavailable"]
    assert "A" not in result["markdown"].split("![]")[0]
    svg = file_vector(tmp_path/Path(result["image_paths"][0]).name)
    assert svg.count(b"<use") == 1 and b"stroke-dasharray" not in svg


def test_manual_crop_reads_the_bound_pdf_and_falls_back_when_it_is_missing(client):
    import hashlib
    import uuid
    import main

    task_id = str(uuid.uuid4())
    image = Path(main.TMP_UPLOAD_DIR)/f"pdf_page_{task_id}_0.png"
    with fitz.open() as doc:
        p = doc.new_page(width=200, height=200)
        p.draw_rect(fitz.Rect(60, 60, 120, 120))
        p.get_pixmap(matrix=fitz.Matrix(2, 2)).save(image)
        source = doc.tobytes()
    main.DOCUMENT_TASK_INPUTS[task_id] = source
    desc = {"document_type": "pdf", "sha256": hashlib.sha256(source).hexdigest(), "bytes": len(source)}
    main.DOCUMENT_TASKS.create(task_id, document_input=desc, document_type="pdf", page_numbers=[1],
                               temp_assets=[f"/{main.UPLOAD_DIR_REL}/tmp/{image.name}"])
    main.DOCUMENT_TASKS.complete(task_id)
    try:
        for available in (True, False):
            if not available:
                main.DOCUMENT_TASK_INPUTS.pop(task_id)
            response = client.post("/api/ai/manual-crop-pdf", headers={"X-Local-Token": main.LOCAL_TOKEN},
                                   json={"task_id":task_id, "page_index":0, "xmin":20, "ymin":20, "xmax":70, "ymax":70})
            assert response.status_code == 200
            png = Path(main.TMP_UPLOAD_DIR)/Path(response.json()["image_path"]).name
            assert bool(file_vector(png)) is available
    finally:
        main.DOCUMENT_TASK_INPUTS.pop(task_id, None)
        main._delete_task_temp_assets(main.DOCUMENT_TASKS.remove(task_id)["temp_assets"])


def test_source_svg_accepts_only_plain_presentation_styles():
    styled = SVG.replace(b'stroke="black" fill="none"', b'style="stroke: black;fill: none;stroke-width: 2"')
    assert b"style=" not in vector_svg(from_svg(styled))
    assert from_svg(styled.replace(b"black", b"url(https://example.invalid/a)")) is None
    assert from_svg(styled.replace(b"stroke:", b"background:")) is None
