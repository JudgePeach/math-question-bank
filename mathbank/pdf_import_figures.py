"""Check only suspect crops in the active PDF import, before splitting.

Figure placement is owned by the original page text and slot. Vision sees
the original page, the exact slot context and the actual proposed crop. A
replacement URL is issued locally and can never be chosen by the model.
"""
from __future__ import annotations

from copy import deepcopy
import hashlib
import os
from pathlib import Path
import re

from .ai_providers import resolve_ocr_provider
from .asset_security import resolve_upload_asset
from .pdf_figure_review import MAX_CALLS, MAX_FIGURES_PER_PAGE, review_pdf_figures
from .pdf_figures import describe_figure_slots, clear_resolved_figure_placeholders
from .pdf_layout import _anchor_positions, apply_figure_anchors, crop_pdf_figure
from .pdf_raster_guard import _intersection, propose_line_crop, propose_isolated_diagram
from .task_manager import TaskCancelled


def restore_solution_slots(parsed, page_info):
    """Propose missing OCR placeholders only for physically anchored solution figures.

    A proposal never clears review. The ordinary layout validator must accept
    every field and each crop needs the independent page-and-position check.
    """
    if (not isinstance(parsed, dict) or parsed.get("page_complete") is not True
            or parsed.get("warnings") != [] or page_info.get("warnings") or page_info.get("full_page_image")):
        return parsed
    text, figures = parsed.get("markdown"), parsed.get("figures")
    if (not isinstance(text, str) or len(text) > 30000 or "插图待补" in text
            or not isinstance(figures, list) or not 1 <= len(figures) <= 4
            or re.search(r"choices|\\(?:question|item)\b|(?m:^\s*\d{1,3}[.．、](?!\d))", text)):
        return parsed
    from .source_metadata import _atomic_ranges, _protected_ranges
    from .pdf_layout import normalize_model_bbox
    header = re.compile(r"[(（](\d{1,3})[）)][（(]本小?题(\d{1,3})分[）)]")
    blocks = page_info.get("text_blocks", [])
    titles = [(m.groups(), b["bbox"][3]) for b in blocks
              if (m := header.fullmatch(re.sub(r"\s+", "", b["text"])))]
    lines = text.splitlines(keepends=True)
    heads = [(i, m.groups()) for i, line in enumerate(lines)
             if (m := header.fullmatch(re.sub(r"\s+", "", line)))]
    if (len(titles) != 1 or len(heads) != 1 or titles[0][0] != heads[0][1]
            or not re.match(r"\s*(?:\*\*)?解[：:]", "".join(lines[heads[0][0]+1:]))):
        return parsed
    atomic, errors = _atomic_ranges(text)
    if errors:
        return parsed
    protected = atomic + _protected_ranges(text)
    candidates = {c["id"]: c for c in page_info.get("candidates", [])}
    anchors = {}
    pos = 0
    for i, line in enumerate(lines):
        key = re.sub(r"[^\u3400-\u9fff]", "", line)
        if (i > heads[0][0] and len(key) >= 5 and not any(
                a <= pos < b or a < pos + len(line) < b for a, b in protected)):
            anchors.setdefault(key, []).append(i)
        pos += len(line)
    proposals = []
    last_bottom, last_line = titles[0][1], heads[0][0]
    for index, figure in enumerate(figures, 1):
        if (not isinstance(figure, dict) or figure.get("slot") != f"图{index}"
                or figure.get("review_required") is not False or figure.get("review_reason") != ""):
            return parsed
        ids = figure.get("candidate_ids")
        if not isinstance(ids, list) or len(ids) != 1 or not isinstance(ids[0], str):
            return parsed
        target = candidates.get(ids[0])
        if not target or target["type"] != "vector":
            return parsed
        try:
            a,b,c,d = target["bbox"]
            x,y,z,w = normalize_model_bbox(figure.get("bbox"))
            overlap = max(0, min(c,z)-max(a,x))*max(0, min(d,w)-max(b,y))
            if (min(b,y) <= last_bottom or min(c-a,d-b) < 40 or overlap < .7*max((c-a)*(d-b),(z-x)*(w-y))):
                return parsed
        except (TypeError, ValueError, OverflowError):
            return parsed
        # The same complete Chinese text must occur once in each account,
        # alongside the drawing, without a competing neighbouring paragraph.
        matches = []
        for block in blocks:
            left,top,right,bottom = block["bbox"]
            key = re.sub(r"[^\u3400-\u9fff]", "", block["text"])
            if (b <= (top+bottom)/2 <= d and (right < a or left > c)
                    and len(anchors.get(key, ())) == 1):
                matches.append(anchors[key][0])
        if not matches or min(matches) <= last_line:
            return parsed
        last_line = min(matches)
        last_bottom = max(w, d)
        lines[last_line] = lines[last_line].rstrip("\r\n") + f"\n\n[插图待补: 图{index}]\n"
        proposals.append(dict(figure, review_required=True, review_reason="原转录缺少图位，请核对解答中的图与原文位置。"))
    return dict(parsed, markdown="".join(lines), figures=proposals)


