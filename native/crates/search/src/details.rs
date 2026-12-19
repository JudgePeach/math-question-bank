//! Read-only question lookup and AgentReader-compatible detail projection.
//!
//! Every query in this module is parameterized and requires the caller's
//! existing read-only connection. The module does not open files, restore
//! assets, initialize schema, or write to SQLite.
use indexmap::IndexMap;
use rusqlite::{Connection, Row};
use serde_json::{Map, Number, Value as Json};
use sha2::{Digest, Sha256};
use std::collections::{BTreeMap, HashMap, HashSet};

const AUDIT_FIELDS: &[&str] = &["scope", "evidence_source", "evidence", "reason", "origin"];

fn invalid(message: &str) -> rusqlite::Error {
    rusqlite::Error::InvalidParameterName(message.into())
}

fn hash(value: &str) -> String {
    format!("{:x}", Sha256::digest(value.as_bytes()))
}

fn row_json(row: &Row<'_>) -> rusqlite::Result<Json> {
    let mut result = Map::new();
    for index in 0..row.as_ref().column_count() {
        let name = row.as_ref().column_name(index)?.to_owned();
        let value = match row.get_ref(index)? {
            rusqlite::types::ValueRef::Null => Json::Null,
            rusqlite::types::ValueRef::Integer(value) => Json::Number(Number::from(value)),
            rusqlite::types::ValueRef::Real(value) => {
                Number::from_f64(value).map_or(Json::Null, Json::Number)
            }
            rusqlite::types::ValueRef::Text(value) => {
                Json::String(String::from_utf8_lossy(value).into_owned())
            }
            rusqlite::types::ValueRef::Blob(value) => {
                Json::Array(value.iter().map(|byte| Json::from(*byte)).collect())
            }
        };
        result.insert(name, value);
    }
    Ok(Json::Object(result))
}

fn json_or(value: Option<&Json>, fallback: Json) -> Json {
    match value {
        None | Some(Json::Null) => fallback,
        Some(Json::String(raw)) if raw.is_empty() => fallback,
        Some(Json::String(raw)) => serde_json::from_str(raw).unwrap_or(fallback),
        Some(value) => value.clone(),
    }
}

fn field_text<'a>(row: &'a Json, key: &str) -> &'a str {
    row.get(key).and_then(Json::as_str).unwrap_or("")
}

fn placeholders(count: usize) -> String {
    std::iter::repeat_n("?", count)
        .collect::<Vec<_>>()
        .join(",")
}

pub fn read_rows(conn: &Connection, ids: &[i64]) -> rusqlite::Result<Vec<Json>> {
    if ids.is_empty() || ids.len() > 100 || ids.iter().any(|id| *id < 1) {
        return Err(invalid("ids must contain 1..100 positive integers"));
    }
    let mut seen = HashSet::new();
    if ids.iter().any(|id| !seen.insert(*id)) {
        return Err(invalid("ids must not contain duplicates"));
    }
    let mut statement = conn.prepare(&format!(
        "SELECT * FROM questions WHERE id IN ({})",
        placeholders(ids.len())
    ))?;
    let rows = statement
        .query_map(rusqlite::params_from_iter(ids.iter()), row_json)?
        .collect::<Result<Vec<_>, _>>()?;
    let mut by_id = rows
        .into_iter()
        .map(|row| (row["id"].as_i64().unwrap_or_default(), row))
        .collect::<HashMap<_, _>>();
    Ok(ids.iter().filter_map(|id| by_id.remove(id)).collect())
}

pub fn sequence_map(conn: &Connection) -> rusqlite::Result<HashMap<i64, i64>> {
    let has_display_order = conn
        .prepare("SELECT display_order FROM questions LIMIT 0")
        .is_ok();
    let order = if has_display_order
        && !conn.query_row(
            "SELECT EXISTS(SELECT 1 FROM questions WHERE display_order IS NULL)",
            [],
            |r| r.get::<_, bool>(0),
        )? {
        "display_order,id"
    } else if has_display_order {
        "COALESCE(display_order,id),id"
    } else {
        "id"
    };
    let mut statement = conn.prepare(&format!("SELECT id FROM questions ORDER BY {order}"))?;
    let mut ids =
        HashMap::with_capacity(
            conn.query_row("SELECT count(*) FROM questions", [], |r| r.get::<_, i64>(0))? as usize,
        );
    let mut rows = statement.query([])?;
    while let Some(row) = rows.next()? {
        ids.insert(row.get(0)?, ids.len() as i64 + 1);
    }
    Ok(ids)
}

