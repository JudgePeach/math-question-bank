//! Optional browser/API entry point, deliberately restricted to this machine.
use crate::{
    native_runtime::{is_api, json_reply, Runtime, BODY_LIMIT},
    Listener,
};
use axum::{
    body::{to_bytes, Body},
    extract::{Request, State},
    http::{header, HeaderMap, HeaderValue, StatusCode},
    response::Response,
    Router,
};
use mathbank_core::{config, paths::Project, Error};
use serde_json::json;
use std::net::{IpAddr, SocketAddr};
use subtle::ConstantTimeEq;
use tokio::sync::{watch, Semaphore};
use uuid::Uuid;
#[path = "web_download.rs"]
mod download;
#[path = "web_share_upload.rs"]
mod share_upload;
#[path = "web_sync_export.rs"]
mod sync_export;

const SHARE_UPLOAD_SLOTS: usize = 3;
const ASSETS: &[(&str, &str, &[u8])] = include!(concat!(env!("OUT_DIR"), "/web_assets.rs"));

#[derive(Clone)]
struct Server {
    runtime: Runtime,
    token: String,
    authority: String,
    loopback_name: Option<String>,
    stop: watch::Sender<bool>,
    permits: std::sync::Arc<Semaphore>,
    share_upload_slots: std::sync::Arc<Semaphore>,
}

fn authority(addr: SocketAddr, requested: &str) -> (String, Option<String>) {
    (
        addr.to_string(),
        (requested == "localhost" || addr.ip() == IpAddr::from([127, 0, 0, 1]))
            .then(|| format!("localhost:{}", addr.port())),
    )
}

fn error(status: u16, detail: &str) -> Response {
    api_response(json_reply(status, json!({"detail":detail})))
}

fn safe_header(value: &str) -> Option<HeaderValue> {
    value.parse().ok()
}

fn api_response(reply: crate::library::transport::Response) -> Response {
    let mut output = Response::new(Body::from(reply.body));
    *output.status_mut() =
        StatusCode::from_u16(reply.status).unwrap_or(StatusCode::INTERNAL_SERVER_ERROR);
    let headers = output.headers_mut();
    headers.insert(
        header::CONTENT_TYPE,
        HeaderValue::from_static(reply.content_type),
    );
    headers.insert(header::CACHE_CONTROL, HeaderValue::from_static("no-store"));
    headers.insert(
        header::X_CONTENT_TYPE_OPTIONS,
        HeaderValue::from_static("nosniff"),
    );
    headers.insert(
        "cross-origin-resource-policy",
        HeaderValue::from_static("same-origin"),
    );
    for (name, value) in reply.headers {
        if name.eq_ignore_ascii_case("cache-control")
            && matches!(value.as_str(), "no-store" | "private, no-store")
        {
            headers.insert(header::CACHE_CONTROL, value.parse().unwrap());
            continue;
        }
        let bound = if name.eq_ignore_ascii_case("content-disposition")
            && value.starts_with("attachment; filename=\"document.pdf\"; filename*=UTF-8''")
        {
            8192
        } else {
            2048
        };
        if (name.eq_ignore_ascii_case("content-disposition")
            || name.starts_with("x-mathbank-")
            || name.starts_with("x-word-")
            || name.starts_with("x-export-"))
            && value.len() <= bound
        {
            if let (Ok(key), Some(value)) =
                (header::HeaderName::try_from(name), safe_header(&value))
            {
                headers.insert(key, value);
            }
        }
    }
    output
}

fn header_value<'a>(headers: &'a HeaderMap, name: &str) -> Option<&'a str> {
    headers.get(name).and_then(|v| v.to_str().ok())
}

fn same_origin(headers: &HeaderMap, s: &Server) -> bool {
    let Some(host) = header_value(headers, "host") else {
        return false;
    };
    if host != s.authority && s.loopback_name.as_deref() != Some(host) {
        return false;
    }
    let site = header_value(headers, "sec-fetch-site");
    if site.is_some_and(|site| !matches!(site, "none" | "same-origin")) {
        return false;
    }
    if headers.contains_key(header::ORIGIN) {
        return header_value(headers, "origin")
            .is_some_and(|origin| origin.strip_prefix("http://") == Some(host));
    }
    true
}

