//! Explicit page-only inspection of a previously committed native PDF. Never
//! merges into the queue draft or makes the result eligible for question save.
use super::*;
use crate::library::native_queue_pdf;
use std::collections::BTreeSet;

const MAX_ATTEMPTS: usize = 8;
const MAX_PAGES: usize = 8;
const RECOVERY_RESULT_LIMIT: u64 = 2 << 20;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Request {
    request_id: String,
    page_numbers: Vec<u32>,
}

#[derive(Deserialize, Eq, PartialEq, Serialize)]
#[serde(deny_unknown_fields)]
struct Intent {
    version: u8,
    task_id: String,
    request_id: String,
    source_sha256: String,
    original_result_sha256: String,
    page_numbers: Vec<u32>,
}

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct ResultRecord {
    version: u8,
    intent_sha256: String,
    result_sha256: String,
    result: Value,
}

fn seal(value: &impl Serialize) -> Result<String> {
    serde_json::to_vec(value)
        .map(|encoded| hash(&encoded))
        .map_err(|_| failed())
}

fn valid_pages(pages: &[u32]) -> bool {
    !pages.is_empty()
        && pages.len() <= MAX_PAGES
        && pages.first().is_some_and(|page| *page > 0)
        && pages.windows(2).all(|pair| pair[0] < pair[1])
}

fn eligible_pages(receipt: &Receipt, result: &Value) -> Result<BTreeSet<u32>> {
    if receipt.kind != Kind::Pdf
        || receipt.pdf_strategy != "native_preferred"
        || result["status"] != "partial"
        || result["diagnostics"]["native_pdf_queue"] != true
    {
        return Ok(BTreeSet::new());
    }
    let recorded = result["page_numbers"].as_array().ok_or_else(failed)?;
    let original = native_queue_pdf::page_selection(&receipt.page_range).ok_or_else(failed)?;
    let count = result["diagnostics"]["source_page_count"]
        .as_u64()
        .ok_or_else(failed)?;
    let diagnostics = &result["diagnostics"];
    if diagnostics
        .get("document_sha256")
        .is_some_and(|digest| digest.as_str() != Some(receipt.sha256.as_str()))
    {
        return Err(failed());
    }
    let mut review = BTreeSet::new();
    for (field, object) in [
        ("native_pdf_review_pages", true),
        ("native_pdf_text_omitted_pages", false),
    ] {
        if let Some(value) = diagnostics.get(field) {
            let list = value
                .as_array()
                .filter(|list| list.len() <= 32)
                .ok_or_else(failed)?;
            for item in list {
                let number = if object { &item["page_number"] } else { item };
                let page = number
                    .as_u64()
                    .and_then(|n| u32::try_from(n).ok())
                    .filter(|page| *page > 0 && u64::from(*page) <= count)
                    .ok_or_else(failed)?;
                if !recorded.iter().any(|n| n.as_u64() == Some(u64::from(page)))
                    || original
                        .as_ref()
                        .is_some_and(|pages| !pages.contains(&(page - 1)))
                {
                    return Err(failed());
                }
                review.insert(page);
            }
        }
    }
    for card in result["data"].as_array().ok_or_else(failed)? {
        if let Some(page) = card["source_review"]["native_pdf_page"]
            .as_u64()
            .and_then(|n| u32::try_from(n).ok())
        {
            review.remove(&page);
        }
    }
    Ok(review)
}

fn intent_path(recoveries: &Path, id: Uuid) -> PathBuf {
    recoveries.join(format!("{id}.start.json"))
}

fn result_path(recoveries: &Path, id: Uuid) -> PathBuf {
    recoveries.join(format!("{id}.result.json"))
}

fn accepted(
    recoveries: &Path,
    id: Uuid,
    receipt: &Receipt,
    original: &str,
    eligible: &BTreeSet<u32>,
) -> Result<Option<Intent>> {
    let record: Option<Intent> =
        decode_file(&intent_path(recoveries, id), RECEIPT_LIMIT).map_err(|_| failed())?;
    if record.as_ref().is_some_and(|intent| {
        intent.version != 1
            || identifier(&intent.request_id) != Some(id)
            || intent.task_id != receipt.id
            || intent.source_sha256 != receipt.sha256
            || intent.original_result_sha256 != original
            || !valid_pages(&intent.page_numbers)
            || !intent.page_numbers.iter().all(|p| eligible.contains(p))
    }) {
        return Err(failed());
    }
    Ok(record)
}

