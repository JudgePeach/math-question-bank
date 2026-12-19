use super::*;
pub(super) fn tree(version: &str) -> Result<Value> {
    macro_rules! tree {
        ($name:literal) => {
            include_str!(concat!(
                "../../../../../mathbank/resources/curriculums/",
                $name,
                ".json"
            ))
        };
    }
    serde_json::from_str(match version {
        "A" => tree!("A"),
        "B" => tree!("B"),
        "S" => tree!("S"),
        "H" => tree!("H"),
        "N" => tree!("N"),
        "X" => tree!("X"),
        _ => return Err(invalid()),
    })
    .map_err(|_| invalid())
}
fn creation_error(msg: impl std::fmt::Display) -> Problem {
    Problem(
        400,
        Box::new(json!({"detail":format!("创建知识点失败: {msg}")})),
    )
}
fn named<'a>(
    value: &'a Value,
    field: &str,
    max: usize,
    empty: bool,
    preserve: bool,
) -> Result<&'a str> {
    let raw = value
        .as_str()
        .ok_or_else(|| creation_error(format!("{field} 必须是文本")))?;
    let trimmed = raw.trim();
    if (!empty && trimmed.is_empty()) || raw.chars().count() > max || raw.contains('\0') {
        return Err(creation_error(format!("{field} 为空或超过允许长度")));
    }
    Ok(if preserve { raw } else { trimmed })
}
fn normalize_path(p: &Value) -> Result<Value> {
    if !p.is_object() {
        return Err(creation_error("知识点教材归属必须是对象"));
    }
    let raw = p.get("version_code");
    let label = raw.map_or_else(
        || "A".into(),
        |v| {
            if v.is_null()
                || v == false
                || v == 0
                || v == ""
                || v.as_array().is_some_and(Vec::is_empty)
                || v.as_object().is_some_and(serde_json::Map::is_empty)
            {
                "A".into()
            } else if v == true {
                "True".into()
            } else {
                v.as_str().map_or_else(|| v.to_string(), str::to_owned)
            }
        },
    );
    let version = label.trim().to_uppercase();
    let tree =
        tree(&version).map_err(|_| creation_error(format!("不支持的教材大纲版本: {label}")))?;
    let comp = named(&p["compulsory"], "学段", 100, false, false)?;
    let chap = named(&p["chapter"], "章节", 100, false, false)?;
    let know = p
        .get("knowledge")
        .map(|v| named(v, "小节", 100, true, false))
        .transpose()?
        .unwrap_or("");
    let sections = tree[comp][chap]
        .as_array()
        .ok_or_else(|| creation_error("知识点归属不是所选教材中的真实学段/章节"))?;
    if !know.is_empty() && !sections.iter().any(|s| s == know) {
        return Err(creation_error("知识点归属不是所选章节中的真实小节"));
    }
    let level = p
        .get("level")
        .map_or(
            Some(if know.is_empty() { "chapter" } else { "leaf" }),
            Value::as_str,
        )
        .filter(|s| matches!(*s, "leaf" | "parent" | "chapter"))
        .ok_or_else(|| creation_error("知识点归属层级无效"))?;
    if (level == "chapter") != know.is_empty() {
        return Err(creation_error("知识点归属层级与小节不一致"));
    }
    let reference = p
        .get("reference_section")
        .map(|v| named(v, "参考小节", 200, true, true))
        .transpose()?
        .unwrap_or(if know.is_empty() { chap } else { know });
    Ok(
        json!({"version_code":version,"compulsory":comp,"chapter":chap,"knowledge":know,"level":level,"reference_section":reference}),
    )
}

