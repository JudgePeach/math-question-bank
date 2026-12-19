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
    save_inner(project, input, false)
}

impl Library {
    /// The browser's old Form endpoint uses full-form defaults. The internal
    /// JSON patch caller keeps its prior, intentionally different semantics.
    pub(crate) fn legacy_settings_save(&self, input: &Value) -> Result<Value> {
        let _gate = self.lifecycle.lock().map_err(|_| error(503, "题库忙"))?;
        save_inner(&self.project, input, true).map_err(|Problem(status, mut v)| {
            if let Some(obj) = v.as_object_mut().filter(|obj| obj.contains_key("status")) {
                obj.remove("detail");
            }
            Problem(status, v)
        })
    }
}

fn save_inner(project: &Project, input: &Value, legacy: bool) -> Result<Value> {
    let empty = json!({});
    let input = if legacy && input.is_null() {
        &empty
    } else {
        input
    };
    if !input.is_object() {
        return Err(invalid());
    }
    let (raw, old) = read(project)?;
    let mut updates = Settings::new();
    for &(name, key, default) in FIELDS {
        let supplied = input
            .get(name)
            .filter(|v| !legacy || v.as_str() != Some(""));
        let mut value = match supplied {
            Some(Value::String(s)) => s.clone(),
            Some(Value::Bool(b)) if name == "mineru_pdf_figures" => b.to_string(),
            Some(_) => return Err(invalid()),
            None if !legacy || name.ends_with("_protocol") || name.starts_with("mineru_") => {
                continue
            }
            None if name == "deepseek_model" => setting(&old, name, key, default).to_owned(),
            None if name == "classify_quality" => profile(&old).to_owned(),
            None if matches!(
                name,
                "zhongzhan_gpt_ocr_model" | "zhongzhan_claude_ocr_model"
            ) =>
            {
                String::new()
            }
            None => default.to_owned(),
        };
        if name.ends_with("_key") && value.contains("••••") {
            if !legacy {
                continue;
            }
            value = setting(&old, name, key, default).to_owned();
        }
        if value.contains(['\r', '\n', '\0']) || value.len() > 16384 {
            if legacy && value.contains(['\r', '\n']) {
                return Err(error(500, "保存配置失败: 配置值不能包含换行符。"));
            }
            return Err(bad("配置值无效"));
        }
        if name == "mineru_api_token"
            && (if legacy {
                value == "••••••••"
            } else {
                value.contains("••••")
            })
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
            if !value.is_empty() && !valid_mineru_token(&value) {
                return Err(bad(
                    "MinerU API Token 的格式无效，请填写 API 管理页面生成的 Token。",
                ));
            }
        }
        if name == "mineru_pdf_figures" {
            value = match value.to_ascii_lowercase().as_str() {
                "true" | "1" | "on" | "yes" | "t" | "y" => "true",
                "false" | "0" | "off" | "no" | "f" | "n" => "false",
                _ if legacy => {
                    return Err(Problem(422, Box::new(json!({"detail":[{"type":"bool_parsing",
                        "loc":["body","mineru_pdf_figures"],
                        "msg":"Input should be a valid boolean, unable to interpret input","input":value}]}))));
                }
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
    if (input.get("mineru_pdf_figures").is_some() || input.get("mineru_api_token").is_some())
        && mineru_enabled(setting("MINERU_PDF_FIGURES"))
        && !valid_mineru_token(setting("MINERU_API_TOKEN").trim())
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
        if !key.is_some_and(|k| {
            updates.contains_key(k)
                || legacy
                    && matches!(
                        k,
                        "DEEPSEEK_CLASSIFY_MODEL" | "PIX2TEXT_API_KEY" | "PIX2TEXT_SERVER_TYPE"
                    )
        }) {
            writeln!(temp, "{line}").map_err(|_| failure())?;
        }
    }
    for (k, v) in updates {
        if v.trim() != v || v.starts_with(['\'', '"']) || comment_offset(&v) != v.len() {
            let quoted = v.replace('\\', "\\\\").replace('\'', "\\'");
            writeln!(temp, "{k}='{quoted}'").map_err(|_| failure())?;
        } else {
            writeln!(temp, "{k}={v}").map_err(|_| failure())?;
        }
    }
    temp.as_file().sync_all().map_err(|_| failure())?;
    temp.persist(project.environment()).map_err(|_| failure())?;
    Ok(success("API 与首选大模型配置已成功保存并即时生效！"))
}
fn protocol(v: &str) -> bool {
    matches!(v, "auto" | "chat_completions" | "responses")
}
fn valid_mineru_token(v: &str) -> bool {
    !v.is_empty()
        && v.len() <= 4096
        && v.bytes()
            .all(|b| b.is_ascii_alphanumeric() || b"._~+/=-".contains(&b))
}
fn mineru_enabled(v: &str) -> bool {
    let v = v.trim();
    v == "1" || v.eq_ignore_ascii_case("true")
}
fn profile(values: &Settings) -> &'static str {
    if values
        .get("MATHBANK_CLASSIFY_MODE")
        .is_some_and(|v| v.trim().eq_ignore_ascii_case("precise"))
    {
        "precise"
    } else {
        "quick"
    }
}
fn setting<'a>(values: &'a Settings, name: &str, key: &str, fallback: &'a str) -> &'a str {
    let primary = values.get(key);
    let alternate = match key {
        "ZHONGZHAN_GPT_API_KEY" => Some("ZHONGZHAN_API_KEY"),
        "ZHONGZHAN_GPT_BASE_URL" => Some("ZHONGZHAN_BASE_URL"),
        "ZHONGZHAN_GPT_OCR_MODEL" => Some("ZHONGZHAN_OCR_MODEL"),
        "PREFER_CLASSIFY_MODEL" => Some("DEEPSEEK_CLASSIFY_MODEL"),
        _ => None,
    };
    if name == "deepseek_model" || alternate.is_some() {
        primary
            .filter(|v| !v.is_empty())
            .or_else(|| alternate.and_then(|key| values.get(key)))
            .map_or(fallback, String::as_str)
    } else {
        primary.map_or(fallback, String::as_str)
    }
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
        let value = setting(&values, name, key, default);
        result[name] = match name {
            "classify_quality" => {
                let mode = profile(&values);
                let precise = mode == "precise";
                let (key, normal, maximum) = if precise {
                    ("MATHBANK_CLASSIFY_PRECISE_MAX_TOKENS", 8192, 65536)
                } else {
                    ("MATHBANK_CLASSIFY_QUICK_MAX_TOKENS", 4096, 32768)
                };
                let output = values
                    .get(key)
                    .map(|s| s.trim())
                    .filter(|s| {
                        s.len() <= maximum.to_string().len()
                            && s.bytes().all(|b| b.is_ascii_digit())
                    })
                    .and_then(|s| s.parse::<i32>().ok())
                    .filter(|n| (1024..=maximum).contains(n))
                    .unwrap_or(normal);
                result["classification_policy"] = json!({"mode":mode,
                    "output_tokens":output,"thinking_requested":precise});
                continue;
            }
            "mineru_api_token" => if valid_mineru_token(value.trim()) {
                "••••••••"
            } else {
                ""
            }
            .into(),
            "mineru_pdf_figures" => mineru_enabled(value).into(),
            _ if name.ends_with("_key") => masked(value).into(),
            _ if name.ends_with("_protocol") => {
                let value = value.trim().to_ascii_lowercase();
                if protocol(&value) {
                    value.into()
                } else {
                    "auto".into()
                }
            }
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
        if let Some(value) = dotenv_value(value) {
            values.insert(key.trim().into(), value);
        }
    }
    Ok((raw, values))
}