pub(crate) fn knowledge_points(
    conn: &Connection,
    ids: &[i64],
    evidence: bool,
) -> rusqlite::Result<HashMap<i64, Vec<Json>>> {
    let mut result: HashMap<i64, Vec<Json>> = HashMap::new();
    let has_tables = conn
        .prepare("SELECT r.question_id,k.code,k.name,r.role,r.status FROM question_knowledge_points r JOIN knowledge_points k ON k.code=r.point_code LIMIT 0")
        .is_ok();
    if !has_tables {
        return Ok(result);
    }
    let audit = if evidence {
        format!(
            ",{}",
            AUDIT_FIELDS
                .iter()
                .map(|field| format!("r.{field}"))
                .collect::<Vec<_>>()
                .join(",")
        )
    } else {
        String::new()
    };
    let mut statement = conn.prepare(&format!(
        "SELECT r.question_id,k.code,k.name,r.role,r.status{audit} \
         FROM question_knowledge_points r JOIN knowledge_points k ON k.code=r.point_code \
         WHERE r.question_id IN ({}) ORDER BY r.question_id,r.position,r.id",
        placeholders(ids.len())
    ))?;
    let rows = statement.query_map(rusqlite::params_from_iter(ids.iter()), |row| {
        let qid: i64 = row.get(0)?;
        let mut point = Map::new();
        for (index, key) in ["code", "name", "role", "status"].iter().enumerate() {
            point.insert((*key).into(), row_json_value(row, index + 1)?);
        }
        if evidence {
            for (index, key) in AUDIT_FIELDS.iter().enumerate() {
                let value = row_json_value(row, index + 5)?;
                point.insert((*key).into(), parse_json_value(value));
            }
        }
        Ok((qid, Json::Object(point)))
    })?;
    for row in rows {
        let (qid, point) = row?;
        result.entry(qid).or_default().push(point);
    }
    Ok(result)
}

fn row_json_value(row: &Row<'_>, index: usize) -> rusqlite::Result<Json> {
    Ok(match row.get_ref(index)? {
        rusqlite::types::ValueRef::Null => Json::Null,
        rusqlite::types::ValueRef::Integer(value) => Json::from(value),
        rusqlite::types::ValueRef::Real(value) => {
            Number::from_f64(value).map_or(Json::Null, Json::Number)
        }
        rusqlite::types::ValueRef::Text(value) => {
            Json::String(String::from_utf8_lossy(value).into_owned())
        }
        rusqlite::types::ValueRef::Blob(value) => {
            Json::Array(value.iter().map(|byte| Json::from(*byte)).collect())
        }
    })
}

fn parse_json_value(value: Json) -> Json {
    match value {
        Json::Null => Json::Null,
        Json::String(value) => serde_json::from_str(&value).unwrap_or(Json::String(value)),
        value => value,
    }
}

