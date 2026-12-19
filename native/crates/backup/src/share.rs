//! Portable library ZIP v1. Names in the archive are never extraction paths.
//! Validation, including the content hash, uses the same private snapshot as import.
use super::*;
use mathbank_assets::{lifecycle, reader, upload, Assets};
use mathbank_core::config::Policy;
use mathbank_search::{details, web};
use mathbank_storage::readonly::ReadOnlyDatabase;
use serde_json::json;
use sha2::{Digest, Sha256};
use std::{
    collections::{BTreeSet, HashMap, HashSet},
    fs::File,
    io::{BufReader, BufWriter, Read, Seek, Write},
    path::Path,
};
use zip::{write::SimpleFileOptions, ZipWriter};
pub(super) mod strict;
mod validate;

const FORMAT: &str = "mathbank-library-transfer";
const RECORDS: &str = "questions.json";
const MANIFEST: &str = "manifest.json";
const CATALOG: &str = "content_sources.json";
const NOTICE: &str = "CONTENT_SOURCES.txt";
const MAX_ZIP: u64 = 512 << 20;
const MAX_CONTENT: u64 = 1 << 30;
const MAX_MANIFEST: u64 = 4 << 20;
const MAX_QUESTIONS: usize = 50000;

fn string<'a>(v: &'a Value, k: &str) -> Result<&'a str> {
    v[k].as_str().ok_or(Failure::Invalid)
}
fn canonical(path: &str) -> Result<String> {
    let path = path.trim().trim_start_matches('/');
    let name = path
        .strip_prefix("static/uploads/")
        .ok_or(Failure::Invalid)?;
    ensure(
        name.split('/').all(reader::component)
            && name.rsplit_once('.').is_some_and(|(_, s)| {
                matches!(
                    s.to_ascii_lowercase().as_str(),
                    "png" | "jpg" | "jpeg" | "gif" | "webp"
                )
            }),
    )?;
    Ok(format!("/{path}"))
}

pub fn created_at(s: &str) -> Result<String> {
    ensure(s.len() <= 50)?;
    let time = chrono::DateTime::parse_from_rfc3339(s)
        .map(|t| t.naive_utc())
        .or_else(|_| {
            chrono::NaiveDateTime::parse_from_str(&s.replace('T', " "), "%Y-%m-%d %H:%M:%S%.f")
        })
        .map_err(|_| Failure::Invalid)?;
    Ok(time.format("%Y-%m-%d %H:%M:%S%.6f").to_string())
}

pub struct Package {
    pub records: File,
    pub images: Vec<Picture>,
    pub summary: Value,
}
pub struct Picture {
    pub url: String,
    pub filename: String,
    pub file: tempfile::NamedTempFile,
}
pub fn inspect(path: &Path) -> Result<Value> {
    Ok(read(path, None)?.summary)
}
pub fn prepare(path: &Path, uploads: &Path) -> Result<Package> {
    files::directory(uploads)?;
    read(path, Some(uploads))
}

