//! Local, explicit batch processing. The durable receipt precedes any work.
//! These files belong only to the marked native library; they are not legacy
//! project/task state and do not authorize model requests or question writes.
use super::*;
use mathbank_core::files;
use serde::{de::DeserializeOwned, Deserialize, Serialize};
use std::{io, path::Path, path::PathBuf};
use uuid::Uuid;
#[path = "native_document_queue_recovery.rs"]
mod recovery;

const PREFIX: &str = "/api/native-document-queue/";
const STORAGE: &str = "native-document-queue";
const MAX_TRIALS: usize = 100;
const SOURCE_LIMIT: u64 = 16 << 20;
const SOURCE_BUDGET: u64 = 512 << 20;
const RECEIPT_LIMIT: u64 = 8 << 10;
const RESULT_LIMIT: u64 = 8 << 20;

#[derive(Clone, Copy)]
enum Action<'a> {
    Receive,
    Status,
    Run,
    Source,
    Recoveries,
    Recover,
    RecoveryReceipt(&'a str),
}

fn route<'a>(method: &str, path: &'a str) -> Option<(Action<'a>, &'a str)> {
    let tail = path.trim_end_matches('/').strip_prefix(PREFIX)?;
    let (id, operation) = tail.split_once('/').unwrap_or((tail, ""));
    let action = match (method, operation) {
        ("POST", "") => Action::Receive,
        ("GET", "") => Action::Status,
        ("POST", "run") => Action::Run,
        ("GET", "source") => Action::Source,
        ("GET", "recover-pages") => Action::Recoveries,
        ("POST", "recover-pages") => Action::Recover,
        ("GET", _) => Action::RecoveryReceipt(operation.strip_prefix("recover-pages/")?),
        _ => return None,
    };
    Some((action, id))
}

pub(super) fn handles(method: &str, path: &str) -> bool {
    route(method, path).is_some()
}

fn identifier(id: &str) -> Option<Uuid> {
    Uuid::parse_str(id)
        .ok()
        .filter(|uuid| uuid.to_string() == id)
}

#[derive(Clone, Copy, Debug, Deserialize, Eq, PartialEq, Serialize)]
#[serde(rename_all = "lowercase")]
enum Kind {
    Docx,
    Pdf,
}
impl Kind {
    fn extension(self) -> &'static str {
        match self {
            Self::Docx => "docx",
            Self::Pdf => "pdf",
        }
    }
}

#[derive(Deserialize, Eq, PartialEq, Serialize)]
#[serde(deny_unknown_fields)]
struct Receipt {
    version: u8,
    id: String,
    kind: Kind,
    filename: String,
    title: String,
    page_range: String,
    pdf_strategy: String,
    source_bytes: u64,
    sha256: String,
}

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct Completion {
    version: u8,
    id: String,
    source_sha256: String,
    result: Value,
}

fn missing_receipt() -> Problem {
    error(404, "未找到原本地队列回执。不会自动重新上传。")
}
fn failed() -> Problem {
    error(503, "无法安全读取或更新本地导入记录，未改动题库。")
}

