//! Resolve only the selected model. Never enumerate keys, emit them in
//! diagnostics, or retry a relay through another protocol.
use crate::Error;
use mathbank_core::config::Settings;
use serde_json::{json, Value};
use url::Url;
#[derive(Copy, Clone, PartialEq, Eq, Debug)]
pub enum Protocol {
    Chat,
    Responses,
}
#[derive(Copy, Clone, PartialEq, Eq, Debug)]
pub enum Job {
    Solve,
    Ocr,
    Draw,
    Classify,
    Paper,
    Parse,
    PdfReview,
}
#[derive(Copy, Clone)]
pub struct CompletionOptions {
    pub thinking: bool,
    pub structured: bool,
    pub output_tokens: u32,
}
impl CompletionOptions {
    pub const fn new(thinking: bool, structured: bool, output_tokens: u32) -> Self {
        Self {
            thinking,
            structured,
            output_tokens,
        }
    }
}
pub struct Provider {
    pub code: &'static str,
    pub model: String,
    pub effort: Option<String>,
    pub endpoint: Url,
    pub protocol: Protocol,
    pub images: bool,
    pub(crate) key: String,
}
pub fn setting<'a>(s: &'a Settings, keys: &[&str], fallback: &'a str) -> &'a str {
    keys.iter()
        .find_map(|k| s.get(*k).map(|x| x.trim()).filter(|x| !x.is_empty()))
        .unwrap_or(fallback)
}
fn effort(s: &str) -> (&str, Option<String>) {
    let pair = s
        .strip_suffix(')')
        .and_then(|x| x.rsplit_once('('))
        .or_else(|| s.rsplit_once(':'));
    if let Some((m, e)) = pair {
        let e = e.trim().to_ascii_lowercase();
        if matches!(&*e, "low" | "medium" | "high" | "xhigh" | "max" | "default") {
            return (m.trim(), (e != "default").then_some(e));
        }
    }
    (s, None)
}
impl Provider {
    pub fn resolve(job: Job, select: &str, s: &Settings) -> Result<Self, Error> {
        Self::configured(job, select, s, true)
    }
    /// A receipt is readable when credentials have been cleared. Never return a
    /// send-capable object to a caller doing an identity-only lookup.
    pub fn receipt_identity(job: Job, select: &str, s: &Settings) -> Result<String, Error> {
        Self::configured(job, select, s, false).map(|p| p.identity())
    }
    pub fn identity(&self) -> String {
        use sha2::{Digest, Sha256};
        format!(
            "{:x}",
            Sha256::digest(
                serde_json::to_vec(&json!([
                    self.code,
                    self.endpoint.as_str(),
                    self.model,
                    self.effort,
                    format!("{:?}", self.protocol)
                ]))
                .expect("scalar JSON")
            )
        )
    }
    fn configured(job: Job, select: &str, s: &Settings, send: bool) -> Result<Self, Error> {
        let job = if job == Job::PdfReview { Job::Ocr } else { job };
        let raw = if !select.trim().is_empty() && !(job == Job::Ocr && select == "default") {
            select.trim()
        } else {
            match job {
                Job::Solve => setting(s, &["PREFER_SOLVE_MODEL"], "deepseek-v4-pro"),
                Job::Ocr => setting(s, &["OCR_PREFER_ENGINE"], "siliconflow"),
                Job::Draw => setting(
                    s,
                    &["PREFER_DRAW_MODEL", "PREFER_PARSE_MODEL"],
                    "Qwen/Qwen3-VL-32B-Instruct",
                ),
                Job::Classify => setting(
                    s,
                    &[
                        "PREFER_CLASSIFY_MODEL",
                        "DEEPSEEK_CLASSIFY_MODEL",
                        "PREFER_PARSE_MODEL",
                    ],
                    "deepseek-flash",
                ),
                _ => setting(s, &["PREFER_PARSE_MODEL"], "deepseek-flash"),
            }
        };
        if raw.chars().any(char::is_control) || raw.len() > 4096 {
            return Err(Error::Config);
        }
        let (prefix, model) = if job == Job::Ocr {
            match raw.to_ascii_lowercase().as_str() {
                "siliconflow" => (
                    "SILICONFLOW".into(),
                    setting(s, &["SILICONFLOW_OCR_MODEL"], "Qwen/Qwen3-VL-8B-Instruct"),
                ),
                "bailian" | "ali_bailian" => (
                    "BAILIAN".into(),
                    setting(s, &["ALI_BAILIAN_OCR_MODEL"], "qwen3.7-flash"),
                ),
                "deepseek" => (
                    "DEEPSEEK".into(),
                    setting(s, &["DEEPSEEK_OCR_MODEL"], "deepseek-flash"),
                ),
                "zhongzhan_gpt" | "zhongzhan" => (
                    "ZHONGZHAN_GPT".into(),
                    setting(
                        s,
                        &["ZHONGZHAN_GPT_OCR_MODEL", "ZHONGZHAN_OCR_MODEL"],
                        "gpt-4o",
                    ),
                ),
                "zhongzhan_claude" => (
                    "ZHONGZHAN_CLAUDE".into(),
                    setting(s, &["ZHONGZHAN_CLAUDE_OCR_MODEL"], "claude-3-5-sonnet"),
                ),
                _ => return Err(Error::Config),
            }
        } else if let Some((p, m)) = raw.split_once('/') {
            match p.to_ascii_uppercase().as_str() {
                "SILICONFLOW" | "DEEPSEEK" | "BAILIAN" | "ZHONGZHAN_GPT" | "ZHONGZHAN_CLAUDE" => {
                    (p.to_ascii_uppercase(), m)
                }
                _ if job == Job::Draw => ("SILICONFLOW".into(), raw),
                _ => return Err(Error::Config),
            }
        } else if job == Job::Draw && !raw.to_ascii_lowercase().starts_with("deepseek-") {
            ("SILICONFLOW".into(), raw)
        } else if raw.to_ascii_lowercase().contains("qwen") {
            ("BAILIAN".into(), raw)
        } else {
            ("DEEPSEEK".into(), raw)
        };
        let credential = |keys: &[&str]| if send { setting(s, keys, "") } else { "" };
        let (code, key, base) = match prefix.as_str() {
            "SILICONFLOW" => (
                "siliconflow",
                credential(&["SILICONFLOW_API_KEY"]),
                "https://api.siliconflow.cn/v1",
            ),
            "BAILIAN" => (
                "bailian",
                credential(&["ALI_BAILIAN_API_KEY"]),
                if job == Job::Ocr {
                    "https://dashscope.aliyuncs.com/compatible-mode/v1"
                } else {
                    setting(
                        s,
                        &["ALI_BAILIAN_API_BASE"],
                        "https://dashscope.aliyuncs.com/compatible-mode/v1",
                    )
                },
            ),
            "DEEPSEEK" => (
                "deepseek",
                credential(&["DEEPSEEK_API_KEY"]),
                setting(s, &["DEEPSEEK_API_BASE"], "https://api.deepseek.com"),
            ),
            "ZHONGZHAN_GPT" => (
                "zhongzhan_gpt",
                credential(&["ZHONGZHAN_GPT_API_KEY", "ZHONGZHAN_API_KEY"]),
                setting(
                    s,
                    &["ZHONGZHAN_GPT_BASE_URL", "ZHONGZHAN_BASE_URL"],
                    "https://api.openai.com/v1",
                ),
            ),
            "ZHONGZHAN_CLAUDE" => (
                "zhongzhan_claude",
                credential(&["ZHONGZHAN_CLAUDE_API_KEY"]),
                setting(
                    s,
                    &["ZHONGZHAN_CLAUDE_BASE_URL"],
                    "https://api.openai.com/v1",
                ),
            ),
            _ => return Err(Error::Config),
        };
        if send && (key.is_empty() || key.chars().any(char::is_control)) {
            return Err(Error::Credential);
        }
        let (model, effort) = effort(model);
        if model.is_empty() || model.chars().any(char::is_control) {
            return Err(Error::Config);
        }
        let model = if code == "deepseek"
            && matches!(
                model.to_ascii_lowercase().as_str(),
                "deepseek-v4-flash" | "deepseek-v4-flash-vision-exp"
            ) {
            "deepseek-flash"
        } else {
            model
        };
        let mut endpoint = Url::parse(base.trim()).map_err(|_| Error::Config)?;
        let local = endpoint.host().is_some_and(|h| {
            matches!(h,url::Host::Ipv4(ip) if ip.is_loopback())
                || matches!(h,url::Host::Ipv6(ip) if ip.is_loopback())
        });
        if !(endpoint.scheme() == "https" || (endpoint.scheme() == "http" && local))
            || !endpoint.username().is_empty()
            || endpoint.password().is_some()
            || endpoint.fragment().is_some()
            || endpoint.query().is_some()
            || endpoint.host().is_none()
        {
            return Err(Error::Config);
        }
        let path = endpoint.path().trim_end_matches('/');
        let lower = path.to_ascii_lowercase();
        let protocol = if code.starts_with("zhongzhan_") {
            match setting(s, &[&format!("{prefix}_API_PROTOCOL")], "auto")
                .to_lowercase()
                .as_str()
            {
                "auto" if lower.ends_with("/responses") => Protocol::Responses,
                "responses" => Protocol::Responses,
                "auto" | "chat_completions" => Protocol::Chat,
                _ => return Err(Error::Config),
            }
        } else {
            Protocol::Chat
        };
        let root = if lower.ends_with("/responses") {
            &path[..path.len() - 10]
        } else if lower.ends_with("/chat/completions") {
            &path[..path.len() - 17]
        } else {
            path
        };
        endpoint.set_path(&format!(
            "{root}{}",
            if protocol == Protocol::Chat {
                "/chat/completions"
            } else {
                "/responses"
            }
        ));
        let m = model.to_ascii_lowercase();
        let images = match code {
            "deepseek" => m == "deepseek-flash",
            "siliconflow" => {
                job == Job::Ocr
                    || m.contains("vl")
                    || m.contains("thinking")
                    || m == "qwen/qwen3.8-27b"
                    || m == "deepseek-ai/deepseek-v4.1-flash"
            }
            _ => true,
        };
        Ok(Self {
            code,
            model: model.to_owned(),
            effort,
            endpoint,
            protocol,
            key: key.into(),
            images,
        })
    }
    pub fn payload(
        &self,
        job: Job,
        messages: Value,
        thinking: bool,
        structured: bool,
        stream: bool,
        max: u32,
    ) -> Value {
        let job = if job == Job::PdfReview { Job::Ocr } else { job };
        let m = self.model.to_ascii_lowercase();
        let m = m.strip_prefix("pro/").unwrap_or(&m);
        let mut p = json!({"model":self.model,"messages":messages,"max_tokens":max});
        if job == Job::Solve {
            p["temperature"] = json!(0.2);
        }
        if matches!(job, Job::Ocr | Job::Draw) {
            p["stream"] = false.into()
        }
        if stream {
            p["stream"] = true.into()
        }
        if job == Job::Draw {
            p.as_object_mut().unwrap().remove("max_tokens");
        }
        if structured {
            p["response_format"] = json!({"type":"json_object"})
        }
        if let Some(e) = &self.effort {
            p["reasoning_effort"] = json!(e)
        }
        let rm = |p: &mut Value, k: &str| {
            p.as_object_mut().unwrap().remove(k);
        };
        let on = thinking || job == Job::Draw;
        let host = self.endpoint.host_str().unwrap_or("");
        if self.code == "bailian"
            && (m.starts_with("qwen3.7-") || m == "qwen3.8-max" || m.starts_with("qwen3.8-max-"))
        {
            for k in ["max_tokens", "reasoning_effort"] {
                rm(&mut p, k)
            }
            let enabled = matches!(job, Job::Draw | Job::Solve) && on;
            p["enable_thinking"] = json!(enabled);
            let newer = m.starts_with("qwen3.8");
            if matches!(job, Job::Solve | Job::Draw | Job::Ocr) {
                p["max_completion_tokens"] = json!(if enabled && (newer || job == Job::Solve) {
                    32768
                } else {
                    16384
                })
            }
            if enabled {
                if newer {
                    p["reasoning_effort"] = "medium".into()
                } else {
                    p["thinking_budget"] = json!(if job == Job::Draw { 8192 } else { 16384 })
                }
            }
        } else if self.code == "siliconflow"
            && matches!(m, "deepseek-ai/deepseek-v4.1-flash" | "qwen/qwen3.8-27b")
        {
            rm(&mut p, "reasoning_effort");
            p["enable_thinking"] = json!(on);
            if on && m.starts_with("qwen/") {
                p["thinking_budget"] = json!(if job == Job::Classify {
                    (max / 2).clamp(128, 8192)
                } else if job == Job::Draw {
                    8192
                } else {
                    16384
                })
            }
        } else if self.code == "siliconflow"
            || matches!(host, "api.siliconflow.cn" | "api.siliconflow.com")
        {
            if matches!(
                m,
                "qwen/qwen3-vl-8b-instruct" | "qwen/qwen3-vl-32b-instruct"
            ) {
                rm(&mut p, "reasoning_effort")
            } else if pattern(
                r"^deepseek-ai/deepseek-v(?:4(?:-pro|-flash)?|3\.2)(?:-\d+)?$",
                m,
            ) {
                let enabled = on || self.effort.is_some();
                p["enable_thinking"] = json!(enabled);
                if enabled && m.contains("-v4") {
                    let e = self.effort.as_deref().unwrap_or(if job == Job::Solve {
                        "max"
                    } else {
                        "high"
                    });
                    p["reasoning_effort"] = json!(if matches!(e, "max" | "xhigh") {
                        "max"
                    } else {
                        "high"
                    })
                } else {
                    rm(&mut p, "reasoning_effort")
                }
            }
        } else if (self.code == "deepseek" || host == "api.deepseek.com")
            && pattern(
                r"^deepseek-(?:flash|v4-(?:pro|flash(?:-vision-exp)?))(?:-\d+)?$",
                m,
            )
        {
            let enabled = on || self.effort.is_some();
            p["thinking"] = json!({"type":if enabled{"enabled"}else{"disabled"}});
            if enabled {
                rm(&mut p, "temperature");
                if matches!(self.effort.as_deref(), Some("medium" | "xhigh")) {
                    p["reasoning_effort"] = "high".into()
                }
            } else {
                rm(&mut p, "reasoning_effort")
            }
        } else if pattern(r"^(?:gpt-[56](?:[.-]|$)|o[134](?:-|$))", m) {
            if job == Job::Solve && self.effort.is_none() {
                p["reasoning_effort"] = json!(if thinking { "high" } else { "medium" })
            }
            if let Some(n) = p.as_object_mut().unwrap().remove("max_tokens") {
                p["max_completion_tokens"] = n;
            }
            rm(&mut p, "temperature");
        } else if m.starts_with("gpt-4") {
            rm(&mut p, "reasoning_effort")
        }
        if self.protocol == Protocol::Responses {
            super::wire::responses_payload(&p)
        } else {
            p
        }
    }
}
fn pattern(expr: &str, m: &str) -> bool {
    regex::Regex::new(expr).expect("static regex").is_match(m)
}
