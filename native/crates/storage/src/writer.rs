//! One writer per isolated lab. The connection must close before the OS lock.
use crate::{platform, schema, RuntimeLock};
use mathbank_core::paths::Project;
use rusqlite::{Connection, OpenFlags, Transaction, TransactionBehavior};
use std::{fs, sync::Mutex, time::Duration};

pub struct Writer {
    connection: Mutex<Connection>,
    _lock: RuntimeLock,
}

#[derive(Debug, thiserror::Error)]
pub enum Failure {
    #[error("invalid isolated library")]
    Invalid,
    #[error("library is unavailable")]
    Lock(#[from] mathbank_core::Error),
    #[error("database operation failed")]
    Sql(#[from] rusqlite::Error),
}

impl Writer {
    pub fn open_lab(project: &Project) -> Result<Self, Failure> {
        let root = project.root();
        if !root
            .file_name()
            .and_then(|s| s.to_str())
            .is_some_and(|s| s.starts_with("p5-"))
            || !root
                .parent()
                .is_some_and(|p| p.ends_with(".system_generated/native-validation"))
            || fs::read_to_string(root.join(".mathbank-lab"))
                .as_deref()
                .ok()
                != Some("7522ac3aa20f3cfe58eec81697a5934f3568fe8a")
        {
            return Err(Failure::Invalid);
        }
        let lock = RuntimeLock::acquire(project)?;
        for suffix in ["", "-wal", "-shm", "-journal"] {
            let mut path = project.database().into_os_string();
            path.push(suffix);
            match fs::symlink_metadata(path) {
                Ok(m) if m.is_file() && !platform::linked(&m) => (),
                Err(e) if e.kind() == std::io::ErrorKind::NotFound => (),
                _ => return Err(Failure::Invalid),
            }
        }
        let mut db = Connection::open_with_flags(
            project.database(),
            OpenFlags::SQLITE_OPEN_READ_WRITE
                | OpenFlags::SQLITE_OPEN_CREATE
                | OpenFlags::SQLITE_OPEN_NOFOLLOW,
        )?;
        db.busy_timeout(Duration::from_secs(5))?;
        db.execute_batch("PRAGMA foreign_keys=ON; PRAGMA trusted_schema=OFF;")?;
        if db.query_row("SELECT count(*) FROM sqlite_schema", [], |r| {
            r.get::<_, i64>(0)
        })? == 0
            && db.pragma_query_value(None, "user_version", |r| r.get::<_, i64>(0))? == 0
        {
            let tx = db.transaction_with_behavior(TransactionBehavior::Immediate)?;
            tx.execute_batch(schema::DDL)?;
            tx.execute_batch("PRAGMA user_version=16")?;
            schema::audit(&tx)?;
            tx.commit()?;
        } else {
            schema::audit(&db)?;
        }
        if db.query_row("PRAGMA journal_mode=WAL", [], |r| r.get::<_, String>(0))? != "wal" {
            return Err(Failure::Invalid);
        }
        db.pragma_update(None, "synchronous", "FULL")?;
        Ok(Self {
            connection: Mutex::new(db),
            _lock: lock,
        })
    }

    pub fn write<T, E: From<Failure>>(
        &self,
        apply: impl FnOnce(&Transaction<'_>) -> Result<T, E>,
    ) -> Result<T, E> {
        let mut conn = self.connection.lock().map_err(|_| Failure::Invalid)?;
        let tx = conn
            .transaction_with_behavior(TransactionBehavior::Immediate)
            .map_err(Failure::from)?;
        let value = apply(&tx)?;
        tx.commit().map_err(Failure::from)?;
        Ok(value)
    }
}
