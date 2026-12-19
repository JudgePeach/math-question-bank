use super::*;
use mathbank_search::details;
use rusqlite::params_from_iter;

pub(super) fn only(v: &Value, fields: &str) -> Result<()> {
    if v.as_object().is_none_or(|o| {
        o.keys()
            .any(|k| !fields.split_ascii_whitespace().any(|f| f == k))
    }) {
        return Err(bad("分享题目筛选字段无效"));
    }
    Ok(())
}
fn bounded(s: &Value, max: usize) -> Result<&str> {
    s.as_str()
        .filter(|s| !s.contains('\0') && s.chars().count() <= max)
        .ok_or_else(invalid)
}
fn strings(v: &Value, k: &str, max: usize, n: usize) -> Result<Vec<String>> {
    let mut values = vec![];
    if let Some(items) = v.get(k) {
        for item in array(items, n)? {
            let s = bounded(item, max)?.trim();
            if s.is_empty() {
                return Err(invalid());
            }
            if !values.iter().any(|v| v == s) {
                values.push(s.to_owned());
            }
        }
    }
    Ok(values)
}
fn like(s: &str) -> String {
    format!(
        "%{}%",
        s.replace('!', "!!").replace('%', "!%").replace('_', "!_")
    )
}
fn ids(v: &Value, empty: bool) -> Result<Vec<i64>> {
    let mut seen = HashSet::new();
    let mut out = vec![];
    for item in array(v, 50000)? {
        let id = item
            .as_i64()
            .filter(|id| *id > 0 && seen.insert(*id))
            .ok_or_else(invalid)?;
        out.push(id);
    }
    if !empty && out.is_empty() {
        return Err(bad("请先勾选要分享的题目"));
    }
    Ok(out)
}
fn filtered(c: &Connection, v: &Value, limit: bool) -> Result<Vec<i64>> {
    if !v.is_null() {
        only(v,"search source_keywords compulsory chapter knowledge knowledge_point_codes knowledge_point_mode")?;
    }
    let mut sql = "SELECT id FROM questions WHERE 1".to_owned();
    let mut values = vec![];
    if let Some(search) = v.get("search") {
        let s = bounded(search, 200)?.trim();
        if !s.is_empty() {
            sql.push_str(" AND (content LIKE ? ESCAPE '!' OR source LIKE ? ESCAPE '!' OR answer_markdown LIKE ? ESCAPE '!'
                           OR review LIKE ? ESCAPE '!' OR tags LIKE ? ESCAPE '!')");
            values.extend(vec![like(s); 5]);
        }
    }
    let keywords = strings(v, "source_keywords", 200, 50)?;
    if !keywords.is_empty() {
        sql.push_str(&format!(
            " AND ({})",
            vec!["source LIKE ? ESCAPE '!'"; keywords.len()].join(" OR ")
        ));
        values.extend(keywords.iter().map(|s| like(s)));
    }
    for k in ["compulsory", "chapter", "knowledge"] {
        if let Some(value) = v.get(k) {
            let s = bounded(value, 100)?;
            if !s.is_empty() {
                sql.push_str(&format!(" AND category_{k}=?"));
                values.push(s.to_owned());
            }
        }
    }
    if v.get("knowledge_point_mode")
        .is_some_and(|mode| mode != "any" && mode != "all")
    {
        return Err(invalid());
    }
    let codes = strings(v, "knowledge_point_codes", 100, 64)?;
    if !codes.is_empty() {
        sql.push_str(&format!(
            " AND id IN (SELECT question_id FROM question_knowledge_points WHERE role='main'
            AND point_code IN ({})",
            vec!["?"; codes.len()].join(",")
        ));
        if v["knowledge_point_mode"] == "all" {
            sql.push_str(&format!(
                " GROUP BY question_id HAVING count(DISTINCT point_code)={}",
                codes.len()
            ));
        }
        sql.push(')');
        values.extend(codes);
    }
    sql.push_str(" ORDER BY coalesce(display_order,id),id");
    if limit {
        sql.push_str(" LIMIT 50001")
    }
    let result = c
        .prepare(&sql)?
        .query_map(params_from_iter(values), |r| r.get(0))?
        .collect::<rusqlite::Result<Vec<i64>>>()?;
    if limit && result.len() > 50000 {
        return Err(bad("单次分享最多 50000 道题，请缩小筛选范围"));
    }
    Ok(result)
}
pub(super) fn export_ids(c: &Connection, v: &Value) -> Result<Vec<i64>> {
    only(v, "question_ids source_keywords client_request_id")?;
    let words = strings(v, "source_keywords", 200, 50)?;
    if let Some(selected) = v.get("question_ids") {
        if !words.is_empty() {
            return Err(bad("勾选题目不能同时使用来源筛选"));
        }
        return ids(selected, false);
    }
    let result = filtered(c, &json!({"source_keywords":words}), true)?;
    if result.is_empty() {
        return Err(bad("没有符合条件的题目"));
    }
    Ok(result)
}

