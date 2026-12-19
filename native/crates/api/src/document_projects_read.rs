//! Narrow Windows-only access to previously retained local document projects.
//! These GETs never create lock files, hydrate cold storage, touch a manifest,
//! load runtime/task content, or run a provider.
use super::*;
use mathbank_core::files;

const ROUTE: &str = "/api/document-projects";
const SWITCH: &str = "MATHBANK_NATIVE_HISTORIC_DOCS_READ";
const NOT_FOUND: &str = "本地文档工程不存在。";
const SAFE_FAILURE: &str = "本地文档工程无法安全访问，已保留原有文件。";
const INVALID_ID: &str = "文档工程标识无效。";

#[derive(Clone, Copy)]
enum Route<'a> {
    List,
    Detail(&'a str),
    Source(&'a str),
}
fn route<'a>(method: &str, path: &'a str) -> Option<Route<'a>> {
    if method != "GET" {
        return None;
    }
    let path = path.split('?').next()?.trim_end_matches('/');
    if path == ROUTE {
        return Some(Route::List);
    }
    let tail = path.strip_prefix(ROUTE)?.strip_prefix('/')?;
    match tail.split_once('/') {
        None if !tail.is_empty() => Some(Route::Detail(tail)),
        Some((id, "source")) if !id.is_empty() => Some(Route::Source(id)),
        _ => None,
    }
}
pub(super) fn handles(method: &str, path: &str) -> bool {
    route(method, path).is_some()
}
pub(super) fn enabled(library: &Library) -> bool {
    cfg!(windows)
        && files::open(&library.project.environment()).is_ok()
        && super::super::settings::read(&library.project)
            .is_ok_and(|(_, config)| config.get(SWITCH).is_some_and(|value| value == "1"))
}
fn reply(status: u16, detail: &str) -> Response {
    Response::json(status, json!({"detail": detail}))
}
pub(super) fn respond(library: &Library, method: &str, path: &str) -> Result<Response> {
    let Some(route) = route(method, path) else {
        return Ok(reply(404, NOT_FOUND));
    };
    if !enabled(library) {
        return Ok(match route {
            Route::List => Response::json(200, json!({"projects": []})),
            _ => reply(404, NOT_FOUND),
        });
    }
    let id_valid = |id: &str| uuid::Uuid::parse_str(id).is_ok_and(|uuid| uuid.to_string() == id);
    Ok(match route {
        Route::List => windows::list(&library.project).map_or_else(windows::reply, |rows| {
            Response::json(200, json!({"projects": rows}))
        }),
        Route::Source(id) if id_valid(id) => {
            windows::source(&library.project, id).map_or_else(windows::reply, |(name, body)| {
                let header = format!(
                    "attachment; filename=\"document.pdf\"; filename*=UTF-8''{}",
                    encode_filename(name.as_bytes())
                );
                Response {
                    status: 200,
                    headers: vec![
                        ("content-disposition".into(), header),
                        ("x-content-type-options".into(), "nosniff".into()),
                        ("cache-control".into(), "private, no-store".into()),
                    ],
                    content_type: "application/pdf",
                    body,
                }
            })
        }
        Route::Detail(id) if id_valid(id) => reply(
            501,
            "仅支持历史工程列表与本地原件下载；实时任务及工作稿仍不可在此打开。",
        ),
        _ => reply(400, INVALID_ID),
    })
}

fn encode_filename(bytes: &[u8]) -> String {
    const HEX: &[u8] = b"0123456789ABCDEF";
    let mut out = String::with_capacity(bytes.len() * 3);
    for &b in bytes {
        if b.is_ascii_alphanumeric() || b"-_.~".contains(&b) {
            out.push(char::from(b));
        } else {
            out.push('%');
            out.push(char::from(HEX[usize::from(b >> 4)]));
            out.push(char::from(HEX[usize::from(b & 15)]));
        }
    }
    out
}

