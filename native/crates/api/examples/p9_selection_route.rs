//! Drive only the explicit text-only selection endpoint in a marked throwaway lab.
use mathbank_api::library::Library;
use mathbank_core::paths::Project;
use serde_json::{json, Value};
use std::io::{self, BufRead};
fn main() {
    let path = std::env::args_os().nth(1).unwrap();
    let project = Project::open(std::path::Path::new(&path)).unwrap();
    let lib = Library::open_lab(project).unwrap();
    let (method, route) = match std::env::args().nth(2).as_deref() {
        None => ("POST", "/api/native-engine/paper/ai-select"),
        Some("catalog") => ("GET", "/api/native-engine/paper/standards"),
        Some("review") => ("POST", "/api/native-engine/paper/standards-review"),
        _ => panic!("unknown validation operation"),
    };
    for line in io::stdin().lock().lines().map_while(Result::ok) {
        let r = lib.dispatch(method, route, "application/json", line.into_bytes(), None);
        let b: Value = serde_json::from_slice(&r.body).unwrap();
        println!("{}", json!({"status":r.status,"body":b}));
    }
}
