"""Passive vector drawings paired with the exact raster used for review.

Keep the URL, asset lifetime and backup unit of a normal PNG. A private,
ancillary, unsafe-to-copy PNG chunk carries bounded path-only SVG. No uploaded
XML, PDF file, script, font, raster reference or stylesheet is served directly.
"""
from __future__ import annotations

import hashlib
from io import BytesIO
import math
from pathlib import Path
import re
import struct
import zlib

from defusedxml import ElementTree as SafeET
from lxml import etree as ET
from PIL import Image, ImageChops, ImageFilter, ImageOps

from .asset_security import InvalidImageError, NormalizedImage
from .processing_limits import LIMITS

_NS = "http://www.w3.org/2000/svg"
_XLINK = "http://www.w3.org/1999/xlink"
_CHUNK = b"mbVG"
_PNG = b"\x89PNG\r\n\x1a\n"
_MAX_SVG = 768 * 1024
_MAX_PNG = LIMITS.normalized_image_bytes
_SHAPES = {"path", "rect", "circle", "line", "ellipse", "polygon", "polyline"}
_TAGS = _SHAPES | {"defs", "g", "clipPath", "use", "svg"}
_ATTRS = set(("width height viewBox version x y x1 y1 x2 y2 r rx ry cx cy points d "
              "id fill fill-rule stroke stroke-width stroke-linecap stroke-linejoin "
              "stroke-miterlimit stroke-dasharray stroke-dashoffset fill-opacity "
              "opacity stroke-opacity transform clip-rule clip-path").split())
_PAINT = {name for name in _ATTRS if name.startswith(("fill", "stroke"))} | {"opacity"}
_FONT = {"font-family", "font-size", "font-weight", "font-style", "text-anchor"}
_ID = re.compile(r"[A-Za-z_][A-Za-z0-9_.-]{0,95}")
_VALUES = re.compile(r"[A-Za-z0-9.,#%+ \t\r\n-]*")
_TRANSFORM = re.compile(r"(?:(?:matrix|skewX|skewY|translate|rotate|scale)\([0-9.,eE+ \t\r\n-]+\)[\s,]*){1,16}")


_NUMBER = r"[+-]?(?:[0-9]*\.[0-9]+|[0-9]+\.?)(?:[eE][+-]?[0-9]+)?"


def _explicit_dashes(node):
    """MuPDF's SVG reader ignores stroke-dasharray. Preserve actual gaps."""
    if "stroke-dasharray" not in node.attrib:
        return
    if node.get("fill", "none") != "none" or node.tag.rsplit("}", 1)[-1] not in {"path", "line"}:
        raise ValueError("Unsupported dashed object")
    pattern = [float(s) for s in re.split(r"[,\s]+", node.attrib.pop("stroke-dasharray"))]
    if not 1 <= len(pattern) <= 32 or not all(.001 <= v <= 1e5 for v in pattern):
        raise ValueError("Invalid dash pattern")
    if len(pattern) % 2:
        pattern *= 2
    phase = float(node.attrib.pop("stroke-dashoffset", "0")) % sum(pattern)
    if node.tag.endswith("}line"):
        coords = [float(node.attrib.pop(k, "0")) for k in ("x1", "y1", "x2", "y2")]
        node.tag = f"{{{_NS}}}path"
    else:
        d = node.get("d", "")
        if not re.fullmatch(r"M[0-9.,eE+ LHV\s-]+", d):
            raise ValueError("Unsupported dashed curve")
        keys = re.findall(_NUMBER + "|[LHV]", d)
        # Some PDF plotters sample a horizontal/vertical dashed line into
        # hundreds of collinear segments. One monotone run has exactly the
        # same arc length and dash phase as its extreme endpoints.
        if len(keys) > 4 and keys[2] in {"H", "V"} and len(keys) <= 4099:
            if not re.fullmatch(rf"M{_NUMBER}[ ,]+{_NUMBER}[HV]{_NUMBER}(?:[ ,]+{_NUMBER})+", d):
                raise ValueError("Unsupported dashed path")
            values = [float(keys[0 if keys[2] == "H" else 1]), *map(float, keys[3:])]
            if (not all(math.isfinite(v) for v in values) or not (
                    all(a <= b for a, b in zip(values, values[1:])) or
                    all(a >= b for a, b in zip(values, values[1:])))):
                raise ValueError("Non-monotone dashed path")
            keys = [*keys[:3], keys[-1]]
        if len(keys) != 4 and not (len(keys) == 5 and keys[2] == "L"):
            raise ValueError("Unsupported dashed path")
        x, y = map(float, keys[:2])
        if keys[2] == "H":
            coords = [x, y, float(keys[-1]), y]
        elif keys[2] == "V":
            coords = [x, y, x, float(keys[-1])]
        else:
            coords = [x, y, float(keys[-2]), float(keys[-1])]
    x, y, endx, endy = coords
    length = math.hypot(endx-x, endy-y)
    if not (0 < length <= 1e6 and math.isfinite(phase)):
        raise ValueError("Dash coordinates")
    def point(t):
        return f"{x + t/length*(endx-x):.6f} {y + t/length*(endy-y):.6f}"
    pos, parts = -phase, []
    for i in range(4000):
        if pos >= length:
            break
        stop = pos + pattern[i % len(pattern)]
        if i % 2 == 0 and stop > 0:
            parts.append(f"M{point(max(0, pos))}L{point(min(stop, length))}")
        pos = stop
    else:
        raise ValueError("Too many dashes")
    node.set("d", "".join(parts))


