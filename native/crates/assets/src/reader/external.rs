use super::{linked, open_file, Assets, File, PathBuf, Value};
use rusqlite::{Connection, OpenFlags, OptionalExtension};
use sha2::{Digest, Sha256};
use std::{
    io::{self, Seek},
    path::{Component, Path},
};

#[cfg(unix)]
pub(crate) fn identity(dir: &Path) -> Option<String> {
    use std::os::unix::fs::MetadataExt;
    let m = dir.symlink_metadata().ok()?;
    (m.is_dir() && !linked(&m)).then(|| format!("{}:{}", m.dev(), m.ino()))
}

#[cfg(not(unix))]
pub(crate) fn identity(_: &Path) -> Option<String> {
    None
}

#[cfg(not(target_os = "macos"))]
pub(crate) fn mount(_: &str) -> Option<PathBuf> {
    None
}

#[cfg(target_os = "macos")]
pub(crate) fn mount(uuid: &str) -> Option<PathBuf> {
    use std::os::unix::fs::MetadataExt;
    use std::process::{Command, Stdio};
    use std::time::{Duration, Instant};
    let mut child = Command::new("/usr/sbin/diskutil")
        .args(["info", "-plist", uuid])
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .spawn()
        .ok()?;
    let start = Instant::now();
    while child.try_wait().ok()?.is_none() {
        if start.elapsed() > Duration::from_secs(5) {
            let _ = child.kill();
            let _ = child.wait();
            return None;
        }
        std::thread::sleep(Duration::from_millis(20));
    }
    let output = child.wait_with_output().ok()?;
    if !output.status.success() {
        return None;
    }
    let info = plist::Value::from_reader(std::io::Cursor::new(output.stdout)).ok()?;
    let info = info.as_dictionary()?;
    if !info
        .get("VolumeUUID")?
        .as_string()?
        .eq_ignore_ascii_case(uuid)
    {
        return None;
    }
    let root = PathBuf::from(info.get("MountPoint")?.as_string()?);
    if !root.is_absolute() || root.parent()?.metadata().ok()?.dev() == root.metadata().ok()?.dev() {
        return None;
    }
    Some(root)
}

pub(crate) fn read(assets: &Assets, path: &Path) -> Result<Option<File>, ()> {
    lookup(assets, path, identity, mount, false).map(|v| v.map(|(file, _)| file))
}

pub(crate) fn for_library(assets: &Assets, path: &Path) -> Result<Option<(File, String)>, ()> {
    lookup(assets, path, identity, mount, true)
}

fn lookup(
    assets: &Assets,
    path: &Path,
    identify: impl Fn(&Path) -> Option<String>,
    volume: impl Fn(&str) -> Option<PathBuf>,
    retained: bool,
) -> Result<Option<(File, String)>, ()> {
    let config = assets.tiered.join("config.json");
    if path.parent() != Some(&assets.uploads) || !config.try_exists().map_err(|_| ())? {
        return Ok(None);
    }
    let index = assets.tiered.join("catalog.sqlite");
    for parent in [assets.tiered.parent().ok_or(())?, assets.tiered.as_path()] {
        if linked(&parent.symlink_metadata().map_err(|_| ())?) {
            return Err(());
        }
    }
    let config: Value =
        serde_json::from_reader(open_file(config).map_err(|_| ())?).map_err(|_| ())?;
    if config["enabled"] != true {
        return Ok(None);
    }
    let uuid = config["volume_uuid"].as_str().ok_or(())?;
    if uuid.len() != 36
        || !uuid.bytes().enumerate().all(|(n, b)| {
            if [8, 13, 18, 23].contains(&n) {
                b == b'-'
            } else {
                b.is_ascii_hexdigit()
            }
        })
    {
        return Err(());
    }
    let key = format!(
        "static/uploads/{}",
        path.file_name().and_then(|s| s.to_str()).ok_or(())?
    );
    let meta = index.symlink_metadata().map_err(|_| ())?;
    if linked(&meta) || !meta.is_file() {
        return Err(());
    }
    let db =
        Connection::open_with_flags(index, OpenFlags::SQLITE_OPEN_READ_ONLY).map_err(|_| ())?;
    db.execute_batch("PRAGMA query_only=ON; BEGIN")
        .map_err(|_| ())?;
    if db
        .query_row("SELECT value FROM meta WHERE key='schema'", [], |r| {
            r.get::<_, String>(0)
        })
        .as_deref()
        != Ok("1")
    {
        return Err(());
    }
    let row = db
        .query_row(
            "SELECT parent,sha256,size FROM entries WHERE path=? AND (state='backed' OR (? AND state='retained'))",
            rusqlite::params![key,retained],
            |r| {
                Ok((
                    r.get::<_, String>(0)?,
                    r.get::<_, String>(1)?,
                    r.get::<_, i64>(2)?,
                ))
            },
        )
        .optional()
        .map_err(|_| ())?;
    drop(db);
    let Some((parent, sha, size)) = row else {
        return Ok(None);
    };
    if identify(&assets.uploads).as_ref() != Some(&parent) {
        return Ok(None);
    }
    if sha.len() != 64
        || !sha
            .bytes()
            .all(|b| b.is_ascii_hexdigit() && !b.is_ascii_uppercase())
    {
        return Err(());
    }
    let mut object = volume(uuid).ok_or(())?;
    if !object.is_absolute() || linked(&object.symlink_metadata().map_err(|_| ())?) {
        return Err(());
    }
    let dir = config["directory"].as_str().unwrap_or("业务资料/MathBank");
    if dir.is_empty() {
        return Err(());
    }
    let relative = Path::new(dir).join("objects").join(&sha[..2]).join(&sha);
    for step in relative.components() {
        let Component::Normal(name) = step else {
            return Err(());
        };
        object.push(name);
        if linked(&object.symlink_metadata().map_err(|_| ())?) {
            return Err(());
        }
    }
    let mut file = open_file(object).map_err(|_| ())?;
    if file.metadata().map_err(|_| ())?.len() != u64::try_from(size).map_err(|_| ())? {
        return Err(());
    }
    let mut hash = Sha256::new();
    io::copy(&mut file, &mut hash).map_err(|_| ())?;
    if format!("{:x}", hash.finalize()) != sha
        || identify(&assets.uploads).as_ref() != Some(&parent)
    {
        return Err(());
    }
    file.rewind().map_err(|_| ())?;
    Ok(Some((file, sha)))
}

