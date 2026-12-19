use mathbank_api::library::{transport::Response, Library};
use serde_json::{json, Value};

#[path = "support/p8_import_loopback.rs"]
mod fixture;

const SETTINGS: &str = "/api/settings";
const SAVE: &str = "/api/settings/save";
const SOLVE: &str = "/api/ai/solve";
const TEX: &str = "/api/upload/tex-source";
const MD: &str = "/api/upload/markdown-source";

fn form(library: &Library, url: &str, fields: &[(&str, &str)]) -> Response {
    let bytes = form_urlencoded::Serializer::new(String::new())
        .extend_pairs(fields)
        .finish()
        .into_bytes();
    library.dispatch(
        "POST",
        url,
        "application/x-www-form-urlencoded",
        bytes,
        None,
    )
}

fn recorded(r: Response) -> Value {
    let status = r.status;
    json!({"status":status,"body":fixture::read(r,status)})
}

fn frozen() -> Value {
    serde_json::from_str(include_str!("support/p10_document_contract.json")).unwrap()
}

#[test]
fn settings_full_form_matches_frozen_asgi_and_preserves_unrelated_configuration() {
    let (_dir, root, library) = fixture::setup();
    let frozen = frozen();
    let path = root.join(".env");
    let initial = frozen["initial_settings"].as_str().unwrap();
    std::fs::write(&path, initial).unwrap();
    let read = || recorded(library.dispatch("GET", SETTINGS, "", vec![], None));
    assert_eq!(read(), frozen["settings"]["read"]);
    for (key, val, case) in [
        ("zhongzhan_gpt_api_protocol", "unknown", "bad_protocol"),
        ("classify_quality", "unknown", "bad_mode"),
        ("mineru_api_token", "bad # token", "bad_token"),
        ("mineru_pdf_figures", "unknown", "bad_toggle"),
        ("prefer_draw_model", "bad\nline", "newline"),
    ] {
        assert_eq!(
            recorded(form(&library, SAVE, &[(key, val)])),
            frozen["settings"][case]
        );
        assert_eq!(std::fs::read_to_string(&path).unwrap(), initial);
    }
    assert_eq!(
        recorded(form(
            &library,
            SAVE,
            &[
                ("zhongzhan_gpt_key", "synt••••back"),
                ("prefer_solve_model", " synthetic-solve (high) "),
                ("mineru_api_token", "••••••••"),
                ("mineru_pdf_figures", "OFF"),
            ]
        )),
        frozen["settings"]["save"]
    );
    assert_eq!(read(), frozen["settings"]["after"]);
    let stored = std::fs::read_to_string(&path).unwrap();
    assert!(stored.starts_with("# synthetic settings\n"));
    assert!(stored.contains("ZHONGZHAN_GPT_API_KEY=synthetic-fallback"));
    assert!(!read().to_string().contains("synthetic-fallback"));
    assert!(!read().to_string().contains("synthetic-token"));
    drop(library);
    let reopened = Library::open_lab(mathbank_core::paths::Project::open(&root).unwrap()).unwrap();
    assert_eq!(
        recorded(reopened.dispatch("GET", SETTINGS, "", vec![], None)),
        frozen["settings"]["after"]
    );
}

fn multipart(lib: &Library, url: &str, files: &[(&str, &str, &[u8])]) -> Response {
    let mut body = Vec::new();
    for (name, filename, bytes) in files {
        body.extend(format!("--contract\r\nContent-Disposition: form-data; name=\"{name}\"; filename=\"{filename}\"\r\n\r\n").as_bytes());
        body.extend_from_slice(bytes);
        body.extend_from_slice(b"\r\n");
    }
    body.extend_from_slice(b"--contract--\r\n");
    lib.dispatch(
        "POST",
        url,
        "multipart/form-data; boundary=contract",
        body,
        None,
    )
}

