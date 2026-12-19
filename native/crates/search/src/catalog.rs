//! Read-only knowledge-point catalogue queries matching AgentReader semantics.
use rusqlite::{types::Value, Connection};
use serde_json::{Map, Value as Json};
use std::sync::OnceLock;

pub(crate) fn canonical_code(code: &str) -> String {
    #[derive(serde::Deserialize)]
    struct Catalog {
        source_code_aliases: std::collections::HashMap<String, String>,
    }
    static CATALOG: OnceLock<Catalog> = OnceLock::new();
    let aliases = &CATALOG
        .get_or_init(|| {
            serde_json::from_str(include_str!(
                "../../../../mathbank/resources/knowledge_points.json"
            ))
            .expect("shipped knowledge point aliases")
        })
        .source_code_aliases;
    aliases.get(code).cloned().unwrap_or_else(|| code.into())
}

fn invalid(message: &str) -> rusqlite::Error {
    rusqlite::Error::InvalidParameterName(message.into())
}

fn like(value: &str) -> String {
    format!(
        "%{}%",
        value
            .replace('\\', "\\\\")
            .replace('%', "\\%")
            .replace('_', "\\_")
    )
}

fn valid_text(value: &str, name: &str, max: usize) -> rusqlite::Result<String> {
    if value.chars().count() > max || value.contains('\0') {
        return Err(invalid(&format!(
            "{name} must be text with no more than {max} characters"
        )));
    }
    Ok(value.trim().to_owned())
}

fn row_value(row: &rusqlite::Row<'_>, index: usize) -> rusqlite::Result<Json> {
    Ok(match row.get_ref(index)? {
        rusqlite::types::ValueRef::Null => Json::Null,
        rusqlite::types::ValueRef::Integer(value) => Json::from(value),
        rusqlite::types::ValueRef::Real(value) => serde_json::Number::from_f64(value)
            .map(Json::Number)
            .unwrap_or(Json::Null),
        rusqlite::types::ValueRef::Text(value) => {
            Json::String(String::from_utf8_lossy(value).into_owned())
        }
        rusqlite::types::ValueRef::Blob(value) => {
            Json::Array(value.iter().map(|byte| Json::from(*byte)).collect())
        }
    })
}

/// Searches and pages the independent knowledge-point directory.
///
/// `version_code` is supplied by a trusted caller after applying the same
/// curriculum normalization as the desktop/CLI configuration. If any
/// curriculum path is provided, mappings are scoped to that version.
#[allow(clippy::too_many_arguments)]
pub fn knowledge_points(
    conn: &Connection,
    query: &str,
    version_code: &str,
    compulsory: &str,
    chapter: &str,
    knowledge: &str,
    limit: u32,
    offset: u64,
) -> rusqlite::Result<Json> {
    directory(
        conn,
        query,
        version_code,
        compulsory,
        chapter,
        knowledge,
        limit,
        offset,
        None,
    )
}

