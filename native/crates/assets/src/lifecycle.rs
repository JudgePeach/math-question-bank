//! The retention store lives outside the web tree. Never overwrite an upload.
use super::{reader, Assets};
use mathbank_core::files;
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::{
    fs::{self, File},
    io::{self, Seek},
    path::{Path, PathBuf},
    time::SystemTime,
};

fn digest(file: &mut File) -> io::Result<String> {
    let mut sha = Sha256::new();
    io::copy(file, &mut sha)?;
    file.rewind()?;
    Ok(format!("{:x}", sha.finalize()))
}
fn transfer(from: &Path, to: &Path) -> io::Result<()> {
    fs::hard_link(from, to)?;
    files::sync_directory(to.parent().ok_or_else(files::invalid)?)?;
    fs::remove_file(from)?;
    files::sync_directory(from.parent().ok_or_else(files::invalid)?)
}
struct Retention {
    live: PathBuf,
    stored: PathBuf,
    metadata: PathBuf,
    url: String,
    relative: String,
}
impl Retention {
    fn paths(assets: &Assets, reference: &str, create: bool) -> io::Result<Self> {
        let (live, url, _) = reader::resolve(assets, reference).ok_or_else(files::invalid)?;
        let relative = url
            .strip_prefix("/static/uploads/")
            .ok_or_else(files::invalid)?
            .to_string();
        let stored = assets.retained.join("files").join(&relative);
        let metadata = assets
            .retained
            .join("metadata")
            .join(format!("{relative}.json"));
        let anchor = assets.static_dir.parent().ok_or_else(files::invalid)?;
        for path in [&stored, &metadata] {
            files::descend(anchor, path.parent().ok_or_else(files::invalid)?, create)?
        }
        Ok(Self {
            live,
            stored,
            metadata,
            url,
            relative,
        })
    }
    fn verified(&self) -> io::Result<File> {
        let mut f = files::open(&self.stored)?;
        let meta: Value = serde_json::from_slice(&files::read(&self.metadata, 16384)?)?;
        if meta["schema_version"] != 1
            || meta["relative_path"] != self.relative
            || meta["original_url"] != self.url
            || meta["size"] != f.metadata()?.len()
            || meta["sha256"] != digest(&mut f)?
        {
            return Err(files::invalid());
        }
        Ok(f)
    }
}
/// Call only under the library lifecycle lock, after checking all live references.
pub fn quarantine(assets: &Assets, reference: &str, reason: &str) -> io::Result<()> {
    let entry = Retention::paths(assets, reference, true)?;
    let mut source = files::open(&entry.live)?;
    let sha = digest(&mut source)?;
    let size = source.metadata()?.len();
    let already = entry.stored.try_exists()?;
    if already && digest(&mut files::open(&entry.stored)?)? != sha {
        return Err(io::ErrorKind::AlreadyExists.into());
    }
    let info = json!({"schema_version":1,"relative_path":entry.relative,"original_url":entry.url,
        "size":size,"sha256":sha,"reason":reason.chars().take(256).collect::<String>(),
        "retained_at":SystemTime::now().duration_since(SystemTime::UNIX_EPOCH).unwrap_or_default().as_secs_f64()});
    files::atomic(&entry.metadata, &serde_json::to_vec(&info)?, true)?;
    drop(source);
    if already {
        fs::remove_file(entry.live)
    } else {
        transfer(&entry.live, &entry.stored)
    }
}

pub fn restore(assets: &Assets, reference: &str) -> io::Result<()> {
    let entry = Retention::paths(assets, reference, false)?;
    let verified = entry.verified()?;
    let parent = entry.live.parent().ok_or_else(files::invalid)?;
    files::descend(
        assets.static_dir.parent().ok_or_else(files::invalid)?,
        parent,
        true,
    )?;
    transfer(&entry.stored, &entry.live)?;
    let _ = verified.set_modified(SystemTime::now());
    Ok(())
}

/// Read a referenced asset for an export without changing the cache or the retained copy.
pub fn export_file(assets: &Assets, reference: &str) -> io::Result<File> {
    let (path, _, _) = reader::resolve(assets, reference).ok_or_else(files::invalid)?;
    match files::open(&path) {
        Err(e) if e.kind() == io::ErrorKind::NotFound => {
            if let Some((f, _)) = reader::external::for_library(assets, &path)
                .map_err(|_| io::ErrorKind::NotConnected)?
            {
                return Ok(f);
            }
            Retention::paths(assets, reference, false)?.verified()
        }
        other => other,
    }
}

pub fn serve(assets: &Assets, url: &str, limit: u64) -> io::Result<(&'static str, Vec<u8>)> {
    let (path, canonical, format) = reader::resolve(assets, url).ok_or_else(files::invalid)?;
    if url != canonical {
        return Err(files::invalid());
    }
    if !path.try_exists()? {
        if let Some((mut source, sha)) =
            reader::external::for_library(assets, &path).map_err(|_| io::ErrorKind::NotConnected)?
        {
            if source.metadata()?.len() > limit {
                return Err(files::invalid());
            }
            let size = source.metadata()?.len();
            super::tiered::copy(&mut source, &path, &sha, size).map_err(io::Error::other)?;
        } else {
            restore(assets, url)?;
        }
    }
    let bytes = files::read(&path, limit)?;
    // A present local file remains usable if the secondary catalog is unavailable.
    let _ = super::tiered::touch(assets, &path);
    if image::guess_format(&bytes).ok() != Some(format) {
        return Err(files::invalid());
    }
    Ok((format.to_mime_type(), bytes))
}

#[test]
fn upload_batch_retention_and_recovery() {
    use mathbank_core::{config::Policy, paths::Project};
    let tmp = tempfile::tempdir().unwrap();
    let assets = Assets::from(&Project::open(tmp.path()).unwrap());
    let policy = Policy::resolve(&Default::default());
    let mut raw = io::Cursor::new(Vec::new());
    image::RgbaImage::new(20, 24)
        .write_to(&mut raw, image::ImageFormat::Png)
        .unwrap();
    let mut raw = raw.into_inner();
    raw.extend_from_slice(b"remove-this-suffix");
    let save = |files: &[(String, Vec<u8>)]| super::upload::save(&assets, &policy, files, false);
    assert!(save(&[("a".into(), raw.clone()), ("b".into(), vec![0])]).is_err());
    assert!(save(&[("a".into(), raw.clone()), ("A".into(), raw.clone())]).is_err());
    assert_eq!(fs::read_dir(&assets.uploads).unwrap().count(), 0);
    let url = &save(&[("试图.jpg".into(), raw)]).unwrap()[0].1;
    assert!(url.ends_with(".png"));
    let original = serve(&assets, url, 1 << 20).unwrap().1;
    assert!(!original.ends_with(b"remove-this-suffix"));
    let entry = Retention::paths(&assets, url, true).unwrap();
    quarantine(&assets, url, "test").unwrap();
    assert!(!entry.live.exists());
    assert!(export_file(&assets, url).is_ok());
    assert!(!entry.live.exists());
    assert_eq!(serve(&assets, url, 1 << 20).unwrap().1, original);
    quarantine(&assets, url, "test").unwrap();
    fs::write(&entry.stored, b"changed").unwrap();
    assert!(restore(&assets, url).is_err());
    assert!(!entry.live.exists());
}
