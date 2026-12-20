use super::*;
pub(super) mod duplicates;
mod fillin;
mod images;
mod receipts;
pub(super) use receipts::saved_queue_cards;
fn boolean(v: &Value) -> Result<bool> {
    if v.is_null() || v == false || v == 0 || v == "0" || v == "false" || v == "" {
        Ok(false)
    } else if v == true || v == 1 || v == "1" || v == "true" {
        Ok(true)
    } else {
        Err(invalid())
    }
}
fn committed(id: i64) -> Value {
    json!({"status":"success","question":{"id":id}})
}
fn persist(c: &Connection, editing: Option<i64>, v: &Value) -> Result<i64> {
    let id = match editing {
        Some(id) => id,
        None => {
            c.execute("INSERT INTO questions(content,association_group_id,usage_count,created_at,display_order)
                SELECT '','',0,strftime('%Y-%m-%d %H:%M:%f000','now'),
                CASE WHEN EXISTS(SELECT 1 FROM questions WHERE display_order IS NOT NULL)
                THEN (SELECT max(coalesce(display_order,id))+1 FROM questions) END",[])?;
            c.last_insert_rowid()
        }
    };
    if c.execute("UPDATE questions SET content=?,question_type=?,category_compulsory=?,category_chapter=?,
        category_knowledge=?,difficulty=?,source=?,answer_markdown=?,review=?,image_paths=?,tikz_code=?,
        tikz_reference_image_path=?,content_tikz_assets=?,answer_tikz_assets=?,figure_align=?,figure_align_custom=?,
        figure_size=?,image_layouts=?,tags=? WHERE id=?",params![text(v,"content"),text(v,"question_type"),
        text(v,"category_compulsory"),text(v,"category_chapter"),text(v,"category_knowledge"),text(v,"difficulty"),
        text(v,"source"),text(v,"answer_markdown"),text(v,"review"),v["image_paths"].to_string(),text(v,"tikz_code"),
        text(v,"tikz_reference_image_path"),v["content_tikz_assets"].to_string(),v["answer_tikz_assets"].to_string(),
        text(v,"figure_align"),boolean(&v["figure_align_custom"])?,text(v,"figure_size"),v["image_layouts"].to_string(),
        text(v,"tags"),id])?!=1{return Err(missing())}
    Ok(id)
}
pub(super) fn save(
    c: &Connection,
    editing: Option<i64>,
    raw: &Value,
    active: &str,
    library: &Library,
    promotions: &mut mathbank_assets::promotion::Promotions,
) -> Result<Value> {
    if editing.is_some() && receipts::has_queue_fields(raw) {
        return Err(invalid());
    }
    let project = &library.project;
    for k in ["content", "question_type", "difficulty"] {
        if text(raw, k).is_empty() {
            return Err(error(422, "题干、题型和难度不能为空"));
        }
    }
    let receipt = if editing.is_none() {
        receipts::Receipt::check(c, project, raw)?
    } else {
        None
    };
    if let Some(id) = receipt.as_ref().and_then(|r| r.replay) {
        return Ok(committed(id));
    }
    let mut v = raw.clone();
    v["content"] = fillin::normalize(text(raw, "content")).into();
    let mut old = json!({});
    if let Some(id) = editing {
        old = web::get(c, id, active)
            .map_err(|_| invalid())?
            .ok_or_else(missing)?;
    }
    let input = images::prepare(&mut v, project, library.policy.image_pixels.into())?;
    let fp = mathbank_search::fingerprint(&input);
    check_duplicates(c, editing, &v, &fp, active)?;
    let path_map = images::promote(&mut v, project, promotions)?;
    let layouts = if let Some(value) = v.get("image_layouts") {
        decode(value)?
    } else {
        old.get("image_layouts")
            .cloned()
            .unwrap_or_else(|| json!({}))
    };
    let layouts = images::layouts(layouts, &path_map)?;
    v["image_layouts"] = web::image_layouts(text(&v, "content"), &layouts)
        .ok_or_else(|| bad("无效的图片排版设置"))?;
    let alignment = align(v["figure_align"].as_str().unwrap_or("right"))
        .or_else(|| old["figure_align"].as_str())
        .unwrap_or("right");
    v["figure_align"] = alignment.into();
    v["figure_size"] = size(
        v["figure_size"]
            .as_str()
            .or_else(|| old["figure_size"].as_str())
            .unwrap_or("auto"),
    )?
    .into();
    v["figure_align_custom"] = boolean(
        v.get("figure_align_custom")
            .unwrap_or(&old["figure_align_custom"]),
    )?
    .into();
    let id = persist(c, editing, &v)?;
    if !text(&v, "related_question_id").trim().is_empty() || v["related_question_id"].is_number() {
        let target = integer(&v["related_question_id"])?;
        if target != id
            && c.query_row(
                "SELECT EXISTS(SELECT 1 FROM questions WHERE id=?)",
                [target],
                |r| r.get::<_, bool>(0),
            )?
        {
            associate(c, id, target)?;
        }
    }
    knowledge::mirror(c, id, &v, active)?;
    store_fingerprint(c, id, &fp)?;
    references::sync(c, id, &v)?;
    if let Some(receipt) = receipt {
        receipt.record(c, id)?
    }
    let mut result = committed(id);
    if !path_map.is_empty() {
        result["asset_path_map"] = json!(path_map);
    }
    Ok(result)
}

