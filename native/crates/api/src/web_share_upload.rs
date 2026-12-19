//! Windows loopback share uploads bypass the ordinary IPC-size body buffer.
//! There is no DB work before complete, bounded multipart reception and fsync.
use super::api_response;
use crate::{
    library::Library,
    native_runtime::{json_reply, Runtime},
};
use axum::{
    body::{Body, BodyDataStream, Bytes},
    http::{header, HeaderMap},
    response::Response,
};
use futures_util::{Stream, StreamExt, TryStreamExt};
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::{
    io::{self, Write},
    pin::Pin,
    sync::{
        atomic::{AtomicBool, AtomicU64, Ordering},
        Arc,
    },
    task::{Context, Poll},
    time::Duration,
};
use tokio::sync::OwnedSemaphorePermit;

const ARCHIVE: u64 = 512 << 20;
const OVERHEAD: u64 = 1 << 20;
const PART: u64 = 4096;
const WINDOW: usize = 64 << 10;
const SKIRT: u64 = WINDOW as u64 + 256;
const DEADLINE: Duration = Duration::from_secs(600);
const SIZE: &str = "题库分享包不能超过 512 MiB，请按来源分批导出。";
const MALFORMED: &str = "上传表单无效，请重新选择 ZIP 分享包后重试。";
type Permits = Arc<(OwnedSemaphorePermit, OwnedSemaphorePermit)>;

#[derive(Copy, Clone)]
pub(super) enum Kind {
    Sync,
    Background,
}
pub(super) fn route(method: &str, path: &str) -> Option<Kind> {
    match (method, path.trim_end_matches('/')) {
        ("POST", "/api/library-transfer/import") => Some(Kind::Sync),
        ("POST", "/api/library-transfer/tasks/import") => Some(Kind::Background),
        _ => None,
    }
}

#[derive(Debug, Copy, Clone)]
enum Ingest {
    Size,
    Form,
    Length,
    ContentType,
    Name,
    Identifier,
    Timeout,
    Disconnect,
    Storage,
    Full,
    Busy,
    Permission,
    LongPath,
}
impl std::fmt::Display for Ingest {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str("bounded sharing upload rejected")
    }
}
impl std::error::Error for Ingest {}
impl Ingest {
    fn respond(self) -> Response {
        let (status, detail, rejected) = match self {
            Self::Size => (413, SIZE, false),
            Self::Form => (400, MALFORMED, false),
            Self::Length => (400, "分享包上传长度无效，请重新选择文件后重试。", false),
            Self::ContentType => (400, "请使用文件上传方式选择 ZIP 分享包。", false),
            Self::Name => (400, "请选择本题库导出功能生成的 ZIP 分享包。", false),
            Self::Identifier => (400, "导入导出请求编号须为标准 UUID", false),
            Self::Timeout => (408, "分享包接收超时，未开始导入，请重新选择文件。", true),
            Self::Disconnect => (400, "分享包上传未完成，未开始导入。", true),
            Self::Storage => (
                500,
                "分享包上传暂存失败，请检查程序目录权限、可用空间和磁盘状态后重试。",
                true,
            ),
            Self::Full => (
                507,
                "分享包上传暂存失败，请检查程序所在磁盘的可用空间和读写状态后重试。",
                true,
            ),
            Self::Busy => (
                500,
                "分享包上传暂存位置被占用，请关闭占用文件的软件后重试。",
                true,
            ),
            Self::Permission => (
                500,
                "无法在已验试用库创建分享包暂存，请检查目录权限。",
                true,
            ),
            Self::LongPath => (
                500,
                "分享包上传暂存路径过长，请将程序移到较短的可写目录后重试。",
                true,
            ),
        };
        api_response(json_reply(
            status,
            if rejected {
                json!({"detail":detail,"code":"upload_rejected"})
            } else {
                json!({"detail":detail})
            },
        ))
    }
    fn storage(e: io::Error) -> Self {
        match e.raw_os_error() {
            Some(39 | 112) if cfg!(windows) => Self::Full,
            Some(32 | 33) if cfg!(windows) => Self::Busy,
            Some(206) if cfg!(windows) => Self::LongPath,
            _ if e.kind() == io::ErrorKind::StorageFull => Self::Full,
            _ if e.kind() == io::ErrorKind::PermissionDenied => Self::Permission,
            _ => Self::Storage,
        }
    }
    fn multipart(e: multer::Error) -> Self {
        match e {
            multer::Error::FieldSizeExceeded {
                field_name: Some(field),
                ..
            } if field == "file" => Self::Size,
            multer::Error::StreamSizeExceeded { .. } => Self::Size,
            multer::Error::StreamReadFailed(inner) => inner
                .downcast_ref::<Self>()
                .copied()
                .unwrap_or(Self::Disconnect),
            _ => Self::Form,
        }
    }
}

