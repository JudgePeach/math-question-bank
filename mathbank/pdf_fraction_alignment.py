"""Read simple PDF fraction geometry only when every printed operand is accounted for."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
import math
import re

_FRACTION = re.compile(r"\\[dt]?frac(?![A-Za-z])")
_MAX_PATHS = 2000


def _lines(drawings, area):
    left, top, right, bottom = area
    for drawing in drawings:
        a, b, c, d = drawing["rect"]
        if c < left or a > right or d < top or b > bottom:
            continue
        if (
            drawing["type"] != "s"
            or len(drawing["items"]) != 1
            or drawing["items"][0][0] != "l"
            or not drawing.get("color")
            or max(drawing["color"]) > 0.4
            or drawing.get("stroke_opacity") != 1
            or drawing.get("layer")
            or not 0 < drawing["width"] <= 2
            or "[" not in drawing["dashes"]
            or drawing["dashes"].split("]")[0].strip("[ ")
        ):
            raise ValueError("non-math path")
        _, p, q = drawing["items"][0]
        if p.x > q.x:
            p, q = q, p
        if p.x < left or q.x > right or min(p.y, q.y) < top or max(p.y, q.y) > bottom:
            raise ValueError("path crosses boundary")
        yield (p.x, p.y, q.x, q.y)


def _radical_bars(strokes, size):
    # Some MathType exports draw a radical in four connected straight
    # strokes. Only consume that precise chain and the covered digit(s).
    horizontal, angled = [], []
    for line in strokes:
        (horizontal if abs(line[1] - line[3]) <= 0.02 else angled).append(line)
    roots = []

    def preceding(line):
        choices = [s for s in angled if math.hypot(s[2] - line[0], s[3] - line[1]) <= 0.045 * size]
        if len(choices) != 1:
            raise ValueError("ambiguous radical")
        angled.remove(choices[0])
        return choices[0]

    bars = []
    for h in horizontal:
        if not any(math.hypot(s[2] - h[0], s[3] - h[1]) <= 0.045 * size for s in angled):
            bars.append(h)
            continue
        up = preceding(h)
        down = preceding(up)
        hook = preceding(down)
        if not (
            size * 0.5 < up[1] - up[3] < size * 1.6
            and 0.12 * size < down[3] - down[1] < 0.6 * size
            and 0.01 * size < hook[1] - hook[3] < 0.3 * size
            and hook[0] < down[0] < up[0] < h[0]
        ):
            raise ValueError("not a radical")
        roots.append((hook[0], h[0], h[1], h[2]))
    if angled:
        raise ValueError("unaccounted strokes")
    return bars, roots


@dataclass(frozen=True)
class _Term:
    left: float
    right: float
    axis: float
    text: str


def _sequence(parts, size):
    parts = sorted(parts, key=lambda p: p.left)
    if (
        not parts
        or any(a.right > b.left + 0.025 * size for a, b in zip(parts, parts[1:]))
        or max(p.axis for p in parts) - min(p.axis for p in parts) > 0.26 * size
    ):
        raise ValueError("not one complete baseline")
    return "".join(p.text for p in parts)


def _build_fraction(outer, glyphs, strokes, size):
    """Only reconstruct groups whose visible operands are strictly nested."""
    bars, roots = _radical_bars(strokes, size)
    if outer not in bars or not 2 <= len(bars) <= 7:
        return None
    terms = []
    for g in glyphs:
        c = g.value
        if c in {"×", "\uf0b4"} and (c == "×" or g.font == "SymbolMT"):
            c = r"\times "
        elif not re.fullmatch(r"[0-9A-Za-z+.-]", c):
            return None
        if not g.visible or not 0.6 * size <= g.size <= size * 1.2:
            return None
        terms.append(_Term(g.box[0], g.box[2], (g.box[1] + g.box[3]) / 2, c))
    for start, x, y, end in roots:
        covered = [
            g
            for g in terms
            if x - 0.08 * size <= g.left
            and g.right <= end + 0.08 * size
            and 0.24 * size < g.axis - y < 1.02 * size
        ]
        if not covered or not all(c.text.isdecimal() for c in covered):
            return None
        value = _sequence(covered, size)
        terms = [g for g in terms if g not in covered]
        terms.append(
            _Term(start, end, sum(c.axis for c in covered) / len(covered), r"\sqrt{" + value + "}")
        )

    # Start at the outer bar. Its y coordinate partitions numerator and
    # denominator even if they have identical x intervals.
    def assemble(bar, elements, nested):
        left, y, right, _ = bar
        if not elements or any(
            e.left < left - 0.08 * size or e.right > right + 0.08 * size or abs(e.axis - y) < 0.19 * size
            for e in elements
        ):
            raise ValueError("ambiguous operand")
        halves = []
        for above in (True, False):
            row = [e for e in elements if (e.axis < y) == above]
            children = [h for h in nested if (h[1] < y) == above]
            if any(abs(h[1] - y) < 0.45 * size or h[0] < left or h[2] > right for h in children):
                raise ValueError("invalid nested bar")
            while children:
                child = max(children, key=lambda h: h[2] - h[0])
                children.remove(child)
                siblings = [h for h in children if child[0] <= h[0] and h[2] <= child[2]]
                children = [h for h in children if h not in siblings]
                inside = [e for e in row if child[0] <= (e.left + e.right) / 2 <= child[2]]
                row = [e for e in row if e not in inside]
                row.append(assemble(child, inside, siblings))
            value = _sequence(row, size)
            if abs((min(g.left for g in row) + max(g.right for g in row) - left - right) / 2) > 0.26 * size:
                raise ValueError("uncentered fraction")
            halves.append(value)
        return _Term(left, right, y, r"\frac{" + halves[0] + "}{" + halves[1] + "}")

    return assemble(outer, terms, [bar for bar in bars if bar != outer]).text


def _within(x, y, rect):
    return rect[0] <= x <= rect[2] and rect[1] <= y <= rect[3]


def _visible_fraction(page, glyphs, drawings, lhs):
    """Find a unique printed lhs=...= span and consume its internal primitives."""
    import pymupdf

    matches = []
    equals = [g for g in glyphs if g.value == "=" and g.visible]
    if len(equals) > 80:
        return None
    for lead in equals:
        size = lead.size
        letters = sorted(
            (
                g
                for g in glyphs
                if lead.x - size * (len(lhs) + 1) < g.x < lead.x and abs(g.y - lead.y) < size * 0.14
            ),
            key=lambda g: g.x,
        )
        if len(letters) < len(lhs) or "".join(g.value for g in letters[-len(lhs) :]) != lhs:
            continue
        if (
            len(letters) > len(lhs)
            and letters[-len(lhs) - 1].value.isascii()
            and letters[-len(lhs) - 1].value.isalnum()
        ):
            continue
        if not all(g.visible and abs(g.size - size) < 0.15 * size for g in letters[-len(lhs) :]):
            continue
        tails = [g for g in equals if g.x > lead.x and abs(g.y - lead.y) < 0.12 * size]
        if tails:
            matches.append((lead, min(tails, key=lambda g: g.x)))
    if len(matches) != 1:
        return None
    lead, tail = matches[0]
    size = lead.size
    x0, x1 = lead.box[2], tail.x
    if not size * 1.1 <= x1 - x0 <= size * 15 or abs(tail.size - size) > 0.15 * size:
        return None
    y = (lead.box[1] + lead.box[3]) / 2
    area = (x0 + 0.1, y - 3.25 * size, x1 - 0.1, y + 3.25 * size)
    if not page.rect.contains(pymupdf.Rect(area)):
        return None
    selected = [g for g in glyphs if _within((g.box[0] + g.box[2]) / 2, (g.box[1] + g.box[3]) / 2, area)]
    if not 3 <= len(selected) <= 40:
        return None
    strokes = list(_lines(drawings, area))
    if not 2 <= len(strokes) <= 64:
        return None
    full = [
        line
        for line in strokes
        if abs(line[1] - line[3]) < 0.02
        and abs(line[1] - y) < 0.15 * size
        and 0 < line[0] - x0 < size * 0.45
        and 0 < x1 - line[2] < size * 0.45
    ]
    if len(full) != 1:
        return None
    seq = {g.sequence for g in selected}
    region = pymupdf.Rect(area)
    for i, (kind, box) in enumerate(page.get_bboxlog()):
        if (
            kind not in ("stroke-path", "fill-text")
            or kind == "fill-text"
            and i not in seq
            and i not in (lead.sequence, tail.sequence)
        ) and region.intersects(pymupdf.Rect(box)):
            return None
    return _build_fraction(full[0], selected, strokes, size)


def _normal(value):
    return _FRACTION.sub(r"\\frac", re.sub(r"\s", "", value))


def _tokens(value):
    # Ignore grouping only. No number, radical or operator can be added by
    # matching the line, and any unsupported control word vetoes the patch.
    value = _normal(value)
    if not re.fullmatch(r"(?:\\(?:frac|sqrt|times)|[0-9A-Za-z.+{}-])+", value):
        return None
    return re.findall(
        r"\\sqrt|\\times|[A-Za-z]+|\d+(?:\.\d+)?|[-+.]",
        value.replace(r"\frac", "").translate(str.maketrans({"{": " ", "}": " "})),
    )


def _redundant_division(value, fixed):
    """A duplicated divisor needs exact structural, not token, equality.

    A bar may have been duplicated around a single factor or around an
    entire product. Require exactly one deletion which restores the complete
    physical tree and a printed sibling with the identical scalar divisor.
    """
    from .pdf_fidelity import _fraction

    value, fixed = _normal(value), _normal(fixed)
    if len(_FRACTION.findall(value)) != len(_FRACTION.findall(fixed)) + 1:
        return False
    denominators = set()
    for token in _FRACTION.finditer(fixed):
        bounds = _fraction(fixed, token.start())
        if not bounds:
            return False
        denominators.add(fixed[bounds[2] : bounds[3]])
    candidates = 0
    for m in _FRACTION.finditer(value):
        bounds = _fraction(value, m.start())
        if not bounds:
            return False
        a, b, c, d = bounds
        operand, divisor = value[a:b], value[c:d]
        if (
            re.fullmatch(r"[1-9][0-9]{0,3}", divisor)
            and divisor in denominators
            and value[: m.start()] + operand + value[d + 1 :] == fixed
        ):
            candidates += 1
    return candidates == 1


def _fraction_patches(page, glyphs, formulas, text):
    drawings = None
    for f in formulas:
        if not 2 <= len(_FRACTION.findall(f.formula)) <= 8 or len(f.formula) > 450:
            continue
        match = re.fullmatch(
            r"\$\s*([A-Za-z]{1,6})\s*=\s*(\\[dt]?frac[^=$\n]+?)\s*=\s*[^=$\n]+\$", f.formula
        )
        # OCR may close the first inline formula immediately before the
        # second equals sign. The original glyph anchors are unchanged.
        if not match and re.match(r"[ \t]*\$[ \t]*=", text[f.end : f.end + 32]):
            match = re.fullmatch(r"\$\s*([A-Za-z]{1,6})\s*=\s*(\\[dt]?frac[^=$\n]+?)\s*\$", f.formula)
        if not match:
            continue
        lhs, raw = match.groups()
        if sum(bool(re.match(r"\$\s*" + re.escape(lhs) + r"\s*=", v.formula)) for v in formulas) != 1:
            continue
        # Only a literal redundant outer denominator, never an absent
        # operand inside an otherwise incomplete fraction.
        wrapper = re.fullmatch(r"\\[dt]?frac\{(\\[dt]?frac.+?)\}(?:\{\[公式待核对\]\})?", raw)
        if wrapper:
            from .pdf_fidelity import _fraction

            bounds = _fraction(wrapper[1], 0)
            if not bounds or bounds[-1] + 1 != len(wrapper[1]):
                wrapper = None
        value = wrapper[1] if wrapper else raw
        if not _tokens(value):
            continue
        if drawings is None:
            drawings = page.get_drawings()
            if len(drawings) > _MAX_PATHS:
                return
        try:
            fixed = _visible_fraction(page, glyphs, drawings, lhs)
        except ValueError:
            continue
        if not fixed or _normal(raw) == _normal(fixed):
            continue
        same_operands = _tokens(value) == _tokens(fixed) and len(_FRACTION.findall(value)) == len(
            _FRACTION.findall(fixed)
        )
        if not same_operands and (wrapper or not _redundant_division(value, fixed)):
            continue
        if raw.startswith(r"\dfrac"):
            fixed = fixed.replace(r"\frac", r"\dfrac", 1)
        yield f.start + match.start(2), f.start + match.end(2), fixed, "fraction_bar_extent"


_FLAT_QUOTIENT = re.compile(r"\\[dt]?frac\{([A-Za-z0-9+.-]{1,16})\}\{([A-Za-z0-9+.-]{1,16})\}")


def _barred_operands(page, glyphs, drawings, left, right, count, verify_vertical):
    """Read a complete = |fraction| ... |fraction| = span, or abstain."""
    size = left.size
    if not 1.2 * size < right.x - left.x < 32 * size:
        return
    area = (left.x + 0.4 * size, left.y - 1.55 * size, right.x - 0.02 * size, left.y + 1.2 * size)
    selected = sorted((g for g in glyphs if _within(g.x, g.y, area)), key=lambda g: g.x)
    if not selected or any(not g.visible or abs(g.size - size) > 0.18 * size for g in selected):
        return
    vertical = [i for i, g in enumerate(selected) if g.value == "|" and abs(g.y - left.y) < 0.1 * size]
    if (
        len(vertical) != 2 * count
        or vertical[0] != 0
        or vertical[-1] != len(selected) - 1
        or any(i + 1 != j for i, j in zip(vertical[1::2], vertical[2::2]))
    ):
        return
    sequences = {g.sequence for g in [left, *selected, right]}
    if not all(verify_vertical(selected[i], sequences) for i in vertical):
        return
    try:
        strokes = sorted(_lines(drawings, area))
    except ValueError:
        return
    if len(strokes) != count:
        return
    observed = []
    for i, j, (a, y, b, z) in zip(vertical[::2], vertical[1::2], strokes):
        if (
            abs(y - z) > 0.02
            or not 0.05 * size < left.y - y < 0.45 * size
            or a < selected[i].x
            or b > selected[j].x + 0.05 * size
        ):
            return
        inside = selected[i + 1 : j]
        halves = [[], []]
        for g in inside:
            if not (
                a - 0.1 * size <= g.x
                and g.box[2] <= b + 0.1 * size
                and 0.35 * size < abs(g.y - left.y) < 1.1 * size
            ):
                return
            halves[int(g.y > left.y)].append(g)
        if any(not row or max(g.y for g in row) - min(g.y for g in row) > 0.12 * size for row in halves):
            return
        observed.append(tuple("".join(g.value for g in row).replace("−", "-") for row in halves))
    return observed


def _absolute_patches(page, glyphs, formulas, verify_vertical):
    """Restore missing absolute bars only for unique, fully bounded products."""
    if sum(g.value == "|" for g in glyphs) < 2:
        return
    candidates = []
    for f in formulas:
        m = re.match(
            r"\$\s*([A-Za-z](?:[_^](?:\{[A-Za-z0-9]\}|[A-Za-z0-9])){0,2})\s*=([^=$\n]{6,250})=", f.formula
        )
        if not m:
            continue
        raw = m[2]
        parts = list(_FLAT_QUOTIENT.finditer(raw))
        if 1 <= len(parts) <= 4 and not _FLAT_QUOTIENT.sub("", raw).strip():
            candidates.append((f, m, parts))
    equals = [g for g in glyphs if g.value == "=" and g.visible]
    if not candidates or len(candidates) > 12 or len(equals) > 80:
        return
    drawings = page.get_drawings()
    if len(drawings) > _MAX_PATHS:
        return
    for f, m, parts in candidates:
        key = [k.groups() for k in parts]
        if sum([q.groups() for q in qs] == key for _, _, qs in candidates) != 1:
            continue
        spans = []
        lhs = re.sub(r"[{}]", "", m[1])
        for left in equals:
            tails = [g for g in equals if g.x > left.x and abs(g.y - left.y) < 0.1 * left.size]
            if not tails:
                continue
            previous = sorted(
                (
                    g
                    for g in glyphs
                    if left.x - 4 * left.size < g.x < left.x and abs(g.y - left.y) < 0.6 * left.size
                ),
                key=lambda g: g.x,
            )
            physical = ""
            for g in reversed(previous):
                if not g.visible or not (g.value.isascii() and g.value.isalnum()):
                    break
                offset = (g.y - left.y) / left.size
                prefix = "" if abs(offset) < 0.1 else ("_" if offset > 0 else "^")
                physical = prefix + g.value + physical
            if lhs == physical:
                spans.append((left, min(tails, key=lambda g: g.x)))
        if (
            len(spans) == 1
            and _barred_operands(page, glyphs, drawings, *spans[0], len(parts), verify_vertical) == key
        ):
            fixed = _FLAT_QUOTIENT.sub(lambda q: r"\left|" + q[0] + r"\right|", m[2])
            yield f.start + m.start(2), f.start + m.end(2), fixed, "absolute_value_bars"


def _unsigned_operands(page, glyphs, drawings):
    """Identify a flat quotient directly after an equality or coordinate separator.

    Seeing the operands alone is insufficient. Require an ink-free corridor
    too narrow for another symbol between the separator and the fraction bar.
    """
    import pymupdf

    bars = [
        d for d in drawings if d["type"] == "s" and 8 < d["rect"].width < 220 and d["rect"].height < 0.02
    ]
    if len(bars) > 80:
        return
    for d in bars:
        a, y, b, _ = d["rect"]
        anchors = [
            g
            for g in glyphs
            if g.visible
            and g.value in "=,"
            and 0.1 * g.size < g.y - y < 0.38 * g.size
            and 0.07 * g.size < a - g.box[2] < 0.32 * g.size
        ]
        if len(anchors) != 1:
            continue
        left = anchors[0]
        size = left.size
        region = (left.box[2] + 0.1, y - size * 1.1, b + 0.1, y + size * 1.1)
        try:
            if len(list(_lines(drawings, region))) != 1:
                continue
        except ValueError:
            continue
        terms = [g for g in glyphs if _within(g.x, (g.box[1] + g.box[3]) / 2, region)]
        if not 2 <= len(terms) <= 32 or any(
            not g.visible
            or abs(g.size - size) > 0.16 * size
            or g.x < a - 0.07 * size
            or g.box[2] > b + 0.07 * size
            for g in terms
        ):
            continue
        halves = []
        for above in (True, False):
            row = sorted((g for g in terms if (g.y < left.y) == above), key=lambda g: g.x)
            if (
                not row
                or any(not 0.39 * size < abs(g.y - left.y) < 1.04 * size for g in row)
                or max(g.y for g in row) - min(g.y for g in row) > 0.10 * size
                or abs(row[0].x + row[-1].box[2] - a - b) > 0.45 * size
            ):
                break
            halves.append("".join(g.value for g in row).replace("−", "-"))
        if len(halves) != 2:
            continue
        gap = pymupdf.Rect(left.box[2] + 0.18, y - 0.16 * size, a - 0.18, y + 0.16 * size)
        if gap.width < 0.5 or not page.rect.contains(gap):
            continue
        pix = page.get_pixmap(clip=gap, matrix=pymupdf.Matrix(5, 5), colorspace=pymupdf.csGRAY, alpha=False)
        if pix.width and pix.height and min(pix.samples) >= 245:
            yield tuple(halves), left.value


def _repeated_signs(page, glyphs, formulas):
    """One differing sign in repeated fractions is a warning, never a vote.

    Compare the *whole* page multiset including the preceding delimiters.
    Every occurrence must be witnessed unsigned. Never change the denominator.
    """
    occurrences = defaultdict(list)
    for f in formulas:
        for m in _FLAT_QUOTIENT.finditer(f.formula):
            lead = re.search(r"([=,])\s*(-?)\s*$", f.formula[: m.start()])
            if lead and m[2].startswith("-"):
                occurrences[m.groups()].append((lead[1], f.start + lead.start(2) if lead[2] else None))
    candidates = {
        k: v
        for k, v in occurrences.items()
        if 2 <= len(v) <= 8 and 0 < sum(pos is not None for _, pos in v) < len(v)
    }
    if not candidates:
        return
    drawings = page.get_drawings()
    if len(drawings) > _MAX_PATHS:
        return
    observed = defaultdict(list)
    for k, symbol in _unsigned_operands(page, glyphs, drawings):
        observed[k].append(symbol)
    for k, items in candidates.items():
        if sorted(observed[k]) == sorted(sym for sym, _ in items):
            for _, pos in items:
                if pos is not None:
                    yield pos, pos + 1, "", "fraction_outer_sign"


def fraction_patches(page, glyphs, formulas, text, verify_vertical):
    if sum(f.formula.count("frac") >= 2 for f in formulas) <= 24:
        yield from _fraction_patches(page, glyphs, formulas, text)
    yield from _absolute_patches(page, glyphs, formulas, verify_vertical)
    yield from _repeated_signs(page, glyphs, formulas)


def confirmed_radical_candidates(page, text, info, glyphs):
    """Check a complete set of small vector regions against printed radicals.

    Only a simple radical over a single decimal glyph is accepted. An optional
    longer fraction bar may border the radical. Unaccounted paths, digits,
    or an incomplete match against the actual formulas invalidate the proof.
    """
    from collections import Counter
    from .content_locks import _formulas

    candidates = info.get("candidates", [])
    if not 1 <= len(candidates) <= 80 or page.get_images() or page.rotation or info.get("full_page_image"):
        return 0
    drawings = page.get_drawings()
    if len(drawings) > _MAX_PATHS:
        return 0
    values = []
    used = set()
    for region in candidates:
        if region.get("type") != "vector" or len(region.get("bbox", ())) != 4:
            return 0
        a, b, c, d = [
            v * dimension / 1000
            for v, dimension in zip(region["bbox"], (page.rect.width, page.rect.height) * 2)
        ]
        within = [g for g in glyphs if a <= g.x < c and b <= (g.box[1] + g.box[3]) * 0.5 < d]
        if len(within) != 1:
            return 0
        g = within[0]
        if not g.visible or not re.fullmatch("[0-9]", g.value) or g in used:
            return 0
        try:
            strokes = list(_lines(drawings, (a - 0.06, b - 0.06, c + 0.06, d + 0.06)))
            bars, roots = _radical_bars(strokes, g.size)
        except ValueError:
            return 0
        if len(roots) != 1 or len(bars) > 1 or len(strokes) != 4 + len(bars):
            return 0
        left, x, y, right = roots[0]
        if (
            not x - 0.05 * g.size < g.x < g.box[2] < right + 0.08 * g.size
            or not 0.65 * g.size < g.y - y < 1.25 * g.size
        ):
            return 0
        if bars:
            start, height, end, _ = bars[0]
            if not (start < left < right < end and 0.04 * g.size < y - height < 0.34 * g.size):
                return 0
        values.append(g.value)
        used.add(g)
    printed = [
        digit for span in _formulas(text) for digit in re.findall(r"\\sqrt\{([0-9])\}", span.formula)
    ]
    return len(values) if Counter(values) == Counter(printed) else 0
