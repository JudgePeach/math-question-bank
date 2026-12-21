"""Grouped Word artwork, four-panel rasters, and diagrams shared by text options."""

import re
import zipfile
from io import BytesIO
from pathlib import Path

import pytest
from PIL import Image, ImageDraw, ImageFont

from mathbank.docx_helper import extract_docx_markdown
from mathbank.docx_source_scopes import verify_source_review_evidence
from mathbank.source_metadata import prepare_word_source_metadata

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
A = "http://schemas.openxmlformats.org/drawingml/2006/main"
WP = "http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing"
R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
G = "http://schemas.microsoft.com/office/word/2010/wordprocessingGroup"
PIC = "http://schemas.openxmlformats.org/drawingml/2006/picture"
MC = "http://schemas.openxmlformats.org/markup-compatibility/2006"
COLORS = ("red", "green", "blue", "black")
LABELS = "（A）   （B）   （C）   （D）"


def _picture(i, x=0, y=0):
    return (
        f'<pic:pic><pic:blipFill><a:blip r:embed="r{i}"/></pic:blipFill>'
        f'<pic:spPr><a:xfrm><a:off x="{x}" y="{y}"/><a:ext cx="90" cy="80"/>'
        '</a:xfrm><a:prstGeom prst="rect"/></pic:spPr></pic:pic>'
    )


