//! Transport-neutral library service. Only the lab launcher may create a writer.
use mathbank_core::paths::Project;
use mathbank_search::web;
use mathbank_storage::{
    readonly::ReadOnlyDatabase,
    writer::{Failure, Writer},
};
use rusqlite::{params, Connection, OptionalExtension};
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::{
    collections::{HashMap, HashSet},
    fs,
    sync::{Arc, Mutex},
};

mod classify_native;
mod curriculum;
mod exams;
mod knowledge;
mod lookups;
#[path = "native_queue_pdf.rs"]
mod native_queue_pdf;
#[path = "p7.rs"]
mod p7;
mod papers;
mod questions;
mod references;
mod retention;
mod selection;
mod settings;
mod transfer;
pub mod transport;
pub fn handles(method: &str, path: &str) -> bool {
    let Some(route) = path.trim_end_matches('/').strip_prefix("/api/") else {
        return false;
    };
    let parts: Vec<_> = route.split('/').collect();
    match (method, parts.as_slice()) {
        (
            "GET",
            ["questions" | "papers" | "stats" | "settings" | "categories" | "sources"
            | "knowledge-points"]
            | ["paper", "questions" | "reference-exams"]
            | ["config", "sub-knowledge"]
            | ["questions", "association-candidates"],
        )
        | ("POST", ["questions", "check-duplicates"] | ["format", "fractions"])
        | ("POST", ["paper", "local-select"] | ["settings", "save"])
        | ("GET" | "POST", ["config", "metadata"])
        | ("GET", ["config", "curriculum-presets", _])
        | ("POST", ["questions" | "knowledge-points"] | ["paper", "save"]) => true,
        ("GET" | "PUT" | "DELETE", ["questions", id])
        | ("GET" | "DELETE", ["papers", id])
        | ("GET", ["questions", id, "delete-impact" | "associated"])
        | ("DELETE", ["questions", id, "associated"])
        | ("POST", ["questions", id, "associate" | "figure_align" | "figure_layout"]) => {
            id.parse::<i64>().is_ok()
        }
        _ => false,
    }
}
fn stats(c: &Connection) -> Result<Value> {
    let mut data=c.query_row("SELECT count(*),count(*) FILTER(WHERE difficulty='normal'),
        count(*) FILTER(WHERE difficulty='easy_error'),count(*) FILTER(WHERE difficulty='challenge'),
        count(*) FILTER(WHERE difficulty='qiangji') FROM questions",[],|r|Ok(json!({"status":"success",
        "total_count":r.get::<_,i64>(0)?,"normal_count":r.get::<_,i64>(1)?,"easy_error_count":r.get::<_,i64>(2)?,
        "challenge_count":r.get::<_,i64>(3)?,"qiangji_count":r.get::<_,i64>(4)?,
        "compulsory_chapter_counts":{},"daily_adds":{}})))?;
    let mut stmt = c.prepare(
        "SELECT coalesce(nullif(category_compulsory,''),'未分类'),
        coalesce(nullif(category_chapter,''),'未分章节'),count(*) FROM questions GROUP BY 1,2",
    )?;
    let mut rows = stmt.query([])?;
    while let Some(r) = rows.next()? {
        data["compulsory_chapter_counts"][r.get::<_, String>(0)?][r.get::<_, String>(1)?] =
            r.get::<_, i64>(2)?.into();
    }
    let mut stmt=c.prepare("SELECT date(created_at,'+8 hours'),count(*) FROM questions WHERE created_at IS NOT NULL GROUP BY 1")?;
    let mut rows = stmt.query([])?;
    while let Some(r) = rows.next()? {
        data["daily_adds"][r.get::<_, String>(0)?] = r.get::<_, i64>(1)?.into()
    }
    Ok(data)
}

