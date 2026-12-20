//! Real native-only runtime with one marked temporary library, no provider.
use base64::{engine::general_purpose::STANDARD, Engine};
use mathbank_api::{library::transport::Response, native_runtime::Runtime};
use mathbank_core::paths::Project;
use serde_json::Value;
use sha2::{Digest, Sha256};
use std::{fs, path::Path};

const ROUTE: &str = "/api/import/ocr-source";
const PNG: &str =
    "iVBORw0KGgoAAAANSUhEUgAAAA0AAAANCAIAAAD9iXMrAAAAGklEQVR4nGNkYPjPQARgIkYRw6g6XGCwhx8AH4kBGS0V4qgAAAAASUVORK5CYII=";
fn open(root: &Path) -> Runtime {
    Runtime::open(Project::open(root).unwrap()).unwrap()
}
fn call(runtime: &Runtime, method: &str, route: &str) -> Response {
    runtime.request(method, route, "", vec![], None)
}
fn json(reply: Response, status: u16) -> Value {
    let value: Value = serde_json::from_slice(&reply.body).unwrap();
    assert_eq!(reply.status, status, "{value}");
    value
}
fn upload(runtime: &Runtime, route: &str, file: &[u8], fields: &[(&str, &str)]) -> Response {
    let mut body = Vec::new();
    for (key, value) in fields {
        body.extend_from_slice(
            format!(
                "--ocr-test\r\nContent-Disposition: form-data; name=\"{key}\"\r\n\r\n{value}\r\n"
            )
            .as_bytes(),
        );
    }
    body.extend_from_slice(b"--ocr-test\r\nContent-Disposition: form-data; name=\"file\"; filename=\"misleading.jpg\"\r\nContent-Type: application/octet-stream\r\n\r\n");
    body.extend_from_slice(file);
    body.extend_from_slice(b"\r\n--ocr-test--\r\n");
    runtime.request(
        "POST",
        route,
        "multipart/form-data; boundary=ocr-test",
        body,
        None,
    )
}

#[test]
fn original_roundtrips_only_after_matching_explicit_retention() {
    let t = tempfile::tempdir().unwrap();
    let root = t
        .path()
        .join(".system_generated/native-validation/p5-ocr-proof");
    fs::create_dir_all(&root).unwrap();
    fs::write(
        root.join(".mathbank-lab"),
        "7522ac3aa20f3cfe58eec81697a5934f3568fe8a",
    )
    .unwrap();
    let dir = root.join(".system_generated/native-ocr-sources");
    let png = STANDARD.decode(PNG).unwrap();
    let id = format!("{:x}", Sha256::digest(&png));
    let url = format!("{ROUTE}/{id}");
    let runtime = open(&root);
    let journal = fs::read_dir(root.join("static/uploads")).unwrap().count();
    let before = json(call(&runtime, "GET", "/api/stats"), 200);

    let preview = json(upload(&runtime, ROUTE, &png, &[]), 200);
    assert_eq!(preview["purpose"], "ocr_source_preflight");
    assert_eq!(preview["status"], "review_required");
    assert_eq!(preview["recognized"], false);
    assert_eq!(preview["format"], "png");
    assert_eq!(preview["width"], 13);
    assert_eq!(preview["height"], 13);
    assert_eq!(preview["model_requests"], 0);
    assert_eq!(preview["source_sha256"], id);
    assert!(preview.get("latex").is_none());
    assert_eq!(preview["original_retained"], false);
    assert!(preview["source_url"].is_null());
    assert!(!dir.exists());
    assert_eq!(call(&runtime, "GET", &url).status, 404);

    json(upload(&runtime, ROUTE, &png, &[("engine", "offline")]), 422);
    json(
        upload(&runtime, ROUTE, &png, &[("retain_original", "true")]),
        422,
    );
    json(
        upload(
            &runtime,
            ROUTE,
            &png,
            &[
                ("retain_original", "true"),
                ("expected_source_sha256", &"0".repeat(64)),
            ],
        ),
        409,
    );
    json(upload(&runtime, ROUTE, b"GIF89a", &[]), 422);
    let mut animated = png.clone();
    animated.splice(
        33..33,
        b"\x00\x00\x00\x08acTL\x00\x00\x00\x02\x00\x00\x00\x00\x00\x00\x00\x00"
            .iter()
            .copied(),
    );
    json(upload(&runtime, ROUTE, &animated, &[]), 422);
    let mut corrupt = png.clone();
    corrupt[55] ^= 0x60;
    json(upload(&runtime, ROUTE, &corrupt, &[]), 422);
    assert!(!dir.exists());

    let keep = [
        ("retain_original", "true"),
        ("expected_source_sha256", id.as_str()),
    ];
    let receipt = json(upload(&runtime, ROUTE, &png, &keep), 200);
    assert_eq!(receipt["original_retained"], true);
    assert_eq!(receipt["source_url"], url);
    let exact = dir.join(format!("{id}.raster"));
    assert_eq!(fs::read(&exact).unwrap(), png);
    assert_eq!(json(upload(&runtime, ROUTE, &png, &keep), 200), receipt);
    assert_eq!(fs::read_dir(&dir).unwrap().count(), 1);
    assert_eq!(json(call(&runtime, "GET", "/api/stats"), 200), before);
    assert_eq!(
        fs::read_dir(root.join("static/uploads")).unwrap().count(),
        journal
    );
    assert_eq!(upload(&runtime, "/api/ocr", &png, &[]).status, 501);
    assert_eq!(
        call(&runtime, "GET", &format!("/static/uploads/{id}.png")).status,
        404
    );
    drop(runtime);

    let runtime = open(&root);
    let retrieved = call(&runtime, "GET", &url);
    assert_eq!(retrieved.status, 200);
    assert_eq!(retrieved.content_type, "image/png");
    assert!(retrieved
        .headers
        .iter()
        .any(|(k, v)| k == "cache-control" && v == "private, no-store"));
    assert!(retrieved
        .headers
        .iter()
        .any(|(k, v)| k == "content-disposition" && v.starts_with("attachment;")));
    assert_eq!(retrieved.body, png);
    fs::write(&exact, &corrupt).unwrap();
    json(call(&runtime, "GET", &url), 409);
    json(upload(&runtime, ROUTE, &png, &keep), 409);
    assert_eq!(fs::read(&exact).unwrap(), corrupt);
}
