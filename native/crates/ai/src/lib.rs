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
