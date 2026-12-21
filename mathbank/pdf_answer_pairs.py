"""Check a compact answer key and separately numbered solutions against PDF cards.

The two passages have independent offsets. Never concatenate them into a
fictional contiguous source match or infer an answer from card order.
"""
from __future__ import annotations

from collections import Counter
import re

from .content_locks import _source_parts, markdown_literal_ranges
from .import_formula_review import has_formula_gap
from .pdf_source_verify import _source_baseline
from .source_metadata import _atomic_ranges

_KEY = re.compile(r"(?m)^[ \t]*(?:#{1,4}[ \t]*)?(?:参考答案(?:与解析)?|答案与解析)[ \t]*$")
_SOLUTIONS = re.compile(r"(?m)^[ \t]*(?:#{1,4}[ \t]*)?(?:选择题[与及和]填空题|客观题)(?:简析|解析|详解)[ \t]*$")
_SECTION = re.compile(r"[一二三四五六七八九十]+[、.．](单项选择题|单选题|选择题|多项选择题|多选题|填空题)"
                      r"(?:[（(](?:共\d{1,3}小题[，,]?)?(?:每小题\d{1,2}分[，,]?)?共\d{1,3}分[）)])?")
_CELL = re.compile(r"([1-9]\d{0,2})[.．、][ \t]*([A-D]{1,4}|\$[^$\n]{1,240}\$)(?=\s|$)")
_HEAD = re.compile(r"([1-9]\d{0,2})[.．、][ \t]*")
_MATCH_NOTES = {
    "无法在原文中唯一定位对应答案，需核对答案是否来自原卷。",
    "原版答案文字或公式位置与原文未能完整对应，请对照原文核对。",
}


def _read_key(source, start, end):
    rows, cells = [], {}
    kind = None
    for line in re.compile(r"(?m)^[^\n]+").finditer(source, start, end):
        compact = "".join(line[0].split())
        if not compact or not rows and not kind and compact in {"（供教师阅卷使用）", "(供教师阅卷使用)"}:
            continue
        section = _SECTION.fullmatch(compact)
        if section:
            if kind:
                return None
            kind = section[1]
            continue
        if not kind:
            return None
        row, cursor = [], 0
        for m in _CELL.finditer(line[0]):
            number, value = int(m[1]), m[2]
            if number != len(cells)+1 or line[0][cursor:m.start()].strip():
                return None
            if kind == "填空题":
                if not value.startswith("$") or has_formula_gap(value):
                    return None
                category = "fill_in_blank"
            else:
                multi = kind in {"多项选择题", "多选题"}
                if value.startswith("$") or len(set(value)) != len(value) or (not multi and len(value) != 1):
                    return None
                category = "multi_choice" if multi else "single_choice"
            cells[number] = (value, category, line.start()+m.start(2))
            cursor = m.end()
            row.append(number)
        if len(row) < 2 or line[0][cursor:].strip():
            return None
        rows.append(row)
        kind = None
    if not kind and 2 <= len(rows) <= 8 and len(cells) <= 120:
        return rows, cells


def _solution(part, ranges):
    head = _HEAD.match(part.text)
    if not head or int(head[1]) != part.number:
        return None
    body = part.text[head.end():].strip()
    # Accept only a physical page counter followed by a repeated running
    # heading on the next page. Never strip free prose from a solution.
    for (page, _, stop, _), (following, start, _, text) in zip(ranges, ranges[1:]):
        if not part.source_start < stop < part.source_end or following != page+1:
            continue
        title = text.strip().split("\n", 1)[0]
        if (not re.fullmatch(r"20\d\d年[\u3400-\u9fff]{2,24}考试[（(][\u3400-\u9fffⅠⅡⅢIV123]{1,20}[）)]", title)
                or sum(t.strip().startswith(title+"\n") for _, _, _, t in ranges) < 2
                or text[:part.source_end-start].strip() != title):
            return None
        before = part.text[head.end():stop-part.source_start].rstrip()
        footer = re.search(rf"(?m)^数学(?:[（(](?:模拟卷|试卷)[）)])?[ \t　]*第\s*{page}\s*页\s*共\s*{len(ranges)}\s*页$", before)
        if not footer:
            return None
        body = before[:footer.start()].strip()
    if (len(body) < 8 or len(body) > 4000 or "![" in body or "插图待补" in body
            or has_formula_gap(body) or _atomic_ranges(body)[1]):
        return None
    offset = part.source_start + part.text.index(body, head.end())
    return body, offset