#[cfg(not(windows))]
mod windows {
    use super::*;
    pub(super) fn list(_: &Project) -> std::result::Result<Vec<Value>, ()> {
        Err(())
    }
    pub(super) fn source(_: &Project, _: &str) -> std::result::Result<(String, Vec<u8>), ()> {
        Err(())
    }
    pub(super) fn reply(_: ()) -> Response {
        super::reply(409, SAFE_FAILURE)
    }
}

#[cfg(windows)]
mod windows {
    use super::*;
    use mathbank_assets::{reader, Assets};
    use mathbank_document::DocumentPaths;
    use serde::{de::Error as _, Deserialize, Deserializer};
    use std::{
        fs::{File, OpenOptions},
        io,
        os::windows::fs::OpenOptionsExt,
        path::{Component, Path, PathBuf},
        time::{Duration, Instant, SystemTime, UNIX_EPOCH},
    };

    const MANIFEST_CAP: u64 = 2 << 20;
    const SOURCE_CAP: u64 = 64 << 20;
    const RESULTS: usize = 100;
    const MAX_ENTRIES: usize = 10_000;
    const MAX_ASSETS: usize = 5000;
    const WAIT: Duration = Duration::from_secs(5);
    const TASK_PARTS: &[&str] = &[
        "pdf_resume_state",
        "docx_resume_state",
        "docx_source_cache",
        "pdf_source_cache",
        "pdf_source_pages",
        "data",
        "diagnostics",
        "document_input",
        "temp_assets",
        "page_images",
        "page_numbers",
    ];
    const METADATA: &[&str] = &[
        "project_id",
        "filename",
        "title",
        "source_sha256",
        "source_bytes",
        "revision",
        "created_at",
        "last_used",
        "expires_at",
        "status",
        "task_id",
        "options",
        "curriculum_sha256",
        "question_count",
        "total_bytes",
    ];
    const CREDENTIALS: &[&str] = &[
        "api_key",
        "apikey",
        "access_token",
        "refresh_token",
        "authorization",
        "password",
        "secret",
        "client_secret",
        "local_token",
        "credentials",
    ];
    const OPTIONS: &[&str] = &[
        "generate_answers",
        "page_range",
        "pdf_strategy",
        "pdf_verify_suspicions",
        "paper_title",
        "whole_page_ocr_dpi",
        "pdf_mineru_figures",
        "pdf_ocr_engine",
        "pdf_parse_model",
    ];

