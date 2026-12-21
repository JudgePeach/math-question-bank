"""Review local paper selections and serve curriculum-aware AI recommendations."""

import os
import re
from collections.abc import Callable

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session, selectinload

from mathbank.ai_http import post_chat_completion
from mathbank.ai_providers import apply_model_thinking_policy, apply_structured_output_policy, resolve_text_provider
from mathbank.ai_timeouts import AI_REQUEST_TIMEOUT_SECONDS
from mathbank.database import Question, QuestionCurriculum, QuestionKnowledgePoint, get_db
from mathbank.knowledge_points import apply_knowledge_point_filters
from mathbank.prompts import build_paper_selection_prompts, build_variant_review_prompts
from mathbank.question_ordering import sequence_mapping
from mathbank.question_queries import QuestionReadSnapshot, apply_curriculum_filters
from mathbank.sub_knowledge import normalize_sub_knowledge


def _apply_paper_filters(query, payload, request):
    """Keep topic, textbook and literal search constraints identical across pickers."""
    from mathbank.question_search import apply_question_search, apply_question_search_rules

    for field in ("compulsory", "chapter", "knowledge", "difficulty", "keyword", "question_type"):
        if not isinstance(payload.get(field, ""), str):
            raise ValueError("组卷筛选条件须为文字。")
    if request["question_type"]:
        query = query.filter(Question.question_type == request["question_type"])
    elif request["question_types"]:
        query = query.filter(Question.question_type.in_(request["question_types"]))
    if request.get("excluded_question_types"):
        query = query.filter(~Question.question_type.in_(request["excluded_question_types"]))
    if payload.get("difficulty"):
        query = query.filter(Question.difficulty == payload["difficulty"])
    raw_include_sub = payload.get("include_sub_knowledge", False)
    include_sub = raw_include_sub is True or str(raw_include_sub).lower() in {"true", "1"}
    sub_paths = normalize_sub_knowledge(payload.get("sub_knowledge", []))
    query = apply_curriculum_filters(
        query, payload.get("compulsory", ""), payload.get("chapter", ""), payload.get("knowledge", ""),
        include_sub_knowledge=include_sub, sub_knowledge=sub_paths,
        sub_knowledge_mode=payload.get("sub_knowledge_mode", "any"),
    )
    query = apply_knowledge_point_filters(
        query, payload.get("knowledge_point_codes") or [],
        match_mode=payload.get("knowledge_point_mode", "any"),
        role_scope=payload.get("knowledge_point_role", "main"),
        status_scope=payload.get("knowledge_point_status", "all"),
        unlabeled=payload.get("knowledge_point_unlabeled", False),
    )
    query = apply_question_search(query, payload.get("keyword", ""))
    query = apply_question_search_rules(query, payload.get("search_rules", []))
    return query


def _selection_provider():
    model = os.getenv("PREFER_SOLVE_MODEL") or os.getenv("PREFER_PARSE_MODEL") or "deepseek-flash"
    return resolve_text_provider(model)


