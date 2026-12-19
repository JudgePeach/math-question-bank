//! Single-file source inspection and explicitly selected, offline source drafts.
//! Never execute TeX, follow links, call an AI provider, or modify the library.
use regex::Regex;
use serde_json::{json, Value};
use std::sync::LazyLock;
mod draft;
mod scan;
mod tex;
pub use draft::draft;

macro_rules! re {
    ($p:literal) => {{
        static RE: LazyLock<Regex> = LazyLock::new(|| Regex::new($p).expect("constant regex"));
        &*RE
    }};
}
pub(crate) use re;
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Format {
    Markdown,
    Tex,
}
impl Format {
    pub fn parse(s: &str) -> Result<Self, String> {
        match s {
            "markdown" => Ok(Self::Markdown),
            "tex" => Ok(Self::Tex),
            _ => Err("源码格式仅支持 tex 或 markdown。".into()),
        }
    }
    fn label(self) -> &'static str {
        if self == Self::Markdown {
            "Markdown"
        } else {
            "TeX"
        }
    }
    fn name(self) -> &'static str {
        if self == Self::Markdown {
            "markdown"
        } else {
            "tex"
        }
    }
}
fn normalize(s: &str, format: Format, limit: usize) -> Result<String, String> {
    if s.len() > limit {
        return Err(format!("{} 源码超过大小上限。", format.label()));
    }
    let s = s
        .trim_start_matches('\u{feff}')
        .replace('\0', "")
        .replace("\r\n", "\n")
        .replace('\r', "\n");
    if s.trim().is_empty() {
        return Err(format!("{} 源码为空。", format.label()));
    }
    Ok(s)
}
fn decode(bytes: &[u8]) -> Option<(String, &'static str)> {
    let utf16 = |bytes: &[u8], le: bool| {
        let (pairs, rest) = bytes.as_chunks::<2>();
        if !rest.is_empty() {
            return None;
        }
        let words: Vec<_> = pairs
            .iter()
            .map(|b| {
                if le {
                    u16::from_le_bytes(*b)
                } else {
                    u16::from_be_bytes(*b)
                }
            })
            .collect();
        String::from_utf16(&words).ok()
    };
    if bytes.starts_with(&[0xff, 0xfe]) || bytes.starts_with(&[0xfe, 0xff]) {
        return utf16(&bytes[2..], bytes[0] == 0xff).map(|s| (s, "utf-16"));
    }
    if bytes.len() >= 8 {
        let sample = &bytes[..bytes.len().min(200)];
        let (even, odd) = (
            sample.iter().step_by(2).filter(|b| **b == 0).count(),
            sample
                .iter()
                .skip(1)
                .step_by(2)
                .filter(|b| **b == 0)
                .count(),
        );
        for (a, b, le, label) in [
            (odd, even, true, "utf-16-le"),
            (even, odd, false, "utf-16-be"),
        ] {
            if a > 2.max(3 * b) {
                if let Some(s) = utf16(bytes, le) {
                    return Some((s, label));
                }
            }
        }
    }
    if let Ok(s) = std::str::from_utf8(bytes) {
        return Some((s.trim_start_matches('\u{feff}').to_owned(), "utf-8-sig"));
    }
    encoding_rs::GB18030
        .decode_without_bom_handling_and_without_replacement(bytes)
        .map(|s| (s.into_owned(), "gb18030"))
}
const MD_WARN:&str="Markdown（.md）格式支持尚不完善，拆分结果可能有误，请谨慎使用；入库前请逐题核对题干、公式、配图和答案对应。";
fn md_title(source: &str, scan: &scan::Scan) -> (String, Option<std::ops::Range<usize>>) {
    let mut previous: Option<(usize, &str)> = None;
    let mut p = 0;
    for line in source.split_inclusive('\n') {
        let vis = &scan.prose[p..p + line.len()];
        let l = line.trim_end_matches('\n');
        if let Some(cap) = re!(r"^ {0,3}#[ \t]+").find(vis) {
            let title = l[cap.end()..].trim().trim_end_matches('#').trim();
            return (
                re!(r"\*\*([^*\n]+)\*\*")
                    .replace_all(title, "$1")
                    .into_owned(),
                Some(p..p + line.len()),
            );
        }
        if re!(r"^ {0,3}=+[ \t]*\n?$").is_match(vis) {
            if let Some((prev, title)) = previous {
                return (
                    re!(r"\*\*([^*\n]+)\*\*")
                        .replace_all(title.trim(), "$1")
                        .into_owned(),
                    Some(prev..p + line.len()),
                );
            }
        }
        previous = (!vis
            .trim_matches(|c: char| c.is_whitespace() || c == '\x01')
            .is_empty()
            && !line.starts_with("    ")
            && !line.starts_with('\t'))
        .then_some((p, l));
        p += line.len()
    }
    (String::new(), None)
}
pub fn preflight(format: Format, bytes: &[u8], limit: usize) -> Result<Value, String> {
    if bytes.len() > limit {
        return Err(format!("{} 文件超过大小上限。", format.label()));
    }
    let (s, encoding) = decode(bytes).ok_or_else(|| {
        format!(
            "无法识别 {} 文件编码，请另存为 UTF-8 或 GB18030。",
            format.label()
        )
    })?;
    let s = normalize(&s, format, limit)?;
    let (title, mut diagnostics) = match format {
        Format::Markdown => {
            let scan = scan::inspect(&s, format)?;
            let title = md_title(&s, &scan).0;
            let mut warnings = vec![MD_WARN.to_string()];
            if !scan.images.is_empty() {
                warnings.push(
                    "检测到配图引用，请上传同名配套图片；不会自动读取本地路径或下载外部图片。"
                        .into(),
                )
            }
            warnings.extend(scan.issues.clone());
            let graphics = unique(scan.images.iter().map(|i| s[i.dest.clone()].to_owned()));
            (
                title,
                json!({"source_format":"markdown","source_characters":s.chars().count(),"model_characters":s.chars().count(),"referenced_graphics":graphics,"warnings":warnings}),
            )
        }
        Format::Tex => {
            let t = tex::prepare(&s, limit)?;
            (t.title, t.diagnostics)
        }
    };
    diagnostics["encoding"] = encoding.into();
    diagnostics["encoding_fallback"] = (encoding == "gb18030").into();
    Ok(json!({"status":"success","source":s,"title":title,"diagnostics":diagnostics}))
}
fn unique(it: impl IntoIterator<Item = String>) -> Vec<String> {
    let mut seen = std::collections::HashSet::new();
    it.into_iter().filter(|s| seen.insert(s.clone())).collect()
}