pub(crate) fn curriculum_mappings(
    conn: &Connection,
    ids: &[i64],
) -> rusqlite::Result<HashMap<i64, Vec<Json>>> {
    let mut result: HashMap<i64, Vec<Json>> = HashMap::new();
    let mut mapping_ids = HashMap::<i64, i64>::new();
    if conn
        .prepare("SELECT id,question_id,version_code,compulsory,chapter,knowledge FROM question_curriculums LIMIT 0")
        .is_err()
    {
        return Ok(result);
    }
    let mut statement = conn.prepare(&format!(
        "SELECT * FROM question_curriculums WHERE question_id IN ({}) ORDER BY question_id,version_code",
        placeholders(ids.len())
    ))?;
    for item in statement.query_map(rusqlite::params_from_iter(ids.iter()), row_json)? {
        let mut item = item?;
        let qid = item["question_id"].as_i64().unwrap_or_default();
        let mapping_id = item["id"].as_i64().unwrap_or_default();
        if let Json::Object(map) = &mut item {
            map.insert("sub_knowledge".into(), Json::Array(Vec::new()));
        }
        mapping_ids.insert(mapping_id, qid);
        result.entry(qid).or_default().push(item);
    }
    if mapping_ids.is_empty()
        || conn
            .prepare("SELECT id FROM question_sub_knowledge LIMIT 0")
            .is_err()
    {
        return Ok(result);
    }
    let mut statement = conn.prepare(&format!(
        "SELECT s.curriculum_id,s.compulsory,s.chapter,s.knowledge \
         FROM question_sub_knowledge s JOIN question_curriculums c ON c.id=s.curriculum_id \
         WHERE c.question_id IN ({}) ORDER BY s.curriculum_id,s.position,s.id",
        placeholders(ids.len())
    ))?;
    let children = statement.query_map(rusqlite::params_from_iter(ids.iter()), |row| {
        Ok((
            row.get::<_, i64>(0)?,
            Json::Object(Map::from_iter([
                ("compulsory".into(), row_json_value(row, 1)?),
                ("chapter".into(), row_json_value(row, 2)?),
                ("knowledge".into(), row_json_value(row, 3)?),
            ])),
        ))
    })?;
    for child in children {
        let (mapping_id, value) = child?;
        let Some(qid) = mapping_ids.get(&mapping_id) else {
            continue;
        };
        if let Some(mapping) = result.get_mut(qid).and_then(|items| {
            items
                .iter_mut()
                .find(|item| item["id"].as_i64() == Some(mapping_id))
        }) {
            mapping["sub_knowledge"]
                .as_array_mut()
                .expect("sub_knowledge array")
                .push(value);
        }
    }
    Ok(result)
}

pub(crate) fn source_labels(
    conn: &Connection,
    ids: &[i64],
) -> rusqlite::Result<HashMap<i64, Vec<Json>>> {
    let mut result: HashMap<i64, Vec<Json>> = HashMap::new();
    if conn
        .prepare("SELECT id,question_id,book_key,label_key,original_label FROM question_source_labels LIMIT 0")
        .is_err()
    {
        return Ok(result);
    }
    let mut statement = conn.prepare(&format!(
        "SELECT question_id,book_key,label_key,original_label FROM question_source_labels \
         WHERE question_id IN ({}) ORDER BY question_id,id",
        placeholders(ids.len())
    ))?;
    for row in statement.query_map(rusqlite::params_from_iter(ids.iter()), |row| {
        Ok((
            row.get::<_, i64>(0)?,
            Json::Object(Map::from_iter([
                ("book_key".into(), row_json_value(row, 1)?),
                ("label_key".into(), row_json_value(row, 2)?),
                ("original_label".into(), row_json_value(row, 3)?),
            ])),
        ))
    })? {
        let (qid, item) = row?;
        result.entry(qid).or_default().push(item);
    }
    Ok(result)
}

