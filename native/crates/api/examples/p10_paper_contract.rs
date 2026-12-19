//! Exercise frozen UI paths against a newly created Rust-only synthetic bank.
use mathbank_api::native_runtime::Runtime;
use mathbank_core::paths::Project;
use serde_json::{json, Value};
use std::{
    fs,
    path::{Path, PathBuf},
};
fn json_bytes(value: &Value) -> Vec<u8> {
    value.to_string().into_bytes()
}
fn exists(path: &Path) -> bool {
    path.is_file()
}
fn main() -> Result<(), Box<dyn std::error::Error>> {
    let base = PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .join("../../../.system_generated/native-validation");
    fs::create_dir_all(&base)?;
    let root = base.join(format!("paper-contract-{}", uuid::Uuid::new_v4().simple()));
    let project = mathbank_storage::native_library::create(&root)?;
    let service = Runtime::open(project).map_err(|e| e.1.to_string())?;
    let raster_only = std::env::args().any(|a| a == "--raster");
    let request = |method: &str, path: &str, value: Value| {
        service.request(
            method,
            path,
            "application/json",
            if value.is_null() {
                vec![]
            } else {
                json_bytes(&value)
            },
            None,
        )
    };
    let record = |method: &str,
                  path: &str,
                  value: Value,
                  name: &str,
                  expected: u16|
     -> Result<Value, Box<dyn std::error::Error>> {
        let out = request(method, path, value);
        if out.status != expected {
            return Err(format!(
                "{method} {path}: expected {expected}, got {}: {}",
                out.status,
                String::from_utf8_lossy(&out.body)
            )
            .into());
        }
        let (body, file) = if out.content_type == "application/json" {
            (serde_json::from_slice::<Value>(&out.body)?, None)
        } else {
            let ext = match out.content_type {
                "application/zip" => "zip",
                "application/pdf" => "pdf",
                _ => "docx",
            };
            let file = format!("{name}.{ext}");
            fs::write(root.join(&file), out.body)?;
            (Value::Null, Some(file))
        };
        Ok(
            json!({"status":out.status,"content_type":out.content_type,"headers":out.headers,"file":file,"body":body}),
        )
    };
    let tikz = r"\begin{tikzpicture}\draw[thick] (0,0)--(2.25,0)--(0,1.2)--cycle;\end{tikzpicture}";
    let before = fs::read_dir(root.join("static/uploads"))?.count();
    let render = |form: &str| {
        service.request(
            "POST",
            "/api/render_tikz",
            "application/x-www-form-urlencoded",
            form.as_bytes().to_vec(),
            None,
        )
    };
    let form = format!(
        "tikz_code={}",
        form_urlencoded::byte_serialize(tikz.as_bytes()).collect::<String>()
    );
    assert_eq!(render(&format!("{form}&review_labels=true")).status, 422);
    assert_eq!(render(&format!("{form}&context=stem")).status, 422);
    assert_eq!(before, fs::read_dir(root.join("static/uploads"))?.count());
    let out = render(&format!("{form}&review_labels=false&adjust_labels=0"));
    assert_eq!(out.status, 200, "{}", String::from_utf8_lossy(&out.body));
    let parsed: Value = serde_json::from_slice(&out.body)?;
    let url = parsed["image_path"].as_str().ok_or("no render PNG path")?;
    assert!(url.starts_with("/static/uploads/") && url.ends_with(".png"));
    let upload = service.request("GET", url, "", vec![], None);
    assert_eq!(upload.status, 200);
    assert_eq!(upload.content_type, "image/png");
    assert!(upload.body.starts_with(b"\x89PNG\r\n\x1a\n"));
    fs::write(root.join("tikz-static.png"), upload.body)?;
    let q = if raster_only {
        json!({"content":"求 $x^2$。配表如下：\n\n|甲|乙|\n|--|--|\n|1|2|","answer_markdown":"P10PRIVATE42，$x=1$。","question_type":"detailed_answer","difficulty":"normal","expected_version_code":"A"})
    } else {
        json!({"content":"解答 QMARK，求 $x^2$。","answer_markdown":"P10PRIVATE42；$\\frac{1}{2}$。","question_type":"detailed_answer","difficulty":"normal","expected_version_code":"A"})
    };
    let one = request("POST", "/api/questions", q.clone());
    let id = serde_json::from_slice::<Value>(&one.body)?["question"]["id"]
        .as_i64()
        .ok_or("failed to create synthetic question")?;
    let payload = json!({"title":"兼容验收卷 一/二","subtitle":"卷面测试","questions":[{"id":id,"score":0,"solution_space_lines":2}]});
    let mut cases = json!({});
    cases["tikz_static"] = true.into();
    cases["payload"] = payload.clone();
    cases["question"] = q;
    let p_status = record(
        "GET",
        "/api/runtime/pandoc/status",
        Value::Null,
        "pandoc",
        200,
    )?;
    let xe = record(
        "GET",
        "/api/runtime/xelatex/status",
        Value::Null,
        "xelatex",
        200,
    )?;
    let available = p_status["body"]["pandoc"]["available"] == true;
    if raster_only && available {
        return Err("--raster requires starting the probe with Pandoc absent".into());
    }
    cases["pandoc_status"] = p_status;
    cases["xelatex_status"] = xe;
    cases["install"] = record(
        "POST",
        "/api/runtime/pandoc/install",
        Value::Null,
        "install",
        if available { 200 } else { 409 },
    )?;
    cases["install_unknown"] = record(
        "GET",
        "/api/runtime/pandoc/install/not-a-real-id",
        Value::Null,
        "install_unknown",
        404,
    )?;
    let mut base_req = payload.clone();
    if raster_only {
        base_req["formula_mode"] = "raster".into();
    }
    for (name, route, extra) in [
        ("tex", "tex", json!({})),
        ("bundle", "bundle", json!({})),
        ("pdf", "pdf", json!({})),
        ("sheet", "pdf", json!({"target":"sheet"})),
        ("word_bundle", "word", json!({})),
        ("word_student", "word", json!({"as_single_docx":true})),
        (
            "word_teacher",
            "word",
            json!({"as_single_docx":true,"include_answers":true}),
        ),
    ] {
        if raster_only && matches!(name, "bundle" | "pdf" | "sheet") {
            continue;
        }
        let mut input = base_req.clone();
        input
            .as_object_mut()
            .unwrap()
            .extend(extra.as_object().unwrap().clone());
        cases[name] = record(
            "POST",
            &format!("/api/paper/export/{route}"),
            input,
            name,
            200,
        )?;
    }
    let history = cases["tex"]["headers"]
        .as_array()
        .unwrap()
        .iter()
        .find(|h| h[0] == "X-Export-Preflight-ID")
        .unwrap()[1]
        .as_str()
        .unwrap();
    cases["preflight"] = record(
        "GET",
        &format!("/api/paper/export/preflight/{history}"),
        Value::Null,
        "preflight",
        200,
    )?;
    let legacy_id = "0123456789abcdef0123456789abcdef";
    let dir = root.join(".system_generated/export_preflights");
    fs::create_dir(&dir)?;
    fs::write(
        dir.join(format!("{legacy_id}.json")),
        json_bytes(
            &json!({"id":legacy_id,"version":1,"target":"tex","status":"passed","old_fixture":true}),
        ),
    )?;
    cases["history"] = record(
        "GET",
        &format!("/api/paper/export/preflight/{legacy_id}"),
        Value::Null,
        "history",
        200,
    )?;
    cases["missing"] = record(
        "POST",
        "/api/paper/export/tex",
        json!({"questions":[{"id":987654}]}),
        "missing",
        400,
    )?;
    if raster_only {
        cases["editable_without_pandoc"] = record(
            "POST",
            "/api/paper/export/word",
            payload.clone(),
            "denied",
            503,
        )?;
    }
    assert!(!exists(
        &root.join(".system_generated/runtime/pandoc/install.log")
    ));
    fs::write(
        root.join("contract.json"),
        serde_json::to_vec_pretty(&cases)?,
    )?;
    println!(
        "LAB={}",
        Project::open(&root)?
            .root()
            .file_name()
            .unwrap()
            .to_string_lossy()
    );
    Ok(())
}
