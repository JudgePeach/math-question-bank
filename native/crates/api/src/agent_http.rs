//! Read-only HTTP projection of the P0 Agent API; no implicit DB creation.
use mathbank_core::paths::Project;
use mathbank_search::{catalog, details, reader};
use mathbank_storage::readonly::ReadOnlyDatabase;
use serde_json::{json, Value};
use std::collections::{BTreeMap, BTreeSet};

const PROFILES: &[&str] = &["candidate", "teaching", "evidence"];
const VERSIONS: &[(&str, &str)] = &[
    ("A", "人教A版"),
    ("B", "人教B版"),
    ("S", "苏教版"),
    ("H", "沪教版"),
    ("N", "北师大版"),
    ("X", "湘教版"),
];
type Fault = (u16, Value);
type Result<T> = std::result::Result<T, Fault>;

fn fault(status: u16, detail: &str) -> Fault {
    (status, json!({"detail":detail}))
}
fn unavailable() -> Fault {
    fault(503, "题库读取暂不可用，请检查服务就绪状态后重试")
}
fn read_failure(error: rusqlite::Error) -> Fault {
    // Only fixed diagnostics may be exposed. SQLite errors can contain paths.
    match error {
        rusqlite::Error::InvalidParameterName(reason)
            if reason == "more than 64 points match the query" =>
        {
            fault(400, "知识点名称匹配超过64项，请先查询目录并选择明确编码")
        }
        rusqlite::Error::InvalidParameterName(reason)
            if reason == "knowledge point catalogue is unavailable in this database" =>
        {
            fault(503, "当前题库没有独立知识点目录；请使用正文或教材分类检索")
        }
        _ => unavailable(),
    }
}
#[derive(Default)]
struct Params<'a>(Vec<(&'a str, String)>);
impl<'a> Params<'a> {
    fn from(raw: &str, keys: &[&'a str]) -> Self {
        let mut values = Vec::new();
        for (key, value) in form_urlencoded::parse(raw.as_bytes()) {
            if let Some(key) = keys.iter().copied().find(|k| *k == key) {
                values.push((key, value.into_owned()));
            }
        }
        Self(values)
    }
    fn optional(&self, key: &str) -> Option<&str> {
        self.0
            .iter()
            .rev()
            .find(|(k, _)| *k == key)
            .map(|(_, v)| v.as_str())
    }
    fn raw(&self, key: &str) -> &str {
        self.optional(key).unwrap_or_default()
    }
    fn list(&self, key: &str) -> Vec<&str> {
        self.0
            .iter()
            .filter(|(k, _)| *k == key)
            .map(|(_, v)| v.as_str())
            .collect()
    }
    fn required(&self, key: &str) -> Result<&str> {
        self.optional(key)
            .ok_or_else(|| typed("query", key, Value::Null, "missing", "Field required", None))
    }
    fn integer(&self, key: &str, default: u64, min: u64, max: Option<u64>) -> Result<u64> {
        let Some(raw) = self.optional(key) else {
            return Ok(default);
        };
        let n = parse_integer("query", key, raw)?;
        if n < i128::from(min) {
            return Err(typed(
                "query",
                key,
                json!(raw),
                "greater_than_equal",
                &format!("Input should be greater than or equal to {min}"),
                Some(json!({"ge":min})),
            ));
        }
        if let Some(max) = max.filter(|max| n > i128::from(*max)) {
            return Err(typed(
                "query",
                key,
                json!(raw),
                "less_than_equal",
                &format!("Input should be less than or equal to {max}"),
                Some(json!({"le":max})),
            ));
        }
        u64::try_from(n).map_err(|_| fault(400, "整数超出支持范围"))
    }
    fn boolean(&self, key: &str, default: bool) -> Result<bool> {
        let Some(raw) = self.optional(key) else {
            return Ok(default);
        };
        match raw.to_ascii_lowercase().as_str() {
            "1" | "true" | "yes" | "on" | "y" | "t" => Ok(true),
            "0" | "false" | "no" | "off" | "n" | "f" => Ok(false),
            _ => Err(typed(
                "query",
                key,
                json!(raw),
                "bool_parsing",
                "Input should be a valid boolean, unable to interpret input",
                None,
            )),
        }
    }
    fn literal(&self, key: &str, default: &'a str, values: &[&str]) -> Result<&str> {
        let value = self.optional(key).unwrap_or(default);
        if values.contains(&value) {
            return Ok(value);
        }
        let expected = match values {
            [first, last] => format!("'{first}' or '{last}'"),
            [first, middle, last] => format!("'{first}', '{middle}' or '{last}'"),
            _ => unreachable!("fixed HTTP literals"),
        };
        Err(typed(
            "query",
            key,
            json!(value),
            "literal_error",
            &format!("Input should be {expected}"),
            Some(json!({"expected":expected})),
        ))
    }
    fn text(&self, key: &str, label: &str, max: usize) -> Result<String> {
        text(self.raw(key), label, max)
    }
}
fn typed(scope: &str, key: &str, input: Value, kind: &str, msg: &str, ctx: Option<Value>) -> Fault {
    let mut item = json!({"type": kind, "loc": [scope,key], "msg":msg, "input":input});
    if let Some(ctx) = ctx {
        item["ctx"] = ctx;
    }
    (422, json!({"detail":[item]}))
}
fn parse_integer(scope: &str, key: &str, raw: &str) -> Result<i128> {
    // Pydantic integer query/path arguments also accept 2.0 (but not 2.1).
    let value = raw.trim();
    let value = match value.split_once('.') {
        Some((integer, decimals))
            if !decimals.is_empty() && decimals.bytes().all(|b| b == b'0') =>
        {
            integer
        }
        _ => value,
    };
    value.parse().map_err(|_| {
        typed(
            scope,
            key,
            json!(raw),
            "int_parsing",
            "Input should be a valid integer, unable to parse string as an integer",
            None,
        )
    })
}
fn text(raw: &str, label: &str, max: usize) -> Result<String> {
    if raw.chars().count() > max || raw.contains('\0') {
        return Err(fault(
            400,
            &format!("{label} 必须是不超过 {max} 字符的文本"),
        ));
    }
    Ok(raw.trim().to_owned())
}
fn id(raw: &str) -> Result<i64> {
    let n = parse_integer("path", "question_id", raw)?;
    i64::try_from(n)
        .ok()
        .filter(|n| *n > 0)
        .ok_or_else(|| fault(400, "题目 ID 必须在 1 至 9223372036854775807 之间"))
}
fn ids(raw: &str) -> Result<Vec<i64>> {
    let malformed = || fault(400, "ids 必须为逗号分隔的正整数 ID");
    if raw.is_empty() || raw.chars().count() > 2200 {
        return Err(malformed());
    }
    let mut seen = BTreeSet::new();
    let mut out = Vec::new();
    for field in raw.split(',') {
        let field = field.trim();
        if out.len() == 100
            || field.is_empty()
            || field.len() > 19
            || !field.bytes().all(|b| b.is_ascii_digit())
        {
            return Err(malformed());
        }
        let id = field
            .parse()
            .map_err(|_| fault(400, "题目 ID 必须在 1 至 9223372036854775807 之间"))?;
        if id < 1 {
            return Err(malformed());
        }
        out.push(id);
    }
    if out.iter().any(|id| !seen.insert(*id)) {
        return Err(fault(400, "题目 ID 不能重复"));
    }
    Ok(out)
}
fn version(raw: &str, active: &str) -> Result<String> {
    let value = if raw.is_empty() { active } else { raw };
    let code = value.trim().to_ascii_uppercase();
    VERSIONS
        .iter()
        .any(|(known, _)| *known == code)
        .then_some(code)
        .ok_or_else(|| fault(400, "不支持的教材大纲版本"))
}
fn capabilities(
    bank: &ReadOnlyDatabase,
    project: &Project,
    active: &str,
) -> rusqlite::Result<Value> {
    let conn = bank.connection();
    let metadata: Value = std::fs::File::open(project.custom_metadata())
        .ok()
        .and_then(|f| {
            f.metadata()
                .ok()
                .filter(|m| m.len() <= 4 << 20)
                .and_then(|_| serde_json::from_reader(std::io::BufReader::new(f)).ok())
        })
        .unwrap_or_default();
    let kinds = [
        ("single_choice", "单选题"),
        ("multi_choice", "多选题"),
        ("fill_in_blank", "填空题"),
        ("detailed_answer", "解答题"),
    ];
    let levels = [
        ("easy_error", "易错题"),
        ("normal", "常规题"),
        ("challenge", "挑战题"),
        ("qiangji", "强基题"),
    ];
    let labels = |question_type: bool| -> rusqlite::Result<Vec<Value>> {
        let (sql, defaults, key) = if question_type {
            (
                "SELECT question_type,COUNT(*) FROM questions GROUP BY question_type",
                kinds,
                "question_types",
            )
        } else {
            (
                "SELECT difficulty,COUNT(*) FROM questions GROUP BY difficulty",
                levels,
                "difficulties",
            )
        };
        let mut statement = conn.prepare(sql)?;
        let rows = statement.query_map([], |r| {
            Ok((r.get::<_, Option<String>>(0)?, r.get::<_, i64>(1)?))
        })?;
        let mut counts = BTreeMap::new();
        for row in rows {
            let (value, count) = row?;
            if let Some(value) = value {
                counts.insert(value, count);
            }
        }
        let mut items = defaults.map(|(v, l)| (v.to_owned(), l.to_owned())).to_vec();
        for item in metadata[key].as_array().into_iter().flatten() {
            if let Some(v) = item["value"].as_str() {
                if let Some(l) = item.get("label").unwrap_or(&item["value"]).as_str() {
                    if let Some((_, label)) = items.iter_mut().find(|(value, _)| value == v) {
                        *label = l.to_owned();
                    } else {
                        items.push((v.to_owned(), l.to_owned()));
                    }
                }
            }
        }
        let mut out: Vec<_> = items
            .into_iter()
            .map(|(v, l)| {
                let count = counts.remove(&v).unwrap_or(0);
                json!({"value":v,"label":l,"count":count})
            })
            .collect();
        out.extend(
            counts
                .into_iter()
                .map(|(v, n)| json!({"value":v,"label":v,"count":n})),
        );
        Ok(out)
    };
    let total: i64 = conn.query_row("SELECT COUNT(*) FROM questions", [], |r| r.get(0))?;
    Ok(json!({
        "read_only":true, "schema_version":bank.schema_version(), "total_questions":total,
        "active_version_code":active, "curriculum_versions":VERSIONS.iter().map(|(v,l)|json!({"value":v,"label":l})).collect::<Vec<_>>(),
        "question_types":labels(true)?, "difficulties":labels(false)?,
        "profiles":PROFILES,"default_page_size":20,"max_page_size":100,"max_batch_size":100,
        "knowledge_points_available":bank.tables().contains("knowledge_points")&&bank.tables().contains("question_knowledge_points"),
        "curriculum_mappings_available":bank.tables().contains("question_curriculums"),
        "query_is_literal":true,
        "identity_note":"向用户报告网页题号时使用 seq_num。题号可随增删或排序变化，id 用于库内稳定引用。",
        "quality_note":"has_answer 仅表示有答案；知识点标注状态不证明题文或答案已核验",
        "content_sources_note":"逐题 source 保留具体出处；公共资料来源声明见 mathbank/resources/content_sources.json",
    }))
}

/// Dispatch a legacy Agent GET URL. The HTTP adapter is responsible for method,
// access policy and slash redirects. Never pass a caller-supplied project path.
pub fn dispatch(project: &Project, active_version: &str, url: &str) -> (u16, Value) {
    match get(project, active_version, url) {
        Ok(value) => (200, value),
        Err(error) => error,
    }
}
fn get(project: &Project, active: &str, url: &str) -> Result<Value> {
    let (route, raw) = url.split_once('?').unwrap_or((url, ""));
    let route = route
        .strip_prefix("/api/agent/")
        .ok_or_else(|| fault(404, "Not Found"))?;
    let route = route.split('/').collect::<Vec<_>>();
    let params = Params::from(
        raw,
        &[
            "q",
            "source",
            "compulsory",
            "chapter",
            "knowledge",
            "knowledge_point_codes",
            "knowledge_query",
            "knowledge_point_mode",
            "knowledge_point_role",
            "knowledge_point_status",
            "qtype",
            "difficulty",
            "page",
            "page_size",
            "related_to",
            "profile",
            "include_answers",
            "include_seq_num",
            "sort",
            "version_code",
            "ids",
            "limit",
            "offset",
        ],
    );
    let open = || ReadOnlyDatabase::open(project.database()).map_err(|_| unavailable());
    let active = version("", active).map_err(|_| unavailable())?;
    match route.as_slice() {
        ["capabilities"] => capabilities(&open()?, project, &active).map_err(read_failure),
        ["knowledge-points"] => {
            let limit = params.integer("limit", 20, 1, Some(100))? as u32;
            let offset = params.integer("offset", 0, 0, None)?;
            if offset > i64::MAX as u64 {
                return Err(fault(400, "目录偏移 必须在 0 至 9223372036854775807 之间"));
            }
            let q = params.text("q", "知识点搜索", 200)?;
            let compulsory = params.text("compulsory", "compulsory", 100)?;
            let chapter = params.text("chapter", "chapter", 100)?;
            let knowledge = params.text("knowledge", "knowledge", 100)?;
            catalog::knowledge_points(
                open()?.connection(),
                &q,
                &version(params.raw("version_code"), &active)?,
                &compulsory,
                &chapter,
                &knowledge,
                limit,
                offset,
            )
            .map_err(read_failure)
        }
        ["questions"] => {
            let profile = params.literal("profile", "candidate", PROFILES)?;
            let answers = params.boolean("include_answers", profile != "candidate")?;
            let seq = params.boolean("include_seq_num", true)?;
            let mode = params.literal("knowledge_point_mode", "any", &["any", "all"])?;
            let role = params.literal("knowledge_point_role", "main", &["main", "all"])?;
            let status = params.literal("knowledge_point_status", "all", &["all", "confirmed"])?;
            let sort = params.literal("sort", "desc", &["asc", "desc"])?;
            let page = params.integer("page", 1, 1, None)?;
            let page_size = params.integer("page_size", 20, 1, Some(100))? as u32;
            let related_to = if params.optional("related_to").is_some() {
                Some(
                    i64::try_from(params.integer("related_to", 1, 1, None)?).map_err(|_| {
                        fault(400, "关联题目 ID 必须在 1 至 9223372036854775807 之间")
                    })?,
                )
            } else {
                None
            };
            if page > i64::MAX as u64 {
                return Err(fault(400, "页码 必须在 1 至 9223372036854775807 之间"));
            }
            let codes = params.list("knowledge_point_codes");
            if codes.len() > 64 {
                return Err(fault(400, "知识点编码必须是不超过64项的数组"));
            }
            let mut selected_codes = Vec::new();
            for code in codes {
                let code = text(code, "知识点编码", 100)?;
                if code.is_empty() {
                    return Err(fault(400, "知识点编码必须是非空文本"));
                }
                selected_codes.push(code);
            }
            let query = reader::Query {
                page: u32::try_from(page).unwrap_or(u32::MAX),
                page_size,
                query: params.text("q", "关键词", 500)?,
                source: params.text("source", "来源", 500)?,
                question_type: params.text("qtype", "question_type", 100)?,
                difficulty: params.text("difficulty", "difficulty", 100)?,
                compulsory: params.text("compulsory", "compulsory", 100)?,
                chapter: params.text("chapter", "chapter", 100)?,
                knowledge: params.text("knowledge", "knowledge", 100)?,
                knowledge_query: params.text("knowledge_query", "知识点名称", 200)?,
                version_code: version(params.raw("version_code"), &active)?,
                active_version_code: active,
                knowledge_point_codes: selected_codes,
                knowledge_point_mode: mode.into(),
                knowledge_point_role: role.into(),
                knowledge_point_status: status.into(),
                sort: sort.into(),
                related_to,
                ..Default::default()
            };
            let mut result =
                reader::agent_search(open()?.connection(), &query, profile, answers, seq)
                    .map_err(read_failure)?;
            if page > u32::MAX as u64 {
                // Legacy response preserves the requested out-of-range page number.
                result["page"] = json!(page);
                result["items"] = json!([]);
            }
            details::resolve_assets(&mut result, &project.into());
            Ok(result)
        }
        ["questions", "batch"] | ["assets"] | ["questions", _] | ["questions", _, "assets"] => {
            let assets = matches!(route.as_slice(), ["assets"] | ["questions", _, "assets"]);
            let single = !matches!(route.as_slice(), ["assets"] | ["questions", "batch"]);
            let ids = if single {
                // Percent-decoding the individual path parameter preserves a literal plus.
                let encoded = format!("id={}", route[1].replace('+', "%2B").replace('&', "%26"));
                let (_, decoded) = form_urlencoded::parse(encoded.as_bytes())
                    .next()
                    .expect("fixed query key");
                vec![id(&decoded)?]
            } else {
                ids(params.required("ids")?)?
            };
            let profile = if assets {
                "teaching"
            } else {
                params.literal("profile", "teaching", PROFILES)?
            };
            let answers = !assets && params.boolean("include_answers", true)?;
            let seq = !assets && params.boolean("include_seq_num", true)?;
            let code = if assets {
                active.clone()
            } else {
                version(params.raw("version_code"), &active)?
            };
            let mut value = details::get_questions(
                open()?.connection(),
                &ids,
                profile,
                answers,
                &code,
                &active,
                seq,
            )
            .map_err(read_failure)?;
            if single
                && value["missing_ids"]
                    .as_array()
                    .is_some_and(|v| !v.is_empty())
            {
                return Err(fault(404, "未找到对应的题目"));
            }
            details::resolve_assets(&mut value, &project.into());
            if assets {
                value
                    .as_object_mut()
                    .expect("agent envelope")
                    .retain(|k, _| matches!(k.as_str(), "requested_ids" | "missing_ids" | "items"));
                for item in value["items"].as_array_mut().expect("agent items") {
                    item.as_object_mut()
                        .expect("agent row")
                        .retain(|k, _| matches!(k.as_str(), "id" | "assets"));
                }
            } else if single {
                return Ok(value["items"][0].take());
            }
            Ok(value)
        }
        _ => Err(fault(404, "Not Found")),
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use base64::{engine::general_purpose::STANDARD, Engine};
    use std::{
        fs,
        io::Write,
        process::{Command, Stdio},
    };

    fn fixture() -> (tempfile::TempDir, Project) {
        let tmp = tempfile::tempdir().unwrap();
        let root = tmp
            .path()
            .join(".system_generated/native-validation/p5-p10-agent-fixture");
        fs::create_dir_all(&root).unwrap();
        fs::write(
            root.join(".mathbank-lab"),
            "7522ac3aa20f3cfe58eec81697a5934f3568fe8a",
        )
        .unwrap();
        let project = Project::open(&root).unwrap();
        let library = crate::library::Library::open_lab(project.clone()).unwrap();
        drop(library);
        fs::create_dir_all(root.join("data_backup")).unwrap();
        fs::create_dir_all(root.join("static/uploads")).unwrap();
        fs::write(project.custom_metadata(), br#"{"curriculum_version":"B","question_types":[{"value":"detailed_answer","label":"Override"}]}"#).unwrap();
        let png = STANDARD.decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGP4//8/AAX+Av4N70a4AAAAAElFTkSuQmCC").unwrap();
        fs::write(root.join("static/uploads/fixture.png"), png).unwrap();
        let conn = rusqlite::Connection::open(project.database()).unwrap();
        conn.execute("INSERT INTO questions(id,content,question_type,difficulty,source,answer_markdown,review,image_paths,created_at)
            VALUES(7,?,'detailed_answer','normal',?,?,?,?,?)",[
                "题目 $x_1$ ![](/static/uploads/fixture.png)","合成 100%_","答案：2","审核",
                r#"["/static/uploads/fixture.png"]"#,"2026-01-01 00:00:00",
            ]).unwrap();
        conn.execute("INSERT INTO questions(id,content,question_type,difficulty,source,created_at) VALUES(5,'空白','fixture_type','challenge','别处','2026-01-01 00:00:00')",[]).unwrap();
        conn.execute("INSERT INTO question_knowledge_points(question_id,point_code,role,status) VALUES(7,'1136','main','confirmed')",[]).unwrap();
        (tmp, project)
    }

    #[test]
    fn all_agent_routes_readonly_and_private_errors() {
        let (_tmp, p) = fixture();
        let read = |suffix: &str| dispatch(&p, "B", &format!("/api/agent/{suffix}"));
        let raw = fs::read(p.database()).unwrap();
        assert_eq!(read("capabilities").1["active_version_code"], "B");
        assert_eq!(read("capabilities").1["total_questions"], 2);
        assert_eq!(
            read("knowledge-points?q=%23%31%31%33%36").1["items"][0]["code"],
            "1136"
        );
        let candidates = read("questions?q=%25_&knowledge_point_codes=1136");
        assert_eq!(candidates.0, 200);
        assert_eq!(candidates.1["items"][0]["id"], 7);
        assert!(candidates.1["items"][0]["answer_markdown"].is_null());
        assert_eq!(
            read("questions/7?profile=evidence").1["answer_markdown"],
            "答案：2"
        );
        assert_eq!(
            read("questions/batch?ids=7,99,5&include_seq_num=no").1["missing_ids"],
            json!([99])
        );
        let image = read("questions/7/assets?include_local_paths=true");
        assert_eq!(image.0, 200);
        assert_eq!(image.1["items"][0]["assets"][0]["media_type"], "image/png");
        assert!(image.1["items"][0]["assets"][0]["local_path"].is_null());
        assert_eq!(image.1, read("assets?ids=7").1);
        assert_eq!(read("questions/99").0, 404);
        assert_eq!(read("questions/99/assets").0, 404);
        assert_eq!(read("questions/not-an-id/assets").0, 422);
        assert_eq!(
            read("questions/batch").1["detail"][0]["loc"],
            json!(["query", "ids"])
        );
        assert_eq!(read("questions/batch?ids=7,7").0, 400);
        assert_eq!(read("questions?profile=not_a_profile").0, 422);
        assert_eq!(read("questions?related_to=0").0, 422);
        assert_eq!(read("questions?page_size=200").0, 422);
        assert_eq!(read("questions?knowledge_point_codes=").0, 400);
        assert_eq!(read("knowledge-points?limit=101").0, 422);
        assert_eq!(read("questions?version_code=bad").0, 400);
        assert_eq!(read("questions?include_seq_num=invalid").0, 422);
        assert_eq!(raw, fs::read(p.database()).unwrap());
        let missing = tempfile::tempdir().unwrap();
        let other = Project::open(missing.path()).unwrap();
        let response = dispatch(&other, "B", "/api/agent/capabilities");
        assert_eq!(response.0, 503);
        assert!(!response
            .1
            .to_string()
            .contains(missing.path().to_str().unwrap()));
        assert!(!other.database().exists());
    }

    #[test]
    fn frozen_python_route_replay_if_requested() {
        // Python is a development-only comparator, not a packaged dependency.
        let Some(frozen) = std::env::var_os("MATHBANK_P10_AGENT_P0_SOURCE") else {
            return;
        };
        let interpreter =
            std::env::var_os("MATHBANK_P10_AGENT_TEST_PYTHON").unwrap_or_else(|| "python".into());
        let (tmp, project) = fixture();
        let probe = tmp.path().join("probe.py");
        fs::write(
            &probe,
            include_str!("../../../validation/p10_agent_probe.py"),
        )
        .unwrap();
        let urls = [
            "/api/agent/capabilities",
            "/api/agent/knowledge-points?q=%231136&version_code=a",
            "/api/agent/questions?q=%25_&knowledge_point_codes=1136",
            "/api/agent/questions?source=100%25_&profile=teaching&include_seq_num=false",
            "/api/agent/questions?q=missing&related_to=9",
            "/api/agent/questions/batch?ids=7,999,5&include_answers=false",
            "/api/agent/questions/7?profile=evidence&version_code=b",
            "/api/agent/assets?ids=7,999&include_local_paths=true",
            "/api/agent/questions/7/assets",
            "/api/agent/questions/999/assets",
            "/api/agent/questions/999",
            "/api/agent/questions/bad",
            "/api/agent/questions/batch",
            "/api/agent/questions/batch?ids=7,7",
            "/api/agent/questions?page_size=101",
            "/api/agent/questions?profile=wrong",
            "/api/agent/questions?include_answers=wrong",
            "/api/agent/knowledge-points?limit=0",
        ];
        let mut command = Command::new(interpreter);
        command
            .args(["-I", "-B", "-X", "utf8"])
            .arg(probe)
            .arg(frozen)
            .arg(project.root())
            .arg("B")
            .current_dir(tmp.path())
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped());
        let mut child = command.spawn().unwrap();
        child
            .stdin
            .take()
            .unwrap()
            .write_all(&serde_json::to_vec(&urls).unwrap())
            .unwrap();
        let output = child.wait_with_output().unwrap();
        assert!(
            output.status.success(),
            "{}",
            String::from_utf8_lossy(&output.stderr)
        );
        let reference: Vec<(u16, Value)> = serde_json::from_slice(&output.stdout).unwrap();
        assert_eq!(reference.len(), urls.len());
        for (url, expected) in urls.into_iter().zip(reference) {
            let actual = dispatch(&project, "B", url);
            assert_eq!(actual, expected, "{url}");
        }
    }
}