fn index(s: &Server) -> Response {
    let raw = ASSETS
        .iter()
        .find(|(path, _, _)| *path == "index.html")
        .unwrap()
        .2;
    let mut settings = s.runtime.startup(false);
    settings["__localToken"] = json!(s.token);
    let nonce = Uuid::new_v4().simple().to_string();
    let bootstrap = format!("Object.assign(window,{settings});");
    let data=std::str::from_utf8(raw).expect("embedded index must be UTF-8")
        .replace("<head>", &format!("<head><style>{}</style><script>{}</script>",crate::native_runtime::PAPER_CSS,bootstrap))
        .replace("</body>", "<script src=\"/static/js/storage-status.js\"></script><script src=\"/static/js/native-lab.js\"></script></body>")
        .replace("<script>",&format!("<script nonce=\"{nonce}\">"));
    let mut output = Response::new(Body::from(data));
    let headers = output.headers_mut();
    headers.insert(
        header::CONTENT_TYPE,
        HeaderValue::from_static("text/html; charset=utf-8"),
    );
    headers.insert(header::CACHE_CONTROL, HeaderValue::from_static("no-store"));
    headers.insert(
        header::REFERRER_POLICY,
        HeaderValue::from_static("no-referrer"),
    );
    headers.insert(
        header::X_CONTENT_TYPE_OPTIONS,
        HeaderValue::from_static("nosniff"),
    );
    headers.insert(
        "cross-origin-resource-policy",
        HeaderValue::from_static("same-origin"),
    );
    headers.insert(header::CONTENT_SECURITY_POLICY, format!(
        "default-src 'none'; script-src 'self' 'nonce-{nonce}' 'unsafe-eval'; script-src-attr 'unsafe-inline'; style-src 'self' 'unsafe-inline'; font-src 'self' data:; img-src 'self' data: blob:; connect-src 'self' blob:; frame-src blob:; frame-ancestors 'none'; base-uri 'none'; object-src 'none'; form-action 'none'"
    ).parse().unwrap());
    output
}

struct StopOnDisconnect(std::sync::Arc<std::sync::atomic::AtomicBool>);
impl Drop for StopOnDisconnect {
    fn drop(&mut self) {
        self.0.store(true, std::sync::atomic::Ordering::Release);
    }
}