fn read(path: &Path, stage: Option<&Path>) -> Result<Package> {
    let tmp = tempfile::NamedTempFile::new()?;
    let hash = full::transfer(files::open(path)?, tmp.as_file(), MAX_ZIP)?;
    read_verified(full::archive(tmp.path())?, &hash, stage, &|| false)
}
fn read_verified(
    mut zip: zip::ZipArchive<File>,
    hash: &Value,
    stage: Option<&Path>,
    cancelled: &dyn Fn() -> bool,
) -> Result<Package> {
    stop(cancelled)?;
    ensure(zip.len() <= 50004)?;
    let mut total = 0u64;
    for i in 0..zip.len() {
        stop(cancelled)?;
        total = total
            .checked_add(zip.by_index_raw(i)?.size())
            .ok_or(Failure::Invalid)?;
    }
    ensure(total <= MAX_CONTENT)?;
    let manifest = strict::parse(&full::member(&mut zip, MANIFEST, MAX_MANIFEST)?)?;
    let version = string(&manifest, "active_version_code")?;
    ensure(
        manifest["format"] == FORMAT
            && manifest["format_version"] == 1
            && matches!(version, "A" | "B" | "N" | "X" | "H" | "S"),
    )?;
    let listed = manifest["files"].as_array().ok_or(Failure::Invalid)?;
    ensure(listed.len() + 1 == zip.len())?;
    let mut names = HashSet::new();
    let mut paths = BTreeSet::new();
    let mut images = Vec::new();
    let mut rules = validate::Records::default();
    let mut records = tempfile::tempfile()?;
    let policy = Policy::resolve(&Default::default());
    for item in listed {
        stop(cancelled)?;
        let name = string(item, "name")?;
        ensure(name != MANIFEST && names.insert(name))?;
        let limit = match name {
            RECORDS => MAX_CONTENT,
            CATALOG | NOTICE => 1 << 20,
            _ => policy.normalized_image_bytes.into(),
        };
        let image = !matches!(name, RECORDS | CATALOG | NOTICE);
        ensure(
            item.as_object()
                .is_some_and(|v| v.len() == 3 + usize::from(image)),
        )?;
        let size = zip.by_name(name)?.size();
        ensure(size <= limit && item["size"] == size)?;
        if name == RECORDS {
            let mut raw = tempfile::tempfile()?;
            let actual =
                full::transfer(Cancellable(zip.by_name(name)?, cancelled), &mut raw, size)?;
            ensure(actual["size"] == size && actual["sha256"] == item["sha256"])?;
            raw.rewind()?;
            let mut out = BufWriter::new(&mut records);
            strict::visit_records(BufReader::new(Cancellable(raw, cancelled)), |row| {
                stop(cancelled)?;
                rules.add(&row, version)?;
                if stage.is_some() {
                    serde_json::to_writer(&mut out, &row)?;
                    out.write_all(b"\n")?;
                }
                Ok(())
            })?;
            out.flush()?;
        } else {
            let mut bytes = Vec::with_capacity(size as usize);
            Cancellable(zip.by_name(name)?, cancelled)
                .take(size + 1)
                .read_to_end(&mut bytes)?;
            ensure(bytes.len() as u64 == size)?;
            ensure(item["sha256"] == format!("{:x}", Sha256::digest(&bytes)))?;
            match name {
                CATALOG => credits::check(&strict::parse(&bytes)?)?,
                NOTICE => ensure(std::str::from_utf8(&bytes).is_ok_and(|s| !s.trim().is_empty()))?,
                _ => {
                    let (key, ext) = name
                        .strip_prefix("assets/")
                        .and_then(|s| s.split_once('.'))
                        .ok_or(Failure::Invalid)?;
                    ensure(
                        key.len() == 6
                            && key.bytes().all(|b| b.is_ascii_digit())
                            && matches!(ext, "jpg" | "jpeg" | "png" | "gif" | "webp"),
                    )?;
                    let url = string(item, "path")?;
                    ensure(canonical(url)? == url && paths.insert(url.to_owned()))?;
                    upload::validate_raster(&bytes, &policy).map_err(|_| Failure::Invalid)?;
                    if let Some(dir) = stage {
                        let mut file = tempfile::NamedTempFile::new_in(dir)?;
                        file.write_all(&bytes)?;
                        file.as_file().sync_all()?;
                        let filename = format!("shared_{}.{ext}", uuid::Uuid::new_v4().simple());
                        images.push(Picture {
                            url: url.into(),
                            filename,
                            file,
                        });
                    }
                }
            }
        }
    }
    let sources = names.contains(CATALOG);
    ensure(
        names.contains(RECORDS)
            && sources == names.contains(NOTICE)
            && manifest
                .get("content_sources_included")
                .is_none_or(|v| v == sources)
            && rules.paths == paths
            && manifest["image_count"] == paths.len()
            && !rules.ids.is_empty()
            && manifest["question_count"] == rules.ids.len(),
    )?;
    records.rewind()?;
    let summary = json!({"format_version":1,"active_version_code":version,
        "archive_sha256":hash["sha256"],"question_count":rules.ids.len(),"image_count":paths.len()});
    Ok(Package {
        records,
        images,
        summary,
    })
}

fn stop(cancelled: &dyn Fn() -> bool) -> std::io::Result<()> {
    if cancelled() {
        Err(std::io::ErrorKind::ConnectionAborted.into())
    } else {
        Ok(())
    }
}
struct Cancellable<'a, R>(R, &'a dyn Fn() -> bool);
impl<R: Read> Read for Cancellable<'_, R> {
    fn read(&mut self, buf: &mut [u8]) -> std::io::Result<usize> {
        stop(self.1)?;
        self.0.read(buf)
    }
}

