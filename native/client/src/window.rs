use crate::bridge::{Bridge, Request, Response};
use base64::{engine::general_purpose::STANDARD, Engine};
use std::{
    fs,
    io::Write,
    path::PathBuf,
    sync::{Arc, Mutex},
};
use tauri::{Manager, State, WebviewUrl, WebviewWindow, WebviewWindowBuilder};
#[path = "pdf_preview.rs"]
mod pdf_preview;

type Service = Arc<Bridge>;
type ExportFolder = Mutex<Option<PathBuf>>;

// Explicit diagnostics for launch validation. No paths, secrets, or user data
// are reported, and an ordinary desktop launch does not emit these messages.
pub(crate) fn startup_trace_enabled() -> bool {
    std::env::var_os("MATHBANK_STARTUP_TRACE").as_deref() == Some(std::ffi::OsStr::new("1"))
}

pub(crate) fn startup_stage(stage: &str) {
    if startup_trace_enabled() {
        eprintln!("MathBank startup: {stage}");
    }
}

#[cfg(windows)]
fn trace_webview_owner(window: &WebviewWindow, expected: PathBuf) {
    use webview2_com::{take_pwstr, Microsoft::Web::WebView2::Win32::ICoreWebView2Environment7};
    use windows_core::{Interface, PWSTR};

    if !startup_trace_enabled() {
        return;
    }
    let result = window.with_webview(move |webview| {
        let evidence = (|| -> windows_core::Result<(u32, bool)> {
            let mut pid = 0;
            let mut folder = PWSTR::null();
            // These are read-only properties queried on the WebView's UI
            // thread. WebView2 allocates the folder string; take_pwstr frees it.
            unsafe {
                webview
                    .controller()
                    .CoreWebView2()?
                    .BrowserProcessId(&mut pid)?;
                webview
                    .environment()
                    .cast::<ICoreWebView2Environment7>()?
                    .UserDataFolder(&mut folder)?;
            }
            let actual = dunce::canonicalize(take_pwstr(folder));
            let matches = dunce::canonicalize(&expected)
                .ok()
                .zip(actual.ok())
                .is_some_and(|(expected, actual)| expected == actual);
            Ok((pid, matches))
        })();
        match evidence {
            Ok((pid, matches)) => {
                eprintln!("MathBank startup: WebView2 owner {pid} profile-match {matches}")
            }
            Err(error) => eprintln!("MathBank startup: WebView2 owner unavailable: {error}"),
        }
    });
    if let Err(error) = result {
        eprintln!("MathBank startup: WebView2 owner dispatch failed: {error}");
    }
}

fn local(url: &tauri::Url) -> bool {
    matches!(
        (url.scheme(), url.host_str()),
        ("tauri", Some("localhost")) | ("http" | "https", Some("tauri.localhost"))
    ) && matches!(url.path(), "/" | "/index.html")
}

fn check(window: &WebviewWindow) -> Result<(), String> {
    if window.label() == "main" && window.url().is_ok_and(|url| local(&url)) {
        Ok(())
    } else {
        Err("无效窗口".into())
    }
}

#[tauri::command]
async fn request(
    window: WebviewWindow,
    state: State<'_, Service>,
    payload: Request,
) -> Result<Response, String> {
    check(&window)?;
    let service = state.inner().clone();
    tauri::async_runtime::spawn_blocking(move || service.send(payload))
        .await
        .map_err(|_| "请求处理失败")?
        .map_err(String::from)
}

#[tauri::command]
async fn save_export(
    window: WebviewWindow,
    folder: State<'_, ExportFolder>,
    name: String,
    body: String,
) -> Result<bool, String> {
    check(&window)?;
    let Some((_, extension)) = name.rsplit_once('.') else {
        return Err("文件名无效".into());
    };
    if !matches!(
        extension,
        "zip" | "tex" | "docx" | "pdf" | "json" | "md" | "png" | "txt"
    ) || name.contains(['\\', '/', ':', '\0'])
        || name.len() > 1024
        || body.len() > 90_000_000
    {
        return Err("文件名或大小不符合要求".into());
    }
    let Some(target) = rfd::AsyncFileDialog::new()
        .set_file_name(&name)
        .add_filter(extension, &[extension])
        .save_file()
        .await
    else {
        return Ok(false);
    };
    let path = target.path().to_owned();
    let directory = path.parent().ok_or("导出目录无效")?.to_owned();
    let save_in = directory.clone();
    tauri::async_runtime::spawn_blocking(move || -> std::io::Result<()> {
        let bytes = STANDARD.decode(body).map_err(std::io::Error::other)?;
        let mut temp = tempfile::NamedTempFile::new_in(save_in)?;
        temp.write_all(&bytes)?;
        temp.as_file().sync_all()?;
        temp.persist(path)?;
        Ok(())
    })
    .await
    .map_err(|_| "无法保存")?
    .map_err(|_| "文件未保存，请检查空间与写入权限")?;
    *folder.lock().unwrap() = Some(directory);
    Ok(true)
}