#[derive(Clone)]
pub struct Library {
    project: Project,
    writer: Arc<Writer>,
    p7: Arc<p7::Service>,
    policy: Arc<mathbank_core::config::Policy>,
    lifecycle: Arc<Mutex<()>>,
    transfers: Arc<Mutex<HashMap<String, String>>>,
    document_queue: Arc<Mutex<Option<uuid::Uuid>>>,
}
#[derive(Debug)]
pub struct Problem(pub u16, pub Box<Value>);
type Result<T> = std::result::Result<T, Problem>;
fn error(status: u16, msg: &str) -> Problem {
    Problem(
        status,
        Box::new(json!({"status":"error","message":msg,"detail":msg})),
    )
}
fn bad(msg: &str) -> Problem {
    error(400, msg)
}
fn missing() -> Problem {
    error(404, "未找到对应的题目")
}
fn invalid() -> Problem {
    bad("请求数据格式不正确")
}
impl From<Failure> for Problem {
    fn from(_: Failure) -> Self {
        error(503, "题库无法写入，请检查运行锁和存储空间")
    }
}
impl From<rusqlite::Error> for Problem {
    fn from(_: rusqlite::Error) -> Self {
        error(500, "数据库操作失败")
    }
}
fn hash(bytes: impl AsRef<[u8]>) -> String {
    format!("{:x}", Sha256::digest(bytes))
}
fn text<'a>(v: &'a Value, key: &str) -> &'a str {
    v[key].as_str().unwrap_or_default()
}
fn integer(v: &Value) -> Result<i64> {
    v.as_i64()
        .or_else(|| v.as_str()?.trim().parse().ok())
        .ok_or_else(invalid)
}
fn decode(v: &Value) -> Result<Value> {
    match v.as_str() {
        Some(s) => serde_json::from_str(s).map_err(|_| invalid()),
        None => Ok(v.clone()),
    }
}
fn array(v: &Value, max: usize) -> Result<&Vec<Value>> {
    v.as_array().filter(|a| a.len() <= max).ok_or_else(invalid)
}
fn success(msg: &str) -> Value {
    json!({"status":"success","message":msg})
}
impl Library {
    pub(crate) fn policy_snapshot(&self) -> &mathbank_core::config::Policy {
        &self.policy
    }
    pub fn project(&self) -> &Project {
        &self.project
    }
    pub fn open_lab(project: Project) -> Result<Self> {
        let writer = Writer::open_lab(&project)?;
        Self::with_writer(project, writer)
    }

    pub fn open_native(project: Project) -> Result<Self> {
        let writer = Writer::open_native(&project)?;
        for relative in ["static/uploads", "data_backup"] {
            mathbank_core::files::descend(project.root(), &project.root().join(relative), true)
                .map_err(|_| error(503, "题库目录不可用"))?;
        }
        Self::with_writer(project, writer)
    }

