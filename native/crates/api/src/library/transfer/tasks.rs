//! A UUID denotes a single immutable operation. Reconnect never submits work.
use super::task_contract::{self as wire, Confirmation};
use super::*;
use crate::library::transport::Response;
use std::sync::OnceLock;
use std::time::{Duration, SystemTime};
use tokio::runtime::{Builder, Runtime};

fn pool() -> Result<&'static Runtime> {
    static POOL: OnceLock<Option<Runtime>> = OnceLock::new();
    POOL.get_or_init(|| {
        Builder::new_multi_thread()
            .worker_threads(1)
            .max_blocking_threads(2)
            .enable_time()
            .thread_name("library-transfer")
            .build()
            .ok()
    })
    .as_ref()
    .ok_or_else(|| error(503, "无法启动分享任务"))
}
fn identifier(s: &str) -> Result<String> {
    let id = Uuid::parse_str(s).map_err(|_| invalid())?.to_string();
    if !s.eq_ignore_ascii_case(&id) {
        return Err(invalid());
    }
    Ok(id)
}
const UPLOAD_TTL: u64 = 600;
const DOWNLOAD_TTL: u64 = 7 * 24 * 3600;
const RECEIVE_PREFIX: &str = "receive-v1-";
const RECEIVE_SUFFIX: &str = ".zip.tmp";
const RECEIVE_RANDOM: usize = 16;
fn now() -> u64 {
    SystemTime::now()
        .duration_since(SystemTime::UNIX_EPOCH)
        .unwrap_or_default()
        .as_secs()
}
fn write(dir: &Path, state: &Value) -> Result<()> {
    let mut item = state.clone();
    item["updated_at"] = now().into();
    files::atomic(&dir.join("state.json"), item.to_string().as_bytes(), true).map_err(disk)
}
fn expire(dir: &Path, state: &mut Value, startup: bool) -> Result<()> {
    let age = now().saturating_sub(state["updated_at"].as_u64().unwrap_or_default());
    let upload = state["operation"] == "import"
        && state["status"] == "awaiting_confirmation"
        && (age >= UPLOAD_TTL || startup);
    let download = state["operation"] == "export"
        && state["status"] == "completed"
        && startup
        && age >= DOWNLOAD_TTL;
    if upload || download {
        state["status"] = "failed".into();
        state["error"] =
            json!({"code":"expired","message":"分享包暂存已失效，请重新选择文件或导出。"});
        write(dir, state)?;
    }
    if upload || download || (startup && state["operation"] == "import") {
        let _ = fs::remove_file(archive(dir));
    }
    Ok(())
}
fn no_content() -> Response {
    Response {
        headers: vec![],
        status: 204,
        body: vec![],
        content_type: "application/json",
    }
}
fn read(dir: &Path, id: &str, running: bool) -> Result<Value> {
    let data =
        files::read(&dir.join("state.json"), 65536).map_err(|_| error(404, "未找到分享任务"))?;
    let mut v: Value = serde_json::from_slice(&data).map_err(|_| invalid())?;
    if v["task_id"] != id || !matches!(text(&v, "operation"), "import" | "export") {
        return Err(invalid());
    }
    if !running && matches!(text(&v, "status"), "queued" | "running" | "committing") {
        v["status"] = if v["operation"] == "import" {
            "unknown"
        } else {
            "interrupted"
        }
        .into();
        v["error"] = json!({"message":"上次任务中断，请核对题库后再操作。"});
        write(dir, &v)?;
    }
    if !running {
        expire(dir, &mut v, false)?;
    }
    Ok(v)
}
fn archive(dir: &Path) -> PathBuf {
    dir.join("library.zip")
}
fn download(path: &Path) -> Result<Response> {
    let bytes = files::read(path, 64 << 20)
        .map_err(|_| error(413, "分享包无法读取或超过 64 MiB，请用原生命令行导出"))?;
    Ok(Response {
        headers: Vec::new(),
        status: 200,
        content_type: "application/zip",
        body: bytes,
    })
}
struct StagedImport {
    file: tempfile::NamedTempFile,
    digest: String,
}
struct Active {
    registered: bool,
    service: Library,
    id: String,
}
impl Drop for Active {
    fn drop(&mut self) {
        if !self.registered {
            return;
        }
        if let Ok(mut running) = self.service.transfers.lock() {
            running.remove(&self.id);
        }
    }
}
impl Active {
    fn mark_running(&self, dir: &Path, state: &mut Value, import: bool) -> Result<()> {
        // Match the receipt registration, duplicate lookup, status poll, and
        // final publication. Windows can reject atomic replacement while the
        // reader still has state.json open; do not drop the active job with a
        // queued receipt just because a same-process client looked it up.
        let _active = self.service.transfers.lock().map_err(|_| invalid())?;
        state["status"] = "running".into();
        state["stage"] = if import { "validating" } else { "reading" }.into();
        write(dir, state)
    }

