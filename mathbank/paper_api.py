"""Question basket and saved-paper routes for the MathBank workbench."""

import json
from collections.abc import Callable

from fastapi import APIRouter, BackgroundTasks, Depends
from fastapi.responses import JSONResponse
from sqlalchemy import func
from sqlalchemy.orm import Session

from mathbank.database import FIGURE_SIZE_VALUES, Paper, PaperQuestion, Question, get_db
from mathbank.paper_layout import normalize_solution_space_cm, paper_question_overrides
from mathbank.question_ordering import sequence_mapping
from mathbank.question_references import export_reference_text, reference_payloads
from mathbank.question_types import normalize_section_order


def create_paper_router(
    *,
    get_active_version_code: Callable[[], str],
    schedule_database_export: Callable[..., None],
) -> APIRouter:
    """Attach the basket and paper history to the application's curriculum and export queue."""
    router = APIRouter()

    @router.get("/api/paper/questions")
    def get_paper_questions(ids: str = "", db: Session = Depends(get_db)):
        """获取指定 ID 列表的完整题目数据（组卷试题篮批量拉取）"""
        if not ids:
            return {"status": "success", "data": []}
        try:
            id_list = [int(i.strip()) for i in ids.split(",") if i.strip().isdigit()]
            if not id_list:
                return {"status": "success", "data": []}
            questions = db.query(Question).filter(Question.id.in_(id_list)).all()
            q_map = {q.id: q.to_dict(get_active_version_code()) for q in questions}
            refs_by_id = reference_payloads(db, questions)
            seq_map = sequence_mapping(db, id_list)
            result = [
                {**q_map[qid], "question_references": refs_by_id.get(qid, []), "seq_num": seq_map.get(qid)}
                for qid in id_list
                if qid in q_map
            ]
            return {"status": "success", "data": result}
        except Exception as e:
            return JSONResponse(content={"status": "error", "message": str(e)}, status_code=500)

    @router.post("/api/paper/save")
    def save_paper(payload: dict, background_tasks: BackgroundTasks, db: Session = Depends(get_db)):
        """保存排版好的试卷，自增被选中题目的 usage_count"""
        try:
            if not isinstance(payload, dict):
                raise ValueError("试卷数据格式不正确。")
            title = str(payload.get("title", "未命名试卷")).strip()
            subtitle = str(payload.get("subtitle", "")).strip()
            paper_type = payload.get("paper_type", "exam")
            questions_payload = payload.get("questions", [])

            if not title or len(title) > 200 or len(subtitle) > 200:
                raise ValueError("试卷标题不能为空，且标题与副标题均不能超过 200 字。")
            if paper_type not in {"exam", "quiz", "exam_19"}:
                raise ValueError("不支持的试卷模板。")
            if not isinstance(questions_payload, list) or not questions_payload:
                raise ValueError("试卷中至少需要包含一道题目。")
            if len(questions_payload) > 200:
                raise ValueError("单份试卷不能超过 200 道题。")

            normalized_items = []
            question_overrides = {}
            seen_question_ids = set()
            for item in questions_payload:
                if not isinstance(item, dict):
                    raise ValueError("试卷题目数据格式不正确。")
                question_id = int(item.get("id"))
                score = int(item.get("score", 5))
                if question_id <= 0 or score < 0 or score > 100:
                    raise ValueError("题目 ID 或分值不在有效范围内。")
                if question_id in seen_question_ids:
                    raise ValueError("同一道题不能在一份试卷中重复出现。")
                seen_question_ids.add(question_id)
                normalized_items.append((question_id, score))
                overrides = paper_question_overrides(item)
                if overrides:
                    question_overrides[str(question_id)] = overrides

            questions = db.query(Question).filter(
                Question.id.in_(seen_question_ids)
            ).all()
            question_map = {question.id: question for question in questions}
            missing_ids = sorted(seen_question_ids - set(question_map))
            if missing_ids:
                raise ValueError("试卷中包含已删除或不存在的题目。")

            total_score = sum(score for _question_id, score in normalized_items)

            meta = payload.get("metadata", {})
            if not isinstance(meta, dict):
                meta = {}
            meta["show_secret"] = payload.get("show_secret", True)
            meta["show_notice"] = payload.get("show_notice", True)
            meta["section_order"] = normalize_section_order(payload.get("section_order", meta.get("section_order")))
            meta.pop("question_overrides", None)
            if question_overrides:
                meta["question_overrides"] = question_overrides
            if "solution_space_default" in payload:
                meta["solution_space_default"] = normalize_solution_space_cm(
                    payload["solution_space_default"], default=0 if paper_type == "exam_19" else 7,
                )

            paper = Paper(
                title=title,
                subtitle=subtitle,
                paper_type=paper_type,
                total_score=total_score,
                metadata_json=json.dumps(meta)
            )
            db.add(paper)
            db.flush()

            for idx, (qid, score) in enumerate(normalized_items):
                pq = PaperQuestion(
                    paper_id=paper.id,
                    question_id=qid,
                    order_index=idx + 1,
                    score=score
                )
                db.add(pq)
                question = question_map[qid]
                question.usage_count = (question.usage_count or 0) + 1

            db.commit()
            schedule_database_export(background_tasks, operation="save_paper")
            return {"status": "success", "message": "试卷保存成功！", "paper_id": paper.id}
        except (TypeError, ValueError) as e:
            db.rollback()
            return JSONResponse(
                content={"status": "error", "message": str(e)}, status_code=400
            )
        except Exception as e:
            db.rollback()
            return JSONResponse(content={"status": "error", "message": f"保存试卷失败: {str(e)}"}, status_code=500)

    @router.get("/api/papers")
    def list_papers(db: Session = Depends(get_db)):
        """获取所有历史试卷列表"""
        try:
            rows = (
                db.query(Paper, func.count(PaperQuestion.id))
                .outerjoin(PaperQuestion, PaperQuestion.paper_id == Paper.id)
                .group_by(Paper.id)
                .order_by(Paper.created_at.desc())
                .all()
            )
            result = []
            for p, q_count in rows:
                d = p.to_dict()
                d["question_count"] = int(q_count)
                result.append(d)
            return {"status": "success", "data": result}
        except Exception as e:
            return JSONResponse(content={"status": "error", "message": str(e)}, status_code=500)

    @router.get("/api/papers/{paper_id}")
    def get_paper_detail(paper_id: int, db: Session = Depends(get_db)):
        """获取单张试卷的详细信息及关联题目列表（用于一键载入）"""
        try:
            paper = db.query(Paper).filter(Paper.id == paper_id).first()
            if not paper:
                return JSONResponse(content={"status": "error", "message": "试卷不存在"}, status_code=404)

            rows = (
                db.query(PaperQuestion, Question)
                .join(Question, Question.id == PaperQuestion.question_id)
                .filter(PaperQuestion.paper_id == paper_id)
                .order_by(PaperQuestion.order_index.asc())
                .all()
            )

            try:
                stored_meta = json.loads(paper.metadata_json or "{}")
            except (TypeError, ValueError):
                stored_meta = {}
            if not isinstance(stored_meta, dict):
                stored_meta = {}
            stored_overrides = stored_meta.get("question_overrides")
            if not isinstance(stored_overrides, dict):
                stored_overrides = {}
            result = paper.to_dict()
            if "solution_space_default" in stored_meta:
                result["solution_space_default"] = normalize_solution_space_cm(
                    stored_meta["solution_space_default"], default=0 if paper.paper_type == "exam_19" else 7,
                )

            def saved_overrides(question_id):
                entry = stored_overrides.get(str(question_id))
                if isinstance(entry, dict):
                    try:
                        return paper_question_overrides(entry)
                    except ValueError:
                        pass
                return {}

            questions_list = [
                {
                    **saved_overrides(question.id),
                    "id": question.id,
                    "score": paper_question.score,
                    "question": question.to_dict(get_active_version_code()),
                }
                for paper_question, question in rows
            ]

            result["questions"] = questions_list
            return {"status": "success", "data": result}
        except Exception as e:
            return JSONResponse(content={"status": "error", "message": str(e)}, status_code=500)

    @router.delete("/api/papers/{paper_id}")
    def delete_paper(paper_id: int, background_tasks: BackgroundTasks, db: Session = Depends(get_db)):
        """删除指定的历史试卷，并同步扣减关联题目的 usage_count"""
        try:
            paper = db.query(Paper).filter(Paper.id == paper_id).first()
            if not paper:
                return JSONResponse(content={"status": "error", "message": "试卷不存在"}, status_code=404)

            pqs = db.query(PaperQuestion).filter(PaperQuestion.paper_id == paper_id).all()
            reference_counts = {}
            for paper_question in pqs:
                reference_counts[paper_question.question_id] = (
                    reference_counts.get(paper_question.question_id, 0) + 1
                )
            questions = db.query(Question).filter(
                Question.id.in_(reference_counts)
            ).all()
            for question in questions:
                if question.usage_count:
                    question.usage_count = max(
                        0,
                        question.usage_count - reference_counts.get(question.id, 0),
                    )

            db.query(PaperQuestion).filter(PaperQuestion.paper_id == paper_id).delete()
            db.delete(paper)
            db.commit()
            schedule_database_export(background_tasks, operation="delete_paper")
            return {"status": "success", "message": "试卷记录已成功删除"}
        except Exception as e:
            db.rollback()
            return JSONResponse(content={"status": "error", "message": str(e)}, status_code=500)

    return router

