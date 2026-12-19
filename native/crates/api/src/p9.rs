//! Native adapter for the frozen paper UI route contracts. It hydrates the
//! same ordered IDs; never accepts posted question copies or executable paths.
use crate::library::{transport::Response, Library, Problem};
use serde_json::{json, Value};
const PREFIX: &str = "/api/paper/export/";
const RENDER_TIKZ: &str = "/api/render_tikz";
const PANDOC_STATUS: &str = "/api/runtime/pandoc/status";
const XELATEX_STATUS: &str = "/api/runtime/xelatex/status";
const INSTALL: &str = "/api/runtime/pandoc/install";
pub fn handles(method: &str, path: &str) -> bool {
    let path = path.trim_end_matches('/');
    if let Some(route) = path.strip_prefix(PREFIX) {
        return method == "POST" && matches!(route, "word" | "tex" | "bundle" | "pdf")
            || method == "GET" && route.starts_with("preflight/");
    }
    matches!(
        (method, path),
        ("GET", PANDOC_STATUS | XELATEX_STATUS) | ("POST", INSTALL | RENDER_TIKZ)
    ) || method == "GET"
        && path
            .strip_prefix(INSTALL)
            .is_some_and(|r| r.starts_with('/'))
}
fn problem(status: u16, message: &str) -> Problem {
    Problem(
        status,
        Box::new(json!({"status":"error","message":message,"detail":message})),
    )
}
fn response(value: Value) -> Response {
    Response {
        status: 200,
        headers: vec![],
        content_type: "application/json",
        body: value.to_string().into_bytes(),
    }
}
fn export_problem(e: mathbank_paper::Failure) -> Problem {
    let kind = if e.status == 404 {
        "not_found"
    } else if e.status == 429 {
        "busy"
    } else if e.status == 503 {
        "component_or_storage"
    } else if e.message.contains("缺字") {
        "missing_glyph"
    } else if e.message.contains("图片") {
        "resource"
    } else if e.line.is_some() {
        "compiler"
    } else {
        "unsupported_layout"
    };
    let mut location = vec![];
    if let Some(d) = e.document {
        location.push(d.to_owned());
    }
    if let Some(n) = e.question_id {
        location.push(format!("题库题目 ID {n}"));
    }
    if let Some(n) = e.line {
        location.push(format!("LaTeX 第 {n} 行"));
    }
    let fixes = match kind {
        "component_or_storage" => {
            vec!["核对本机 XeLaTeX 或 Pandoc 等组件是否可用，并检查可写空间。"]
        }
        "resource" => vec!["核对题目中的本地图片是否可读；引用外置图时确认磁盘已连接。"],
        _ => vec!["核对题号、公式与图片；超出原生排版范围的旧稿可在源码兼容工具中导出。"],
    };
    // Keep legacy diagnostic names without exposing raw compiler output, user paths, or an AI call.
    let status = if e.status == 422 && matches!(kind, "resource" | "missing_glyph" | "compiler") {
        400
    } else {
        e.status
    };
    Problem(
        status,
        Box::new(
            json!({"status":"error","message":e.message,"detail":e.message,"preflight":e.report,
        "diagnostic":{"kind":kind,"summary":e.message,"cause":e.message,"document":e.document,
            "question_id":e.question_id,"line":e.line,"line_number":e.line,"location":location.join(" · "),
            "fixes":fixes,"suggestions":fixes,"technical_error":e.message,"source_context":null,
            "ai_used":false,"ai_note":"本地诊断，未调用模型。"}}),
        ),
    )
}
fn options(input: &Value, route: &str) -> Result<Value, Problem> {
    let mut v = input
        .as_object()
        .cloned()
        .ok_or_else(|| problem(400, "试卷导出请求须为对象。"))?;
    for (key, default) in [
        ("title", "2026年高中数学模拟考试试卷"),
        ("subtitle", ""),
        (
            "paper_type",
            if route == "pdf" { "exam_19" } else { "exam" },
        ),
        ("target", "paper"),
    ] {
        let e = v.entry(key.to_owned()).or_insert_with(|| default.into());
        if !e.is_string() {
            return Err(problem(400, "试卷标题、模板和目标须为文字。"));
        }
    }
    for (key, default) in [
        ("show_notice", true),
        ("show_secret", true),
        ("include_answers", false),
        ("as_single_docx", false),
    ] {
        let e = v.entry(key.to_owned()).or_insert_with(|| default.into());
        if !e.is_boolean() {
            return Err(problem(400, "试卷导出显示选项须为布尔值。"));
        }
    }
    if !matches!(v["paper_type"].as_str(), Some("exam" | "quiz" | "exam_19")) {
        return Err(problem(400, "不支持的试卷模板。"));
    }
    if route == "pdf" && !matches!(v["target"].as_str(), Some("paper" | "sheet")) {
        return Err(problem(400, "不支持的 PDF 导出目标。"));
    }
    if route == "pdf" && v["target"] == "sheet" {
        v.insert("paper_type".into(), "exam_19".into());
    }
    if route == "word" {
        let e = v
            .entry("formula_mode".to_owned())
            .or_insert_with(|| "editable".into());
        if !matches!(e.as_str(), Some("editable" | "raster")) {
            return Err(problem(400, "不支持的 Word 公式导出模式。"));
        }
    }
    Ok(Value::Object(v))
}
fn rfc5987(s: &str) -> String {
    let mut out = String::new();
    for byte in s.bytes() {
        if byte.is_ascii_alphanumeric() || b"-._~".contains(&byte) {
            out.push(char::from(byte));
        } else {
            out.push_str(&format!("%{byte:02X}"));
        }
    }
    out
}
fn disposition(route: &str, options: &Value) -> String {
    if route == "pdf" {
        return format!(
            "inline; filename=\"{}\"",
            mathbank_paper::pdf_filename(options["target"] == "sheet")
        );
    }
    let title = mathbank_paper::safe_filename(options["title"].as_str().unwrap_or(""));
    let (ascii, suffix) = match route {
        "tex" => ("paper_export.zip", ".zip"),
        "bundle" => ("paper_bundle.zip", "_全套归档.zip"),
        "word" if options["as_single_docx"] == true => (
            "paper.docx",
            if options["include_answers"] == true {
                "_含答案与解析.docx"
            } else {
                ".docx"
            },
        ),
        _ => ("paper_word_bundle.zip", "_Word打包.zip"),
    };
    format!(
        "attachment; filename=\"{ascii}\"; filename*=utf-8''{}",
        rfc5987(&(title + suffix))
    )
}
fn tikz_options(input: &Value) -> Result<&str, Problem> {
    if input
        .get("context")
        .is_some_and(|v| !v.as_str().is_some_and(|s| s.trim().is_empty()))
    {
        return Err(problem(
            422,
            "原生 TikZ 只编译静态路径，不支持题文语境分析。",
        ));
    }
    for flag in ["review_labels", "adjust_labels"] {
        if input.get(flag).is_some_and(|v| {
            v != false
                && !v.as_str().is_some_and(|s| {
                    matches!(
                        s.to_ascii_lowercase().as_str(),
                        "false" | "0" | "no" | "off"
                    )
                })
        }) {
            return Err(problem(
                422,
                "原生 TikZ 不审核或调整标签；请取消高级选项后重新编译。",
            ));
        }
    }
    let code = input["tikz_code"]
        .as_str()
        .filter(|s| !s.trim().is_empty())
        .ok_or_else(|| problem(422, "缺少 TikZ 源码。"))?;
    mathbank_paper::validate_tikz(code).map_err(export_problem)?;
    Ok(code)
}
fn render_tikz(service: &Library, input: &Value) -> Result<Response, Problem> {
    let code = tikz_options(input)?;
    let png = mathbank_paper::tikz_preview(code).map_err(export_problem)?;
    let assets = mathbank_assets::Assets::from(service.project());
    let result = mathbank_assets::upload::save(
        &assets,
        service.policy_snapshot(),
        &[("tikz-preview.png".into(), png)],
        false,
    )
    .map_err(|_| problem(503, "无法保存校验后的 TikZ 预览图。"))?;
    let url = result
        .first()
        .ok_or_else(|| problem(503, "无法保存校验后的 TikZ 预览图。"))?
        .1
        .as_str();
    Ok(response(json!({"status":"success","image_path":url})))
}
pub fn dispatch(
    service: &Library,
    method: &str,
    path: &str,
    input: &Value,
) -> Result<Response, Problem> {
    let path = path.trim_end_matches('/');
    if method == "POST" && path == RENDER_TIKZ {
        return render_tikz(service, input);
    }

    if matches!((method, path), ("GET", PANDOC_STATUS | XELATEX_STATUS)) {
        let key = if path == PANDOC_STATUS {
            "pandoc"
        } else {
            "xelatex"
        };
        return Ok(response(
            json!({"status":"success",key:mathbank_paper::component_status(key)}),
        ));
    }
    if method == "POST" && path == INSTALL {
        let state = mathbank_paper::component_status("pandoc");
        if state["available"] == true {
            return Ok(response(json!({"status":"success","pandoc":state})));
        }
        return Err(Problem(
            409,
            Box::new(
                json!({"status":"error","message":"原生版不自动下载安装。请手动安装 Pandoc 3，或选择本次兼容导出。","pandoc":state}),
            ),
        ));
    }
    if method == "GET"
        && path
            .strip_prefix(INSTALL)
            .is_some_and(|r| r.starts_with('/'))
    {
        return Err(problem(404, "Pandoc 安装任务不存在或已过期。"));
    }
    let route = path
        .strip_prefix(PREFIX)
        .ok_or_else(|| problem(404, "未找到试卷导出路径。"))?;
    if let Some(id) = route.strip_prefix("preflight/").filter(|_| method == "GET") {
        let report = mathbank_paper::report(service.project(), id).map_err(export_problem)?;
        return Ok(response(json!({"status":"success","preflight":report})));
    }
    if method != "POST" || !matches!(route, "tex" | "pdf" | "bundle" | "word") {
        return Err(problem(404, "未知导出格式。"));
    }
    let mut options = options(input, route)?;
    let ids = mathbank_paper::ids(&options).map_err(|e| problem(400, &e.message))?;
    let url = format!(
        "/api/paper/questions?ids={}",
        ids.iter()
            .map(ToString::to_string)
            .collect::<Vec<_>>()
            .join(",")
    );
    let rows = service.request("GET", &url, &Value::Null, None)?;
    let questions = rows["data"]
        .as_array()
        .filter(|rows| rows.len() == ids.len())
        .ok_or_else(|| problem(400, "试卷中包含已删除或不存在的题目。"))?;
    let meta = service.request("GET", "/api/config/metadata", &Value::Null, None)?;
    options["question_types"] = meta["question_types"].clone();
    let artifact = mathbank_paper::export(service.project(), route, &options, questions)
        .map_err(export_problem)?;
    let mut headers = vec![
        ("X-Export-Preflight-ID".into(), artifact.report_id),
        ("Content-Disposition".into(), disposition(route, &options)),
    ];
    if route == "word" {
        for (name, n) in [
            ("X-Word-Native-Formulas", artifact.native),
            ("X-Word-Fallback-Formulas", artifact.fallback),
            ("X-Word-Failed-Formulas", 0),
            ("X-Word-Missing-Images", 0),
            (
                "X-Word-Answer-Card-Omitted",
                usize::from(options["paper_type"] == "exam_19"),
            ),
        ] {
            headers.push((name.into(), n.to_string()));
        }
    }
    Ok(Response {
        status: 200,
        headers,
        content_type: artifact.mime,
        body: artifact.bytes,
    })
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn defaults_and_chinese_download_headers_match_frozen_ui() {
        let v = options(&json!({"questions":[{"id":1}]}), "pdf").unwrap();
        assert_eq!(v["paper_type"], "exam_19");
        let pdf = disposition("pdf", &v);
        assert!(pdf.starts_with("inline; filename=\"paper_") && pdf.ends_with(".pdf\""));
        for route in ["tex", "bundle", "word"] {
            let v = options(
                &json!({"title":" 数学（卷） / 第一套\n","questions":[{"id":1}]}),
                route,
            )
            .unwrap();
            assert_eq!(v["paper_type"], "exam");
            let d = disposition(route, &v);
            assert!(d.contains("filename*=utf-8''%E6%95%B0%E5%AD%A6") && !d.contains('\n'));
        }
        assert!(options(&json!({"as_single_docx":"false"}), "word").is_err());
    }
    #[test]
    fn static_tikz_prevalidation_does_not_consult_a_model() {
        let q = json!({"tikz_code":r"\begin{tikzpicture}\draw (0,0)--(2.5,0)--(0,1)--cycle;\end{tikzpicture}","review_labels":"false","adjust_labels":"0","context":"  "});
        assert!(tikz_options(&q).is_ok());
        for (k, v) in [
            ("context", json!("题文")),
            ("review_labels", true.into()),
            ("adjust_labels", "true".into()),
            (
                "tikz_code",
                r"\begin{tikzpicture}\node{a};\end{tikzpicture}".into(),
            ),
        ] {
            let mut invalid = q.clone();
            invalid[k] = v;
            assert_eq!(tikz_options(&invalid).unwrap_err().0, 422);
        }
    }
}
