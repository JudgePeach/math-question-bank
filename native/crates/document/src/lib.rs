use mathbank_core::paths::Project;
pub mod lease;
use std::{path::PathBuf, time::Duration};

pub const SOURCE_RENDER: Duration = Duration::from_secs(300);

pub struct DocumentPaths {
    pub tasks: PathBuf,
    pub projects: PathBuf,
    pub received: PathBuf,
}

impl From<&Project> for DocumentPaths {
    fn from(project: &Project) -> Self {
        let root = project.state();
        Self {
            tasks: root.join("document_tasks"),
            projects: root.join("document_projects"),
            received: root.join("received_documents"),
        }
    }
}
pub mod imports;
pub mod pdf;
pub mod word;
