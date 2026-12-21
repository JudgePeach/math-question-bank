"""Private integrity evidence for first-pass PDF machine transcripts.

This proves preservation of a returned transcript and its page/figure assets,
never that the machine transcript is mathematically equivalent to the PDF.
"""
from dataclasses import dataclass
from copy import deepcopy
import hashlib
import hmac
import json
from pathlib import Path
import re
import secrets

_SECRET = secrets.token_bytes(32)
_MARKER = re.compile(r"<!-- MATHBANK_PDF_PAGE:\d+ -->")
_DIAG_KEYS = ("pdf_extraction", "pdf_native_quality", "pdf_native_repair", "pdf_layout", "pdf_failed_pages",
              "pdf_transcript_alignment", "pdf_aligned_formula_focus", "pdf_radical_candidates")

def _diagnostic_snapshot(value):
    return {key:value.get(key) for key in _DIAG_KEYS}

def _json(value):
    return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(",",":"),allow_nan=False)

def _sha(value):
    return hashlib.sha256(value.encode()).hexdigest()

def _asset(path):
    p=Path(path)
    if not p.is_file() or p.is_symlink():
        raise ValueError("transcription_asset_unavailable")
    return {"path":str(p.absolute()),"sha256":hashlib.sha256(p.read_bytes()).hexdigest()}

@dataclass(frozen=True)
class _InputWitness:
    payload: str
    signature: str

@dataclass(frozen=True)
class _TranscriptWitness:
    payload: str
    signature: str

@dataclass(frozen=True)
class _PdfTranscriptionSnapshot:
    payload: str
    signature: str

def begin_pdf_transcription_witness(image_path, page_info, *, expected_image_sha256=None, detail_views=(), request_inputs=None):
    """Called before a successful vision request; not a public confidence flag."""
    asset = _asset(image_path)
    if expected_image_sha256 is not None and asset["sha256"] != expected_image_sha256:
        raise ValueError("transcription_input_changed_before_request")
    details = []
    for view in detail_views:
        detail = _asset(view["path"])
        if detail["sha256"] != view["sha256"]:
            raise ValueError("transcription_detail_changed_before_request")
        details.append(detail)
    body=_json({"page_index":page_info["page_index"],"asset":asset,"detail_assets":details,"page_info":page_info,
                "request_inputs_sha256":_sha(_json(request_inputs)) if request_inputs is not None else None})
    return _InputWitness(body,hmac.new(_SECRET,body.encode(),hashlib.sha256).hexdigest())

def finish_pdf_transcription_witness(input_witness, result):
    if type(input_witness) is not _InputWitness or not hmac.compare_digest(input_witness.signature,
            hmac.new(_SECRET,input_witness.payload.encode(),hashlib.sha256).hexdigest()):
        return None
    data=json.loads(input_witness.payload)
    if _asset(data["asset"]["path"])!=data["asset"]:
        return None
    if any(_asset(a["path"]) != a for a in data.get("detail_assets", [])):
        return None
    if not isinstance(result.get("markdown"),str) or not result["markdown"].strip():
        return None
    body=_json({**data,"markdown":result["markdown"],"layout":result.get("layout")})
    return _TranscriptWitness(body,hmac.new(_SECRET,body.encode(),hashlib.sha256).hexdigest())

def _verify_witness(witness):
    if type(witness) is not _TranscriptWitness or not hmac.compare_digest(witness.signature,
            hmac.new(_SECRET,witness.payload.encode(),hashlib.sha256).hexdigest()):
        raise ValueError("transcription_witness_invalid")
    value=json.loads(witness.payload)
    if _asset(value["asset"]["path"])!=value["asset"]:
        raise ValueError("transcription_input_changed")
    if any(_asset(a["path"]) != a for a in value.get("detail_assets", [])):
        raise ValueError("transcription_detail_changed")
    return value


