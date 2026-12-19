//! Stream the already-open, digest-verified export on native HTTP without IPC
//! base64 or its frame cap. Match the frozen FileResponse range wire contract,
//! but keep the native content SHA as the strong representation validator.
use super::{api_response, error};
use crate::{library::Library, native_runtime::json_reply};
use axum::{
    body::{Body, Bytes},
    http::{header, HeaderMap, HeaderValue, StatusCode},
    response::Response,
};
use chrono::{DateTime, Datelike, Utc};
use std::{
    collections::VecDeque,
    io::{self, SeekFrom},
};
use tokio::{
    io::{AsyncReadExt, AsyncSeekExt},
    sync::OwnedSemaphorePermit,
};
use uuid::Uuid;

const MAX_RANGES: usize = 100;
const CHUNK: u64 = 64 * 1024;
const ZIP: &str = "application/zip";

pub(super) fn route(path: &str) -> Option<&str> {
    path.strip_prefix("/api/library-transfer/tasks/")?
        .strip_suffix("/download")
        .filter(|id| {
            Uuid::parse_str(id)
                .is_ok_and(|value| value.hyphenated().to_string().eq_ignore_ascii_case(id))
        })
}

#[derive(Clone, Copy, Debug, Eq, Ord, PartialEq, PartialOrd)]
struct Span {
    start: u64,
    // File segments are represented as half-open intervals.
    end: u64,
}

#[derive(Debug, Eq, PartialEq)]
enum Plans {
    Whole,
    Ranges(Vec<Span>),
    Unsatisfiable,
    Invalid(&'static str),
}

/// Python's integer parser accepts a sign and single digit separators. Use a
/// bounded accumulator, never a bignum; a decimal beyond i128 already exceeds
/// any actual archive and has the same clipping/out-of-range consequence.
fn number(text: &str) -> Option<i128> {
    let text = text.trim();
    let (negative, digits) = match text.as_bytes().first()? {
        b'-' => (true, &text.as_bytes()[1..]),
        b'+' => (false, &text.as_bytes()[1..]),
        _ => (false, text.as_bytes()),
    };
    let mut n = 0_i128;
    let mut digit = false;
    for &b in digits {
        match b {
            b'0'..=b'9' => {
                n = n.saturating_mul(10).saturating_add(i128::from(b - b'0'));
                digit = true;
            }
            b'_' if digit => digit = false,
            _ => return None,
        }
    }
    digit.then(|| if negative { -n } else { n })
}

fn ranges(value: Option<&str>, size: u64) -> Plans {
    let Some(value) = value else {
        return Plans::Whole;
    };
    let Some((unit, spec)) = value.split_once('=') else {
        return Plans::Invalid("Malformed range header.");
    };
    if !unit.trim().eq_ignore_ascii_case("bytes") {
        return Plans::Invalid("Only support bytes range");
    }
    if spec.bytes().filter(|&b| b == b',').take(MAX_RANGES).count() == MAX_RANGES {
        return Plans::Whole;
    }
    let total = i128::from(size);
    let mut requested = Vec::new();
    for item in spec.split(',') {
        let Some((a, b)) = item.trim().split_once('-') else {
            continue;
        };
        let a = a.trim();
        let b = b.trim();
        match (a.is_empty(), b.is_empty()) {
            (true, true) => {}
            (true, false) => {
                if let Some(n) = number(b) {
                    requested.push((total.saturating_sub(n).max(0), total));
                }
            }
            (false, true) => {
                if let Some(n) = number(a) {
                    requested.push((n, total));
                }
            }
            (false, false) => {
                if let (Some(start), Some(finish)) = (number(a), number(b)) {
                    requested.push((start, finish.saturating_add(1).min(total)));
                }
            }
        }
    }
    if requested.is_empty() {
        return Plans::Invalid("Range header: range must be requested");
    }
    if requested
        .iter()
        .any(|&(start, _)| !(0..total).contains(&start))
    {
        return Plans::Unsatisfiable;
    }
    if requested.iter().any(|&(start, end)| start >= end) {
        return Plans::Invalid("Range header: start must be less than end");
    }
    requested.sort_unstable();
    let mut result: Vec<Span> = Vec::with_capacity(requested.len());
    for (start, end) in requested {
        let next = Span {
            start: start as u64,
            end: end as u64,
        };
        if let Some(prev) = result.last_mut().filter(|prev| next.start <= prev.end) {
            prev.end = prev.end.max(next.end);
        } else {
            result.push(next);
        }
    }
    Plans::Ranges(result)
}

fn range_value<'a>(
    headers: &'a HeaderMap,
    etag: &str,
    last_modified: Option<&str>,
) -> Option<&'a str> {
    let allowed = headers.get(header::IF_RANGE).is_none_or(|v| {
        v.as_bytes() == etag.as_bytes()
            || last_modified.is_some_and(|date| v.as_bytes() == date.as_bytes())
    });
    allowed
        .then(|| headers.get(header::RANGE).map(|h| h.to_str().unwrap_or("")))
        .flatten()
}