fn label(v: &Value, max: usize) -> Result<&str> {
    v.as_str()
        .filter(|s| s.chars().count() <= max && !s.contains('\0'))
        .map(str::trim)
        .filter(|s| !s.is_empty())
        .ok_or_else(invalid)
}
fn replace_points(c: &Connection, id: i64, v: &Value) -> Result<()> {
    let mut codes = HashSet::new();
    c.execute(
        "DELETE FROM question_knowledge_points WHERE question_id=?",
        [id],
    )?;
    for (pos, p) in array(v, 64)?.iter().enumerate() {
        let code = label(&p["code"], 100)?;
        if !codes.insert(code)
            || !c.query_row(
                "SELECT EXISTS(SELECT 1 FROM knowledge_points WHERE code=?)",
                [code],
                |r| r.get::<_, bool>(0),
            )?
        {
            return Err(bad("知识点重复或编码未知"));
        }
        let role = p
            .get("role")
            .map_or(Some("main"), Value::as_str)
            .ok_or_else(invalid)?;
        let status = p
            .get("status")
            .map_or(Some("confirmed"), Value::as_str)
            .ok_or_else(invalid)?;
        if !matches!(role, "main" | "auxiliary") || !matches!(status, "confirmed" | "suggested") {
            return Err(invalid());
        }
        let evidence =
            ["scope", "evidence_source", "evidence", "reason", "origin"].map(|k| p[k].to_string());
        if evidence.iter().any(|s| s.chars().count() > 32768) {
            return Err(bad("知识点证据过长"));
        }
        c.execute("INSERT INTO question_knowledge_points (question_id,point_code,role,status,position,scope,
            evidence_source,evidence,reason,origin) VALUES (?,?,?,?,?,?,?,?,?,?)",
            params![id,code,role,status,pos as i64,evidence[0],evidence[1],evidence[2],evidence[3],evidence[4]])?;
    }
    Ok(())
}

pub(super) fn create(c: &Connection, v: &Value) -> Result<Value> {
    use mathbank_assets::upload::legacy_casefold as fold;
    let name = named(&v["name"], "知识点名称", 200, false, false)?;
    let limited = |key, msg| {
        v.get(key)
            .map(|a| {
                a.as_array()
                    .filter(|a| a.len() <= 32)
                    .ok_or_else(|| creation_error(msg))
            })
            .transpose()
    };
    let mut aliases = Vec::new();
    if let Some(values) = limited("aliases", "搜索别名必须是最多32项的列表")? {
        for item in values {
            let value = named(item, "搜索别名", 200, false, false)?;
            if aliases.contains(&value) {
                return Err(creation_error("搜索别名重复"));
            }
            aliases.push(value);
        }
    }
    let names = aliases
        .iter()
        .copied()
        .chain([name])
        .map(fold)
        .collect::<HashSet<_>>();
    // This query runs under the existing BEGIN IMMEDIATE writer transaction.
    // Report the exact existing catalogue row while keeping original spelling.
    let mut stmt =
        c.prepare("SELECT code,name,original_name,aliases FROM knowledge_points ORDER BY rowid")?;
    let mut rows = stmt.query([])?;
    while let Some(row) = rows.next()? {
        let code: String = row.get(0)?;
        let display: String = row.get(1)?;
        let original: String = row.get(2)?;
        let existing = serde_json::from_str::<Vec<String>>(&row.get::<_, String>(3)?)
            .map_err(|_| creation_error("原知识点目录的搜索别名无效，未修改目录"))?;
        if existing
            .iter()
            .map(String::as_str)
            .chain([display.as_str(), original.as_str()])
            .any(|candidate| names.contains(&fold(candidate.trim())))
        {
            return Err(creation_error(format!(
                "已有同名或同义知识点：{display}（{code}）"
            )));
        }
    }
    let pathkey = if v.get("curriculum_paths").is_some() {
        "curriculum_paths"
    } else {
        "paths"
    };
    let mut paths = vec![];
    if let Some(raw) = limited(pathkey, "知识点教材归属必须是最多32项的列表")? {
        for p in raw {
            paths.push(normalize_path(p)?)
        }
        if paths
            .iter()
            .enumerate()
            .any(|(i, p)| paths[..i].contains(p))
        {
            return Err(creation_error("知识点教材归属重复"));
        }
    }
    let point = json!({"code":format!("local:{}",uuid::Uuid::new_v4().simple()),"name":name,"original_name":name,
        "source":"local","aliases":aliases,"curriculum_paths":paths});
    insert(c, &point)?;
    Ok(point)
}