def _render_text(source, figures):
    anchored = apply_figure_anchors(source, figures)
    if len(anchored["attached"]) != len(figures):
        return None
    return clear_resolved_figure_placeholders(anchored["markdown"], figures)


def _slot_context(source, slot):
    return (source[max(0, slot["start"] - 1100):slot["start"]]
            + "【此处应为本幅配图】" + source[slot["end"]:slot["end"] + 420])


def _review_slots(page, source):
    """Issued OCR slots or exact native text anchors. Never infer an owner
    from the nearest heading or assign a missing image by file order.
    """
    figures = page["figures"]
    slots = {s["id"]: s for s in describe_figure_slots(source, page["page_index"])}
    owners = {}
    if len(slots) > MAX_FIGURES_PER_PAGE or len(figures) > MAX_FIGURES_PER_PAGE:
        return {}, {}
    native = not slots and page.get("source") == "native"
    for fig in figures:
        if not fig.get("attached"):
            return {}, {}
        sid = fig.get("slot_id")
        if native and not sid:
            positions = _anchor_positions(source, fig.get("anchor_before", ""), fig.get("anchor_after", ""))
            if len(positions) != 1 or any(p["start"] == positions[0] for p in slots.values()):
                return {}, {}
            # This is a request identity only. It never becomes an OCR slot
            # or authorizes the page's metadata-only source certificate.
            sid = "native:" + fig["id"]
            slots[sid] = {"start": positions[0], "end": positions[0]}
        if sid not in slots or sid in owners:
            return {}, {}
        owners[sid] = fig
    return slots, owners


def _refresh_issues(layout, changed):
    # Retire only warnings attached exclusively to a verified figure.
    # A page-wide coverage warning or an unrelated slot can never be cleared.
    report = layout["diagnostics"]
    retained = []
    for issue in layout.get("issues", []):
        page = changed.get(issue["page_index"])
        if page is not None:
            if not page["warnings"]:
                continue
            issue["reason"] = "；".join(page["warnings"])
            issue["figure_ids"] = [f["id"] for f in page["figures"]
                                   if f.get("review_reasons") or not f.get("attached")]
        retained.append(issue)
    layout["issues"] = retained
    for index, page in changed.items():
        if not page["warnings"] or any(x["page_index"] == index for x in retained):
            continue
        layout["issues"].append({"page_index": index, "reason": "；".join(page["warnings"]),
            "source_excerpt": layout["page_texts"][layout["pages"].index(page)],
            "figure_ids": [f["id"] for f in page["figures"] if f.get("review_reasons")],
            "page_wide": False})
    report["warnings"] = [f"第 {p['page_index'] + 1} 页：{w}" for p in layout["pages"] for w in p.get("warnings", [])]
    report["review_pages"] = sum(bool(p.get("warnings")) for p in layout["pages"])
    report["figures_attached"] = sum(bool(f.get("attached")) for p in layout["pages"] for f in p["figures"])
    report["figures_extracted"] = sum(len(p["figures"]) for p in layout["pages"])


