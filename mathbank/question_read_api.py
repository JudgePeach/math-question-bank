"""HTTP readers for the library list, individual questions and associations."""

import json
from typing import Callable, ContextManager, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.orm import Session, selectinload

from mathbank.database import Question, QuestionCurriculum, get_db
from mathbank.knowledge_points import apply_knowledge_point_filters
from mathbank.question_ordering import library_list_order, question_id_at_sequence
from mathbank.question_queries import QuestionReadSnapshot, apply_curriculum_filters, page_questions
from mathbank.question_reads import edit_revision, find_association_candidates, question_summary_load_options
from mathbank.question_references import reference_payloads
from mathbank.question_search import (
    MAX_SEARCH_RULES,
    apply_question_search,
    apply_question_search_rules,
    decode_question_search_rule,
)


def _question_detail_payload(db, question, version_code, read_snapshot, *, seq_num=None):
    result = question.to_dict(version_code)
    result["edit_revision"] = edit_revision(question)
    result["question_references"] = reference_payloads(
        db, [question], read_snapshot=read_snapshot,
    ).get(question.id, [])
    result["version_code"] = version_code
    result["active_version_code"] = version_code
    result["curriculum_mappings"] = [mapping.to_dict() for mapping in question.curriculum_mappings]
    result["seq_num"] = (seq_num if seq_num is not None
                         else read_snapshot.sequences([question.id]).get(question.id))
    return result


