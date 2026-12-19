//! Legacy synchronous web export, separate from desktop IPC and durable
//! transfer tasks. One snapshot binds selection and archive serialization.
use super::*;
use rusqlite::params_from_iter;
use std::sync::atomic::{AtomicBool, Ordering};

pub(crate) struct VerifiedSyncExport {
    pub file: fs::File,
    pub len: u64,
    pub count: u64,
    pub sha256: String,
}
const MAX_QUESTIONS: usize = 50_000;
const FAILED: &str = "题库分享包生成失败，请检查图片文件和本地存储空间。";
fn stopped(cancel: &AtomicBool) -> Result<()> {
    if cancel.load(Ordering::Acquire) {
        Err(error(499, "下载已取消。"))
    } else {
        Ok(())
    }
}
fn options(v: &Value) -> Result<(Option<Vec<i64>>, Vec<String>)> {
    let v = v
        .as_object()
        .ok_or_else(|| error(422, "题库分享导出请求须为 JSON 对象。"))?;
    if v.keys()
        .any(|k| !matches!(k.as_str(), "source_keywords" | "question_ids"))
    {
        return Err(bad("题库分享导出参数无效"));
    }
    let raw = v
        .get("question_ids")
        .map(|v| v.as_array().ok_or_else(|| bad("勾选题目须为 ID 列表")))
        .transpose()?;
    let mut words = Vec::new();
    if let Some(value) = v.get("source_keywords").filter(|v| !v.is_null()) {
        for item in value
            .as_array()
            .filter(|a| a.len() <= 50)
            .ok_or_else(|| bad("来源筛选最多支持 50 个关键词"))?
        {
            let word = item
                .as_str()
                .filter(|s| !s.contains('\0') && s.chars().count() <= 200)
                .map(str::trim)
                .filter(|s| !s.is_empty())
                .ok_or_else(|| bad("分享包 来源关键词 格式无效"))?;
            if !words.iter().any(|s| s == word) {
                words.push(word.to_owned());
            }
        }
    }
    let ids = raw
        .map(|ids| {
            let mut seen = HashSet::new();
            let bad_ids = || bad("勾选题目须为不重复的正整数 ID 列表，最多 50000 道");
            if ids.is_empty() || ids.len() > MAX_QUESTIONS {
                return Err(bad_ids());
            }
            ids.iter()
                .map(|v| {
                    v.as_i64()
                        .filter(|n| *n > 0 && seen.insert(*n))
                        .ok_or_else(bad_ids)
                })
                .collect::<Result<Vec<_>>>()
        })
        .transpose()?;
    if ids.is_some() && !words.is_empty() {
        return Err(bad("勾选题目不能同时使用来源筛选"));
    }
    Ok((ids, words))
}
fn select(
    c: &Connection,
    selected: Option<Vec<i64>>,
    words: Vec<String>,
    cancel: &AtomicBool,
) -> Result<Vec<i64>> {
    if let Some(ids) = selected {
        let mut missing = vec![];
        for batch in ids.chunks(200) {
            stopped(cancel)?;
            let placeholders = vec!["?"; batch.len()].join(",");
            let existing = c
                .prepare(&format!(
                    "SELECT id FROM questions WHERE id IN ({placeholders})"
                ))?
                .query_map(params_from_iter(batch), |r| r.get::<_, i64>(0))?
                .collect::<rusqlite::Result<HashSet<_>>>()?;
            missing.extend(
                batch
                    .iter()
                    .filter(|n| !existing.contains(n))
                    .take(20usize.saturating_sub(missing.len()))
                    .map(ToString::to_string),
            );
            if missing.len() == 20 {
                break;
            }
        }
        if !missing.is_empty() {
            return Err(bad(&format!(
                "勾选的题目已不存在（ID：{}），请刷新后重新选择",
                missing.join("、")
            )));
        }
        return Ok(ids);
    }
    let mut sql = String::from("SELECT id FROM questions");
    if !words.is_empty() {
        sql.push_str(" WHERE ");
        sql.push_str(&vec!["source LIKE ? ESCAPE '!'"; words.len()].join(" OR "));
    }
    sql.push_str(" ORDER BY coalesce(display_order,id),id LIMIT 50001");
    let like = words.iter().map(|s| {
        format!(
            "%{}%",
            s.replace('!', "!!").replace('%', "!%").replace('_', "!_")
        )
    });
    let mut stmt = c.prepare(&sql)?;
    let mut rows = stmt.query(params_from_iter(like))?;
    let mut result = vec![];
    while let Some(r) = rows.next()? {
        if result.len() % 200 == 0 {
            stopped(cancel)?;
        }
        result.push(r.get(0)?);
    }
    if result.is_empty() || result.len() > MAX_QUESTIONS {
        return Err(bad("分享包没有题目，或题目数量超过上限"));
    }
    Ok(result)
}
impl Library {
    pub(crate) fn open_http_sync_export(
        &self,
        input: &Value,
        cancel: &AtomicBool,
    ) -> Result<VerifiedSyncExport> {
        let (selected, words) = options(input)?;
        stopped(cancel)?;
        let _gate = loop {
            stopped(cancel)?;
            match self.lifecycle.try_lock() {
                Ok(guard) => break guard,
                Err(std::sync::TryLockError::WouldBlock) => {
                    std::thread::sleep(std::time::Duration::from_millis(15))
                }
                Err(_) => return Err(error(500, FAILED)),
            }
        };
        let db = ReadOnlyDatabase::open(self.project.database()).map_err(|_| error(500, FAILED))?;
        let ids = select(db.connection(), selected, words, cancel).map_err(|e| {
            if e.0 == 500 {
                error(500, FAILED)
            } else {
                e
            }
        })?;
        let meta = self.metadata().map_err(|_| error(500, FAILED))?;
        let scratch = self.project.state().join("native-web-share");
        files::descend(self.project.root(), &scratch, true).map_err(|_| error(500, FAILED))?;
        let generated = share::export_anonymous(
            &self.project,
            &scratch,
            &db,
            text(&meta, "curriculum_version"),
            &ids,
            &|| cancel.load(Ordering::Acquire),
        );
        stopped(cancel)?;
        let (file, summary) = generated.map_err(|e| match e {
            mathbank_backup::Failure::Missing => {
                bad("导出图片不存在或超过安全大小，请核对本地文件和外置存储。")
            }
            mathbank_backup::Failure::Invalid | mathbank_backup::Failure::Json(_) => {
                bad("导出分享包内容无效或超过安全大小。")
            }
            _ => error(500, FAILED),
        })?;
        let count = summary["question_count"]
            .as_u64()
            .filter(|n| *n == ids.len() as u64)
            .ok_or_else(|| error(500, FAILED))?;
        let sha256 = summary["archive_sha256"]
            .as_str()
            .ok_or_else(|| error(500, FAILED))?
            .to_owned();
        let len = file.metadata().map_err(|_| error(500, FAILED))?.len();
        Ok(VerifiedSyncExport {
            file,
            len,
            count,
            sha256,
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn frozen_option_types_do_not_broaden_selection() {
        let v = json!({"source_keywords":null});
        assert!(options(&v).unwrap().0.is_none());
        let v = json!({"question_ids":[4,1],"source_keywords":[]});
        assert_eq!(options(&v).unwrap().0, Some(vec![4, 1]));
        for v in [
            json!({"question_ids":null}),
            json!({"source_keywords":[false]}),
            json!({"question_ids":[true]}),
            json!({"question_ids":[1,1]}),
            json!({"question_ids":[]}),
            json!({"source_keywords":[" "]}),
        ] {
            assert_eq!(options(&v).unwrap_err().0, 400);
        }
    }
}
