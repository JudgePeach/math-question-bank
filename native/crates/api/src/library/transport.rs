//! Body decoding is shared by IPC and the optional HTTP adapter.
use super::*;
#[path = "../document_projects_read.rs"]
mod doc_projects_read;
#[path = "../p8.rs"]
mod p8;
pub(crate) fn historic_doc_read_enabled(library: &Library) -> bool {
    doc_projects_read::enabled(library)
}
use mathbank_assets::{lifecycle, upload, Assets};

pub struct Response {
    pub status: u16,
    pub headers: Vec<(String, String)>,
    pub content_type: &'static str,
    pub body: Vec<u8>,
}
impl Response {
    pub(super) fn json(status: u16, value: Value) -> Self {
        Self {
            status,
            headers: Vec::new(),
            content_type: "application/json",
            body: value.to_string().into_bytes(),
        }
    }
}
// Optional engines have a separate lab URL. A declined experiment cannot
// fall through to the Python sidecar or silently repeat a paid request.
fn lab_url(url: &str) -> Option<String> {
    url.strip_prefix("/api/native-engine/")
        .map(|tail| format!("/api/{tail}"))
}
pub fn handles(method: &str, path: &str) -> bool {
    path.starts_with("/api/native-engine/")
        || p8::handles(method, path)
        || doc_projects_read::handles(method, path)
        || crate::p9::handles(method, path)
        || (method == "POST" && path.trim_end_matches('/') == "/api/ai/solve")
        || super::handles(method, path)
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

pub(crate) use super::p7::SolveStream;
pub(crate) type SolveSink<'a> = dyn FnMut(SolveStream) -> bool + Send + 'a;

impl Library {
    pub(crate) fn solve_with_sink(
        &self,
        content_type: &str,
        data: Vec<u8>,
        sink: &mut SolveSink<'_>,
    ) -> Response {
        let result = Form::parse(content_type, data)
            .and_then(|form| self.p7_solve_compat_with(form.data, form.files, Some(sink)));
        match result {
            Ok(reply) => reply,
            Err(Problem(status, data)) => Response::json(status, *data),
        }
    }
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
        if doc_projects_read::handles(method, path) {
            return doc_projects_read::respond(self, method, path);
        }
        let assets = Assets::from(&self.project);
        if path.starts_with("/static/uploads/") {
            let _gate = self.lifecycle.lock().map_err(|_| error(503, "题库忙"))?;
            let (content_type, bytes) = lifecycle::serve(&assets, path, 64 << 20)
                .map_err(|_| error(404, "图片不存在或校验失败"))?;
            return Ok(Response {
                status: 200,
                headers: Vec::new(),
                content_type,
                body: if method == "HEAD" { vec![] } else { bytes },
            });
        }
        let form = Form::parse(content_type, body)?;
        if method == "POST" && path.trim_end_matches('/') == "/api/ai/solve" {
            return self.p7_solve_compat(form.data, form.files);
        }
        if method == "POST"
            && path.trim_end_matches('/') == "/api/settings/save"
            && matches!(
                content_type.split(';').next().unwrap_or("").trim(),
                "multipart/form-data" | "application/x-www-form-urlencoded"
            )
        {
            if !form.files.is_empty() {
                return Err(invalid());
            }
            return Ok(Response::json(200, self.legacy_settings_save(&form.data)?));
        }
        if crate::p9::handles(method, path) {
            if !form.files.is_empty() {
                return Err(invalid());
            }
            return crate::p9::dispatch(self, method, path, &form.data);
        }
        if let Some(actual) = lab_url(url) {
            let route = actual.split('?').next().unwrap_or("");
            if method == "GET" && route == "/api/paper/standards" {
                return Ok(Response::json(200, super::selection::standards_catalog()?));
            }
            if method == "POST" && route == "/api/paper/standards-review" {
                if !form.files.is_empty() {
                    return Err(invalid());
                }
                return Ok(Response::json(
                    200,
                    super::selection::standards_review(self, &form.data)?,
                ));
            }
            if method == "POST" && route == "/api/paper/ai-select" {
                if !form.files.is_empty() {
                    return Err(invalid());
                }
                return Ok(Response::json(200, super::selection::ai(self, &form.data)?));
            }
            if method == "POST" && route == "/api/ai/parse-paper" {
                return p8::ai_split(self, form);
            }
            if method == "POST" && route == "/api/ai/classify" {
                if !form.files.is_empty() {
                    return Err(invalid());
                }
                return Ok(Response::json(200, self.native_classify(&form.data)?));
            }
            if crate::p9::handles(method, route) {
                if !form.files.is_empty() {
                    return Err(invalid());
                }
                return crate::p9::dispatch(self, method, route, &form.data);
            }
            if super::p7::handles(method, route) {
                return self.p7_request(method, &actual, form.data, form.files);
            }
            return Err(error(404, "该操作尚未接入原生试用引擎；没有发送兼容请求。"));
        }
        if p8::handles(method, path) {
            return p8::respond(self, method, url, form);
        }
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
