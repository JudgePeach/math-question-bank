//! Only retire candidates after commit. A missing manifest, malformed history
//! or busy project leaves files in place for the next maintenance pass.
use super::*;
use mathbank_assets::{lifecycle, reader, Assets};
use mathbank_core::files;
use mathbank_document::{lease::ProjectLease, DocumentPaths};
use mathbank_search::details;
use std::time::Duration;

fn conservative_refs(c: &Connection, only: Option<i64>) -> Result<HashSet<String>> {
    let select = "SELECT image_paths,content,answer_markdown,review,content_tikz_assets,
        answer_tikz_assets,tikz_reference_image_path FROM questions";
    let mut stmt = c.prepare(&if only.is_some() {
        format!("{select} WHERE id=?")
    } else {
        select.into()
    })?;
    let mut rows = stmt.query(rusqlite::params_from_iter(only))?;
    let mut refs = HashSet::new();
    static URL: std::sync::LazyLock<regex::Regex> = std::sync::LazyLock::new(|| {
        regex::Regex::new(r"/static/uploads/[a-zA-Z0-9_./-]+").unwrap()
    });
    while let Some(row) = rows.next()? {
        let mut q = json!({});
        for (i, key) in [
            "image_paths",
            "content",
            "answer_markdown",
            "review",
            "content_tikz_assets",
            "answer_tikz_assets",
            "tikz_reference_image_path",
        ]
        .iter()
        .enumerate()
        {
            let v = row.get::<_, Option<String>>(i)?.unwrap_or_default();
            if matches!(i, 0 | 4 | 5) {
                if v.is_empty() {
                    continue;
                }
                let items: Vec<Value> = serde_json::from_str(&v).map_err(|_| invalid())?;
                for item in &items {
                    if i == 0 && !item.is_string()
                        || i != 0
                            && (!item.is_object()
                                || ["reference_image_path", "image_path"]
                                    .iter()
                                    .any(|k| !item[k].is_null() && !item[k].is_string()))
                    {
                        return Err(invalid());
                    }
                }
                q[key] = Value::Array(items);
            } else if v.contains("static/uploads/") || i == 6 {
                if matches!(i, 1 | 2) {
                    for hit in URL.find_iter(&v) {
                        refs.insert(hit.as_str().to_owned());
                    }
                }
                q[key] = v.into();
            }
        }
        refs.extend(details::image_roles(&q).into_keys());
    }
    Ok(refs)
}
fn project_refs(p: &Project, refs: &mut HashSet<String>) -> std::io::Result<Vec<ProjectLease>> {
    let projects = DocumentPaths::from(p).projects;
    let mut leases = vec![];
    if !projects.try_exists()? {
        return Ok(leases);
    }
    files::descend(p.root(), &projects, false)?;
    for entry in fs::read_dir(&projects)? {
        let entry = entry?;
        let key = entry.file_name();
        let id = key.to_str().ok_or_else(files::invalid)?;
        if id == ".locks" {
            continue;
        }
        if id == ".trash" {
            files::directory(&entry.path())?;
            if fs::read_dir(entry.path())?.next().is_some() {
                return Err(files::invalid());
            }
            continue;
        }
        let lease = ProjectLease::acquire(p, id, false)?;
        let data: Value = serde_json::from_slice(&files::read(
            &lease.directory.join("manifest.json"),
            4 << 20,
        )?)?;
        if data["schema"] != 1 || data["project_id"] != id || !data["revision"].is_u64() {
            return Err(files::invalid());
        }
        for key in ["source", "curriculum", "baseline", "draft", "task"] {
            if data[key].is_null() && !matches!(key, "source" | "curriculum") {
                continue;
            }
            check_blob(&lease, &data[key])?;
        }
        for key in ["stages", "task_parts"] {
            for blob in data[key].as_object().ok_or_else(files::invalid)?.values() {
                check_blob(&lease, blob)?;
            }
        }
        for url in data["temp_assets"].as_array().ok_or_else(files::invalid)? {
            let path = url.as_str().ok_or_else(files::invalid)?;
            let (_, url, _) = reader::resolve(&Assets::from(p), path).ok_or_else(files::invalid)?;
            refs.insert(url);
        }
        leases.push(lease);
    }
    Ok(leases)
}
fn check_blob(lease: &ProjectLease, item: &Value) -> std::io::Result<()> {
    let name = text(item, "file");
    if !reader::component(name) {
        return Err(files::invalid());
    }
    let mut f = files::open(&lease.directory.join(name))?;
    let mut digest = Sha256::new();
    if f.metadata()?.len() != item["bytes"].as_u64().ok_or_else(files::invalid)?
        || std::io::copy(&mut f, &mut digest)? != f.metadata()?.len()
        || item["sha256"] != format!("{:x}", digest.finalize())
    {
        return Err(files::invalid());
    }
    Ok(())
}

