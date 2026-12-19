//! A modeless viewer for an already compiled local PDF. It is not a
//! general-purpose window opener: arbitrary destinations/popups stay denied.
use base64::{engine::general_purpose::STANDARD, Engine};
use mathbank_api::native_runtime::BODY_LIMIT;
use std::{
    borrow::Cow,
    path::PathBuf,
    sync::{
        atomic::{AtomicUsize, Ordering},
        Mutex,
    },
};
use tauri::{
    http::{header, Request, Response, StatusCode},
    Manager, Url, WebviewUrl, WebviewWindow, WebviewWindowBuilder,
};

pub(super) const LABEL_PREFIX: &str = "local-pdf-preview-";
static SERIAL: AtomicUsize = AtomicUsize::new(1);
static BUILD_GATE: Mutex<()> = Mutex::new(());
const MAX_PREVIEWS: usize = 4;

fn valid(bytes: &[u8]) -> bool {
    bytes.len() <= BODY_LIMIT
        && bytes.starts_with(b"%PDF-")
        && bytes
            .iter()
            .rev()
            .copied()
            .skip_while(|b| b.is_ascii_whitespace())
            .take(5)
            .eq(b"%%EOF".iter().rev().copied())
}

fn local_document(url: &Url, path: &str) -> bool {
    matches!(
        (url.scheme(), url.host_str()),
        ("tauri", Some("localhost")) | ("http" | "https", Some("tauri.localhost"))
    ) && url.port().is_none()
        && url.username().is_empty()
        && url.password().is_none()
        && url.path() == path
        && url.query().is_none()
}

/// A PDF reader may read one byte range while seeking to the page index.
fn range(value: &str, len: usize) -> Option<(usize, usize)> {
    let (a, b) = value.strip_prefix("bytes=")?.split_once('-')?;
    let number = |v: &str| {
        if !v.is_empty() && v.bytes().all(|b| b.is_ascii_digit()) {
            v.parse::<usize>().ok()
        } else {
            None
        }
    };
    if len == 0 {
        return None;
    }
    if a.is_empty() {
        let count = number(b)?;
        return (count > 0).then(|| (len.saturating_sub(count), len));
    }
    let start = number(a)?;
    let stop = if b.is_empty() {
        len
    } else {
        number(b)?.saturating_add(1).min(len)
    };
    (start < stop).then_some((start, stop))
}

fn pdf_response(req: &Request<Vec<u8>>, bytes: &[u8]) -> Response<Cow<'static, [u8]>> {
    let mut reply = Response::builder()
        .header(header::CONTENT_TYPE, "application/pdf")
        .header(header::CONTENT_DISPOSITION, "inline")
        .header(header::CACHE_CONTROL, "private, no-store")
        .header(header::X_CONTENT_TYPE_OPTIONS, "nosniff")
        .header(header::ACCEPT_RANGES, "bytes");
    if !matches!(req.method().as_str(), "GET" | "HEAD") {
        return reply
            .status(StatusCode::METHOD_NOT_ALLOWED)
            .header(header::ALLOW, "GET, HEAD")
            .body(Cow::Borrowed(&[] as &[u8]))
            .unwrap();
    }
    let (a, b) = if let Some(value) = req.headers().get(header::RANGE) {
        let Some((a, b)) = value.to_str().ok().and_then(|v| range(v, bytes.len())) else {
            return reply
                .status(StatusCode::RANGE_NOT_SATISFIABLE)
                .header(header::CONTENT_RANGE, format!("bytes */{}", bytes.len()))
                .body(Cow::Borrowed(&[] as &[u8]))
                .unwrap();
        };
        reply = reply.status(StatusCode::PARTIAL_CONTENT).header(
            header::CONTENT_RANGE,
            format!("bytes {}-{}/{}", a, b - 1, bytes.len()),
        );
        (a, b)
    } else {
        (0, bytes.len())
    };
    reply
        .header(header::CONTENT_LENGTH, b - a)
        .body(if req.method() == "HEAD" {
            Cow::Borrowed(&[] as &[u8])
        } else {
            Cow::Owned(bytes[a..b].to_vec())
        })
        .unwrap()
}

