//! Browser DTOs differ from AgentReader profiles: preserve compact labels,
//! ordinary image attachments, and the historical unpaginated endpoint.
use crate::{
    details,
    reader::{self, Query},
};
use rusqlite::{Connection, Result};
use serde_json::{json, Value as Json};
use std::collections::HashMap;

/// A route not owned by the reader must be dispatched intact by the caller.
pub fn request(c: &Connection, path: &str, active: &str) -> Result<Option<Json>> {
    let (route, params) = path.split_once('?').unwrap_or((path, ""));
    if let Some(id) = route
        .strip_prefix("/api/questions/")
        .and_then(|s| s.parse::<i64>().ok())
    {
        if id < 1 || !params.is_empty() {
            return Ok(None);
        }
        return get(c, id, active);
    }
    if route != "/api/questions" {
        return Ok(None);
    }
    let mut q = Query {
        active_version_code: active.into(),
        ..Default::default()
    };
    let mut paginated = false;
    let mut fallback_search = String::new();
    let mut seen = std::collections::HashSet::new();
    for (key, v) in form_urlencoded::parse(params.as_bytes()) {
        let v = v.into_owned();
        let k = match key.as_ref() {
            "category_compulsory" => "compulsory",
            "category_chapter" => "chapter",
            "category_knowledge" => "knowledge",
            "question_type" => "qtype",
            k => k,
        };
        if !matches!(k, "search_rule" | "knowledge_point_codes") && !seen.insert(k.to_owned()) {
            return Ok(None);
        }
        match k {
            "q" => q.query = v,
            "search" => fallback_search = v,
            "source" => q.source = v,
            "qtype" => q.question_type = v,
            "difficulty" => q.difficulty = v,
            "compulsory" => q.compulsory = v,
            "chapter" => q.chapter = v,
            "knowledge" => q.knowledge = v,
            "knowledge_point_codes" => q.knowledge_point_codes.push(v),
            "knowledge_point_mode" => q.knowledge_point_mode = v,
            "knowledge_point_role" => q.knowledge_point_role = v,
            "knowledge_point_status" => q.knowledge_point_status = v,
            "knowledge_point_unlabeled" | "include_sub_knowledge" => {
                let on = match v.to_ascii_lowercase().as_str() {
                    "1" | "true" | "yes" | "on" => true,
                    "0" | "false" | "no" | "off" => false,
                    _ => return Ok(None),
                };
                if k == "include_sub_knowledge" {
                    q.include_sub_knowledge = on;
                } else {
                    q.knowledge_point_unlabeled = on;
                }
            }
            "sub_knowledge_mode" => q.sub_knowledge_mode = v,
            "sub_knowledge" => q.sub_knowledge.push(v.into()),
            "search_rule" if v.chars().count() <= 1024 => q
                .search_rules
                .push(serde_json::from_str(&v).map_err(|_| rusqlite::Error::InvalidQuery)?),
            "page" => {
                paginated = true;
                q.page = v
                    .parse::<i64>()
                    .map_err(|_| rusqlite::Error::InvalidQuery)?
                    .clamp(1, u32::MAX as i64) as u32;
            }
            "page_size" => {
                q.page_size = v
                    .parse::<i64>()
                    .map_err(|_| rusqlite::Error::InvalidQuery)?
                    .clamp(1, 100) as u32
            }
            "sort" => q.sort = v,
            _ => return Ok(None),
        }
    }
    // Keep the Python route's q-or-search precedence. A nonempty q wins even
    // when it consists only of whitespace; interpretation happens downstream.
    if q.query.is_empty() {
        q.query = fallback_search;
    }
    list(c, &q, paginated).map(Some)
}

