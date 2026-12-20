//! Source previews are opt-in. In particular, do not claim the legacy AI split,
//! Word hybrid task, or cloud PDF task routes, nor retry them after an error.
use super::*;
use mathbank_document::imports::{self, Format};
use std::collections::BTreeMap;
#[path = "ocr_source_preflight.rs"]
mod ocr_source_preflight;

pub(super) fn handles(method: &str, path: &str) -> bool {
    if ocr_source_preflight::handles(method, path) {
        return true;
    }
    method == "POST"
        && matches!(
            path.trim_end_matches('/'),
            "/api/upload/tex-source"
                | "/api/upload/markdown-source"
                | "/api/import/source-draft"
                | "/api/import/word-source"
                | "/api/import/word-draft"
                | "/api/native/pdf"
                | "/api/native/pdf-review"
        )
}
fn file(form: Form, suffix: &str, limit: usize) -> Result<Vec<u8>> {
    let mut files = form.files;
    if files.len() != 1 || files[0].0 != "file" {
        return Err(error(422, "必须提供一个 file 文件字段。"));
    }
    let (_, name, bytes) = files.pop().unwrap();
    if !name.to_ascii_lowercase().ends_with(suffix) {
        return Err(error(
            400,
            &format!("上传文件格式不正确，必须为 {suffix} 格式！"),
        ));
    }
    if bytes.len() > limit {
        return Err(error(413, "文件超过大小上限。"));
    }
    Ok(bytes)
}
// The existing editor posts a single FastAPI UploadFile. Like the old FormData,
// use the last file with the requested name and ignore unrelated attachments.
fn legacy_source(form: Form, format: Format, limit: usize) -> Result<Value> {
    let (suffix, label) = match format {
        Format::Tex => (".tex", "TeX"),
        Format::Markdown => (".md", "Markdown"),
    };
    let (_, name, bytes) = form
        .files
        .into_iter()
        .rfind(|file| file.0 == "file")
        .ok_or_else(|| {
            Problem(
                422,
                Box::new(json!({"detail":[{"type":"missing","loc":["body","file"],
                    "msg":"Field required","input":null}]})),
            )
        })?;
    let failure = |status, msg| Problem(status, Box::new(json!({"status":"error","message":msg})));
    if !name.to_ascii_lowercase().ends_with(suffix) {
        return Err(failure(
            400,
            format!("上传文件格式不正确，必须为 {suffix} 格式！"),
        ));
    }
    if bytes.len() > limit {
        return Err(failure(
            413,
            format!(
                "{label} 文件过大，请上传 {}MB 以内的单文件试卷源码！",
                limit >> 20
            ),
        ));
    }
    if bytes.is_empty() {
        return Err(failure(400, format!("{label} 文件为空。")));
    }
    imports::preflight(format, &bytes, limit).map_err(|msg| {
        let msg = if msg.starts_with("无法识别 ") {
            format!("无法识别 {label} 文件编码；请将文件另存为 UTF-8 或 GB18030 后重试。")
        } else if msg == format!("{label} 源码超过大小上限。") {
            format!("{label} 源码过大，请控制在 {}MB 以内。", limit >> 20)
        } else {
            msg
        };
        failure(400, msg)
    })
}
pub(super) fn respond(library: &Library, method: &str, url: &str, form: Form) -> Result<Response> {
    let path = url.split('?').next().unwrap_or("").trim_end_matches('/');
    if ocr_source_preflight::handles(method, path) {
        return ocr_source_preflight::respond(library, method, path, form);
    }
    if !handles(method, path) {
        return Err(error(404, "未找到本地资源"));
    }
    let limit = library.policy.text_source_bytes as usize;
    let result = match path {
        "/api/upload/markdown-source" => legacy_source(form, Format::Markdown, limit)?,
        "/api/upload/tex-source" => legacy_source(form, Format::Tex, limit)?,
        "/api/import/word-draft" => return word_draft::run(library, form),
        "/api/import/word-source" => {
            let bytes = file(form, ".docx", library.policy.document_upload_bytes as usize)?;
            let extracted =
                mathbank_document::word::extract_docx(&bytes).map_err(|msg| error(422, &msg))?;
            json!({"status":"success","extraction":extracted})
        }
        "/api/native/pdf" => {
            if !form.files.is_empty() || !form.data.is_object() {
                return Err(error(422, "PDF 操作需要 JSON 对象。"));
            }
            let cache = library.project.state().join("native_pdf_cache");
            mathbank_core::files::descend(library.project.root(), &cache, true)
                .map_err(|_| error(503, "无法安全打开 PDF 缓存。"))?;
            mathbank_document::pdf::dispatch(&form.data, &cache).map_err(|msg| {
                error(
                    if msg.contains("MUPDF_UNAVAILABLE") {
                        503
                    } else {
                        422
                    },
                    &msg,
                )
            })?
        }
        "/api/native/pdf-review" if form.data["operation"] == "status" => {
            if !form.files.is_empty() {
                return Err(error(422, "PDF 复核状态需要 JSON 对象。"));
            }
            if !mathbank_document::pdf::AVAILABLE {
                return Err(error(503, "MUPDF_UNAVAILABLE: 此构建未启用原生 PDF。"));
            }
            let cache = library.project.state().join("native_pdf_cache");
            match mathbank_core::files::descend(library.project.root(), &cache, false) {
                Ok(()) => (),
                Err(e) if e.kind() == std::io::ErrorKind::NotFound => (),
                Err(_) => return Err(error(503, "无法安全读取 PDF 缓存。")),
            }
            let identity = library.p7_pdf_receipt_identity()?;
            mathbank_document::pdf::review_status(&form.data, &cache, &identity)
                .map_err(|msg| error(422, &msg))?
        }
        "/api/native/pdf-review" => {
            if !form.files.is_empty()
                || !matches!(
                    form.data["operation"].as_str(),
                    Some("transcribe" | "verify")
                )
                || form.data["approve_model_request"] != true
            {
                return Err(error(422, "须逐阶段确认本次 PDF 转录或原图复核请求。"));
            }
            if !mathbank_document::pdf::AVAILABLE {
                return Err(error(503, "MUPDF_UNAVAILABLE: 此构建未启用原生 PDF。"));
            }
            let cache = library.project.state().join("native_pdf_cache");
            mathbank_core::files::descend(library.project.root(), &cache, true)
                .map_err(|_| error(503, "无法安全打开 PDF 缓存。"))?;
            let identity = library.p7_pdf_identity()?;
            mathbank_document::pdf::review_with(&form.data, &cache, &identity, |messages| {
                // The server-authored evidence and stage determine replay identity.
                // The PDF engine journals its own stable action ID before invoking this callback.
                let bytes = serde_json::to_vec(&(
                    "pdf-review-v1",
                    &identity,
                    &form.data["operation"],
                    messages,
                ))
                .map_err(|_| "PDF 证据无效")?;
                let digest = Sha256::digest(bytes);
                let mut raw = [0; 16];
                raw.copy_from_slice(&digest[..16]);
                let id = uuid::Uuid::from_bytes(raw).to_string();
                library
                    .p7_pdf_completion(&id, &identity, messages.clone(), 8192)
                    .map(|(_, a)| a.text)
                    .map_err(|e| format!("PDF 模型阶段未完成（{}）；没有自动重试。", e.0))
            })
            .map_err(|msg| error(422, &msg))?
        }
        "/api/import/source-draft" => {
            let (fmt, source, mapping) = source_arguments(library, &form)?;
            imports::draft(
                fmt,
                source,
                form.data["paper_title"].as_str().unwrap_or(""),
                &mapping,
                limit,
            )
            .map_err(|msg| error(422, &msg))?
        }
        _ => return Err(error(404, "未找到本地资源")),
    };
    Ok(Response::json(200, result))
}

