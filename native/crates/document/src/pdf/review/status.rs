//! Read-only rehydration of already accepted per-page receipts. There is no
//! provider transport, journal lock or cache mutation in this code path.
use super::*;
use std::collections::BTreeMap;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct StatusRequest<'a> {
    operation: &'a str,
    pdf_base64: &'a str,
    page_indices: Vec<u32>,
}

#[derive(Serialize)]
struct FragmentSource<'a> {
    document_sha256: &'a str,
    page_index: u32,
    page_sha256: &'a str,
    transcription_id: &'a str,
    transcript_sha256: &'a str,
    verification_id: Option<&'a str>,
}

struct ReceiptScope<'a> {
    dir: &'a Path,
    source: &'a str,
    identity: &'a str,
}

fn page_status(
    doc: &mut ffi::Document<'_>,
    index: u32,
    public: &mut Value,
    fragments: &mut Vec<Value>,
    unassigned: &mut Vec<Value>,
    scope: &ReceiptScope<'_>,
) -> Result<(), String> {
    let ReceiptScope {
        dir,
        source,
        identity,
    } = *scope;
    let raw = review_page(doc, index)?;
    let page_sha = sha(&raw.data);
    let tx_id = action_id(source, index, &page_sha, identity, json!("transcribe"));
    public["page_sha256"] = json!(page_sha);
    public["transcription_id"] = json!(tx_id);
    public["mupdf_warning"] = json!(raw.warnings);
    let Some(tx) = load(&dir.join(format!("{tx_id}.json")), &tx_id)? else {
        public["status"] = json!("missing");
        return Ok(());
    };
    match tx.state.as_str() {
        "pending" => {
            public["status"] = json!("transcription_unknown");
            return Ok(());
        }
        "failed" => {
            public["status"] = json!("transcription_failed");
            public["code"] = tx.value;
            return Ok(());
        }
        _ => {}
    }
    let draft = transcript(&tx.value, &page_sha, index)?;
    let digest = sha(&serde_json::to_vec(&tx.value).map_err(|_| "PDF_INVALID_TRANSCRIPTION")?);
    public["status"] = json!("transcribed");
    public["transcript_sha256"] = json!(digest);
    let mut find_verification = || -> Result<_, String> {
        let (crops, metadata) = render_crops(doc, index, &raw, &draft)?;
        let id = action_id(
            source,
            index,
            &page_sha,
            identity,
            json!(["verify", tx_id, digest, metadata]),
        );
        public["verification_id"] = json!(id);
        let Some(receipt) = load(&dir.join(format!("{id}.json")), &id)? else {
            return Ok(());
        };
        match receipt.state.as_str() {
            "pending" => public["status"] = json!("verification_unknown"),
            "failed" => {
                public["status"] = json!("verification_failed");
                public["code"] = receipt.value;
            }
            _ => {
                let visual_ok = verdict(&receipt.value, &page_sha, &digest, &crops)?;
                let (native_status, native, conflict) = native_numbers(doc, index, &draft);
                let accepted = visual_ok && !conflict && !raw.warnings;
                public["status"] = json!(if accepted {
                    "reviewed"
                } else {
                    "review_rejected"
                });
                public["source_number_status"] = json!(native_status);
                public["native_source_numbers"] = json!(native);
                public["visual_review"] = receipt.value;
                public["reviewed_crops"] = if accepted { json!(metadata) } else { json!([]) };
                public["model_review_accepted"] = json!(accepted);
            }
        }
        Ok(())
    };
    if let Err(code) = find_verification() {
        // A bad verification receipt or an unreconstructable crop must never
        // discard the independently validated transcript; it remains a draft.
        public["status"] = json!("error");
        public["code"] = json!(code);
    }
    public["draft_received"] = json!(true);
    let witness = FragmentSource {
        document_sha256: source,
        page_index: index,
        page_sha256: &page_sha,
        transcription_id: &tx_id,
        transcript_sha256: &digest,
        verification_id: public["verification_id"].as_str(),
    };
    for (ordinal, q) in draft.questions.iter().enumerate() {
        fragments.push(json!({
            "id":format!("p{index}-q{ordinal}"),
            "source":witness,
            "page_index":index,
            "ordinal":ordinal,
            "number":q.number,
            "content":q.content,
            "figure_boxes":q.figure_boxes,
            "page_review_status":public["status"],
            "human_review_required":true
        }));
    }
    if !draft.unassigned_text.is_empty() {
        unassigned.push(json!({
            "page_index":index,"content":draft.unassigned_text,"source":witness,
            "placement_verified":false
        }));
    }
    Ok(())
}