pub fn list(c: &Connection, query: &Query, paginated: bool) -> Result<Json> {
    if !matches!(query.knowledge_point_role.as_str(), "main" | "all")
        || !matches!(query.knowledge_point_status.as_str(), "confirmed" | "all")
    {
        return Err(rusqlite::Error::InvalidQuery);
    }
    let mut q = query.clone();
    q.page = q.page.max(1);
    q.page_size = q.page_size.clamp(1, 100);
    q.sort = if q.sort.eq_ignore_ascii_case("asc") {
        "asc"
    } else {
        "desc"
    }
    .into();
    if !paginated {
        q.page = 1;
        q.page_size = 100;
    }
    let mut page = reader::list(c, &q)?;
    let seq = details::sequence_map(c)?;
    project(
        c,
        &mut page.items,
        &q.active_version_code,
        false,
        paginated,
        &seq,
    )?;
    if paginated {
        return Ok(json!(page));
    }
    while u64::from(q.page) < page.total_pages {
        q.page += 1;
        let mut chunk = reader::list(c, &q)?;
        project(
            c,
            &mut chunk.items,
            &q.active_version_code,
            false,
            false,
            &seq,
        )?;
        page.items.extend(chunk.items);
    }
    Ok(Json::Array(page.items))
}

/// Project up to thirty selected paper rows using one shared sequence map.
pub fn paper_rows(c: &Connection, ids: &[i64], version: &str) -> Result<Vec<Json>> {
    if ids.len() > 30 {
        return Err(rusqlite::Error::InvalidQuery);
    }
    if ids.is_empty() {
        return Ok(Vec::new());
    }
    let mut rows = details::read_rows(c, ids)?;
    project(
        c,
        &mut rows,
        version,
        true,
        false,
        &details::sequence_map(c)?,
    )?;
    Ok(rows)
}

pub fn get(c: &Connection, id: i64, version: &str) -> Result<Option<Json>> {
    let mut rows = details::read_rows(c, &[id])?;
    if rows.is_empty() {
        return Ok(None);
    }
    project(
        c,
        &mut rows,
        version,
        true,
        false,
        &details::sequence_map(c)?,
    )?;
    Ok(rows.pop())
}

fn decode(row: &Json, key: &str, default: Json) -> Json {
    row[key]
        .as_str()
        .and_then(|s| serde_json::from_str::<Json>(s).ok())
        .filter(|v| v.is_array() && default.is_array() || v.is_object() && default.is_object())
        .unwrap_or(default)
}

fn image_key(s: &str) -> &str {
    let s = s.trim();
    let key = s.strip_prefix('/').unwrap_or(s);
    key.strip_prefix("static/uploads/")
        .or_else(|| key.strip_prefix("uploads/"))
        .unwrap_or(s)
}

pub fn image_layouts(content: &str, value: &Json) -> Option<Json> {
    static IMAGE: std::sync::OnceLock<regex::Regex> = std::sync::OnceLock::new();
    let values = value.as_object()?;
    if values.len() > 200 {
        return None;
    }
    if values.is_empty() {
        return Some(json!({}));
    }
    let visible = IMAGE
        .get_or_init(|| regex::Regex::new(r"!\[.*?\]\(([^)]+)\)").unwrap())
        .captures_iter(content)
        .map(|m| image_key(m.get(1).unwrap().as_str()))
        .collect::<std::collections::HashSet<_>>();
    let mut result = json!({});
    for (path, layout) in values {
        let layout = layout.as_object()?;
        let align = layout.get("align").map_or(Some("center"), Json::as_str)?;
        let size = layout.get("size").map_or(Some("auto"), Json::as_str)?;
        if !matches!(align, "left" | "center" | "right")
            || !matches!(size, "auto" | "small" | "medium" | "large")
        {
            return None;
        }
        let key = image_key(path);
        if visible.contains(key) {
            result[key] = json!({"align":align,"size":size});
        }
    }
    Some(result)
}

#[test]
fn visible_layouts_only() {
    let content = "![图](/static/uploads/a.png)";
    assert_eq!(
        image_layouts(
            content,
            &json!({"uploads/a.png":{"align":"left"},"gone.png":{}})
        ),
        Some(json!({"a.png":{"align":"left","size":"auto"}}))
    );
    assert_eq!(
        image_layouts(content, &json!({"a.png":{"size":"100%"}})),
        None
    );
}

