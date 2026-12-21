"""Match printed step scores to their answer baselines on digital PDFs.

Keep scoring annotations separate from mathematical values. A matching key
is an anchor, not a reconstruction of math. Never extrapolate a missing mark
from adjacent marks or use these keys to rewrite the solution.
"""

from collections import Counter, defaultdict
import re

_SCORE = re.compile(r"[ \t　]*…{2,}[ \t　]*(\d{1,2})[ \t　]*分[ \t　]*$")
_PRINTED = re.compile(r"…{2,}([0-9]{1,2})分$")
_GROUP = re.compile(r"\{[^{}]*\}")
_BASE = re.compile(r"[_^](?:\{[^{}]*\}|[a-zA-Z0-9])|\\[dt]?frac\{[^{}]*\}\{[^{}]*\}")
_KEEP = re.compile(r"[^A-Za-z0-9\u3400-\u9fff=<>]")
_SYMBOLS = str.maketrans({"\uf03c": "<", "\uf03e": ">"})


def _key(text):
    """A printed baseline excludes raised indices and stacked fractions."""
    if len(text) > 900 or "!" in text or any(v in text for v in (r"\begin", r"\end", "待核对")):
        return ""
    for _ in range(10):
        after = _BASE.sub("", text)
        after = _GROUP.sub(
            lambda m: m[0] if m.start() and after[m.start() - 1] in "^_" else m[0][1:-1], after
        )
        if after == text:
            break
        text = after
    if "{" in text or "}" in text:
        return ""
    text = re.sub(
        r"\\([A-Za-z]+)", lambda m: m[1] if m[1] in ("sin", "cos", "tan", "ln", "log") else "", text
    )
    return _KEEP.sub("", text.translate(_SYMBOLS))


def _baselines(glyphs):
    rows = []
    for g in sorted((g for g in glyphs if g.visible), key=lambda g: g.y):
        if not rows or g.y - rows[-1][0].y > 0.12 * g.size:
            rows.append([])
        rows[-1].append(g)
    for row in rows:
        row.sort(key=lambda g: g.x)
        printed = "".join(g.value for g in row)
        mark = _PRINTED.search(printed)
        key = _KEEP.sub("", printed[: mark.start() if mark else None].translate(_SYMBOLS))
        if len(key) >= 4:
            yield key, row, mark


def _blank_tail(page, row):
    import pymupdf

    x = max(g.box[2] for g in row) + 1
    sample = pymupdf.Rect(x, row[-1].y - row[-1].size, page.rect.x1, row[-1].y + 0.2 * row[-1].size)
    if sample.width < 6 * row[-1].size or not page.rect.contains(sample) or sample.get_area() > 20000:
        return False
    pix = page.get_pixmap(clip=sample, matrix=pymupdf.Matrix(2, 2), colorspace=pymupdf.csGRAY, alpha=False)
    return bool(pix.width and min(pix.samples) >= 245)


def score_edits(page, text, glyphs, verify, prior=()):
    """Require unique anchors in both directions and a monotone page match."""
    if len(glyphs) > 6000 or sum(g.value == "…" for g in glyphs) < 4:
        return
    native = defaultdict(list)
    for key, row, mark in _baselines(glyphs):
        native[key].append((row, mark))
    lines = []
    for line in re.finditer(r"(?m)^[^\n]{1,900}$", text):
        suffix = _SCORE.search(line[0])
        body = line[0][: suffix.start() if suffix else None]
        if (
            body.count("$") % 2
            or re.search(r"…{2,}|[·.]{3,}|\d\s*分", body)
            or (not suffix and re.match(r"\s*(?:…{2,}|[·.]{3,})\s*\d", text[line.end() : line.end() + 50]))
        ):
            continue
        for start, end, fixed, _ in sorted(prior, reverse=True):
            if line.start() <= start < end <= line.start() + len(body) and "\n" not in fixed:
                body = body[: start - line.start()] + fixed + body[end - line.start() :]
        key = _key(body)
        if key and len(key) >= 4:
            lines.append((line, key, suffix))
    seen = Counter(key for _, key, _ in lines)
    printed_count = sum(bool(mark) for entries in native.values() for _, mark in entries)
    if not 2 <= printed_count <= 24:
        return
    pairs = []
    for i, (line, key, slot) in enumerate(lines):
        if seen[key] != 1 or len(native[key]) != 1:
            continue
        row, mark = native[key][0]
        if not mark or row[mark.start()].x < page.rect.width * 0.31:
            continue
        pairs.append((i, line, row, mark, slot))
    if len(pairs) < 2 or any(a[2][0].y >= b[2][0].y for a, b in zip(pairs, pairs[1:])):
        return
    for i, line, row, mark, slot in pairs:
        digits = mark[1]
        if slot and slot[1] == digits:
            continue
        run = row[mark.start() :]
        if not all(verify(g, {h.sequence for h in run}) for g in run[-len(digits) - 1 :]):
            continue
        if not slot:
            yield line.end(), line.end(), " " + mark[0], "score_annotation"
        else:
            yield line.start() + slot.start(1), line.start() + slot.end(1), digits, "score_annotation"
        # A score moved one line upwards is removed there only when the
        # actual preceding row has empty space to its right. Otherwise leave
        # the original annotation in place for review.
        if not i:
            continue
        prev, other, old = lines[i - 1]
        if (
            not old
            or old[1] != digits
            or seen[other] != 1
            or len(native[other]) != 1
            or text[prev.end() : line.start()].strip()
        ):
            continue
        physical, old_mark = native[other][0]
        if (
            not old_mark
            and physical[0].y < row[0].y
            and row[0].y - physical[0].y < 6 * row[0].size
            and _blank_tail(page, physical)
        ):
            yield prev.start() + old.start(), prev.end(), "", "score_annotation"
