//! Transport and base64 framing only. No process or socket on the desktop path.
use base64::{engine::general_purpose::STANDARD, Engine};
use mathbank_api::native_runtime::{Runtime, BODY_LIMIT};
use mathbank_core::paths::Project;
use serde::{Deserialize, Serialize};
use std::{collections::BTreeMap, io};

#[derive(Deserialize, Serialize)]
pub struct Request {
    pub path: String,
    pub method: String,
    pub headers: BTreeMap<String, String>,
    pub body: String,
}

#[derive(Serialize, Deserialize)]
pub struct Response {
    pub status: u16,
    pub headers: BTreeMap<String, String>,
    pub body: String,
}

pub struct Bridge {
    pub runtime: Runtime,
}

impl Bridge {
    pub fn start(root: Project) -> io::Result<Self> {
        Runtime::open(root)
            .map(|runtime| Self { runtime })
            .map_err(|error| {
                io::Error::other(
                    error.1["message"]
                        .as_str()
                        .unwrap_or("仅能打开本应用新建的题库或已标记的隔离试用库")
                        .to_owned(),
                )
            })
    }

    pub fn root(&self) -> &Project {
        self.runtime.library().project()
    }

    pub fn share_file(&self, id: &str) -> Result<std::fs::File, String> {
        self.runtime.library().open_share_download(id).map_err(|e| {
            e.1["message"]
                .as_str()
                .unwrap_or("无法读取分享包")
                .to_owned()
        })
    }

    pub fn busy(&self) -> bool {
        self.runtime.busy()
    }

    pub fn send(&self, req: Request) -> Result<Response, &'static str> {
        if req.body.len() > BODY_LIMIT.div_ceil(3) * 4 || req.headers.len() > 64 {
            return Err("本地请求不受支持或文件过大");
        }
        let body = STANDARD.decode(&req.body).map_err(|_| "请求编码无效")?;
        let result = self.runtime.request(
            &req.method,
            &req.path,
            req.headers.get("content-type").map_or("", String::as_str),
            body,
            req.headers
                .get("x-question-delete-revision")
                .map(String::as_str),
        );
        let mut headers = BTreeMap::from([("content-type".into(), result.content_type.into())]);
        for (name, value) in result.headers {
            let key = name.to_ascii_lowercase();
            let bound = if key == "content-disposition"
                && req.path.starts_with("/api/document-projects/")
                && value.starts_with("attachment; filename=\"document.pdf\"; filename*=UTF-8''")
            {
                8192
            } else {
                2048
            };
            if (key == "content-disposition"
                || key == "cache-control"
                || key.starts_with("x-mathbank-")
                || key.starts_with("x-export-")
                || key.starts_with("x-word-"))
                && value.len() <= bound
                && !value.chars().any(char::is_control)
            {
                headers.insert(key, value);
            }
        }
        Ok(Response {
            status: result.status,
            headers,
            body: STANDARD.encode(result.body),
        })
    }
}
