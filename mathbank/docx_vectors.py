"""Recover Word figure objects before compatibility fallbacks are selected."""
from __future__ import annotations

from io import BytesIO
from itertools import chain
from pathlib import Path
import re
import tempfile
from xml.etree import ElementTree as ET
from zipfile import BadZipFile

from .vector_figures import from_svg, pdf_figure, vector_svg

_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
_WP = "{http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing}"
_R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
_V = "{urn:schemas-microsoft-com:vml}"
_SVG = "{http://schemas.microsoft.com/office/drawing/2016/SVG/main}svgBlip"
_MAX_FIGURES = 40
_MAX_BYTES = 32 * 1024 * 1024


def _geometry(element):
    graphic = element.find(f".//{_A}graphic")
    extent = element.find(f".//{_WP}extent")
    if graphic is None or extent is None:
        return None
    cx, cy = int(extent.get("cx", "0")), int(extent.get("cy", "0"))
    if not (12700 <= cx <= 1200*12700 and 12700 <= cy <= 1200*12700):
        return None
    shapes = list(graphic.iter(_A + "prstGeom"))
    if not shapes or (all(n.get("prst") == "rect" for n in shapes)
                      and graphic.find(f".//{_W}txbxContent") is not None):
        return None
    if not any(n.tag.endswith(("}wsp", "}wgp", "}sp", "}cxnSp")) for n in graphic.iter()):
        return None
    # Copy only a self-contained drawing. Never import package relationships,
    # field codes, linked content, nested documents, OLE or executable parts.
    for node in graphic.iter():
        name = node.tag.rsplit("}", 1)[-1]
        if (name in {"object", "OLEObject", "drawing", "pict", "instrText", "fldSimple", "fldChar",
                     "altChunk", "chart", "blip", "sdt", "hyperlink", "contentPart", "oMath", "tbl"}
                or any(k.startswith(_R) for k in node.attrib)):
            return None
    labels = "".join(t.text or "" for t in graphic.iter(_W + "t"))
    if len(labels) > 128 or any(len(t.text or "") > 12 for t in graphic.iter(_W + "t")):
        return None
    return cx, cy, graphic, labels


def _simple_shape(geometry):
    """Plain shapes with explicit paints need no Office renderer."""
    cx, cy, graphic, labels = geometry
    if labels or any(n.tag.rsplit("}", 1)[-1] in {
            "wgp", "grpSp", "style", "gd", "prstDash", "custDash", "headEnd", "tailEnd",
            "gradFill", "txbxContent", "custGeom", "effectLst"} for n in graphic.iter()):
        return None
    shapes = list(graphic.iter(_A + "prstGeom"))
    if len(shapes) != 1 or any(set(x.attrib) for x in graphic.iter(_A + "xfrm")):
        return None
    w, h = cx/12700, cy/12700
    shape = {"triangle": f"M0 {h}L{w/2} 0L{w} {h}Z",
             "rtTriangle": f"M0 0V{h}H{w}Z", "line": f"M0 0L{w} {h}",
             "rect": f"M0 0H{w}V{h}H0Z"}.get(shapes[0].get("prst"))
    if not shape:
        return None
    ln = graphic.find(f".//{_A}ln")
    if ln is None:
        return None
    colour = ln.find(f"{_A}solidFill/{_A}srgbClr")
    if colour is None or len(colour):
        return None
    fill = "none"
    for node in graphic.iter():
        if node.tag.endswith("}spPr"):
            rgb = node.find(f"{_A}solidFill/{_A}srgbClr")
            if rgb is not None and not len(rgb):
                fill = "#" + rgb.get("val", "")
            elif node.find(_A + "solidFill") is not None:
                return None
    width = int(ln.get("w", "12700")) / 12700
    if not 0 < width <= 32:
        return None
    svg = ET.Element("svg", xmlns="http://www.w3.org/2000/svg", width=str(w+2*width), height=str(h+2*width))
    ET.SubElement(svg, "path", {"transform": f"translate({width} {width})", "d": shape,
                               "fill": fill, "stroke": "#"+colour.get("val", ""), "stroke-width": str(width)})
    return from_svg(ET.tostring(svg))