pub(crate) fn references(
    conn: &Connection,
    rows: &[Json],
    sequences: Option<&HashMap<i64, i64>>,
) -> rusqlite::Result<HashMap<i64, Vec<Json>>> {
    let mut result: HashMap<i64, Vec<Json>> = HashMap::new();
    if conn
        .prepare("SELECT id FROM question_references LIMIT 0")
        .is_err()
    {
        return Ok(result);
    }
    let ids = rows
        .iter()
        .filter_map(|row| row["id"].as_i64())
        .collect::<Vec<_>>();
    if ids.is_empty() {
        return Ok(result);
    }
    let by_id = rows
        .iter()
        .filter_map(|row| row["id"].as_i64().map(|id| (id, row)))
        .collect::<HashMap<_, _>>();
    let mut statement = conn.prepare(&format!(
        "SELECT r.*,target.id AS existing_target_id FROM question_references r \
         LEFT JOIN questions target ON target.id=r.target_question_id \
         WHERE r.source_question_id IN ({}) ORDER BY r.source_question_id,r.field,r.start,r.id",
        placeholders(ids.len())
    ))?;
    for item in statement.query_map(rusqlite::params_from_iter(ids.iter()), row_json)? {
        let mut item = item?;
        let source_id = item["source_question_id"].as_i64().unwrap_or_default();
        let target_id = item["existing_target_id"].as_i64();
        if let Json::Object(map) = &mut item {
            map.remove("existing_target_id");
        }
        let source = by_id.get(&source_id).copied().unwrap_or(&Json::Null);
        let field = field_text(&item, "field");
        let value = field_text(source, field);
        let start = item["start"].as_u64().unwrap_or(u64::MAX) as usize;
        let end = item["end"].as_u64().unwrap_or(u64::MAX) as usize;
        let text_matches = value
            .chars()
            .skip(start)
            .take(end.saturating_sub(start))
            .collect::<String>()
            == field_text(&item, "text");
        let still_current = hash(value) == field_text(&item, "field_sha256") && text_matches;
        let state = field_text(&item, "resolution_state");
        let (status, reason) = if !still_current {
            ("stale", "source_text_changed".to_owned())
        } else if state == "resolved" {
            if target_id.is_some() {
                ("resolved", String::new())
            } else {
                ("target_deleted", "target_deleted".to_owned())
            }
        } else {
            ("unresolved", field_text(&item, "reason").to_owned())
        };
        item["status"] = Json::String(status.to_owned());
        item["reason"] = Json::String(reason);
        if let Some(sequences) = sequences {
            item["seq_num"] = if status == "resolved" {
                target_id
                    .and_then(|id| sequences.get(&id).copied())
                    .map(Json::from)
                    .unwrap_or(Json::Null)
            } else {
                Json::Null
            };
        }
        result.entry(source_id).or_default().push(item);
    }
    Ok(result)
}

pub fn image_roles(row: &Json) -> IndexMap<String, Vec<String>> {
    let mut result = IndexMap::<String, Vec<String>>::new();
    for (field, role) in [
        ("content", "content"),
        ("answer_markdown", "answer"),
        ("review", "review"),
    ] {
        let text = field_text(row, field);
        for (start, end) in crate::reader::image_spans(text, false) {
            let path = text[start..end].trim();
            let local = path.strip_prefix('/').unwrap_or(path);
            if local.starts_with("static/uploads/") || local.starts_with("static/test_uploads/") {
                add_role(&mut result, path, role);
            }
        }
    }
    for (field, role) in [
        ("content_tikz_assets", "content"),
        ("answer_tikz_assets", "answer"),
    ] {
        if let Some(values) = json_or(row.get(field), Json::Array(Vec::new())).as_array() {
            for value in values {
                if let Some(path) = value.get("image_path").and_then(Json::as_str) {
                    add_role(&mut result, path, role);
                }
                if let Some(path) = value.get("reference_image_path").and_then(Json::as_str) {
                    add_role(&mut result, path, "reference");
                }
            }
        }
    }
    add_role(
        &mut result,
        field_text(row, "tikz_reference_image_path"),
        "reference",
    );
    if let Some(paths) = json_or(row.get("image_paths"), Json::Array(Vec::new())).as_array() {
        for path in paths.iter().filter_map(Json::as_str) {
            let key = if path.trim_start_matches('/').starts_with("static/") {
                format!("/{}", path.trim_start_matches('/'))
            } else {
                path.to_owned()
            };
            if !result.contains_key(&key) {
                add_role(&mut result, path, "content");
            }
        }
    }
    result
}

fn add_role(result: &mut IndexMap<String, Vec<String>>, path: &str, role: &str) {
    let path = path.trim();
    if path.is_empty() {
        return;
    }
    let key = if path.trim_start_matches('/').starts_with("static/") {
        format!("/{}", path.trim_start_matches('/'))
    } else {
        path.to_owned()
    };
    let roles = result.entry(key).or_default();
    if !roles.iter().any(|existing| existing == role) {
        roles.push(role.to_owned());
    }
}

fn normalized_preview(content: &str) -> String {
    const ATTRIBUTION: &str = "<!-- MathBank source attribution:\n";
    if let Some(rest) = content.strip_prefix(ATTRIBUTION) {
        if let Some((body, after)) = rest.split_once("-->") {
            if body.ends_with('\n') && !body.contains("<!--") && after.starts_with("\n\n") {
                return after[2..].split_whitespace().collect::<Vec<_>>().join(" ");
            }
        }
    }
    content.split_whitespace().collect::<Vec<_>>().join(" ")
}

