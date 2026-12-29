"""Question write endpoints, including transaction rollback and post-commit work."""

import json
import re
import uuid
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, BackgroundTasks, Depends, Form, HTTPException
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from mathbank.asset_lifecycle import serialize_asset_lifecycle
from mathbank.database import (
    FIGURE_ALIGN_VALUES, FIGURE_SIZE_VALUES, Question, QuestionCurriculum,
    QuestionFingerprint as StoredQuestionFingerprint, get_db, normalize_figure_size,
)
from mathbank.document_project_import import prepare_project_import, project_import_guard, record_project_import
from mathbank.fillin import normalize_fillin_macro
from mathbank.knowledge_points import normalize_question_points, replace_question_points
from mathbank.question_assets import rewrite_image_layout_paths, rewrite_question_asset_paths
from mathbank.question_duplicate_service import (
    duplicate_candidate_preview, duplicate_candidate_questions, exact_duplicate_ids,
    fingerprint_for_question, upsert_question_fingerprint,
)
from mathbank.question_ordering import sequence_mapping
from mathbank.question_reads import edit_revision, question_detail_payload
from mathbank.question_references import sync_question_references, sync_question_source_labels
from mathbank.question_write_assets import rollback_question_asset_promotions
from mathbank.sub_knowledge import normalize_sub_knowledge


def committed_question_response(
    db: Session,
    db_question: Question,
    question_id: int,
    *,
    operation: str,
    get_active_version_code,
) -> dict:
    """Serialize a committed write without ever misreporting it as failed."""

    try:
        db.refresh(db_question)
        seq_map = sequence_mapping(db, [question_id])
        question = question_detail_payload(
            db, db_question, get_active_version_code(), seq_num=seq_map.get(question_id),
        )
        return {"status": "success", "question": question}
    except Exception as exc:
        # The durable transaction is already complete.  End any failed read
        # transaction and return enough identity for the client to continue;
        # a later list/detail refresh can obtain the full representation.
        try:
            db.rollback()
        except Exception:
            pass
        print(
            f"[Question Write] Post-commit {operation} response degraded "
            f"(type={type(exc).__name__})."
        )
        return {"status": "success", "question": {"id": question_id}}


def duplicate_review_required_response(
    db: Session,
    *,
    fingerprint,
    question_ids: list[int],
    message: str,
    code: str = "duplicate_review_required",
):
    questions = duplicate_candidate_questions(db, question_ids)
    seq_map = sequence_mapping(db, question_ids)
    return JSONResponse(
        status_code=409,
        content={
            "status": "error",
            "code": code,
            "message": message,
            "snapshot_hash": fingerprint.content_revision_hash,
            "candidates": [
                duplicate_candidate_preview(question, seq_map.get(question.id))
                for question in questions
            ],
        },
    )


def _duplicate_confirmation(snapshot_hash, override):
    snapshot_hash = str(snapshot_hash or "").strip()
    override = str(override or "").strip()
    if override not in {"", "independent"}:
        raise ValueError("无效的查重处理方式")
    if override and not snapshot_hash:
        raise ValueError("独立保存确认缺少题目快照")
    if snapshot_hash and not re.fullmatch(r"[0-9a-f]{64}", snapshot_hash):
        raise ValueError("查重题目快照格式无效")
    return snapshot_hash, override


def _duplicate_conflict(db, question_id, fingerprint, snapshot_hash, override, *, message):
    if not snapshot_hash or fingerprint is None:
        return None
    if snapshot_hash != fingerprint.content_revision_hash:
        return duplicate_review_required_response(
            db, fingerprint=fingerprint, question_ids=[],
            message="题目在查重后已发生变化，请重新查重后保存。", code="duplicate_snapshot_stale",
        )
    exact_ids = exact_duplicate_ids(db, fingerprint, exclude_id=question_id)
    if exact_ids and override != "independent":
        return duplicate_review_required_response(
            db, fingerprint=fingerprint, question_ids=exact_ids, message=message,
        )
    return None


def _merge_association_groups(db, question, target):
    group, target_group = question.association_group_id, target.association_group_id
    if not group and not target_group:
        new_group = str(uuid.uuid4())
        question.association_group_id = new_group
        target.association_group_id = new_group
    elif group and not target_group:
        target.association_group_id = group
    elif not group and target_group:
        question.association_group_id = target_group
    elif group != target_group:
        db.query(Question).filter(Question.association_group_id == group).update(
            {Question.association_group_id: target_group}, synchronize_session=False,
        )
        question.association_group_id = target_group