fn root(project: &Project) -> PathBuf {
    project.state().join(STORAGE)
}
fn directory(project: &Project, id: Uuid) -> PathBuf {
    root(project).join(id.to_string())
}
fn check_directory(project: &Project, dir: &Path) -> Result<()> {
    files::descend(project.root(), dir, false).map_err(|e| {
        if e.kind() == io::ErrorKind::NotFound {
            missing_receipt()
        } else {
            failed()
        }
    })
}
fn decode_file<T: DeserializeOwned>(p: &Path, limit: u64) -> io::Result<Option<T>> {
    match files::read(p, limit) {
        Ok(bytes) => Ok(Some(serde_json::from_slice(&bytes)?)),
        Err(e) if e.kind() == io::ErrorKind::NotFound => Ok(None),
        Err(e) => Err(e),
    }
}
fn write_file(path: &Path, value: &impl Serialize, limit: u64) -> Result<()> {
    let bytes = serde_json::to_vec(value).map_err(|_| failed())?;
    if bytes.len() as u64 > limit {
        return Err(error(413, "本地导入结果超过可保留上限，未写入题库。"));
    }
    files::atomic(path, &bytes, false).map_err(|_| failed())
}
fn digest(s: &str) -> bool {
    s.len() == 64
        && s.bytes()
            .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b))
}
fn load_receipt(dir: &Path, id: Uuid) -> Result<Option<Receipt>> {
    let value: Option<Receipt> =
        decode_file(&dir.join("receipt.json"), RECEIPT_LIMIT).map_err(|_| failed())?;
    if value.as_ref().is_some_and(|r| {
        r.version != 1
            || identifier(&r.id) != Some(id)
            || !(1..=SOURCE_LIMIT).contains(&r.source_bytes)
            || !digest(&r.sha256)
            || !name_matches(&r.filename, r.kind)
            || !bounded_text(&r.title, 512)
            || !bounded_text(&r.page_range, 150)
            || !bounded_text(&r.pdf_strategy, 32)
            || (r.kind == Kind::Docx && (!r.page_range.is_empty() || !r.pdf_strategy.is_empty()))
    }) {
        return Err(failed());
    }
    Ok(value)
}
fn load_result(dir: &Path, receipt: &Receipt) -> Result<Option<Value>> {
    let value: Option<Completion> =
        decode_file(&dir.join("result.json"), RESULT_LIMIT).map_err(|_| failed())?;
    if value.as_ref().is_some_and(|r| {
        r.version != 1
            || r.id != receipt.id
            || r.source_sha256 != receipt.sha256
            || !valid_result(&r.result)
    }) {
        return Err(failed());
    }
    Ok(value.map(|record| record.result))
}
fn read_source(dir: &Path, receipt: &Receipt) -> Result<Vec<u8>> {
    let bytes = files::read(&dir.join("source.bin"), receipt.source_bytes).map_err(|_| failed())?;
    if bytes.len() as u64 != receipt.source_bytes || hash(&bytes) != receipt.sha256 {
        return Err(error(409, "原件不再与本地队列回执一致，未重新处理。"));
    }
    Ok(bytes)
}
fn started(dir: &Path) -> Result<bool> {
    match files::read(&dir.join("started"), 1) {
        Ok(bytes) if bytes == b"1" => Ok(true),
        Err(e) if e.kind() == io::ErrorKind::NotFound => Ok(false),
        _ => Err(failed()),
    }
}

fn quota(project: &Project, wanted: Uuid, additional_source: u64) -> Result<()> {
    let mut count = 0;
    let mut bytes = 0u64;
    let mut pending_directory = false;
    for entry in fs::read_dir(root(project)).map_err(|_| failed())? {
        let entry = entry.map_err(|_| failed())?;
        let id = entry
            .file_name()
            .to_str()
            .and_then(identifier)
            .ok_or_else(failed)?;
        let dir = entry.path();
        files::directory(&dir).map_err(|_| failed())?;
        count += 1;
        pending_directory |= id == wanted;
        match files::open(&dir.join("source.bin")) {
            Ok(file) => {
                let size = file.metadata().map_err(|_| failed())?.len();
                if size > SOURCE_LIMIT {
                    return Err(failed());
                }
                // An unfinished receipt with the same source occupies only its
                // original space; a proven new format cannot replace it.
                if id != wanted {
                    bytes = bytes.checked_add(size).ok_or_else(failed)?;
                }
            }
            Err(err) if err.kind() == io::ErrorKind::NotFound => {}
            Err(_) => return Err(failed()),
        }
        if count > MAX_TRIALS || bytes > SOURCE_BUDGET {
            break;
        }
    }
    if count + usize::from(!pending_directory) > MAX_TRIALS
        || bytes.saturating_add(additional_source) > SOURCE_BUDGET
    {
        return Err(error(429, "本地队列保留量达到上限，未接收新原件。"));
    }
    Ok(())
}

