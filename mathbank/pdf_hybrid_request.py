"""PDF adapters retain native and first-pass-transcript evidence distinctions."""
from mathbank.source_hybrid_request import request_source_hybrid, SourceHybridResult
from mathbank.source_metadata import (
    SourceMetadataContractError,
    SourceMetadataMessageBudgetError as PdfHybridMessageBudgetError,
)
from mathbank.pdf_hybrid_plan import (
    PdfHybridPlanError, require_pdf_hybrid_plan, require_pdf_snapshot_hybrid_plan,
    pdf_hybrid_plan_diagnostics,
)

def request_pdf_hybrid(plan,*args,**kwargs):
    validator=(require_pdf_hybrid_plan if plan.get("source_basis")=="native_pdf"
               else require_pdf_snapshot_hybrid_plan)
    result = request_source_hybrid(plan,*args,**kwargs,plan_validator=validator,
        plan_diagnostics=pdf_hybrid_plan_diagnostics,
        hard_stop_errors=(SourceMetadataContractError,PdfHybridPlanError),
        diagnostics_key="pdf_hybrid",source_label="PDF",allowed_modes=("hybrid","whole_metadata"))

    if result.partial and plan.get("source_basis") == "first_pass_transcription":
        return _keep_paired_drafts(plan, result, kwargs["diagnostics"]["pdf_hybrid"])
    return result


def prepare_pdf_task_plan(source,diagnostics,*,source_pages,layout_result,task_id,generation,
                          source_document_sha256,native_evidence,witnesses,transcript_normalizer,figure_assets):
    from .source_metadata import reuse_source_structure
    with reuse_source_structure(source):
        return _prepare_plan(source, diagnostics, source_pages=source_pages, layout_result=layout_result,
            task_id=task_id, generation=generation, source_document_sha256=source_document_sha256,
            native_evidence=native_evidence, witnesses=witnesses, transcript_normalizer=transcript_normalizer,
            figure_assets=figure_assets)


def _prepare_plan(source,diagnostics,*,source_pages,layout_result,task_id,generation,
                  source_document_sha256,native_evidence,witnesses,transcript_normalizer,figure_assets):
    from .pdf_source_scopes import finalize_pdf_source_review_evidence
    from .pdf_transcription_scopes import finalize_pdf_transcription_snapshot
    from .pdf_hybrid_plan import build_pdf_hybrid_plan,build_pdf_snapshot_hybrid_plan
    common={"source_pages":source_pages,"layout_result":layout_result,"task_id":task_id,
            "generation":generation,"source_document_sha256":source_document_sha256,
            "min_metadata_source_fraction":0.5}
    evidence=finalize_pdf_source_review_evidence(source,diagnostics,
        source_document_sha256=source_document_sha256,source_pages=source_pages,layout_result=layout_result,
        native_evidence=native_evidence,asset_paths=figure_assets)
    plan=build_pdf_hybrid_plan(source,diagnostics,source_review_evidence=evidence,**common)
    if plan["mode"]=="original" and source_pages:
        snapshot=finalize_pdf_transcription_snapshot(source,diagnostics,
            source_document_sha256=source_document_sha256,source_pages=source_pages,layout_result=layout_result,
            witnesses=witnesses,transcript_normalizer=transcript_normalizer,figure_assets=figure_assets)
        plan=build_pdf_snapshot_hybrid_plan(source,diagnostics,source_review_evidence=snapshot,**common)
    return plan


def _keep_paired_drafts(plan, result, report):
    """Recover isolated, numbered text pairs after a scoped split failed.

    The caller validated the signed source and assets after the last request.
    Never use rejected model content, infer ownership from output order, or
    change the partial status of the task.
    """
    from .question_assets import embedded_question_assets

    inspection = plan["_inspection"]
    if (not inspection.get("eligible") or not plan.get("_source_pages")
            or not all("transcribed_markdown" in page for page in plan["_source_pages"])
            or result.preserved_indices != frozenset(range(len(result.questions)))):
        return result
    failed = set(report["failed_group_ids"])
    missing = {}
    for group in plan["groups"]:
        if group["id"] not in failed:
            if group["route"] != "metadata":
                return result
            continue
        if (group["route"] != "split" or len(group["question_ids"]) != 1 or group["figure_ids"]
                or group["reasons"] != ["pdf_snapshot_page_requires_review"]):
            return result
        missing[group["question_ids"][0]] = group
    originals = inspection["questions"]
    if not 1 <= len(missing) <= 6 or len(originals) != len(result.questions) + len(missing):
        return result
    kept, drafts = [], []
    accepted = iter(result.questions)
    for original in originals:
        group = missing.get(original["id"])
        body, answer = original["content"], original["answer_markdown"]
        if group is None:
            card = next(accepted)
            if (card["content"] != body
                    or card["answer_markdown"].removeprefix("[EXTRACTED_ORIGINAL]").strip() != answer.strip()):
                return result
            kept.append(card)
            continue
        number = original["source_number"]
        kind = original.get("explicit_question_type")
        if (group["owned_ranges"] != [original["source_range"], original["answer_source_range"]]
                or not original["raw_answer"].lstrip().startswith(f"{number}．")
                or not body.strip() or not answer.strip() or not kind or len(body)+len(answer) > 12000
                or embedded_question_assets(body, answer)
                or any(tag in body+answer for tag in ("插图待补", "![", "<img", "\\includegraphics", "如图", "见图"))):
            return result
        drafts.append(number)
        kept.append({"content": body, "answer_markdown": "[EXTRACTED_ORIGINAL]" + answer,
                     "question_type": kind, "difficulty": None, "knowledge_points": [],
                     "referenced_images": [], "source": "",
                     "classification_review": {"required": True, "message": "请核对转录稿的题型和分类。"},
                     "source_review": {"required": True, "reasons": [
                         "拆题未完成，已保留原题号对应的首次转录稿，题干和答案均需对照原页。"]}})
    report.update(paired_draft_numbers=drafts, question_count=len(kept))
    return SourceHybridResult(kept, frozenset(range(len(kept))), True)
