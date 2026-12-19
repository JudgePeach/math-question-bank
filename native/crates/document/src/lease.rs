//! A shared lifetime lease blocks deletion. A short exclusive lock serializes
//! manifest access with old DocumentProjectStore instances on the same volume.
use super::DocumentPaths;
use mathbank_core::{files, paths::Project};
use std::{
    fs::File,
    io,
    path::PathBuf,
    time::{Duration, Instant},
};

pub struct ProjectLease {
    _mutex: File,
    _lease: File,
    pub directory: PathBuf,
}
impl ProjectLease {
    pub fn acquire(project: &Project, id: &str, deleting: bool) -> io::Result<Self> {
        if id.len() != 36
            || uuid::Uuid::parse_str(id).is_err()
            || id.bytes().any(|b| b.is_ascii_uppercase())
        {
            return Err(files::invalid());
        }
        let root = DocumentPaths::from(project).projects;
        let locks = root.join(".locks");
        files::descend(project.root(), &locks, false)?;
        let until = Instant::now() + Duration::from_secs(5);
        let take = |extension: &str, shared: bool| -> io::Result<File> {
            let file = files::lock_handle(&locks.join(format!("{id}.{extension}")))?;
            loop {
                let result = if shared {
                    file.try_lock_shared()
                } else {
                    file.try_lock()
                };
                match result {
                    Ok(()) => return Ok(file),
                    Err(std::fs::TryLockError::WouldBlock) if Instant::now() < until => {
                        std::thread::sleep(Duration::from_millis(5));
                    }
                    Err(e) => return Err(e.into()),
                }
            }
        };
        let lease = take("lease", !deleting)?;
        let mutex = take("lock", false)?;
        let directory = root.join(id);
        files::descend(project.root(), &directory, false)?;
        Ok(Self {
            directory,
            _mutex: mutex,
            _lease: lease,
        })
    }
}
