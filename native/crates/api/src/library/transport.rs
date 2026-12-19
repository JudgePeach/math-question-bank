//! Body decoding is shared by IPC and the optional HTTP adapter.
use super::*;
use mathbank_assets::{lifecycle, upload, Assets};

pub struct Response {
    pub status: u16,
    pub content_type: &'static str,
    pub body: Vec<u8>,
}
impl Response {
    pub(super) fn json(status: u16, value: Value) -> Self {
        Self {
            status,
            content_type: "application/json",
            body: value.to_string().into_bytes(),
        }
    }
}
pub fn handles(method: &str, path: &str) -> bool {
    super::handles(method, path)
        || (path.starts_with("/api/library-transfer/")
            && matches!(method, "GET" | "POST" | "DELETE"))
        || (method == "POST"
            && matches!(
                path.trim_end_matches('/'),
                "/api/upload" | "/api/upload/batch"
            ))
        || (matches!(method, "GET" | "HEAD") && path.starts_with("/static/uploads/"))
}

#[derive(Default)]
struct Form {
    data: Value,
    files: Vec<(String, String, Vec<u8>)>,
}
impl Form {
    fn parse(content_type: &str, body: Vec<u8>) -> Result<Self> {
        if body.is_empty() {
            return Ok(Self::default());
        }
        let mut data = json!({});
        let mut files = Vec::new();
        match content_type.split(';').next().unwrap_or("").trim() {
            "multipart/form-data" => {
                let boundary = multer::parse_boundary(content_type).map_err(|_| invalid())?;
                let stream =
                    futures_util::stream::once(async move { Ok::<_, std::io::Error>(body) });
                let mut parts = multer::Multipart::new(stream, boundary);
                // The entire body is already bounded and in memory. Never block on a socket here.
                futures_executor::block_on(async {
                    let mut count = 0;
                    while let Some(field) = parts.next_field().await.map_err(|_| invalid())? {
                        count += 1;
                        if count > 256 {
                            return Err(invalid());
                        }
                        let name = field.name().ok_or_else(invalid)?.to_owned();
                        if let Some(filename) = field.file_name().map(str::to_owned) {
                            files.push((
                                name,
                                filename,
                                field.bytes().await.map_err(|_| invalid())?.to_vec(),
                            ));
                        } else {
                            data[&name] = field.text().await.map_err(|_| invalid())?.into();
                        }
                    }
                    Ok::<(), Problem>(())
                })?;
            }
            "application/x-www-form-urlencoded" => {
                for (key, v) in form_urlencoded::parse(&body) {
                    data[key.as_ref()] = v.as_ref().into()
                }
            }
            _ => data = serde_json::from_slice(&body).map_err(|_| invalid())?,
        }
        Ok(Self { data, files })
    }
}

impl Library {
    pub fn dispatch(
        &self,
        method: &str,
        url: &str,
        content_type: &str,
        body: Vec<u8>,
        revision: Option<&str>,
    ) -> Response {
        match self.respond(method, url, content_type, body, revision) {
            Ok(reply) => reply,
            Err(Problem(code, data)) => Response::json(code, *data),
        }
    }
    fn respond(
        &self,
        method: &str,
        url: &str,
        content_type: &str,
        body: Vec<u8>,
        revision: Option<&str>,
    ) -> Result<Response> {
        let path = url.split('?').next().unwrap_or_default();
        if !handles(method, path) {
            return Err(error(404, "未找到本地资源"));
        }
        let assets = Assets::from(&self.project);
        if path.starts_with("/static/uploads/") {
            let _gate = self.lifecycle.lock().map_err(|_| error(503, "题库忙"))?;
            let (content_type, bytes) = lifecycle::serve(&assets, path, 64 << 20)
                .map_err(|_| error(404, "图片不存在或校验失败"))?;
            return Ok(Response {
                status: 200,
                content_type,
                body: if method == "HEAD" { vec![] } else { bytes },
            });
        }
        let form = Form::parse(content_type, body)?;
        if let Some(route) = path
            .trim_end_matches('/')
            .strip_prefix("/api/library-transfer/")
        {
            return self.share_request(method, route, form.data, form.files);
        }
        if matches!(
            path.trim_end_matches('/'),
            "/api/upload" | "/api/upload/batch"
        ) {
            let batch = path.trim_end_matches('/').ends_with("/batch");
            let field = if batch { "files" } else { "file" };
            if form.files.is_empty()
                || (!batch && form.files.len() != 1)
                || form.files.iter().any(|f| f.0 != field)
            {
                return Err(error(422, "图片字段无效"));
            }
            let mut images = Vec::new();
            for (_, name, bytes) in form.files {
                images.push((name, bytes))
            }
            let _gate = self.lifecycle.lock().map_err(|_| error(503, "题库忙"))?;
            let stored = upload::save(&assets, &self.policy, &images, false).map_err(|e| {
                let code = match e {
                    upload::Failure::TooLarge if !batch => 413,
                    upload::Failure::Storage(_) => 500,
                    _ => 400,
                };
                error(code, &e.to_string())
            })?;
            let result = if batch {
                let map: std::collections::BTreeMap<_, _> = stored.into_iter().collect();
                json!({"status":"success","mapping":map})
            } else {
                json!({"status":"success","file_path":stored[0].1,"filename":images[0].0})
            };
            return Ok(Response::json(200, result));
        }
        if !form.files.is_empty() {
            return Err(invalid());
        }
        Ok(Response::json(
            200,
            self.request(method, url, &form.data, revision)?,
        ))
    }
}
