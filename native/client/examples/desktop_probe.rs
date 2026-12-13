#[path = "../src/bridge.rs"]
mod bridge;
#[path = "../src/window.rs"]
mod window;

fn main() -> Result<(), Box<dyn std::error::Error>> {
    let (root, python, _guard) = window::arguments()?;
    if !root.root().join(".desktop-validation").is_file() {
        return Err("expected a fresh validation lab".into());
    }
    window::run(
        bridge::Bridge::start(root, python)?,
        Some(include_str!("../../validation/desktop_probe.js")),
    )?;
    Ok(())
}