fn bounded_text(s: &str, cap: usize) -> bool {
    s.chars().count() <= cap && !s.chars().any(char::is_control)
}
fn name_matches(name: &str, kind: Kind) -> bool {
    name.len() <= 1024
        && !name.contains(['/', '\\'])
        && !name.chars().any(char::is_control)
        && name
            .rsplit_once('.')
            .is_some_and(|(_, ext)| ext.eq_ignore_ascii_case(kind.extension()))
}
fn read_field(input: &Value, key: &str, cap: usize) -> Result<String> {
    let Some(v) = input.get(key) else {
        return Ok(String::new());
    };
    v.as_str()
        .filter(|s| bounded_text(s, cap))
        .map(str::to_owned)
        .ok_or_else(invalid)
}
fn receive(library: &Library, id: Uuid, form: Form) -> Result<Value> {
    let values = form.data.as_object().ok_or_else(invalid)?;
    if values
        .keys()
        .any(|k| !matches!(k.as_str(), "paper_title" | "page_range" | "pdf_strategy"))
        || form.files.len() != 1
    {
        return Err(error(
            422,
            "须上传一份 Word 或 PDF；本地队列不接受模型选项。",
        ));
    }
    let (key, filename, bytes) = form.files.into_iter().next().ok_or_else(invalid)?;
    if key != "file" {
        return Err(invalid());
    }
    let kind = match filename
        .rsplit_once('.')
        .map(|(_, ext)| ext.to_ascii_lowercase())
        .as_deref()
    {
        Some("docx") => Kind::Docx,
        Some("pdf") => Kind::Pdf,
        _ => return Err(error(422, "本地队列仅支持 Word（.docx）与 PDF。")),
    };
    if !name_matches(&filename, kind) {
        return Err(invalid());
    }
    let title = read_field(&form.data, "paper_title", 512)?;
    let page_range = read_field(&form.data, "page_range", 150)?;
    let pdf_strategy = read_field(&form.data, "pdf_strategy", 32)?;
    if kind == Kind::Docx && (!page_range.is_empty() || !pdf_strategy.is_empty()) {
        return Err(error(422, "Word 不接受 PDF 页码或识别选项。"));
    }
    if bytes.is_empty() {
        return Err(error(422, "原件为空，未登记任务。"));
    }
    let size = bytes.len() as u64;
    if size > SOURCE_LIMIT || size > u64::from(library.policy.document_upload_bytes) {
        return Err(error(413, "文件超过本地队列的单份大小上限。"));
    }
    let pdf_strategy = if kind == Kind::Pdf && pdf_strategy.is_empty() {
        "native_preferred".into()
    } else {
        pdf_strategy
    };
    let record = Receipt {
        version: 1,
        id: id.to_string(),
        kind,
        filename,
        title,
        page_range,
        pdf_strategy,
        source_bytes: size,
        sha256: hash(&bytes),
    };
    let _guard = library.document_queue.lock().map_err(|_| failed())?;
    let dir = directory(&library.project, id);
    let queue = root(&library.project);
    files::descend(library.project.root(), &queue, true).map_err(|_| failed())?;
    match files::descend(library.project.root(), &dir, false) {
        Ok(()) => {
            if let Some(existing) = load_receipt(&dir, id)? {
                if existing != record {
                    return Err(error(409, "该请求号已关联另一份原件或选项，未覆盖。"));
                }
                read_source(&dir, &existing)?;
                return Ok(json!({"status":"success","task_id":id.to_string()}));
            }
            if started(&dir)? || dir.join("result.json").symlink_metadata().is_ok() {
                return Err(failed());
            }
        }
        Err(e) if e.kind() == io::ErrorKind::NotFound => {}
        Err(_) => return Err(failed()),
    }
    quota(&library.project, id, size)?;
    files::descend(library.project.root(), &dir, true).map_err(|_| failed())?;
    let source = dir.join("source.bin");
    match source.symlink_metadata() {
        Ok(_) => {
            if read_source(&dir, &record)? != bytes {
                return Err(error(409, "该请求号下已有不同的原件，未覆盖。"));
            }
        }
        Err(e) if e.kind() == io::ErrorKind::NotFound => {
            files::atomic(&source, &bytes, false).map_err(|_| failed())?;
        }
        Err(_) => return Err(failed()),
    }
    write_file(&dir.join("receipt.json"), &record, RECEIPT_LIMIT)?;
    Ok(json!({"status":"success","task_id":id.to_string()}))
}

fn valid_result(value: &Value) -> bool {
    matches!(
        value["status"].as_str(),
        Some("completed" | "partial" | "error")
    ) && value["data"]
        .as_array()
        .is_some_and(|rows| rows.len() <= 500)
        && value["diagnostics"].is_object()
        && value["page_numbers"].as_array().is_some_and(|rows| {
            rows.len() <= 32 && rows.iter().all(|page| page.as_u64().is_some_and(|n| n > 0))
        })
}

