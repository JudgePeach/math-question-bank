"""Local checks before and after the ordinary PDF original-page referee.

A successful comparison to a transcript is not verification against the PDF.
Layout concerns stay open even when a separate textual defect is repaired.
"""
from __future__ import annotations

import re

from .import_integrity import STRUCTURE_REASON
from .import_formula_review import FORMULA_REASON, has_formula_gap
from .pdf_fidelity import _choices

ANSWER_POSITION = "原版答案文字或公式位置与原文未能完整对应，请对照原文核对。"
_TAGS = re.compile(r"(?m)^【标注】[ \t]*【知识点】[\u3400-\u9fff、；，（）()与及 ]{2,250}\s*\Z")


def _labelled_match(source, answer):
    tag = _TAGS.search(source)
    if not tag or not answer or not answer.startswith("【答案】"):
        return False
    body = source[:tag.start()].strip()
    return (body == answer and body.count("【答案】") == body.count("【解析】") == 1
            and "【标注】" not in body and not has_formula_gap(body))


def plan_card_checks(questions, diagnostics, fields):
    """Only an exact, unique source pair can retire a stale wording notice."""
    matched = []
    for i, q in enumerate(questions):
        stem = fields.get((i, "content"))
        answer = fields.get((i, "answer_markdown"))
        if not stem or not answer or stem.number != answer.number:
            continue
        if not _labelled_match(answer.text, q.get("answer_markdown")):
            continue
        matched.append(stem.number)
        review = q.get("source_review") or {}
        reasons = review.get("reasons", [])
        if ANSWER_POSITION in reasons and not review.get("verified_by"):
            review["reasons"] = [r for r in reasons if r != ANSWER_POSITION]
            review["required"] = bool(review["reasons"])
    if matched:
        diagnostics["pdf_labelled_answers_matched"] = sorted(matched)


def pending_layout(index, question, diagnostics, reviewable):
    """Only independent, source-bound text damage can coexist with a layout note."""
    review = question.get("source_review") or {}
    reasons = review.get("reasons")
    if not isinstance(reasons, list) or not all(isinstance(r, str) for r in reasons):
        return False
    if STRUCTURE_REASON not in reasons and not (
            FORMULA_REASON in reasons and review.get("formula_focus")
            and any(has_formula_gap(question.get(k)) for k in ("content", "answer_markdown"))):
        return False
    issues = set()
    for issue in diagnostics.get("unmatched_source", []):
        page = issue.get("page_index")
        if (type(page) is int and page >= 0 and issue.get("scope") in {"possible_questions", "question"}
                and any(a.get("question_index") == index for a in issue.get("affected_questions", []))):
            issues.add(f"PDF 第 {page+1} 页：{issue['reason']}")
    return bool(issues.intersection(reasons)) and reviewable([r for r in reasons if r not in issues])


def prioritize(questions, required):
    """Put concrete gaps before generic wording differences within the original caps."""
    def rank(i):
        review = questions[i]["source_review"]
        reasons = review.get("reasons")
        if review.get("formula_focus") or isinstance(reasons, list) and STRUCTURE_REASON in reasons:
            return 0
        return 1
    return sorted(required, key=rank)


def retain_layout_reviews(questions, diagnostics):
    # Revalidate quotes and protected source fields before splitting the verdict.
    report = diagnostics.get("pdf_source_verification", {})
    indices = [entry["question_index"] for entry in report.get("items", [])
               if entry.get("layout_review_pending") and entry.get("decision") == "equivalent"]
    for i in indices:
        q = questions[i]
        review = q.get("source_review") or {}
        if review.get("verified_by") != "vision":
            continue
        verification = review.pop("verification")
        review.pop("verified_by")
        review.update(required=True, verification_attempt=verification, layout_review_pending=True)
        report["confirmed"] = max(0, report["confirmed"]-1)
        report["pending"] += 1
        report["layout_pending"] = report.get("layout_pending", 0)+1
        if review.get("repair", {}).get("status") == "confirmed":
            report["repaired"] = max(0, report.get("repaired", 0)-1)
            report["text_repaired"] = report.get("text_repaired", 0)+1


def option_detail(page, candidates):
    """One printed, unambiguous A-D row. Evidence only, never a text source."""
    import pymupdf

    if page.rotation or page.first_annot or page.first_widget:
        return None
    focused = [c for c in candidates if c.get("formula_focus") and page.number+1 in c["source_pages"]]
    if len(focused) != 1:
        return None
    item = focused[0]
    if (item["source_pages"] != [page.number+1] or not item.get("source_number")
            or item["formula_focus"].get("fields") != ["content"]
            or item["formula_focus"].get("source_fields") != ["content"]):
        return None
    output = item.get("output", "")
    slots = _choices(output)
    if not slots or sum(has_formula_gap(output[a:b]) for a, b in slots) != 1:
        return None
    words = page.get_text("words", flags=0)
    if len(words) > 4000:
        return None
    labels = sorted((w for w in words if re.fullmatch(r"[A-D][.．、]", w[4])), key=lambda w: w[0])
    if ([w[4][0] for w in labels] != list("ABCD") or len({w[5] for w in labels}) != 1
            or max(w[1] for w in labels) - min(w[1] for w in labels) > 2):
        return None
    first = labels[0]
    height = first[3] - first[1]
    pitch = (labels[-1][0] - first[0]) / 3
    if (not 5 <= height <= 32 or pitch < 4 * height
            or any(abs(b[0]-a[0]-pitch) > .15*pitch for a, b in zip(labels, labels[1:]))):
        return None
    heads = [w for w in words if re.fullmatch(r"[1-9]\d{0,2}[.．、]", w[4]) and w[0] <= first[0]+height]
    same = [w for w in heads if int(w[4][:-1]) == item["source_number"]]
    if (len(same) != 1 or not height < first[1]-same[0][1] < 20*height
            or any(same[0][1] < w[1] < first[1] for w in heads)):
        return None
    clip = pymupdf.Rect(first[0]-height, first[1]-height, labels[-1][0]+pitch, first[3]+height)
    if not page.rect.contains(clip):
        return None
    return clip
