use mathbank_ai::{
    prompt,
    provider::{Job, Protocol, Provider},
    wire::{ordinary, Events},
};
use mathbank_core::config::{Policy, Settings};
use serde_json::json;

fn lab() -> Settings {
    [
        ("DEEPSEEK_API_KEY", "fixture"),
        ("SILICONFLOW_API_KEY", "fixture"),
        ("ZHONGZHAN_CLAUDE_API_KEY", "fixture"),
        ("ALI_BAILIAN_API_KEY", "fixture"),
        (
            "ZHONGZHAN_CLAUDE_BASE_URL",
            "http://127.0.0.1:30001/v1/responses",
        ),
    ]
    .into_iter()
    .map(|(k, v)| (k.into(), v.into()))
    .collect()
}
#[test]
fn syntax_is_not_a_model_alias() {
    let s = lab();
    let c = Provider::resolve(Job::Solve, "ZHONGZHAN_CLAUDE/private/alias-high:xhigh", &s).unwrap();
    assert_eq!(c.model, "private/alias-high");
    assert_eq!(c.protocol, Protocol::Responses);
    assert_eq!(c.endpoint.path(), "/v1/responses");
    let p = c.payload(
        Job::Solve,
        prompt::solve("fill_in_blank", "$x$", "草稿", "简洁"),
        true,
        false,
        true,
        16384,
    );
    assert_eq!(p["reasoning"]["effort"], "xhigh");
    assert_eq!(p["store"], false);
    assert!(p["instructions"]
        .as_str()
        .unwrap()
        .contains("\\textbf{【参考答案】}"));
    assert!(p["input"][0]["content"]
        .as_str()
        .unwrap()
        .ends_with("题干内容:\n$x$"));
    assert!(p.get("messages").is_none());
    assert!(!p.to_string().contains("fixture"));
    assert!(Provider::resolve(Job::Solve, "OTHER/custom", &s).is_err());
    let c = Provider::resolve(Job::Solve, "ZHONGZHAN_CLAUDE/alias:unmapped", &s).unwrap();
    assert_eq!(c.model, "alias:unmapped");
    let mut bad = s.clone();
    bad.insert(
        "ZHONGZHAN_CLAUDE_BASE_URL".into(),
        "http://example.invalid".into(),
    );
    assert!(Provider::resolve(Job::Solve, "ZHONGZHAN_CLAUDE/alias", &bad).is_err());
    let p = Policy::resolve(&Settings::new());
    assert_eq!(
        mathbank_ai::RequestKind::Ordinary.timeout(&p).as_secs(),
        900
    );
    assert_eq!(
        mathbank_ai::RequestKind::Document.timeout(&p).as_secs(),
        1800
    );
}
#[test]
fn per_provider_reasoning_contract() {
    let s = lab();
    let payload = |model, job, on, max| {
        Provider::resolve(job, model, &s)
            .unwrap()
            .payload(job, json!([]), on, false, false, max)
    };
    let p = payload(
        "SILICONFLOW/deepseek-ai/DeepSeek-V4.1-Flash:max",
        Job::Solve,
        false,
        1000,
    );
    assert_eq!(p["enable_thinking"], false);
    assert!(p.get("reasoning_effort").is_none());
    let p = payload("BAILIAN/qwen3.8-max", Job::Draw, true, 16000);
    assert_eq!(p["reasoning_effort"], "medium");
    assert_eq!(p["max_completion_tokens"], 32768);
    let p = payload("DEEPSEEK/deepseek-v4-flash:xhigh", Job::Solve, true, 1000);
    assert_eq!(p["model"], "deepseek-flash");
    assert_eq!(p["thinking"]["type"], "enabled");
    assert_eq!(p["reasoning_effort"], "high");
    assert!(p.get("temperature").is_none());
    let p = payload("SILICONFLOW/Qwen/Qwen3.8-27B", Job::Classify, true, 4096);
    assert_eq!(p["thinking_budget"], 2048);
    let p = payload(
        "SILICONFLOW/Qwen/Qwen3-VL-8B-Instruct:high",
        Job::Solve,
        true,
        1000,
    );
    assert!(p.get("reasoning_effort").is_none());
}
#[test]
fn terminal_records_not_tcp_eof_decide_success() {
    let first =
        "data: {\"type\":\"response.output_text.delta\",\"delta\":\"甲\"}\r\n\r\n".as_bytes();
    let done="data: {\"type\":\"response.completed\",\"response\":{\"status\":\"completed\",\"output\":[{\"type\":\"message\",\"content\":[{\"type\":\"output_text\",\"text\":\"甲乙\"}]}]}}\n\n".as_bytes();
    let mut parser = Events::new(Protocol::Responses);
    let mut emitted = vec![];
    let mut emit = |s: &str, _: &str| emitted.push(s.to_owned());
    for b in first.iter().chain(done) {
        parser.push(&[*b], &mut emit).unwrap()
    }
    assert_eq!(parser.finish(&mut emit).unwrap().text, "甲乙");
    assert_eq!(emitted, ["甲", "乙"]);
    let mut lost = Events::new(Protocol::Responses);
    lost.push(first, &mut |_, _| {}).unwrap();
    assert!(lost.finish(&mut |_, _| {}).is_err());
    let bad = br#"{"choices":[{"message":{"content":"unfinished"},"finish_reason":"length"}]}"#;
    assert!(ordinary(Protocol::Chat, bad).is_err());
    let mut cat = Events::new(Protocol::Chat);
    cat.push(
        b"data: {\"choices\":[{\"delta\":{\"content\":\"a\"}}]}\n\n",
        &mut |_, _| {},
    )
    .unwrap();
    assert!(cat.finish(&mut |_, _| {}).is_err());
}

