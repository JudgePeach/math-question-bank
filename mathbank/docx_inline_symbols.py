"""Read a single inline MathType character stored as a Word picture.

This is not a WMF renderer. Only a small text-only carrier is recognized.
The drawn glyph, the MathType character and its MathML must all agree.
Other objects stay on the ordinary image/diagnostics path.
"""

import re
import struct
from zipfile import BadZipFile


_INLINE = "{http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing}inline"
_DRAW = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
_OPS = (
    0x0102, 0x0201, 0x012E, 0x0626, 0x0626, 0x0209, 0x0214, 0x02FB,
    0x012D, 0x0A32, 0x0626, 0x0626, 0x0626, 0x02FB, 0x012D, 0x01F0, 0,
)


def _text_records(data: bytes) -> list[bytes] | None:
    if not 40 <= len(data) <= 4096 or data[:4] != b"\xd7\xcd\xc6\x9a":
        return None
    checksum = 0
    for word in struct.unpack_from("<11H", data):
        checksum ^= word
    file_type, header_size, version, words, objects, largest, params = struct.unpack_from("<HHHIHIH", data, 22)
    if (checksum or (file_type, header_size, version, objects, params) != (1, 9, 0x300, 2, 0)
            or 22 + 2 * words != len(data)):
        return None
    records = []
    cursor = 40
    for expected in _OPS:
        if cursor + 6 > len(data):
            return None
        size, opcode = struct.unpack_from("<IH", data, cursor)
        end = cursor + size * 2
        if opcode != expected or size < 3 or end > len(data):
            return None
        body = data[cursor + 6:end]
        if opcode == 0x0626:
            # Only comments. Never execute escape records or accept a
            # drawing extension in place of the single text operation.
            if len(body) < 4 or body[:2] != b"\x0f\0":
                return None
            length = int.from_bytes(body[2:4], "little")
            if len(body) != 4 + length + length % 2:
                return None
            body = body[4:4 + length]
        records.append(body)
        cursor = end
    if (cursor != len(data) or records[-1] or largest > words
            or not records[3].startswith(b"MathType\0")
            or not records[4].startswith(b"\xff\xff\xff\xff\0\0")
            or not records[12].startswith(b"\xff\xff\xff\xff\x01\0")
            or records[8] != b"\0\0" or records[14:16] != [b"\x01\0", b"\0\0"]):
        return None
    return records


def _single_glyph(data: bytes) -> str | None:
    records = _text_records(data)
    if not records:
        return None
    font, draw, native, mathml = records[7], records[9], records[10], records[11]
    if (len(font) != 50 or font[4:8] != bytes(4) or len(draw) not in (12, 14)
            or draw[6:8] != b"\0\0" or not native.startswith(b"AppsMFCC\x01\0")
            or not mathml.startswith(b"AppsMFCC\x01\0")):
        return None
    count = int.from_bytes(draw[4:6], "little")
    family = font[18:].split(b"\0", 1)[0]
    if font[13] == 134 and family in (b"SimSun", "宋体".encode("gbk")) and count == 2:
        try:
            char = draw[8:10].decode("gbk")
        except UnicodeDecodeError:
            return None
        if not re.fullmatch(r"[\u3400-\u9fff【】，。；：、]", char):
            return None
        face = 0x8C
    elif font[13] == 0 and family == b"Times New Roman" and count == 1 and draw[8] in b".,":
        char, face = chr(draw[8]), 0x82
    else:
        return None
    if not native.endswith(b"\x01\0\x02\0" + bytes([face]) + struct.pack("<H", ord(char)) + b"\0\0"):
        return None
    # Exact one-token annotation, no nested XML, alternate expressions or
    # entity expansion. Do not interpret text as arbitrary TeX or Markdown.
    token = (f"&#x{ord(char):04X};" if ord(char) > 127 else char).encode("ascii")
    return char if re.fullmatch(
        rb"AppsMFCC\x01\0.{8}Design Science, Inc\.\0<\?xml version=\"1\.0\"\?>"
        rb"<!-- MathType@Translator@5@5@MathML2 \(Clipboard\)\.tdl@MathML 2\.0 \(Clipboard\)@ -->"
        rb"<math display='block' xmlns='http://www\.w3\.org/1998/Math/MathML'>"
        rb"<(mi|mo)>" + re.escape(token) + rb"</\1></math><!-- MathType@End@5@5@ -->",
        mathml, re.S,
    ) else None


def inline_symbol(element, archive, path: str) -> str | None:
    if len(element) != 1 or element[0].tag != _INLINE:
        return None
    # Do not flatten cropped, linked, transformed or decorated images.
    for node in element.iter():
        local = node.tag.rsplit("}", 1)[-1]
        if (local in {"srcRect", "tile", "ln", "effectLst", "effectDag", "custGeom", "extLst"}
                or local == "xfrm" and node.attrib or local == "prstGeom" and node.get("prst") != "rect"
                or node.tag == _DRAW + "blip" and (len(node) or len(node.attrib) != 1)
                or any(node.get(key) for key in ("descr", "title", "alt", "hidden"))):
            return None
    try:
        if archive.getinfo(path).file_size <= 4096:
            return _single_glyph(archive.read(path))
    except (BadZipFile, KeyError, OSError, ValueError):
        return None
    return None
