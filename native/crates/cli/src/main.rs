use mathbank_ai::RequestKind;
use mathbank_api::Listener;
use mathbank_assets::Assets;
use mathbank_backup::BackupPaths;
use mathbank_core::{
    config::{self, Policy},
    paths::Project,
    Error, Event,
};
use mathbank_document::DocumentPaths;
use mathbank_paper as paper;
use mathbank_storage::RuntimeLock;
mod reader;
use mathbank_tasks::TaskLimits;
use serde_json::json;
use std::{
    io::{self, Write},
    path::PathBuf,
    process::ExitCode,
};

fn describe(root: &Project) -> Result<(), Error> {
    let values = config::read_settings(root, &config::process_overrides())?;
    let policy = Policy::resolve(&values);
    let tasks = TaskLimits::from(&policy);
    let docs = DocumentPaths::from(root);
    let backups = BackupPaths::from(root);
    let assets = Assets::from(root);
    let relative = |path: PathBuf| {
        path.strip_prefix(root.root())
            .expect("project path")
            .to_string_lossy()
            .replace('\\', "/")
    };
    let paths = json!({
        "DATABASE_FILE": relative(root.database()),
        "ENV_FILE": relative(root.environment()),
        "SYSTEM_GENERATED_DIR": relative(root.state()),
        "STATIC_DIR": relative(assets.static_dir),
        "UPLOADS_DIR": relative(assets.uploads),
        "RETAINED_UPLOADS_DIR": relative(assets.retained),
        "TIERED_STORAGE_DIR": relative(assets.tiered),
        "CURRICULUMS_DIR": relative(assets.curricula),
        "DATA_BACKUP_DIR": relative(backups.base),
        "FULL_BACKUP_DIR": relative(backups.snapshots),
        "PRE_RESTORE_BACKUP_DIR": relative(backups.pre_restore),
        "SCHEMA_SNAPSHOT_DIR": relative(backups.schema_snapshots),
        "LOCAL_CONTENT_SOURCES_PATH": relative(backups.local_sources),
        "DOCUMENT_TASKS_DIR": relative(docs.tasks),
        "DOCUMENT_PROJECTS_DIR": relative(docs.projects),
        "RECEIVED_DOCUMENTS_DIR": relative(docs.received),
        "TEMPLATES_DIR": relative(paper::templates(root)),
        "EXPORT_PREFLIGHTS_DIR": relative(paper::preflights(root)),
    });
    Event::ConfigurationLoaded {
        fallback_count: policy.invalid_keys.len(),
    }
    .write(io::stderr())?;
    let report = json!({
        "project_instance_id": root.instance_id()?,
        "paths": paths,
        "desktop": Listener::resolve(&values, false)?,
        "web": Listener::resolve(&values, true)?,
        "policy": policy,
        "processing_seconds": {
            "TIKZ_COMPILE": paper::TIKZ_COMPILE.as_secs(),
            "LATEX_EXPORT": paper::LATEX_EXPORT.as_secs(),
            "WORD_CONVERSION": paper::WORD_CONVERSION.as_secs(),
            "SOURCE_RENDER": mathbank_document::SOURCE_RENDER.as_secs(),
            "RUNTIME_DOWNLOAD": paper::RUNTIME_DOWNLOAD.as_secs(),
            "RUNTIME_PROBE": paper::RUNTIME_PROBE.as_secs(),
        },
        "ai_seconds": [RequestKind::Ordinary.timeout(&policy).as_secs(),
                       RequestKind::Document.timeout(&policy).as_secs()],
        "slots": [tasks.document_slots,tasks.page_slots,tasks.verification_slots],
        "backup_versions": mathbank_backup::BACKUP_VERSIONS,
        "share_version": mathbank_backup::SHARE_VERSION,
        "fingerprint_version": mathbank_search::FINGERPRINT_VERSION,
        "page_size": mathbank_search::DEFAULT_PAGE_SIZE,
    });
    writeln!(io::stdout(), "{report}")?;
    Ok(())
}

