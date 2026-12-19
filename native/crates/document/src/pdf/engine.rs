use super::{
    evidence::{self, sha, Page, Rect},
    ffi,
};
use base64::{engine::general_purpose::STANDARD, Engine};
use mathbank_core::files;
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::{
    collections::BTreeMap,
    io,
    path::Path,
    sync::atomic::{AtomicUsize, Ordering},
};

const MAX_SOURCE: usize = 16 * 1024 * 1024;
const MAX_SELECTION: usize = 32;
const CACHE_LIMIT: u64 = 3 << 20;
const TOTAL_EVIDENCE: u64 = 8 << 20;
const SCHEMA: &str = "native-pdf-evidence-v1";
const COORDS: &str = "displayed_page_points_top_left_xyxy";
static ACTIVE: AtomicUsize = AtomicUsize::new(0);
pub(super) struct Permit;
impl Permit {
    pub(super) fn acquire() -> Result<Self, String> {
        let mut n = ACTIVE.load(Ordering::Acquire);
        loop {
            if n >= 2 {
                return Err("PDF_BUSY".into());
            }
            match ACTIVE.compare_exchange_weak(n, n + 1, Ordering::AcqRel, Ordering::Acquire) {
                Ok(_) => break,
                Err(next) => n = next,
            }
        }
        Ok(Self)
    }
}
impl Drop for Permit {
    fn drop(&mut self) {
        ACTIVE.fetch_sub(1, Ordering::Release);
    }
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Request<'a> {
    operation: &'a str,
    pdf_base64: &'a str,
    page_indices: Option<Vec<u32>>,
    page_index: Option<u32>,
    dpi: Option<u16>,
    bbox: Option<Rect>,
}
#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct Record {
    schema: String,
    sdk: String,
    document_sha256: String,
    page_index: u32,
    evidence_sha256: String,
    page: Page,
}

fn cached(
    doc: &mut ffi::Document<'_>,
    dir: &Path,
    source: &str,
    idx: u32,
) -> Result<(Page, bool, u64), String> {
    let path = dir.join(format!("page-{idx}.json"));
    match files::read(&path, CACHE_LIMIT) {
        Ok(data) => {
            let r: Record = serde_json::from_slice(&data).map_err(|_| "PDF_CHECKPOINT_INVALID")?;
            if r.schema != SCHEMA
                || r.sdk != ffi::version()
                || r.document_sha256 != source
                || r.page_index != idx
                || r.page.page_index != idx
                || sha(&serde_json::to_vec(&r.page).map_err(|_| "PDF_CHECKPOINT_INVALID")?)
                    != r.evidence_sha256
                || sha(r.page.text.as_bytes()) != r.page.text_sha256
            {
                return Err("PDF_CHECKPOINT_INVALID".into());
            }
            return Ok((r.page, true, data.len() as u64));
        }
        Err(e) if e.kind() == io::ErrorKind::NotFound => {}
        Err(_) => return Err("PDF_CHECKPOINT_UNREADABLE".into()),
    }
    let page = evidence::page(idx, doc.page(idx, 0, None)?)?;
    let evidence_sha256 = sha(&serde_json::to_vec(&page).map_err(|_| "PDF_CHECKPOINT_ENCODE")?);
    let r = Record {
        schema: SCHEMA.into(),
        sdk: ffi::version().into(),
        document_sha256: source.into(),
        page_index: idx,
        evidence_sha256,
        page,
    };
    let encoded = serde_json::to_vec(&r).map_err(|_| "PDF_CHECKPOINT_ENCODE")?;
    if encoded.len() as u64 > CACHE_LIMIT {
        return Err("PDF_PAGE_EVIDENCE_LIMIT".into());
    }
    if let Err(err) = files::atomic(&path, &encoded, false) {
        // Concurrent publication can only win with the same immutable packet.
        if err.kind() != io::ErrorKind::AlreadyExists
            || files::read(&path, CACHE_LIMIT).ok().as_deref() != Some(&encoded[..])
        {
            return Err("PDF_CHECKPOINT_WRITE_FAILED".into());
        }
    }
    Ok((r.page, false, encoded.len() as u64))
}

