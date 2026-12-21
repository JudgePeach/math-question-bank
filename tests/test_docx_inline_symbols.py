"""Synthetic Word/MathType fixtures. No source papers or external fonts."""
from functools import reduce
from io import BytesIO
from operator import xor
import struct
from zipfile import ZipFile

import pytest

from mathbank.docx_helper import extract_docx_markdown
from mathbank.docx_inline_symbols import _single_glyph
from mathbank.mtef_helper import MtefNode, _render_sequence, decode_mtef_formula


def _record(op, data=b""):
    if op == 0x626:
        data = struct.pack("<HH", 15, len(data)) + data
    data += bytes(len(data) % 2)
    return struct.pack("<IH", 3 + len(data)//2, op) + data


def picture(char, *, drawn=None, annotation=None, face=None, extra=b""):
    han = ord(char) > 127
    draw = (drawn or char).encode("gbk")
    code = annotation or char
    token = f"&#x{ord(code):04X};" if ord(code) > 127 else code
    font = bytearray(50)
    font[13] = 134 if han else 0
    name = "宋体".encode("gbk") if han else b"Times New Roman"
    font[18:18+len(name)] = name
    native = b"AppsMFCC\x01\0" + bytes(8) + b"\x01\0\x02\0" + bytes([face or (140 if han else 130)])
    native += struct.pack("<H", ord(char)) + b"\0\0"
    ml = (b"AppsMFCC\x01\0" + bytes(8) + b"Design Science, Inc.\0"
          b'<?xml version="1.0"?><!-- MathType@Translator@5@5@MathML2 (Clipboard).tdl@MathML 2.0 (Clipboard)@ -->'
          b"<math display='block' xmlns='http://www.w3.org/1998/Math/MathML'>"
          b"<mo>" + token.encode() + b"</mo></math><!-- MathType@End@5@5@ -->")
    records = [
        _record(0x102, b"\1\0\0\0"), _record(0x201, b"\xff\xff\xff\0"), _record(0x12e, b"\x19\0\0\0"),
        _record(0x626, b"MathType\0\0\x30\0"), _record(0x626, b"\xff"*4 + bytes(22)),
        _record(0x209, b"\0\0\0\2"), _record(0x214, bytes(4)), _record(0x2fb, bytes(font)),
        _record(0x12d, bytes(2)), _record(0xa32, struct.pack("<4H", 0, 0, len(draw), 0) + draw +
                                         bytes(4 if han else 3)),
        _record(0x626, native), _record(0x626, ml), _record(0x626, b"\xff"*4 + b"\1\0" + bytes(4)),
        _record(0x2fb, bytes(50)), _record(0x12d, b"\1\0"), _record(0x1f0, b"\0\0"),
        extra, _record(0),
    ]
    body = b"".join(records)
    header = struct.pack("<I5HHI", 0x9ac6cdd7, 0, 0, 0, 270, 400, 2304, 0)
    return (header + struct.pack("<H", reduce(xor, struct.unpack("<10H", header))) +
            struct.pack("<HHHIHIH", 1, 9, 768, len(body)//2+9, 2, max(map(len, records))//2, 0) + body)


def document(data, extra=""):
    output = BytesIO()
    with ZipFile(output, "w") as archive:
        archive.writestr("[Content_Types].xml", "<Types/>")
        archive.writestr("word/document.xml", f"""
            <w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"
             xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing"
             xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"
             xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">
              <w:body><w:p><w:r><w:t>17</w:t></w:r>
               <w:r><w:drawing><wp:inline><a:blip r:embed="img"/>{extra}</wp:inline></w:drawing></w:r>
               <w:r><w:t> 已知函数。</w:t></w:r></w:p></w:body></w:document>""")
        archive.writestr("word/_rels/document.xml.rels", """
            <Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
                <Relationship Id="img" Target="media/symbol.wmf"/>
            </Relationships>""")
        archive.writestr("word/media/symbol.wmf", data)
    return output.getvalue()


@pytest.mark.parametrize("char", ["的", "为", "【", ".", ","])
def test_inline_glyph_preserved_in_place(char, tmp_path):
    raw = picture(char)
    assert _single_glyph(raw) == char
    result = extract_docx_markdown(document(raw), output_dir=tmp_path)
    assert result["success"] and result["markdown"] == f"17{char} 已知函数。"
    assert result["diagnostics"]["symbols_converted"] == 1
    assert not result["image_paths"] and not result["diagnostics"]["review_required"]


@pytest.mark.parametrize("raw", [
    picture("的", drawn="是"), picture("的", annotation="为"), picture("的", face=130),
    picture("的", extra=_record(0x521, bytes(12))), picture("的")[:-1],
    picture("的") + b"more", picture("的").replace(b"MathType", b"BadFrame"),
    picture("的").replace(b"\xd7\xcd", b"\0\0"), picture("x"),
])
def test_partial_foreign_or_disagreeing_wmf_never_becomes_text(raw):
    assert _single_glyph(raw) is None


def test_cropped_wmf_never_becomes_inline_text(tmp_path):
    result = extract_docx_markdown(document(picture("."), '<a:srcRect t="125"/>'), output_dir=tmp_path)
    assert result["diagnostics"]["symbols_converted"] == 0


def vector(*, direction=2, face=22, code=0x20d7, extra=b""):
    def char(font, value):
        return b"\2\0" + struct.pack("<BH", font + 128, value)
    base = b"\1\0" + char(3, 65) + char(3, 66) + b"\0"
    template = b"\3\0\x1f" + bytes([direction, 0]) + base + b"\x0a" + char(face, code) + extra + b"\0"
    return b"\x05\x01\x00\x07\x00DSMT7\x00\x00\x0a\1\0" + template + b"\0\0"


def test_right_vector_with_matching_glyph_keeps_both_endpoints():
    result = decode_mtef_formula(vector())
    assert result.success and result.latex == r"\overrightarrow{AB}"


@pytest.mark.parametrize("change", [{"face": 3}, {"direction": 1}, {"direction": 6},
                                    {"code": 0x20d6}, {"extra": b"\1\1"}])
def test_extra_vector_record_cannot_hide_another_operand_or_conflicting_direction(change):
    assert not decode_mtef_formula(vector(**change)).success


def _chars(text, font=3):
    return [MtefNode("char", {"typeface": font, "mtcode": ord(c)}) for c in text]


@pytest.mark.parametrize("marks", ["〈〉", "⟨⟩"])
def test_explicit_angle_delimiters_are_valid_tex_commands(marks):
    node = MtefNode("template", {"selector": 0, "variation": 3, "template_options": 0},
                    [MtefNode("line", children=_chars("a,b")), *_chars(marks, 22)])
    assert _render_sequence([node]) == r"\left\langle a,b\right\rangle"


def test_adjacent_numeric_superscript_times_is_not_a_nested_exponent():
    def upper(children):
        return MtefNode("template", {"selector": 28, "variation": 0, "template_options": 0}, [
            MtefNode("line", {"null": True}), MtefNode("line", children=children)])
    sibling = [*_chars("2"), upper(_chars("3")), upper(_chars("×0.25"))]
    assert _render_sequence(sibling) == r"2^{3\times0.25}"
    nested = [*_chars("2"), upper([*_chars("3"), upper(_chars("4"))])]
    assert _render_sequence(nested) == r"2^{3^{4}}"