def passive_svg(raw: bytes, *, source=False) -> bytes:
    """Rebuild a small SVG subset, never serialize the untrusted XML tree."""
    if not 0 < len(raw) <= _MAX_SVG:
        raise ValueError("SVG size")
    original = SafeET.fromstring(raw, forbid_dtd=True)
    # Inline SVG copied from HTML often omits the default namespace. Only
    # qualify a standalone SVG tree, never elements from a foreign namespace.
    if source and original.tag == "svg":
        for element in original.iter():
            if not element.tag.startswith("{"):
                element.tag = f"{{{_NS}}}{element.tag}"
    if original.tag != f"{{{_NS}}}svg":
        raise ValueError("SVG namespace")
    ids, links = {}, []
    count, output_cost = 0, 0

    def build(node, depth):
        nonlocal count, output_cost
        count += 1
        name = node.tag.removeprefix(f"{{{_NS}}}")
        text = source and name in {"text", "tspan"}
        if (count > 6000 or depth > 24 or (name not in _TAGS and not text)
                or (depth and name == "svg") or not node.tag.startswith(f"{{{_NS}}}")):
            raise ValueError("Unsupported SVG element")
        out = ET.Element(node.tag, nsmap={None: _NS, "xlink": _XLINK} if not depth else None)
        if text:
            out.text = node.text
        elif (node.text or "").strip():
            raise ValueError("Unexpected SVG text")
        # Common Office and drawing-tool SVG files put presentation properties
        # in style. Accept only plain values, then discard CSS entirely.
        attributes = dict(node.attrib)
        if source and "style" in attributes:
            for declaration in attributes.pop("style").split(";"):
                if not declaration.strip():
                    continue
                key, separator, value = declaration.partition(":")
                key = key.strip()
                if not separator or key not in _PAINT | _FONT:
                    raise ValueError("Unsupported presentation style")
                attributes[key] = value.strip()
        for attr, value in attributes.items():
            value = value.strip()
            if source and not depth and attr in {"role", "aria-label", "aria-labelledby", "aria-hidden", "focusable"}:
                continue
            if source and not depth and attr == "preserveAspectRatio" and value in {"xMidYMid", "xMidYMid meet"}:
                continue  # Default viewport alignment.
            if source and attr == "stroke-dasharray" and value == "none":
                continue
            if source and attr in {"fill", "stroke"}:
                rgb = re.fullmatch(r"rgb\(\s*(\d{1,3})\s*,\s*(\d{1,3})\s*,\s*(\d{1,3})\s*\)", value)
                if rgb:
                    value = "#" + bytes(map(int, rgb.groups())).hex()
            if attr == "data-text" or attr.startswith("{http://www.inkscape.org/namespaces/inkscape}"):
                continue  # MuPDF's glyph annotation is not part of the picture.
            if attr in {"href", f"{{{_XLINK}}}href"} and name == "use":
                if not value.startswith("#") or not _ID.fullmatch(value[1:]):
                    raise ValueError("Non-local SVG reference")
                links.append((value[1:], _SHAPES))
                attr = f"{{{_XLINK}}}href"
            elif attr == "clip-path":
                match = re.fullmatch(r"url\(#([\w.-]+)\)", value)
                if not match or name == "clipPath":
                    raise ValueError("Unsupported clipping")
                links.append((match[1], {"clipPath"}))
            elif attr == "transform":
                if len(value) > 1024 or not _TRANSFORM.fullmatch(value):
                    raise ValueError("Invalid transform")
            elif attr == "id":
                if value in ids or not _ID.fullmatch(value):
                    raise ValueError("Invalid SVG id")
            elif (attr not in _ATTRS and not (source and attr in _FONT)) or not _VALUES.fullmatch(value):
                raise ValueError("Unsupported SVG attribute")
            out.set(attr, value)
        _explicit_dashes(out)
        output_cost += sum(len(item) for item in out.attrib.values())
        if output_cost > _MAX_SVG:
            raise ValueError("Expanded SVG size")
        if out.get("id"):
            ids[out.get("id")] = (name, len(out.get("d", "")) + len(out.get("points", "")))
        for child in node:
            if (source and not text and child.tag in {f"{{{_NS}}}title", f"{{{_NS}}}desc"}
                    and not len(child) and child.attrib.keys() <= {"id"}):
                continue  # Nonvisual labels are never served with the drawing.
            if name in _SHAPES | {"use"}:
                raise ValueError("Nested shape")
            copied = build(child, depth + 1)
            if text:
                copied.tail = child.tail
            out.append(copied)
        if name == "clipPath" and any("clip-path" in n.attrib or
                n.tag.rsplit("}", 1)[-1] not in _SHAPES | {"g"} for n in out.iterdescendants()):
            raise ValueError("Nested clip")
        return out

    root = build(original, 0)
    # There is no containing web page when exporting. For responsive SVGs
    # use the intrinsic viewBox instead of MuPDF's default letter-size frame.
    if source and root.get("viewBox") and any(
            root.get(key, "auto") == "auto" or root.get(key, "").endswith("%") for key in ("width", "height")):
        root.attrib.pop("width", None)
        root.attrib.pop("height", None)
    total = 0
    for key, allowed in links:
        if key not in ids or ids[key][0] not in allowed:
            raise ValueError("Invalid SVG reference")
        total += ids[key][1]
        if total > 2_000_000:
            raise ValueError("SVG complexity")
    output = ET.tostring(root, encoding="utf-8")
    if len(output) > _MAX_SVG:
        raise ValueError("SVG output budget")
    return output


