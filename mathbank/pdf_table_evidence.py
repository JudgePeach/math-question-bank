"""Verify simple ruled tables before normalizing an ambiguous ignore reason."""

from __future__ import annotations

import hashlib
import json
import re


def _digest(rows):
    if (
        not 2 <= len(rows) <= 25
        or not 2 <= len(rows[0]) <= 15
        or not all(len(r) == len(rows[0]) for r in rows)
    ):
        return None
    if not all(any(r) for r in rows) or not all(any(c) for c in zip(*rows)):
        return None
    return hashlib.sha256(json.dumps(rows, ensure_ascii=False).encode()).hexdigest()


def grid_digest(page, rect, drawings):
    result = _grid_cells(page, rect, drawings)
    return _digest(result[0]) if result else None


def _grid_cells(page, rect, drawings):
    """No guessed headers, merged cells or mathematical reconstruction.

    Require all horizontal and vertical segments of a rectangular grid.
    Accept only plain text or numeric cells, fully inside their boundaries.
    """
    if page.rotation or len(drawings) > 600 or min(rect.width, rect.height) < 25:
        return None
    vertical, horizontal = {}, {}
    for draw in drawings:
        a, b, c, d = draw["rect"]
        if c < rect.x0 or rect.x1 < a or d < rect.y0 or rect.y1 < b:
            continue
        if (
            draw["type"] != "f"
            or len(draw["items"]) != 1
            or draw["items"][0][0] != "re"
            or draw.get("fill_opacity") != 1
            or not draw.get("fill")
            or max(draw["fill"]) > 0.4
            or min(c - a, d - b) > 1.5
        ):
            return None
        if d - b > 4:
            vertical.setdefault(round((a + c) / 2, 1), []).append((b, d))
        elif c - a > 4:
            horizontal.setdefault(round((b + d) / 2, 1), []).append((a, c))
    xs, ys = sorted(vertical), sorted(horizontal)
    if not 3 <= len(xs) <= 16 or not 3 <= len(ys) <= 26:
        return None
    for edges, stops in ((vertical, ys), (horizontal, xs)):
        if any(y - x < 5 for x, y in zip(stops, stops[1:])):
            return None
        for segments in edges.values():
            if len(segments) != len(stops) - 1 or any(
                abs(a - s) > 0.8 or abs(b - t) > 0.8
                for (a, b), s, t in zip(sorted(segments), stops, stops[1:])
            ):
                return None
    words = page.get_text("words", clip=rect)
    if not words or len(words) > 600:
        return None
    rows = [["" for _ in xs[1:]] for _ in ys[1:]]
    for a, b, c, d, word, *_ in sorted(words, key=lambda w: (round(w[1]), w[0])):
        i = next((i for i, (s, t) in enumerate(zip(ys, ys[1:])) if s <= b < d <= t), None)
        j = next((j for j, (s, t) in enumerate(zip(xs, xs[1:])) if s <= a < c <= t), None)
        if i is None or j is None or not re.fullmatch(r"[\u3400-\u9fff0-9A-Za-z()（）.%+-]{1,60}", word):
            return None
        rows[i][j] += word
    return rows, xs, ys