#[test]
fn verified_external_object_is_never_hydrated_or_taken_from_retention() {
    use std::{fs, io::Read};
    let tmp = tempfile::tempdir().unwrap();
    let assets = Assets::from(&crate::Project::open(tmp.path()).unwrap());
    fs::create_dir_all(&assets.uploads).unwrap();
    fs::create_dir_all(&assets.tiered).unwrap();
    let path = assets.uploads.join("a.png");
    let volume = tmp.path().join("volume");
    let digest = format!("{:x}", Sha256::digest(b"example"));
    let file = volume.join("bank/objects").join(&digest[..2]).join(&digest);
    fs::create_dir_all(file.parent().unwrap()).unwrap();
    fs::write(&file, b"example").unwrap();
    fs::write(assets.tiered.join("config.json"),r#"{"enabled":true,"volume_uuid":"12345678-1234-1234-1234-123456789012","directory":"bank"}"#).unwrap();
    let index = assets.tiered.join("catalog.sqlite");
    let db = Connection::open(&index).unwrap();
    db.execute_batch(
        "CREATE TABLE meta(key TEXT,value TEXT);INSERT INTO meta VALUES('schema','1');
        CREATE TABLE entries(path TEXT,parent TEXT,sha256 TEXT,size INTEGER,state TEXT)",
    )
    .unwrap();
    db.execute(
        "INSERT INTO entries VALUES('static/uploads/a.png','original',?,7,'backed')",
        [digest],
    )
    .unwrap();
    let before = fs::read(&index).unwrap();
    let read = |name: &str, present: bool| {
        lookup(
            &assets,
            &path,
            |_| Some(name.to_owned()),
            |_| present.then(|| volume.clone()),
            false,
        )
    };
    assert!(read("replaced", true).unwrap().is_none());
    assert!(read("original", false).is_err());
    let mut content = String::new();
    read("original", true)
        .unwrap()
        .unwrap()
        .0
        .read_to_string(&mut content)
        .unwrap();
    assert_eq!(content, "example");
    fs::write(&file, b"changed").unwrap();
    assert!(read("original", true).is_err());
    assert_eq!(before, fs::read(&index).unwrap());
    db.execute("UPDATE entries SET state='retained'", [])
        .unwrap();
    assert!(read("original", true).unwrap().is_none());
    fs::write(&file, b"example").unwrap();
    let (mut f, expected) = lookup(
        &assets,
        &path,
        |_| Some("original".to_owned()),
        |_| Some(volume.clone()),
        true,
    )
    .unwrap()
    .unwrap();
    fs::write(&file, b"changed").unwrap();
    assert!(crate::tiered::copy(&mut f, &path, &expected, 7).is_err());
    assert!(!path.exists());
}