async fn request(State(s): State<Server>, req: Request) -> Response {
    if !same_origin(req.headers(), &s) {
        return error(403, "Forbidden: Invalid local origin.");
    }
    let (parts, body) = req.into_parts();
    let method = parts.method.as_str();
    let path = parts.uri.path();
    if !matches!(method, "GET" | "HEAD" | "POST" | "PUT" | "PATCH" | "DELETE") {
        return error(405, "Method Not Allowed");
    }
    if !matches!(method, "GET" | "HEAD")
        && path != "/api/heartbeat"
        && !header_value(&parts.headers, "x-local-token")
            .is_some_and(|token| bool::from(token.as_bytes().ct_eq(s.token.as_bytes())))
    {
        return api_response(json_reply(
            403,
            json!({"status":"error","message":"Forbidden: Invalid or missing local token."}),
        ));
    }
    if path == "/api/shutdown" && method == "POST" {
        if header_value(&parts.headers, "x-mathbank-launch-id")
            != Some(&s.runtime.server_instance_id())
        {
            return error(409, "Server instance changed");
        }
        if s.runtime.busy() || s.share_upload_slots.available_permits() != SHARE_UPLOAD_SLOTS {
            return error(409, "处理未结束，请查询任务后再关闭。");
        }
        let first = s.stop.send_if_modified(|stop| {
            let changed = !*stop;
            *stop = true;
            changed
        });
        return api_response(json_reply(
            200,
            if first {
                json!({"status":"success","message":"题库系统正在关闭中..."})
            } else {
                json!({"status":"already_stopping","message":"题库系统已在关闭中..."})
            },
        ));
    }
    if matches!(method, "GET" | "HEAD") && matches!(path, "/" | "/index.html") {
        let mut result = index(&s);
        if method == "HEAD" {
            *result.body_mut() = Body::empty();
        }
        return result;
    }
    if !is_api(path) && matches!(method, "GET" | "HEAD") {
        let alias_icon = matches!(
            path,
            "/favicon.ico"
                | "/favicon.svg"
                | "/apple-touch-icon.png"
                | "/apple-touch-icon-precomposed.png"
        );
        if method == "HEAD" && alias_icon {
            // The old app registered GET explicitly for these four aliases.
            let mut result = error(405, "Method Not Allowed");
            result
                .headers_mut()
                .insert(header::ALLOW, HeaderValue::from_static("GET"));
            *result.body_mut() = Body::empty();
            return result;
        }
        let name = match path {
            "/favicon.ico" | "/favicon.svg" | "/apple-touch-icon.png" => &path[1..],
            "/apple-touch-icon-precomposed.png" => "apple-touch-icon.png",
            _ => path.strip_prefix("/static/").unwrap_or_default(),
        };
        if let Some((_, kind, bytes)) = ASSETS
            .iter()
            .find(|(p, _, _)| p == &name && *p != "index.html")
        {
            let mut result = Response::new(if method == "HEAD" {
                Body::empty()
            } else {
                Body::from(*bytes)
            });
            result
                .headers_mut()
                .insert(header::CONTENT_TYPE, HeaderValue::from_static(kind));
            result.headers_mut().insert(
                header::X_CONTENT_TYPE_OPTIONS,
                HeaderValue::from_static("nosniff"),
            );
            result.headers_mut().insert(
                "cross-origin-resource-policy",
                HeaderValue::from_static("same-origin"),
            );
            if alias_icon {
                result.headers_mut().insert(
                    header::CACHE_CONTROL,
                    HeaderValue::from_static("no-cache, no-store, must-revalidate"),
                );
                result
                    .headers_mut()
                    .insert(header::PRAGMA, HeaderValue::from_static("no-cache"));
                result
                    .headers_mut()
                    .insert(header::EXPIRES, HeaderValue::from_static("0"));
            }
            return result;
        }
        return error(404, "Not Found");
    }
    // FastAPI's explicitly registered FILE GET did not auto-register HEAD.
    if method != "GET"
        && path
            .strip_prefix("/api/library-transfer/tasks/")
            .and_then(|tail| tail.strip_suffix("/download"))
            .is_some_and(|tail| !tail.is_empty() && !tail.contains('/'))
    {
        let mut reply = error(405, "Method Not Allowed");
        reply
            .headers_mut()
            .insert(header::ALLOW, HeaderValue::from_static("GET"));
        if method == "HEAD" {
            *reply.body_mut() = Body::empty();
        }
        return reply;
    }
    let Ok(permit) = s.permits.clone().try_acquire_owned() else {
        return error(503, "本地任务繁忙，请稍后重试");
    };
    if method == "GET" {
        if let Some(id) = download::route(path) {
            return download::share(
                s.runtime.library().clone(),
                id.to_owned(),
                &parts.headers,
                permit,
            )
            .await;
        }
    }
    if let Some(kind) = share_upload::route(method, path) {
        let Ok(upload_permit) = s.share_upload_slots.clone().try_acquire_owned() else {
            let mut reply = error(503, "题库分享上传队列已满，请稍后重试。");
            reply
                .headers_mut()
                .insert(header::RETRY_AFTER, HeaderValue::from_static("2"));
            return reply;
        };
        return share_upload::receive(
            s.runtime.clone(),
            kind,
            &parts.headers,
            body,
            (permit, upload_permit),
        )
        .await;
    }
    let Ok(Ok(body)) = tokio::time::timeout(
        std::time::Duration::from_secs(30),
        to_bytes(body, BODY_LIMIT),
    )
    .await
    else {
        return error(413, "请求读取失败或超过本地传输上限");
    };
    if method == "POST" && path.trim_end_matches('/') == "/api/library-transfer/export" {
        return sync_export::respond(s.runtime.library().clone(), &parts.headers, body, permit)
            .await;
    }
    if method == "POST" && path.trim_end_matches('/') == "/api/ai/solve" {
        let (out, received) = tokio::sync::mpsc::channel(64);
        let (ready, started) = tokio::sync::oneshot::channel();
        tokio::task::spawn_blocking(move || {
            let _permit = permit;
            let mut ready = Some(ready);
            use crate::library::transport::SolveStream;
            let mut sink = |event| match event {
                SolveStream::Ready(flag) => ready
                    .take()
                    .is_some_and(|ready| ready.send(Ok(StopOnDisconnect(flag))).is_ok()),
                SolveStream::Event(event) => out.try_send(format!("data: {event}\n\n")).is_ok(),
            };
            let reply = s.runtime.web_solve(
                header_value(&parts.headers, "content-type").unwrap_or_default(),
                body.to_vec(),
                &mut sink,
            );
            if let Some(ready) = ready {
                let _ = ready.send(Err(reply));
            } else if reply.status >= 400 {
                let _ = out.try_send("data: {\"status\":\"error\",\"message\":\"本地处理结果未确认，请勿重复提交\"}\n\n".into());
            }
        });
        return match started.await {
            Ok(Err(reply)) => api_response(reply),
            Ok(Ok(disconnect)) => {
                let stream = futures_util::stream::unfold(
                    (received, disconnect),
                    |(mut receiver, disconnect)| async move {
                        receiver.recv().await.map(|line| {
                            (
                                Ok::<_, std::convert::Infallible>(line),
                                (receiver, disconnect),
                            )
                        })
                    },
                );
                let mut reply = Response::new(Body::from_stream(stream));
                reply.headers_mut().insert(
                    header::CONTENT_TYPE,
                    HeaderValue::from_static("text/event-stream; charset=utf-8"),
                );
                reply
                    .headers_mut()
                    .insert(header::CACHE_CONTROL, HeaderValue::from_static("no-store"));
                reply.headers_mut().insert(
                    header::X_CONTENT_TYPE_OPTIONS,
                    HeaderValue::from_static("nosniff"),
                );
                reply.headers_mut().insert(
                    "cross-origin-resource-policy",
                    HeaderValue::from_static("same-origin"),
                );
                reply
            }
            Err(_) => error(500, "本地处理异常，请核对原任务。"),
        };
    }
    match tokio::task::spawn_blocking(move || {
        let _permit = permit;
        s.runtime.request(
            parts.method.as_str(),
            parts.uri.path_and_query().map_or("/", |v| v.as_str()),
            header_value(&parts.headers, "content-type").unwrap_or_default(),
            body.to_vec(),
            header_value(&parts.headers, "x-question-delete-revision"),
        )
    })
    .await
    {
        Ok(reply) => api_response(reply),
        Err(_) => error(500, "本地处理异常，请核对保存状态。"),
    }
}