#[test]
fn source_status_payload_limit_and_form_selection_match_frozen_asgi() {
    let (_dir, _, lib) = fixture::setup();
    let frozen = frozen();
    let over = vec![b'x'; (5 << 20) + 1];
    let last = "# 模拟考试\n1. 已知 $x$。\n".as_bytes();
    for (case, url, files) in [
        ("tex_wrong", TEX, vec![("file", "exam.md", &b"x"[..])]),
        ("markdown_empty", MD, vec![("file", "exam.md", &b""[..])]),
        (
            "markdown_missing",
            MD,
            vec![("other", "exam.md", &b"x"[..])],
        ),
        ("tex_over", TEX, vec![("file", "exam.tex", over.as_slice())]),
        ("tex_bad_encoding", TEX, vec![("file", "exam.tex", &[0xff])]),
        (
            "markdown_over",
            MD,
            vec![("file", "exam.md", over.as_slice())],
        ),
        (
            "markdown_last",
            MD,
            vec![
                ("file", "skip.txt", &b""[..]),
                ("ignored", "NOT_USED.md", &b"# ignored"[..]),
                ("file", "exam.MD", last),
            ],
        ),
    ] {
        assert_eq!(
            recorded(multipart(&lib, url, &files)),
            frozen["sources"][case],
            "{case}"
        );
    }
}

#[test]
fn old_solve_form_returns_legacy_keys_and_replays_only_the_receipt() {
    let (_dir, root, lib) = fixture::setup();
    assert_eq!(form(&lib, SOLVE, &[]).status, 422);
    assert_eq!(form(&lib, SOLVE, &[("content", "$1+1$")]).status, 400);
    let worker = fixture::server(&root, |payload| {
        assert_eq!(payload["model"], "fixture");
        assert!(payload.get("stream").is_none());
        assert_eq!(payload["messages"][1]["content"], "题目类型: 单选题\n已有的 OCR 识别解析/草稿内容如下，请在此基础上进行润色、修正、细化或简化，并生成最终解答步骤：\n合成解析\n\n补充引导指令: 保留公式\n题干内容:\n已知 $1+1$");
        json!("$2$")
    });
    let id = uuid::Uuid::new_v4().to_string();
    let fields = [
        ("content", "已知 $1+1$"),
        ("question_type", "single_choice"),
        ("ocr_result", "合成解析"),
        ("custom_prompt", "保留公式"),
        ("model", "ZHONGZHAN_GPT/fixture"),
        ("client_request_id", id.as_str()),
        ("thinking", "disabled"),
        ("stream", "false"),
    ];
    assert_eq!(
        fixture::read(form(&lib, SOLVE, &fields), 200),
        json!({"status":"success","solution":"\"$2$\""})
    );
    worker.join().unwrap();
    let status = format!("/api/native-engine/ai/tasks/{id}/status");
    assert_eq!(
        fixture::read(lib.dispatch("GET", &status, "", vec![], None), 200)["status"],
        "succeeded"
    );
    assert_eq!(form(&lib, SOLVE, &fields).status, 409);
    drop(lib);
    let reopened = Library::open_lab(mathbank_core::paths::Project::open(&root).unwrap()).unwrap();
    assert_eq!(form(&reopened, SOLVE, &fields).status, 409);
}

#[test]
fn unsupported_old_routes_are_truthful_in_the_native_only_runtime() {
    let (_dir, root, lib) = fixture::setup();
    drop(lib);
    let runtime = mathbank_api::native_runtime::Runtime::open(
        mathbank_core::paths::Project::open(&root).unwrap(),
    )
    .unwrap();
    for (method, path) in [
        ("POST", "/api/ocr"),
        ("POST", "/api/ai/classify"),
        ("POST", "/api/ai/draw_tikz"),
        ("POST", "/api/ai/parse-paper"),
        ("POST", "/api/upload/docx-task"),
        ("POST", "/api/upload/pdf-task"),
        ("GET", "/api/tasks/by-request/synthetic/status"),
        (
            "POST",
            "/api/document-projects/00000000-0000-0000-0000-000000000000/resume",
        ),
        ("POST", "/api/ai/manual-crop-pdf"),
    ] {
        let data = fixture::read(runtime.request(method, path, "", vec![], None), 501);
        assert!(data["message"]
            .as_str()
            .unwrap()
            .contains("尚未完成原生兼容"));
    }
    let info = fixture::read(
        runtime.request("GET", "/api/native-capabilities", "", vec![], None),
        200,
    );
    assert_eq!(info["compatibility_complete"], false);
    assert_eq!(info["paid_fallback"], false);
}
