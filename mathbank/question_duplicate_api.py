"""Pre-save duplicate checks for a single question or an import batch."""

import json
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from mathbank.database import get_db
from mathbank.fillin import normalize_fillin_macro
from mathbank.question_duplicate_service import (
    batch_local_matches,
    find_indexed_candidates,
    index_status,
    prompt_visible_image_paths,
    select_answer_images,
    select_visible_question_images,
    tikz_signatures,
    visible_image_signatures,
)
from mathbank.question_duplicates import QuestionDuplicateInput, build_question_fingerprint
from mathbank.question_ordering import sequence_mapping


def _duplicate_payload_list(value, *, field_name: str, max_items: int = 50):
    if value is None:
        return []
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"{field_name} 格式无效") from exc
    if not isinstance(value, list):
        raise ValueError(f"{field_name} 必须是数组")
    if len(value) > max_items:
        raise ValueError(f"{field_name} 数量超过 {max_items} 项")
    return value


def _duplicate_input_from_payload(
    item: dict, *, uploads_dir: str | Path, upload_url_prefix: str,
) -> QuestionDuplicateInput:
    content = normalize_fillin_macro(str(item.get("content") or ""))
    if not content.strip():
        raise ValueError("题干内容不能为空")
    if len(content) > 200_000:
        raise ValueError("单题题干过长")
    answer_markdown = str(item.get("answer_markdown") or "")
    if len(answer_markdown) > 500_000:
        raise ValueError("单题解析过长")
    image_paths = [
        str(path or "").strip()
        for path in _duplicate_payload_list(
            item.get("image_paths"), field_name="image_paths"
        )
        if str(path or "").strip()
    ]
    content_assets = _duplicate_payload_list(
        item.get("content_tikz_assets"),
        field_name="content_tikz_assets",
    )
    answer_assets = _duplicate_payload_list(
        item.get("answer_tikz_assets"),
        field_name="answer_tikz_assets",
    )
    legacy_reference = str(item.get("tikz_reference_image_path") or "").strip()
    hidden_references = {legacy_reference}
    for asset in [*content_assets, *answer_assets]:
        if isinstance(asset, dict):
            hidden_references.add(str(asset.get("reference_image_path") or "").strip())
    hidden_references.discard("")
    evidence_image_paths = [
        path for path in image_paths if path not in hidden_references
    ]
    visible_paths = select_visible_question_images(
        content,
        answer_markdown,
        evidence_image_paths,
        content_assets,
        review=str(item.get("review") or ""),
    )
    return QuestionDuplicateInput(
        content=content,
        answer_markdown=answer_markdown,
        question_type=str(item.get("question_type") or ""),
        visible_image_signatures=visible_image_signatures(
            visible_paths,
            uploads_dir=uploads_dir,
            url_prefix=upload_url_prefix,
        ),
        tikz_signatures=tikz_signatures(
            content_assets,
            str(item.get("tikz_code") or ""),
        ),
        answer_asset_signatures=(
            visible_image_signatures(
                select_answer_images(
                    answer_markdown,
                    evidence_image_paths,
                    answer_assets,
                ),
                uploads_dir=uploads_dir,
                url_prefix=upload_url_prefix,
            )
            + tikz_signatures(answer_assets)
        ),
    )


def create_question_duplicate_router(
    *, uploads_dir: str | Path, upload_url_prefix: str,
) -> APIRouter:
    router = APIRouter()

    @router.post("/api/questions/check-duplicates")
    def check_question_duplicates(payload: dict, db: Session = Depends(get_db)):
        """Check only when a teacher initiates a save/import; never during parsing."""

        return inspect_question_duplicates(payload, db, uploads_dir=uploads_dir, upload_url_prefix=upload_url_prefix)

    return router


