//! Full backups v1–v3. Publish and restore only after verifying a SQLite snapshot.
//! A restore always creates a separate directory and never replaces a live library.
use super::*;
use mathbank_assets::{lifecycle, Assets};
use mathbank_storage::{migration, schema};
use rusqlite::{Connection, OpenFlags};
use serde_json::json;
use sha2::{Digest, Sha256};
use std::{
    collections::{BTreeSet, HashSet},
    fs::{self, File},
    io::{Read, Seek, SeekFrom, Write},
    path::Path,
    sync::LazyLock,
};
use zip::{write::SimpleFileOptions, ZipArchive, ZipWriter};

const DATABASE: &str = "database/math_question_bank.db";
const METADATA: &str = "metadata/custom_metadata.json";
const MANIFEST: &str = "manifest.json";
const MAX_BYTES: u64 = 10 << 30;
const MAX_MANIFEST: u64 = 8 << 20;
const MAX_FILES: usize = 100_000;
const TABLES: &[(&str, i64)] = &[
    ("questions", 0),
    ("question_curriculums", 0),
    ("papers", 0),
    ("paper_questions", 0),
    ("question_fingerprints", 6),
    ("question_sub_knowledge", 11),
    ("knowledge_points", 12),
    ("knowledge_point_curriculums", 12),
    ("question_knowledge_points", 12),
    ("question_source_labels", 13),
    ("question_references", 13),
    ("document_import_receipts", 14),
    ("library_import_receipts", 16),
];

fn upload_name(reference: &str) -> Result<String> {
    let path = reference
        .trim()
        .strip_prefix("/static/uploads/")
        .ok_or(Failure::Invalid)?;
    ensure(
        path.len() <= 4088
            && path
                .split('/')
                .all(|p| p != "tmp" && mathbank_assets::reader::component(p)),
    )?;
    let ext = path
        .rsplit_once('.')
        .ok_or(Failure::Invalid)?
        .1
        .to_ascii_lowercase();
    ensure(matches!(
        ext.as_str(),
        "jpg" | "png" | "webp" | "gif" | "jpeg"
    ))?;
    Ok(format!("uploads/{path}"))
}
fn references(c: &Connection, structured: bool) -> Result<BTreeSet<String>> {
    static URL: LazyLock<regex::Regex> = LazyLock::new(|| {
        regex::Regex::new(r"/static/uploads/[A-Za-z0-9][A-Za-z0-9_./-]*").unwrap()
    });
    let mut columns = c.prepare("PRAGMA table_info(questions)")?;
    let present = columns
        .query_map([], |row| row.get::<_, String>(1))?
        .collect::<rusqlite::Result<HashSet<_>>>()?;
    let keys = [
        "image_paths",
        "content",
        "answer_markdown",
        "review",
        "content_tikz_assets",
        "answer_tikz_assets",
        "tikz_reference_image_path",
    ];
    let select = keys
        .iter()
        .map(|k| if present.contains(*k) { *k } else { "NULL" })
        .collect::<Vec<_>>()
        .join(",");
    let mut stmt = c.prepare(&format!("SELECT {select} FROM questions"))?;
    let mut rows = stmt.query([])?;
    let mut refs = BTreeSet::new();
    while let Some(row) = rows.next()? {
        let get = |i: usize| -> Result<&str> {
            if matches!(row.get_ref(i)?, rusqlite::types::ValueRef::Null) {
                Ok("")
            } else {
                row.get_ref(i)?.as_str().map_err(|_| Failure::Invalid)
            }
        };
        let list = |i| -> Result<Vec<Value>> {
            match get(i)? {
                "" => Ok(vec![]),
                s => Ok(serde_json::from_str(s)?),
            }
        };
        for path in list(0)? {
            refs.insert(upload_name(path.as_str().ok_or(Failure::Invalid)?)?);
        }
        for idx in [1, 2] {
            for cap in URL.find_iter(get(idx)?) {
                refs.insert(upload_name(cap.as_str())?);
            }
        }
        if get(3)?.contains("static/uploads/") {
            for (path, roles) in mathbank_search::details::image_roles(&json!({"review":get(3)?})) {
                if roles.iter().any(|r| r == "review") {
                    refs.insert(upload_name(&path)?);
                }
            }
        }
        if structured {
            if !get(6)?.is_empty() {
                refs.insert(upload_name(get(6)?)?);
            }
            for idx in [4, 5] {
                for item in list(idx)? {
                    ensure(item.is_object())?;
                    for key in ["image_path", "reference_image_path"] {
                        if !item[key].is_null() && item[key] != "" {
                            refs.insert(upload_name(item[key].as_str().ok_or(Failure::Invalid)?)?);
                        }
                    }
                }
            }
        }
    }
    Ok(refs)
}