#[tauri::command]
async fn preview_pdf(
    window: WebviewWindow,
    state: State<'_, Service>,
    target: String,
    body: String,
) -> Result<(), String> {
    check(&window)?;
    let data_directory = state.root().state().join("webview");
    tauri::async_runtime::spawn_blocking(move || {
        pdf_preview::open(window, data_directory, &target, body)
    })
    .await
    .map_err(|_| "PDF 预览窗口打开失败")?
}

#[tauri::command]
async fn save_transfer(
    window: WebviewWindow,
    state: State<'_, Service>,
    folder: State<'_, ExportFolder>,
    id: String,
) -> Result<bool, String> {
    check(&window)?;
    let service = state.inner().clone();
    let mut file = tauri::async_runtime::spawn_blocking(move || service.share_file(&id))
        .await
        .map_err(|_| "无法打开分享包")??;
    let Some(target) = rfd::AsyncFileDialog::new()
        .set_file_name("MathBank.zip")
        .add_filter("zip", &["zip"])
        .save_file()
        .await
    else {
        return Ok(false);
    };
    let path = target.path().to_owned();
    if path
        .extension()
        .is_none_or(|s| !s.eq_ignore_ascii_case("zip"))
    {
        return Err("请选择 .zip 文件".into());
    }
    let directory = path.parent().ok_or("导出目录无效")?.to_owned();
    let save_in = directory.clone();
    tauri::async_runtime::spawn_blocking(move || -> std::io::Result<()> {
        let mut temp = tempfile::NamedTempFile::new_in(save_in)?;
        std::io::copy(&mut file, &mut temp)?;
        temp.as_file().sync_all()?;
        temp.persist(path)?;
        Ok(())
    })
    .await
    .map_err(|_| "无法保存分享包")?
    .map_err(|_| "请检查存储空间与写入权限")?;
    *folder.lock().unwrap() = Some(directory);
    Ok(true)
}

#[tauri::command]
fn open_exports(window: WebviewWindow, folder: State<'_, ExportFolder>) -> Result<(), String> {
    check(&window)?;
    let directory = folder
        .lock()
        .unwrap()
        .clone()
        .filter(|p| p.is_dir())
        .ok_or("尚未保存导出文件")?;
    let tool = if cfg!(windows) {
        "explorer.exe"
    } else if cfg!(target_os = "macos") {
        "/usr/bin/open"
    } else {
        "xdg-open"
    };
    std::process::Command::new(tool)
        .arg(directory)
        .spawn()
        .map_err(|_| "无法打开导出目录")?;
    Ok(())
}

#[tauri::command]
fn finish(window: WebviewWindow, state: State<'_, Service>) -> Result<(), String> {
    check(&window)?;
    let saved = state.root().state().join("window.json");
    if let (Ok(size), Ok(scale)) = (window.inner_size(), window.scale_factor()) {
        let size = size.to_logical::<u32>(scale);
        let value = (
            size.width,
            size.height,
            window.is_maximized().unwrap_or(false),
        );
        let _ = fs::write(saved, serde_json::to_vec(&value).unwrap());
    }
    for (label, preview) in window.app_handle().webview_windows() {
        if label.starts_with(pdf_preview::LABEL_PREFIX) {
            let _ = preview.destroy();
        }
    }
    window.destroy().map_err(|_| "无法关闭窗口".into())
}

fn resource(
    service: &Service,
    req: tauri::http::Request<Vec<u8>>,
    res: &mut tauri::http::Response<std::borrow::Cow<'static, [u8]>>,
) {
    let path = req.uri().path();
    if !path.starts_with("/static/uploads/") && !path.starts_with("/api/") {
        return;
    }
    *res.status_mut() = tauri::http::StatusCode::NOT_FOUND;
    *res.body_mut() = std::borrow::Cow::Borrowed(b"");
    if req.method() != "GET" {
        return;
    }
    let request = Request {
        path: req.uri().path_and_query().unwrap().to_string(),
        method: "GET".into(),
        headers: Default::default(),
        body: String::new(),
    };
    let Ok(reply) = service.send(request) else {
        return;
    };
    let Ok(body) = STANDARD.decode(reply.body) else {
        return;
    };
    let Some(kind) = reply.headers.get("content-type") else {
        return;
    };
    if !kind.starts_with("image/") && !kind.starts_with("application/pdf") {
        return;
    }
    let Ok(content_type) = kind.parse() else {
        return;
    };
    res.headers_mut().insert("content-type", content_type);
    res.headers_mut()
        .insert("cache-control", "no-store".parse().unwrap());
    res.headers_mut().remove("content-length");
    *res.status_mut() = tauri::http::StatusCode::from_u16(reply.status)
        .unwrap_or(tauri::http::StatusCode::BAD_GATEWAY);
    *res.body_mut() = std::borrow::Cow::Owned(body);
}

type Launch = (mathbank_core::paths::Project, bool);