/// cache is a server-owned directory, checked/created under the trusted project
/// root by the caller. Cache keys never use user paths, task IDs or text.
/// Only evidence is reusable; a draft or OCR verdict is never trusted from cache.
pub fn dispatch(input: &Value, cache: &Path) -> Result<Value, String> {
    let req = Request::deserialize(input).map_err(|_| "PDF_INVALID_REQUEST")?;
    if !matches!(req.operation, "inspect" | "render" | "split") {
        return Err("PDF_UNKNOWN_OPERATION".into());
    }
    let render = req.operation == "render";
    if (render && req.page_indices.is_some())
        || (!render && (req.page_index.is_some() || req.bbox.is_some() || req.dpi.is_some()))
    {
        return Err("PDF_INVALID_OPERATION_PARAMETERS".into());
    }
    if req.pdf_base64.len() > MAX_SOURCE.div_ceil(3) * 4 {
        return Err("PDF_SOURCE_TOO_LARGE".into());
    }
    let _permit = Permit::acquire()?;
    let bytes = STANDARD
        .decode(req.pdf_base64)
        .map_err(|_| "PDF_INVALID_BASE64")?;
    if bytes.len() > MAX_SOURCE || !bytes.starts_with(b"%PDF-") {
        return Err("PDF_INVALID_SOURCE".into());
    }
    let mut doc = ffi::Document::open(&bytes)?;
    let source = sha(&bytes);
    if render {
        let idx = req.page_index.unwrap_or(0);
        let dpi = req.dpi.unwrap_or(72);
        if !(36..=300).contains(&dpi) {
            return Err("PDF_INVALID_DPI".into());
        }
        let r = doc.page(idx, dpi, req.bbox)?;
        return Ok(
            json!({"status":"success","document_sha256":source,"source_page_count":doc.count,
            "page_index":idx,"coordinate_space":COORDS,"dpi":dpi,"bounds":r.bounds,"bbox":r.bbox,
            "pixel_bbox":r.pixels,"width":r.pixels[2]-r.pixels[0],"height":r.pixels[3]-r.pixels[1],
            "mime_type":"image/png","png_sha256":sha(&r.data),"png_base64":STANDARD.encode(&r.data),
            "mupdf_warning":r.warnings,"mupdf_version":ffi::version()}),
        );
    }
    let indices = match req.page_indices {
        Some(v) => v,
        None if doc.count <= MAX_SELECTION as u32 => (0..doc.count).collect(),
        None => return Err("PDF_EXPLICIT_PAGE_RANGE_REQUIRED".into()),
    };
    if indices.is_empty()
        || indices.len() > MAX_SELECTION
        || indices.iter().any(|n| *n >= doc.count)
        || indices.windows(2).any(|v| v[0] >= v[1])
    {
        return Err("PDF_INVALID_PAGE_SELECTION".into());
    }
    files::directory(cache).map_err(|_| "PDF_CACHE_DIRECTORY_INVALID")?;
    let version = sha(format!("{SCHEMA}:{}", ffi::version()).as_bytes());
    let directory = cache.join(&version[..16]).join(&source);
    files::descend(cache, &directory, true).map_err(|_| "PDF_CACHE_DIRECTORY_INVALID")?;
    let mut pages = BTreeMap::new();
    let mut hits = Vec::new();
    let mut failures = Vec::new();
    let mut total = 0;
    for &idx in &indices {
        if total > TOTAL_EVIDENCE {
            failures.push(json!({"page_index":idx,"code":"PDF_TOTAL_EVIDENCE_LIMIT"}));
            continue;
        }
        match cached(&mut doc, &directory, &source, idx) {
            Ok((page, hit, size)) => {
                total += size;
                if total > TOTAL_EVIDENCE {
                    failures.push(json!({"page_index":idx,"code":"PDF_TOTAL_EVIDENCE_LIMIT"}));
                    continue;
                }
                if hit {
                    hits.push(idx);
                }
                pages.insert(idx, page);
            }
            Err(code) => failures.push(json!({"page_index":idx,"code":code})),
        }
    }
    let (questions, review) = if req.operation == "split" {
        evidence::split(&pages, &indices, doc.count, &source)
    } else {
        (vec![], vec![])
    };
    let incomplete = !failures.is_empty()
        || !review.is_empty()
        || questions.iter().any(|q| {
            q["quality_reasons"]
                .as_array()
                .is_some_and(|r| !r.is_empty())
        });
    Ok(
        json!({"status":if incomplete{"partial"}else{"success"},"document_sha256":source,
        "source_page_count":doc.count,"coordinate_space":COORDS,"mupdf_version":ffi::version(),
        "selected_page_indices":indices,"pages":pages.values().collect::<Vec<_>>(),
        "cache_hits":hits,"questions":questions,"failures":failures,"review":review,
        "engine":"mupdf_native_evidence","auto_adopt":false,"model_requests":0}),
    )
}