fn inspect_database(path: &Path, structured: bool) -> Result<(Value, BTreeSet<String>)> {
    let c = Connection::open_with_flags(
        path,
        OpenFlags::SQLITE_OPEN_READ_ONLY | OpenFlags::SQLITE_OPEN_NOFOLLOW,
    )?;
    c.execute_batch("PRAGMA trusted_schema=OFF; PRAGMA query_only=ON; BEGIN;")?;
    let version = c.pragma_query_value(None, "user_version", |r| r.get::<_, i64>(0))?;
    ensure((0..=16).contains(&version))?;
    if version == 16 {
        schema::audit(&c)?
    } else {
        ensure(c.query_row("PRAGMA integrity_check", [], |r| r.get::<_, String>(0))? == "ok")?;
        ensure(
            c.prepare("PRAGMA foreign_key_check")?
                .query([])?
                .next()?
                .is_none(),
        )?;
    }
    let mut counts = json!({});
    for &(table, first) in TABLES {
        if version >= first {
            ensure(
                c.query_row(
                    "SELECT count(*) FROM sqlite_schema WHERE type='table' AND name=?",
                    [table],
                    |r| r.get::<_, i64>(0),
                )? == 1,
            )?;
            counts[table] = c
                .query_row(&format!("SELECT count(*) FROM {table}"), [], |r| {
                    r.get::<_, i64>(0)
                })?
                .into();
        }
    }
    let paths = references(&c, structured)?;
    Ok((
        json!({"schema_version":version,"row_counts":counts,"referenced_upload_count":paths.len(),
        "referenced_uploads":paths,"structured_upload_references":structured}),
        paths,
    ))
}

pub(crate) fn transfer(mut from: impl Read, mut to: impl Write, bound: u64) -> Result<Value> {
    let mut count = 0u64;
    let mut hash = Sha256::new();
    let mut buf = [0u8; 64 * 1024];
    loop {
        let n = from.read(&mut buf)?;
        if n == 0 {
            break;
        }
        count += n as u64;
        ensure(count <= bound)?;
        hash.update(&buf[..n]);
        to.write_all(&buf[..n])?;
    }
    Ok(json!({"size":count,"sha256":format!("{:x}",hash.finalize())}))
}
fn insert(
    archive: &mut ZipWriter<&mut File>,
    manifest: &mut Value,
    name: &str,
    reader: impl Read,
    remaining: &mut u64,
) -> Result<()> {
    archive.start_file(
        name,
        SimpleFileOptions::default()
            .unix_permissions(0o600)
            .large_file(*remaining > u32::MAX.into()),
    )?;
    let info = transfer(reader, archive, *remaining)?;
    *remaining -= info["size"].as_u64().ok_or(Failure::Invalid)?;
    manifest["files"][name] = info;
    Ok(())
}

