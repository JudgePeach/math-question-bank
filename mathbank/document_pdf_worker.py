"""Prepare PDF pages, recover task checkpoints and split verified source material."""

import copy
import functools
import hashlib
import json
import os
import re
import threading
import time
import uuid
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from mathbank.ai_http import post_chat_completion
from mathbank.ai_providers import resolve_text_provider
from mathbank.asset_security import resolve_upload_asset
from mathbank.content_locks import lock_visible_math, reconcile_visible_math
from mathbank.document_classification import complete_placements, revalidate_corrected_points
from mathbank.document_questions import (
    extract_title_from_latex, process_ocr_illustrations, recover_interior_questions, restore_source_anchors,
)
from mathbank.document_requests import DOCUMENT_AI_TIMEOUT_SECONDS
from mathbank.fillin import normalize_fillin_macro
from mathbank.import_review import make_source_review_advisory
from mathbank.paper_parse import PAPER_SPLIT_CACHE_MAX_CHARACTERS, PAPER_SPLIT_TIMEOUT_SECONDS, finalize_source_answers
from mathbank.pdf_fidelity import clean_empty_fraction_wrappers
from mathbank.pdf_figures import (
    PDF_STRATEGIES, apply_pdf_layout_reviews, enrich_pdf_with_figures, isolate_shared_pdf_figures, refresh_pdf_review_items,
)
from mathbank.pdf_inspector_helper import inspect_and_extract_pdf, merge_pdf_page_texts
from mathbank.pdf_layout import inspect_pdf_page
from mathbank.pdf_request_pipeline import iter_pdf_page_requests
from mathbank.pdf_vision_request import collected_usage
from mathbank.processing_limits import LIMITS
from mathbank.task_manager import TaskCancelled

PDF_SPLIT_RETRY_MAX_BYTES = 4 * 1024 * 1024


def parse_page_range(range_str: str, total_pages: int) -> list:
    """
    解析用户输入的页码范围字符串（1-indexed），转换为包含 0-indexed 页面索引的列表。
    支持格式如 "1-5", "1,3,5", "1-3,5,7-9"。
    """
    if total_pages <= 0:
        raise ValueError("PDF 没有有效页面。")
    if not range_str or not range_str.strip():
        return list(range(total_pages))

    pages = set()
    parts = str(range_str).replace(" ", "").split(",")
    for part in parts:
        if not part:
            raise ValueError("页码范围格式无效。")
        if "-" in part:
            sub_parts = part.split("-")
            if len(sub_parts) != 2:
                raise ValueError("页码范围格式无效。")
            try:
                start = int(sub_parts[0])
                end = int(sub_parts[1])
            except ValueError as exc:
                raise ValueError("页码范围必须使用数字。") from exc
            if start < 1 or end < start or end > total_pages:
                raise ValueError(f"页码范围必须位于 1 到 {total_pages}。")
            pages.update(range(start - 1, end))
        else:
            try:
                page_number = int(part)
            except ValueError as exc:
                raise ValueError("页码范围必须使用数字。") from exc
            if page_number < 1 or page_number > total_pages:
                raise ValueError(f"页码范围必须位于 1 到 {total_pages}。")
            pages.add(page_number - 1)

    if not pages:
        raise ValueError("页码范围不能为空。")
    return sorted(pages)


def _pdf_split_asset_hashes(urls, *, uploads_dir, upload_url_prefix, check_cancelled):
    hashes = {}
    for url in dict.fromkeys(urls):
        check_cancelled()
        path = resolve_upload_asset(url, uploads_dir=uploads_dir, url_prefix=upload_url_prefix)
        digest = hashlib.sha256()
        with path.open("rb") as stream:
            for data in iter(lambda: stream.read(1024 * 1024), b""):
                check_cancelled()
                digest.update(data)
        hashes[url] = digest.hexdigest()
    return hashes


def _checked_page_indices(pdf_path, page_range, check_cancelled):
    import pymupdf

    with pymupdf.open(pdf_path) as document:
        total_pages = len(document)
        if total_pages == 0:
            raise ValueError("此 PDF 没有有效页面，或者格式已损坏！")
        target_page_indices = parse_page_range(page_range, total_pages)
        if len(target_page_indices) > LIMITS.pdf_pages:
            raise ValueError(
                f"单次最多解析 {LIMITS.pdf_pages} 页，请填写较小的页码范围。"
            )

        for page_num in target_page_indices:
            check_cancelled()
            page = document[page_num]
            estimated_pixels = int(
                (page.rect.width / 72 * 150) * (page.rect.height / 72 * 150)
            )
            if estimated_pixels > LIMITS.image_pixels:
                raise ValueError(f"第 {page_num + 1} 页尺寸异常，已停止高清渲染。")
    return target_page_indices


def _inspect_native_pages(file_bytes, task_id, target_page_indices, pdf_strategy, diagnostics):
    if pdf_strategy == "force_ocr":
        inspector_result = {"pages": [], "pdf_type": "scanned"}
        inspector_pages = {}
    else:
        inspector_result = inspect_and_extract_pdf(
            file_bytes,
            task_id,
            page_indices=target_page_indices,
            include_source_review_evidence=True,
        )
        inspector_pages = {
            int(page.get("page_index")): page
            for page in inspector_result.get("pages", [])
            if page.get("page_index") is not None
        }
        diagnostics["pdf_native_quality"] = [
            {"page_number": index + 1, "reasons": page["quality_reasons"]}
            for index, page in inspector_pages.items() if page.get("quality_reasons")
        ]
        diagnostics["pdf_native_repair"] = [
            {"page_number": index + 1, **page["native_repair"]}
            for index, page in inspector_pages.items() if page.get("native_repair")
        ]
    return inspector_result, inspector_pages


def _classify_ocr_pages(ocr_results, inspector_pages, target_page_indices, pdf_strategy, pdf_path, check_cancelled):
    import pymupdf

    pages_requiring_ocr = []
    native_page_count = 0
    for local_idx, page_num in enumerate(target_page_indices):
        page_info = inspector_pages.get(page_num)
        native_text = str((page_info or {}).get("markdown") or "").strip()
        if page_info and not page_info.get("needs_ocr") and native_text:
            ocr_results[local_idx] = (
                f"<!-- MATHBANK_PDF_PAGE:{page_num + 1} -->\n{native_text}"
            )
            native_page_count += 1
        else:
            pages_requiring_ocr.append(local_idx)

    furniture_pages = set()
    if pdf_strategy == "layout_aware":
        from mathbank.pdf_blank_pages import is_confirmed_number_only_page

        # Exact printed number is a prefilter; pixel proof is required.
        possible = [index for index in pages_requiring_ocr
                    if str(inspector_pages.get(target_page_indices[index], {}).get("markdown") or "").strip()
                    in {"", str(target_page_indices[index] + 1)}]
        if possible:
            with pymupdf.open(pdf_path) as document:
                for index in possible:
                    check_cancelled()
                    number = target_page_indices[index]
                    if is_confirmed_number_only_page(document[number]):
                        furniture_pages.add(index)
                        ocr_results[index] = f"<!-- MATHBANK_PDF_PAGE:{number + 1} -->\n"
        pages_requiring_ocr = [index for index in pages_requiring_ocr if index not in furniture_pages]
    return pages_requiring_ocr, native_page_count, furniture_pages


def _render_300dpi_ocr_page(page, page_num, task_id, temp_upload_dir, upload_url_prefix, register_asset):
    import pymupdf

    # Render from the same physical page as the 150 DPI navigation image.
    pixel_rect = (page.rect * pymupdf.Matrix(300 / 72, 300 / 72)).irect
    if pixel_rect.width * pixel_rect.height > LIMITS.image_pixels:
        return None
    path = None
    created = False
    try:
        data = page.get_pixmap(dpi=300, alpha=False).tobytes("png")
        if len(data) > 20 * 1024 * 1024:  # Existing PDF checkpoint PNG bound.
            return None
        path = Path(temp_upload_dir) / f"pdf_ocr300_{task_id}_{page_num}_{uuid.uuid4().hex}.png"
        with path.open("xb") as handle:
            created = True
            handle.write(data)
        url = f"/{upload_url_prefix}/tmp/{path.name}"
        register_asset(url)
        return str(path), {"url": url, "dpi": 300, "sha256": hashlib.sha256(data).hexdigest()}
    except TaskCancelled:
        raise
    except (OSError, ValueError, RuntimeError):
        if created:
            path.unlink(missing_ok=True)
        return None


