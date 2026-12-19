use mathbank_core::files;
use mathbank_core::paths::Project;
use serde_json::Value;
use std::io;
use std::path::PathBuf;
pub mod credits;
pub mod derived;
pub mod full;
pub mod share;

#[derive(Debug, thiserror::Error)]
pub enum Failure {
    #[error("备份内容、路径或清单不一致")]
    Invalid,
    #[error("引用图片缺失")]
    Missing,
    #[error("无法打开或写入归档")]
    File(#[from] io::Error),
    #[error("ZIP 格式无效")]
    Zip(#[from] zip::result::ZipError),
    #[error("JSON 格式无效")]
    Json(#[from] serde_json::Error),
    #[error("SQLite 快照无效")]
    Database(#[from] rusqlite::Error),
}
pub type Result<T> = std::result::Result<T, Failure>;
fn ensure(ok: bool) -> Result<()> {
    if ok {
        Ok(())
    } else {
        Err(Failure::Invalid)
    }
}

pub const BACKUP_VERSIONS: &[u8] = &[1, 2, 3];
pub const SHARE_VERSION: u8 = 1;

pub struct BackupPaths {
    pub base: PathBuf,
    pub snapshots: PathBuf,
    pub pre_restore: PathBuf,
    pub schema_snapshots: PathBuf,
    pub local_sources: PathBuf,
}

impl From<&Project> for BackupPaths {
    fn from(project: &Project) -> Self {
        let base = project.root().join("data_backup");
        Self {
            snapshots: base.join("snapshots"),
            pre_restore: base.join("pre_restore"),
            schema_snapshots: base.join("schema_snapshots"),
            local_sources: project.state().join("content_sources.local.json"),
            base,
        }
    }
}