fn add(
    zip: &mut ZipWriter<&mut File>,
    items: &mut Vec<Value>,
    name: &str,
    input: impl Read,
    limit: u64,
    compression: zip::CompressionMethod,
    cancelled: &dyn Fn() -> bool,
) -> Result<()> {
    zip.start_file(
        name,
        SimpleFileOptions::default()
            .compression_method(compression)
            .unix_permissions(0o600),
    )?;
    let mut item = full::transfer(Cancellable(input, cancelled), zip, limit)?;
    item["name"] = name.into();
    items.push(item);
    Ok(())
}

pub fn export(project: &Project, dest: &Path, version: &str, ids: &[i64]) -> Result<Value> {
    let parent = dest.parent().ok_or(Failure::Invalid)?;
    files::directory(parent)?;
    let assets = Assets::from(project);
    if assets.uploads.try_exists()? {
        ensure(
            !std::fs::canonicalize(parent)?.starts_with(std::fs::canonicalize(&assets.uploads)?),
        )?;
    }
    ensure(
        dest.is_absolute() && !dest.try_exists()? && dest.extension().is_some_and(|e| e == "zip"),
    )?;
    let db = ReadOnlyDatabase::open(project.database()).map_err(|_| Failure::Invalid)?;
    let mut tmp = tempfile::NamedTempFile::new_in(parent)?;
    let result = generate(
        project,
        parent,
        db.connection(),
        version,
        ids,
        tmp.as_file_mut(),
        zip::CompressionMethod::default(),
        MAX_ZIP,
        &|| false,
    )?;
    tmp.persist_noclobber(dest).map_err(|e| e.error)?;
    files::sync_directory(parent)?;
    Ok(result)
}

/// Generate and validate one sharing ZIP in a private anonymous file. The
/// caller pins the read transaction that also produced the selected IDs.
pub fn export_anonymous(
    project: &Project,
    directory: &Path,
    db: &ReadOnlyDatabase,
    version: &str,
    ids: &[i64],
    cancelled: &dyn Fn() -> bool,
) -> Result<(File, Value)> {
    files::directory(directory)?;
    ensure(!ids.is_empty())?;
    stop(cancelled)?;
    let mut file = tempfile::tempfile_in(directory)?;
    let summary = generate(
        project,
        directory,
        db.connection(),
        version,
        ids,
        &mut file,
        zip::CompressionMethod::Deflated,
        MAX_CONTENT,
        cancelled,
    )?;
    Ok((file, summary))
}

