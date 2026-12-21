"""Local, page-bound checks for visual PDF transcripts.

Do not OCR a second time or trust the extraction order. A missing prose glyph
needs a visible, uniquely aligned row and an embedded font mapping. For a
fraction we check the actual spans of its bars, without inventing operands.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
import hashlib
import math
import re

from .content_locks import _formulas
from .pdf_fraction_alignment import fraction_patches
from .question_assets import markdown_literal_ranges

_HAN = re.compile(r"[\u3400-\u9fff]")
# Never silently turn one assertion into another, even if the omitted glyph
# has a perfectly valid font mapping.
_CRITICAL = set(
    "无不未非否若则或与且并都只仅至少多每任各全均恰有在存在是为除可须需必将当其余反"
    "大小正负整数奇偶等于同异相互增减递加乘除平方立根度角弧高宽长直曲交垂切内外左右上下前后"
    "零〇一二三四五六七八九十百千万亿甲乙丙丁第次倍个分元点"
)
_GENERIC = re.compile(r"\\(?:begin|end|verb|detokenize|text|url|label|tag|operatorname)\b|[<>]|!\[")
_MAX_SPANS = 3500
_MAX_GLYPHS = 6000
_MAX_PATCHES = 12


@dataclass(frozen=True)
class _Glyph:
    value: str
    gid: int
    font: str
    size: float
    x: float
    y: float
    box: tuple
    sequence: int
    visible: bool


def _traced(page):
    spans = page.get_texttrace()
    if len(spans) > _MAX_SPANS or sum(len(s["chars"]) for s in spans) > _MAX_GLYPHS:
        return []
    result = []
    for s in spans:
        visible = (
            s["type"] == 0
            and s["opacity"] == 1
            and not s.get("layer")
            and abs(s["dir"][0] - 1) < 0.0001
            and abs(s["dir"][1]) < 0.0001
            and 4 <= s["size"] <= 44
            and max(s["color"]) < 0.4
        )
        for code, gid, (x, y), box in s["chars"]:
            if not chr(code).isspace():
                if not all(math.isfinite(v) for v in (x, y, *box)):
                    return []
                result.append(
                    _Glyph(
                        chr(code),
                        gid,
                        s["font"],
                        s["size"],
                        x,
                        y,
                        tuple(box),
                        s["seqno"],
                        visible and gid > 0,
                    )
                )
    return result


def _mapped(page, glyph, fonts):
    """Only a positive glyph id, in an actual embedded font of this page."""
    import pymupdf

    matches = {r[0] for r in page.get_fonts() if re.sub(r"^[A-Z]{6}\+", "", r[3]) == glyph.font}
    if not glyph.visible or not 1 <= len(matches) <= 4:
        return False
    found = set()
    for xref in matches:
        if xref not in fonts:
            if len(fonts) >= 24:
                return False
            content = page.parent.extract_font(xref)[-1]
            fonts[xref] = (
                (pymupdf.Font(fontbuffer=content), hashlib.sha256(content).digest())
                if content and len(content) <= 8 * 1024 * 1024
                else (None, None)
            )
        font, identity = fonts[xref]
        if font and font.has_glyph(ord(glyph.value), fallback=False) == glyph.gid:
            found.add(identity)
    return len(found) == 1


def _uncovered_ink(page, box, sequences):
    """The selected glyph must visibly paint ink, with no other object on it."""
    import pymupdf

    region = pymupdf.Rect(box)
    if not page.rect.contains(region):
        return False
    operations = page.get_bboxlog()
    if len(operations) > 6500:
        return False
    for i, (kind, bounds) in enumerate(operations):
        if i in sequences and kind == "fill-text":
            continue
        if pymupdf.Rect(bounds).intersects(region):
            return False
    pix = page.get_pixmap(clip=region, matrix=pymupdf.Matrix(3, 3), colorspace=pymupdf.csGRAY, alpha=False)
    ink = pix.samples.translate(bytes([1] * 150 + [0] * 106)).count(1)
    return 0.025 * pix.width * pix.height < ink < 0.65 * pix.width * pix.height


def _rows(glyphs):
    """Group horizontal CJK runs even across intervening math on the same baseline."""
    by_row = []
    for g in sorted((g for g in glyphs if _HAN.fullmatch(g.value)), key=lambda g: g.y):
        if not by_row or g.y - by_row[-1][0].y > 0.12 * g.size:
            by_row.append([])
        by_row[-1].append(g)
    for row in by_row:
        row.sort(key=lambda g: g.x)
        if (
            8 <= len(row) <= 96
            and all(g.visible for g in row)
            and all(
                a.box[2] <= b.x + 0.12 * a.size and b.x - a.x <= 10 * a.size for a, b in zip(row, row[1:])
            )
        ):
            yield row


def _prose_patches(page, text, glyphs, protected, fonts):
    # Index exact one-character deletions. Never use a global fuzzy nearest
    # neighbour: both directions must admit just one full line.
    candidates = defaultdict(list)
    physical = set()
    for row in _rows(glyphs):
        key = "".join(g.value for g in row)
        physical.add(key)
        for i in range(3, len(key) - 3):
            g = row[i]
            if (
                g.value in _CRITICAL
                or g.value in (key[i - 1], key[i + 1])
                or g.sequence != row[i - 1].sequence
                or g.sequence != row[i + 1].sequence
            ):
                continue
            candidates[key[:i] + key[i + 1 :]].append((row, i))
    if not candidates:
        return
    lines = []
    for line in re.finditer(r"(?m)^[^\n]{1,1200}$", text):
        if _GENERIC.search(line[0]):
            continue
        positions = [m.start() for m in _HAN.finditer(text, *line.span()) if not protected[m.start()]]
        if 7 <= len(positions) < 96:
            lines.append(("".join(text[k] for k in positions), positions))
    counts = Counter(key for key, _ in lines)
    for key, positions in lines:
        if counts[key] != 1 or key in physical or len(candidates.get(key, ())) != 1:
            continue
        row, i = candidates[key][0]
        g = row[i]
        if "".join(x.value for x in row) in counts:
            continue
        pos = positions[i]
        if text[positions[i - 1] + 1 : pos].strip() or any(protected[positions[i - 1] : pos + 1]):
            continue
        if not all(_mapped(page, letter, fonts) for letter in row[i - 1 : i + 2]) or not _uncovered_ink(
            page, g.box, {g.sequence}
        ):
            continue
        yield pos, pos, g.value, "missing_cjk_glyph"


def _prose_dash_patches(page, text, glyphs, protected, fonts):
    """Distinguish a printed Han 一 from a dash strictly inside prose."""
    if not re.search(r"(?<=[\u3400-\u9fff])[－—−-](?=[\u3400-\u9fff])", text):
        return
    rows = defaultdict(list)
    for row in _rows(glyphs):
        rows["".join(g.value for g in row)].append(row)
    candidates = defaultdict(list)
    for line in re.finditer(r"(?m)^[^\n]{1,1200}$", text):
        pos = [m.start() for m in _HAN.finditer(text, *line.span()) if not protected[m.start()]]
        key = "".join(text[p] for p in pos)
        if not 7 <= len(key) < 96 or key in rows:
            continue
        for i in range(3, len(key) - 2):
            at = pos[i] - 1
            if pos[i - 1] + 1 == at and text[at] in "－—−-" and not protected[at]:
                candidates[key[:i] + "一" + key[i:]].append((at, i))
    for expected, positions in candidates.items():
        if len(positions) != 1 or len(rows[expected]) != 1:
            continue
        at, i = positions[0]
        row = rows[expected][0]
        if (
            len({g.sequence for g in row}) == 1
            and all(abs(a.box[2] - b.x) < 0.09 * a.size for a, b in zip(row, row[1:]))
            and all(_mapped(page, g, fonts) and _uncovered_ink(page, g.box, {g.sequence}) for g in row)
        ):
            yield at, at + 1, row[i].value, "horizontal_glyph"


def _repeated_term_patches(page, text, glyphs, protected, fonts):
    """Check same-length substitutions in repeated printed words.

    One plausible sentence or a second OCR occurrence is not evidence.
    Require two different complete physical lines, one unique alignment
    for each, and the same offset-local substitution in both directions.
    """
    physical = defaultdict(list)
    for row in _rows(glyphs):
        physical[len(row)].append(("".join(g.value for g in row), row))
    pairs = defaultdict(list)
    for match in re.finditer(r"(?m)^[^\n]{1,1200}$", text):
        if _GENERIC.search(match[0]):
            continue
        pos = [m.start() for m in _HAN.finditer(text, *match.span()) if not protected[m.start()]]
        rows = physical.get(len(pos), [])
        if not rows or len(rows) > 48:
            continue
        key = "".join(text[p] for p in pos)
        if any(native == key for native, _ in rows):
            continue
        hits = []
        for native, row in rows:
            delta = [k for k, (a, b) in enumerate(zip(key, native)) if a != b]
            if len(delta) != 2 or delta[1] != delta[0] + 1:
                continue
            i = delta[0]
            old, new = key[i : i + 2], native[i : i + 2]
            if (
                i < 3
                or len(key) - i < 5
                or pos[i] + 1 != pos[i + 1]
                or pos[i - 1] + 1 != pos[i]
                or not set(old).intersection(new)
                or any(
                    ch in "不无未非或与且否只均每都至少恰有存在正负零一二三四五六七八九十"
                    for ch in old + new
                )
                or len({g.sequence for g in row[i - 1 : i + 2]}) != 1
                or any(
                    abs(a.box[2] - b.x) > 0.09 * a.size for a, b in zip(row[i - 1 : i + 1], row[i : i + 2])
                )
            ):
                continue
            hits.append((old, new, i, row))
        if len(hits) == 1:
            old, new, i, row = hits[0]
            pairs[old, new].append((pos[i], key, row[i - 1 : i + 2]))
    for (old, new), items in pairs.items():
        if (
            not 2 <= len(items) <= 6
            or len({key for _, key, _ in items}) != len(items)
            or len({round(run[0].y) for _, _, run in items}) != len(items)
            or sum(k[0] == old or k[1] == new for k in pairs) != 1
        ):
            continue
        if all(
            _mapped(page, g, fonts) and _uncovered_ink(page, g.box, {g.sequence})
            for _, _, run in items
            for g in run
        ):
            for at, _, _ in items:
                yield at, at + 2, new, "repeated_ink_term"


def _extra_glyph(page, text, glyphs, protected, fonts, layout):
    """Only remove a quoted OCR insertion between adjacent printed glyphs.

    The warning locates a run but cannot establish an edit. The entire line
    must be present in one embedded font run, with just one possible deletion.
    """
    notes = layout.get("notes", [])
    quotes = {
        q
        for note in notes
        if "字形" in note or "文字" in note
        for q in re.findall(r"[“「]([\u3400-\u9fff]{4,20})[”」]", note)
    }
    if not quotes or len(quotes) > 8:
        return
    rows = defaultdict(list)
    for row in _rows(glyphs):
        rows["".join(g.value for g in row)].append(row)
    for match in re.finditer(r"(?m)^[^\n]{1,1200}$", text):
        line = match[0]
        if _GENERIC.search(line) or not any(q in line and text.count(q) == 1 for q in quotes):
            continue
        pos = [m.start() for m in _HAN.finditer(text, *match.span()) if not protected[m.start()]]
        key = "".join(text[p] for p in pos)
        if key in rows or not 9 <= len(key) <= 96:
            continue
        hits = [(i, r) for i in range(3, len(key) - 3) for r in rows.get(key[:i] + key[i + 1 :], ())]
        if len(hits) != 1:
            continue
        i, row = hits[0]
        if (
            key[i] in "不无未非或与且否只均每都至少恰有存在正负零一二三四五六七八九十"
            or pos[i + 1] - pos[i - 1] != 2
            or not any(q in line and key[i - 1 : i + 2] in q for q in quotes)
            or len({g.sequence for g in row}) != 1
            or any(abs(a.box[2] - b.x) > 0.09 * a.size for a, b in zip(row, row[1:]))
        ):
            continue
        if all(_mapped(page, g, fonts) and _uncovered_ink(page, g.box, {g.sequence}) for g in row):
            yield pos[i], pos[i] + 1, "", "extra_cjk_glyph"


_VECTOR_ROW = re.compile(
    r"\$\s*\\(?:overrightarrow|vec)\{([A-Za-z])(_(?:\d|\{\d\}))?([A-Za-z])(_(?:\d|\{\d\}))?\}"
    r"\s*=\s*(\(\s*[+-]?\d{1,4}(?:\s*,\s*[+-]?\d{1,4}){1,3}\s*\))\s*\$"
)


def _vector_patches(page, glyphs, formulas, fonts):
    """Prove a two-point label by its arrow, subscripts and entire coordinate tuple."""
    matches = [(f, m) for f in formulas if (m := _VECTOR_ROW.fullmatch(f.formula))]
    if not matches or len(matches) > 30:
        return
    arrows = []
    for drawing in page.get_drawings():
        rect = drawing["rect"]
        if (
            drawing["type"] == "f"
            and 5 <= len(drawing["items"]) <= 12
            and 5 < rect.width < 90
            and 0 < rect.height < 6
            and all(item[0] == "l" for item in drawing["items"])
        ):
            points = [s[1] for s in drawing["items"]]
            tips = [i for i, pt in enumerate(points) if abs(pt.x - rect.x1) < 0.02]
            if len(tips) == 1:
                i = tips[0]
                top, bottom = points[i - 1], points[(i + 1) % len(points)]
                if (
                    abs(top.x - bottom.x) < 0.05
                    and abs(abs(top.y - bottom.y) - rect.height) < 0.05
                    and 0.4 * rect.height < rect.x1 - top.x < 2.5 * rect.height
                ):
                    arrows.append(rect)
    if len(arrows) > 40:
        return
    for f, m in matches:
        expected = re.sub(r"[\s_{}]", "", "".join(m.groups(default="")[:4]) + "=" + m[5])
        proposals = []
        for arrow in arrows:
            under = sorted(
                (
                    g
                    for g in glyphs
                    if arrow.x0 - 0.5 <= g.x < arrow.x1
                    and 0 < g.box[1] - arrow.y1 < 0.38 * g.size
                    and g.value.isascii()
                    and g.value.isalpha()
                ),
                key=lambda g: g.x,
            )
            if len(under) != 2:
                continue
            a, b = under
            if abs(a.y - b.y) > 0.12 * a.size or abs(a.size - b.size) > 0.1 * a.size:
                continue
            ordered = sorted(
                (
                    g
                    for g in glyphs
                    if arrow.x0 - 0.5 <= g.x <= arrow.x1 + a.size * 14
                    and -0.1 * a.size <= g.y - a.y <= 0.53 * a.size
                ),
                key=lambda g: g.x,
            )[: len(expected)]
            value = "".join(g.value for g in ordered).replace("−", "-")
            if (
                value.lower() != expected.lower()
                or not all(g.visible for g in ordered)
                or ordered[0] != a
                or ordered[len(expected.split("=")[0]) - 1 - bool(m[4])] != b
            ):
                continue
            sub = [g for g in ordered[: value.index("=")] if g.value.isdigit()]
            if any(g.size >= 0.85 * a.size or g.y < a.y + 0.12 * a.size for g in sub) or any(
                abs(g.y - a.y) > 0.12 * a.size for g in ordered if g not in sub
            ):
                continue
            proposals.append((a, b, {g.sequence for g in (a, b, *sub)}))
        if len(proposals) != 1:
            continue
        a, b, sequences = proposals[0]
        if not all(_mapped(page, g, fonts) and _uncovered_ink(page, g.box, sequences) for g in (a, b)):
            continue
        for k, g in ((1, a), (3, b)):
            if m[k] != g.value:
                yield f.start + m.start(k), f.start + m.end(k), g.value, "vector_label_case"


def _angle_ink(page, glyph, sequences):
    """Check the open slant and the bottom stroke, including legacy Symbol fonts."""
    import pymupdf

    if not _uncovered_ink(page, glyph.box, sequences):
        return False
    pix = page.get_pixmap(
        clip=pymupdf.Rect(glyph.box), matrix=pymupdf.Matrix(5, 5), colorspace=pymupdf.csGRAY, alpha=False
    )
    w = pix.width
    if not 12 <= w <= 260 or pix.height > 260:
        return False
    samples = pix.samples
    rows = [[j for j, c in enumerate(samples[i * w : (i + 1) * w]) if c < 130] for i in range(pix.height)]
    occupied = [i for i, row in enumerate(rows) if row]
    if not occupied or occupied[-1] - occupied[0] < pix.height * 0.45:
        return False
    rows = rows[occupied[0] : occupied[-1] + 1]
    if any(not r for r in rows):
        return False
    foot = next((i for i, row in enumerate(rows) if row[-1] - row[0] >= w * 0.55), 0)
    if foot < len(rows) * 0.7 or any(len(r) < w * 0.50 for r in rows[foot:]):
        return False
    slant = rows[:foot]
    return (
        slant[0][-1] > 0.62 * w
        and slant[-1][0] < 0.32 * w
        and all(r[-1] - r[0] <= 0.25 * w for r in slant)
        and all(-1 <= a[0] - b[0] <= 4 for a, b in zip(slant, slant[1:]))
    )


def _angle_patches(page, glyphs, formulas, fonts):
    marks = [
        (f, m)
        for f in formulas
        for m in re.finditer(r"(\\triangle|\\angle|△|∠)\s*([A-Z]{3})(?![A-Za-z0-9_'])", f.formula)
    ]
    if not marks or len(marks) > 48:
        return
    counts = Counter(m[2] for f, m in marks)
    for f, m in marks:
        name = m[2]
        noise = re.search(r"(?<=[=$])\n[A-Za-z]\n$", f.formula[: m.start(1)]) if m[1] == "∠" else None
        if (not noise and m[1] not in (r"\triangle", "△")) or counts[name] != 1 or len(set(name)) != 3:
            continue
        proposals = []
        starts = [g for g in glyphs if g.value == name[0]]
        if not 1 <= len(starts) <= 48:
            continue
        for a in starts:
            line = sorted(
                (
                    g
                    for g in glyphs
                    if a.x - 1.5 * a.size <= g.x < a.x + 3.6 * a.size and abs(g.y - a.y) < 0.14 * a.size
                ),
                key=lambda g: g.x,
            )
            j = line.index(a)
            if (
                j
                and "".join(g.value for g in line[j : j + 3]) == name
                and (
                    len(line) <= j + 3 or not line[j + 3].value.isascii() or not line[j + 3].value.isalnum()
                )
            ):
                proposals.append(line[j - 1 : j + 3])
        if len(proposals) != 1:
            continue
        mark, *points = proposals[0]
        if mark.value != "∠" and not (mark.value == "\uf0d0" and mark.font == "SymbolMT"):
            continue
        if (
            not mark.visible
            or not all(_mapped(page, g, fonts) for g in points)
            or any(
                abs(g.size - mark.size) > 0.2 * mark.size or abs(h.box[2] - g.x) > 0.25 * mark.size
                for h, g in zip(proposals[0], points)
            )
        ):
            continue
        if _angle_ink(page, mark, {g.sequence for g in proposals[0]}):
            if noise:
                before = sorted(
                    [
                        g
                        for g in glyphs
                        if mark.x - 1.5 * mark.size <= g.x < mark.x and abs(g.y - mark.y) < 0.14 * mark.size
                    ],
                    key=lambda g: g.x,
                )
                anchor = f.formula[noise.start() - 1]
                if (
                    not before
                    or not before[-1].visible
                    or (anchor == "=" and before[-1].value != "=")
                    or (anchor == "$" and not _HAN.fullmatch(before[-1].value))
                    or abs(before[-1].box[2] - mark.x) > 0.32 * mark.size
                ):
                    continue
                yield f.start + noise.start(), f.start + m.end(1), r"\angle ", "angle_glyph"
                continue
            replacement = "∠" if m[1] == "△" else r"\angle"
            yield f.start + m.start(1), f.start + m.end(1), replacement, "angle_glyph"


def _objective_endings(page, text, glyphs, figures):
    """Check for a visibly empty response position immediately before a choice list.

    Only remove an external OCR marker. Never fill or remove an operand
    in math. Both the printed label sequence and actual blank ink are required.
    """
    import pymupdf

    if "[公式待核对]" not in text or len(text) > 20000:
        return
    bounds = sorted(page.get_text("blocks"), key=lambda b: (b[1], b[0]))
    if len(bounds) > 400:
        return
    raw = [re.sub(r"\s", "", b[4]).translate(str.maketrans("（）", "()")) for b in bounds]
    for marker in list(re.finditer(r"(?<=\=\$)[ \t]*\[公式待核对\]", text))[:12]:
        prefix = text[text.rfind("\n", 0, marker.start()) + 1 : marker.start()]
        heading = re.match(r"^[ \t]*[（(](\d{1,3})[）)]", prefix)
        choices = re.match(
            r"\s*(?:!\[[^\]\n]*\]\([^)\n]+\)\s*)?\\begin\{choices\}([\s\S]{1,2500}?)\\end\{choices\}",
            text[marker.end() :],
        )
        if not heading or not choices or "待核对" in prefix + choices[1]:
            continue
        items = re.split(r"\\item\b", choices[1])
        if len(items) != 5 or items[0].strip() or not all(row.strip() for row in items[1:]):
            continue
        anchored = [n for n, row in enumerate(raw) if row.startswith(f"({heading[1]})")]
        if len(anchored) != 1:
            continue
        first = anchored[0]
        end = next((k for k in range(first + 1, len(raw)) if raw[k].startswith("(A)")), None)
        if not end or end - first > 5:
            continue
        letters = []
        for row in raw[end : end + 10]:
            if re.match(r"^\(\d{1,3}\)", row):
                break
            letters.extend(re.findall(r"\(([A-D])\)", row))
            if letters == list("ABCD"):
                break
        body = "".join(raw[first:end])
        if (
            letters != list("ABCD")
            or len(_HAN.findall(body)) < 4
            or _HAN.findall(body) != _HAN.findall(prefix)
        ):
            continue
        last = bounds[end - 1]
        signs = [g for g in glyphs if g.value == "=" and g.visible and last[1] < g.y < last[3] + 1]
        if not signs:
            continue
        sign = max(signs, key=lambda g: g.x)
        x = sign.box[2] + 1
        right = page.rect.x1
        for fig in figures:
            if (
                fig.get("attached")
                and not fig.get("review_required")
                and fig.get("image_path")
                and fig["image_path"] in choices[0][: choices.start(1)]
            ):
                a, b, _, d = fig["bbox"]
                if b < sign.y * 1000 / page.rect.height < d:
                    right = min(right, a * page.rect.width / 1000)
        if right - x < 2 * sign.size:
            continue
        clip = pymupdf.Rect(x, sign.box[1] - 0.35 * sign.size, right, sign.box[3] + 0.2 * sign.size)
        if not page.rect.contains(clip) or clip.get_area() > 30000:
            continue
        pixels = page.get_pixmap(
            clip=clip, matrix=pymupdf.Matrix(2, 2), colorspace=pymupdf.csGRAY, alpha=False
        )
        if pixels.width and min(pixels.samples) >= 245:
            yield marker.start(), marker.end(), "", "empty_choice_position"


def _delimiter_pairs(text):
    """A closed inline label followed by a naked equation and orphan closer."""
    for match in re.finditer(
        r"(?<![\\$])\$[A-Za-z][A-Za-z0-9_]{0,5}[:：](\$)(\\[dt]?frac[^\n$]{5,260}?)(\\\))", text
    ):
        equation = match[2]
        if (
            not re.fullmatch(r"(?:\\(?:[dt]?frac|sqrt)|[A-Za-z0-9{}^_+=./() \t-])+", equation)
            or equation.count("=") != 1
            or equation.count("(") != equation.count(")")
            or text[: match.start()].count("$") % 2
            or r"\(" in text
        ):
            continue
        depth = 0
        for ch in equation:
            depth += (ch == "{") - (ch == "}")
            if depth < 0:
                break
        if depth == 0:
            yield match.start(1), match.end(3), equation + "$", "math_delimiter"


def _table_patch(page, text, info, glyphs, fonts):
    from .pdf_table_evidence import differing_numeric_cell

    cell = differing_numeric_cell(page, text, info)
    if not cell:
        return
    start, end, value, rect = cell
    digits = sorted(
        (g for g in glyphs if rect[0] < g.x < rect[2] and rect[1] < g.y < rect[3]), key=lambda g: g.x
    )
    if "".join(g.value for g in digits) != value or text[start:end] == value:
        return
    if any(
        not (rect[0] < g.box[0] < g.box[2] < rect[2] and rect[1] < g.box[1] < g.box[3] < rect[3])
        or abs(g.y - digits[0].y) > 0.05 * g.size
        or not _mapped(page, g, fonts)
        or not _uncovered_ink(page, g.box, {g.sequence})
        for g in digits
    ):
        return
    if any(abs(a.box[2] - b.x) > 0.18 * a.size for a, b in zip(digits, digits[1:])):
        return
    yield start, end, value, "numeric_table_cell"


def _separate_review_note(page, text, layout, glyphs, formulas):
    """Keep machine annotations in review, outside the teacher's solution.

    Require an explicit matching page warning, a single complete expression
    and the original PDF's full sequence of prose characters without the note.
    Do not modify the expression. The original response stays in the witness.
    """
    notes = layout.get("notes", [])
    if (
        text.count("[公式待核对]") != 1
        or len(notes) != 1
        or layout.get("page_complete") is not True
        or layout.get("figures")
        or notes[0].count("[公式待核对]") != 1
        or not re.search("符号|等式|分式|分母|分子|运算符", notes[0])
    ):
        return
    m = re.search(r"(?<=\$)（([\u3400-\u9fff，、。；：]{4,100})\[公式待核对\]）", text)
    if not m or not re.search(r"疑为|疑似|看不清|不确定|无法确认|无法辨认", m[1]):
        return
    before = [f for f in formulas if f.end == m.start()]
    if len(before) != 1 or text.count(before[0].formula) != 1 or len(before[0].formula) < 5:
        return
    clean = text[: m.start()] + text[m.end() :]
    clean = re.sub(r"(?m)^\s*第\s*\d+\s*页\s*[/，,]?\s*共\s*\d+\s*页\s*$", "", clean)
    if _coverage_matches(page, clean, glyphs):
        yield m.start(), m.end(), "", "formula_review_note"


def supports_layout_review_draft(page, text, figures, layout, page_info=None):
    """Preserve independently covered text on a page awaiting review.

    These are coarse *coverage* checks, never mathematical equivalence. In
    particular equal digit counts do not prove order. Keep the page-wide
    issue, require bound figure assets and never issue a metadata certificate.
    """
    notes = layout.get("notes", [])
    if (
        layout.get("page_complete") is not False
        or not notes
        or page.rotation
        or page.first_annot
        or page.first_widget
        or len(text) > 30000
        or (
            figures
            and any(
                not re.search(r"图.{0,100}(?:排版|位置|放置|占位|布局|图框|归属|插入)", n)
                or re.search(r"公式|字符|题干|题号|选项|缺|漏|模糊|不清|截断|遮挡|无法|未能", n)
                for n in notes
            )
        )
    ):
        return False
    if not figures:
        # A continuation can be incomplete *as a question* even when
        # every printed line of this page has been transcribed. Never use
        # this for unreported omissions or missing figures.
        from .import_formula_review import has_formula_gap

        candidates = (page_info or {}).get("candidates", [])
        if (
            (page_info or {}).get("full_page_image")
            or page.get_images()
            or any(
                c.get("type") != "vector"
                or len(c.get("bbox", ())) != 4
                or c["bbox"][2] - c["bbox"][0] > 90
                or c["bbox"][3] - c["bbox"][1] > 25
                for c in candidates
            )
        ):
            return False
        # An auxiliary schema error still produces the same page-wide
        # warning. A text model cannot supply missing graphic geometry.
        reported = [
            note
            for note in notes
            if not (
                candidates
                and note.startswith("待核对：PDF 页面联合识别的未采用候选字段缺失或包含未支持字段。")
            )
        ]
        if (
            not any(re.search(r"完整(?:转录|识别|抄录)|(?:转录|识别|抄录)完整", note) for note in reported)
            or any(re.search("缺|漏|截断|图|遮挡|无法|未能|模糊|不清|部分识别", note) for note in reported)
            or has_formula_gap(text)
        ):
            return False
    for fig in figures:
        path = fig.get("image_path")
        if not (
            fig.get("attached")
            and fig.get("native_box")
            and not fig.get("review_reasons")
            and not fig.get("review_required")
            and path
        ):
            return False
        text, count = re.subn(r"!\[[^\]\n]*\]\(" + re.escape(path) + r"\)", "", text)
        if count != 1:
            return False
    if re.search(r"!\[|待补|待核对|\ufffd", text):
        return False
    text = re.sub(r"(?m)^\s*第\s*\d+\s*页\s*[/，,]?\s*共\s*\d+\s*页\s*$", "", text)
    return _coverage_matches(page, text, _traced(page))


def _coverage_matches(page, text, glyphs):
    if not glyphs:
        return False
    # Remove only an isolated, literal pagination line at the bottom.
    bottom = page.rect.y1 - page.rect.height * 0.04
    tail = [g for g in glyphs if g.y >= bottom]
    if tail and re.fullmatch(r"第\d+页[/，,]?共\d+页", "".join(g.value for g in tail)):
        glyphs = [g for g in glyphs if g.y < bottom]
    relevant = [g for g in glyphs if g.value.isdecimal() or _HAN.fullmatch(g.value)]
    # Some bold text has a fill followed by a stroke of exactly the same
    # font, glyph and origin. Never ignore a separate hidden character.
    visible = {(g.font, g.gid, g.box, g.value) for g in relevant if g.visible}
    if not relevant or any((g.font, g.gid, g.box, g.value) not in visible for g in relevant):
        return False
    native = "".join(g.value for g in relevant if g.visible)
    han = _HAN.findall(native)
    digits = Counter(int(c) for c in native if c.isdecimal())
    return (
        len(han) >= 24
        and digits.total() >= 4
        and han == _HAN.findall(text)
        and digits == Counter(int(c) for c in text if c.isdecimal())
    )


def _rendered_glyph_agrees(page, g, fonts):
    """Compare actual ink with an independent rendering of that embedded glyph."""
    import pymupdf
    from PIL import Image, ImageChops

    if not (7 <= g.size <= 24 and _mapped(page, g, fonts)):
        return False
    clip = pymupdf.Rect(g.box)
    if not page.rect.contains(clip) or not 4 <= clip.width <= 30 or not 4 <= clip.height <= 30:
        return False
    xrefs = {r[0] for r in page.get_fonts() if re.sub(r"^[A-Z]{6}\+", "", r[3]) == g.font}
    font = next((fonts[x][0] for x in xrefs if fonts[x][0] and
                 fonts[x][0].has_glyph(ord(g.value), fallback=False) == g.gid), None)
    if not font:
        return False

    def painted(p):
        pix = p.get_pixmap(matrix=pymupdf.Matrix(5, 5), colorspace=pymupdf.csGRAY, clip=clip, alpha=False)
        return Image.frombytes("L", (pix.width, pix.height), pix.samples).point(lambda v: 255 if v < 140 else 0)

    with pymupdf.open() as doc:
        ref = doc.new_page(width=page.rect.width, height=page.rect.height)
        writer = pymupdf.TextWriter(ref.rect)
        writer.append((g.x, g.y), g.value, font=font, fontsize=g.size)
        writer.write_text(ref)
        actual, expected = painted(page), painted(ref)
    if actual.size != expected.size:
        return False
    union = ImageChops.lighter(actual, expected).histogram()[255]
    difference = ImageChops.difference(actual, expected).histogram()[255]
    return 0.04*actual.width*actual.height <= union <= 0.65*actual.width*actual.height and difference <= .10*union


def _printed_prose_note(page, text, glyphs, fonts, protected, layout):
    """Move an OCR note only. Never rewrite the word, even a printed typo."""
    marker = "[文字待核对]"
    if (text.count(marker) != 1 or not layout or not any(
            marker in note or "原卷" in note and "字" in note for note in layout.get("notes", []))):
        return
    pos = text.index(marker)
    end = pos + len(marker)
    if any(protected[pos:end]) or pos < 3 or end >= len(text):
        return
    adjacent = text[pos-3:pos] + text[end]
    if not all(_HAN.fullmatch(c) for c in adjacent) or adjacent[-1] in _CRITICAL and adjacent[-2] in _CRITICAL:
        return
    left = text.rfind("\n", 0, pos) + 1
    right = text.find("\n", end)
    right = len(text) if right < 0 else right
    if right-left > 500 or _GENERIC.search(text[left:right]):
        return
    before = [text[i] for i in range(left, pos) if not protected[i] and _HAN.fullmatch(text[i])]
    after = [text[i] for i in range(end, right) if not protected[i] and _HAN.fullmatch(text[i])]
    key = "".join(before+after)
    if len(key) < 10 or len(before) < 3 or not after:
        return
    rows = [row for row in _rows(glyphs) if "".join(g.value for g in row) == key]
    if len(rows) != 1:
        return
    neighborhood = rows[0][len(before)-3:len(before)+1]
    if ("".join(g.value for g in neighborhood) != adjacent
            or any(abs(a.box[2]-b.x) > .12*a.size for a,b in zip(neighborhood, neighborhood[1:]))
            or not all(_rendered_glyph_agrees(page, g, fonts) for g in neighborhood)):
        return
    yield pos, end, "", "printed_prose_note"


def _printed_folio(page, glyphs, fonts):
    """Require the page's own decimal number alone in the bottom margin."""
    import pymupdf

    height, width = page.rect.height, page.rect.width
    if not (0 < height <= 2000 and 0 < width <= 2000) or page.rotation or page.first_annot or page.first_widget:
        return None
    row = sorted((g for g in glyphs if g.y >= height*.95), key=lambda g: g.x)
    if (not row or "".join(g.value for g in row) != str(page.number+1)
            or not .965 <= row[0].y/height <= .995
            or abs((row[0].box[0]+row[-1].box[2])/2 - width/2) > .012*width
            or any(abs(g.y-row[0].y) > .2 or g.font != row[0].font or g.size != row[0].size
                   or not _mapped(page, g, fonts) for g in row)
            or any(abs(a.box[2]-b.x) > 1 for a,b in zip(row,row[1:]))):
        return None
    # Verify the final rendering including clipping and overlays. Blank or
    # opaque margin labels are not usable physical evidence.
    for g in row:
        pix = page.get_pixmap(matrix=pymupdf.Matrix(3, 3), clip=pymupdf.Rect(g.box),
                              colorspace=pymupdf.csGRAY, alpha=False)
        ink = pix.samples.translate(bytes([1]*150+[0]*106)).count(1)
        if not .04*pix.width*pix.height < ink < .55*pix.width*pix.height:
            return None
    return row[0].font, round(row[0].size, 1), round(row[0].y, 1), width, height