def _anchored_text(data, figures, transcript_normalizer):
    from .pdf_fidelity import clean_empty_fraction_wrappers
    from .pdf_figures import clear_resolved_figure_placeholders
    from .pdf_layout import apply_figure_anchors

    normalized, _, _ = clean_empty_fraction_wrappers(transcript_normalizer(data["markdown"]))
    before = f"<!-- MATHBANK_PDF_PAGE:{data['page_index']+1} -->\n" + normalized.strip()
    anchored = apply_figure_anchors(before, figures)
    return clear_resolved_figure_placeholders(anchored["markdown"],
        [f for f in figures if f.get("id") in set(anchored["attached"])])


def align_witnessed_pages(document, source_pages, joint_results, diagnostics, *,
                          source_document_sha256, transcript_normalizer, check_cancelled):
    """Preserve both texts. Bind adjustments to the witnessed input, page and original PDF."""
    from .pdf_transcript_alignment import align_transcript, supports_layout_review_draft

    fonts, changes = {}, []
    answer_page = False
    for page in source_pages:
        check_cancelled()
        index = page["page_number"] - 1
        result = joint_results.get(index, {})
        witness = result.get("_transcription_witness")
        if page["origin"] != "joint_vision" or not witness:
            continue
        data = _verify_witness(witness)
        before = page["markdown"]
        if data["page_index"] != index or before != _anchored_text(data, page["figures"], transcript_normalizer):
            continue
        prefix, _, text = before.partition("\n")
        answer_page = answer_page or bool(re.match(
            r"\s*(?:#+\s*)?(?:参考答案(?:与解析)?|答案与解析)[ \t]*(?:\n|$)",text))
        try:
            revised, edits = align_transcript(document[index], text, fonts, page["figures"],
                                              page_info=data.get("page_info"),layout=data.get("layout"),
                                              answer_page=answer_page)
            layout_draft = supports_layout_review_draft(
                document[index], revised, page["figures"], data.get("layout") or {},data.get("page_info"))
        except (ValueError, RuntimeError, OSError, KeyError, TypeError, IndexError, OverflowError):
            continue  # Native evidence is optional, the original OCR survives intact.
        if layout_draft and not page["figures"]:
            from .pdf_fraction_alignment import confirmed_radical_candidates
            from .pdf_transcript_alignment import _traced
            try:
                count = confirmed_radical_candidates(document[index], revised, data.get("page_info") or {},
                                                       _traced(document[index]))
            except (ValueError, RuntimeError, OSError, KeyError, TypeError, IndexError, OverflowError):
                count = 0
            if count:
                diagnostics.setdefault("pdf_radical_candidates", {})[str(index)] = count
        if not edits and not layout_draft:
            continue
        after = prefix + "\n" + revised
        focus = None
        if edits:
            from .content_locks import _formulas
            # Edits have offsets in the original response. Look up protected
            # formulas in the revised text, including earlier length changes.
            spans, delta = list(_formulas(revised)), 0
            for edit in edits:
                slot = edit["start"] + delta - int(edit["kind"]=="formula_review_note")
                delta += len(edit["after"])-len(edit["before"])
                if edit["kind"] in {"missing_cjk_glyph","extra_cjk_glyph","repeated_ink_term","horizontal_glyph","numeric_table_cell","score_annotation"}:
                    line = revised[revised.rfind("\n",0,slot)+1:].partition("\n")[0].strip()
                    if line:
                        edit["line_sha256"] = _sha(line)
                formulas = [f.formula for f in spans if f.start <= slot < f.end]
                if len(formulas) != 1:
                    continue
                if edit["kind"] in {"fraction_bar_extent","absolute_value_bars","angle_glyph",
                                    "fraction_outer_sign","vector_label_case"}:
                    edit["formula_sha256"] = _sha(formulas[0])
                if (before.count("[公式待核对]") == 1 and "[公式待核对]" not in after
                        and "[公式待核对]" in edit["before"] and revised.count(formulas[0]) == 1
                        and edit["kind"] in {"fraction_bar_extent","formula_review_note"}):
                    focus = _sha(formulas[0])
                    diagnostics.setdefault("pdf_aligned_formula_focus", {})[str(index)] = focus
            data["alignment"] = {"original": _sha(before), "result": _sha(after),
                                 "document": source_document_sha256, "focus": focus}
            page.update(unaligned_markdown=before, markdown=after)
        if layout_draft:
            data["layout_review_draft"] = {"result": _sha(after), "document": source_document_sha256}
        body = _json(data)
        result["_transcription_witness"] = _TranscriptWitness(
            body, hmac.new(_SECRET,body.encode(),hashlib.sha256).hexdigest())
        changes.extend({"page_number": index+1, "kind": edit["kind"],
                        "start": len(prefix)+1+edit["start"], "end": len(prefix)+1+edit["end"],
                        **({"formula_sha256":edit["formula_sha256"]} if "formula_sha256" in edit else {}),
                        **({"line_sha256":edit["line_sha256"]} if "line_sha256" in edit else {}),
                        "before_sha256": _sha(edit["before"]), "after_sha256": _sha(edit["after"])}
                       for edit in edits)
    if changes:
        diagnostics["pdf_transcript_alignment"] = changes
    return bool(changes)


