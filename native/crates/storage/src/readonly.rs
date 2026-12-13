//! Read-only access to an existing MathBank schema 16 database.
//!
//! Opening this handle never creates, migrates, checkpoints, or otherwise
//! initializes the database. A deferred transaction is pinned to a real
//! SQLite read snapshot before the handle is returned.

use rusqlite::{Connection, OpenFlags};
use std::{collections::BTreeSet, path::Path, time::Duration};
use thiserror::Error;

pub const SUPPORTED_SCHEMA_VERSION: i64 = 16;
const BUSY_TIMEOUT: Duration = Duration::from_secs(5);

/// The schema required by the current MathBank 3.1.1 read path.
///
/// Additional tables and columns are tolerated, but none of these may be
/// synthesized at read time. These names are sourced from
/// `mathbank.db_migrations.REQUIRED_TABLES` and the schema 16 ORM models.
const REQUIRED_COLUMNS: &[(&str, &[&str])] = &[
    (
        "questions",
        &[
            "id",
            "display_order",
            "content",
            "question_type",
            "category_compulsory",
            "category_chapter",
            "category_knowledge",
            "difficulty",
            "source",
            "answer_markdown",
            "review",
            "association_group_id",
            "image_paths",
            "tikz_code",
            "tikz_reference_image_path",
            "content_tikz_assets",
            "answer_tikz_assets",
            "figure_align",
            "figure_align_custom",
            "figure_size",
            "image_layouts",
            "tags",
            "usage_count",
            "created_at",
        ],
    ),
    (
        "question_curriculums",
        &[
            "id",
            "question_id",
            "version_code",
            "compulsory",
            "chapter",
            "knowledge",
        ],
    ),
    (
        "question_sub_knowledge",
        &[
            "id",
            "curriculum_id",
            "compulsory",
            "chapter",
            "knowledge",
            "position",
        ],
    ),
    (
        "knowledge_points",
        &["code", "name", "original_name", "source", "aliases"],
    ),
    (
        "knowledge_point_curriculums",
        &[
            "id",
            "point_code",
            "version_code",
            "compulsory",
            "chapter",
            "knowledge",
            "reference_section",
            "level",
        ],
    ),
    (
        "question_knowledge_points",
        &[
            "id",
            "question_id",
            "point_code",
            "role",
            "status",
            "position",
            "scope",
            "evidence_source",
            "evidence",
            "reason",
            "origin",
        ],
    ),
    (
        "question_source_labels",
        &[
            "id",
            "question_id",
            "book_key",
            "label_key",
            "original_label",
        ],
    ),
    (
        "question_references",
        &[
            "id",
            "source_question_id",
            "target_question_id",
            "field",
            "start",
            "end",
            "text",
            "label_key",
            "book_key",
            "field_sha256",
            "prefix",
            "suffix",
            "resolution_state",
            "reason",
        ],
    ),
    (
        "question_fingerprints",
        &[
            "question_id",
            "fingerprint_version",
            "content_revision_hash",
            "exact_hash",
            "critical_math_hash",
            "answer_hash",
            "simhash_hex",
            "band0",
            "band1",
            "band2",
            "band3",
            "band4",
            "band5",
            "band6",
            "band7",
            "text_band0",
            "text_band1",
            "text_band2",
            "text_band3",
            "text_band4",
            "text_band5",
            "text_band6",
            "text_band7",
            "token_count",
            "choice_count",
            "figure_count",
            "visible_image_hashes",
            "tikz_hashes",
            "status",
            "updated_at",
        ],
    ),
    (
        "papers",
        &[
            "id",
            "title",
            "subtitle",
            "paper_type",
            "total_score",
            "metadata_json",
            "created_at",
        ],
    ),
    (
        "paper_questions",
        &["id", "paper_id", "question_id", "order_index", "score"],
    ),
    (
        "document_import_receipts",
        &[
            "id",
            "project_id",
            "card_id",
            "payload_sha256",
            "draft_revision",
            "question_id",
            "created_at",
        ],
    ),
    (
        "library_import_receipts",
        &["archive_sha256", "imported_at", "question_count"],
    ),
];