def _bounds(page):
    w, h = page.rect.width, page.rect.height
    if not (0 < w <= 8192 and 0 < h <= 8192 and 1/100 < w / h < 100):
        raise ValueError("Unsupported figure dimensions")
    return w, h


def _pixels(page, scale):
    import pymupdf as fitz
    return page.get_pixmap(matrix=fitz.Matrix(scale, scale), colorspace=fitz.csRGB, alpha=False)


def _same_picture(png, svg):
    """Reject clipped glyphs, blank figures and materially different redraws."""
    import pymupdf as fitz
    with Image.open(BytesIO(png)) as im, fitz.open(stream=svg, filetype="svg") as doc:
        if im.format != "PNG" or im.width * im.height > 4_000_000 or im.is_animated:
            return False
        w, h = _bounds(doc[0])
        if abs(im.width * h / w - im.height) > max(3, im.height * .015, 2*h/w):
            return False
        original = im.convert("RGB")
        original.thumbnail((1200, 1200))
        pm = _pixels(doc[0], min(original.width/w, original.height/h))
        test = Image.frombytes("RGB", (pm.width, pm.height), pm.samples).resize(original.size)
        def ink(img):
            # Saturated yellow can be very close to white in grayscale.
            r, g, b = img.split()
            darkest = ImageChops.darker(ImageChops.darker(r, g), b)
            return darkest.point(lambda x: 255 if x < 211 else 0)
        a, b = ink(original), ink(test)
        for x, y in ((a, b), (b, a)):
            total = x.histogram()[255]
            if total < 8 or ImageChops.subtract(x, y.filter(ImageFilter.MaxFilter(5))).histogram()[255] > total * .012:
                return False
        diff = ImageChops.difference(original, test).convert("L").histogram()
        return sum(i * n for i, n in enumerate(diff)) < max(a.histogram()[255], b.histogram()[255]) * 175


