"""Conservative picture-choice detection shared by Word and PDF import.

Regions use image pixel coordinates, with right and bottom exclusive. A caption
can constrain the count but never authorises cutting across a drawn stroke.
"""

from functools import lru_cache
from io import BytesIO
from itertools import pairwise

from PIL import Image, ImageChops, ImageFont, ImageStat

_LABELS = "ABCD"


def order_choice_panels(boxes):
    """Verify aligned non-overlapping rows and columns in group coordinates."""
    if len(boxes) != 4 or any(
        min(w, h) <= 0 or max(map(abs, (x, y, w, h))) > 10**9 for x, y, w, h, _ in boxes
    ):
        return []
    by_y = sorted(boxes, key=lambda b: b[1] + b[3] / 2)
    for cols in (4, 2, 1):
        rows = [sorted(by_y[j : j + cols], key=lambda b: b[0]) for j in range(0, 4, cols)]

        def aligned(row, axis):
            # Every rectangle must intersect a common middle band.
            return max(b[axis] + b[axis + 2] * 0.25 for b in row) < min(
                b[axis] + b[axis + 2] * 0.75 for b in row
            )

        if (
            all(aligned(row, 1) and all(a[0] + a[2] <= b[0] for a, b in pairwise(row)) for row in rows)
            and all(aligned(col, 0) for col in zip(*rows))
            and all(
                max(a[1] + a[3] for a in first) <= min(b[1] for b in second)
                for first, second in pairwise(rows)
            )
        ):
            return [b for row in rows for b in row]
    return []


def _bands(values, gap):
    """Intervals of ink, retaining small internal gaps in strokes and point names."""
    result = []
    for i, value in enumerate(values):
        if value:
            if not result or i - result[-1][1] >= gap:
                result.append([i, i + 1])
            else:
                result[-1][1] = i + 1
    return result