pub(super) fn open(
    owner: WebviewWindow,
    data_directory: PathBuf,
    kind: &str,
    encoded: String,
) -> Result<(), String> {
    let (title, filename) = match kind {
        "sheet" => ("MathBank · 答题卡 PDF 预览", "answer-sheet.pdf"),
        "paper" => ("MathBank · 试卷 PDF 预览", "paper.pdf"),
        _ => return Err("不支持的 PDF 预览类别".into()),
    };
    if encoded.len() > BODY_LIMIT.div_ceil(3) * 4 {
        return Err("PDF 过大，无法打开本地预览".into());
    }
    let bytes = STANDARD.decode(encoded).map_err(|_| "PDF 编码无效")?;
    if !valid(&bytes) {
        return Err("PDF 文件不完整或无效".into());
    }
    let _gate = BUILD_GATE.lock().map_err(|_| "预览窗口暂不可用")?;
    let app = owner.app_handle();
    if app
        .webview_windows()
        .keys()
        .filter(|label| label.starts_with(LABEL_PREFIX))
        .count()
        >= MAX_PREVIEWS
    {
        return Err("请先关闭一个 PDF 预览窗口".into());
    }
    if app.get_webview_window("main").is_none() {
        return Err("主窗口已关闭".into());
    }
    let id = SERIAL.fetch_add(1, Ordering::Relaxed);
    let path = format!("/paper-preview/{id}/{filename}");
    let navigation = path.clone();
    WebviewWindowBuilder::new(
        app,
        format!("{LABEL_PREFIX}{id}"),
        WebviewUrl::App(path.trim_start_matches('/').into()),
    )
    .title(title)
    .inner_size(1060., 850.)
    .min_inner_size(620., 480.)
    .center()
    .data_directory(data_directory)
    .disable_drag_drop_handler()
    .on_navigation(move |url| local_document(url, &navigation))
    .on_new_window(|_, _| tauri::webview::NewWindowResponse::Deny)
    .on_web_resource_request(move |req, res| {
        if Url::parse(&req.uri().to_string()).is_ok_and(|url| local_document(&url, &path)) {
            *res = pdf_response(&req, &bytes);
        }
    })
    .parent(&owner)
    .and_then(|builder| builder.build())
    .map_err(|_| "无法打开 PDF 预览窗口".to_owned())?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn accepts_a_pdf_not_html_or_an_unfinished_result() {
        assert!(valid(b"%PDF-1.7\n1\n%%EOF\r\n"));
        assert!(!valid(b"<html>%%EOF"));
        assert!(!valid(b"%PDF-1.7\nunfinished"));
    }

    #[test]
    fn binary_content_is_inline_and_bad_ranges_do_not_leak_bytes() {
        let bytes = b"%PDF-1.7\n%%EOF";
        let range = Request::builder()
            .header(header::RANGE, "bytes=0-4")
            .body(Vec::new())
            .unwrap();
        let reply = pdf_response(&range, bytes);
        assert_eq!(reply.status(), StatusCode::PARTIAL_CONTENT);
        assert_eq!(reply.headers()[header::CONTENT_DISPOSITION], "inline");
        assert_eq!(reply.headers()[header::CONTENT_TYPE], "application/pdf");
        assert_eq!(
            reply.headers()[header::CONTENT_RANGE],
            format!("bytes 0-4/{}", bytes.len())
        );
        assert_eq!(reply.body().as_ref(), b"%PDF-");

        let outside = Request::builder()
            .header(header::RANGE, "bytes=99-")
            .body(Vec::new())
            .unwrap();
        let reply = pdf_response(&outside, bytes);
        assert_eq!(reply.status(), StatusCode::RANGE_NOT_SATISFIABLE);
        assert!(reply.body().is_empty());
    }

    #[test]
    fn routes_are_exact_local_documents_and_ranges_are_bounded() {
        let path = "/paper-preview/5/answer-sheet.pdf";
        let test = |s: &str| local_document(&Url::parse(s).unwrap(), path);
        assert!(test(
            "http://tauri.localhost/paper-preview/5/answer-sheet.pdf#page=2"
        ));
        assert!(!test(
            "http://tauri.localhost/paper-preview/5/answer-sheet.pdf?q=1"
        ));
        assert!(!test(
            "http://tauri.localhost:99/paper-preview/5/answer-sheet.pdf"
        ));
        assert!(!test(
            "http://other.invalid/paper-preview/5/answer-sheet.pdf"
        ));
        assert!(!test("http://tauri.localhost/index.html"));
        assert_eq!(range("bytes=2-4", 7), Some((2, 5)));
        assert_eq!(range("bytes=3-", 7), Some((3, 7)));
        assert_eq!(range("bytes=-2", 7), Some((5, 7)));
        assert_eq!(range("bytes=7-", 7), None);
        assert_eq!(range("bytes=0-1,3-4", 7), None);
    }
}