def _line_group(geometry):
    """Portable subset of DrawingML groups with straight edges and short labels.

    Convert child coordinate systems recursively. Unsupported paint, rotation,
    connector ends, text or effects leave the entire object to the renderer.
    """
    import pymupdf as fitz
    cx, cy, graphic, labels = geometry
    group = graphic.find(".//{http://schemas.microsoft.com/office/word/2010/wordprocessingGroup}wgp")
    if group is None or len(list(group.iter())) > 3500:
        return None
    if any(t.tag.rsplit("}", 1)[-1] in {
        "blip", "headEnd", "tailEnd", "custGeom", "custDash", "gradFill", "solidFill",
        "effectLst", "pattFill", "scene3d", "sp3d", "br", "sym", "fldChar", "tab", "vanish"
    } for t in group.iter()):
        return None
    height, width = cy/12700, cx/12700
    with fitz.open() as doc:
        page = doc.new_page(width=width+40, height=height+40)
        writer = fitz.TextWriter(page.rect)
        fonts = {i: fitz.Font(i) for i in ("tiit", "tiro")}
        emitted = []

        def pair(node, name, keys):
            item = node.find(_A+name)
            return [int(item.attrib[k]) for k in keys]

        def draw(obj, left, top, w, h, depth):
            if depth > 6 or max(abs(left), abs(top), w, h) > 3000 or min(w, h) < 0:
                raise ValueError("Invalid shape coordinates")
            xfrm = obj.find("./*/"+_A+"xfrm")
            if xfrm is None or int(xfrm.get("rot", 0)):
                raise ValueError("Non-axis-aligned group")
            if obj.tag.endswith(("}grpSp", "}wgp")):
                if xfrm.attrib:
                    raise ValueError("Group transform")
                ox, oy = pair(xfrm, "chOff", ("x", "y"))
                dx, dy = pair(xfrm, "chExt", ("cx", "cy"))
                if min(dx, dy) <= 0:
                    raise ValueError("Missing coordinate range")
                for child in obj:
                    if child.tag.endswith(("}grpSpPr", "}cNvGrpSpPr", "}nvGrpSpPr", "}cNvPr")):
                        continue
                    sub = child.find("./*/"+_A+"xfrm")
                    if sub is None or not child.tag.endswith(("}wsp", "}grpSp")):
                        raise ValueError("Unknown child shape")
                    x, y = pair(sub, "off", ("x", "y"))
                    a, b = pair(sub, "ext", ("cx", "cy"))
                    draw(child, left+(x-ox)*w/dx, top+(y-oy)*h/dy, a*w/dx, b*h/dy, depth+1)
                return
            preset = obj.find("./*/"+_A+"prstGeom")
            if preset is None:
                raise ValueError("No geometry")
            name = preset.get("prst")
            line = obj.find("./*/"+_A+"ln")
            if name == "rect" and obj.find(".//"+_W+"txbxContent") is not None:
                if (line is None or line.find(_A+"noFill") is None or xfrm.attrib
                        or len(list(obj.iter(_W+"p"))) != 1):
                    raise ValueError("Decorated text box")
                body = obj.find("./{*}bodyPr")
                if body is None or body.get("vert", "horz") != "horz" or int(body.get("rot", 0)):
                    raise ValueError("Rotated text")
                x = left + int(body.get("lIns", 91440))/12700
                y = top + int(body.get("tIns", 45720))/12700 + 10.6
                for run in obj.iter(_W+"r"):
                    value = "".join(t.text or "" for t in run.iter(_W+"t"))
                    if not re.fullmatch("[A-Za-z0-9α-ωΑ-Ω′]{1,4}", value):
                        raise ValueError("Complex label")
                    vertical = run.find(".//"+_W+"vertAlign")
                    shift = vertical.get(_W+"val") if vertical is not None else None
                    size = run.find(".//"+_W+"sz")
                    pts = int(size.get(_W+"val"))/2 if size is not None else 10.5
                    if not 4 <= pts <= 32:
                        raise ValueError("Invalid label size")
                    font = fonts["tiit" if run.find(".//"+_W+"i") is not None else "tiro"]
                    offset = {None: 0, "subscript": pts*.25, "superscript": -pts*.4}[shift]
                    pts *= .68 if shift else 1
                    writer.append((x, y+offset), value, font=font, fontsize=pts)
                    x += font.text_length(value, fontsize=pts)
                    emitted.append(value)
                return
            weight = int(line.get("w", "12700"))/12700 if line is not None else 1
            if not .01 < weight <= 20 or line is not None and line.find(_A+"noFill") is not None:
                raise ValueError("Unsupported line")
            dash = obj.find(".//"+_A+"prstDash")
            dashes = None
            if dash is not None and dash.get("val") != "solid":
                if dash.get("val") != "dash" or name != "line":
                    raise ValueError("Unsupported dash")
                dashes = f"[{4*weight} {3*weight}] 0"
            if name == "line":
                x1, x2 = left, left+w
                y1, y2 = top, top+h
                if xfrm.get("flipH") in {"1", "true"}:
                    x1, x2 = x2, x1
                if xfrm.get("flipV") in {"1", "true"}:
                    y1, y2 = y2, y1
                page.draw_line((x1, y1), (x2, y2), width=weight, dashes=dashes)
            elif name in {"parallelogram", "triangle", "rect"} and not xfrm.attrib:
                adj = preset.find(".//"+_A+"gd")
                factor = float(adj.get("fmla").removeprefix("val ")) / 100000 if adj is not None else .25
                slant = min(w, h)*factor if name == "parallelogram" else 0
                points = [(left+slant, top), (left+w, top)] if name != "triangle" else [(left+factor*w if adj is not None else left+w/2, top)]
                points += [(left+w-slant, top+h), (left, top+h)]
                page.draw_polyline(points, closePath=True, width=weight)
            else:
                raise ValueError("Unsupported group component")

        try:
            draw(group, 20, 20, width, height, 0)
            if "".join(emitted) != labels:
                return None
            if labels:
                writer.write_text(page)
            return _page_picture(page, labels)
        except (KeyError, TypeError, ValueError, OverflowError, RuntimeError):
            return None