fn check_duplicates(
    c: &Connection,
    id: Option<i64>,
    v: &Value,
    f: &mathbank_search::Fingerprint,
    active: &str,
) -> Result<()> {
    let snapshot = text(v, "duplicate_snapshot_hash").trim();
    let confirm = text(v, "duplicate_override").trim();
    if !matches!(confirm, "" | "independent") {
        return Err(bad("无效的查重处理方式"));
    }
    if snapshot.is_empty() {
        return if confirm.is_empty() {
            Ok(())
        } else {
            Err(bad("独立保存确认缺少题目快照"))
        };
    }
    if snapshot.len() != 64
        || !snapshot
            .bytes()
            .all(|b| b.is_ascii_digit() || matches!(b, b'a'..=b'f'))
    {
        return Err(bad("查重题目快照格式无效"));
    }
    let stale = snapshot != f.content_revision_hash;
    let mut candidates = vec![];
    if !stale && confirm.is_empty() {
        let mut stmt = c.prepare(
            "SELECT question_id FROM question_fingerprints WHERE fingerprint_version=?1
            AND exact_hash=?2 AND (?3 IS NULL OR question_id<>?3) ORDER BY question_id LIMIT 50",
        )?;
        for row in stmt.query_map(params![f.fingerprint_version, f.exact_hash, id], |r| {
            r.get::<_, i64>(0)
        })? {
            let q = web::get(c, row?, active)
                .map_err(|_| invalid())?
                .ok_or_else(missing)?;
            let body = text(&q, "content");
            let images = duplicates::visible(&q)?
                .into_iter()
                .take(4)
                .collect::<Vec<_>>();
            candidates.push(json!({"id":q["id"],"seq_num":q["seq_num"],"content":body.chars().take(500).collect::<String>(),
                "content_truncated":body.chars().count()>500,"source":text(&q,"source"),
                "question_type":text(&q,"question_type"),"image_paths":images}));
        }
    }
    if stale || !candidates.is_empty() {
        let (code, msg) = if stale {
            (
                "duplicate_snapshot_stale",
                "题目在查重后已发生变化，请重新查重后保存。",
            )
        } else {
            (
                "duplicate_review_required",
                "入库前发现新的疑似已收录题，请核对后再决定。",
            )
        };
        return Err(Problem(
            409,
            Box::new(json!({"status":"error","code":code,"message":msg,
            "snapshot_hash":f.content_revision_hash,"candidates":candidates})),
        ));
    }
    Ok(())
}

fn group(c: &Connection, id: i64) -> Result<String> {
    c.query_row(
        "SELECT coalesce(association_group_id,'') FROM questions WHERE id=?",
        [id],
        |r| r.get(0),
    )
    .optional()?
    .ok_or_else(missing)
}
fn align(value: &str) -> Option<&str> {
    matches!(value, "right" | "center" | "bottom_left" | "bottom_right").then_some(value)
}
fn size(value: &str) -> Result<&str> {
    match value.trim() {
        s @ ("auto" | "small" | "medium" | "large") => Ok(s),
        _ => Err(bad("无效的插图尺寸")),
    }
}
pub(super) fn layout(c: &Connection, id: i64, input: &Value, both: bool) -> Result<Value> {
    let alignment = align(text(input, "figure_align"));
    let (position, scale) = if both {
        (
            alignment.ok_or_else(|| bad("无效的插图排版位置"))?,
            Some(size(text(input, "figure_size"))?),
        )
    } else {
        (alignment.unwrap_or("right"), None)
    };
    if c.execute(
        "UPDATE questions SET figure_align=?,figure_align_custom=1,
        figure_size=coalesce(?,figure_size) WHERE id=?",
        params![position, scale, id],
    )? == 0
    {
        return Err(missing());
    }
    let mut result = json!({"status":"success","question_id":id,"figure_align":position,"figure_align_custom":true});
    if let Some(s) = scale {
        result["figure_size"] = s.into()
    }
    Ok(result)
}

