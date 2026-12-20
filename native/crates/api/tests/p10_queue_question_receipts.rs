//! Exercise the opt-in native document queue and normal question write entry
//! on a marked throwaway library, never the user's database.
use base64::{engine::general_purpose::STANDARD, Engine as _};
use mathbank_api::library::{transport::Response, Library};
use mathbank_core::paths::Project;
use serde_json::{json, Value};
use std::io::{Cursor, Write};
use zip::{write::SimpleFileOptions, ZipWriter};

const TASK: &str = "65bb947c-dba1-4da1-a03b-2f38436dfb84";
const OTHER: &str = "316776fd-3ccd-480a-813e-268fd3b64152";
const PNG: &str = "iVBORw0KGgoAAAANSUhEUgAAAA0AAAANCAIAAAD9iXMrAAAAGklEQVR4nGNkYPjPQARgIkYRw6g6XGCwhx8AH4kBGS0V4qgAAAAASUVORK5CYII=";

fn temporary_library() -> (tempfile::TempDir, Project, Library) {
    let temp = tempfile::tempdir().unwrap();
    let root = temp
        .path()
        .join(".system_generated/native-validation/p5-p10-queue-question-receipts");
    std::fs::create_dir_all(&root).unwrap();
    std::fs::write(
        root.join(".mathbank-lab"),
        "7522ac3aa20f3cfe58eec81697a5934f3568fe8a",
    )
    .unwrap();
    let project = Project::open(&root).unwrap();
    let library = Library::open_lab(project.clone()).unwrap();
    (temp, project, library)
}

fn document() -> Vec<u8> {
    const REL: &str = "http://schemas.openxmlformats.org/officeDocument/2006/relationships";
    let xml = format!(
        r#"<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" xmlns:r="{REL}">
<w:body><w:p><w:r><w:t>1. 合成题一，查看方形。</w:t></w:r><w:r><w:drawing><a:blip r:embed="r1"/></w:drawing></w:r></w:p>
<w:p><w:r><w:t>2. 合成题二，求不同整数的平方。</w:t></w:r></w:p></w:body></w:document>"#
    );
    let rel = format!(
        r#"<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="r1" Type="{REL}/image" Target="media/source.png"/></Relationships>"#
    );
    let png = STANDARD.decode(PNG).unwrap();
    let mut zip = ZipWriter::new(Cursor::new(Vec::new()));
    for (path, bytes) in [
        ("word/document.xml", xml.as_bytes()),
        ("word/_rels/document.xml.rels", rel.as_bytes()),
        ("word/media/source.png", &png),
    ] {
        zip.start_file(path, SimpleFileOptions::default()).unwrap();
        zip.write_all(bytes).unwrap();
    }
    zip.finish().unwrap().into_inner()
}

fn queue(task: &str) -> String {
    format!("/api/native-document-queue/{task}")
}

fn checked(reply: Response, expected: u16) -> Value {
    let body: Value = serde_json::from_slice(&reply.body).unwrap();
    assert_eq!(reply.status, expected, "{body}");
    body
}

fn receive(library: &Library, task: &str) {
    let mut body = b"--native-receipts-fixture\r\nContent-Disposition: form-data; name=\"file\"; filename=\"fixture.docx\"\r\n\r\n".to_vec();
    body.extend_from_slice(&document());
    body.extend_from_slice(b"\r\n--native-receipts-fixture--\r\n");
    checked(
        library.dispatch(
            "POST",
            &queue(task),
            "multipart/form-data; boundary=native-receipts-fixture",
            body,
            None,
        ),
        200,
    );
}

fn save(library: &Library, card: &Value, code: u16) -> Value {
    checked(
        library.dispatch(
            "POST",
            "/api/questions",
            "application/json",
            card.to_string().into_bytes(),
            None,
        ),
        code,
    )
}

fn status(library: &Library, task: &str) -> Value {
    checked(library.dispatch("GET", &queue(task), "", vec![], None), 200)
}

fn question_count(library: &Library) -> u64 {
    checked(library.dispatch("GET", "/api/stats", "", vec![], None), 200)["total_count"]
        .as_u64()
        .unwrap()
}