def _pack(png, svg):
    # Preserve the original intrinsic size in browser layouts and lightboxes.
    root = ET.fromstring(svg)
    width, height = struct.unpack_from(">II", png, 16)
    root.set("width", str(width))
    root.set("height", str(height))
    svg = ET.tostring(root, encoding="utf-8")
    if len(png) + len(svg) + 44 > _MAX_PNG or len(svg) > _MAX_SVG:
        return png
    body = _CHUNK + hashlib.sha256(png + svg).digest() + svg
    chunk = struct.pack(">I", len(body)-4) + body + struct.pack(">I", zlib.crc32(body))
    return png[:33] + chunk + png[33:]


def vector_svg(data: bytes) -> bytes | None:
    if data[37:41] != _CHUNK or not data.startswith(_PNG) or len(data) > _MAX_PNG:
        return None
    try:
        size = int.from_bytes(data[33:37], "big")
        if not 32 < size <= _MAX_SVG + 32 or len(data) < 45 + size:
            return None
        end = 41 + size
        if zlib.crc32(data[37:end]) != int.from_bytes(data[end:end+4], "big"):
            return None
        png, svg = data[:33] + data[end+4:], data[73:end]
        if hashlib.sha256(png + svg).digest() != data[41:73]:
            return None
        clean = passive_svg(svg)
        if clean != svg or not _same_picture(png, clean):
            return None
        return clean
    except Exception:
        return None  # Legacy or damaged ancillary data cannot replace the preview.


def file_vector(path: Path) -> bytes | None:
    path = Path(path)
    if path.suffix.lower() != ".png":
        return None
    with path.open("rb") as stream:
        header = stream.read(41)
        if header[37:41] == _CHUNK:
            return vector_svg(header + stream.read(_MAX_PNG))
    return None


def rebind_vector(original: bytes, normalized_png: bytes, *, limit: int) -> bytes:
    """Carry only a verified drawing across a mandatory raster re-encode."""
    svg = vector_svg(original)
    if svg and normalized_png.startswith(_PNG):
        paired = _pack(normalized_png, svg)
        if len(paired) <= limit and vector_svg(paired):
            return paired
    return normalized_png


# A self-contained, clipped Form invocation. Accept only a rectangular clip,
# placement matrix and a named drawing. Never execute arbitrary matched bytes.
_PDF_NUM = rb"[-+]?(?:[0-9]{1,8}(?:\.[0-9]{0,12})?|\.[0-9]{1,12})"
_FORM = re.compile(rb"(?<!\S)q\s+(" + (_PDF_NUM + rb"\s+") * 4 +
                   rb")re\s+W\*?\s+n\s+(" + (_PDF_NUM + rb"\s+") * 6 +
                   rb")cm\s+/([A-Za-z0-9_.-]{1,80})\s+Do\s+Q(?=\s|$)")


