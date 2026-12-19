//! Python-free runtime shared by desktop IPC and the explicitly enabled web service.
use crate::library::{transport, Library, Problem};
use mathbank_core::{files, paths::Project};
use mathbank_storage::readonly::ReadOnlyDatabase;
use serde_json::{json, Value};
use std::sync::{
    atomic::{AtomicUsize, Ordering},
    Arc,
};
use uuid::Uuid;

pub const VERSION: &str = "3.1.1"; // Same visible version as the source transition tool.
pub const REPO: &str = "JudgePeach/math-question-bank";
pub const BODY_LIMIT: usize = 64 * 1024 * 1024;
const IN_FLIGHT: usize = 32;
pub const PAPER_CSS: &str = ".a4-paper-sheet{--paper-title-size:24.0000px;--paper-title-leading:32.0000px;--paper-subject-size:18.6667px;--paper-subject-leading:25.3333px;--paper-subtitle-size:14.0000px;--paper-subtitle-leading:21.3333px;--paper-section-size:14.6667px;--paper-section-leading:21.3333px;--paper-body-size:14.0000px;--paper-body-leading:28.3920px}";

#[derive(Clone)]
pub struct Runtime {
    library: Library,
    project_id: Arc<str>,
    instance_id: Uuid,
    pending: Arc<AtomicUsize>,
    writes: Arc<AtomicUsize>,
}

pub fn json_reply(status: u16, value: Value) -> transport::Response {
    export(status, "application/json", value.to_string().into_bytes())
}

fn export(status: u16, content_type: &'static str, body: Vec<u8>) -> transport::Response {
    transport::Response {
        status,
        headers: Vec::new(),
        content_type,
        body,
    }
}

fn failure(status: u16, detail: &str) -> transport::Response {
    json_reply(
        status,
        json!({"status":"error","message":detail,"detail":detail}),
    )
}

pub fn is_api(path: &str) -> bool {
    matches!(path, "/api" | "/healthz")
        || path.starts_with("/api/")
        || path.starts_with("/static/uploads/")
}

static SOURCE_ONLY: &[&str] = &[
    "/api/ocr",
    "/api/correct_tikz",
    "/api/ai/classify",
    "/api/ai/draw_tikz",
    "/api/ai/draw_tikz_from_image",
    "/api/ai/parse-paper",
    "/api/ai/manual-crop-pdf",
    "/api/ai/clear-temp-crops",
    "/api/upload/docx-task",
    "/api/upload/pdf-task",
    "/api/pdf-reuse",
    "/api/tasks",
    "/api/document-projects",
    "/api/paper/ai-select",
    "/api/version/check-update",
];

struct Active<'a>(&'a AtomicUsize);
impl Drop for Active<'_> {
    fn drop(&mut self) {
        self.0.fetch_sub(1, Ordering::Release);
    }
}

impl Runtime {
    pub fn open(project: Project) -> Result<Self, Problem> {
        let project_id = project
            .instance_id()
            .map_err(|_| Problem(400, Box::new(json!({"message":"题库路径无效"}))))?;
        let library = Library::open_native(project)?;
        // Do not inspect historical project files (or initialize missing
        // project locks) while searching for unregistered uploads at startup.
        // If an old project directory exists, or cannot be verified absent,
        // retain all files for explicit offline review instead.
        let old_projects = mathbank_document::DocumentPaths::from(library.project()).projects;
        if old_projects
            .symlink_metadata()
            .is_err_and(|e| e.kind() == std::io::ErrorKind::NotFound)
        {
            let _ = library.retain_orphans();
        }
        Ok(Self {
            library,
            project_id: project_id.into(),
            instance_id: Uuid::new_v4(),
            pending: Default::default(),
            writes: Default::default(),
        })
    }

    pub(crate) fn server_instance_id(&self) -> String {
        self.instance_id.simple().to_string()
    }

    pub fn library(&self) -> &Library {
        &self.library
    }

    pub fn busy(&self) -> bool {
        self.writes.load(Ordering::Acquire) > 0 || self.library.transfer_busy()
    }