def inspect_question_duplicates(payload, db, *, uploads_dir, upload_url_prefix):
    """Use the same batch and stored candidate checks from both import front ends."""
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="查重请求格式无效")
    items = payload.get("items")
    if not isinstance(items, list) or not items:
        raise HTTPException(status_code=400, detail="items 必须是非空题目数组")
    if len(items) > 500:
        raise HTTPException(status_code=400, detail="单次最多查重 500 道题")
    max_candidates = max(1, min(int(payload.get("max_candidates") or 5), 10))

    try:
        prepared = []
        total_content_size = 0
        for index, raw_item in enumerate(items):
            if not isinstance(raw_item, dict):
                raise ValueError(f"第 {index + 1} 道题格式无效")
            duplicate_input = _duplicate_input_from_payload(
                raw_item, uploads_dir=uploads_dir, upload_url_prefix=upload_url_prefix,
            )
            total_content_size += len(duplicate_input.content) + len(
                duplicate_input.answer_markdown
            )
            if total_content_size > 5_000_000:
                raise ValueError("本次查重内容总量过大")
            exclude_id = raw_item.get("exclude_id")
            if exclude_id not in (None, ""):
                exclude_id = int(exclude_id)
                if exclude_id <= 0:
                    raise ValueError("exclude_id 必须是正整数")
            else:
                exclude_id = None
            client_key = str(raw_item.get("client_key") or index)
            if len(client_key) > 128:
                raise ValueError("client_key 过长")
            prepared.append(
                {
                    "client_key": client_key,
                    "exclude_id": exclude_id,
                    "input": duplicate_input,
                    "fingerprint": build_question_fingerprint(duplicate_input),
                }
            )
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    try:
        fingerprints = [item["fingerprint"] for item in prepared]
        batch_matches, batch_diagnostics = batch_local_matches(fingerprints)
        candidate_cache = {}
        raw_results = []
        all_candidate_ids = set()
        truncated_recall_band_count = 0
        for index, item in enumerate(prepared):
            recall_diagnostics = {}
            candidates = find_indexed_candidates(
                db,
                item["fingerprint"],
                uploads_dir=uploads_dir,
                url_prefix=upload_url_prefix,
                exclude_id=item["exclude_id"],
                limit=max_candidates,
                fingerprint_cache=candidate_cache,
                diagnostics=recall_diagnostics,
            )
            truncated_recall_band_count += int(
                recall_diagnostics.get("truncated_band_count") or 0
            )
            all_candidate_ids.update(candidate.question.id for candidate in candidates)
            raw_results.append((index, item, candidates))
        seq_map = sequence_mapping(db, all_candidate_ids)
        rank = {"exact": 3, "probable": 2, "possible_variant": 1, "none": 0}
        response_items = []
        for index, item, candidates in raw_results:
            candidate_payloads = []
            levels = []
            needs_visual_review = False
            for candidate in candidates:
                comparison = candidate.comparison.to_dict()
                levels.append(comparison["level"])
                needs_visual_review = (
                    needs_visual_review or comparison["needs_visual_review"]
                )
                question = candidate.question
                content_preview = str(question.content or "")[:500]
                candidate_images = prompt_visible_image_paths(question)
                candidate_payloads.append(
                    {
                        "id": question.id,
                        "seq_num": seq_map.get(question.id),
                        "content": content_preview,
                        "content_truncated": len(str(question.content or "")) > 500,
                        "source": question.source or "",
                        "question_type": question.question_type or "",
                        "has_answer": bool((question.answer_markdown or "").strip()),
                        "image_paths": candidate_images[:4],
                        "image_count": len(candidate_images),
                        "snapshot_hash": candidate.fingerprint.content_revision_hash,
                        **comparison,
                    }
                )
            local_payloads = []
            for local_match in batch_matches.get(index, []):
                other_index = int(local_match["other_index"])
                local_payload = {
                    **local_match,
                    "other_client_key": prepared[other_index]["client_key"],
                }
                local_payloads.append(local_payload)
                levels.append(str(local_match["level"]))
                needs_visual_review = (
                    needs_visual_review
                    or bool(local_match.get("needs_visual_review"))
                )
            level = max(levels, key=lambda value: rank.get(value, 0)) if levels else "none"
            response_items.append(
                {
                    "client_key": item["client_key"],
                    "snapshot_hash": item["fingerprint"].content_revision_hash,
                    "level": level,
                    "candidates": candidate_payloads,
                    "batch_matches": local_payloads,
                    "needs_visual_review": needs_visual_review,
                }
            )
        status = index_status(db)
        if truncated_recall_band_count:
            status = {
                **status,
                "ready": False,
                "warning": (
                    "近似候选分桶过宽，已为保持速度停止扩展；"
                    "本次结果可能不完整。"
                ),
            }
        if not batch_diagnostics.get("index_complete", True):
            status = {
                **status,
                "ready": False,
                "warning": "批内近似候选过多，结果可能不完整",
            }
        return {
            "status": "success",
            "index": status,
            "batch_diagnostics": batch_diagnostics,
            "items": response_items,
        }
    except Exception as exc:
        db.rollback()
        print(
            "[Duplicate Check] Failed "
            f"(type={type(exc).__name__}); saving remains available."
        )
        raise HTTPException(status_code=503, detail="查重暂不可用，可选择继续保存") from exc