pub fn create(project: &Project, destination: &Path, allow_missing: bool) -> Result<Value> {
    let parent = destination.parent().ok_or(Failure::Invalid)?;
    files::directory(parent)?;
    let assets = Assets::from(project);
    if assets.uploads.try_exists()? {
        ensure(!fs::canonicalize(parent)?.starts_with(fs::canonicalize(&assets.uploads)?))?;
    }
    files::open(&project.database())?;
    ensure(!destination.try_exists()? && destination.extension().is_some_and(|s| s == "zip"))?;
    let db = mathbank_storage::readonly::ReadOnlyDatabase::open(project.database())
        .map_err(|_| Failure::Invalid)?;
    let tmp = tempfile::Builder::new()
        .suffix(".db")
        .tempfile_in(parent)?
        .into_temp_path();
    migration::snapshot(db.connection(), &tmp)?;
    drop(db);
    let (info, refs) = inspect_database(&tmp, true)?;
    ensure(refs.len() < MAX_FILES)?;
    let mut manifest = json!({"format":"mathbank-full-backup","format_version":2,"app_version":"3.1.1",
        "created_at":chrono::Utc::now().to_rfc3339_opts(chrono::SecondsFormat::Micros,true),
        "database":info,"upload_file_count":0,"metadata_included":false,"content_sources_included":true,
        "secrets_included":false,"files":{}});
    let mut staging = tempfile::NamedTempFile::new_in(parent)?;
    let mut archive = ZipWriter::new(staging.as_file_mut());
    let mut remaining = MAX_BYTES;
    insert(
        &mut archive,
        &mut manifest,
        DATABASE,
        files::open(&tmp)?,
        &mut remaining,
    )?;
    let mut missing = vec![];
    for member in &refs {
        match lifecycle::export_file(&assets, &format!("/static/{member}")) {
            Ok(file) => insert(&mut archive, &mut manifest, member, file, &mut remaining)?,
            Err(e) if e.kind() == io::ErrorKind::NotFound && allow_missing => missing.push(member),
            Err(e) if e.kind() == io::ErrorKind::NotFound => return Err(Failure::Missing),
            Err(e) => return Err(e.into()),
        }
    }
    manifest["upload_file_count"] = (refs.len() - missing.len()).into();
    if !missing.is_empty() {
        manifest["format_version"] = 3.into();
        manifest["assets_complete"] = false.into();
        manifest["database"]["missing_uploads"] = json!(missing);
    }
    if project.custom_metadata().try_exists()? {
        files::descend(project.root(), &project.data_backup(), false)?;
        insert(
            &mut archive,
            &mut manifest,
            METADATA,
            files::open(&project.custom_metadata())?,
            &mut remaining,
        )?;
        manifest["metadata_included"] = true.into();
    }
    for (name, data) in credits::snapshot(project)? {
        insert(&mut archive, &mut manifest, name, &data[..], &mut remaining)?;
    }
    let encoded = serde_json::to_vec_pretty(&manifest)?;
    ensure(encoded.len() as u64 <= MAX_MANIFEST.min(remaining))?;
    archive.start_file(
        MANIFEST,
        SimpleFileOptions::default().unix_permissions(0o600),
    )?;
    archive.write_all(&encoded)?;
    archive.finish()?.sync_all()?;
    let result = verify(staging.path())?;
    staging
        .persist_noclobber(destination)
        .map_err(|e| e.error)?;
    files::sync_directory(parent)?;
    Ok(result)
}

