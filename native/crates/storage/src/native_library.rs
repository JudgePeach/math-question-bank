//! Only created-for-native and previously marked isolated labs can be opened.
use mathbank_core::{files, paths::Project, Error};
use std::{fs, path::Path};

const MARKER: &str = ".mathbank-native-library";
const NATIVE: &[u8] = b"mathbank-native-library-v1\n";
const P5: &[u8] = b"7522ac3aa20f3cfe58eec81697a5934f3568fe8a";

fn exists(path: &Path) -> Result<bool, Error> {
    match path.symlink_metadata() {
        Ok(_) => Ok(true),
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => Ok(false),
        Err(e) => Err(e.into()),
    }
}

pub fn create(root: &Path) -> Result<Project, Error> {
    if !root.is_absolute() || root.file_name().is_none() {
        return Err(Error::InvalidRoot);
    }
    // Never claim, initialize, or overwrite an existing directory.
    let parent = root.parent().ok_or(Error::InvalidRoot)?;
    files::directory(parent)?;
    let builder = fs::DirBuilder::new();
    #[cfg(unix)]
    let builder = {
        use std::os::unix::fs::DirBuilderExt;
        let mut builder = builder;
        builder.mode(0o700);
        builder
    };
    builder.create(root)?;
    let project = Project::open(root)?;
    files::atomic(&project.root().join(MARKER), NATIVE, false)?;
    Ok(project)
}

pub fn is_p5(project: &Project) -> bool {
    let root = project.root();
    root.file_name()
        .and_then(|s| s.to_str())
        .is_some_and(|s| s.starts_with("p5-"))
        && root
            .parent()
            .is_some_and(|p| p.ends_with(".system_generated/native-validation"))
        && files::read(&root.join(".mathbank-lab"), P5.len() as u64).is_ok_and(|bytes| bytes == P5)
}

pub fn verify(project: &Project) -> Result<(), Error> {
    let root = project.root();
    files::directory(root)?;
    if !is_p5(project)
        && !files::read(&root.join(MARKER), NATIVE.len() as u64).is_ok_and(|bytes| bytes == NATIVE)
    {
        return Err(Error::InvalidPath);
    }
    for relative in ["main.py", "mathbank", "venv", ".venv"] {
        // A frozen, already isolated P5 copy may contain source. Never execute it.
        if !is_p5(project) && exists(&root.join(relative))? {
            return Err(Error::InvalidPath);
        }
    }
    for relative in [
        "static",
        "static/uploads",
        "data_backup",
        ".system_generated",
        ".system_generated/webview",
    ] {
        let target = root.join(relative);
        if exists(&target)? {
            files::descend(root, &target, false)?;
        }
    }
    for path in [project.environment(), project.custom_metadata()] {
        if exists(&path)? {
            files::open(&path)?;
        }
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn creation_never_adopts_an_existing_library() {
        let temp = tempfile::tempdir().unwrap();
        let original = temp.path().join("existing");
        fs::create_dir(&original).unwrap();
        fs::write(original.join("math_question_bank.db"), b"keep").unwrap();
        assert!(create(&original).is_err());
        assert!(verify(&Project::open(&original).unwrap()).is_err());
        assert_eq!(
            fs::read(original.join("math_question_bank.db")).unwrap(),
            b"keep"
        );
        assert!(!original.join(".system_generated").exists());
        let candidate = temp.path().join("new");
        let project = create(&candidate).unwrap();
        verify(&project).unwrap();
        let moved = temp.path().join("moved");
        fs::rename(candidate, &moved).unwrap();
        verify(&Project::open(&moved).unwrap()).unwrap();
    }
}
