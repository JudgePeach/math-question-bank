use std::time::Duration;

#[tauri::command]
fn report(app: tauri::AppHandle, window: tauri::WebviewWindow, result: serde_json::Value) {
    if window.label() != "probe" {
        return;
    }
    println!("{result}");
    app.exit(if result["ok"] == true { 0 } else { 1 });
}

fn main() {
    tauri::Builder::default()
        .setup(|app| {
            let handle = app.handle().clone();
            std::thread::spawn(move || {
                std::thread::sleep(Duration::from_secs(30));
                eprintln!("Offline render probe timed out");
                handle.exit(2);
            });
            Ok(())
        })
        .invoke_handler(tauri::generate_handler![report])
        .run(tauri::generate_context!())
        .expect("could not start the isolated render probe");
}
