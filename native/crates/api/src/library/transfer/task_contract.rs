//! Private compatibility helpers. The caller owns the lifecycle lock,
//! verified import digest, durable write, and the decision to start one worker.
use super::{hash, Problem, Result};
use serde_json::{json, Map, Value};

pub(super) const REQUEST_ID: &str = "导入导出请求编号须为标准 UUID";
pub(super) const EXPIRED: &str = "分享包暂存已失效，请重新选择并上传 ZIP。";
pub(super) const ACCEPTED: &str = "导入任务已受理，请查询原任务进度。";
pub(super) const INTENT_CONFLICT: &str = "请求编号已绑定其他导入导出意图，请使用新的请求编号";
pub(super) const NOT_FOUND: &str = "未找到题库分享任务";

pub(super) fn wire_error(status: u16, message: &str) -> Problem {
    Problem(status, Box::new(json!({"detail":message})))
}

/// Validate before reserving a UUID or enqueuing work. Existence checks remain
/// in the background worker on the frozen DB snapshot, as in the old handler.
pub(super) fn validate_export(value: &Value) -> Result<()> {
    let invalid = || wire_error(400, "题库分享导出参数无效");
    let value = value.as_object().ok_or_else(invalid)?;
    if value.keys().any(|k| {
        !matches!(
            k.as_str(),
            "client_request_id" | "question_ids" | "source_keywords"
        )
    }) {
        return Err(invalid());
    }
    // Keep the same validation ordering as the frozen typed handler.
    let raw_id = value
        .get("client_request_id")
        .and_then(Value::as_str)
        .unwrap_or_default();
    if !uuid::Uuid::parse_str(raw_id).is_ok_and(|id| raw_id.eq_ignore_ascii_case(&id.to_string())) {
        return Err(wire_error(400, REQUEST_ID));
    }
    if let Some(ids) = value.get("question_ids") {
        let invalid = || wire_error(400, "勾选题目须为不重复的正整数 ID 列表");
        let ids = ids
            .as_array()
            .filter(|ids| (1..=50_000).contains(&ids.len()))
            .ok_or_else(invalid)?;
        let mut seen = std::collections::HashSet::with_capacity(ids.len());
        if ids
            .iter()
            .any(|v| v.as_i64().is_none_or(|id| id < 1 || !seen.insert(id)))
        {
            return Err(invalid());
        }
    }
    if let Some(keywords) = value.get("source_keywords") {
        let invalid = || wire_error(400, "来源筛选最多支持 50 个非空关键词");
        let keywords = keywords
            .as_array()
            .filter(|items| items.len() <= 50)
            .ok_or_else(invalid)?;
        if keywords.iter().any(|item| {
            item.as_str()
                .is_none_or(|s| s.trim().is_empty() || s.chars().count() > 200)
        }) {
            return Err(invalid());
        }
    }
    Ok(())
}

pub(super) struct RequestHashes {
    pub(super) stable: String,
    raw: String,
}

impl RequestHashes {
    pub(super) fn matches(&self, saved: &str) -> bool {
        self.stable == saved || self.raw == saved
    }
}

fn ordered(value: &Value) -> Value {
    match value {
        Value::Object(fields) => {
            let keys: std::collections::BTreeSet<_> = fields.keys().collect();
            Value::Object(
                keys.into_iter()
                    .map(|key| (key.clone(), ordered(&fields[key])))
                    .collect(),
            )
        }
        Value::Array(items) => Value::Array(items.iter().map(ordered).collect()),
        _ => value.clone(),
    }
}

/// Stable hashes ignore JSON object order, not array order, field names or ZIP
/// contents. For old receipts, exact raw-hash equality permits replay lookup,
/// not a new submission. Unequal old raw hashes alone cannot be reinterpreted.
pub(super) fn request_hashes(op: &str, digest: Option<&str>, data: &Value) -> RequestHashes {
    RequestHashes {
        stable: hash(json!([op, digest, ordered(data)]).to_string()),
        raw: hash(json!([op, digest, data]).to_string()),
    }
}

