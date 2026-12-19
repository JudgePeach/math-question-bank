use super::*;
pub(super) fn delete_question(
    c: &Connection,
    id: i64,
    revision: Option<&str>,
    meta: &Value,
    active: &str,
) -> Result<Value> {
    let current = impact(c, id, meta, active)?;
    if revision.is_some_and(|r| current["revision"] != r) {
        return Err(error(409, "删题影响已变化，请核对新预览。"));
    }
    for p in array(&current["papers"], usize::MAX)? {
        c.execute(
            "UPDATE papers SET total_score=? WHERE id=?",
            params![integer(&p["total_after"])?, integer(&p["paper_id"])?],
        )?;
    }
    let labels = references::labels(c, id)?;
    c.execute("DELETE FROM questions WHERE id=?", [id])?;
    references::refresh(c, labels)?;
    Ok(success("题目删除成功"))
}
fn sections(v: &Value) -> Vec<&str> {
    let mut seen = HashSet::new();
    v.as_array()
        .into_iter()
        .flatten()
        .filter_map(Value::as_str)
        .filter(|s| !s.is_empty() && seen.insert(*s))
        .collect()
}
fn cm(v: &Value, default: f64) -> Value {
    let n = v
        .as_f64()
        .or_else(|| v.as_str()?.parse().ok())
        .filter(|x| x.is_finite())
        .unwrap_or(default);
    ((n.clamp(0., 30.) * 10.).round_ties_even() / 10.).into()
}
fn spacing(item: &Value) -> Result<Value> {
    if !item["solution_space_lines"].is_null() {
        let n = item["solution_space_lines"]
            .as_u64()
            .filter(|&n| n <= 51)
            .ok_or_else(|| bad("本题留白须为 0–51 的整数行数。"))?;
        Ok(json!({"solution_space_lines":n}))
    } else if !item["solution_space"].is_null() {
        Ok(json!({"solution_space":cm(&item["solution_space"],0.)}))
    } else {
        Ok(json!({}))
    }
}
pub(super) fn save(c: &Connection, v: &Value) -> Result<Value> {
    let title = v["title"].as_str().unwrap_or("未命名试卷").trim();
    let subtitle = text(v, "subtitle").trim();
    let kind = v["paper_type"].as_str().unwrap_or("exam");
    if title.is_empty() || title.chars().count() > 200 || subtitle.chars().count() > 200 {
        return Err(bad("试卷标题不能为空，且标题与副标题均不能超过 200 字。"));
    }
    if !matches!(kind, "exam" | "quiz" | "exam_19") {
        return Err(bad("不支持的试卷模板。"));
    }
    let items = array(&v["questions"], 200)?;
    if items.is_empty() {
        return Err(bad("试卷中至少需要包含一道题目。"));
    }
    let mut meta = v
        .get("metadata")
        .filter(|x| x.is_object())
        .cloned()
        .unwrap_or_else(|| json!({}));
    for key in ["show_secret", "show_notice"] {
        meta[key] = v.get(key).cloned().unwrap_or(true.into())
    }
    meta["section_order"] = json!(sections(
        v.get("section_order").unwrap_or(&meta["section_order"])
    ));
    meta.as_object_mut().unwrap().remove("question_overrides");
    if let Some(value) = v.get("solution_space_default") {
        meta["solution_space_default"] = cm(value, if kind == "exam_19" { 0. } else { 7. });
    }
    let mut seen = HashSet::new();
    let mut rows = vec![];
    let mut total = 0;
    for item in items {
        let id = integer(&item["id"])?;
        let score = item.get("score").map(integer).transpose()?.unwrap_or(5);
        if id < 1 || !(0..=100).contains(&score) {
            return Err(bad("题目 ID 或分值不在有效范围内。"));
        }
        if !seen.insert(id) {
            return Err(bad("同一道题不能在一份试卷中重复出现。"));
        }
        let overrides = spacing(item)?;
        if overrides != json!({}) {
            meta["question_overrides"][id.to_string()] = overrides
        }
        rows.push((id, score));
        total += score;
    }
    store(c, title, subtitle, kind, total, meta, &rows)
}
fn store(
    c: &Connection,
    title: &str,
    subtitle: &str,
    kind: &str,
    total: i64,
    meta: Value,
    rows: &[(i64, i64)],
) -> Result<Value> {
    c.execute(
        "INSERT INTO papers(title,subtitle,paper_type,total_score,metadata_json,created_at)
        VALUES(?,?,?,?,?,strftime('%Y-%m-%d %H:%M:%f000','now'))",
        params![title, subtitle, kind, total, meta.to_string()],
    )?;
    let id = c.last_insert_rowid();
    for (pos, (qid, score)) in rows.iter().enumerate() {
        if c.execute(
            "UPDATE questions SET usage_count=coalesce(usage_count,0)+1 WHERE id=?",
            [qid],
        )? != 1
        {
            return Err(bad("试卷中包含已删除或不存在的题目。"));
        }
        c.execute(
            "INSERT INTO paper_questions(paper_id,question_id,order_index,score) VALUES(?,?,?,?)",
            params![id, qid, pos as i64 + 1, score],
        )?;
    }
    Ok(json!({"status":"success","message":"试卷保存成功！","paper_id":id}))
}
pub(super) fn delete(c: &Connection, id: i64) -> Result<Value> {
    c.execute(
        "UPDATE questions SET usage_count=max(0,usage_count-
        (SELECT count(*) FROM paper_questions WHERE paper_id=?1 AND question_id=questions.id))
        WHERE usage_count>0 AND id IN(SELECT question_id FROM paper_questions WHERE paper_id=?1)",
        [id],
    )?;
    if c.execute("DELETE FROM papers WHERE id=?", [id])? == 0 {
        return Err(error(404, "试卷不存在"));
    }
    Ok(success("试卷记录已成功删除"))
}
fn paper(r: &rusqlite::Row<'_>) -> rusqlite::Result<Value> {
    let raw: Option<String> = r.get(5)?;
    let meta: Value = raw
        .as_deref()
        .and_then(|v| serde_json::from_str(v).ok())
        .unwrap_or_default();
    let date: Option<String> = r.get(6)?;
    Ok(
        json!({"id":r.get::<_,i64>(0)?,"title":r.get::<_,String>(1)?,"subtitle":r.get::<_,Option<String>>(2)?,
        "paper_type":r.get::<_,Option<String>>(3)?,"total_score":r.get::<_,Option<i64>>(4)?,
        "metadata_json":raw,"show_secret":meta.get("show_secret").cloned().unwrap_or(true.into()),
        "show_notice":meta.get("show_notice").cloned().unwrap_or(true.into()),"section_order":sections(&meta["section_order"]),
        "created_at":date.map(|s|s.replace(' ',"T")+"Z")}),
    )
}
pub(super) fn list(c: &Connection) -> Result<Value> {
    let mut stmt=c.prepare("SELECT p.id,p.title,p.subtitle,p.paper_type,p.total_score,p.metadata_json,p.created_at,count(q.id)
        FROM papers p LEFT JOIN paper_questions q ON q.paper_id=p.id GROUP BY p.id ORDER BY p.created_at DESC")?;
    let rows = stmt
        .query_map([], |r| {
            let mut item = paper(r)?;
            item["question_count"] = r.get::<_, i64>(7)?.into();
            Ok(item)
        })?
        .collect::<rusqlite::Result<Vec<_>>>()?;
    Ok(json!({"status":"success","data":rows}))
}
pub(super) fn detail(c: &Connection, id: i64, active: &str) -> Result<Value> {
    let mut item = c
        .query_row(
            "SELECT id,title,subtitle,paper_type,total_score,metadata_json,created_at
        FROM papers WHERE id=?",
            [id],
            paper,
        )
        .optional()?
        .ok_or_else(|| error(404, "试卷不存在"))?;
    let meta: Value = serde_json::from_str(text(&item, "metadata_json")).unwrap_or_default();
    if let Some(v) = meta.get("solution_space_default") {
        item["solution_space_default"] = cm(
            v,
            if item["paper_type"] == "exam_19" {
                0.
            } else {
                7.
            },
        );
    }
    let mut stmt = c.prepare(
        "SELECT question_id,score FROM paper_questions WHERE paper_id=? ORDER BY order_index,id",
    )?;
    let mut questions = vec![];
    for row in stmt.query_map([id], |r| {
        Ok((r.get::<_, i64>(0)?, r.get::<_, Option<i64>>(1)?))
    })? {
        let (qid, score) = row?;
        let Some(mut q) = web::get(c, qid, active).map_err(|_| invalid())? else {
            continue;
        };
        for key in [
            "question_references",
            "seq_num",
            "version_code",
            "active_version_code",
            "curriculum_mappings",
        ] {
            if let Some(obj) = q.as_object_mut() {
                obj.remove(key);
            }
        }
        let mut entry =
            spacing(&meta["question_overrides"][qid.to_string()]).unwrap_or_else(|_| json!({}));
        entry["id"] = qid.into();
        entry["score"] = score.into();
        entry["question"] = q;
        questions.push(entry);
    }
    item["questions"] = questions.into();
    Ok(json!({"status":"success","data":item}))
}
pub(super) fn basket(c: &Connection, url: &str, active: &str) -> Result<Value> {
    let ids = url
        .split_once('?')
        .and_then(|(_, s)| s.split('&').find_map(|s| s.strip_prefix("ids=")))
        .unwrap_or("")
        .replace("%2C", ",")
        .replace("%2c", ",");
    let mut data = vec![];
    for id in ids.split(',').filter_map(|s| s.trim().parse::<i64>().ok()) {
        if let Some(mut q) = web::get(c, id, active).map_err(|_| invalid())? {
            if let Some(obj) = q.as_object_mut() {
                for key in ["version_code", "active_version_code", "curriculum_mappings"] {
                    obj.remove(key);
                }
            }
            data.push(q)
        }
    }
    Ok(json!({"status":"success","data":data}))
}

struct Slot {
    question: i64,
    score: i64,
    kind: String,
    number: Option<usize>,
}
fn number(slots: &mut [Slot], paper: &Value, meta: &Value) {
    let fixed = paper["paper_type"] == "exam_19";
    let standard = [
        "single_choice",
        "multi_choice",
        "fill_in_blank",
        "detailed_answer",
    ];
    let mut order = if fixed {
        vec![]
    } else {
        sections(&paper["section_order"])
    };
    order.extend(standard);
    if !fixed {
        order.extend(
            meta["question_types"]
                .as_array()
                .into_iter()
                .flatten()
                .filter_map(|s| s["value"].as_str()),
        );
    }
    let mut order: Vec<_> = order.into_iter().map(str::to_owned).collect();
    if !fixed {
        order.extend(slots.iter().map(|s| s.kind.clone()))
    }
    let mut seen = HashSet::new();
    let mut next = 1;
    for (index, kind) in order.into_iter().enumerate() {
        if kind.is_empty() || !seen.insert(kind.clone()) {
            continue;
        }
        if fixed {
            next = [1, 9, 12, 15][index]
        }
        for slot in slots.iter_mut().filter(|s| s.kind == kind) {
            slot.number = Some(next);
            next += 1;
        }
    }
}
fn affected(c: &Connection, id: i64, meta: &Value) -> Result<Vec<Value>> {
    let mut stmt=c.prepare("SELECT id,title,subtitle,paper_type,total_score,metadata_json,created_at
        FROM papers WHERE id IN (SELECT paper_id FROM paper_questions WHERE question_id=?) ORDER BY id")?;
    let mut result = vec![];
    for p in stmt.query_map([id], paper)? {
        let p = p?;
        let pid = integer(&p["id"])?;
        let mut items = c.prepare(
            "SELECT q.id,coalesce(pq.score,0),coalesce(nullif(q.question_type,''),'single_choice'),
            q.content FROM paper_questions pq JOIN questions q ON pq.question_id=q.id
            WHERE pq.paper_id=? ORDER BY pq.order_index,pq.id",
        )?;
        let mut slots = items
            .query_map([pid], |r| {
                let stem: String = r.get(3)?;
                Ok(Slot {
                    question: r.get(0)?,
                    score: r.get(1)?,
                    number: None,
                    kind: if stem
                        .trim_matches(|c: char| c.is_whitespace() || c == '\u{feff}')
                        .is_empty()
                    {
                        String::new()
                    } else {
                        r.get(2)?
                    },
                })
            })?
            .collect::<rusqlite::Result<Vec<_>>>()?;
        number(&mut slots, &p, meta);
        let mut questions = vec![];
        let mut total = 0;
        for (pos, s) in slots.into_iter().enumerate() {
            if s.question == id {
                questions.push(json!({"number":s.number,"position":pos+1,"score":s.score}))
            } else {
                total += s.score
            }
        }
        result.push(
            json!({"paper_id":pid,"title":p["title"],"total_before":p["total_score"],
            "total_after":total,"questions":questions}),
        );
    }
    Ok(result)
}
pub(super) fn impact(c: &Connection, id: i64, meta: &Value, active: &str) -> Result<Value> {
    let q = web::get(c, id, active)
        .map_err(|_| invalid())?
        .ok_or_else(missing)?;
    let papers = affected(c, id, meta)?;
    let mut stmt = c.prepare(
        "SELECT source_question_id,field,start,end,field_sha256 FROM question_references
        WHERE target_question_id=?1 AND source_question_id<>?1 ORDER BY id",
    )?;
    let refs = stmt
        .query_map([id], |r| {
            Ok((
                r.get::<_, i64>(0)?,
                r.get::<_, String>(1)?,
                r.get::<_, i64>(2)?,
                r.get::<_, i64>(3)?,
                r.get::<_, String>(4)?,
            ))
        })?
        .collect::<rusqlite::Result<Vec<_>>>()?;
    let before = c.query_row(
        "SELECT created_at,content,answer_markdown,review,source FROM questions WHERE id=?",
        [id],
        |r| {
            let created: Option<String> = r.get(0)?;
            Ok(json!([
                id,
                created.map(|d| d.replace(' ', "T").trim_end_matches(".000000").to_owned()),
                r.get::<_, String>(1)?,
                r.get::<_, Option<String>>(2)?,
                r.get::<_, Option<String>>(3)?,
                r.get::<_, Option<String>>(4)?,
                papers,
                refs
            ]))
        },
    )?;
    Ok(
        json!({"papers":papers,"reference_count":refs.len(),"referencing_question_count":
        refs.iter().map(|v|v.0).collect::<HashSet<_>>().len(),"revision":hash(before.to_string()),"seq_num":q["seq_num"]}),
    )
}
