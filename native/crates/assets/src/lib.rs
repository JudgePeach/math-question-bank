use mathbank_core::paths::Project;
use sha2::{Digest, Sha256};
use std::path::PathBuf;
pub mod lifecycle;
pub mod promotion;
pub mod reader;
pub mod tiered;
pub mod upload;

/// Input is a tightly packed RGBA buffer after applying EXIF orientation.
pub fn pixel_signature(width: u32, height: u32, rgba: &[u8]) -> Option<String> {
    let len = (width as usize)
        .checked_mul(height as usize)?
        .checked_mul(4)?;
    if len == 0 || len != rgba.len() {
        return None;
    }
    let mut hash = Sha256::new();
    hash.update(format!("{width}x{height}:RGBA:"));
    hash.update(rgba);
    Some(format!("{:x}", hash.finalize()))
}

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
