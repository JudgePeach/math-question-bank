//! Real MuPDF tests; no application configuration, credentials or existing questions.
#[cfg(feature = "mupdf")]
#[path = "../../../validation/p8_pdf_cases.rs"]
mod cases;
#[cfg(feature = "mupdf")]
mod sdk {
    use base64::{engine::general_purpose::STANDARD, Engine};
    use mathbank_document::pdf::dispatch;
    use serde_json::{json, Value};
    use std::{fs, path::PathBuf};

    use crate::cases::{fixture, visual_fixture, visual_reply};
    #[test]
    fn exact_drafts_cache_resume_and_invalid_data() {
        let root = tempfile::tempdir().unwrap();
        let b64 = STANDARD.encode(fixture());
        let call = |mut body: Value| {
            body["pdf_base64"] = json!(b64);
            dispatch(&body, root.path())
        };
        let result = call(json!({"operation":"split"})).unwrap();
        assert_eq!(result["failures"], json!([]), "{result}");
        assert_eq!(
            result["questions"][0]["content"],
            "1. Solve x + 1 = 2.\nA. one"
        );
        assert_eq!(result["questions"][1]["number"], 2);
        assert_eq!(result["pages"][0]["quality_reasons"], json!([]));
        assert_eq!(result["questions"][0]["source"]["original_verified"], false);
        assert_eq!(
            call(json!({"operation":"split"})).unwrap()["cache_hits"],
            json!([0])
        );
        let render =
            call(json!({"operation":"render","bbox":[10.,20.,80.,45.],"dpi":144})).unwrap();
        assert_eq!(render["width"], 140);
        assert_eq!(render["height"], 50);
        assert!(STANDARD
            .decode(render["png_base64"].as_str().unwrap())
            .unwrap()
            .starts_with(b"\x89PNG\r\n\x1a\n"));
        for req in [
            json!({"operation":"render","bbox":[-1,2,3,4]}),
            json!({"operation":"render","dpi":0}),
            json!({"operation":"split","page_indices":[0,0]}),
            json!({"operation":"split","page_indices":[1]}),
            json!({"operation":"render","path":"relative.pdf"}),
        ] {
            assert!(call(req).is_err());
        }
        let version = fs::read_dir(root.path())
            .unwrap()
            .next()
            .unwrap()
            .unwrap()
            .path();
        let record = fs::read_dir(version)
            .unwrap()
            .next()
            .unwrap()
            .unwrap()
            .path()
            .join("page-0.json");
        let mut packet: Value = serde_json::from_slice(&fs::read(&record).unwrap()).unwrap();
        packet["page"]["text"] = json!("different");
        fs::write(record, packet.to_string()).unwrap();
        let partial = call(json!({"operation":"split"})).unwrap();
        assert_eq!(partial["status"], "partial");
        assert_eq!(partial["questions"], json!([]));
        assert_eq!(partial["failures"][0]["code"], "PDF_CHECKPOINT_INVALID");
    }
    #[test]
    fn approved_stages_replay_and_reject_bad_figure() {
        use mathbank_document::pdf::review_with;
        let tmp = tempfile::tempdir().unwrap();
        let root = tmp.path();
        let tx = json!({"operation":"transcribe","approve_model_request":true,"pdf_base64":STANDARD.encode(visual_fixture()),"page_index":0});
        let panic_send =
            |_: &Value| -> Result<String, String> { panic!("unexpected paid request") };
        let mut no = tx.clone();
        no["approve_model_request"] = false.into();
        assert!(review_with(&no, root, "mock", panic_send).is_err());
        for (provider, accepted) in [("accept", true), ("reject", false)] {
            let t = review_with(&tx, root, provider, |m| Ok(visual_reply(m, true))).unwrap();
            assert_eq!(t["model_requests"], 1);
            assert_eq!(t["reviewed_crops"], json!([]));
            assert_eq!(
                review_with(&tx, root, provider, panic_send).unwrap()["model_requests"],
                0
            );
            let mut verify = tx.clone();
            verify["operation"] = "verify".into();
            verify["transcription_id"] = "wrong".into();
            assert!(review_with(&verify, root, provider, panic_send).is_err());
            verify["transcription_id"] = t["transcription_id"].clone();
            let v =
                review_with(&verify, root, provider, |m| Ok(visual_reply(m, accepted))).unwrap();
            assert_eq!(v["model_review_accepted"], accepted, "{v}");
            assert_eq!(v["auto_adopt"], false);
            assert_ne!(v["action_id"], t["action_id"]);
            assert_eq!(
                v["reviewed_crops"].as_array().unwrap().len(),
                usize::from(accepted)
            );
            assert_eq!(
                review_with(&verify, root, provider, panic_send).unwrap()["cache_hit"],
                true
            );
        }
        let incomplete = review_with(&tx, root, "dropped", |m| {
            let mut v: Value = serde_json::from_str(&visual_reply(m, true)).unwrap();
            v["questions"].as_array_mut().unwrap().pop();
            Ok(v.to_string())
        })
        .unwrap();
        let mut verify = tx.clone();
        verify["operation"] = "verify".into();
        verify["transcription_id"] = incomplete["transcription_id"].clone();
        let conflict =
            review_with(&verify, root, "dropped", |m| Ok(visual_reply(m, true))).unwrap();
        assert_eq!(conflict["source_number_status"], "native_numbers_disagree");
        assert_eq!(conflict["model_review_accepted"], false);
        assert_eq!(conflict["reviewed_crops"], json!([]));
        let t = review_with(&tx, root, "timeout", |_| Err("timeout".into())).unwrap();
        assert_eq!(t["status"], "partial");
        let repeat = review_with(&tx, root, "timeout", panic_send).unwrap();
        assert_eq!(repeat["code"], "PDF_REVIEW_OUTCOME_UNKNOWN_NO_RESEND");
        let t = review_with(&tx, root, "bad-json", |_| Ok("{}".into())).unwrap();
        assert_eq!(t["status"], "partial");
        assert_eq!(
            review_with(&tx, root, "bad-json", panic_send).unwrap()["model_requests"],
            0
        );
    }

