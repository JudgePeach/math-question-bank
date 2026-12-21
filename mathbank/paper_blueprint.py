"""Bounded SQL retrieval and exact assignment for teacher-defined paper sections."""

from collections import deque
import re

from mathbank.database import Question
from mathbank.knowledge_points import apply_knowledge_point_filters
from mathbank.paper_selection import (
    MAX_CANDIDATES, _content_key, _topic_filter, candidate_ordering, has_question_material,
    usable_candidate_filter,
)


_FIELD_LIMITS = {
    "compulsory": 100, "chapter": 100, "knowledge": 100, "question_type": 50,
    "difficulty": 50, "knowledge_point_code": 100,
}


def parse_blueprint(value):
    if value is None:
        return []
    if not isinstance(value, list) or len(value) > 10:
        raise ValueError("分组配题最多填写10组。")
    rows = []
    for index, raw in enumerate(value, 1):
        prefix = f"分组配题第{index}组"
        if not isinstance(raw, dict) or set(raw) - _FIELD_LIMITS.keys() - {"count"}:
            raise ValueError(f"{prefix}包含无效字段。")
        count = raw.get("count")
        if type(count) is not int or not 1 <= count <= 30:
            raise ValueError(f"{prefix}题数须为1至30的整数。")
        row = {}
        for key, maximum in _FIELD_LIMITS.items():
            text = raw.get(key, "")
            if not isinstance(text, str) or len(text) > maximum or "\x00" in text:
                raise ValueError(f"{prefix}筛选条件须为有效的短文本。")
            row[key] = text.strip()
        if not any(row.values()):
            raise ValueError(f"{prefix}请至少选择一项教材范围、主考点、题型或难度标签。")
        rows.append({**row, "count": count})
    if sum(row["count"] for row in rows) > 30:
        raise ValueError("分组配题的合计题数不能超过30。")
    return rows


def _row_filter(db, row, apply_curriculum):
    query = db.query(Question.id)
    query = apply_curriculum(query, row["compulsory"], row["chapter"], row["knowledge"])
    for field in ("question_type", "difficulty"):
        if row[field]:
            query = query.filter(getattr(Question, field) == row[field])
    if row["knowledge_point_code"]:
        query = apply_knowledge_point_filters(query, [row["knowledge_point_code"]])
    return query.whereclause


def _distinct_ids(group, ordering, excluded_keys, first_batch):
    """Start with the group's share, looking further only if more IDs are needed."""
    seen = set(excluded_keys)
    projection = group.with_entities(Question.id, Question.content,
                                     Question._image_paths.label("image_paths"), Question.tikz_code)
    offset = 0
    remaining = MAX_CANDIDATES * 4
    size = first_batch
    while remaining:
        size = min(size, remaining)
        batch = projection.order_by(*ordering).offset(offset).limit(size).all()
        for record in batch:
            if has_question_material(record):
                key = _content_key(record)
                if key not in seen:
                    seen.add(key)
                    yield record.id
        if len(batch) < size:
            break
        offset += size
        remaining -= size
        size = min(size * 2, MAX_CANDIDATES)


