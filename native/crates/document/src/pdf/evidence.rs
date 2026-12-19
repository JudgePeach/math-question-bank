use super::ffi::PageOutput;
use regex::Regex;
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::{
    collections::{BTreeMap, BTreeSet},
    sync::LazyLock,
};

pub(super) fn sha(bytes: &[u8]) -> String {
    format!("{:x}", Sha256::digest(bytes))
}
pub(super) type Rect = [f32; 4];
#[derive(Serialize, Deserialize)]
pub(super) struct Line {
    pub text: String,
    pub bbox: Rect,
}
#[derive(Serialize, Deserialize)]
pub(super) struct Figure {
    pub kind: String,
    pub bbox: Rect,
    pub review_status: String,
}
#[derive(Serialize, Deserialize)]
pub(super) struct Page {
    pub page_index: u32,
    pub bounds: Rect,
    pub text: String,
    pub text_sha256: String,
    pub lines: Vec<Line>,
    pub figures: Vec<Figure>,
    pub quality_reasons: BTreeSet<String>,
}
static EMPTY: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(
    r"[:：=]\s*[+×÷−-]\s*=|=\s+=|=\s*[，。；;]|(?:概率|斜率|面积|体积|距离|系数|弦长|半径)(?:为|是|等于)\s*[，。；;]").unwrap()
});
static NUMBER: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(r"^\s*(?:([1-9][0-9]{0,3})(?:[、．]|[.](?:[^\d]|$))|第\s*([1-9][0-9]{0,3})\s*题)")
        .unwrap()
});

static AMBIGUOUS_MARKER: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(
        r"^\s*(?:[0-9０-９]{1,4}[)）:：]|[（(][0-9０-９]{1,4}[）)]|[一二三四五六七八九十]{1,3}、)",
    )
    .unwrap()
});
pub(super) fn observed_number(text: &str) -> Option<u32> {
    let c = NUMBER.captures(text)?;
    c.get(1).or_else(|| c.get(2))?.as_str().parse().ok()
}
pub(super) fn page(index: u32, raw: PageOutput) -> Result<Page, String> {
    let records: Vec<Vec<Value>> =
        serde_json::from_slice(&raw.data).map_err(|_| "PDF_INVALID_GEOMETRY")?;
    let mut reasons = BTreeSet::new();
    let mut lines = Vec::new();
    let mut figures = Vec::new();
    if raw.warnings {
        reasons.insert("mupdf_reported_warning".into());
    }
    for row in records {
        let kind = row
            .first()
            .and_then(Value::as_i64)
            .ok_or("PDF_INVALID_RECORD")?;
        let bbox_bits: [u32; 4] =
            serde_json::from_value(row.get(1).ok_or("PDF_INVALID_RECORD")?.clone())
                .map_err(|_| "PDF_INVALID_GEOMETRY")?;
        let bbox = bbox_bits.map(f32::from_bits);
        if kind == 0 {
            let codes = row
                .get(2)
                .and_then(Value::as_array)
                .ok_or("PDF_INVALID_TEXT")?;
            let mut text = String::new();
            for code in codes {
                let c = code
                    .as_u64()
                    .and_then(|n| u32::try_from(n).ok())
                    .and_then(char::from_u32)
                    .unwrap_or(char::REPLACEMENT_CHARACTER);
                if c == '\u{fffd}'
                    || c.is_control()
                    || matches!(c as u32,0xe000..=0xf8ff|0xf0000..=0xffffd|0x100000..=0x10fffd)
                {
                    reasons.insert("unmapped_or_control_glyph".into());
                }
                text.push(c);
            }
            if row.get(3).and_then(Value::as_i64) == Some(1) {
                reasons.insert("offset_small_glyph_script_geometry".into());
            }
            if row.get(4).and_then(Value::as_i64) == Some(1) {
                reasons.insert("unmapped_or_invisible_text".into());
            }
            if AMBIGUOUS_MARKER.is_match(&text) {
                reasons.insert("possible_subitem_or_unhandled_number".into());
            }
            if EMPTY.is_match(&text) {
                reasons.insert("empty_math_operand".into());
            }
            if text.contains('√')
                || text
                    .chars()
                    .any(|c| matches!(c, '∫' | '∑' | '∏' | '∮' | '⎛' | '⎝'))
            {
                reasons.insert("two_dimensional_math".into());
            }
            lines.push(Line { text, bbox });
        } else {
            let k = match kind {
                1 => "image",
                3 => "vector",
                4 => "grid",
                _ => "other",
            };
            reasons.insert("graphic_or_table_requires_visual_review".into());
            figures.push(Figure {
                kind: k.into(),
                bbox,
                review_status: "candidate_only".into(),
            });
        }
    }
    let text = lines
        .iter()
        .map(|l| l.text.as_str())
        .collect::<Vec<_>>()
        .join("\n");
    if text.trim().is_empty() {
        reasons.insert("no_native_text".into());
    }
    if lines.windows(2).any(|p| {
        p[1].bbox[1] + 1. < p[0].bbox[1]
            || (p[1].bbox[1] - p[0].bbox[1]).abs() < 1.0 && p[1].bbox[0] > p[0].bbox[2] + 2.0
    }) {
        reasons.insert("ambiguous_reading_order".into());
    }
    Ok(Page {
        page_index: index,
        bounds: raw.bounds,
        text_sha256: sha(text.as_bytes()),
        text,
        lines,
        figures,
        quality_reasons: reasons,
    })
}