/// Resolve only validated upload references before handing the projection to a client.
pub fn resolve_assets(result: &mut Json, root: &mathbank_assets::Assets) {
    for item in result["items"].as_array_mut().into_iter().flatten() {
        let Some(assets) = item.get_mut("assets").and_then(Json::as_array_mut) else {
            continue;
        };
        let mut paths = Vec::new();
        for asset in assets {
            *asset =
                mathbank_assets::reader::describe(root, field_text(asset, "url"), &asset["roles"]);
            if !asset["url"].is_null()
                && !asset["roles"]
                    .as_array()
                    .is_some_and(|r| r.iter().any(|s| s == "reference"))
            {
                paths.push(asset["url"].clone());
            }
        }
        item["image_paths"] = Json::Array(paths);
    }
}

/// Reads one to 100 questions by stable database ID and projects each into
/// the existing AgentReader profile shape. `profile` is `candidate`,
/// `teaching`, or `evidence`; `version_code` and `active_version_code` are
/// supplied by the trusted caller after local configuration resolution.
pub fn get_questions(
    conn: &Connection,
    ids: &[i64],
    profile: &str,
    include_answers: bool,
    version_code: &str,
    active_version_code: &str,
    include_seq_num: bool,
) -> rusqlite::Result<Json> {
    if !["candidate", "teaching", "evidence"].contains(&profile) {
        return Err(invalid("profile must be candidate, teaching, or evidence"));
    }
    let version = if version_code.trim().is_empty() {
        active_version_code
    } else {
        version_code
    };
    let rows = read_rows(conn, ids)?;
    let found = rows
        .iter()
        .filter_map(|row| row["id"].as_i64())
        .collect::<HashSet<_>>();
    let missing = ids
        .iter()
        .filter(|id| !found.contains(id))
        .copied()
        .collect::<Vec<_>>();
    let sequences = if include_seq_num && !rows.is_empty() {
        Some(sequence_map(conn)?)
    } else {
        None
    };
    let row_ids = rows
        .iter()
        .filter_map(|row| row["id"].as_i64())
        .collect::<Vec<_>>();
    let points = knowledge_points(conn, &row_ids, profile == "evidence")?;
    let mappings = if profile != "candidate" || version != active_version_code {
        curriculum_mappings(conn, &row_ids)?
    } else {
        HashMap::new()
    };
    let refs = if profile != "candidate" {
        references(conn, &rows, sequences.as_ref())?
    } else {
        HashMap::new()
    };
    let labels = if profile == "evidence" {
        source_labels(conn, &row_ids)?
    } else {
        HashMap::new()
    };
    let mut items = Vec::new();
    for row in &rows {
        let id = row["id"].as_i64().unwrap_or_default();
        let content = field_text(row, "content");
        let roles = image_roles(row);
        let assets = roles
            .iter()
            .map(|(url, roles)| {
                serde_json::json!({
                    "url": url,
                    "roles": roles,
                    "exists": false,
                    "status": "unverified",
                    "width": null,
                    "height": null,
                    "media_type": null,
                    "size_bytes": null
                })
            })
            .collect::<Vec<_>>();
        let point_items = points.get(&id).cloned().unwrap_or_default();
        let map_items = mappings.get(&id).cloned().unwrap_or_default();
        let references = refs.get(&id).cloned().unwrap_or_default();
        let mut item = Map::new();
        if let Some(seq_num) = sequences.as_ref().and_then(|map| map.get(&id)) {
            item.insert("seq_num".into(), Json::from(*seq_num));
        }
        for key in [
            "id",
            "question_type",
            "category_compulsory",
            "category_chapter",
            "category_knowledge",
            "difficulty",
            "source",
            "association_group_id",
            "tags",
            "created_at",
        ] {
            item.insert(
                key.into(),
                row.get(key).cloned().unwrap_or(Json::String(String::new())),
            );
        }
        let sorted = row
            .as_object()
            .ok_or_else(|| invalid("invalid row"))?
            .iter()
            .collect::<BTreeMap<_, _>>();
        let canonical_row = serde_json::to_string(&sorted)
            .map_err(|_| invalid("question row cannot be encoded"))?;
        item.insert("content_sha256".into(), Json::String(hash(content)));
        item.insert("revision_sha256".into(), Json::String(hash(&canonical_row)));
        item.insert(
            "has_answer".into(),
            Json::Bool(!field_text(row, "answer_markdown").trim().is_empty()),
        );
        item.insert(
            "has_review".into(),
            Json::Bool(!field_text(row, "review").trim().is_empty()),
        );
        item.insert("image_count".into(), Json::from(roles.len()));
        item.insert("has_images".into(), Json::Bool(!roles.is_empty()));
        item.insert("knowledge_points".into(), Json::Array(point_items));
        item.insert("version_code".into(), Json::String(version.to_owned()));
        item.insert(
            "active_version_code".into(),
            Json::String(active_version_code.to_owned()),
        );
        item.insert(
            "quality".into(),
            serde_json::json!({"content_verification":"unknown","answer_verification":"unknown"}),
        );
        if version != active_version_code {
            let mapping = map_items
                .iter()
                .find(|mapping| field_text(mapping, "version_code") == version);
            for (key, field) in [
                ("category_compulsory", "compulsory"),
                ("category_chapter", "chapter"),
                ("category_knowledge", "knowledge"),
            ] {
                item.insert(
                    key.into(),
                    mapping
                        .and_then(|mapping| mapping.get(field))
                        .cloned()
                        .unwrap_or(Json::Null),
                );
            }
            item.insert(
                "curriculum_mapping_found".into(),
                Json::Bool(mapping.is_some()),
            );
        }
        if profile == "candidate" {
            let preview = normalized_preview(content);
            let truncated = preview.chars().count() > 320;
            let preview = preview.chars().take(320).collect::<String>();
            item.insert(
                "content_preview".into(),
                Json::String(if truncated {
                    format!("{preview}…")
                } else {
                    preview
                }),
            );
            item.insert("content_truncated".into(), Json::Bool(truncated));
        } else {
            item.insert("content".into(), Json::String(content.to_owned()));
            item.insert(
                "review".into(),
                Json::String(field_text(row, "review").to_owned()),
            );
            item.insert("curriculum_mappings".into(), Json::Array(map_items));
            item.insert("question_references".into(), Json::Array(references));
            item.insert("assets".into(), Json::Array(assets.clone()));
            item.insert(
                "image_paths".into(),
                Json::Array(
                    assets
                        .iter()
                        .filter(|asset| {
                            asset["roles"]
                                .as_array()
                                .map(|roles| !roles.iter().any(|role| role == "reference"))
                                .unwrap_or(true)
                        })
                        .filter_map(|asset| asset["url"].as_str().map(Json::from))
                        .collect(),
                ),
            );
            for key in [
                "figure_align",
                "figure_align_custom",
                "figure_size",
                "usage_count",
            ] {
                item.insert(key.into(), row.get(key).cloned().unwrap_or(Json::Null));
            }
            item.insert(
                "image_layouts".into(),
                json_or(row.get("image_layouts"), Json::Object(Map::new())),
            );
            if include_answers {
                item.insert(
                    "answer_markdown".into(),
                    Json::String(field_text(row, "answer_markdown").to_owned()),
                );
            }
            if profile == "evidence" {
                for key in ["tikz_code", "tikz_reference_image_path"] {
                    item.insert(key.into(), Json::String(field_text(row, key).to_owned()));
                }
                for key in ["content_tikz_assets", "answer_tikz_assets"] {
                    item.insert(key.into(), json_or(row.get(key), Json::Array(Vec::new())));
                }
                item.insert(
                    "source_labels".into(),
                    Json::Array(labels.get(&id).cloned().unwrap_or_default()),
                );
            }
        }
        items.push(Json::Object(item));
    }
    Ok(serde_json::json!({
        "items": items,
        "requested_ids": ids,
        "missing_ids": missing,
        "profile": profile,
        "version_code": version,
        "active_version_code": active_version_code
    }))
}

