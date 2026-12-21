"""Offline material intake, validation and local Word/TeX/PDF artifacts in throwaway folders."""

import base64
import hashlib
import io
import os
from pathlib import Path
import zipfile

from docx import Document
from docx.shared import Inches
from PIL import Image
import pymupdf
import pytest

from mathbank import mcp_workspace as ws
from mathbank.mcp_materials import create_material
from mathbank.mcp_workspace_api import prepare_cards
from mathbank.vector_figures import file_vector, vector_svg
from test_mcp_tools import call, library, ok, update


@pytest.fixture(autouse=True)
def private_exchange(tmp_path, monkeypatch):
    monkeypatch.setattr(ws, "MCP_WORKSPACE_DIR", tmp_path / ".system_generated/assistant")
    def unexpected(*a, **k):
        pytest.fail("MCP did not stay local")
    import socket
    monkeypatch.setattr(socket, "create_connection", unexpected)


def raster():
    output = io.BytesIO()
    Image.new("RGB", (160, 100), "navy").save(output, format="PNG")
    return output.getvalue()


def test_material_only_by_opaque_id_and_cropped_review_without_library_edit(library):
    before = library[0].read_bytes()
    with pymupdf.open() as doc:
        page = doc.new_page(width=400, height=250)
        page.draw_rect((10, 10, 100, 100))
        doc.new_page(width=100, height=200)
        record = create_material(doc.tobytes(), "pdf", "自编测试卷")
    key = record["id"]
    assert record["count"] == 2
    output = call(library, "read_import_material", material_id=key)
    first = output["structuredContent"]
    assert first["next_page"] == 2 and first["unit"] == "image"
    assert output["content"][1]["type"] == "image"
    assert ok(library, "read_import_material", material_id=key, page=2)["next_page"] is None
    assert call(library, "read_import_material", material_id=key, page=3)["isError"]
    assert "list_materials" not in str(output)
    rows = [{"content": "课堂例题 [[图1]]", "answer_markdown": "解答 [[图2]]",
             "review": "核对图文", "figures": [{"page": 1, "box": [0, 0, 500, 600]}, {"page": 2}],
             "knowledge_points": [{"code": "p1", "role": "main"}]}]
    draft = ok(library, "submit_questions", questions=rows, material_id=key)
    assert draft["status"] == "pending_review"
    assert draft["batch_id"] == ok(library, "submit_questions", questions=rows, material_id=key)["batch_id"]
    assert len(ws.records("batches")) == 1
    tmp = library[1] / "tmp"
    tmp.mkdir()
    ws.remove("materials", key)
    assert call(library, "read_import_material", material_id=key)["isError"]
    review = prepare_cards(draft["batch_id"], tmp, "static/uploads", "A")
    row, = review["questions"]
    assert row["assistant_index"] == 0 and row["knowledge_points"][0]["status"] == "suggested"
    assert row["image_paths"][0] in row["content"] and row["image_paths"][1] in row["answer_markdown"]
    with Image.open(tmp / Path(row["image_paths"][0]).name) as img:
        assert img.size == (first["width"] // 2, first["height"] * 6 // 10)
    assert before == library[0].read_bytes()
    # Unresolved local markers are editable text, not permission to read a file.
    missing = ok(library, "submit_questions", questions=[{"content": "题目 [[图1]]"}])
    assert missing["format_issues"][0]["number"] == 1
    pending, = prepare_cards(missing["batch_id"], tmp, "static/uploads", "A")["questions"]
    assert pending["content"] == "题目 [[图1]]" and not pending["image_paths"]
    assert pending["assistant_format_issue"] == missing["format_issues"][0]["reason"]


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
def test_pdf_vector_candidate_preview_and_staging_share_one_crop(library, rotation):
    with pymupdf.open() as doc:
        page = doc.new_page(width=400, height=300)
        page.draw_polyline([(90, 190), (160, 80), (230, 190), (90, 190)])
        page.draw_line((160, 80), (160, 190), dashes="[4 3] 0")
        page.insert_text((156, 74), "A", fontsize=11)
        page.insert_text((85, 238), "Unrelated question")
        page.set_cropbox(pymupdf.Rect(30, 15, 340, 275))
        page.set_rotation(rotation)
        material = create_material(doc.tobytes(), "pdf", "原生线图")["id"]
    full = ok(library, "read_import_material", material_id=material)
    candidate, = full["vector_candidates"]
    assert set(candidate) == {"id", "box"} and "_label_geometry" not in str(full)
    ref = {"page": 1, "box": candidate["box"]}
    result = call(library, "read_import_material", material_id=material, **ref)
    meta = result["structuredContent"]
    assert meta["has_vector"] and meta["box"] == ref["box"]
    assert [meta["page_width"], meta["page_height"]] == [full["width"], full["height"]]
    x0, y0, x1, y1 = meta["pixel_box"]
    assert [x1-x0, y1-y0] == [meta["width"], meta["height"]]
    picture = result["content"][1]
    assert picture["mimeType"] == "image/png"
    data = base64.b64decode(picture["data"])
    svg = vector_svg(data)
    assert svg and svg.count(b"<use") == 1 and b"<image" not in svg
    assert b"stroke-dasharray" not in svg and svg.count(b"M") > 10
    direct = call(library, "read_import_material", material_id=material, prefer_svg=True, **ref)
    assert direct["content"][1]["mimeType"] == "image/svg+xml"
    assert base64.b64decode(direct["content"][1]["data"]) == svg
    assert not ws.records("batches")
    args = dict(material_id=material, questions=[{"content": "求证。[[图1]]", "figures": [ref]}])
    key = ok(library, "submit_questions", **args)["batch_id"]
    assert ws.read_file(ws.folder("batches", key) / "0-1.png") == data
    ws.remove("materials", material)
    tmp = library[1] / "tmp"
    tmp.mkdir()
    row, = prepare_cards(key, tmp, "static/uploads", "A")["questions"]
    assert file_vector(tmp / Path(row["image_paths"][0]).name) == svg


def test_pdf_preview_preserves_fallback_and_rejects_invalid_references(library, monkeypatch):
    from mathbank import mcp_materials
    with pymupdf.open() as doc:
        page = doc.new_page(width=200, height=200)
        page.draw_line((40, 40), (90, 85))
        page.insert_image((50, 50, 90, 75), stream=raster())
        page = doc.new_page(width=200, height=200)
        page.draw_rect((65, 65, 130, 130))
        material = create_material(doc.tobytes(), "pdf", "混合图")["id"]
    def preview(**args):
        return call(library, "read_import_material", material_id=material, prefer_svg=True, **args)
    for bad in (None, [5, 0, 4, 1], [0, 0, 1, 1], [0, 0, 900, 1001], [False, 5, 500, 600]):
        assert preview(box=bad)["isError"]
    box = [100, 100, 800, 800]
    assert preview(box=box, figure=1)["isError"]
    assert preview(box=box, page=3)["isError"]
    for args in (dict(box=box), dict(page=2, box=[0, 0, 1000, 1000])):
        result = preview(**args)
        assert not result["structuredContent"]["has_vector"]
        assert result["content"][1]["mimeType"] == "image/png"
    drawing = preview(page=2, box=box)
    assert drawing["structuredContent"]["has_vector"]
    # If the validated pair would exceed the wire budget, keep the PNG.
    paired = call(library, "read_import_material", material_id=material, page=2, box=box)
    monkeypatch.setattr(mcp_materials, "IMAGE_LIMIT", len(base64.b64decode(paired["content"][1]["data"])) - 1)
    limited = preview(page=2, box=box)
    assert not limited["structuredContent"]["has_vector"]
    assert limited["content"][1]["mimeType"] == "image/png"
    image = create_material(raster(), "png", "普通图片")
    assert call(library, "read_import_material", material_id=image["id"], box=box)["isError"]


def _form_with_adjacent_text(*, extra_label=False, inherited_join=0):
    with pymupdf.open() as doc, pymupdf.open() as diagram:
        figure = diagram.new_page(width=140, height=120)
        if inherited_join:
            figure.draw_line((65, 25), (95, 25))
        figure.draw_polyline([(5, 18), (128, 18), (115, 114), (5, 18)])
        figure.draw_line((115, 114), (115, 18), dashes="[3 2] 0")
        figure.insert_text((125, 14), "A", fontsize=10)
        page = doc.new_page(width=400, height=300)
        page.insert_text((22, 140), "题目说明文字" * 5, fontsize=8, fontname="china-s")
        if extra_label:
            page.insert_text((240, 90), "B", fontsize=10)
        page.show_pdf_page(pymupdf.Rect(200, 45, 340, 165), diagram, 0)
        # Office-style clipping and placement around a self-contained Form.
        commands = page.read_contents().replace(b"/fzFrm0 Do", b"200 135 140 120 re W n 1 0 0 1 0 0 cm /fzFrm0 Do")
        if inherited_join:
            commands = f"{inherited_join} j\n".encode() + commands
        xref = page.get_contents()[0]
        doc.update_stream(xref, commands)
        page.set_contents(xref)
        return doc.tobytes()


@pytest.mark.parametrize("extra_label", [False, True])
def test_form_isolated_only_when_all_differences_are_in_neighboring_prose(library, extra_label):
    material = create_material(_form_with_adjacent_text(extra_label=extra_label), "pdf", "图文重叠")["id"]
    full = ok(library, "read_import_material", material_id=material)
    candidate, = full["vector_candidates"]
    result = call(library, "read_import_material", material_id=material, box=candidate["box"])
    meta = result["structuredContent"]
    assert meta["isolated_form"] is (not extra_label)
    image = Image.open(io.BytesIO(base64.b64decode(result["content"][1]["data"])))
    if extra_label:
        # The B outside this Form is not prose, so the page crop must retain it.
        x, y = 240 * 3 - meta["pixel_box"][0], 90 * 3 - meta["pixel_box"][1]
        assert image.crop((x, y-22, x+18, y)).convert("L").getextrema()[0] < 180
    else:
        assert meta["has_vector"] and meta["pixel_box"] == [600, 135, 1020, 495]
        assert image.crop((0, 265, 160, 300)).convert("L").getextrema()[0] == 255


def test_word_and_text_read_locally_and_paginate(library):
    word = Document()
    word.add_paragraph("第一题：求值。")
    word.add_picture(io.BytesIO(raster()), width=Inches(1))
    out = io.BytesIO()
    word.save(out)
    doc = create_material(out.getvalue(), "docx", "测试")
    result = ok(library, "read_import_material", material_id=doc["id"])
    assert "第一题" in result["text"] and "[[图1]]" in result["text"]
    assert "/figures/" not in result["text"] and result["figure_count"] == 1
    figure = call(library, "read_import_material", material_id=doc["id"], figure=1)
    assert Image.open(io.BytesIO(base64.b64decode(figure["content"][1]["data"]))).size == (160, 100)
    for kind in ("txt", "md", "tex"):
        value = "正弦函数" * 8000 + "末尾"
        source = create_material(value.encode(), kind, "纯文本")
        items = [ok(library, "read_import_material", material_id=source["id"], page=i) for i in range(1, 4)]
        assert "".join(item["text"] for item in items) == value
        assert items[-1]["next_page"] is None
    for kind in ("pdf", "docx", "png", "exe", "html"):
        with pytest.raises(ws.WorkspaceError):
            create_material(b"bad file", kind, "bad")


@pytest.mark.parametrize("tool,args", [
    ("read_import_material", {"material_id": "../file"}),
    ("read_import_material", {"material_id": "a" * 32, "path": "private"}),
    ("submit_questions", {"questions": [{"content": "![图](/static/uploads/other.png)"}]}),
    ("submit_questions", {"questions": [{"content": "<img src='https://example.org/'>"}]}),
    ("submit_questions", {"questions": [{"content": "题目 [[图1]]", "figures": [{"page": 1}]}]}),
    ("submit_questions", {"questions": [{"content": "题目", "saved": True}]}),
    ("submit_questions", {"questions": [{"content": "题目", "knowledge_points": [{"code": "bad-code"}]}]}),
    ("submit_questions", {"questions": [{"content": "题目", "category_compulsory": "invalid"}]}),
    ("submit_questions", {"questions": [{"content": "题目", "question_type": "invalid"}]}),
    ("submit_questions", {"version_code": "B", "questions": [{"content": "题目"}]}),
    ("submit_questions", {"questions": [{"content": "题目"}] * 21}),
    ("commit_import", {"batch_id": "f" * 32}),
    ("commit_import", {"batch_id": "a" * 32, "preview_token": "a" * 64, "allow_duplicate": True}),
    ("preview_import", {"batch_id": "a" * 32, "url": "https://example.org"}),
    ("export_paper", {"title": "测试", "ids": [3], "path": "/tmp/output"}),
    ("export_paper", {"title": "测试", "ids": [3], "seq_nums": [1]}),
    ("export_paper", {"title": "测试", "ids": [3, 3]}),
    ("export_paper", {"title": "测试", "ids": [3, 4]}),
    ("export_paper", {"title": "测试", "ids": [3], "scores": []}),
    ("export_paper", {"title": "测试", "ids": [3], "revision_sha256": ["stale"]}),
    ("export_paper", {"title": "测试", "ids": [3], "paper_type": "exam_19"}),
    ("export_paper", {"title": "测试", "ids": [3], "solution_space_lines": [-1]}),
])
def test_invalid_operations_do_not_publish(library, tool, args):
    before = library[0].read_bytes()
    result = call(library, tool, **args)
    assert result["isError"] and "structuredContent" not in result
    assert str(library[0].parent) not in str(result)
    assert all(ws.records(kind) == [] for kind in ws.KINDS)
    assert library[0].read_bytes() == before


def test_session_does_not_hydrate_other_material_or_follow_links(library, tmp_path):
    source = create_material(raster(), "png", "图片")
    root = ws.folder("materials", source["id"])
    (root / "source").unlink()
    private = tmp_path / "private.png"
    private.write_bytes(raster())
    os.link(private, root / "source")
    assert call(library, "read_import_material", material_id=source["id"])["isError"]
    assert private.exists()
    with pytest.raises(ws.WorkspaceError):
        ws.remove("materials", "../other")
    ws.remove("materials", source["id"])
    assert private.is_file()


def test_export_student_and_teacher_keep_original_order_and_private_roles(library):
    for name in ("student.png", "teacher.png", "review.png", "reference.png"):
        (library[1] / name).write_bytes(raster())
    update(library, "UPDATE questions SET content=?,answer_markdown=?,review=?,tikz_reference_image_path=? WHERE id=3",
           "STEMMARK ![](/static/uploads/student.png)", "SOLMARK ![](/static/uploads/teacher.png)",
           "REVIEWMARK ![](/static/uploads/review.png)", "/static/uploads/reference.png")
    before = library[0].read_bytes()
    student = ok(library, "export_paper", ids=[9, 3], title="期中练习", format="tex", scores=[6, 8])
    assert student["seq_nums"] == [2, 1]
    name, raw = ws.exported_bytes(student["id"])
    assert raw == Path(student["local_path"]).read_bytes()
    assert hashlib.sha256(raw).hexdigest() == student["sha256"]
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        assert "参考答案与解析.tex" not in z.namelist()
        assert [n for n in z.namelist() if n.startswith("images/")] == ["images/student.png"]
        text = z.read("试卷正文.tex").decode()
        assert "STEMMARK" in text and "SOLMARK" not in text and "REVIEWMARK" not in text
    teacher = ok(library, "export_paper", seq_nums=[1], title="期中练习", format="tex", edition="both")
    with zipfile.ZipFile(teacher["local_path"]) as z:
        assert sorted(n for n in z.namelist() if n.startswith("images/")) == ["images/student.png", "images/teacher.png"]
        assert "SOLMARK" in z.read("参考答案与解析.tex").decode()
    assert library[0].read_bytes() == before
    assert len(ws.records("exports")) == 2
    Path(student["local_path"]).write_bytes(b"replaced")
    with pytest.raises(ws.WorkspaceError):
        ws.exported_bytes(student["id"])
    ws.remove("exports", student["id"])
    assert not Path(student["local_path"]).exists()


def test_word_content_isolated_without_tex_dependencies(library):
    update(library, "UPDATE questions SET content='STEMMARK', answer_markdown='SOLMARK',review='REVIEWMARK' WHERE id=3")
    for edition, stem, answer in (("student", True, False), ("teacher", True, True), ("answers_only", False, True)):
        result = ok(library, "export_paper", title="作业", ids=[3], format="word", edition=edition)
        with zipfile.ZipFile(result["local_path"]) as z:
            xml = z.read("word/document.xml")
            assert (b"STEMMARK" in xml) is stem and (b"SOLMARK" in xml) is answer
            assert b"REVIEWMARK" not in xml


@pytest.mark.skipif(os.environ.get("MATHBANK_TEST_MCP_NATIVE") != "1", reason="requires XeLaTeX and Pandoc")
def test_compiled_exports_have_math_and_no_answer_leaks(library):
    update(library, "UPDATE questions SET content=?,answer_markdown=? WHERE id=3",
           "STEMMARK $x^2=4$", "SOLMARK $x=2$ 或 $x=-2$")
    for fmt in ("pdf", "bundle", "word"):
        item = ok(library, "export_paper", title="方程练习", format=fmt, edition="both", ids=[3])
        with zipfile.ZipFile(item["local_path"]) as z:
            if fmt == "word":
                assert item["diagnostics"]["native_formulas"] >= 2
                assert item["diagnostics"]["failed_formulas"] == 0
                docs = [z.read(n) for n in z.namelist() if n.endswith(".docx")]
                assert len(docs) == 2
                for index, raw in enumerate(docs):
                    with zipfile.ZipFile(io.BytesIO(raw)) as doc:
                        xml = doc.read("word/document.xml")
                        assert b"<m:oMath" in xml
                        assert (b"SOLMARK" in xml) is bool(index)
            else:
                for filename, answers in (("试卷正文.pdf", False), ("参考答案与解析.pdf", True)):
                    with pymupdf.open(stream=z.read(filename), filetype="pdf") as doc:
                        text = "".join(page.get_text() for page in doc)
                        assert "STEMMARK" in text and ("SOLMARK" in text) == answers


@pytest.mark.parametrize("kind,content", [
    ("single_choice", r"错误闭合\begin{choices}\item $1$\item $2$\end{choices*}"),
    ("multi_choice", r"不完整\begin{choices}\item $1$\item $2$"),
    ("single_choice", r"只有一个\begin{choices}\item $1$\end{choices}"),
    ("multi_choice", r"空项\begin{choices}\item $1$\item {}\item $2$\end{choices}"),
    ("multi_choice", r"缺标记\begin{choices}$1$\item $2$\item $3$\end{choices}"),
    ("single_choice", r"示例 `\begin{choices}\item A\item B\end{choices}`"),
    ("single_choice", r"转义\\begin{choices}\item $1$\item $2$\\end{choices}"),
    ("fill_in_blank", r"正文中没有作答处，只有 `\fillin`。"),
    ("fill_in_blank", r"请填空。\\fillin 或 \fillinX"),
    ("fill_in_blank", r"未闭合\fillin[width=3cm"),
    ("fill_in_blank", r"网址 https://example.test/\fillin"),
    ("detailed_answer", "求面积。[[图0]]"),
    ("detailed_answer", "求面积。[[图1]"),
])
def test_invalid_markup_can_be_reviewed_but_is_flagged(library, kind, content):
    draft = ok(library, "submit_questions", questions=[
        {"content": content, "question_type": kind, "answer_markdown": r"解析中的 \fillin 无效。"}])
    assert draft["status"] == "pending_review" and draft["format_issues"][0]["number"] == 1


def test_format_guidance_and_supported_markup(library):
    from mathbank.mcp_question_format import FORMAT_GUIDE
    from mathbank.mcp_server import INSTRUCTIONS
    from mathbank.mcp_tools import list_tools

    submit = next(tool for tool in list_tools() if tool["name"] == "submit_questions")
    assert FORMAT_GUIDE in INSTRUCTIONS and FORMAT_GUIDE in submit["description"]
    field = submit["inputSchema"]["$defs"]["ProposedQuestion"]["properties"]["content"]
    assert FORMAT_GUIDE in field["description"]
    rows = [
        {"question_type": "single_choice", "content": r"选一项。\begin{choices}[columns=2]\item $x$\item $y$\end{choices}"},
        {"question_type": "multi_choice", "content": r"选择。\begin{choices}\item $1$\item $2$\item $3$\end{choices}"},
        {"question_type": "fill_in_blank", "content": r"取 50% 后为\fillin，剩余\fillin*[width=2cm][$x$]。"},
        {"question_type": "detailed_answer", "content": r"求 $f(1)$。"},
    ]
    assert ok(library, "submit_questions", questions=rows)["format_issues"] == []


def test_pdf_page_window_exact_order_limit_and_no_skip(library, monkeypatch):
    from mathbank import mcp_materials as materials
    with pymupdf.open() as doc:
        for i in range(13):
            page = doc.new_page(width=120, height=180)
            page.insert_text((15, 30), f"sheet {i+1}")
            page.insert_image((40, 45, 90, 90), stream=raster())
            page.set_rotation((i % 4) * 90)
        item = create_material(doc.tobytes(), "pdf", "page window")
    args = {"material_id": item["id"]}
    call_pages = lambda **kw: call(library, "read_import_material", **args, **kw)
    whole = call_pages(page_count=12)
    info = whole["structuredContent"]
    assert info["next_page"] == 13 and info["unit"] == "pdf_pages"
    assert [p["page"] for p in info["pages"]] == list(range(1, 13))
    assert len(whole["content"]) == 13
    for page, image in zip(info["pages"], whole["content"][1:]):
        single = call_pages(page=page["page"])
        assert single["content"][1] == image
        assert page["raster_candidates"] == single["structuredContent"]["raster_candidates"]
        assert len(page["raster_candidates"]) == 1 and "_label_geometry" not in str(page)
    last = call_pages(page=13, page_count=12)
    assert last["structuredContent"]["next_page"] is None and len(last["content"]) == 2
    for kw in ({"page_count": 13}, {"page_count": True}, {"page_count": 0},
               {"page_count": 2, "box": [0, 0, 500, 500]}, {"page_count": 2,"figure": 1}):
        assert call_pages(**kw)["isError"]
    sizes = [len(base64.b64decode(pic["data"])) for pic in whole["content"][1:]]
    monkeypatch.setattr(materials, "IMAGE_LIMIT", sum(sizes[:2]))
    limited = call_pages(page_count=12)
    assert limited["structuredContent"]["next_page"] == 3
    assert limited["content"][1:] == whole["content"][1:3]
    with pytest.raises(ws.WorkspaceError, match="已取消"):
        materials.read_material(item["id"], 1, None, page_count=2, cancelled=lambda: True)
    path = ws.folder("materials", item["id"]) / "source"
    path.write_bytes(path.read_bytes()+b"\n")
    assert call_pages()["isError"] and call_pages(page_count=2)["isError"]
    assert call_pages(box=[0,0,500,500])["isError"]


def test_pdf_only_extended_submission_respects_limit_and_read_receipts(library):
    from mathbank.mcp_workspace_api import _receipt, WorkspaceAction
    with pymupdf.open() as doc:
        doc.new_page()
        pdf = create_material(doc.tobytes(), "pdf", "paper")
    other = create_material(b"test", "txt", "plain")
    qs = [{"content": f"question {i}"} for i in range(26)]
    for args in (dict(material_id=other["id"], questions=qs[:21]), dict(material_id=pdf["id"],questions=qs)):
        assert call(library,"submit_questions",**args)["isError"]
    assert call(library,"read_import_material",material_id=other["id"],page_count=2)["isError"]
    batch = ok(library, "submit_questions", material_id=pdf["id"], questions=qs[:25])
    key = batch["batch_id"]
    assert batch["count"] == 25
    action = WorkspaceAction(action="saved",kind="batches",id=key,index=24)
    _receipt(key,action.index)
    status = ok(library,"get_submission_status",batch_id=key)
    assert status["web_saved_numbers"] == [25] and status["receipts"] == []
    assert (status["status"],status["saved"],status["remaining"]) == ("partial",1,24)
