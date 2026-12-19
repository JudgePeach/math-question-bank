use mathbank_api::library::Library;
use mathbank_core::paths::Project;
use mathbank_storage::{readonly::ReadOnlyDatabase, schema};
use serde_json::{json, Value};

#[test]
fn document_lifetime_lock_excludes_deletion_and_draft_changes() {
    use mathbank_core::files;
    use mathbank_document::{lease::ProjectLease, DocumentPaths};
    let (_lab, root, _service) = setup();
    let id = "709af231-fd8f-4c41-8500-f724719c243e";
    let dir = DocumentPaths::from(&root).projects;
    fs::create_dir_all(dir.join(".locks")).unwrap();
    fs::create_dir(dir.join(id)).unwrap();
    let open = |suffix: &str| {
        files::lock_handle(&dir.join(".locks").join(format!("{id}.{suffix}"))).unwrap()
    };
    let (lease, mutex) = (open("lease"), open("lock"));
    let first = ProjectLease::acquire(&root, id, false).unwrap();
    lease.try_lock_shared().unwrap();
    lease.unlock().unwrap();
    assert!(matches!(
        lease.try_lock(),
        Err(fs::TryLockError::WouldBlock)
    ));
    assert!(matches!(
        mutex.try_lock(),
        Err(fs::TryLockError::WouldBlock)
    ));
    drop(first);
    let exclusive = ProjectLease::acquire(&root, id, true).unwrap();
    assert!(matches!(
        lease.try_lock_shared(),
        Err(fs::TryLockError::WouldBlock)
    ));
    drop(exclusive);
    lease.try_lock().unwrap();
    mutex.try_lock().unwrap();
    assert!(ProjectLease::acquire(&root, "../bad", false).is_err());
}

#[test]
fn invalid_settings_preserve_comments_and_masked_secrets() {
    let (_lab, root, service) = setup();
    fs::write(
        root.environment(),
        "# keep\nCUSTOM_TEST=abc\nDEEPSEEK_API_KEY=synthetic-only\n",
    )
    .unwrap();
    let conf = get(&service, "/api/settings");
    assert_eq!(conf["deepseek_key"], "synt••••only");
    let mut fields =
        json!({"deepseek_key":conf["deepseek_key"],"prefer_solve_model":"custom model (high)"});
    service
        .request("POST", "/api/settings/save", &fields, None)
        .unwrap();
    let before = fs::read_to_string(root.environment()).unwrap();
    assert!(before.contains("# keep\nCUSTOM_TEST=abc\nDEEPSEEK_API_KEY=synthetic-only\n"));
    for value in ["first\nsecond", "first\rsecond", "bad\0"] {
        fields["prefer_solve_model"] = value.into();
        assert_eq!(
            service
                .request("POST", "/api/settings/save", &fields, None)
                .unwrap_err()
                .0,
            400
        );
        assert_eq!(fs::read_to_string(root.environment()).unwrap(), before);
    }
}
use std::{fs, sync::Arc};