#[test]
fn constrained_plan_is_rendered_only_after_checking_geometry_and_source_quotes() {
    let plan = json!({"mathbank_geometry":1,"axes":false,
        "points":[["A","below left","xy",0,0],["B","below right","xy",4,0],["C","above","isosceles_apex","A","B",30,"left"]],
        "draw":[["segment","A","B"],["segment","B","C"],["segment","A","C"],["angle","A","C","B"]],
        "checks":[["angle","A","C","B",30,"顶角30度"],["drawn_segment","A","B","底边AB"]]});
    let render = |v: &serde_json::Value| {
        mathbank_ai::geometry::render(&v.to_string(), "顶角30度；底边AB", "", false)
    };
    let out = render(&plan).unwrap();
    assert!(out.contains(r"\coordinate (C)") && out.contains("30.000"));
    let mut wrong = plan.clone();
    wrong["checks"][0][4] = 31.into();
    assert!(render(&wrong).is_none());
    wrong = plan.clone();
    wrong["checks"][0][5] = "invented".into();
    assert!(render(&wrong).is_none());
    wrong = plan.clone();
    wrong["points"][2][0] = r"\input".into();
    assert!(render(&wrong).is_none());
    assert!(
        mathbank_ai::geometry::render(&plan.to_string(), "顶角30度；底边AB", "", true).is_none()
    );
}
#[test]
fn reasoning_diagnostics_distinguish_requested_from_effective_classification() {
    let s = lab();
    let p = Provider::resolve(Job::Classify, "BAILIAN/qwen3.8-max", &s)
        .unwrap()
        .payload(Job::Classify, json!([]), true, true, false, 8192);
    // Preserve the verified Bailian structured policy, not the selected effort
    // knob from a different vendor. The effective token cap is absent.
    assert_eq!(p["enable_thinking"], false);
    assert!(p.get("max_tokens").is_none() && p.get("max_completion_tokens").is_none());
    assert_eq!(p["response_format"]["type"], "json_object");
    let p = Provider::resolve(Job::Classify, "DEEPSEEK/deepseek-flash", &s)
        .unwrap()
        .payload(Job::Classify, json!([]), true, true, false, 8192);
    assert_eq!(p["thinking"]["type"], "enabled");
    assert_eq!(p["max_tokens"], 8192);
}
#[tokio::test]
async fn deadline_expires_once_on_silent_loopback() {
    use std::{sync::atomic::AtomicBool, time::Duration};
    use tokio::{io::AsyncReadExt, net::TcpListener};
    let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
    let mut s = lab();
    s.insert(
        "ZHONGZHAN_CLAUDE_BASE_URL".into(),
        format!("http://{}/v1", listener.local_addr().unwrap()),
    );
    let p = Provider::resolve(Job::Solve, "ZHONGZHAN_CLAUDE/test", &s).unwrap();
    let worker = tokio::spawn(async move {
        let (mut stream, _) = listener.accept().await.unwrap();
        let mut raw = [0; 16384];
        assert!(stream.read(&mut raw).await.unwrap() > 0);
        tokio::time::sleep(Duration::from_millis(300)).await;
        assert!(
            tokio::time::timeout(Duration::from_millis(50), listener.accept())
                .await
                .is_err()
        )
    });
    let err = mathbank_ai::http::send(
        &p,
        &json!({"model":"test","messages":[]}),
        Duration::from_millis(180),
        &AtomicBool::new(false),
        |_, _| {},
    )
    .await
    .unwrap_err();
    assert!(matches!(err, mathbank_ai::Error::Timeout));
    worker.await.unwrap();
}

#[test]
fn receipt_identity_needs_no_key_and_usage_is_honest() {
    let mut s = lab();
    s.insert("OCR_PREFER_ENGINE".into(), "zhongzhan_claude".into());
    let p = Provider::resolve(Job::PdfReview, "", &s).unwrap();
    let expected = p.identity();
    s.remove("ZHONGZHAN_CLAUDE_API_KEY");
    assert!(Provider::resolve(Job::PdfReview, "", &s).is_err());
    assert_eq!(
        Provider::receipt_identity(Job::PdfReview, "", &s).unwrap(),
        expected
    );
    s.insert("ZHONGZHAN_CLAUDE_OCR_MODEL".into(), "changed".into());
    assert_ne!(
        Provider::receipt_identity(Job::PdfReview, "", &s).unwrap(),
        expected
    );
    let a=ordinary(Protocol::Chat,br#"{"choices":[{"message":{"content":"text"},"finish_reason":"stop"}],"usage":{"completion_tokens":12,"completion_tokens_details":{"reasoning_tokens":4}}}"#).unwrap();
    assert_eq!(
        (a.completion_tokens, a.reasoning_tokens),
        (Some(12), Some(4))
    );
    assert_eq!(mathbank_ai::wire::estimate("abcd"), 1);
    assert_eq!(mathbank_ai::wire::estimate("甲"), 2);
}