/// Reads questions by their current one-based display sequence. Sequence
/// numbers are presentation coordinates and can change after reordering;
/// callers should persist the returned stable IDs instead.
pub fn get_questions_by_sequences(
    conn: &Connection,
    seq_nums: &[i64],
    profile: &str,
    include_answers: bool,
    version_code: &str,
    active_version_code: &str,
    include_seq_num: bool,
) -> rusqlite::Result<Json> {
    if seq_nums.is_empty() || seq_nums.len() > 100 || seq_nums.iter().any(|number| *number < 1) {
        return Err(invalid("seq_nums must contain 1..100 positive integers"));
    }
    let mut seen = HashSet::new();
    if seq_nums.iter().any(|number| !seen.insert(*number)) {
        return Err(invalid("seq_nums must not contain duplicates"));
    }
    let sequences = sequence_map(conn)?;
    let ids_by_sequence = sequences
        .iter()
        .map(|(id, sequence)| (*sequence, *id))
        .collect::<HashMap<_, _>>();
    let ids = seq_nums
        .iter()
        .filter_map(|sequence| ids_by_sequence.get(sequence).copied())
        .collect::<Vec<_>>();
    if ids.is_empty() {
        if !["candidate", "teaching", "evidence"].contains(&profile) {
            return Err(invalid("profile must be candidate, teaching, or evidence"));
        }
        let version = if version_code.trim().is_empty() {
            active_version_code
        } else {
            version_code
        };
        let result = serde_json::json!({
            "items": [],
            "requested_seq_nums": serde_json::json!(seq_nums),
            "missing_seq_nums": serde_json::json!(seq_nums),
            "profile": profile,
            "version_code": version,
            "active_version_code": active_version_code
        });
        return Ok(result);
    }
    let mut result = get_questions(
        conn,
        &ids,
        profile,
        include_answers,
        version_code,
        active_version_code,
        include_seq_num,
    )?;
    let found = ids_by_sequence;
    let missing = seq_nums
        .iter()
        .filter(|sequence| !found.contains_key(sequence))
        .copied()
        .collect::<Vec<_>>();
    let object = result
        .as_object_mut()
        .ok_or_else(|| invalid("question projection is not an object"))?;
    object.remove("requested_ids");
    object.remove("missing_ids");
    object.insert("requested_seq_nums".into(), serde_json::json!(seq_nums));
    object.insert("missing_seq_nums".into(), Json::from(missing));
    Ok(result)
}