#[derive(Copy, Clone)]
struct Limits {
    archive: u64,
    overhead: u64,
}
impl Limits {
    fn whole(self) -> u64 {
        self.archive + self.overhead
    }
}

// Multer drains every ready item in one poll. A bare Hyper stream would not
// bound its read ahead (nor malformed preambles/headers). Feed one fixed
// slice per poll, then yield. Raw bytes minus archive bytes written to spool
// bound unparsed structural data as well as actual envelope overhead.
struct Incoming {
    inner: BodyDataStream,
    held: Bytes,
    yield_next: bool,
    received: u64,
    archive_written: Arc<AtomicU64>,
    limits: Limits,
}
impl Stream for Incoming {
    type Item = Result<Bytes, Ingest>;
    fn poll_next(mut self: Pin<&mut Self>, cx: &mut Context<'_>) -> Poll<Option<Self::Item>> {
        if self.yield_next {
            self.yield_next = false;
            cx.waker().wake_by_ref();
            return Poll::Pending;
        }
        while self.held.is_empty() {
            match futures_util::ready!(Pin::new(&mut self.inner).poll_next(cx)) {
                Some(Ok(buf)) => self.held = buf,
                Some(Err(_)) => return Poll::Ready(Some(Err(Ingest::Disconnect))),
                None => return Poll::Ready(None),
            }
        }
        let size = self.held.len().min(WINDOW);
        let Some(received) = self.received.checked_add(size as u64) else {
            return Poll::Ready(Some(Err(Ingest::Size)));
        };
        let staged = self.archive_written.load(Ordering::Relaxed);
        if received > self.limits.whole()
            || received.saturating_sub(staged) > self.limits.overhead + SKIRT
        {
            return Poll::Ready(Some(Err(Ingest::Size)));
        }
        self.received = received;
        self.yield_next = true;
        Poll::Ready(Some(Ok(self.held.split_to(size))))
    }
}

struct Spool {
    file: tempfile::NamedTempFile,
    digest: Sha256,
    len: u64,
}
async fn disk_work<T: Send + 'static>(
    permits: &Permits,
    job: impl FnOnce() -> io::Result<T> + Send + 'static,
) -> Result<T, Ingest> {
    let permit = permits.clone();
    tokio::task::spawn_blocking(move || {
        // Work owns the spool, not a cloned handle. If the HTTP future has
        // gone away, its task result is destroyed before its permits release.
        let out = job().map_err(Ingest::storage);
        (out, permit)
    })
    .await
    .map_err(|_| Ingest::Storage)?
    .0
}
fn boundary(headers: &HeaderMap, limits: Limits) -> Result<(String, Option<u64>), Ingest> {
    let mut lengths = headers.get_all(header::CONTENT_LENGTH).iter();
    let declared = match lengths.next() {
        None => None,
        Some(v) => {
            let s = v.to_str().map_err(|_| Ingest::Length)?;
            if s.is_empty() || !s.bytes().all(|b| b.is_ascii_digit()) || lengths.next().is_some() {
                return Err(Ingest::Length);
            }
            if s.len() > 20 {
                return Err(Ingest::Size);
            }
            let size = s.parse::<u64>().map_err(|_| Ingest::Size)?;
            if size > limits.whole() {
                return Err(Ingest::Size);
            }
            Some(size)
        }
    };
    let ctype = headers
        .get(header::CONTENT_TYPE)
        .and_then(|v| v.to_str().ok())
        .unwrap_or("");
    if !ctype
        .split(';')
        .next()
        .unwrap_or("")
        .trim()
        .eq_ignore_ascii_case("multipart/form-data")
    {
        return Err(Ingest::ContentType);
    }
    let boundary = multer::parse_boundary(ctype).map_err(Ingest::multipart)?;
    if boundary.is_empty()
        || boundary.len() > 70
        || !boundary.bytes().all(|b| (33..=126).contains(&b))
    {
        return Err(Ingest::Form);
    }
    Ok((boundary, declared))
}

