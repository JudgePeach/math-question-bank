//! JSON lines driver for the isolated Python/Rust differential suite.
use mathbank_api::library::{handles, Library};
use mathbank_core::paths::Project;
use serde_json::{json, Value};
use std::io::BufRead;
fn main() {
    let root = std::env::args_os().nth(1).unwrap();
    let project = Project::open(std::path::Path::new(&root)).unwrap();
    let library = Library::open_lab(project).unwrap();
    for line in std::io::stdin().lock().lines().map_while(Result::ok) {
        let request: Value = serde_json::from_str(&line).unwrap();
        let method = request["method"].as_str().unwrap();
        let path = request["path"].as_str().unwrap();
        assert!(handles(method, path.split('?').next().unwrap()));
        let (status, result) =
            match library.request(method, path, &request["body"], request["revision"].as_str()) {
                Ok(v) => (200, v),
                Err(e) => (e.0, *e.1),
            };
        println!("{}", json!({"status":status,"body":result}));
    }
}
