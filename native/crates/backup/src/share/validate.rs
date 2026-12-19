use super::*;
use unicode_normalization::UnicodeNormalization;

#[derive(Default)]
pub(super) struct Records {
    pub ids: HashSet<i64>,
    pub paths: BTreeSet<String>,
    definitions: HashMap<String, Value>,
}
fn keys(v: &Value, allowed: &str) -> Result<()> {
    let fields = v.as_object().ok_or(Failure::Invalid)?;
    ensure(
        fields
            .keys()
            .all(|k| allowed.split_ascii_whitespace().any(|a| a == k)),
    )
}
fn list<'a>(v: &'a Value, k: &str, n: usize) -> Result<&'a [Value]> {
    match v.get(k) {
        None => Ok(&[]),
        Some(Value::Array(a)) if a.len() <= n => Ok(a),
        _ => Err(Failure::Invalid),
    }
}
fn bounded(s: &str, max: usize) -> Result<()> {
    ensure(!s.contains('\0') && s.chars().count() <= max)
}
fn required<'a>(v: &'a Value, k: &str, max: usize) -> Result<&'a str> {
    let s = string(v, k)?;
    bounded(s, max)?;
    ensure(!s.trim().is_empty())?;
    Ok(s)
}
fn fields(v: &Value, spec: &[(&str, usize)]) -> Result<()> {
    for (k, n) in spec {
        if let Some(s) = v.get(k) {
            if s.is_null()
                && (k.starts_with("category_")
                    || matches!(*k, "compulsory" | "chapter" | "knowledge"))
            {
                continue;
            }
            bounded(s.as_str().ok_or(Failure::Invalid)?, *n)?;
        }
    }
    Ok(())
}
fn sub(v: &Value) -> Result<()> {
    for a in list(v, "sub_knowledge", 64)? {
        keys(a, "compulsory chapter knowledge")?;
        for k in ["compulsory", "chapter", "knowledge"] {
            ensure(!required(a, k, 100)?.chars().any(char::is_control))?;
        }
    }
    Ok(())
}
fn natural(v: &Value, k: &str) -> Result<()> {
    ensure(v.get(k).is_none_or(|v| v.as_i64().is_some_and(|i| i >= 0)))
}
fn check_point(p: &Value) -> Result<Value> {
    keys(p,"code name original_name source aliases curriculum_paths role status position scope evidence_source evidence reason origin")?;
    let code = required(p, "code", 100)?;
    ensure(match string(p, "source")? {
        "zhixue" => code.bytes().all(|b| b.is_ascii_digit()),
        "zxxk" => code.strip_prefix("zxxk:catalog:").is_some_and(|s| {
            !s.is_empty() && !s.starts_with('0') && s.bytes().all(|b| b.is_ascii_digit())
        }),
        "local" => code.strip_prefix("local:").is_some_and(|s| {
            !s.is_empty()
                && s.bytes()
                    .all(|b| b.is_ascii_alphanumeric() || b"_-".contains(&b))
        }),
        _ => false,
    })?;
    required(p, "name", 200)?;
    required(p, "original_name", 200)?;
    ensure(
        matches!(string(p, "role")?, "main" | "auxiliary")
            && matches!(string(p, "status")?, "confirmed" | "suggested"),
    )?;
    natural(p, "position")?;
    for field in ["scope", "evidence_source", "evidence", "reason", "origin"] {
        ensure(p[field].to_string().chars().count() <= 32768)?;
    }
    let aliases = list(p, "aliases", 32)?;
    for v in aliases {
        let s = v.as_str().ok_or(Failure::Invalid)?;
        bounded(s, 200)?;
        ensure(!s.trim().is_empty())?;
    }
    let paths = list(p, "curriculum_paths", 64)?;
    let mut seen = HashSet::new();
    for v in paths {
        let cols = [
            "version_code",
            "compulsory",
            "chapter",
            "knowledge",
            "reference_section",
            "level",
        ];
        ensure(v.as_object().is_some_and(|o| o.len() == 6))?;
        let mut key = Vec::new();
        for k in cols {
            let val = string(v, k)?;
            bounded(val, 200)?;
            key.push(val);
        }
        ensure(
            matches!(string(v, "level")?, "chapter" | "leaf" | "parent")
                && (v["level"] == "chapter") == (v["knowledge"] == "")
                && seen.insert(key),
        )?;
    }
    Ok(
        json!({"name":p["name"],"original_name":p["original_name"],"source":p["source"],
        "aliases":aliases,"curriculum_paths":paths}),
    )
}
fn label(v: &Value, optional: bool) -> Result<()> {
    let book = string(v, "book_key")?;
    let label = string(v, "label_key")?;
    bounded(book, 200)?;
    bounded(label, 100)?;
    ensure(
        book.nfkc()
            .collect::<String>()
            .split_whitespace()
            .collect::<Vec<_>>()
            .join(" ")
            == book,
    )?;
    if optional && label.is_empty() {
        return Ok(());
    }
    let digits = label
        .strip_prefix('例')
        .or_else(|| label.strip_prefix("变式"))
        .ok_or(Failure::Invalid)?;
    ensure(
        (optional || !book.is_empty())
            && digits.contains('.')
            && digits.split('.').all(|part| {
                !part.is_empty()
                    && (part == "0" || !part.starts_with('0'))
                    && part.bytes().all(|b| b.is_ascii_digit())
            }),
    )
}
fn links(q: &Value) -> Result<()> {
    let mut labels = HashSet::new();
    for item in list(q, "source_labels", 512)? {
        keys(item, "book_key label_key original_label")?;
        required(item, "original_label", 200)?;
        label(item, false)?;
        ensure(labels.insert((string(item, "book_key")?, string(item, "label_key")?)))?;
    }
    let mut links = HashSet::new();
    for r in list(q, "question_references", 1536)? {
        keys(r,"field start end text label_key book_key field_sha256 prefix suffix resolution_state reason target_question_id status candidate_label_keys is_range")?;
        let field = string(r, "field")?;
        let start = r["start"].as_u64().ok_or(Failure::Invalid)?;
        let end = r["end"].as_u64().ok_or(Failure::Invalid)?;
        ensure(
            matches!(field, "content" | "answer_markdown" | "review")
                && start < end
                && end <= 2_000_000
                && string(r, "text")?.chars().count() as u64 == end - start,
        )?;
        fields(
            r,
            &[
                ("text", 4000),
                ("prefix", 24),
                ("suffix", 24),
                ("reason", 4000),
            ],
        )?;
        label(r, true)?;
        let digest = string(r, "field_sha256")?;
        ensure(
            digest.len() == 64
                && digest
                    .bytes()
                    .all(|b| b.is_ascii_hexdigit() && !b.is_ascii_uppercase()),
        )?;
        ensure(
            matches!(
                string(r, "resolution_state")?,
                "resolved" | "unresolved" | "ambiguous"
            ) && (r["target_question_id"].is_null()
                || (r["target_question_id"].as_i64().is_some_and(|n| n > 0)
                    && r["resolution_state"] == "resolved")),
        )?;
        ensure(links.insert((field, start, end, string(r, "label_key")?)))?;
    }
    Ok(())
}
impl Records {
    pub fn add(&mut self, q: &Value, version: &str) -> Result<()> {
        keys(q,"id content question_type category_compulsory category_chapter category_knowledge difficulty source answer_markdown review association_group_id tikz_code tags sub_knowledge knowledge_points has_answer image_paths tikz_reference_image_path content_tikz_assets answer_tikz_assets figure_align figure_align_custom figure_size image_layouts usage_count created_at active_version_code curriculum_mappings source_labels question_references")?;
        let id = q["id"].as_i64().ok_or(Failure::Invalid)?;
        ensure(
            id > 0
                && self.ids.len() < MAX_QUESTIONS
                && self.ids.insert(id)
                && q["active_version_code"] == version,
        )?;
        required(q, "content", 2_000_000)?;
        fields(
            q,
            &[
                ("question_type", 50),
                ("category_compulsory", 100),
                ("category_chapter", 100),
                ("category_knowledge", 100),
                ("difficulty", 50),
                ("source", 2000),
                ("answer_markdown", 2_000_000),
                ("review", 2_000_000),
                ("association_group_id", 100),
                ("tikz_code", 2_000_000),
                ("tags", 100_000),
                ("tikz_reference_image_path", 1000),
            ],
        )?;
        natural(q, "usage_count")?;
        if !q["created_at"].is_null() {
            created_at(string(q, "created_at")?)?;
        }
        ensure(
            q.get("figure_align").is_none_or(|v| {
                matches!(
                    v.as_str(),
                    Some("right" | "center" | "bottom_left" | "bottom_right")
                )
            }) && q
                .get("figure_size")
                .is_none_or(|v| matches!(v.as_str(), Some("auto" | "small" | "medium" | "large")))
                && q.get("figure_align_custom").is_none_or(Value::is_boolean),
        )?;
        for path in list(q, "image_paths", 200)? {
            self.paths
                .insert(canonical(path.as_str().ok_or(Failure::Invalid)?)?);
        }
        for k in ["content_tikz_assets", "answer_tikz_assets"] {
            for item in list(q, k, 200)? {
                keys(
                    item,
                    "id image_path reference_image_path tikz_code instruction",
                )?;
                fields(
                    item,
                    &[
                        ("id", 2_000_000),
                        ("image_path", 1000),
                        ("reference_image_path", 1000),
                        ("tikz_code", 2_000_000),
                        ("instruction", 2_000_000),
                    ],
                )?;
            }
        }
        for url in details::image_roles(q).keys() {
            self.paths.insert(canonical(url)?);
        }
        if let Some(v) = q.get("image_layouts") {
            ensure(web::image_layouts(string(q, "content")?, v).is_some())?;
        }
        sub(q)?;
        let mut versions = HashSet::new();
        for m in list(q, "curriculum_mappings", 32)? {
            keys(m, "version_code compulsory chapter knowledge sub_knowledge")?;
            ensure(versions.insert(required(m, "version_code", 50)?))?;
            fields(
                m,
                &[("compulsory", 100), ("chapter", 100), ("knowledge", 100)],
            )?;
            sub(m)?;
        }
        let mut codes = HashSet::new();
        for p in list(q, "knowledge_points", 64)? {
            let definition = check_point(p)?;
            let code = string(p, "code")?;
            ensure(
                codes.insert(code) && self.definitions.get(code).is_none_or(|v| *v == definition),
            )?;
            self.definitions.entry(code.into()).or_insert(definition);
        }
        links(q)
    }
}