def _cuts(values, count):
    if count == 1:
        return [0, len(values)]
    spans = _bands(values, max(3, round(len(values) / count * 0.025)))
    if len(spans) < count:
        return []
    start, end = spans[0][0], spans[-1][1]
    step = (end - start) / count
    cuts = [0]
    for i in range(1, count):
        choices = [
            (right - left, (left + right) // 2)
            for (_, left), (right, _) in pairwise(spans)
            if abs((left + right) / 2 - (start + i * step)) < step * 0.33
        ]
        if not choices:
            return []
        choices.sort(reverse=True)
        if len(choices) > 1 and choices[1][0] >= 0.7 * choices[0][0]:
            return []
        cuts.append(choices[0][1])
    return cuts + [len(values)]


def _grid(mask, cols):
    """Only cut through continuous empty gutters. Four labels alone cannot prove a grid."""
    rows = 4 // cols
    ys = _cuts(mask.getprojection()[1], rows)
    boxes = []
    for top, bottom in pairwise(ys):
        row = mask.crop((0, top, mask.width, bottom))
        xs = _cuts(row.getprojection()[0], cols)
        for left, right in pairwise(xs):
            ink = row.crop((left, 0, right, bottom - top)).getbbox()
            if not ink or ink[2] - ink[0] < 14 or ink[3] - ink[1] < 14:
                return []
            boxes.append(
                (left + ink[0], top + ink[1], ink[2] - ink[0], ink[3] - ink[1], (left, top, right, bottom))
            )
    if len(boxes) != 4 or not order_choice_panels(boxes):
        return []
    for k in (2, 3):
        sizes = [b[k] for b in boxes]
        if min(sizes) < max(sizes) * 0.36:
            return []
    return [b[-1] for b in boxes]


def _normalized(mask):
    return mask.crop(mask.getbbox()).resize((24, 28), Image.Resampling.BILINEAR)


@lru_cache(maxsize=1)
def _templates():
    """Small local alphabet for labels printed inside a raster, no external OCR."""
    import pymupdf as fitz
    from PIL import ImageDraw

    result = {letter: [] for letter in _LABELS}
    for name in ("helv", "hebo", "tiro", "tibo", None):
        font = (
            ImageFont.truetype(BytesIO(fitz.Font(name).buffer), size=38)
            if name
            else ImageFont.load_default(size=38)
        )
        for letter in _LABELS:
            image = Image.new("L", (72, 72))
            ImageDraw.Draw(image).text((5, 5), letter, fill=255, font=font)
            result[letter].append(_normalized(image))
    return result


def _recognize(mask):
    if not mask.getbbox():
        return None
    glyph = _normalized(mask)
    scores = {}
    for key, samples in _templates().items():
        scores[key] = min(
            ImageStat.Stat(ImageChops.difference(glyph, sample)).sum[0] for sample in samples
        ) / (255 * 24 * 28)
    first, second, *_ = sorted(scores, key=scores.get)
    return first if scores[first] < 0.21 and scores[first] + 0.025 < scores[second] else None


def _printed_label(cell, side):
    """Separate a small isolated caption from its drawing, never erase an internal point."""
    bands = _bands(cell.getprojection()[side], 3)
    if len(bands) < 2:
        return None
    w, h = cell.size
    if side:  # below
        top, bottom = bands[-1]
        if bottom - top > 0.26 * h or top < 0.55 * h:
            return None
        label = cell.crop((0, top, w, bottom))
        end = (bands[-2][1] + top) // 2
        box = (0, 0, w, end)
    else:  # on the left
        left, right = bands[0]
        if right - left > 0.26 * w or right > 0.4 * w:
            return None
        last = 0
        # A detached period must not be left in front of the drawing.
        while (
            last + 2 < len(bands)
            and last < 2
            and bands[last + 1][0] - right < 0.045 * w
            and bands[last + 1][1] < 0.33 * w
        ):
            last += 1
            right = bands[last][1]
        label = cell.crop((left, 0, right, h))
        start = (right + bands[last + 1][0]) // 2
        box = (start, 0, w, h)
    label = label.crop(label.getbbox())
    if label.height < 8 or label.height > 0.3 * h or label.width > 0.48 * w:
        return None
    # Permit a dot or balanced parentheses on the same baseline as the letter.
    spans = _bands(label.getprojection()[0], 1)
    if len(spans) > 3:
        return None
    a, b = max(spans, key=lambda p: p[1] - p[0])
    if any(
        not (x == a or x > a and y - x <= (b - a) * 0.45 or len(spans) == 3 and y - x < (b - a) * 0.55)
        for x, y in spans
    ):
        return None
    char = label.crop((a, 0, b, label.height))
    letter = _recognize(char)
    return (box, label.height, letter) if letter else None


def _without_labels(mask, boxes):
    """Return four figure boxes, [] for conflicting captions, None for no caption evidence."""
    for side in (1, 0):
        regions, sizes, letters = [], [], []
        for x, y, r, b in boxes:
            result = _printed_label(mask.crop((x, y, r, b)), side)
            if not result:
                continue
            (l, t, u, v), height, letter = result
            letters.append(letter)
            if not mask.crop((x + l, y + t, x + u, y + v)).getbbox():
                break
            regions.append((x + l, y + t, x + u, y + v))
            sizes.append(height)
        if len(regions) >= 3 and min(sizes) >= 0.75 * max(sizes):
            return regions if len(regions) == 4 and "".join(letters) == _LABELS else []
    return None


def find_choice_panels(image, *, external):
    """Return (basis, boxes) for four panels, ("shared", []) for ambiguous
    captions, or None for no usable evidence. Never assume equal widths.
    """
    w, h = image.size
    if min(w, h) < 24 or max(w, h) < 80 or max(w, h) > 14000 or w * h > 12_000_000:
        return None
    image = image.convert("RGBA") if image.mode != "RGBA" else image
    white = Image.new("RGB", image.size, "white")
    white.paste(image, mask=image.getchannel("A"))
    # A pale coloured stroke can be nearly white in luminance.
    low = ImageChops.darker(white.getchannel("R"), white.getchannel("G"))
    low = ImageChops.darker(low, white.getchannel("B"))
    # Keep antialiasing in small printed letters. Only the zero/nonzero
    # projection is used for gutters.
    mask = low.point([255 - k if k < 235 else 0 for k in range(256)])
    matches = []
    for cols in (4, 2, 1):
        boxes = _grid(mask, cols)
        if not boxes:
            continue
        labelled = _without_labels(mask, boxes)
        if labelled:
            matches.append((labelled, "printed_labels"))
        elif labelled == []:
            return "shared", []
        elif external:
            matches.append((boxes, "separate_labels"))
    if len(matches) != 1:
        # A continuous axis can connect four labelled plots. Recognise that
        # evidence for review only. Never use nominal quarters as cut lines.
        if (
            not external
            and w > 2 * h
            and _without_labels(mask, [(w * i // 4, 0, w * (i + 1) // 4, h) for i in range(4)]) is not None
        ):
            return "shared", []
        return None
    boxes, method = matches[0]
    return method, boxes
