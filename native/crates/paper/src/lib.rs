//! P9 isolated paper exports. The transport hydrates a read snapshot, and the
//! renderer consumes only those records and bounded, locally resolved images.
use mathbank_core::{files, paths::Project};
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::{
    collections::BTreeMap,
    fs,
    io::{self, Cursor, Write},
    path::PathBuf,
    sync::Mutex,
    time::Duration,
};
mod engine;
mod model;
mod portable_word;
mod render;
mod word;
pub const TIKZ_COMPILE: Duration = Duration::from_secs(120);
pub const LATEX_EXPORT: Duration = Duration::from_secs(300);
pub const WORD_CONVERSION: Duration = Duration::from_secs(300);
pub const RUNTIME_DOWNLOAD: Duration = Duration::from_secs(120);
pub const RUNTIME_PROBE: Duration = Duration::from_secs(30);
pub fn templates(p: &Project) -> PathBuf {
    p.root().join("templates")
}
pub fn preflights(p: &Project) -> PathBuf {
    p.state().join("export_preflights")
}
fn native_reports(p: &Project) -> PathBuf {
    p.state().join("native-paper-preflights")
}
fn hash(b: impl AsRef<[u8]>) -> String {
    format!("{:x}", Sha256::digest(b.as_ref()))
}
#[derive(Debug, thiserror::Error)]
#[error("{message}")]
pub struct Failure {
    pub message: String,
    pub status: u16,
    pub question_id: Option<i64>,
    pub line: Option<usize>,
    pub report: Option<Box<Value>>,
    pub document: Option<&'static str>,
}
fn fail(s: &str) -> Failure {
    Failure {
        message: s.into(),
        status: 422,
        question_id: None,
        line: None,
        report: None,
        document: None,
    }
}
fn unavailable(s: &str) -> Failure {
    let mut e = fail(s);
    e.status = 503;
    e
}
impl From<io::Error> for Failure {
    fn from(_: io::Error) -> Self {
        unavailable("无法读取或写入本地排版暂存文件")
    }
}
impl From<zip::result::ZipError> for Failure {
    fn from(_: zip::result::ZipError) -> Self {
        fail("文档 ZIP 结构无效")
    }
}
type Result<T> = std::result::Result<T, Failure>;
pub struct Artifact {
    pub bytes: Vec<u8>,
    pub mime: &'static str,
    pub report_id: String,
    pub native: usize,
    pub fallback: usize,
}
pub fn ids(p: &Value) -> Result<Vec<i64>> {
    let items = p["questions"]
        .as_array()
        .filter(|a| !a.is_empty() && a.len() <= 200)
        .ok_or_else(|| fail("试卷须包含 1 至 200 道题目"))?;
    let mut seen = std::collections::HashSet::new();
    items
        .iter()
        .map(|it| {
            model::item_id(it)
                .filter(|i| seen.insert(*i))
                .ok_or_else(|| fail("试卷题号无效或重复"))
        })
        .collect()
}
fn valid_id(s: &str) -> bool {
    s.len() == 32
        && s.bytes()
            .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b))
}
pub fn report(p: &Project, id: &str) -> Result<Value> {
    let miss = || Failure {
        status: 404,
        ..fail("导出预检记录不存在或已过期。")
    };
    if !valid_id(id) {
        return Err(miss());
    }
    let filename = format!("{id}.json");
    for dir in [native_reports(p), preflights(p)] {
        if files::descend(p.root(), &dir, false).is_err() {
            continue;
        }
        let bytes = match files::read(&dir.join(&filename), 2 << 20) {
            Ok(v) => v,
            Err(_) => continue,
        };
        let value: Value = serde_json::from_slice(&bytes).map_err(|_| miss())?;
        if value["id"] == id
            && value["version"] == 1
            && matches!(value["status"].as_str(), Some("passed" | "blocked"))
        {
            return Ok(value);
        }
        return Err(miss());
    }
    Err(miss())
}
pub fn safe_filename(title: &str) -> String {
    let safe = title
        .trim()
        .chars()
        .map(|c| {
            if c.is_control() || r#"/\?%*:|"<>"#.contains(c) {
                '_'
            } else {
                c
            }
        })
        .collect::<String>();
    let safe = safe.trim_end_matches(['.', ' ']);
    let stem = safe
        .split('.')
        .next()
        .unwrap_or("")
        .trim()
        .to_ascii_uppercase();
    if safe.is_empty() {
        return "试卷".into();
    }
    if matches!(stem.as_str(), "CON" | "PRN" | "NUL" | "AUX")
        || ((stem.starts_with("COM") || stem.starts_with("LPT"))
            && matches!(stem.chars().nth(3), Some('0'..='9' | '¹' | '²' | '³'))
            && stem.chars().count() == 4)
    {
        return format!("试卷_{safe}");
    }
    safe.into()
}
pub fn pdf_filename(sheet: bool) -> String {
    format!(
        "{}_{}.pdf",
        if sheet { "sheet" } else { "paper" },
        chrono::Local::now().format("%Y%m%d_%H%M%S")
    )
}
pub fn component_status(kind: &str) -> Value {
    engine::status(kind)
}

