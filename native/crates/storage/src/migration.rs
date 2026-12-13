//! P3 never upgrades the input. Publish a new workspace only after the
//! independent pre-upgrade backup and the migrated copy have both passed.
use crate::{
    schema::{self, require},
    RuntimeLock,
};
use mathbank_core::{paths::Project, Error};
use rusqlite::{
    backup::{Backup, StepResult},
    Connection, OpenFlags, Result, TransactionBehavior,
};
use sha2::{Digest, Sha256};
use std::{
    collections::BTreeSet,
    fs::{self, File},
    io::{self, Write},
    path::Path,
    time::Duration,
};

fn names(c: &Connection, sql: &str) -> Result<BTreeSet<String>> {
    let mut stmt = c.prepare(sql)?;
    let rows = stmt.query_map([], |r| r.get(0))?;
    rows.collect()
}

fn preflight(c: &Connection) -> Result<i64> {
    let version = c.pragma_query_value(None, "user_version", |r| r.get::<_, i64>(0))?;
    require((0..=16).contains(&version))?;
    let tables = names(c, "SELECT name FROM sqlite_schema WHERE type='table'")?;
    require(tables.contains("questions"))?;
    let complete = ["papers", "paper_questions", "question_curriculums"]
        .iter()
        .all(|t| tables.contains(*t));
    require(
        complete
            || (version == 0 && !tables.contains("papers") && !tables.contains("paper_questions")),
    )?;
    let columns = names(c, "SELECT name FROM pragma_table_info('questions')")?;
    for (minimum,fields) in [
        (0,"id content question_type category_compulsory category_chapter category_knowledge difficulty source answer_markdown image_paths created_at"),
        (3,"answer_tikz_assets"),(4,"tikz_reference_image_path"),(5,"content_tikz_assets"),
        (9,"figure_size figure_align_custom"),(10,"image_layouts")
    ] {
        if version>=minimum {require(fields.split_whitespace().all(|f|columns.contains(f)))?;}
    }
    if matches!(version, 6 | 7) {
        schema::check_old_fingerprints(c, version)?;
    }
    if version >= 8 {
        require(tables.contains("question_fingerprints"))?;
    }
    if version == 16 {
        schema::structural(c)?;
    }
    Ok(version)
}