pub(super) fn cancelled_tombstone(state: &Value) -> bool {
    state["operation"] == "import"
        && (state["confirmation_cancelled"] == true
            || (state["status"] == "failed"
                && state["stage"] == "awaiting_confirmation"
                && state["error"]["message"] == "已取消重复导入"))
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(super) enum Confirmation {
    Confirm,
    Cancel,
    Replay,
    NoContent,
    Gone,
    Conflict,
}

/// Decide the original confirmation operation without altering, deleting or
/// creating a durable record. A cancelled tombstone is never a new intent.
pub(super) fn confirmation_plan(state: Option<&Value>, delete: bool, active: bool) -> Confirmation {
    let absent = if delete {
        Confirmation::NoContent
    } else {
        Confirmation::Gone
    };
    let Some(state) = state else { return absent };
    if cancelled_tombstone(state) || state["error"]["code"] == "expired" {
        return absent;
    }
    if state["operation"] != "import" {
        return Confirmation::Conflict;
    }
    if state["status"] == "awaiting_confirmation" && !active {
        return if delete {
            Confirmation::Cancel
        } else {
            Confirmation::Confirm
        };
    }
    if delete {
        return Confirmation::Conflict;
    }
    // Confirmed staged imports are never run a second time. A historical Rust
    // receipt set explicit error:null when starting a staged confirmation.
    let old_confirmed = state.get("error").is_some_and(Value::is_null)
        && matches!(
            state["status"].as_str(),
            Some("queued" | "running" | "committing" | "completed")
        );
    if state["confirmed_staged_import"] == true || old_confirmed {
        Confirmation::Replay
    } else {
        Confirmation::Gone
    }
}

fn project(value: &Value, keys: &[&str]) -> Value {
    Value::Object(
        keys.iter()
            .filter_map(|&k| value.get(k).map(|v| (k.to_owned(), v.clone())))
            .collect::<Map<_, _>>(),
    )
}

/// Project wire fields without altering the receipt used for digest/UUID
/// comparisons, reopening, or verified archive downloads. Only known elapsed
/// measurements may be copied; never invent timing or counts for work.
pub(super) fn public_task(state: &Value) -> Value {
    if state["status"] == "awaiting_confirmation" && state["error"]["code"] == "repeat_import" {
        let mut reply = project(state, &["task_id", "operation", "status", "stage"]);
        reply["error"] = project(
            &state["error"],
            &["code", "message", "archive_sha256", "staged_task_id"],
        );
        if reply["error"]["message"] == "该分享包已导入，需明确确认是否再次导入"
        {
            reply["error"]["message"] =
                "这份 ZIP 已有成功导入记录。继续会再次新增包内全部题目。".into();
        }
        return reply;
    }
    let mut reply = project(
        state,
        &[
            "task_id",
            "operation",
            "status",
            "stage",
            "current",
            "total",
            "stage_timings",
            "created_at",
            "updated_at",
        ],
    );
    if state["status"] == "queued" {
        let map = reply.as_object_mut().expect("object projection");
        map.entry("current").or_insert(0.into());
        map.entry("total").or_insert(0.into());
        map.entry("stage_timings").or_insert(json!({}));
    }
    if state["error"].is_object() {
        reply["error"] = project(
            &state["error"],
            &[
                "code",
                "message",
                "archive_sha256",
                "staged_task_id",
                "active_task_id",
            ],
        );
    }
    if state["result"].is_object() {
        if state["operation"] == "export" {
            reply["result"] = project(&state["result"], &["question_count", "image_count"]);
            if state["status"] == "completed" {
                if let Some(task) = state["task_id"].as_str() {
                    reply["result"]["download_url"] =
                        format!("/api/library-transfer/tasks/{task}/download").into();
                }
            }
        } else {
            reply["result"] = project(
                &state["result"],
                &[
                    "imported_count",
                    "image_count",
                    "backup_path",
                    "active_version_code",
                    "backup_warnings",
                ],
            );
        }
    }
    reply
}

#[cfg(test)]
mod tests {
    use super::*;
    const ID: &str = "e6148979-f388-4a4d-a825-912bc414cda4";

    #[test]
    fn old_and_stable_intents_do_not_reorder_arrays_or_change_the_zip() {
        let a = json!({"question_ids":[1,2],"client_request_id":ID});
        let b = json!({"client_request_id":ID,"question_ids":[1,2]});
        let c = json!({"client_request_id":ID,"question_ids":[2,1]});
        let old = request_hashes("export", None, &a);
        let same = request_hashes("export", None, &b);
        assert_eq!(old.stable, same.stable);
        assert!(old.matches(&old.raw));
        assert!(same.matches(&old.stable));
        assert!(!request_hashes("export", None, &c).matches(&old.stable));
        assert!(!request_hashes("import", Some("other"), &b).matches(&old.stable));
    }

    #[test]
    fn export_validation_rejects_before_receipt_creation() {
        assert!(validate_export(&json!({"client_request_id":ID,"question_ids":[1,2]})).is_ok());
        for value in [
            json!({"question_ids":[1]}),
            json!({"client_request_id":ID,"question_ids":[]}),
            json!({"client_request_id":ID,"question_ids":[true]}),
            json!({"client_request_id":ID,"question_ids":[1,1]}),
            json!({"client_request_id":ID,"source_keywords":["  "]}),
        ] {
            assert_eq!(validate_export(&value).unwrap_err().0, 400);
        }
    }

    #[test]
    fn staged_cancel_is_idempotent_and_confirm_never_starts_a_cancelled_id() {
        let staged = json!({"operation":"import","status":"awaiting_confirmation"});
        let cancelled = json!({"operation":"import","status":"failed","confirmation_cancelled":true,
                             "request_hash":"keep","digest":"bound"});
        let original = cancelled.clone();
        assert_eq!(
            confirmation_plan(Some(&staged), true, false),
            Confirmation::Cancel
        );
        assert_eq!(
            confirmation_plan(Some(&staged), false, false),
            Confirmation::Confirm
        );
        assert!(cancelled_tombstone(&cancelled));
        assert_eq!(
            confirmation_plan(Some(&cancelled), true, false),
            Confirmation::NoContent
        );
        assert_eq!(
            confirmation_plan(Some(&cancelled), false, false),
            Confirmation::Gone
        );
        assert_eq!(cancelled, original);
        let confirmed =
            json!({"operation":"import","status":"completed","confirmed_staged_import":true});
        assert_eq!(
            confirmation_plan(Some(&confirmed), true, false),
            Confirmation::Conflict
        );
        assert_eq!(
            confirmation_plan(Some(&confirmed), false, false),
            Confirmation::Replay
        );
        assert_eq!(
            confirmation_plan(None, true, false),
            Confirmation::NoContent
        );
        assert_eq!(confirmation_plan(None, false, false), Confirmation::Gone);
    }

    #[test]
    fn public_task_hides_digest_and_reports_only_real_progress() {
        let state = json!({"task_id":ID,"operation":"export","status":"completed","stage":"completed",
                         "request_hash":"private","digest":"private","updated_at":15,"created_at":14,
                         "result":{"question_count":2,"image_count":0,"archive_sha256":"private"}});
        let out = public_task(&state);
        assert_eq!(
            out["result"]["download_url"],
            format!("/api/library-transfer/tasks/{ID}/download")
        );
        assert_eq!(out["result"]["question_count"], 2);
        assert!(out.get("current").is_none());
        assert!(out.get("stage_timings").is_none());
        assert!(!out.to_string().contains("private"));
        assert_eq!(
            public_task(&json!({"status":"queued"}))["stage_timings"],
            json!({})
        );
    }
}