fn setup() -> (tempfile::TempDir, Project, Library) {
    let temp = tempfile::tempdir().unwrap();
    let root = temp
        .path()
        .join(".system_generated/native-validation/p5-test");
    fs::create_dir_all(&root).unwrap();
    fs::write(
        root.join(".mathbank-lab"),
        "7522ac3aa20f3cfe58eec81697a5934f3568fe8a",
    )
    .unwrap();
    let project = Project::open(&root).unwrap();
    let service = Library::open_lab(project.clone()).unwrap();
    (temp, project, service)
}
fn form(content: &str) -> Value {
    json!({"content":content,"question_type":"detailed_answer","difficulty":"normal","expected_version_code":"A"})
}
fn post(s: &Library, v: &Value) -> Value {
    s.request("POST", "/api/questions", v, None).unwrap()["question"].clone()
}
fn get(s: &Library, path: &str) -> Value {
    s.request("GET", path, &Value::Null, None).unwrap()
}
#[test]
fn sharing_tasks_are_idempotent_across_retries_and_restarts() {
    let (_lab, root, s) = setup();
    let mut q = form("正弦值 $\\sin x$ 为多少？");
    q["source"] = "例%_题".into();
    q["answer_markdown"] = "保密资料".into();
    q["knowledge_points"] = json!([{"code":"1015","status":"suggested"}]);
    post(&s, &q);
    post(&s, &form("已知两个不同的正整数，求其最小公倍数。"));
    let select = |v: Value| {
        let r = s.dispatch(
            "POST",
            "/api/library-transfer/preview",
            "application/json",
            v.to_string().into_bytes(),
            None,
        );
        assert_eq!(r.status, 200);
        serde_json::from_slice::<Value>(&r.body).unwrap()
    };
    let page = select(
        json!({"filters":{"source_keywords":["%_"],"search":"保密资料","knowledge_point_codes":["1015"]}}),
    );
    assert_eq!(page["total"], 1);
    assert!(!page.to_string().contains("保密资料"));
    let page = select(json!({"question_ids":[2,999,1]}));
    assert_eq!(page["missing_ids"], json!([999]));
    assert_eq!(page["items"][0]["id"], 2);
    let archive = s.dispatch(
        "POST",
        "/api/library-transfer/export",
        "application/json",
        br#"{"question_ids":[1]}"#.to_vec(),
        None,
    );
    assert_eq!(archive.status, 200);
    let submit = |s: &Library, id: &str| {
        let mut body=format!("--x\r\nContent-Disposition: form-data; name=\"client_request_id\"\r\n\r\n{id}\r\n--x\r\nContent-Disposition: form-data; name=\"file\"; filename=\"library.zip\"\r\nContent-Type: application/zip\r\n\r\n").into_bytes();
        body.extend_from_slice(&archive.body);
        body.extend_from_slice(b"\r\n--x--\r\n");
        s.dispatch(
            "POST",
            "/api/library-transfer/tasks/import",
            "multipart/form-data; boundary=x",
            body,
            None,
        )
    };
    let check = |s: &Library, id: &str| {
        let path = format!("/api/library-transfer/tasks/{id}");
        for _ in 0..600 {
            let result = s.dispatch("GET", &path, "", vec![], None);
            assert_eq!(result.status, 200);
            let status: Value = serde_json::from_slice(&result.body).unwrap();
            if !matches!(
                status["status"].as_str(),
                Some("running" | "queued" | "committing")
            ) {
                assert!(status.get("digest").is_none());
                return status;
            }
            std::thread::sleep(std::time::Duration::from_millis(20))
        }
        panic!("task did not finish")
    };
    let id = "4d52b36d-73cb-4ca2-b9fe-711c430dbb3f";
    assert_eq!(submit(&s, id).status, 202);
    assert_eq!(submit(&s, id).status, 200);
    let status = check(&s, id);
    assert_eq!(status["status"], "completed", "{status}");
    assert_eq!(status["result"]["imported_count"], 1);
    let repeat = "48ff8921-af9f-4674-8c84-2ffb2ef10bce";
    assert_eq!(submit(&s, repeat).status, 202);
    assert_eq!(check(&s, repeat)["status"], "awaiting_confirmation");
    let path = format!("/api/library-transfer/tasks/{repeat}/confirm-import");
    assert_eq!(s.dispatch("POST", &path, "", vec![], None).status, 202);
    assert_eq!(check(&s, repeat)["status"], "completed");
    assert_eq!(s.dispatch("POST", &path, "", vec![], None).status, 200);
    let cancel = "306c22ca-4d16-48c1-81c8-91af00aa56a1";
    assert_eq!(submit(&s, cancel).status, 202);
    assert_eq!(check(&s, cancel)["status"], "awaiting_confirmation");
    let path = format!("/api/library-transfer/tasks/{cancel}/confirm-import");
    assert_eq!(s.dispatch("DELETE", &path, "", vec![], None).status, 204);
    assert!(!root
        .state()
        .join("native-transfer")
        .join(cancel)
        .join("library.zip")
        .exists());
    let uncertain = "7aedabd7-eb8f-4244-94bb-a4bf2c8e6187";
    let dir = root.state().join("native-transfer").join(uncertain);
    fs::create_dir(&dir).unwrap();
    fs::write(
        dir.join("state.json"),
        json!({"task_id":uncertain,"operation":"import","status":"running"}).to_string(),
    )
    .unwrap();
    drop(s);
    let s = Library::open_lab(root).unwrap();
    assert_eq!(check(&s, uncertain)["status"], "unknown");
    assert_eq!(submit(&s, id).status, 200);
    assert_eq!(get(&s, "/api/stats")["total_count"], 4);
}