def isolated_pdf_drawing(page, clip, zoom, preview, prose, *, max_side=2400):
    """Use a distinct PDF Form only when the page crop overlaps neighboring prose.

    The rendered drawing must coincide with the original at its actual position.
    All removed ink must belong to independently detected, crossing text blocks.
    This is a drawing candidate, never a substitute for verifying its ownership.
    """
    import pymupdf as fitz
    try:
        if page.rotation or page.first_annot or page.first_widget:
            return None
        doc = page.parent
        streams = page.get_contents()
        if len(streams) != 1 or not 0 < len(doc.xref_stream_raw(streams[0])) <= 512 * 1024:
            return None
        objects = {name for _, name, parent, _ in page.get_xobjects() if not parent}
        if not objects or len(objects) > 256:
            return None
        commands = page.read_contents()
        if len(commands) > 2 * 1024 * 1024:
            return None
        choices = []
        for match in _FORM.finditer(commands):
            rect, matrix, name = match.groups()
            if name.decode("ascii") not in objects:
                continue
            x, y, w, h = map(float, rect.split())
            region = fitz.Rect(x, y, x+w, y+h) * page.transformation_matrix
            overlap = (region & clip).get_area()
            if overlap and overlap >= .80 * max(region.get_area(), clip.get_area()):
                choices.append((rect, matrix, name, region))
        if len(choices) != 1:
            return None
        rect, matrix, name, region = choices[0]
        if not page.rect.contains(region) or not 0 < region.get_area() <= page.rect.get_area() * .8:
            return None
        device = (region * fitz.Matrix(zoom, zoom)).irect
        if max(device.width, device.height) > max_side or device.width * device.height > 4_000_000:
            return None
        with fitz.open() as tmp:
            tmp.insert_pdf(doc, from_page=page.number, to_page=page.number,
                           links=False, annots=False, widgets=False)
            copy = tmp[0]
            invocation = rect + b"re W n " + matrix + b"cm /" + name + b" Do Q"
            tmp.update_stream(copy.get_contents()[0], b"q " + invocation)
            copy = tmp.reload_page(copy)
            ops = copy.get_bboxlog()
            if (len(ops) > 3000 or not any(k == "fill-text" for k, _ in ops)
                    or not any(k == "stroke-path" for k, _ in ops)
                    or any(k not in {"fill-text", "stroke-path", "fill-path"} for k, _ in ops)):
                return None
            original = page.get_bboxlog()
            if (len(original) > 20000 or original.count(ops[0]) != 1
                    or any(k in {"fill-image", "fill-shade"} and fitz.Rect(r).intersects(region)
                           for k, r in original)):
                return None
            start = original.index(ops[0])
            if original[start:start + len(ops)] != ops:
                # A Form may inherit a non-default line join from the page.
                # Match by the unique first operation and require unanimous
                # stroke evidence. Recheck the entire log and visible pixels.
                joins = {row.get("lineJoin") for row in page.get_drawings()
                         if start <= row["seqno"] < start + len(ops) and row.get("type") in {"s", "fs"}}
                if joins not in ({1}, {2}):
                    return None
                join = b"1 j " if joins == {1} else b"2 j "
                tmp.update_stream(copy.get_contents()[0], b"q " + join + invocation)
                copy = tmp.reload_page(copy)
                if copy.get_bboxlog() != original[start:start + len(ops)]:
                    return None
            # Prefer the original placement frame over the stroke-only box:
            # its margins include the plot's labels and arrowheads.
            pix = copy.get_pixmap(matrix=fitz.Matrix(zoom, zoom), clip=region, alpha=False)
            if pix.width * pix.height > 4_000_000 or min(pix.width, pix.height) < 3:
                return None
            isolated = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
            ink = ImageOps.invert(isolated.convert("L")).getbbox()
            if not ink or min(ink[0], ink[1], pix.width-ink[2], pix.height-ink[3]) < 1:
                return None
            if preview is None:
                # The web importer has no full-size pixmap at the output DPI.
                rendered = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), clip=region, alpha=False)
                if rendered.irect != pix.irect:
                    return None
                visible = Image.frombytes("RGB", isolated.size, rendered.samples)
            else:
                visible = preview.crop(tuple(pix.irect))
            diff = ImageChops.difference(visible, isolated).convert("L").point(lambda v: 255 if v > 8 else 0)
            if ImageChops.multiply(diff, ImageOps.invert(isolated.convert("L"))).getbbox():
                return None
            for block in prose:
                # Radical bars and fraction strokes may overhang the extracted
                # paragraph's text rectangle by a small amount.
                area = ((fitz.Rect(block) + (-1.5, -1.5, 1.5, 1.5)) * fitz.Matrix(zoom, zoom)).irect & pix.irect
                if not area.is_empty:
                    diff.paste(0, (area.x0-pix.x, area.y0-pix.y, area.x1-pix.x, area.y1-pix.y))
            if diff.getbbox():
                return None
            paired = pdf_figure(copy, region, pix.tobytes("png"))
            return (paired, tuple(pix.irect)) if vector_svg(paired) else None
    except Exception:
        return None


def pdf_figure(page, clip, png: bytes) -> bytes:
    """Crop a private page copy, remove non-visible objects, outline the labels."""
    import pymupdf as fitz
    try:
        if not page.parent.is_pdf or len(png) > _MAX_PNG:
            return png
        box = clip * page.derotation_matrix
        ops = page.get_bboxlog()
        if len(ops) > 20000 or not any(k in ("stroke-path", "fill-path") and
                fitz.Rect(rect).intersects(box) for k, rect in ops):
            return png
        if any(k in {"fill-image", "fill-shade"} and fitz.Rect(r).intersects(box) for k, r in ops):
            return png
        with fitz.open() as tmp:
            tmp.insert_pdf(page.parent, from_page=page.number, to_page=page.number,
                           links=False, annots=False, widgets=False)
            copy = tmp[0]
            # clip_to_rect applies the page rotation. Work in the unrotated
            # CropBox frame throughout clipping, then restore display rotation.
            copy.set_rotation(0)
            copy.clip_to_rect(box)
            origin = copy.cropbox_position
            copy.set_cropbox(box + (origin.x, origin.y, origin.x, origin.y))
            copy.set_rotation(page.rotation)
            _bounds(copy)
            if len(copy.get_bboxlog()) > 3000:
                return png
            svg = passive_svg(copy.get_svg_image(text_as_path=True).encode())
            paired = _pack(png, svg)
            if vector_svg(paired):
                return paired
    except Exception:
        pass  # Always preserve the exact bounded crop used in figure review.
    return png