def _verify_source_suspicions(
    questions, diagnostics, page_urls, target_page_indices, source_pages, temp_assets,
    *, gate, check_cancelled, report_progress, file_bytes=None,
):
    acquired = False
    try:
        from mathbank.pdf_source_verify import verify_pdf_source_suspicions
        while not acquired:
            check_cancelled()
            acquired = gate.acquire(timeout=0.25)
        diagnostics["pdf_source_verification"] = verify_pdf_source_suspicions(
            questions, diagnostics, page_urls,
            [number + 1 for number in target_page_indices],
            source_pages=source_pages,
            candidate_image_paths=list(temp_assets),
            progress=report_progress,
            check_cancelled=check_cancelled,
            **({"pdf_bytes": file_bytes} if any(
                (q.get("source_review") or {}).get("formula_focus") for q in questions) else {}),
        )
    except TaskCancelled:
        raise
    except Exception as exc:
        diagnostics["pdf_source_verification"] = {
            "status": "failed", "pending": diagnostics.get("source_review_count", 0),
            "notes": [f"原页核验未完成（{type(exc).__name__}），已保留拆题结果和原核对提示。"],
        }
    finally:
        if acquired:
            gate.release()


@dataclass(frozen=True)
class _PageExtractionPlan:
    """Physical page indices and local OCR routes after restoring any checkpoint."""
    target_page_indices: list[int]
    pages_requiring_ocr: list[int]
    all_ocr_indices: set[int]
    native_page_count: int
    regional_plans: dict[int, dict]
    furniture_pages: set[int]
    mineru_pending: dict[int, dict]
    inspector_pages: dict[int, dict]


def _extraction_diagnostics(plan, *, recovering):
    extraction_pages = []
    for local_idx, page_num in enumerate(plan.target_page_indices):
        region = plan.regional_plans.get(local_idx)
        extraction_pages.append({
            "page_number": page_num + 1,
            "mode": ("furniture_only" if local_idx in plan.furniture_pages else
                     "mineru_candidate" if local_idx in plan.mineru_pending else
                     "reused_transcription" if recovering and local_idx in plan.all_ocr_indices
                     and local_idx not in plan.pages_requiring_ocr else
                     ("regional" if region else "full_vision") if local_idx in plan.pages_requiring_ocr else "native"),
            "structure_repaired": plan.inspector_pages.get(page_num, {}).get("native_repair", {}).get("status") == "repaired",
            "native_characters": region["native_characters"] if region else 0,
            "region_count": len(region["regions"]) if region else 0,
            "image_area_ratio": region["area_ratio"] if region else (1 if local_idx in plan.pages_requiring_ocr else 0),
        })
    return {
        "native_pages": plan.native_page_count,
        "repaired_pages": sum(
            plan.inspector_pages.get(page_num, {}).get("native_repair", {}).get("status") == "repaired"
            and not plan.inspector_pages.get(page_num, {}).get("needs_ocr")
            for page_num in plan.target_page_indices
        ),
        "regional_pages": len(plan.regional_plans),
        "full_vision_pages": len(plan.pages_requiring_ocr) - len(plan.regional_plans),
        "native_characters_reused": sum(region["native_characters"] for region in plan.regional_plans.values()),
        "pages": extraction_pages,
    }


def _recognize_page(job, check_request_cancelled, *, plan, pdf_strategy, ocr_capacity, ocr_page, report_attempt):
    local_idx, image_path, page_info, details, whole_page_input = job
    ocr_path = whole_page_input[0] if whole_page_input else image_path
    acquired = False
    permit = None
    try:
        if local_idx in plan.mineru_pending:
            from mathbank.pdf_page_vision import _prompt_page_info, _validated_page

            try:
                check_request_cancelled()
                alternate = _validated_page(plan.mineru_pending[local_idx], _prompt_page_info(page_info))
                if alternate["layout"]["page_complete"]:
                    # Importable blocks are not proof that the
                    # service transcribed the whole page correctly.
                    alternate["layout"]["page_complete"] = False
                    alternate.update(visual_calls=0, used_mineru=True)
                    return local_idx, alternate["markdown"], None, alternate
            except ValueError:
                pass  # The original DeepSeek route remains available.
        input_bytes = Path(ocr_path).stat().st_size + details.get("total_png_bytes", 0)
        if local_idx in plan.regional_plans:
            input_bytes = max(input_bytes, 24 * 1024 * 1024)
        permit = ocr_capacity.page_slot(input_bytes, check_cancelled=check_request_cancelled)
        permit.__enter__()
        acquired = True
        check_request_cancelled()
        real_page_num = plan.target_page_indices[local_idx] + 1
        joint = None
        if local_idx in plan.regional_plans:
            from mathbank.pdf_region_vision import request_pdf_regions
            joint = request_pdf_regions(
                image_path, page_info, plan.regional_plans[local_idx],
                include_figures=pdf_strategy == "layout_aware",
                check_cancelled=check_request_cancelled, report_attempt=report_attempt,
                include_transcription_evidence=True,
            )
            raw_text = joint["markdown"]
        elif pdf_strategy == "layout_aware":
            from mathbank.pdf_page_vision import request_pdf_page
            detail_kwargs = ({"detail_views": details["views"]}
                             if details.get("views") else {})
            joint = request_pdf_page(
                ocr_path, page_info,
                check_cancelled=check_request_cancelled, report_attempt=report_attempt,
                **detail_kwargs,
                include_transcription_evidence=True,
            )
            if whole_page_input:
                joint["whole_page_ocr_input"] = whole_page_input[1]
            raw_text = joint["markdown"]
        else:
            raw_text = ocr_page(
                image_path, check_cancelled=check_request_cancelled,
                report_attempt=report_attempt, page_index=real_page_num - 1,
            )
        print(
            f"[PDF OCR] 第 {real_page_num} 页识别完成 "
            f"(characters={len(raw_text)})."
        )
        return local_idx, raw_text, None, joint
    except TaskCancelled:
        raise
    except Exception as ocr_error:
        return local_idx, "", str(ocr_error), None
    finally:
        if acquired:
            permit.__exit__(None, None, None)


def _collect_ocr_pages(
    prepared_pages, request_page, plan, ocr_results, joint_page_results, diagnostics,
    *, check_cancelled, ocr_capacity, update_task,
):
    pipeline_report = {}
    completed = 0
    page_errors = []
    with closing(iter_pdf_page_requests(
        prepared_pages, request_page, check_cancelled=check_cancelled,
        max_workers=min(len(plan.pages_requiring_ocr), ocr_capacity.total),
        diagnostics=pipeline_report,
    )) as completed_requests:
        for future in completed_requests:
            check_cancelled()
            local_idx, text, error, joint = future.result()
            if error:
                real_page_num = plan.target_page_indices[local_idx] + 1
                page_errors.append({"page_number": real_page_num, "error": error})
            else:
                processed_text = process_ocr_illustrations(text)
                processed_text, wrappers, empty = clean_empty_fraction_wrappers(processed_text)
                if wrappers or empty:
                    diagnostics.setdefault("pdf_fraction_evidence", []).append({
                        "page_number": plan.target_page_indices[local_idx]+1,
                        "redundant_wrappers_removed": wrappers, "unresolved_denominators": empty,
                    })
                real_page_num = plan.target_page_indices[local_idx] + 1
                if joint is not None:
                    joint_page_results[real_page_num - 1] = joint
                ocr_results[local_idx] = (
                    f"<!-- MATHBANK_PDF_PAGE:{real_page_num} -->\n"
                    f"{processed_text.strip()}"
                )
            completed += 1
            progress = 30 + int(
                (completed / len(plan.pages_requiring_ocr)) * 40
            )
            update_task(
                progress=progress,
                log=(
                    f"视觉转译进度: {completed} / "
                    f"{len(plan.pages_requiring_ocr)} 页已处理..." +
                    (f"（局部识别 {len(plan.regional_plans)} 页）" if plan.regional_plans else "") +
                    (f"；{len(page_errors)} 页未完成，已保留其他页面结果。" if page_errors else "")
                ),
            )
    diagnostics["pdf_page_pipeline"] = pipeline_report
    return page_errors