def review_suspect_crops(layout, source_texts, page_images, *, document, task_id, output_dir,
                         url_prefix, uploads_dir, semaphore, register_asset, check_cancelled,
                         progress, post):
    """Stage successful page replacements atomically. Leave failed crops visible."""
    stats = {"status": "no_candidates", "calls": 0, "verified": 0, "recropped": 0,
             "restored": 0, "pending": 0, "usage": {}, "items": []}
    layout["diagnostics"]["crop_review"] = stats
    if not (len(layout["pages"]) == len(source_texts) == len(page_images)):
        return
    pages, plans = [], {}
    root = Path(output_dir).resolve()

    def resolve(url):
        path = resolve_upload_asset(url, uploads_dir=uploads_dir, url_prefix=url_prefix,
                                    allowed_extensions={".png"})
        if (path.parent.resolve() != root or path.is_symlink()
                or not path.name.startswith((f"pdf_figure_{task_id}_", f"pdf_review_{task_id}_"))):
            raise ValueError("配图不是当前任务的临时资产。")
        return path

    def recrop(number, identifier, bbox):
        check_cancelled()
        page = document[number - 1]
        path = crop_pdf_figure(page, bbox, root, url_prefix + "/tmp",
            f"pdf_review_{task_id}_{identifier}", detail=True)
        register_asset(path)
        return {"image_path": path, "crop_path": str(resolve(path))}

    try:
        for local, (page, source) in enumerate(zip(layout["pages"], source_texts)):
            check_cancelled()
            index = page["page_index"]
            if page["status"] != "checked" or not source or len(pages) >= MAX_CALLS:
                continue
            slots, original = _review_slots(page, source)
            figures = page["figures"]
            if not slots or _render_text(source, figures) != layout["page_texts"][local]:
                continue
            image = Path(page_images[local])
            if (image.parent.resolve() != root or image.name != f"pdf_page_{task_id}_{index}.png"
                    or image.is_symlink() or not image.is_file() or image.stat().st_size > 20*1024*1024):
                continue
            rows, changes, protected = [], {}, []
            for sid, slot in slots.items():
                fig = original.get(sid)
                if not fig:
                    # Only a server-issued, literal, unique placeholder may
                    # request localization without an existing crop.
                    fig = {"id": sid + "-missing", "page_index": index, "slot_id": sid, "bbox": None,
                           "candidate_ids": [], "anchor_before": source[:slot["end"]], "anchor_after": ""}
                proposal = None
                if fig.get("image_path") and fig.get("raster_guard"):
                    proposal = propose_line_crop(image, fig["bbox"])
                if (not proposal and fig.get("image_path") and fig.get("review_reasons")
                        and not fig.get("native_box") and not fig.get("raster_guard")
                        and fig.get("candidate_ids") and all("_vector_" in c for c in fig["candidate_ids"])):
                    proposal = propose_isolated_diagram(image, fig["bbox"])
                if not proposal and fig.get("image_path") and not (
                        fig.get("review_required") or fig.get("review_reasons")
                        or fig.get("isolated_form") or fig.get("vector_labels_extended")):
                    protected.append(fig["bbox"])
                    continue
                if proposal and any(other is not fig and _intersection(proposal["bbox"], other["bbox"])
                                    for other in figures):
                    proposal = None
                    if not fig.get("review_required") and not fig.get("review_reasons"):
                        protected.append(fig["bbox"])
                        continue
                identifier = fig["id"]
                crop = None
                box = fig["bbox"]
                if proposal:
                    box = proposal["bbox"]
                    crop = recrop(index + 1, identifier, box)
                elif fig.get("image_path"):
                    crop = {"crop_path": str(resolve(fig["image_path"])), "image_path": fig["image_path"]}
                rows.append({"id": identifier, "slot_id": sid, "bbox": box,
                             "context": _slot_context(source, slot), **(crop or {})})
                changes[identifier] = (deepcopy(fig), proposal, sid)
            if rows:
                plans[index] = (local, changes, deepcopy(page))
                pages.append({"page_number": index + 1, "page_index": index, "source_path": str(image),
                    "source_sha256": hashlib.sha256(image.read_bytes()).hexdigest(), "figures": rows,
                    "protected_boxes": protected})
        if not pages:
            return
        provider = resolve_ocr_provider(os.getenv("OCR_PREFER_ENGINE", "siliconflow"))
        progress(f"正在对照原页检查 {sum(len(p['figures']) for p in pages)} 幅配图的边界、标注和题号…")
        packet = review_pdf_figures(pages, provider=provider, post=post, recrop=recrop,
            semaphore=semaphore, check_cancelled=check_cancelled,
            progress=lambda s: stats.update(calls=s["calls"], usage=deepcopy(s["usage"])))
        stats.update({k: packet["summary"][k] for k in ("calls", "first_calls", "relocate_calls",
                                                       "recheck_calls", "usage")})
        receipts = {item["id"]: item for item in packet["figures"]}
        changed, updated_text = {}, {}
        for index, (local, changes, frozen) in plans.items():
            check_cancelled()
            if (layout["pages"][local] != frozen or
                    _render_text(source_texts[local], frozen["figures"]) != layout["page_texts"][local]):
                raise ValueError("原图位已变化。")
            page = deepcopy(frozen)
            figures = {f["id"]: f for f in page["figures"]}
            resolved = set()
            missing = sum(not item.get("image_path") for item, _, _ in changes.values())
            restored = 0
            for identifier, (original, proposal, sid) in changes.items():
                receipt = receipts.get(identifier, {})
                url = receipt.get("image_path")
                valid = (receipt.get("status") in {"accepted", "repaired"}
                         and receipt["page_number"] == index + 1 and receipt["slot_id"] == sid
                         and hashlib.sha256(resolve(url).read_bytes()).hexdigest() == receipt["crop_sha256"])
                if valid and any(f["id"] != identifier and _intersection(f["bbox"], receipt["bbox"])
                                 for f in figures.values()):
                    valid = False
                row = {"id": identifier, "slot_id": sid, "page_number": index + 1,
                       "status": "pending", "review": receipt.get("review", {})}
                stats["items"].append(row)
                if not valid:
                    stats["pending"] += 1
                    if proposal and not original.get("review_reasons"):
                        reason = "配图可能夹带正文或裁掉标注，高清候选未通过核验，已保留原框。"
                        figures[identifier].update(review_required=True, review_reasons=[reason])
                        page["warnings"].append(reason)
                    continue
                updated = deepcopy(original)
                updated.update(bbox=receipt["bbox"], image_path=url, attached=True, review_required=False,
                    review_reasons=[], review_reason="", crop_review={k: receipt[k] for k in (
                        "status", "source_sha256", "crop_sha256", "review")})
                if proposal:
                    updated["crop_review"]["local_proposal"] = proposal
                if original.get("image_path") != url:
                    updated["crop_review"]["previous_bbox"] = original.get("bbox")
                    updated.pop("isolated_form", None)
                    updated.pop("vector_candidate", None)
                    if original.get("native_box"):
                        updated.update(native_box=False, candidate_ids=[])
                figures[identifier] = updated
                text = _render_text(source_texts[local], list(figures.values()))
                if text is None or text.count(url) != 1:
                    if original.get("image_path"):
                        figures[identifier] = original
                    else:
                        del figures[identifier]
                    stats["pending"] += 1
                    continue
                resolved.update(original.get("review_reasons", []))
                status = ("restored" if not original.get("image_path") else
                          "recropped" if original["image_path"] != url else "verified")
                row.update(status=status, bbox=receipt["bbox"], sha256=receipt["crop_sha256"])
                stats[status] += 1
                restored += status == "restored"
            page["figures"] = list(figures.values())
            text = _render_text(source_texts[local], page["figures"])
            if text is None:
                raise ValueError("图位已变化。")
            still_pending = {w for f in page["figures"] for w in f.get("review_reasons", [])}
            if missing and restored == missing and not describe_figure_slots(text, index):
                resolved.add(f"待核对：{missing} 幅插图占位尚未绑定有效图框，已保留占位，请对照原页补图。")
            page["warnings"] = [w for w in page["warnings"] if w not in resolved or w in still_pending]
            changed[index] = page
            updated_text[index] = text
        check_cancelled()
        for index, page in changed.items():
            local = plans[index][0]
            layout["pages"][local] = page
            layout["page_texts"][local] = updated_text[index]
        _refresh_issues(layout, changed)
        stats["status"] = "partial" if stats["pending"] else "completed"
    except TaskCancelled:
        raise
    except Exception as exc:
        stats.update(status="unavailable", error_type=type(exc).__name__)


