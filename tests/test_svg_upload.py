"""Direct editor SVG insertion through persistence and the actual paper exporters."""
from io import BytesIO
import os
from pathlib import Path
from zipfile import ZipFile

from lxml import etree as ET
import pymupdf as fitz
import pytest

from mathbank.vector_figures import normalize_svg_upload, vector_svg

STEM = b'''<?xml version="1.0" encoding="UTF-8"?>
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 160 120">
  <title>Source only</title>
  <path d="M10 110 L80 10 L150 110 Z" fill="none" stroke="red" stroke-width="3"/>
  <line x1="80" y1="10" x2="80" y2="110" stroke="black" stroke-dasharray="5 4"/>
</svg>'''
ANSWER = '''<svg width="200" height="160">
  <circle cx="100" cy="80" r="62" style="fill:none;stroke:rgb(0, 0, 255);stroke-width:3"/>
  <text x="96" y="84" style="font-size:15px">O</text>
</svg>'''.encode()


def _upload(client, data, name="image.svg", mime="image/svg+xml"):
    from main import LOCAL_TOKEN
    return client.post("/api/upload", files={"file": (name, data, mime)}, headers={"X-Local-Token": LOCAL_TOKEN})


@pytest.mark.parametrize("size", ['width="100%" height="100%"', 'width="480px"', 'height="100%"'])
def test_responsive_svg_retains_viewbox_and_light_colors(size):
    data = normalize_svg_upload(f'''
        <svg {size} viewBox="-120 -60 240 120" preserveAspectRatio="xMidYMid meet" role="img">
          <rect x="-100" y="-40" width="200" height="80" fill="yellow"><title id="label">box</title></rect>
        </svg>'''.encode())
    assert data.width == 2 * data.height
    svg = vector_svg(data.data)
    assert b"#ffff00" in svg and b"<title" not in svg


def test_invalid_svg_upload_never_writes_source_or_falls_back_to_bitmap(client, monkeypatch):
    from mathbank import vector_figures
    from mathbank.paths import TEST_UPLOADS_DIR
    before = set(TEST_UPLOADS_DIR.iterdir())
    for bad in (
        b"<script/>", b'<path onclick="run()"/>', b'<image href="file:///a"/>',
        b'<use href="https://example.invalid/"/>', b'<foreignObject/>', b'<style/>',
        b'<g style="fill:url(https://example.invalid/)"/>', b"<broken>",
    ):
        response = _upload(client, STEM.replace(b"</svg>", bad + b"</svg>"), "test.png", "image/png")
        assert response.status_code == 400 and "SVG" in response.json()["message"]
    for data in (b"<!DOCTYPE svg>" + ANSWER, b"<svg/>", STEM + b" " * (768 * 1024)):
        assert _upload(client, data).status_code == 400
    monkeypatch.setattr(vector_figures, "_vector_pdf", lambda svg: None)
    assert _upload(client, STEM).status_code == 400
    assert set(TEST_UPLOADS_DIR.iterdir()) == before


@pytest.fixture
def svg_question(client, request):
    from main import LOCAL_TOKEN
    from mathbank.paths import TEST_UPLOADS_DIR
    headers = {"X-Local-Token": LOCAL_TOKEN}
    images = {}
    for response in (_upload(client, STEM), _upload(client, ANSWER, "clip.SVG", "application/octet-stream")):
        assert response.status_code == 200, response.text
        url = response.json()["file_path"]
        path = TEST_UPLOADS_DIR / Path(url).name
        request.addfinalizer(lambda p=path: p.unlink(missing_ok=True))
        assert response.json()["vector"] and path.suffix == ".png"
        svg = vector_svg(path.read_bytes())
        assert svg and b"<path" in svg and b"Source only" not in svg and b"<text" not in svg
        picture = client.get(url, headers={"Accept": "image/svg+xml", "Sec-Fetch-Dest": "image"})
        assert picture.content == svg and picture.headers["content-type"] == "image/svg+xml"
        images[url] = svg
    stem, answer = images
    response = client.post("/api/questions", headers=headers, data={
        "content": f"如图，作三角形的外接圆。\n\n![插图]({stem})",
        "answer_markdown": f"圆心为三边垂直平分线的交点。\n\n![图片解答]({answer})",
        "image_paths": "[]", "question_type": "detailed_answer", "difficulty": "medium",
    })
    assert response.status_code == 200, response.text
    qid = response.json()["question"]["id"]
    saved = client.get(f"/api/questions/{qid}").json()
    assert set(saved["image_paths"]) == set(images)
    assert stem in saved["content"] and answer in saved["answer_markdown"]
    payload = {"title": "作图练习", "paper_type": "exam", "include_answers": True,
               "show_notice": False, "show_secret": False, "questions": [{"id": qid, "score": 10}]}
    return headers, payload, list(images.values())


@pytest.mark.parametrize("answers,mode", [(False, "with_questions"), (True, "with_questions"), (True, "answers_only")])
def test_uploaded_svg_word_blips_match_previews_and_answer_visibility(client, svg_question, answers, mode):
    headers, payload, drawings = svg_question
    response = client.post("/api/paper/export/word", headers=headers,
                           json={**payload, "as_single_docx": True, "include_answers": answers, "answer_mode": mode})
    assert response.status_code == 200 and response.headers["X-Word-Missing-Images"] == "0"
    with ZipFile(BytesIO(response.content)) as z:
        rels = {r.get("Id"): r.get("Target") for r in ET.fromstring(z.read("word/_rels/document.xml.rels"))}
        embed = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}embed"
        root = ET.fromstring(z.read("word/document.xml"))
        actual = []
        for blip in root.findall(".//{http://schemas.openxmlformats.org/drawingml/2006/main}blip"):
            svg = blip.find(".//{http://schemas.microsoft.com/office/drawing/2016/SVG/main}svgBlip")
            assert svg is not None
            drawing = z.read("word/" + rels[svg.get(embed)])
            assert vector_svg(z.read("word/" + rels[blip.get(embed)])) == drawing
            actual.append(drawing)
        expected = drawings if answers else drawings[:1]
        assert actual == (expected[1:] if mode == "answers_only" else expected)


@pytest.mark.skipif(os.getenv("MATHBANK_TEST_EXPORT_NATIVE") != "1", reason="opt-in XeLaTeX")
@pytest.mark.parametrize("answers,mode", [(False, "with_questions"), (True, "with_questions"), (True, "answers_only")])
def test_uploaded_svg_pdf_contains_expected_drawings_without_raster_images(client, svg_question, answers, mode):
    headers, payload, _ = svg_question
    response = client.post("/api/paper/export/pdf", headers=headers,
                           json={**payload, "include_answers": answers, "answer_mode": mode})
    assert response.status_code == 200, response.text[:1000]
    with fitz.open(stream=response.content, filetype="pdf") as doc:
        assert not any(page.get_image_info() for page in doc)
        colors = [d["color"] for page in doc for d in page.get_drawings() if d["color"]]
        red, blue = (1., 0., 0.), (0., 0., 1.)
        assert (red in colors) == (mode == "with_questions")
        assert (blue in colors) == answers
        if red in colors and blue in colors:
            assert colors.index(red) < colors.index(blue)
