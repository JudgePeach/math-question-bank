//! Only synthetic prompts/credentials and a numeric loopback provider. Never
//! discover the process environment or a user's workspace/configuration.
use mathbank_api::library::{transport::Response, Library};
use mathbank_core::paths::Project;
use serde_json::{json, Value};
use std::{
    fs,
    io::{Read, Write},
    net::{TcpListener, TcpStream},
    sync::mpsc,
    thread,
    time::{Duration, Instant},
};
use uuid::Uuid;
const BASE: &str = "/api/native-engine";
const PATTERN_PNG:&str="iVBORw0KGgoAAAANSUhEUgAAACgAAAAoCAIAAAADnC86AAAArUlEQVR4nGNgYGRiZmFlY+fg5OLm4eXjFxAUEhYRFROXkJSSlpGVk1dQVFJWUVVT19DU0tbR1dM3MDQyNjE1M7ewtLK2sbWzd3B0cnZxdXP38PTy9vH18w8IDAoOCQ0Lj4iMio6JjYtPSExKTklNS8/IzMrOyc3LLygsKi4pLStnGLV41OJRi0ctHrV41OJRi0ctHrV41OJRi0ctHrV41OJRi0ctHrV41GLqWQwAudxb3VRrxz0AAAAASUVORK5CYII=";
struct Lab {
    _temp: tempfile::TempDir,
    root: Project,
    service: Library,
}
fn setup(addr: std::net::SocketAddr) -> Lab {
    let temp = tempfile::tempdir().unwrap();
    let root = temp
        .path()
        .join(".system_generated/native-validation/p5-p7-replay");
    fs::create_dir_all(&root).unwrap();
    fs::write(
        root.join(".mathbank-lab"),
        "7522ac3aa20f3cfe58eec81697a5934f3568fe8a",
    )
    .unwrap();
    let project = Project::open(&root).unwrap();
    fs::write(project.environment(),format!("PREFER_SOLVE_MODEL=ZHONGZHAN_CLAUDE/custom-high:max\nPREFER_DRAW_MODEL=ZHONGZHAN_CLAUDE/custom-draw\nOCR_PREFER_ENGINE=zhongzhan_claude\nZHONGZHAN_CLAUDE_API_KEY=offline-replay-key\nZHONGZHAN_CLAUDE_BASE_URL=http://{addr}/v1\nMATHBANK_DOCUMENT_WORKERS=1\n")).unwrap();
    Lab {
        _temp: temp,
        root: project.clone(),
        service: Library::open_lab(project).unwrap(),
    }
}
fn post(l: &Library, path: &str, body: &Value) -> Response {
    l.dispatch(
        "POST",
        &format!("{BASE}{path}"),
        "application/json",
        body.to_string().into_bytes(),
        None,
    )
}
fn get(l: &Library, path: &str) -> Value {
    let r = l.dispatch("GET", &format!("{BASE}{path}"), "", vec![], None);
    assert_eq!(r.status, 200);
    serde_json::from_slice(&r.body).unwrap()
}
fn as_json(r: Response) -> Value {
    assert_eq!(r.status, 200, "{}", String::from_utf8_lossy(&r.body));
    serde_json::from_slice(&r.body).unwrap()
}
fn receive(l: &TcpListener) -> (TcpStream, Value) {
    l.set_nonblocking(true).unwrap();
    let deadline = Instant::now() + Duration::from_secs(40);
    let mut conn = loop {
        match l.accept() {
            Ok((s, _)) => break s,
            Err(e) if e.kind() == std::io::ErrorKind::WouldBlock && Instant::now() < deadline => {
                thread::yield_now()
            }
            Err(e) => panic!("provider did not receive request: {e}"),
        }
    };
    conn.set_nonblocking(false).unwrap();
    conn.set_read_timeout(Some(Duration::from_secs(5))).unwrap();
    let mut head = Vec::new();
    while !head.ends_with(b"\r\n\r\n") {
        let mut b = [0];
        conn.read_exact(&mut b).unwrap();
        head.extend(b);
        assert!(head.len() < 16384)
    }
    let h = String::from_utf8(head).unwrap().to_ascii_lowercase();
    assert!(h.starts_with("post /v1/chat/completions http/1.1"));
    assert!(h.contains("authorization: bearer offline-replay-key"));
    let n: usize = h
        .lines()
        .find_map(|l| l.strip_prefix("content-length: "))
        .unwrap()
        .parse()
        .unwrap();
    let mut raw = vec![0; n];
    conn.read_exact(&mut raw).unwrap();
    (conn, serde_json::from_slice(&raw).unwrap())
}
fn ordinary(c: &mut TcpStream, text: &str) {
    let body = json!({"choices":[{"finish_reason":"stop","message":{"content":text}}]}).to_string();
    write!(c,"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{}",body.len(),body).unwrap();
}
#[test]
fn live_deltas_cancel_and_no_resends_across_failure_restart() {
    let listener = TcpListener::bind("127.0.0.1:0").unwrap();
    let lab = setup(listener.local_addr().unwrap());
    let id = Uuid::new_v4();
    let json =
        json!({"client_request_id":id.to_string(),"content":"synthetic x+1","stream":"true"});
    let (ready, got) = mpsc::channel();
    let (release, hold) = mpsc::channel();
    thread::scope(|scope| {
        let server = &listener;
        let stub=scope.spawn(move ||{let (mut c,p)=receive(server);assert_eq!(p["reasoning_effort"],"max");assert_eq!(p["model"],"custom-high");assert_eq!(p["stream"],true);
            c.write_all(b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\nConnection: close\r\n\r\ndata: {\"choices\":[{\"delta\":{\"content\":\"first\"}}]}\n\n").unwrap();c.flush().unwrap();ready.send(()).unwrap();hold.recv_timeout(Duration::from_secs(5)).unwrap();});
        let call = scope.spawn(|| post(&lab.service, "/ai/solve", &json));
        got.recv_timeout(Duration::from_secs(5)).unwrap();
        let deadline = Instant::now() + Duration::from_secs(4);
        let page = loop {
            let v = get(&lab.service, &format!("/ai/tasks/{id}/events?after=0"));
            if !v["events"].as_array().unwrap().is_empty() {
                break v;
            }
            assert!(Instant::now() < deadline);
            thread::sleep(Duration::from_millis(10));
        };
        assert_eq!(page["status"], "running");
        assert_eq!(page["events"][0]["data"]["content"], "first");
        assert_eq!(page["last_sequence"], 1);
        assert_eq!(post(&lab.service, "/ai/solve", &json).status, 409);
        assert_eq!(
            post(
                &lab.service,
                "/ai/solve",
                &json!({"content":"different task"})
            )
            .status,
            429
        );
        assert_eq!(
            as_json(post(
                &lab.service,
                &format!("/ai/tasks/{id}/cancel"),
                &json!({})
            ))["status"],
            "cancelling"
        );
        let reply = call.join().unwrap();
        assert_eq!(reply.content_type, "text/event-stream");
        let body = String::from_utf8(reply.body).unwrap();
        assert!(body.contains("\"status\":\"error\""));
        assert!(!body.contains("\"status\":\"done\""));
        assert_eq!(
            get(&lab.service, &format!("/ai/tasks/{id}/status"))["status"],
            "cancelled"
        );
        release.send(()).unwrap();
        stub.join().unwrap();
    });
    let rec = fs::read_to_string(
        lab.root
            .state()
            .join(format!("native-ai-receipts/{id}.json")),
    )
    .unwrap();
    assert!(
        !rec.contains("synthetic") && !rec.contains("offline-replay-key") && !rec.contains("first")
    );
    drop(lab.service);
    let again = Library::open_lab(lab.root).unwrap();
    assert_eq!(post(&again, "/ai/solve", &json).status, 409);
    assert_eq!(
        listener.accept().unwrap_err().kind(),
        std::io::ErrorKind::WouldBlock
    );
}
#[test]
fn uncertain_response_not_retried_and_never_falls_back() {
    let listener = TcpListener::bind("127.0.0.1:0").unwrap();
    let lab = setup(listener.local_addr().unwrap());
    let id = Uuid::new_v4();
    let body = json!({"client_request_id":id.to_string(),"content":"synthetic"});
    thread::scope(|scope| {
        let stub=scope.spawn(||{let (mut c,_)=receive(&listener);
        c.write_all(b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: 4000\r\n\r\n{").unwrap();});
        let r = post(&lab.service, "/ai/solve", &body);
        assert_eq!(r.status, 502);
        stub.join().unwrap();
    });
    assert_eq!(
        get(&lab.service, &format!("/ai/tasks/{id}/status"))["status"],
        "unknown"
    );
    assert_eq!(post(&lab.service, "/ai/solve", &body).status, 409);
    assert_eq!(
        listener.accept().unwrap_err().kind(),
        std::io::ErrorKind::WouldBlock
    );
}
fn multipart(l: &Library, data: &[u8]) -> Response {
    let mut body=b"--x\r\nContent-Disposition: form-data; name=\"file\"; filename=\"fixture.png\"\r\nContent-Type: image/png\r\n\r\n".to_vec();
    body.extend(data);
    body.extend(b"\r\n--x--\r\n");
    l.dispatch(
        "POST",
        &format!("{BASE}/ocr"),
        "multipart/form-data; boundary=x",
        body,
        None,
    )
}
#[test]
fn decoded_single_question_ocr_retains_source_and_manual_anchor_then_draws() {
    use base64::{engine::general_purpose::STANDARD, Engine};
    let l = TcpListener::bind("127.0.0.1:0").unwrap();
    let lab = setup(l.local_addr().unwrap());
    assert_eq!(multipart(&lab.service, b"not an image").status, 400);
    let img=STANDARD.decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGP4//8/AAX+Av4N70a4AAAAAElFTkSuQmCC").unwrap();
    thread::scope(|scope| {
        let stub = scope.spawn(|| {
            let (mut c, p) = receive(&l);
            assert_eq!(p["messages"][0]["content"][0]["type"], "text");
            assert!(p["messages"][0]["content"][1]["image_url"]["url"]
                .as_str()
                .unwrap()
                .starts_with("data:image/png;base64,"));
            ordinary(
                &mut c,
                &json!({"markdown":"x [插图待补: 图1]","figures":[{"slot":"图1"}],"warnings":[]})
                    .to_string(),
            );
            let (mut c, p) = receive(&l);
            assert_eq!(p["model"], "custom-draw");
            ordinary(
                &mut c,
                r"\begin{tikzpicture}\draw (0,0)--(1,1);\end{tikzpicture}",
            );
        });
        let out = as_json(multipart(&lab.service, &img));
        assert_eq!(out["illustrations"][0]["status"], "unresolved");
        let path = out["image_path"].as_str().unwrap();
        assert!(path.starts_with("/static/uploads/"));
        assert_eq!(
            lab.service
                .dispatch("GET", path, "", vec![], None)
                .content_type,
            "image/png"
        );
        let drawn = as_json(post(
            &lab.service,
            "/ai/draw_tikz",
            &json!({"reference_image_path":path,"instruction":"线段"}),
        ));
        assert_eq!(drawn["used_reference_image"], true);
        assert!(drawn["tikz_code"].as_str().unwrap().contains(r"\draw"));
        stub.join().unwrap();
    });
}

#[test]
fn cancellation_that_overtakes_dispatch_never_sends() {
    let l = TcpListener::bind("127.0.0.1:0").unwrap();
    l.set_nonblocking(true).unwrap();
    let lab = setup(l.local_addr().unwrap());
    let id = Uuid::new_v4().to_string();
    let c = as_json(post(
        &lab.service,
        &format!("/ai/tasks/{id}/cancel"),
        &json!({}),
    ));
    assert_eq!(c["sent"], false);
    assert_eq!(
        post(
            &lab.service,
            "/ai/solve",
            &json!({"content":"cancelled before dispatch","client_request_id":id})
        )
        .status,
        409
    );
    assert_eq!(
        get(&lab.service, &format!("/ai/tasks/{id}/status"))["sent"],
        false
    );
    assert_eq!(
        l.accept().unwrap_err().kind(),
        std::io::ErrorKind::WouldBlock
    );
}
#[test]
fn visually_verified_crop_bytes_and_anchors_survive_review_and_correction() {
    use base64::{engine::general_purpose::STANDARD, Engine};
    use sha2::{Digest, Sha256};
    let l = TcpListener::bind("127.0.0.1:0").unwrap();
    let lab = setup(l.local_addr().unwrap());
    let img = STANDARD.decode(PATTERN_PNG).unwrap();
    thread::scope(|scope| {
        let stub=scope.spawn(||{
            let (mut c,_)=receive(&l);
            ordinary(&mut c,&json!({"markdown":"A [插图待补: 图1] B","figures":[{"slot":"图1","bbox":{"left":100,"top":100,"right":700,"bottom":700},"review_required":false}],"warnings":[]}).to_string());
            let (mut c,p)=receive(&l);let parts=p["messages"][0]["content"].as_array().unwrap();
            let meta:Value=serde_json::from_str(parts[0]["text"].as_str().unwrap().split("输入资料JSON：\n").last().unwrap()).unwrap();
            let f=&meta["figures"][0];assert_eq!(f["bbox_pixels"]["left"],4);assert_eq!(f["crop_dimensions"]["width"],24);
            for (index,field) in [(2,"source_sha256"),(4,"crop_sha256")]{let bytes=STANDARD.decode(parts[index]["image_url"]["url"].as_str().unwrap().split_once(',').unwrap().1).unwrap();assert_eq!(format!("{:x}",Sha256::digest(bytes)),f[field]);}
            let result=json!({"figures":[{"id":f["id"],"slot":"图1","source_sha256":f["source_sha256"],"crop_sha256":f["crop_sha256"],"decision":"accepted","corrected_bbox":null,"checks":{"same_figure":true,"full_graphic":true,"labels_complete":true,"no_foreign_content":true,"correct_anchor":true},"evidence":"fixture marks intact"}]});
            ordinary(&mut c,&result.to_string());
            let (mut c,p)=receive(&l);assert!(p["messages"][0]["content"][0]["text"].as_str().unwrap().contains("没有经核验的渲染图"));
            ordinary(&mut c,r"\begin{tikzpicture}\draw (0,0)--(1,2);\end{tikzpicture}");
        });
        let out = as_json(multipart(&lab.service, &img));
        let f = &out["illustrations"][0];
        assert_eq!(f["status"], "cropped");
        assert_eq!(f["review"]["status"], "verified");
        let asset = f["image_path"].as_str().unwrap();
        assert_eq!(out["latex"], format!("A ![]({asset}) B"));
        let delivered = lab.service.dispatch("GET", asset, "", vec![], None);
        assert_eq!(
            format!("{:x}", Sha256::digest(&delivered.body)),
            f["review"]["crop_sha256"]
        );
        let c = as_json(post(
            &lab.service,
            "/correct_tikz",
            &json!({"tikz_code":r"\begin{tikzpicture}\node at (0,0){A};\end{tikzpicture}","original_image_path":asset}),
        ));
        assert_eq!(c["mode"], "reference_only");
        assert_eq!(c["corrected_preview_verified"], false);
        stub.join().unwrap();
    })
}

#[test]
fn selected_responses_endpoint_returns_ordinary_result_once_without_protocol_switch() {
    use std::io::BufRead;
    let l = TcpListener::bind("127.0.0.1:0").unwrap();
    let lab = setup(l.local_addr().unwrap());
    fs::write(lab.root.environment(),format!("PREFER_SOLVE_MODEL=ZHONGZHAN_CLAUDE/custom-high:medium\nZHONGZHAN_CLAUDE_API_KEY=offline-replay-key\nZHONGZHAN_CLAUDE_BASE_URL=http://{}/v1/responses\n",l.local_addr().unwrap())).unwrap();
    thread::scope(|scope| {
        let stub=scope.spawn(||{let (mut c,_)=l.accept().unwrap();c.set_read_timeout(Some(Duration::from_secs(5))).unwrap();let mut reader=std::io::BufReader::new(c.try_clone().unwrap());let mut line=String::new();reader.read_line(&mut line).unwrap();assert!(line.starts_with("POST /v1/responses "));
            let mut length=0;loop{line.clear();reader.read_line(&mut line).unwrap();if line=="\r\n"{break} else if let Some(s)=line.to_lowercase().strip_prefix("content-length:"){length=s.trim().parse().unwrap()}}
            let mut bytes=vec![0;length];reader.read_exact(&mut bytes).unwrap();let v:Value=serde_json::from_slice(&bytes).unwrap();
            assert_eq!(v["store"],false);assert_eq!(v["stream"],true);assert_eq!(v["reasoning"]["effort"],"medium");
            let frame=json!({"type":"response.completed","response":{"status":"completed","output":[{"type":"message","content":[{"type":"output_text","text":"完整解答"}]}]}});
            write!(c,"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\nConnection: close\r\n\r\ndata: {frame}\n\n").unwrap();});
        let v = as_json(post(
            &lab.service,
            "/ai/solve",
            &json!({"content":"synthetic","stream":"false"}),
        ));
        assert_eq!(v["solution"], "完整解答");
        stub.join().unwrap();
    });
}
#[test]
fn opt_in_native_compiler_correction_compares_actual_preview_pixels() {
    if std::env::var("MATHBANK_TEST_P7_NATIVE_TIKZ").as_deref() != Ok("1") {
        return;
    }
    use base64::{engine::general_purpose::STANDARD, Engine};
    let l = TcpListener::bind("127.0.0.1:0").unwrap();
    let lab = setup(l.local_addr().unwrap());
    let img=STANDARD.decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGP4//8/AAX+Av4N70a4AAAAAElFTkSuQmCC").unwrap();
    thread::scope(|scope| {
        let stub = scope.spawn(|| {
            let (mut c, _) = receive(&l);
            ordinary(
                &mut c,
                &json!({"markdown":"x","figures":[],"warnings":[]}).to_string(),
            );
            let (mut c, v) = receive(&l);
            let a = v["messages"][0]["content"].as_array().unwrap();
            assert_eq!(a.len(), 3);
            assert!(a[0]["text"].as_str().unwrap().contains("对比 Image A"));
            for item in &a[1..=2] {
                assert!(item["image_url"]["url"]
                    .as_str()
                    .unwrap()
                    .starts_with("data:image/png;base64,"))
            }
            assert_ne!(a[1]["image_url"]["url"], a[2]["image_url"]["url"]);
            ordinary(
                &mut c,
                r"\begin{tikzpicture}\draw (0,0)--(1,2);\end{tikzpicture}",
            );
        });
        let o = as_json(multipart(&lab.service, &img));
        let c = as_json(post(
            &lab.service,
            "/correct_tikz",
            &json!({"original_image_path":o["image_path"],"tikz_code":r"\begin{tikzpicture}\draw (0,0)--(1,1);\end{tikzpicture}"}),
        ));
        assert_eq!(c["mode"], "visual_diff");
        stub.join().unwrap();
    });
}

#[test]
fn corrected_crop_needs_new_pixels_and_fresh_evidence() {
    use base64::{engine::general_purpose::STANDARD, Engine};
    let img = STANDARD.decode(PATTERN_PNG).unwrap();
    for forged in [false, true] {
        let l = TcpListener::bind("127.0.0.1:0").unwrap();
        let lab = setup(l.local_addr().unwrap());
        thread::scope(|scope| {
            let stub=scope.spawn(||{
            let (mut c,_)=receive(&l);ordinary(&mut c,&json!({"markdown":"前 [插图待补: 图1] 后","figures":[{"slot":"图1","bbox":{"left":100,"top":100,"right":700,"bottom":700}}]}).to_string());
            let meta=|p:Value|->Value{serde_json::from_str(p["messages"][0]["content"][0]["text"].as_str().unwrap().rsplit_once("输入资料JSON：\n").unwrap().1).unwrap()};
            let checks=json!({"same_figure":true,"full_graphic":true,"labels_complete":true,"no_foreign_content":true,"correct_anchor":true});
            let (mut c,p)=receive(&l);let initial=meta(p);let f=&initial["figures"][0];
            let mut entry=json!({"id":f["id"],"slot":"图1","source_sha256":f["source_sha256"],"crop_sha256":f["crop_sha256"],"decision":"correct","corrected_bbox":{"left":75,"top":100,"right":725,"bottom":700},"checks":checks,"evidence":"adjust left and right edges"});
            ordinary(&mut c,&json!({"figures":[entry]}).to_string());
            let (mut c,p)=receive(&l);let second=meta(p);let g=&second["figures"][0];assert_eq!(second["stage"],"crop_corrected");assert_eq!(f["id"],g["id"]);assert_eq!(f["source_sha256"],g["source_sha256"]);assert_ne!(f["crop_sha256"],g["crop_sha256"]);
            if !forged{entry["crop_sha256"]=g["crop_sha256"].clone()} // Otherwise replay stale first hash.
            entry["decision"]="accepted".into();entry["corrected_bbox"]=Value::Null;
            ordinary(&mut c,&json!({"figures":[entry]}).to_string());
        });
            let out = as_json(multipart(&lab.service, &img));
            let f = &out["illustrations"][0];
            assert_eq!(out["illustration_review"]["crop_calls"], 2);
            if forged {
                assert_eq!(f["status"], "unresolved");
                assert_eq!(out["latex"], "前 [插图待补: 图1] 后");
            } else {
                assert_eq!(f["status"], "cropped");
                assert_eq!(f["review"]["corrected"], true);
                assert_eq!(f["review"]["attempts"], 2);
                assert_eq!(f["bbox"]["left"], 75.0);
            }
            stub.join().unwrap();
            assert_eq!(
                l.accept().unwrap_err().kind(),
                std::io::ErrorKind::WouldBlock
            );
        });
    }
}
