use super::*;
use std::borrow::Cow;

const QUEUE_PREFIX: &str = "native-queue:";
const QUEUE_TASK_FIELD: &str = "native_queue_task_id";
const QUEUE_CARD_FIELD: &str = "native_queue_card_index";

fn queue_key(task: &str) -> Result<String> {
    if !uuid::Uuid::parse_str(task).is_ok_and(|id| id.to_string() == task) {
        return Err(invalid());
    }
    Ok(format!("{QUEUE_PREFIX}{task}"))
}

pub(super) fn has_queue_fields(v: &Value) -> bool {
    v.get(QUEUE_TASK_FIELD).is_some() || v.get(QUEUE_CARD_FIELD).is_some()
}

fn queue_index(v: &Value) -> Result<usize> {
    v.as_u64()
        .and_then(|n| usize::try_from(n).ok())
        .or_else(|| {
            let s = v.as_str()?;
            let n = s.parse::<usize>().ok()?;
            (n.to_string() == s).then_some(n)
        })
        .filter(|n| *n < 500)
        .ok_or_else(invalid)
}

pub(in crate::library) fn saved_queue_cards(root: &Project, task: &str) -> Result<Value> {
    let key = queue_key(task)?;
    let db = ReadOnlyDatabase::open(root.database()).map_err(|_| invalid())?;
    let mut statement = db.connection().prepare(
        "SELECT card_id,question_id FROM document_import_receipts WHERE project_id=? LIMIT 501",
    )?;
    let rows = statement.query_map([&key], |row| {
        Ok((row.get::<_, String>(0)?, row.get::<_, Option<i64>>(1)?))
    })?;
    let mut saved = serde_json::Map::new();
    for row in rows {
        let (card, question) = row?;
        queue_index(&Value::from(card.as_str()))?;
        saved.insert(card, json!(question));
    }
    Ok(Value::Object(saved))
}

pub(super) struct Receipt<'a> {
    project: Cow<'a, str>,
    card: Cow<'a, str>,
    digest: String,
    revision: i64,
    pub replay: Option<i64>,
}
impl<'a> Receipt<'a> {
    pub fn check(c: &Connection, root: &Project, v: &'a Value) -> Result<Option<Self>> {
        if has_queue_fields(v) {
            return Self::check_queue(c, root, v).map(Some);
        }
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
            project: Cow::Borrowed(project),
            card: Cow::Borrowed(card),
            digest: digest(v)?,
            revision,
            replay: None,
        };
        if let Some((saved, qid)) = receipt.previous(c)? {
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

    fn check_queue(c: &Connection, root: &Project, v: &Value) -> Result<Self> {
        if [
            "import_project_id",
            "import_card_id",
            "import_draft_revision",
        ]
        .iter()
        .any(|key| v.get(key).is_some())
        {
            return Err(invalid());
        }
        let task = text(v, QUEUE_TASK_FIELD);
        let key = queue_key(task)?;
        let index = queue_index(&v[QUEUE_CARD_FIELD])?;
        // A native queue result is immutable. The first explicit save may
        // include corrections; replays must match that correction's contents,
        // not the machine draft. Keep this namespace distinct from legacy GUIDs.
        let payload = hash(
            json!([
                digest(v)?,
                text(v, "expected_version_code").trim().to_ascii_uppercase()
            ])
            .to_string(),
        );
        let mut receipt = Self {
            project: Cow::Owned(key),
            card: Cow::Owned(index.to_string()),
            digest: payload,
            revision: 0,
            replay: None,
        };
        if let Some((saved, qid)) = receipt.previous(c)? {
            let id =
                qid.ok_or_else(|| error(410, "这张队列题卡对应的题目已被删除，未重复新建。"))?;
            if saved != receipt.digest {
                return Err(error(409, "这张队列题卡已经入库；修改后请编辑原题。"));
            }
            receipt.replay = Some(id);
        } else {
            transport::validated_queue_card(root, task, index)?;
        }
        Ok(receipt)
    }

    fn previous(&self, c: &Connection) -> Result<Option<(String, Option<i64>)>> {
        Ok(c.query_row(
            "SELECT payload_sha256,question_id FROM document_import_receipts
             WHERE project_id=? AND card_id=?",
            params![self.project.as_ref(), self.card.as_ref()],
            |r| Ok((r.get(0)?, r.get(1)?)),
        )
        .optional()?)
    }

    pub fn record(self, c: &Connection, id: i64) -> Result<()> {
        c.execute("INSERT INTO document_import_receipts(project_id,card_id,payload_sha256,draft_revision,question_id,created_at)
            VALUES(?,?,?,?,?,CURRENT_TIMESTAMP)",params![self.project.as_ref(),self.card.as_ref(),self.digest,self.revision,id])?;
        Ok(())
    }
    fn verify_draft(&self, root: &Project) -> Result<()> {
        let stale = || error(409, "工程题卡内容已变化，请先保存并重新核对后入库。");
        let directory = mathbank_document::DocumentPaths::from(root)
            .projects
            .join(self.project.as_ref());
        let read = |name: &str, limit: u64| -> Result<Vec<u8>> {
            mathbank_core::files::read(&directory.join(name), limit).map_err(|_| stale())
        };
        let manifest: Value =
            serde_json::from_slice(&read("manifest.json", 4 << 20)?).map_err(|_| stale())?;
        if manifest["schema"] != 1
            || manifest["project_id"] != self.project.as_ref()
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
            .filter(|q| q["project_card_id"] == self.card.as_ref());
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
