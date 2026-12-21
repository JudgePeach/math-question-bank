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
    build_prepared_question_fingerprint, exact_duplicate_ids, prompt_visible_image_paths, upsert_question_fingerprint,
)
from mathbank.question_ordering import sequence_mapping
from mathbank.question_reads import edit_revision
from mathbank.question_references import (
    reference_payloads, sync_question_references, sync_question_source_labels,
)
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
        question = db_question.to_dict(get_active_version_code())
        question["edit_revision"] = edit_revision(db_question)
        question["question_references"] = reference_payloads(db, [db_question]).get(question_id, [])
        question["version_code"] = get_active_version_code()
        question["active_version_code"] = get_active_version_code()
        question["seq_num"] = seq_map.get(question_id)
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
    questions = db.query(Question).filter(Question.id.in_(question_ids)).all()
    seq_map = sequence_mapping(db, question_ids)
    return JSONResponse(
        status_code=409,
        content={
            "status": "error",
            "code": code,
            "message": message,
            "snapshot_hash": fingerprint.content_revision_hash,
            "candidates": [
                {
                    "id": question.id,
                    "seq_num": seq_map.get(question.id),
                    "content": str(question.content or "")[:500],
                    "content_truncated": len(str(question.content or "")) > 500,
                    "source": question.source or "",
                    "question_type": question.question_type or "",
                    "image_paths": prompt_visible_image_paths(question)[:4],
                }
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


def stage_question_creation(
    db, *, assets, asset_promotions, asset_path_map, active_version, content, question_type,
    category_compulsory, category_chapter, category_knowledge, difficulty, source,
    answer_markdown, review, image_paths, knowledge_points, duplicate_snapshot_hash,
    sub_knowledge="[]", tikz_code="", content_tikz_assets=None, tikz_reference_image_path="",
    answer_tikz_assets="[]", figure_align="right", figure_align_custom=False, figure_size="auto",
    image_layouts="{}", tags="", related_question_id="", duplicate_override="", strict_fingerprint=False,
):
    """Stage one normal creation. The caller owns both commit and file compensation."""
    duplicate_warning = ""
    parsed_sub_knowledge = normalize_sub_knowledge(sub_knowledge)
    parsed_knowledge_points = normalize_question_points(
        json.loads(knowledge_points) if knowledge_points is not None else [], db,
    )
    duplicate_snapshot_hash, duplicate_override = _duplicate_confirmation(
        duplicate_snapshot_hash, duplicate_override,
    )
    figure_size = str(figure_size or "").strip()
    if figure_size not in FIGURE_SIZE_VALUES:
        raise ValueError("无效的插图尺寸")
    # 规范化填空题下划线为 \fillin 宏
    content = normalize_fillin_macro(content)

    (
        content,
        answer_markdown,
        parsed_img_paths,
        parsed_tikz_code,
        parsed_tikz_reference_image_path,
        parsed_content_tikz_assets,
        parsed_answer_tikz_assets,
    ) = assets.prepare_question_assets(
        content,
        answer_markdown,
        image_paths,
        content_tikz_assets,
        tikz_reference_image_path,
        answer_tikz_assets,
        tikz_code,
        review=review,
        promotion_log=asset_promotions,
        path_map=asset_path_map,
    )
    review = rewrite_question_asset_paths(review, asset_path_map)

    db_question = Question(
        content=content,
        question_type=question_type,
        category_compulsory=category_compulsory,
        category_chapter=category_chapter,
        category_knowledge=category_knowledge,
        difficulty=difficulty,
        source=source,
        answer_markdown=answer_markdown,
        review=review,
        tikz_code=parsed_tikz_code,
        tikz_reference_image_path=parsed_tikz_reference_image_path,
        figure_align=figure_align if figure_align in FIGURE_ALIGN_VALUES else "right",
        figure_align_custom=bool(figure_align_custom),
        figure_size=figure_size,
        tags=tags
    )
    db_question.image_layouts = rewrite_image_layout_paths(image_layouts, asset_path_map)
    db_question.image_paths = parsed_img_paths
    db_question.content_tikz_assets = parsed_content_tikz_assets
    db_question.answer_tikz_assets = parsed_answer_tikz_assets

    # Handle related question association (transitive relation)
    related_id_int = int(related_question_id) if related_question_id and related_question_id.strip() else None
    if related_id_int:
        q_related = db.query(Question).filter(Question.id == related_id_int).first()
        if q_related:
            _merge_association_groups(db, db_question, q_related)

    db.add(db_question)
    db.flush()

    try:
        question_fingerprint = build_prepared_question_fingerprint(
            uploads_dir=assets.uploads_dir, url_prefix=assets.upload_url_prefix,
            content=content,
            answer_markdown=answer_markdown,
            question_type=question_type,
            image_paths=parsed_img_paths,
            content_tikz_assets=parsed_content_tikz_assets,
            answer_tikz_assets=parsed_answer_tikz_assets,
            tikz_code=parsed_tikz_code,
            tikz_reference_image_path=parsed_tikz_reference_image_path,
            review=review,
        )
    except Exception as fingerprint_exc:
        if strict_fingerprint:
            raise
        question_fingerprint = None
        duplicate_warning = "题目已保存，但本次查重指纹未生成；后台将尝试补建，失败时下次启动继续。"
        print(
            "[Duplicate Index] Create fingerprint failed open "
            f"(type={type(fingerprint_exc).__name__}); background backfill will retry."
        )
    conflict = _duplicate_conflict(
        db, db_question.id, question_fingerprint, duplicate_snapshot_hash, duplicate_override,
        message="入库前发现新的疑似已收录题，请核对后再决定。",
    )
    if conflict is not None:
        return db_question, duplicate_warning, conflict
    if question_fingerprint is not None:
        upsert_question_fingerprint(db, db_question, question_fingerprint)

    # Save the question and its active curriculum mirror atomically.
    curriculum_map = QuestionCurriculum(
        question_id=db_question.id,
        version_code=active_version,
        compulsory=category_compulsory,
        chapter=category_chapter,
        knowledge=category_knowledge
    )
    curriculum_map.sub_knowledge = parsed_sub_knowledge
    db.add(curriculum_map)
    replace_question_points(db_question, parsed_knowledge_points, db)
    sync_question_source_labels(db, db_question)
    sync_question_references(db, db_question)
    return db_question, duplicate_warning, None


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
        duplicate_warning = ""
        project_digest = None
        try:
            project_digest, existing_question_id = prepare_project_import(db, get_document_projects(),
                import_project_id, import_card_id, import_draft_revision, {
                    "content":content,"answer_markdown":answer_markdown,"question_type":question_type,
                    "difficulty":difficulty,"source":source,"review":review,"image_paths":image_paths,
                    "category_compulsory":category_compulsory,"category_chapter":category_chapter,
                    "category_knowledge":category_knowledge,"tikz_code":tikz_code,
                    "tikz_reference_image_path":tikz_reference_image_path,"content_tikz_assets":content_tikz_assets,
                    "answer_tikz_assets":answer_tikz_assets,"figure_align":figure_align,"figure_size":figure_size,
                    "figure_align_custom":figure_align_custom,"image_layouts":image_layouts,"tags":tags,
                    "related_question_id":related_question_id,"sub_knowledge":sub_knowledge,"knowledge_points":knowledge_points})
            if existing_question_id is not None:
                return committed_question_response(
                    db, db.get(Question, existing_question_id), existing_question_id,
                    operation="project_import_replay", get_active_version_code=get_active_version_code,
                )
            db_question, duplicate_warning, conflict = stage_question_creation(
                db, assets=assets, asset_promotions=asset_promotions, asset_path_map=asset_path_map,
                active_version=get_active_version_code(), content=content, question_type=question_type,
                category_compulsory=category_compulsory, category_chapter=category_chapter,
                category_knowledge=category_knowledge, difficulty=difficulty, source=source,
                answer_markdown=answer_markdown, review=review, image_paths=image_paths,
                knowledge_points=knowledge_points, duplicate_snapshot_hash=duplicate_snapshot_hash,
                sub_knowledge=sub_knowledge, tikz_code=tikz_code, content_tikz_assets=content_tikz_assets,
                tikz_reference_image_path=tikz_reference_image_path, answer_tikz_assets=answer_tikz_assets,
                figure_align=figure_align, figure_align_custom=figure_align_custom, figure_size=figure_size,
                image_layouts=image_layouts, tags=tags, related_question_id=related_question_id,
                duplicate_override=duplicate_override,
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
        duplicate_warning = ""
        old_images = list(db_question.image_paths)
        try:
            parsed_sub_knowledge = normalize_sub_knowledge(sub_knowledge) if sub_knowledge is not None else None
            parsed_knowledge_points = (
                normalize_question_points(json.loads(knowledge_points), db)
                if knowledge_points is not None else None
            )
            duplicate_snapshot_hash, duplicate_override = _duplicate_confirmation(
                duplicate_snapshot_hash, duplicate_override,
            )
            if figure_size is not None:
                figure_size = str(figure_size).strip()
                if figure_size not in FIGURE_SIZE_VALUES:
                    raise ValueError("无效的插图尺寸")
            # 规范化填空题下划线为 \fillin 宏
            content = normalize_fillin_macro(content)

            (
                content,
                answer_markdown,
                parsed_img_paths,
                parsed_tikz_code,
                parsed_tikz_reference_image_path,
                parsed_content_tikz_assets,
                parsed_answer_tikz_assets,
            ) = assets.prepare_question_assets(
                content,
                answer_markdown,
                image_paths,
                content_tikz_assets,
                tikz_reference_image_path,
                answer_tikz_assets,
                tikz_code,
                review=review,
                promotion_log=asset_promotions,
                path_map=asset_path_map,
            )
            review = rewrite_question_asset_paths(review, asset_path_map)

            db_question.content = content
            db_question.question_type = question_type
            db_question.category_compulsory = category_compulsory
            db_question.category_chapter = category_chapter
            db_question.category_knowledge = category_knowledge
            if difficulty is not None:
                db_question.difficulty = difficulty
            db_question.source = source
            db_question.answer_markdown = answer_markdown
            db_question.review = review
            db_question.tikz_code = parsed_tikz_code
            db_question.tikz_reference_image_path = parsed_tikz_reference_image_path
            if figure_align in FIGURE_ALIGN_VALUES:
                db_question.figure_align = figure_align
            if figure_align_custom is not None:
                db_question.figure_align_custom = bool(figure_align_custom)
            if figure_size is not None:
                db_question.figure_size = figure_size
            db_question.tags = tags
            # Physical cleanup happens only after the database commit succeeds.
            removed_images = set(old_images) - set(parsed_img_paths)

            db_question.image_layouts = rewrite_image_layout_paths(
                image_layouts if image_layouts is not None else db_question.image_layouts,
                asset_path_map,
            )
            db_question.image_paths = parsed_img_paths
            db_question.content_tikz_assets = parsed_content_tikz_assets
            db_question.answer_tikz_assets = parsed_answer_tikz_assets

            # Handle related question association updates (transitive relation)
            related_id_int = int(related_question_id) if related_question_id and related_question_id.strip() else None
            if related_id_int:
                q_related = db.query(Question).filter(Question.id == related_id_int).first()
                if q_related and q_related.id != db_question.id:
                    _merge_association_groups(db, db_question, q_related)

            # Update or create active QuestionCurriculum mapping
            active_version = get_active_version_code()
            curriculum_map = db.query(QuestionCurriculum).filter(
                QuestionCurriculum.question_id == db_question.id,
                QuestionCurriculum.version_code == active_version
            ).first()
            if not curriculum_map:
                curriculum_map = QuestionCurriculum(
                    question_id=db_question.id,
                    version_code=active_version
                )
                db.add(curriculum_map)
            curriculum_map.compulsory = category_compulsory
            curriculum_map.chapter = category_chapter
            curriculum_map.knowledge = category_knowledge
            if parsed_sub_knowledge is not None:
                curriculum_map.sub_knowledge = parsed_sub_knowledge
            if parsed_knowledge_points is not None:
                replace_question_points(db_question, parsed_knowledge_points, db)

            db.flush()
            try:
                question_fingerprint = build_prepared_question_fingerprint(
                    uploads_dir=assets.uploads_dir, url_prefix=assets.upload_url_prefix,
                    content=content,
                    answer_markdown=answer_markdown,
                    question_type=question_type,
                    image_paths=parsed_img_paths,
                    content_tikz_assets=parsed_content_tikz_assets,
                    answer_tikz_assets=parsed_answer_tikz_assets,
                    tikz_code=parsed_tikz_code,
                    tikz_reference_image_path=parsed_tikz_reference_image_path,
                    review=review,
                )
            except Exception as fingerprint_exc:
                question_fingerprint = None
                duplicate_warning = "题目已更新，但本次查重指纹未生成；后台将尝试补建，失败时下次启动继续。"
                db.query(StoredQuestionFingerprint).filter(
                    StoredQuestionFingerprint.question_id == db_question.id
                ).delete(synchronize_session=False)
                print(
                    "[Duplicate Index] Update fingerprint failed open "
                    f"(type={type(fingerprint_exc).__name__}); background backfill will retry."
                )
            conflict = _duplicate_conflict(
                db, db_question.id, question_fingerprint, duplicate_snapshot_hash, duplicate_override,
                message="更新后的题目与题库已有题相同，请核对后再决定。",
            )
            if conflict is not None:
                db.rollback()
                rollback_question_asset_promotions(asset_promotions)
                return conflict
            if question_fingerprint is not None:
                upsert_question_fingerprint(db, db_question, question_fingerprint)

            sync_question_source_labels(db, db_question)
            sync_question_references(db, db_question)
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