#[derive(Debug, Error, PartialEq, Eq)]
pub enum ReadOnlyError {
    #[error("database could not be opened read-only")]
    Open,
    #[error("database is busy")]
    Busy,
    #[error("database is invalid or unreadable")]
    InvalidDatabase,
    #[error("database schema version {actual} is unsupported; expected {expected}")]
    UnsupportedSchema { expected: i64, actual: i64 },
    #[error("database is missing required table {0}")]
    MissingTable(&'static str),
    #[error("database table {table} is missing required column {column}")]
    MissingColumn {
        table: &'static str,
        column: &'static str,
    },
    #[error("read-only database operation failed")]
    Query,
}

fn map_error(error: rusqlite::Error) -> ReadOnlyError {
    use rusqlite::ErrorCode;
    match &error {
        rusqlite::Error::SqliteFailure(code, _)
            if matches!(
                code.code,
                ErrorCode::DatabaseBusy | ErrorCode::DatabaseLocked
            ) =>
        {
            ReadOnlyError::Busy
        }
        rusqlite::Error::SqliteFailure(code, _)
            if matches!(code.code, ErrorCode::CannotOpen | ErrorCode::NotADatabase) =>
        {
            ReadOnlyError::Open
        }
        rusqlite::Error::QueryReturnedNoRows
        | rusqlite::Error::InvalidQuery
        | rusqlite::Error::InvalidColumnName(_)
        | rusqlite::Error::InvalidColumnType(..)
        | rusqlite::Error::FromSqlConversionFailure(..) => ReadOnlyError::InvalidDatabase,
        _ => ReadOnlyError::Query,
    }
}

/// A pinned, read-only SQLite snapshot.
///
/// The connection is intentionally exposed as an immutable reference only.
/// SQLite's `query_only` setting and `READ_ONLY` open flag provide independent
/// barriers against writes, even if a caller executes arbitrary SQL.
pub struct ReadOnlyDatabase {
    connection: Connection,
    schema_version: i64,
    tables: BTreeSet<String>,
    snapshot_open: bool,
}

/// Short alias for callers that prefer the crate's other `*Db` naming.
pub type ReadOnlyDb = ReadOnlyDatabase;

impl ReadOnlyDatabase {
    /// Opens an existing database without creating it or applying migrations.
    pub fn open(path: impl AsRef<Path>) -> Result<Self, ReadOnlyError> {
        let connection = Connection::open_with_flags(
            path,
            OpenFlags::SQLITE_OPEN_READ_ONLY | OpenFlags::SQLITE_OPEN_NO_MUTEX,
        )
        .map_err(map_error)?;

        connection.busy_timeout(BUSY_TIMEOUT).map_err(map_error)?;
        connection
            .execute_batch("PRAGMA foreign_keys=ON; PRAGMA query_only=ON;")
            .map_err(map_error)?;

        connection
            .execute_batch("BEGIN DEFERRED TRANSACTION;")
            .map_err(map_error)?;
        // This first catalog read pins the read snapshot. Subsequent queries
        // see the same committed state until this handle is dropped.
        let schema_version: i64 = connection
            .query_row("PRAGMA user_version", [], |row| row.get(0))
            .map_err(map_error)?;
        let mut tables = BTreeSet::new();
        {
            let mut statement = connection
                .prepare("SELECT name FROM sqlite_schema WHERE type='table' ORDER BY name")
                .map_err(map_error)?;
            let rows = statement
                .query_map([], |row| row.get::<_, String>(0))
                .map_err(map_error)?;
            for row in rows {
                tables.insert(row.map_err(map_error)?);
            }
        }

        let database = Self {
            connection,
            schema_version,
            tables,
            snapshot_open: true,
        };
        database.validate_schema()?;
        Ok(database)
    }