class PaperExportValidationError(ValueError):
    """Raised when a paper export request cannot describe a complete paper."""


def prepare_paper_export_questions(questions_input, db: Session, get_active_version_code: Callable[[], str]) -> list[dict]:
    """Validate an export cart and hydrate every referenced question in order."""
    if not isinstance(questions_input, list) or not questions_input:
        raise PaperExportValidationError("卷面为空，试卷中至少需要包含一道题目。")
    if len(questions_input) > 200:
        raise PaperExportValidationError("单份试卷不能超过 200 道题。")

    normalized_items = []
    seen_question_ids = set()
    for item in questions_input:
        if not isinstance(item, dict):
            raise PaperExportValidationError("试卷题目数据格式不正确。")
        raw_question_id = item.get("id")
        if isinstance(raw_question_id, bool):
            raise PaperExportValidationError("试卷中包含无效的题目 ID。")
        if isinstance(raw_question_id, int):
            question_id = raw_question_id
        elif isinstance(raw_question_id, str) and raw_question_id.strip().isdigit():
            question_id = int(raw_question_id.strip())
        else:
            raise PaperExportValidationError("试卷中包含无效的题目 ID。")
        if question_id <= 0:
            raise PaperExportValidationError("试卷中包含无效的题目 ID。")
        if question_id in seen_question_ids:
            raise PaperExportValidationError("同一道题不能在一份试卷中重复出现。")
        seen_question_ids.add(question_id)
        normalized_items.append((item, question_id))

    questions_db = db.query(Question).filter(
        Question.id.in_(seen_question_ids)
    ).all()
    question_map = {question.id: question.to_dict(get_active_version_code()) for question in questions_db}
    refs_by_id = reference_payloads(db, questions_db)
    if seen_question_ids - set(question_map):
        raise PaperExportValidationError("试卷中包含已删除或不存在的题目。")

    questions_data = []
    for item, question_id in normalized_items:
        question_data = dict(question_map[question_id])
        question_data["question_references"] = refs_by_id.get(question_id, [])
        question_data = export_reference_text(question_data)
        if item.get("figure_align"):
            question_data["figure_align"] = item.get("figure_align")
        if isinstance(item.get("figure_align_custom"), bool):
            question_data["figure_align_custom"] = item.get("figure_align_custom")
        if (
            isinstance(item.get("figure_size"), str)
            and item.get("figure_size") in FIGURE_SIZE_VALUES
        ):
            question_data["figure_size"] = item.get("figure_size")
        try:
            score = int(item.get("score", 5))
        except (TypeError, ValueError) as exc:
            raise PaperExportValidationError("试卷中包含无效的题目分值。") from exc
        export_item = {"question": question_data, "score": score}
        try:
            export_item.update(paper_question_overrides(item))
        except ValueError as exc:
            raise PaperExportValidationError(str(exc)) from exc
        questions_data.append(export_item)
    return questions_data