    fn with_writer(project: Project, writer: Writer) -> Result<Self> {
        let policy = settings::policy(&project)?;
        let service = Self {
            p7: Arc::new(p7::Service::open(&project, &policy)?),
            project,
            writer: Arc::new(writer),
            policy: Arc::new(policy),
            lifecycle: Default::default(),
            transfers: Default::default(),
            document_queue: Default::default(),
        };
        service.writer.write::<_, Problem>(|c| {
            curriculum::recover(c, &service.project)?;
            knowledge::seed(c)
        })?;
        let _ = service.clean_tasks();
        Ok(service)
    }
    pub fn external_storage(&self, action: mathbank_assets::tiered::Action<'_>) -> Result<Value> {
        let _gate = self.lifecycle.lock().map_err(|_| error(503, "题库忙"))?;
        mathbank_assets::tiered::maintain(&mathbank_assets::Assets::from(&self.project), action)
            .map_err(|e| error(503, &e.to_string()))
    }
    pub(crate) fn external_storage_status(&self) -> Value {
        // The application and CLI use this same gate around cache updates.
        // Keep their local sidecar activity out of the read-only snapshot.
        let Ok(_gate) = self.lifecycle.lock() else {
            return json!({"enabled":false,"configured":true,"error":"TieredStorageError"});
        };
        mathbank_assets::tiered::status(&mathbank_assets::Assets::from(&self.project))
    }
    pub(crate) fn metadata(&self) -> Result<Value> {
        match fs::read(self.project.custom_metadata()) {
            Ok(bytes) => serde_json::from_slice::<Value>(&bytes)
                .ok()
                .filter(Value::is_object)
                .ok_or_else(invalid),
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => {
                Ok(curriculum::preset("A")?["metadata"].take())
            }
            _ => Err(error(503, "无法读取教材设置")),
        }
    }
    pub fn request(
        &self,
        method: &str,
        url: &str,
        input: &Value,
        revision: Option<&str>,
    ) -> Result<Value> {
        let path = url
            .split('?')
            .next()
            .unwrap_or_default()
            .trim_end_matches('/');
        let route: Vec<_> = path.split('/').skip(2).collect();
        let id = || {
            route
                .get(1)
                .and_then(|s| s.parse::<i64>().ok())
                .filter(|n| *n > 0)
                .ok_or_else(missing)
        };
        if !path.starts_with("/api/") {
            return Err(invalid());
        }
        if method == "POST" && route.as_slice() == ["format", "fractions"] {
            let value = text(input, "text");
            if value.chars().count() > 200_000 {
                return Err(error(422, "排版内容过长"));
            }
            let formatted = mathbank_core::fractions::normalize(value);
            return Ok(json!({"text":formatted,"changed":formatted!=value}));
        }
        let _gate = self.lifecycle.lock().map_err(|_| error(503, "题库忙"))?;
        match (method, route.as_slice()) {
            ("GET", ["settings"]) => return settings::get(&self.project, &self.policy),
            ("POST", ["settings", "save"]) => return settings::save(&self.project, input),
            _ => (),
        }
        if self
            .project
            .state()
            .join("curriculum-pending.json")
            .try_exists()
            .unwrap_or(true)
        {
            self.writer
                .write::<_, Problem>(|c| curriculum::recover(c, &self.project))?;
        }
        let meta = self.metadata()?;
        let active = meta["curriculum_version"].as_str().ok_or_else(invalid)?;
        if method == "POST" && route.as_slice() == ["config", "metadata"] {
            return curriculum::save(self, &meta, input);
        }
        if method == "POST" && route.as_slice() == ["paper", "local-select"] {
            if input
                .get("expected_version_code")
                .is_some_and(|v| !v.is_null() && v.as_str() != Some(active))
            {
                return Err(error(409, "教材版本已切换，请刷新后再次筛选。"));
            }
            let db = ReadOnlyDatabase::open(self.project.database())
                .map_err(|_| error(503, "题库无法读取"))?;
            return selection::local(db.connection(), active, input);
        }
        if method == "GET"
            || (method == "POST" && route.as_slice() == ["questions", "check-duplicates"])
        {
            let db = ReadOnlyDatabase::open(self.project.database())
                .map_err(|_| error(503, "题库无法读取"))?;
            let c = db.connection();
            return match route.as_slice() {
                ["questions", "check-duplicates"] if method == "POST" => {
                    questions::duplicates::check(c, self, input)
                }
                ["questions", "association-candidates"] => lookups::associated(c, url),
                ["knowledge-points"] => lookups::points(c, url, active),
                ["categories"] => lookups::categories(c, &meta),
                ["config", "sub-knowledge"] => lookups::sub_knowledge(c, &meta, url),
                ["sources"] => lookups::sources(c),
                ["config", "metadata"] => Ok(meta),
                ["config", "curriculum-presets", version] => curriculum::preset(version),
                ["stats"] => stats(c),
                ["questions", _, "delete-impact"] => papers::impact(c, id()?, &meta, active),
                ["paper", "reference-exams"] => exams::list(c),
                ["papers"] => papers::list(c),
                ["papers", _] => papers::detail(c, id()?, active),
                ["paper", "questions"] => papers::basket(c, url, active),
                ["questions", _, "associated"] => questions::associated(c, id()?, active),
                _ => web::request(c, url, active)
                    .map_err(|_| invalid())?
                    .ok_or_else(missing),
            };
        }
        if input.get("expected_version_code").is_some_and(|s| {
            !s.is_null()
                && !s
                    .as_str()
                    .is_some_and(|s| s.trim().eq_ignore_ascii_case(active))
        }) {
            return Err(error(409, "教材版本已切换，请重新载入分类后保存"));
        }
        // Acquire before BEGIN IMMEDIATE. Hold through commit so a deletion or
        // autosave cannot invalidate the draft that gave rise to the receipt.
        let _lease = if method == "POST"
            && route.as_slice() == ["questions"]
            && !text(input, "import_project_id").is_empty()
        {
            Some(
                mathbank_document::lease::ProjectLease::acquire(
                    &self.project,
                    text(input, "import_project_id"),
                    false,
                )
                .map_err(|_| error(409, "工程不可用或正在写入，请保留工作稿并重试。"))?,
            )
        } else {
            None
        };
        let candidates =
            if matches!(method, "DELETE" | "PUT") && matches!(route.as_slice(), ["questions", _]) {
                self.before_change(id()?)
            } else {
                HashSet::new()
            };
        let mut promotions = mathbank_assets::promotion::Promotions::default();
        let mut result = self.writer.write(|tx| match (method, route.as_slice()) {
            ("POST", ["questions"]) => {
                questions::save(tx, None, input, active, self, &mut promotions)
            }
            ("PUT", ["questions", _]) => {
                questions::save(tx, Some(id()?), input, active, self, &mut promotions)
            }
            ("DELETE", ["questions", _]) => {
                papers::delete_question(tx, id()?, revision, &meta, active)
            }
            ("POST", ["questions", _, action @ ("figure_align" | "figure_layout")]) => {
                questions::layout(tx, id()?, input, *action == "figure_layout")
            }
            ("POST", ["questions", _, "associate"]) => {
                questions::associate(tx, id()?, integer(&input["target_id"])?)
            }
            ("DELETE", ["questions", _, "associated"]) => questions::unlink(tx, id()?),
            ("POST", ["paper", "save"]) => papers::save(tx, input),
            ("DELETE", ["papers", _]) => papers::delete(tx, id()?),
            ("POST", ["knowledge-points"]) => knowledge::create(tx, input),
            _ => Err(error(404, "未知操作")),
        })?;
        promotions.commit();
        drop(_lease);
        // Maintenance must never turn a successful commit into a retry.
        let _ = self.retire(candidates, false);
        if let Some(id) = result["question"]["id"].as_i64() {
            if let Some(mut q) = ReadOnlyDatabase::open(self.project.database())
                .ok()
                .and_then(|db| web::get(db.connection(), id, active).ok().flatten())
            {
                q["version_code"] = active.into();
                q["active_version_code"] = active.into();
                if let Some(obj) = q.as_object_mut() {
                    obj.remove("curriculum_mappings");
                }
                result["question"] = q;
            }
        }
        Ok(result)
    }
}
