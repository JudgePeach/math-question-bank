//! Isolated loopback only; no provider secrets or external networking.
use mathbank_api::library::{transport::Response, Library};
use mathbank_core::paths::Project;
use serde_json::{json, Value};
use std::{
    io::{BufRead, BufReader, Read, Write},
    net::TcpListener,
    path::PathBuf,
    time::{Duration, Instant},
};

pub(super) fn setup() -> (tempfile::TempDir, PathBuf, Library) {
    let temp = tempfile::tempdir().unwrap();
    let root = temp
        .path()
        .join(".system_generated/native-validation/p5-native-ai-fixture");
    std::fs::create_dir_all(&root).unwrap();
    std::fs::write(
        root.join(".mathbank-lab"),
        "7522ac3aa20f3cfe58eec81697a5934f3568fe8a",
    )
    .unwrap();
    let lib = Library::open_lab(Project::open(&root).unwrap()).unwrap();
    (temp, root, lib)
}
pub(super) fn read(r: Response, n: u16) -> Value {
    let v: Value = serde_json::from_slice(&r.body).unwrap();
    assert_eq!(r.status, n, "{v}");
    v
}
pub(super) fn server(
    root: &std::path::Path,
    work: impl FnOnce(Value) -> Value + Send + 'static,
) -> std::thread::JoinHandle<()> {
    let sock = TcpListener::bind("127.0.0.1:0").unwrap();
    sock.set_nonblocking(true).unwrap();
    std::fs::write(root.join(".env"),format!("PREFER_CLASSIFY_MODEL=ZHONGZHAN_GPT/fixture\nPREFER_PARSE_MODEL=ZHONGZHAN_GPT/fixture\nZHONGZHAN_GPT_API_KEY=fixture-only\nZHONGZHAN_GPT_BASE_URL=http://{}/v1\nZHONGZHAN_GPT_API_PROTOCOL=chat_completions\n",sock.local_addr().unwrap())).unwrap();
    std::thread::spawn(move || {
        let start = Instant::now();
        let (socket, _) = loop {
            match sock.accept() {
                Ok(s) => break s,
                Err(e)
                    if e.kind() == std::io::ErrorKind::WouldBlock
                        && start.elapsed() < Duration::from_secs(12) =>
                {
                    std::thread::sleep(Duration::from_millis(5))
                }
                other => panic!("mock connection: {other:?}"),
            }
        };
        // Windows accepted sockets may inherit the listener mode. Only accept
        // was polled; the framed HTTP exchange is bounded, blocking I/O.
        socket.set_nonblocking(false).unwrap();
        socket
            .set_read_timeout(Some(Duration::from_secs(5)))
            .unwrap();
        let mut s = BufReader::new(socket);
        let mut line = String::new();
        s.read_line(&mut line).unwrap();
        assert!(line.starts_with("POST /v1/chat/completions "), "{line}");
        let mut len = None;
        loop {
            line.clear();
            s.read_line(&mut line).unwrap();
            if line == "\r\n" {
                break;
            }
            if let Some((k, v)) = line.split_once(':') {
                if k.eq_ignore_ascii_case("content-length") {
                    len = Some(v.trim().parse::<usize>().unwrap())
                }
            }
        }
        let n = len.unwrap();
        assert!(n < 2 << 20);
        let mut bytes = vec![0; n];
        s.read_exact(&mut bytes).unwrap();
        let response = work(serde_json::from_slice(&bytes).unwrap());
        let body=json!({"choices":[{"finish_reason":"stop","message":{"content":response.to_string()}}]}).to_string();
        write!(s.get_mut(),"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{body}",body.len()).unwrap()
    })
}
