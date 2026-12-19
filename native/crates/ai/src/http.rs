//! Exactly one request. In particular, disable reqwest's automatic transport
//! retries and redirects, not just the application retry loop.
use crate::{
    provider::Provider,
    wire::{ordinary, Answer, Events, MAX_BYTES},
    Error,
};
use serde_json::Value;
use std::{
    sync::atomic::{AtomicBool, Ordering},
    time::Duration,
};
pub async fn send(
    provider: &Provider,
    payload: &Value,
    timeout: Duration,
    stop: &AtomicBool,
    mut emit: impl FnMut(&str, &str),
) -> Result<Answer, Error> {
    if stop.load(Ordering::Acquire) {
        return Err(Error::Cancelled);
    }
    let client = reqwest::Client::builder()
        .retry(reqwest::retry::never())
        .redirect(reqwest::redirect::Policy::none())
        .no_proxy()
        .build()
        .map_err(|_| Error::Config)?;
    let fetch = async {
        let mut res = client
            .post(provider.endpoint.clone())
            .bearer_auth(&provider.key)
            .json(payload)
            .timeout(timeout)
            .send()
            .await
            .map_err(|e| {
                if e.is_timeout() {
                    Error::Timeout
                } else {
                    Error::Unknown
                }
            })?;
        if !res.status().is_success() {
            return Err(Error::Http(res.status().as_u16()));
        }
        if res.content_length().is_some_and(|v| v > MAX_BYTES as u64) {
            return Err(Error::Size);
        }
        let is_sse = res
            .headers()
            .get("content-type")
            .and_then(|v| v.to_str().ok())
            .and_then(|s| s.split(';').next())
            .is_some_and(|s| s.trim().eq_ignore_ascii_case("text/event-stream"));
        let mut events = Events::new(provider.protocol);
        let mut ordinary_bytes = vec![];
        while let Some(chunk) = res.chunk().await.map_err(|e| {
            if e.is_timeout() {
                Error::Timeout
            } else {
                Error::Unknown
            }
        })? {
            if is_sse {
                events.push(&chunk, &mut emit)?;
                if events.done {
                    break;
                }
            } else {
                if ordinary_bytes.len().saturating_add(chunk.len()) > MAX_BYTES {
                    return Err(Error::Size);
                }
                ordinary_bytes.extend(chunk)
            }
        }
        if is_sse {
            events.finish(&mut emit)
        } else {
            let a = ordinary(provider.protocol, &ordinary_bytes)?;
            emit(&a.text, &a.reasoning);
            Ok(a)
        }
    };
    let cancel = async {
        while !stop.load(Ordering::Acquire) {
            tokio::time::sleep(Duration::from_millis(25)).await
        }
    };
    tokio::select! {biased; _=cancel=>Err(Error::Cancelled), _=tokio::time::sleep(timeout)=>Err(Error::Timeout), answer=fetch=>answer}
}