fn date(metadata: &std::fs::Metadata) -> Option<String> {
    let time = metadata.modified().ok()?;
    let ts = time.duration_since(std::time::UNIX_EPOCH).ok()?;
    let date = DateTime::<Utc>::from_timestamp(i64::try_from(ts.as_secs()).ok()?, 0)?;
    (date.year() < 10000).then(|| date.format("%a, %d %b %Y %H:%M:%S GMT").to_string())
}

fn security(h: &mut HeaderMap) {
    h.insert(header::CACHE_CONTROL, HeaderValue::from_static("no-store"));
    h.insert(
        header::X_CONTENT_TYPE_OPTIONS,
        HeaderValue::from_static("nosniff"),
    );
    h.insert(
        "cross-origin-resource-policy",
        HeaderValue::from_static("same-origin"),
    );
}

fn failure(status: StatusCode, message: &'static str, len: Option<u64>) -> Response {
    let mut response = Response::new(Body::from(message));
    *response.status_mut() = status;
    let headers = response.headers_mut();
    security(headers);
    headers.insert(
        header::CONTENT_TYPE,
        HeaderValue::from_static("text/plain; charset=utf-8"),
    );
    headers.insert(
        header::CONTENT_LENGTH,
        message.len().to_string().parse().unwrap(),
    );
    if let Some(size) = len {
        headers.insert(
            header::CONTENT_RANGE,
            format!("bytes */{size}").parse().unwrap(),
        );
    }
    response
}

enum Piece {
    Bytes(Bytes),
    File { start: u64, len: u64, seek: bool },
}

struct Wire {
    status: StatusCode,
    size: u64,
    kind: String,
    content_range: Option<String>,
    pieces: VecDeque<Piece>,
}
impl Wire {
    fn whole(size: u64) -> Self {
        Self {
            status: StatusCode::OK,
            size,
            kind: ZIP.into(),
            content_range: None,
            pieces: VecDeque::from([Piece::File {
                start: 0,
                len: size,
                seek: false,
            }]),
        }
    }

    fn partial(size: u64, spans: &[Span], boundary: &str) -> Option<Self> {
        let mut pieces = VecDeque::new();
        let mut bytes = 0_u64;
        for &Span { start, end } in spans {
            if spans.len() > 1 {
                let head=format!("--{boundary}\r\nContent-Type: {ZIP}\r\nContent-Range: bytes {start}-{}/{size}\r\n\r\n",end-1);
                bytes = bytes.checked_add(head.len() as u64 + 2)?;
                pieces.push_back(Piece::Bytes(head.into()));
            }
            let len = end - start;
            bytes = bytes.checked_add(len)?;
            pieces.push_back(Piece::File {
                start,
                len,
                seek: true,
            });
            if spans.len() > 1 {
                pieces.push_back(Piece::Bytes(Bytes::from_static(b"\r\n")));
            }
        }
        let (kind, content_range) = if let [s] = spans {
            (
                ZIP.into(),
                Some(format!("bytes {}-{}/{size}", s.start, s.end - 1)),
            )
        } else {
            let tail = format!("--{boundary}--");
            bytes = bytes.checked_add(tail.len() as u64)?;
            pieces.push_back(Piece::Bytes(tail.into()));
            (format!("multipart/byteranges; boundary={boundary}"), None)
        };
        Some(Self {
            status: StatusCode::PARTIAL_CONTENT,
            size: bytes,
            kind,
            content_range,
            pieces,
        })
    }
}

