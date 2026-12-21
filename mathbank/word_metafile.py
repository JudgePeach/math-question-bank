"""Small offline reader for simple GDI line drawings, with all-or-nothing fallback.

Only geometric records with the default coordinate/paint model are accepted.
In particular a text, bitmap, escape, clipping or unknown record invalidates the
whole conversion. Do not treat MathType preview records as geometric drawings.
"""
from __future__ import annotations

from functools import reduce
from operator import xor
import struct
from xml.etree import ElementTree as ET

from .vector_figures import from_svg


def _records(blob, emf):
    if emf:
        header, offset, x, y, x1, y1 = struct.unpack_from("<II4i", blob)
        if (header != 1 or blob[40:44] != b" EMF" or offset < 88
                or struct.unpack_from("<I", blob, 48)[0] != len(blob)):
            raise ValueError("EMF header")
        width, height = x1-x, y1-y
    else:
        if (blob[:4] != b"\xd7\xcd\xc6\x9a" or reduce(xor, struct.unpack_from("<11H", blob))
                or blob[22:26] != b"\x01\0\x09\0"
                or 22 + 2*struct.unpack_from("<I", blob, 28)[0] != len(blob)):
            raise ValueError("WMF header")
        x, y, x1, y1, inch = struct.unpack_from("<4hH", blob, 6)
        if not inch:
            raise ValueError("WMF units")
        width, height = x1-x, y1-y
        offset = 40
    if not 0 < min(width, height) <= max(width, height) <= 1_000_000:
        raise ValueError("Metafile dimensions")
    yield x, y, width, height
    for _ in range(4000):
        if emf:
            op, size = struct.unpack_from("<II", blob, offset)
            start = offset + 8
        else:
            words, op = struct.unpack_from("<IH", blob, offset)
            start, size = offset + 6, words*2
        offset += size
        if not start <= offset <= len(blob):
            raise ValueError("Record length")
        if op == (14 if emf else 0):
            if offset != len(blob):
                raise ValueError("Trailing records")
            return
        body = blob[start:offset]
        if op in ((3, 4, 86, 87) if emf else (0x324, 0x325)):
            count = struct.unpack_from("<I", body, 16)[0] if emf else struct.unpack_from("<H", body)[0]
            coord = "i" if emf and op in (3, 4) else "h"
            if not 2 <= count <= 10000:
                raise ValueError("Polygon count")
            pts = list(struct.iter_unpack("<"+coord*2, body[20 if emf else 2:]))
            if len(pts) != count:
                raise ValueError("Polygon size")
            yield ("polygon" if op in (3, 86, 0x324) else "polyline"), pts
        elif op in ((27, 54) if emf else (0x214, 0x213)):
            point = struct.unpack("<2i", body) if emf else struct.unpack("<2h", body)[::-1]
            yield ("move" if op in (27, 0x214) else "line"), point
        elif op in ((42, 43) if emf else (0x418, 0x41B)):
            rect = struct.unpack("<4i", body) if emf else struct.unpack("<4h", body)[::-1]
            yield ("ellipse" if op in (42, 0x418) else "rect"), rect
        elif op in ((9, 10) if emf else (0x20B, 0x20C)):
            pair = struct.unpack("<2i", body) if emf else struct.unpack("<2h", body)[::-1]
            expected = (x, y) if op in (10, 0x20B) else (width, height)
            if pair != expected:
                raise ValueError("Window transform")
        else:
            raise ValueError("Unsupported drawing record")
    raise ValueError("Too many records")


def line_metafile(blob, ext):
    if len(blob) > 512*1024:
        return None
    try:
        ops = _records(blob, ext == ".emf")
        x, y, width, height = next(ops)
        scale = 400 / max(width, height)
        svg = ET.Element("svg", xmlns="http://www.w3.org/2000/svg",
                         width=str(width*scale), height=str(height*scale),
                         viewBox=f"{x} {y} {width} {height}")
        at = (0, 0)
        for kind, args in ops:
            if kind == "move":
                at = args
                continue
            if kind == "line":
                at, args, kind = args, [at, args], "polyline"
            if kind in ("polyline", "polygon"):
                props = {"points": " ".join(f"{a},{b}" for a,b in args)}
            else:
                left, top, right, bottom = args
                if not (right > left and bottom > top):
                    return None
                if kind == "rect":
                    props = dict(x=left, y=top, width=right-left, height=bottom-top)
                else:
                    props = dict(cx=(left+right)/2, cy=(top+bottom)/2, rx=(right-left)/2, ry=(bottom-top)/2)
            tag = ET.SubElement(svg, kind, stroke="black", fill="none" if kind == "polyline" else "white")
            tag.set("stroke-width", str(max(1, .6/scale)))
            for key, value in props.items():
                tag.set(key, str(value))
        return from_svg(ET.tostring(svg)) if len(svg) else None
    except (ValueError, struct.error, OverflowError, StopIteration):
        return None