#[test]
fn manual_save_replays_by_original_card_after_reopen_and_marks_deleted_receipt() {
    let (_temp, project, library) = temporary_library();
    receive(&library, TASK);
    let mut first = json!({
        "native_queue_task_id": TASK,
        "native_queue_card_index": 0,
        "content": "所需的人工校对",
        "question_type": "detailed_answer",
        "difficulty": "normal",
        "expected_version_code": "A",
    });
    assert_eq!(status(&library, TASK)["status"], "queued");
    let rejected = library.dispatch(
        "POST",
        "/api/questions",
        "application/json",
        first.to_string().into_bytes(),
        None,
    );
    assert!((400..500).contains(&rejected.status));
    assert_eq!(question_count(&library), 0);
    let result = checked(
        library.dispatch("POST", &format!("{}/run", queue(TASK)), "", vec![], None),
        200,
    );
    assert_eq!(result["status"], "completed", "{result}");
    assert_eq!(result["data"].as_array().unwrap().len(), 2);
    assert_eq!(result["saved_cards"], json!({}));
    assert_eq!(question_count(&library), 0);
    first["content"] = json!(format!(
        "{}\n人工校对：保留图形和答案。",
        result["data"][0]["content"].as_str().unwrap()
    ));
    let temp_image = result["data"][0]["image_paths"][0].as_str().unwrap();
    first["image_paths"] = json!([temp_image]);

    for bad in [
        ("native_queue_task_id", json!(OTHER)),
        ("native_queue_card_index", json!(9)),
        ("native_queue_card_index", json!("00")),
        ("native_queue_card_index", Value::Null),
        ("import_project_id", json!(OTHER)),
    ] {
        let mut request = first.clone();
        request[bad.0] = bad.1;
        let reply = library.dispatch(
            "POST",
            "/api/questions",
            "application/json",
            request.to_string().into_bytes(),
            None,
        );
        assert!((400..500).contains(&reply.status));
        assert_eq!(question_count(&library), 0);
    }
    let one = save(&library, &first, 200);
    let saved = one["question"]["id"].as_i64().unwrap();
    let promoted = one["asset_path_map"][temp_image].as_str().unwrap();
    assert!(!promoted.contains("/tmp/"), "{one}");
    assert_eq!(status(&library, TASK)["saved_cards"], json!({"0": saved}));
    assert_eq!(question_count(&library), 1);
    drop(library);
    let library = Library::open_lab(project).unwrap();
    let replay = save(&library, &first, 200);
    assert_eq!(replay["question"]["id"], saved);
    assert!(replay["question"]["content"]
        .as_str()
        .unwrap()
        .contains("人工校对"));
    assert_eq!(question_count(&library), 1);
    assert_eq!(
        library.dispatch("GET", promoted, "", vec![], None).status,
        200
    );

    let mut changed = first.clone();
    changed["answer_markdown"] = json!("新的人工作答，不覆盖已入库的原题");
    save(&library, &changed, 409);
    assert_eq!(question_count(&library), 1);

    // Simulate receipt-insert failure after the question would be inserted:
    // the number of questions must not change and that card remains unsaved.
    let db = rusqlite::Connection::open(library.project().database()).unwrap();
    db.execute_batch(
        "CREATE TRIGGER reject_queue_fixture BEFORE INSERT ON document_import_receipts
        WHEN NEW.card_id='1' BEGIN SELECT RAISE(ABORT,'fixture rollback'); END;",
    )
    .unwrap();
    let mut second = first.clone();
    second["native_queue_card_index"] = json!("1");
    second["content"] = result["data"][1]["content"].clone();
    second["image_paths"] = json!([]);
    save(&library, &second, 500);
    assert_eq!(question_count(&library), 1);
    assert_eq!(status(&library, TASK)["saved_cards"], json!({"0": saved}));
    db.execute_batch("DROP TRIGGER reject_queue_fixture;")
        .unwrap();
    let start = std::sync::Barrier::new(2);
    let raced = std::thread::scope(|scope| {
        let first_call = scope.spawn(|| {
            start.wait();
            save(&library, &second, 200)
        });
        start.wait();
        let second_call = save(&library, &second, 200);
        (first_call.join().unwrap(), second_call)
    });
    assert!(raced.0["question"]["id"].is_number());
    assert_eq!(raced.0["question"]["id"], raced.1["question"]["id"]);
    assert_eq!(question_count(&library), 2);

    checked(
        library.dispatch(
            "DELETE",
            &format!("/api/questions/{saved}"),
            "",
            vec![],
            None,
        ),
        200,
    );
    assert_eq!(status(&library, TASK)["saved_cards"]["0"], Value::Null);
    assert!(status(&library, TASK)["saved_cards"].get("0").is_some());
    save(&library, &first, 410);
    assert_eq!(question_count(&library), 1);
    assert_eq!(
        library.dispatch("GET", temp_image, "", vec![], None).status,
        200
    );
}
