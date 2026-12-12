use mathbank_core::paths::Project;
use std::path::PathBuf;

pub struct Assets {
    pub static_dir: PathBuf,
    pub uploads: PathBuf,
    pub retained: PathBuf,
    pub tiered: PathBuf,
    pub curricula: PathBuf,
}

impl From<&Project> for Assets {
    fn from(project: &Project) -> Self {
        let static_dir = project.root().join("static");
        Self {
            uploads: static_dir.join("uploads"),
            static_dir,
            retained: project.state().join("retained_uploads"),
            tiered: project.state().join("tiered_storage"),
            curricula: project.root().join("mathbank/resources/curriculums"),
        }
    }
}