def create_question_read_routers(
    *, get_active_version_code: Callable[[], str], metadata_lock: ContextManager, search_index=None,
) -> tuple[APIRouter, APIRouter, APIRouter]:
    """Mount the three groups at their established positions among the write routes."""
    list_router = APIRouter()
    detail_router = APIRouter()
    associated_router = APIRouter()

    @list_router.get("/api/questions")
    def list_questions(
        request: Request,
        q: str = None,
        search: str = None,
        search_rule: Optional[List[str]] = Query(None),
        compulsory: str = None,
        category_compulsory: str = None,
        chapter: str = None,
        category_chapter: str = None,
        knowledge: str = None,
        category_knowledge: str = None,
        include_sub_knowledge: bool = False,
        sub_knowledge: Optional[List[str]] = Query(None),
        sub_knowledge_mode: str = "any",
        knowledge_point_codes: Optional[List[str]] = Query(None),
        knowledge_point_mode: str = "any",
        knowledge_point_role: str = "main",
        knowledge_point_status: str = "all",
        knowledge_point_unlabeled: bool = False,
        qtype: str = None,
        question_type: str = None,
        difficulty: str = None,
        source: str = None,
        page: Optional[int] = None,
        page_size: int = 20,
        sort: str = "desc",
        db: Session = Depends(get_db),
    ):
        search_q = q or search
        comp_val = compulsory or category_compulsory
        chap_val = chapter or category_chapter
        know_val = knowledge or category_knowledge
        type_val = qtype or question_type

        try:
            if search_rule and len(search_rule) > MAX_SEARCH_RULES:
                raise ValueError(f"最多可添加 {MAX_SEARCH_RULES} 条关键词条件")
            rules = [decode_question_search_rule(rule) for rule in search_rule or []]
            ticket = (search_index.before_read(db, search_q, rules)
                      if search_index is not None and page is not None and (search_q or rules) else None)
        except (ValueError, TypeError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        # Pin the effective textbook version and database snapshot together.
        # Searching can continue after releasing the settings lock.
        with metadata_lock:
            read_snapshot = QuestionReadSnapshot(db)
            active_version = get_active_version_code()
        try:
            query = db.query(Question)
            # This flag is set only by the in-process ASGI client. HTTP headers
            # and query parameters cannot request the full mobile projection.
            full_page = (request.scope.get("mathbank.full_page") is True
                         and page is not None and 1 <= page_size <= 12)
            if page is not None and not full_page:
                query = query.options(*question_summary_load_options())
            else:
                # Legacy consumers of the unpaginated API retain full evidence.
                query = query.options(
                    selectinload(Question.curriculum_mappings).selectinload(
                        QuestionCurriculum.sub_knowledge_rows
                    ),
                    selectinload(Question.knowledge_points),
                )

            # Narrow the scan before testing the longer question and answer fields.
            if source:
                query = query.filter(Question.source.like(f"%{source}%"))
            if type_val:
                query = query.filter(Question.question_type == type_val)
            if difficulty:
                query = query.filter(Question.difficulty == difficulty)
            try:
                if ticket is not None:
                    query = search_index.narrow(query, read_snapshot, ticket)
                query = apply_question_search_rules(query, rules)
                query = apply_question_search(query, search_q, order_plan=read_snapshot.order_plan)
                paths = [json.loads(path) for path in (sub_knowledge or [])]
                query = apply_curriculum_filters(
                    query, comp_val, chap_val, know_val,
                    include_sub_knowledge=include_sub_knowledge,
                    sub_knowledge=paths, sub_knowledge_mode=sub_knowledge_mode,
                )
                query = apply_knowledge_point_filters(
                    query, knowledge_point_codes or [], match_mode=knowledge_point_mode,
                    role_scope=knowledge_point_role, status_scope=knowledge_point_status,
                    unlabeled=knowledge_point_unlabeled,
                )
            except (ValueError, TypeError) as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            descending = str(sort).lower() != "asc"
            if page is not None:
                result = page_questions(
                    query, read_snapshot, page=page, page_size=page_size,
                    descending=descending, single_scan=bool(search_rule or str(search_q or "").strip()),
                )
                questions = result.items
            else:
                questions = query.order_by(*library_list_order(
                    db, descending=descending, order_plan=read_snapshot.order_plan)).all()
            refs_by_id = reference_payloads(db, questions, read_snapshot=read_snapshot)
            seq_map = read_snapshot.sequences([item.id for item in questions])
            def fields(item):
                if full_page:
                    return {**item.to_dict(active_version), "edit_revision": edit_revision(item)}
                return item.to_summary_dict(active_version, compact_knowledge_points=page is not None)

            items = [
                {
                    **fields(item),
                    "question_references": refs_by_id.get(item.id, []),
                    "seq_num": seq_map.get(item.id),
                    "version_code": active_version,
                    "active_version_code": active_version,
                }
                for item in questions
            ]
            if page is None:
                return items
            return {
                "items": items, "total": result.total, "page": result.page,
                "page_size": result.page_size, "total_pages": result.total_pages,
            }
        finally:
            read_snapshot.close()

    @detail_router.get("/api/questions/association-candidates")
    def list_association_candidates(
        q: str = "",
        page: int = Query(1, ge=1),
        page_size: int = Query(20, ge=1),
        exclude_id: Optional[int] = Query(None, ge=1),
        seq_num: Optional[int] = Query(None, ge=1),
        question_id: Optional[int] = Query(None, ge=1),
        db: Session = Depends(get_db),
    ):
        read_snapshot = QuestionReadSnapshot(db)
        try:
            result = find_association_candidates(
                db, q=q, page=page, page_size=page_size, exclude_id=exclude_id,
                seq_num=seq_num, question_id=question_id,
                order_plan=read_snapshot.order_plan,
            )
            sequences = read_snapshot.sequences([item["id"] for item in result["items"]])
            for item in result["items"]:
                item["seq_num"] = sequences.get(item["id"])
            return result
        finally:
            read_snapshot.close()

    @detail_router.get("/api/questions/by-sequence")
    def get_question_by_sequence(seq_num: int = Query(..., ge=1), db: Session = Depends(get_db)):
        with metadata_lock:
            read_snapshot = QuestionReadSnapshot(db)
            version_code = get_active_version_code()
        try:
            question_id = question_id_at_sequence(db, seq_num, order_plan=read_snapshot.order_plan)
            question = db.get(Question, question_id) if question_id is not None else None
            if not question:
                raise HTTPException(status_code=404, detail=f"题库中没有第 {seq_num} 题")
            return _question_detail_payload(db, question, version_code, read_snapshot, seq_num=seq_num)
        finally:
            read_snapshot.close()

    @detail_router.get("/api/questions/{question_id}")
    def get_question(question_id: int, db: Session = Depends(get_db)):
        with metadata_lock:
            read_snapshot = QuestionReadSnapshot(db)
            version_code = get_active_version_code()
        try:
            question = db.get(Question, question_id)
            if not question:
                raise HTTPException(status_code=404, detail="未找到对应的题目")
            return _question_detail_payload(db, question, version_code, read_snapshot)
        finally:
            read_snapshot.close()

    @associated_router.get("/api/questions/{question_id}/associated")
    def get_associated_questions(question_id: int, db: Session = Depends(get_db)):
        with metadata_lock:
            read_snapshot = QuestionReadSnapshot(db)
            version_code = get_active_version_code()
        try:
            question = db.query(Question.id, Question.association_group_id).filter(
                Question.id == question_id
            ).first()
            if not question:
                raise HTTPException(status_code=404, detail="未找到题目")

            group_id = question.association_group_id
            if not group_id or not group_id.strip():
                return []

            associated = db.query(Question).options(*question_summary_load_options()).filter(
                Question.association_group_id == group_id,
                Question.id != question_id,
            ).all()
            refs_by_id = reference_payloads(db, associated, read_snapshot=read_snapshot)
            seq_map = read_snapshot.sequences([item.id for item in associated])
            return [
                {
                    **item.to_summary_dict(version_code, compact_knowledge_points=True),
                    "question_references": refs_by_id.get(item.id, []),
                    "seq_num": seq_map.get(item.id),
                }
                for item in associated
            ]
        finally:
            read_snapshot.close()

    return list_router, detail_router, associated_router