pub(super) fn insert(c: &Connection, point: &Value) -> Result<()> {
    let code = label(&point["code"], 100)?;
    // Preserve leading spaces from the bundled directory, just like the Python seeder.
    label(&point["name"], 200)?;
    label(&point["original_name"], 200)?;
    c.prepare_cached(
        "INSERT INTO knowledge_points(code,name,original_name,source,aliases)
        VALUES(?,?,?,?,?) ON CONFLICT(code) DO NOTHING",
    )?
    .execute(params![
        code,
        text(point, "name"),
        text(point, "original_name"),
        label(&point["source"], 50)?,
        point["aliases"].to_string()
    ])?;
    let mut stmt = c.prepare_cached(
        "INSERT INTO knowledge_point_curriculums
        (point_code,version_code,compulsory,chapter,knowledge,reference_section,level)
        VALUES(?,?,?,?,?,?,?) ON CONFLICT DO NOTHING",
    )?;
    for p in array(&point["curriculum_paths"], 10000)? {
        stmt.execute(params![
            code,
            label(&p["version_code"], 50)?,
            text(p, "compulsory"),
            text(p, "chapter"),
            text(p, "knowledge"),
            text(p, "reference_section"),
            text(p, "level")
        ])?;
    }
    Ok(())
}
pub(super) fn catalog() -> Result<Value> {
    serde_json::from_slice(include_bytes!(
        "../../../../../mathbank/resources/knowledge_points.json"
    ))
    .map_err(|_| invalid())
}
pub(super) fn seed(c: &Connection) -> Result<()> {
    let data = catalog()?;
    let points = array(&data["points"], 10000)?;
    if data["counts"]["points"] != points.len() {
        return Err(invalid());
    }
    for point in points {
        insert(c, point)?
    }
    Ok(())
}
pub(super) fn mirror(c: &Connection, id: i64, v: &Value, active: &str) -> Result<()> {
    let cid:i64=c.query_row("INSERT INTO question_curriculums(question_id,version_code,compulsory,chapter,knowledge)
        VALUES (?,?,?,?,?) ON CONFLICT(question_id,version_code) DO UPDATE SET compulsory=excluded.compulsory,
        chapter=excluded.chapter,knowledge=excluded.knowledge RETURNING id",
        params![id,active,text(v,"category_compulsory"),text(v,"category_chapter"),text(v,"category_knowledge")],|r|r.get(0))?;
    if let Some(sub) = v.get("sub_knowledge") {
        if sub.as_str().is_some_and(|s| s.chars().count() > 32768) {
            return Err(invalid());
        }
        c.execute(
            "DELETE FROM question_sub_knowledge WHERE curriculum_id=?",
            [cid],
        )?;
        let mut seen = HashSet::new();
        for item in array(&decode(sub)?, 64)? {
            if item.as_object().is_none_or(|o| o.len() != 3) {
                return Err(invalid());
            }
            let path = [
                label(&item["compulsory"], 100)?,
                label(&item["chapter"], 100)?,
                label(&item["knowledge"], 100)?,
            ];
            if path.iter().any(|s| s.chars().any(char::is_control)) {
                return Err(invalid());
            }
            if seen.insert(path) {
                c.execute("INSERT INTO question_sub_knowledge(curriculum_id,compulsory,chapter,knowledge,position)
                    VALUES (?,?,?,?,?)",params![cid,path[0],path[1],path[2],seen.len() as i64-1])?;
            }
        }
    }
    if let Some(points) = v.get("knowledge_points") {
        replace_points(c, id, &decode(points)?)?;
    }
    Ok(())
}
