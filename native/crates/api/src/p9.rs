//! Opt-in isolated P9 transport. Re-read the basket, never trust posted copies
//! of question text, answer keys, figure paths or executable settings.
use crate::library::{transport::Response, Library, Problem};
use serde_json::{json, Value};
const PREFIX: &str = "/api/paper/export/";
pub fn handles(method: &str, path: &str) -> bool {
    let Some(route) = path.trim_end_matches('/').strip_prefix(PREFIX) else {
        return false;
    };
    method == "POST" && matches!(route, "word" | "tex" | "bundle" | "pdf")
        || method == "GET" && route.starts_with("preflight/")
}
fn problem(e: mathbank_paper::Failure) -> Problem {
    Problem(
        e.status,
        Box::new(
            json!({"status":"error","message":e.message,"preflight":e.report,
        "diagnostic":{"summary":e.message,"cause":e.message,"question_id":e.question_id,"line":e.line,
            "suggestions":["核对题号、公式与图片；实验引擎未覆盖的复杂排版可使用兼容导出。"]}}),
        ),
    )
}
pub fn dispatch(
    service: &Library,
    method: &str,
    path: &str,
    input: &Value,
) -> Result<Response, Problem> {
    let route = path
        .trim_end_matches('/')
        .strip_prefix(PREFIX)
        .ok_or_else(|| {
            Problem(
                404,
                Box::new(json!({"status":"error","message":"未找到试卷导出路径"})),
            )
        })?;
    if let Some(id) = route.strip_prefix("preflight/").filter(|_| method == "GET") {
        let report = mathbank_paper::report(service.project(), id).map_err(problem)?;
        return Ok(Response {
            status: 200,
            headers: vec![],
            content_type: "application/json",
            body: json!({"status":"success","preflight":report})
                .to_string()
                .into_bytes(),
        });
    }
    if method != "POST" || !matches!(route, "tex" | "pdf" | "bundle" | "word") {
        return Err(Problem(
            404,
            Box::new(json!({"status":"error","message":"未知导出格式"})),
        ));
    }
    let ids = mathbank_paper::ids(input).map_err(problem)?;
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
        .ok_or_else(|| {
            Problem(
                400,
                Box::new(json!({"status":"error","message":"试卷中包含已删除或不存在的题目"})),
            )
        })?;
    let meta = service.request("GET", "/api/config/metadata", &Value::Null, None)?;
    let mut options = input.clone();
    options["question_types"] = meta["question_types"].clone();
    let out =
        mathbank_paper::export(service.project(), route, &options, questions).map_err(problem)?;
    let mut headers = vec![("X-Export-Preflight-ID".into(), out.report_id)];
    if route == "word" {
        for (name, value) in [
            ("X-Word-Native-Formulas", out.native),
            ("X-Word-Fallback-Formulas", out.fallback),
            ("X-Word-Failed-Formulas", 0),
            ("X-Word-Missing-Images", 0),
            (
                "X-Word-Answer-Card-Omitted",
                usize::from(options["paper_type"] == "exam_19"),
            ),
        ] {
            headers.push((name.into(), value.to_string()));
        }
    }
    let filename = if out.mime == "application/pdf" {
        "inline; filename=\"paper.pdf\""
    } else if out.mime == "application/zip" {
        "attachment; filename=\"paper.zip\""
    } else {
        "attachment; filename=\"paper.docx\""
    };
    headers.push(("Content-Disposition".into(), filename.into()));
    Ok(Response {
        status: 200,
        headers,
        content_type: out.mime,
        body: out.bytes,
    })
}
