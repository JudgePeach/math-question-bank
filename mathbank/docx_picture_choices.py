"""Recognise self-contained Word picture choices before any text-model request."""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from io import BytesIO
from xml.etree import ElementTree as ET

from PIL import Image

from .docx_vectors import _A, _R, _V, _W, _WP
from .picture_choices import find_choice_panels, order_choice_panels
from .processing_limits import LIMITS
from .vector_figures import vector_svg

_MC = "{http://schemas.openxmlformats.org/markup-compatibility/2006}"
_PIC = "{http://schemas.openxmlformats.org/drawingml/2006/picture}pic"
_WGP = "{http://schemas.microsoft.com/office/word/2010/wordprocessingGroup}wgp"
_LABEL = re.compile(r"[（(]\s*([A-D])\s*[）)]|([A-D])\s*[.．、:：)）]|([A-D])(?=\s|$)")
_LABELS = "ABCD"
_MAX_BYTES = 32 * 1024 * 1024
_MAX_PIXELS = 12_000_000


@dataclass
class Candidate:
    drawing: ET.Element
    indices: tuple[int, ...]
    labels: str
    prefix: ET.Element | None = None
    components: tuple = ()


@dataclass
class PictureSet:
    indices: tuple[int, ...]
    method: str
    images: list
    boxes: list
    labels: str
    prefix: ET.Element | None


def _paragraph(p):
    """Only plain stand-alone drawings, labels or spacers. Never eat a formula or a field."""
    if p.tag != _W + "p" or any(
        p.find(".//" + _W + t) is not None
        for t in ("numPr", "sectPr", "vanish", "pageBreakBefore", "bidi", "rtl")
    ):
        return None
    drawings, text = [], []

    def read(node):
        if node.tag in (_W + "pPr", _W + "rPr", _W + "bookmarkStart", _W + "bookmarkEnd", _W + "proofErr"):
            return True
        if node.tag in (_W + "drawing", _W + "pict"):
            drawings.append(node)
        elif node.tag == _W + "t":
            text.append(node.text or "")
        elif node.tag == _W + "tab" or (node.tag == _W + "br" and not node.get(_W + "type")):
            text.append(" ")
        elif node.tag == _MC + "AlternateContent":
            return len(node) > 0 and read(node[0])
        elif node.tag in (_W + "p", _W + "r", _MC + "Choice", _MC + "Fallback"):
            return all(read(child) for child in node)
        else:
            return False
        return True

    if not read(p) or len(drawings) > 1:
        return None
    raw = "".join(text).strip().translate(str.maketrans("ＡＢＣＤ", "ABCD"))
    if text == list(_LABELS):
        raw = " ".join(text)
    if len(raw) > 120 or _LABEL.sub("", raw).strip():
        return None
    return (drawings[0] if drawings else None, raw)


def _trailing_drawing(p):
    """Allow a picture in its own run immediately after the stem in the same paragraph."""
    if p.tag != _W + "p" or len(p) < 2 or p[-1].tag != _W + "r":
        return None
    tail = ET.Element(_W + "p")
    tail.append(p[-1])
    row = _paragraph(tail)
    if not row or row[0] is None or row[1]:
        return None
    prefix = ET.Element(p.tag, p.attrib)
    prefix.extend(p[:-1])
    if not any((n.text or "").strip() for n in prefix.iter(_W + "t")) or any(
        n.tag
        in {
            _W + "drawing",
            _W + "pict",
            _W + "fldChar",
            _W + "sectPr",
            _W + "del",
            _W + "vanish",
            _W + "pageBreakBefore",
        }
        for n in prefix.iter()
    ):
        return None
    return row[0], prefix


def candidates(body):
    """Require an unambiguous complete run, never search past another visible object."""
    rows = [_paragraph(p) for p in body]
    found = []
    for i, row in enumerate(rows):
        prefix = None
        if row is None:
            trailing = _trailing_drawing(body[i])
            if not trailing:
                continue
            drawing, prefix = trailing
            local = ""
        elif row[0] is None:
            continue
        else:
            drawing, local = row
        matches = []
        if not local:
            for step in (1,) if prefix is not None else (1, -1):
                line, indices = [], []
                for j in range(i + step, i + step * 10, step):
                    if not 0 <= j < len(rows) or rows[j] is None or rows[j][0] is not None:
                        break
                    if rows[j][1]:
                        line.append(rows[j][1])
                        indices.append(j)
                if line:
                    matches.append((" ".join(line[::step]), indices))
        if len(matches) > 1:
            continue
        raw, indices = matches[0] if matches else (local, [])
        if raw and "".join("".join(m.groups("")) for m in _LABEL.finditer(raw)) != _LABELS:
            continue
        found.append(Candidate(drawing, tuple(sorted([i, *indices])), raw, prefix))
    owners = Counter(i for c in found for i in c.indices)
    return [c for c in found if all(owners[i] == 1 for i in c.indices)]