#[derive(Serialize, Clone)]
struct Span {
    page_index: u32,
    first_line: usize,
    end_line: usize,
}
struct Draft {
    number: u32,
    spans: Vec<Span>,
    reasons: BTreeSet<String>,
}
type Pages = BTreeMap<u32, Page>;
fn take(
    d: &mut Option<Draft>,
    end_uncertain: bool,
    out: &mut Vec<Value>,
    pages: &Pages,
    source: &str,
) {
    if let Some(mut d) = d.take() {
        if end_uncertain {
            d.reasons.insert("open_boundary".into());
        }
        let parts = d
            .spans
            .iter()
            .flat_map(|s| {
                pages[&s.page_index].lines[s.first_line..s.end_line]
                    .iter()
                    .map(|l| l.text.as_str())
            })
            .collect::<Vec<_>>();
        let content = parts.join("\n");
        out.push(json!({"number":d.number,"content":content,"source_page_index":d.spans[0].page_index,
            "source":{"document_sha256":source,"text_sha256":sha(content.as_bytes()),"spans":d.spans,
                      "basis":"exact_native_line_ranges","original_verified":false},
            "review_required":true,"quality_reasons":d.reasons}));
    }
}
/// Only an observed source marker starts a draft. Never infer a question number
/// from its position, guess the owner of a figure, or bridge a missing page.
pub(super) fn split(
    pages: &Pages,
    indices: &[u32],
    page_count: u32,
    source: &str,
) -> (Vec<Value>, Vec<Value>) {
    let mut drafts = Vec::new();
    let mut review = Vec::new();
    let mut current: Option<Draft> = None;
    let mut last_page: Option<u32> = None;
    let mut last_number: Option<u32> = None;
    for &idx in indices {
        if last_page.is_some_and(|p| p + 1 != idx) {
            take(&mut current, true, &mut drafts, pages, source);
            last_number = None;
        }
        last_page = Some(idx);
        let Some(page) = pages.get(&idx) else {
            take(&mut current, true, &mut drafts, pages, source);
            last_number = None;
            continue;
        };
        if !page.quality_reasons.is_empty() {
            review.push(json!({"page_index":idx,"reasons":page.quality_reasons}));
        }
        // An image-only or failed page can contain an unknown question boundary.
        if page.text.trim().is_empty() {
            take(&mut current, true, &mut drafts, pages, source);
            last_number = None;
            continue;
        }
        let mut unassigned = 0;
        for (n, l) in page.lines.iter().enumerate() {
            if let Some(num) = observed_number(&l.text) {
                take(&mut current, false, &mut drafts, pages, source);
                let mut reasons = page.quality_reasons.clone();
                if last_number.is_some_and(|v| v + 1 != num) {
                    reasons.insert("nonconsecutive_source_numbers".into());
                    review.push(json!({"page_index":idx,"line":n,"reason":"nonconsecutive_source_numbers","previous_number":last_number,"number":num}));
                }
                current = Some(Draft {
                    number: num,
                    spans: vec![],
                    reasons,
                });
                last_number = Some(num);
            }
            if let Some(d) = &mut current {
                d.reasons.extend(page.quality_reasons.iter().cloned());
                if let Some(s) = d.spans.last_mut().filter(|s| s.page_index == idx) {
                    s.end_line = n + 1;
                } else {
                    d.spans.push(Span {
                        page_index: idx,
                        first_line: n,
                        end_line: n + 1,
                    });
                }
            } else {
                unassigned += 1;
            }
        }
        if unassigned > 0 {
            review.push(json!({"page_index":idx,"reason":"unassigned_source_lines","first_line":0,"end_line":unassigned}));
        }
    }
    take(
        &mut current,
        last_page.is_some_and(|i| i + 1 < page_count),
        &mut drafts,
        pages,
        source,
    );
    (drafts, review)
}