    /// Exchange requests and replies with an independently prepared synthetic
    /// PDF fixture. The original cross-engine driver is archived at 9ffe3ee;
    /// this opt-in exchange alone does not assert cross-engine parity.
    #[test]
    #[ignore = "requires a separately prepared synthetic PDF cross-engine fixture"]
    fn synthetic_cross_engine_exchange() {
        let d = PathBuf::from(std::env::var_os("MATHBANK_P8_PDF_SYNTHETIC").unwrap());
        assert!(
            d.is_absolute()
                && d.file_name()
                    .unwrap()
                    .to_str()
                    .unwrap()
                    .starts_with("mathbank-p8-pdf-")
        );
        let cache = d.join("cache");
        fs::create_dir(&cache).unwrap();
        let requests: Vec<Value> =
            serde_json::from_slice(&fs::read(d.join("requests.json")).unwrap()).unwrap();
        let mut replies = Vec::new();
        for body in requests {
            replies.push(match dispatch(&body, &cache) {
                Ok(v) => v,
                Err(e) => json!({"error":e}),
            });
        }
        fs::write(
            d.join("replies.json"),
            serde_json::to_vec(&replies).unwrap(),
        )
        .unwrap();
    }
}
#[cfg(not(feature = "mupdf"))]
#[test]
fn no_sdk_is_explicit_not_a_python_fallback() {
    let tmp = tempfile::tempdir().unwrap();
    assert!(
        mathbank_document::pdf::dispatch(&serde_json::json!({}), tmp.path())
            .unwrap_err()
            .starts_with("MUPDF_UNAVAILABLE")
    );
    assert_eq!(std::fs::read_dir(tmp.path()).unwrap().count(), 0);
}
