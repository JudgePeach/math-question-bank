use base64::{engine::general_purpose::STANDARD, Engine};
use mathbank_core::paths::Project;
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::{
    collections::{BTreeMap, HashMap},
    io::{self, BufRead, BufReader, Read, Write},
    path::PathBuf,
    process::{Child, ChildStdin, Command, Stdio},
    sync::{
        atomic::{AtomicU64, Ordering},
        mpsc, Arc, Mutex,
    },
};

#[derive(Deserialize, Serialize)]
pub struct Request {
    pub path: String,
    pub method: String,
    pub headers: BTreeMap<String, String>,
    pub body: String,
}

#[derive(Serialize, Deserialize)]
pub struct Response {
    pub status: u16,
    pub headers: BTreeMap<String, String>,
    pub body: String,
}

struct InFlight {
    sender: mpsc::Sender<Response>,
    writes: bool,
}
type Pending = Arc<Mutex<Option<HashMap<u64, InFlight>>>>;
pub struct Bridge {
    pub root: Project,
    library: Option<mathbank_api::library::Library>,
    native_writes: AtomicU64,
    child: Mutex<Child>,
    input: Mutex<Option<ChildStdin>>,
    pending: Pending,
    serial: AtomicU64,
    settings: std::sync::RwLock<()>,
    pub startup: Value,
}

#[derive(Deserialize)]
struct Reply {
    id: u64,
    response: Response,
}

fn frame(input: &mut impl BufRead) -> io::Result<Vec<u8>> {
    let mut line = Vec::new();
    input
        .take(96 * 1024 * 1024 + 1)
        .read_until(b'\n', &mut line)?;
    if line.last() != Some(&b'\n') {
        return Err(io::ErrorKind::UnexpectedEof.into());
    }
    Ok(line)
}