    fn validate_schema(&self) -> Result<(), ReadOnlyError> {
        if self.schema_version != SUPPORTED_SCHEMA_VERSION {
            return Err(ReadOnlyError::UnsupportedSchema {
                expected: SUPPORTED_SCHEMA_VERSION,
                actual: self.schema_version,
            });
        }

        for (table, _) in REQUIRED_COLUMNS {
            if !self.tables.contains(*table) {
                return Err(ReadOnlyError::MissingTable(table));
            }
        }
        for (table, columns) in REQUIRED_COLUMNS {
            let mut statement = self
                .connection
                .prepare(&format!("PRAGMA table_info(\"{table}\")"))
                .map_err(map_error)?;
            let present = statement
                .query_map([], |row| row.get::<_, String>(1))
                .map_err(map_error)?
                .collect::<Result<BTreeSet<_>, _>>()
                .map_err(map_error)?;
            for column in *columns {
                if !present.contains(*column) {
                    return Err(ReadOnlyError::MissingColumn { table, column });
                }
            }
        }
        crate::schema::structural(&self.connection).map_err(|_| ReadOnlyError::InvalidDatabase)
    }

    pub fn connection(&self) -> &Connection {
        &self.connection
    }

    pub fn schema_version(&self) -> i64 {
        self.schema_version
    }

    pub fn tables(&self) -> &BTreeSet<String> {
        &self.tables
    }