/// Reads are at most one 64 KiB chunk. Inflight permits belong to the body,
/// including during backpressure and across seeks; disconnect drops everything.
fn stream<G: Send + 'static>(file: tokio::fs::File, pieces: VecDeque<Piece>, guard: G) -> Body {
    Body::from_stream(futures_util::stream::try_unfold(
        (file, pieces, guard),
        |(mut file, mut pieces, guard)| async move {
            while let Some(part) = pieces.pop_front() {
                match part {
                    Piece::Bytes(bytes) => return Ok(Some((bytes, (file, pieces, guard)))),
                    Piece::File { len: 0, .. } => continue,
                    Piece::File { start, len, seek } => {
                        if seek {
                            file.seek(SeekFrom::Start(start)).await?;
                        }
                        let mut bytes = vec![0; len.min(CHUNK) as usize];
                        let n = file.read(&mut bytes).await?;
                        if n == 0 {
                            return Err(io::Error::new(
                                io::ErrorKind::UnexpectedEof,
                                "verified archive changed",
                            ));
                        }
                        let remain = len - n as u64;
                        if remain > 0 {
                            pieces.push_front(Piece::File {
                                start: start + n as u64,
                                len: remain,
                                seek: false,
                            });
                        }
                        bytes.truncate(n);
                        return Ok(Some((Bytes::from(bytes), (file, pieces, guard))));
                    }
                }
            }
            Ok(None)
        },
    ))
}

pub(super) async fn share(
    library: Library,
    identifier: String,
    headers: &HeaderMap,
    permit: OwnedSemaphorePermit,
) -> Response {
    let request_id = identifier.clone();
    let opened =
        tokio::task::spawn_blocking(move || library.open_http_share_download(&request_id)).await;
    let (file, len, question_count, sha) = match opened {
        Ok(Ok(v)) => v,
        Ok(Err(problem)) => return api_response(json_reply(problem.0, *problem.1)),
        Err(_) => return error(500, "分享包暂时无法读取。"),
    };
    stream_zip(
        file,
        len,
        format!("MathBank-{question_count}questions-{identifier}.zip"),
        sha,
        headers,
        permit,
    )
    .await
}

/// Common responder for verified, rewound anonymous POST archives and
/// verified task files. The caller owns filename provenance. guard may hold
/// multiple permits and is released when the HTTP body drops.
pub(super) async fn stream_zip<G: Send + 'static>(
    file: std::fs::File,
    len: u64,
    filename: String,
    sha: String,
    headers: &HeaderMap,
    guard: G,
) -> Response {
    if !filename.ends_with(".zip")
        || !filename
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || matches!(b, b'.' | b'_' | b'-'))
    {
        return error(500, "分享包下载名称不可用。");
    }
    let file = tokio::fs::File::from_std(file);
    let modified = file.metadata().await.ok().as_ref().and_then(date);
    let etag = format!("\"{sha}\"");
    let plan = match ranges(range_value(headers, &etag, modified.as_deref()), len) {
        Plans::Whole => Wire::whole(len),
        Plans::Ranges(parts) => {
            // 26 hex characters, like Starlette; a new boundary for each reply.
            let token = Uuid::new_v4().simple().to_string();
            let Some(plan) = Wire::partial(len, &parts, &token[..26]) else {
                return error(500, "分享包下载范围不可用。");
            };
            plan
        }
        Plans::Invalid(message) => return failure(StatusCode::BAD_REQUEST, message, None),
        Plans::Unsatisfiable => return failure(StatusCode::RANGE_NOT_SATISFIABLE, "", Some(len)),
    };
    let mut reply = Response::new(stream(file, plan.pieces, guard));
    *reply.status_mut() = plan.status;
    let h = reply.headers_mut();
    security(h);
    h.insert(header::CONTENT_TYPE, plan.kind.parse().unwrap());
    h.insert(
        header::CONTENT_LENGTH,
        plan.size.to_string().parse().unwrap(),
    );
    h.insert(
        header::CONTENT_DISPOSITION,
        format!("attachment; filename=\"{filename}\"")
            .parse()
            .unwrap(),
    );
    h.insert(header::ACCEPT_RANGES, HeaderValue::from_static("bytes"));
    h.insert(header::ETAG, etag.parse().unwrap());
    if let Some(last_modified) = modified {
        h.insert(header::LAST_MODIFIED, last_modified.parse().unwrap());
    }
    if let Some(range) = plan.content_range {
        h.insert(header::CONTENT_RANGE, range.parse().unwrap());
    }
    reply
}