fn run() -> Result<(), Error> {
    let mut args = std::env::args_os().skip(1);
    let command = args.next().ok_or(Error::Config)?;
    let command = command.to_str().ok_or(Error::Config)?;
    if matches!(command, "verify-backup" | "share-inspect") {
        let path = PathBuf::from(args.next().ok_or(Error::Config)?);
        if args.next().is_some() {
            return Err(Error::Config);
        }
        let report = if command == "share-inspect" {
            mathbank_backup::share::inspect(&path)
        } else {
            mathbank_backup::full::verify(&path)
        }
        .map_err(archive_error)?;
        writeln!(io::stdout(), "{report}")?;
        return Ok(());
    }
    let root = Project::open(&PathBuf::from(args.next().ok_or(Error::InvalidRoot)?))?;
    if command == "serve" {
        let port = match args.next() {
            None => None,
            Some(flag) if flag == "--port" => Some(
                args.next()
                    .and_then(|s| s.into_string().ok())
                    .and_then(|s| s.parse::<u16>().ok())
                    .filter(|n| *n > 0)
                    .ok_or(Error::Port)?,
            ),
            _ => return Err(Error::Config),
        };
        if args.next().is_some() {
            return Err(Error::Config);
        }
        return mathbank_api::web_server::run(root, port);
    }
    if command == "external" {
        use mathbank_assets::tiered::Action;
        let args = args.collect::<Vec<_>>();
        let sub = args.first().and_then(|s| s.to_str()).ok_or(Error::Config)?;
        let action = match (sub, args.len()) {
            ("initialize", 2) => Action::Initialize(args[1].to_str().ok_or(Error::Config)?),
            ("verify", 1) => Action::Verify,
            ("evict", 1) => Action::Evict,
            ("restore", 1) => Action::Restore,
            ("disable", 1) => Action::Disable,
            _ => return Err(Error::Config),
        };
        let report = mathbank_api::library::Library::open_lab(root)
            .and_then(|service| service.external_storage(action))
            .map_err(|e| {
                eprintln!("{}", e.1);
                Error::Database
            })?;
        writeln!(io::stdout(), "{report}")?;
        return Ok(());
    }
    if command == "derive" {
        if args.next().is_some() {
            return Err(Error::Config);
        }
        let report = mathbank_api::library::Library::open_lab(root)
            .and_then(|service| service.derive_files())
            .map_err(|e| {
                eprintln!("{}", e.1);
                Error::Database
            })?;
        writeln!(io::stdout(), "{report}")?;
        return Ok(());
    }
    if command == "share-import" {
        let path = PathBuf::from(args.next().ok_or(Error::Config)?);
        let confirm = match args.next() {
            None => None,
            Some(key) if key == "--confirm-repeat" => Some(
                args.next()
                    .and_then(|s| s.into_string().ok())
                    .ok_or(Error::Config)?,
            ),
            _ => return Err(Error::Config),
        };
        if !path.is_absolute() || args.next().is_some() {
            return Err(Error::Config);
        }
        let report = mathbank_api::library::Library::open_lab(root)
            .and_then(|service| service.import_share(&path, confirm.as_deref()))
            .map_err(|e| {
                eprintln!("{}", e.1);
                Error::Database
            })?;
        writeln!(io::stdout(), "{report}")?;
        return Ok(());
    }
    if command == "share-export" {
        let dest = PathBuf::from(args.next().ok_or(Error::Config)?);
        let ids = args
            .map(|arg| {
                arg.to_str()
                    .and_then(|s| s.parse::<i64>().ok())
                    .ok_or(Error::Config)
            })
            .collect::<Result<Vec<_>, _>>()?;
        let version = reader::active_version(&reader::metadata(&root))?;
        let report =
            mathbank_backup::share::export(&root, &dest, &version, &ids).map_err(archive_error)?;
        writeln!(io::stdout(), "{report}")?;
        return Ok(());
    }
    if matches!(command, "backup" | "restore-copy") {
        let path = PathBuf::from(args.next().ok_or(Error::Config)?);
        let allow_missing = match args.next() {
            None => false,
            Some(arg) if command == "backup" && arg == "--allow-missing" => true,
            _ => return Err(Error::Config),
        };
        if args.next().is_some() || !path.is_absolute() {
            return Err(Error::Config);
        }
        let report = if command == "backup" {
            mathbank_backup::full::create(&root, &path, allow_missing)
        } else {
            mathbank_backup::full::restore_copy(&path, &root)
        }
        .map_err(archive_error)?;
        writeln!(io::stdout(), "{report}")?;
        return Ok(());
    }
    if matches!(command, "migrate-copy" | "verify-db") {
        if args.next().is_some() {
            return Err(Error::Config);
        }
        let result = if command == "migrate-copy" {
            mathbank_storage::migration::migrate_copy(&root)?
        } else {
            let db = mathbank_storage::readonly::ReadOnlyDatabase::open(root.database())
                .map_err(|_| Error::Database)?;
            mathbank_storage::schema::audit(db.connection()).map_err(|_| Error::Database)?;
            json!({"read_only":true,"schema_version":db.schema_version(),"integrity":"ok"})
        };
        writeln!(io::stdout(), "{result}")?;
        return Ok(());
    }
    if command == "inspect" {
        if args.next().is_some() {
            return Err(Error::Config);
        }
        return describe(&root);
    }
    if matches!(
        command,
        "agent-search" | "get" | "assets" | "knowledge-points" | "capabilities"
    ) {
        let arguments = args
            .map(|value| value.into_string().map_err(|_| Error::Config))
            .collect::<Result<Vec<_>, _>>()?;
        return reader::dispatch(&root, command, arguments);
    }
    if command != "test-lock" || args.next().is_some() {
        return Err(Error::Config);
    }
    if root.database().try_exists()? || !root.root().join(".native-lock-fixture").is_file() {
        return Err(Error::InvalidPath);
    }
    let lock = RuntimeLock::acquire(&root)?;
    Event::LockAcquired.write(io::stdout())?;
    io::stdout().flush()?;
    io::stdin().read_line(&mut String::new())?;
    drop(lock);
    Event::LockReleased.write(io::stdout())?;
    Ok(())
}