fn range_meta(reference: &mut Json) {
    use unicode_normalization::UnicodeNormalization;
    if reference["status"] == "stale" {
        return;
    }
    let text = reference["text"].as_str().unwrap_or("");
    let Some((a, b)) = text.split_once(['至', '到', '～', '~', '—', '–', '-']) else {
        return;
    };
    let kind = if a.trim().starts_with("变式") {
        "变式"
    } else {
        "例"
    };
    let normalize = |s: &str| {
        let s = s
            .nfkc()
            .filter(|c| !c.is_whitespace())
            .collect::<String>()
            .replace(['·', '∙', '⋅'], ".");
        let actual = if s.starts_with("变式") {
            "变式"
        } else if s.starts_with('例') {
            "例"
        } else {
            kind
        };
        let digits = s.trim_start_matches(actual).trim_start_matches('题');
        let parts = digits
            .split('.')
            .map(str::parse::<u64>)
            .collect::<std::result::Result<Vec<_>, _>>()
            .ok()?;
        Some((actual, parts))
    };
    let (Some((left, mut first)), Some((right, mut last))) = (normalize(a), normalize(b)) else {
        return;
    };
    let (Some(low), Some(high)) = (first.pop(), last.pop()) else {
        return;
    };
    let mut candidates = Vec::new();
    if left == right && first == last && !first.is_empty() && high >= low && high - low < 50 {
        let base = first
            .iter()
            .map(u64::to_string)
            .collect::<Vec<_>>()
            .join(".");
        candidates.extend((low..=high).map(|n| format!("{left}{base}.{n}")));
    }
    if candidates.iter().any(|c| reference["label_key"] == *c) || reference["label_key"] == "" {
        reference["is_range"] = true.into();
        reference["candidate_label_keys"] = json!(candidates);
    }
}