    pub fn startup(&self, desktop: bool) -> Value {
        json!({
            "__mathbankDesktop":desktop,
            "__mathbankWriter":"rust",
            "__mathbankNativeOnly":true,
            "__serverInstanceId":self.server_instance_id(),
            "__qaEnabled":self.library.policy_snapshot().qa_enabled,
            "__pdfCloudOnly":true,
            "__processingLimits":self.library.policy_snapshot(),
            "__paperSolutionLines":{"px":21.84,"max":51},
            "__paperCss":PAPER_CSS,
            "__versionCode":self.library.metadata().ok()
                 .and_then(|meta|meta["curriculum_version"].as_str().map(str::to_owned))
                 .filter(|value| ["A","B","S","H","N","X"].contains(&value.as_str()))
                 .unwrap_or_else(||"A".into()),
        })
    }

    pub fn version(&self) -> Value {
        json!({
            "current_version":VERSION,"repo":REPO,
            "is_git_repo":self.library.project().root().join(".git").exists(),
            "server_instance_id":self.server_instance_id(),
            "project_instance_id":&*self.project_id,
        })
    }

    pub fn health(&self) -> Value {
        let project = self.library.project();
        let mut checks = json!({"database":false});
        if let Ok(db) = ReadOnlyDatabase::open(project.database()) {
            let c = db.connection();
            checks = json!({
                "database":c.query_row("SELECT 1", [], |r| r.get::<_, i64>(0)).ok() == Some(1),
                "schema_version":db.schema_version(),
                "foreign_keys":c.pragma_query_value(None,"foreign_keys",|r| r.get::<_, i64>(0)).ok() == Some(1),
                "journal_mode":c.pragma_query_value(None,"journal_mode",|r| r.get::<_, String>(0)).unwrap_or_default(),
            });
        }
        let mut dirs = json!({});
        for (name, path) in [
            ("uploads", project.root().join("static/uploads")),
            ("data_backup", project.data_backup()),
            (".system_generated", project.state()),
        ] {
            dirs[name] = json!({"exists":files::descend(project.root(), &path, false).is_ok()});
        }
        let ready = checks["database"] == true
            && checks["schema_version"] == 16
            && checks["foreign_keys"] == true
            && matches!(checks["journal_mode"].as_str(), Some("wal" | "delete"))
            && dirs
                .as_object()
                .unwrap()
                .values()
                .all(|d| d["exists"] == true);
        checks["journal_fallback"] = json!(checks["journal_mode"] == "delete");
        checks["directories"] = dirs;
        json!({
            "status":if ready {"ready"} else {"not_ready"},"ready":ready,"checks":checks,
            "errors":if ready {json!([])} else {json!(["database or directories unavailable"])},
            "server_instance_id":self.server_instance_id(),"project_instance_id":&*self.project_id,
            "pdf_inspector_version":null,
        })
    }

    pub(crate) fn web_solve(
        &self,
        content_type: &str,
        body: Vec<u8>,
        sink: &mut transport::SolveSink<'_>,
    ) -> transport::Response {
        let Some(_pending) = self.reserve() else {
            return failure(503, "本地任务繁忙，请稍后重试");
        };
        self.writes.fetch_add(1, Ordering::AcqRel);
        let _writing = Active(&self.writes);
        self.library.solve_with_sink(content_type, body, sink)
    }

