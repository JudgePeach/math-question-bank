"""Exercise the PDF option guard with real PDF pixels; no network or model."""

import re
from copy import deepcopy
from io import BytesIO
from pathlib import Path

import pymupdf as fitz
import pytest
from PIL import Image, ImageDraw, ImageFont

from mathbank.pdf_fidelity import protect_choice_grids
from mathbank.pdf_figures import apply_pdf_layout_reviews
from mathbank.pdf_layout import crop_pdf_figure
from mathbank.task_manager import TaskCancelled
from mathbank.vector_figures import file_vector

URL = "/static/uploads/tmp/parent.png"
IMAGE = f"![插图]({URL})"
CAPTION = "（A） （B） （C） （D）"
STEM = "5. 选择符合条件的图形。\n"
COLORS = ("red", "green", "blue", "black")


def _document(cols=4, *, labels="", join=False, rotation=0, vector=False, side=False):
    # The visible panels always read A,B,C,D even when PDF page coordinates differ.
    w, h = 150 * cols, 560 // cols
    original = Image.new("RGB", (w, h), "white")
    draw = ImageDraw.Draw(original)
    for i, color in enumerate(COLORS):
        x, y = (i % cols) * 150, (i // cols) * 140
        draw.rectangle((x + 38, y + 12, x + 128, y + 104), outline=color, width=4)
        draw.line((x + 38, y + 104, x + 128, y + 12), color, width=3)
        if labels:
            draw.text(
                (x + 6, y + 46) if side else (x + 65, y + 110),
                labels[i],
                fill="black",
                font=ImageFont.load_default(size=22),
            )
    if join:
        draw.line((40, 56, w - 24, 56), "black", width=2)
    document = fitz.open()
    document.new_page()
    page = document.new_page(width=700, height=700)
    page.set_cropbox(fitz.Rect(30, 25, 670, 665))
    page.set_rotation(rotation)
    area = fitz.Rect(20, 32, 20 + w, 32 + h)
    if vector:
        for i, color in enumerate(COLORS):
            x, y = 20 + i % cols * 150, 32 + i // cols * 140
            a = fitz.Rect(x + 38, y + 12, x + 128, y + 104)
            page.draw_rect(a, color=fitz.utils.getColor(color), width=2)
            page.insert_text((x + 54, y + 40), "M", fontsize=14)
            page.draw_line(a.bl, a.tr, color=(0, 0, 0), dashes="[3 2] 0")
    else:
        raw = BytesIO()
        original.rotate(rotation, expand=True).save(raw, "PNG")
        page.insert_image(area * page.derotation_matrix, stream=raw.getvalue())
    box = [v * 1000 / 640 for v in area]
    return document, box


def _layout(box, suffix=IMAGE + "\n" + CAPTION):
    parent = {
        "id": "p2-f1",
        "page_index": 1,
        "image_path": URL,
        "bbox": box,
        "slot_id": "p2-s1",
        "attached": True,
        "review_required": False,
        "review_reasons": [],
    }
    return {
        "page_texts": [STEM + suffix],
        "pages": [
            {
                "page_index": 1,
                "figures": [parent],
                "page_image": "/static/uploads/tmp/page2.png",
                "warnings": [],
            }
        ],
        "diagnostics": {"figures_attached": 1, "figures_extracted": 1, "notes": []},
        "issues": [],
    }


def _run(layout, doc, root, fail=None):
    urls = []

    def crop(page, box, name):
        assert page.number == 1
        if fail and len(urls) == 2:
            raise fail("interrupted")
        urls.append(crop_pdf_figure(page, box, root, "/static/uploads/tmp", name))
        return urls[-1]

    protect_choice_grids(layout, doc, crop=crop, check_cancelled=lambda: None)
    return urls


def _check(layout, urls, output):
    assert len(urls) == len(set(urls)) == 4
    source = layout["page_texts"][0]
    assert source.startswith(STEM)
    assert source.count(r"\begin{choices}") == 1 and source.count(r"\end{choices}") == 1
    assert re.findall(r"\\item !\[插图\]\(([^)]+)\)", source) == urls
    assert URL not in source and "插图待补" not in source and CAPTION not in source
    state = layout["pages"][0]
    assert state["picture_choice_groups"][0]["parents"][0]["image_path"] == URL
    assert layout["diagnostics"]["figures_attached"] == layout["diagnostics"]["figures_extracted"] == 4
    assert [item["option"] for item in state["figures"]] == list("ABCD")
    assert all(f["page_index"] == 1 and f["attached"] for f in state["figures"])
    for name, color in zip(urls, COLORS):
        with Image.open(output / Path(name).name) as image:
            pixel = Image.new("RGB", (1, 1), color).getpixel((0, 0))
            assert (
                sum(
                    n
                    for n, rgb in image.convert("RGB").getcolors(500000)
                    if max(abs(a - b) for a, b in zip(rgb, pixel)) < 30
                )
                > 150
            )


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
@pytest.mark.parametrize("cols", [1, 2, 4])
def test_raster_original_page_number_cropbox_and_rotation(tmp_path, cols, rotation):
    doc, box = _document(cols, rotation=rotation)
    with doc:
        layout = _layout(box)
        urls = _run(layout, doc, tmp_path)
        _check(layout, urls, tmp_path)
        assert not _run(layout, doc, tmp_path)
        for u in urls:
            assert not file_vector(tmp_path / Path(u).name)


@pytest.mark.parametrize("side", [False, True])
@pytest.mark.parametrize("cols", [2, 4])
def test_baked_label_order_is_independent_of_text_layer(tmp_path, side, cols):
    doc, box = _document(cols, labels="ABCD", side=side)
    with doc:
        layout = _layout(box, IMAGE)
        urls = _run(layout, doc, tmp_path)
        _check(layout, urls, tmp_path)
        assert layout["pages"][0]["picture_choice_groups"][0]["method"] == "printed_labels"


@pytest.mark.parametrize(
    "suffix",
    [
        IMAGE + "\nA.  B.  C.  D.",
        "A. B. C. D.\n" + IMAGE,
        r"\begin{choices}\item " + IMAGE + r"\item\item\item\end{choices}",
        r"\begin{choices}\item "
        + IMAGE
        + r"\item [插图待补: 图2]\item [插图待补: 图3]\item [插图待补: 图4]\end{choices}",
        IMAGE + "\n" + r"\begin{choices}\item\item\item\item\end{choices}",
    ],
)
def test_merged_options_do_not_change_neighboring_answers_or_questions(tmp_path, suffix):
    doc, box = _document()
    with doc:
        after = "\n【答案】C\n【解析】理由。\n6. 解不等式。"
        layout = _layout(box, suffix + after)
        urls = _run(layout, doc, tmp_path)
        _check(layout, urls, tmp_path)
        assert layout["page_texts"][0].endswith(after)


def test_original_vector_page_labels_and_inherited_review_scope(tmp_path):
    doc, box = _document(vector=True)
    with doc:
        for i in range(4):
            doc[1].insert_text((80 + 150 * i, 189), "ABCD"[i] + ".")
        layout = _layout(box, IMAGE)
        layout["issues"] = [
            {
                "page_index": 1,
                "reason": "待复核原图",
                "source_excerpt": IMAGE,
                "figure_ids": ["p2-f1"],
                "page_wide": False,
            }
        ]
        parent = layout["pages"][0]["figures"][0]
        parent.update(review_required=True, review_reasons=["待复核原图"], verified_by="vision")
        urls = _run(layout, doc, tmp_path)
        assert len(urls) == 4 and all(file_vector(tmp_path / Path(url).name) for url in urls)
        assert all(f["review_required"] and "verified_by" not in f for f in layout["pages"][0]["figures"])
        questions = [{"content": layout["page_texts"][0]}, {"content": "相邻题目"}]
        apply_pdf_layout_reviews(questions, layout, {})
        assert [f["image_path"] for f in questions[0]["pdf_source_figures"]] == urls
        assert questions[0]["source_review"]["required"]
        assert not questions[1].get("source_review")


@pytest.mark.parametrize(
    "suffix",
    [
        IMAGE,
        IMAGE + "\nA. 甲 B. 乙 C. 丙 D. 丁",
        IMAGE + "\n（A）（B）（D）（C）",
        IMAGE + "\nA. B. C.",
        IMAGE + "\n6. 另有一问。\n" + CAPTION,
        "【解析】\n" + IMAGE + "\n" + CAPTION,
        r"\begin{choices}\item 1\item 2\item 3\item " + IMAGE + r"\end{choices}",
        "`" + IMAGE + "`\n" + CAPTION,
        IMAGE + "\n" + IMAGE + "\n" + CAPTION,
        IMAGE + "\n[插图待补: 图2]\n" + CAPTION,
        "|列一|列二|\n|---|---|\n|说明|" + IMAGE + "|\n" + CAPTION,
    ],
)
def test_shared_stem_text_choices_literals_and_bad_anchors_survive_unchanged(tmp_path, suffix):
    doc, box = _document()
    with doc:
        layout = _layout(box, suffix)
        before = deepcopy(layout)
        assert not _run(layout, doc, tmp_path)
        assert layout == before


@pytest.mark.parametrize("failure", [None, ValueError, OSError, TaskCancelled])
def test_joined_axis_or_incomplete_crop_preserves_parent(tmp_path, failure):
    doc, box = _document(join=failure is None)
    with doc:
        layout = _layout(box)
        before = deepcopy(layout)
        if failure is TaskCancelled:
            with pytest.raises(TaskCancelled):
                _run(layout, doc, tmp_path, failure)
            assert layout == before
        else:
            _run(layout, doc, tmp_path, failure)
            assert layout["diagnostics"]["notes"]
        assert layout["page_texts"] == before["page_texts"]
        assert layout["pages"][0]["figures"] == before["pages"][0]["figures"]


@pytest.mark.parametrize("same", [True, False])
def test_distinct_slots_for_four_identical_or_already_separate_crops(tmp_path, same):
    doc, box = _document()
    with doc:
        layout = _layout(box)
        parent = layout["pages"][0]["figures"][0]
        figures = []
        for i in range(4):
            path = URL if i == 0 else URL.replace("parent", str(i))
            region = box if same else [31.25 + i * 234.375, 50, 31.25 + (i + 1) * 234.375, 268.75]
            figures.append(
                dict(parent, id=f"p2-f{i + 1}", image_path=path, bbox=region, slot_id=f"p2-s{i + 1}")
            )
        layout["pages"][0]["figures"] = figures
        layout["diagnostics"].update(figures_attached=4, figures_extracted=4)
        layout["page_texts"][0] = (
            STEM
            + r"\begin{choices}"
            + "".join(r"\item ![插图](" + f["image_path"] + ")" for f in figures)
            + r"\end{choices}"
        )
        before = deepcopy(layout)
        urls = _run(layout, doc, tmp_path)
        if same:
            _check(layout, urls, tmp_path)
        else:
            assert layout == before


@pytest.mark.parametrize(
    "tail,expected",
    [
        ("***X*** ***Y*** X Z\nY Z X Y\n## （A） （B） （C） （D）", True),
        ("M N P O\n（A） （B） （C） （D）", False),
        ("M N P O\nM N P O\nA. 1 B. 2 C. 3 D. 4", False),
        ("M N P O\nM N P O\n题目文字\n（A） （B） （C） （D）", False),
        ("M N P O\nM N P O\n（A） （B） （C）", False),
    ],
)
def test_detached_vertices_before_empty_row_require_vision(tail, expected):
    from mathbank.pdf_inspector_helper import native_text_quality_reasons

    assert (
        any(
            "图片选项" in s for s in native_text_quality_reasons("（5）如图，选择符合条件的图形。\n" + tail)
        )
        is expected
    )


@pytest.mark.parametrize(
    "physical,transcribed,expected", [("（5）", "（5）", True), ("（6）", "（5）", False)]
)
def test_bracketed_number_requires_independent_single_page_heading(
    tmp_path, physical, transcribed, expected
):
    doc, box = _document()
    with doc:
        doc.delete_page(0)
        stem = "如图选择正确的图形"
        doc[0].insert_text((18, 20), physical + stem, fontname="china-s")
        layout = _layout(box)
        layout["page_texts"] = [transcribed + stem + "\n" + IMAGE + "\n" + CAPTION]
        state = layout["pages"][0]
        state["page_index"] = state["figures"][0]["page_index"] = 0

        def crop(page, region, name):
            return crop_pdf_figure(page, region, tmp_path, "/static/uploads/tmp", name)

        protect_choice_grids(layout, doc, crop=crop, check_cancelled=lambda: None)
        assert layout["page_texts"][0].startswith(("5. " if expected else transcribed) + stem)
        assert state["before_picture_choices"].startswith(transcribed)


def test_conflicting_native_captions_leave_original_intact(tmp_path):
    doc, box = _document()
    with doc:
        for i, c in enumerate("BACD"):
            doc[1].insert_text((80 + i * 150, 188), c + ".")
        layout = _layout(box)
        assert not _run(layout, doc, tmp_path)
        assert layout["page_texts"] == [STEM + IMAGE + "\n" + CAPTION]
        assert layout["diagnostics"]["notes"]


def test_stem_picture_preceding_the_combined_options_is_preserved(tmp_path):
    doc, box = _document()
    with doc:
        layout = _layout(box)
        page = layout["pages"][0]
        stem_url = "/static/uploads/tmp/stem.png"
        stem = dict(page["figures"][0], id="p2-s", image_path=stem_url, bbox=[100, 450, 530, 710])
        page["figures"].insert(0, stem)
        layout["diagnostics"].update(figures_attached=2, figures_extracted=2)
        prefix = STEM + f"![插图]({stem_url})\n下列图形正确的是\n"
        layout["page_texts"][0] = prefix + IMAGE + "\n" + CAPTION
        urls = _run(layout, doc, tmp_path)
        assert len(urls) == 4 and layout["page_texts"][0].startswith(prefix)
        assert layout["page_texts"][0].count(stem_url) == 1
        assert page["figures"][0] == stem and layout["diagnostics"]["figures_attached"] == 5
