"""Short evidence references for certified PDF metadata requests.

All question data stays in the request. Only the response carries references
instead of repeating long passages and their LaTeX. Each reference is scoped
to a single frozen source id, field and request. The existing metadata,
catalogue and literal quote checks run on the expanded response.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass

from .content_locks import _formulas
from .source_metadata import (
    MAX_METADATA_MESSAGE_CHARACTERS,
    SourceMetadataIdentityError,
    build_source_metadata_messages,
)

_GUIDE = """
【本次返回格式】仅对 metadata_items 采用短引用。所有分类规则照常，题干和原解由本机保留。
content 与 original_answer_context 均按原顺序给出 [行号,原文]，Q 为题干，A 为原解。空行号仅供阅读，不可引用。
每题返回原 id、question_type、category_compulsory、category_chapter、category_knowledge、difficulty、knowledge_points。
册、章、小节必须逐字复制本次教材目录的完整名称，保留序号。小节无法唯一确定时填空字符串，绝不能用知识点名称代替。
只将 knowledge_points 中的每个对象压缩成五项数组，依次为
["真实考点编码","main或auxiliary","依据行号",["直接目标的题干行号"],"简明的分类理由"]。
行号必须逐字保留 Q 或 A 前缀。只引用本题行号，逐一覆盖所有小问，不抄原文。
main 优先用题干目标行作为依据，auxiliary 只用原解中实际推导行。只有答案字母、数值时不要标辅助方法。
目标行必须为 Q 行，多个目标可列多行；辅助方法无明确目标时用空数组。以实际题意选行，不用图像路径、选项标号或分值作为依据。
拆题的 split_groups 仍用原格式和原文依据，不用行号。只输出 {"metadata":{"items":[...]},"splits":[...]}，保持全部 id 不变。
"""


def _passages(text):
    """Treat a multiline equation as one quotation. Keep the exact separators."""
    inside = {i for f in _formulas(text) for i in range(f.start, f.end) if text[i] in "\r\n"}
    start = 0
    for br in re.finditer(r"[\r\n]+", text):
        if br.start() not in inside and br.end() - 1 not in inside:
            yield text[start : br.end()]
            start = br.end()
    if start < len(text):
        yield text[start:]


def _encode_lines(text, field, lookup, counters):
    prefix = "Q" if field == "content" else "A"
    encoded = []
    for line in _passages(text):
        key = ""
        quote = line.strip()
        if (
            2 <= len(quote) <= 2000
            and not re.search(r"!\[|\\(?:includegraphics|(?:begin|end)\{tabular|hline)|\[插图待补", quote)
            and not re.fullmatch(r"\\(?:begin|end)\{choices\}", quote)
            and re.search(r"[a-zA-Z0-9\u3400-\u9fff]", quote)
        ):
            counters[prefix] += 1
            key = prefix + str(counters[prefix])
            lookup[key] = (field, quote)
        encoded.append([key, line])
    return encoded


@dataclass(frozen=True)
class _References:
    lines: dict
    drafts: dict
    texts: dict
    split_ids: frozenset


def _review_drafts(request, plan, groups, curriculum, knowledge_catalog):
    """Transport only labels for a structurally conserved, still unverified pair.

    The PDF plan has sealed both the affected pages and the exception.
    Preserve the original prompt for any actual split. Scope retries still
    use the original contract and may never reclassify completed groups.
    """
    risky = [g for g in groups if g["route"] == "split"]
    certified = [g for g in groups if g["route"] == "metadata"]
    if not risky or not certified or len(groups) != len(plan["groups"]):
        return {}, None
    questions = plan["_inspection"]["questions"]
    drafts = {
        g["question_ids"][0]: g["id"]
        for g in risky
        if g.get("retain_review_draft") is True
        and g.get("retain_transcribed_answer") is True
        and len(g["question_ids"]) == 1
    }
    if not drafts:
        return {}, None
    retained = set(drafts.values())
    remaining = [g for g in request["split_groups"] if g["group_id"] not in retained]
    rows = {item["id"]: item for item in request["metadata_items"]}
    for q in questions:
        if q["id"] in drafts:
            drafts[q["id"]] = (drafts[q["id"]], q["content"])
            rows[q["id"]] = dict(
                id=q["id"],
                content=q["content"],
                section_context=q["section_context"],
                original_answer_context=q["answer_markdown"],
                pending_visual_check=True,
            )
    request.update(
        metadata_items=[rows[q["id"]] for q in questions if q["id"] in rows], split_groups=remaining
    )
    if remaining:
        return drafts, None
    instructions = build_source_metadata_messages(
        certified[0]["_source_metadata_plan"], curriculum, knowledge_catalog
    )[0]["content"]
    return drafts, instructions.split("只输出JSON对象", 1)[0]


def compact_pdf_metadata(messages, plan, groups, curriculum, knowledge_catalog):
    """Only use the short wire format on complete paired teacher editions."""
    if (
        plan.get("source_basis") != "first_pass_transcription"
        or not plan.get("_source_pages")
        or not all("transcribed_markdown" in p for p in plan["_source_pages"])
    ):
        return messages, None
    request = json.loads(messages[1]["content"])
    drafts, instructions = _review_drafts(request, plan, groups, curriculum, knowledge_catalog)
    items = request["metadata_items"]
    if len(items) < 6:
        return messages, None
    lookup, texts, counters = {}, {}, {"Q": 0, "A": 0}
    for item in items:
        lines = {}
        texts[item["id"]] = {"content": item["content"], "answer_markdown": item["original_answer_context"]}
        for name, field in (("content", "content"), ("original_answer_context", "answer_markdown")):
            item[name] = _encode_lines(item[name], field, lines, counters)
        lookup[item["id"]] = lines
    system = instructions or messages[0]["content"]
    system += _GUIDE
    user = json.dumps(request, ensure_ascii=False, separators=(",", ":"))
    if len(system) + len(user) > MAX_METADATA_MESSAGE_CHARACTERS:
        return messages, None
    return [dict(messages[0], content=system), dict(messages[1], content=user)], _References(
        lookup, drafts, texts, frozenset(g["group_id"] for g in request["split_groups"])
    )


def _continuous_quote(keys, lookup, texts):
    """Only cite a single verbatim range. Never concatenate separate passages."""
    if not 1 <= len(keys) <= 12 or not all(isinstance(k, str) and k in lookup for k in keys):
        return None
    field, first = lookup[keys[0]]
    if len(keys) == 1:
        return field, first
    text = texts[field]
    if text.count(first) != 1:
        return None
    start = text.index(first)
    end = start + len(first)
    for key in keys[1:]:
        source, quote = lookup[key]
        if source != field or text.count(quote) != 1:
            return None
        pos = text.index(quote)
        if pos < end or text[end:pos].strip():
            return None
        end = pos + len(quote)
    return (field, text[start:end]) if end - start <= 2000 else None


def _expand_point(record, lookup, texts):
    if isinstance(record, dict):
        return record  # Backwards compatible, still validated by the original consumer.
    # A main point may specify its evidence/targets once. Only the role
    # and an explicitly selected target list can recover the Q namespace;
    # a bare ambiguous integer must never select a different field.
    if (
        isinstance(record, list)
        and len(record) == 5
        and record[4] == ""
        and isinstance(record[3], str)
        and re.search(r"[\u3400-\u9fff]", record[3])
    ):
        record = record[:4]
    if isinstance(record, list) and len(record) == 4 and isinstance(record[2], list):
        record = [*record[:3], record[2] if record[1] == "main" else [], record[3]]
    if not isinstance(record, list) or len(record) != 5:
        return None
    code, role, reference, targets, reason = record
    if isinstance(targets, list):
        same = role == "main" and targets and (reference == targets or targets == [reference])
        targets = [f"Q{key}" if type(key) is int else key for key in targets]
        if same:
            reference = targets
    if isinstance(reference, list) and (
        len(reference) == 1 or (role == "main" and reference and reference == targets)
    ):
        reference = reference[0]  # All target lines are still validated below.
    if isinstance(reference, list) and role == "auxiliary":
        reference = [f"A{key}" if type(key) is int else key for key in reference]
    quote = _continuous_quote(reference if isinstance(reference, list) else [reference], lookup, texts)
    if (
        not quote
        or not isinstance(targets, list)
        or len(targets) > 12
        or not all(
            isinstance(key, str) and key in lookup and lookup[key][0] == "content" for key in targets
        )
    ):
        return {"code": code, "role": role, "reason": reason}
    source, evidence = quote
    point = dict(code=code, role=role, evidence_source=source, evidence=evidence, reason=reason)
    if targets:
        point["target_evidence"] = [lookup[key][1] for key in targets]
    return point


def expand_pdf_metadata(parsed, references):
    """Malformed optional references reach ordinary per-point rejection.
    Unknown or duplicate source ids still stop the entire adoption.
    """
    lookup = references.lines
    # A pure classification reply can echo the envelope's field names.
    # Accept this one lossless spelling only. A source echo includes text
    # fields and is never a valid label row. Real split contracts stay strict.
    if (
        isinstance(parsed, dict)
        and set(parsed) == {"metadata_items", "split_groups"}
        and not references.split_ids
        and parsed["split_groups"] == []
        and isinstance(parsed["metadata_items"], list)
        and all(
            isinstance(row, dict)
            and "question_type" in row
            and set(row)
            <= {
                "id",
                "question_type",
                "difficulty",
                "knowledge_points",
                "category_compulsory",
                "category_chapter",
                "category_knowledge",
            }
            for row in parsed["metadata_items"]
        )
    ):
        parsed = {"metadata": {"items": parsed["metadata_items"]}, "splits": []}
    if not lookup or not isinstance(parsed, dict) or not isinstance(parsed.get("metadata"), dict):
        return parsed
    if (
        parsed.get("splits", []) == []
        and parsed["metadata"].get("splits") == []
        and set(parsed["metadata"]) == {"items", "splits"}
    ):
        parsed["metadata"].pop("splits")
    items = parsed["metadata"].get("items")
    if not isinstance(items, list):
        return parsed
    seen = set()
    for row in items:
        key = row.get("id") if isinstance(row, dict) else None
        if not isinstance(key, str) or key not in lookup or key in seen:
            raise SourceMetadataIdentityError("分类引用的来源标识无效或重复，未采用不匹配的分类。")
        seen.add(key)
        points = row.get("knowledge_points")
        if isinstance(points, list):
            row["knowledge_points"] = [_expand_point(p, lookup[key], references.texts[key]) for p in points]
    if references.drafts:
        split_rows = parsed.get("splits", [])
        if (
            seen != set(lookup)
            or not isinstance(split_rows, list)
            or any(
                not isinstance(g, dict)
                or not isinstance(g.get("group_id"), str)
                or g["group_id"] not in references.split_ids
                for g in split_rows
            )
        ):
            raise SourceMetadataIdentityError("待核对稿分类缺项或收到题文改写，未采用。")
        normal, drafts = [], list(split_rows)
        for row in items:
            if row["id"] not in references.drafts:
                normal.append(row)
                continue
            if set(row) - {
                "id",
                "question_type",
                "difficulty",
                "knowledge_points",
                "category_compulsory",
                "category_chapter",
                "category_knowledge",
            }:
                raise SourceMetadataIdentityError("待核对稿仅接收分类，不允许改写原题。")
            group_id, content = references.drafts[row["id"]]
            q = dict(row, content=content, answer_markdown="", source="", referenced_images=[])
            q["source_id"] = q.pop("id")
            drafts.append({"group_id": group_id, "questions": [q]})
        parsed["metadata"]["items"] = normal
        parsed["splits"] = drafts
    return parsed
