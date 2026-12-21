"""Extract, split and verify a Word paper within its existing document task."""

import copy
import hashlib
import json
import os
from pathlib import Path

from mathbank.ai_http import post_chat_completion
from mathbank.ai_providers import resolve_text_provider
from mathbank.content_locks import lock_visible_math, reconcile_visible_math
from mathbank.document_classification import complete_placements, revalidate_corrected_points
from mathbank.document_questions import extract_title_from_latex, recover_interior_questions, restore_source_anchors
from mathbank.docx_helper import extract_docx_markdown
from mathbank.fillin import normalize_fillin_macro
from mathbank.formula_notices import separate_formula_notices
from mathbank.import_classification import summarize_import_classifications
from mathbank.import_formula_review import mark_formula_risks
from mathbank.import_integrity import ImportIntegrity
from mathbank.import_review import (
    finalize_word_extraction_reviews,
    make_source_review_advisory,
    prepare_word_extraction_reviews,
)
from mathbank.paper_parse import finalize_source_answers
from mathbank.source_metadata import prepare_word_source_metadata, source_metadata_diagnostics
from mathbank.source_metadata_request import SourceMetadataNoFallbackError, request_word_source_metadata
from mathbank.task_manager import TaskCancelled


def _split_word_source(
    full_markdown_content, locked_markdown_content, diagnostics, docx_res,
    *, task_id, source_document_sha256, resume_state, get_curriculum, parse_paper, check_cancelled,
):
    from mathbank.word_hybrid_plan import build_word_hybrid_plan, word_hybrid_plan_diagnostics
    from mathbank.word_hybrid_request import request_word_hybrid
    hybrid_plan = None
    preserved_indices = frozenset()
    if docx_res.get("_source_review_evidence") is not None:
        hybrid_plan = build_word_hybrid_plan(full_markdown_content, diagnostics,
            task_id=task_id, generation=0, source_document_sha256=source_document_sha256,
            min_metadata_source_fraction=0.5,
            asset_evidence=docx_res.get("_source_asset_evidence"),
            source_review_evidence=docx_res.get("_source_review_evidence"))
        diagnostics["word_hybrid"] = word_hybrid_plan_diagnostics(hybrid_plan)
    # Keep verified independent source bodies local. A single metadata-only
    # request can avoid copying every formula/image/answer through the LLM.
    # Ambiguous or damaged source structure continues through full splitting.
    source_plan = None
    try:
        if hybrid_plan and hybrid_plan["mode"] == "whole_metadata":
            # Already checked against the original XML, images and ranges.
            # The request validates its certificate again before adoption.
            source_plan = hybrid_plan["_whole_source_metadata_plan"]
        else:
            source_plan = (hybrid_plan or {}).get("_inspection") or prepare_word_source_metadata(
                full_markdown_content, diagnostics, asset_evidence=docx_res.get("_source_asset_evidence"))
            if hybrid_plan is not None and source_plan["eligible"]:
                source_plan = {**source_plan, "eligible": False,
                    "fallback_reasons": hybrid_plan["global_reasons"] or ["native_scope_not_whole_reliable"]}
        diagnostics["word_source_metadata"] = source_metadata_diagnostics(source_plan)
    except Exception as exc:
        # The optimization must never block an otherwise usable import.
        diagnostics["word_source_metadata"] = {
            "status": "fallback", "eligible": False, "calls": 0,
            "error_type": type(exc).__name__,
        }
    parsed_questions = None
    if resume_state:
        if resume_state.get("source_sha256") != source_document_sha256:
            raise ValueError("Word 原文件已变化，不能复用旧拆题结果。")
        if resume_state.get("source_markdown") != full_markdown_content:
            raise ValueError("Word 提取内容已变化，不能复用旧拆题结果。")
        parsed_questions = copy.deepcopy(resume_state.get("split_questions"))
        preserved_indices = frozenset(resume_state.get("preserved_indices", []))

    def split_full_source():
        # Original answers only. Teachers can request solutions after review.
        return parse_paper(
            locked_markdown_content, False, diagnostics=diagnostics,
            preserve_source_answers=True, connection_retry=False, check_cancelled=check_cancelled,
        )

    if parsed_questions is None and hybrid_plan is not None and hybrid_plan["mode"] == "hybrid":
        parse_model = os.getenv("PREFER_PARSE_MODEL") or os.getenv("DEEPSEEK_PARSE_MODEL", "deepseek-flash")
        result = request_word_hybrid(hybrid_plan, get_curriculum(),
            provider=resolve_text_provider(parse_model), post=post_chat_completion, diagnostics=diagnostics,
            normalize_fillin=normalize_fillin_macro, task_id=task_id, generation=0,
            check_cancelled=check_cancelled,
            full_source_fallback=split_full_source)
        parsed_questions = result.questions
        preserved_indices = result.preserved_indices
        diagnostics["word_hybrid"]["partial"] = result.partial
    if parsed_questions is None and source_plan is not None and source_plan["eligible"]:
        parse_model = os.getenv("PREFER_PARSE_MODEL") or os.getenv("DEEPSEEK_PARSE_MODEL", "deepseek-flash")
        try:
            parsed_questions = request_word_source_metadata(
                source_plan, get_curriculum(), provider=resolve_text_provider(parse_model),
                post=post_chat_completion, diagnostics=diagnostics,
                normalize_fillin=normalize_fillin_macro,
                check_cancelled=check_cancelled,
            )
        except (TaskCancelled, SourceMetadataNoFallbackError):
            raise
        except Exception as exc:
            diagnostics["word_source_metadata"].update(
                status="fallback", error_type=type(exc).__name__,
            )
    if parsed_questions is None:
        check_cancelled()
        parsed_questions = split_full_source()
    return parsed_questions, preserved_indices