    fn run(
        mut self,
        dir: PathBuf,
        mut state: Value,
        options: Value,
        confirm: Option<String>,
    ) -> Result<()> {
        let path = archive(&dir);
        let import = state["operation"] == "import";
        self.mark_running(&dir, &mut state, import)?;
        let result = if import {
            self.service
                .checked_import(&path, confirm.as_deref(), state["digest"].as_str())
        } else {
            self.service.export_share(&path, &options)
        };
        match result {
            Ok(mut result) => {
                if import {
                    if let Some(m) = result.as_object_mut() {
                        m.remove("id_map");
                    }
                    if self.service.derive_files().is_err() {
                        result["backup_warnings"] = json!([{"message":"导入已提交，派生文件未能更新。请用 derive 命令重建。"}]);
                    }
                }
                state["status"] = "completed".into();
                state["result"] = result;
            }
            Err(Problem(_, mut data)) => {
                state["status"] = match text(&data, "code") {
                    "repeat_import" => {
                        data["staged_task_id"] = self.id.clone().into();
                        "awaiting_confirmation"
                    }
                    "commit_unknown" => "unknown",
                    _ => "failed",
                }
                .into();
                state["error"] = *data;
            }
        }
        let mut running = self.service.transfers.lock().map_err(|_| invalid())?;
        state["stage"] = state["status"].clone();
        write(&dir, &state)?;
        if import && state["status"] != "awaiting_confirmation" {
            let _ = fs::remove_file(path);
        }
        if state["status"] == "awaiting_confirmation" {
            let weak = Arc::downgrade(&self.service.transfers);
            let id = self.id.clone();
            pool()?.spawn(async move {
                tokio::time::sleep(Duration::from_secs(UPLOAD_TTL + 1)).await;
                if let Some(active) = weak.upgrade() {
                    if let Ok(active) = active.lock() {
                        if !active.contains_key(&id) && files::directory(&dir).is_ok() {
                            let _ = read(&dir, &id, false);
                        }
                    }
                }
            });
        }
        running.remove(&self.id);
        self.registered = false;
        Ok(())
    }
}