fn status(
    library: &Library,
    receipt: &Receipt,
    value: Option<Value>,
    pending: &str,
) -> Result<Value> {
    let mut result = value
        .unwrap_or_else(|| json!({"status":pending,"data":[],"diagnostics":{},"page_numbers":[]}));
    result["task_id"] = json!(receipt.id);
    result["document_type"] = json!(receipt.kind);
    result["source_filename"] = json!(receipt.filename);
    result["source_available"] = json!(false); // Do not call the legacy task source API.
    result["original_retained"] = json!(true);
    result["can_retry_local"] = json!(result["status"] == "interrupted");
    result["saved_cards"] = if matches!(result["status"].as_str(), Some("completed" | "partial")) {
        super::super::questions::saved_queue_cards(library.project(), &receipt.id)?
    } else {
        json!({})
    };
    Ok(result)
}

struct Active<'a>(&'a Library, Uuid);
impl Drop for Active<'_> {
    fn drop(&mut self) {
        if let Ok(mut active) = self.0.document_queue.lock() {
            if *active == Some(self.1) {
                *active = None;
            }
        }
    }
}

fn run(library: &Library, dir: &Path, receipt: &Receipt) -> Result<Value> {
    let id = identifier(&receipt.id).ok_or_else(failed)?;
    let mut guard = library.document_queue.lock().map_err(|_| failed())?;
    if let Some(value) = load_result(dir, receipt)? {
        drop(guard);
        return status(library, receipt, Some(value), "");
    }
    if let Some(active) = *guard {
        return if active == id {
            status(library, receipt, None, "processing")
        } else {
            Err(error(409, "另一份本地原件正在处理，请待本次完成。"))
        };
    }
    let bytes = read_source(dir, receipt)?;
    if !started(dir)? {
        files::atomic(&dir.join("started"), b"1", false).map_err(|_| failed())?;
    }
    *guard = Some(id);
    drop(guard);
    let _active = Active(library, id);
    let processor = match receipt.kind {
        Kind::Docx => p8::queue_word(library, &bytes, &receipt.title, &receipt.id),
        Kind::Pdf => super::super::native_queue_pdf::process(
            library,
            &bytes,
            &receipt.title,
            &receipt.page_range,
            &receipt.pdf_strategy,
        ),
    };
    let result = processor.unwrap_or_else(|Problem(_, reply)| {
        let details = reply["message"]
            .as_str()
            .filter(|s| s.chars().count() <= 512)
            .unwrap_or("此原件不支持在本地处理，未生成题卡。");
        json!({"status":"error","data":[],"page_numbers":[],"diagnostics":{},"error":details})
    });
    let result = if valid_result(&result) {
        result
    } else {
        json!({"status":"error","data":[],"page_numbers":[],"diagnostics":{},
               "error":"本地处理没有返回完整且有界的题卡，已保留原件。"})
    };
    let mut completion = Completion {
        version: 1,
        id: receipt.id.clone(),
        source_sha256: receipt.sha256.clone(),
        result,
    };
    let path = dir.join("result.json");
    if let Err(Problem(code, info)) = write_file(&path, &completion, RESULT_LIMIT) {
        if code != 413 {
            return Err(Problem(code, info));
        }
        completion.result = json!({"status":"error","data":[],"page_numbers":[],"diagnostics":{},
                                   "error":"本地题卡结果超过保留上限，已保留原件。"});
        write_file(&path, &completion, RESULT_LIMIT)?;
    }
    status(library, receipt, Some(completion.result), "")
}

fn private_reply(status: u16, value: Value) -> Response {
    let mut reply = Response::json(status, value);
    reply
        .headers
        .push(("cache-control".into(), "no-store".into()));
    reply
}