def _folio_patch(page, text, glyphs, fonts, protected):
    match = re.search(r"\n[ \t]*\n[ \t]*([1-9]\d{0,2})[ \t]*\Z", text)
    if (not match or int(match[1]) != page.number+1 or len(page.parent) < 3
            or any(protected[match.start():]) or len(text) < 80):
        return
    prefix = text[:match.start()].rstrip()
    # A final display could itself be the answer or the missing operand.
    if not re.search(r"(?:[。．，；、]|\$|\\end\{choices\}|【解析】|(?:^|\n)\d{1,3}[.．、]|"
                     r"【知识点】[^\n]{1,180})$", prefix):
        return
    if re.search(r"(?:[=+−*/-]|\\(?:times|div))\s*\$$", prefix):
        return
    from .source_metadata import _atomic_ranges
    if _atomic_ranges(text)[1]:
        return
    key = _printed_folio(page, glyphs, fonts)
    if key is None:
        return
    matching = 1
    for direction in (-1, 1):
        for step in (1, 2):
            index = page.number + direction*step
            if not 0 <= index < len(page.parent) or matching == 3:
                break
            other = page.parent[index]
            if _printed_folio(other, _traced(other), fonts) != key:
                break
            matching += 1
    if matching < 3:
        return
    yield match.start(), len(text), "", "printed_page_number"