def _plain_geometry(node):
    for part in node.iter():
        name = part.tag.split("}")[-1]
        if (
            name
            in {
                "txbxContent",
                "wsp",
                "sp",
                "cxnSp",
                "object",
                "OLEObject",
                "chart",
                "custGeom",
                "tile",
                "solidFill",
                "gradFill",
                "pattFill",
                "effectDag",
                "alphaModFix",
                "duotone",
                "clrChange",
                "lum",
                "grayscl",
                "contentPart",
            }
            or name == "prstGeom"
            and part.get("prst") != "rect"
            or name in {"srcRect", "fillRect", "xfrm"}
            and any(v != "0" for v in part.attrib.values())
            or name == "effectLst"
            and len(part)
            or part.tag == _V + "imagedata"
            and any(k.startswith("crop") for k in part.attrib)
            or part.tag in {_V + "shape", _V + "group"}
            and re.search(
                r"(?:rotation|flip|display|visibility\s*:\s*hidden)", part.get("style", ""), re.IGNORECASE
            )
            or part.get(_R + "link")
            or part.get("hidden") in {"1", "true"}
        ):
            return False
    return True


def _components(drawing):
    """Produce temporary single-picture carriers for the existing bounded vector batch."""
    if not _plain_geometry(drawing) or any(
        drawing.find(".//" + _W + t) is not None for t in ("t", "sym", "object")
    ):
        return ()
    groups = [n for n in drawing.iter() if n.tag in (_WGP, _A + "grpSp", _V + "group")]
    if len(groups) != 1:
        return ()
    group = groups[0]
    boxes = []
    for part in group:
        if part.tag.split("}")[-1] in ("cNvGrpSpPr", "grpSpPr", "nvGrpSpPr", "cNvPr"):
            continue
        if part.tag == _PIC:
            xf = part.find("./*/" + _A + "xfrm")
            off, ext = xf.find(_A + "off"), xf.find(_A + "ext")
            x, y, w, h = (int(n.get(k)) for n, k in ((off, "x"), (off, "y"), (ext, "cx"), (ext, "cy")))
        elif part.tag == _V + "shape" and group.tag == _V + "group":
            style = dict(
                field.strip().split(":", 1) for field in part.get("style", "").split(";") if ":" in field
            )
            if (
                any(k in style for k in ("rotation", "flip", "display"))
                or style.get("visibility", "visible") != "visible"
            ):
                return ()
            x, y, w, h = (int(style.get(k, 0)) for k in ("left", "top", "width", "height"))
            w, h, x, y = w * 100, h * 100, x * 100, y * 100
        else:
            return ()
        if len(_refs(part)) != 1 or len(boxes) >= 4:
            return ()
        boxes.append((x, y, w, h, part))
    result = []
    for x, y, w, h, part in order_choice_panels(boxes):
        child = ET.Element(_W + "drawing")
        ET.SubElement(child, _WP + "extent", cx=str(w), cy=str(h))
        child.append(part)
        result.append(((x, y, w, h), child))
    return tuple(result)


def _refs(node):
    return [
        n.get(_R + "embed") or n.get(_R + "id")
        for n in node.iter()
        if n.tag in {_A + "blip", _V + "imagedata"}
    ]


def grouped_candidates(body):
    result = {}
    for c in candidates(body):
        if len(result) >= 40:
            break
        if c.labels and len(_refs(c.drawing)) == 4:
            try:
                c.components = _components(c.drawing)
            except (ValueError, TypeError, AttributeError, OverflowError):
                continue
            if c.components:
                result[c.drawing] = c
    return result


def _crop(image, boxes, svg):
    images = []
    for box in boxes:
        buf = BytesIO()
        image.crop(box).save(buf, format="PNG")
        images.append(buf.getvalue())
    if svg:
        # Work only from the validated passive drawing bound to these pixels.
        import pymupdf as fitz

        from .vector_figures import pdf_figure

        try:
            with (
                fitz.open(stream=svg, filetype="svg") as doc,
                fitz.open(stream=doc.convert_to_pdf(), filetype="pdf") as pdf,
            ):
                page = pdf[0]
                transform = fitz.Rect(0, 0, *image.size).torect(page.rect)
                images = [
                    pdf_figure(page, fitz.Rect(box) * transform, png) for box, png in zip(boxes, images)
                ]
        except (RuntimeError, ValueError, OSError):
            pass  # The exact source-pixel crops are still valid.
    return [(data, ".png") for data in images]