def from_svg(raw: bytes, *, require_pdf=False) -> bytes | None:
    """Render a restricted source SVG, then keep only outlined graphics."""
    import pymupdf as fitz
    try:
        with fitz.open(stream=passive_svg(raw, source=True), filetype="svg") as doc:
            w, h = _bounds(doc[0])
            scale = min(4, 1800/max(w, h), math.isqrt(LIMITS.image_pixels)/max(w, h))
            pm = _pixels(doc[0], scale)
            if min(pm.width, pm.height) < 2 or pm.width * pm.height > LIMITS.image_pixels:
                return None
            png = pm.tobytes("png")
            svg = passive_svg(doc[0].get_svg_image(text_as_path=True).encode())
            paired = _pack(png, svg)
            drawing = vector_svg(paired)
            if drawing and (not require_pdf or _vector_pdf(drawing)):
                return paired
    except Exception:
        pass
    return None


def normalize_svg_upload(raw: bytes) -> NormalizedImage:
    """Manual insertion must retain both the Word drawing and a vector PDF."""
    if len(raw) > _MAX_SVG:
        raise InvalidImageError(f"SVG 文件不能超过 {_MAX_SVG // 1024} KiB，请先简化图形。")
    data = from_svg(raw, require_pdf=True)
    if not data:
        raise InvalidImageError(
            "无法保留此 SVG 的矢量图形。请导出为简单路径，移除脚本、外部引用、样式表和嵌入图片后重试。"
        )
    width, height = struct.unpack_from(">II", data, 16)
    return NormalizedImage(data, ".png", "image/png", width, height)


def attach_word_vector(run, shape, path):
    """Word's SVG extension belongs to the same blip as its PNG fallback."""
    from docx.opc.constants import RELATIONSHIP_TYPE as RT
    from docx.opc.part import Part
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    svg = file_vector(path)
    if not svg:
        return
    blip = shape._inline.xpath(".//a:blip")[0]
    package = run.part.package
    media = Part(package.next_partname("/word/media/figure%d.svg"), "image/svg+xml", svg, package)
    rel = run.part.relate_to(media, RT.IMAGE)
    ext_list = OxmlElement("a:extLst")
    ext = OxmlElement("a:ext")
    ext.set("uri", "{96DAC541-7B7A-43D3-8B79-37D633B846F1}")
    uri = "http://schemas.microsoft.com/office/drawing/2016/SVG/main"
    node = ET.SubElement(ext, f"{{{uri}}}svgBlip", nsmap={"asvg": uri})
    node.set(qn("r:embed"), rel)
    ext_list.append(ext)
    blip.append(ext_list)


def _vector_pdf(svg: bytes) -> bytes | None:
    import pymupdf as fitz
    with fitz.open(stream=svg, filetype="svg") as src:
        pdf = src.convert_to_pdf()
    with fitz.open(stream=pdf, filetype="pdf") as check:
        if not check[0].get_drawings() or check[0].get_images():
            return None
    return pdf


def latex_figures(sources, paths):
    """After normal asset preflight, rewrite only actual graphics arguments."""
    from .export_preflight import tex_image_spans, _resolve_tex_image_name
    figures, replacements = {}, {}
    names = [Path(path).name for path in paths]
    for path in paths:
        svg = file_vector(path)
        if not svg:
            continue
        try:
            pdf = _vector_pdf(svg)
            if not pdf:
                continue
        except Exception:
            continue
        name = "mb-" + hashlib.sha256(svg).hexdigest()[:24] + ".pdf"
        figures[name] = pdf
        replacements[Path(path).name] = name
    result = []
    for source in sources:
        if source and figures:
            edits = []
            for _, ref, (start, end) in tex_image_spans(source):
                name = _resolve_tex_image_name(ref, names)
                if name in replacements:
                    edits.append((start, end, ref[:-len(Path(ref).name)] + replacements[name]))
            for start, end, value in reversed(edits):
                source = source[:start] + value + source[end:]
        result.append(source)
    return result, figures