def align_transcript(page, text, fonts, figures=(), *, page_info=None, layout=None, answer_page=False):
    """Return a deterministic copy and an offset audit, never a page verdict."""
    if (
        not text
        or len(text) > 30000
        or page.rotation
        or page.first_annot
        or page.first_widget
        or markdown_literal_ranges(text, include_links=False)
    ):
        return text, []
    glyphs = _traced(page)
    if not glyphs:
        return text, []
    formulas = _formulas(text, literal_ranges=markdown_literal_ranges(text))
    protected = bytearray(len(text))
    for span in formulas:
        protected[span.start : span.end] = b"\1" * (span.end - span.start)
    patches = list(_prose_patches(page, text, glyphs, protected, fonts))
    patches.extend(_prose_dash_patches(page, text, glyphs, protected, fonts))
    patches.extend(_repeated_term_patches(page, text, glyphs, protected, fonts))
    if page_info and not figures and r"\begin{tabular}" in text:
        patches.extend(_table_patch(page, text, page_info, glyphs, fonts))
    if layout:
        patches.extend(_extra_glyph(page, text, glyphs, protected, fonts, layout))
        patches.extend(_separate_review_note(page, text, layout, glyphs, formulas))
    patches.extend(_printed_prose_note(page, text, glyphs, fonts, protected, layout))
    patches.extend(_folio_patch(page, text, glyphs, fonts, protected))
    patches.extend(_objective_endings(page, text, glyphs, figures))
    patches.extend(_delimiter_pairs(text))
    patches.extend(_vector_patches(page, glyphs, formulas, fonts))
    patches.extend(_angle_patches(page, glyphs, formulas, fonts))

    def verify_vertical(g, sequences):
        return _mapped(page, g, fonts) and _uncovered_ink(page, g.box, sequences)

    patches.extend(fraction_patches(page, glyphs, formulas, text, verify_vertical))
    if len(patches) > _MAX_PATCHES:
        return text, []
    if answer_page:
        from .pdf_score_evidence import score_edits

        scores = list(score_edits(page, text, glyphs, verify_vertical, patches))
        if len(scores) <= 24:
            patches.extend(scores)
    if not patches:
        return text, []
    records = []
    last = len(text) + 1
    for start, end, replacement, kind in sorted(patches, reverse=True):
        if end >= last:
            return text, []
        records.append(
            {"kind": kind, "start": start, "end": end, "before": text[start:end], "after": replacement}
        )
        text = text[:start] + replacement + text[end:]
        last = start
    return text, list(reversed(records))
