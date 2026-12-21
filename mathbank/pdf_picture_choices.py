"""Split an already bound PDF option strip before paper splitting.

Coordinates always refer to the displayed original page. The text anchor, not
the location in a list of drawings, determines the owning question.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass

from PIL import Image

from .content_locks import _source_parts, markdown_literal_ranges
from .pdf_figures import MAX_FIGURES_PER_PAGE
from .pdf_layout import (
    _display_rect,
    _normalized,
    _validated_bbox,
    render_figure_region,
)
from .picture_choices import find_choice_panels
from .question_assets import image_reference_spans
from .task_manager import TaskCancelled

_PICTURE = re.compile(r"!\[插图\]\((/static/(?:uploads|test_uploads)/tmp/[\w.-]+\.png)\)")
_SLOT = re.compile(r"\[插图待补(?:\s*[:：]\s*[^\]\n]{1,80})?\]")
_LETTER = re.compile(r"[（(]\s*([A-D])\s*[）)]|([A-D])\s*[.．、:：)）]|([A-D])(?=\s|$)")
_CHOICES = re.compile(r"\\begin\{choices\}(.*?)\\end\{choices\}", re.DOTALL)
_ITEM = re.compile(r"\\item\b")
_SUSPICIOUS = re.compile(
    r"\\(?:begin|end)\{(?:tabular\*?|array|matrix|cases|choices\*?)\}|"
    r"(?m:^[ \t]*[|])|【(?:答案|分析|解析|解答)】|插图待补"
)
_LETTERS = "ABCD"


@dataclass(frozen=True)
class _Target:
    start: int
    end: int
    figures: tuple
    external: bool
    number: int | None


def _label_only(text):
    """Only a complete ordered list of otherwise empty options may be consumed."""
    # Require either one shared carrier, or one site per option. A stray
    # placeholder could belong to a different illustration or a fifth item.
    empty = _SLOT.sub("", _PICTURE.sub("", text)).strip()
    empty = re.sub(r"^#{1,6}[ \t]+", "", empty)
    if not empty:
        return False
    env = _CHOICES.fullmatch(empty)
    if env:
        items = _ITEM.split(env[1])
        return len(items) == 5 and not any(item.strip() for item in items)
    return (
        not _LETTER.sub("", empty).strip()
        and "".join("".join(m.groups("")) for m in _LETTER.finditer(empty)) == _LETTERS
    )


def _target(part, paths, text):
    """Recognise a single figure, an empty A–D row, or four slots with one combined crop."""
    if part.field != "content":
        return None
    raw = part.text
    pictures = list(_PICTURE.finditer(raw))
    if not pictures:
        return None
    # A separate stem diagram can precede the option group. Only inspect
    # the final image or the full four-slot suffix, never a stem image by itself.
    last = pictures[-1].start()
    starts = [last]
    # A group may be before the letters, after them, or in an option slot.
    for match in re.finditer(r"\\begin\{choices\}|(?<!\S)(?:[（(]\s*A\s*[）)]|A[.．、:：)）\s])", raw):
        if len(raw) - 4096 <= match.start() < last:
            starts.append(match.start())
    if len(starts) > 8:
        return None
    for start in sorted(starts):
        before, tail = raw[:start], raw[start:].rstrip()
        if (
            not re.sub(r"<!-- MATHBANK_PDF_PAGE:\d+ -->", "", before).strip()
            or len(tail) > 4096
            or _SUSPICIOUS.search(before)
            or re.search(r"(?m)^[ \t]*(?:[（(][A-D][）)]|[A-D][.．、])", before)
        ):
            continue
        only = _PICTURE.fullmatch(tail)
        if only and len(pictures) > 1:
            continue
        if not only and not _label_only(tail):
            continue
        current = list(_PICTURE.finditer(tail))
        if len(current) not in (1, 4):
            continue
        refs = [m[1] for m in current]
        if any(ref not in paths or text.count(ref) != 1 for ref in refs):
            continue
        figures = tuple(paths[ref] for ref in refs)
        if any(f.get("bbox") != figures[0].get("bbox") for f in figures[1:]):
            continue  # Four independently bound crops already have their own evidence.
        slots = _SLOT.findall(tail)
        if (
            len(set(refs)) != len(refs)
            or len(set(slots)) != len(slots)
            or len(slots) + len(refs) not in (1, 4, 5)
        ):
            continue
        if slots or len(refs) > 1:
            # No orphan slot, second image or extra content in any of the four cells.
            env = _CHOICES.search(tail)
            cells = (
                _ITEM.split(env[1])[1:]
                if env
                else re.split(r"(?:[（(]\s*[A-D]\s*[）)]|[A-D][.．、:：)）])", tail)[1:]
            )
            if len(cells) != 4 or any(
                not (_PICTURE.fullmatch(v.strip()) or _SLOT.fullmatch(v.strip())) for v in cells
            ):
                continue
        offset = part.source_start + start
        return _Target(offset, offset + len(tail), figures, not only, part.number)
    return None


def _caption_row(page, clip):
    """Get the closest physical label row. Stop at intervening prose or another question."""
    below = []
    for word in page.get_text("words"):
        rect = _display_rect(page, word[:4])
        if rect is None:
            continue
        x = (rect.x0 + rect.x1) / 2
        if clip.x0 <= x <= clip.x1 and clip.y1 - 1 <= rect.y0 <= clip.y1 + min(
            clip.height, page.rect.height * 0.10
        ):
            below.append((rect, word[4]))
    if not below:
        return None
    first = min(below, key=lambda entry: entry[0].y0)[0]
    row = sorted([(r, value) for r, value in below if r.y0 < first.y1], key=lambda pair: pair[0].x0)
    if len(row) != 4 or not all(_LETTER.fullmatch(value) for _, value in row):
        return None
    return "".join(_LETTER.fullmatch(value).group(0).strip("（()）.．、:： ") for _, value in row), [
        (r.x0 + r.x1) / 2 for r, _ in row
    ]


def _standalone_heading(page, text, target):
    """Normalise a standalone bracketed serial only with the original printed heading."""
    if len(page.parent) != 1 or target.number is not None or text[target.end :].strip():
        return None
    stem = text[: target.start]
    heading = re.match(
        r"^\s*(?:<!-- MATHBANK_PDF_PAGE:1 -->\s*)?([（(]([1-9]\d{0,2})[）)])([\u3400-\u9fff，,、]{5,})",
        stem,
    )
    if not heading or re.search(r"(?m)^\s*(?:[（(]\d+[）)]|\d+[．.、])", stem[heading.end() :]):
        return None
    if not page.get_text().lstrip().startswith(heading[1] + heading[3][:5]):
        return None
    return heading


def _regions(page, target):
    import pymupdf as fitz

    parent = target.figures[0]
    clip, px, scale = render_figure_region(page, parent["bbox"])
    row = _caption_row(page, clip)
    if row and row[0] != _LETTERS:
        return "shared", []
    external = target.external or bool(row)
    image = Image.frombytes("RGB", (px.width, px.height), px.samples)
    detected = find_choice_panels(image, external=external)
    if not detected or not detected[1]:
        return ("shared", []) if external or detected else None
    method, boxes = detected
    if row and any(not px.x + l < x * scale < px.x + r for (l, _, r, _), x in zip(boxes, row[1])):
        return "shared", []
    children = []
    for l, t, r, b in boxes:
        # get_pixmap rounds its device rectangle outwards. Use its actual
        # origin, then intersect with the exact parent to avoid adding ink.
        box = (
            fitz.Rect((px.x + l) / scale, (px.y + t) / scale, (px.x + r) / scale, (px.y + b) / scale) & clip
        )
        children.append(list(_validated_bbox(_normalized(box, page.rect))))
    return method, children


def _record_review(layout, state, target):
    message = "图片选项的分界或标号不明确，已保留原图，请对照原页核对。"
    # A local abstention is an advisory, not an extra paid verification
    # candidate. Preserve any pre-existing visual or source warning verbatim.
    report = layout.setdefault("diagnostics", {})
    note = f"第 {state['page_index'] + 1} 页：{message}"
    if note not in report.setdefault("notes", []):
        report["notes"].append(note)
    state.setdefault("unsplit_picture_choices", []).append([item["id"] for item in target.figures])


def _apply(layout, state, target, method, boxes, urls):
    parent = target.figures[0]
    ids = [f["id"] for f in target.figures]
    reasons = list(dict.fromkeys(r for f in target.figures for r in f.get("review_reasons", [])))
    children = [
        {
            "id": parent["id"] + "-" + letter,
            "page_index": state["page_index"],
            "bbox": box,
            "image_path": url,
            "kind": "picture_choice",
            "option": letter,
            "attached": True,
            "parent_figure_ids": ids,
            "review_reasons": list(reasons),
            "review_required": any(f.get("review_required") for f in target.figures),
        }
        for letter, box, url in zip(_LETTERS, boxes, urls)
    ]
    output = []
    for f in state["figures"]:
        if f["id"] == parent["id"]:
            output.extend(children)
        elif f["id"] not in ids:
            output.append(f)
    state["figures"] = output
    for issue in layout.get("issues", []):
        if issue["page_index"] == state["page_index"] and set(ids).intersection(
            issue.get("figure_ids", [])
        ):
            issue["figure_ids"] = [fid for fid in issue["figure_ids"] if fid not in ids] + [
                c["id"] for c in children
            ]
    # Parent crops remain task-owned evidence. Never transfer a parent's
    # independent visual verification receipt to a new, smaller crop.
    state.setdefault("picture_choice_groups", []).append(
        {
            "question_number": target.number,
            "method": method,
            "parents": list(target.figures),
            "child_ids": [c["id"] for c in children],
        }
    )
    report = layout.setdefault("diagnostics", {})
    report["picture_choice_groups"] = report.get("picture_choice_groups", 0) + 1
    for key in ("figures_extracted", "figures_attached"):
        report[key] = report.get(key, len(ids)) + 4 - len(ids)
    report.setdefault("notes", []).append(
        f"第 {state['page_index'] + 1} 页：已从原页分离 A–D 四个图片选项。"
    )
    return "\\begin{choices}\n" + "\n".join(r"\item ![插图](" + u + ")" for u in urls) + "\n\\end{choices}"


def split_picture_choices(layout, document, *, crop, check_cancelled):
    """Atomically replace only a proven option group. All crops use the caller's asset lifecycle."""
    attempts = 0
    path_counts = Counter(f.get("image_path") for page in layout["pages"] for f in page.get("figures", []))
    for local, state in enumerate(layout["pages"]):
        text = layout["page_texts"][local]
        index = state["page_index"]
        if not text or len(text) > 50000 or not state.get("figures") or "![插图](" not in text:
            continue
        check_cancelled()
        paths = {
            f["image_path"]: f
            for f in state["figures"]
            if f.get("attached")
            and f.get("image_path")
            and f.get("page_index") == index
            and f.get("bbox")
            and not f.get("kind")
            and not f.get("isolated_form")
            and path_counts[f["image_path"]] == 1
        }
        if not paths:
            continue
        literal = markdown_literal_ranges(text)
        spans = {url for _, _, url in image_reference_spans(text)}
        edits = []
        for part in _source_parts(text, [], excluded_literal_ranges=literal):
            target = _target(part, paths, text)
            if (
                not target
                or any(f["image_path"] not in spans for f in target.figures)
                or any(
                    a < target.end and b > target.start and not _PICTURE.fullmatch(text[a:b])
                    for a, b in literal
                )
            ):
                continue
            check_cancelled()
            attempts += 1
            if attempts > 80 or len(state["figures"]) + 4 - len(target.figures) > MAX_FIGURES_PER_PAGE:
                if target.external:
                    _record_review(layout, state, target)
                continue
            try:
                page = document[index]
                regions = _regions(page, target)
                if not regions:
                    continue
                method, boxes = regions
                if not boxes:
                    _record_review(layout, state, target)
                    continue
                heading = _standalone_heading(page, text, target) if not edits else None
                urls = []
                for letter, box in zip(_LETTERS, boxes):
                    check_cancelled()
                    urls.append(crop(page, box, target.figures[0]["id"] + "-" + letter))
                if (
                    len(set(urls)) != 4
                    or any(not isinstance(u, str) or not _PICTURE.fullmatch(f"![插图]({u})") for u in urls)
                    or set(urls).intersection(path_counts)
                ):
                    raise ValueError("Incomplete picture choice set")
            except TaskCancelled:
                raise
            except (ValueError, TypeError, KeyError, IndexError, RuntimeError, OverflowError, OSError):
                _record_review(layout, state, target)
                continue
            check_cancelled()
            path_counts.update(urls)
            replacement = _apply(layout, state, target, method, boxes, urls)
            if heading:
                group = state["picture_choice_groups"][-1]
                group.update(question_number=int(heading[2]), printed_heading=heading[1])
                edits.append((heading.start(1), heading.end(1), heading[2] + ". "))
            edits.append((target.start, target.end, replacement))
        if edits:
            state["before_picture_choices"] = text
        for start, end, value in reversed(edits):
            text = text[:start] + value + text[end:]
        layout["page_texts"][local] = text