pub(super) fn respond(library: &Library, method: &str, path: &str, form: Form) -> Result<Response> {
    let (action, id) = route(method, path).ok_or_else(missing_receipt)?;
    let id = identifier(id).ok_or_else(|| error(400, "本地导入请求号无效。"))?;
    if matches!(action, Action::Receive) {
        return Ok(private_reply(200, receive(library, id, form)?));
    }
    if !form.files.is_empty()
        || (!matches!(action, Action::Recover)
            && !(form.data.is_null() || form.data.as_object().is_some_and(|o| o.is_empty())))
    {
        return Err(invalid());
    }
    let dir = directory(&library.project, id);
    check_directory(&library.project, &dir)?;
    let receipt = load_receipt(&dir, id)?.ok_or_else(missing_receipt)?;
    match action {
        Action::Recoveries | Action::Recover | Action::RecoveryReceipt(_) => {
            recovery::respond(library, &dir, &receipt, action, form.data)
        }
        Action::Run => Ok(private_reply(200, run(library, &dir, &receipt)?)),
        Action::Status => {
            let active = library.document_queue.lock().map_err(|_| failed())?;
            let result = load_result(&dir, &receipt)?;
            let state = if *active == Some(id) {
                "processing"
            } else if started(&dir)? {
                "interrupted"
            } else {
                "queued"
            };
            drop(active);
            Ok(private_reply(
                200,
                status(library, &receipt, result, state)?,
            ))
        }
        Action::Source => {
            let body = read_source(&dir, &receipt)?;
            Ok(Response {
                status: 200,
                content_type: match receipt.kind {
                    Kind::Docx => {
                        "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
                    }
                    Kind::Pdf => "application/pdf",
                },
                headers: vec![
                    ("cache-control".into(), "private, no-store".into()),
                    ("x-content-type-options".into(), "nosniff".into()),
                    (
                        "content-disposition".into(),
                        format!(
                            "attachment; filename=\"source.{}\"",
                            receipt.kind.extension()
                        ),
                    ),
                ],
                body,
            })
        }
        Action::Receive => unreachable!(),
    }
}

/// An explicit question save may refer only to a card which actually exists
/// in the independently committed native result; edits to that card are still
/// allowed. This check does not acquire the queue lock or modify either file.
pub(in crate::library) fn validated_queue_card(
    project: &Project,
    task_id: &str,
    index: usize,
) -> Result<()> {
    let id = identifier(task_id).ok_or_else(invalid)?;
    if index >= 500 {
        return Err(invalid());
    }
    let dir = directory(project, id);
    check_directory(project, &dir)?;
    let receipt = load_receipt(&dir, id)?.ok_or_else(missing_receipt)?;
    let result = load_result(&dir, &receipt)?.ok_or_else(missing_receipt)?;
    if matches!(result["status"].as_str(), Some("completed" | "partial"))
        && result["data"].get(index).is_some_and(Value::is_object)
    {
        Ok(())
    } else {
        Err(error(422, "该本地导入题卡尚未生成，未写入题库。"))
    }
}

