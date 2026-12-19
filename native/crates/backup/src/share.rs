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
    let mut zip = full::archive(tmp.path())?;
    ensure(zip.len() <= 50004)?;
    let mut total = 0;
    for i in 0..zip.len() {
        total += zip.by_index_raw(i)?.size();
    }
    ensure(total <= 1 << 30)?;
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
        let name = string(item, "name")?;
        ensure(name != MANIFEST && names.insert(name))?;
        let limit = match name {
            RECORDS => MAX_ZIP,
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
            let actual = full::transfer(zip.by_name(name)?, &mut raw, size)?;
            ensure(actual["size"] == size && actual["sha256"] == item["sha256"])?;
            raw.rewind()?;
            let mut out = BufWriter::new(&mut records);
            strict::visit_records(BufReader::new(raw), |row| {
                rules.add(&row, version)?;
                if stage.is_some() {
                    serde_json::to_writer(&mut out, &row)?;
                    out.write_all(b"\n")?;
                }
                Ok(())
            })?;
            out.flush()?;
        } else {
            let bytes = full::member(&mut zip, name, limit)?;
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

fn add(
    zip: &mut ZipWriter<&mut File>,
    items: &mut Vec<Value>,
    name: &str,
    input: impl Read,
    limit: u64,
) -> Result<()> {
    zip.start_file(name, SimpleFileOptions::default().unix_permissions(0o600))?;
    let mut item = full::transfer(input, zip, limit)?;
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
    let c = db.connection();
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
    let mut tmp = tempfile::NamedTempFile::new_in(parent)?;
    let mut zip = ZipWriter::new(tmp.as_file_mut());
    let mut items = vec![];
    let mut paths = BTreeSet::new();
    let mut raw = tempfile::tempfile_in(parent)?;
    {
        let mut buffer = BufWriter::new(&mut raw);
        buffer.write_all(b"[")?;
        let mut first = true;
        for batch in ids.chunks(100) {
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
            ensure(buffer.stream_position()? <= MAX_ZIP)?;
        }
        buffer.write_all(b"]")?;
        buffer.flush()?;
    }
    drop(db);
    raw.rewind()?;
    add(&mut zip, &mut items, RECORDS, raw, MAX_ZIP)?;
    for (name, bytes) in credits::snapshot(project)? {
        add(&mut zip, &mut items, name, &bytes[..], 1 << 20)?;
    }
    ensure(paths.len() <= 50000)?;
    let mut remaining = (1u64 << 30)
        - items
            .iter()
            .map(|item| item["size"].as_u64().unwrap())
            .sum::<u64>();
    for (i, path) in paths.iter().enumerate() {
        let ext = path
            .rsplit_once('.')
            .ok_or(Failure::Invalid)?
            .1
            .to_ascii_lowercase();
        let file = lifecycle::export_file(&assets, path).map_err(|_| Failure::Missing)?;
        let name = format!("assets/{:06}.{ext}", i + 1);
        add(&mut zip, &mut items, &name, file, remaining.min(20 << 20))?;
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
        SimpleFileOptions::default().unix_permissions(0o600),
    )?;
    zip.write_all(&encoded)?;
    zip.finish()?.sync_all()?;
    let result = inspect(tmp.path())?;
    tmp.persist_noclobber(dest).map_err(|e| e.error)?;
    files::sync_directory(parent)?;
    Ok(result)
}