    #[derive(Debug)]
    pub(super) enum Failure {
        Missing,
        Unsafe,
        Busy,
    }
    type Read<T> = std::result::Result<T, Failure>;
    pub(super) fn reply(failure: Failure) -> Response {
        match failure {
            Failure::Missing => super::reply(404, NOT_FOUND),
            Failure::Busy => super::reply(409, "工程正在使用，请稍后重试。"),
            Failure::Unsafe => super::reply(409, SAFE_FAILURE),
        }
    }
    fn open_failure(e: io::Error) -> Failure {
        if e.kind() == io::ErrorKind::NotFound {
            Failure::Missing
        } else {
            Failure::Unsafe
        }
    }
    // Open the selected paths without traversing the final component. Holding
    // parent handles without FILE_SHARE_DELETE prevents a Windows rename or
    // replacement from redirecting otherwise path-based file opens.
    fn pin(root: &Path, path: &Path) -> Read<Vec<File>> {
        let mut pins = Vec::new();
        let mut at = root.to_path_buf();
        let add = |at: &Path| {
            let f = OpenOptions::new()
                .read(true)
                .share_mode(0x1) // FILE_SHARE_READ: no writable or delete-capable handle
                // FILE_FLAG_BACKUP_SEMANTICS | FILE_FLAG_OPEN_REPARSE_POINT
                .custom_flags(0x0200_0000 | 0x0020_0000)
                .open(at)
                .map_err(open_failure)?;
            let meta = f.metadata().map_err(open_failure)?;
            if !meta.is_dir() || files::linked(&meta) {
                return Err(Failure::Unsafe);
            }
            Ok(f)
        };
        pins.push(add(&at)?);
        for part in path
            .strip_prefix(root)
            .map_err(|_| Failure::Unsafe)?
            .components()
        {
            if let Component::Normal(name) = part {
                at.push(name);
                pins.push(add(&at)?);
            } else {
                return Err(Failure::Unsafe);
            }
        }
        Ok(pins)
    }
    struct Lease {
        _directory_pins: Vec<File>,
        _lock_pins: Vec<File>,
        _shared_lifetime: File,
        _exclusive_manifest: File,
        directory: PathBuf,
    }
    impl Lease {
        fn acquire(project: &Project, root: &Path, id: &str, deadline: Instant) -> Read<Self> {
            let directory = root.join(id);
            let locks = root.join(".locks");
            // Match the old shared .lease / exclusive .lock order. Use only
            // existing files: an incompletely initialized project stays read-only
            // and unavailable; a GET must not create new durable files.
            let lock_pins = pin(project.root(), &locks).map_err(|_| Failure::Unsafe)?;
            let lock = |suffix: &str, shared: bool| {
                let f = files::open(&locks.join(format!("{id}.{suffix}")))
                    .map_err(|_| Failure::Unsafe)?;
                loop {
                    match if shared {
                        f.try_lock_shared()
                    } else {
                        f.try_lock()
                    } {
                        Ok(()) => return Ok(f),
                        Err(std::fs::TryLockError::WouldBlock) if Instant::now() < deadline => {
                            std::thread::sleep(Duration::from_millis(5));
                        }
                        Err(std::fs::TryLockError::WouldBlock) => return Err(Failure::Busy),
                        Err(_) => return Err(Failure::Unsafe),
                    }
                }
            };
            let lifetime = lock("lease", true)?;
            let mutex = lock("lock", false)?;
            let directory_pins = pin(project.root(), &directory)?;
            Ok(Self {
                _directory_pins: directory_pins,
                _lock_pins: lock_pins,
                _shared_lifetime: lifetime,
                _exclusive_manifest: mutex,
                directory,
            })
        }
        fn read(&self, name: &str, limit: u64) -> Read<Vec<u8>> {
            files::read(&self.directory.join(name), limit).map_err(|_| Failure::Unsafe)
        }
    }

