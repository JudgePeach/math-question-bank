use super::*;
use mathbank_core::config::{Policy, Settings};
use std::io::Write;

const FIELDS: &[(&str, &str, &str)] = &[
    ("deepseek_key", "DEEPSEEK_API_KEY", ""),
    ("siliconflow_key", "SILICONFLOW_API_KEY", ""),
    ("ali_bailian_key", "ALI_BAILIAN_API_KEY", ""),
    ("zhongzhan_gpt_key", "ZHONGZHAN_GPT_API_KEY", ""),
    ("zhongzhan_claude_key", "ZHONGZHAN_CLAUDE_API_KEY", ""),
    ("zhongzhan_gpt_base_url", "ZHONGZHAN_GPT_BASE_URL", ""),
    ("zhongzhan_claude_base_url", "ZHONGZHAN_CLAUDE_BASE_URL", ""),
    (
        "zhongzhan_gpt_api_protocol",
        "ZHONGZHAN_GPT_API_PROTOCOL",
        "auto",
    ),
    (
        "zhongzhan_claude_api_protocol",
        "ZHONGZHAN_CLAUDE_API_PROTOCOL",
        "auto",
    ),
    (
        "zhongzhan_gpt_ocr_model",
        "ZHONGZHAN_GPT_OCR_MODEL",
        "gpt-4o",
    ),
    (
        "zhongzhan_claude_ocr_model",
        "ZHONGZHAN_CLAUDE_OCR_MODEL",
        "claude-3-5-sonnet",
    ),
    ("prefer_engine", "OCR_PREFER_ENGINE", "siliconflow"),
    ("deepseek_model", "DEEPSEEK_OCR_MODEL", "deepseek-flash"),
    (
        "siliconflow_model",
        "SILICONFLOW_OCR_MODEL",
        "Qwen/Qwen3-VL-8B-Instruct",
    ),
    (
        "ali_bailian_model",
        "ALI_BAILIAN_OCR_MODEL",
        "qwen3.7-flash",
    ),
    (
        "prefer_solve_model",
        "PREFER_SOLVE_MODEL",
        "deepseek-v4-pro",
    ),
    ("prefer_parse_model", "PREFER_PARSE_MODEL", "deepseek-flash"),
    (
        "prefer_classify_model",
        "PREFER_CLASSIFY_MODEL",
        "deepseek-flash",
    ),
    (
        "prefer_draw_model",
        "PREFER_DRAW_MODEL",
        "Qwen/Qwen3-VL-32B-Instruct",
    ),
    ("classify_quality", "MATHBANK_CLASSIFY_MODE", "quick"),
    ("mineru_api_token", "MINERU_API_TOKEN", ""),
    ("mineru_pdf_figures", "MINERU_PDF_FIGURES", "false"),
];
fn failure() -> Problem {
    error(503, "无法读写试用库设置")
}
pub(super) fn policy(project: &Project) -> Result<Policy> {
    Ok(Policy::resolve(&read(project)?.1))
}
pub(super) fn save(project: &Project, input: &Value) -> Result<Value> {
    if !input.is_object() {
        return Err(invalid());
    }
    let (raw, old) = read(project)?;
    let mut updates = Settings::new();
    for &(name, key, _) in FIELDS {
        let Some(v) = input.get(name) else { continue };
        let mut value = match v {
            Value::String(s) => s.clone(),
            Value::Bool(b) if name == "mineru_pdf_figures" => b.to_string(),
            _ => return Err(invalid()),
        };
        if value.contains(['\r', '\n', '\0']) || value.len() > 16384 {
            return Err(bad("配置值无效"));
        }
        if (name.ends_with("_key") || name == "mineru_api_token") && value.contains("••••")
        {
            continue;
        }
        if name.ends_with("_protocol") || name == "classify_quality" {
            value = value.trim().to_ascii_lowercase();
            if name.ends_with("_protocol") && !protocol(&value) {
                return Err(bad("中转站 API 协议无效。"));
            }
            if name == "classify_quality" && !matches!(value.as_str(), "quick" | "precise") {
                return Err(bad("分类质量只支持 quick 或 precise。"));
            }
        }
        if name == "mineru_api_token" {
            value = value.trim().to_owned();
            if value.len() > 4096
                || !value
                    .bytes()
                    .all(|b| b.is_ascii_alphanumeric() || b"._~+/=-".contains(&b))
            {
                return Err(bad("MinerU API Token 的格式无效。"));
            }
        }
        if name == "mineru_pdf_figures" {
            value = match value.as_str() {
                "true" | "1" => "true",
                "false" | "0" => "false",
                _ => return Err(invalid()),
            }
            .into()
        }
        updates.insert(key.to_owned(), value);
    }
    let setting = |k: &str| {
        updates
            .get(k)
            .or_else(|| old.get(k))
            .map_or("", String::as_str)
    };
    if matches!(setting("MINERU_PDF_FIGURES"), "true" | "1")
        && setting("MINERU_API_TOKEN").is_empty()
    {
        return Err(bad("请先填写 MinerU API Token 再开启 PDF 配图定位。"));
    }
    let mut temp = tempfile::NamedTempFile::new_in(project.root()).map_err(|_| failure())?;
    for line in raw.trim_start_matches('\u{feff}').lines() {
        let trimmed = line.trim_start();
        let key = trimmed
            .strip_prefix("export ")
            .unwrap_or(trimmed)
            .split_once('=')
            .map(|(k, _)| k.trim());
        if !key.is_some_and(|k| updates.contains_key(k)) {
            writeln!(temp, "{line}").map_err(|_| failure())?;
        }
    }
    for (k, v) in updates {
        writeln!(temp, "{k}={v}").map_err(|_| failure())?
    }
    temp.as_file().sync_all().map_err(|_| failure())?;
    temp.persist(project.environment()).map_err(|_| failure())?;
    Ok(success("API 与首选大模型配置已成功保存并即时生效！"))
}
fn protocol(v: &str) -> bool {
    matches!(v, "auto" | "chat_completions" | "responses")
}
fn masked(value: &str) -> String {
    let chars: Vec<_> = value.chars().collect();
    match chars.len() {
        0 => String::new(),
        1..=8 => "••••••••".into(),
        n => format!(
            "{}••••{}",
            chars[..4].iter().collect::<String>(),
            chars[n - 4..].iter().collect::<String>()
        ),
    }
}
pub(super) fn get(project: &Project, policy: &Policy) -> Result<Value> {
    let (_, values) = read(project)?;
    let mut limits = json!(policy);
    limits.as_object_mut().unwrap().retain(|key, _| {
        !matches!(
            key.as_str(),
            "request_seconds" | "document_seconds" | "qa_enabled" | "invalid_keys"
        )
    });
    let mut result = json!({"processing_limits":limits,
        "request_timeouts":{"ai_seconds":policy.request_seconds,"document_seconds":policy.document_seconds},
        "mineru_homepage":"https://mineru.net/","mineru_api_docs":"https://mineru.net/apiManage/docs"});
    for &(name, key, default) in FIELDS {
        let fallback = match key {
            "ZHONGZHAN_GPT_API_KEY" => "ZHONGZHAN_API_KEY",
            "ZHONGZHAN_GPT_BASE_URL" => "ZHONGZHAN_BASE_URL",
            "ZHONGZHAN_GPT_OCR_MODEL" => "ZHONGZHAN_OCR_MODEL",
            "PREFER_CLASSIFY_MODEL" => "DEEPSEEK_CLASSIFY_MODEL",
            _ => "",
        };
        let value = values
            .get(key)
            .filter(|v| !v.is_empty())
            .or_else(|| values.get(fallback))
            .map_or(default, String::as_str);
        result[name] = match name {
            "classify_quality" => {
                let precise = value.eq_ignore_ascii_case("precise");
                let (key, normal, maximum) = if precise {
                    ("MATHBANK_CLASSIFY_PRECISE_MAX_TOKENS", 8192, 65536)
                } else {
                    ("MATHBANK_CLASSIFY_QUICK_MAX_TOKENS", 4096, 32768)
                };
                let output = values
                    .get(key)
                    .and_then(|s| s.parse::<i32>().ok())
                    .filter(|n| (1024..=maximum).contains(n))
                    .unwrap_or(normal);
                result["classification_policy"] = json!({"mode":if precise{"precise"}else{"quick"},
                    "output_tokens":output,"thinking_requested":precise});
                continue;
            }
            "mineru_api_token" => if value.is_empty() {
                ""
            } else {
                "••••••••"
            }
            .into(),
            "mineru_pdf_figures" => matches!(value, "true" | "1").into(),
            _ if name.ends_with("_key") => masked(value).into(),
            _ if name.ends_with("_protocol") && !protocol(value) => "auto".into(),
            _ => value.into(),
        };
    }
    Ok(result)
}
pub(super) fn read(project: &Project) -> Result<(String, Settings)> {
    let path = project.environment();
    if fs::symlink_metadata(&path).is_ok_and(|m| !m.is_file() || m.len() > 1024 * 1024) {
        return Err(failure());
    }
    let raw = match fs::read_to_string(path) {
        Ok(raw) => raw,
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => String::new(),
        Err(_) => return Err(failure()),
    };
    let mut values = Settings::new();
    for line in raw.trim_start_matches('\u{feff}').lines() {
        let line = line.trim();
        let Some((key, value)) = line.strip_prefix("export ").unwrap_or(line).split_once('=')
        else {
            continue;
        };
        if key.starts_with('#') {
            continue;
        }
        let value = value.trim();
        let value = if value.len() >= 2
            && ((value.starts_with('"') && value.ends_with('"'))
                || (value.starts_with('\'') && value.ends_with('\'')))
        {
            &value[1..value.len() - 1]
        } else {
            value
        };
        values.insert(key.trim().into(), value.to_owned());
    }
    Ok((raw, values))
}
