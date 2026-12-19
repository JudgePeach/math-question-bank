//! Desktop IPC and HTTP share Library::dispatch. Exercise that boundary with a
//! newly generated PDF, disposable lab and an HTTP server bound only to loopback.
#[cfg(feature = "mupdf")]
#[path = "../../../validation/p8_pdf_cases.rs"]
mod cases;
use mathbank_api::library::Library;
use mathbank_core::paths::Project;
use serde_json::{json, Value};
use std::fs;

fn lab() -> (tempfile::TempDir, Project) {
    let dir = tempfile::tempdir().unwrap();
    let root = dir
        .path()
        .join(".system_generated/native-validation/p5-p8-pdf-route");
    fs::create_dir_all(&root).unwrap();
    fs::write(
        root.join(".mathbank-lab"),
        "7522ac3aa20f3cfe58eec81697a5934f3568fe8a",
    )
    .unwrap();
    (dir, Project::open(&root).unwrap())
}
fn post(lib: &Library, path: &str, body: &Value) -> (u16, Value) {
    let r = lib.dispatch(
        "POST",
        path,
        "application/json",
        serde_json::to_vec(body).unwrap(),
        None,
    );
    (r.status, serde_json::from_slice(&r.body).unwrap())
}
#[cfg(not(feature = "mupdf"))]
#[test]
fn missing_native_engine_is_not_success() {
    let (_d, p) = lab();
    let l = Library::open_lab(p).unwrap();
    assert_eq!(
        post(
            &l,
            "/api/native/pdf-review",
            &json!({"operation":"status","pdf_base64":"JVBERg==","page_indices":[0]})
        )
        .0,
        503
    );
    assert_eq!(
        post(
            &l,
            "/api/native/pdf",
            &json!({"operation":"split","pdf_base64":"JVBERg=="})
        )
        .0,
        503
    );
}
#[cfg(feature = "mupdf")]
#[test]
fn native_routes_and_staged_loopback_replay_across_reopen() {
    use base64::{engine::general_purpose::STANDARD, Engine};
    use std::{
        io::{BufRead, BufReader, Read, Write},
        net::TcpListener,
        time::{Duration, Instant},
    };
    let (_d, p) = lab();
    let socket = TcpListener::bind(("127.0.0.1", 0)).unwrap();
    let addr = socket.local_addr().unwrap();
    fs::write(p.environment(),format!("OCR_PREFER_ENGINE=zhongzhan_gpt\nZHONGZHAN_GPT_API_KEY=synthetic-key\nZHONGZHAN_GPT_OCR_MODEL=loopback-vl\nZHONGZHAN_GPT_BASE_URL=http://{addr}/v1\nZHONGZHAN_GPT_API_PROTOCOL=chat_completions\n")).unwrap();
    let server = std::thread::spawn(move || {
        socket.set_nonblocking(true).unwrap();
        let mut calls = 0;
        let start = Instant::now();
        while calls < 2 {
            let (mut stream, _) = match socket.accept() {
                Ok(v) => v,
                Err(e)
                    if e.kind() == std::io::ErrorKind::WouldBlock
                        && start.elapsed() < Duration::from_secs(40) =>
                {
                    std::thread::sleep(Duration::from_millis(5));
                    continue;
                }
                Err(e) => panic!("missing loopback requests: {e}"),
            };
            stream
                .set_read_timeout(Some(Duration::from_secs(5)))
                .unwrap();
            let mut reader = BufReader::new(&stream);
            let mut line = String::new();
            reader.read_line(&mut line).unwrap();
            assert!(line.starts_with("POST /v1/chat/completions "));
            let mut len = None;
            loop {
                line.clear();
                assert_ne!(reader.read_line(&mut line).unwrap(), 0);
                if line == "\r\n" {
                    break;
                }
                if let Some(s) = line.to_lowercase().strip_prefix("content-length: ") {
                    len = Some(s.trim().parse::<usize>().unwrap());
                }
            }
            let len = len.unwrap();
            assert!(len < 256 * 1024);
            let mut data = vec![0; len];
            reader.read_exact(&mut data).unwrap();
            let msg: Value = serde_json::from_slice(&data).unwrap();
            assert_eq!(msg["model"], "loopback-vl");
            let body = cases::visual_reply(&msg["messages"], true);
            let outer=json!({"choices":[{"message":{"role":"assistant","content":body},"finish_reason":"stop"}]}).to_string();
            write!(stream,"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{outer}",outer.len()).unwrap();
            calls += 1;
        }
        calls
    });
    let lib = Library::open_lab(p.clone()).unwrap();
    let source = STANDARD.encode(cases::visual_fixture());
    let split = json!({"operation":"split","pdf_base64":STANDARD.encode(cases::fixture())});
    let (code, s) = post(&lib, "/api/native/pdf", &split);
    assert_eq!(code, 200, "{s}");
    assert_eq!(s["questions"][0]["number"], 1);
    assert_eq!(s["model_requests"], 0);
    let path = "/api/native/pdf-review";
    let mut t = json!({"operation":"transcribe","approve_model_request":false,"pdf_base64":source,"page_index":0});
    assert!(post(&lib, path, &t).0 >= 400);
    t["approve_model_request"] = true.into();
    let (code, tx) = post(&lib, path, &t);
    assert_eq!(code, 200, "{tx}");
    assert_eq!(tx["status"], "success", "{tx}");
    assert_eq!(tx["model_requests"], 1);
    assert_eq!(tx["reviewed_crops"], json!([]));
    drop(lib);
    let lib = Library::open_lab(p.clone()).unwrap();
    let (_, reuse) = post(&lib, path, &t);
    assert_eq!(reuse["cache_hit"], true, "{reuse}");
    assert_eq!(reuse["action_id"], tx["action_id"]);
    t["operation"] = "verify".into();
    t["transcription_id"] = "invalid".into();
    assert!(post(&lib, path, &t).0 >= 400);
    t["transcription_id"] = tx["transcription_id"].clone();
    let (code, v) = post(&lib, path, &t);
    assert_eq!(code, 200, "{v}");
    assert_eq!(v["model_review_accepted"], true, "{v}");
    assert_eq!(v["reviewed_crops"].as_array().unwrap().len(), 1);
    assert_ne!(v["action_id"], tx["action_id"]);
    let (_, cached) = post(&lib, path, &t);
    assert_eq!(cached["model_requests"], 0);
    let raw = fs::read_to_string(p.environment()).unwrap().replace(
        "ZHONGZHAN_GPT_API_KEY=synthetic-key",
        "ZHONGZHAN_GPT_API_KEY=",
    );
    fs::write(p.environment(), &raw).unwrap();
    let status = json!({"operation":"status","pdf_base64":source,"page_indices":[0]});
    let (code, lookup) = post(&lib, path, &status);
    assert_eq!(code, 200, "{lookup}");
    assert_eq!(lookup["pages"][0]["status"], "reviewed");
    assert_eq!(lookup["pages"][0]["verification_id"], v["action_id"]);
    assert_eq!(lookup["model_requests"], 0);
    assert!(lookup["pages"][0]["reviewed_crops"][0]
        .get("png_base64")
        .is_none());
    assert_eq!(
        lookup["questions"][0]["content"],
        "1. Solve x + 1 = 2.\nA. one"
    );
    let changed = raw.replace("loopback-vl", "new-profile-name");
    fs::write(p.environment(), changed).unwrap();
    assert_eq!(post(&lib, path, &status).1["pages"][0]["status"], "missing");
    assert_eq!(server.join().unwrap(), 2);
}