fn matches_result(value: &Value, pages: &[u32]) -> bool {
    let chosen = |v: &Value| {
        v.as_u64()
            .and_then(|n| u32::try_from(n).ok())
            .is_some_and(|page| pages.contains(&page))
    };
    let diagnostics = &value["diagnostics"];
    valid_result(value)
        && diagnostics["native_pdf_queue"] == true
        && diagnostics["model_requests"] == 0
        && [
            ("native_pdf_review_pages", true),
            ("native_pdf_text_pages", true),
            ("native_pdf_text_omitted_pages", false),
        ]
        .iter()
        .all(|(field, object)| {
            diagnostics.get(*field).is_none_or(|entries| {
                entries.as_array().is_some_and(|entries| {
                    entries.len() <= pages.len()
                        && entries.iter().all(|entry| {
                            chosen(if *object {
                                &entry["page_number"]
                            } else {
                                entry
                            })
                        })
                })
            })
        })
        && value["page_numbers"]
            .as_array()
            .is_some_and(|actual| actual.iter().all(chosen))
        && value["data"].as_array().is_some_and(|cards| {
            cards.iter().all(|card| {
                chosen(&card["source_review"]["native_pdf_page"])
                    && card["image_paths"].as_array().is_some_and(Vec::is_empty)
            })
        })
}

fn completed(recoveries: &Path, id: Uuid, intent: &Intent) -> Result<Option<Value>> {
    let value: Option<ResultRecord> =
        decode_file(&result_path(recoveries, id), RECOVERY_RESULT_LIMIT).map_err(|_| failed())?;
    if let Some(record) = value {
        if record.version != 1
            || record.intent_sha256 != seal(intent)?
            || !matches_result(&record.result, &intent.page_numbers)
            || record.result_sha256 != seal(&record.result)?
        {
            return Err(failed());
        }
        Ok(Some(record.result))
    } else {
        Ok(None)
    }
}

fn body(intent: &Intent, result: Option<Value>, summary: bool) -> Value {
    let mut value = json!({
        "task_id":intent.task_id,
        "request_id":intent.request_id,
        "page_numbers":intent.page_numbers,
        "status":if result.is_some() { "finished" } else { "recorded" },
        "read_only":true
    });
    if let Some(result) = result {
        value["result_status"] = result["status"].clone();
        if !summary {
            value["result"] = result;
        }
    }
    value
}

fn ids(recoveries: &Path) -> Result<BTreeSet<Uuid>> {
    let children = match fs::read_dir(recoveries) {
        Ok(children) => children,
        Err(e) if e.kind() == io::ErrorKind::NotFound => return Ok(BTreeSet::new()),
        Err(_) => return Err(failed()),
    };
    let mut requests = BTreeSet::new();
    for (index, child) in children.enumerate() {
        // Also bound debris left by a process termination during publication.
        if index >= MAX_ATTEMPTS * 4 {
            return Err(failed());
        }
        let child = child.map_err(|_| failed())?;
        if let Some(id) = child
            .file_name()
            .to_str()
            .and_then(|name| name.strip_suffix(".start.json"))
            .and_then(identifier)
        {
            requests.insert(id);
        }
    }
    if requests.len() > MAX_ATTEMPTS {
        return Err(failed());
    }
    Ok(requests)
}

fn safe_failure() -> Value {
    json!({"status":"error","data":[],"page_numbers":[],
        "diagnostics":{"native_pdf_queue":true,"model_requests":0},
        "error":"本地选页核对没有生成可验证的结果；原稿和原题卡未改动。"})
}