    fn reserve(&self) -> Option<Active<'_>> {
        let mut n = self.pending.load(Ordering::Acquire);
        loop {
            if n >= IN_FLIGHT {
                return None;
            }
            match self
                .pending
                .compare_exchange_weak(n, n + 1, Ordering::AcqRel, Ordering::Acquire)
            {
                Ok(_) => return Some(Active(&self.pending)),
                Err(latest) => n = latest,
            }
        }
    }

    pub fn request(
        &self,
        method: &str,
        url: &str,
        content_type: &str,
        body: Vec<u8>,
        revision: Option<&str>,
    ) -> transport::Response {
        let path = url.split('?').next().unwrap_or_default();
        if !is_api(path)
            || !matches!(method, "GET" | "HEAD" | "POST" | "PUT" | "PATCH" | "DELETE")
            || url.len() > 32768
            || path.contains(['\\', '#', '\r', '\n'])
            || path.split('/').any(|p| matches!(p, ".." | "."))
        {
            return failure(400, "本地请求格式不正确");
        }
        if body.len() > BODY_LIMIT {
            return failure(413, "文件超过本地传输上限");
        }
        let Some(_pending) = self.reserve() else {
            return failure(503, "本地任务繁忙，请稍后重试");
        };
        let mut response = match (method, path) {
            ("GET" | "HEAD", "/healthz") => {
                let health = self.health();
                json_reply(if health["ready"] == true { 200 } else { 503 }, health)
            }
            ("GET" | "HEAD", "/api/version") => json_reply(200, self.version()),
            ("GET", "/api/desktop/busy") => json_reply(200, json!({"busy":self.busy()})),
            ("GET", "/api/storage/status") => {
                let configured = self
                    .library
                    .project()
                    .state()
                    .join("tiered_storage")
                    .join("config.json")
                    .exists();
                json_reply(
                    200,
                    json!({"enabled":false,"configured":configured,
                    "error": configured.then_some("外置资料仅支持停服维护，原配置未改动")}),
                )
            }
            ("POST", "/api/heartbeat") => json_reply(
                200,
                json!({"status":"success","timestamp":chrono::Utc::now().timestamp_millis() as f64/1000.0}),
            ),
            ("POST", "/api/shutdown") => failure(409, "请从桌面窗口或启动网页服务的终端退出"),
            ("GET", "/api/native-capabilities") => json_reply(
                200,
                json!({
                    "runtime":"rust","compatibility_complete":false,"source_only_routes":SOURCE_ONLY,
                    "mupdf":cfg!(feature="mupdf"),"paid_fallback":false,
                    "legacy_document_project_source_read":transport::historic_doc_read_enabled(&self.library),
                }),
            ),
            ("GET", path) if path.starts_with("/api/agent/") => {
                let meta = self.library.metadata().unwrap_or_default();
                let active = meta["curriculum_version"].as_str().unwrap_or("A");
                let (status, data) =
                    crate::agent_http::dispatch(self.library.project(), active, url);
                json_reply(status, data)
            }
            _ if transport::handles(method, path) => {
                let _writing = (!matches!(method, "GET" | "HEAD")).then(|| {
                    self.writes.fetch_add(1, Ordering::AcqRel);
                    Active(&self.writes)
                });
                self.library
                    .dispatch(method, url, content_type, body, revision)
            }
            _ if SOURCE_ONLY.iter().any(|p| {
                path == *p || path.strip_prefix(p).is_some_and(|t| t.starts_with('/'))
            }) =>
            {
                failure(
                    501,
                    "此旧版接口尚未完成原生兼容；没有运行 Python、上传文件或重复发送模型请求。",
                )
            }
            _ => failure(404, "未找到本地资源"),
        };
        if method == "HEAD" {
            response.body.clear();
        }
        if !response
            .headers
            .iter()
            .any(|(name, _)| name.eq_ignore_ascii_case("cache-control"))
        {
            response
                .headers
                .push(("cache-control".into(), "no-store".into()));
        }
        response.headers.push((
            if matches!(method, "GET" | "HEAD") {
                "x-mathbank-reader"
            } else {
                "x-mathbank-writer"
            }
            .into(),
            "rust".into(),
        ));
        response
    }
}

#[test]
fn startup_leaves_old_documents_and_aged_image_in_place() {
    use std::{
        fs::{self, FileTimes},
        time::{Duration, SystemTime},
    };
    let temp = tempfile::tempdir().unwrap();
    let project = mathbank_storage::native_library::create(&temp.path().join("native")).unwrap();
    let docs = mathbank_document::DocumentPaths::from(&project).projects;
    fs::create_dir_all(docs.join("pending-legacy")).unwrap();
    let manifest = docs.join("pending-legacy").join("project.json");
    fs::write(&manifest, b"retained bytes").unwrap();
    let image = project
        .root()
        .join("static/uploads/0123456789abcdef0123456789abcdef.png");
    fs::create_dir_all(image.parent().unwrap()).unwrap();
    fs::write(&image, b"historical input").unwrap();
    fs::File::options()
        .write(true)
        .open(&image)
        .unwrap()
        .set_times(FileTimes::new().set_modified(SystemTime::now() - Duration::from_secs(7200)))
        .unwrap();
    let runtime = Runtime::open(project).unwrap();
    assert_eq!(runtime.health()["ready"], true);
    assert_eq!(fs::read(image).unwrap(), b"historical input");
    assert_eq!(fs::read(manifest).unwrap(), b"retained bytes");
    assert!(!docs.join(".locks").exists());
}