def _page_picture(page, labels):
    import pymupdf as fitz
    if labels and sorted("".join(labels.split())) != sorted("".join(page.get_text().split())):
        return None
    bounds = fitz.Rect()
    ops = page.get_bboxlog()
    if not 0 < len(ops) <= 5000:
        return None
    for _, box in ops:
        bounds |= fitz.Rect(box)
    bounds = fitz.Rect(bounds.irect) + (-2, -2, 2, 2)
    if bounds.is_empty or not page.rect.contains(bounds):
        return None
    scale = min(4, 1800/max(bounds.width, bounds.height))
    pm = page.get_pixmap(matrix=fitz.Matrix(scale, scale), clip=bounds)
    data = pdf_figure(page, bounds, pm.tobytes("png"))
    return data if vector_svg(data) else None


def _sheet(items):
    """One isolated drawing per page. No original paragraphs or relationships."""
    from docx import Document
    from docx.shared import Inches
    from docx.oxml import OxmlElement, parse_xml
    from docx.opc.part import Part
    from docx.opc.constants import RELATIONSHIP_TYPE as RT
    from docx.oxml.shape import CT_Inline

    doc = Document()
    section = doc.sections[0]
    section.page_width = section.page_height = Inches(20)
    section.left_margin = section.right_margin = section.top_margin = section.bottom_margin = Inches(1)
    for i, (_, geometry, image) in enumerate(items, 1):
        p = doc.add_paragraph()
        p.paragraph_format.page_break_before = i != 1
        run = p.add_run()
        cx, cy, graphic, _ = geometry
        if image:
            ext, raw = image
            package = run.part.package
            part = Part(package.next_partname("/word/media/vector%d." + ext), "image/x-" + ext, raw, package)
            rid = run.part.relate_to(part, RT.IMAGE)
            inline = CT_Inline.new_pic_inline(i, rid, "figure."+ext, cx, cy)
        else:
            inline = OxmlElement("wp:inline")
            size = OxmlElement("wp:extent")
            size.set("cx", str(cx))
            size.set("cy", str(cy))
            inline.append(size)
            prop = OxmlElement("wp:docPr")
            prop.set("name", "Figure")
            prop.set("id", str(i))
            inline.append(prop)
            inline.append(parse_xml(ET.tostring(graphic)))
        run._r.add_drawing(inline)
    buf = BytesIO()
    doc.save(buf)
    return buf.getvalue()


