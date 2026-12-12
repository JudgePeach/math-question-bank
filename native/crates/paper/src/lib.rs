use mathbank_core::paths::Project;
use std::{path::PathBuf, time::Duration};

pub const TIKZ_COMPILE: Duration = Duration::from_secs(120);
pub const LATEX_EXPORT: Duration = Duration::from_secs(300);
pub const WORD_CONVERSION: Duration = Duration::from_secs(300);
pub const RUNTIME_DOWNLOAD: Duration = Duration::from_secs(120);
pub const RUNTIME_PROBE: Duration = Duration::from_secs(30);

pub fn templates(project: &Project) -> PathBuf {
    project.root().join("templates")
}

pub fn preflights(project: &Project) -> PathBuf {
    project.state().join("export_preflights")
}
