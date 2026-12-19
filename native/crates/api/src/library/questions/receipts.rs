use super::*;
pub(super) struct Receipt<'a> {
    project: &'a str,
    card: &'a str,
    digest: String,
    revision: i64,
    pub replay: Option<i64>,
}
impl<'a> Receipt<'a> {
    pub fn check(c: &Connection, root: &Project, v: &'a Value) -> Result<Option<Self>> {
        let project = text(v, "import_project_id");
        if project.is_empty() {
            return Ok(None);
        }
        let card = text(v, "import_card_id");
        let revision = integer(&v["import_draft_revision"])?;
        if card.is_empty()
            || card.chars().count() > 160
            || revision < 0
            || uuid::Uuid::parse_str(project).is_err()
            || project.len() != 36
        {
            return Err(invalid());
        }
        let mut receipt = Self {
            project,
            card,
            digest: digest(v)?,
            revision,
            replay: None,
        };
        let prior = c
            .query_row(
                "SELECT payload_sha256,question_id FROM document_import_receipts
            WHERE project_id=? AND card_id=?",
                params![project, card],
                |r| Ok((r.get::<_, String>(0)?, r.get::<_, Option<i64>>(1)?)),
            )
            .optional()?;
        if let Some((saved, qid)) = prior {
            if saved != receipt.digest {
                return Err(error(409, "该工程题卡已经入库；修改后请编辑原题。"));
            }
            receipt.replay = Some(
                qid.ok_or_else(|| error(410, "这张工程题卡对应的题目已被删除，未重复新建。"))?,
            );
        } else {
            receipt.verify_draft(root)?;
        }
        Ok(Some(receipt))
    }
    pub fn record(self, c: &Connection, id: i64) -> Result<()> {
        c.execute("INSERT INTO document_import_receipts(project_id,card_id,payload_sha256,draft_revision,question_id,created_at)
            VALUES(?,?,?,?,?,CURRENT_TIMESTAMP)",params![self.project,self.card,self.digest,self.revision,id])?;
        Ok(())
    }
    fn verify_draft(&self, root: &Project) -> Result<()> {
        let stale = || error(409, "工程题卡内容已变化，请先保存并重新核对后入库。");
        let directory = mathbank_document::DocumentPaths::from(root)
            .projects
            .join(self.project);
        let read = |name: &str, limit: u64| -> Result<Vec<u8>> {
            mathbank_core::files::read(&directory.join(name), limit).map_err(|_| stale())
        };
        let manifest: Value =
            serde_json::from_slice(&read("manifest.json", 4 << 20)?).map_err(|_| stale())?;
        if manifest["schema"] != 1
            || manifest["project_id"] != self.project
            || manifest["revision"]
                .as_i64()
                .is_none_or(|r| r < self.revision)
        {
            return Err(stale());
        }
        let blob = if manifest["draft"].is_null() {
            &manifest["baseline"]
        } else {
            &manifest["draft"]
        };
        let file = text(blob, "file");
        if !regex::Regex::new(r"^(?:draft|baseline)-[0-9a-f]{32}\.json$")
            .unwrap()
            .is_match(file)
        {
            return Err(stale());
        }
        let data = read(file, 32 << 20)?;
        if blob["bytes"] != data.len() || blob["sha256"] != hash(&data) {
            return Err(stale());
        }
        let draft: Value = serde_json::from_slice(&data).map_err(|_| stale())?;
        let mut matches = array(&draft["questions"], 10000)?
            .iter()
            .filter(|q| q["project_card_id"] == self.card);
        if digest(matches.next().ok_or_else(stale)?)? != self.digest || matches.next().is_some() {
            return Err(stale());
        }
        Ok(())
    }
}
fn digest(v: &Value) -> Result<String> {
    let mut data = json!({});
    for k in [
        "content",
        "answer_markdown",
        "question_type",
        "difficulty",
        "source",
        "review",
        "category_compulsory",
        "category_chapter",
        "category_knowledge",
        "tikz_code",
        "tikz_reference_image_path",
        "tags",
        "related_question_id",
    ] {
        data[k] = if k == "related_question_id" && v[k].as_i64().is_some_and(|n| n != 0) {
            v[k].to_string().into()
        } else {
            text(v, k).trim().into()
        };
    }
    for k in [
        "image_paths",
        "content_tikz_assets",
        "answer_tikz_assets",
        "image_layouts",
        "sub_knowledge",
        "knowledge_points",
    ] {
        data[k] = if v[k].is_null() || v[k] == "" {
            if k == "image_layouts" {
                json!({})
            } else {
                json!([])
            }
        } else {
            decode(&v[k])?
        };
    }
    if data["image_paths"]
        .as_array()
        .is_none_or(|a| a.iter().any(|x| !x.is_string()))
    {
        return Err(invalid());
    }
    let mut seen = HashSet::new();
    data["image_paths"]
        .as_array_mut()
        .ok_or_else(invalid)?
        .retain(|v| seen.insert(v.clone()));
    for (k, default) in [("figure_align", "right"), ("figure_size", "auto")] {
        data[k] = v[k]
            .as_str()
            .filter(|s| !s.is_empty())
            .unwrap_or(default)
            .into();
    }
    data["figure_align_custom"] = boolean(&v["figure_align_custom"])?.into();
    if let Some(asset) = data["content_tikz_assets"].get(0).cloned() {
        data["tikz_code"] = text(&asset, "tikz_code").into();
        data["tikz_reference_image_path"] = text(&asset, "reference_image_path").into();
    }
    data.sort_all_objects();
    Ok(hash(data.to_string()))
}