fn archive_error(error: mathbank_backup::Failure) -> Error {
    eprintln!("{error}");
    Error::Database
}
const TOP_HELP:&str="MathBank 原生工具（隔离试用）\n\n用法：mathbank <命令> [参数]\n  search <绝对题库目录>      兼容旧 Python CLI 的只读检索；用 search --help 查看检索参数\n  serve <绝对隔离库目录>     可选的本机网页服务；用 serve --help 查看参数\n  agent-search / get / assets / knowledge-points / capabilities   Agent 只读 JSON\n  inspect / verify-db / migrate-copy    检查或迁移为独立副本\n  backup / verify-backup / restore-copy   备份与独立副本恢复\n  share-export / share-import / share-inspect / derive / external   隔离维护\n";
fn main() -> ExitCode {
    let mut args = std::env::args_os().skip(1);
    match args.next().as_deref().and_then(std::ffi::OsStr::to_str) {
        Some("-h" | "--help" | "help") => {
            print!("{TOP_HELP}");
            return ExitCode::SUCCESS;
        }
        Some("serve") if args.next().is_some_and(|s| s == "--help" || s == "-h") => {
            println!("用法：mathbank serve <绝对隔离库目录> [--port <1..65535>]\n默认关闭；手动启动才提供本机网页，仅监听回环地址。");
            return ExitCode::SUCCESS;
        }
        Some("search") => {
            let first = args.next();
            let (root, options) = match first {
                Some(first) if first.to_str().is_some_and(|s| s.starts_with('-')) => {
                    (None, std::iter::once(first).chain(args).collect::<Vec<_>>())
                }
                Some(first) => (Some(PathBuf::from(first)), args.collect()),
                None => (None, Vec::new()),
            };
            match options
                .into_iter()
                .map(|s| s.into_string())
                .collect::<Result<Vec<_>, _>>()
            {
                Ok(options) => return reader::legacy::run(root.as_deref(), options),
                Err(_) => {
                    eprintln!("Error: 参数不是有效的 Unicode 文本");
                    return ExitCode::from(2);
                }
            }
        }
        _ => (),
    }
    match run() {
        Ok(()) => ExitCode::SUCCESS,
        Err(reason) => {
            let _ = Event::Failed { reason }.write(io::stderr());
            ExitCode::from(if reason == Error::Busy { 3 } else { 2 })
        }
    }
}