/// The caller passes the saved OCR profile identity, which does not require a
/// key. Returns only receipts for that profile and exact source. All present
/// pages are independently revalidated against freshly rendered page and crop
/// hashes. Cross-page starts and continuations are never inferred or merged.
pub fn review_status(input: &Value, cache: &Path, identity: &str) -> Result<Value, String> {
    let req = StatusRequest::deserialize(input).map_err(|_| "PDF_REVIEW_INVALID_STATUS_REQUEST")?;
    if req.operation != "status" || identity.is_empty() {
        return Err("PDF_REVIEW_INVALID_STATUS_REQUEST".into());
    }
    if req.page_indices.is_empty()
        || req.page_indices.len() > 32
        || req.page_indices.windows(2).any(|v| v[0] >= v[1])
    {
        return Err("PDF_INVALID_PAGE_SELECTION".into());
    }
    let _permit = super::super::engine::Permit::acquire()?;
    let bytes = decode_pdf(req.pdf_base64)?;
    let source = sha(&bytes);
    let mut doc = ffi::Document::open(&bytes)?;
    if req.page_indices.iter().any(|&i| i >= doc.count) {
        return Err("PDF_INVALID_PAGE_SELECTION".into());
    }
    let dir = review_directory(cache, &source);
    match files::descend(cache, &dir, false) {
        Ok(()) => {}
        Err(e) if e.kind() == io::ErrorKind::NotFound => {}
        Err(_) => return Err("PDF_CACHE_DIRECTORY_INVALID".into()),
    }
    let scope = ReceiptScope {
        dir: &dir,
        source: &source,
        identity,
    };
    let mut pages = Vec::new();
    let mut fragments = Vec::new();
    let mut unassigned = Vec::new();
    let mut counts = BTreeMap::new();
    for &index in &req.page_indices {
        let mut page = json!({"page_index":index,"status":"missing","draft_received":false,
            "model_review_accepted":false});
        if let Err(code) = page_status(
            &mut doc,
            index,
            &mut page,
            &mut fragments,
            &mut unassigned,
            &scope,
        ) {
            page["status"] = json!("error");
            page["code"] = json!(code);
        }
        *counts
            .entry(page["status"].as_str().unwrap().to_owned())
            .or_insert(0usize) += 1;
        pages.push(page);
    }
    let mut by_number: BTreeMap<u64, Vec<Value>> = BTreeMap::new();
    for f in &fragments {
        let number = f["number"].as_u64().unwrap();
        by_number
            .entry(number)
            .or_default()
            .push(json!({"fragment_id":f["id"],"page_index":f["page_index"]}));
    }
    let repeated_numbers: Vec<_> = by_number
        .into_iter()
        .filter(|(_, items)| items.len() > 1)
        .map(
            |(n, items)| json!({"number":n,"fragments":items,"resolution":"requires_human_review"}),
        )
        .collect();
    let boundaries:Vec<_>=pages.windows(2).map(|p|{
        let left=p[0]["page_index"].as_u64().unwrap();
        let right=p[1]["page_index"].as_u64().unwrap();
        let status=if right!=left+1 {"outside_selected_scope"}
            else if p.iter().any(|v|v["draft_received"]!=true) {"missing_or_unavailable_receipt"}
            else {"cross_page_placement_unverified"};
        json!({"left_page_index":left,"right_page_index":right,"status":status,"auto_joined":false})
    }).collect();
    let omitted_page_ranges: Vec<_> = {
        let mut start = 0;
        let mut out = Vec::new();
        for &p in &req.page_indices {
            if start < p {
                out.push([start, p - 1]);
            }
            start = p + 1;
        }
        if start < doc.count {
            out.push([start, doc.count - 1]);
        }
        out
    };
    let page_reviews_complete = counts.get("reviewed").copied() == Some(pages.len());
    let partial = !page_reviews_complete
        || !boundaries.is_empty()
        || !omitted_page_ranges.is_empty()
        || !unassigned.is_empty()
        || !repeated_numbers.is_empty();
    Ok(json!({
        "status":if partial{"partial"}else{"success"},
        "operation":"status","document_sha256":source,"mupdf_version":ffi::version(),
        "source_page_count":doc.count,"selected_page_indices":req.page_indices,
        "omitted_page_ranges":omitted_page_ranges,"pages":pages,"counts":counts,
        "questions":fragments,"unassigned_fragments":unassigned,
        "repeated_numbers":repeated_numbers,"boundaries":boundaries,
        "page_reviews_complete":page_reviews_complete,
        "cross_page_assembly_verified":false,"auto_adopt":false,"human_review_required":true,
        "receipt_scope":"current_saved_ocr_profile","read_only":true,"model_requests":0
    }))
}