#[allow(clippy::too_many_arguments)]
fn generate(
    project: &Project,
    parent: &Path,
    c: &rusqlite::Connection,
    version: &str,
    ids: &[i64],
    output: &mut File,
    compress: zip::CompressionMethod,
    record_limit: u64,
    cancelled: &dyn Fn() -> bool,
) -> Result<Value> {
    let assets = Assets::from(project);
    stop(cancelled)?;
    let all;
    let ids = if ids.is_empty() {
        all = c
            .prepare("SELECT id FROM questions ORDER BY COALESCE(display_order,id),id LIMIT 50001")?
            .query_map([], |r| r.get(0))?
            .collect::<rusqlite::Result<Vec<i64>>>()?;
        &all[..]
    } else {
        ids
    };
    ensure((1..=MAX_QUESTIONS).contains(&ids.len()))?;
    let mut zip = ZipWriter::new(&mut *output);
    let mut items = vec![];
    let mut paths = BTreeSet::new();
    let mut raw = tempfile::tempfile_in(parent)?;
    {
        let mut buffer = BufWriter::new(&mut raw);
        buffer.write_all(b"[")?;
        let mut first = true;
        for batch in ids.chunks(100) {
            stop(cancelled)?;
            for row in web::exchange_rows(c, batch, version, true)? {
                for path in details::image_roles(&row).keys() {
                    paths.insert(canonical(path)?);
                }
                if !first {
                    buffer.write_all(b",")?
                }
                first = false;
                serde_json::to_writer(&mut buffer, &row)?;
            }
            ensure(buffer.stream_position()? <= record_limit)?;
        }
        buffer.write_all(b"]")?;
        buffer.flush()?;
    }
    raw.rewind()?;
    add(
        &mut zip,
        &mut items,
        RECORDS,
        raw,
        record_limit,
        compress,
        cancelled,
    )?;
    for (name, bytes) in credits::snapshot(project)? {
        add(
            &mut zip,
            &mut items,
            name,
            &bytes[..],
            1 << 20,
            compress,
            cancelled,
        )?;
    }
    ensure(paths.len() <= 50000)?;
    let mut remaining = MAX_CONTENT
        .checked_sub(
            items
                .iter()
                .map(|item| item["size"].as_u64().unwrap())
                .sum::<u64>(),
        )
        .ok_or(Failure::Invalid)?;
    for (i, path) in paths.iter().enumerate() {
        stop(cancelled)?;
        let ext = path
            .rsplit_once('.')
            .ok_or(Failure::Invalid)?
            .1
            .to_ascii_lowercase();
        let file = lifecycle::export_file(&assets, path).map_err(|_| Failure::Missing)?;
        let name = format!("assets/{:06}.{ext}", i + 1);
        add(
            &mut zip,
            &mut items,
            &name,
            file,
            remaining.min(20 << 20),
            compress,
            cancelled,
        )?;
        let item = items.last_mut().unwrap();
        remaining -= item["size"].as_u64().unwrap();
        item["path"] = path.as_str().into();
    }
    let encoded = serde_json::to_vec(
        &json!({"format":FORMAT,"format_version":1,"exported_by":"3.1.1",
        "active_version_code":version,"content_sources_included":true,"question_count":ids.len(),
        "image_count":paths.len(),"files":items}),
    )?;
    ensure(encoded.len() as u64 <= MAX_MANIFEST.min(remaining))?;
    zip.start_file(
        MANIFEST,
        SimpleFileOptions::default()
            .compression_method(compress)
            .unix_permissions(0o600),
    )?;
    zip.write_all(&encoded)?;
    zip.finish()?.sync_all()?;
    stop(cancelled)?;
    ensure(output.metadata()?.len() <= MAX_ZIP)?;
    output.rewind()?;
    let digest = full::transfer(
        Cancellable(&mut *output, cancelled),
        std::io::sink(),
        MAX_ZIP,
    )?;
    output.rewind()?;
    let summary = read_verified(
        full::archive_file(output.try_clone()?)?,
        &digest,
        None,
        cancelled,
    )?
    .summary;
    output.rewind()?;
    stop(cancelled)?;
    Ok(summary)
}

#[cfg(test)]
mod synchronous_tests {
    use super::*;
    use std::cell::Cell;

    #[test]
    fn cancelled_generation_keeps_no_named_share_file_or_delivery() {
        let tmp = tempfile::tempdir().unwrap();
        let project =
            mathbank_storage::native_library::create(&tmp.path().join("synthetic")).unwrap();
        let writer = mathbank_storage::writer::Writer::open_native(&project).unwrap();
        writer.write::<_,mathbank_storage::writer::Failure>(|c|{
            for i in 1..=350{
                c.execute("INSERT INTO questions(id,content,question_type,difficulty,created_at,source,answer_markdown,review,association_group_id,tikz_code,tags) VALUES(?1,'合成测试','detailed_answer','normal','2025-01-01 00:00:00','','','','','','')",[i])?;
            }
            Ok(())
        }).unwrap();
        drop(writer);
        let db = ReadOnlyDatabase::open(project.database()).unwrap();
        let ids = (1..=350).collect::<Vec<_>>();
        let scratch = project.state().join("scratch");
        files::descend(project.root(), &scratch, true).unwrap();
        let checks = Cell::new(0usize);
        let cancelled = || {
            let next = checks.get() + 1;
            checks.set(next);
            next > 7
        };
        assert!(export_anonymous(&project, &scratch, &db, "A", &ids, &cancelled).is_err());
        assert!(checks.get() > 7);
        assert_eq!(std::fs::read_dir(&scratch).unwrap().count(), 0);
        let (mut file, result) =
            export_anonymous(&project, &scratch, &db, "A", &ids, &|| false).unwrap();
        assert_eq!(result["question_count"], 350);
        let mut signature = [0; 4];
        file.read_exact(&mut signature).unwrap();
        assert_eq!(&signature, b"PK\x03\x04");
        drop(file);
        assert_eq!(std::fs::read_dir(&scratch).unwrap().count(), 0);
    }
}
