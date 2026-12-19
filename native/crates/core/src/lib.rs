//! Types shared by the desktop, HTTP and command-line adapters.
pub mod config;
pub mod files;
pub mod fractions;
pub mod paths;

use serde::Serialize;
use std::io;

#[derive(Debug, Clone, Copy, Serialize, PartialEq, Eq, thiserror::Error)]
#[serde(rename_all = "snake_case")]
pub enum Error {
    #[error("an absolute project root is required")]
    InvalidRoot,
    #[error("invalid or linked runtime path")]
    InvalidPath,
    #[error("runtime lock already held")]
    Busy,
    #[error("cannot read configuration")]
    Config,
    #[error("database validation or migration failed")]
    Database,
    #[error("invalid host")]
    Host,
    #[error("invalid port")]
    Port,
    #[error("file operation failed (OS code {0:?})")]
    File(Option<i32>),
}

impl From<io::Error> for Error {
    fn from(error: io::Error) -> Self {
        Self::File(error.raw_os_error())
    }
}

#[derive(Debug, Serialize)]
#[serde(tag = "event", rename_all = "snake_case")]
pub enum Event {
    ConfigurationLoaded { fallback_count: usize },
    LockAcquired,
    LockReleased,
    Failed { reason: Error },
}

impl Event {
    /// The event schema deliberately has no free-text fields.
    pub fn write(&self, mut sink: impl io::Write) -> io::Result<()> {
        serde_json::to_writer(&mut sink, self)?;
        sink.write_all(b"\n")
    }
}
