//! Replay frozen P0 web requests, timing fresh snapshots separately from the
//! process startup and front-end costs. No network or Python runtime involved.
use mathbank_search::web;
use mathbank_storage::readonly::ReadOnlyDatabase;
use serde_json::json;
use std::{env, time::Instant};

fn main() -> Result<(), Box<dyn std::error::Error>> {
    let mut args = env::args().skip(1);
    let file = args.next().ok_or("missing synthetic database")?;
    let rounds: usize = args.next().ok_or("missing rounds")?.parse()?;
    for path in args {
        let mut times = Vec::new();
        let mut answer = None;
        let repeat = if matches!(
            path.as_str(),
            "/api/questions?page=1&page_size=20"
                | "/api/questions?page=1&q=函数"
                | "/api/questions/7"
        ) {
            rounds
        } else {
            1
        };
        for _ in 0..repeat {
            let start = Instant::now();
            let session = ReadOnlyDatabase::open(&file)?;
            let opened = start.elapsed().as_secs_f64() * 1000.0;
            let result =
                web::request(session.connection(), &path, "A")?.ok_or("unsupported request")?;
            let bytes = serde_json::to_vec(&result)?;
            drop(session);
            times.push((opened, start.elapsed().as_secs_f64() * 1000.0));
            if answer.as_ref().is_some_and(|v| v != &bytes) {
                return Err("unstable result".into());
            }
            answer = Some(bytes);
        }
        let result: serde_json::Value = serde_json::from_slice(&answer.ok_or("no samples")?)?;
        println!("{}", json!({"path":path,"response":result,"times":times}));
    }
    Ok(())
}
