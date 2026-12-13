//! Structural checks are separate from the offline, linear-time data audit.
use rusqlite::{Connection, Result};
use std::{
    collections::{BTreeMap, BTreeSet},
    sync::LazyLock,
};

pub const DDL: &str = include_str!("schema16.sql");

#[derive(Debug, PartialEq, Eq, PartialOrd, Ord)]
struct Index {
    name: String,
    unique: bool,
    keys: String,
}
#[derive(Debug)]
struct Table {
    columns: BTreeMap<String, (String, bool, Option<String>, i64)>,
    indexes: BTreeSet<Index>,
    foreign: BTreeSet<(String, String, String, String)>,
    sql: String,
}

fn inspect(c: &Connection, table: &str) -> Result<Table> {
    let mut stmt =
        c.prepare("SELECT name,type,\"notnull\",dflt_value,pk FROM pragma_table_info(?)")?;
    let columns = stmt
        .query_map([table], |r| {
            Ok((r.get(0)?, (r.get(1)?, r.get(2)?, r.get(3)?, r.get(4)?)))
        })?
        .collect::<Result<_>>()?;
    let mut stmt=c.prepare("SELECT i.name,i.\"unique\",group_concat(coalesce(k.name,'?'),',' ORDER BY k.seqno)
        FROM pragma_index_list(?) i JOIN pragma_index_info(i.name) k WHERE NOT i.partial GROUP BY i.name")?;
    let indexes = stmt
        .query_map([table], |r| {
            Ok(Index {
                name: r.get(0)?,
                unique: r.get(1)?,
                keys: r.get(2)?,
            })
        })?
        .collect::<Result<_>>()?;
    let mut stmt =
        c.prepare("SELECT \"from\",\"table\",\"to\",on_delete FROM pragma_foreign_key_list(?)")?;
    let foreign = stmt
        .query_map([table], |r| {
            Ok((r.get(0)?, r.get(1)?, r.get(2)?, r.get(3)?))
        })?
        .collect::<Result<_>>()?;
    let sql = c.query_row(
        "SELECT sql FROM sqlite_schema WHERE type='table' AND name=?",
        [table],
        |r| r.get(0),
    )?;
    Ok(Table {
        columns,
        indexes,
        foreign,
        sql,
    })
}

static CONTRACT: LazyLock<BTreeMap<String, Table>> = LazyLock::new(|| {
    let db = Connection::open_in_memory().expect("schema reference");
    db.execute_batch(DDL).expect("bundled schema");
    let mut stmt = db
        .prepare("SELECT name FROM sqlite_schema WHERE type='table'")
        .unwrap();
    let names = stmt.query_map([], |r| r.get::<_, String>(0)).unwrap();
    names
        .map(|n| {
            let n = n.unwrap();
            let table = inspect(&db, &n).expect("bundled table");
            (n, table)
        })
        .collect()
});

pub(crate) fn require(condition: bool) -> Result<()> {
    if condition {
        Ok(())
    } else {
        Err(rusqlite::Error::InvalidQuery)
    }
}

fn check_table(c: &Connection, name: &str, expected: &Table, version: i64) -> Result<()> {
    let actual = inspect(c, name)?;
    let fingerprints = name == "question_fingerprints";
    let old = fingerprints && matches!(version, 6 | 7);
    let core = matches!(
        name,
        "questions" | "question_curriculums" | "papers" | "paper_questions"
    );
    if !core {
        require(actual.columns.len() == expected.columns.len() - if old { 8 } else { 0 })?;
    }
    for (key, (_, required, _, pk)) in &expected.columns {
        if old && key.starts_with("text_band") {
            continue;
        }
        let (ty, not_null, default, position) = actual
            .columns
            .get(key)
            .ok_or(rusqlite::Error::InvalidQuery)?;
        require(position == pk && (!required || *not_null || key == "id"))?;
        let default = default.as_deref().unwrap_or("").trim_matches(['\'', '"']);
        match (name, key.as_str()) {
            ("questions", "display_order") => {
                require(ty.eq_ignore_ascii_case("INTEGER") && !not_null)?
            }
            ("questions", "figure_size") => require(default == "auto")?,
            ("questions", "figure_align_custom") | ("question_sub_knowledge", "position") => {
                require(default == "0")?
            }
            ("question_references", "target_question_id")
            | ("document_import_receipts", "question_id") => require(!not_null)?,
            _ => (),
        }
    }
    require(expected.foreign.is_subset(&actual.foreign))?;
    let compact = |s: &str| {
        s.chars()
            .filter(|ch| !ch.is_ascii_whitespace())
            .collect::<String>()
    };
    let actual_ddl = compact(&actual.sql);
    for constraint in expected.sql.lines().filter_map(|line| {
        line.split_once("CHECK ")
            .map(|(_, check)| check.trim_end_matches(','))
    }) {
        require(actual_ddl.contains(&format!("CHECK{}", compact(constraint))))?;
    }
    for idx in &expected.indexes {
        if old && idx.name.starts_with("idx_question_fingerprints_text_band") {
            continue;
        }
        if core && !idx.unique && idx.name != "idx_questions_display_order" {
            continue;
        }
        let keys = if version == 6 && fingerprints {
            idx.keys.trim_end_matches(",token_count")
        } else {
            &idx.keys
        };
        let named = idx.name.starts_with("idx_question_fingerprints_")
            || idx.name == "idx_questions_display_order";
        require(actual.indexes.iter().any(|other| {
            (!named || idx.name == other.name) && idx.unique == other.unique && keys == other.keys
        }))?;
    }
    if fingerprints {
        let count:i64=c.query_row("SELECT count(*) FROM pragma_index_list('question_fingerprints') WHERE name GLOB 'idx_question_fingerprints_*'",[],|r|r.get(0))?;
        require(count == if old { 9 } else { 17 })?;
    }
    Ok(())
}

pub(crate) fn check_old_fingerprints(c: &Connection, version: i64) -> Result<()> {
    check_table(
        c,
        "question_fingerprints",
        &CONTRACT["question_fingerprints"],
        version,
    )
}

pub fn structural(c: &Connection) -> Result<()> {
    require(c.pragma_query_value(None, "user_version", |r| r.get::<_, i64>(0))? == 16)?;
    for (name, expected) in CONTRACT.iter() {
        check_table(c, name, expected, 16)?;
    }
    Ok(())
}

pub fn audit(c: &Connection) -> Result<()> {
    use unicode_normalization::UnicodeNormalization;
    structural(c)?;
    require(c.query_row("PRAGMA integrity_check", [], |r| r.get::<_, String>(0))? == "ok")?;
    for sql in [
        "PRAGMA foreign_key_check",
        "SELECT 1 FROM questions WHERE (display_order IS NOT NULL AND
         (typeof(display_order)<>'integer' OR display_order<=0)) OR figure_align_custom NOT IN (0,1)
         OR figure_size NOT IN ('auto','small','medium','large') LIMIT 1",
        "SELECT 1 FROM question_sub_knowledge WHERE position<0 OR typeof(position)<>'integer' LIMIT 1",
        "SELECT 1 FROM knowledge_points WHERE trim(code)='' OR trim(name)='' OR trim(original_name)=''
         OR trim(source)='' OR json_type(aliases)<>'array' OR EXISTS
         (SELECT 1 FROM json_each(aliases) WHERE type<>'text' OR trim(value)='') LIMIT 1",
        "SELECT 1 FROM knowledge_point_curriculums WHERE (level='chapter')<>(knowledge='') LIMIT 1",
        "SELECT 1 FROM question_knowledge_points WHERE typeof(position)<>'integer' OR NOT json_valid(scope)
         OR NOT json_valid(evidence_source) OR NOT json_valid(evidence) OR NOT json_valid(reason)
         OR NOT json_valid(origin) LIMIT 1",
        "SELECT 1 FROM question_references WHERE typeof(start)<>'integer' OR typeof(end)<>'integer'
         OR length(text)<>end-start OR length(field_sha256)<>64 OR field_sha256 GLOB '*[^0-9a-f]*'
         OR length(prefix)>24 OR length(suffix)>24 LIMIT 1",
        "SELECT 1 FROM question_source_labels WHERE length(original_label) NOT BETWEEN 1 AND 200
         OR book_key='' OR label_key='' LIMIT 1",
    ] {require(c.prepare(sql)?.query([])?.next()?.is_none())?;}
    let mut sub = c.prepare("SELECT compulsory,chapter,knowledge FROM question_sub_knowledge")?;
    let mut rows = sub.query([])?;
    while let Some(row) = rows.next()? {
        for i in 0..3 {
            let label = row.get::<_, String>(i)?;
            require(
                (1..=100).contains(&label.trim().chars().count())
                    && !label.trim().chars().any(char::is_control),
            )?;
        }
    }
    let mut keys=c.prepare("SELECT book_key,label_key FROM question_source_labels UNION ALL SELECT book_key,label_key FROM question_references")?;
    let mut rows = keys.query([])?;
    while let Some(row) = rows.next()? {
        let book: String = row.get(0)?;
        let label: String = row.get(1)?;
        require(
            book.chars().count() <= 200
                && book
                    .nfkc()
                    .collect::<String>()
                    .split_whitespace()
                    .collect::<Vec<_>>()
                    .join(" ")
                    == book,
        )?;
        if label.is_empty() {
            continue;
        }
        let digits = label
            .strip_prefix("例")
            .or_else(|| label.strip_prefix("变式"))
            .unwrap_or("");
        require(
            label.chars().count() <= 100
                && digits.contains('.')
                && digits.split('.').all(|s| {
                    !s.is_empty()
                        && s.bytes().all(|b| b.is_ascii_digit())
                        && (s == "0" || !s.starts_with('0'))
                }),
        )?;
    }
    Ok(())
}