/// The web editor also matches child sections of a selected hierarchy node.
/// Agent clients retain their exact section filter and smaller page limit.
#[allow(clippy::too_many_arguments)]
pub fn directory(
    conn: &Connection,
    query: &str,
    version_code: &str,
    compulsory: &str,
    chapter: &str,
    knowledge: &str,
    limit: u32,
    offset: u64,
    hierarchy: Option<&Json>,
) -> rusqlite::Result<Json> {
    let query = valid_text(query, "knowledge point query", 200)?;
    let version = valid_text(version_code, "version_code", 100)?;
    let compulsory = valid_text(compulsory, "compulsory", 100)?;
    let chapter = valid_text(chapter, "chapter", 100)?;
    let knowledge = valid_text(knowledge, "knowledge", 100)?;
    let bound = if hierarchy.is_some() { 1000 } else { 100 };
    if !(1..=bound).contains(&limit) || offset > i64::MAX as u64 {
        return Err(invalid("invalid knowledge point page"));
    }

    if conn
        .prepare("SELECT code,name,original_name,source,aliases FROM knowledge_points LIMIT 0")
        .is_err()
    {
        return Err(invalid(
            "knowledge point catalogue is unavailable in this database",
        ));
    }

    let mut clauses = Vec::<String>::new();
    let mut parameters = Vec::<Value>::new();
    if !query.is_empty() {
        if let Some(code) = query.strip_prefix('#') {
            clauses.push("k.code=?".into());
            parameters.push(Value::Text(canonical_code(code.trim())));
        } else {
            clauses.push(
                "(k.code LIKE ? ESCAPE '\\' OR k.name LIKE ? ESCAPE '\\' \
                 OR k.original_name LIKE ? ESCAPE '\\' OR k.aliases LIKE ? ESCAPE '\\')"
                    .into(),
            );
            let pattern = like(&query);
            parameters.extend((0..4).map(|_| Value::Text(pattern.clone())));
        }
    }

    let path_filters = [
        ("compulsory", compulsory),
        ("chapter", chapter),
        ("knowledge", knowledge),
    ]
    .into_iter()
    .filter(|(_, value)| !value.is_empty())
    .collect::<Vec<_>>();
    if !path_filters.is_empty() {
        if conn
            .prepare("SELECT point_code,version_code,compulsory,chapter,knowledge FROM knowledge_point_curriculums LIMIT 0")
            .is_err()
        {
            return Err(invalid(
                "knowledge point curriculum mappings are unavailable",
            ));
        }
        let mut path = vec![
            "p.point_code=k.code".to_owned(),
            "p.version_code=?".to_owned(),
        ];
        parameters.push(Value::Text(version.clone()));
        for (field, value) in path_filters {
            let mut options = vec![format!("p.{field}=?")];
            parameters.push(Value::Text(value.clone()));
            if field == "knowledge" {
                for row in hierarchy.and_then(Json::as_array).into_iter().flatten() {
                    if row["ancestors"]
                        .as_array()
                        .is_some_and(|a| a.iter().any(|v| v == &value))
                    {
                        options.push("(p.compulsory=? AND p.chapter=? AND p.knowledge=?)".into());
                        for k in ["compulsory", "chapter", "knowledge"] {
                            parameters.push(Value::Text(
                                row[k]
                                    .as_str()
                                    .ok_or_else(|| invalid("invalid hierarchy"))?
                                    .to_owned(),
                            ));
                        }
                    }
                }
            }
            path.push(format!("({})", options.join(" OR ")));
        }
        clauses.push(format!(
            "EXISTS(SELECT 1 FROM knowledge_point_curriculums p WHERE {})",
            path.join(" AND ")
        ));
    }
    let where_sql = if clauses.is_empty() {
        "1=1".to_owned()
    } else {
        clauses.join(" AND ")
    };
    let total: u64 = conn.query_row(
        &format!("SELECT COUNT(*) FROM knowledge_points k WHERE {where_sql}"),
        rusqlite::params_from_iter(parameters.iter()),
        |row| row.get::<_, i64>(0).map(|count| count as u64),
    )?;

    let mut statement = conn.prepare(&format!(
        "SELECT k.code,k.name,k.original_name,k.source,k.aliases FROM knowledge_points k \
         WHERE {where_sql} ORDER BY k.name,k.code LIMIT ? OFFSET ?"
    ))?;
    let mut page_parameters = parameters.clone();
    page_parameters.push(Value::Integer(i64::from(limit)));
    page_parameters.push(Value::Integer(offset as i64));
    let rows = statement.query_map(rusqlite::params_from_iter(page_parameters.iter()), |row| {
        let mut item = Map::new();
        for (index, key) in ["code", "name", "original_name", "source", "aliases"]
            .iter()
            .enumerate()
        {
            item.insert((*key).into(), row_value(row, index)?);
        }
        Ok(Json::Object(item))
    })?;
    let mut items = Vec::new();
    for row in rows {
        let mut item = row?;
        if let Json::Object(object) = &mut item {
            let aliases = match object.remove("aliases") {
                Some(Json::String(raw)) => {
                    serde_json::from_str::<Json>(&raw).unwrap_or_else(|_| Json::Array(Vec::new()))
                }
                Some(Json::Null) | None => Json::Array(Vec::new()),
                Some(value) => value,
            };
            object.insert("aliases".into(), aliases);
            let code = object
                .get("code")
                .and_then(Json::as_str)
                .unwrap_or("")
                .to_owned();
            object.insert("curriculum_paths".into(), curriculum_paths(conn, &code)?);
        }
        items.push(item);
    }

    let next_offset = if offset.saturating_add(u64::from(limit)) < total {
        Some(offset + u64::from(limit))
    } else {
        None
    };
    let truncated = offset.saturating_add(items.len() as u64) < total;
    Ok(serde_json::json!({
        "items": items,
        "total": total,
        "limit": limit,
        "offset": offset,
        "next_offset": next_offset,
        "truncated": truncated,
        "version_code": version
    }))
}