#[cfg(test)]
mod tests {
    use super::*;
    use rusqlite::Connection;

    fn db() -> Connection {
        let conn = Connection::open_in_memory().unwrap();
        conn.execute_batch(
            "CREATE TABLE questions(
                id INTEGER PRIMARY KEY, display_order INTEGER, content TEXT NOT NULL,
                question_type TEXT, category_compulsory TEXT, category_chapter TEXT,
                category_knowledge TEXT, difficulty TEXT, source TEXT, answer_markdown TEXT,
                review TEXT, association_group_id TEXT, image_paths TEXT, tikz_code TEXT,
                tikz_reference_image_path TEXT, content_tikz_assets TEXT, answer_tikz_assets TEXT,
                figure_align TEXT, figure_align_custom INTEGER, figure_size TEXT,
                image_layouts TEXT, tags TEXT, usage_count INTEGER, created_at TEXT);
             CREATE TABLE question_curriculums(
                id INTEGER PRIMARY KEY, question_id INTEGER, version_code TEXT,
                compulsory TEXT, chapter TEXT, knowledge TEXT);
             CREATE TABLE question_sub_knowledge(
                id INTEGER PRIMARY KEY, curriculum_id INTEGER, compulsory TEXT,
                chapter TEXT, knowledge TEXT, position INTEGER);
             CREATE TABLE knowledge_points(code TEXT PRIMARY KEY, name TEXT);
             CREATE TABLE question_knowledge_points(
                id INTEGER PRIMARY KEY, question_id INTEGER, point_code TEXT,
                role TEXT, status TEXT, position INTEGER, scope TEXT, evidence_source TEXT,
                evidence TEXT, reason TEXT, origin TEXT);
             CREATE TABLE question_references(
                id INTEGER PRIMARY KEY, source_question_id INTEGER, target_question_id INTEGER,
                field TEXT, start INTEGER, end INTEGER, text TEXT, label_key TEXT,
                book_key TEXT, field_sha256 TEXT, prefix TEXT, suffix TEXT,
                resolution_state TEXT, reason TEXT);
             CREATE TABLE question_source_labels(
                id INTEGER PRIMARY KEY, question_id INTEGER, book_key TEXT,
                label_key TEXT, original_label TEXT);
             INSERT INTO questions VALUES
                (1,2,'<!-- MathBank source attribution:\n原始来源\n-->\n\n求函数。','choice','必修','第一章','函数','easy','卷一','答案','复核','','[]','','','[]','[]','center',0,'auto','{}','标签',3,'2026-01-01'),
                (2,1,'证明函数性质。','essay','必修','第二章','函数','hard','卷二','','','','[]','','','[]','[]','bottom_right',1,'small','{}','',0,'2026-01-02');
             INSERT INTO knowledge_points VALUES('kp1','函数');
             INSERT INTO question_knowledge_points VALUES(1,1,'kp1','main','confirmed',0,'null','null','{\"text\":\"依据\"}','null','\"manual\"');
             INSERT INTO question_curriculums VALUES(1,1,'B','选修','跨章','映射知识点');
             INSERT INTO question_sub_knowledge VALUES(1,1,'选修','跨章','子知识',0);
             INSERT INTO question_source_labels VALUES(1,1,'book','1','第1题');",
        )
        .unwrap();
        conn
    }

    #[test]
    fn evidence_projection_preserves_mapping_and_audit_json() {
        let conn = db();
        let result = get_questions(&conn, &[1, 99], "evidence", true, "B", "A", true).unwrap();
        assert_eq!(result["requested_ids"], serde_json::json!([1, 99]));
        assert_eq!(result["missing_ids"], serde_json::json!([99]));
        let item = &result["items"][0];
        assert_eq!(item["seq_num"], 2);
        assert_eq!(item["category_compulsory"], "选修");
        assert_eq!(
            item["curriculum_mappings"][0]["sub_knowledge"][0]["knowledge"],
            "子知识"
        );
        assert_eq!(item["knowledge_points"][0]["evidence"]["text"], "依据");
        assert_eq!(item["source_labels"][0]["original_label"], "第1题");
        assert_eq!(item["answer_markdown"], "答案");
        assert_eq!(item["curriculum_mappings"][0]["question_id"], 1);
        assert_eq!(
            item["content"],
            "<!-- MathBank source attribution:\n原始来源\n-->\n\n求函数。"
        );
        assert!(item.get("content_preview").is_none());
    }

    #[test]
    fn candidate_projection_is_bounded_and_omits_answer_and_full_content() {
        let conn = db();
        let result = get_questions(&conn, &[1], "candidate", false, "A", "A", true).unwrap();
        let item = &result["items"][0];
        assert_eq!(item["content_preview"], "求函数。");
        assert!(item.get("content").is_none());
        assert!(item.get("answer_markdown").is_none());
        assert_eq!(item["seq_num"], 2);
    }

    #[test]
    fn rejects_duplicate_or_invalid_ids_and_profiles() {
        let conn = db();
        assert!(get_questions(&conn, &[1, 1], "teaching", true, "A", "A", false).is_err());
        assert!(get_questions(&conn, &[0], "teaching", true, "A", "A", false).is_err());
        assert!(get_questions(&conn, &[1], "admin", true, "A", "A", false).is_err());
    }

    #[test]
    fn sequence_lookup_uses_display_order_and_reports_missing_numbers() {
        let conn = db();
        let result =
            get_questions_by_sequences(&conn, &[1, 3], "candidate", false, "A", "A", true).unwrap();
        assert_eq!(result["items"][0]["id"], 2);
        assert_eq!(result["items"][0]["seq_num"], 1);
        assert_eq!(result["requested_seq_nums"], serde_json::json!([1, 3]));
        assert_eq!(result["missing_seq_nums"], serde_json::json!([3]));
    }
}