    // Duplicate fields can never amend an already validated ownership record.
    // Recurse with a depth limit of 32, matching the old writer's JSON bound.
    struct Strict(Value);
    impl<'de> Deserialize<'de> for Strict {
        fn deserialize<D: Deserializer<'de>>(d: D) -> std::result::Result<Self, D::Error> {
            use serde::de::{DeserializeSeed, MapAccess, SeqAccess, Visitor};
            struct At(u8);
            impl<'de> DeserializeSeed<'de> for At {
                type Value = Value;
                fn deserialize<D: Deserializer<'de>>(
                    self,
                    d: D,
                ) -> std::result::Result<Value, D::Error> {
                    if self.0 > 32 {
                        return Err(D::Error::custom("project JSON nesting"));
                    }
                    d.deserialize_any(self)
                }
            }
            impl<'de> Visitor<'de> for At {
                type Value = Value;
                fn expecting(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
                    f.write_str("bounded project JSON")
                }
                fn visit_bool<E>(self, v: bool) -> std::result::Result<Value, E> {
                    Ok(v.into())
                }
                fn visit_u64<E>(self, v: u64) -> std::result::Result<Value, E> {
                    Ok(v.into())
                }
                fn visit_i64<E>(self, v: i64) -> std::result::Result<Value, E> {
                    Ok(v.into())
                }
                fn visit_f64<E: serde::de::Error>(self, v: f64) -> std::result::Result<Value, E> {
                    serde_json::Number::from_f64(v)
                        .map(Value::Number)
                        .ok_or_else(|| E::custom("number"))
                }
                fn visit_str<E: serde::de::Error>(self, v: &str) -> std::result::Result<Value, E> {
                    if v.chars().count() > 500_000 {
                        Err(E::custom("project field length"))
                    } else {
                        Ok(v.into())
                    }
                }
                fn visit_unit<E>(self) -> std::result::Result<Value, E> {
                    Ok(Value::Null)
                }
                fn visit_seq<A: SeqAccess<'de>>(
                    self,
                    mut a: A,
                ) -> std::result::Result<Value, A::Error> {
                    let mut out = Vec::new();
                    while let Some(v) = a.next_element_seed(At(self.0 + 1))? {
                        out.push(v);
                    }
                    Ok(out.into())
                }
                fn visit_map<A: MapAccess<'de>>(
                    self,
                    mut a: A,
                ) -> std::result::Result<Value, A::Error> {
                    let mut out = serde_json::Map::new();
                    while let Some(key) = a.next_key::<String>()? {
                        if key.chars().count() > 512
                            || out.contains_key(&key)
                            || CREDENTIALS
                                .contains(&key.to_ascii_lowercase().replace('-', "_").as_str())
                        {
                            return Err(A::Error::custom("unsafe project key"));
                        }
                        out.insert(key, a.next_value_seed(At(self.0 + 1))?);
                    }
                    Ok(out.into())
                }
            }
            At(0).deserialize(d).map(Self)
        }
    }

    fn hex(value: &str, length: usize) -> bool {
        value.len() == length
            && value
                .bytes()
                .all(|c| c.is_ascii_digit() || (b'a'..=b'f').contains(&c))
    }
    fn filename(value: &str) -> bool {
        !value.is_empty()
            && value.chars().count() <= 512
            && !value.contains(['/', '\\', '\0', '\n', '\r'])
    }
    fn valid_asset(path: &str) -> bool {
        path.chars().count() <= 4096
            && (path.starts_with("/static/uploads/") || path.starts_with("/static/test_uploads/"))
            && !path
                .chars()
                .any(|c| c.is_whitespace() || "<>\"'(){}\\[]%?#\0".contains(c))
            && path
                .split('/')
                .skip(1)
                .all(|part| !matches!(part, "" | "." | ".."))
    }
    fn valid_receipt(v: &Value, file_ok: impl FnOnce(&str) -> bool) -> bool {
        v["bytes"].as_u64().is_some_and(|n| n <= SOURCE_CAP)
            && v["sha256"].as_str().is_some_and(|v| hex(v, 64))
            && v["file"].as_str().is_some_and(file_ok)
    }
    fn receipt_name(value: &str, part: &str) -> bool {
        value
            .strip_prefix(part)
            .and_then(|s| s.strip_prefix('-'))
            .and_then(|s| s.strip_suffix(".json"))
            .is_some_and(|s| hex(s, 32))
    }
    fn name(value: &str) -> bool {
        !value.is_empty()
            && value.len() <= 100
            && value.as_bytes()[0].is_ascii_alphanumeric()
            && value
                .bytes()
                .all(|b| b.is_ascii_alphanumeric() || b"_.-".contains(&b))
    }
    fn options(v: &Value) -> bool {
        v.as_object().is_some_and(|opts| {
            opts.iter().all(|(key, value)| {
                OPTIONS.contains(&key.as_str())
                    && match key.as_str() {
                        "page_range" if value.is_null() => true,
                        "generate_answers" | "pdf_verify_suspicions" => value.is_boolean(),
                        "whole_page_ocr_dpi" => matches!(value.as_u64(), Some(150 | 300)),
                        _ => value.as_str().is_some_and(|s| s.chars().count() <= 4096),
                    }
            })
        })
    }
    fn manifest(lease: &Lease, id: &str) -> Read<Value> {
        let Strict(v) = serde_json::from_slice(&lease.read("manifest.json", MANIFEST_CAP)?)
            .map_err(|_| Failure::Unsafe)?;
        if v["schema"] != 1
            || v["project_id"] != id
            || !v["revision"].is_u64()
            || !v["source_bytes"]
                .as_u64()
                .is_some_and(|n| (1..=SOURCE_CAP).contains(&n))
            || !v["filename"].as_str().is_some_and(filename)
            || !v["title"]
                .as_str()
                .is_some_and(|s| s.chars().count() <= 1000)
            || !["created_at", "last_used", "expires_at"]
                .iter()
                .all(|key| v[key].as_f64().is_some_and(f64::is_finite))
            || !v["status"].as_str().is_some_and(|s| s.len() <= 64)
            || !v["question_count"].is_u64()
            || !v["total_bytes"].is_u64()
            || (!v["task_id"].is_null()
                && !v["task_id"].as_str().is_some_and(|s| {
                    (1..=160).contains(&s.len())
                        && s.bytes()
                            .all(|b| b.is_ascii_alphanumeric() || b"_-".contains(&b))
                }))
            || !options(&v["options"])
            || v["options"].to_string().len() > 32 * 1024
            || !valid_receipt(&v["source"], |s| s == "source.bin")
            || !valid_receipt(&v["curriculum"], |s| s == "curriculum.json")
            || v["source"]["sha256"] != v["source_sha256"]
            || v["source"]["bytes"] != v["source_bytes"]
            || v["curriculum"]["sha256"] != v["curriculum_sha256"]
        {
            return Err(Failure::Unsafe);
        }
        for key in ["baseline", "draft", "task"] {
            if !v[key].is_null() && !valid_receipt(&v[key], |s| receipt_name(s, key)) {
                return Err(Failure::Unsafe);
            }
        }
        for (key, receipt) in v["stages"].as_object().ok_or(Failure::Unsafe)? {
            if !name(key)
                || !valid_receipt(receipt, |s| receipt_name(s, "stage"))
                || !receipt["complete"].is_boolean()
                || !receipt["input_fingerprint"].is_string()
            {
                return Err(Failure::Unsafe);
            }
        }
        for (key, receipt) in v["task_parts"].as_object().ok_or(Failure::Unsafe)? {
            if !TASK_PARTS.contains(&key.as_str())
                || !valid_receipt(receipt, |s| receipt_name(s, "task"))
            {
                return Err(Failure::Unsafe);
            }
        }
        if !v["temp_assets"]
            .as_array()
            .is_some_and(|paths| paths.iter().all(|p| p.as_str().is_some_and(valid_asset)))
        {
            return Err(Failure::Unsafe);
        }
        Ok(v)
    }

    fn metadata(v: &Value) -> Value {
        let mut m = json!({});
        for &key in METADATA {
            m[key] = v[key].clone();
        }
        m["has_draft"] = (!v["draft"].is_null()).into();
        m["has_baseline"] = (!v["baseline"].is_null()).into();
        m["stage_count"] = v["stages"]
            .as_object()
            .map_or(0, serde_json::Map::len)
            .into();
        m["last_used_at"] = v["last_used"].clone();
        m["updated_at"] = v["last_used"].clone();
        m["retention_days"] = 7.into();
        m
    }

    fn extra_bytes(
        project: &Project,
        v: &Value,
        budget: &mut usize,
        deadline: Instant,
    ) -> Read<u64> {
        let assets = Assets::from(project);
        let mut total = 0u64;
        let mut seen = HashSet::new();
        for node in v["temp_assets"].as_array().ok_or(Failure::Unsafe)? {
            if Instant::now() >= deadline || *budget == 0 {
                return Err(Failure::Busy);
            }
            *budget -= 1;
            let Some(url) = node.as_str().filter(|s| seen.insert(*s)) else {
                continue;
            };
            let Some((path, _, _)) = reader::resolve(&assets, url) else {
                continue;
            };
            let Some(parent) = path.parent() else {
                continue;
            };
            let Ok(_pins) = pin(project.root(), parent) else {
                continue;
            };
            if let Ok(file) = files::open(&path) {
                let size = file.metadata().map_err(|_| Failure::Unsafe)?.len();
                total = total.checked_add(size).ok_or(Failure::Unsafe)?;
            }
        }
        Ok(total)
    }

    pub(super) fn list(project: &Project) -> Read<Vec<Value>> {
        let root = DocumentPaths::from(project).projects;
        let _pins = match pin(project.root(), &root) {
            Ok(pins) => pins,
            Err(Failure::Missing) => return Ok(Vec::new()),
            Err(failure) => return Err(failure),
        };
        let now = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .map_err(|_| Failure::Unsafe)?
            .as_secs_f64();
        let deadline = Instant::now() + WAIT;
        let mut rows: Vec<Value> = Vec::new();
        for (i, entry) in fs::read_dir(&root)
            .map_err(|_| Failure::Unsafe)?
            .enumerate()
        {
            if i >= MAX_ENTRIES || Instant::now() >= deadline {
                return Err(Failure::Busy);
            }
            let entry = entry.map_err(|_| Failure::Unsafe)?;
            let name = entry.file_name();
            let Some(id) = name
                .to_str()
                .filter(|id| uuid::Uuid::parse_str(id).is_ok_and(|n| n.to_string() == *id))
            else {
                continue;
            };
            let row = match Lease::acquire(project, &root, id, Instant::now())
                .and_then(|lease| manifest(&lease, id))
            {
                Ok(v) if v["expires_at"].as_f64().is_some_and(|t| t > now) => metadata(&v),
                Ok(_) | Err(Failure::Missing | Failure::Busy) => continue,
                Err(Failure::Unsafe) => json!({"project_id":id,"title":id,"status":"corrupt",
                    "read_only":true,"recovery_warning":"工程状态异常，已保留文件。",
                    "last_used":0,"last_used_at":0,"updated_at":0,"total_bytes":0,"retention_days":7}),
            };
            let t = row["last_used"].as_f64().unwrap_or_default();
            let i = rows.partition_point(|old| old["last_used"].as_f64().unwrap_or_default() >= t);
            if i < RESULTS {
                rows.insert(i, row);
                rows.truncate(RESULTS);
            }
        }
        let mut budget = MAX_ASSETS;
        // Like the old service, only count safe local asset headers for the
        // visible result rows. Neither missing images nor cold images are read.
        for row in &mut rows {
            if row["status"] == "corrupt" {
                continue;
            }
            if Instant::now() >= deadline {
                return Err(Failure::Busy);
            }
            let id = row["project_id"].as_str().ok_or(Failure::Unsafe)?;
            let extra = match Lease::acquire(project, &root, id, Instant::now())
                .and_then(|lease| manifest(&lease, id))
            {
                Ok(v) if v["revision"] == row["revision"] && v["last_used"] == row["last_used"] => {
                    extra_bytes(project, &v, &mut budget, deadline)?
                }
                _ => 0,
            };
            row["total_bytes"] = row["total_bytes"]
                .as_u64()
                .unwrap_or_default()
                .checked_add(extra)
                .ok_or(Failure::Unsafe)?
                .into();
        }
        Ok(rows)
    }

    pub(super) fn source(project: &Project, id: &str) -> Read<(String, Vec<u8>)> {
        let root = DocumentPaths::from(project).projects;
        let _pins = pin(project.root(), &root)?;
        // A missing UUID should not be reported as corrupt solely because its
        // lock files were never created or removed during old maintenance.
        let _probe = pin(project.root(), &root.join(id))?;
        drop(_probe);
        let lease = Lease::acquire(project, &root, id, Instant::now() + WAIT)?;
        let v = manifest(&lease, id)?;
        let bytes = lease.read("source.bin", SOURCE_CAP)?;
        let header = bytes
            .iter()
            .position(|b| !b.is_ascii_whitespace() && *b != 0x0b);
        if v["source_bytes"].as_u64() != Some(bytes.len() as u64)
            || v["source_sha256"] != hash(&bytes)
            || !header.is_some_and(|i| bytes[i..].starts_with(b"%PDF-"))
        {
            return Err(Failure::Unsafe);
        }
        Ok((
            v["filename"].as_str().ok_or(Failure::Unsafe)?.to_owned(),
            bytes,
        ))
    }
}