fn save_report(p: &Project, id: &str, v: &Value) -> Result<()> {
    let dir = native_reports(p);
    files::descend(p.root(), &dir, true)?;
    let mut old = vec![];
    for entry in fs::read_dir(&dir)? {
        let entry = entry?;
        let path = entry.path();
        if entry.file_type()?.is_file()
            && path.extension().is_some_and(|s| s == "json")
            && path
                .file_stem()
                .and_then(|s| s.to_str())
                .is_some_and(valid_id)
        {
            old.push((entry.metadata()?.modified()?, path));
        }
    }
    old.sort();
    let count = old.len().saturating_sub(49);
    for (_, path) in old.into_iter().take(count) {
        fs::remove_file(path)?;
    }
    files::atomic(
        &dir.join(format!("{id}.json")),
        v.to_string().as_bytes(),
        false,
    )?;
    Ok(())
}
fn pack(files: BTreeMap<String, Vec<u8>>) -> Result<Vec<u8>> {
    if files.values().map(|x| x.len()).sum::<usize>() > 96 << 20 {
        return Err(fail("归档过大"));
    }
    let mut zip = zip::ZipWriter::new(Cursor::new(vec![]));
    let opt = zip::write::SimpleFileOptions::default()
        .compression_method(zip::CompressionMethod::Deflated);
    for (name, data) in files {
        zip.start_file(name, opt)?;
        zip.write_all(&data)?;
    }
    let bytes = zip.finish()?.into_inner();
    if bytes.len() > 47 << 20 {
        return Err(fail("归档超过桌面导出上限"));
    }
    Ok(bytes)
}
static BUSY: Mutex<()> = Mutex::new(());
pub fn export(p: &Project, route: &str, payload: &Value, questions: &[Value]) -> Result<Artifact> {
    mathbank_storage::native_library::verify(p)
        .map_err(|_| fail("原生试卷导出仅限显式创建的原生库或标记的 P5 隔离库"))?;
    let _lease = BUSY.try_lock().map_err(|_| Failure {
        status: 429,
        ..fail("已有试卷正在导出，请稍后重试")
    })?;
    if !matches!(route, "tex" | "bundle" | "pdf" | "word") {
        return Err(fail("未知试卷格式"));
    }
    let id = uuid::Uuid::new_v4().simple().to_string();
    let mut rep = json!({"id":id,"version":1,"created_at":chrono::Utc::now().to_rfc3339(),"engine":"rust","target":route,"status":"passed","resources":[],"errors":[],"source_sha256":{},"question_sha256":{}});
    for q in questions {
        if let Some(id) = q["id"].as_i64() {
            rep["question_sha256"][id.to_string()] = hash(q.to_string()).into();
        }
    }
    let result = (|| {
        let _ = ids(payload)?;
        let state = p.state().join("native-paper-work");
        files::descend(p.root(), &state, true)?;
        let work = tempfile::Builder::new()
            .prefix("render-")
            .tempdir_in(&state)?;
        let credits =
            mathbank_backup::credits::snapshot(p).map_err(|_| fail("资料来源声明无效"))?;
        let notice = std::str::from_utf8(&credits[1].1).map_err(|_| fail("资料来源声明无效"))?;
        let mut contents: BTreeMap<String, Vec<u8>> = credits
            .iter()
            .map(|(name, data)| (name.to_string(), data.clone()))
            .collect();
        let mut stage = render::Stage {
            dir: work.path(),
            media: BTreeMap::new(),
            bytes: 0,
        };
        let assets = mathbank_assets::Assets::from(p);
        let mut load = |key: &str| {
            // No URL dereferencing and no arbitrary paths. Use exactly the canonical upload name.
            let (_, canonical, _) = mathbank_assets::reader::resolve(&assets, key)
                .ok_or_else(|| fail("图片引用无效；仅支持题库内的本地图片"))?;
            mathbank_assets::lifecycle::serve(&assets, &canonical, 12 << 20)
                .map(|pair| pair.1)
                .map_err(|_| fail("图片缺失、外置磁盘不可用或校验失败"))
        };
        let sheet = route == "pdf" && payload["target"] == "sheet";
        if sheet && payload["paper_type"] != "exam_19" {
            return Err(fail("固定答题卡仅支持 19 题模板"));
        }
        let single = payload["as_single_docx"].as_bool().unwrap_or(false);
        let raster = route == "word" && payload["formula_mode"] == "raster";
        if route == "word" && !raster && engine::executable("pandoc").is_none() {
            return Err(unavailable(
                "未找到 Pandoc；可安装本机组件或明确选择兼容导出。",
            ));
        }
        let mut bytes = None;
        let mut mime = "application/zip";
        let mut native = 0;
        let mut fallback = 0;
        let modes = if route == "pdf" || route == "word" && single {
            vec![payload["include_answers"].as_bool().unwrap_or(false) && !sheet]
        } else {
            vec![false, true]
        };
        let title = payload["title"].as_str().unwrap_or("数学试卷");
        let safe = safe_filename(title);
        for teacher in modes {
            let label = if teacher {
                "参考答案与解析"
            } else {
                "试卷正文"
            };
            let document = |mut e: Failure| {
                e.document = Some(label);
                e
            };
            let sheet_document = |mut e: Failure| {
                e.document = Some("答题卡");
                e
            };
            let current = |e| {
                if sheet {
                    sheet_document(e)
                } else {
                    document(e)
                }
            };
            let mut d = model::build(payload, questions, teacher, false).map_err(current)?;
            stage.gather(&mut d, &mut load).map_err(current)?;
            if route == "word" {
                let (doc, n, f) = word::document(&stage, &d, notice, raster).map_err(document)?;
                native += n;
                fallback += f;
                if single {
                    mime = word::mime();
                    bytes = Some(doc);
                } else {
                    contents.insert(
                        format!("{safe}{}.docx", if teacher { "_含答案与解析" } else { "" }),
                        doc,
                    );
                }
            } else {
                let source = render::latex(&d, notice);
                if !sheet {
                    rep["source_sha256"][if teacher { "answers" } else { "paper" }] =
                        hash(&source).into();
                    if route != "pdf" {
                        contents.insert(format!("{label}.tex"), source.as_bytes().to_vec());
                    }
                    if route != "tex" {
                        let pdf = engine::pdf(stage.dir, &source).map_err(document)?;
                        if route == "pdf" {
                            bytes = Some(pdf);
                            mime = "application/pdf";
                        } else {
                            contents.insert(format!("{label}.pdf"), pdf);
                        }
                    }
                }
                if !teacher && payload["paper_type"] == "exam_19" && (sheet || route != "pdf") {
                    let sheet_src = render::sheet(title, payload, questions, &d, notice)
                        .map_err(sheet_document)?;
                    rep["source_sha256"]["answer_sheet"] = hash(&sheet_src).into();
                    if route != "pdf" {
                        contents.insert("答题卡.tex".into(), sheet_src.as_bytes().to_vec());
                    }
                    if route != "tex" {
                        let pdf = engine::pdf(stage.dir, &sheet_src).map_err(sheet_document)?;
                        if route == "pdf" {
                            bytes = Some(pdf);
                            mime = "application/pdf";
                        } else {
                            contents.insert("答题卡.pdf".into(), pdf);
                        }
                    }
                }
            }
        }
        rep["resources"] = json!(stage
            .media
            .values()
            .map(|m| json!({"file":m.path,"width":m.width,"height":m.height,"status":"verified"}))
            .collect::<Vec<_>>());
        rep["counts"] = json!({"questions":questions.len(),"resources":stage.media.len(),"errors":0,"native_formulas":native,"fallback_formulas":fallback});
        if route == "tex" || route == "bundle" {
            for m in stage.media.values() {
                contents.insert(
                    m.path.clone(),
                    files::read(&stage.dir.join(&m.path), 48 << 20)?,
                );
            }
            contents.insert("export-preflight.json".into(), rep.to_string().into_bytes());
        }
        let bytes = match bytes {
            Some(b) => b,
            None => pack(contents)?,
        };
        Ok(Artifact {
            bytes,
            mime,
            report_id: id.clone(),
            native,
            fallback,
        })
    })();
    match result {
        Ok(a) => {
            save_report(p, &id, &rep)?;
            Ok(a)
        }
        Err(mut e) => {
            rep["status"] = "blocked".into();
            rep["errors"] = json!([{"reason":e.message,"question_id":e.question_id,"line":e.line,"document":e.document}]);
            rep["counts"] = json!({"questions":questions.len(),"errors":1});
            save_report(p, &id, &rep)?;
            e.report = Some(Box::new(rep));
            Err(e)
        }
    }
}
#[cfg(test)]
mod tests;

/// Native static path subset only. No arbitrary TeX is executed.
pub fn validate_tikz(code: &str) -> Result<()> {
    model::diagram(code).map(drop)
}
static TIKZ_SLOT: Mutex<()> = Mutex::new(());
pub fn tikz_preview(code: &str) -> Result<Vec<u8>> {
    let code = model::diagram(code)?;
    let _gate = TIKZ_SLOT.try_lock().map_err(|_| Failure {
        status: 429,
        ..fail("已有图形正在编译")
    })?;
    let scope = tempfile::tempdir()?;
    let (file, _, _) = engine::raster(scope.path(), &code, false)?;
    Ok(files::read(&scope.path().join(file), 6 << 20)?)
}