/// Portable v1 rows include the point definition as well as each link's evidence.
/// Never expose transient display numbers or internal relationship row IDs.
pub fn exchange_rows(
    c: &Connection,
    ids: &[i64],
    version: &str,
    hidden: bool,
) -> Result<Vec<Json>> {
    let mut rows = details::read_rows(c, ids)?;
    if rows.len() != ids.len() {
        return Err(rusqlite::Error::QueryReturnedNoRows);
    }
    let mut labels = details::source_labels(c, ids)?;
    let originals: Vec<_> = rows
        .iter()
        .map(|r| hidden.then(|| decode(r, "image_paths", json!([]))))
        .collect();
    project(c, &mut rows, version, true, false, &HashMap::new())?;
    let mut stmt=c.prepare_cached("SELECT k.original_name,k.source,k.aliases,r.position FROM knowledge_points k
        JOIN question_knowledge_points r ON k.code=r.point_code WHERE r.question_id=? AND r.point_code=?")?;
    let mut definitions = HashMap::new();
    for ((row, orig), id) in rows.iter_mut().zip(originals).zip(ids) {
        if let Some(images) = orig {
            row["image_paths"] = images
        }
        row.as_object_mut()
            .unwrap()
            .retain(|k, _| !matches!(k.as_str(), "seq_num" | "version_code"));
        row["source_labels"] = json!(labels.remove(id).unwrap_or_default());
        for r in row["question_references"].as_array_mut().unwrap() {
            r.as_object_mut().unwrap().remove("seq_num");
        }
        let paths = row["curriculum_mappings"].as_array_mut().unwrap();
        paths.sort_by(|a, b| a["version_code"].as_str().cmp(&b["version_code"].as_str()));
        for path in paths {
            path.as_object_mut()
                .unwrap()
                .retain(|k, _| !matches!(k.as_str(), "id" | "question_id"));
        }
        for p in row["knowledge_points"].as_array_mut().unwrap() {
            let code = p["code"]
                .as_str()
                .ok_or(rusqlite::Error::InvalidQuery)?
                .to_owned();
            let (name, source, aliases, pos) =
                stmt.query_row(rusqlite::params![id, code], |r| {
                    Ok((
                        r.get::<_, String>(0)?,
                        r.get::<_, String>(1)?,
                        r.get::<_, String>(2)?,
                        r.get::<_, i64>(3)?,
                    ))
                })?;
            if !definitions.contains_key(&code) {
                definitions.insert(code.clone(), crate::catalog::curriculum_paths(c, &code)?);
            }
            p["original_name"] = name.into();
            p["source"] = source.into();
            p["aliases"] =
                serde_json::from_str(&aliases).map_err(|_| rusqlite::Error::InvalidQuery)?;
            p["position"] = pos.into();
            p["curriculum_paths"] = definitions[&code].clone();
        }
    }
    Ok(rows)
}

fn project(
    c: &Connection,
    rows: &mut [Json],
    version: &str,
    detail: bool,
    compact: bool,
    seq: &HashMap<i64, i64>,
) -> Result<()> {
    let ids: Vec<_> = rows.iter().filter_map(|r| r["id"].as_i64()).collect();
    let mut points = details::knowledge_points(c, &ids, !compact)?;
    let mut mappings = details::curriculum_mappings(c, &ids)?;
    let mut refs = details::references(c, rows, Some(seq))?;
    for row in rows {
        let id = row["id"].as_i64().ok_or(rusqlite::Error::InvalidQuery)?;
        let roles = details::image_roles(row);
        let mut pictures = decode(row, "image_paths", json!([]));
        pictures.as_array_mut().unwrap().retain(|path| {
            let Some(path) = path.as_str() else {
                return false;
            };
            let key = format!("/{}", path.trim().trim_start_matches('/'));
            !roles.get(&key).is_some_and(|r| {
                r.iter().any(|r| r == "reference") || (r.len() == 1 && r[0] == "review")
            })
        });
        let mut links = refs.remove(&id).unwrap_or_default();
        for link in &mut links {
            link.as_object_mut()
                .unwrap()
                .retain(|k, _| !matches!(k.as_str(), "id" | "source_question_id"));
            range_meta(link);
        }
        let mut paths = mappings.remove(&id).unwrap_or_default();
        // The web ORM relationship follows insertion order, unlike AgentReader.
        if detail {
            paths.sort_by_key(|item| item["id"].as_i64());
        }
        let sub = paths
            .iter()
            .find(|p| p["version_code"] == version)
            .map_or(json!([]), |p| p["sub_knowledge"].clone());
        let mut out = json!({"seq_num":seq.get(&id),"version_code":version,"active_version_code":version,
            "knowledge_points":points.remove(&id).unwrap_or_default(),"sub_knowledge":sub,
            "question_references":links,"image_paths":pictures,
            "image_layouts":image_layouts(row["content"].as_str().unwrap_or(""),&decode(row,"image_layouts",json!({}))).unwrap_or_else(||json!({})),
            "has_answer":row["answer_markdown"].as_str().is_some_and(|s|!s.trim().is_empty()),
            "usage_count":row["usage_count"].as_i64().unwrap_or(0),
            "figure_align":row["figure_align"].as_str().filter(|s|!s.is_empty()).unwrap_or("right"),
            "figure_size":row["figure_size"].as_str().filter(|s|matches!(*s,"small"|"medium"|"large")).unwrap_or("auto"),
            "figure_align_custom":row["figure_align_custom"].as_i64().unwrap_or(0)!=0,
            "created_at":row["created_at"].as_str().map(|s|format!("{}Z",s.trim_end_matches(".000000").replacen(' ',"T",1)))});
        for key in [
            "id",
            "content",
            "question_type",
            "category_compulsory",
            "category_chapter",
            "category_knowledge",
            "difficulty",
            "source",
            "association_group_id",
            "tikz_code",
            "tags",
        ] {
            out[key] = row[key].take();
        }
        if detail {
            out["curriculum_mappings"] = json!(paths);
            out["answer_markdown"] = row["answer_markdown"].take();
            out["review"] = row["review"].take();
            out["tikz_reference_image_path"] = row["tikz_reference_image_path"]
                .as_str()
                .unwrap_or("")
                .into();
            for key in ["content_tikz_assets", "answer_tikz_assets"] {
                out[key] = decode(row, key, json!([]));
            }
        }
        *row = out;
    }
    Ok(())
}