/// Consume image mappings without the "last duplicate wins" behaviour of a
/// generic JSON object. An ambiguous upload name must never select an image.
pub fn parse_image_mapping(
    text: &str,
) -> Result<std::collections::BTreeMap<String, String>, String> {
    use serde::de::{Error as _, MapAccess, Visitor};
    use serde::Deserializer as _;
    struct Map;
    impl<'de> Visitor<'de> for Map {
        type Value = std::collections::BTreeMap<String, String>;
        fn expecting(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
            f.write_str("unique image names and string URLs")
        }
        fn visit_map<A: MapAccess<'de>>(self, mut map: A) -> Result<Self::Value, A::Error> {
            let mut out = std::collections::BTreeMap::new();
            while let Some((name, url)) = map.next_entry::<String, String>()? {
                if out.len() >= 20 {
                    return Err(A::Error::custom("too many images"));
                }
                if out.insert(name, url).is_some() {
                    return Err(A::Error::custom("duplicate image name"));
                }
            }
            Ok(out)
        }
    }
    if text.len() > 65536 {
        return Err("配图映射过大。".into());
    }
    let mut decoder = serde_json::Deserializer::from_str(text);
    let out = decoder
        .deserialize_map(Map)
        .map_err(|_| "配图映射字段重复、过多或格式不正确。")?;
    decoder.end().map_err(|_| "配图映射包含多余数据。")?;
    Ok(out)
}

/// Only replace parsed image *destinations* in projected Word source evidence.
/// Never perform a substring/whole-text replacement of a package part or hash.
pub fn restore_word_image_evidence(
    s: &str,
    anchors: &std::collections::BTreeMap<String, String>,
) -> Result<String, String> {
    let scan = scan::inspect(s, Format::Markdown)?;
    if !scan.issues.is_empty() {
        return Err(scan.issues.join(" "));
    }
    let mut result = String::new();
    let mut from = 0;
    for entry in scan.images {
        let raw = &s[entry.dest.clone()];
        let original = anchors
            .get(raw)
            .ok_or("图片依据无法与原始 Word 部件配对。")?;
        result.push_str(&s[from..entry.dest.start]);
        result.push_str(original);
        from = entry.dest.end
    }
    result.push_str(&s[from..]);
    Ok(result)
}
