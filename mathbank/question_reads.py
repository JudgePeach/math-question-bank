"""Bounded read projections for large libraries, without changing stored data."""

import hashlib
import json

from sqlalchemy import false, func, or_
from sqlalchemy.orm import selectinload

from mathbank.database import (
    KnowledgePoint,
    Question,
    QuestionCurriculum,
    QuestionKnowledgePoint,
)
from mathbank.source_comments import strip_source_attribution_comment


def edit_revision(question) -> str:
    """Stable across renumbering, textbook switches, layout autosave and paper use."""
    fields = (
        "id", "created_at", "content", "answer_markdown", "review", "question_type",
        "difficulty", "source", "tags", "image_paths", "image_layouts", "tikz_code",
        "content_tikz_assets", "answer_tikz_assets", "tikz_reference_image_path",
    )
    data = {field: getattr(question, field, None) for field in fields}
    data["points"] = [p.to_dict() for p in question.knowledge_points]
    data["mappings"] = sorted((m.version_code, m.compulsory, m.chapter, m.knowledge, m.sub_knowledge)
                              for m in question.curriculum_mappings)
    encoded = json.dumps(data, default=str, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode()).hexdigest()


def question_summary_load_options():
    """Keep list labels cheap before ORM deserialization, including point joins.

    Question image visibility still needs its answer/review and TikZ metadata;
    the large knowledge-point audit fields are neither selected nor parsed.
    Raiseload catches accidental use of those fields by a summary renderer.
    """
    points = selectinload(Question.knowledge_points).load_only(
        QuestionKnowledgePoint.id,
        QuestionKnowledgePoint.question_id,
        QuestionKnowledgePoint.point_code,
        QuestionKnowledgePoint.role,
        QuestionKnowledgePoint.status,
        QuestionKnowledgePoint.position,
        raiseload=True,
    ).joinedload(QuestionKnowledgePoint.point).load_only(
        KnowledgePoint.code, KnowledgePoint.name, raiseload=True,
    ).raiseload(KnowledgePoint.curriculum_paths)
    return (
        selectinload(Question.curriculum_mappings).selectinload(
            QuestionCurriculum.sub_knowledge_rows
        ),
        points,
    )


def find_association_candidates(
    db, *, q="", page=1, page_size=20, exclude_id=None,
    seq_num=None, question_id=None, order_plan=None,
):
    """Find at most 20 labels, never loading question/point ORM graphs.

    Explicit sequence lookup uses the library display order over the entire library
    before applying exclusion or keyword filters. It therefore respects holes
    left by deletes and never mistakes a physical ID for its displayed number.
    """
    from mathbank.question_ordering import (
        library_list_order, ordered_question_ids, question_id_at_sequence,
    )
    page_size = max(1, min(int(page_size), 20))
    query = db.query(Question.id)
    if seq_num is not None:
        target = question_id_at_sequence(db, int(seq_num), order_plan=order_plan)
        query = query.filter(Question.id == target if target is not None else false())
    if question_id is not None:
        query = query.filter(Question.id == question_id)
    if exclude_id is not None:
        query = query.filter(Question.id != exclude_id)
    keyword = str(q or "").strip()
    if keyword:
        query = query.filter(or_(
            Question.content.contains(keyword, autoescape=True),
            Question.source.contains(keyword, autoescape=True),
        ))
    total = query.count()
    total_pages = max(1, (total + page_size - 1) // page_size)
    page = max(1, min(int(page), total_pages))
    ordered = ordered_question_ids(query, order_plan=order_plan, descending=True, library_list=True)
    page_ids = ordered.offset((page - 1) * page_size).limit(page_size).subquery()
    rows = db.query(
        Question.id, Question.question_type,
        func.substr(Question.content, 1, 2048).label("content"),
    ).join(page_ids, Question.id == page_ids.c.qid).order_by(
        *library_list_order(db, order_plan=order_plan)
    ).all() if total else []
    items = []
    for row in rows:
        content = strip_source_attribution_comment(str(row.content or ""))
        content = " ".join(content.split())
        if len(content) > 180:
            content = content[:179] + "…"
        items.append({
            "id": row.id, "question_type": row.question_type, "content": content,
        })
    return {
        "items": items, "total": total, "page": page,
        "page_size": page_size, "total_pages": total_pages,
    }
