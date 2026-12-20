//! Offline maintenance for a stopped, locked trial library. A mounted volume
//! must be identified again before a cached file is eligible for eviction.
use super::{
    reader::{component, external},
    Assets,
};
use mathbank_core::files;
use rusqlite::{params, Connection, OpenFlags, OptionalExtension, TransactionBehavior};
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::{
    fs::{self, File},
    io::{self, Read, Seek, Write},
    path::{Path, PathBuf},
    time::{Duration, SystemTime},
};
use uuid::Uuid;

#[derive(Debug, thiserror::Error)]
pub enum Failure {
    #[error("外置资料目录、索引或内容校验失败，未完成操作")]
    Invalid,
    #[error("无法确认外置磁盘 UUID 及挂载点，请连接原磁盘")]
    Offline,
    #[error("资料文件读写失败，请检查剩余空间和权限")]
    File(#[from] io::Error),
    #[error("资料索引无法使用")]
    Index(#[from] rusqlite::Error),
}
type Result<T> = std::result::Result<T, Failure>;
fn ensure(ok: bool) -> Result<()> {
    if ok {
        Ok(())
    } else {
        Err(Failure::Invalid)
    }
}
fn seconds() -> f64 {
    SystemTime::now()
        .duration_since(SystemTime::UNIX_EPOCH)
        .unwrap_or_default()
        .as_secs_f64()
}
fn hash(f: &mut File) -> Result<String> {
    f.rewind()?;
    let mut digest = Sha256::new();
    io::copy(f, &mut digest)?;
    f.rewind()?;
    Ok(format!("{:x}", digest.finalize()))
}
fn verified(path: &Path, digest: &str, size: u64) -> Result<File> {
    let mut f = files::open(path)?;
    ensure(f.metadata()?.len() == size && hash(&mut f)? == digest)?;
    Ok(f)
}
pub(crate) fn copy(src: &mut File, dest: &Path, digest: &str, size: u64) -> Result<()> {
    src.rewind()?;
    publish(dest, digest, size, |writer| io::copy(src, writer))
}
fn publish(
    dest: &Path,
    digest: &str,
    size: u64,
    write: impl FnOnce(&mut File) -> io::Result<u64>,
) -> Result<()> {
    let parent = dest.parent().ok_or(Failure::Invalid)?;
    files::directory(parent)?;
    if dest.try_exists()? {
        verified(dest, digest, size)?;
        return Ok(());
    }
    let mut tmp = tempfile::NamedTempFile::new_in(parent)?;
    ensure(write(tmp.as_file_mut())? == size && hash(tmp.as_file_mut())? == digest)?;
    tmp.as_file().sync_all()?;
    tmp.persist_noclobber(dest).map_err(|e| e.error)?;
    files::sync_directory(parent)?;
    Ok(())
}
fn local_root(a: &Assets) -> Result<&Path> {
    a.static_dir.parent().ok_or(Failure::Invalid)
}
fn key(a: &Assets, p: &Path) -> Result<String> {
    let relative = p
        .strip_prefix(local_root(a)?)
        .map_err(|_| Failure::Invalid)?;
    let path = relative
        .to_str()
        .ok_or(Failure::Invalid)?
        .replace('\\', "/");
    let parts = path.split('/').collect::<Vec<_>>();
    let ok = match parts.as_slice() {
        ["static", "uploads", name] => {
            component(name)
                && name.rsplit_once('.').is_some_and(|(_, ext)| {
                    matches!(
                        ext.to_ascii_lowercase().as_str(),
                        "jpg" | "jpeg" | "gif" | "webp" | "png"
                    )
                })
        }
        [".system_generated", "document_projects", id, "source.bin"] => {
            Uuid::parse_str(id).is_ok_and(|u| u.to_string() == *id)
        }
        [".system_generated", "document_tasks", file] => {
            file.strip_suffix(".source").is_some_and(|s| {
                (1..=100).contains(&s.len())
                    && s.bytes()
                        .all(|b| b.is_ascii_alphanumeric() || b"-_".contains(&b))
            })
        }
        [".system_generated", "received_documents", name] => name
            .rsplit_once('.')
            .is_some_and(|(h, e)| matches!(e, "pdf" | "docx" | "tex") && digest_key(h)),
        _ => false,
    };
    ensure(ok)?;
    Ok(path)
}
fn digest_key(h: &str) -> bool {
    h.len() == 64
        && h.bytes()
            .all(|b| b.is_ascii_hexdigit() && !b.is_ascii_uppercase())
}
fn candidates(a: &Assets) -> Result<Vec<(String, PathBuf)>> {
    let root = local_root(a)?;
    let mut result = Vec::new();
    for name in [
        "static/uploads",
        ".system_generated/document_projects",
        ".system_generated/document_tasks",
        ".system_generated/received_documents",
    ] {
        let base = root.join(name);
        if !base.try_exists()? {
            continue;
        }
        files::descend(root, &base, false)?;
        for entry in fs::read_dir(&base)? {
            let mut path = entry?.path();
            if name.ends_with("document_projects") {
                path.push("source.bin");
            }
            let Ok(k) = key(a, &path) else { continue };
            files::descend(root, path.parent().ok_or(Failure::Invalid)?, false)?;
            if !path.try_exists()? {
                continue;
            }
            files::open(&path)?;
            result.push((k, path));
        }
    }
    Ok(result)
}
fn config(a: &Assets) -> Result<Value> {
    files::descend(local_root(a)?, &a.tiered, false)?;
    let data: Value = serde_json::from_slice(&files::read(&a.tiered.join("config.json"), 65536)?)
        .map_err(|_| Failure::Invalid)?;
    ensure(data["enabled"] == true)?;
    let uuid = data["volume_uuid"].as_str().ok_or(Failure::Invalid)?;
    ensure(uuid.len() == 36 && Uuid::parse_str(uuid).is_ok())?;
    Ok(data)
}
fn index(a: &Assets, check: bool) -> Result<Connection> {
    let path = a.tiered.join("catalog.sqlite");
    files::open(&path)?;
    for file in [
        "catalog.sqlite-journal",
        "catalog.sqlite-wal",
        "catalog.sqlite-shm",
    ] {
        let path = a.tiered.join(file);
        if path.symlink_metadata().is_ok() {
            files::open(&path)?;
        }
    }
    let db = Connection::open_with_flags(
        path,
        OpenFlags::SQLITE_OPEN_READ_WRITE | OpenFlags::SQLITE_OPEN_NOFOLLOW,
    )?;
    db.busy_timeout(Duration::from_secs(10))?;
    db.execute_batch("PRAGMA trusted_schema=OFF;PRAGMA synchronous=FULL;")?;
    ensure(
        db.query_row("SELECT value FROM meta WHERE key='schema'", [], |r| {
            r.get::<_, String>(0)
        })? == "1",
    )?;
    if check {
        ensure(db.query_row("PRAGMA quick_check", [], |r| r.get::<_, String>(0))? == "ok")?;
    }
    Ok(db)
}

/// Report only what can be verified without creating files or running a
/// maintenance job. Windows may read a saved catalog; it cannot resolve a Mac
/// volume. A live/unfinished SQLite journal isn't interpreted as a snapshot.
pub fn status(a: &Assets) -> Value {
    observed_status(a, &Mac)
}

fn observed_status(a: &Assets, disk: &impl Disk) -> Value {
    let disabled = |configured| json!({"enabled":false,"configured":configured,"error":null});
    let damaged = || json!({"enabled":false,"configured":true,"error":"TieredStorageError"});
    let read = (|| {
        files::descend(local_root(a)?, &a.tiered, false)?;
        files::read(&a.tiered.join("config.json"), 64 << 10).map_err(Failure::from)
    })();
    let data = match read {
        Ok(data) => data,
        Err(Failure::File(e)) if e.kind() == io::ErrorKind::NotFound => return disabled(false),
        Err(_) => return damaged(),
    };
    let Ok(config) = serde_json::from_slice::<Value>(&data) else {
        return damaged();
    };
    match config.get("enabled") {
        None if config.is_object() => return disabled(true),
        Some(Value::Bool(false)) => return disabled(true),
        Some(Value::Bool(true)) => {}
        _ => return damaged(),
    }
    if !config["volume_uuid"]
        .as_str()
        .is_some_and(|s| s.len() == 36 && Uuid::parse_str(s).is_ok())
    {
        return damaged();
    }
    if config.get("directory").is_some_and(|dir| {
        dir.as_str().is_none_or(|s| {
            s.contains(['\\', ':', '\0'])
                || s.split('/').any(|part| matches!(part, "" | "." | ".."))
        })
    }) {
        return damaged();
    }
    let grace = match config.get("cache_seconds") {
        None => 3600,
        Some(v) => {
            let Some(grace) = v.as_i64().or_else(|| v.as_str()?.parse::<i64>().ok()) else {
                return damaged();
            };
            grace.max(60)
        }
    };
    let counts = match observed_catalog(&a.tiered) {
        Ok(counts) => counts,
        Err(_) => return damaged(),
    };
    let connected = Volume::open(disk, &config).is_ok();
    json!({"enabled":true,"external_connected":connected,"catalog_counts":counts,
        "last_error":null,"cache_seconds":grace,"automatic_eviction":false})
}

fn observed_catalog(dir: &Path) -> Result<Value> {
    for suffix in ["-wal", "-shm", "-journal"] {
        match fs::symlink_metadata(dir.join(format!("catalog.sqlite{suffix}"))) {
            Err(e) if e.kind() == io::ErrorKind::NotFound => {}
            _ => return Err(Failure::Invalid),
        }
    }
    let path = dir.join("catalog.sqlite");
    let mut file = files::open(&path)?;
    ensure(file.metadata()?.len() <= 32 << 20)?;
    let mut header = [0; 20];
    file.read_exact(&mut header)?;
    ensure(&header[..16] == b"SQLite format 3\0" && header[18..] == [1, 1])?;
    // Escaping the locally chosen path keeps URI query syntax out of file names.
    let path = path.to_str().ok_or(Failure::Invalid)?.replace('\\', "/");
    let mut uri = String::from("file:");
    if !path.starts_with('/') {
        uri.push('/');
    }
    for b in path.bytes() {
        if b.is_ascii_alphanumeric() || b"/:._-~".contains(&b) {
            uri.push(char::from(b));
        } else {
            use std::fmt::Write as _;
            write!(&mut uri, "%{b:02X}").map_err(|_| Failure::Invalid)?;
        }
    }
    uri.push_str("?mode=ro&immutable=1");
    let db = Connection::open_with_flags(
        uri,
        OpenFlags::SQLITE_OPEN_READ_ONLY
            | OpenFlags::SQLITE_OPEN_URI
            | OpenFlags::SQLITE_OPEN_NOFOLLOW,
    )?;
    db.execute_batch("PRAGMA trusted_schema=OFF;PRAGMA query_only=ON;")?;
    ensure(
        db.query_row("SELECT value FROM meta WHERE key='schema'", [], |row| {
            row.get::<_, String>(0)
        })? == "1",
    )?;
    let mut statement = db.prepare("SELECT state,count(*) FROM entries GROUP BY state LIMIT 5")?;
    let mut rows = statement.query([])?;
    let mut result = serde_json::Map::new();
    while let Some(row) = rows.next()? {
        let state: String = row.get(0)?;
        ensure(matches!(
            state.as_str(),
            "excluded" | "backed" | "retained" | "retired"
        ))?;
        let count = u64::try_from(row.get::<_, i64>(1)?).map_err(|_| Failure::Invalid)?;
        result.insert(state, count.into());
    }
    Ok(Value::Object(result))
}
pub(crate) fn touch(a: &Assets, path: &Path) -> Result<()> {
    if !a.tiered.join("config.json").try_exists()? {
        return Ok(());
    }
    config(a)?;
    let k = key(a, path)?;
    let parent =
        external::identity(path.parent().ok_or(Failure::Invalid)?).ok_or(Failure::Offline)?;
    let mut f = files::open(path)?;
    let c = index(a, false)?;
    let row=c.query_row("SELECT sha256 FROM entries WHERE path=? AND parent=? AND state IN ('backed','retained')",
        params![k,parent],|r|r.get::<_,String>(0)).optional()?;
    if let Some(h) = row {
        ensure(hash(&mut f)? == h)?;
        c.execute(
            "UPDATE entries SET touched=?,state='backed' WHERE path=? AND parent=? AND sha256=?",
            params![seconds(), k, parent, h],
        )?;
    }
    Ok(())
}

trait Disk {
    fn mount(&self, uuid: &str) -> Option<PathBuf>;
    fn identity(&self, path: &Path) -> Option<String>;
}
struct Mac;
impl Disk for Mac {
    fn mount(&self, uuid: &str) -> Option<PathBuf> {
        external::mount(uuid)
    }
    fn identity(&self, path: &Path) -> Option<String> {
        external::identity(path)
    }
}
struct Volume<'a, D> {
    disk: &'a D,
    uuid: String,
    mount: PathBuf,
    identity: String,
    base: PathBuf,
}
impl<'a, D: Disk> Volume<'a, D> {
    fn open(disk: &'a D, settings: &Value) -> Result<Self> {
        let uuid = settings["volume_uuid"]
            .as_str()
            .ok_or(Failure::Invalid)?
            .to_owned();
        ensure(uuid.len() == 36 && Uuid::parse_str(&uuid).is_ok())?;
        let mount = disk.mount(&uuid).ok_or(Failure::Offline)?;
        ensure(mount.is_absolute())?;
        files::directory(&mount)?;
        let identity = disk.identity(&mount).ok_or(Failure::Offline)?;
        let dir = settings["directory"]
            .as_str()
            .unwrap_or("业务资料/MathBank");
        ensure(
            !dir.contains(['\\', ':', '\0'])
                && dir.split('/').all(|s| !matches!(s, "" | "." | "..")),
        )?;
        let base = mount.join(dir);
        Ok(Self {
            disk,
            uuid,
            mount,
            identity,
            base,
        })
    }
    fn check(&self, probe: bool) -> Result<()> {
        if self.disk.identity(&self.mount).as_ref() != Some(&self.identity)
            || (probe && self.disk.mount(&self.uuid).as_ref() != Some(&self.mount))
        {
            return Err(Failure::Offline);
        }
        Ok(())
    }
    fn directory(&self, dir: &Path, create: bool) -> Result<()> {
        self.check(false)?;
        files::descend(&self.mount, dir, create)?;
        self.check(false)
    }
    fn object(&self, checksum: &str, create: bool) -> Result<PathBuf> {
        ensure(digest_key(checksum))?;
        let parent = self.base.join("objects").join(&checksum[..2]);
        self.directory(&parent, create)?;
        Ok(parent.join(checksum))
    }
    fn receipt(&self, token: &str, body: &Value) -> Result<()> {
        ensure(token.len() == 32 && token.bytes().all(|b| b.is_ascii_hexdigit()))?;
        let dir = self.base.join("receipts");
        self.directory(&dir, true)?;
        let path = dir.join(format!("{token}.json"));
        if path.try_exists()? {
            let existing: Value = serde_json::from_slice(&files::read(&path, 65536)?)
                .map_err(|_| Failure::Invalid)?;
            ensure(existing == *body)?;
        } else {
            files::atomic(&path, body.to_string().as_bytes(), false)?;
        }
        self.check(false)
    }
}
fn identity(disk: &impl Disk, path: &Path) -> Result<String> {
    disk.identity(path.parent().ok_or(Failure::Invalid)?)
        .ok_or(Failure::Invalid)
}
fn audit(a: &Assets, action: &str, key: &str, sha: &str) -> Result<()> {
    let mut file = files::lock_handle(&a.tiered.join("audit.jsonl"))?;
    file.seek(io::SeekFrom::End(0))?;
    writeln!(
        file,
        "{}",
        json!({"time":seconds(),"action":action,"path":key,"sha256":sha})
    )?;
    file.sync_all()?;
    Ok(())
}
fn initialize(a: &Assets, disk: &impl Disk, uuid: &str) -> Result<Value> {
    let settings = json!({"enabled":true,"volume_uuid":uuid,"directory":"业务资料/MathBank","cache_seconds":3600,"stage_seconds":120});
    let volume = Volume::open(disk, &settings)?;
    volume.check(true)?;
    files::descend(local_root(a)?, &a.tiered, true)?;
    let path = a.tiered.join("catalog.sqlite");
    let cfg = a.tiered.join("config.json");
    ensure(!path.try_exists()? && !cfg.try_exists()?)?;
    let tmp = tempfile::NamedTempFile::new_in(&a.tiered)?;
    let mut db = Connection::open(tmp.path())?;
    let tx = db.transaction()?;
    tx.execute_batch("CREATE TABLE meta(key TEXT PRIMARY KEY,value TEXT NOT NULL);
        INSERT INTO meta VALUES('schema','1');
        CREATE TABLE entries(path TEXT PRIMARY KEY,parent TEXT NOT NULL,sha256 TEXT,size INTEGER,state TEXT NOT NULL,touched REAL,verified REAL,fingerprint TEXT);
        CREATE TABLE pending_receipts(id TEXT PRIMARY KEY,payload TEXT NOT NULL);")?;
    let mut excluded = 0;
    for (key, path) in candidates(a)? {
        tx.execute(
            "INSERT INTO entries VALUES(?,?,NULL,NULL,'excluded',0,0,NULL)",
            params![key, identity(disk, &path)?],
        )?;
        excluded += 1;
    }
    tx.commit()?;
    drop(db);
    tmp.as_file().sync_all()?;
    tmp.persist_noclobber(path).map_err(|e| e.error)?;
    files::atomic(&cfg, settings.to_string().as_bytes(), false)?;
    Ok(json!({"excluded":excluded}))
}
pub fn retain_cold(assets: &Assets, path: &Path) -> Result<bool> {
    retain_external(assets, path, &Mac)
}
fn retain_external(a: &Assets, path: &Path, disk: &impl Disk) -> Result<bool> {
    if path.try_exists()? {
        return Ok(false);
    }
    config(a)?;
    let k = key(a, path)?;
    let owner = identity(disk, path)?;
    let mut db = index(a, false)?;
    let tx = db.transaction_with_behavior(TransactionBehavior::Immediate)?;
    if path.try_exists()?
        || tx.execute(
            "UPDATE entries SET state='retained' WHERE path=? AND parent=? AND state='backed'",
            params![k, owner],
        )? == 0
    {
        return Ok(false);
    }
    let payload = json!({"schema":1,"action":"retained","path":k,"time":seconds()});
    tx.execute(
        "INSERT INTO pending_receipts(id,payload) VALUES(?,?)",
        params![Uuid::new_v4().simple().to_string(), payload.to_string()],
    )?;
    tx.commit()?;
    audit(a, "retained_external", &k, "")?;
    Ok(true)
}
fn flush(db: &Connection, vol: &Volume<'_, impl Disk>) -> Result<()> {
    let mut stmt = db.prepare("SELECT id,payload FROM pending_receipts")?;
    let items = stmt
        .query_map([], |r| Ok((r.get::<_, String>(0)?, r.get::<_, String>(1)?)))?
        .collect::<rusqlite::Result<Vec<_>>>()?;
    for (id, data) in items {
        let v: Value = serde_json::from_str(&data).map_err(|_| Failure::Invalid)?;
        vol.receipt(&id, &v)?;
        db.execute("DELETE FROM pending_receipts WHERE id=?", [id])?;
    }
    Ok(())
}

fn snapshot(path: &Path) -> Result<(u64, SystemTime, String)> {
    let m = files::open(path)?.metadata()?;
    #[cfg(unix)]
    let id = {
        use std::os::unix::fs::MetadataExt;
        format!("{}:{}:{}:{}", m.dev(), m.ino(), m.ctime(), m.ctime_nsec())
    };
    #[cfg(not(unix))]
    let id = format!("{:?}", m.created().ok());
    Ok((m.len(), m.modified()?, id))
}
fn cycle(a: &Assets, disk: &impl Disk, evict: bool, now: f64) -> Result<Value> {
    let settings = config(a)?;
    let volume = Volume::open(disk, &settings)?;
    let mut db = index(a, true)?;
    flush(&db, &volume)?;
    let grace = settings["cache_seconds"].as_u64().unwrap_or(3600).max(60) as f64;
    let stage = settings["stage_seconds"].as_u64().unwrap_or(120) as f64;
    let mut backed = 0;
    let mut evicted = 0;
    for (k, path) in candidates(a)? {
        let parent = identity(disk, &path)?;
        let row = db
            .query_row(
                "SELECT parent,sha256,state,touched FROM entries WHERE path=?",
                [&k],
                |r| {
                    Ok((
                        r.get::<_, String>(0)?,
                        r.get::<_, Option<String>>(1)?,
                        r.get::<_, String>(2)?,
                        r.get::<_, f64>(3)?,
                    ))
                },
            )
            .optional()?;
        if let Some((owner, _, state, _)) = &row {
            if state == "excluded" {
                continue;
            }
            if owner != &parent {
                db.execute(
                    "UPDATE entries SET parent=?,state='excluded' WHERE path=?",
                    params![parent, k],
                )?;
                continue;
            }
            ensure(matches!(state.as_str(), "retained" | "backed"))?;
        }
        let before = snapshot(&path)?;
        if now
            - before
                .1
                .duration_since(SystemTime::UNIX_EPOCH)
                .unwrap_or_default()
                .as_secs_f64()
            < stage
        {
            continue;
        }
        let mut src = files::open(&path)?;
        let sha = hash(&mut src)?;
        ensure(before == snapshot(&path)?)?;
        let object = volume.object(&sha, true)?;
        copy(&mut src, &object, &sha, before.0)?;
        drop(src);
        volume.check(true)?;
        ensure(before == snapshot(&path)? && identity(disk, &path)? == parent)?;
        let touched = match row {
            Some((_, Some(h), state, t)) if h == sha && state == "backed" => t,
            _ => now,
        };
        let token = Uuid::new_v4().simple().to_string();
        volume.receipt(&token,&json!({"schema":1,"action":"backed","time":now,"path":k,"sha256":sha,"bytes":before.0}))?;
        // A refreshed lease always wins, including reads by the compatible service.
        db.execute("INSERT INTO entries(path,parent,sha256,size,state,touched,verified,fingerprint)
            VALUES(?,?,?,?,'backed',?,?,NULL) ON CONFLICT(path) DO UPDATE SET
            sha256=excluded.sha256,size=excluded.size,state='backed',touched=max(entries.touched,excluded.touched),
            verified=excluded.verified,fingerprint=NULL WHERE entries.parent=excluded.parent AND entries.state!='excluded'",
            params![k,parent,sha,i64::try_from(before.0).map_err(|_|Failure::Invalid)?,touched,now])?;
        audit(a, "external_verified", &k, &sha)?;
        backed += 1;
        if evict && now - touched >= grace {
            volume.check(true)?;
            verified(&volume.object(&sha, false)?, &sha, before.0)?;
            verified(&path, &sha, before.0)?;
            let tx = db.transaction_with_behavior(TransactionBehavior::Immediate)?;
            let eligible = tx.query_row(
                "SELECT EXISTS(SELECT 1 FROM entries WHERE path=? AND parent=? AND sha256=?
                AND state='backed' AND touched<=?)",
                params![k, parent, sha, now - grace],
                |r| r.get::<_, bool>(0),
            )?;
            if eligible && identity(disk, &path)? == parent && before == snapshot(&path)? {
                volume.check(false)?;
                fs::remove_file(&path)?;
                files::sync_directory(path.parent().ok_or(Failure::Invalid)?)?;
                evicted += 1;
                audit(a, "cache_evicted", &k, &sha)?;
            }
            tx.commit()?;
        }
    }
    Ok(json!({"backed":backed,"evicted":evicted}))
}
fn restore(a: &Assets, disk: &impl Disk, disable: bool) -> Result<Value> {
    let mut settings = config(a)?;
    let volume = Volume::open(disk, &settings)?;
    let db = index(a, true)?;
    flush(&db, &volume)?;
    let mut stmt = db.prepare(
        "SELECT path,parent,sha256,size FROM entries WHERE state IN ('backed','retained')",
    )?;
    let entries = stmt
        .query_map([], |r| {
            Ok((
                r.get::<_, String>(0)?,
                r.get::<_, String>(1)?,
                r.get::<_, String>(2)?,
                u64::try_from(r.get::<_, i64>(3)?).map_err(|_| rusqlite::Error::InvalidQuery)?,
            ))
        })?
        .collect::<rusqlite::Result<Vec<_>>>()?;
    let root = local_root(a)?;
    let mut restored = 0;
    for (k, parent, digest, size) in &entries {
        let path = root.join(k);
        ensure(key(a, &path)? == *k)?;
        files::descend(root, path.parent().ok_or(Failure::Invalid)?, false)?;
        ensure(identity(disk, &path)? == *parent)?;
        if !path.try_exists()? {
            let mut src = verified(&volume.object(digest, false)?, digest, *size)?;
            volume.check(true)?;
            copy(&mut src, &path, digest, *size)?;
            audit(a, "cache_restored", k, digest)?;
            restored += 1;
        }
        verified(&path, digest, *size)?;
        db.execute(
            "UPDATE entries SET state='backed',touched=? WHERE path=? AND parent=? AND sha256=?",
            params![seconds(), k, parent, digest],
        )?;
    }
    if disable {
        for (k, parent, digest, size) in &entries {
            let path = root.join(k);
            ensure(identity(disk, &path)? == *parent)?;
            verified(&path, digest, *size)?;
        }
        ensure(
            db.query_row(
                "SELECT count(*) FROM entries WHERE state!='excluded'",
                [],
                |r| r.get::<_, i64>(0),
            )? == entries.len() as i64,
        )?;
        settings["enabled"] = false.into();
        files::atomic(
            &a.tiered.join("config.json"),
            settings.to_string().as_bytes(),
            true,
        )?;
    }
    Ok(json!({"restored":restored,"verified":entries.len(),"disabled":disable}))
}

pub enum Action<'a> {
    Initialize(&'a str),
    Verify,
    Evict,
    Restore,
    Disable,
}
/// Caller owns the library's exclusive runtime lock. Never infer a disk from its label.
pub fn maintain(assets: &Assets, action: Action<'_>) -> Result<Value> {
    match action {
        Action::Initialize(uuid) => initialize(assets, &Mac, uuid),
        Action::Verify => cycle(assets, &Mac, false, seconds()),
        Action::Evict => cycle(assets, &Mac, true, seconds()),
        Action::Restore => restore(assets, &Mac, false),
        Action::Disable => restore(assets, &Mac, true),
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::cell::Cell;
    const VOLUME: &str = "12345678-1234-1234-1234-123456789012";
    struct Fixture {
        root: PathBuf,
        online: Cell<bool>,
        replacement: Cell<bool>,
        calls: Cell<i64>,
    }
    impl Disk for Fixture {
        fn mount(&self, uuid: &str) -> Option<PathBuf> {
            self.calls.set(self.calls.get() - 1);
            (uuid == VOLUME && self.online.get() && self.calls.get() != 0)
                .then(|| self.root.clone())
        }
        fn identity(&self, path: &Path) -> Option<String> {
            if !path.is_dir() {
                return None;
            }
            Some(if self.replacement.get() && path.ends_with("uploads") {
                "other".into()
            } else {
                "original".into()
            })
        }
    }
    fn setup() -> (tempfile::TempDir, Assets, Fixture) {
        let dir = tempfile::tempdir().unwrap();
        let a = Assets::from(&super::super::Project::open(dir.path()).unwrap());
        let disk = Fixture {
            root: dir.path().join("mount"),
            online: Cell::new(true),
            replacement: Cell::new(false),
            calls: Cell::new(-1),
        };
        fs::create_dir(&disk.root).unwrap();
        fs::create_dir_all(&a.uploads).unwrap();
        fs::write(a.uploads.join("old.png"), b"original").unwrap();
        assert_eq!(initialize(&a, &disk, VOLUME).unwrap()["excluded"], 1);
        assert!(initialize(&a, &disk, VOLUME).is_err());
        (dir, a, disk)
    }
    #[test]
    fn status_reads_only_a_complete_snapshot_and_never_creates_catalog_files() {
        let (_dir, a, disk) = setup();
        let config = a.tiered.join("config.json");
        let catalog = a.tiered.join("catalog.sqlite");
        let snapshot = fs::read(&catalog).unwrap();
        assert_eq!(
            observed_status(&a, &disk),
            json!({"enabled":true,"external_connected":true,"catalog_counts":{"excluded":1},
                "last_error":null,"cache_seconds":3600,"automatic_eviction":false})
        );
        disk.online.set(false);
        assert_eq!(observed_status(&a, &disk)["external_connected"], false);
        assert_eq!(fs::read(&catalog).unwrap(), snapshot);
        for suffix in ["-wal", "-shm", "-journal"] {
            assert!(!a.tiered.join(format!("catalog.sqlite{suffix}")).exists());
        }
        let journal = a.tiered.join("catalog.sqlite-wal");
        fs::write(&journal, b"unchanged").unwrap();
        assert_eq!(observed_status(&a, &disk)["error"], "TieredStorageError");
        assert_eq!(fs::read(&journal).unwrap(), b"unchanged");
        assert_eq!(fs::read(&catalog).unwrap(), snapshot);
        fs::write(&config, r#"{"enabled":false}"#).unwrap();
        assert_eq!(
            observed_status(&a, &disk),
            json!({"enabled":false,"configured":true,"error":null})
        );
        fs::remove_file(config).unwrap();
        assert_eq!(
            observed_status(&a, &disk),
            json!({"enabled":false,"configured":false,"error":null})
        );
    }
    #[test]
    fn excluded_baseline_and_cold_files_survive_disconnect_and_disable() {
        let (_dir, a, disk) = setup();
        let now = seconds() + 180.;
        let live = a.uploads.join("new.png");
        fs::write(&live, b"body").unwrap();
        let project = local_root(&a)
            .unwrap()
            .join(".system_generated/document_projects")
            .join(VOLUME);
        fs::create_dir_all(&project).unwrap();
        let source = project.join("source.bin");
        fs::write(&source, b"source").unwrap();
        assert_eq!(
            cycle(&a, &disk, true, now).unwrap(),
            json!({"backed":2,"evicted":0})
        );
        disk.online.set(false);
        assert!(cycle(&a, &disk, true, now + 4000.).is_err());
        assert!(live.exists() && source.exists());
        disk.online.set(true);
        assert_eq!(cycle(&a, &disk, true, now + 4000.).unwrap()["evicted"], 2);
        assert!(a.uploads.join("old.png").exists());
        assert!(!live.exists() && !source.exists());
        disk.online.set(false);
        assert!(retain_external(&a, &live, &disk).unwrap());
        assert!(!retain_external(&a, &live, &disk).unwrap());
        assert_eq!(
            index(&a, true)
                .unwrap()
                .query_row("SELECT count(*) FROM pending_receipts", [], |r| r
                    .get::<_, i64>(0))
                .unwrap(),
            1
        );
        assert!(restore(&a, &disk, true).is_err());
        assert!(config(&a).is_ok());
        disk.online.set(true);
        disk.replacement.set(true);
        assert!(restore(&a, &disk, true).is_err());
        assert!(!live.exists());
        disk.replacement.set(false);
        restore(&a, &disk, false).unwrap();
        assert_eq!(
            index(&a, true)
                .unwrap()
                .query_row("SELECT count(*) FROM pending_receipts", [], |r| r
                    .get::<_, i64>(0))
                .unwrap(),
            0
        );
        assert_eq!(fs::read(&live).unwrap(), b"body");
        assert_eq!(fs::read(&source).unwrap(), b"source");
        fs::write(&live, b"conflict").unwrap();
        assert!(restore(&a, &disk, true).is_err());
        assert_eq!(fs::read(&live).unwrap(), b"conflict");
        assert!(config(&a).is_ok());
        fs::write(&live, b"body").unwrap();
        assert_eq!(restore(&a, &disk, true).unwrap()["verified"], 2);
        assert!(config(&a).is_err());
    }
    #[test]
    fn no_space_mid_copy_leaves_no_published_file() {
        let dir = tempfile::tempdir().unwrap();
        let target = dir.path().join("object");
        let result = publish(&target, "", 30, |file| {
            file.write_all(b"partial")?;
            Err(io::ErrorKind::StorageFull.into())
        });
        assert!(matches!(result,Err(Failure::File(e)) if e.kind()==io::ErrorKind::StorageFull));
        assert!(!target.exists());
        assert_eq!(fs::read_dir(dir.path()).unwrap().count(), 0);
    }
    #[test]
    fn failed_publication_never_authorizes_cache_removal() {
        let (_dir, a, disk) = setup();
        let now = seconds() + 180.;
        let live = a.uploads.join("new.png");
        fs::write(&live, b"body").unwrap();
        disk.calls.set(2);
        assert!(cycle(&a, &disk, true, now).is_err());
        assert!(live.exists());
        let settings = config(&a).unwrap();
        let vol = Volume::open(&disk, &settings).unwrap();
        let object = vol
            .object(&format!("{:x}", Sha256::digest(b"body")), false)
            .unwrap();
        fs::write(&object, b"oops").unwrap();
        assert!(cycle(&a, &disk, true, now + 4000.).is_err());
        assert_eq!(fs::read(&live).unwrap(), b"body");
        fs::remove_file(a.tiered.join("catalog.sqlite")).unwrap();
        assert!(cycle(&a, &disk, true, now).is_err());
        assert!(!a.tiered.join("catalog.sqlite").exists());
    }
}