def group_repeated_margin_warning(layout, document, joint_results, check_cancelled):
    """Group a repeated margin raster only after checking every selected page."""
    warning = "原生位图被判为非配图，请对照本页确认没有遗漏图片。"
    pages = layout.get("pages", [])
    if not 4 <= len(pages) <= min(80, len(document)):
        return
    expected = None
    changed = {}
    start = pages[0].get("page_index")
    if type(start) is not int or start < 0 or start + len(pages) > len(document):
        return
    for index, state in enumerate(pages, start):
        check_cancelled()
        if (state.get("page_index") != index or state.get("status") != "checked"
                or state.get("warnings", []).count(warning) > 1):
            return
        candidates = [c for c in state.get("candidates", []) if c.get("type") == "raster"]
        if len(candidates) != 1:
            return
        item = candidates[0]
        left, top, right, bottom = item["bbox"]
        footer = (0 <= left < right <= 1000 and 925 <= top < bottom <= 1000
                  and (left >= 750 or right <= 250) and bottom-top <= 50)
        banner = left == top == 0 and right == 1000 and 0 < bottom <= 60
        if not footer and not banner:
            return
        ignored = joint_results.get(index, {}).get("layout", {}).get("ignored_candidates", [])
        if ((not banner or warning in state["warnings"])
                and not any(c["id"] == item["id"] and c["reason"] in {"decoration", "page_background"} for c in ignored)):
            return
        if any(item["id"] in f.get("candidate_ids", []) for f in state["figures"]):
            return
        try:
            page = document[index]
            if page.rotation or page.first_annot or page.first_widget:
                return
            images = page.get_images()
            if len(images) > 12:
                return
            matches = []
            for image in images:
                if not image[0] or image[2] > (4096 if banner else 512) or image[3] > 160:
                    continue
                box = page.get_image_bbox(image[7])
                if banner:
                    if (not box.is_valid or box.is_infinite or abs(box.x0) > 1 or abs(box.y0) > 1
                            or abs(box.x1-page.rect.width) > 1):
                        continue
                    box = box & page.rect
                bounds = [round(1000*v/size, 4) for v, size in zip(box, (page.rect.width, page.rect.height)*2)]
                if bounds == list(item["bbox"]):
                    matches.append((image[0], image[1], tuple(bounds)))
        except (ValueError, RuntimeError, OSError, OverflowError, ZeroDivisionError):
            return
        if len(matches) != 1 or expected is not None and matches[0] != expected:
            return
        expected = matches[0]
        if warning in state["warnings"]:
            changed[index] = state
    if len(changed) < 4:
        return
    issues = layout.get("issues", [])
    if any(issue.get("reason") != "；".join(changed[issue["page_index"]]["warnings"])
           for issue in issues if issue.get("page_index") in changed):
        return
    for state in changed.values():
        state["warnings"].remove(warning)
    # Recompute scope: the removed page-wide warning may have been
    # the only reason a local crop concern applied to neighbouring cards.
    for issue in issues:
        page = changed.get(issue.get("page_index"))
        if page and page["figures"] and all(f.get("attached") for f in page["figures"]):
            local = {w for f in page["figures"] for w in f.get("review_reasons", [])}
            if local and set(page["warnings"]) <= local:
                issue["page_wide"] = False
    position = "页顶横条" if banner else "页脚角落"
    layout["diagnostics"].setdefault("notes", []).append(
        f"第 {start+1} 至 {start+len(pages)} 页的{position}均引用同一幅图，已合并 {len(changed)} 页的重复提示，请对照原页核对。")
    _refresh_issues(layout, changed)
