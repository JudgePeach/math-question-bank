"""Preview and commit manual question deletion.

The impact preview adapts WSJ-Ray's reviewed deletion design in PR #23.
https://github.com/JudgePeach/math-question-bank/pull/23
"""

from collections import defaultdict
import hashlib
import json

from fastapi import APIRouter, BackgroundTasks, Depends, Header, HTTPException
from fastapi.responses import JSONResponse
from sqlalchemy import and_, func, select
from sqlalchemy.orm import Session

from mathbank.asset_lifecycle import serialize_asset_lifecycle
from mathbank.database import Paper, PaperQuestion, Question, QuestionReference, QuestionSourceLabel, get_db
from mathbank.question_queries import QuestionReadSnapshot
from mathbank.question_references import refresh_reference_targets_for_labels
from mathbank.question_types import EXAM_19_STARTS, paper_type_order


def _question_or_404(db, question_id):
    question = db.get(Question, question_id)
    if question is None:
        raise HTTPException(status_code=404, detail="未找到对应的题目")
    return question


def _affected_paper_totals(db, question_id):
    affected = select(PaperQuestion.paper_id).where(PaperQuestion.question_id == question_id)
    return (
        db.query(Paper, func.coalesce(func.sum(PaperQuestion.score), 0))
        .outerjoin(PaperQuestion, and_(
            PaperQuestion.paper_id == Paper.id,
            PaperQuestion.question_id != question_id,
        ))
        .filter(Paper.id.in_(affected))
        .group_by(Paper.id)
        .order_by(Paper.id)
        .all()
    )


def _paper_question_numbers(paper, items, question_types):
    sections = defaultdict(list)
    for slot, question_type, has_stem in items:
        if has_stem:
            sections[question_type or "single_choice"].append(slot.id)

    order = paper_type_order(
        sections, paper.paper_type, question_types, paper.to_dict()["section_order"],
    )
    numbers = {}
    next_number = 1
    for question_type in order:
        if paper.paper_type == "exam_19":
            next_number = EXAM_19_STARTS[question_type]
        for slot_id in sections.get(question_type, ()):
            numbers[slot_id] = next_number
            next_number += 1
    return numbers


def _paper_impacts(db, question_id, paper_totals, question_types):
    if not paper_totals:
        return []

    # Read the other items to account for saved section order, fixed Gaokao
    # numbering and gaps in order_index left by an earlier deletion.
    affected = select(PaperQuestion.paper_id).where(PaperQuestion.question_id == question_id)
    has_stem = func.trim(Question.content, " \t\n\r\f\v\u00a0\u3000\ufeff") != ""
    slots = (
        db.query(PaperQuestion, Question.question_type, has_stem)
        .join(Question, Question.id == PaperQuestion.question_id)
        .filter(PaperQuestion.paper_id.in_(affected))
        .order_by(PaperQuestion.paper_id, PaperQuestion.order_index, PaperQuestion.id)
    )
    items_by_paper = defaultdict(list)
    for slot, question_type, has_stem in slots:
        items_by_paper[slot.paper_id].append((slot, question_type, has_stem))

    impacts = []
    for paper, total_after in paper_totals:
        items = items_by_paper[paper.id]
        numbers = _paper_question_numbers(paper, items, question_types)
        impacts.append({
            "paper_id": paper.id,
            "title": paper.title,
            "total_before": paper.total_score,
            "total_after": int(total_after),
            "questions": [
                {"number": numbers.get(slot.id), "position": position, "score": slot.score or 0}
                for position, (slot, _, _) in enumerate(items, 1)
                if slot.question_id == question_id
            ],
        })
    return impacts


def _delete_impact(db, question, paper_totals, question_types):
    papers = _paper_impacts(db, question.id, paper_totals, question_types)
    references = (
        db.query(QuestionReference.source_question_id, QuestionReference.field,
                 QuestionReference.start, QuestionReference.end, QuestionReference.field_sha256)
        .filter(QuestionReference.target_question_id == question.id,
                QuestionReference.source_question_id != question.id)
        .order_by(QuestionReference.id)
        .all()
    )
    revision_data = [
        question.id, question.created_at.isoformat() if question.created_at else None,
        question.content, question.answer_markdown, question.review, question.source,
        papers, [tuple(row) for row in references],
    ]
    revision = hashlib.sha256(
        json.dumps(revision_data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    return {
        "papers": papers,
        "reference_count": len(references),
        "referencing_question_count": len({row.source_question_id for row in references}),
        "revision": revision,
    }


def create_question_delete_router(*, get_question_types, delete_unreferenced_assets, schedule_database_export):
    router = APIRouter()

    @router.get("/api/questions/{question_id}/delete-impact")
    def get_delete_impact(question_id: int, db: Session = Depends(get_db)):
        snapshot = QuestionReadSnapshot(db)
        try:
            question = _question_or_404(db, question_id)
            totals = _affected_paper_totals(db, question_id)
            impact = _delete_impact(db, question, totals, get_question_types())
            impact["seq_num"] = snapshot.sequences([question_id]).get(question_id)
        finally:
            snapshot.close()
        return JSONResponse(impact, headers={"Cache-Control": "no-store"})

    @router.delete("/api/questions/{question_id}")
    @serialize_asset_lifecycle
    def delete_question(
        question_id: int,
        background_tasks: BackgroundTasks,
        revision: str | None = Header(default=None, alias="X-Question-Delete-Revision"),
        db: Session = Depends(get_db),
    ):
        try:
            if revision is not None:
                # Keep the confirmed impact current through the write, even
                # when a different process is also using the SQLite library.
                db.connection().exec_driver_sql("BEGIN IMMEDIATE")
            question = _question_or_404(db, question_id)
            totals = _affected_paper_totals(db, question_id)
            if revision is not None:
                impact = _delete_impact(db, question, totals, get_question_types())
                if revision != impact["revision"]:
                    raise HTTPException(status_code=409, detail="删题影响已变化，请核对新预览。")

            image_paths = list(question.image_paths)
            labels = {
                (row.book_key, row.label_key)
                for row in db.query(QuestionSourceLabel).filter_by(question_id=question_id)
            }
            for paper, total_after in totals:
                paper.total_score = int(total_after)
            db.delete(question)
            db.flush()
            refresh_reference_targets_for_labels(db, labels)
            db.commit()
        except HTTPException:
            db.rollback()
            raise
        except Exception as exc:
            db.rollback()
            raise HTTPException(status_code=400, detail=f"删除题目失败: {exc}") from exc

        # Storage cleanup remains best-effort after the database commit.
        try:
            delete_unreferenced_assets(db, image_paths)
        except Exception as exc:
            print(
                "[Storage Cleanup] Post-commit delete cleanup failed "
                f"(type={type(exc).__name__}); it will be retried by the startup orphan cleanup."
            )
        schedule_database_export(background_tasks, operation="delete_question")
        return {"status": "success", "message": "题目删除成功"}

    return router