/// The ZIP crate indexes names. Count the physical directory entries as well,
/// so duplicates cannot disappear during the construction of the index.
pub(crate) fn archive(path: &Path) -> Result<ZipArchive<File>> {
    archive_file(files::open(path)?)
}
pub(crate) fn archive_file(file: File) -> Result<ZipArchive<File>> {
    let mut reader = file.try_clone()?;
    let zip = ZipArchive::new(file)?;
    ensure(zip.offset() == 0 && (1..=MAX_FILES).contains(&zip.len()))?;
    reader.seek(SeekFrom::Start(zip.central_directory_start()))?;
    let mut names = HashSet::new();
    let mut total = 0u64;
    for _ in 0..zip.len() {
        let mut h = [0u8; 46];
        reader.read_exact(&mut h)?;
        let n = |i: usize| u16::from_le_bytes([h[i], h[i + 1]]) as usize;
        ensure(h[..4] == *b"PK\x01\x02" && n(8) & 1 == 0 && (1..=4096).contains(&n(28)))?;
        let mut key = vec![0; n(28)];
        reader.read_exact(&mut key)?;
        let name = std::str::from_utf8(&key).map_err(|_| Failure::Invalid)?;
        ensure(
            name.is_ascii()
                && !name.contains(['\\', ':', '\0'])
                && name.split('/').all(|p| !matches!(p, "" | "." | "..")),
        )?;
        ensure(names.insert(name.to_ascii_lowercase()))?;
        reader.seek(SeekFrom::Current((n(30) + n(32)) as i64))?;
    }
    let mut sig = [0; 4];
    reader.read_exact(&mut sig)?;
    ensure(sig == *b"PK\x05\x06" || sig == *b"PK\x06\x06")?;
    let mut zip = zip;
    for i in 0..zip.len() {
        let item = zip.by_index_raw(i)?;
        ensure(
            item.is_file()
                && item
                    .unix_mode()
                    .is_none_or(|m| matches!(m & 0o170000, 0 | 0o100000)),
        )?;
        total = total.checked_add(item.size()).ok_or(Failure::Invalid)?;
        ensure(total <= MAX_BYTES)?;
    }
    Ok(zip)
}
pub(crate) fn member(zip: &mut ZipArchive<File>, name: &str, max: u64) -> Result<Vec<u8>> {
    let file = zip.by_name(name)?;
    let size = file.size();
    ensure(size <= max)?;
    let mut bytes = Vec::new();
    file.take(max + 1).read_to_end(&mut bytes)?;
    ensure(bytes.len() as u64 == size)?;
    Ok(bytes)
}
fn relative(name: &str, strict: bool) -> Result<PathBuf> {
    match name {
        DATABASE => Ok("math_question_bank.db".into()),
        METADATA => Ok("data_backup/custom_metadata.json".into()),
        credits::JSON | credits::NOTICE => Ok(Path::new("restored_content_sources").join(name)),
        "uploads/.gitkeep" if !strict => Ok("static/uploads/.gitkeep".into()),
        _ => {
            ensure(
                name.starts_with("uploads/") && upload_name(&format!("/static/{name}"))? == name,
            )?;
            Ok(Path::new("static").join(name))
        }
    }
}
fn checked(path: &Path, root: &Path, restore: bool) -> Result<Value> {
    let mut zip = archive(path)?;
    let manifest = share::strict::parse(&member(&mut zip, MANIFEST, MAX_MANIFEST)?)?;
    let version = manifest["format_version"]
        .as_u64()
        .ok_or(Failure::Invalid)?;
    ensure(
        manifest["format"] == "mathbank-full-backup"
            && (1..=3).contains(&version)
            && manifest["secrets_included"] == false,
    )?;
    let database = &manifest["database"];
    let strict = version >= 2 && database.get("referenced_uploads").is_some();
    let structured = database.get("structured_upload_references");
    ensure(structured.is_none_or(|v| v == true))?;
    let entries = manifest["files"].as_object().ok_or(Failure::Invalid)?;
    ensure(entries.contains_key(DATABASE) && entries.len() + 1 == zip.len())?;
    let mut uploads = BTreeSet::new();
    let credits = entries.contains_key(credits::JSON);
    ensure(
        credits == entries.contains_key(credits::NOTICE)
            && manifest
                .get("content_sources_included")
                .is_none_or(|v| v == credits),
    )?;
    if credits {
        credits::check(&share::strict::parse(&member(
            &mut zip,
            credits::JSON,
            1 << 20,
        )?)?)?;
        let notice = member(&mut zip, credits::NOTICE, 1 << 20)?;
        ensure(std::str::from_utf8(&notice).is_ok_and(|v| !v.trim().is_empty()))?;
    }
    ensure(manifest["metadata_included"] == entries.contains_key(METADATA))?;
    for (name, expected) in entries {
        let dest = root.join(relative(name, strict)?);
        let mut file = zip.by_name(name)?;
        if matches!(name.as_str(), credits::JSON | credits::NOTICE) {
            ensure(file.size() <= 1 << 20)?
        }
        if name.starts_with("uploads/") {
            uploads.insert(name.clone());
        }
        let size = file.size();
        ensure(expected["size"] == size)?;
        let got = if restore || name == DATABASE {
            files::descend(root, dest.parent().ok_or(Failure::Invalid)?, true)?;
            let mut out = File::create_new(&dest)?;
            let data = transfer(&mut file, &mut out, size)?;
            out.sync_all()?;
            data
        } else {
            transfer(&mut file, io::sink(), size)?
        };
        ensure(got["size"] == size && got["sha256"] == expected["sha256"])?;
    }
    ensure(manifest["upload_file_count"] == uploads.len())?;
    let (actual, refs) =
        inspect_database(&root.join("math_question_bank.db"), structured.is_some())?;
    ensure(
        database["schema_version"] == actual["schema_version"]
            && database["row_counts"] == actual["row_counts"],
    )?;
    ensure(
        database
            .get("referenced_upload_count")
            .is_none_or(|v| v == refs.len()),
    )?;
    if strict {
        ensure(
            database["referenced_uploads"] == actual["referenced_uploads"]
                && uploads.is_subset(&refs),
        )?
    }
    let missing = refs.difference(&uploads).collect::<Vec<_>>();
    if version == 3 {
        ensure(
            !missing.is_empty()
                && strict
                && structured.is_some()
                && manifest["assets_complete"] == false
                && database["missing_uploads"] == json!(missing),
        )?;
    } else {
        ensure(
            missing.is_empty()
                && database.get("missing_uploads").is_none()
                && manifest.get("assets_complete").is_none(),
        )?;
    }
    Ok(
        json!({"verified":true,"format_version":version,"schema_version":actual["schema_version"],
        "row_counts":actual["row_counts"],"upload_file_count":uploads.len(),"missing_upload_count":missing.len(),
        "assets_complete":missing.is_empty(),"metadata_included":manifest["metadata_included"]}),
    )
}
pub fn verify(path: &Path) -> Result<Value> {
    verify_in(path, &std::env::temp_dir())
}