def create_paper_selection_router(
    *,
    metadata_lock,
    get_active_version_code: Callable[[], str],
    require_expected_curriculum_version: Callable[[str | None], None],
) -> APIRouter:
    router = APIRouter()

    @router.get("/api/paper/reference-exams")
    def paper_reference_exams(db: Session = Depends(get_db)):
        """Read bounded metadata for the local reference selector; never call AI."""
        from mathbank.paper_selection import list_reference_exams
        return {"status": "success", "data": list_reference_exams(db)}

    @router.post("/api/paper/check-selection")
    def check_paper_selection(payload: dict, db: Session = Depends(get_db)):
        """Confirm the teacher is adopting the same local records shown in the review."""
        from mathbank.paper_selection_ai import (
            MAX_REVIEW_IMAGES, _question_image_references, changed_review_image_ids, review_revision,
        )

        require_expected_curriculum_version(payload.get("expected_version_code"))
        items = payload.get("items")
        if not isinstance(items, list) or not 1 <= len(items) <= 30:
            raise HTTPException(400, "请核对1至30道已勾选的题目。")
        expected, image_hashes = {}, {}
        for item in items:
            if not isinstance(item, dict):
                raise HTTPException(400, "无效的题目修订信息。")
            qid, revision = item.get("id"), item.get("revision")
            if (type(qid) is not int or not 1 <= qid < 2**63 or qid in expected
                    or not isinstance(revision, str) or not re.fullmatch(r"[0-9a-f]{64}", revision)):
                raise HTTPException(400, "无效的题目修订信息。")
            expected[qid] = revision
            if "image_hashes" in item:
                hashes = item["image_hashes"]
                if (not isinstance(hashes, list) or not 1 <= len(hashes) <= 4
                        or any(not isinstance(h, str) or not re.fullmatch(r"[0-9a-f]{64}", h) for h in hashes)):
                    raise HTTPException(400, "无效的题图修订信息。")
                image_hashes[qid] = hashes
        if sum(map(len, image_hashes.values())) > MAX_REVIEW_IMAGES:
            raise HTTPException(400, "题图数量超出对照范围。")
        questions = db.query(Question).options(
            selectinload(Question.knowledge_points).selectinload(QuestionKnowledgePoint.point)
        ).filter(Question.id.in_(expected)).all()
        if {q.id: review_revision(q) for q in questions} != expected:
            raise HTTPException(409, "审阅期间有题目已修改或删除，请重新选题后加入。")
        # Bind hashes only to current, server-owned references, never a client path.
        fingerprints = []
        for q in questions:
            if q.id in image_hashes:
                paths = _question_image_references(q)
                if len(paths) != len(image_hashes[q.id]):
                    raise HTTPException(409, "题图清单已变化，请重新对照。")
                fingerprints.extend((q.id, path, h) for path, h in zip(paths, image_hashes[q.id]))
        if fingerprints and changed_review_image_ids(fingerprints):
            raise HTTPException(409, "审阅期间题图已变化，请重新对照。")
        return {"status": "success"}

    @router.post("/api/paper/variants")
    def find_paper_variants(payload: dict, db: Session = Depends(get_db)):
        """Find related local questions. Semantic review is a separate explicit action."""
        from mathbank.paper_selection import parse_selection_request
        from mathbank.paper_selection_ai import changed_review_image_ids, review_revision
        from mathbank.paper_variant_evidence import verified_matches
        from mathbank.paper_variants import prepare_variant_review, variant_candidates, variant_response
        from mathbank.question_reads import question_summary_load_options

        qid = payload.get("question_id")
        review = payload.get("ai_review", False)
        if type(qid) is not int or not 0 < qid < 2**63 or type(review) is not bool:
            raise HTTPException(400, "请选择有效的题库原题和对照方式。")
        expected = payload.get("expected_version_code")

        def read_candidates():
            with metadata_lock:
                require_expected_curriculum_version(expected)
                version = get_active_version_code()
                snapshot = QuestionReadSnapshot(db)
            try:
                seed = db.query(Question).options(*question_summary_load_options()).filter_by(id=qid).first()
                if seed is None:
                    raise HTTPException(404, "题库原题已删除，请刷新选题列表。")
                if review and payload.get("seed_revision") != review_revision(seed):
                    raise HTTPException(409, "原题已变化，请重新查找变式。")
                request = parse_selection_request({key: payload[key] for key in ("exclude_ids", "question_type")
                                                   if key in payload})
                scoped = _apply_paper_filters(db.query(Question), payload, request)
                ranked, count = variant_candidates(scoped, seed, request["excluded_ids"])
                return snapshot, version, seed, ranked, count
            except (TypeError, ValueError) as exc:
                raise HTTPException(400, str(exc)) from exc

        snapshot, version, seed, ranked, count = read_candidates()
        try:
            if not review:
                return variant_response(db, snapshot, version, seed, ranked, count)
            provider = _selection_provider()
            if not provider.api_key or not provider.api_base:
                raise HTTPException(400, "请先在系统设置配置解题模型。仍可使用本地结果。")
            try:
                items, images, hashes = prepare_variant_review(seed, ranked, provider)
            except ValueError as exc:
                raise HTTPException(400, str(exc)) from exc
            submitted = {item["id"] for item in items}
            revisions = {q.id: review_revision(q) for q, _ in ranked if q.id in submitted}
        finally:
            snapshot.close()
        # Release the read transaction and connection before waiting on the model.
        db.rollback()
        system, content = build_variant_review_prompts(items)
        messages = [{"role": "system", "content": system}, {"role": "user", "content":
                     [{"type": "text", "text": content}, *images] if images else content}]
        model_payload = apply_model_thinking_policy({
            "model": provider.model_name, "messages": messages, "temperature": 0.1,
        }, provider=provider, task="paper_selection")
        model_payload = apply_structured_output_policy(model_payload, provider=provider)
        try:
            response = post_chat_completion(provider, model_payload, timeout=AI_REQUEST_TIMEOUT_SECONDS,
                                            retry_connection=False, allow_redirects=False)
            matches = verified_matches(response.json(), items)
        except Exception as exc:
            raise HTTPException(502, "AI 对照失败或引文无法核对。未自动重发，可继续查看本地结果。") from exc
        if changed_review_image_ids(hashes):
            raise HTTPException(409, "对照期间题图已变化，请重新查找变式。")
        snapshot, current_version, seed, ranked, count = read_candidates()
        try:
            current = {q.id: (q, evidence) for q, evidence in ranked if q.id in submitted}
            if version != current_version or {key: review_revision(q) for key, (q, _) in current.items()} != revisions:
                raise HTTPException(409, "对照期间题目或教材已变化，请重新查找变式。")
            reviewed = [(current[key][0], {**current[key][1], "reasons": [match]})
                        for key, match in matches.items()]
            result = variant_response(db, snapshot, version, seed, reviewed, count)
            for item in [result["seed"], *result["data"]]:
                digests = [h for question_id, _, h in hashes if question_id == item["id"]]
                if digests:
                    item["selection_image_hashes"] = digests
            return {**result, "review_count": len(revisions), "ai_review": True}
        finally:
            snapshot.close()

    @router.post("/api/paper/ai-select")
    def ai_select_paper(payload: dict, db: Session = Depends(get_db)):
        """Plan a filtered paper with one screen and at most one full-reading call."""
        from mathbank.paper_selection import (
            parse_selection_request, build_reference_context, collect_candidates,
            select_local_candidates, candidate_ordering, candidate_quality_signals,
            excluded_content_keys, apply_selection_exclusions, fit_type_counts,
        )
        from mathbank.paper_blueprint import parse_blueprint, collect_blueprint_candidates, allocate_blueprint
        from mathbank.paper_topic_intent import refine_catalog_topics, topic_label
        from mathbank.paper_prerequisites import apply_prerequisite_exclusions, recognized_prerequisites
        from mathbank.paper_selection_ai import (
            candidate_prompt_items, parse_selection_response, checked_selection, selection_summary,
            candidate_revision, review_shortlist, prepare_full_review, changed_review_image_ids,
            MAX_REVIEW_CANDIDATES, selection_alternatives, review_revision, target_coverage,
        )
        from mathbank.paper_standards import build_paper_standard_context
        from mathbank.paper_standard_alignment import validate_standard_alignment, standard_analysis_text

        require_expected_curriculum_version(payload.get("expected_version_code"))
        try:
            groups = parse_blueprint(payload.get("blueprint"))
            if groups and payload.get("type_counts"):
                raise ValueError("分组配题时，请在各组内设置题型及数量。")
            request = parse_selection_request(payload, infer_counts=not groups)
            prompt = payload.get("prompt", "").strip()
            refine_catalog_topics(db, prompt, request)
            if groups:
                request["limit"] = sum(group["count"] for group in groups)
                request["question_type"] = payload.get("question_type", "")
                request["question_types"] = []
                request["type_counts"] = {}
            include_alternatives = payload.get("include_alternatives", False)
            if type(include_alternatives) is not bool:
                raise ValueError("题单备选开关须为布尔值。")
            # Mentions of a topic within a whole-paper blueprint ("其中3题导数")
            # describe coverage, rather than restricting every candidate to it.
            scope_topics = [] if groups or re.search(r"整卷|全卷|高考卷|仿真卷|其中", prompt) else request["topics"]
            reference_mode = payload.get("reference_mode", "recent_gaokao")
            if reference_mode not in {"recent_gaokao", "none"}:
                raise ValueError("请选择近年高考参考或不使用参考。")
            query = db.query(Question).options(
                selectinload(Question.curriculum_mappings).selectinload(QuestionCurriculum.sub_knowledge_rows),
                selectinload(Question.knowledge_points).selectinload(QuestionKnowledgePoint.point),
            )
            query = _apply_paper_filters(query, payload, request)
            query = apply_selection_exclusions(query, request)
            query = apply_prerequisite_exclusions(query, prompt)
            reference = build_reference_context(
                db, "none" if reference_mode == "none" else payload.get("reference_key"))
            warnings = list(reference["warnings"])
            counts = request["type_counts"] or None
            # A full-paper request may adopt an observed complete blueprint. A
            # scoped exercise never inherits whole-paper proportions automatically.
            if (not groups and not counts and not request["question_type"] and not request["question_types"]
                    and not scope_topics and re.search(r"整卷|全卷|高考卷|仿真卷", prompt)):
                full = next((item for item in reference["references"]
                             if item["complete"] and item["question_count"] == request["limit"]), None)
                if full:
                    counts = full["type_counts"]
            excluded_keys = excluded_content_keys(db, request["excluded_ids"])
            row_ids = []
            if groups:
                candidates, row_ids = collect_blueprint_candidates(
                    query, groups, apply_curriculum=apply_curriculum_filters, excluded_ids=request["excluded_ids"],
                    excluded_keys=excluded_keys, ordering=candidate_ordering(request["topics"], request["review"]),
                )
            else:
                candidates = collect_candidates(
                    query, limit=request["limit"], excluded_ids=request["excluded_ids"], excluded_keys=excluded_keys,
                    topics=scope_topics, review=request["review"], type_counts=counts,
                )
            # Pure local matching. Freeze once and share with both existing model
            # stages, including source IDs/pages and explicit teacher boundaries.
            standard_context = build_paper_standard_context(prompt, filters=payload, candidates=candidates)
            warnings.extend(standard_context.get("warnings", []))
        except HTTPException:
            raise
        except (ValueError, TypeError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        provider = _selection_provider()
        selected, ai_analysis, engine_name = [], "", "local"
        model_label = "本地筛选"
        revisions = {q.id: candidate_revision(q) for q in candidates}
        model_attempted = False
        reading = {"model_calls": 0, "stages": [], "review_required": False, "review": {}}
        reviewed_ids, image_fingerprints = set(), []
        ai_selected_ids = set()
        raw_standard_alignment = None
        status_scope = payload.get("knowledge_point_status", "all")
        selection_plan = {"requested_count": request["limit"], "type_counts": counts or {},
                          "filters": {key: value for key, value in payload.items()
                                      if key not in {"prompt", "exclude_ids", "reference_key", "blueprint", "include_alternatives"}},
                          "excluded_count": len(request["excluded_ids"])}
        if groups:
            selection_plan["groups"] = [{"number": i, **group} for i, group in enumerate(groups, 1)]

        def refresh_candidates():
            refreshed = query.filter(Question.id.in_(list(revisions))).populate_existing().all()
            current = {q.id: q for q in refreshed if candidate_revision(q) == revisions[q.id]}
            if len(current) != len(candidates):
                warnings.append("等待期间部分候选已修改、删除或不再符合筛选，已从本次结果移除。")
            return [current[qid] for qid in revisions if qid in current]

        def ask_model(items, *, phase, requested_count, image_parts=None):
            if groups:
                for item in items:
                    item["eligible_groups"] = [i for i, members in enumerate(row_ids, 1) if item["id"] in members]
            stage = {"phase": phase, "candidate_count": len(items), "status": "started"}
            reading["stages"].append(stage)
            system_prompt, user_content = build_paper_selection_prompts(
                teacher_prompt=prompt, limit=requested_count, candidates=items,
                is_review_intent=request["review"], reference_context=reference,
                selection_plan={**selection_plan, "phase": phase, "shortlist_limit": requested_count},
                standard_context=standard_context,
            )
            message_content = ([{"type": "text", "text": user_content}, *image_parts]
                               if image_parts else user_content)
            stage["payload_text_chars"] = len(system_prompt) + len(user_content) + sum(
                len(part.get("text", "")) for part in (image_parts or []) if part.get("type") == "text")
            model_payload = apply_model_thinking_policy({
                "model": provider.model_name,
                "messages": [{"role": "system", "content": system_prompt},
                             {"role": "user", "content": message_content}],
                "temperature": 0.3,
            }, provider=provider, task="paper_selection")
            model_payload = apply_structured_output_policy(model_payload, provider=provider)
            try:
                reading["model_calls"] += 1
                response = post_chat_completion(provider, model_payload,
                    timeout=AI_REQUEST_TIMEOUT_SECONDS, provider_name=provider.provider_label)
                result = parse_selection_response(response.json())
                stage["status"] = "completed"
                return result
            except Exception:
                stage["status"] = "failed"
                raise

        if candidates and prompt:
            if not provider.api_key or not provider.api_base:
                warnings.append("所选解题模型未配置可用凭据，本次使用本地筛选。")
            else:
                try:
                    model_attempted = True
                    screening = candidate_prompt_items(candidates, status_scope=status_scope)
                    shortlist_limit = min(MAX_REVIEW_CANDIDATES, max(request["limit"] + 4, request["limit"] * 2))
                    parsed = ask_model(screening, phase="shortlist", requested_count=shortlist_limit)
                    candidates = refresh_candidates()
                    local_order = select_local_candidates(candidates, len(candidates), topics=request["topics"],
                        review=request["review"])
                    ranked_ids = parsed["selected_ids"]
                    if groups:
                        reserved, _ = allocate_blueprint(groups, row_ids, candidates,
                            ranked_ids + [q.id for q in local_order] + [q.id for q in candidates])
                        ranked_ids = [q.id for q in reserved] + ranked_ids
                    shortlist = review_shortlist(candidates, ranked_ids, limit=request["limit"],
                        local_order=local_order, type_counts=counts)
                    shortlist_ids = {q.id for q in shortlist}
                    reading["review_required"] = any(item["id"] in shortlist_ids
                        and (item["stem_truncated"] or item["has_image_reference"]) for item in screening)
                    if reading["review_required"]:
                        full_items, image_parts, image_fingerprints, reading["review"] = prepare_full_review(
                            shortlist, provider, status_scope=status_scope)
                        eligible = {item["id"] for item in full_items if item["eligible_for_ai_final"]}
                        if reading["review"]["withheld"]:
                            warnings.append("部分入围题的完整题干超过复读预算，未截断冒充全文；只能作为未复核的本地备选。")
                        if reading["review"]["image_unavailable_ids"]:
                            warnings.append("部分入围题的必要图像像素未提供（型号未确认识图、缺图或安全预算限制）；不能采用其初筛AI结论，只能作本地未复核备选。")
                        if not eligible:
                            raise ValueError("入围题没有可完整复读的候选。")
                        parsed = ask_model(full_items, phase="full_review", requested_count=request["limit"],
                            image_parts=image_parts)
                        reviewed_ids = eligible
                        ai_candidates = [q for q in shortlist if q.id in eligible]
                    else:
                        # A local duplicate or quota decision can put a different
                        # long problem outside the shortlist. Only fully supplied
                        # short stems are eligible for the single-call verdict.
                        reviewed_ids = {item["id"] for item in screening if not item["stem_truncated"]
                                        and not item["has_image_reference"]}
                        ai_candidates = [q for q in candidates if q.id in reviewed_ids]
                    if groups:
                        selected, _ = allocate_blueprint(groups, row_ids, ai_candidates, parsed["selected_ids"])
                        rejected = False
                    else:
                        selected, rejected = checked_selection(ai_candidates, parsed["selected_ids"],
                            limit=request["limit"], type_counts=counts)
                    if not selected:
                        raise ValueError("模型未返回候选池中的可用题目。")
                    ai_analysis = "AI选题建议（供教师审阅）：\n" + parsed.get("ai_analysis", "")[:12000]
                    engine_name = "ai"
                    model_label = f"{provider.provider_label} ({provider.model_name})"
                    ai_selected_ids = {q.id for q in selected}
                    raw_standard_alignment = parsed.get("standards_alignment")
                    if rejected:
                        warnings.append("已剔除模型返回的无效、重复或不符合题型配额的编号。")
                except Exception:
                    # Do not expose provider exceptions/credentials or retry an
                    # unknown physical request. Local fallback requires no network.
                    selected, ai_selected_ids, reviewed_ids, ai_analysis = [], set(), set(), ""
                    raw_standard_alignment = None
                    warnings.append("AI调用失败、结果未通过校验或没有可完整复读的候选，本次使用本地筛选，未自动重发模型请求；未沿用未复读长题或缺图题的初筛结论。")
        if model_attempted:
            # Re-read only the supplied candidate IDs after the model wait. Deleted
            # or edited questions must not silently inherit the model's old verdict.
            selected_ids_before_refresh = [q.id for q in selected]
            candidates = refresh_candidates()
            changed_images = changed_review_image_ids(image_fingerprints)
            if changed_images:
                warnings.append("等待期间部分已提供的题图字节发生变化，已排除这些候选及其旧AI判断。")
                candidates = [q for q in candidates if q.id not in changed_images]
            current = {q.id: q for q in candidates}
            selected = [current[qid] for qid in selected_ids_before_refresh if qid in current]
            if not selected:
                engine_name = "local"
                model_label = "本地筛选"
        local = select_local_candidates(candidates, len(candidates), topics=request["topics"],
                                        review=request["review"])
        group_reports = []
        if groups:
            # Reassign overlaps with both AI choices and local alternatives present.
            # Keep same-content IDs here when their group memberships differ.
            selected, group_reports = allocate_blueprint(groups, row_ids, candidates,
                [q.id for q in selected] + [q.id for q in local] + [q.id for q in candidates])
            for group, report in zip(groups, group_reports):
                report["constraints"] = group
        elif len(selected) < request["limit"]:
            preferred = [q.id for q in selected] + [q.id for q in local]
            selected, _ = checked_selection(candidates, preferred,
                                            limit=request["limit"], type_counts=counts)
            if counts and len(selected) < request["limit"]:
                selected = fit_type_counts(candidates, preferred + [q.id for q in candidates], counts)
        if engine_name == "ai":
            ai_selected_ids.intersection_update(q.id for q in selected)
            local_count = len(selected) - len(ai_selected_ids)
            if not ai_selected_ids:
                engine_name, model_label = "local", "本地筛选"
            elif local_count:
                engine_name = "ai_with_local_completion"
                warnings.append(f"采用了{len(ai_selected_ids)}道模型推荐题，同一候选池内另用本地规则补入{local_count}道，请核对组合。")
        summary = selection_summary(selected, requested=request["limit"], candidate_count=len(candidates), type_counts=counts)
        summary["recognized_targets"] = [topic_label(topic) for topic in request["topics"]]
        summary["target_coverage"] = target_coverage(selected, request["topics"])
        summary["excluded_targets"] = [topic_label(topic) for topic in request["excluded_topics"]]
        summary["excluded_prerequisites"] = recognized_prerequisites(prompt)
        if groups:
            summary["groups"] = group_reports
        if summary["shortfall"]:
            warnings.append(f"当前筛选与去重后仅选出{len(selected)}道，距目标缺{summary['shortfall']}道；未扩大筛选范围。")
        if counts:
            missing = {kind: count - summary["type_counts"].get(kind, 0)
                       for kind, count in counts.items() if count > summary["type_counts"].get(kind, 0)}
            summary["type_shortfalls"] = missing
        if engine_name == "local":
            ai_analysis = "本地筛选参考已识别主题、主考点覆盖、使用记录及库内解答等资料。自由文字中的教学意图、解法和梯度请教师核对。"
        if summary["recognized_targets"]:
            ai_analysis += "\n已识别考查目标：" + "、".join(summary["recognized_targets"]) + "。"
        if len(summary["target_coverage"]) > 1:
            ai_analysis += "\n推荐题单的目标覆盖（同一道题可涉及多个目标）：" + "；".join(
                f"{row['target']}：主考点标注{row['primary']}题，其他文字线索{row['other']}题"
                for row in summary["target_coverage"]) + "。"
        if summary["excluded_targets"]:
            ai_analysis += "\n已排除的主题：" + "、".join(summary["excluded_targets"]) + "。"
        if summary["excluded_prerequisites"]:
            ai_analysis += "\n已按进度排查题干与文字选项中的" + "、".join(summary["excluded_prerequisites"]) + "记号。仅出现在图中的条件仍需核对。"
        review_items = {item["id"]: item for item in reading["review"].get("items", [])}
        withheld_text = {item["id"]: item["reason"] for item in reading["review"].get("withheld", [])}
        reading["selected"] = [{"id": q.id,
            "basis": (("ai_full_review" if reading["review_required"] else "ai_screening_full_text")
                      if q.id in ai_selected_ids and q.id in reviewed_ids else "local_unreviewed"),
            "text_complete": q.id in reviewed_ids and q.id in ai_selected_ids,
            "image_complete": q.id in reviewed_ids and q.id in ai_selected_ids,
            "text_provided_complete": (review_items[q.id]["text_provided_complete"] if q.id in review_items
                                       else model_attempted and not reading["review_required"] and not item["stem_truncated"]),
            "image_provided_complete": (review_items[q.id]["image_provided_complete"] if q.id in review_items
                                        else not item["has_image_reference"]),
            "unavailable_images": review_items.get(q.id, {}).get("unavailable_images", []),
            "text_unavailable_reason": withheld_text.get(q.id, ""),
            "image_state": ("not_needed" if not item["has_image_reference"] else
                            "provided_complete" if q.id in reviewed_ids and q.id in ai_selected_ids
                            else "not_provided_or_not_reviewed"),
            "needs_image": item["has_image_reference"]}
            for q, item in zip(selected, candidate_prompt_items(selected, status_scope=status_scope))]
        local_unreviewed = sum(item["basis"] == "local_unreviewed" for item in reading["selected"])
        if local_unreviewed:
            warnings.append(f"最终{local_unreviewed}道由本地规则补选，未获得本次AI完整阅读结论，请教师核对全部小问与图形。")
        alternatives = {}
        if include_alternatives:
            local_ids = {q.id for q in local}
            ranked = local + [q for q in candidates if q.id not in local_ids]
            alternatives = selection_alternatives(selected, ranked, row_ids, group_reports, topics=request["topics"])
        sequence = sequence_mapping(db, [q.id for q in selected] + [q.id for q in alternatives.values()])
        standards_alignment, standard_warnings = validate_standard_alignment(
            raw_standard_alignment, selected=selected, ai_question_ids=ai_selected_ids & reviewed_ids,
            context=standard_context,
        )
        warnings.extend(standard_warnings)
        sources = "、".join(item["title"] for item in reference["references"])
        if sources:
            ai_analysis += "\n参考来源（库内标注）：" + sources
        ai_analysis += f"\n实际选出{summary['selected']}/{summary['requested']}道，候选池{summary['candidate_count']}道。"
        ai_analysis += "\n\n" + standard_analysis_text(standard_context, standards_alignment,
                                                     local_unreviewed=local_unreviewed, question_numbers=sequence)
        stage_names = {"shortlist": "初筛", "full_review": "整题复读"}
        stage_status = {"completed": "完成", "failed": "失败（未自动重发）", "started": "结果未确认"}
        stages_text = "；".join(stage_names[stage["phase"]] + stage_status[stage["status"]]
                                for stage in reading["stages"]) or "未调用模型"
        ai_analysis += f"\n实际模型请求{reading['model_calls']}次：{stages_text}。本地未复核补选{local_unreviewed}道。"
        for item in reading["selected"]:
            basis = {"ai_full_review": "AI整题复读后选定", "ai_screening_full_text": "初筛已提供完整短题", "local_unreviewed": "本地规则，未采信AI完整阅读结论"}[item["basis"]]
            image_state = {"not_needed": "无必要题图", "provided_complete": "必要题图像素已完整提供", "not_provided_or_not_reviewed": "题图未提供或未获完整复读结论"}[item["image_state"]]
            ai_analysis += f"\n题库ID {item['id']}：{basis}；{image_state}。"
            missing_reasons = {"model_images_unsupported": "当前型号未确认识图", "image_count_budget": "图像数量预算不足",
                "image_single_byte_budget": "单图文件超过复读体积预算", "image_pixels_format_or_encoding": "图像像素、格式或转码体积未通过安全校验",
                "image_byte_budget": "图像体积预算不足", "unsafe_missing_or_invalid_image": "图片不安全、缺失或格式无效",
                "tikz_pixels_unavailable": "TikZ只有源码，未提供渲染像素", "image_reference_missing": "题干提及图形但未找到可提供的题图",
                "incomplete_figure_set": "同题部分图像不可用，整题图像未发送"}
            reasons = list(dict.fromkeys(missing_reasons[image["reason"]] for image in item["unavailable_images"]))
            if item["text_unavailable_reason"]:
                reasons.append(item["text_unavailable_reason"])
            if reasons:
                ai_analysis += "未完整复读原因：" + "、".join(reasons) + "。"
        require_expected_curriculum_version(payload.get("expected_version_code"))
        version = get_active_version_code()
        def serialize_choice(question):
            return {**question.to_dict(version), "seq_num": sequence.get(question.id),
                    "selection_evidence": candidate_quality_signals(question, request["topics"]),
                    **({"selection_revision": review_revision(question)} if include_alternatives else {})}

        return {"status": "success", "data": [serialize_choice(q) for q in selected],
                "alternatives": {original: serialize_choice(q) for original, q in alternatives.items()},
                "count": len(selected), "ai_analysis": ai_analysis, "model_used": model_label,
                "fallback": engine_name == "local", "selection_engine": engine_name,
                "warnings": list(dict.fromkeys(warnings)), "selection_summary": summary,
                "selection_reading": reading,
                "standard_context": standard_context, "standards_alignment": standards_alignment,
                "reference_profile": reference}

    return router