def differing_numeric_cell(page, text, info):
    """Return one discrepant literal and its original bounds, never infer sums."""
    import pymupdf

    candidates = info.get("candidates", [])
    if (
        len(candidates) != 1
        or candidates[0].get("type") != "vector"
        or info.get("full_page_image")
        or text.count(r"\begin{tabular}") != 1
        or text.count(r"\end{tabular}") != 1
    ):
        return
    table = re.search(r"\\begin\{tabular\}\{([|clr]{2,32})\}([\s\S]*?)\\end\{tabular\}", text)
    if not table or page.get_images():
        return
    box = candidates[0]["bbox"]
    rect = pymupdf.Rect(*(n * dim / 1000 for n, dim in zip(box, (page.rect.width, page.rect.height) * 2)))
    physical = _grid_cells(page, rect + (-0.1, -0.1, 0.1, 0.1), page.get_drawings())
    if not physical:
        return
    rows, xs, ys = physical
    if not _digest(rows) or len(table[1].replace("|", "")) != len(xs) - 1:
        return
    # A single literal per cell. Leave wrapped headers, merged cells, TeX
    # commands and inferred empty values to the existing review process.
    differences = []
    i, pos = 0, table.start(2)
    for row in table[2].split(r"\\"):
        offset = pos
        pos += len(row) + 2
        header = re.match(r"\s*(?:\\hline\s*)?", row)
        if header.end() == len(row):
            continue
        offset += header.end()
        cells = row[header.end() :].split("&")
        if i >= len(rows) or len(cells) != len(rows[i]):
            return
        for j, (value, original) in enumerate(zip(cells, rows[i])):
            if re.sub(r"\s+", "", value) != original:
                match = re.fullmatch(r"\s*([0-9]{1,9})\s*", value)
                if not match or not re.fullmatch(r"[0-9]{1,9}", original):
                    return
                differences.append(
                    (
                        offset + match.start(1),
                        offset + match.end(1),
                        original,
                        (xs[j], ys[i], xs[j + 1], ys[i + 1]),
                    )
                )
            offset += len(value) + 1
        i += 1
    if i == len(rows) and len(differences) == 1:
        return differences[0]


def confirmed_table_reason(result, page_info):
    """An invalid compound token stays invalid unless every cell matches.

    The original layout validator still enforces ids, counts and coverage.
    No raster or figure reference is ever dropped by this check.
    """
    if (
        not isinstance(result, dict)
        or not isinstance(result.get("markdown"), str)
        or result.get("page_complete") is not True
        or result.get("figures") != []
        or page_info.get("warnings")
        or page_info.get("full_page_image")
    ):
        return result
    ignored = result.get("ignored_candidates")
    candidates = page_info.get("candidates", [])
    if not isinstance(ignored, list) or len(ignored) > 1 or len(candidates) != 1:
        return result
    candidate = candidates[0]
    if (
        not isinstance(candidate, dict)
        or candidate.get("type") != "vector"
        or not candidate.get("_grid_digest")
        or not candidate.get("id")
    ):
        return result
    if ignored:
        item = ignored[0]
        if (
            not isinstance(item, dict)
            or set(item) != {"id", "reason"}
            or not isinstance(item["reason"], str)
            or item["id"] != candidate["id"]
            or set(re.split(r"\s*[/|、]\s*", item["reason"])) != {"formula", "table_border"}
        ):
            return result
    text = result["markdown"]
    if (
        len(text) > 30000
        or text.count(r"\begin{tabular}") != 1
        or text.count(r"\end{tabular}") != 1
        or "插图待补" in text
        or chr(96) in text
    ):
        return result
    table = re.search(r"\\begin\{tabular\}\{([|clr]{2,32})\}([\s\S]*?)\\end\{tabular\}", text)
    if not table:
        return result
    rows, bands = [], []
    width = len(table[1].replace("|", ""))
    for section in table[2].split(r"\hline"):
        band = []
        for row in section.split(r"\\"):
            if not row.strip():
                continue
            cells = [re.sub(r"\s+", "", cell) for cell in row.split("&")]
            if len(cells) != width:
                return result
            rows.append(cells)
            band.append(cells)
        if band:
            bands.append(["".join(cells) for cells in zip(*band)])
    # A wrapped header in a single physical band can occupy two TeX lines.
    # Compare all columns in order. Never join data rows to infer a value.
    if not rows or (
        _digest(rows) != candidate["_grid_digest"]
        and not (
            len(bands) + 1 == len(rows)
            and rows[2:] == bands[1:]
            and not any(re.search(r"\d", s) for r in rows[:2] for s in r)
            and _digest(bands) == candidate["_grid_digest"]
        )
    ):
        return result
    return dict(result, ignored_candidates=[dict(id=candidate["id"], reason="table_border")])