def stage_question_creation(db, *, knowledge_points, sub_knowledge="[]", **fields):
    """Create a new row for web or assistant intake. Never accept a target row from the caller."""
    question = Question(figure_align="right", figure_align_custom=False, figure_size="auto")
    return _stage_question_write(
        db, question, knowledge_points="[]" if knowledge_points is None else knowledge_points,
        sub_knowledge=sub_knowledge, **fields,
    )


def _stage_question_write(
    db, question, *, assets, asset_promotions, asset_path_map, active_version, content, question_type,
    category_compulsory, category_chapter, category_knowledge, difficulty, source,
    answer_markdown, review, image_paths, knowledge_points, duplicate_snapshot_hash, sub_knowledge,
    tikz_code="", content_tikz_assets=None, tikz_reference_image_path="", answer_tikz_assets="[]",
    figure_align="right", figure_align_custom=False, figure_size="auto", image_layouts="{}", tags="",
    related_question_id="", duplicate_override="", strict_fingerprint=False,
):
    """Stage one write. The caller owns commit, rollback and file compensation."""
    creating = question.id is None
    # On an edit, omitted selections and layout settings retain the saved value.
    paths = normalize_sub_knowledge(sub_knowledge) if sub_knowledge is not None else None
    points = normalize_question_points(json.loads(knowledge_points), db) if knowledge_points is not None else None
    snapshot, override = _duplicate_confirmation(duplicate_snapshot_hash, duplicate_override)
    if figure_size is not None:
        figure_size = str(figure_size).strip()
        if figure_size not in FIGURE_SIZE_VALUES:
            raise ValueError("无效的插图尺寸")
        question.figure_size = figure_size
    if figure_align in FIGURE_ALIGN_VALUES:
        question.figure_align = figure_align
    if figure_align_custom is not None:
        question.figure_align_custom = bool(figure_align_custom)

    (
        question.content, question.answer_markdown, question.image_paths, question.tikz_code,
        question.tikz_reference_image_path, question.content_tikz_assets, question.answer_tikz_assets,
    ) = assets.prepare_question_assets(
        normalize_fillin_macro(content), answer_markdown, image_paths, content_tikz_assets,
        tikz_reference_image_path, answer_tikz_assets, tikz_code, review=review,
        promotion_log=asset_promotions, path_map=asset_path_map,
    )
    question.review = rewrite_question_asset_paths(review, asset_path_map)
    question.image_layouts = rewrite_image_layout_paths(
        image_layouts if image_layouts is not None else question.image_layouts, asset_path_map,
    )
    question.question_type = question_type
    question.category_compulsory = category_compulsory
    question.category_chapter = category_chapter
    question.category_knowledge = category_knowledge
    if difficulty is not None:
        question.difficulty = difficulty
    question.source = source
    question.tags = tags

    if related_question_id and related_question_id.strip():
        target_id = int(related_question_id)
        if target_id and target_id != question.id:
            target = db.get(Question, target_id)
            if target is not None:
                _merge_association_groups(db, question, target)

    if creating:
        db.add(question)
    db.flush()
    warning, conflict = _index_question_write(
        db, question, assets, snapshot, override, creating=creating, strict=strict_fingerprint,
    )
    if conflict is not None:
        return question, warning, conflict

    mapping = None if creating else db.query(QuestionCurriculum).filter_by(
        question_id=question.id, version_code=active_version,
    ).first()
    if mapping is None:
        mapping = QuestionCurriculum(question_id=question.id, version_code=active_version)
        db.add(mapping)
    mapping.compulsory = category_compulsory
    mapping.chapter = category_chapter
    mapping.knowledge = category_knowledge
    if paths is not None:
        mapping.sub_knowledge = paths
    if points is not None:
        replace_question_points(question, points, db)
    sync_question_source_labels(db, question)
    sync_question_references(db, question)
    return question, warning, None


def _index_question_write(db, question, assets, snapshot, override, *, creating, strict):
    """Only fingerprint generation can fail open. Conflicts and SQL failures abort the write."""
    try:
        fingerprint = fingerprint_for_question(
            question=question, uploads_dir=assets.uploads_dir, url_prefix=assets.upload_url_prefix,
        )
    except Exception as exc:
        if strict:
            raise
        if not creating:
            # No previously-ready index may survive a change to its source.
            db.query(StoredQuestionFingerprint).filter_by(question_id=question.id).delete(synchronize_session=False)
        action = "保存" if creating else "更新"
        print(f"[Duplicate Index] Fingerprint failed open (type={type(exc).__name__}); background backfill will retry.")
        return f"题目已{action}，但本次查重指纹未生成；后台将尝试补建，失败时下次启动继续。", None
    conflict = _duplicate_conflict(
        db, question.id, fingerprint, snapshot, override,
        message="入库前发现新的疑似已收录题，请核对后再决定。" if creating else "更新后的题目与题库已有题相同，请核对后再决定。",
    )
    if conflict is None:
        upsert_question_fingerprint(db, question, fingerprint)
    return "", conflict