def _render(items, cancelled):
    from .docx_source_evidence import find_docx_renderer, _validate_source, _native_pdf
    from .paths import SYSTEM_GENERATED_DIR
    import pymupdf as fitz
    renderer = find_docx_renderer()
    if not renderer:
        return {}
    sheet = _sheet(items)
    _validate_source(sheet)
    SYSTEM_GENERATED_DIR.mkdir(parents=True, exist_ok=True)
    results = {}
    with tempfile.TemporaryDirectory(prefix="word-figures-", dir=SYSTEM_GENERATED_DIR) as directory:
        work = Path(directory)
        source = work / "original.docx"
        source.write_bytes(sheet)
        with fitz.open(_native_pdf(renderer, source, work, cancelled)) as pdf:
            if len(pdf) != len(items):
                return {}
            for page, (element, geometry, _) in zip(pdf, items):
                cancelled()
                data = _page_picture(page, geometry[-1])
                if data and sum(map(len, results.values())) + len(data) <= _MAX_BYTES:
                    results[element] = data
    return results


def collect_drawings(root, archive, rels, resolve, cancelled, *, components=()):
    """Map each recovered drawing to its exact XML carrier, never to a nearby question."""
    from .task_manager import TaskCancelled
    from .docx_inline_symbols import inline_symbol
    result, batch = {}, []
    total, attempted = 0, 0
    # Option pictures share the same conversion quotas and isolated Office batch.
    for element in chain(root.iter(), components):
        if element.tag not in {_W + "drawing", _W + "pict"}:
            continue
        if len(batch) + len(result) >= _MAX_FIGURES or total >= _MAX_BYTES or attempted >= 2*_MAX_FIGURES:
            break
        cancelled()
        try:
            refs = [n for n in element.iter() if n.tag in {_A+"blip", _V+"imagedata"}]
            if not refs:
                if "[Content_Types].xml" not in archive.namelist():
                    continue
                geometry = _geometry(element)
                if geometry is None:
                    continue
                attempted += 1
                raw = _simple_shape(geometry) or _line_group(geometry)
                if raw:
                    result[element] = raw
                    total += len(raw)
                else:
                    batch.append((element, geometry, None))
                continue
            if len(refs) != 1 or any(n.tag.endswith(("}wgp", "}grpSp", "}group", "}txbxContent")) for n in element.iter()):
                continue
            node = refs[0]
            svg = node.find(".//" + _SVG)
            rid = svg.get(_R+"embed") if svg is not None else node.get(_R+"embed", node.get(_R+"id"))
            path = resolve(archive, rels.get(rid, ""))
            if not path or archive.getinfo(path).file_size > 4*1024*1024:
                continue
            ext = Path(path).suffix.lower()
            if ext not in {".svg", ".wmf", ".emf"}:
                continue
            if any((n.tag.endswith("}srcRect") and any(int(x) for x in n.attrib.values()))
                   or (n.tag == _A+"xfrm" and n.attrib) for n in element.iter()):
                continue
            data = archive.read(path)
            if ext != ".svg" and (b"AppsMFCC" in data or
                                  (ext == ".wmf" and inline_symbol(element, archive, path))):
                continue
            attempted += 1
            if ext == ".svg":
                raw = from_svg(data)
                if raw:
                    result[element] = raw
                    total += len(raw)
            else:
                from .word_metafile import line_metafile
                raw = line_metafile(data, ext)
                if raw:
                    result[element] = raw
                    total += len(raw)
                    continue
                extent = element.find(f".//{_WP}extent")
                if extent is not None:
                    cx, cy = int(extent.get("cx", "0")), int(extent.get("cy", "0"))
                else:
                    from PIL import Image
                    with Image.open(BytesIO(data)) as im:
                        cx, cy = im.width * 12700, im.height * 12700
                if 0 < min(cx, cy) <= max(cx, cy) <= 1200*12700:
                    total += len(data)
                    batch.append((element, (cx, cy, None, ""), (ext[1:], data)))
        except TaskCancelled:
            raise
        except (ValueError, KeyError, TypeError, OSError, OverflowError, AttributeError, RuntimeError, BadZipFile):
            continue
    if batch:
        try:
            result.update(_render(batch, cancelled))
        except TaskCancelled:
            raise
        except Exception:
            pass  # The normal parser retains evidence and flags unconverted objects.
    return result