def _reconcile_word_math(parsed_questions, preserved_indices, math_locks, full_markdown_content, diagnostics):
    staged = copy.deepcopy(parsed_questions) if preserved_indices else parsed_questions
    lock_report = reconcile_visible_math(staged, math_locks, full_markdown_content)
    if preserved_indices:
        for index, candidate in enumerate(staged):
            if index not in preserved_indices:
                parsed_questions[index] = candidate
                continue
            original = parsed_questions[index]
            changed = any(original.get(field) != candidate.get(field) for field in ("content", "answer_markdown"))
            if candidate.get("source_review"):
                original["source_review"] = candidate["source_review"]
            if changed:
                review = original.setdefault("source_review", {})
                review["required"] = True
                review.setdefault("reasons", []).append("全卷来源比对未唯一对应，已保留局部认证原文，请对照原卷核对。")
    previous_warnings = list(diagnostics.get("warnings", []))
    diagnostics.update(lock_report)
    diagnostics["warnings"] = previous_warnings + lock_report.get("warnings", [])
    finalize_source_answers(parsed_questions, full_markdown_content)
    diagnostics["source_review_count"] = sum(
        bool(q.get("source_review", {}).get("required")) for q in parsed_questions
    )


def _verify_word_sources(
    file_bytes, final_questions, diagnostics, full_markdown_content, temp_assets, *, enabled,
    tasks, task_id, verification_slot, temp_upload_dir, upload_url_prefix,
):
    if not enabled or not diagnostics.get("source_review_count"):
        diagnostics["docx_source_verification"] = {
            "status": "no_candidates" if enabled else "disabled",
            "calls": 0, "checked": 0, "confirmed": 0,
            "pending": diagnostics.get("source_review_count", 0), "usage": {},
        }
        return

    def check_word_cancelled():
        tasks.check_cancelled(task_id)

    def register_word_page(path):
        temp_assets.append(path)
        tasks.update(task_id, temp_assets=list(temp_assets))

    tasks.update(
        task_id, status="source_verification", progress=90,
        log="正在将原 Word 渲染成页面，仅对剩余疑点进行原文核验...",
        diagnostics=diagnostics,
    )
    acquired = False
    try:
        from mathbank.docx_source_evidence import prepare_docx_source_evidence
        from mathbank.docx_source_verify import verify_docx_source_suspicions

        evidence = prepare_docx_source_evidence(
            file_bytes, output_dir=Path(temp_upload_dir), url_prefix=f"/{upload_url_prefix}/tmp",
            task_id=task_id, register_asset=register_word_page, check_cancelled=check_word_cancelled,
            **({"formula_detail": True} if any(
                (q.get("source_review") or {}).get("formula_focus") for q in final_questions) else {}),
        )
        tasks.update(task_id, docx_source_evidence=evidence)
        while not acquired:
            check_word_cancelled()
            acquired = verification_slot.acquire(timeout=0.25)
        diagnostics["docx_source_verification"] = verify_docx_source_suspicions(
            final_questions, diagnostics, full_markdown_content, evidence,
            candidate_image_paths=list(temp_assets),
            progress=lambda message: tasks.update(task_id, log=message),
            check_cancelled=check_word_cancelled,
        )
    except TaskCancelled:
        raise
    except Exception as exc:
        # Optional verification must never discard the completed split
        # or manufacture a successful review when its preparation fails.
        pending = sum(bool(q.get("source_review", {}).get("required")) for q in final_questions)
        diagnostics["source_review_count"] = pending
        diagnostics["docx_source_verification"] = {
            "status": "failed", "pending": pending,
            "notes": [f"原文核验未完成（{type(exc).__name__}），已保留拆题结果和原核对提示。"],
        }
    finally:
        if acquired:
            verification_slot.release()