def create_question_write_routers(
    *, get_assets, get_document_projects, get_active_version_code, require_expected_curriculum_version,
    serialize_curriculum_write, schedule_database_export, schedule_question_fingerprint_retry,
):
    """Keep the read-only associated-questions route between the two write groups."""
    write_router = APIRouter()
    association_router = APIRouter()

    def finish_write(db, db_question, question_id, background_tasks, operation, warning, asset_path_map):
        schedule_database_export(background_tasks, operation=operation)
        if warning:
            schedule_question_fingerprint_retry(background_tasks, question_id=question_id, operation=operation)
        response = committed_question_response(
            db, db_question, question_id, operation=operation, get_active_version_code=get_active_version_code,
        )
        if warning:
            response["warning"] = warning
        if asset_path_map:
            response["asset_path_map"] = asset_path_map
        return response

    @write_router.post("/api/questions")
    @serialize_asset_lifecycle
    @serialize_curriculum_write
    @project_import_guard(get_document_projects)
    def create_question(
        background_tasks: BackgroundTasks,
        content: str = Form(...),
        question_type: str = Form(...),
        category_compulsory: str = Form(""),
        category_chapter: str = Form(""),
        category_knowledge: str = Form(""),
        sub_knowledge: str = Form("[]"),
        knowledge_points: Optional[str] = Form(None),
        expected_version_code: Optional[str] = Form(None),
        difficulty: str = Form(...),
        source: str = Form(""),
        answer_markdown: str = Form(""),
        review: str = Form(""),
        tikz_code: str = Form(""),
        content_tikz_assets: Optional[str] = Form(None),
        tikz_reference_image_path: str = Form(""),
        answer_tikz_assets: str = Form("[]"),
        figure_align: str = Form("right"),
        figure_align_custom: bool = Form(False),
        figure_size: str = Form("auto"),
        image_layouts: str = Form("{}"),
        tags: str = Form(""),
        related_question_id: str = Form(""),
        image_paths: str = Form("[]"),  # JSON array string
        duplicate_snapshot_hash: str = Form(""),
        duplicate_override: str = Form(""),
        import_project_id: str = Form(""),
        import_card_id: str = Form(""),
        import_draft_revision: Optional[int] = Form(None),
        db: Session = Depends(get_db)
    ):
        require_expected_curriculum_version(expected_version_code)
        assets = get_assets()
        asset_promotions: list[tuple[Path, Path]] = []
        asset_path_map: dict[str, str] = {}
        # The project receipt and the staged question must cover the same submitted fields.
        fields = dict(
            content=content, question_type=question_type, category_compulsory=category_compulsory,
            category_chapter=category_chapter, category_knowledge=category_knowledge, difficulty=difficulty,
            source=source, answer_markdown=answer_markdown, review=review, image_paths=image_paths,
            knowledge_points=knowledge_points, sub_knowledge=sub_knowledge,
            tikz_code=tikz_code, content_tikz_assets=content_tikz_assets,
            tikz_reference_image_path=tikz_reference_image_path, answer_tikz_assets=answer_tikz_assets,
            figure_align=figure_align, figure_align_custom=figure_align_custom, figure_size=figure_size,
            image_layouts=image_layouts, tags=tags, related_question_id=related_question_id,
        )
        try:
            project_digest, existing_question_id = prepare_project_import(
                db, get_document_projects(), import_project_id, import_card_id, import_draft_revision, fields,
            )
            if existing_question_id is not None:
                return committed_question_response(
                    db, db.get(Question, existing_question_id), existing_question_id,
                    operation="project_import_replay", get_active_version_code=get_active_version_code,
                )
            db_question, duplicate_warning, conflict = stage_question_creation(
                db, assets=assets, asset_promotions=asset_promotions, asset_path_map=asset_path_map,
                active_version=get_active_version_code(), duplicate_snapshot_hash=duplicate_snapshot_hash,
                duplicate_override=duplicate_override, **fields,
            )
            if conflict is not None:
                db.rollback()
                rollback_question_asset_promotions(asset_promotions)
                return conflict
            committed_question_id = db_question.id
            record_project_import(db, project_id=import_project_id, card_id=import_card_id,
                revision=import_draft_revision, digest=project_digest, question_id=committed_question_id)
            db.commit()
        except HTTPException:
            db.rollback()
            rollback_question_asset_promotions(asset_promotions)
            raise
        except Exception as e:
            db.rollback()
            rollback_question_asset_promotions(asset_promotions)
            raise HTTPException(status_code=400, detail=f"保存题目失败: {str(e)}")

        # Everything below is compensating or response work after the durable
        # success boundary; none of it may turn the write into a misleading 400.
        return finish_write(
            db, db_question, committed_question_id, background_tasks, "create_question", duplicate_warning, asset_path_map,
        )

    @write_router.put("/api/questions/{question_id}")
    @serialize_asset_lifecycle
    @serialize_curriculum_write
    def update_question(
        question_id: int,
        background_tasks: BackgroundTasks,
        content: str = Form(...),
        question_type: str = Form(...),
        expected_edit_revision: Optional[str] = Form(None),
        category_compulsory: str = Form(""),
        category_chapter: str = Form(""),
        category_knowledge: str = Form(""),
        sub_knowledge: Optional[str] = Form(None),
        knowledge_points: Optional[str] = Form(None),
        expected_version_code: Optional[str] = Form(None),
        difficulty: Optional[str] = Form(None),
        source: str = Form(""),
        answer_markdown: str = Form(""),
        review: str = Form(""),
        tikz_code: str = Form(""),
        content_tikz_assets: Optional[str] = Form(None),
        tikz_reference_image_path: str = Form(""),
        answer_tikz_assets: str = Form("[]"),
        figure_align: str = Form("right"),
        figure_align_custom: Optional[bool] = Form(None),
        figure_size: Optional[str] = Form(None),
        image_layouts: Optional[str] = Form(None),
        tags: str = Form(""),
        related_question_id: str = Form(""),
        image_paths: str = Form("[]"),
        duplicate_snapshot_hash: str = Form(""),
        duplicate_override: str = Form(""),
        db: Session = Depends(get_db)
    ):
        require_expected_curriculum_version(expected_version_code)
        db_question = db.query(Question).filter(Question.id == question_id).first()
        if not db_question:
            raise HTTPException(status_code=404, detail="未找到对应的题目")

        if expected_edit_revision is not None and expected_edit_revision != edit_revision(db_question):
            raise HTTPException(status_code=409, detail="其他设备已修改此题。当前输入已保留，请对照最新题目后再保存。")

        assets = get_assets()
        asset_promotions: list[tuple[Path, Path]] = []
        asset_path_map: dict[str, str] = {}
        try:
            old_images = set(db_question.image_paths)
            _, duplicate_warning, conflict = _stage_question_write(
                db, db_question, assets=assets, asset_promotions=asset_promotions, asset_path_map=asset_path_map,
                active_version=get_active_version_code(), content=content, question_type=question_type,
                category_compulsory=category_compulsory, category_chapter=category_chapter,
                category_knowledge=category_knowledge, difficulty=difficulty, source=source,
                answer_markdown=answer_markdown, review=review, image_paths=image_paths,
                knowledge_points=knowledge_points, sub_knowledge=sub_knowledge, tikz_code=tikz_code,
                content_tikz_assets=content_tikz_assets, tikz_reference_image_path=tikz_reference_image_path,
                answer_tikz_assets=answer_tikz_assets, figure_align=figure_align, figure_align_custom=figure_align_custom,
                figure_size=figure_size, image_layouts=image_layouts, tags=tags, related_question_id=related_question_id,
                duplicate_snapshot_hash=duplicate_snapshot_hash, duplicate_override=duplicate_override,
            )
            if conflict is not None:
                db.rollback()
                rollback_question_asset_promotions(asset_promotions)
                return conflict
            removed_images = old_images.difference(db_question.image_paths)
            db.commit()
        except Exception as e:
            db.rollback()
            rollback_question_asset_promotions(asset_promotions)
            raise HTTPException(status_code=400, detail=f"更新题目失败: {str(e)}")

        # The question is already durably updated at this point.  Best-effort
        # cleanup and response assembly must not turn success into a false failure.
        try:
            assets.delete_unreferenced_question_assets(db, removed_images)
        except Exception as cleanup_exc:
            print(
                "[Storage Cleanup] Post-commit update cleanup failed "
                f"(type={type(cleanup_exc).__name__}); it will be retried by "
                "the startup orphan cleanup."
            )
        return finish_write(
            db, db_question, question_id, background_tasks, "update_question", duplicate_warning, asset_path_map,
        )

    @write_router.post("/api/questions/{question_id}/figure_align")
    def update_question_figure_align(
        question_id: int,
        background_tasks: BackgroundTasks,
        figure_align: str = Form("right"),
        db: Session = Depends(get_db)
    ):
        db_question = db.query(Question).filter(Question.id == question_id).first()
        if not db_question:
            raise HTTPException(status_code=404, detail="未找到对应的题目")
        if figure_align not in FIGURE_ALIGN_VALUES:
            figure_align = "right"
        db_question.figure_align = figure_align
        db_question.figure_align_custom = True
        db.commit()
        db.refresh(db_question)
        schedule_database_export(background_tasks, operation="update_figure_align")
        return {
            "status": "success",
            "question_id": question_id,
            "figure_align": figure_align,
            "figure_align_custom": True,
        }

    @write_router.post("/api/questions/{question_id}/figure_layout")
    def update_question_figure_layout(
        question_id: int,
        background_tasks: BackgroundTasks,
        figure_align: str = Form(...),
        figure_size: str = Form(...),
        db: Session = Depends(get_db),
    ):
        db_question = db.query(Question).filter(Question.id == question_id).first()
        if not db_question:
            raise HTTPException(status_code=404, detail="未找到对应的题目")
        if figure_align not in FIGURE_ALIGN_VALUES:
            raise HTTPException(status_code=400, detail="无效的插图排版位置")
        figure_size = str(figure_size or "").strip()
        if figure_size not in FIGURE_SIZE_VALUES:
            raise HTTPException(status_code=400, detail="无效的插图尺寸")
        db_question.figure_align = figure_align
        db_question.figure_align_custom = True
        db_question.figure_size = figure_size
        db.commit()
        db.refresh(db_question)
        schedule_database_export(background_tasks, operation="update_figure_layout")
        return {
            "status": "success",
            "question_id": question_id,
            "figure_align": db_question.figure_align,
            "figure_align_custom": True,
            "figure_size": normalize_figure_size(db_question.figure_size),
        }

    @association_router.post("/api/questions/{question_id}/associate")
    def associate_questions_endpoint(
        background_tasks: BackgroundTasks,
        question_id: int,
        target_id: int = Form(...),
        db: Session = Depends(get_db)
    ):
        q1 = db.query(Question).filter(Question.id == question_id).first()
        q2 = db.query(Question).filter(Question.id == target_id).first()
        if not q1 or not q2:
            raise HTTPException(status_code=404, detail="未找到对应题目")

        if q1.id == q2.id:
            raise HTTPException(status_code=400, detail="不能自己和自己关联")

        try:
            _merge_association_groups(db, q1, q2)
            db.commit()

            # Auto export database to files for Git synchronization and AI referencing (Async Background Task)
            schedule_database_export(background_tasks, operation="associate_questions")

            return {"status": "success", "message": "关联成功"}
        except Exception as e:
            db.rollback()
            raise HTTPException(status_code=400, detail=f"关联失败: {str(e)}")

    @association_router.delete("/api/questions/{question_id}/associated")
    def remove_association(
        question_id: int,
        background_tasks: BackgroundTasks,
        db: Session = Depends(get_db)
    ):
        """Remove a question from its association group (bidirectional)."""
        q = db.query(Question).filter(Question.id == question_id).first()
        if not q:
            raise HTTPException(status_code=404, detail="未找到题目")

        grp = q.association_group_id
        if not grp or grp.strip() == "":
            return {"status": "success", "message": "该题目无关联关系"}

        try:
            # Clear this question's group ID
            q.association_group_id = ""

            # If only one other question remains in the group, clear its group too (no point in a group of one)
            remaining = db.query(Question).filter(
                Question.association_group_id == grp,
                Question.id != question_id
            ).all()

            if len(remaining) == 1:
                remaining[0].association_group_id = ""

            db.commit()

            # Auto export database to files for Git synchronization and AI referencing (Async Background Task)
            schedule_database_export(background_tasks, operation="remove_association")

            return {"status": "success", "message": "已成功解除所有关联"}
        except Exception as e:
            db.rollback()
            raise HTTPException(status_code=400, detail=f"解除关联失败: {str(e)}")

    return write_router, association_router
