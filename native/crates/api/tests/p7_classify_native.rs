//! Isolated loopback only; no provider secrets or external networking.
use mathbank_api::library::{transport::Response, Library};
use serde_json::{json, Value};
#[path = "support/p8_import_loopback.rs"]
mod mock;
use mock::{read, server, setup};

fn invoke(lib: &Library, v: &Value) -> Response {
    lib.dispatch(
        "POST",
        "/api/native-engine/ai/classify",
        "application/json",
        v.to_string().into_bytes(),
        None,
    )
}
fn input() -> Value {
    json!({"approve_model_request":true,"request_id":uuid::Uuid::new_v4().to_string(),"expected_version_code":"A","quality":"precise",
    "content":"已知集合 A、B，求两集合的交集。","answer_markdown":"利用定义逐项比较，得到交集。","review_markdown":""})
}
#[test]
fn approval_version_and_image_confirmation_precede_transport() {
    let (_t, _root, lib) = setup();
    for (key, val, status) in [
        ("approve_model_request", json!(false), 422),
        ("expected_version_code", json!("B"), 409),
        ("quality", json!("quickest"), 400),
        ("request_id", json!("invalid"), 422),
        ("content", json!("请看 ![图](plot.png)"), 422),
        ("provider", json!("untrusted"), 400),
        ("content", json!("不要发送 data:image/png;base64,AAAA"), 422),
    ] {
        let mut q = input();
        q[key] = val;
        read(invoke(&lib, &q), status);
    }
}
#[test]
fn local_catalog_exact_quotes_human_review_and_no_replay() {
    let (_t, root, lib) = setup();
    let created = lib
        .request(
            "POST",
            "/api/knowledge-points",
            &json!({"name":"临时测试知识点甲","aliases":["甲别名"]}),
            None,
        )
        .unwrap();
    let code = created["point"]["code"]
        .as_str()
        .or_else(|| created["code"].as_str())
        .expect("created local code")
        .to_owned();
    let declared = code.clone();
    let worker = server(&root, move |v| {
        let sys = v["messages"][0]["content"].as_str().unwrap();
        assert!(
            sys.contains("甲别名") && sys.contains(&declared) && sys.contains("1.1 集合的概念")
        );
        assert!(!sys.contains("fixture-only"));
        assert_eq!(v["response_format"]["type"], "json_object");
        assert_eq!(v["model"], "fixture");
        assert_eq!(v["max_tokens"], 8192);
        json!({"compulsory":"必修一","chapter":"1. 集合与常用逻辑用语","knowledge":"1.3 集合的基本运算","question_form":"unknown",
          "knowledge_points":[{"code":declared,"name":"模型伪造名称","status":"confirmed","role":"main","evidence_source":"content","evidence":"求两集合的交集","reason":"题干直接要求交集。"},
            {"code":"fabricated","role":"main","evidence_source":"content","evidence":"求两集合的交集","reason":"不应接受"},
            {"code":"1015","role":"main","evidence_source":"content","evidence":"题文没有的引用","reason":"不应接受"},
            {"code":"1015","role":"auxiliary","evidence_source":"content","evidence":"已知集合","reason":"不应接受"},
            {"code":"1015","role":"main","evidence_source":"content","evidence":"已知集合","reason":"不应接受","image_evidence":{"verified":true}}]})
    });
    let mut q = input();
    q["content"] = "已知集合 A、B，求两集合的交集。\\fillin{}".into();
    let out = read(invoke(&lib, &q), 200);
    worker.join().unwrap();
    assert_eq!(out["placement_valid"], true);
    assert_eq!(out["question_form"], "fill_in_blank");
    assert_eq!(out["question_form_source"], "structure");
    assert_eq!(out["knowledge_points"].as_array().unwrap().len(), 1);
    assert_eq!(out["knowledge_points"][0]["code"], code);
    assert_eq!(out["knowledge_points"][0]["name"], "临时测试知识点甲");
    assert_eq!(out["knowledge_points"][0]["status"], "suggested");
    assert_eq!(out["knowledge_point_diagnostics"]["rejected"], 4);
    assert_eq!(
        out["classification_diagnostics"]["policy"]["mode"],
        "precise"
    );
    assert_eq!(
        out["classification_diagnostics"]["input_context"]["images_sent"],
        0
    );
    read(invoke(&lib, &q), 409);
    assert_eq!(
        lib.request("GET", "/api/stats", &Value::Null, None)
            .unwrap()["total_count"],
        0
    )
}
#[test]
fn midflight_catalog_change_discards_paid_result_without_replay() {
    let (_t, root, lib) = setup();
    let concurrent = lib.clone();
    let worker = server(&root, move |_| {
        concurrent
            .request(
                "POST",
                "/api/knowledge-points",
                &json!({"name":"分类中新增测试点"}),
                None,
            )
            .unwrap();
        json!({"compulsory":"","chapter":"","knowledge":"","question_form":"unknown","knowledge_points":[]})
    });
    let r = read(invoke(&lib, &input()), 409);
    assert!(r.get("knowledge_points").is_none());
    worker.join().unwrap();
}
