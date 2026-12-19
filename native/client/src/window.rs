use crate::bridge::{Bridge, Request, Response};
use base64::{engine::general_purpose::STANDARD, Engine};
use std::{
    fs,
    io::Write,
    path::PathBuf,
    sync::{Arc, Mutex},
};
use tauri::{State, WebviewUrl, WebviewWindow, WebviewWindowBuilder};

type Service = Arc<Bridge>;
type ExportFolder = Mutex<Option<PathBuf>>;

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
    let saved = state.root.state().join("window.json");
    if let (Ok(size), Ok(scale)) = (window.inner_size(), window.scale_factor()) {
        let size = size.to_logical::<u32>(scale);
        let value = (
            size.width,
            size.height,
            window.is_maximized().unwrap_or(false),
        );
        let _ = fs::write(saved, serde_json::to_vec(&value).unwrap());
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

type Launch = (mathbank_core::paths::Project, PathBuf, fs::File);
pub fn arguments() -> Result<Launch, Box<dyn std::error::Error>> {
    let mut args = std::env::args_os().skip(1);
    let root = mathbank_core::paths::Project::open(std::path::Path::new(
        &args.next().ok_or("missing lab")?,
    ))?;
    let python = PathBuf::from(args.next().ok_or("missing interpreter")?);
    let lab = dunce::canonicalize(
        std::path::Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("../../.system_generated/native-validation"),
    )?;
    if root.root().parent() != Some(&lab)
        || !root
            .root()
            .file_name()
            .and_then(|s| s.to_str())
            .is_some_and(|s| s.starts_with("p4-") || s.starts_with("p5-"))
        || fs::read_to_string(root.root().join(".mathbank-lab"))?
            != "7522ac3aa20f3cfe58eec81697a5934f3568fe8a"
        || !python.is_absolute()
        || !python.is_file()
    {
        return Err("expected an isolated MathBank lab".into());
    }
    let instance = fs::File::options()
        .read(true)
        .write(true)
        .create(true)
        .truncate(false)
        .open(root.root().join(".desktop-lock"))?;
    instance
        .try_lock()
        .map_err(|_| "this lab is already open")?;
    Ok((root, python, instance))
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
            save_transfer,
            open_exports,
            finish
        ])
        .setup(move |app| {
            let state = app_service.root.state();
            let (w, h, max) = fs::read(state.join("window.json"))
                .ok()
                .and_then(|v| serde_json::from_slice::<(u32, u32, bool)>(&v).ok())
                .unwrap_or((1280, 820, false));
            let init = format!("Object.assign(window,{});", app_service.startup);
            let resources = app_service.clone();
            let builder =
                WebviewWindowBuilder::new(app, "main", WebviewUrl::App("index.html".into()))
                    .title("MathBank · 隔离试用")
                    .visible(false)
                    .inner_size(w.clamp(840, 3840) as f64, h.clamp(580, 2160) as f64)
                    .min_inner_size(840., 580.)
                    .maximized(max)
                    .data_directory(state.join("webview"))
                    .disable_drag_drop_handler()
                    .on_navigation(local)
                    .on_new_window(|_, _| tauri::webview::NewWindowResponse::Deny)
                    .on_web_resource_request(move |req, res| resource(&resources, req, res))
                    .initialization_script(init);
            let builder = if let Some(script) = probe {
                use tauri::Manager;
                assert!(app_service
                    .root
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
                builder.on_page_load(|window, event| {
                    if matches!(event.event(), tauri::webview::PageLoadEvent::Finished)
                        && local(event.url())
                    {
                        let _ = window.show();
                    }
                })
            };
            let window = builder.build()?;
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
    service.close();
    result
}
