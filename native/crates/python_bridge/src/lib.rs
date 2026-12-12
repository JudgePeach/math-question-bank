//! Coordination with the original single-writer process. No database handles.
use mathbank_core::{paths::Project, Error};
use mathbank_storage::RuntimeLock;

#[cfg(feature = "extension")]
mod duplicates;

pub fn fixture_lock(project: &Project) -> Result<RuntimeLock, Error> {
    if project.database().try_exists()? || !project.root().join(".native-lock-fixture").is_file() {
        return Err(Error::InvalidPath);
    }
    RuntimeLock::acquire(project)
}

#[test]
fn existing_bank_is_never_used_for_a_probe() {
    let dir = tempfile::tempdir().unwrap();
    let project = Project::open(dir.path()).unwrap();
    assert_eq!(fixture_lock(&project).unwrap_err(), Error::InvalidPath);
    std::fs::write(dir.path().join(".native-lock-fixture"), []).unwrap();
    std::fs::write(project.database(), b"untouched").unwrap();
    assert_eq!(fixture_lock(&project).unwrap_err(), Error::InvalidPath);
    assert!(!project.state().exists());
}
