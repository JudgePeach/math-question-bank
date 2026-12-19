//! Append-only import of a validated sharing archive. Never resolve citations
//! against the recipient's numbering, even when old and new IDs coincide.
use super::*;
use mathbank_assets::Assets;
use mathbank_backup::{share, BackupPaths};
use mathbank_core::files;
use std::{
    io::{BufRead, BufReader, Seek, Write},
    path::{Path, PathBuf},
};
use uuid::Uuid;
mod selector;
mod sync_export;
mod task_contract;
mod tasks;

type Names = HashMap<String, String>;
fn disk(_: std::io::Error) -> Problem {
    error(503, "无法写入分享包临时文件，请检查磁盘空间")
}
fn package(e: mathbank_backup::Failure) -> Problem {
    bad(&e.to_string())
}
fn uid() -> String {
    Uuid::new_v4().simple().to_string()
}
fn value<'a>(q: &'a Value, k: &str) -> Option<&'a str> {
    q.get(k).map_or(Some(""), Value::as_str)
}
fn rows<'a>(q: &'a Value, k: &str) -> &'a [Value] {
    q[k].as_array().map_or(&[], Vec::as_slice)
}

fn rewrite(s: &str, names: &Names) -> (String, Vec<(i64, i64)>) {
    let mut output = String::with_capacity(s.len());
    let mut last = 0;
    let mut offsets = Vec::new();
    let mut pos = 0;
    for (left, right) in mathbank_search::reader::image_spans(s, false) {
        let Some(new) = names.get(&s[left..right]) else {
            continue;
        };
        output.push_str(&s[last..left]);
        output.push_str(new);
        pos += s[last..right].chars().count() as i64;
        offsets.push((
            pos,
            new.chars().count() as i64 - s[left..right].chars().count() as i64,
        ));
        last = right;
    }
    output.push_str(&s[last..]);
    (output, offsets)
}
fn remap(q: &mut Value, names: &Names) -> Result<()> {
    for field in [
        "image_paths",
        "content_tikz_assets",
        "answer_tikz_assets",
        "curriculum_mappings",
        "knowledge_points",
        "question_references",
    ] {
        if q.get(field).is_none() {
            q[field] = json!([]);
        }
    }
    if q.get("image_layouts").is_none() {
        q["image_layouts"] = json!({})
    }
    for k in ["content", "answer_markdown", "review"] {
        let source = text(q, k).to_owned();
        let (output, offsets) = rewrite(&source, names);
        if output == source {
            continue;
        }
        let old = hash(&source);
        let new = hash(&output);
        let chars: Vec<_> = output.chars().collect();
        for r in q["question_references"]
            .as_array_mut()
            .ok_or_else(invalid)?
        {
            if r["field"] != k {
                continue;
            }
            for key in ["start", "end"] {
                let index = integer(&r[key])?;
                let delta = offsets
                    .iter()
                    .filter(|(end, _)| *end <= index)
                    .map(|(_, d)| d)
                    .sum::<i64>();
                r[key] = (index + delta).into();
            }
            if r["field_sha256"] == old {
                let a = (integer(&r["start"])? as usize).min(chars.len());
                let b = (integer(&r["end"])? as usize).min(chars.len());
                r["prefix"] = chars[a.saturating_sub(24)..a]
                    .iter()
                    .collect::<String>()
                    .into();
                r["suffix"] = chars[b..(b + 24).min(chars.len())]
                    .iter()
                    .collect::<String>()
                    .into();
                r["field_sha256"] = new.as_str().into();
            }
        }
        for p in q["knowledge_points"].as_array_mut().ok_or_else(invalid)? {
            if !matches!(
                (k, text(p, "evidence_source")),
                ("answer_markdown", "answer_markdown") | ("review", "review_markdown")
            ) {
                continue;
            }
            let quote = text(p, "evidence");
            if !quote.is_empty() && source.contains(quote) {
                let (updated, changes) = rewrite(quote, names);
                if !changes.is_empty() && output.contains(&updated) {
                    p["evidence"] = updated.into();
                }
            }
        }
        q[k] = output.into();
    }
    let replace = |v: &mut Value| -> Result<()> {
        if let Some(path) = v.as_str().filter(|s| !s.is_empty()) {
            *v = names.get(path.trim()).ok_or_else(invalid)?.as_str().into();
        }
        Ok(())
    };
    for v in q["image_paths"].as_array_mut().ok_or_else(invalid)? {
        replace(v)?;
    }
    replace(&mut q["tikz_reference_image_path"])?;
    for k in ["content_tikz_assets", "answer_tikz_assets"] {
        for row in q[k].as_array_mut().ok_or_else(invalid)? {
            for path in ["image_path", "reference_image_path"] {
                if let Some(v) = row.get_mut(path) {
                    replace(v)?
                }
            }
        }
    }
    let mut layouts = json!({});
    for (key, layout) in q["image_layouts"].as_object().ok_or_else(invalid)? {
        let short = key
            .trim_start_matches('/')
            .trim_start_matches("static/")
            .trim_start_matches("uploads/");
        let mapped = names
            .get(&format!("/static/uploads/{short}"))
            .and_then(|s| s.strip_prefix("/static/uploads/"))
            .unwrap_or(key);
        layouts[mapped] = layout.clone();
    }
    q["image_layouts"] = layouts;
    Ok(())
}
fn point(c: &Connection, p: &Value, codes: &mut Names) -> Result<String> {
    let old = text(p, "code");
    if let Some(code) = codes.get(old) {
        return Ok(code.to_owned());
    }
    let mut p = p.clone();
    for k in ["aliases", "curriculum_paths"] {
        if p[k].is_null() {
            p[k] = json!([])
        }
    }
    let local = old.starts_with("local:");
    let existing = c
        .query_row(
            "SELECT name,original_name,source,aliases FROM knowledge_points WHERE code=?",
            [old],
            |r| {
                Ok((
                    r.get::<_, String>(0)?,
                    r.get::<_, String>(1)?,
                    r.get::<_, String>(2)?,
                    r.get::<_, String>(3)?,
                ))
            },
        )
        .optional()?;
    if let Some((name, original, source, aliases)) = existing {
        if (local || source == "local")
            && (p["name"] != name
                || p["original_name"] != original
                || p["source"] != source
                || p["aliases"] != decode(&aliases.into())?
                || p["curriculum_paths"] != mathbank_search::catalog::curriculum_paths(c, old)?)
        {
            p["code"] = format!("local:{}", uid()).into();
            knowledge::insert(c, &p)?;
        }
    } else {
        knowledge::insert(c, &p)?;
    }
    let new = text(&p, "code").to_owned();
    codes.insert(old.into(), new.clone());
    Ok(new)
}
fn mirrors(q: &mut Value, active: &str) -> Result<()> {
    let source = text(q, "active_version_code").to_owned();
    let old = json!({"version_code":source,"compulsory":value(q,"category_compulsory"),
        "chapter":value(q,"category_chapter"),"knowledge":value(q,"category_knowledge"),"sub_knowledge":q["sub_knowledge"]});
    let paths = q["curriculum_mappings"]
        .as_array_mut()
        .ok_or_else(invalid)?;
    if !paths.iter().any(|p| p["version_code"] == source) {
        paths.push(old);
    }
    if !paths.iter().any(|p| p["version_code"] == active) {
        paths.push(json!({"version_code":active,"compulsory":"","chapter":"","knowledge":"","sub_knowledge":[]}));
    }
    let mirror = paths
        .iter()
        .find(|m| m["version_code"] == active)
        .ok_or_else(invalid)?
        .clone();
    for field in ["compulsory", "chapter", "knowledge"] {
        q[format!("category_{field}")] = json!(value(&mirror, field));
    }
    Ok(())
}
fn insert(
    c: &Connection,
    q: &Value,
    order: Option<i64>,
    group: &str,
    codes: &mut Names,
) -> Result<i64> {
    let created = q["created_at"]
        .as_str()
        .map(share::created_at)
        .transpose()
        .map_err(package)?;
    c.prepare_cached("INSERT INTO questions(display_order,content,question_type,category_compulsory,category_chapter,
        category_knowledge,difficulty,source,answer_markdown,review,association_group_id,image_paths,tikz_code,
        tikz_reference_image_path,content_tikz_assets,answer_tikz_assets,figure_align,figure_align_custom,
        figure_size,image_layouts,tags,usage_count,created_at)
        VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,0,coalesce(?,strftime('%Y-%m-%d %H:%M:%f000','now')))")?
        .execute(params![order,text(q,"content"),text(q,"question_type"),value(q,"category_compulsory"),
            value(q,"category_chapter"),value(q,"category_knowledge"),text(q,"difficulty"),text(q,"source"),
            text(q,"answer_markdown"),text(q,"review"),group,q["image_paths"].to_string(),text(q,"tikz_code"),
            text(q,"tikz_reference_image_path"),q["content_tikz_assets"].to_string(),q["answer_tikz_assets"].to_string(),
            q["figure_align"].as_str().unwrap_or("right"),q["figure_align_custom"].as_bool().unwrap_or(false),
            q["figure_size"].as_str().unwrap_or("auto"),q["image_layouts"].to_string(),text(q,"tags"),created])?;
    let id = c.last_insert_rowid();
    for path in rows(q, "curriculum_mappings") {
        c.prepare_cached("INSERT INTO question_curriculums(question_id,version_code,compulsory,chapter,knowledge) VALUES(?,?,?,?,?)")?
            .execute(params![id,text(path,"version_code"),value(path,"compulsory"),value(path,"chapter"),value(path,"knowledge")])?;
        let cid = c.last_insert_rowid();
        let mut seen = HashSet::new();
        for item in rows(path, "sub_knowledge") {
            let keys = ["compulsory", "chapter", "knowledge"].map(|k| text(item, k).trim());
            if seen.insert(keys) {
                c.prepare_cached("INSERT INTO question_sub_knowledge(curriculum_id,compulsory,chapter,knowledge,position) VALUES(?,?,?,?,?)")?
                    .execute(params![cid,keys[0],keys[1],keys[2],seen.len() as i64-1])?;
            }
        }
    }
    for (pos, p) in rows(q, "knowledge_points").iter().enumerate() {
        let code = point(c, p, codes)?;
        c.prepare_cached("INSERT INTO question_knowledge_points(question_id,point_code,role,status,position,scope,evidence_source,evidence,reason,origin)
             VALUES(?,?,?,?,?,?,?,?,?,?)")?.execute(params![id,code,text(p,"role"),text(p,"status"),
             p["position"].as_i64().unwrap_or(pos as i64),p["scope"].to_string(),p["evidence_source"].to_string(),
             p["evidence"].to_string(),p["reason"].to_string(),p["origin"].to_string()])?;
    }
    for label in rows(q, "source_labels") {
        c.prepare_cached("INSERT INTO question_source_labels(question_id,book_key,label_key,original_label) VALUES(?,?,?,?)")?
            .execute(params![id,text(label,"book_key"),text(label,"label_key"),text(label,"original_label")])?;
    }
    Ok(id)
}
fn bind(c: &Connection, id: i64, r: &Value, ids: &HashMap<i64, i64>) -> Result<()> {
    let old = r["target_question_id"].as_i64();
    let target = old.and_then(|key| ids.get(&key));
    let (state, reason) = if old.is_some() && target.is_none() {
        ("unresolved", "target_outside_share")
    } else {
        (text(r, "resolution_state"), text(r, "reason"))
    };
    c.prepare_cached("INSERT INTO question_references(source_question_id,target_question_id,field,start,end,text,label_key,book_key,field_sha256,prefix,suffix,resolution_state,reason)
        VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)")?.execute(params![id,target,text(r,"field"),integer(&r["start"])?,integer(&r["end"])?,
            text(r,"text"),text(r,"label_key"),text(r,"book_key"),text(r,"field_sha256"),text(r,"prefix"),text(r,"suffix"),state,reason])?;
    Ok(())
}
struct Installed {
    paths: Vec<PathBuf>,
    retain: bool,
}
impl Drop for Installed {
    fn drop(&mut self) {
        if !self.retain {
            for path in &self.paths {
                let _ = fs::remove_file(path);
            }
        }
    }
}
impl Library {
    pub fn derive_files(&self) -> Result<Value> {
        let _gate = self.lifecycle.lock().map_err(|_| error(503, "题库忙"))?;
        let meta = self.metadata()?;
        mathbank_backup::derived::export(&self.project, &meta, text(&meta, "curriculum_version"))
            .map_err(package)
    }
    pub fn import_share(&self, path: &Path, confirm: Option<&str>) -> Result<Value> {
        self.checked_import(path, confirm, None)
    }
    fn checked_import(
        &self,
        path: &Path,
        confirm: Option<&str>,
        expected: Option<&str>,
    ) -> Result<Value> {
        let _gate = self.lifecycle.lock().map_err(|_| error(503, "题库忙"))?;
        let uploads = Assets::from(&self.project).uploads;
        files::descend(self.project.root(), &uploads, true).map_err(disk)?;
        let input = share::prepare(path, &uploads).map_err(package)?;
        let digest = text(&input.summary, "archive_sha256");
        let exists = |c: &Connection| {
            c.query_row(
                "SELECT EXISTS(SELECT 1 FROM library_import_receipts WHERE archive_sha256=?)",
                [digest],
                |r| r.get::<_, bool>(0),
            )
        };
        if confirm.is_some_and(|s| s != digest) || expected.is_some_and(|s| s != digest) {
            return Err(bad("分享包与确认的摘要不一致"));
        }
        self.writer.write::<_, Problem>(|c| {
            if confirm.is_none() && exists(c)? {
                let mut conflict = error(409, "该分享包已导入，需明确确认是否再次导入");
                conflict.1["archive_sha256"] = digest.into();
                conflict.1["code"] = "repeat_import".into();
                return Err(conflict);
            }
            Ok(())
        })?;
        let version = self.metadata()?["curriculum_version"]
            .as_str()
            .ok_or_else(invalid)?
            .to_owned();
        let dir = BackupPaths::from(&self.project).pre_restore;
        files::descend(self.project.root(), &dir, true).map_err(disk)?;
        let backup = format!("before-share-{}.zip", uid());
        mathbank_backup::full::create(&self.project, &dir.join(&backup), false).map_err(package)?;
        let mut names = Names::new();
        let mut installed = Installed {
            paths: vec![],
            retain: false,
        };
        for picture in input.images {
            let dest = uploads.join(&picture.filename);
            let new = format!("/static/uploads/{}", picture.filename);
            picture
                .file
                .persist_noclobber(&dest)
                .map_err(|e| disk(e.error))?;
            installed.paths.push(dest);
            names.insert(picture.url.trim_start_matches('/').into(), new.clone());
            names.insert(picture.url, new);
        }
        files::sync_directory(&uploads).map_err(disk)?;
        let mut links = tempfile::tempfile().map_err(disk)?;
        let mut ids = HashMap::new();
        let result=self.writer.write::<_,Problem>(|c|{
            let order:Option<i64>=c.query_row("SELECT CASE WHEN count(display_order)>0 THEN max(coalesce(display_order,id))+1 END FROM questions",[],|r|r.get(0))?;
            let mut groups=Names::new();
            let mut codes=Names::new();
            for line in BufReader::new(input.records).lines(){
                let mut q:Value=serde_json::from_str(&line.map_err(disk)?).map_err(|_|invalid())?;
                remap(&mut q,&names)?;
                mirrors(&mut q,&version)?;
                let source=text(&q,"association_group_id");
                let group=if source.is_empty(){""}else{groups.entry(source.into()).or_insert_with(uid).as_str()};
                let position=order.map(|n|n.checked_add(ids.len() as i64).ok_or_else(invalid)).transpose()?;
                let id=insert(c,&q,position,group,&mut codes)?;
                ids.insert(integer(&q["id"])?,id);
                let (fp,_)=questions::duplicates::prepare(self,&q,false)?;
                questions::store_fingerprint(c,id,&fp)?;
                for r in rows(&q,"question_references"){writeln!(links,"{}",json!([id,r])).map_err(disk)?;}
            }
            if input.summary["question_count"]!=ids.len(){return Err(invalid())}
            links.rewind().map_err(disk)?;
            for line in BufReader::new(links).lines(){
                let (id,r):(i64,Value)=serde_json::from_str(&line.map_err(disk)?).map_err(|_|invalid())?;
                bind(c,id,&r,&ids)?;
            }
            c.execute("INSERT INTO library_import_receipts(archive_sha256,imported_at,question_count)
                VALUES(?,strftime('%Y-%m-%d %H:%M:%f000','now'),?) ON CONFLICT(archive_sha256)
                DO UPDATE SET imported_at=excluded.imported_at,question_count=excluded.question_count",
                params![digest,ids.len() as i64])?;
            // From this point a commit error has an ambiguous outcome. Only a
            // second snapshot proving the absence of every row permits cleanup.
            installed.retain=true;
            Ok(json!({"imported_count":ids.len(),"image_count":installed.paths.len(),"id_map":ids,
                      "archive_sha256":digest,"backup":backup,"backup_path":format!("data_backup/pre_restore/{backup}"),"active_version_code":version,"backup_warnings":[],"status":"success"}))
        });
        if result.is_err() && installed.retain {
            if let Ok(db) = ReadOnlyDatabase::open(self.project.database()) {
                installed.retain = !ids.values().all(|id| {
                    db.connection()
                        .query_row(
                            "SELECT NOT EXISTS(SELECT 1 FROM questions WHERE id=?)",
                            [id],
                            |r| r.get::<_, bool>(0),
                        )
                        .unwrap_or(false)
                });
            }
        }
        if result.is_err() && installed.retain {
            let mut unknown = error(503, "提交状态未知，请先核对原任务和题库，勿直接重试");
            unknown.1["code"] = "commit_unknown".into();
            return Err(unknown);
        }
        result
    }
}