pub(super) fn respond(
    library: &Library,
    dir: &Path,
    receipt: &Receipt,
    action: Action<'_>,
    data: Value,
) -> Result<Response> {
    let result = load_result(dir, receipt)?.unwrap_or(Value::Null);
    let original = seal(&result)?;
    let eligible = eligible_pages(receipt, &result)?;
    let recoveries = dir.join("recoveries");
    match files::descend(library.project.root(), &recoveries, false) {
        Ok(()) => {}
        Err(e) if e.kind() == io::ErrorKind::NotFound => {}
        Err(_) => return Err(failed()),
    }
    match action {
        Action::Recoveries => {
            let mut attempts = Vec::new();
            for id in ids(&recoveries)? {
                let intent =
                    accepted(&recoveries, id, receipt, &original, &eligible)?.ok_or_else(failed)?;
                attempts.push(body(&intent, completed(&recoveries, id, &intent)?, true));
            }
            Ok(private_reply(
                200,
                json!({"task_id":receipt.id,
                "eligible_pages":eligible,"max_pages_per_request":MAX_PAGES,
                "recoveries":attempts,"read_only":true}),
            ))
        }
        Action::RecoveryReceipt(request) => {
            let id = identifier(request).ok_or_else(invalid)?;
            let intent = accepted(&recoveries, id, receipt, &original, &eligible)?
                .ok_or_else(|| error(404, "未找到选页核对回执。"))?;
            Ok(private_reply(
                200,
                body(&intent, completed(&recoveries, id, &intent)?, false),
            ))
        }
        Action::Recover => {
            let request: Request = serde_json::from_value(data).map_err(|_| invalid())?;
            let id = identifier(&request.request_id).ok_or_else(invalid)?;
            if !valid_pages(&request.page_numbers)
                || !request.page_numbers.iter().all(|p| eligible.contains(p))
            {
                return Err(error(
                    422,
                    "仅可重新核对原任务中尚待核对的已选页；请按升序提交互不重复的页码。",
                ));
            }
            let mut guard = library.document_queue.lock().map_err(|_| failed())?;
            if let Some(intent) = accepted(&recoveries, id, receipt, &original, &eligible)? {
                if intent.page_numbers != request.page_numbers {
                    return Err(error(409, "选页回执已绑定其他页码；没有重新处理。"));
                }
                drop(guard);
                return Ok(private_reply(
                    200,
                    body(&intent, completed(&recoveries, id, &intent)?, false),
                ));
            }
            if guard.is_some() {
                return Err(error(409, "另一份本地原件正在处理，请待本次完成。"));
            }
            if ids(&recoveries)?.len() >= MAX_ATTEMPTS {
                return Err(error(429, "此原件的选页核对回执已达保留上限。"));
            }
            let bytes = read_source(dir, receipt)?;
            let intent = Intent {
                version: 1,
                task_id: receipt.id.clone(),
                request_id: request.request_id,
                source_sha256: receipt.sha256.clone(),
                original_result_sha256: original,
                page_numbers: request.page_numbers,
            };
            files::descend(library.project.root(), &recoveries, true).map_err(|_| failed())?;
            write_file(&intent_path(&recoveries, id), &intent, RECEIPT_LIMIT)?;
            let task = identifier(&receipt.id).ok_or_else(failed)?;
            *guard = Some(task);
            drop(guard);
            let _active = Active(library, task);
            let ranges = intent
                .page_numbers
                .iter()
                .map(u32::to_string)
                .collect::<Vec<_>>()
                .join(",");
            let result = native_queue_pdf::process(
                library,
                &bytes,
                &receipt.title,
                &ranges,
                &receipt.pdf_strategy,
            )
            .ok()
            .filter(|value| matches_result(value, &intent.page_numbers))
            .unwrap_or_else(safe_failure);
            let mut record = ResultRecord {
                version: 1,
                intent_sha256: seal(&intent)?,
                result_sha256: seal(&result)?,
                result,
            };
            let path = result_path(&recoveries, id);
            if let Err(Problem(code, info)) = write_file(&path, &record, RECOVERY_RESULT_LIMIT) {
                if code != 413 {
                    return Err(Problem(code, info));
                }
                record.result = safe_failure();
                record.result_sha256 = seal(&record.result)?;
                write_file(&path, &record, RECOVERY_RESULT_LIMIT)?;
            }
            Ok(private_reply(
                200,
                body(&intent, Some(record.result), false),
            ))
        }
        _ => unreachable!(),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn receipt() -> Receipt {
        Receipt {
            version: 1,
            id: Uuid::new_v4().to_string(),
            kind: Kind::Pdf,
            filename: "fixture.pdf".into(),
            title: "Synthetic exercise".into(),
            page_range: "1-3".into(),
            pdf_strategy: "native_preferred".into(),
            source_bytes: 30,
            sha256: hash(b"source"),
        }
    }

    #[test]
    fn eligible_selection_uses_original_selection_and_excludes_committed_pages() {
        let receipt = receipt();
        let mut original = json!({"status":"partial", "page_numbers":[1,2,3],
            "diagnostics":{"native_pdf_queue":true,"source_page_count":8,
                "native_pdf_review_pages":[{"page_number":1},{"page_number":2}],
                "native_pdf_text_omitted_pages":[3]},
            "data":[{"source_review":{"native_pdf_page":2}}]});
        assert_eq!(
            eligible_pages(&receipt, &original).unwrap(),
            BTreeSet::from([1, 3])
        );
        original["page_numbers"] = json!([1, 2, 3, 4]);
        original["diagnostics"]["native_pdf_text_omitted_pages"] = json!([4]);
        assert!(eligible_pages(&receipt, &original).is_err());
        for bad in [vec![], vec![0], vec![2, 1], vec![1, 1], (1..=9).collect()] {
            assert!(!valid_pages(&bad));
        }
        assert!(valid_pages(&[1, 3]));
    }

    #[test]
    fn receipt_binds_original_identity_and_sealed_result_without_retrying() {
        let temp = tempfile::tempdir().unwrap();
        let receipt = receipt();
        let id = Uuid::new_v4();
        let allowed = BTreeSet::from([2]);
        let prior = hash(b"original");
        let intent = Intent {
            version: 1,
            task_id: receipt.id.clone(),
            request_id: id.to_string(),
            source_sha256: receipt.sha256.clone(),
            original_result_sha256: prior.clone(),
            page_numbers: vec![2],
        };
        write_file(&intent_path(temp.path(), id), &intent, RECEIPT_LIMIT).unwrap();
        let found = accepted(temp.path(), id, &receipt, &prior, &allowed)
            .unwrap()
            .unwrap();
        assert_eq!(body(&found, None, true)["status"], "recorded");
        assert!(completed(temp.path(), id, &found).unwrap().is_none());
        let result = safe_failure();
        let record = ResultRecord {
            version: 1,
            intent_sha256: seal(&found).unwrap(),
            result_sha256: seal(&result).unwrap(),
            result,
        };
        let path = result_path(temp.path(), id);
        write_file(&path, &record, RECOVERY_RESULT_LIMIT).unwrap();
        let done = completed(temp.path(), id, &found).unwrap().unwrap();
        assert_eq!(body(&found, Some(done), true)["status"], "finished");
        assert!(accepted(temp.path(), id, &receipt, &hash(b"changed"), &allowed).is_err());
        let mut modified = record;
        modified.result["error"] = "different".into();
        fs::write(path, serde_json::to_vec(&modified).unwrap()).unwrap();
        assert!(completed(temp.path(), id, &found).is_err());
    }

    #[cfg(feature = "mupdf")]
    #[test]
    fn actual_mupdf_recovery_still_refuses_vector_page_and_never_changes_queue() {
        use std::fmt::Write as _;
        let temp = tempfile::tempdir().unwrap();
        let root = temp
            .path()
            .join(".system_generated/native-validation/p5-page-recovery");
        fs::create_dir_all(&root).unwrap();
        fs::write(
            root.join(".mathbank-lab"),
            "7522ac3aa20f3cfe58eec81697a5934f3568fe8a",
        )
        .unwrap();
        let project = Project::open(&root).unwrap();
        let library = Library::open_lab(project.clone()).unwrap();
        let mut objects = vec![
            "<< /Type /Catalog /Pages 2 0 R >>".to_owned(),
            "<< /Type /Pages /Kids [4 0 R 6 0 R 8 0 R] /Count 3 >>".to_owned(),
            "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>".to_owned(),
        ];
        for content in [
            "BT /F1 12 Tf 36 680 Td (1. State the premise.) Tj ET",
            "BT /F1 12 Tf 36 680 Td (2. Describe the drawing.) Tj ET\n40 400 45 45 re S",
            "BT /F1 12 Tf 36 680 Td (3. State the rule.) Tj ET",
        ] {
            let stream = objects.len() + 2;
            objects.push(format!("<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 720] /Resources << /Font << /F1 3 0 R >> >> /Contents {stream} 0 R >>"));
            objects.push(format!(
                "<< /Length {} >>\nstream\n{content}\nendstream",
                content.len()
            ));
        }
        let mut pdf = "%PDF-1.4\n".to_owned();
        let mut offsets = Vec::new();
        for (i, object) in objects.iter().enumerate() {
            offsets.push(pdf.len());
            writeln!(pdf, "{} 0 obj\n{object}\nendobj", i + 1).unwrap();
        }
        let xref = pdf.len();
        writeln!(pdf, "xref\n0 {}\n0000000000 65535 f ", offsets.len() + 1).unwrap();
        for offset in offsets {
            writeln!(pdf, "{offset:010} 00000 n ").unwrap();
        }
        writeln!(
            pdf,
            "trailer\n<< /Size {} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF",
            objects.len() + 1
        )
        .unwrap();
        let id = Uuid::new_v4();
        let task = format!("{PREFIX}{id}");
        let base = format!("{task}/recover-pages");
        receive(&library, id, Form {
            data:json!({"paper_title":"Synthetic exercise","page_range":"1-3","pdf_strategy":"native_preferred"}),
            files:vec![("file".into(),"fixture.pdf".into(),pdf.clone().into_bytes())]
        }).unwrap();
        let request = |lib: &Library, method: &str, path: &str, data: Value, expect| {
            let response = lib.dispatch(
                method,
                path,
                "application/json",
                serde_json::to_vec(&data).unwrap(),
                None,
            );
            let value: Value = serde_json::from_slice(&response.body).unwrap();
            assert_eq!(response.status, expect, "{value}");
            value
        };
        let original = request(&library, "POST", &format!("{task}/run"), Value::Null, 200);
        assert_eq!(original["status"], "partial", "{original}");
        assert_eq!(original["data"].as_array().unwrap().len(), 2);
        let folder = directory(&project, id);
        let source = fs::read(folder.join("source.bin")).unwrap();
        let before = fs::read(folder.join("result.json")).unwrap();
        assert_eq!(
            request(&library, "GET", &base, Value::Null, 200)["eligible_pages"],
            json!([2])
        );
        assert!(!folder.join("recoveries").exists());
        let recovery_id = Uuid::new_v4();
        let selected = json!({"request_id":recovery_id.to_string(),"page_numbers":[2]});
        request(
            &library,
            "POST",
            &base,
            json!({"request_id":recovery_id.to_string(),"page_numbers":[1]}),
            422,
        );
        let retried = request(&library, "POST", &base, selected.clone(), 200);
        assert_eq!(retried["status"], "finished");
        assert_eq!(retried["result"]["status"], "partial", "{retried}");
        assert_eq!(retried["result"]["page_numbers"], json!([2]));
        assert_eq!(retried["result"]["data"], json!([]));
        assert_eq!(retried["result"]["diagnostics"]["model_requests"], 0);
        drop(library);
        let library = Library::open_lab(project).unwrap();
        assert_eq!(
            request(
                &library,
                "GET",
                &format!("{base}/{recovery_id}"),
                Value::Null,
                200
            ),
            retried
        );
        assert_eq!(request(&library, "POST", &base, selected, 200), retried);
        assert_eq!(fs::read(folder.join("source.bin")).unwrap(), source);
        assert_eq!(fs::read(folder.join("result.json")).unwrap(), before);
        assert_eq!(
            library
                .request("GET", "/api/stats", &Value::Null, None)
                .unwrap()["total_count"],
            0
        );
    }
}