def check_answer_pairs(questions, source, diagnostics, source_pages, page_numbers):
    """Only a complete, explicit key plus a second roster can bind two passages."""
    if not source_pages or not source or len(source) > 150000 or not _SOLUTIONS.search(source):
        return
    keys, solutions = list(_KEY.finditer(source)), list(_SOLUTIONS.finditer(source))
    if len(keys) != 1 or len(solutions) != 1 or not 0 < solutions[0].start()-keys[0].end() <= 10000:
        return
    try:
        baseline = _source_baseline(source_pages, page_numbers)
    except ValueError:
        return
    if source != baseline["markdown"] or markdown_literal_ranges(source, include_links=False):
        return
    key, heading = keys[0], solutions[0]
    parsed = _read_key(source, key.end(), heading.start())
    if not parsed:
        return
    rows, cells = parsed
    protected, errors = _atomic_ranges(source)
    if errors or any(a <= key.start() < b or a <= heading.start() < b for a, b in protected):
        return
    parts = _source_parts(source, [])
    answers = [p for p in parts if p.field == "answer_markdown"]
    summaries = [p for p in answers if key.end() <= p.source_start < heading.start()]
    details = [p for p in answers if p.source_start >= heading.end() and p.number in cells]
    if (len(answers) > 500 or [p.number for p in summaries] != [r[0] for r in rows]
            or [p.number for p in details] != list(cells)
            or any(p.source_start < key.start() for p in answers)
            or any(p.owner is not None for p in details)):
        return
    stems = [p for p in parts if p.field == "content" and p.number in cells]
    if [p.number for p in stems] != list(cells):
        return
    matches = [m for m in diagnostics.get("source_matches", []) if m["field"] == "content"]
    counts = Counter(m["question_index"] for m in matches)
    pairs, covered, conflicts = [], set(), []
    for stem, part in zip(stems, details):
        n = part.number
        candidates = [m for m in matches if m["source_number"] == n]
        if len(candidates) != 1:
            continue
        m = candidates[0]
        i = m["question_index"]
        if (counts[i] != 1 or not 0 <= i < len(questions) or m["source_start"] != stem.source_start
                or m["source_end"] != stem.source_end or m["source_excerpt"] != stem.text):
            continue
        q = questions[i]
        value, kind, pos = cells[n]
        detail = _solution(part, baseline["ranges"])
        if not detail or q.get("question_type") != kind:
            continue
        body, offset = detail
        answer = (q.get("answer_markdown") or "").strip()
        first, _, rest = answer.partition("\n")
        conclusion = re.search(r"选\s*([A-D]{1,4})[。．.]?$", body)
        disagreement = conclusion and conclusion[1] != value
        repaired = False
        # Recovery requires a literal printed explanation, a matching printed
        # conclusion, and the entire original stem. Never replace a conflicting answer.
        if (answer == body and conclusion and not disagreement and kind != "fill_in_blank"
                and _HEAD.sub("", stem.text, count=1).strip() == q.get("content", "").strip()
                and not q.get("source_review", {}).get("verified_by")):
            q["answer_markdown"] = value+"\n\n"+body
            first, rest, repaired = value, body, True
        if disagreement or first.strip() != value or rest.strip() != body:
            conflicts.append(n)
            review = q.setdefault("source_review", {})
            review["required"] = True
            note = "答案表、逐题简析与题卡未能逐字对应，请核对答案和题号。"
            if note not in review.setdefault("reasons", []):
                review["reasons"].append(note)
            continue
        pairs.append({"source_number": n, "question_index": i, "key_range": [pos, pos+len(value)],
                      "solution_range": [offset, offset+len(body)], "prefix_restored": repaired})
        covered.add(part.text)
        review = q.get("source_review", {})
        reasons = review.get("reasons", [])
        if _MATCH_NOTES.intersection(reasons):
            review["reasons"] = [reason for reason in reasons if reason not in _MATCH_NOTES]
            review["required"] = bool(review["reasons"])
    if not pairs and not conflicts:
        return
    confirmed = {p["source_number"] for p in pairs}
    covered.update(part.text for part, row in zip(summaries, rows) if confirmed.issuperset(row))
    diagnostics["pdf_answer_pairs"] = {"pairs": pairs, "conflicts": conflicts, "key_count": len(cells)}
    diagnostics["unmatched_source"] = [
        item for item in diagnostics.get("unmatched_source", [])
        if item.get("reason") != "这段原版答案未匹配到拆分题目，请人工核对。"
        or item.get("source_excerpt") not in covered
    ]
    # Keep the raw reconciliation counters separately from the paired view.
    initial = diagnostics.get("warnings", [])
    stale = [w for w in initial if re.fullmatch(
        r"\d+ (?:段原文未匹配到拆分结果，请核对是否遗漏。|道题需要对照原文核对，已保留拆分结果。)", w)]
    if stale:
        diagnostics["pdf_answer_pairs"]["initial_warnings"] = stale
        diagnostics["warnings"] = [w for w in initial if w not in stale]