#[test]
fn committed_edits_keep_shared_images_until_the_last_reference_is_removed() {
    use base64::Engine;
    let (_lab, root, s) = setup();
    let a = mathbank_assets::Assets::from(&root);
    fs::create_dir_all(&a.uploads).unwrap();
    let bytes=base64::engine::general_purpose::STANDARD.decode(
        "iVBORw0KGgoAAAANSUhEUgAAAA0AAAANCAIAAAD9iXMrAAAAGklEQVR4nGNkYPjPQARgIkYRw6g6XGCwhx8AH4kBGS0V4qgAAAAASUVORK5CYII=").unwrap();
    let path = a.uploads.join("shared.png");
    let url = "/static/uploads/shared.png";
    fs::write(&path, &bytes).unwrap();
    let mut first = form("已知直角三角形的两条直角边，求面积。");
    first["image_paths"] = json!([url]);
    post(&s, &first);
    let mut second = form("集合 A 和集合 B 的交集等于什么？");
    second["review"] = format!("图解 ![集合]({url})").into();
    post(&s, &second);
    s.request("PUT", "/api/questions/1", &form("新的题目内容"), None)
        .unwrap();
    assert!(path.exists());
    let impact = get(&s, "/api/questions/2/delete-impact");
    s.request(
        "DELETE",
        "/api/questions/2",
        &Value::Null,
        impact["revision"].as_str(),
    )
    .unwrap();
    assert!(!path.exists());
    assert!(a.retained.join("files/shared.png").is_file());
    let response = s.dispatch("GET", url, "", vec![], None);
    assert_eq!(response.status, 200);
    assert_eq!(response.body, bytes);
    assert!(path.exists());
}

#[test]
fn startup_retention_skips_young_files_and_fails_closed_on_damaged_projects() {
    use std::time::{Duration, SystemTime};
    let (_lab, root, s) = setup();
    let a = mathbank_assets::Assets::from(&root);
    fs::create_dir_all(a.uploads.join("tmp")).unwrap();
    for (name, age) in [
        ("tmp/test.png", 605),
        ("recent.png", 605),
        ("old.png", 3605),
    ] {
        let f = fs::File::create(a.uploads.join(name)).unwrap();
        f.set_modified(SystemTime::now() - Duration::from_secs(age))
            .unwrap();
    }
    let dir = mathbank_document::DocumentPaths::from(&root).projects;
    fs::create_dir_all(dir.join(".trash")).unwrap();
    let trash = dir.join(".trash/pending");
    fs::write(&trash, b"unconfirmed").unwrap();
    assert!(s.retain_orphans().is_err());
    assert!(a.uploads.join("tmp/test.png").exists());
    fs::remove_file(trash).unwrap();
    assert_eq!(s.retain_orphans().unwrap(), 2);
    assert!(a.uploads.join("recent.png").is_file());
    assert!(a.retained.join("files/tmp/test.png").is_file());
    assert!(a.retained.join("files/old.png").is_file());
}

