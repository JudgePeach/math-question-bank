use mathbank_core::config::Policy;
use std::time::Duration;

pub enum RequestKind {
    Ordinary,
    Document,
}

impl RequestKind {
    pub fn timeout(&self, policy: &Policy) -> Duration {
        Duration::from_secs(
            match self {
                Self::Ordinary => policy.request_seconds,
                Self::Document => policy.document_seconds,
            }
            .into(),
        )
    }
}

pub mod http;
pub mod prompt;
pub mod provider;
pub mod wire;
#[derive(Debug, thiserror::Error)]
pub enum Error {
    #[error("模型或接口配置无效")]
    Config,
    #[error("未配置所选服务商的 API Key")]
    Credential,
    #[error("接口返回 HTTP {0}；未重试")]
    Http(u16),
    #[error("请求结果未知；不会重新发送")]
    Unknown,
    #[error("请求已超时，服务商可能已处理；未重试")]
    Timeout,
    #[error("响应未完整完成或格式无效；未重试")]
    Incomplete,
    #[error("服务商拒绝请求；未重试")]
    Refused,
    #[error("响应超过读取上限；未重试")]
    Size,
    #[error("已取消本地等待；已发送的请求仍可能计费")]
    Cancelled,
}

pub mod figures;
pub mod geometry;