impl Bridge {
    pub fn start(root: Project, python: PathBuf) -> io::Result<Self> {
        let library = if root
            .root()
            .file_name()
            .and_then(|s| s.to_str())
            .is_some_and(|s| s.starts_with("p5-"))
        {
            let library = mathbank_api::library::Library::open_lab(root.clone())
                .map_err(|_| io::Error::other("cannot open isolated writer"))?;
            let _ = library.retain_orphans();
            Some(library)
        } else {
            None
        };
        let mut command = Command::new(python);
        command
            .args(["-I", "-B", "-u", "-X", "utf8"])
            .arg(PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("sidecar.py"))
            .current_dir(root.root())
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::null());
        #[cfg(windows)]
        {
            use std::os::windows::process::CommandExt;
            command.creation_flags(0x08000000);
        }
        for (k, _) in std::env::vars_os() {
            let key = k.to_string_lossy().to_ascii_uppercase();
            if key.starts_with("MATHBANK_")
                || key.ends_with("_API_KEY")
                || key.ends_with("_TOKEN")
                || key.ends_with("_BASE_URL")
            {
                command.env_remove(k);
            }
        }
        let mut child = command.spawn()?;
        let mut output = BufReader::new(child.stdout.take().unwrap());
        let input = child.stdin.take().unwrap();
        let pending: Pending = Arc::new(Mutex::new(Some(HashMap::new())));
        let handlers = pending.clone();
        let (tx, rx) = mpsc::channel();
        std::thread::spawn(move || {
            if let Ok(bytes) = frame(&mut output) {
                if let Ok(mut data) = serde_json::from_slice::<Value>(&bytes) {
                    let _ = tx.send(data["startup"].take());
                }
            }
            drop(tx);
            while let Ok(bytes) = frame(&mut output) {
                let Ok(reply) = serde_json::from_slice::<Reply>(&bytes) else {
                    break;
                };
                if let Some(sender) = handlers
                    .lock()
                    .unwrap()
                    .as_mut()
                    .and_then(|h| h.remove(&reply.id))
                {
                    let _ = sender.sender.send(reply.response);
                }
            }
            handlers.lock().unwrap().take();
        });
        let startup = match rx.recv_timeout(std::time::Duration::from_secs(90)) {
            Ok(v) if v["__mathbankDesktop"] == true => v,
            _ => {
                drop(input);
                let _ = child.wait();
                return Err(io::Error::other("isolated service failed to start"));
            }
        };
        Ok(Self {
            root,
            library,
            native_writes: AtomicU64::new(0),
            child: Mutex::new(child),
            input: Mutex::new(Some(input)),
            pending,
            serial: AtomicU64::new(1),
            startup,
            settings: Default::default(),
        })
    }

    pub fn share_file(&self, id: &str) -> Result<std::fs::File, String> {
        self.library
            .as_ref()
            .ok_or("分享任务不可用")?
            .open_share_download(id)
            .map_err(|e| {
                e.1["message"]
                    .as_str()
                    .unwrap_or("无法读取分享包")
                    .to_owned()
            })
    }

    pub fn busy(&self) -> bool {
        self.library
            .as_ref()
            .is_some_and(|library| library.transfer_busy())
            || self.native_writes.load(Ordering::Acquire) > 0
            || self
                .pending
                .lock()
                .unwrap()
                .as_ref()
                .is_some_and(|p| p.values().any(|request| request.writes))
    }

    pub fn close(&self) {
        self.input.lock().unwrap().take();
        let _ = self.child.lock().unwrap().wait();
    }

    pub fn send(&self, req: Request) -> Result<Response, &'static str> {
        let path = req.path.split('?').next().unwrap_or("");
        if !matches!(
            req.method.as_str(),
            "GET" | "POST" | "PUT" | "PATCH" | "DELETE" | "HEAD"
        ) || !(path == "/healthz"
            || path.starts_with("/api/")
            || path.starts_with("/static/uploads/"))
            || path.contains(['\\', '#', '\r', '\n'])
            || path.split('/').any(|s| s == ".." || s == ".")
            || req.path.len() > 32768
            || req.body.len() > 90_000_000
            || req.headers.len() > 64
        {
            return Err("本地请求不受支持或文件过大");
        }
        if self.pending.lock().unwrap().is_none() {
            return Err("本地服务已断开，请重新打开试用库");
        }
        if let Some(library) = &self.library {
            if mathbank_api::library::transport::handles(&req.method, path) {
                let body = STANDARD.decode(&req.body).map_err(|_| "请求编码无效")?;
                if body.len() > 64 * 1024 * 1024 {
                    return Err("请求过大");
                }
                let content_type = req.headers.get("content-type").map_or("", String::as_str);
                let revision = req
                    .headers
                    .get("x-question-delete-revision")
                    .map(String::as_str);
                if req.method != "GET" {
                    self.native_writes.fetch_add(1, Ordering::AcqRel);
                }
                let result = library.dispatch(&req.method, &req.path, content_type, body, revision);
                if req.method != "GET" {
                    self.native_writes.fetch_sub(1, Ordering::AcqRel);
                }
                let role = if req.method == "GET" {
                    "x-mathbank-reader"
                } else {
                    "x-mathbank-writer"
                };
                let mut headers = BTreeMap::from([
                    ("content-type".to_owned(), result.content_type.to_owned()),
                    (role.to_owned(), "rust".to_owned()),
                    ("cache-control".to_owned(), "no-store".to_owned()),
                ]);
                // Only export evidence fields may cross the desktop IPC boundary.
                for (name, value) in result.headers {
                    let key = name.to_ascii_lowercase();
                    if matches!(
                        key.as_str(),
                        "content-disposition"
                            | "x-export-preflight-id"
                            | "x-word-native-formulas"
                            | "x-word-fallback-formulas"
                            | "x-word-failed-formulas"
                            | "x-word-missing-images"
                            | "x-word-answer-card-omitted"
                    ) && value.len() <= 2048
                        && !value.chars().any(char::is_control)
                    {
                        headers.insert(key, value);
                    }
                }
                return Ok(Response {
                    status: result.status,
                    headers,
                    body: STANDARD.encode(result.body),
                });
            }
        }
        if req.method == "GET" && path.starts_with("/api/questions") {
            let _read = self.settings.read().unwrap();
            if let Some(result) = self.read(&req.path) {
                return Ok(result);
            }
        }
        let _change = (req.method != "GET" && path.starts_with("/api/config/"))
            .then(|| self.settings.write().unwrap());
        let id = self.serial.fetch_add(1, Ordering::Relaxed);
        let (tx, rx) = mpsc::channel();
        let lost = "本地服务已断开，操作结果未知，请核对后再试";
        {
            let mut guard = self.pending.lock().unwrap();
            let waiting = guard.as_mut().ok_or(lost)?;
            if waiting.len() >= 32 {
                return Err("本地任务繁忙，请稍后重试");
            }
            let writes = !matches!(req.method.as_str(), "GET" | "HEAD") && path != "/api/heartbeat";
            waiting.insert(id, InFlight { sender: tx, writes });
        }
        let mut message = json!(req);
        message["id"] = id.into();
        let sent = {
            let mut pipe = self.input.lock().unwrap();
            pipe.as_mut()
                .is_some_and(|sink| writeln!(sink, "{message}").is_ok())
        };
        if !sent {
            self.input.lock().unwrap().take();
            self.pending.lock().unwrap().take();
            return Err(lost);
        }
        rx.recv().map_err(|_| lost)
    }

    fn read(&self, path: &str) -> Option<Response> {
        let meta: Value = serde_json::from_reader(BufReader::new(
            std::fs::File::open(self.root.custom_metadata()).ok()?,
        ))
        .ok()?;
        let active = meta["curriculum_version"].as_str()?;
        let db = mathbank_storage::readonly::ReadOnlyDatabase::open(self.root.database()).ok()?;
        let json = mathbank_search::web::request(db.connection(), path, active).ok()??;
        Some(Response {
            status: 200,
            headers: BTreeMap::from([
                ("content-type".into(), "application/json".into()),
                ("x-mathbank-reader".into(), "rust".into()),
            ]),
            body: STANDARD.encode(serde_json::to_vec(&json).ok()?),
        })
    }
}