async fn parse(
    lib: Library,
    kind: Kind,
    headers: &HeaderMap,
    body: Body,
    permits: &Permits,
    limits: Limits,
) -> Result<(Value, Spool), Ingest> {
    let (boundary, declared) = boundary(headers, limits)?;
    let file = disk_work(permits, move || lib.web_share_spool()).await?;
    let mut spool = Spool {
        file,
        digest: Sha256::new(),
        len: 0,
    };
    let written = Arc::new(AtomicU64::new(0));
    let mut incoming = Incoming {
        inner: body.into_data_stream(),
        held: Bytes::new(),
        yield_next: false,
        received: 0,
        archive_written: written.clone(),
        limits,
    };
    let allowed = match kind {
        Kind::Background => vec!["file", "client_request_id", "confirm_repeat_sha256"],
        Kind::Sync => vec!["file", "confirm_repeat_sha256"],
    };
    let limit = multer::SizeLimit::new()
        .whole_stream(limits.whole())
        .per_field(PART)
        .for_field("file", limits.archive);
    let constraints = multer::Constraints::new()
        .allowed_fields(allowed)
        .size_limit(limit);
    let mut parts = multer::Multipart::with_constraints(&mut incoming, boundary, constraints);
    let mut fields = json!({});
    let mut archive_seen = false;
    while let Some(mut part) = parts.next_field().await.map_err(Ingest::multipart)? {
        let name = part.name().ok_or(Ingest::Form)?.to_owned();
        if part
            .headers()
            .get_all(header::CONTENT_DISPOSITION)
            .iter()
            .count()
            != 1
        {
            return Err(Ingest::Form);
        }
        if name == "file" {
            if archive_seen {
                return Err(Ingest::Form);
            }
            if part.file_name().is_none_or(|name| {
                !name.to_ascii_lowercase().ends_with(".zip")
                    || name.len() > PART as usize
                    || name.contains('\0')
            }) {
                return Err(Ingest::Name);
            }
            archive_seen = true;
            while let Some(chunk) = part.chunk().await.map_err(Ingest::multipart)? {
                let next = spool
                    .len
                    .checked_add(chunk.len() as u64)
                    .filter(|n| *n <= limits.archive)
                    .ok_or(Ingest::Size)?;
                spool = disk_work(permits, move || {
                    spool.file.write_all(&chunk)?;
                    spool.digest.update(&chunk);
                    spool.len = next;
                    Ok(spool)
                })
                .await?;
                written.store(next, Ordering::Relaxed);
            }
        } else {
            if part.file_name().is_some() || fields.get(&name).is_some() {
                return Err(Ingest::Form);
            }
            let bytes = part.bytes().await.map_err(Ingest::multipart)?;
            let val = std::str::from_utf8(&bytes).map_err(|_| Ingest::Form)?;
            if val.contains('\0') || bytes.len() as u64 > PART {
                return Err(Ingest::Form);
            }
            fields[&name] = val.into();
        }
    }
    drop(parts);
    // A closing multipart marker is not end-of-request. Retain parser errors
    // and count trailing data even if the request length was not announced.
    while incoming.try_next().await?.is_some() {}
    if declared.is_some_and(|n| n != incoming.received) {
        return Err(Ingest::Length);
    }
    if incoming
        .received
        .checked_sub(spool.len)
        .is_none_or(|n| n > limits.overhead)
    {
        return Err(Ingest::Size);
    }
    if !archive_seen || spool.len == 0 {
        return Err(Ingest::Form);
    }
    if matches!(kind, Kind::Background) {
        let id = fields["client_request_id"]
            .as_str()
            .ok_or(Ingest::Identifier)?;
        if !uuid::Uuid::parse_str(id).is_ok_and(|u| u.to_string().eq_ignore_ascii_case(id)) {
            return Err(Ingest::Identifier);
        }
    }
    if fields["confirm_repeat_sha256"] == "" {
        // FastAPI Form(None) treats a submitted empty optional scalar as absent.
        fields
            .as_object_mut()
            .unwrap()
            .shift_remove("confirm_repeat_sha256");
    }
    let spool = disk_work(permits, move || {
        spool.file.as_file().sync_all()?;
        Ok(spool)
    })
    .await?;
    Ok((fields, spool))
}

struct Cancel(Arc<AtomicBool>);
impl Drop for Cancel {
    fn drop(&mut self) {
        self.0.store(true, Ordering::Release);
    }
}