def finalize_pdf_transcription_snapshot(source,diagnostics,*,source_document_sha256,source_pages,
                                        layout_result,witnesses,transcript_normalizer,figure_assets):
    """Bind the exact first-pass result after deterministic figure attachment."""
    if (not isinstance(source,str) or len(source)>500000 or not isinstance(source_pages,list)
            or not isinstance(layout_result,dict) or len(source_pages)>80):
        return None
    layout_pages={p["page_index"]:p for p in layout_result.get("pages",[])}
    formatted = any("transcribed_markdown" in page for page in source_pages)
    if formatted:
        from .pdf_exam_structure import numbered_transcript
        if not all(isinstance(page.get("transcribed_markdown"), str) for page in source_pages):
            return None
        original = [dict(page, markdown=page["transcribed_markdown"]) for page in source_pages]
        projection = numbered_transcript(original)
        if not projection or projection[0] != [page.get("markdown") for page in source_pages]:
            return None
    records, assets, pieces, cursor = [], [], [], 0
    for page in source_pages:
        number=page.get("page_number");origin=page.get("origin");marked=str(page.get("markdown") or "").strip()
        if type(number) is not int or number<=0 or not marked:
            return None
        index=number-1;state=layout_pages.get(index,{})
        text=_MARKER.sub("",marked)
        reasons=[];eligible=False
        aligned_focus = None
        layout_draft = False
        witness=witnesses.get(index)
        if origin in {"joint_vision","regional_vision"} and witness is not None:
            data=_verify_witness(witness)
            if data["page_index"]!=index:
                return None
            initial_figures = data.get("layout", {}).get("figures", [])
            final_figures = state.get("figures", [])
            if not isinstance(initial_figures, list) or len(initial_figures) != len(final_figures):
                return None
            initial_by_slot = {f.get("slot_id"): f for f in initial_figures if isinstance(f, dict)}
            if len(initial_by_slot) != len(initial_figures) or any(not slot for slot in initial_by_slot):
                return None
            for figure in final_figures:
                initial = initial_by_slot.get(figure.get("slot_id"))
                if initial is None or any(initial.get(key) != figure.get(key)
                        for key in ("candidate_ids", "model_bbox_raw", "native_box")):
                    return None
            expected = _anchored_text(data, state.get("figures", []), transcript_normalizer)
            # A trailing image may add a real final line break. Match its
            # original, untrimmed attachment before deriving merged offsets.
            actual = page["transcribed_markdown"] if formatted else page["markdown"]
            if "alignment" in data:
                aligned_focus = diagnostics.get("pdf_aligned_formula_focus", {}).get(str(index))
                if (page.get("unaligned_markdown") != expected or data["alignment"] != {
                        "original": _sha(expected), "result": _sha(actual), "document": source_document_sha256,
                        "focus": aligned_focus}):
                    return None
            elif expected != actual or "unaligned_markdown" in page:
                return None
            layout_draft = data.get("layout_review_draft") == {
                "result": _sha(actual), "document": source_document_sha256}
            assets.append(data["asset"])
            assets.extend(data.get("detail_assets", []))
            eligible=True
            if data.get("layout",{}).get("page_complete") is not True:
                reasons.append("first_pass_reported_incomplete")
            if state.get("status")!="checked" or state.get("warnings"):
                reasons.append("first_pass_layout_requires_review")
        else:
            if formatted:
                return None
            reasons.append("no_verified_visual_transcript_witness")
        for figure in state.get("figures",[]):
            url=figure.get("image_path")
            path=figure_assets.get(url)
            if isinstance(path,str):
                assets.append(_asset(path))
            else:
                reasons.append("figure_asset_not_bound")
            if not figure.get("attached") or figure.get("review_reasons") or figure.get("review_required"):
                reasons.append("figure_requires_review")
        records.append({"page_index":index,"page_number":number,"range":[cursor,cursor+len(text)],
            "origin":origin,"snapshot_eligible":eligible and not reasons,"reliable":False,
            "native_reliable":False,"source_basis":"first_pass_transcription",
            "reasons":reasons,"global_reasons":[],"figure_ownership":"first_pass_bound"})
        if aligned_focus and formatted and state.get("status") == "checked" and set(reasons) <= {
                "first_pass_reported_incomplete","first_pass_layout_requires_review"}:
            from .import_formula_review import aligned_formula_span
            if aligned_formula_span(text, state.get("warnings", []), aligned_focus):
                # Still ineligible for a metadata certificate. Carry the
                # corrected draft into the ordinary independent page review.
                records[-1]["aligned_draft_needs_review"] = True
        if (formatted and (reasons == ["first_pass_layout_requires_review"] or
                (layout_draft and reasons == ["first_pass_reported_incomplete", "first_pass_layout_requires_review"]))
                and state.get("status") == "checked" and state.get("warnings")
                and any(issue.get("page_index") == index and issue.get("page_wide")
                        and issue.get("reason") == "；".join(state["warnings"])
                        for issue in layout_result.get("issues", []))):
            # Preserve a complete original instead of asking a text-only
            # model to redraw/locate an unverified picture. The page-wide
            # issue must still be delivered to the teacher.
            records[-1]["layout_draft_needs_review"] = True
        pieces.append(text);cursor+=len(text)+2
    if "\n\n".join(pieces)!=source or len({r["page_number"] for r in records})!=len(records):
        return None
    for record in records[:-1]:record["range"][1]+=2
    public_layout=deepcopy(layout_result)
    for page in public_layout.get("pages",[]):
        for figure in page.get("figures",[]):figure.pop("_absolute_path",None)
    payload=_json({"source_sha256":_sha(source),"source_document_sha256":source_document_sha256,
        "diagnostics":_diagnostic_snapshot(diagnostics),
        "source_pages":source_pages,"layout_result":public_layout,"pages":records,"assets":assets,
        "global_reasons":[],"source_basis":"first_pass_transcription","native_reliable":False})
    return _PdfTranscriptionSnapshot(payload,hmac.new(_SECRET,payload.encode(),hashlib.sha256).hexdigest())

def verify_pdf_transcription_snapshot(source,diagnostics,evidence,*,source_document_sha256,
                                     source_pages,layout_result):
    if type(evidence) is not _PdfTranscriptionSnapshot or not hmac.compare_digest(evidence.signature,
            hmac.new(_SECRET,evidence.payload.encode(),hashlib.sha256).hexdigest()):
        return {"status":"uncertain","global_reasons":["first_pass_snapshot_missing"]}
    value=json.loads(evidence.payload)
    if (value["source_sha256"]!=_sha(source) or value["source_document_sha256"]!=source_document_sha256
            or value["source_pages"]!=source_pages or value["layout_result"]!=layout_result
            or value["diagnostics"]!=_diagnostic_snapshot(diagnostics)):
        return {"status":"uncertain","global_reasons":["first_pass_snapshot_changed"]}
    try:
        if any(_asset(a["path"])!=a for a in value["assets"]):
            return {"status":"uncertain","global_reasons":["first_pass_asset_changed"]}
    except (ValueError,OSError):
        return {"status":"uncertain","global_reasons":["first_pass_asset_missing"]}
    return {**value,"status":"ready","proof_sha256":_sha(evidence.payload)}
