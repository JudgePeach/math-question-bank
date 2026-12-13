use crate::Error;
use sha2::{Digest, Sha256};
use std::path::{Path, PathBuf};

#[derive(Clone)]
pub struct Project(PathBuf);

impl Project {
    pub fn open(root: &Path) -> Result<Self, Error> {
        if !root.is_absolute() || !root.is_dir() {
            return Err(Error::InvalidRoot);
        }
        Ok(Self(dunce::canonicalize(root)?))
    }

    pub fn root(&self) -> &Path {
        &self.0
    }

    pub fn instance_id(&self) -> Result<String, Error> {
        let name = self.0.to_str().ok_or(Error::InvalidRoot)?;
        #[cfg(windows)]
        let name = name.to_lowercase();
        Ok(format!("{:x}", Sha256::digest(name.as_bytes())))
    }

    pub fn database(&self) -> PathBuf {
        self.0.join("math_question_bank.db")
    }

    pub fn environment(&self) -> PathBuf {
        self.0.join(".env")
    }

    pub fn state(&self) -> PathBuf {
        self.0.join(".system_generated")
    }

    pub fn data_backup(&self) -> PathBuf {
        self.0.join("data_backup")
    }

    pub fn custom_metadata(&self) -> PathBuf {
        self.data_backup().join("custom_metadata.json")
    }
    pub fn runtime_lock(&self) -> PathBuf {
        self.state().join("runtime.lock")
    }
}
