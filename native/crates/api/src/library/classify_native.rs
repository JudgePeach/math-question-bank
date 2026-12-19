//! Explicit lab classifier. The server selects the configured provider and the
//! actual installed catalogue; model data can neither create identities nor
//! confirm or save a question. Evidence here is textual, not visual proof.
use super::*;
use mathbank_ai::provider::{CompletionOptions, Job};
use regex::Regex;
use std::collections::BTreeMap;
use std::sync::LazyLock;

struct Snapshot {
    version: String,
    tree: Value,
    labels: BTreeMap<String, String>,
    compact: Value,
    digest: String,
}
fn snapshot(lib: &Library) -> Result<Snapshot> {
    let _gate = lib.lifecycle.lock().map_err(|_| error(503, "题库忙"))?;
    if lib
        .project
        .state()
        .join("curriculum-pending.json")
        .try_exists()
        .unwrap_or(true)
    {
        return Err(error(409, "教材配置正在切换，未发送或采用本次分类。"));
    }
    let meta = lib.metadata()?;
    let version = meta["curriculum_version"]
        .as_str()
        .ok_or_else(invalid)?
        .to_owned();
    let tree = meta["curriculum"].clone();
    if !tree.is_object() || tree.as_object().is_none_or(|m| m.is_empty()) {
        return Err(error(503, "当前教材目录不可用"));
    }
    let db = ReadOnlyDatabase::open(lib.project.database())
        .map_err(|_| error(503, "知识点目录不可用"))?;
    let mut stmt = db.connection().prepare(
        "SELECT code,name,original_name,aliases FROM knowledge_points ORDER BY code LIMIT 10001",
    )?;
    let mut rows = stmt.query([])?;
    let mut labels = BTreeMap::new();
    let mut compact = Vec::new();
    while let Some(row) = rows.next()? {
        if labels.len() >= 10000 {
            return Err(error(422, "知识点目录超过单次分类上限"));
        }
        let (code, name, original, aliases): (String, String, String, String) =
            (row.get(0)?, row.get(1)?, row.get(2)?, row.get(3)?);
        let aliases: Vec<String> =
            serde_json::from_str(&aliases).map_err(|_| error(503, "知识点别名无效"))?;
        let mut names = vec![code.clone(), name.clone()];
        for key in std::iter::once(original).chain(aliases) {
            if !key.trim().is_empty() && !names[1..].contains(&key) {
                names.push(key)
            }
        }
        labels.insert(code, name);
        compact.push(names)
    }
    if labels.is_empty() {
        return Err(error(503, "知识点目录为空，未调用模型。"));
    }
    let compact = json!(compact);
    let summary = serde_json::to_vec(&(&version, &tree, &compact)).map_err(|_| invalid())?;
    if summary.len() > 1024 * 1024 {
        return Err(error(422, "知识点目录超过单次分类上限"));
    }
    Ok(Snapshot {
        version,
        tree,
        labels,
        compact,
        digest: hash(summary),
    })
}
mod prompt;
use prompt::prompt;
fn quote(v: &Value) -> Option<&str> {
    v.as_str().filter(|s| {
        !s.trim().is_empty()
            && s.chars().count() <= 2000
            && !s.contains('\0')
            && !s.contains("MBM_")
            && !s.contains("MBLOCK_")
    })
}
fn meaningful_step(field: &str, quote: &str) -> bool {
    static STEP: LazyLock<Regex> = LazyLock::new(|| {
        Regex::new(r"(?:代入|配方|化简|联立|建立|构造|整理|相减|相加|两边|两式|根据|利用|运用|由).{2,120}(?:得|所以|因此|故|=)|=[^=，,；;\n]{1,120}=[^=\n]{1,120}").unwrap()
    });
    // Do not certify an isolated substring cut out of a negated/hypothetical method.
    // Reject ambiguous discourse, rather than promote an unverified method.
    ![
        "并未",
        "无需",
        "没有",
        "不必",
        "不能",
        "不采用",
        "不使用",
        "不利用",
        "如果",
        "若改",
        "假设",
        "仅供参考",
        "可替代",
        "倘若",
    ]
    .iter()
    .any(|w| field.contains(w))
        && STEP.is_match(quote)
}
fn validate_point(
    raw: &Value,
    q: &Value,
    s: &Snapshot,
) -> std::result::Result<Value, &'static str> {
    if raw.get("image_evidence").is_some() {
        return Err("本次未核验原图，不能采用图片证据");
    }
    let code = raw["code"].as_str().ok_or("缺少编码")?;
    let name = s.labels.get(code).ok_or("编码不在本次目录中")?;
    let role = text(raw, "role");
    if !matches!(role, "main" | "auxiliary") {
        return Err("主辅角色无效");
    }
    let field = text(raw, "evidence_source");
    if !matches!(field, "content" | "answer_markdown" | "review_markdown") {
        return Err("依据字段无效");
    }
    let evidence = quote(&raw["evidence"])
        .filter(|e| text(q, field).contains(e))
        .ok_or("依据没有逐字对应原字段")?;
    if evidence.contains("![")
        || evidence.contains("<img")
        || evidence.contains("static/uploads/")
        || evidence.contains(r"\includegraphics")
    {
        return Err("图片路径不是文字推导证据");
    }
    if role == "auxiliary" && (field == "content" || !meaningful_step(text(q, field), evidence)) {
        return Err("辅助考点没有可核对的实际推导步骤");
    }
    let reason = quote(&raw["reason"])
        .filter(|s| s.chars().count() <= 1000)
        .ok_or("分类理由无效")?;
    let mut p = json!({"code":code,"name":name,"role":role,"status":"suggested","evidence_source":field,"evidence":evidence,"reason":reason,"origin":"ai_classification"});
    let mut targets = vec![];
    if let Some(v) = raw.get("target_evidence") {
        let values = if let Some(a) = v.as_array() {
            if a.len() > 12 || a.is_empty() {
                return Err("题干目标条数无效");
            }
            a.iter().collect::<Vec<_>>()
        } else {
            vec![v]
        };
        for val in values {
            let e = quote(val)
                .filter(|e| text(q, "content").contains(e))
                .ok_or("目标没有逐字对应题干")?;
            if !targets.contains(&e) {
                targets.push(e)
            }
        }
        p["target_evidence"] = if v.is_array() {
            json!(targets)
        } else {
            json!(targets[0])
        }
    }
    if role == "main" && field != "content" && targets.is_empty() {
        return Err("主考点缺少题干直接目标");
    }
    if let Some(scope) = raw["scope"]
        .as_str()
        .filter(|s| !s.trim().is_empty() && s.chars().count() <= 200 && !s.contains('\0'))
    {
        p["scope"] = scope.into()
    }
    Ok(p)
}
fn interpret(reply: &str, q: &Value, s: &Snapshot, images: usize) -> Result<Value> {
    if reply.len() > 524288 {
        return Err(error(502, "分类响应超过上限"));
    }
    let v: Value = serde_json::from_str(reply.trim())
        .map_err(|_| error(502, "分类响应不是完整 JSON，未自动重试。"))?;
    if !v.is_object() {
        return Err(error(502, "分类响应格式无效。"));
    }
    for key in ["compulsory", "chapter", "knowledge", "question_form"] {
        if !v[key].is_string() {
            return Err(error(502, "分类响应缺少教材或题型字段。"));
        }
    }
    let comp = text(&v, "compulsory");
    let chap = text(&v, "chapter");
    let know = text(&v, "knowledge");
    let placement = s
        .tree
        .get(comp)
        .and_then(|c| c.get(chap))
        .and_then(Value::as_array)
        .is_some_and(|k| know.is_empty() || k.iter().any(|x| x == know));
    let mut accepted = vec![];
    let mut seen = HashSet::new();
    let mut rejected = vec![];
    let mut warnings = vec![];
    let mut requested = 0;
    if let Some(raw) = v["knowledge_points"].as_array() {
        requested = raw.len();
        for (index, item) in raw.iter().take(48).enumerate() {
            match validate_point(item, q, s) {
                Ok(p) if accepted.len() < 12 && seen.insert(text(&p, "code").to_owned()) => {
                    accepted.push(p)
                }
                Ok(_) => rejected.push(json!({"index":index+1,"problem":"重复编码或超过12项"})),
                Err(why) => rejected.push(json!({"index":index+1,"problem":why})),
            }
        }
        if raw.len() > 48 {
            warnings.push("仅核对前48项知识点候选。")
        }
    } else {
        warnings.push("模型没有返回有效知识点数组，不替换已有标注。")
    }
    if !rejected.is_empty() {
        warnings.push("部分建议缺少有效目录编码或原文依据，已排除。")
    }
    if !placement {
        warnings.push("教材位置未精确匹配当前册/章/节，未采用这一位置。")
    }
    if images > 0 {
        warnings.push("本次只提供文字，未发送或核验图片；请对照原图后采用。")
    }
    static CHOICE: LazyLock<Regex> =
        LazyLock::new(|| Regex::new(r"(?i)\\begin\s*\{\s*choices\s*\}").unwrap());
    static FILL: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"(?i)\\fillin\b").unwrap());
    let stem = text(q, "content");
    let (form, source) = if CHOICE.is_match(stem) {
        ("choice", "structure")
    } else if FILL.is_match(stem) {
        ("fill_in_blank", "structure")
    } else {
        (
            match text(&v, "question_form") {
                "choice" | "single_choice" | "multi_choice" | "choice_question" | "选择题"
                | "单选题" | "多选题" => "choice",
                "fill_in_blank" | "fill-in-blank" | "填空题" => "fill_in_blank",
                "detailed_answer" | "解答题" => "detailed_answer",
                _ => "unknown",
            },
            "ai",
        )
    };
    let count = accepted.len();
    let mut out = json!({"status":"success","version_code":s.version,"compulsory":if placement{comp}else{""},"chapter":if placement{chap}else{""},"knowledge":if placement{know}else{""},
        "placement_valid":placement,"question_form":form,"question_form_source":source,"knowledge_points":accepted,"knowledge_point_warnings":warnings,"knowledge_point_diagnostics":{"outcome":if count>0{"accepted"}else if requested>0{"rejected"}else if !v["knowledge_points"].is_array(){"missing_field"}else{"abstained"},"requested":requested,"accepted":count,"rejected":requested-count,"rejected_items":rejected,"catalog_size":s.labels.len(),"catalog_sha256":s.digest,"image_evidence":[]}});
    if !placement {
        out["classification_review"] = json!({"required":true,"original":{"category_compulsory":comp,"category_chapter":chap,"category_knowledge":know}})
    }
    Ok(out)
}
impl Library {
    pub(crate) fn native_classify(&self, input: &Value) -> Result<Value> {
        let fields = input.as_object().ok_or_else(invalid)?;
        if fields.keys().any(|k| {
            !matches!(
                k.as_str(),
                "approve_model_request"
                    | "request_id"
                    | "expected_version_code"
                    | "quality"
                    | "content"
                    | "answer_markdown"
                    | "review_markdown"
                    | "text_only"
            )
        }) {
            return Err(bad("未知的原生分类字段；不能由调用方覆盖模型或目录。"));
        }
        if input["approve_model_request"] != true && input["approve_model_request"] != "true" {
            return Err(error(422, "必须明确同意本次模型分类请求。"));
        }
        let id = input["request_id"]
            .as_str()
            .filter(|s| uuid::Uuid::parse_str(s).is_ok())
            .ok_or_else(|| error(422, "需要本次请求的稳定 UUID。"))?;
        if input["expected_version_code"]
            .as_str()
            .is_none_or(str::is_empty)
        {
            return Err(error(422, "请先确认当前教材版本。"));
        }
        let settings = settings::read(&self.project)?.1;
        let default = settings
            .get("MATHBANK_CLASSIFY_MODE")
            .map(String::as_str)
            .filter(|s| matches!(*s, "quick" | "precise"))
            .unwrap_or("quick");
        let mode = input
            .get("quality")
            .map_or(Some(default), Value::as_str)
            .filter(|s| matches!(*s, "quick" | "precise"))
            .ok_or_else(|| bad("分类质量只支持 quick 或 precise。"))?;
        let precise = mode == "precise";
        let max = settings
            .get(if precise {
                "MATHBANK_CLASSIFY_PRECISE_MAX_TOKENS"
            } else {
                "MATHBANK_CLASSIFY_QUICK_MAX_TOKENS"
            })
            .and_then(|s| s.parse::<u32>().ok())
            .filter(|n| (1024..=if precise { 65536 } else { 32768 }).contains(n))
            .unwrap_or(if precise { 8192 } else { 4096 });
        let mut q = json!({});
        for key in ["content", "answer_markdown", "review_markdown"] {
            let val = input
                .get(key)
                .map_or(Some(""), Value::as_str)
                .ok_or_else(invalid)?;
            if val.len() > 256_000 || val.contains('\0') {
                return Err(error(422, "分类文字过长或包含无效字符。"));
            }
            q[key] = val.into()
        }
        // Text-only does not mean sending the bytes of a pasted image data URI as base64 text.
        static DATA: LazyLock<Regex> =
            LazyLock::new(|| Regex::new(r"(?i)data:\s*(?:image|application|video)/").unwrap());
        if ["content", "answer_markdown", "review_markdown"]
            .iter()
            .any(|key| DATA.is_match(text(&q, key)))
        {
            return Err(error(
                422,
                "文字分类不能发送内嵌媒体数据，请移除 data URI。",
            ));
        }
        if text(&q, "content").trim().is_empty() {
            return Err(error(422, "题干不能为空。"));
        }
        static FIG: LazyLock<Regex> =
            LazyLock::new(|| Regex::new(r"(?i)!\[|<img\b|\\includegraphics\b").unwrap());
        let images = ["content", "answer_markdown", "review_markdown"]
            .iter()
            .map(|k| FIG.find_iter(text(&q, k)).count())
            .sum();
        if images > 0 && input["text_only"] != true && input["text_only"] != "true" {
            return Err(error(
                422,
                "检测到配图；此模式只发送文字，请明确确认 text_only 或选择兼容分类。",
            ));
        }
        let s = snapshot(self)?;
        if input["expected_version_code"] != s.version {
            return Err(error(409, "当前教材版本已变化，未发送分类请求。"));
        }
        let start = std::time::Instant::now();
        let (request_id, answer) = self.p7_completion(
            Some(id),
            Job::Classify,
            "",
            prompt(&s, &q),
            CompletionOptions::new(precise, true, max),
        )?;
        if snapshot(self)?.digest != s.digest {
            return Err(error(
                409,
                "分类期间教材或知识点目录已变化；不采用本次结果，未重试。",
            ));
        }
        let mut out = interpret(&answer.text, &q, &s, images)?;
        out["request_id"] = request_id.into();
        out["classification_diagnostics"] = json!({"elapsed_ms":start.elapsed().as_millis() as u64,"policy":{"mode":mode,"output_tokens":max,"thinking_requested":precise},"input_context":{"image_references":images,"images_sent":0,"image_manifest":[],"mode":"text_only"},"catalog_snapshot_checked":true,"model_requests":1});
        Ok(out)
    }
}
