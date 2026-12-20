#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

mod bridge;
mod window;

// Explicit diagnostics for launch validation. No paths, secrets, or user data
// are reported, and an ordinary desktop launch does not emit these messages.
fn startup_trace_enabled() -> bool {
    std::env::var_os("MATHBANK_STARTUP_TRACE").as_deref() == Some(std::ffi::OsStr::new("1"))
}

fn startup_stage(stage: &str) {
    if startup_trace_enabled() {
        eprintln!("MathBank startup: {stage}");
    }
}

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
    startup_stage("entered Rust entry point");
    let (root, check) = window::arguments()?;
    startup_stage("isolated library path resolved");
    let bridge = bridge::Bridge::start(root)?;
    startup_stage("native library opened");
    if check {
        #[cfg(windows)]
        if startup_trace_enabled() {
            // This is the same Tauri/Wry loader used by the application, not
            // the Edge browser version or a registry-value inference.
            eprintln!(
                "MathBank startup: WebView2 loader: {:?}",
                tauri::webview_version()
            );
        }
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
    startup_stage("starting desktop event loop");
    window::run(bridge, None)?;
    Ok(())
}