fn legacy_relations(c: &Connection) -> Result<()> {
    // Keep the newest row for a repeated slot, discard dangling references,
    // and recompute paper totals exactly as the original v0/v1 migration.
    for (table,select) in [
        ("question_curriculums","SELECT id,question_id,version_code,compulsory,chapter,knowledge
          FROM question_curriculums WHERE id IN (SELECT max(id) FROM question_curriculums GROUP BY question_id,version_code)
          AND question_id IN (SELECT id FROM questions)"),
        ("paper_questions","SELECT id,paper_id,question_id,coalesce(order_index,0),max(0,coalesce(score,0))
          FROM paper_questions WHERE id IN (SELECT max(id) FROM paper_questions GROUP BY paper_id,coalesce(order_index,0))
          AND question_id IN (SELECT id FROM questions) AND paper_id IN (SELECT id FROM papers)")
    ] {
        let statement = schema::DDL.split(';').map(str::trim).find(|s|s.starts_with(&format!("CREATE TABLE {table} ("))).unwrap();
        let ddl=statement.replacen(table,&format!("{table}__new"),1);
        c.execute_batch(&format!("{ddl}; INSERT INTO {table}__new {select};
            DROP TABLE {table}; ALTER TABLE {table}__new RENAME TO {table};"))?;
    }
    c.execute_batch("UPDATE papers SET total_score=coalesce((SELECT sum(score) FROM paper_questions WHERE paper_id=papers.id),0)")
}

fn upgrade(c: &mut Connection, version: i64) -> Result<()> {
    c.busy_timeout(Duration::from_secs(5))?;
    c.pragma_update(None, "foreign_keys", version >= 2)?;
    let tx = c.transaction_with_behavior(TransactionBehavior::Immediate)?;
    require(preflight(&tx)? == version)?;
    if version < 16 {
        let columns = names(&tx, "SELECT name FROM pragma_table_info('questions')")?;
        for (key, ddl) in [
            ("review", "TEXT DEFAULT ''"),
            ("association_group_id", "VARCHAR(100) DEFAULT ''"),
            ("tikz_code", "TEXT DEFAULT ''"),
            ("figure_align", "VARCHAR(50) DEFAULT 'right'"),
            ("tags", "TEXT DEFAULT ''"),
            ("usage_count", "INTEGER DEFAULT 0"),
            ("content_tikz_assets", "TEXT DEFAULT '[]'"),
            ("answer_tikz_assets", "TEXT DEFAULT '[]'"),
            ("tikz_reference_image_path", "TEXT DEFAULT ''"),
            ("figure_size", "VARCHAR(20) NOT NULL DEFAULT 'auto'"),
            ("figure_align_custom", "INTEGER NOT NULL DEFAULT 0"),
            ("image_layouts", "TEXT NOT NULL DEFAULT '{}'"),
            (
                "display_order",
                "INTEGER CHECK(display_order IS NULL OR display_order > 0)",
            ),
        ] {
            if !columns.contains(key) {
                tx.execute_batch(&format!("ALTER TABLE questions ADD COLUMN {key} {ddl}"))?;
            }
        }
        for sql in schema::DDL
            .split(';')
            .map(str::trim)
            .filter(|s| s.starts_with("CREATE TABLE "))
        {
            tx.execute_batch(&sql.replacen("CREATE TABLE ", "CREATE TABLE IF NOT EXISTS ", 1))?;
        }
        tx.execute_batch("INSERT INTO question_curriculums (question_id,version_code,compulsory,chapter,knowledge)
            SELECT id,'A',category_compulsory,category_chapter,category_knowledge FROM questions
            WHERE NOT EXISTS(SELECT 1 FROM question_curriculums)")?;
        if version < 2 {
            legacy_relations(&tx)?;
        }
        if matches!(version, 6 | 7) {
            for n in 0..8 {
                if version == 6 {
                    tx.execute_batch(&format!("DROP INDEX idx_question_fingerprints_band{n}"))?;
                }
                tx.execute_batch(&format!("ALTER TABLE question_fingerprints ADD COLUMN text_band{n} VARCHAR(16) NOT NULL DEFAULT ''"))?;
            }
        }
        for sql in schema::DDL
            .split(';')
            .map(str::trim)
            .filter(|s| s.starts_with("CREATE INDEX "))
        {
            tx.execute_batch(&sql.replacen("CREATE INDEX ", "CREATE INDEX IF NOT EXISTS ", 1))?;
        }
        tx.execute_batch("CREATE INDEX IF NOT EXISTS idx_question_curriculums_lookup ON question_curriculums(version_code,compulsory,chapter,knowledge);
            CREATE INDEX IF NOT EXISTS idx_questions_tags ON questions(tags);
            PRAGMA user_version=16")?;
    }
    schema::audit(&tx)?;
    tx.commit()?;
    c.pragma_update(None, "foreign_keys", true)?;
    let mode = c.query_row("PRAGMA journal_mode=WAL", [], |r| r.get::<_, String>(0));
    if matches!(mode.as_deref(), Ok("wal")) {
        c.execute_batch("PRAGMA synchronous=NORMAL; PRAGMA wal_autocheckpoint=1000;")?;
    } else {
        require(
            c.query_row("PRAGMA journal_mode=DELETE", [], |r| r.get::<_, String>(0))? == "delete",
        )?;
        c.execute_batch("PRAGMA synchronous=FULL")?;
    }
    Ok(())
}

fn digest(path: &Path) -> io::Result<String> {
    let mut sha = Sha256::new();
    io::copy(&mut File::open(path)?, &mut sha)?;
    Ok(format!("{:x}", sha.finalize()))
}

pub fn snapshot(source: &Connection, path: &Path) -> Result<()> {
    let mut target = Connection::open_with_flags(path, OpenFlags::SQLITE_OPEN_READ_WRITE)?;
    {
        let backup = Backup::new(source, &mut target)?;
        loop {
            match backup.step(256)? {
                StepResult::Done => break,
                StepResult::More => continue,
                _ => return Err(rusqlite::Error::InvalidQuery),
            }
        }
    }
    require(
        target.query_row("PRAGMA journal_mode=DELETE", [], |r| r.get::<_, String>(0))? == "delete",
    )?;
    require(target.query_row("PRAGMA integrity_check", [], |r| r.get::<_, String>(0))? == "ok")?;
    target.close().map_err(|(_, e)| e)?;
    require(!path.with_extension("db-wal").exists() && !path.with_extension("db-shm").exists())
}

pub fn migrate_copy(project: &Project) -> std::result::Result<serde_json::Value, Error> {
    let _lock = RuntimeLock::acquire(project)?;
    let path = project.database();
    let meta = path.symlink_metadata()?;
    if !meta.is_file() || super::platform::linked(&meta) {
        return Err(Error::InvalidPath);
    }
    let invalid = |_: rusqlite::Error| Error::Database;
    let source =
        Connection::open_with_flags(path, OpenFlags::SQLITE_OPEN_READ_ONLY).map_err(invalid)?;
    source
        .busy_timeout(Duration::from_secs(5))
        .map_err(invalid)?;
    source
        .execute_batch("PRAGMA query_only=ON; BEGIN;")
        .map_err(invalid)?;
    let version = preflight(&source).map_err(invalid)?;
    let run = tempfile::Builder::new()
        .prefix("migration-")
        .tempdir_in(project.state())?;
    let snapshots = run.path().join("data_backup/schema_snapshots");
    fs::create_dir_all(&snapshots)?;
    let file = format!("math_question_bank.schema-v{version}-to-v16.db");
    let backup = snapshots.join(&file);
    File::create_new(&backup)?;
    snapshot(&source, &backup).map_err(invalid)?;
    drop(source);
    let checksum = digest(&backup)?;
    let mut receipt = File::create_new(backup.with_extension("db.sha256"))?;
    writeln!(receipt, "{checksum}  {file}")?;
    receipt.sync_all()?;
    drop(receipt);
    let work = run.keep();
    let staged = work.join("pending.db");
    fs::copy(&backup, &staged)?;
    if digest(&staged)? != checksum {
        return Err(Error::Database);
    }
    let mut db =
        Connection::open_with_flags(&staged, OpenFlags::SQLITE_OPEN_READ_WRITE).map_err(invalid)?;
    upgrade(&mut db, version).map_err(invalid)?;
    db.close().map_err(|_| Error::Database)?;
    if staged.with_extension("db-wal").exists()
        || staged.with_extension("db-shm").exists()
        || digest(&backup)? != checksum
    {
        return Err(Error::Database);
    }
    File::options().write(true).open(&staged)?.sync_all()?;
    fs::rename(staged, work.join("math_question_bank.db"))?;
    Ok(
        serde_json::json!({"from_version":version,"to_version":16,"backup_sha256":checksum,
          "workspace":work.file_name().and_then(|s|s.to_str()).ok_or(Error::InvalidPath)?}),
    )
}
