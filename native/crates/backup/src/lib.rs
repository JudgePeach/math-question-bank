use mathbank_core::paths::Project;
use std::path::PathBuf;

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