pub(super) fn select(service: &Library, v: &Value, all: bool) -> Result<Value> {
    let db = ReadOnlyDatabase::open(service.project.database()).map_err(|_| invalid())?;
    let c = db.connection();
    if all {
        only(v, "filters")?;
        let ids = filtered(c, &v["filters"], true)?;
        return Ok(json!({"ids":ids,"total":ids.len()}));
    }
    only(v, "filters question_ids page page_size")?;
    let number = |k: &str, n: usize| {
        v.get(k)
            .map_or(Some(n), |v| usize::try_from(v.as_u64()?).ok())
            .filter(|x| *x > 0)
            .ok_or_else(invalid)
    };
    let page = number("page", 1)?;
    let size = number("page_size", 10)?;
    if size > 20 {
        return Err(invalid());
    }
    let seq = details::sequence_map(c)?;
    let mut missing = Vec::new();
    let ordered = if let Some(requested) = v.get("question_ids") {
        if !v["filters"].is_null() {
            return Err(invalid());
        }
        let mut ordered = ids(requested, true)?;
        ordered.retain(|id| {
            if seq.contains_key(id) {
                true
            } else {
                missing.push(*id);
                false
            }
        });
        ordered
    } else {
        filtered(c, &v["filters"], false)?
    };
    let start = page
        .saturating_sub(1)
        .saturating_mul(size)
        .min(ordered.len());
    let page_ids = &ordered[start..(start + size).min(ordered.len())];
    let mut items = Vec::new();
    let mut points = c.prepare(
        "SELECT k.code,k.name FROM question_knowledge_points r JOIN knowledge_points k
        ON k.code=r.point_code WHERE r.question_id=? AND r.role='main' ORDER BY r.position,k.code",
    )?;
    let mut stmt=c.prepare("SELECT content,source,question_type,category_compulsory,category_chapter,category_knowledge FROM questions WHERE id=?")?;
    for id in page_ids {
        let main = points
            .query_map([id], |r| {
                Ok(json!({"code":r.get::<_,String>(0)?,"name":r.get::<_,String>(1)?}))
            })?
            .collect::<rusqlite::Result<Vec<_>>>()?;
        let item = stmt.query_row([id], |r| {
            let mut value = json!({"id":id,"seq_num":seq[id],"knowledge_points":main});
            for (i, k) in [
                "content",
                "source",
                "question_type",
                "category_compulsory",
                "category_chapter",
                "category_knowledge",
            ]
            .iter()
            .enumerate()
            {
                value[k] = json!(r.get::<_, Option<String>>(i)?)
            }
            Ok(value)
        })?;
        items.push(item);
    }
    Ok(
        json!({"items":items,"missing_ids":missing,"total":ordered.len(),"page":page,"page_size":size,
        "total_pages":ordered.len().div_ceil(size).max(1)}),
    )
}
