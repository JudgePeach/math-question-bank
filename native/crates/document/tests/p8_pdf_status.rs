//! Multi-page receipt assembly must be purely local and never lose fragments.
#![cfg(feature = "mupdf")]
#[allow(dead_code)]
#[path = "../../../validation/p8_pdf_cases.rs"]
mod cases;

use base64::{engine::general_purpose::STANDARD, Engine};
use mathbank_document::pdf::{review_status, review_with};
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::{
    collections::BTreeMap,
    fs,
    path::{Path, PathBuf},
};

const PROFILE: &str = "fake-ocr-profile";

fn sha(bytes: &[u8]) -> String {
    format!("{:x}", Sha256::digest(bytes))
}

fn response(m: &Value, page: u32, readings: &[(u32, &str)], unassigned: &str) -> String {
    let parts = m[1]["content"].as_array().unwrap();
    let image = parts.iter().find(|p| p["type"] == "image_url").unwrap();
    let png = STANDARD
        .decode(
            image["image_url"]["url"]
                .as_str()
                .unwrap()
                .strip_prefix("data:image/png;base64,")
                .unwrap(),
        )
        .unwrap();
    assert!(png.starts_with(b"\x89PNG"));
    let page_digest = sha(&png);
    if unassigned == "@verification" {
        let facts: Value = serde_json::from_str(parts[1]["text"].as_str().unwrap()).unwrap();
        assert_eq!(facts["draft"]["page_sha256"], page_digest);
        assert_eq!(facts["draft"]["page_index"], page);
        return json!({"page_sha256":page_digest,"transcript_sha256":sha(&serde_json::to_vec(&facts["draft"]).unwrap()),
            "all_source_content_accounted":true,"numbers_and_order_match":true,"text_and_math_match":true,
            "options_answers_tables_match":true,"all_figures_accounted":true,"figures":[]}).to_string();
    }
    json!({"page_sha256":page_digest,"page_index":page,
        "questions":readings.iter().map(|&(n,c)|json!({"number":n,"content":c,"figure_boxes":[]})).collect::<Vec<_>>(),
        "unassigned_text":unassigned}).to_string()
}
fn snapshot(root: &Path) -> BTreeMap<PathBuf, Vec<u8>> {
    let mut files = BTreeMap::new();
    for e in fs::read_dir(root).unwrap() {
        let p = e.unwrap().path();
        if p.is_dir() {
            files.insert(p.clone(), Vec::new());
            files.extend(snapshot(&p));
        } else {
            files.insert(p.clone(), fs::read(&p).unwrap());
        }
    }
    files
}
#[test]
fn physical_scope_keeps_reviewed_duplicates_and_partial_failures_without_io_writes() {
    let temp = tempfile::tempdir().unwrap();
    let cache = temp.path().join("cache");
    let original = cases::multipage_review_fixture();
    let source = STANDARD.encode(&original);
    let select =
        |indices: Value| json!({"operation":"status","pdf_base64":source,"page_indices":indices});
    let query = select(json!([0, 1, 2, 3, 4, 5, 6, 7]));
    let empty = review_status(&query, &cache, PROFILE).unwrap();
    assert_eq!(empty["pages"][0]["status"], "missing");
    assert!(!cache.exists(), "status must not even create a cache");
    fs::create_dir(&cache).unwrap();
    let tx = |p| json!({"operation":"transcribe","approve_model_request":true,"pdf_base64":source,"page_index":p});
    let verify = |p, id: &Value| json!({"operation":"verify","approve_model_request":true,"pdf_base64":source,"page_index":p,"transcription_id":id});
    let mut ids = Vec::new();
    for (p, readings, unassigned) in [
        (0, vec![(1, "1. Find x.\nA. first choice")], ""),
        (
            1,
            vec![(1, "1. continued: second choice."), (2, "2. Find y.")],
            "Continuation, don't merge.",
        ),
        (
            3,
            vec![(4, "4. Verification response malformed.\nC. third choice.")],
            "",
        ),
        (7, vec![(8, "8. After all the failures.\nAnswer: A.")], ""),
    ] {
        let t = review_with(&tx(p), &cache, PROFILE, |m| {
            Ok(response(m, p, &readings, unassigned))
        })
        .unwrap();
        assert_eq!(t["status"], "success");
        let v = review_with(&verify(p, &t["transcription_id"]), &cache, PROFILE, |m| {
            Ok(if p == 3 {
                "malformed provider body".into()
            } else {
                response(m, p, &[], "@verification")
            })
        })
        .unwrap();
        assert_eq!(v["model_requests"], 1);
        ids.push((p, t["transcription_id"].clone(), v["action_id"].clone()));
    }
    let t_unknown = review_with(&tx(2), &cache, PROFILE, |_| {
        Err("synthetic disconnect after paid request".into())
    })
    .unwrap();
    assert_eq!(t_unknown["model_requests"], 1);
    let t_failed = review_with(&tx(5), &cache, PROFILE, |_| Ok("[]".into())).unwrap();
    assert_eq!(t_failed["model_requests"], 1);
    let before = snapshot(&cache);
    let result = review_status(&query, &cache, PROFILE).unwrap();
    assert_eq!(result["document_sha256"], sha(&original));
    assert_eq!(result["status"], "partial");
    assert_eq!(result["page_reviews_complete"], false);
    assert_eq!(result["cross_page_assembly_verified"], false);
    assert_eq!(result["model_requests"], 0);
    assert!(
        result["read_only"] == true
            && result["auto_adopt"] == false
            && result["human_review_required"] == true
    );
    let pages = result["pages"].as_array().unwrap();
    assert_eq!(
        pages
            .iter()
            .map(|p| p["status"].as_str().unwrap())
            .collect::<Vec<_>>(),
        [
            "reviewed",
            "reviewed",
            "transcription_unknown",
            "verification_failed",
            "missing",
            "transcription_failed",
            "error",
            "reviewed"
        ]
    );
    assert_eq!(pages[3]["code"], "PDF_INVALID_REVIEW_JSON");
    assert_eq!(pages[5]["code"], "PDF_INVALID_TRANSCRIPTION_JSON");
    let expected = [
        (0, 1, "1. Find x.\nA. first choice"),
        (1, 1, "1. continued: second choice."),
        (1, 2, "2. Find y."),
        (
            3,
            4,
            "4. Verification response malformed.\nC. third choice.",
        ),
        (7, 8, "8. After all the failures.\nAnswer: A."),
    ];
    let fragments = result["questions"].as_array().unwrap();
    assert_eq!(fragments.len(), expected.len());
    for (f, (p, n, text)) in fragments.iter().zip(expected) {
        let ids = ids.iter().find(|pair| pair.0 == p).unwrap();
        let page = &pages[p as usize];
        assert_eq!(f["page_index"], p);
        assert_eq!(f["number"], n);
        assert_eq!(f["content"], text);
        assert_eq!(f["source"]["document_sha256"], result["document_sha256"]);
        assert_eq!(f["source"]["page_sha256"], page["page_sha256"]);
        assert_eq!(f["source"]["transcript_sha256"], page["transcript_sha256"]);
        assert_eq!(f["source"]["transcription_id"], ids.1);
        assert_eq!(f["source"]["verification_id"], ids.2);
    }
    assert_eq!(result["repeated_numbers"][0]["number"], 1);
    assert_eq!(
        result["repeated_numbers"][0]["fragments"]
            .as_array()
            .unwrap()
            .len(),
        2
    );
    assert_eq!(
        result["unassigned_fragments"][0]["content"],
        "Continuation, don't merge."
    );
    assert_eq!(
        result["unassigned_fragments"][0]["placement_verified"],
        false
    );
    assert_eq!(
        result["boundaries"][0]["status"],
        "cross_page_placement_unverified"
    );
    assert_eq!(
        result["boundaries"][1]["status"],
        "missing_or_unavailable_receipt"
    );
    let range = review_status(&select(json!([1, 7])), &cache, PROFILE).unwrap();
    assert_eq!(range["omitted_page_ranges"], json!([[0, 0], [2, 6]]));
    assert_eq!(range["boundaries"][0]["status"], "outside_selected_scope");
    assert_eq!(range["questions"].as_array().unwrap().len(), 3);
    assert_eq!(range["repeated_numbers"], json!([]));
    let no_other = review_status(&select(json!([0])), &cache, "changed-profile").unwrap();
    assert_eq!(no_other["pages"][0]["status"], "missing");
    const INVALID: [&str; 4] = ["[]", "[1,0]", "[1,1]", "[8]"];
    for p in INVALID {
        assert!(review_status(&select(serde_json::from_str(p).unwrap()), &cache, PROFILE).is_err());
    }
    let mut approve = query.clone();
    approve["approve_model_request"] = true.into();
    assert!(review_status(&approve, &cache, PROFILE).is_err());
    assert_eq!(
        before,
        snapshot(&cache),
        "status must not modify any receipt"
    );
    // A corrupt verification receipt cannot present an accepted result or
    // destroy its independently source-bound transcript.
    let verification = before
        .keys()
        .find(|x| {
            x.file_stem().and_then(|y| y.to_str()) == ids[0].2.as_str()
                && x.extension().unwrap() == "json"
        })
        .unwrap();
    fs::write(verification, b"{}").unwrap();
    let corrupt = review_status(&query, &cache, PROFILE).unwrap();
    assert_eq!(corrupt["pages"][0]["status"], "error");
    assert_eq!(corrupt["pages"][0]["code"], "PDF_REVIEW_RECEIPT_INVALID");
    assert_eq!(corrupt["questions"][0]["content"], expected[0].2);
    assert_eq!(corrupt["pages"][7]["status"], "reviewed");
}
