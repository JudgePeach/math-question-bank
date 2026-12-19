use mathbank_api::library::Library;
use mathbank_core::paths::Project;
use serde_json::{json, Value};
use std::fs;
#[test]
fn native_export_alias_hydrates_sql_checks_missing_media_and_recovers_reports() {
    let temp = tempfile::tempdir().unwrap();
    let root = temp
        .path()
        .join(".system_generated/native-validation/p5-paper-api");
    fs::create_dir_all(&root).unwrap();
    fs::write(
        root.join(".mathbank-lab"),
        "7522ac3aa20f3cfe58eec81697a5934f3568fe8a",
    )
    .unwrap();
    let service = Library::open_lab(Project::open(&root).unwrap()).unwrap();
    let form = json!({"content":"试卷甲：$x^2$。","answer_markdown":"SECRET ANSWER","question_type":"detailed_answer","difficulty":"normal","expected_version_code":"A"});
    let id = service
        .request("POST", "/api/questions", &form, None)
        .unwrap()["question"]["id"]
        .clone();
    let req = |paper: Value| {
        service.dispatch(
            "POST",
            "/api/native-engine/paper/export/tex",
            "application/json",
            paper.to_string().into_bytes(),
            None,
        )
    };
    let mut paper = json!({"title":"原生试卷","questions":[{"id":id,"score":0,"content":"not a trusted source","solution_space_lines":2}]});
    let out = req(paper.clone());
    assert_eq!(out.status, 200, "{}", String::from_utf8_lossy(&out.body));
    assert_eq!(out.content_type, "application/zip");
    assert!(out.body.starts_with(b"PK"));
    let rid = &out
        .headers
        .iter()
        .find(|(k, _)| k == "X-Export-Preflight-ID")
        .unwrap()
        .1;
    let path = format!("/api/native-engine/paper/export/preflight/{rid}");
    let rep = service.dispatch("GET", &path, "", vec![], None);
    assert_eq!(rep.status, 200);
    let report: Value = serde_json::from_slice(&rep.body).unwrap();
    assert_eq!(report["preflight"]["status"], "passed");
    assert_eq!(report["preflight"]["counts"]["questions"], 1);
    assert_ne!(
        report["preflight"]["source_sha256"]["paper"],
        report["preflight"]["source_sha256"]["answers"]
    );
    paper["questions"][0]["id"] = 9999.into();
    assert_eq!(req(paper).status, 400);
    let mut q = form.clone();
    q["content"] = "计算图片数据：![缺图](/static/uploads/not-present.png)".into();
    q["confirm_duplicate"] = true.into();
    // Construct historical missing media only with the lab writer stopped.
    drop(service);
    let db = rusqlite::Connection::open(root.join("math_question_bank.db")).unwrap();
    db.execute(
        "UPDATE questions SET content=? WHERE id=?",
        (q["content"].as_str(), id.as_i64()),
    )
    .unwrap();
    drop(db);
    let reopened = Library::open_lab(Project::open(&root).unwrap()).unwrap();
    let blocked = reopened.dispatch(
        "POST",
        "/api/native-engine/paper/export/tex",
        "application/json",
        json!({"title":"缺图","questions":[{"id":id}]})
            .to_string()
            .into_bytes(),
        None,
    );
    assert!(blocked.status >= 400);
    let err: Value = serde_json::from_slice(&blocked.body).unwrap();
    assert_eq!(err["preflight"]["status"], "blocked");
    assert_eq!(err["diagnostic"]["question_id"], id);
    assert_eq!(
        fs::read_dir(root.join(".system_generated/native-paper-work"))
            .unwrap()
            .count(),
        0
    );
}
