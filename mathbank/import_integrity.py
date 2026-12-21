"""Source-bound, request-local checks shared by all document import workers.

Only omissions proven by exact, ordered witnesses are reversible. The final
pass never edits a body or promotes machine transcription to visual proof.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from hashlib import sha256
import json
import re

from .content_locks import _formulas, _NUMBER, _source_parts, markdown_literal_ranges
from .question_assets import image_reference_spans
from .question_duplicates import _split_choice_items

STRUCTURE_REASON = "选项或小问与原文的完整编号不对应，请对照原页核对。"
MISSING_FIGURE = "题干提到配图，但未找到题干中的图片，请检查选页范围和原图。"
MISSING_ANSWER = "原文有独立答案段，当前答案为空，请核对原解。"
STALE = "题文在原页核验后有变化，已保留旧记录，请重新对照原件。"
_PART = re.compile(r"(?m)^[ \t]*[（(]([1-9]|Ⅰ|Ⅱ|Ⅲ|Ⅳ|Ⅴ|I{1,3}|IV|V)[）)][ \t]*(?=\S)")
_ROMAN = dict(zip(("Ⅰ", "Ⅱ", "Ⅲ", "Ⅳ", "Ⅴ"), range(1, 6)))
_ROMAN.update(zip(("I", "II", "III", "IV", "V"), range(1, 6)))
_CHOICES = re.compile(r"\\begin\{choices\}(.*?)\\end\{choices\}", re.S)
_LABEL = re.compile(r"(?m)^[ \t]*(?:([A-H])[.．、]|[（(]([A-H])[）)])[ \t]*")
_FIGURE = re.compile(r"如[左右上下]?图(?:所示|[，,。.、：:（(\d\s]|$)|(?:见|参照)[左右上下]图|下图(?:所示|给出|表示|为)")
_UNSAFE = re.compile(r"插图待补|待核对|待复核|无法识别|\uFFFD|!\[|<|\\(?:includegraphics|verb|correct|begin\{(?:tikzpicture|tabular))|MBM_|MATHBANKGUARD|\[EXTRACTED_ORIGINAL\]")
_FIELDS = ("content", "answer_markdown")


def _parts(text):
    if not text or len(text) > 16000 or not _PART.search(text):
        return []
    literal = markdown_literal_ranges(text)
    protected = literal + [(f.start, f.end) for f in _formulas(text, literal_ranges=literal)]
    return [m for m in _PART.finditer(text)
            if not any(left <= m.start(1) < right for left, right in protected)]


def _number(match):
    return int(match[1]) if match[1].isdigit() else _ROMAN[match[1]]


def _units(text):
    """Only a single terminal choices list or consecutive, explicit subparts."""
    if not text or len(text) > 16000 or markdown_literal_ranges(text, include_links=False):
        return None
    if r"\begin{choices}" in text:
        if text.count(r"\begin{choices}") != 1 or text.count(r"\end{choices}") != 1:
            return None
        match = _CHOICES.search(text)
        if not match or text[match.end():].strip() or not match[1].lstrip().startswith(r"\item"):
            return None
        values = _split_choice_items(match[1], keep_empty=True)
        if not 1 <= len(values) <= 8:
            return None
        return "options", text[:match.start()].strip(), tuple(v.strip() for v in values)
    labels = list(_LABEL.finditer(text))
    if 2 <= len(labels) <= 8 and not any(x in text for x in (r"\begin{", r"\end{")):
        letters = [(m[1] or m[2]) for m in labels]
        formulas = _formulas(text)
        if (letters == sorted(set(letters)) and letters[-1] <= "D"
                and not any(f.start <= m.start() < f.end for f in formulas for m in labels)):
            bounds = [m.start() for m in labels] + [len(text)]
            values = tuple(text[m.end():bounds[i+1]].strip() for i, m in enumerate(labels))
            return "options", text[:bounds[0]].strip(), values
    parts = _parts(text)
    if not 1 <= len(parts) <= 9:
        return None
    starts = [m.start() for m in parts] + [len(text)]
    return "subparts", text[:starts[0]].strip(), tuple(text[a:b].strip() for a,b in zip(starts, starts[1:]))


def structural_gap(source, output):
    """Reject demonstrable loss. A different list style alone is inconclusive."""
    if not source or len(source) > 16000 or len(output) > 16000:
        return None
    expected = _units(source)
    if not expected:
        return None
    kind, prefix, units = expected
    actual = _units(output)
    if kind == "options":
        if len(units) != 4 or not all(units):
            return None
        if actual and actual[0] == kind:
            if len(actual[2]) != 4 or not all(actual[2]):
                return kind
        elif not re.search(r"(?m)^[ \t]*(?:[（(]?[A-D][）).．、]|\\choice\b)", output):
            return kind
    else:
        numbers = [_number(m) for m in _parts(source)]
        if len(numbers) < 2 or numbers != list(range(1, len(numbers)+1)):
            return None
        visible = [_number(m) for m in _parts(output)]
        if visible and visible != numbers:
            # The splitter can move subparts inline. Do not diagnose loss
            # if all literal headings still exist in order.
            flat = re.sub(r"(?<!\n)(?=[（(](?:[1-9]|[ⅠⅡⅢⅣⅤ]|I{1,3}|IV|V)[）)])", "\n", output)
            if [_number(m) for m in _parts(flat)] != numbers:
                return kind
        if not visible and output.strip() == _without_number(prefix):
            return kind
    return None


def _without_number(text):
    value = text.strip()
    head = _NUMBER.match(value)
    return value[head.end():].strip() if head else value


def _omitted_unit(original, current):
    """Restore one whole omitted unit. Never patch a changed unit by similarity."""
    if (not isinstance(current, str) or _UNSAFE.search(original) or _UNSAFE.search(current)
            or re.search(r"\\(?:input|include|write|openout|def|newcommand)\b", original)):
        return False
    before, after = _units(original), _units(current)
    if not before or not after or before[0] != after[0] or len(before[1]) < 8:
        return False
    units, kept = before[2], after[2]
    if len(units) != len(kept)+1 or not all(units) or not all(kept):
        return False
    if before[0] == "options":
        if (before[1] != after[1] or len(units) != 4 or original.count(r"\item") != 4
                or re.search(r"\\item\s*\[", original+current)):
            return False
        omitted = [i for i in range(4) if units[:i]+units[i+1:] == kept]
        if len(omitted) != 1:
            return False
        if current.count(r"\item") == 3:
            return True
        letters = "".join(m[1] or m[2] for m in _LABEL.finditer(current))
        return letters == "ABCD".replace("ABCD"[omitted[0]], "")
    # Reproduce the existing parser's paragraph formatting on a comparison
    # copy. Do not strip punctuation or whitespace inside arbitrary formulas.
    from .ai_json import normalize_subquestions_double_newlines
    starts = [m.start() for m in _parts(original)] + [len(original)]
    witnesses = 0
    for a, b in zip(starts, starts[1:]):
        residual = (original[:a]+original[b:]).strip()
        if residual == current.strip():
            witnesses += 1
        elif (normalize_subquestions_double_newlines(residual) == current.strip()
              and [f.formula for f in _formulas(residual)] == [f.formula for f in _formulas(current)]):
            witnesses += 1
    return witnesses == 1


def _mentions_missing_figure(content):
    if not _FIGURE.search(content) or any(image_reference_spans(content, local_only=False, tex_comments=False)):
        return False
    if any(t in content for t in (r"\begin{tikzpicture}", r"\includegraphics", "插图待补", "<svg")):
        return False
    literal = markdown_literal_ranges(content)
    protected = literal + [(f.start, f.end) for f in _formulas(content, literal_ranges=literal)]
    return any(not any(a <= m.start() < b for a, b in protected) for m in _FIGURE.finditer(content))


def _review(card, reason, excerpt=""):
    review = card.setdefault("source_review", {})
    review["required"] = True
    if reason not in review.setdefault("reasons", []):
        review["reasons"].append(reason)
    if excerpt and not review.get("source_excerpt"):
        review["source_excerpt"] = excerpt


@dataclass(frozen=True)
class FieldEvidence:
    number: int
    start: int
    end: int
    text: str


def _validated_fields(source, records, size):
    rows = []
    for m in records:
        if not isinstance(m, dict):
            continue
        i, field, n, a, b = (m.get(k) for k in ("question_index", "field", "source_number", "source_start", "source_end"))
        if (field not in _FIELDS or any(type(v) is not int for v in (i, n, a, b))
                or not 0 <= i < size or not 0 < n <= 999 or not 0 <= a < b <= len(source)
                or b-a > 16000 or source[a:b] != m.get("source_excerpt")):
            continue
        rows.append((i, field, FieldEvidence(n, a, b, source[a:b])))
    ids = Counter((i, f) for i, f, _ in rows)
    owners = Counter((f, r.number) for _, f, r in rows)
    ordered = sorted(rows, key=lambda row: row[2].start)
    fields = {}
    right = 0
    for j, (i, f, r) in enumerate(ordered):
        previous, right = right, max(right, r.end)
        if (ids[i, f] != 1 or owners[f, r.number] != 1 or r.start < previous
                or j+1 < len(ordered) and ordered[j+1][2].start < r.end):
            continue
        if f == "content":
            head = _NUMBER.match(r.text.lstrip())
            if not head or int(head[1] or head[2]) != r.number:
                continue
        fields[i, f] = r
    return fields


def _answer_permutation(fields, questions):
    """A complete cycle of unique *literal* solutions, never a likely answer.

    Detection may prompt review. Restoration still needs independently
    parsed owners, unchanged stems and a clean replay of every card.
    """
    from .source_metadata import _canonical_answer

    origins = {}
    for (i, field), answer in fields.items():
        stem = fields.get((i, "content"))
        if field != "answer_markdown" or not stem or stem.number != answer.number:
            continue
        value = _canonical_answer(answer.text)
        if len(value) >= 8 and len(value) <= 12000 and not _UNSAFE.search(value):
            origins[i] = value
    values = [(q.get("answer_markdown") or "").strip() for q in questions]
    printed, returned = Counter(origins.values()), Counter(values)
    owners = {v:i for i,v in origins.items() if printed[v] == returned[v] == 1}
    moved = {i: owners[values[i]] for i in origins if values[i] in owners and values[i] != origins[i]}
    if 2 <= len(moved) <= 6 and set(moved) == set(moved.values()):
        return moved
    return {}


class ImportIntegrity:
    """Bind before transformation, inspect the actual delivered bodies again."""

    def __init__(self, source, *, kind):
        self.kind = kind
        self.source = source
        self.fields = {}
        self.changes = []
        self.initial = []
        self.inventory = []
        # Independent of the model: count visible numbered stems before
        # splitting. Restrict to bounded sources, not arbitrary fragments.
        if 0 < len(source) <= 100000:
            parts = _source_parts(source, [], excluded_literal_ranges=(
                markdown_literal_ranges(source) if kind == "markdown" else ()))
            stems = [p for p in parts if p.field == "content" and p.number]
            # Do not count a Markdown chapter title as its identically
            # numbered first exercise. Retain all text in the frozen source.
            if (len(stems) >= 2 and stems[0].number == stems[1].number
                    and re.fullmatch(r"#{1,6}[ \t]+[1-9]\d{0,2}[.．、][ \t]*[\u3400-\u9fff]{2,24}", stems[0].text.strip())
                    and len(stems[1].text) >= 20):
                stems = stems[1:]
            count = Counter(p.number for p in stems)
            for part in stems:
                body = _without_number(part.text)
                if count[part.number] != 1 or len(body) < 6:
                    continue
                units = _units(body)
                self.inventory.append({
                    "number": part.number, "start": part.source_start, "end": part.source_end,
                    "choices": len(units[2]) if units and units[0] == "options" else 0,
                    "subparts": len(units[2]) if units and units[0] == "subparts" else 0,
                    "images": sum(1 for _ in image_reference_spans(body, local_only=False)),
                })

    def _inspect(self, questions):
        found = []
        transposed = _answer_permutation(self.fields, questions)
        for i, q in enumerate(questions):
            body = q.get("content") or ""
            stem = self.fields.get((i, "content"))
            answer = self.fields.get((i, "answer_markdown"))
            def note(code, field="content"):
                found.append({"question_index": i, "source_number": stem.number if stem else None,
                              "field": field, "code": code})
            if _mentions_missing_figure(body):
                note("missing_figure")
            if not stem:
                continue
            gap = structural_gap(stem.text, body)
            if gap:
                note(gap)
            if i in transposed:
                note("answer_order", "answer_markdown")
            if answer and answer.number == stem.number and not (q.get("answer_markdown") or "").strip():
                from .source_metadata import _canonical_answer
                if _canonical_answer(answer.text):
                    note("missing_answer", "answer_markdown")
        return found

    def prepare(self, questions, diagnostics, *, allow_restore=True):
        records = diagnostics.get("source_matches", [])
        self.fields = _validated_fields(self.source, records, len(questions))
        self.initial = self._inspect(questions)
        # A whole missing unit can itself prevent the normal matcher from
        # finding an owner. Try a second, lossless match, never nearest text.
        possible = self.initial or (diagnostics.get("unmatched_source") and any(
            r["choices"] or r["subparts"] for r in self.inventory))
        unresolved = diagnostics.get("unmatched_source", [])
        if (allow_restore and possible and 0 < len(questions) == len(self.inventory) <= 120
                and not any((row.get("source_review") or {}).get("native_missing_glyphs") for row in questions)
                and all(isinstance(row, dict) and set(row) == {"source_excerpt", "reason"}
                        and row["reason"] in {"这段原文未匹配到拆分题目，可能整题遗漏。",
                                              "这段原版答案未匹配到拆分题目，请人工核对。"}
                        and isinstance(row["source_excerpt"], str) and row["source_excerpt"] in self.source
                        for row in unresolved)
                and not diagnostics.get("review_required") and len(self.fields) == len(records)
                and not diagnostics.get("math_locks_duplicated") and not diagnostics.get("math_locks_overwritten")):
            self._restore(questions, diagnostics)
        self._flag(questions, self._inspect(questions))
        diagnostics["source_review_count"] = sum(bool((q.get("source_review") or {}).get("required")) for q in questions)

    def _restore(self, questions, diagnostics):
        from .source_metadata import inspect_source_structure
        from .import_formula_review import has_formula_gap
        from .content_locks import lock_visible_math, reconcile_visible_math
        from copy import deepcopy

        plan = inspect_source_structure(self.source)
        originals = plan.get("questions", [])
        if not plan.get("eligible") or len(originals) != len(questions):
            return
        # All changes are made on a disposable copy. Every card, including
        # untouched neighbours, must reconcile again against the same source.
        transposed = _answer_permutation(self.fields, questions)
        pending = []
        proposal = [{f: q.get(f) or "" for f in _FIELDS} for q in questions]
        for i, (orig, q, out) in enumerate(zip(originals, questions, proposal)):
            number = orig["source_number"]
            stem = self.fields.get((i, "content"))
            if (self.inventory[i]["number"] != number or orig["original_correct_marker"]
                    or q.get("source_number") not in (None, number)
                    or (q.get("source_review") or {}).get("verified_by")
                    or stem and (stem.number != number or [stem.start, stem.end] != orig["source_range"])):
                return
            gap = structural_gap(orig["content"], out["content"])
            if gap:
                if q.get("question_type") and orig.get("explicit_question_type") and (
                        q["question_type"] != orig["explicit_question_type"]):
                    return
                body = orig["content"]
                # The remaining ordered units must identify this source and
                # no other one, even if the model omitted the question ID.
                if (has_formula_gap(body) or len(body) > 12000 or not _omitted_unit(body, out["content"])
                        or any(other is not orig and (other["content"] == out["content"]
                               or _omitted_unit(other["content"], out["content"])) for other in originals)
                        or sum(_omitted_unit(body, other["content"]) for other in proposal) != 1):
                    return
                out["content"] = body
                pending.append({"question_index": i, "source_number": number, "field": "content", "code": gap})
            elif not stem:
                return
            answer = orig["answer_markdown"]
            if (not out["answer_markdown"].strip() or i in transposed) and answer:
                a = self.fields.get((i, "answer_markdown"))
                if (not a or a.number != number or not stem or len(answer) > 12000
                        or q.get("content", "").strip() != orig["content"].strip()
                        or [a.start, a.end] != orig["answer_source_range"]
                        or has_formula_gap(answer) or _UNSAFE.search(answer)
                        or markdown_literal_ranges(answer) or "【标注】" in answer):
                    return
                if i in transposed and out["answer_markdown"].strip() != originals[transposed[i]]["answer_markdown"]:
                    return
                out["answer_markdown"] = answer
                pending.append({"question_index": i, "source_number": number,
                                "field": "answer_markdown", "code": "answer_order" if i in transposed else "missing_answer"})
            if len(pending) > 6:
                return
        if not pending:
            return
        probe = deepcopy(proposal)
        _, locks = lock_visible_math(self.source, "import_proof", literal_ranges=(
            markdown_literal_ranges(self.source) if self.kind == "markdown" else ()))
        proof = reconcile_visible_math(probe, locks, self.source, tex_comments=self.kind != "markdown")
        if (proof["unmatched_source"] or proof["source_review_count"] or proof["math_locks_missing"]
                or any(q.get(f) != before.get(f) for q, before in zip(probe, proposal) for f in _FIELDS)):
            return
        fields = _validated_fields(self.source, proof["source_matches"], len(questions))
        for i, orig in enumerate(originals):
            for f, bounds in (("content", orig["source_range"]), ("answer_markdown", orig["answer_source_range"])):
                record = fields.get((i, f))
                if bounds and (not record or record.number != orig["source_number"]
                               or [record.start, record.end] != bounds):
                    return
        if {m["question_index"] for m in pending if m["code"] == "answer_order"} != set(transposed):
            return
        for item in pending:
            i, f = item["question_index"], item["field"]
            q = questions[i]
            q[f] = proposal[i][f]
            if q.get("knowledge_points"):
                from .ai_knowledge_points import annotate_ai_knowledge_points
                annotate_ai_knowledge_points(q)
            if item not in self.initial:
                self.initial.append(item)
            self.changes.append(item)
            # Preserve all independent concerns and the original comparison
            # record. A local restoration is never a vision approval.
            review = q.get("source_review") or {}
            old = review.get("reasons", [])
            if old:
                resolved = {"无法唯一确定这道题在原文中的位置，请核对是否漏题或串题。",
                            "题干文字或公式位置与原文未能完整对应，请对照原文核对。" if f == "content"
                            else "原版答案文字或公式位置与原文未能完整对应，请对照原文核对。"}
                review["reasons"] = [r for r in old if r not in resolved]
                review["required"] = bool(review["reasons"])
        self.fields = fields
        diagnostics["source_matches"] = proof["source_matches"]
        diagnostics["unmatched_source"] = []
        diagnostics["import_recheck"] = {key: proof[key] for key in
            ("math_locks_created", "math_locks_restored", "math_locks_missing", "math_locks_duplicated")}
        diagnostics["warnings"] = [w for w in diagnostics.get("warnings", []) if not re.fullmatch(
            r"\d+ 段原文未匹配到拆分结果，请核对是否遗漏。", w)]

    def _flag(self, questions, issues):
        for item in issues:
            i = item["question_index"]
            record = self.fields.get((i, item["field"]))
            reason = {"missing_figure": MISSING_FIGURE, "missing_answer": MISSING_ANSWER,
                      "answer_order": "原解与其他题目的答案段交叉对应，请核对题号和解答。"}.get(
                item["code"], STRUCTURE_REASON)
            _review(questions[i], reason, record.text if record else "")

    def finish(self, questions, diagnostics):
        issues = self._inspect(questions)
        self._flag(questions, issues)
        for i, card in enumerate(questions):
            review = card.get("source_review") or {}
            verification = review.get("verification") or {}
            expected = verification.get("verified_output_sha256")
            if review.get("verified_by") != "vision" or not expected:
                continue
            body = {field: card.get(field, "") for field in _FIELDS}
            encoded = json.dumps(body, sort_keys=True, ensure_ascii=False,
                                 separators=(",", ":") if self.kind == "docx" else None)
            if sha256(encoded.encode()).hexdigest() == expected and not review.get("required"):
                continue
            report = diagnostics.get("docx_source_verification" if self.kind == "docx" else "pdf_source_verification", {})
            review["previous_verification"] = review.pop("verification")
            review.pop("verified_by")
            _review(card, STALE)
            report["confirmed"] = max(0, report.get("confirmed", 0)-1)
            report["pending"] = report.get("pending", 0)+1
            if review.get("repair", {}).get("status") == "confirmed":
                review["repair"].update(status="stopped", reason=STALE)
                report["repaired"] = max(0, report.get("repaired", 0)-1)
            issues.append({"question_index": i, "code": "verification_invalidated"})
        # A Word original-page verdict can add an exact range. Refresh the
        # coverage, but never use a newly added range to change a card here.
        delivered = _validated_fields(self.source, diagnostics.get("source_matches", []), len(questions))
        bound = {(r.number, r.start, r.end) for (_, f), r in delivered.items() if f == "content"}
        unmatched = [item["number"] for item in self.inventory
                     if (item["number"], item["start"], item["end"]) not in bound]
        diagnostics["import_integrity"] = {
            "numbered_stems": len(self.inventory), "unlocated_numbers": unmatched,
            "source_options": sum(r["choices"] for r in self.inventory),
            "source_subparts": sum(r["subparts"] for r in self.inventory),
            "source_stem_figures": sum(r["images"] for r in self.inventory),
            "format": self.kind, "cards": len(questions), "bound_fields": len(delivered),
            "initial_issues": self.initial, "source_restores": self.changes, "remaining": issues,
        }