def _record_vision_usage(diagnostics, plan, joint_page_results, detail_results):
    regional_results = [joint_page_results[plan.target_page_indices[index]] for index in plan.regional_plans]
    if "pdf_detail_views" in diagnostics:
        successful_details = [item.get("detail_input", {}) for item in joint_page_results.values()
                              if item.get("detail_input", {}).get("status") == "included"]
        diagnostics["pdf_detail_views"]["successful_input_pages"] = len(successful_details)
        diagnostics["pdf_detail_views"]["successful_input_images"] = sum(
            item["detail_count"] for item in successful_details)
        for index, details in detail_results.items():
            joint = joint_page_results.get(plan.target_page_indices[index], {})
            for note in [*details["notes"], *joint.get("detail_input", {}).get("notes", [])]:
                if joint.get("layout") is not None:
                    joint["layout"].setdefault("notes", []).append(note)
    if regional_results:
        diagnostics["pdf_regional_usage"] = {
            key: sum(item["usage"][key] for item in regional_results)
            for key in ("prompt_tokens", "completion_tokens", "total_tokens")
            if all(key in item.get("usage", {}) for item in regional_results)
        }
    return regional_results


def _source_page_receipts(plan, ocr_results, layout_result, joint_page_results):
    # Retain the exact first-pass transcription used for splitting. Later
    # source review can check its ranges without re-running page recognition.
    # Keep complete pages or no page cache; never certify truncated evidence.
    if sum(len(str(text or "")) for text in ocr_results) <= 500_000:
        for local_idx, page_num in enumerate(plan.target_page_indices):
            page = next((item for item in (layout_result or {}).get("pages", [])
                         if item["page_index"] == page_num), {})
            origin = ("furniture_only" if local_idx in plan.furniture_pages else
                      "mineru_vision" if joint_page_results.get(page_num, {}).get("used_mineru") else
                      "regional_vision" if local_idx in plan.regional_plans else
                      "joint_vision" if page_num in joint_page_results else
                      "ocr" if local_idx in plan.all_ocr_indices else
                      "native_repaired" if plan.inspector_pages.get(page_num, {}).get("native_repair", {}).get("status") == "repaired"
                      else "native")
            yield {
                "page_number": page_num + 1, "origin": origin,
                "markdown": str(ocr_results[local_idx] or ""), "figures": page.get("figures", []),
            }