fn default_library() -> Result<PathBuf, Box<dyn std::error::Error>> {
    #[cfg(target_os = "macos")]
    {
        let home = PathBuf::from(std::env::var_os("HOME").ok_or("用户资料目录未知")?);
        if !home.is_absolute() {
            return Err("用户资料目录无效".into());
        }
        Ok(home.join("Library/Application Support/local.mathbank.desktop-p10"))
    }
    #[cfg(not(target_os = "macos"))]
    {
        let exe = std::env::current_exe()?;
        Ok(exe.parent().ok_or("程序目录未知")?.join("MathBank-data"))
    }
}

pub fn arguments() -> Result<Launch, Box<dyn std::error::Error>> {
    use mathbank_core::paths::Project;
    use mathbank_storage::native_library;
    let mut args = std::env::args_os().skip(1);
    let mut path = None;
    let mut check = false;
    let mut create = false;
    while let Some(arg) = args.next() {
        match arg.to_str() {
            Some("--library" | "--new-library") if path.is_none() => {
                create = arg == "--new-library";
                path = Some(PathBuf::from(args.next().ok_or("缺少题库目录参数")?));
            }
            Some("--check") if !check => check = true,
            _ => return Err(
                "用法：mathbank-desktop [--library 绝对路径 | --new-library 绝对路径] [--check]"
                    .into(),
            ),
        }
    }
    let root = match path {
        Some(p) if create => native_library::create(&p)?,
        Some(p) => Project::open(&p)?,
        None => {
            let p = default_library()?;
            match p.symlink_metadata() {
                Ok(_) => Project::open(&p)?,
                Err(e) if e.kind() == std::io::ErrorKind::NotFound && !check => {
                    native_library::create(&p)?
                }
                Err(e) => return Err(e.into()),
            }
        }
    };
    Ok((root, check))
}
pub fn run(bridge: Bridge, probe: Option<&'static str>) -> tauri::Result<()> {
    let service = Arc::new(bridge);
    let app_service = service.clone();
    let result = tauri::Builder::default()
        .manage(service.clone())
        .manage(ExportFolder::default())
        .invoke_handler(tauri::generate_handler![
            request,
            save_export,
            preview_pdf,
            save_transfer,
            open_exports,
            finish
        ])
        .setup(move |app| {
            startup_stage("Tauri setup callback");
            let state = app_service.root().state();
            let profile = state.join("webview");
            let (w, h, max) = fs::read(state.join("window.json"))
                .ok()
                .and_then(|v| serde_json::from_slice::<(u32, u32, bool)>(&v).ok())
                .unwrap_or((1280, 820, false));
            let init = format!(
                "Object.assign(window,{});",
                app_service.runtime.startup(true)
            );
            let resources = app_service.clone();
            let builder =
                WebviewWindowBuilder::new(app, "main", WebviewUrl::App("index.html".into()))
                    .title("MathBank")
                    .visible(false)
                    .inner_size(w.clamp(840, 3840) as f64, h.clamp(580, 2160) as f64)
                    .min_inner_size(840., 580.)
                    .maximized(max)
                    .data_directory(profile.clone())
                    .disable_drag_drop_handler()
                    .on_navigation(local)
                    .on_new_window(|_, _| tauri::webview::NewWindowResponse::Deny)
                    .on_web_resource_request(move |req, res| resource(&resources, req, res))
                    .initialization_script(init);
            let builder = if let Some(script) = probe {
                assert!(app_service
                    .root()
                    .root()
                    .join(".desktop-validation")
                    .is_file());
                let handle = app.handle().clone();
                std::thread::spawn(move || {
                    std::thread::sleep(std::time::Duration::from_secs(75));
                    handle.exit(2);
                });
                builder
                    .initialization_script(script)
                    .on_document_title_changed(move |window, title| {
                        if let Some(status) = title.strip_prefix("mathbank-lab:") {
                            if status.len() <= 96
                                && status
                                    .chars()
                                    .all(|v| v.is_ascii_alphanumeric() || "-_".contains(v))
                            {
                                println!("{status}");
                                if !status.starts_with("stage-") {
                                    window
                                        .app_handle()
                                        .exit(i32::from(!status.starts_with("pass-")));
                                }
                            }
                        }
                    })
            } else {
                #[cfg(windows)]
                let expected_profile = profile.clone();
                builder.on_page_load(move |window, event| {
                    if matches!(event.event(), tauri::webview::PageLoadEvent::Finished)
                        && local(event.url())
                    {
                        startup_stage("local page finished loading");
                        let _ = window.show();
                        #[cfg(windows)]
                        trace_webview_owner(&window, expected_profile.clone());
                    }
                })
            };
            if startup_trace_enabled() {
                eprintln!(
                    "MathBank startup: building WebView with profile within library: {}, path length: {}",
                    profile.starts_with(app_service.root().root()),
                    profile.as_os_str().len()
                );
            }
            let window = builder.build()?;
            startup_stage("WebView window built");
            let handle = window.clone();
            window.on_window_event(move |event| {
                if let tauri::WindowEvent::CloseRequested { api, .. } = event {
                    api.prevent_close();
                    let busy = app_service.busy();
                    let _ = handle.eval(format!("window.MathBankClient?.close({busy})"));
                }
            });
            Ok(())
        })
        .run(tauri::generate_context!());
    result
}