def _split(data, external):
    with Image.open(BytesIO(data)) as original:
        w, h = original.size
        if (
            w * h > _MAX_PIXELS
            or min(w, h) < 24
            or max(w, h) < 80
            or max(w, h) > 14000
            or getattr(original, "n_frames", 1) != 1
            or original.getexif().get(274, 1) != 1
        ):
            return None
        image = original.convert("RGBA")
    result = find_choice_panels(image, external=external)
    if not result:
        return None
    method, boxes = result
    return method, _crop(image, boxes, vector_svg(data)) if boxes else [], boxes


def _picture(node, archive, rels, resolve, normalize, vectors):
    if node in vectors:
        return vectors[node], ".png"
    refs = _refs(node)
    if len(refs) != 1 or not refs[0]:
        return None
    path = resolve(archive, rels.get(refs[0], ""))
    if not path or archive.getinfo(path).file_size > min(_MAX_BYTES, LIMITS.normalized_image_bytes):
        return None
    data = archive.read(path)
    return normalize(data, "." + path.rsplit(".", 1)[-1].lower())


def prepare_picture_sets(body, archive, rels, resolve, normalize, vectors, groups, select, cancelled):
    """Select one OOXML representation, then return only complete four-item sets."""
    ready, results, uncertain = {}, {}, set()
    budget = _MAX_BYTES
    for drawing, group in groups.items():
        cancelled()
        if budget <= 0:
            break
        try:
            images = [
                _picture(node, archive, rels, resolve, normalize, vectors) for _, node in group.components
            ]
            if not all(images) or any(len(im[0]) > LIMITS.normalized_image_bytes for im in images):
                continue
            budget -= sum(len(im[0]) for im in images)
            if budget >= 0:
                ready[drawing] = PictureSet(
                    group.indices,
                    "group",
                    images,
                    [b for b, _ in group.components],
                    group.labels,
                    group.prefix,
                )
        except (OSError, ValueError, KeyError, SyntaxError, Image.DecompressionBombError):
            continue
    select(vectors.keys() | ready.keys())
    # Give explicit Word labels priority over optional searches for printed captions.
    pixels = 64_000_000
    inspected = 0
    for candidate in sorted(candidates(body), key=lambda c: not c.labels):
        cancelled()
        node = candidate.drawing
        index = candidate.indices[0]
        if (
            node in ready
            and ready[node].indices == candidate.indices
            and ready[node].labels == candidate.labels
        ):
            # Re-read the stem after compatibility pruning. Never consume an
            # alternate text representation that did not survive selection.
            ready[node].prefix = candidate.prefix
            results[index] = ready[node]
            continue
        if candidate.labels:
            uncertain.add(index)
        if (
            pixels <= 0
            or budget <= 0
            or inspected >= 80
            or len(_refs(node)) != 1
            or not _plain_geometry(node)
            or any(n.tag in {_WGP, _A + "grpSp", _V + "group", _W + "t", _W + "sym"} for n in node.iter())
        ):
            continue
        try:
            inspected += 1
            picture = _picture(node, archive, rels, resolve, normalize, vectors)
            if not picture:
                continue
            with Image.open(BytesIO(picture[0])) as im:
                pixels -= im.width * im.height
            if pixels < 0:
                continue
            split = _split(picture[0], bool(candidate.labels))
            if split:
                method, images, boxes = split
                if method == "shared":
                    uncertain.add(index)
                    continue
                budget -= sum(len(im[0]) for im in images)
                if budget >= 0 and all(len(im[0]) <= LIMITS.normalized_image_bytes for im in images):
                    results[index] = PictureSet(
                        candidate.indices, method, images, boxes, candidate.labels, candidate.prefix
                    )
                    uncertain.discard(index)
        except (OSError, ValueError, KeyError, SyntaxError, RuntimeError, Image.DecompressionBombError):
            continue
    return results, uncertain


def standalone_heading(body, sets):
    """A single isolated item with four bound alternatives can use a bracketed serial."""
    if len(sets) != 1:
        return None
    first, options = next(iter(sets.items()))
    other = [
        i
        for i, p in enumerate(body)
        if i not in options.indices
        and p.tag not in {_W + "sectPr", _W + "bookmarkStart", _W + "bookmarkEnd"}
        and _paragraph(p) != (None, "")
    ]
    if not other and options.prefix is not None:
        return first
    if options.prefix is None and len(other) == 1 and other[0] < first and body[other[0]].tag == _W + "p":
        return other[0]
    return None