def run_pdf_parsing_task(
    task_id: str,
    file_bytes: bytes,
    filename: str,
    generate_answers: bool = False,
    page_range: str = None,
    pdf_strategy: str = "native_preferred",
    pdf_verify_suspicions: bool = True,
    resume_state=None,
    split_retry=None,
    mineru_source=None,
    mineru_figures_only=False,
    whole_page_ocr_dpi=150,
    pdf_mineru_figures="system",
    pdf_ocr_engine="existing",
    pdf_parse_model="",
    *,
    tasks, ocr_capacity, uploads_dir, temp_upload_dir, upload_url_prefix, cloud_only,
    get_curriculum, parse_paper_text, postprocess_questions, ocr_page, delete_temp_assets,
):
    """PDF parsing with bounded OCR concurrency and cooperative cancellation."""

    from mathbank.pdf_fidelity import enforce_source_fields, protect_choice_grids
    from mathbank.mineru_api import mineru_api_token, mineru_pdf_figures_enabled
    from mathbank.pdf_vision_request import PDFVisionRequestError
    from mathbank.pdf_partial import (SCHEMA as PDF_PARTIAL_SCHEMA, source_binding,
        checkpoint_summary, complete_boundary_drafts, merge_partial_drafts,
        merge_recovered_questions)

    recovery = copy.deepcopy(resume_state) if isinstance(resume_state, dict) else None
    started = previous = time.perf_counter()
    stage_ms = {}

    def finish_stage(name):
        # Wall time, not the sum of overlapping page requests. A split-only
        # retry starts a new clock and never inherits the prior durations.
        nonlocal previous
        now = time.perf_counter()
        stage_ms[name] = round((now - previous) * 1000)
        previous = now

    temp_assets: list[str] = []
    tmp_pdf_path = Path(temp_upload_dir) / f"{task_id}.pdf"
    diagnostics: dict = {}
    layout_result = None
    page_urls = []
    target_page_indices = []
    ocr_results = []
    source_pages = None
    retry_material = None
    review_preview_published = False
    vision_lock = threading.Lock()
    use_mineru_ocr = pdf_strategy == "layout_aware" and pdf_ocr_engine == "mineru"
    mineru_api_enabled = pdf_strategy == "layout_aware" and mineru_source is None and (
        use_mineru_ocr or pdf_mineru_figures == "mineru"
        or (pdf_mineru_figures == "system" and mineru_pdf_figures_enabled())
    )
    mineru_token = mineru_api_token() if mineru_api_enabled else ""
    if recovery is not None:
        whole_page_ocr_dpi = recovery.get("whole_page_ocr_dpi", whole_page_ocr_dpi)
    if type(whole_page_ocr_dpi) is not int or whole_page_ocr_dpi not in {150, 300}:
        tasks.fail(task_id, "整页识图分辨率无效。", document_type="pdf")
        return
    if mineru_source is not None or mineru_figures_only:
        from mathbank.pdf_mineru_source import MineruPDFSource

        if (not isinstance(mineru_source, MineruPDFSource)
                or mineru_source.source_sha256 != hashlib.sha256(file_bytes).hexdigest()
                or pdf_strategy != "layout_aware"):
            tasks.fail(task_id, "MinerU 结果未绑定到当前原件及智能图文任务。", document_type="pdf")
            return

    def check_pdf_cancelled():
        tasks.check_cancelled(task_id)
        if not tasks.exists(task_id):
            raise TaskCancelled("PDF 任务已移除。")

    def fetch_mineru_source(message):
        from mathbank.mineru_api import request_mineru_pdf_figures

        if not mineru_token:
            diagnostics["pdf_mineru_api"] = {
                "status": "fallback", "message": "MinerU API Token 未配置，已沿用现行 PDF 流程。",
            }
            return None
        tasks.update(task_id, log=message)
        try:
            result = request_mineru_pdf_figures(file_bytes, mineru_token, check_cancelled=check_pdf_cancelled)
        except TaskCancelled:
            raise
        except ValueError as exc:
            diagnostics["pdf_mineru_api"] = {
                "status": "fallback", "message": f"{exc} 已沿用现行 PDF 流程。",
            }
            return None
        diagnostics["pdf_mineru_api"] = {"status": "ready"}
        return result

    def report_pdf_attempt(event):
        check_pdf_cancelled()
        with vision_lock:
            report = diagnostics.setdefault("pdf_vision", {
                "timeout_seconds": DOCUMENT_AI_TIMEOUT_SECONDS, "max_attempts": 2, "attempts": [],
            })
            event = {**event, "page_number": event["page_index"] + 1}
            identity = (event["page_index"], event["stage"], event["attempt"])
            previous = next((item for item in report["attempts"]
                             if (item["page_index"], item["stage"], item["attempt"]) == identity), None)
            if previous is None:
                report["attempts"].append(event)
            else:
                previous.update(event)
            report["calls"] = len(report["attempts"])
            report["retries"] = sum(item["attempt"] > 1 for item in report["attempts"])
            report["usage"] = collected_usage(report["attempts"])
            report["usage_complete"] = all(all(key in item["usage"] for key in
                                               ("prompt_tokens", "completion_tokens", "total_tokens"))
                                           for item in report["attempts"])
            if event["status"] == "running":
                log = f"第 {event['page_number']} 页识别：第 {event['attempt']} / 2 次尝试，每次等待上限 {DOCUMENT_AI_TIMEOUT_SECONDS} 秒..."
            elif event.get("retrying"):
                log = f"第 {event['page_number']} 页识别失败，准备重试一次：{event['error']}"
            else:
                log = None
            changes = {"diagnostics": copy.deepcopy(diagnostics)}
            if log:
                changes["log"] = log
            tasks.update(task_id, **changes)

    def report_pdf_split_attempt(event):
        check_pdf_cancelled()
        if event.get("stream_progress"):
            received = event.get("stream_content_characters", 0)
            log = f"模型已返回 {received} 个正文字符，正在接收完整拆题结果..." if received else None
        elif event["status"] == "running":
            log = f"正在拆解已识别的试卷文本：第 {event['attempt']} / {event.get('max_attempts', 2)} 次尝试，每次等待上限 {PAPER_SPLIT_TIMEOUT_SECONDS} 秒..."
        elif event.get("retrying"):
            log = f"试卷文本拆题失败，准备重试一次：{event['error']}"
        else:
            log = None
        changes = {"diagnostics": copy.deepcopy(diagnostics)}
        if log:
            changes["log"] = log
        tasks.update(task_id, **changes)

    def retain_split_input(source_content, model_source):
        # Task-local diagnostic evidence; this is not a persistent response
        # cache or a promise that a failed upload can be resumed automatically.
        cache = {"source_sha256": hashlib.sha256(file_bytes).hexdigest(),
                 "model_source_sha256": hashlib.sha256(model_source.encode("utf-8")).hexdigest(),
                 "input_characters": len(model_source), "status": "complete",
                 "source_markdown": source_content, "model_source": model_source}
        if len(json.dumps(cache, ensure_ascii=False)) > PAPER_SPLIT_CACHE_MAX_CHARACTERS:
            cache = {key: value for key, value in cache.items() if key not in ("source_markdown", "model_source")}
            cache["status"] = "metadata_only"
        tasks.update(task_id, pdf_source_cache=cache)

    try:
        import pymupdf as fitz
    except ImportError:
        tasks.fail(
            task_id,
            "本地 Python 环境未安装 PyMuPDF，请通过 pip install pymupdf 安装依赖！",
            document_type="pdf",
        )
        return

    def prepare_for_splitting():
        nonlocal temp_assets, diagnostics, target_page_indices, ocr_results, layout_result, source_pages
        nonlocal mineru_source, mineru_figures_only
        tasks.check_cancelled(task_id)
        if resume_state is not None:
            original_input = (tasks.snapshot(task_id) or {}).get("document_input") or {}
            if (not recovery or recovery.get("schema") != PDF_PARTIAL_SCHEMA
                    or recovery.get("task_id") != task_id
                    or recovery.get("binding") != source_binding(original_input)
                    or recovery.get("source_sha256") != hashlib.sha256(file_bytes).hexdigest()
                    or recovery.get("phase") != "page_retry"):
                raise ValueError("PDF 局部补做检查点与原文档不一致，请保留原文和已有题稿。")
            diagnostics = copy.deepcopy(recovery.get("diagnostics") or {})
            diagnostics["pdf_partial_checkpoint"] = checkpoint_summary(recovery)
            temp_assets = list(recovery.get("temp_assets") or [])
        if pdf_strategy not in PDF_STRATEGIES:
            raise ValueError("不支持的 PDF 解析策略。")
        tmp_pdf_path.write_bytes(file_bytes)
        tasks.update(
            task_id,
            status="processing_images",
            progress=10,
            log="已接收文件，正在渲染 PDF 高清页面...",
            document_type="pdf",
            temp_assets=[],
        )

        page_images: list[str] = []
        page_layout_infos: dict[int, dict] = {}
        joint_page_results: dict[int, dict] = {}
        target_page_indices = _checked_page_indices(tmp_pdf_path, page_range, check_pdf_cancelled)

        tasks.check_cancelled(task_id)
        total_target_pages = len(target_page_indices)

        inspector_result, inspector_pages = _inspect_native_pages(
            file_bytes, task_id, target_page_indices, pdf_strategy, diagnostics,
        )

        tasks.check_cancelled(task_id)

        ocr_results = [None] * total_target_pages
        pages_requiring_ocr, native_page_count, furniture_pages = _classify_ocr_pages(
            ocr_results, inspector_pages, target_page_indices, pdf_strategy, tmp_pdf_path, check_pdf_cancelled,
        )

        all_ocr_indices = set(pages_requiring_ocr)
        if recovery is not None:
            if recovery.get("page_indices") != target_page_indices:
                raise ValueError("PDF 补做页码范围与原任务不一致。")
            cached_texts = recovery["page_texts"]
            if len(cached_texts) != total_target_pages:
                raise ValueError("PDF 补做转录范围不完整。")
            for index, cached in enumerate(cached_texts):
                if cached is not None:
                    if (not isinstance(cached, str)
                            or hashlib.sha256(cached.encode("utf-8")).hexdigest() != recovery["page_text_hashes"][index]):
                        raise ValueError("PDF 已成功页面的转录校验失败，未重新识别。")
                    ocr_results[index] = cached
            pages_requiring_ocr = [index for index in pages_requiring_ocr if cached_texts[index] is None]
            joint_page_results.update(copy.deepcopy(recovery.get("joint_page_results") or {}))
            all_ocr_indices.update(recovery.get("ocr_indices") or [])
            diagnostics["pdf_partial_recovery"] = {"reused_pages": sum(text is not None for text in cached_texts),
                "requested_pages": [target_page_indices[index] + 1 for index in pages_requiring_ocr]}

        if use_mineru_ocr and mineru_api_enabled and pages_requiring_ocr and recovery is None:
            mineru_source = fetch_mineru_source("正在使用 MinerU 转录需要识图的 PDF 页面…")

        # Work from physical PDF rows, never from a scrambled Markdown table.
        # Planning is local and conservative; only a validated plan changes the
        # paid request. A failed paid regional request is never retried as a page.
        mineru_pending = {
            index: item for index in pages_requiring_ocr
            if mineru_source is not None and not mineru_figures_only
            and (item := mineru_source.page(target_page_indices[index]))
        }
        regional_plans: dict[int, dict] = copy.deepcopy((recovery or {}).get("regional_plans") or {})
        if pdf_strategy != "force_ocr" and pages_requiring_ocr:
            from mathbank.pdf_native_regions import plan_pdf_regions
            with fitz.open(stream=file_bytes, filetype="pdf") as document:
                for local_idx in pages_requiring_ocr:
                    tasks.check_cancelled(task_id)
                    if local_idx in mineru_pending:
                        continue
                    page_num = target_page_indices[local_idx]
                    info = page_layout_infos.get(page_num)
                    if info is None:
                        info = inspect_pdf_page(document[page_num], page_num)
                        page_layout_infos[page_num] = info
                    plan = plan_pdf_regions(document[page_num], info)
                    if plan is not None:
                        regional_plans[local_idx] = plan

        # The task thread owns PyMuPDF. Workers only see registered paths,
        # immutable page evidence and the existing shared HTTP permits.
        detail_results: dict[int, dict] = {}
        full_ocr_300 = set()
        full_ocr_300_fallback = []
        ocr_indices = set(pages_requiring_ocr)

        def register_vision_asset(path):
            if path not in temp_assets:
                temp_assets.append(path)
            if not tasks.add_temp_asset(task_id, path):
                raise TaskCancelled("PDF 任务已移除。")
            check_pdf_cancelled()

        def prepared_pages():
            from mathbank.pdf_vision_details import render_pdf_detail_views

            detail_bytes_remaining = 80 * 1024 * 1024
            with fitz.open(tmp_pdf_path) as document:
                for local_idx, page_num in enumerate(target_page_indices):
                    check_pdf_cancelled()
                    page = document[page_num]
                    if pdf_strategy == "layout_aware" and page_num not in page_layout_infos:
                        page_layout_infos[page_num] = inspect_pdf_page(page, page_num)
                        if local_idx in furniture_pages:
                            page_layout_infos[page_num].update(needs_visual=False, candidates=[], warnings=[])
                    image_filename = f"pdf_page_{task_id}_{page_num}.png"
                    image_path = str(Path(temp_upload_dir) / image_filename)
                    page.get_pixmap(dpi=150).save(image_path)
                    image_url = f"/{upload_url_prefix}/tmp/{image_filename}"
                    page_images.append(image_path)
                    page_urls.append(image_url)
                    temp_assets.append(image_url)
                    tasks.update(
                        task_id, page_images=list(page_urls),
                        page_numbers=[number + 1 for number in target_page_indices[:len(page_urls)]],
                        temp_assets=list(temp_assets),
                    )
                    if local_idx not in ocr_indices:
                        continue
                    details = {}
                    whole_page_input = None
                    if (pdf_strategy == "layout_aware" and local_idx not in regional_plans
                            and local_idx not in mineru_pending):
                        if whole_page_ocr_dpi == 300:
                            whole_page_input = _render_300dpi_ocr_page(
                                page, page_num, task_id, temp_upload_dir, upload_url_prefix, register_vision_asset,
                            )
                            if whole_page_input:
                                full_ocr_300.add(page_num + 1)
                            else:
                                full_ocr_300_fallback.append(page_num + 1)
                        if whole_page_input:
                            yield local_idx, image_path, page_layout_infos.get(page_num), details, whole_page_input
                            continue
                        try:
                            details = render_pdf_detail_views(
                                page, page_index=page_num, output_dir=Path(temp_upload_dir),
                                asset_prefix=f"pdf_detail_{task_id}_{page_num}",
                                url_prefix=f"/{upload_url_prefix}/tmp", register_asset=register_vision_asset,
                                check_cancelled=check_pdf_cancelled, byte_budget=detail_bytes_remaining,
                            )
                        except TaskCancelled:
                            raise
                        except Exception:
                            details = {"status": "skipped", "views": [], "total_png_bytes": 0,
                                       "notes": ["本页高清辅助视图无法准备，继续使用整页识图。"]}
                        detail_results[local_idx] = details
                        detail_bytes_remaining -= details["total_png_bytes"]
                    yield local_idx, image_path, page_layout_infos.get(page_num), details, whole_page_input

        def report_detail_preparation():
            if whole_page_ocr_dpi == 300:
                diagnostics["pdf_whole_page_ocr"] = {
                    "requested_dpi": 300, "navigation_dpi": 150,
                    "prepared_pages": sorted(full_ocr_300),
                    "used_pages": sorted(page + 1 for page, joint in joint_page_results.items()
                                         if joint.get("whole_page_ocr_input")),
                    "fallback_pages": list(full_ocr_300_fallback),
                }
            if not detail_results:
                return
            diagnostics["pdf_detail_views"] = {
                "prepared_pages": sum(bool(item["views"]) for item in detail_results.values()),
                "prepared_images": sum(len(item["views"]) for item in detail_results.values()),
                "separate_detail_requests": 0, "independent_verification": False,
                "pages": [{"page_number": target_page_indices[index] + 1,
                           "status": item["status"], "notes": list(item["notes"]),
                           "views": [{key: view[key] for key in
                                      ("id", "page_index", "bbox", "actualdpi", "width", "height", "sha256")}
                                     for view in item["views"]]}
                          for index, item in detail_results.items()],
            }

        extraction_plan = _PageExtractionPlan(
            target_page_indices=target_page_indices, pages_requiring_ocr=pages_requiring_ocr,
            all_ocr_indices=all_ocr_indices, native_page_count=native_page_count,
            regional_plans=regional_plans, furniture_pages=furniture_pages,
            mineru_pending=mineru_pending, inspector_pages=inspector_pages,
        )
        diagnostics["pdf_extraction"] = _extraction_diagnostics(extraction_plan, recovering=recovery is not None)

        tasks.update(task_id, diagnostics=diagnostics)

        if native_page_count:
            print(
                f"[PDF Inspector Flow] 原生直提 {native_page_count} 页，"
                f"视觉 OCR {len(pages_requiring_ocr)} 页 "
                f"(Type: {inspector_result.get('pdf_type')})",
                flush=True,
            )

        if not pages_requiring_ocr:
            for _job in prepared_pages():
                raise AssertionError("原生 PDF 页面不应产生视觉任务。")
            tasks.update(
                task_id,
                status="ai_splitting",
                progress=60,
                log=(
                    f"pdf-inspector 已按所选范围可靠提取 {native_page_count} 页原生文本，"
                    "正在连续拆题..."
                ),
                page_images=list(page_urls),
                temp_assets=list(temp_assets),
            )
        else:
            if pdf_strategy == "force_ocr":
                extraction_log = f"按所选全页识图模式，正在识别 {total_target_pages} 页文字与公式..."
            elif regional_plans:
                extraction_log = (
                    f"所选 {total_target_pages} 页：原生直提 {native_page_count} 页，"
                    f"局部识别 {len(regional_plans)} 页，"
                    f"整页识别 {len(pages_requiring_ocr) - len(regional_plans)} 页；"
                    "局部页保留可靠原文，仅发送需要补全的区域..."
                )
            elif native_page_count == 0:
                extraction_log = (
                    f"已尝试原生提取，所选 {total_target_pages} 页的文字或公式未通过质量检查，"
                    "改用逐页视觉识别..."
                )
            else:
                extraction_log = (
                    f"所选 {total_target_pages} 页中，{native_page_count} 页采用原生文字，"
                    f"其余 {len(pages_requiring_ocr)} 页因提取质量问题改用视觉识别..."
                )
            tasks.update(
                task_id,
                status="ocr_extraction",
                progress=30,
                log=extraction_log,
                page_images=list(page_urls),
                temp_assets=list(temp_assets),
            )

            request_page = functools.partial(
                _recognize_page, plan=extraction_plan, pdf_strategy=pdf_strategy, ocr_capacity=ocr_capacity,
                ocr_page=ocr_page, report_attempt=report_pdf_attempt,
            )

            page_errors = _collect_ocr_pages(
                prepared_pages(), request_page, extraction_plan, ocr_results, joint_page_results, diagnostics,
                check_cancelled=check_pdf_cancelled, ocr_capacity=ocr_capacity,
                update_task=functools.partial(tasks.update, task_id),
            )

            report_detail_preparation()
            if page_errors:
                diagnostics["pdf_failed_pages"] = sorted(page_errors, key=lambda item: item["page_number"])
                check_pdf_cancelled()
                if not any(text is not None for text in ocr_results):
                    raise ValueError(
                        "全部选中页面识别未完成，未执行拆题: "
                        + diagnostics["pdf_failed_pages"][0]["error"]
                    )
                pages = [{"page_number": page_num + 1, "markdown": str(ocr_results[index] or ""),
                          "status": "completed" if ocr_results[index] is not None else "failed"}
                         for index, page_num in enumerate(target_page_indices)]
                original_input = (tasks.snapshot(task_id) or {}).get("document_input") or {}
                title = str((original_input.get("options") or {}).get("paper_title") or os.path.splitext(filename)[0])
                drafts, isolated = complete_boundary_drafts(pages,
                    source_sha256=hashlib.sha256(file_bytes).hexdigest(), paper_title=title)
                cards = merge_partial_drafts((recovery or {}).get("cards") or [], drafts)
                state = {"schema": PDF_PARTIAL_SCHEMA, "task_id": task_id,
                    "binding": source_binding(original_input), "source_sha256": hashlib.sha256(file_bytes).hexdigest(),
                    "phase": "page_retry", "failed_pages": [item["page_number"] for item in diagnostics["pdf_failed_pages"]],
                    "page_indices": list(target_page_indices), "page_texts": list(ocr_results),
                    "whole_page_ocr_dpi": whole_page_ocr_dpi,
                    "page_text_hashes": [hashlib.sha256(text.encode("utf-8")).hexdigest() if text is not None else None
                                         for text in ocr_results],
                    "joint_page_results": copy.deepcopy(joint_page_results),
                    "regional_plans": {index: plan for index, plan in regional_plans.items() if ocr_results[index] is not None},
                    "ocr_indices": sorted(all_ocr_indices), "cards": cards,
                    "temp_assets": list(dict.fromkeys(temp_assets)), "quarantined_ranges": isolated}
                diagnostics["pdf_partial_checkpoint"] = checkpoint_summary(state)
                state["diagnostics"] = copy.deepcopy(diagnostics)
                tasks.update(task_id, pdf_resume_state=state, pdf_source_pages=pages)
                completed_partial = tasks.complete(task_id,
                    log=f"已保留 {len(cards)} 道同页完整边界题稿，{len(page_errors)} 页识别未完成；可校对题稿并显式补做失败页。未确认片段已隔离。",
                    partial=True, data=cards, generate_answers=generate_answers, document_type="pdf",
                    page_images=list(page_urls), page_numbers=[number + 1 for number in target_page_indices],
                    temp_assets=list(dict.fromkeys(temp_assets)), diagnostics=diagnostics)
                if not completed_partial:
                    delete_temp_assets(temp_assets)
                return
        tmp_pdf_path.unlink(missing_ok=True)
        if mineru_source is not None and not mineru_figures_only:
            used = sorted(index + 1 for index, item in joint_page_results.items() if item.get("used_mineru"))
            diagnostics["pdf_mineru_trial"] = {
                "bundle_sha256": mineru_source.bundle_sha256,
                "candidate_pages": sorted(target_page_indices[index] + 1 for index in mineru_pending),
                "used_pages": used,
            }
        if recovery is not None:
            recovery.update(phase="split_started", failed_pages=[])
            diagnostics.pop("pdf_failed_pages", None)
            diagnostics["pdf_partial_checkpoint"] = checkpoint_summary(recovery)
            tasks.update(task_id, pdf_resume_state=recovery, diagnostics=diagnostics)

        regional_results = _record_vision_usage(diagnostics, extraction_plan, joint_page_results, detail_results)
        finish_stage("extraction")
        tasks.check_cancelled(task_id)
        if pdf_strategy == "layout_aware":
            if mineru_api_enabled and not use_mineru_ocr:
                from mathbank.pdf_figures import describe_figure_slots

                can_locate = any(
                    len(describe_figure_slots(ocr_results[index] or "", page_num)) == 1
                    for index, page_num in enumerate(target_page_indices)
                )
                diagnostics["pdf_mineru_api"] = {"status": "no_eligible_slot"}
                if can_locate:
                    mineru_source = fetch_mineru_source(
                        "正在向 MinerU 请求 PDF 配图位置，题文与原答案沿用已完成的转录…")
                    mineru_figures_only = mineru_source is not None

            def report_layout_progress(local_index, message):
                check_pdf_cancelled()
                tasks.update(
                    task_id, status="layout_analysis",
                    progress=72 + int(7 * local_index / max(1, total_target_pages)),
                    log=message,
                )

            # Each independent layout request shares the process-wide vision
            # bound. Local validation/cropping never occupies an HTTP permit.
            layout_result = enrich_pdf_with_figures(
                file_bytes, target_page_indices, page_images, page_urls,
                ocr_results, {target_page_indices[index] for index in all_ocr_indices},
                output_dir=Path(temp_upload_dir), url_prefix=f"/{upload_url_prefix}/tmp",
                task_id=task_id, check_cancelled=check_pdf_cancelled,
                register_asset=register_figure_asset, report_progress=report_layout_progress,
                report_attempt=report_pdf_attempt,
                precomputed_layouts={index: item["layout"] for index, item in joint_page_results.items()},
                precomputed_page_infos=page_layout_infos,
                vision_semaphore=ocr_capacity.auxiliary,
                mineru_figure_source=mineru_source if mineru_figures_only or use_mineru_ocr else None,
            )
            if "pdf_mineru_api" in diagnostics:
                diagnostics["pdf_mineru_api"]["used_figures"] = sum(
                    1 for page in layout_result["pages"] for figure in page["figures"]
                    if figure.get("mineru_crop") and figure.get("attached")
                )
                message = diagnostics["pdf_mineru_api"].get("message")
                if message:
                    layout_result["diagnostics"]["notes"].append(message)
            from mathbank.pdf_layout import crop_pdf_figure

            def crop_choice_grid(page, box, figure_id):
                path = crop_pdf_figure(page, box, Path(temp_upload_dir), f"/{upload_url_prefix}/tmp",
                                       f"pdf_figure_{task_id}_{page.number}_{figure_id}")
                register_figure_asset(path)
                return path

            with fitz.open(stream=file_bytes, filetype="pdf") as source_pdf:
                if pdf_verify_suspicions:
                    from mathbank.pdf_import_figures import review_suspect_crops
                    review_suspect_crops(
                        layout_result, ocr_results, page_images, document=source_pdf, task_id=task_id,
                        output_dir=Path(temp_upload_dir), url_prefix=f"/{upload_url_prefix}",
                        uploads_dir=uploads_dir, semaphore=ocr_capacity.auxiliary,
                        register_asset=register_figure_asset, check_cancelled=check_pdf_cancelled,
                        progress=lambda message: tasks.update(task_id, log=message), post=post_chat_completion,
                    )
                from mathbank.pdf_import_figures import group_repeated_margin_warning
                group_repeated_margin_warning(layout_result, source_pdf, joint_page_results, check_pdf_cancelled)
                protect_choice_grids(layout_result, source_pdf, crop=crop_choice_grid,
                                     check_cancelled=check_pdf_cancelled)
            ocr_results = layout_result["page_texts"]
            diagnostics["pdf_layout"] = layout_result["diagnostics"]
            diagnostics["pdf_layout"]["joint_visual_calls"] = sum(item.get("visual_calls", 1) for item in joint_page_results.values())
            diagnostics["pdf_layout"]["regional_visual_calls"] = sum(item.get("visual_calls", 1) for item in regional_results)
            diagnostics["pdf_joint_usage"] = {
                key: sum(item["usage"][key] for item in joint_page_results.values())
                for key in ("prompt_tokens", "completion_tokens", "total_tokens")
                if joint_page_results and all(key in item.get("usage", {}) for item in joint_page_results.values())
            }
            tasks.update(task_id, pdf_layout={
                "schema": layout_result["schema"], "pages": layout_result["pages"],
            }, diagnostics=diagnostics)
        finish_stage("figures")
        source_pages = []
        source_pages.extend(_source_page_receipts(extraction_plan, ocr_results, layout_result, joint_page_results))
        if layout_result is not None and recovery is None and source_pages:
            from mathbank.pdf_exam_structure import numbered_transcript, record_joined_options
            from mathbank.pdf_transcription_scopes import align_witnessed_pages
            if any(page["origin"] == "joint_vision" for page in source_pages):
                with fitz.open(stream=file_bytes, filetype="pdf") as source_pdf:
                    if align_witnessed_pages(source_pdf, source_pages, joint_page_results, diagnostics,
                            source_document_sha256=hashlib.sha256(file_bytes).hexdigest(),
                            transcript_normalizer=process_ocr_illustrations, check_cancelled=check_pdf_cancelled):
                        ocr_results = [page["markdown"] for page in source_pages]
                        layout_result["page_texts"] = ocr_results
            formatted = numbered_transcript(source_pages)
            if formatted:
                ocr_results, count = formatted
                diagnostics["pdf_numbered_exam"] = {"paired_questions": count}
                for page, text in zip(source_pages, ocr_results):
                    page["transcribed_markdown"] = page["markdown"]
                    page["markdown"] = text
                layout_result["page_texts"] = ocr_results
                if record_joined_options(source_pages, layout_result, joint_page_results):
                    tasks.update(task_id, pdf_layout={
                        "schema": layout_result["schema"], "pages": layout_result["pages"],
                    }, diagnostics=diagnostics)
        if source_pages:
            tasks.update(task_id, pdf_source_pages=source_pages)

        full_latex_content = merge_pdf_page_texts(ocr_results)
        if not full_latex_content.strip():
            raise ValueError("所选 PDF 页面未能提取出可解析的文字内容。")

        return full_latex_content, inspector_result.get("_native_source_review_evidence"), {
            index: item.get("_transcription_witness") for index, item in joint_page_results.items()
        }

    def register_figure_asset(path):
        temp_assets.append(path)
        if not tasks.add_temp_asset(task_id, path):
            raise TaskCancelled("PDF 任务已移除。")
        check_pdf_cancelled()

    try:
        check_pdf_cancelled()
        if split_retry is None:
            prepared = prepare_for_splitting()
            if prepared is None:
                return
            full_latex_content, native_evidence, witnesses = prepared
        else:
            temp_assets = list(split_retry["temp_assets"])
            document_input = (tasks.snapshot(task_id) or {}).get("document_input") or {}
            if (split_retry.get("task_id") != task_id or split_retry.get("binding") != source_binding(document_input)
                    or split_retry.get("source_sha256") != hashlib.sha256(file_bytes).hexdigest()
                    or split_retry.get("asset_hashes") != _pdf_split_asset_hashes(
                        split_retry["asset_hashes"], uploads_dir=uploads_dir,
                        upload_url_prefix=upload_url_prefix, check_cancelled=check_pdf_cancelled)):
                raise ValueError("原识图结果或图像已变化，请重新上传 PDF。")
            full_latex_content = split_retry["full_source"]
            layout_result = split_retry["layout"]
            ocr_results = split_retry["page_texts"]
            source_pages = split_retry["source_pages"]
            target_page_indices = split_retry["page_indices"]
            page_urls = split_retry["page_urls"]
            diagnostics = split_retry["diagnostics"]
            diagnostics["pdf_split_resumed"] = {
                "reused_pages": len(target_page_indices),
                "previous_calls": ((diagnostics.get("pdf_split_resumed") or {}).get("previous_calls", 0)
                                   + (diagnostics.get("pdf_splitting") or {}).get("calls", 0)),
            }
            # A failed validation or postprocessing error cannot reuse an old receipt.
            tasks.update(task_id, pdf_split_resume_state=None)

        finish_stage("source")
        tasks.update(
            task_id,
            status="ai_splitting",
            progress=80,
            log="文本与公式准备就绪！正在调用大模型拆解题目与标注属性...",
        )
        tasks.check_cancelled(task_id)

        task = tasks.snapshot(task_id) or {}
        options = (task.get("document_input") or {}).get("options") or {}
        paper_title = str(options.get("paper_title") or "").strip()
        if not paper_title:
            paper_title = extract_title_from_latex(full_latex_content) or os.path.splitext(filename)[0]
        source_content = (re.sub(r"<!-- MATHBANK_PDF_PAGE:\d+ -->", "", full_latex_content)
                          if layout_result is not None else full_latex_content)
        locked_source, math_locks = (
            lock_visible_math(source_content, task_id.replace("-", "")[:16])
            if layout_result is not None else (source_content, {}))
        if layout_result is not None:
            diagnostics["math_locks_created"] = len(math_locks)
        from mathbank.import_integrity import ImportIntegrity
        integrity = ImportIntegrity(source_content, kind="pdf")
        retain_split_input(source_content, locked_source)
        if split_retry is not None and split_retry["model_source_sha256"] != hashlib.sha256(
                locked_source.encode("utf-8")).hexdigest():
            raise ValueError("原拆题输入已变化，请重新上传 PDF。")

        source_assets = {}
        for page in (layout_result or {}).get("pages", []):
            for figure in page.get("figures", []):
                url = figure.get("image_path")
                if isinstance(url, str):
                    source_assets[url] = str(resolve_upload_asset(url, uploads_dir=uploads_dir,
                        url_prefix=upload_url_prefix))

        def full_split(*, max_attempts, preserve_source_answers):
            nonlocal retry_material
            # Only the request itself can make this phase eligible for retry.
            # Use the complete source and asset receipts of that request.
            if cloud_only and task.get("document_input"):
                material = {
                    "full_source": full_latex_content, "layout": layout_result,
                    "page_texts": ocr_results, "source_pages": source_pages,
                    "page_indices": target_page_indices, "page_urls": page_urls,
                    "temp_assets": temp_assets,
                }
                if len(json.dumps(material, ensure_ascii=False).encode("utf-8")) <= PDF_SPLIT_RETRY_MAX_BYTES:
                    try:
                        asset_hashes = _pdf_split_asset_hashes(
                            [*page_urls, *source_assets], uploads_dir=uploads_dir,
                            upload_url_prefix=upload_url_prefix, check_cancelled=check_pdf_cancelled)
                    except (OSError, ValueError):
                        # A cache receipt is optional on the first attempt.
                        # Resume itself validates every asset before any POST.
                        pass
                    else:
                        retry_material = {
                            **material, "task_id": task_id,
                            "binding": source_binding(task["document_input"]),
                            "source_sha256": hashlib.sha256(file_bytes).hexdigest(),
                            "model_source_sha256": hashlib.sha256(locked_source.encode("utf-8")).hexdigest(),
                            "asset_hashes": asset_hashes,
                        }
            return parse_paper_text(
                locked_source, False, diagnostics=diagnostics, pdf_retry=True,
                preserve_source_answers=preserve_source_answers, pdf_max_attempts=max_attempts,
                check_cancelled=check_pdf_cancelled, report_attempt=report_pdf_split_attempt,
                **({"model_config": pdf_parse_model} if pdf_parse_model else {}))

        pdf_preserved_indices = frozenset()
        if layout_result is not None:
            if split_retry is None:
                from mathbank.pdf_hybrid_request import prepare_pdf_task_plan, request_pdf_hybrid
                from mathbank.pdf_hybrid_plan import pdf_hybrid_plan_diagnostics

                pdf_plan = prepare_pdf_task_plan(source_content, diagnostics, source_pages=source_pages,
                    layout_result=layout_result, task_id=task_id, generation=0,
                    source_document_sha256=hashlib.sha256(file_bytes).hexdigest(),
                    native_evidence=native_evidence, witnesses=witnesses,
                    transcript_normalizer=process_ocr_illustrations, figure_assets=source_assets)
                diagnostics["pdf_hybrid"] = pdf_hybrid_plan_diagnostics(pdf_plan)
                if pdf_plan["mode"] in {"hybrid", "whole_metadata"}:
                    parse_model = pdf_parse_model or os.getenv("PREFER_PARSE_MODEL") or os.getenv("DEEPSEEK_PARSE_MODEL", "deepseek-flash")
                    hybrid_result = request_pdf_hybrid(pdf_plan, get_curriculum(),
                        provider=resolve_text_provider(parse_model), post=post_chat_completion, diagnostics=diagnostics,
                        normalize_fillin=normalize_fillin_macro, task_id=task_id, generation=0,
                        check_cancelled=check_pdf_cancelled,
                        full_source_fallback=lambda: full_split(max_attempts=1, preserve_source_answers=True))
                    parsed_questions = hybrid_result.questions
                    pdf_preserved_indices = hybrid_result.preserved_indices
                    diagnostics["pdf_hybrid"]["partial"] = hybrid_result.partial
                else:
                    parsed_questions = full_split(max_attempts=2, preserve_source_answers=True)
            else:
                parsed_questions = full_split(max_attempts=1, preserve_source_answers=True)
            tasks.check_cancelled(task_id)
            staged = copy.deepcopy(parsed_questions) if pdf_preserved_indices else parsed_questions
            diagnostics.update(reconcile_visible_math(staged, math_locks, source_content))
            if pdf_preserved_indices:
                for index, candidate in enumerate(staged):
                    if index not in pdf_preserved_indices:
                        parsed_questions[index] = candidate
                    elif candidate.get("source_review"):
                        parsed_questions[index]["source_review"] = candidate["source_review"]
            finalize_source_answers(parsed_questions, source_content)
            if (pdf_verify_suspicions and not pdf_preserved_indices and split_retry is None
                    and recovery is None and not layout_result.get("issues")
                    and all(b == a + 1 for a, b in zip(target_page_indices, target_page_indices[1:]))
                    and not diagnostics.get("pdf_hybrid", {}).get("partial")):
                pdf_preserved_indices = recover_interior_questions(
                    parsed_questions, source_content, diagnostics, get_curriculum)
            restore_source_anchors(parsed_questions, source_content, diagnostics, source_assets)
            diagnostics["pdf_source_field_protection"] = enforce_source_fields(parsed_questions, source_content, layout_result)
            from mathbank.pdf_fidelity import protect_pdf_card_text
            protect_pdf_card_text(parsed_questions, source_content, diagnostics, source_pages,
                                  [i + 1 for i in target_page_indices])
            from mathbank.import_formula_review import mark_formula_risks
            mark_formula_risks(parsed_questions, diagnostics, layout=layout_result)
            apply_pdf_layout_reviews(parsed_questions, layout_result, diagnostics)
            isolate_shared_pdf_figures(
                parsed_questions, layout_result, output_dir=Path(temp_upload_dir),
                url_prefix=f"/{upload_url_prefix}/tmp", register_asset=register_figure_asset,
                check_cancelled=check_pdf_cancelled,
            )
        else:
            parsed_questions = full_split(max_attempts=1 if split_retry else 2, preserve_source_answers=False)
        tasks.check_cancelled(task_id)
        final_questions = postprocess_questions(
            parsed_questions,
            paper_title,
            task_id,
            None if layout_result is not None else ocr_results,
            preserved_indices=pdf_preserved_indices,
        )
        for question in final_questions:
            if options.get("paper_title"):
                question["source"] = paper_title
            for field in ("content", "answer_markdown"):
                text = question.get(field)
                if not text:
                    continue
                question[field], _, unresolved = clean_empty_fraction_wrappers(text)
                if unresolved:
                    review = question.setdefault("source_review", {})
                    review["required"] = True
                    hint = "公式存在无法从已有内容恢复的空分母，请对照原页核对。"
                    if hint not in review.setdefault("reasons", []):
                        review["reasons"].append(hint)
        integrity.prepare(final_questions, diagnostics, allow_restore=(
            layout_result is not None and recovery is None and not pdf_preserved_indices
            and not diagnostics.get("pdf_hybrid", {}).get("partial")
            and not diagnostics.get("pdf_question_validation", {}).get("rejected_count")
            and all(b == a+1 for a,b in zip(target_page_indices, target_page_indices[1:]))))
        if layout_result is not None:
            from mathbank.pdf_symbol_risks import annotate_pdf_symbol_risks
            from mathbank.pdf_answer_pairs import check_answer_pairs
            check_answer_pairs(final_questions, source_content, diagnostics, source_pages,
                               [i + 1 for i in target_page_indices])
            from mathbank.pdf_review_plan import plan_card_checks, retain_layout_reviews
            plan_card_checks(final_questions, diagnostics, integrity.fields)
            annotate_pdf_symbol_risks(final_questions, diagnostics)
            # Refresh explanations only: reapplying layout attachment here
            # would undo the independently cloned image identity above.
            refresh_pdf_review_items(final_questions, layout_result, diagnostics)
            complete_placements(final_questions, diagnostics, get_curriculum=get_curriculum,
                enabled=pdf_verify_suspicions and split_retry is None and recovery is None,
                model_config=pdf_parse_model, post=post_chat_completion, check_cancelled=check_pdf_cancelled,
                progress=lambda message: tasks.update(task_id, log=message))
            finish_stage("split")
            if pdf_verify_suspicions and diagnostics.get("source_review_count"):
                preview = {}
                if cloud_only and recovery is None and final_questions:
                    for index, question in enumerate(final_questions):
                        question["pdf_review_card_id"] = f"{task_id}-{index}"
                    preview = {"pdf_review_preview": True, "data": copy.deepcopy(final_questions)}
                review_updated = tasks.update(
                    task_id, status="source_verification", progress=90,
                    **preview,
                    log="正在对照原页核验疑点，发现明确差异后将尝试修正并复核...",
                    diagnostics=copy.deepcopy(diagnostics),
                )
                review_preview_published = bool(preview and review_updated)
                _verify_source_suspicions(
                    final_questions, diagnostics, page_urls, target_page_indices, source_pages, temp_assets,
                    file_bytes=file_bytes,
                    gate=ocr_capacity.auxiliary, check_cancelled=lambda: tasks.check_cancelled(task_id),
                    report_progress=lambda message: tasks.update(task_id, log=message),
                )

            else:
                diagnostics["pdf_source_verification"] = {
                    "status": "no_candidates" if pdf_verify_suspicions else "disabled",
                    "calls": 0, "checked": 0, "confirmed": 0,
                    "pending": diagnostics.get("source_review_count", 0),
                    "skipped": 0, "usage": {},
                }
        if layout_result is not None and diagnostics.get("pdf_source_verification", {}).get("checked"):
            # Verification may offer a repair, but cannot replace physically
            # bound option tables or already acquired printed answer blocks.
            enforced = enforce_source_fields(final_questions, source_content, layout_result)
            if any(enforced.values()):
                diagnostics["pdf_source_fields_reapplied"] = enforced
            protect_pdf_card_text(final_questions, source_content, diagnostics, source_pages,
                                  [i + 1 for i in target_page_indices])
        from mathbank.import_formula_review import finalize_formula_warnings
        finalize_formula_warnings(final_questions, diagnostics)
        integrity.finish(final_questions, diagnostics)
        revalidate_corrected_points(final_questions)
        if layout_result is not None:
            retain_layout_reviews(final_questions, diagnostics)
            from mathbank.pdf_fidelity import audit_pdf_cards
            audit_pdf_cards(final_questions, diagnostics, source_pages)
            refresh_pdf_review_items(final_questions, layout_result, diagnostics)
        make_source_review_advisory(final_questions, diagnostics)
        tasks.check_cancelled(task_id)
        if recovery is not None:
            final_questions, uncertain = merge_recovered_questions(recovery.get("cards") or [], final_questions,
                full_latex_content, source_sha256=hashlib.sha256(file_bytes).hexdigest())
            recovery.update(cards=copy.deepcopy(final_questions), phase="complete", failed_pages=[],
                            quarantined_ranges=uncertain)
            diagnostics["pdf_partial_checkpoint"] = checkpoint_summary(recovery)
            tasks.update(task_id, pdf_resume_state=recovery)
        finish_stage("review" if layout_result is not None else "split")
        diagnostics["pdf_stage_ms"] = {**stage_ms, "total": round((previous - started) * 1000)}
        rejected_count = diagnostics.get("pdf_question_validation", {}).get("rejected_count", 0)
        partial = bool(diagnostics.get("pdf_hybrid", {}).get("partial") or rejected_count)
        if recovery is not None and recovery.get("quarantined_ranges"):
            partial = True
        completion_log = (f"PDF 已保留 {len(final_questions)} 道完整题目；部分疑点题组仍需校对，未处理范围已保留，可展开原文与未匹配题段核对。"
                          if partial else "拆分完成，可选择题目导入；原文和配图说明可按需展开查看。")
        if rejected_count:
            completion_log = (f"PDF 已保留 {len(final_questions)} 道可用题目；模型返回的 {rejected_count} 项因题干或答案格式无效未接收，"
                              "请对照原 PDF 页面核对是否漏题。")
        # Preview-time manual crops register directly with the task manager.
        # The manager's list is authoritative once the cards are visible.
        final_assets = {} if review_preview_published else {"temp_assets": list(temp_assets)}
        completed = tasks.complete(
            task_id,
            log=completion_log,
            partial=partial,
            data=final_questions,
            pdf_review_preview=False,
            generate_answers=generate_answers,
            page_images=list(page_urls),
            page_numbers=[number + 1 for number in target_page_indices],
            document_type="pdf", diagnostics=diagnostics, **final_assets,
        )
        if not completed and not review_preview_published:
            delete_temp_assets(temp_assets)
    except TaskCancelled:
        if not review_preview_published:
            delete_temp_assets(temp_assets)
    except Exception as ex:
        retry_state = None
        if (retry_material is not None and isinstance(ex, PDFVisionRequestError)
                and isinstance(ex.__cause__, ValueError) and getattr(ex.__cause__, "retryable", False)
                and ex.attempts and ex.attempts[-1].get("stage") == "paper_split"):
            retry_state = {**retry_material, "diagnostics": copy.deepcopy(diagnostics)}
        # Keep source pages and completed transcripts available for inspection
        # after a failed page. The task's normal expiry owns asset cleanup.
        evidence = source_pages
        if evidence is None:
            evidence = [{"page_number": page_num + 1, "markdown": str(ocr_results[index] or ""),
                         "status": "completed" if ocr_results[index] else "failed"}
                        for index, page_num in enumerate(target_page_indices) if index < len(ocr_results)]
            evidence = evidence if sum(len(item["markdown"]) for item in evidence) <= 500_000 else None
        tasks.fail(
            task_id,
            f"PDF 智能拆解解析失败: {str(ex)}",
            document_type="pdf", pdf_split_resume_state=retry_state,
            diagnostics=copy.deepcopy(diagnostics), pdf_source_pages=evidence,
            page_images=list(page_urls), page_numbers=[number + 1 for number in target_page_indices[:len(page_urls)]],
            **({} if review_preview_published else {"temp_assets": list(temp_assets)}),
        )
    finally:
        tmp_pdf_path.unlink(missing_ok=True)
