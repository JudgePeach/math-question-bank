#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

mod bridge;
mod window;

fn main() {
    if let Err(error) = launch() {
        eprintln!("MathBank desktop: {error}");
        #[cfg(all(windows, not(debug_assertions)))]
        if !std::env::args_os().any(|a| a == "--check") {
            rfd::MessageDialog::new()
                .set_title("MathBank")
                .set_description(error.to_string())
                .set_level(rfd::MessageLevel::Error)
                .show();
        }
        std::process::exit(1);
    }
}

fn launch() -> Result<(), Box<dyn std::error::Error>> {
    let (root, check) = window::arguments()?;
    let bridge = bridge::Bridge::start(root)?;
    if check {
        let value = bridge.runtime.health();
        println!(
            "{}",
            serde_json::json!({"health":value,"version":bridge.runtime.version()})
        );
        if value["ready"] != true {
            return Err("题库未就绪".into());
        }
        return Ok(());
    }
    window::run(bridge, None)?;
    Ok(())
}