impl Library {
    pub(super) fn before_change(&self, id: i64) -> HashSet<String> {
        ReadOnlyDatabase::open(self.project.database())
            .ok()
            .and_then(|db| conservative_refs(db.connection(), Some(id)).ok())
            .unwrap_or_default()
    }
    pub(super) fn retire(&self, candidates: HashSet<String>, startup: bool) -> Result<usize> {
        if candidates.is_empty() {
            return Ok(0);
        }
        let a = Assets::from(&self.project);
        // Never treat a managed cache as an ordinary orphan.
        let managed = a.tiered.join("config.json").try_exists().unwrap_or(true);
        if managed && startup {
            return Ok(0);
        }
        let db = ReadOnlyDatabase::open(self.project.database()).map_err(|_| invalid())?;
        let mut live = conservative_refs(db.connection(), None)?;
        let _leases = project_refs(&self.project, &mut live).map_err(|_| invalid())?;
        let protected = live
            .iter()
            .map(|s| s.to_ascii_lowercase())
            .collect::<HashSet<_>>();
        let mut count = 0;
        for path in candidates {
            let Some((file, url, _)) = reader::resolve(&a, &path) else {
                continue;
            };
            if protected.contains(&url.to_ascii_lowercase())
                || transport::native_queue_protects_asset(&self.project, &url)
            {
                continue;
            }
            if managed {
                count +=
                    usize::from(mathbank_assets::tiered::retain_cold(&a, &file).unwrap_or(false));
                continue;
            }
            let reason = if !startup {
                "question-reference-removed"
            } else if url.starts_with("/static/uploads/tmp/") {
                "startup-temporary"
            } else {
                "startup-unregistered"
            };
            if lifecycle::quarantine(&a, &url, reason).is_ok() {
                count += 1;
            }
        }
        Ok(count)
    }
    /// Run before starting the compatibility process or accepting any requests.
    pub fn retain_orphans(&self) -> Result<usize> {
        let _gate = self.lifecycle.lock().map_err(|_| invalid())?;
        let a = Assets::from(&self.project);
        let mut candidates = HashSet::new();
        for (folder, age) in [("", 3600), ("tmp/", 600)] {
            let dir = a.uploads.join(folder);
            if !dir.try_exists().map_err(|_| invalid())? {
                continue;
            }
            files::descend(self.project.root(), &dir, false).map_err(|_| invalid())?;
            for entry in fs::read_dir(dir).map_err(|_| invalid())? {
                let entry = entry.map_err(|_| invalid())?;
                let name = entry.file_name();
                let Some(name) = name.to_str().filter(|n| reader::component(n)) else {
                    continue;
                };
                let meta = entry.path().symlink_metadata().map_err(|_| invalid())?;
                if meta.is_file()
                    && !files::linked(&meta)
                    && meta
                        .modified()
                        .ok()
                        .and_then(|m| m.elapsed().ok())
                        .is_some_and(|d| d > Duration::from_secs(age))
                {
                    candidates.insert(format!("/static/uploads/{folder}{name}"));
                }
            }
        }
        self.retire(candidates, true)
    }
}