#[test]
fn switching_preserves_history_and_rejects_stale_edits() {
    let (_temp, root, s) = setup();
    let a = get(&s, "/api/config/metadata");
    let mut item = form("求集合 $A$");
    item["category_compulsory"] = "必修一".into();
    item["category_chapter"] = "原有自定义章节".into();
    item["knowledge_points"] = json!([{"code":"1015","status":"confirmed"}]);
    post(&s, &item);
    let b = get(&s, "/api/config/curriculum-presets/B")["metadata"].clone();
    let reply = s.request("POST", "/api/config/metadata", &b, None).unwrap();
    assert_eq!(reply["classification_switch"]["created"], 1);
    assert_eq!(
        s.request("PUT", "/api/questions/1", &item, None)
            .unwrap_err()
            .0,
        409
    );
    assert_ne!(
        get(&s, "/api/questions/1")["category_chapter"],
        "原有自定义章节"
    );
    drop(s);
    let s = Library::open_lab(root).unwrap();
    assert_eq!(get(&s, "/api/config/metadata"), b);
    let reply = s.request("POST", "/api/config/metadata", &a, None).unwrap();
    assert_eq!(reply["classification_switch"]["restored_existing"], 1);
    assert_eq!(
        get(&s, "/api/questions/1")["category_chapter"],
        "原有自定义章节"
    );
}

#[test]
fn interrupted_writer_never_publishes_partial_records() {
    if let Some(path) = std::env::var_os("MATHBANK_P5_INTERRUPTION_LAB") {
        let project = Project::open(std::path::Path::new(&path)).unwrap();
        let writer = mathbank_storage::writer::Writer::open_lab(&project).unwrap();
        writer.write::<(),mathbank_storage::writer::Failure>(|tx|{
            tx.execute("INSERT INTO questions(content) VALUES('interrupted')",[])?;
            tx.execute("INSERT INTO question_curriculums(question_id,version_code) VALUES(last_insert_rowid(),'A')",[])?;
            std::process::exit(77)
        }).unwrap();
    }
    let (_temp, root, s) = setup();
    post(&s, &form("committed"));
    drop(s);
    let proc = std::process::Command::new(std::env::current_exe().unwrap())
        .args([
            "--exact",
            "interrupted_writer_never_publishes_partial_records",
        ])
        .env("MATHBANK_P5_INTERRUPTION_LAB", root.root())
        .status()
        .unwrap();
    assert_eq!(proc.code(), Some(77));
    let s = Library::open_lab(root.clone()).unwrap();
    assert_eq!(get(&s, "/api/stats")["total_count"], 1);
    assert_eq!(get(&s, "/api/questions/1")["content"], "committed");
    schema::audit(
        ReadOnlyDatabase::open(root.database())
            .unwrap()
            .connection(),
    )
    .unwrap();
}
#[test]
fn rollback_preserves_evidence_images_and_usage() {
    let (_lab, root, s) = setup();
    let mut q = form("求解 $x=1$");
    q["knowledge_points"] = json!([{"code":"1015","role":"auxiliary","status":"suggested","evidence":{"page":2},"origin":"试卷"}]);
    q["sub_knowledge"] = json!([{"compulsory":"必修一","chapter":"集合","knowledge":"含义"}]);
    assert_eq!(post(&s, &q)["id"], 1);
    let initial = get(&s, "/api/questions/1");
    assert_eq!(
        initial["knowledge_points"][0]["evidence"]["page"], 2,
        "{initial}"
    );
    let mut changed = form("内容已改变");
    changed["knowledge_points"] = json!([{"code":"1015"},{"code":"invalid"}]);
    assert_eq!(
        s.request("PUT", "/api/questions/1", &changed, None)
            .unwrap_err()
            .0,
        400
    );
    changed["knowledge_points"] = json!([]);
    changed["image_paths"] = json!(["/static/uploads/missing.png"]);
    assert_eq!(
        s.request("PUT", "/api/questions/1", &changed, None)
            .unwrap_err()
            .0,
        400
    );
    let bad = json!({"questions":[{"id":1},{"id":8888}]});
    assert_eq!(
        s.request("POST", "/api/paper/save", &bad, None)
            .unwrap_err()
            .0,
        400
    );
    assert_eq!(get(&s, "/api/questions/1"), initial);
    assert_eq!(get(&s, "/api/papers")["data"], json!([]));
    s.request("PUT", "/api/questions/1", &form("编辑后"), None)
        .unwrap();
    assert_eq!(
        get(&s, "/api/questions/1")["knowledge_points"],
        initial["knowledge_points"]
    );
    assert_eq!(
        get(&s, "/api/questions/1")["sub_knowledge"],
        initial["sub_knowledge"]
    );
    schema::audit(
        ReadOnlyDatabase::open(root.database())
            .unwrap()
            .connection(),
    )
    .unwrap();
}