    /// Verifies the connection invariants without reading application data.
    pub fn is_read_only_snapshot(&self) -> Result<bool, ReadOnlyError> {
        let query_only: i64 = self
            .connection
            .query_row("PRAGMA query_only", [], |row| row.get(0))
            .map_err(map_error)?;
        let foreign_keys: i64 = self
            .connection
            .query_row("PRAGMA foreign_keys", [], |row| row.get(0))
            .map_err(map_error)?;
        Ok(query_only == 1
            && foreign_keys == 1
            && self.snapshot_open
            && !self.connection.is_autocommit())
    }
}

impl Drop for ReadOnlyDatabase {
    fn drop(&mut self) {
        if self.snapshot_open {
            let _ = self.connection.execute_batch("ROLLBACK;");
            self.snapshot_open = false;
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use rusqlite::params;
    use sha2::{Digest, Sha256};
    use std::fs;
    use tempfile::tempdir;

    fn schema(connection: &Connection, version: i64) {
        connection.execute_batch(crate::schema::DDL).unwrap();
        connection
            .pragma_update(None, "user_version", version)
            .unwrap();
    }

    fn schema_missing_column(connection: &Connection) {
        for (table, columns) in REQUIRED_COLUMNS {
            let columns = columns
                .iter()
                .filter(|column| !(*table == "questions" && **column == "content"))
                .map(|column| format!("\"{column}\" TEXT"))
                .collect::<Vec<_>>()
                .join(",");
            connection
                .execute_batch(&format!("CREATE TABLE \"{table}\" ({columns});"))
                .unwrap();
        }
        connection
            .pragma_update(None, "user_version", SUPPORTED_SCHEMA_VERSION)
            .unwrap();
    }

    fn hash(path: &Path) -> String {
        format!("{:x}", Sha256::digest(fs::read(path).unwrap()))
    }

    #[test]
    fn schema_16_is_opened_as_a_pinned_query_only_snapshot() {
        let dir = tempdir().unwrap();
        let path = dir.path().join("synthetic.db");
        {
            let writer = Connection::open(&path).unwrap();
            schema(&writer, 16);
            writer
                .execute_batch(
                    "CREATE TABLE fixture(value INTEGER); INSERT INTO fixture VALUES(1);",
                )
                .unwrap();
        }
        let before = hash(&path);
        {
            let reader = ReadOnlyDatabase::open(&path).unwrap();
            assert_eq!(reader.schema_version(), 16);
            assert_eq!(reader.tables().len(), REQUIRED_COLUMNS.len() + 1);
            assert!(reader.is_read_only_snapshot().unwrap());
            assert_eq!(
                reader
                    .connection()
                    .query_row("SELECT value FROM fixture", [], |r| r.get::<_, i64>(0))
                    .unwrap(),
                1
            );
            assert!(reader
                .connection()
                .execute("UPDATE fixture SET value=2", [])
                .is_err());
            assert!(reader
                .connection()
                .execute("CREATE TABLE blocked(id INTEGER)", [])
                .is_err());
        }
        assert_eq!(hash(&path), before);
    }

    #[test]
    fn refuses_a_uniqueness_change_even_with_all_columns_present() {
        let dir = tempdir().unwrap();
        let path = dir.path().join("index.db");
        let c = Connection::open(&path).unwrap();
        schema(&c, 16);
        c.execute_batch("DROP INDEX idx_question_fingerprints_exact;
            CREATE UNIQUE INDEX idx_question_fingerprints_exact ON question_fingerprints(fingerprint_version,exact_hash)").unwrap();
        drop(c);
        let before = hash(&path);
        assert_eq!(
            ReadOnlyDatabase::open(&path).err(),
            Some(ReadOnlyError::InvalidDatabase)
        );
        assert_eq!(before, hash(&path));
    }

    #[test]
    fn rejects_incompatible_schema_without_mutating_it() {
        let dir = tempdir().unwrap();
        let path = dir.path().join("old-schema.db");
        {
            let writer = Connection::open(&path).unwrap();
            schema(&writer, 15);
        }
        let before = hash(&path);
        assert_eq!(
            ReadOnlyDatabase::open(&path).err().unwrap(),
            ReadOnlyError::UnsupportedSchema {
                expected: 16,
                actual: 15
            }
        );
        assert_eq!(hash(&path), before);
    }

    #[test]
    fn reports_missing_schema_objects_and_never_creates_a_database() {
        let dir = tempdir().unwrap();
        let path = dir.path().join("missing-table.db");
        {
            let writer = Connection::open(&path).unwrap();
            writer
                .execute_batch("CREATE TABLE questions(id INTEGER); PRAGMA user_version=16;")
                .unwrap();
        }
        assert_eq!(
            ReadOnlyDatabase::open(&path).err().unwrap(),
            ReadOnlyError::MissingTable("question_curriculums")
        );
        let missing_column = dir.path().join("missing-column.db");
        {
            let writer = Connection::open(&missing_column).unwrap();
            schema_missing_column(&writer);
        }
        assert_eq!(
            ReadOnlyDatabase::open(&missing_column).err().unwrap(),
            ReadOnlyError::MissingColumn {
                table: "questions",
                column: "content"
            }
        );
        let absent = dir.path().join("absent.db");
        assert!(matches!(
            ReadOnlyDatabase::open(&absent),
            Err(ReadOnlyError::Open)
        ));
        assert!(!absent.exists());
    }

    #[test]
    fn reads_keep_a_single_snapshot_while_another_connection_commits() {
        let dir = tempdir().unwrap();
        let path = dir.path().join("wal.db");
        {
            let writer = Connection::open(&path).unwrap();
            writer.execute_batch("PRAGMA journal_mode=WAL;").unwrap();
            schema(&writer, 16);
            writer
                .execute_batch(
                    "CREATE TABLE fixture(value INTEGER); INSERT INTO fixture VALUES(1);",
                )
                .unwrap();
        }
        let reader = ReadOnlyDatabase::open(&path).unwrap();
        let writer = Connection::open(&path).unwrap();
        writer.busy_timeout(Duration::from_secs(2)).unwrap();
        writer
            .execute("UPDATE fixture SET value=?1", params![2])
            .unwrap();
        assert_eq!(
            reader
                .connection()
                .query_row("SELECT value FROM fixture", [], |r| r.get::<_, i64>(0))
                .unwrap(),
            1
        );
        assert_eq!(
            writer
                .query_row("SELECT value FROM fixture", [], |r| r.get::<_, i64>(0))
                .unwrap(),
            2
        );
    }
}