pub(super) async fn receive(
    runtime: Runtime,
    kind: Kind,
    headers: &HeaderMap,
    body: Body,
    permits: (OwnedSemaphorePermit, OwnedSemaphorePermit),
) -> Response {
    let holds = Arc::new(permits);
    let lib = runtime.library().clone();
    let limits = Limits {
        archive: ARCHIVE,
        overhead: OVERHEAD,
    };
    let received = tokio::time::timeout(
        DEADLINE,
        parse(lib.clone(), kind, headers, body, &holds, limits),
    )
    .await;
    let response = match received {
        Err(_) => Ingest::Timeout.respond(),
        Ok(Err(failure)) => failure.respond(),
        Ok(Ok((fields, spool))) => {
            let stop = Cancel(Arc::new(AtomicBool::new(false)));
            let flag = stop.0.clone();
            let permits = holds.clone();
            // This is the single handoff. After it, loss of the HTTP response
            // does not undo import or submit another. The original request ID
            // and archive digest still drive the existing task/repeat receipts.
            let work = tokio::task::spawn_blocking(move || {
                let digest = format!("{:x}", spool.digest.finalize());
                let result = lib.accept_web_share_import(
                    matches!(kind, Kind::Background),
                    fields,
                    spool.file,
                    digest,
                    &flag,
                );
                (result, permits)
            })
            .await;
            match work {
                Ok((Ok(reply), _)) => api_response(reply),
                Ok((Err(failure), _)) => api_response(json_reply(failure.0, *failure.1)),
                Err(_) => api_response(json_reply(
                    500,
                    json!({
                        "detail":"分享包交接结果未确认，请核对原任务及题库，不要重新上传。"
                    }),
                )),
            }
        }
    };
    let (parts, body) = response.into_parts();
    // Hold both slots until the short response is consumed or abandoned.
    Response::from_parts(
        parts,
        Body::from_stream(body.into_data_stream().map(move |chunk| {
            let _keep = &holds;
            chunk
        })),
    )
}

#[cfg(all(test, windows))]
mod tests {
    use super::*;
    use tempfile::tempdir;

    fn form(data: &[u8], fields: &[(&str, &str)], tail: &[u8]) -> Vec<u8> {
        let mut raw = b"--unit-share\r\nContent-Disposition: form-data; name=\"file\"; filename=\"fixture.zip\"\r\n\r\n".to_vec();
        raw.extend_from_slice(data);
        for (name, value) in fields {
            raw.extend(format!("\r\n--unit-share\r\nContent-Disposition: form-data; name=\"{name}\"\r\n\r\n{value}").bytes());
        }
        raw.extend_from_slice(b"\r\n--unit-share--\r\n");
        raw.extend_from_slice(tail);
        raw
    }

    #[tokio::test]
    async fn small_archive_and_envelope_limits_fail_independently_and_cleanup() {
        let temp = tempdir().unwrap();
        let root = temp.path().join("unit-synthetic-library");
        let project = mathbank_storage::native_library::create(&root).unwrap();
        let lib = Library::open_native(project).unwrap();
        let sem = Arc::new(tokio::sync::Semaphore::new(2));
        let permits = Arc::new((
            sem.clone().try_acquire_owned().unwrap(),
            sem.try_acquire_owned().unwrap(),
        ));
        let mut headers = HeaderMap::new();
        headers.insert(
            header::CONTENT_TYPE,
            "multipart/form-data; boundary=unit-share".parse().unwrap(),
        );
        let limits = Limits {
            archive: 128,
            overhead: 1024,
        };
        let id = "5b7c1e94-26ac-48d6-8bd4-71deecfb7448";
        let form_with_id = [("client_request_id", id)];
        let receiving = root.join(".system_generated/native-transfer-receiving");
        for (body, expected) in [
            (form(&[b'x'; 129], &form_with_id, b""), Ingest::Size),
            (form(b"a", &form_with_id, &[b' '; 950]), Ingest::Size),
            (form(b"a", &form_with_id, &[b' '; 1300]), Ingest::Size),
            (
                form(
                    b"a",
                    &[("client_request_id", id), ("client_request_id", id)],
                    b"",
                ),
                Ingest::Form,
            ),
            (form(b"a", &[("other", id)], b""), Ingest::Form),
        ] {
            let got = parse(
                lib.clone(),
                Kind::Background,
                &headers,
                Body::from(body),
                &permits,
                limits,
            )
            .await
            .err()
            .expect("invalid multipart not accepted");
            assert_eq!(
                std::mem::discriminant(&got),
                std::mem::discriminant(&expected)
            );
            assert!(std::fs::read_dir(&receiving).unwrap().next().is_none());
        }
        let (_, spool) = parse(
            lib,
            Kind::Background,
            &headers,
            Body::from(form(b"just staged", &form_with_id, b"")),
            &permits,
            limits,
        )
        .await
        .unwrap();
        assert_eq!(std::fs::read(spool.file.path()).unwrap(), b"just staged");
        drop(spool);
        assert!(std::fs::read_dir(&receiving).unwrap().next().is_none());
    }
}
