//! Narrow Windows-only access to previously retained local document projects.
//! These GETs never create lock files, hydrate cold storage, touch a manifest,
//! load runtime/task content, or run a provider. Detail projects an already
//! saved draft or its original baseline under the established historical lock.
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
        Route::Detail(id) if id_valid(id) => {
            windows::detail(&library.project, id).map_or_else(windows::reply, |detail| {
                let mut result = Response::json(200, detail);
                result.headers.extend([
                    ("cache-control".into(), "private, no-store".into()),
                    ("x-content-type-options".into(), "nosniff".into()),
                ]);
                result
            })
        }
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
    pub(super) fn detail(_: &Project, _: &str) -> std::result::Result<Value, ()> {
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
        cell::Cell,
        fs::{File, OpenOptions},
        io,
        os::windows::fs::OpenOptionsExt,
        path::{Component, Path, PathBuf},
        time::{Duration, Instant, SystemTime, UNIX_EPOCH},
    };

    const MANIFEST_CAP: u64 = 2 << 20;
    const SOURCE_CAP: u64 = 64 << 20;
    const DRAFT_CAP: u64 = 32 << 20;
    const MAX_DRAFT_ROWS: usize = 10_000;
    const MAX_STRUCTURAL_ITEMS: usize = 250_000;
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
            #[derive(Clone, Copy)]
            struct At<'a>(u8, &'a Cell<usize>);
            impl<'de> DeserializeSeed<'de> for At<'_> {
                type Value = Value;
                fn deserialize<D: Deserializer<'de>>(
                    self,
                    d: D,
                ) -> std::result::Result<Value, D::Error> {
                    let left = self.1.get();
                    if self.0 > 32 || left == 0 {
                        return Err(D::Error::custom("project JSON limit"));
                    }
                    self.1.set(left - 1);
                    d.deserialize_any(self)
                }
            }
            impl<'de> Visitor<'de> for At<'_> {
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
                    while let Some(v) = a.next_element_seed(At(self.0 + 1, self.1))? {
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
                        out.insert(key, a.next_value_seed(At(self.0 + 1, self.1))?);
                    }
                    Ok(out.into())
                }
            }
            At(0, &Cell::new(MAX_STRUCTURAL_ITEMS))
                .deserialize(d)
                .map(Self)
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
                // Frozen sync_task stores the task header as task-*.json but
                // the individually bounded parts as stage-*.json.
                || !valid_receipt(receipt, |s| receipt_name(s, "stage"))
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

    fn read_saved_draft(lease: &Lease, receipt: &Value, kind: &str) -> Read<Value> {
        let name = receipt["file"]
            .as_str()
            .filter(|value| receipt_name(value, kind))
            .ok_or(Failure::Unsafe)?;
        let size = receipt["bytes"]
            .as_u64()
            .filter(|bytes| (1..=DRAFT_CAP).contains(bytes))
            .ok_or(Failure::Unsafe)?;
        let bytes = lease.read(name, size)?;
        if bytes.len() as u64 != size || receipt["sha256"] != hash(&bytes) {
            return Err(Failure::Unsafe);
        }
        let Strict(value) = serde_json::from_slice(&bytes).map_err(|_| Failure::Unsafe)?;
        Ok(value)
    }

    fn strings(target: &mut Value, row: &Value, keys: &[&str]) -> Read<()> {
        for &key in keys {
            if let Some(value) = row.get(key) {
                if !value.is_null() && !value.is_string() {
                    return Err(Failure::Unsafe);
                }
                target[key] = value.clone();
            }
        }
        Ok(())
    }

    fn asset_url(url: &Value, registered: &HashSet<&str>) -> bool {
        url.as_str()
            .is_some_and(|s| valid_asset(s) && registered.contains(s))
    }

    fn asset_strings(value: &Value, registered: &HashSet<&str>, cap: usize) -> Read<Value> {
        let value = value
            .as_array()
            .filter(|list| list.len() <= cap)
            .ok_or(Failure::Unsafe)?;
        if !value.iter().all(|url| asset_url(url, registered)) {
            return Err(Failure::Unsafe);
        }
        Ok(json!(value))
    }

    fn project_tikz(rows: &Value, registered: &HashSet<&str>) -> Read<Value> {
        let rows = rows
            .as_array()
            .filter(|list| list.len() <= 100)
            .ok_or(Failure::Unsafe)?;
        let mut out = Vec::with_capacity(rows.len());
        for row in rows {
            if !row.is_object() || !asset_url(&row["image_path"], registered) {
                return Err(Failure::Unsafe);
            }
            let mut next = json!({"image_path": row["image_path"]});
            strings(&mut next, row, &["id", "tikz_code", "instruction"])?;
            if let Some(path) = row.get("reference_image_path") {
                if !path.is_null() && path != "" && !asset_url(path, registered) {
                    return Err(Failure::Unsafe);
                }
                next["reference_image_path"] = path.clone();
            }
            out.push(next);
        }
        Ok(json!(out))
    }

    fn project_question(row: &Value, registered: &HashSet<&str>) -> Read<Value> {
        if !row["content"].is_string() || !row.is_object() {
            return Err(Failure::Unsafe);
        }
        let mut next = json!({});
        strings(
            &mut next,
            row,
            &[
                "content",
                "answer_markdown",
                "review",
                "source",
                "question_type",
                "difficulty",
                "category_compulsory",
                "category_chapter",
                "category_knowledge",
                "figure_align",
                "figure_size",
                "tikz_code",
                "project_card_id",
                "source_item_id",
                "import_item_id",
            ],
        )?;
        for key in [
            "saved",
            "modifiedAfterSave",
            "document_import_selected",
            "document_import_fields_saved",
            "document_import_source_edited",
            "figure_align_custom",
        ] {
            if let Some(value) = row.get(key) {
                if !value.is_boolean() && !value.is_null() {
                    return Err(Failure::Unsafe);
                }
                next[key] = value.clone();
            }
        }
        for key in [
            "source_number",
            "saved_id",
            "savedQuestionId",
            "related_question_id",
        ] {
            if let Some(value) = row.get(key) {
                if !value.is_string()
                    && !value.is_null()
                    && !value.as_u64().is_some_and(|n| n <= 9_007_199_254_740_991)
                {
                    return Err(Failure::Unsafe);
                }
                next[key] = value.clone();
            }
        }
        if let Some(value) = row.get("image_paths").filter(|v| !v.is_null()) {
            next["image_paths"] = asset_strings(value, registered, 500)?;
        }
        if let Some(value) = row.get("tikz_reference_image_path") {
            if !value.is_null() && value != "" && !asset_url(value, registered) {
                return Err(Failure::Unsafe);
            }
            next["tikz_reference_image_path"] = value.clone();
        }
        for key in ["content_tikz_assets", "answer_tikz_assets"] {
            if let Some(value) = row.get(key).filter(|v| !v.is_null()) {
                next[key] = project_tikz(value, registered)?;
            }
        }
        if let Some(value) = row.get("image_layouts").filter(|v| !v.is_null()) {
            let entries = value
                .as_object()
                .filter(|m| m.len() <= 200)
                .ok_or(Failure::Unsafe)?;
            let mut layouts = json!({});
            for (path, layout) in entries {
                if !valid_asset(path) || !registered.contains(path.as_str()) || !layout.is_object()
                {
                    return Err(Failure::Unsafe);
                }
                let mut next = json!({});
                strings(&mut next, layout, &["align", "size"])?;
                layouts[path] = next;
            }
            next["image_layouts"] = layouts;
        }
        // Only display-safe pedagogical selectors, never entire metadata or
        // saved request/report objects nested inside a card.
        for key in ["tags", "sub_knowledge", "referenced_images"] {
            if let Some(value) = row.get(key) {
                if !value.is_null()
                    && !value.is_string()
                    && !value
                        .as_array()
                        .is_some_and(|rows| rows.len() <= 500 && rows.iter().all(Value::is_string))
                {
                    return Err(Failure::Unsafe);
                }
                next[key] = value.clone();
            }
        }
        if let Some(value) = row.get("knowledge_points").filter(|v| !v.is_null()) {
            let values = value
                .as_array()
                .filter(|rows| rows.len() <= 500)
                .ok_or(Failure::Unsafe)?;
            let mut points = Vec::with_capacity(values.len());
            for item in values {
                if item.is_string() {
                    points.push(item.clone());
                    continue;
                }
                if !item.is_object() {
                    return Err(Failure::Unsafe);
                }
                let mut point = json!({});
                strings(
                    &mut point,
                    item,
                    &[
                        "code",
                        "name",
                        "role",
                        "status",
                        "source",
                        "version_code",
                        "compulsory",
                        "chapter",
                        "knowledge",
                    ],
                )?;
                points.push(point);
            }
            next["knowledge_points"] = json!(points);
        }
        Ok(next)
    }

    fn page_number(value: &Value) -> Read<u64> {
        value
            .as_u64()
            .filter(|n| (1..=1_000_000).contains(n))
            .ok_or(Failure::Unsafe)
    }

    fn project_draft(draft: &Value, manifest: &Value) -> Read<Value> {
        let registered: HashSet<&str> = manifest["temp_assets"]
            .as_array()
            .ok_or(Failure::Unsafe)?
            .iter()
            .filter_map(Value::as_str)
            .collect();
        if registered.len() > MAX_ASSETS {
            return Err(Failure::Unsafe);
        }
        let pages = |key: &str| -> Read<&[Value]> {
            match draft.get(key) {
                None | Some(Value::Null) => Ok(&[]),
                Some(value) => value
                    .as_array()
                    .filter(|v| v.len() <= MAX_DRAFT_ROWS)
                    .map(Vec::as_slice)
                    .ok_or(Failure::Unsafe),
            }
        };
        let title = match draft.get("paperTitle") {
            None => &manifest["title"],
            Some(v) => v,
        };
        if !title.as_str().is_some_and(|s| s.chars().count() <= 1000) || !draft.is_object() {
            return Err(Failure::Unsafe);
        }
        let questions = draft["questions"]
            .as_array()
            .filter(|list| list.len() <= MAX_DRAFT_ROWS)
            .ok_or(Failure::Unsafe)?
            .iter()
            .map(|row| project_question(row, &registered))
            .collect::<Read<Vec<_>>>()?;
        let mut numbers = HashSet::new();
        for value in pages("pageNumbers")? {
            if !numbers.insert(page_number(value)?) {
                return Err(Failure::Unsafe);
            }
        }
        numbers.clear();
        let edits = pages("page_edits")?
            .iter()
            .map(|row| {
                let number = page_number(&row["page_number"])?;
                let markdown = row["markdown"].as_str().ok_or(Failure::Unsafe)?;
                if !numbers.insert(number) {
                    return Err(Failure::Unsafe);
                }
                Ok(json!({"page_number":number, "markdown":markdown}))
            })
            .collect::<Read<Vec<_>>>()?;
        let images = pages("pageImages")?;
        if !images
            .iter()
            .all(|url| url.is_null() || url == "" || asset_url(url, &registered))
        {
            return Err(Failure::Unsafe);
        }
        Ok(
            json!({"paperTitle":title, "questions":questions, "pageImages":images,
                  "pageNumbers":pages("pageNumbers")?, "page_edits":edits}),
        )
    }

    pub(super) fn detail(project: &Project, id: &str) -> Read<Value> {
        let root = DocumentPaths::from(project).projects;
        let _pins = pin(project.root(), &root)?;
        // Match source: absent UUID is 404; missing or unsafe established
        // lock files for a retained project are 409 rather than auto-created.
        drop(pin(project.root(), &root.join(id))?);
        let deadline = Instant::now() + WAIT;
        let lease = Lease::acquire(project, &root, id, deadline)?;
        let v = manifest(&lease, id)?;
        let (kind, draft) = if !v["draft"].is_null() && v["revision"] != 0 {
            ("saved", read_saved_draft(&lease, &v["draft"], "draft")?)
        } else if !v["draft"].is_null() || v["revision"] != 0 {
            return Err(Failure::Unsafe);
        } else if !v["baseline"].is_null() {
            (
                "baseline",
                read_saved_draft(&lease, &v["baseline"], "baseline")?,
            )
        } else {
            ("empty", json!({"questions":[]}))
        };
        let mut result = metadata(&v);
        let mut asset_budget = MAX_ASSETS;
        result["total_bytes"] = v["total_bytes"]
            .as_u64()
            .ok_or(Failure::Unsafe)?
            .checked_add(extra_bytes(project, &v, &mut asset_budget, deadline)?)
            .ok_or(Failure::Unsafe)?
            .into();
        result["draft"] = project_draft(&draft, &v)?;
        result["draft_origin"] = kind.into();
        result["read_only"] = true.into();
        result["can_resume"] = false.into();
        result["recovery_warning"] = "仅投影已保留的题目与逐页稿；未读取后台任务、诊断或其他未验证字段，不会续期或写回原工程。".into();
        Ok(result)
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
