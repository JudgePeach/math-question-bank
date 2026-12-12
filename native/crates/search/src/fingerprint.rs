use crate::{features, text, FINGERPRINT_VERSION};
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};

#[derive(Default, Deserialize, Serialize, Clone)]
#[serde(default)]
pub struct Input {
    pub content: String,
    pub answer_markdown: String,
    pub question_type: String,
    pub visible_image_signatures: Vec<String>,
    pub tikz_signatures: Vec<String>,
    pub answer_asset_signatures: Vec<String>,
}

#[derive(Serialize, Deserialize, Clone, Debug, PartialEq, Eq)]
pub struct Fingerprint {
    pub fingerprint_version: u32,
    pub exact_hash: String,
    pub content_revision_hash: String,
    pub raw_content_hash: String,
    pub answer_hash: String,
    pub critical_math_hash: String,
    pub simhash_hex: String,
    pub bands: [u16; 8],
    pub text_bands: [String; 8],
    pub token_count: usize,
    pub choice_count: usize,
    pub subquestion_count: usize,
    pub figure_count: usize,
    pub canonical_text: String,
    pub canonical_stem: String,
    pub ordered_choices: Vec<String>,
    pub ordered_choices_hash: String,
    pub unordered_choices_hash: String,
    pub critical_tokens: Vec<String>,
    pub question_type: String,
    pub visible_image_signatures: Vec<String>,
    pub tikz_signatures: Vec<String>,
}

fn digest(data: impl AsRef<[u8]>) -> String {
    format!("{:x}", Sha256::digest(data))
}

fn json_digest(data: impl Serialize) -> String {
    digest(serde_json::to_vec(&data).expect("string-only fingerprint payload"))
}

pub fn fingerprint(input: &Input) -> Fingerprint {
    let (body, figures) = text::images(text::strip_attribution(&input.content));
    let (stem, choices) = text::choices(&body);
    let mut canonical = stem.clone();
    for (i, choice) in choices.iter().enumerate() {
        canonical.push_str(&format!("[[choice:{}]]{choice}", i + 1));
    }
    let critical = text::critical_tokens(&stem, &choices);
    let (simhash, text_bands, token_count) = features::compute(&canonical, &critical);
    let answer = text::normalize(&text::images(&input.answer_markdown).0);
    // Explicit key order also works when another workspace crate enables preserve_order.
    let answer_hash =
        json_digest(serde_json::json!({"assets":input.answer_asset_signatures,"text":answer}));
    let revision = json_digest(serde_json::json!({
        "answer_hash":answer_hash,"content":canonical,"question_type":input.question_type,
        "tikz_signatures":input.tikz_signatures,"visible_image_signatures":input.visible_image_signatures
    }));
    let mut sorted: Vec<_> = choices.iter().collect();
    sorted.sort_unstable();
    Fingerprint {
        fingerprint_version: FINGERPRINT_VERSION.into(),
        exact_hash: json_digest(serde_json::json!({"choices":choices,"stem":stem})),
        content_revision_hash: revision,
        raw_content_hash: digest(text::revision(&input.content)),
        answer_hash,
        critical_math_hash: json_digest(&critical),
        simhash_hex: format!("{simhash:032x}"),
        bands: std::array::from_fn(|i| (simhash >> (16 * (7 - i))) as u16),
        text_bands,
        token_count,
        choice_count: choices.len(),
        subquestion_count: text::subquestions(&stem),
        figure_count: figures
            .max(input.visible_image_signatures.len() + input.tikz_signatures.len()),
        canonical_text: canonical,
        canonical_stem: stem,
        ordered_choices_hash: json_digest(&choices),
        unordered_choices_hash: json_digest(sorted),
        ordered_choices: choices,
        critical_tokens: critical,
        question_type: input.question_type.clone(),
        visible_image_signatures: input.visible_image_signatures.clone(),
        tikz_signatures: input.tikz_signatures.clone(),
    }
}
