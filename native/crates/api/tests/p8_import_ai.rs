use mathbank_api::library::{transport::Response, Library};
use serde_json::{json, Value};
#[path = "support/p8_import_loopback.rs"]
mod mock;
use mock::{read, server, setup};
fn post(lib: &Library, v: &Value) -> Response {
    lib.dispatch(
        "POST",
        "/api/native-engine/ai/parse-paper",
        "application/json",
        v.to_string().into_bytes(),
        None,
    )
}
fn data(s: &str) -> Value {
    json!({"latex_content":s,"source_format":"markdown","image_mapping_json":"{}","generate_answers":"false","approve_model_request":"true","request_id":uuid::Uuid::new_v4().to_string()})
}
#[test]
fn independent_full_split_preserves_math_options_and_original_answer() {
    let (_t, root, lib) = setup();
    let source = "# 合成试卷\n\n1. 计算 $a+b$。\nA. $3$\nB. $5$\n【答案】$5$\n2. 证明 \\(x=y\\)。";
    let worker = server(&root, move |v| {
        let packed: Value =
            serde_json::from_str(v["messages"][1]["content"].as_str().unwrap()).unwrap();
        assert_eq!(packed["source"], source);
        assert_eq!(packed["fragments"].as_array().unwrap().len(), 5);
        assert!(packed.get("questions").is_none());
        assert!(!v.to_string().contains("fixture-only"));
        json!({"questions":[{"source_number":1,"body":[1,2,3],"answer":[4]},{"source_number":2,"body":[5],"answer":[]}]})
    });
    let req = data(source);
    let out = read(post(&lib, &req), 200);
    worker.join().unwrap();
    assert_eq!(out["native_ai_split"], true);
    assert_eq!(out["model_requests"], 1);
    assert_eq!(out["tex_diagnostics"]["source_layout_verified"], true);
    assert_eq!(
        out["questions"][0]["content"],
        "计算 $a+b$。\nA. $3$\nB. $5$"
    );
    assert_eq!(out["questions"][0]["answer_markdown"], "$5$");
    assert_eq!(out["questions"][1]["content"], r"证明 \(x=y\)。");
    assert_eq!(out["source"], source);
    read(post(&lib, &req), 409);
    assert_eq!(
        lib.request("GET", "/api/stats", &Value::Null, None)
            .unwrap()["total_count"],
        0
    );
}
#[test]
fn invented_answers_swapped_fragments_or_one_bad_question_reject_entire_result() {
    let (_t, root, lib) = setup();
    let source = "1. $x$。\n【答案】$1$。\n2. $y$。";
    for bad in [
        json!({"questions":[{"source_number":1,"body":[1],"answer":[2]}]}),
        json!({"questions":[{"source_number":1,"body":[1],"answer":[3]},{"source_number":2,"body":[2],"answer":[]}]}),
        json!({"questions":[{"source_number":1,"body":[1],"answer":[2]},{"source_number":2,"body":[3],"answer":[],"answer_markdown":"invented"}]}),
        json!({"questions":[{"source_number":1,"body":[1],"answer":[2]},{"source_number":2,"body":[3,3],"answer":[]}]}),
    ] {
        let worker = server(&root, move |_| bad);
        let out = read(post(&lib, &data(source)), 200);
        worker.join().unwrap();
        assert_eq!(out["status"], "review_required");
        assert_eq!(out["model_requests"], 1);
        assert_eq!(out["questions"], json!([]));
        assert_eq!(out["source"], source);
        assert_eq!(out["saved"], false)
    }
}
#[test]
fn ambiguous_source_keeps_original_no_request_no_unapproved_or_generated_answer() {
    let (_t, _root, lib) = setup();
    for src in [
        "unmarked.\nno certain boundary.",
        "1. q\n3. missing",
        "1. ![missing](diagram.png)",
        "1. 示例：data:image/png;base64,AA==",
    ] {
        let v = read(post(&lib, &data(src)), 200);
        assert_eq!(v["source"], src);
        assert_eq!(v["status"], "review_required");
        assert_eq!(v["model_requests"], 0);
        assert_eq!(v["questions"], json!([]));
    }
    let mut req = data("1. q");
    req["generate_answers"] = true.into();
    read(post(&lib, &req), 422);
    req["generate_answers"] = false.into();
    req["approve_model_request"] = false.into();
    read(post(&lib, &req), 422);
    req["approve_model_request"] = true.into();
    req["model"] = "http://invalid.example".into();
    read(post(&lib, &req), 422);
}
