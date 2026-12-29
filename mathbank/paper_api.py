"""Question basket and saved-paper routes for the MathBank workbench."""

import json
from collections.abc import Callable

from fastapi import APIRouter, BackgroundTasks, Depends
from fastapi.responses import JSONResponse
from sqlalchemy import func
from sqlalchemy.orm import Session

from mathbank.database import Paper, PaperQuestion, Question, get_db
from mathbank.library_maintenance import sync_usage_counts
from mathbank.paper_layout import (
    ANSWER_MODES, normalize_solution_space_cm, normalized_paper_items, paper_answer_mode, paper_question_overrides,
)
from mathbank.question_ordering import sequence_mapping
from mathbank.question_reads import paper_questions_by_id, question_detail_load_options
from mathbank.question_references import reference_payloads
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
            parts = (part.strip() for part in ids.split(","))
            numeric_ids = (int(part) for part in parts if part.isdecimal() and len(part) <= 19)
            id_list = [qid for qid in numeric_ids if 0 < qid < 2**63]
            if not id_list:
                return {"status": "success", "data": []}
            version = get_active_version_code()
            questions = paper_questions_by_id(db, id_list)
            refs_by_id = reference_payloads(db, questions.values())
            seq_map = sequence_mapping(db, questions)
            q_map = {
                qid: {**q.to_dict(version), "question_references": refs_by_id.get(qid, []), "seq_num": seq_map.get(qid)}
                for qid, q in questions.items()
            }
            result = [q_map[qid] for qid in id_list if qid in q_map]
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
            if paper_type not in ("exam", "quiz", "exam_19"):
                raise ValueError("不支持的试卷模板。")
            items = normalized_paper_items(questions_payload)
            existing = {qid for qid, in db.query(Question.id).filter(Question.id.in_(items))}
            if len(existing) != len(items):
                raise ValueError("试卷中包含已删除或不存在的题目。")
            question_overrides = {}
            for question_id, (item, _) in items.items():
                overrides = paper_question_overrides(item)
                if overrides:
                    question_overrides[str(question_id)] = overrides

            total_score = sum(score for _, score in items.values())

            meta = dict(payload["metadata"]) if isinstance(payload.get("metadata"), dict) else {}
            meta["show_secret"] = payload.get("show_secret", True)
            meta["show_notice"] = payload.get("show_notice", True)
            meta["section_order"] = normalize_section_order(payload.get("section_order", meta.get("section_order")))
            meta["answer_mode"] = paper_answer_mode(payload.get("answer_mode", meta.get("answer_mode")))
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

            paper_id = paper.id
            db.add_all(
                PaperQuestion(paper_id=paper_id, question_id=qid, order_index=index, score=score)
                for index, (qid, (_, score)) in enumerate(items.items(), start=1)
            )
            db.flush()
            sync_usage_counts(db, items)
            db.commit()
            schedule_database_export(background_tasks, operation="save_paper")
            return {"status": "success", "message": "试卷保存成功！", "paper_id": paper_id}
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
                .options(*question_detail_load_options())
                .join(Question, Question.id == PaperQuestion.question_id)
                .filter(PaperQuestion.paper_id == paper_id)
                .order_by(PaperQuestion.order_index.asc())
                .all()
            )

            stored_meta = paper.read_metadata()
            stored_overrides = stored_meta.get("question_overrides")
            if not isinstance(stored_overrides, dict):
                stored_overrides = {}
            result = paper.to_dict(metadata=stored_meta)
            mode = stored_meta.get("answer_mode")
            result["answer_mode"] = mode if mode in ANSWER_MODES else "with_questions"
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

            version = get_active_version_code()
            questions_list = [
                {
                    **saved_overrides(question.id),
                    "id": question.id,
                    "score": paper_question.score,
                    "question": question.to_dict(version),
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

            links = db.query(PaperQuestion).filter(PaperQuestion.paper_id == paper_id)
            question_ids = {qid for qid, in links.with_entities(PaperQuestion.question_id)}
            links.delete(synchronize_session=False)
            if question_ids:
                sync_usage_counts(db, question_ids)
            db.delete(paper)
            db.commit()
            schedule_database_export(background_tasks, operation="delete_paper")
            return {"status": "success", "message": "试卷记录已成功删除"}
        except Exception as e:
            db.rollback()
            return JSONResponse(content={"status": "error", "message": str(e)}, status_code=500)

    return router