#[path = "p8_ai_split.rs"]
mod ai;
pub(super) fn ai_split(library: &Library, form: Form) -> Result<Response> {
    ai::split(library, form)
}
fn source_arguments<'a>(
    library: &Library,
    form: &'a Form,
) -> Result<(Format, &'a str, BTreeMap<String, String>)> {
    let limit = library.policy.text_source_bytes as usize;
    if !form.files.is_empty() {
        return Err(error(422, "正文草稿不接受文件字段。"));
    }
    let source = form.data["latex_content"]
        .as_str()
        .ok_or_else(|| error(422, "缺少 latex_content 字段。"))?;
    if source.len() > limit {
        return Err(error(413, "源码超过大小上限。"));
    }
    let fmt = Format::parse(
        form.data
            .get("source_format")
            .map_or(Some("tex"), Value::as_str)
            .ok_or_else(|| error(422, "source_format 必须为字符串。"))?,
    )
    .map_err(|m| error(400, &m))?;
    match form.data.get("generate_answers") {
        None | Some(Value::Bool(false)) => (),
        Some(Value::String(s))
            if matches!(
                s.trim().to_ascii_lowercase().as_str(),
                "" | "false" | "0" | "no"
            ) => {}
        _ => return Err(error(422, "本地原文分题不生成答案，也不会自动调用模型。")),
    }
    if let Some(title) = form.data.get("paper_title") {
        if title
            .as_str()
            .is_none_or(|s| s.chars().count() > 512 || s.chars().any(char::is_control))
        {
            return Err(error(422, "试卷标题格式或长度无效。"));
        }
    }
    let raw = form
        .data
        .get("image_mapping_json")
        .map_or(Some("{}"), Value::as_str)
        .ok_or_else(|| error(422, "配图映射必须为 JSON 字符串。"))?;
    if raw.len() > 65536 {
        return Err(error(422, "配图映射过大。"));
    }
    let mapping = imports::parse_image_mapping(raw).map_err(|why| error(422, &why))?;
    // A client-supplied URL is never an authorization to read a file or fetch a URL.
    // Accept only the canonical URLs that the existing batch upload route creates.
    let gate = library.lifecycle.lock().map_err(|_| error(503, "题库忙"))?;
    let assets = Assets::from(&library.project);
    for (key, url) in &mapping {
        let name = url
            .strip_prefix("/static/uploads/")
            .filter(|n| !n.contains(['/', '\\']));
        if key.is_empty()
            || key.len() > 1024
            || key.chars().any(char::is_control)
            || !name.is_some_and(mathbank_assets::reader::component)
            || mathbank_assets::reader::signature(&assets, url, library.policy.image_pixels.into())
                .is_none()
        {
            return Err(error(422, "配图映射不是此题库中可校验的上传图片。"));
        }
    }
    drop(gate);
    Ok((fmt, source, mapping))
}

#[path = "p8_word_draft.rs"]
mod word_draft;

pub(super) fn queue_word(
    library: &Library,
    bytes: &[u8],
    title: &str,
    task_id: &str,
) -> Result<Value> {
    word_draft::queue_word(library, bytes, title, task_id)
}
