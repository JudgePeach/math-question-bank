//! Public FastAPI-era upload and knowledge-write reply shapes.
//! The IPC/Web security gate and fully bounded native image decoder stay in place.
use super::{error, upload, Assets, Library, Problem, Response, Result};
use serde_json::{json, Value};
const MIB: u64 = 1024 * 1024;

enum Field {
    File(String, Vec<u8>),
    Text(String),
}
fn file_error(key: &str, index: Option<usize>, field: Option<&str>) -> Value {
    let mut loc = vec![json!("body"), json!(key)];
    if let Some(index) = index {
        loc.push(json!(index))
    }
    if let Some(text) = field {
        json!({"type":"value_error","loc":loc,"msg":"Value error, Expected UploadFile, received: <class 'str'>","input":text,"ctx":{"error":{}}})
    } else {
        json!({"type":"missing","loc":loc,"msg":"Field required","input":null})
    }
}
fn extract(
    content_type: &str,
    body: Vec<u8>,
    key: &str,
) -> std::result::Result<Vec<Field>, &'static str> {
    let mime = content_type.split(';').next().unwrap_or("").trim();
    if mime == "application/x-www-form-urlencoded" {
        return Ok(form_urlencoded::parse(&body)
            .filter(|(name, _)| name == key)
            .map(|(_, v)| Field::Text(v.into_owned()))
            .collect());
    }
    if mime != "multipart/form-data" {
        return Ok(Vec::new());
    }
    let boundary =
        multer::parse_boundary(content_type).map_err(|_| "Missing boundary in multipart.")?;
    let stream = futures_util::stream::once(async move { Ok::<_, std::io::Error>(body) });
    let mut parts = multer::Multipart::new(stream, boundary);
    futures_executor::block_on(async {
        let mut result = vec![];
        let mut count = 0u16;
        while let Some(field) = parts
            .next_field()
            .await
            .map_err(|_| "There was an error parsing the body")?
        {
            count += 1;
            if count > 256 {
                return Err("There was an error parsing the body");
            }
            // FastAPI only binds parts with the endpoint's field name. Bounds
            // still apply to the complete incoming body and total part count.
            if field.name() != Some(key) {
                continue;
            }
            if let Some(name) = field.file_name().map(str::to_owned) {
                let bytes = field
                    .bytes()
                    .await
                    .map_err(|_| "There was an error parsing the body")?;
                result.push(Field::File(name, bytes.to_vec()));
            } else {
                result.push(Field::Text(
                    field
                        .text()
                        .await
                        .map_err(|_| "There was an error parsing the body")?,
                ));
            }
        }
        Ok(result)
    })
}
pub(super) fn images(
    library: &Library,
    assets: &Assets,
    batch: bool,
    content_type: &str,
    body: Vec<u8>,
) -> Result<Response> {
    let key = if batch { "files" } else { "file" };
    let selected = match extract(content_type, body, key) {
        Ok(items) => items,
        Err(detail) => return Ok(Response::json(400, json!({"detail":detail}))),
    };
    if selected.is_empty() {
        return Ok(Response::json(
            422,
            json!({"detail":[file_error(key,None,None)]}),
        ));
    }
    let selected = if batch {
        selected
    } else {
        selected.into_iter().last().into_iter().collect()
    };
    let mut files = Vec::new();
    let mut errors = Vec::new();
    for (i, part) in selected.into_iter().enumerate() {
        match part {
            Field::File(name, data) => files.push((name, data)),
            Field::Text(value) => errors.push(file_error(key, batch.then_some(i), Some(&value))),
        }
    }
    if !errors.is_empty() {
        return Ok(Response::json(422, json!({"detail":errors})));
    }
    let _gate = library.lifecycle.lock().map_err(|_| error(503, "题库忙"))?;
    use upload::LegacyFailure::*;
    let response = match upload::save_legacy(assets, &library.policy, &files, batch) {
        Ok(stored) if batch => Response::json(
            200,
            json!({"status":"success","mapping":stored.into_iter().map(|(k,v)|(k,Value::String(v))).collect::<serde_json::Map<String,Value>>()}),
        ),
        Ok(stored) => Response::json(
            200,
            json!({"status":"success","file_path":stored[0].1,"filename":stored[0].0}),
        ),
        Err(failure) => {
            let limit = u64::from(library.policy.image_upload_bytes) / MIB;
            let (status, message) = if batch {
                let detail = match failure {
                    Count => {
                        return Ok(Response::json(
                            400,
                            json!({"status":"error","message":"配图数量必须为 1 至 20 张。"}),
                        ))
                    }
                    Duplicate(name) => format!("存在重名配图 {name}，请保留一张或先重命名。"),
                    Total => "配图总大小不能超过 50MB。".into(),
                    PerFile(name) => format!("图片 {name} 超过 {limit}MB。"),
                    Invalid(name, _) => format!("图片 {name} 不是安全的栅格图片。"),
                    // Avoid exposing the local file path/raw OS error message.
                    Storage => "图片写入失败，请检查磁盘空间。".into(),
                };
                (400, format!("批量图片上传失败: {detail}"))
            } else {
                match failure {
                    PerFile(_) => (413, format!("图片过大，请上传 {limit}MB 以内的文件。")),
                    Invalid(_, detail) => (400, format!("图片上传失败: {detail}")),
                    _ => (500, "文件上传失败，请检查文件后重试。".into()),
                }
            };
            Response::json(status, json!({"status":"error","message":message}))
        }
    };
    Ok(response)
}

pub(super) fn knowledge(
    library: &Library,
    url: &str,
    content_type: &str,
    body: Vec<u8>,
    revision: Option<&str>,
) -> Result<Response> {
    let parsed = if body.is_empty() {
        return Ok(Response::json(
            422,
            json!({"detail":[{"type":"missing","loc":["body"],"msg":"Field required","input":null}]}),
        ));
    } else {
        let mime = content_type.split(';').next().unwrap_or("").trim();
        if !mime.is_empty()
            && mime != "application/json"
            && !(mime.starts_with("application/") && mime.ends_with("+json"))
        {
            String::from_utf8(body).ok().map(Value::String)
        } else {
            serde_json::from_slice::<Value>(&body).ok()
        }
    };
    let Some(value) = parsed else {
        return Ok(Response::json(
            422,
            json!({"detail":[{"type":"json_invalid","loc":["body"],"msg":"JSON decode error","input":{}}]}),
        ));
    };
    if !value.is_object() {
        return Ok(Response::json(
            422,
            json!({"detail":[{"type":"dict_type","loc":["body"],"msg":"Input should be a valid dictionary","input":value}]}),
        ));
    }
    match library.request("POST", url, &value, revision) {
        Ok(result) => {
            // The existing writer transaction has committed and released its
            // lifecycle guard. Never turn a post-commit export failure into
            // an instruction to repeat the successful write.
            let _ = library.derive_files();
            Ok(Response::json(200, result))
        }
        Err(Problem(409, error)) => Ok(Response::json(409, json!({"detail":error["detail"]}))),
        Err(problem) => Err(problem),
    }
}
