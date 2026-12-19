//! POST sharing archive download. This is already behind the web origin,
//! local-token and bounded-request gates; desktop IPC still has its own limit.
use super::{download, error};
use crate::library::Library;
use axum::{
    body::Bytes,
    http::{header, HeaderMap},
    response::Response,
};
use serde_json::Value;
use std::sync::{
    atomic::{AtomicBool, Ordering},
    Arc,
};
use tokio::sync::{OwnedSemaphorePermit, Semaphore};

static SYNC_EXPORT: Semaphore = Semaphore::const_new(1);
struct StopOnDrop(Arc<AtomicBool>);
impl Drop for StopOnDrop {
    fn drop(&mut self) {
        self.0.store(true, Ordering::Release);
    }
}

pub(super) async fn respond(
    library: Library,
    headers: &HeaderMap,
    body: Bytes,
    permit: OwnedSemaphorePermit,
) -> Response {
    if headers.get(header::CONTENT_TYPE).is_some_and(|value| {
        let t = value
            .to_str()
            .unwrap_or_default()
            .split(';')
            .next()
            .unwrap_or_default()
            .trim();
        !t.eq_ignore_ascii_case("application/json")
            && !t
                .to_ascii_lowercase()
                .strip_prefix("application/")
                .is_some_and(|s| s.ends_with("+json"))
    }) {
        return error(422, "题库分享导出请求须为 JSON 对象。");
    }
    let Ok(input) = serde_json::from_slice::<Value>(&body) else {
        return error(422, "题库分享导出请求须为有效 JSON。");
    };
    let Ok(slot) = SYNC_EXPORT.try_acquire() else {
        return error(503, "已有同步分享正在处理，请稍后重试。");
    };
    let cancel = Arc::new(AtomicBool::new(false));
    let _stop = StopOnDrop(Arc::clone(&cancel));
    let worker = tokio::task::spawn_blocking(move || {
        let result = library.open_http_sync_export(&input, &cancel)?;
        Ok::<_, crate::library::Problem>((result, permit, slot))
    })
    .await;
    let (result, permit, slot) = match worker {
        Ok(Ok(result)) => result,
        Ok(Err(problem)) => {
            return error(
                problem.0,
                problem.1["detail"]
                    .as_str()
                    .unwrap_or("题库分享包生成失败。"),
            );
        }
        Err(_) => return error(500, "题库分享包生成失败，请检查图片文件和本地存储空间。"),
    };
    let date = chrono::Utc::now().format("%Y%m%dT%H%M%SZ");
    download::stream_zip(
        result.file,
        result.len,
        format!("MathBank-{}questions-{date}.zip", result.count),
        result.sha256,
        headers,
        (permit, slot),
    )
    .await
}
