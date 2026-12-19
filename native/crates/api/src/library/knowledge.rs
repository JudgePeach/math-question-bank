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
fn normalize_path(p: &Value) -> Result<Value> {
    let version = p["version_code"]
        .as_str()
        .unwrap_or("A")
        .trim()
        .to_uppercase();
    let tree = tree(&version)?;
    let comp = label(&p["compulsory"], 100)?;
    let chap = label(&p["chapter"], 100)?;
    let know = text(p, "knowledge").trim();
    let sections = tree[comp][chap]
        .as_array()
        .ok_or_else(|| bad("教材章节无效"))?;
    let level = p["level"]
        .as_str()
        .unwrap_or(if know.is_empty() { "chapter" } else { "leaf" });
    let reference = p["reference_section"]
        .as_str()
        .unwrap_or(if know.is_empty() { chap } else { know });
    if (!know.is_empty() && !sections.iter().any(|s| s == know))
        || !matches!(level, "leaf" | "parent" | "chapter")
        || (level == "chapter") != know.is_empty()
        || reference.chars().count() > 200
        || reference.contains('\0')
    {
        return Err(bad("教材归属无效"));
    }
    Ok(
        json!({"version_code":version,"compulsory":comp,"chapter":chap,"knowledge":know,
        "level":level,"reference_section":reference}),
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
    let name = label(&v["name"], 200)?;
    let mut aliases = vec![];
    if let Some(a) = v.get("aliases") {
        for s in array(a, 32)? {
            let s = label(s, 200)?;
            if aliases.contains(&s) {
                return Err(bad("搜索别名重复"));
            }
            aliases.push(s);
        }
    }
    let names: HashSet<_> = aliases
        .iter()
        .copied()
        .chain([name])
        .map(str::to_lowercase)
        .collect();
    let mut stmt = c.prepare(
        "SELECT name FROM knowledge_points UNION ALL SELECT original_name FROM knowledge_points
        UNION ALL SELECT j.value FROM knowledge_points k,json_each(k.aliases) j",
    )?;
    for s in stmt.query_map([], |r| r.get::<_, String>(0))? {
        if names.contains(&s?.trim().to_lowercase()) {
            return Err(bad("已有同名或同义知识点"));
        }
    }
    let mut paths = vec![];
    if let Some(a) = v.get("curriculum_paths").or_else(|| v.get("paths")) {
        for p in array(a, 32)? {
            let path = normalize_path(p)?;
            if paths.contains(&path) {
                return Err(bad("知识点教材归属重复"));
            }
            paths.push(path);
        }
    }
    let point = json!({"code":format!("local:{}",uuid::Uuid::new_v4().simple()),"name":name,
        "original_name":name,"source":"local","aliases":aliases,"curriculum_paths":paths});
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
