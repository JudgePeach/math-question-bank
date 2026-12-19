//! Exercise the shared IPC/loopback API dispatch with only a marked temporary lab.
use base64::{engine::general_purpose::STANDARD, Engine as _};
use mathbank_api::library::{
    transport::{handles, Response},
    Library,
};
use mathbank_core::paths::Project;
use serde_json::{json, Value};
fn setup() -> (tempfile::TempDir, Library) {
    let t = tempfile::tempdir().unwrap();
    let root = t
        .path()
        .join(".system_generated/native-validation/p5-p8-import");
    std::fs::create_dir_all(&root).unwrap();
    std::fs::write(
        root.join(".mathbank-lab"),
        "7522ac3aa20f3cfe58eec81697a5934f3568fe8a",
    )
    .unwrap();
    let lib = Library::open_lab(Project::open(&root).unwrap()).unwrap();
    (t, lib)
}
fn response(r: Response, code: u16) -> Value {
    let v: Value = serde_json::from_slice(&r.body).unwrap();
    assert_eq!(r.status, code, "{v}");
    v
}
fn multipart(
    lib: &Library,
    path: &str,
    files: Vec<(&str, &str, &[u8])>,
    fields: &[(&str, &str)],
) -> Response {
    let mut body = vec![];
    for (name, value) in fields {
        body.extend_from_slice(format!("--test-boundary\r\nContent-Disposition: form-data; name=\"{name}\"\r\n\r\n{value}\r\n").as_bytes())
    }
    for (field, file, bytes) in files {
        body.extend_from_slice(format!("--test-boundary\r\nContent-Disposition: form-data; name=\"{field}\"; filename=\"{file}\"\r\nContent-Type: application/octet-stream\r\n\r\n").as_bytes());
        body.extend_from_slice(bytes);
        body.extend_from_slice(b"\r\n")
    }
    body.extend_from_slice(b"--test-boundary--\r\n");
    lib.dispatch(
        "POST",
        path,
        "multipart/form-data; boundary=test-boundary",
        body,
        None,
    )
}
#[test]
fn source_upload_batch_draft_then_explicitly_save_through_the_real_api() {
    let (_t, lib) = setup();
    let content="# 期中原卷\n\n1. 如图 ![题图](figs/curve.PNG \"曲线\")，计算 $x^2$。\n【答案】参见 ![答案](<curve.png> \"原图\")，$4$。\n2. 知 $a+b$，求和。";
    let uploaded = response(
        multipart(
            &lib,
            "/api/upload/markdown-source",
            vec![("file", "test.MD", content.as_bytes())],
            &[],
        ),
        200,
    );
    assert_eq!(uploaded["source"], content);
    assert_eq!(uploaded["title"], "期中原卷");
    assert_eq!(
        uploaded["diagnostics"]["referenced_graphics"],
        json!(["figs/curve.PNG", "curve.png"])
    );
    let bytes=STANDARD.decode("iVBORw0KGgoAAAANSUhEUgAAAA0AAAANCAIAAAD9iXMrAAAAGklEQVR4nGNkYPjPQARgIkYRw6g6XGCwhx8AH4kBGS0V4qgAAAAASUVORK5CYII=").unwrap();
    let batch = response(
        multipart(
            &lib,
            "/api/upload/batch",
            vec![("files", "curve.png", &bytes)],
            &[],
        ),
        200,
    );
    let path = batch["mapping"]["curve.png"].as_str().unwrap();
    let mapping = batch["mapping"].to_string();
    let draft = response(
        multipart(
            &lib,
            "/api/import/source-draft",
            vec![],
            &[
                ("source_format", "markdown"),
                ("latex_content", content),
                ("paper_title", ""),
                ("generate_answers", "false"),
                ("image_mapping_json", &mapping),
            ],
        ),
        200,
    );
    assert_eq!(draft["questions"].as_array().unwrap().len(), 2);
    let q = &draft["questions"][0];
    assert_eq!(
        q["content"],
        format!("如图 ![题图]({path} \"曲线\")，计算 $x^2$。")
    );
    assert_eq!(
        q["answer_markdown"],
        format!("参见 ![答案](<{path}> \"原图\")，$4$。")
    );
    let before = response(lib.dispatch("GET", "/api/stats", "", vec![], None), 200);
    assert_eq!(before["total_count"], 0);
    let saved=response(lib.dispatch("POST","/api/questions","application/json",json!({"expected_version_code":"A","content":q["content"],"answer_markdown":q["answer_markdown"],"image_paths":q["image_paths"].to_string(),"difficulty":"normal","question_type":"detailed_answer","source":q["source"]}).to_string().into_bytes(),None),200);
    let id = saved["question"]["id"].as_i64().unwrap();
    let stored = response(
        lib.dispatch("GET", &format!("/api/questions/{id}"), "", vec![], None),
        200,
    );
    let stored = stored.get("question").unwrap_or(&stored);
    assert_eq!(stored["content"], q["content"]);
    assert_eq!(stored["answer_markdown"], q["answer_markdown"]);
    let img = lib.dispatch("GET", path, "", vec![], None);
    assert_eq!(img.status, 200);
    assert!(img.body.starts_with(b"\x89PNG"));
}
#[test]
fn bad_input_never_generates_import_cards_or_selects_a_model() {
    let (_t, lib) = setup();
    response(
        multipart(
            &lib,
            "/api/upload/tex-source",
            vec![("file", "paper.tex.exe", b"content")],
            &[],
        ),
        400,
    );
    response(
        multipart(
            &lib,
            "/api/upload/tex-source",
            vec![("bad", "paper.tex", b"content")],
            &[],
        ),
        422,
    );
    response(
        multipart(
            &lib,
            "/api/upload/markdown-source",
            vec![("file", "paper.md", b"")],
            &[],
        ),
        400,
    );
    let over = vec![b'x'; (5 << 20) + 1];
    response(
        multipart(
            &lib,
            "/api/upload/markdown-source",
            vec![("file", "paper.md", &over)],
            &[],
        ),
        413,
    );
    let gb: Vec<_> = [0xffu8, 0xfe]
        .into_iter()
        .chain(
            "\\title{测试}\\begin{document}\\question $z$\\end{document}"
                .encode_utf16()
                .flat_map(u16::to_le_bytes),
        )
        .collect();
    let preflight = response(
        multipart(
            &lib,
            "/api/upload/tex-source",
            vec![("file", "paper.TEX", &gb)],
            &[],
        ),
        200,
    );
    assert_eq!(preflight["title"], "测试");
    assert_eq!(preflight["diagnostics"]["encoding"], "utf-16");
    for extra in [
        json!({"generate_answers":true}),
        json!({"image_mapping_json":r#"{"bad.png":"https://invalid.example/bad.png"}"#}),
        json!({"image_mapping_json":"["}),
        json!({"latex_content":"1. q\n3. missing"}),
    ] {
        let mut fields = json!({"source_format":"markdown","latex_content":"1. q"});
        for (key, v) in extra.as_object().unwrap() {
            fields[key] = v.clone()
        }
        let err = response(
            lib.dispatch(
                "POST",
                "/api/import/source-draft",
                "application/json",
                fields.to_string().into_bytes(),
                None,
            ),
            422,
        );
        assert_eq!(err["status"], "error");
        assert!(err.get("questions").is_none())
    }
    assert!(!handles("POST", "/api/ai/parse-paper"));
    assert!(!handles("POST", "/api/upload/docx-task"));
    assert!(!handles("POST", "/api/upload/pdf-task"));
    let bad_doc = response(
        multipart(
            &lib,
            "/api/import/word-source",
            vec![("file", "bad.docx", b"not a word package")],
            &[],
        ),
        422,
    );
    assert!(bad_doc.get("extraction").is_none());
    assert_eq!(
        response(lib.dispatch("GET", "/api/stats", "", vec![], None), 200)["total_count"],
        0
    );
}

#[test]
fn pdf_model_review_requires_separate_consent_and_unavailable_engine_never_sends() {
    let (_t, lib) = setup();
    for v in [
        json!({"operation":"transcribe"}),
        json!({"operation":"verify","approve_model_request":false}),
        json!({"operation":"both","approve_model_request":true}),
    ] {
        response(
            lib.dispatch(
                "POST",
                "/api/native/pdf-review",
                "application/json",
                v.to_string().into_bytes(),
                None,
            ),
            422,
        );
    }
    if !mathbank_document::pdf::AVAILABLE {
        let err=response(lib.dispatch("POST","/api/native/pdf-review","application/json",json!({"operation":"transcribe","approve_model_request":true,"pdf_base64":"JVBERg==","page_index":0}).to_string().into_bytes(),None),503);
        assert!(err["message"]
            .as_str()
            .unwrap()
            .contains("MUPDF_UNAVAILABLE"));
    }
}

#[path = "support/p8_import_word_cases.rs"]
mod word_cases;
