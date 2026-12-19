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
use mathbank_python_bridge::fixture_lock;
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
        "search" | "agent-search" | "get" | "assets" | "knowledge-points" | "capabilities"
    ) {
        let arguments = args
            .map(|value| value.into_string().map_err(|_| Error::Config))
            .collect::<Result<Vec<_>, _>>()?;
        return reader::dispatch(&root, command, arguments);
    }
    if command != "test-lock" || args.next().is_some() {
        return Err(Error::Config);
    }
    let lock = fixture_lock(&root)?;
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
fn main() -> ExitCode {
    match run() {
        Ok(()) => ExitCode::SUCCESS,
        Err(reason) => {
            let _ = Event::Failed { reason }.write(io::stderr());
            ExitCode::from(if reason == Error::Busy { 3 } else { 2 })
        }
    }
}