pub fn curriculum_paths(conn: &Connection, code: &str) -> rusqlite::Result<Json> {
    if conn
        .prepare("SELECT version_code,compulsory,chapter,knowledge,reference_section,level FROM knowledge_point_curriculums LIMIT 0")
        .is_err()
    {
        return Ok(Json::Array(Vec::new()));
    }
    let mut statement = conn.prepare(
        "SELECT version_code,compulsory,chapter,knowledge,reference_section,level \
         FROM knowledge_point_curriculums WHERE point_code=? ORDER BY id",
    )?;
    let rows = statement.query_map([code], |row| {
        let mut item = Map::new();
        for (index, key) in [
            "version_code",
            "compulsory",
            "chapter",
            "knowledge",
            "reference_section",
            "level",
        ]
        .iter()
        .enumerate()
        {
            item.insert((*key).into(), row_value(row, index)?);
        }
        Ok(Json::Object(item))
    })?;
    rows.collect::<Result<Vec<_>, _>>().map(Json::Array)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn db() -> Connection {
        let conn = Connection::open_in_memory().unwrap();
        conn.execute_batch(
            "CREATE TABLE knowledge_points(
                code TEXT PRIMARY KEY,name TEXT NOT NULL,original_name TEXT,
                source TEXT,aliases TEXT);
             CREATE TABLE knowledge_point_curriculums(
                id INTEGER PRIMARY KEY,point_code TEXT,version_code TEXT,
                compulsory TEXT,chapter TEXT,knowledge TEXT,
                reference_section TEXT,level INTEGER);
             INSERT INTO knowledge_points VALUES
                ('func_1','函数','函数关系','教材','[\"映射\",\"f%_\\\\\"]'),
                ('seq2','数列','数列','教材','broken'),
                ('geom','解析几何','几何','题库',NULL);
             INSERT INTO knowledge_point_curriculums VALUES
                (1,'func_1','A','必修','第一章','函数','1.1',1),
                (2,'func_1','B','选修','第二章','映射','2.1',2),
                (3,'seq2','A','必修','第二章','数列','2.3',1);",
        )
        .unwrap();
        conn
    }

    #[test]
    fn literal_search_and_exact_code_lookup_escape_like_tokens() {
        let conn = db();
        let result = knowledge_points(&conn, r"f%_\", "A", "", "", "", 20, 0).unwrap();
        assert_eq!(result["total"], 1);
        assert_eq!(result["items"][0]["code"], "func_1");
        assert_eq!(
            result["items"][0]["aliases"],
            serde_json::json!(["映射", r"f%_\"])
        );

        let result = knowledge_points(&conn, "#func_1", "A", "", "", "", 20, 0).unwrap();
        assert_eq!(result["items"][0]["code"], "func_1");
    }

    #[test]
    fn curriculum_paths_are_filtered_by_version_and_ordered_by_id() {
        let conn = db();
        let result = knowledge_points(&conn, "函数", "B", "选修", "第二章", "映射", 1, 0).unwrap();
        assert_eq!(result["total"], 1);
        assert_eq!(
            result["items"][0]["curriculum_paths"][0]["version_code"],
            "A"
        );
        assert_eq!(result["next_offset"], Json::Null);
    }

    #[test]
    fn pagination_and_query_bounds_are_explicit() {
        let conn = db();
        let page = knowledge_points(&conn, "", "A", "", "", "", 1, 1).unwrap();
        assert_eq!(page["limit"], 1);
        assert_eq!(page["offset"], 1);
        assert_eq!(page["truncated"], true);
        assert_eq!(page["next_offset"], 2);
        assert!(knowledge_points(&conn, "", "A", "", "", "", 0, 0).is_err());
        assert!(knowledge_points(&conn, &"x".repeat(201), "A", "", "", "", 20, 0).is_err());
    }
}