def collect_blueprint_candidates(query, rows, *, apply_curriculum, topics=(), excluded_ids=(),
                                 excluded_keys=(), review=False, ordering=None):
    """Retrieve narrow groups before unioning IDs, hydrating at most 120 full records."""
    query = query.filter(usable_candidate_filter())
    if excluded_ids:
        query = query.filter(~Question.id.in_(excluded_ids))
    topic_filter = _topic_filter(topics)
    if topic_filter is not None:
        query = query.filter(topic_filter)
    if ordering is None:
        ordering = candidate_ordering(topics, review)
    id_query = query.enable_eagerloads(False).with_entities(Question.id).order_by(None)
    predicates = [_row_filter(query.session, row, apply_curriculum) for row in rows]
    # Give each row one question per requested slot, then repeat. A sparse
    # row's unused share is immediately available to rows with more material.
    total = sum(row["count"] for row in rows)
    active = []
    for row, predicate in zip(rows, predicates):
        count = row["count"]
        share = (MAX_CANDIDATES * count + total - 1) // total
        active.append((count, _distinct_ids(id_query.filter(predicate), ordering, excluded_keys, share)))
    pooled = {}
    while active and len(pooled) < MAX_CANDIDATES:
        remaining = []
        for count, stream in active:
            added = 0
            for qid in stream:
                if qid not in pooled:
                    pooled[qid] = None
                    added += 1
                if len(pooled) == MAX_CANDIDATES or added == count:
                    remaining.append((count, stream))
                    break
            if len(pooled) == MAX_CANDIDATES:
                break
        active = remaining
    if not pooled:
        return [], [set() for _ in rows]

    # Read group membership and the question's saved fields together. A narrow
    # group's ID can also qualify for a broad group below the latter's SQL window.
    memberships = [set() for _ in rows]
    records = {}
    for question, *matches in query.filter(Question.id.in_(pooled)).add_columns(*predicates):
        if any(matches) and has_question_material(question) and _content_key(question) not in excluded_keys:
            records[question.id] = question
            for index, match in enumerate(matches):
                if match:
                    memberships[index].add(question.id)
    return [records[qid] for qid in pooled if qid in records], memberships


def _fill_slot(start, options, owner):
    """Find a minimum-cost augmenting path from one vacant slot to a free stem.

    Moving a stem from one group to another changes its cost by the difference
    of their preferred ID ranks. There are at most ten groups on such a path.
    """
    distance = {start: 0}
    parent = {}
    queue = deque([start])
    pending = {start}
    end = None
    while queue:
        row = queue.popleft()
        pending.remove(row)
        for stem, (rank, _) in options[row].items():
            cost = distance[row] + rank
            other = owner.get(stem)
            if other is None:
                if end is None or cost < end[0]:
                    end = (cost, row, stem)
                continue
            if other == row:
                continue
            cost -= options[other][stem][0]
            if other in distance and distance[other] <= cost:
                continue
            distance[other] = cost
            parent[other] = (row, stem)
            if other not in pending:
                queue.append(other)
                pending.add(other)
    if end is None:
        return False
    _, row, stem = end
    while row != start:
        owner[stem] = row
        row, stem = parent[row]
    owner[stem] = start
    return True


def allocate_blueprint(rows, row_ids, candidates, preferred_ids):
    """Maximize filled slots, then favor preferred IDs within each feasible group.

    Each stem can occupy one slot. Copies with different metadata may qualify
    for different rows; take the best *eligible* stable ID for each stem-row edge.
    """
    questions = {q.id: q for q in candidates}
    stems = {qid: _content_key(q) for qid, q in questions.items()}
    order = {}
    for raw in preferred_ids:
        qid = int(raw) if isinstance(raw, str) and re.fullmatch(r"[1-9]\d{0,18}", raw) else raw
        if type(qid) is int and qid in questions and qid not in order:
            order[qid] = len(order)

    options = []
    for ids in row_ids:
        choices = {}
        for qid, rank in order.items():
            if qid in ids:
                choices.setdefault(stems[qid], (rank, qid))
        options.append(choices)
    # If two rows compete for the last available problem, give precedence to
    # the row with less supply per requested slot; preserve input order on ties.
    scarce_first = sorted(range(len(rows)), key=lambda i: len(options[i]) / rows[i]["count"])
    owner = {}
    for index in scarce_first:
        for _ in range(rows[index]["count"]):
            if not _fill_slot(index, options, owner):
                break

    selected, reports = [], []
    for index, row in enumerate(rows):
        chosen = sorted((options[index][key] for key, target in owner.items() if target == index))
        ids = [qid for _, qid in chosen]
        selected.extend(questions[qid] for qid in ids)
        eligible = {stems[qid] for qid in row_ids[index] if qid in stems}
        shared = sum(key in owner and owner[key] != index for key in eligible)
        reports.append({"index": index, "requested": row["count"], "selected": len(ids),
                        "shortfall": row["count"] - len(ids), "ids": ids,
                        "candidate_count": len(eligible), "allocated_to_other_groups": shared})
    return selected, reports