fn comment_offset(value: &str) -> usize {
    value
        .match_indices('#')
        .find(|(i, _)| value[..*i].ends_with(char::is_whitespace))
        .map_or(value.len(), |(i, _)| i)
}

// dotenv's one-line grammar and escapes, without expansion from process env.
// Do not guess the value of an unterminated quote or treat trailing junk as a key.
fn dotenv_value(value: &str) -> Option<String> {
    let value = value.trim();
    let Some(quote @ ('\'' | '"')) = value.chars().next() else {
        return Some(value[..comment_offset(value)].trim_end().to_owned());
    };
    let mut out = String::new();
    let mut chars = value[1..].chars();
    while let Some(c) = chars.next() {
        if c == quote {
            let rest = chars.as_str().trim_start();
            return (rest.is_empty() || rest.starts_with('#')).then_some(out);
        }
        if c == '\\' {
            let next = chars.next()?;
            let decoded = match (quote, next) {
                (_, '\\' | '\'') | ('"', '"') => Some(next),
                ('"', 'a') => Some('\u{7}'),
                ('"', 'b') => Some('\u{8}'),
                ('"', 'f') => Some('\u{c}'),
                ('"', 'n') => Some('\n'),
                ('"', 'r') => Some('\r'),
                ('"', 't') => Some('\t'),
                ('"', 'v') => Some('\u{b}'),
                _ => None,
            };
            if let Some(decoded) = decoded {
                out.push(decoded);
            } else {
                out.extend([c, next]);
            }
        } else {
            out.push(c);
        }
    }
    None
}