def _group(cols=4):
    return (
        "<wpg:wgp><wpg:grpSpPr><a:xfrm/></wpg:grpSpPr>"
        + "".join(_picture(i, 100 * (i % cols), 100 * (i // cols)) for i in [1, 2, 0, 3])
        + "</wpg:wgp>"
    )


def _p(text):
    return f"<w:p><w:r><w:t>{text}</w:t></w:r></w:p>"


def _drawing(node):
    return (
        '<w:drawing><wp:inline><a:graphic><a:graphicData uri="'
        + (G if "wpg:wgp" in node else PIC)
        + '">'
        + node
        + "</a:graphicData></a:graphic></wp:inline></w:drawing>"
    )


def _document(
    images,
    *,
    extension="png",
    graphic=None,
    after=None,
    before="",
    alt=False,
    stem="5. 下列图形中符合条件的是",
):
    drawing = _drawing(graphic or _picture(0))
    if alt:
        drawing = (
            '<mc:AlternateContent><mc:Choice Requires="wpg">'
            + drawing
            + "</mc:Choice>"
            + "<mc:Fallback>"
            + _drawing(_picture(0))
            + "</mc:Fallback></mc:AlternateContent>"
        )
    body = (
        _p(stem)
        + before
        + "<w:p><w:r>"
        + drawing
        + "</w:r></w:p>"
        + (_p(LABELS) if after is None else after)
    )
    doc = (
        f'<w:document xmlns:w="{W}" xmlns:wp="{WP}" xmlns:r="{R}" xmlns:a="{A}" '
        f'xmlns:pic="{PIC}" xmlns:mc="{MC}" xmlns:wpg="{G}"><w:body>{body}</w:body></w:document>'
    )
    buf = BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("word/document.xml", doc)
        rels = []
        for i, data in enumerate(images):
            z.writestr(f"word/media/{i}.{extension}", data)
            rels.append(f'<Relationship Id="r{i}" Target="media/{i}.{extension}" Type="image"/>')
        z.writestr("word/_rels/document.xml.rels", "<Relationships>" + "".join(rels) + "</Relationships>")
    return buf.getvalue()


def _png(image, fmt="PNG"):
    buf = BytesIO()
    image.save(buf, fmt)
    return buf.getvalue()


def _panels(cols=4, *, printed="", side="below", join=False, transparent=False, fmt="PNG"):
    img = Image.new(
        "RGBA" if transparent else "RGB",
        (cols * 150, 4 // cols * 140),
        (0, 0, 0, 0) if transparent else "white",
    )
    draw = ImageDraw.Draw(img)
    for i, color in enumerate(COLORS):
        x, y = (i % cols) * 150, (i // cols) * 140
        draw.rectangle((x + 36, y + 14, x + 130, y + 106), outline=color, width=3)
        draw.line((x + 36, y + 14, x + 130, y + 106), color, width=3)
        if printed:
            left, top = (x + 67, y + 111) if side == "below" else (x + 6, y + 42)
            draw.text((left, top), printed[i], fill="black", font=ImageFont.load_default(size=22))
    if join:
        draw.line((36, 54, img.width - 20, 54), "black", width=2)
    return _png(img, fmt)


def _extract(tmp_path, blob):
    r = extract_docx_markdown(
        blob, output_dir=tmp_path, include_source_asset_evidence=True, include_source_review_evidence=True
    )
    assert r["success"], r["error"]
    return r


def _check(r, tmp_path, method):
    d = r["diagnostics"]
    assert r["image_count"] == 4 and len(set(r["image_paths"])) == 4
    assert not d["review_required"] and not d["warnings"]
    assert d["picture_choices"][0]["method"] == method
    assert r["markdown"].count(r"\begin{choices}") == 1
    assert re.findall(r"\\item !\[\]\(([^)]+)\)", r["markdown"]) == r["image_paths"]
    assert prepare_word_source_metadata(r["markdown"], d, asset_evidence=r["_source_asset_evidence"])[
        "eligible"
    ]
    for url, color in zip(r["image_paths"], COLORS):
        with Image.open(tmp_path / Path(url).name) as im:
            target = Image.new("RGB", (1, 1), color).getpixel((0, 0))
            assert (
                sum(
                    n
                    for n, rgb in im.convert("RGB").getcolors(100000)
                    if max(abs(x - y) for x, y in zip(rgb, target)) < 55
                )
                > 100
            )


@pytest.mark.parametrize("cols", [1, 2, 4])
def test_group_uses_positions_not_xml_order_and_does_not_repeat_fallback(tmp_path, cols):
    parts = [_png(Image.new("RGB", (100, 100), c)) for c in COLORS]
    r = _extract(
        tmp_path,
        _document(
            parts,
            graphic=_group(cols),
            alt=True,
            after="<w:p/>" * 3 + _p(LABELS),
            stem="（5）以下图形正确的是",
        ),
    )
    _check(r, tmp_path, "group")
    assert r["markdown"].startswith("5. ")
    assert r["diagnostics"]["picture_choice_heading"] == "（5）"
    assert len(list(tmp_path.iterdir())) == 4


@pytest.mark.parametrize("cols", [1, 2, 4])
@pytest.mark.parametrize(
    "labels", [_p("A. B． C、 D."), _p("（A） （B）") + _p("（C） （D）"), _p("Ａ Ｂ Ｃ Ｄ")]
)
def test_flat_raster_with_separate_word_labels(tmp_path, cols, labels):
    r = _extract(tmp_path, _document([_panels(cols, transparent=True)], before=labels, after=""))
    _check(r, tmp_path, "separate_labels")


@pytest.mark.parametrize("cols", [2, 4])
@pytest.mark.parametrize("side", ["below", "left"])
def test_only_printed_abcd_can_supply_missing_word_labels(tmp_path, cols, side):
    r = _extract(tmp_path, _document([_panels(cols, printed="ABCD", side=side)], after=""))
    _check(r, tmp_path, "printed_labels")
    for path in r["image_paths"]:
        with Image.open(tmp_path / Path(path).name) as image:
            assert image.height < 136 if side == "below" else image.width < 149


def test_jpeg_blank_gutters(tmp_path):
    r = _extract(tmp_path, _document([_panels(fmt="JPEG")]))
    _check(r, tmp_path, "separate_labels")


@pytest.mark.parametrize(
    "after",
    [
        "",
        _p("A. 正方体  B. 棱柱  C. 圆锥  D. 圆柱"),
        _p("A B B D"),
        _p("A B C"),
        _p("A B C D E"),
        _p("6. 下一题") + _p(LABELS),
        _p("【答案】") + _p(LABELS),
        '<w:p><w:r><w:br w:type="page"/></w:r></w:p>' + _p(LABELS),
    ],
)
def test_no_splitting_shared_stem_across_text_or_incomplete_labels(tmp_path, after):
    raw = _panels()
    r = _extract(tmp_path, _document([raw], after=after))
    assert r["image_count"] == 1 and not r["diagnostics"].get("picture_choices")
    assert (tmp_path / Path(r["image_paths"][0]).name).read_bytes() == raw
    if "正方体" in after:
        assert "D. 圆柱" in r["markdown"]


@pytest.mark.parametrize("printed", ["BADC", "ABCD", ""])
def test_connected_or_ambiguous_diagram_keeps_full_original(tmp_path, printed):
    raw = _panels(printed=printed, join=True)
    r = _extract(tmp_path, _document([raw]))
    assert r["image_count"] == 1 and r["diagnostics"]["review_required"]
    assert LABELS in r["markdown"]
    assert any("未能可靠分成四项" in warning for warning in r["diagnostics"]["warnings"])
    assert (tmp_path / Path(r["image_paths"][0]).name).read_bytes() == raw


@pytest.mark.parametrize("printed", ["BCAD", "ABCC", "MNOP", ""])
def test_incomplete_or_reordered_printed_captions_do_not_become_choices(tmp_path, printed):
    r = _extract(tmp_path, _document([_panels(printed=printed)], after=""))
    assert r["image_count"] == 1 and not r["diagnostics"].get("picture_choices")


@pytest.mark.parametrize("problem", ["overlap", "crop", "rotation", "other_shape", "missing", "textbox"])
def test_unconsumed_group_structure_still_routes_to_review(tmp_path, problem):
    parts = [_png(Image.new("RGB", (100, 100), c)) for c in COLORS]
    group = _group()
    if problem == "overlap":
        group = group.replace('x="100"', 'x="40"')
    if problem == "crop":
        group = group.replace("<a:blip ", '<a:srcRect l="1"/><a:blip ')
    if problem == "rotation":
        group = group.replace("<a:xfrm/>", '<a:xfrm rot="100"/>')
    if problem == "other_shape":
        group = group.replace("</wpg:wgp>", "<a:sp/></wpg:wgp>")
    if problem == "missing":
        parts.pop()
    if problem == "textbox":
        group = group.replace("</wpg:wgp>", "<w:txbxContent>" + _p("要保留") + "</w:txbxContent></wpg:wgp>")
    r = _extract(tmp_path, _document(parts, graphic=group))
    assert not r["diagnostics"].get("picture_choices")
    assert r["image_count"] == len(parts)
    assert r["diagnostics"]["review_required"] and LABELS in r["markdown"]
    assert not prepare_word_source_metadata(r["markdown"], r["diagnostics"])["eligible"]
    if problem == "textbox":
        assert "要保留" in r["markdown"]


def test_merged_diagram_with_only_printed_letters_and_crossing_line_is_preserved(tmp_path):
    raw = _panels(printed="ABCD", join=True)
    r = _extract(tmp_path, _document([raw], after=""))
    assert r["image_count"] == 1 and r["diagnostics"]["review_required"] == 1
    assert (tmp_path / Path(r["image_paths"][0]).name).read_bytes() == raw


def test_image_in_last_run_keeps_stem_and_does_not_renumber_other_questions(tmp_path):
    raster = _panels()
    blob = _document([raster], after=_p(LABELS) + _p("6. 无关内容（1）保留"))
    stream = BytesIO()
    with zipfile.ZipFile(BytesIO(blob)) as source, zipfile.ZipFile(stream, "w") as output:
        for name in source.namelist():
            data = source.read(name)
            if name == "word/document.xml":
                data = data.replace(b"</w:p><w:p><w:r><w:drawing>", b"<w:r><w:drawing>")
            output.writestr(name, data)
    r = _extract(tmp_path, stream.getvalue())
    assert r["markdown"].startswith("5. 下列图形中符合条件的是")
    assert r["markdown"].endswith("6. 无关内容（1）保留")
    assert r["image_count"] == 4


def test_do_not_pair_reordered_printed_letters_with_an_external_abcd_row(tmp_path):
    r = _extract(tmp_path, _document([_panels(printed="BACD")]))
    assert r["image_count"] == 1 and LABELS in r["markdown"] and r["diagnostics"]["review_required"]


def test_private_review_proof_covers_coordinates_and_each_separate_asset(tmp_path):
    r = _extract(tmp_path, _document([_panels()]))
    d = r["diagnostics"]
    proof = r["_source_review_evidence"]
    assert verify_source_review_evidence(r["markdown"], d, proof)["status"] == "ready"
    d["picture_choices"][0]["boxes"].reverse()
    assert verify_source_review_evidence(r["markdown"], d, proof)["status"] == "uncertain"
    d["picture_choices"][0]["boxes"].reverse()
    (tmp_path / Path(r["image_paths"][1]).name).write_bytes(b"changed")
    assert verify_source_review_evidence(r["markdown"], d, proof)["status"] == "uncertain"


def test_partial_write_is_removed_and_replaced_by_single_original(tmp_path, monkeypatch):
    raw = _panels()
    real_write = Path.write_bytes
    writes = 0

    def write_file(path, data):
        nonlocal writes
        writes += 1
        if writes == 3:
            raise OSError("test")
        return real_write(path, data)

    monkeypatch.setattr(Path, "write_bytes", write_file)
    r = _extract(tmp_path, _document([raw]))
    assert len(list(tmp_path.iterdir())) == 1 and r["image_count"] == 1
    assert LABELS in r["markdown"] and r["diagnostics"]["review_required"]
    assert (tmp_path / Path(r["image_paths"][0]).name).read_bytes() == raw


def test_grouped_emf_reuses_single_vector_pipeline_offline(tmp_path, monkeypatch):
    from test_vector_figures import _metafile

    from mathbank.vector_figures import file_vector

    monkeypatch.setenv("MATHBANK_SOFFICE_PATH", str(tmp_path / "absent"))
    r = _extract(tmp_path, _document([_metafile("emf")] * 4, extension="emf", graphic=_group(), alt=True))
    assert r["image_count"] == r["diagnostics"]["vector_figures"] == 4
    assert not r["diagnostics"]["warnings"]
    assert all(file_vector(tmp_path / Path(url).name) for url in r["image_paths"])


def test_multiple_questions_never_cross_label_boundaries(tmp_path):
    # Same image file reused in two positions. Preserve the ordinary figure as well.
    blob = _document(
        [_panels()],
        after=_p(LABELS)
        + _p("6. 下一题的题干")
        + "<w:p><w:r>"
        + _drawing(_picture(0))
        + "</w:r></w:p>"
        + _p("A. 甲 B. 乙 C. 丙 D. 丁"),
    )
    r = _extract(tmp_path, blob)
    first, second = r["markdown"].split("6. 下一题的题干")
    assert first.count(r"\item") == 4 and second.count("![](") == 1
    assert r["image_count"] == 5 and "D. 丁" in second