impl Library {
    pub(in crate::library) fn clean_tasks(&self) -> Result<()> {
        let root = self.task_root()?;
        let _guard = self.transfers.lock().map_err(|_| invalid())?;
        // The native writer lease guarantees that no receiver from the old
        // process still owns these files. Never traverse or clear other dirs.
        let receiving = self.receiving_path();
        if files::descend(self.project.root(), &receiving, false).is_ok() {
            for entry in fs::read_dir(&receiving).map_err(disk)?.take(4096).flatten() {
                let name = entry.file_name();
                let ours = name
                    .to_str()
                    .and_then(|s| s.strip_prefix(RECEIVE_PREFIX))
                    .and_then(|s| s.strip_suffix(RECEIVE_SUFFIX))
                    .is_some_and(|s| {
                        s.len() == RECEIVE_RANDOM && s.bytes().all(|b| b.is_ascii_alphanumeric())
                    });
                if ours
                    && entry
                        .path()
                        .symlink_metadata()
                        .is_ok_and(|meta| meta.is_file() && !files::linked(&meta))
                {
                    let _ = fs::remove_file(entry.path());
                }
            }
        }
        for entry in fs::read_dir(&root).map_err(disk)?.flatten() {
            let path = entry.path();
            let Some(id) = path.file_name().and_then(|s| s.to_str()) else {
                continue;
            };
            if identifier(id).is_err() || files::directory(&path).is_err() {
                continue;
            }
            if let Ok(mut state) = read(&path, id, false) {
                expire(&path, &mut state, true)?
            }
        }
        Ok(())
    }
    pub fn transfer_busy(&self) -> bool {
        self.transfers
            .lock()
            .map_or(true, |tasks| !tasks.is_empty())
    }
    fn task_root(&self) -> Result<PathBuf> {
        let dir = self.project.state().join("native-transfer");
        files::descend(self.project.root(), &dir, true).map_err(disk)?;
        Ok(dir)
    }
    fn receiving_path(&self) -> PathBuf {
        self.project.state().join("native-transfer-receiving")
    }
    fn new_share_spool(&self) -> std::io::Result<tempfile::NamedTempFile> {
        let dir = self.receiving_path();
        files::descend(self.project.root(), &dir, true)?;
        tempfile::Builder::new()
            .prefix(RECEIVE_PREFIX)
            .suffix(RECEIVE_SUFFIX)
            .rand_bytes(RECEIVE_RANDOM)
            .tempfile_in(dir)
    }
    pub(crate) fn web_share_spool(&self) -> std::io::Result<tempfile::NamedTempFile> {
        if mathbank_storage::native_library::verify(&self.project).is_err() {
            return Err(std::io::ErrorKind::PermissionDenied.into());
        }
        self.new_share_spool()
    }
    fn stage_ipc_share(&self, mut files: Vec<(String, String, Vec<u8>)>) -> Result<StagedImport> {
        let (key, filename, bytes) = files.pop().ok_or_else(invalid)?;
        if !files.is_empty()
            || key != "file"
            || bytes.is_empty()
            || bytes.len() > 512 << 20
            || !filename.to_ascii_lowercase().ends_with(".zip")
        {
            return Err(invalid());
        }
        let mut file = self.new_share_spool().map_err(disk)?;
        file.write_all(&bytes).map_err(disk)?;
        file.as_file().sync_all().map_err(disk)?;
        Ok(StagedImport {
            file,
            digest: hash(&bytes),
        })
    }
    pub(crate) fn accept_web_share_import(
        &self,
        background: bool,
        data: Value,
        file: tempfile::NamedTempFile,
        digest: String,
        stop: &std::sync::atomic::AtomicBool,
    ) -> Result<Response> {
        if stop.load(std::sync::atomic::Ordering::Acquire) {
            return Err(error(409, "分享包尚未交接，未开始导入。"));
        }
        // Body framing, field uniqueness, final digest and fsync were already
        // verified before this handoff. Later disconnects cannot undo it.
        self.accept_staged_share(background, data, StagedImport { file, digest })
    }
    fn accept_staged_share(
        &self,
        background: bool,
        data: Value,
        upload: StagedImport,
    ) -> Result<Response> {
        selector::only(
            &data,
            if background {
                "client_request_id confirm_repeat_sha256"
            } else {
                "confirm_repeat_sha256"
            },
        )?;
        let confirm = data["confirm_repeat_sha256"].as_str();
        if confirm.is_some_and(|s| s != upload.digest) {
            return Err(bad(
                "确认的摘要与本次上传的 ZIP 不一致，请重新选择并核对文件。",
            ));
        }
        if background {
            return self.submit("import", data, Some(upload), None);
        }
        let mut result = self.checked_import(upload.file.path(), confirm, Some(&upload.digest))?;
        if self.derive_files().is_err() {
            result["backup_warnings"] = json!([{"message":"派生文件未更新"}]);
        }
        Ok(Response::json(200, result))
    }
    fn task_snapshot(&self, id: &str) -> Result<(PathBuf, Value)> {
        let id = identifier(id)?;
        let dir = self.task_root()?.join(&id);
        let active = self.transfers.lock().map_err(|_| invalid())?;
        files::directory(&dir).map_err(|_| error(404, "未找到分享任务"))?;
        let v = read(&dir, &id, active.contains_key(&id))?;
        Ok((dir, v))
    }
    pub fn open_share_download(&self, id: &str) -> Result<fs::File> {
        self.open_http_share_download(id)
            .map(|(file, _, _, _)| file)
    }
    pub(crate) fn open_http_share_download(
        &self,
        id: &str,
    ) -> Result<(fs::File, u64, u64, String)> {
        let (dir, state) = self.task_snapshot(id)?;
        if state["operation"] != "export" || state["status"] != "completed" {
            return Err(error(409, "分享包尚未生成"));
        }
        let mut file = files::open(&archive(&dir)).map_err(|_| error(410, "分享包已失效"))?;
        let mut digest = Sha256::new();
        std::io::copy(&mut file, &mut digest).map_err(disk)?;
        let sha = format!("{:x}", digest.finalize());
        if state["result"]["archive_sha256"] != sha {
            return Err(bad("分享包校验失败"));
        }
        file.rewind().map_err(disk)?;
        let len = file.metadata().map_err(disk)?.len();
        let count = state["result"]["question_count"].as_u64().unwrap_or(0);
        Ok((file, len, count, sha))
    }
    fn export_share(&self, path: &Path, options: &Value) -> Result<Value> {
        let _gate = self.lifecycle.lock().map_err(|_| error(503, "题库忙"))?;
        let db = ReadOnlyDatabase::open(self.project.database()).map_err(|_| invalid())?;
        let ids = selector::export_ids(db.connection(), options)?;
        let meta = self.metadata()?;
        share::export(&self.project, path, text(&meta, "curriculum_version"), &ids).map_err(package)
    }
    fn submit(
        &self,
        op: &str,
        data: Value,
        upload: Option<StagedImport>,
        action: Option<(&str, bool)>,
    ) -> Result<Response> {
        let id = identifier(action.map_or_else(|| text(&data, "client_request_id"), |a| a.0))
            .map_err(|_| wire::wire_error(400, wire::REQUEST_ID))?;
        let pool = pool()?;
        let root = self.task_root()?;
        let dir = root.join(&id);
        let mut active = self.transfers.lock().map_err(|_| invalid())?;
        let digest = upload.as_ref().map(|upload| upload.digest.as_str());
        let hashes = wire::request_hashes(op, digest, &data);
        let mut confirm = data["confirm_repeat_sha256"].as_str().map(str::to_owned);
        let created = now();
        let mut state = json!({"task_id":id,"operation":op,"request_hash":hashes.stable,
            "digest":digest,"created_at":created,"updated_at":created,
            "current":0,"total":0,"stage_timings":{}});
        if dir.try_exists().map_err(disk)? {
            files::directory(&dir).map_err(disk)?;
            let in_flight = active.contains_key(&id);
            state = read(&dir, &id, in_flight)?;
            if let Some((_, delete)) = action {
                match wire::confirmation_plan(Some(&state), delete, in_flight) {
                    Confirmation::Confirm => {
                        files::open(&archive(&dir))
                            .map_err(|_| wire::wire_error(410, wire::EXPIRED))?;
                        confirm = Some(state["digest"].as_str().ok_or_else(invalid)?.to_owned());
                        state["confirmed_staged_import"] = true.into();
                        state["error"] = Value::Null;
                    }
                    Confirmation::Cancel => {
                        state["status"] = "failed".into();
                        state["confirmation_cancelled"] = true.into();
                        state["error"] = json!({"message":"已取消重复导入"});
                        write(&dir, &state)?;
                        let _ = fs::remove_file(archive(&dir));
                        return Ok(no_content());
                    }
                    Confirmation::Replay => {
                        return Ok(Response::json(200, wire::public_task(&state)));
                    }
                    Confirmation::NoContent => return Ok(no_content()),
                    Confirmation::Gone => return Err(wire::wire_error(410, wire::EXPIRED)),
                    Confirmation::Conflict => return Err(wire::wire_error(409, wire::ACCEPTED)),
                }
            } else {
                if state["operation"] != op
                    || !state["request_hash"]
                        .as_str()
                        .is_some_and(|saved| hashes.matches(saved))
                    || wire::cancelled_tombstone(&state)
                {
                    return Err(wire::wire_error(409, wire::INTENT_CONFLICT));
                }
                return Ok(Response::json(200, wire::public_task(&state)));
            }
        } else if let Some((_, delete)) = action {
            if delete {
                return Ok(no_content());
            }
            return Err(wire::wire_error(410, wire::EXPIRED));
        }
        if let Some((other, _)) = active.iter().find(|(_, kind)| kind.as_str() == op) {
            let mut conflict = error(409, "已有同类分享任务正在执行");
            if op == "import" {
                conflict.1["active_task_id"] = other.as_str().into();
                conflict.1["code"] = "active_import".into();
            }
            return Err(conflict);
        }
        let just_installed = upload.is_some();
        if let Some(upload) = upload {
            fs::create_dir(&dir).map_err(disk)?;
            // The spool is on the same validated project volume. A ZIP only
            // becomes a task input after fsync and a no-clobber rename.
            if let Err(e) = upload.file.persist_noclobber(archive(&dir)) {
                let _ = fs::remove_dir(&dir);
                return Err(disk(e.error));
            }
        } else {
            files::descend(self.project.root(), &dir, true).map_err(disk)?;
        }
        state["status"] = "queued".into();
        state["stage"] = "queued".into();
        state["updated_at"] = now().into();
        if let Err(problem) = write(&dir, &state) {
            // If a receipt may already exist, preserve it and the archive for
            // normal restart/unknown reconciliation. Otherwise remove only
            // the single input and empty directory just created by this call.
            if just_installed
                && matches!(dir.join("state.json").symlink_metadata(),
                Err(e) if e.kind() == std::io::ErrorKind::NotFound)
                && files::directory(&dir).is_ok()
            {
                let _ = fs::remove_file(archive(&dir));
                let _ = fs::remove_dir(&dir);
            }
            return Err(problem);
        }
        active.insert(id.clone(), op.to_owned());
        let reply = wire::public_task(&state);
        let job = Active {
            registered: true,
            service: self.clone(),
            id,
        };
        pool.spawn_blocking(move || {
            let _ = job.run(dir, state, data, confirm);
        });
        Ok(Response::json(202, reply))
    }
    pub(in crate::library) fn share_request(
        &self,
        method: &str,
        route: &str,
        data: Value,
        files: Vec<(String, String, Vec<u8>)>,
    ) -> Result<Response> {
        let parts = route.split('/').collect::<Vec<_>>();
        if !files.is_empty() && !matches!(parts.as_slice(), ["import"] | ["tasks", "import"]) {
            return Err(invalid());
        }
        match (method, parts.as_slice()) {
            ("POST", ["preview" | "select-ids"]) => Ok(Response::json(
                200,
                selector::select(self, &data, route == "select-ids")?,
            )),
            ("POST", ["export"]) => {
                selector::only(&data, "question_ids source_keywords")?;
                let dir = tempfile::tempdir_in(self.task_root()?).map_err(disk)?;
                let file = archive(dir.path());
                self.export_share(&file, &data)?;
                download(&file)
            }
            ("POST", ["import"] | ["tasks", "import"]) => self.accept_staged_share(
                route == "tasks/import",
                data,
                self.stage_ipc_share(files)?,
            ),
            ("POST", ["tasks", "export"]) => {
                wire::validate_export(&data)?;
                self.submit("export", data, None, None)
            }
            ("POST" | "DELETE", ["tasks", id, "confirm-import"]) => {
                self.submit("import", Value::Null, None, Some((id, method == "DELETE")))
            }
            ("GET", ["tasks", id]) => {
                identifier(id).map_err(|_| wire::wire_error(400, wire::REQUEST_ID))?;
                let state = self
                    .task_snapshot(id)
                    .map_err(|e| {
                        if e.0 == 404 {
                            wire::wire_error(404, wire::NOT_FOUND)
                        } else {
                            e
                        }
                    })?
                    .1;
                if wire::cancelled_tombstone(&state) {
                    return Err(wire::wire_error(404, wire::NOT_FOUND));
                }
                Ok(Response::json(200, wire::public_task(&state)))
            }
            ("GET", ["tasks", id, "download"]) => {
                let mut file = self.open_share_download(id)?;
                if file.metadata().map_err(disk)?.len() > 64 << 20 {
                    return Err(error(413, "请使用桌面另存为"));
                }
                let mut bytes = Vec::new();
                std::io::Read::read_to_end(&mut file, &mut bytes).map_err(disk)?;
                Ok(Response {
                    headers: Vec::new(),
                    status: 200,
                    content_type: "application/zip",
                    body: bytes,
                })
            }
            _ => Err(error(404, "未找到分享任务")),
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn publishing_running_waits_for_a_live_receipt_reader() {
        let lab = tempfile::tempdir().unwrap();
        let project =
            mathbank_storage::native_library::create(&lab.path().join("synthetic")).unwrap();
        let service = Library::open_native(project).unwrap();
        let id = Uuid::new_v4().to_string();
        let dir = service.task_root().unwrap().join(&id);
        fs::create_dir(&dir).unwrap();
        let state = json!({"task_id":id,"operation":"import","status":"queued","stage":"queued"});
        write(&dir, &state).unwrap();

        let mut reader_guard = service.transfers.lock().unwrap();
        reader_guard.insert(id.clone(), "import".into());
        let job = Active {
            registered: false,
            service: service.clone(),
            id: id.clone(),
        };
        #[cfg(windows)]
        let held_file = {
            use std::os::windows::fs::OpenOptionsExt;
            let file = fs::OpenOptions::new()
                .read(true)
                .share_mode(1) // FILE_SHARE_READ: no replacement while this reader is open.
                .open(dir.join("state.json"))
                .unwrap();
            assert!(write(&dir, &json!({"status":"running"})).is_err());
            file
        };
        let (started_tx, started_rx) = std::sync::mpsc::channel();
        let (finished_tx, finished_rx) = std::sync::mpsc::channel();
        std::thread::scope(|scope| {
            let workdir = dir.clone();
            scope.spawn(move || {
                let mut state = state;
                started_tx.send(()).unwrap();
                finished_tx
                    .send(job.mark_running(&workdir, &mut state, true))
                    .unwrap();
            });
            let started = started_rx.recv_timeout(Duration::from_secs(5));
            let while_reading = finished_rx.recv_timeout(Duration::from_millis(150));
            let snapshot = read(&dir, &id, true);
            #[cfg(windows)]
            drop(held_file);
            drop(reader_guard);
            started.unwrap();
            assert!(matches!(
                while_reading,
                Err(std::sync::mpsc::RecvTimeoutError::Timeout)
            ));
            assert_eq!(snapshot.unwrap()["status"], "queued");
            finished_rx
                .recv_timeout(Duration::from_secs(5))
                .unwrap()
                .unwrap();
        });
        assert_eq!(service.task_snapshot(&id).unwrap().1["status"], "running");
    }
}