pub(super) fn store_fingerprint(
    c: &Connection,
    id: i64,
    f: &mathbank_search::Fingerprint,
) -> Result<()> {
    let b = &f.bands;
    let t = &f.text_bands;
    c.execute(
        "DELETE FROM question_fingerprints WHERE question_id=? AND fingerprint_version=?",
        params![id, f.fingerprint_version],
    )?;
    c.execute("INSERT INTO question_fingerprints(question_id,fingerprint_version,content_revision_hash,exact_hash,
        critical_math_hash,answer_hash,simhash_hex,token_count,choice_count,figure_count,visible_image_hashes,tikz_hashes,
        text_band0,text_band1,text_band2,text_band3,text_band4,text_band5,text_band6,text_band7,
        band0,band1,band2,band3,band4,band5,band6,band7,status)
        VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'ready')",
        params![id,f.fingerprint_version,f.content_revision_hash,f.exact_hash,f.critical_math_hash,
            f.answer_hash,f.simhash_hex,f.token_count as i64,f.choice_count as i64,f.figure_count as i64,
            json!(f.visible_image_signatures).to_string(),json!(f.tikz_signatures).to_string(),
            t[0],t[1],t[2],t[3],t[4],t[5],t[6],t[7],b[0],b[1],b[2],b[3],b[4],b[5],b[6],b[7]])?;
    Ok(())
}
pub(super) fn associate(c: &Connection, id: i64, target: i64) -> Result<Value> {
    let first = group(c, id)?;
    let second = group(c, target)?;
    if id == target {
        return Err(bad("不能自己和自己关联"));
    }
    let name = if !second.is_empty() {
        second
    } else if !first.is_empty() {
        first.clone()
    } else {
        uuid::Uuid::new_v4().to_string()
    };
    c.execute(
        "UPDATE questions SET association_group_id=?1 WHERE id IN (?2,?3)
        OR (?4<>'' AND association_group_id=?4)",
        params![name, id, target, first],
    )?;
    Ok(success("关联成功"))
}
pub(super) fn unlink(c: &Connection, id: i64) -> Result<Value> {
    let name = group(c, id)?;
    if name.trim().is_empty() {
        return Ok(success("该题目无关联关系"));
    }
    c.execute(
        "UPDATE questions SET association_group_id='' WHERE id=?",
        [id],
    )?;
    c.execute(
        "UPDATE questions SET association_group_id='' WHERE association_group_id=?1
        AND (SELECT count(*) FROM questions WHERE association_group_id=?1)=1",
        [name],
    )?;
    Ok(success("已成功解除所有关联"))
}
pub(super) fn associated(c: &Connection, id: i64, active: &str) -> Result<Value> {
    let name = group(c, id)?;
    let mut result = vec![];
    if !name.trim().is_empty() {
        let mut stmt = c.prepare(
            "SELECT id FROM questions WHERE association_group_id=? AND id<>? ORDER BY id",
        )?;
        for item in stmt.query_map(params![name, id], |r| r.get::<_, i64>(0))? {
            let mut q = web::get(c, item?, active)
                .map_err(|_| invalid())?
                .ok_or_else(missing)?;
            if let Some(o) = q.as_object_mut() {
                for key in [
                    "answer_markdown",
                    "review",
                    "answer_tikz_assets",
                    "content_tikz_assets",
                    "tikz_reference_image_path",
                    "version_code",
                    "active_version_code",
                    "curriculum_mappings",
                ] {
                    o.remove(key);
                }
            }
            if let Some(points) = q["knowledge_points"].as_array_mut() {
                for point in points {
                    if let Some(p) = point.as_object_mut() {
                        p.retain(|k, _| matches!(k.as_str(), "code" | "name" | "role" | "status"))
                    }
                }
            }
            result.push(q)
        }
    }
    Ok(result.into())
}
