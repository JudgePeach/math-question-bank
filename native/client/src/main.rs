#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

mod bridge;
mod window;

fn main() {
    if let Err(error) = launch() {
        eprintln!("MathBank desktop: {error}");
        std::process::exit(1);
    }
}

fn launch() -> Result<(), Box<dyn std::error::Error>> {
    let (root, python, instance) = window::arguments()?;
    let bridge = bridge::Bridge::start(root, python)?;
    window::run(bridge, None)?;
    drop(instance);
    Ok(())
}