pub fn run(project: Project, port: Option<u16>) -> Result<(), Error> {
    let settings = config::read_settings(&project, &config::process_overrides())?;
    let addr = Listener::resolve(&settings, true)?.ok_or(Error::Config)?;
    let ip = if addr.host == "localhost" {
        IpAddr::from([127, 0, 0, 1])
    } else {
        addr.host.parse::<IpAddr>().map_err(|_| Error::Host)?
    };
    if !ip.is_loopback() {
        return Err(Error::Host);
    }
    let port = port.unwrap_or(addr.port);
    if port == 0 {
        return Err(Error::Port);
    }
    let runtime = Runtime::open(project).map_err(|_| Error::Database)?;
    tokio::runtime::Builder::new_multi_thread()
        .enable_all()
        .build()?
        .block_on(async move {
            let listener = tokio::net::TcpListener::bind(SocketAddr::new(ip, port)).await?;
            let (authority, loopback_name) = authority(listener.local_addr()?, &addr.host);
            let (stop, mut update) = watch::channel(false);
            println!("http://{authority}/");
            let state = Server {
                runtime,
                token: Uuid::new_v4().simple().to_string(),
                authority,
                loopback_name,
                stop,
                permits: std::sync::Arc::new(Semaphore::new(12)),
                share_upload_slots: std::sync::Arc::new(Semaphore::new(SHARE_UPLOAD_SLOTS)),
            };
            axum::serve(listener, Router::new().fallback(request).with_state(state))
                .with_graceful_shutdown(async move {
                    tokio::select! {
                        _ = async {let _=tokio::signal::ctrl_c().await;} => {},
                        _ = update.wait_for(|stop|*stop) => {},
                    }
                })
                .await?;
            Ok(())
        })
}