#[test]
fn references_and_delete_revision() {
    let (_lab, root, s) = setup();
    let mut a = form("A");
    a["source"] = "测试书 | 例 2.6".into();
    let mut b = form("见例2.6及2.7，`例2.8` 和 $例2.9$");
    b["source"] = "测试书 | 例2.5".into();
    post(&s, &b);
    post(&s, &a);
    let before = get(&s, "/api/questions/2/delete-impact");
    assert_eq!(before["reference_count"], 1);
    let p = json!({"paper_type":"exam_19","questions":[{"id":1,"score":3},{"id":2,"score":9,"solution_space_lines":2}]});
    s.request("POST", "/api/paper/save", &p, None).unwrap();
    assert_eq!(
        get(&s, "/api/papers/1")["data"]["questions"][1]["solution_space_lines"],
        2
    );
    assert_eq!(
        s.request(
            "DELETE",
            "/api/questions/2",
            &Value::Null,
            before["revision"].as_str()
        )
        .unwrap_err()
        .0,
        409
    );
    let after = get(&s, "/api/questions/2/delete-impact");
    assert_eq!(after["papers"][0]["questions"][0]["number"], 16);
    s.request(
        "DELETE",
        "/api/questions/2",
        &Value::Null,
        after["revision"].as_str(),
    )
    .unwrap();
    assert_eq!(get(&s, "/api/papers")["data"][0]["total_score"], 3);
    post(&s, &a);
    let refs = get(&s, "/api/questions/1")["question_references"].clone();
    assert_eq!(refs.as_array().unwrap().len(), 2, "{refs}");
    assert!(refs[0]["target_question_id"].is_null(), "{refs}");
    s.request("DELETE", "/api/papers/1", &Value::Null, None)
        .unwrap();
    assert_eq!(get(&s, "/api/questions/1")["usage_count"], 0);
    schema::audit(
        ReadOnlyDatabase::open(root.database())
            .unwrap()
            .connection(),
    )
    .unwrap();
}

#[test]
fn contention_and_fresh_duplicate_review() {
    let (_lab, root, s) = setup();
    assert!(Library::open_lab(root.clone()).is_err());
    let mut v = form("试题甲 $x=1$");
    v["duplicate_snapshot_hash"] =
        mathbank_search::fingerprint(&serde_json::from_value(v.clone()).unwrap())
            .content_revision_hash
            .into();
    let s = Arc::new(s);
    let mut threads = vec![];
    for _ in 0..8 {
        let (s, item) = (s.clone(), v.clone());
        threads.push(std::thread::spawn(move || {
            s.request("POST", "/api/questions", &item, None)
        }));
    }
    let results: Vec<_> = threads.into_iter().map(|t| t.join().unwrap()).collect();
    assert_eq!(
        results.iter().filter(|r| r.is_ok()).count(),
        1,
        "{results:?}"
    );
    for problem in results.into_iter().filter_map(Result::err) {
        assert_eq!(problem.0, 409);
        assert_eq!(problem.1["code"], "duplicate_review_required");
        assert_eq!(problem.1["candidates"][0]["id"], 1);
    }
    v["duplicate_override"] = "independent".into();
    assert_eq!(post(&s, &v)["id"], 2);
    v["content"] = "试题乙".into();
    assert_eq!(
        s.request("POST", "/api/questions", &v, None).unwrap_err().1["code"],
        "duplicate_snapshot_stale"
    );
    drop(s);
    let reopened = Library::open_lab(root.clone()).unwrap();
    assert_eq!(get(&reopened, "/api/questions?page=1")["total"], 2);
    schema::audit(
        ReadOnlyDatabase::open(root.database())
            .unwrap()
            .connection(),
    )
    .unwrap();
}
