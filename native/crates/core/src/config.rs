use crate::{paths::Project, Error};
use serde::Serialize;
use std::{collections::BTreeMap, fs, io};

pub type Settings = BTreeMap<String, String>;

/// Read only settings needed by this stage. Never put model credentials in
/// diagnostics or mutate the process environment from a configuration loader.
pub fn read_settings(project: &Project, overrides: &Settings) -> Result<Settings, Error> {
    let input = match fs::read_to_string(project.environment()) {
        Ok(value) => value,
        Err(e) if e.kind() == io::ErrorKind::NotFound => String::new(),
        Err(_) => return Err(Error::Config),
    };
    let mut values = Settings::new();
    for line in input.trim_start_matches('\u{feff}').lines() {
        let line = line.trim();
        let Some((key, raw)) = line.strip_prefix("export ").unwrap_or(line).split_once('=') else {
            continue;
        };
        let key = key.trim();
        if !KEYS.contains(&key) || overrides.contains_key(key) {
            continue;
        }
        let raw = raw.trim();
        let value = if matches!(key, "MATHBANK_HOST" | "MATHBANK_PORT") {
            let parts = shlex::split(raw).ok_or(Error::Config)?;
            if parts.len() > 1 {
                return Err(Error::Config);
            }
            parts.into_iter().next().unwrap_or_default()
        } else if raw.starts_with(['\'', '"']) {
            let quote = raw.chars().next().unwrap();
            let (v, rest) = raw[1..].split_once(quote).ok_or(Error::Config)?;
            if !rest.trim().is_empty() && !rest.trim().starts_with('#') {
                return Err(Error::Config);
            }
            v.to_owned()
        } else {
            let end = raw
                .match_indices('#')
                .find(|(i, _)| raw[..*i].ends_with(char::is_whitespace))
                .map_or(raw.len(), |(i, _)| i);
            raw[..end].trim().to_owned()
        };
        values.insert(key.to_owned(), value);
    }
    for &key in KEYS {
        if let Some(value) = overrides.get(key) {
            values.insert(key.to_owned(), value.clone());
        }
    }
    Ok(values)
}

pub fn process_overrides() -> Settings {
    KEYS.iter()
        .filter_map(|&key| std::env::var(key).ok().map(|s| (key.into(), s)))
        .collect()
}

const MIB: u32 = 1024 * 1024;

macro_rules! policies {
    ($($field:ident: ($key:literal, $default:expr, $min:expr, $max:expr, $unit:expr)),+ $(,)?) => {
        const KEYS: &[&str] = &["MATHBANK_HOST", "MATHBANK_PORT", "MATHBANK_QA_ENABLED", $($key),+];

        #[derive(Debug, Serialize, Eq, PartialEq)]
        pub struct Policy {
            $(pub $field: u32,)+
            pub qa_enabled: bool,
            pub invalid_keys: Vec<&'static str>,
        }

        impl Policy {
            pub fn resolve(values: &Settings) -> Self {
                let mut invalid_keys = Vec::new();
                let mut bounded = |key: &'static str, default:u32, min:u32, max:u32| {
                    let Some(raw) = values.get(key) else {return default;};
                    let s = raw.trim();
                    if s.len() <= max.to_string().len() && s.bytes().all(|b| b.is_ascii_digit()) {
                        if let Ok(n) = s.parse::<u32>() {
                            if (min..=max).contains(&n) { return n; }
                        }
                    }
                    invalid_keys.push(key);
                    default
                };
                let qa_enabled = !values.get("MATHBANK_QA_ENABLED").is_some_and(
                    |s| matches!(s.trim().to_ascii_lowercase().as_str(),"0"|"false"|"no"|"off"));
                Self { $($field: bounded($key,$default,$min,$max)*$unit,)+ qa_enabled, invalid_keys }
            }
        }
    }
}

policies! {
    image_upload_bytes: ("MATHBANK_MAX_IMAGE_MIB", 10, 1, 64, MIB),
    image_pixels: ("MATHBANK_MAX_IMAGE_MEGAPIXELS", 30, 1, 120, 1_000_000),
    normalized_image_bytes: ("MATHBANK_MAX_NORMALIZED_IMAGE_MIB", 20, 1, 64, MIB),
    document_upload_bytes: ("MATHBANK_MAX_DOCUMENT_MIB", 30, 1, 256, MIB),
    text_source_bytes: ("MATHBANK_MAX_TEXT_SOURCE_MIB", 5, 1, 32, MIB),
    pdf_pages: ("MATHBANK_MAX_PDF_PAGES", 80, 1, 500, 1),
    document_workers: ("MATHBANK_DOCUMENT_WORKERS", 2, 1, 4, 1),
    document_queue: ("MATHBANK_DOCUMENT_QUEUE", 4, 0, 64, 1),
    classify_images: ("MATHBANK_CLASSIFY_MAX_IMAGES", 4, 1, 12, 1),
    classify_image_bytes: ("MATHBANK_CLASSIFY_IMAGE_MIB", 4, 1, 16, MIB),
    pdf_ocr_workers: ("PDF_OCR_CONCURRENCY", 4, 1, 12, 1),
    request_seconds: ("MATHBANK_AI_REQUEST_TIMEOUT_SECONDS", 900, 60, 7200, 1),
    document_seconds: ("MATHBANK_DOCUMENT_AI_TIMEOUT_SECONDS", 1800, 60, 7200, 1),
}