fn verify_in(path: &Path, temp_parent: &Path) -> Result<Value> {
    let staging = tempfile::tempdir_in(temp_parent)?;
    // A system temporary path can have a symlink above our private directory
    // (for example macOS /var). SQLite's NOFOLLOW rejects such ancestors.
    // Resolve only the private staging root we just created. The archive,
    // member paths and database still undergo the same no-link checks.
    files::directory(staging.path())?;
    let root = Project::open(staging.path()).map_err(|_| Failure::Invalid)?;
    checked(path, root.root(), false)
}

/// No live target is accepted. A fresh sibling is staged and checked first.
pub fn restore_copy(archive: &Path, container: &Project) -> Result<Value> {
    let parent = container.state().join("native-validation");
    files::descend(container.root(), &parent, true)?;
    let stage = tempfile::Builder::new()
        .prefix(".restoring-")
        .tempdir_in(&parent)?;
    let mut result = checked(archive, stage.path(), true)?;
    let name = format!("p5-{}", &uuid::Uuid::new_v4().simple().to_string()[..8]);
    let dest = parent.join(&name);
    ensure(!dest.try_exists()?)?;
    if result["schema_version"] == 16 {
        files::atomic(
            &stage.path().join(".mathbank-lab"),
            b"7522ac3aa20f3cfe58eec81697a5934f3568fe8a",
            false,
        )?;
    }
    fs::rename(stage.path(), &dest)?;
    files::sync_directory(&parent)?;
    result["lab"] = name.into();
    Ok(result)
}

#[cfg(all(test, unix))]
mod tests {
    use super::*;
    use std::os::unix::fs::symlink;

    #[test]
    fn verify_uses_a_private_canonical_root_below_a_system_temp_alias() {
        let lab = tempfile::tempdir().unwrap();
        let project =
            mathbank_storage::native_library::create(&lab.path().join("synthetic")).unwrap();
        let writer = mathbank_storage::writer::Writer::open_native(&project).unwrap();
        let archive = project.root().join("synthetic.zip");
        let created = create(&project, &archive, false).unwrap();
        let original = fs::read(&archive).unwrap();
        let real = project.root().join("real-temp");
        let alias = project.root().join("system-temp-alias");
        fs::create_dir(&real).unwrap();
        symlink(&real, &alias).unwrap();

        let old_staging = tempfile::tempdir_in(&alias).unwrap();
        assert!(matches!(
            checked(&archive, old_staging.path(), false),
            Err(Failure::Database(_))
        ));
        drop(old_staging);

        assert_eq!(verify_in(&archive, &alias).unwrap(), created);
        assert_eq!(fs::read_dir(&real).unwrap().count(), 0);
        assert_eq!(fs::read(&archive).unwrap(), original);
        drop(writer);
    }
}