/// Words may reference deterministic temporary images from surviving tasks,
/// including another question in the same review. Do not quarantine them just
/// because the process stopped before writing its result or an index is corrupt.
pub(in crate::library) fn protects_asset(project: &Project, url: &str) -> bool {
    let lower = url.to_ascii_lowercase();
    let Some(remainder) = lower.strip_prefix("/static/uploads/tmp/mbqueue-") else {
        return false;
    };
    let Some(id) = remainder.get(..36).and_then(identifier) else {
        return false;
    };
    if remainder.as_bytes().get(36) != Some(&b'-') {
        return false;
    }
    // Treat an unreadable or reparse-backed queue path as a reason to leave
    // this reserved namespace alone, not as an invitation to move images.
    match files::descend(project.root(), &directory(project, id), false) {
        Ok(()) => true,
        Err(e) => e.kind() != io::ErrorKind::NotFound,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn trial() -> (tempfile::TempDir, Project, Library) {
        let temp = tempfile::tempdir().unwrap();
        let root = temp
            .path()
            .join(".system_generated/native-validation/p5-document-queue");
        fs::create_dir_all(&root).unwrap();
        fs::write(
            root.join(".mathbank-lab"),
            "7522ac3aa20f3cfe58eec81697a5934f3568fe8a",
        )
        .unwrap();
        let project = Project::open(&root).unwrap();
        let library = Library::open_lab(project.clone()).unwrap();
        (temp, project, library)
    }

    fn form(bytes: &[u8], title: &str) -> Form {
        Form {
            data: json!({"paper_title":title}),
            files: vec![("file".into(), "合成卷.docx".into(), bytes.to_vec())],
        }
    }

    fn get(library: &Library, id: Uuid) -> Value {
        let response = library.dispatch("GET", &format!("{PREFIX}{id}"), "", Vec::new(), None);
        let json: Value = serde_json::from_slice(&response.body).unwrap();
        assert_eq!(response.status, 200, "{json}");
        assert!(response
            .headers
            .iter()
            .any(|(k, v)| k == "cache-control" && v == "no-store"));
        json
    }

    #[test]
    fn durable_identity_and_interruption_never_replays_an_accepted_document() {
        let (_temp, project, library) = trial();
        let id = Uuid::new_v4();
        let route = format!("{PREFIX}{id}");
        let bytes = b"synthetic bytes, deliberately invalid as a Word package";
        assert_eq!(
            receive(&library, id, form(bytes, "选好的标题")).unwrap()["task_id"],
            id.to_string()
        );
        assert_eq!(get(&library, id)["status"], "queued");
        receive(&library, id, form(bytes, "选好的标题")).unwrap();
        assert_eq!(
            receive(&library, id, form(bytes, "另一标题"))
                .unwrap_err()
                .0,
            409
        );
        assert_eq!(
            receive(&library, id, form(b"new source", "选好的标题"))
                .unwrap_err()
                .0,
            409
        );
        let store = directory(&project, id);
        files::atomic(&store.join("started"), b"1", false).unwrap();
        *library.document_queue.lock().unwrap() = Some(id);
        assert_eq!(get(&library, id)["status"], "processing");
        drop(library);

        let reopened = Library::open_lab(project).unwrap();
        let result = get(&reopened, id);
        assert_eq!(result["status"], "interrupted");
        assert_eq!(result["can_retry_local"], true);
        let source = reopened.dispatch("GET", &format!("{route}/source"), "", vec![], None);
        assert_eq!(source.status, 200);
        assert_eq!(source.body, bytes);
        let error = reopened.dispatch("POST", &format!("{route}/run"), "", vec![], None);
        assert_eq!(error.status, 200);
        assert_eq!(get(&reopened, id)["status"], "error");
        assert_eq!(
            error.body,
            reopened
                .dispatch("POST", &format!("{route}/run"), "", vec![], None)
                .body
        );
        assert_eq!(
            reopened
                .request("GET", "/api/stats", &Value::Null, None)
                .unwrap()["total_count"],
            0
        );
        assert!(validated_queue_card(&reopened.project, &id.to_string(), 0).is_err());
        assert_eq!(
            reopened
                .dispatch(
                    "GET",
                    &format!("{PREFIX}{}", Uuid::new_v4()),
                    "",
                    vec![],
                    None
                )
                .status,
            404
        );
        fs::write(store.join("source.bin"), vec![b'x'; bytes.len()]).unwrap();
        assert_eq!(
            reopened
                .dispatch("GET", &format!("{route}/source"), "", vec![], None)
                .status,
            409
        );
    }

    #[test]
    fn task_lock_and_queue_quota_leave_originals_intact() {
        let (_temp, project, library) = trial();
        let first = Uuid::new_v4();
        let second = Uuid::new_v4();
        receive(&library, first, form(b"first", "第一份")).unwrap();
        receive(&library, second, form(b"second", "第二份")).unwrap();
        *library.document_queue.lock().unwrap() = Some(first);
        let response = library.dispatch("POST", &format!("{PREFIX}{second}/run"), "", vec![], None);
        assert_eq!(response.status, 409);
        assert_eq!(get(&library, second)["status"], "queued");
        assert_eq!(get(&library, first)["status"], "processing");
        *library.document_queue.lock().unwrap() = None;
        for _ in 2..MAX_TRIALS {
            fs::create_dir(directory(&project, Uuid::new_v4())).unwrap();
        }
        let extra = Uuid::new_v4();
        assert_eq!(
            receive(&library, extra, form(b"extra", "其他"))
                .unwrap_err()
                .0,
            429
        );
        assert!(!directory(&project, extra).exists());
        assert_eq!(
            fs::read(directory(&project, first).join("source.bin")).unwrap(),
            b"first"
        );
    }

    #[test]
    fn retirement_ignores_surviving_queue_images_even_without_a_complete_result() {
        let (_temp, project, library) = trial();
        let id = Uuid::new_v4();
        receive(&library, id, form(b"pending", "尚未完成")).unwrap();
        let folder = project.root().join("static/uploads/tmp");
        fs::create_dir_all(&folder).unwrap();
        let filename = format!("mbqueue-{id}-0.png");
        let image = folder.join(&filename);
        fs::write(&image, b"isolated fixture").unwrap();
        let url = format!("/static/uploads/tmp/{filename}");
        assert!(protects_asset(&project, &url));
        assert!(!protects_asset(
            &project,
            &format!("/static/uploads/tmp/mbqueue-{}-0.png", Uuid::new_v4())
        ));
        assert_eq!(library.retire(HashSet::from([url]), true).unwrap(), 0);
        assert_eq!(fs::read(image).unwrap(), b"isolated fixture");
    }
}