#[cfg(test)]
mod tests {
    use super::*;
    fn span(start: u64, end: u64) -> Span {
        Span { start, end }
    }

    #[test]
    fn frozen_ranges_sort_merge_clip_and_preserve_failures() {
        use Plans::*;
        assert_eq!(ranges(None, 100), Whole);
        assert_eq!(ranges(Some("bytes=0-0"), 100), Ranges(vec![span(0, 1)]));
        assert_eq!(
            ranges(Some("bytes=15-200"), 100),
            Ranges(vec![span(15, 100)])
        );
        assert_eq!(
            ranges(Some(" Bytes = -25, invalid "), 100),
            Ranges(vec![span(75, 100)])
        );
        assert_eq!(
            ranges(Some("bytes=-99999"), 100),
            Ranges(vec![span(0, 100)])
        );
        assert_eq!(
            ranges(Some("bytes=4-11, 0-4, 12-13"), 100),
            Ranges(vec![span(0, 14)])
        );
        assert_eq!(
            ranges(Some("bytes=70-72, 0-5"), 100),
            Ranges(vec![span(0, 6), span(70, 73)])
        );
        assert_eq!(ranges(Some("bytes=100-,1-2"), 100), Unsatisfiable);
        assert_eq!(
            ranges(Some("bytes=8-1"), 100),
            Invalid("Range header: start must be less than end")
        );
        let over = format!("bytes={}1-3", "1-3,".repeat(100));
        assert_eq!(ranges(Some(&over), 100), Whole);
        assert!(
            route("/api/library-transfer/tasks/12345678-1234-1234-1234-123456789012/download")
                .is_some()
        );
        assert!(route("/api/library-transfer/tasks/../download").is_none());
    }

    #[tokio::test]
    async fn multipart_stream_exact_wire_and_disconnect_releases_permit() {
        use futures_util::StreamExt;
        use std::io::Write;
        let sem = std::sync::Arc::new(tokio::sync::Semaphore::new(1));
        let mut tmp = tempfile::tempfile().unwrap();
        let raw: Vec<_> = (0..150_000).map(|i| (i % 251) as u8).collect();
        tmp.write_all(&raw).unwrap();
        let parts = [span(0, 70_000), span(80_000, 150_000)];
        let plan = Wire::partial(raw.len() as u64, &parts, "abcdef0123456789abcdef0123").unwrap();
        let mut body = stream(
            tokio::fs::File::from_std(tmp),
            plan.pieces,
            sem.clone().try_acquire_owned().unwrap(),
        )
        .into_data_stream();
        let mut got = Vec::new();
        while let Some(chunk) = body.next().await {
            let chunk = chunk.unwrap();
            assert!(chunk.len() <= CHUNK as usize);
            got.extend_from_slice(&chunk);
        }
        let mut expected = Vec::new();
        for part in parts {
            expected.extend_from_slice(format!("--abcdef0123456789abcdef0123\r\nContent-Type: application/zip\r\nContent-Range: bytes {}-{}/150000\r\n\r\n",part.start,part.end-1).as_bytes());
            expected.extend_from_slice(&raw[part.start as usize..part.end as usize]);
            expected.extend_from_slice(b"\r\n");
        }
        expected.extend_from_slice(b"--abcdef0123456789abcdef0123--");
        assert_eq!(got, expected);
        assert_eq!(got.len() as u64, plan.size);
        assert_eq!(sem.available_permits(), 1);
        let plan = Wire::whole(150_000);
        let body = stream(
            tokio::fs::File::from_std(tempfile::tempfile().unwrap()),
            plan.pieces,
            sem.clone().try_acquire_owned().unwrap(),
        );
        assert_eq!(sem.available_permits(), 0);
        drop(body);
        assert_eq!(sem.available_permits(), 1);
    }
}