def run_docx_parsing_task(
    task_id: str,
    file_bytes: bytes,
    filename: str,
    generate_answers: bool = False,
    docx_verify_suspicions: bool = True,
    resume_state: dict | None = None,
    *,
    tasks,
    temp_upload_dir: str | Path,
    upload_url_prefix: str,
    verification_slot,
    get_curriculum,
    parse_paper,
    postprocess_questions,
    delete_temp_assets,
):
    """Keep the accepted split and its task-local assets through verification."""
    temp_assets = []
    diagnostics = {}
    try:
        tasks.check_cancelled(task_id)
        tasks.update(
            task_id,
            status="extracting_docx",
            progress=25,
            log="已接收 Word 试卷，正在安全提取 OMML 公式、文字与配图...",
            document_type="docx",
            temp_assets=[],
        )

        # Extract into the task workspace. Saving a question promotes its assets.
        docx_res = extract_docx_markdown(
            file_bytes,
            output_dir=temp_upload_dir,
            url_prefix=f"/{upload_url_prefix}/tmp",
            asset_prefix=f"word_{task_id}",
            include_source_asset_evidence=True,
            include_source_review_evidence=True,
            check_cancelled=lambda: tasks.check_cancelled(task_id),
        )
        temp_assets = docx_res.get("image_paths", [])
        if not docx_res.get("success") or not docx_res.get("markdown"):
            raise ValueError(docx_res.get("error") or "未能从 Word 文档中提取出有效试题内容！")

        full_markdown_content = docx_res["markdown"]
        img_count = docx_res.get("image_count", 0)
        diagnostics = docx_res.get("diagnostics", {})
        extraction_diagnostics = copy.deepcopy(diagnostics)
        extraction_review_evidence = docx_res.get("_source_review_evidence")
        source_document_sha256 = hashlib.sha256(file_bytes).hexdigest()
        diagnostics["word_extraction_warnings"] = list(diagnostics.get("warnings", []))
        converted_count = diagnostics.get("omml_converted", 0) + diagnostics.get("mtef_converted", 0)
        review_count = diagnostics.get("review_required", 0)
        extraction_log = (
            f"Word 提取完成：{converted_count} 个公式已转换，{img_count} 张图片已保留"
            + (f"（含 {diagnostics['vector_figures']} 处矢量图）" if diagnostics.get("vector_figures") else "")
            + (f"，已分离 {len(diagnostics['picture_choices'])} 组 A–D 图片选项" if diagnostics.get("picture_choices") else "")
            + ((f"，{review_count} 处提取疑点将在拆题后自动核验。" if docx_verify_suspicions
                else f"，{review_count} 处提取疑点，自动核验已关闭。") if review_count else "。")
        )

        tasks.check_cancelled(task_id)
        tasks.update(
            task_id,
            status="ai_splitting",
            progress=70,
            log=extraction_log + " 正在调用教研模型拆题...",
            document_type="docx",
            diagnostics=diagnostics,
            temp_assets=list(temp_assets),
        )

        task_options = (tasks.snapshot(task_id) or {}).get("document_input", {}).get("options", {})
        paper_title = task_options.get("paper_title") or os.path.splitext(filename)[0]
        auto_title = extract_title_from_latex(full_markdown_content)
        if auto_title and not task_options.get("paper_title"):
            paper_title = auto_title

        # Keep every formula visible in-place for the model's mathematical
        # understanding, while assigning an immutable ID. The model returns
        # the ID and the server restores the exact Word-extracted source.
        locked_markdown_content, math_locks = lock_visible_math(
            full_markdown_content,
            task_id.replace("-", "")[:16],
        )
        diagnostics["math_locks_created"] = len(math_locks)
        tasks.check_cancelled(task_id)
        integrity = ImportIntegrity(full_markdown_content, kind="docx")
        parsed_questions, preserved_indices = _split_word_source(
            full_markdown_content, locked_markdown_content, diagnostics, docx_res,
            task_id=task_id, source_document_sha256=source_document_sha256, resume_state=resume_state,
            get_curriculum=get_curriculum, parse_paper=parse_paper,
            check_cancelled=lambda: tasks.check_cancelled(task_id),
        )
        # Keep a bounded task-local baseline before local validation. A local
        # post-processing failure must not erase the already paid split output.
        # This is not a cross-upload model cache and is never a normal log entry.
        word_source_cache = {
            "source_markdown": full_markdown_content,
            "split_questions": parsed_questions,
            "source_sha256": source_document_sha256,
            "preserved_indices": sorted(preserved_indices),
        }
        tasks.update(task_id, docx_resume_state=copy.deepcopy(word_source_cache))
        if len(json.dumps(word_source_cache, ensure_ascii=False)) <= 500_000:
            tasks.update(task_id, docx_source_cache=copy.deepcopy(word_source_cache))
        _reconcile_word_math(parsed_questions, preserved_indices, math_locks, full_markdown_content, diagnostics)
        if (docx_verify_suspicions and not preserved_indices and not resume_state
                and not diagnostics.get("word_hybrid", {}).get("partial")):
            preserved_indices = recover_interior_questions(
                parsed_questions, full_markdown_content, diagnostics, get_curriculum)
        restore_source_anchors(parsed_questions, full_markdown_content, diagnostics, temp_assets)

        tasks.check_cancelled(task_id)
        if preserved_indices:
            preservation = {"preserved_indices": preserved_indices}
        elif diagnostics["word_source_metadata"].get("status") == "used":
            preservation = {"source_body_preserved": True}
        else:
            preservation = {}
        final_questions = postprocess_questions(
            parsed_questions, paper_title, task_id, [full_markdown_content], **preservation,
        )
        if task_options.get("paper_title"):
            for question in final_questions:
                question["source"] = paper_title
        prepare_word_extraction_reviews(
            final_questions, diagnostics, full_markdown_content,
            extraction_diagnostics=extraction_diagnostics,
            source_review_evidence=extraction_review_evidence,
            source_document_sha256=source_document_sha256,
        )
        integrity.prepare(final_questions, diagnostics, allow_restore=(
            not preserved_indices and not resume_state and not diagnostics.get("word_hybrid", {}).get("partial")))
        mark_formula_risks(final_questions, diagnostics)
        complete_placements(final_questions, diagnostics, get_curriculum=get_curriculum,
            enabled=docx_verify_suspicions and not resume_state, post=post_chat_completion,
            check_cancelled=lambda: tasks.check_cancelled(task_id),
            progress=lambda message: tasks.update(task_id, log=message))
        _verify_word_sources(
            file_bytes, final_questions, diagnostics, full_markdown_content, temp_assets,
            enabled=docx_verify_suspicions, tasks=tasks, task_id=task_id, verification_slot=verification_slot,
            temp_upload_dir=temp_upload_dir, upload_url_prefix=upload_url_prefix,
        )
        separate_formula_notices(final_questions)
        integrity.finish(final_questions, diagnostics)
        finalize_word_extraction_reviews(
            final_questions, diagnostics, full_markdown_content,
            extraction_diagnostics=extraction_diagnostics,
            source_review_evidence=extraction_review_evidence,
            source_document_sha256=source_document_sha256,
        )
        revalidate_corrected_points(final_questions)
        make_source_review_advisory(final_questions, diagnostics)
        diagnostics["import_classification"] = summarize_import_classifications(final_questions)
        tasks.check_cancelled(task_id)
        partial = bool(diagnostics.get("word_hybrid", {}).get("partial"))
        completion_log = (f"Word 已保留 {len(final_questions)} 道完整题目；部分疑点题组仍需校对，未处理范围已保留，可展开原文与未匹配题段核对。"
                          if partial else "Word 拆分完成，可选择题目导入；原文说明可按需展开查看。")
        completed = tasks.complete(
            task_id,
            log=completion_log,
            partial=partial,
            data=final_questions,
            generate_answers=generate_answers,
            document_type="docx",
            diagnostics=diagnostics,
            temp_assets=list(temp_assets),
        )
        if not completed:
            delete_temp_assets(temp_assets)
    except TaskCancelled:
        delete_temp_assets(temp_assets)
    except Exception as ex:
        delete_temp_assets(temp_assets)
        tasks.fail(
            task_id,
            f"Word 试卷拆解失败: {str(ex)}",
            document_type="docx",
            diagnostics=diagnostics,
        )
