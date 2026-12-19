//! Share tasks use their verified file directly; the WebView framing cap
//! must not become a browser download size cap.
use super::{api_response, error};
use crate::{library::Library, native_runtime::json_reply};
use axum::{
    body::{Body, Bytes},
    http::{header, HeaderMap, HeaderValue, StatusCode},
    response::Response,
};
use std::io::{self, SeekFrom};
use tokio::io::{AsyncReadExt, AsyncSeekExt};
use uuid::Uuid;

pub(super) fn route(path: &str) -> Option<&str> {
    path.strip_prefix("/api/library-transfer/tasks/")?
        .strip_suffix("/download")
        .filter(|id| {
            Uuid::parse_str(id)
                .is_ok_and(|value| value.hyphenated().to_string().eq_ignore_ascii_case(id))
        })
}

enum Interval {
    Whole,
    Single { start: u64, end: u64 },
    Unsatisfiable,
    Invalid,
}
fn interval(value: Option<&str>, size: u64) -> Interval {
    let Some(value) = value else {
        return Interval::Whole;
    };
    let Some(text) = value.strip_prefix("bytes=") else {
        return Interval::Invalid;
    };
    // Ordinary browsers use one download range. Multipart range responses
    // are not part of the streaming candidate.
    let Some((a, b)) = text.split_once('-') else {
        return Interval::Invalid;
    };
    let number = |n: &str| {
        (!n.is_empty() && n.bytes().all(|b| b.is_ascii_digit()))
            .then(|| n.parse::<u64>().ok())
            .flatten()
    };
    if a.is_empty() {
        return match number(b) {
            Some(n) if size > 0 && n > 0 => Interval::Single {
                start: size.saturating_sub(n),
                end: size - 1,
            },
            Some(_) => Interval::Unsatisfiable,
            None => Interval::Invalid,
        };
    }
    let Some(start) = number(a) else {
        return Interval::Invalid;
    };
    let end = if b.is_empty() {
        size.saturating_sub(1)
    } else {
        let Some(end) = number(b) else {
            return Interval::Invalid;
        };
        end.min(size.saturating_sub(1))
    };
    if start >= size || end < start {
        return Interval::Unsatisfiable;
    }
    Interval::Single { start, end }
}

pub(super) async fn share(
    library: Library,
    identifier: String,
    headers: &HeaderMap,
    permit: tokio::sync::OwnedSemaphorePermit,
) -> Response {
    let request_id = identifier.clone();
    let opened =
        tokio::task::spawn_blocking(move || library.open_http_share_download(&request_id)).await;
    let (file, len, question_count, sha) = match opened {
        Ok(Ok(v)) => v,
        Ok(Err(problem)) => return api_response(json_reply(problem.0, *problem.1)),
        Err(_) => return error(500, "分享包暂时无法读取。"),
    };
    let etag = format!("\"{sha}\"");
    let range_allowed = headers
        .get(header::IF_RANGE)
        .is_none_or(|v| v.as_bytes() == etag.as_bytes());
    let range = range_allowed
        .then(|| headers.get(header::RANGE).and_then(|v| v.to_str().ok()))
        .flatten();
    let (start, size, partial) = match interval(range, len) {
        Interval::Whole => (0, len, None),
        Interval::Single { start, end } => (
            start,
            end - start + 1,
            Some(format!("bytes {start}-{end}/{len}")),
        ),
        Interval::Invalid => return error(400, "仅支持一个有效的 bytes 范围。"),
        Interval::Unsatisfiable => {
            let mut reply = error(416, "分享包下载范围超出文件。");
            reply.headers_mut().insert(
                header::CONTENT_RANGE,
                format!("bytes */{len}").parse().unwrap(),
            );
            return reply;
        }
    };
    let mut file = tokio::fs::File::from_std(file);
    if start > 0 && file.seek(SeekFrom::Start(start)).await.is_err() {
        return error(500, "分享包暂时无法读取。");
    }
    let stream = futures_util::stream::try_unfold(
        (file, size, permit),
        |(mut file, remaining, permit)| async move {
            if remaining == 0 {
                return Ok(None);
            }
            let mut bytes = vec![0; remaining.min(64 * 1024) as usize];
            let read = file.read(&mut bytes).await?;
            if read == 0 {
                return Err(io::Error::new(
                    io::ErrorKind::UnexpectedEof,
                    "verified archive changed",
                ));
            }
            bytes.truncate(read);
            Ok(Some((
                Bytes::from(bytes),
                (file, remaining - read as u64, permit),
            )))
        },
    );
    let mut reply = Response::new(Body::from_stream(stream));
    let h = reply.headers_mut();
    h.insert(
        header::CONTENT_TYPE,
        HeaderValue::from_static("application/zip"),
    );
    h.insert(header::CONTENT_LENGTH, size.to_string().parse().unwrap());
    h.insert(
        header::CONTENT_DISPOSITION,
        format!("attachment; filename=\"MathBank-{question_count}questions-{identifier}.zip\"")
            .parse()
            .unwrap(),
    );
    h.insert(
        header::X_CONTENT_TYPE_OPTIONS,
        HeaderValue::from_static("nosniff"),
    );
    h.insert(header::CACHE_CONTROL, HeaderValue::from_static("no-store"));
    h.insert(header::ACCEPT_RANGES, HeaderValue::from_static("bytes"));
    h.insert(header::ETAG, etag.parse().unwrap());
    h.insert(
        "cross-origin-resource-policy",
        HeaderValue::from_static("same-origin"),
    );
    if let Some(range) = partial {
        h.insert(header::CONTENT_RANGE, range.parse().unwrap());
        *reply.status_mut() = StatusCode::PARTIAL_CONTENT;
    }
    reply
}

#[test]
fn ranges_are_bounded_before_seeking() {
    use Interval::*;
    assert!(matches!(interval(None, 100), Whole));
    assert!(matches!(
        interval(Some("bytes=0-0"), 100),
        Single { start: 0, end: 0 }
    ));
    assert!(matches!(
        interval(Some("bytes=15-200"), 100),
        Single { start: 15, end: 99 }
    ));
    assert!(matches!(
        interval(Some("bytes=-25"), 100),
        Single { start: 75, end: 99 }
    ));
    assert!(matches!(
        interval(Some("bytes=-99999"), 100),
        Single { start: 0, end: 99 }
    ));
    assert!(matches!(interval(Some("bytes=100-"), 100), Unsatisfiable));
    assert!(matches!(interval(Some("bytes=8-1"), 100), Unsatisfiable));
    assert!(matches!(interval(Some("bytes=7-15,0-5"), 100), Invalid));
    assert!(
        route("/api/library-transfer/tasks/12345678-1234-1234-1234-123456789012/download")
            .is_some()
    );
    assert!(route("/api/library-transfer/tasks/../download").is_none());
}
