//! One bounded independent crop review. Coordinates from a transcription
//! cannot authorize inserting an image; require exact identity + all visual
//! checks. Uncertain/corrected proposals stay manual rather than guessing.
use base64::{engine::general_purpose::STANDARD, Engine};
use image::{DynamicImage, ImageFormat};
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::io::Cursor;
const PIXELS: u64 = 16_000_000;
const BYTES: usize = 24 << 20;
const CHECKS: [&str; 5] = [
    "same_figure",
    "full_graphic",
    "labels_complete",
    "no_foreign_content",
    "correct_anchor",
];
fn sha(b: &[u8]) -> String {
    format!("{:x}", Sha256::digest(b))
}
fn png(img: &DynamicImage) -> Option<Vec<u8>> {
    let mut c = Cursor::new(vec![]);
    img.write_to(&mut c, ImageFormat::Png).ok()?;
    Some(c.into_inner())
}
fn image_part(b: &[u8]) -> Value {
    json!({"type":"image_url","image_url":{"url":format!("data:image/png;base64,{}",STANDARD.encode(b))}})
}
type Box4 = [f64; 4];
fn rect(v: &Value) -> Option<Box4> {
    if v.as_object()?.len() != 4 {
        return None;
    }
    let b = [
        v["left"].as_f64()?,
        v["top"].as_f64()?,
        v["right"].as_f64()?,
        v["bottom"].as_f64()?,
    ];
    (b.iter().all(|n| (0.0..=1000.).contains(n))
        && b[2] - b[0] >= 1.
        && b[3] - b[1] >= 1.
        && (b[2] - b[0]) * (b[3] - b[1]) <= 800000.)
        .then_some(b)
}
fn overlap(a: Box4, b: Box4) -> bool {
    let area = |a: Box4| (a[2] - a[0]) * (a[3] - a[1]);
    (a[2].min(b[2]) - a[0].max(b[0])).max(0.) * (a[3].min(b[3]) - a[1].max(b[1])).max(0.)
        > 0.15 * area(a).min(area(b))
}
#[derive(Clone)]
pub struct Candidate {
    pub id: String,
    pub slot: String,
    pub png: Vec<u8>,
    pub record: Value,
}
pub struct Review {
    pub source: Vec<u8>,
    pub crops: Vec<Candidate>,
    pub messages: Value,
}
// Refuse uncertain anchors in literal/formula constructs. This is deliberately
// narrower than the editor parser: unresolved is preferable to a misplaced cut.
fn ordinary_anchor(before: &str) -> bool {
    let tail = before.rsplit("```").next().unwrap_or("");
    before.matches("```").count().is_multiple_of(2)
        && tail.matches('`').count().is_multiple_of(2)
        && tail.matches("$$").count().is_multiple_of(2)
        && tail.matches('$').count().is_multiple_of(2)
        && tail.matches(r"\(").count() == tail.matches(r"\)").count()
        && tail.matches(r"\[").count() == tail.matches(r"\]").count()
        && !tail.contains(r"\begin{verbatim}")
        && !tail.contains(r"\begin{lstlisting}")
        && !tail.contains("<!--")
}
impl Review {
    /// Source has already undergone a complete bounded decode and normalization.
    pub fn prepare(source: &[u8], md: &str, slots: &Value, proposed: &Value) -> Option<Self> {
        Self::prepare_stage(source, md, slots, proposed, "crop_initial")
    }
    fn prepare_stage(
        source: &[u8],
        md: &str,
        slots: &Value,
        proposed: &Value,
        stage: &str,
    ) -> Option<Self> {
        let slots = slots.as_array()?;
        let proposed = proposed.as_array()?;
        if slots.is_empty() || slots.len() > 20 || proposed.len() != slots.len() {
            return None;
        }
        let mut chosen = vec![];
        for s in slots {
            let name = s["slot"].as_str()?;
            let suffix = name.strip_prefix('图')?;
            if suffix.is_empty()
                || suffix.len() > 3
                || suffix.starts_with('0')
                || !suffix.bytes().all(|b| b.is_ascii_digit())
            {
                return None;
            }
            let placeholder = s["placeholder"].as_str()?;
            let (before, _) = md.split_once(placeholder)?;
            if md.matches(placeholder).count() != 1 || !ordinary_anchor(before) {
                return None;
            }
            let matches: Vec<_> = proposed.iter().filter(|v| v["slot"] == name).collect();
            if matches.len() != 1 {
                return None;
            }
            let f = matches[0];
            if f.as_object()?.keys().any(|k| {
                !matches!(
                    k.as_str(),
                    "slot" | "bbox" | "review_required" | "review_reason"
                )
            }) || f.get("review_required").is_some_and(|v| v != false)
            {
                return None;
            }
            let b = rect(&f["bbox"])?;
            if chosen.iter().any(|(_, other)| overlap(b, *other)) {
                return None;
            }
            chosen.push((s, b))
        }
        let img = image::load_from_memory(source).ok()?;
        let (w, h) = (img.width(), img.height());
        let mut pixels = w as u64 * h as u64;
        if pixels > PIXELS {
            return None;
        }
        let source = png(&img)?;
        let source_sha = sha(&source);
        let mut size = source.len();
        if size > BYTES {
            return None;
        }
        let mut crops = vec![];
        for (s, b) in chosen {
            let (x, y, r, bottom) = (
                (b[0] * f64::from(w) / 1000.).floor() as u32,
                (b[1] * f64::from(h) / 1000.).floor() as u32,
                (b[2] * f64::from(w) / 1000.).ceil() as u32,
                (b[3] * f64::from(h) / 1000.).ceil() as u32,
            );
            let (cw, ch) = (r - x, bottom - y);
            if cw.min(ch) < 4 || cw.max(ch) > 2400 || u64::from(cw) * u64::from(ch) > 4_000_000 {
                return None;
            }
            pixels += u64::from(cw) * u64::from(ch);
            if pixels > PIXELS {
                return None;
            }
            let bytes = png(&img.crop_imm(x, y, cw, ch))?;
            size += bytes.len();
            if size > BYTES {
                return None;
            }
            let record = json!({"id":s["id"],"slot":s["slot"],"source_sha256":source_sha,"crop_sha256":sha(&bytes),
                "source_dimensions":{"width":w,"height":h},"crop_dimensions":{"width":cw,"height":ch},
                "bbox":{"left":b[0],"top":b[1],"right":b[2],"bottom":b[3]},"bbox_pixels":{"left":x,"top":y,"right":r,"bottom":bottom},
                "bbox_coordinate_space":"full_source_0_1000","placeholder":s["placeholder"],"source_context":null,"raster_candidates":[]});
            crops.push(Candidate {
                id: s["id"].as_str()?.into(),
                slot: s["slot"].as_str()?.into(),
                png: bytes,
                record,
            })
        }
        let metadata = json!({"stage":stage,"markdown":md,"figures":crops.iter().map(|c|&c.record).collect::<Vec<_>>()});
        let prompt = include_str!("prompts/review.txt")
            .trim_end()
            .strip_suffix("{}")?
            .to_owned()
            + &metadata.to_string();
        let mut content = vec![
            json!({"type":"text","text":prompt}),
            json!({"type":"text","text":"整题原图（唯一全图坐标基准）"}),
            image_part(&source),
        ];
        for c in &crops {
            content.push(json!({"type":"text","text":format!("{} / {} 本次实际裁图",c.id,c.slot)}));
            content.push(image_part(&c.png))
        }
        Some(Self {
            source,
            crops,
            messages: json!([{"role":"user","content":content}]),
        })
    }
    /// A correction is a new adjudication of *different* bounded crop pixels,
    /// never a replay after a timeout or a way to publish an unverified box.
    pub fn correction(&self, answer: &str, md: &str) -> Option<Self> {
        self.accepted(answer)?; // enforce identity, exact schema, hashes and checks first
        let root: Value = serde_json::from_str(answer.trim()).ok()?;
        let mut proposed = vec![];
        let mut slots = vec![];
        let mut all = vec![];
        for crop in &self.crops {
            let old = rect(&crop.record["bbox"])?;
            let updated = root["figures"].as_array()?.iter().find(|e| {
                e["id"] == crop.id
                    && e["decision"] == "correct"
                    && e["checks"]["same_figure"] == true
                    && e["checks"]["correct_anchor"] == true
            });
            let mut use_box = old;
            if let Some(e) = updated {
                let new = rect(&e["corrected_bbox"])?;
                let (ow, oh) = (old[2] - old[0], old[3] - old[1]);
                let (nw, nh) = (new[2] - new[0], new[3] - new[1]);
                let widths = [
                    crop.record["source_dimensions"]["width"].as_f64()?,
                    crop.record["source_dimensions"]["height"].as_f64()?,
                ];
                let shift_ok = (0..4).all(|i| {
                    (new[i] - old[i]).abs()
                        <= (24000. / widths[i % 2]).max(0.35 * if i % 2 == 0 { ow } else { oh })
                });
                if new != old
                    && nw * nh <= 2.2 * ow * oh
                    && nw <= 1.5 * ow
                    && nh <= 1.5 * oh
                    && shift_ok
                    && !self
                        .crops
                        .iter()
                        .filter(|c| c.id != crop.id)
                        .any(|c| rect(&c.record["bbox"]).is_some_and(|other| overlap(other, new)))
                {
                    proposed.push(json!({"slot":crop.slot,"bbox":e["corrected_bbox"]}));
                    slots.push(crop.record.clone());
                    use_box = new;
                }
            }
            if all.iter().any(|b| overlap(*b, use_box)) {
                return None;
            }
            all.push(use_box);
        }
        if slots.is_empty() {
            return None;
        }
        let second = Self::prepare_stage(
            &self.source,
            md,
            &slots.into(),
            &proposed.into(),
            "crop_corrected",
        )?;
        let same_source = second.crops.iter().all(|c| {
            self.crops
                .iter()
                .find(|prev| prev.id == c.id)
                .is_some_and(|prev| {
                    prev.record["source_sha256"] == c.record["source_sha256"]
                        && prev.record["crop_sha256"] != c.record["crop_sha256"]
                })
        });
        same_source.then_some(second)
    }
    pub fn accepted(&self, answer: &str) -> Option<Vec<(&Candidate, Value)>> {
        let v: Value = serde_json::from_str(answer.trim()).ok()?;
        if v.as_object()?.len() != 1 {
            return None;
        }
        let entries = v["figures"].as_array()?;
        if entries.len() > self.crops.len() {
            return None;
        }
        let mut ids = std::collections::HashSet::new();
        let mut accepted = vec![];
        for e in entries {
            if e.as_object()?.len() != 8
                || ![
                    "id",
                    "slot",
                    "source_sha256",
                    "crop_sha256",
                    "decision",
                    "checks",
                    "corrected_bbox",
                    "evidence",
                ]
                .iter()
                .all(|k| e.get(k).is_some())
            {
                return None;
            }
            let c = self.crops.iter().find(|c| e["id"] == c.id)?;
            if !ids.insert(&c.id)
                || ["slot", "source_sha256", "crop_sha256"]
                    .iter()
                    .any(|k| e[k] != c.record[k])
            {
                return None;
            }
            let checks = &e["checks"];
            if checks.as_object()?.len() != 5 || !CHECKS.iter().all(|k| checks[k].is_boolean()) {
                return None;
            }
            let evidence = e["evidence"].as_str()?.trim();
            if evidence.is_empty() || evidence.chars().count() > 500 {
                return None;
            }
            match e["decision"].as_str()? {
                "accepted" | "uncertain" if e["corrected_bbox"].is_null() => (),
                "correct" if rect(&e["corrected_bbox"]).is_some() => (),
                _ => return None,
            }
            if e["decision"] == "accepted" && CHECKS.iter().all(|k| checks[k] == true) {
                accepted.push((c,json!({"status":"verified","checks":checks,"corrected":false,"attempts":1,"evidence":evidence,"source_sha256":c.record["source_sha256"],"crop_sha256":c.record["crop_sha256"]})))
            }
        }
        Some(accepted)
    }
}
