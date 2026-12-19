//! Replay an explicitly supplied synthetic DOCX via the real multipart handler.
use mathbank_api::library::Library;
use mathbank_core::paths::Project;
use std::io::{self, Read, Write};
fn main() {
    let tmp = tempfile::tempdir().unwrap();
    let root = tmp
        .path()
        .join(".system_generated/native-validation/p5-word-route");
    std::fs::create_dir_all(&root).unwrap();
    std::fs::write(
        root.join(".mathbank-lab"),
        "7522ac3aa20f3cfe58eec81697a5934f3568fe8a",
    )
    .unwrap();
    let library = Library::open_lab(Project::open(&root).unwrap()).unwrap();
    let mut body=b"--p8-validation\r\nContent-Disposition: form-data; name=\"file\"; filename=\"synthetic.docx\"\r\nContent-Type: application/octet-stream\r\n\r\n".to_vec();
    io::stdin()
        .take(32 * 1024 * 1024 + 1)
        .read_to_end(&mut body)
        .unwrap();
    body.extend_from_slice(b"\r\n--p8-validation--\r\n");
    let r = library.dispatch(
        "POST",
        "/api/import/word-source",
        "multipart/form-data; boundary=p8-validation",
        body,
        None,
    );
    io::stdout().write_all(&r.body).unwrap();
    if r.status != 200 {
        std::process::exit(1)
    }
}
