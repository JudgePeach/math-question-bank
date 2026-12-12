use crate::{features::compact, text::number, Fingerprint};
use serde::Serialize;
use std::{collections::HashMap, hash::Hash};

fn kind(t: &str) -> usize {
    if number(t) {
        return 0;
    }
    match t {
        "<" | ">" | "<=" | ">=" | "!=" | "==" | "=" | "≤" | "≥" | "≠" | "≈" | "≡" | "∈" | "∉"
        | "∋" | "⊂" | "⊆" | "⊄" | "⊊" | "⊃" | "⊇" | "⊅" | "⊋" | r"\le" | r"\ge" | r"\neq"
        | r"\in" | r"\notin" | r"\subset" | r"\subseteq" | r"\supset" | r"\supseteq"
        | r"\approx" | r"\equiv" | "不超过" | "不少于" | "不大于" | "不小于" | "大于等于"
        | "小于等于" | "不等于" | "大于" | "小于" | "等于" | "正数" | "负数" | "非正" | "非负"
        | "为正" | "为负" => 1,
        "∀" | "∃" | "∄" | "任意" | "任一" | "所有" | "每个" | "存在" | "不存在" | "有且仅有"
        | "至少一个" | "至多一个" | "至少" | "至多" | r"\forall" | r"\exists" | r"\nexists" => {
            2
        }
        "+" | "-" | "×" | "÷" | "*" | "/" | "^" | "_" | "|" | r"\times" | r"\div" | r"\pm"
        | r"\mp" | r"\cup" | r"\cap" | "单调递增" | "单调递减" | "递增" | "递减" | "增加"
        | "减少" | "上升" | "下降" | "最大" | "最小" | "奇数" | "偶数" => 4,
        _ if !t.is_empty()
            && (t.bytes().all(|b| b.is_ascii_alphabetic())
                || t.chars().all(|c| ('\u{370}'..='\u{3ff}').contains(&c))
                || matches!(
                    t.strip_prefix('\\'),
                    Some(
                        "alpha"
                            | "beta"
                            | "gamma"
                            | "delta"
                            | "epsilon"
                            | "varepsilon"
                            | "zeta"
                            | "eta"
                            | "theta"
                            | "vartheta"
                            | "iota"
                            | "kappa"
                            | "lambda"
                            | "mu"
                            | "nu"
                            | "xi"
                            | "pi"
                            | "varpi"
                            | "rho"
                            | "varrho"
                            | "sigma"
                            | "varsigma"
                            | "tau"
                            | "upsilon"
                            | "phi"
                            | "varphi"
                            | "chi"
                            | "psi"
                            | "omega"
                            | "Gamma"
                            | "Delta"
                            | "Theta"
                            | "Lambda"
                            | "Xi"
                            | "Pi"
                            | "Sigma"
                            | "Upsilon"
                            | "Phi"
                            | "Psi"
                            | "Omega"
                    )
                )) =>
        {
            3
        }
        _ => 5,
    }
}

fn categories(tokens: &[String]) -> ([Vec<&str>; 5], Vec<(usize, &str)>) {
    let mut lists: [Vec<&str>; 5] = Default::default();
    let mut shape = Vec::with_capacity(tokens.len());
    for t in tokens {
        let k = kind(t);
        if k == 5 {
            shape.push((k, t.as_str()));
        } else {
            lists[k].push(t);
            shape.push((k, ""));
        }
    }
    (lists, shape)
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum Level {
    None,
    PossibleVariant,
    Probable,
    Exact,
}

#[derive(Debug, Serialize)]
pub struct Comparison {
    pub classification: Level,
    pub score: f64,
    pub reasons: Vec<&'static str>,
    pub needs_visual_review: bool,
    pub auto_merge_allowed: bool,
}

#[derive(Serialize)]
pub struct Ranked {
    pub candidate_index: usize,
    pub comparison: Comparison,
}

fn visual(a: &Fingerprint, b: &Fingerprint, reasons: &mut Vec<&'static str>) -> bool {
    if a.figure_count != b.figure_count {
        reasons.push(if a.figure_count.min(b.figure_count) == 0 {
            "FIGURE_MISSING"
        } else {
            "FIGURE_COUNT_DIFF"
        });
        return true;
    }
    if a.figure_count == 0 {
        return false;
    }
    for fp in [a, b] {
        let sig = fp
            .visible_image_signatures
            .iter()
            .chain(&fp.tikz_signatures);
        if sig.clone().count() < fp.figure_count || sig.take(fp.figure_count).any(String::is_empty)
        {
            reasons.push("VISUAL_SIGNATURE_PENDING");
            return true;
        }
    }
    if a.visible_image_signatures != b.visible_image_signatures {
        reasons.push("FIGURE_DIFF");
    }
    if a.tikz_signatures != b.tikz_signatures {
        reasons.push("TIKZ_DIFF");
    }
    if reasons.is_empty() {
        reasons.push("FIGURE_EXACT");
        false
    } else {
        true
    }
}

pub fn compare(a: &Fingerprint, b: &Fingerprint) -> Comparison {
    let mut out = Comparison {
        classification: Level::None,
        score: 0.0,
        reasons: vec![],
        needs_visual_review: false,
        auto_merge_allowed: false,
    };
    let reasons = &mut out.reasons;
    if a.fingerprint_version != b.fingerprint_version {
        reasons.push("FINGERPRINT_VERSION_MISMATCH");
        return out;
    }
    out.needs_visual_review = visual(a, b, reasons);
    if a.question_type != b.question_type {
        reasons.push("TYPE_DIFF");
    }
    if a.answer_hash != b.answer_hash {
        reasons.push("ANSWER_DIFF");
    }
    if a.exact_hash == b.exact_hash {
        reasons.push("EXACT_TEXT");
        if a.raw_content_hash != b.raw_content_hash {
            reasons.push("SAFE_NORMALIZATION_ONLY");
        }
        out.classification = if out.needs_visual_review {
            Level::Probable
        } else {
            Level::Exact
        };
        out.score = 1.0;
        return out;
    }
    let x = compact(&a.canonical_text);
    let y = compact(&b.canonical_text);
    let len = x.len().min(y.len());
    let seq = ratio(
        &a.canonical_text.chars().collect::<Vec<_>>(),
        &b.canonical_text.chars().collect::<Vec<_>>(),
    );
    let empty = a.critical_tokens.is_empty() && b.critical_tokens.is_empty();
    let math = if empty {
        0.0
    } else {
        ratio(&a.critical_tokens, &b.critical_tokens)
    };
    let structure = [
        a.choice_count == b.choice_count,
        a.subquestion_count == b.subquestion_count,
        a.figure_count == b.figure_count,
    ]
    .into_iter()
    .filter(|v| *v)
    .count() as f64
        / 3.0;
    let score =
        (0.35 * seq + 0.25 * jaccard(&x, &y) + 0.30 * math + 0.10 * structure).clamp(0.0, 1.0);
    // Round only after classifying. Scaling by 1e6 first would double-round ties.
    out.score = format!("{score:.6}").parse().unwrap();
    if a.choice_count > 0
        && a.choice_count == b.choice_count
        && a.canonical_stem == b.canonical_stem
        && a.unordered_choices_hash == b.unordered_choices_hash
        && a.ordered_choices_hash != b.ordered_choices_hash
    {
        reasons.push("OPTION_ORDER_CHANGED");
        out.classification = Level::Probable;
        out.score = out.score.max(0.9);
        return out;
    }
    if a.choice_count != b.choice_count {
        reasons.push("OPTION_COUNT_DIFF");
    }
    classify(a, b, len, score, empty, &mut out);
    out
}

// SequenceMatcher(autojunk=False): earlier left and then earlier right wins ties.
fn ratio<T: Eq + Hash>(a: &[T], b: &[T]) -> f64 {
    if a == b {
        return 1.0;
    }
    let mut positions = HashMap::<&T, Vec<usize>>::new();
    for (j, v) in b.iter().enumerate() {
        positions.entry(v).or_default().push(j);
    }
    let mut matches = 0;
    let mut ranges = vec![(0, a.len(), 0, b.len())];
    let mut lengths = vec![(0, 0); b.len() + 1];
    let mut row = 0;
    while let Some((al, ah, bl, bh)) = ranges.pop() {
        let (mut ai, mut bj, mut best) = (al, bl, 0);
        row += 1;
        for (i, v) in a.iter().enumerate().take(ah).skip(al) {
            row += 1;
            let Some(cols) = positions.get(v) else {
                continue;
            };
            let first = cols.partition_point(|j| *j < bl);
            let end = cols.partition_point(|j| *j < bh);
            for &j in cols[first..end].iter().rev() {
                let (previous, l) = lengths[j];
                let n = if previous == row - 1 { l + 1 } else { 1 };
                lengths[j + 1] = (row, n);
                if n > best || (n == best && i + 1 - n == ai && j + 1 - n < bj) {
                    (ai, bj, best) = (i + 1 - n, j + 1 - n, n);
                }
            }
        }
        if best == 0 {
            continue;
        }
        matches += best;
        if al < ai && bl < bj {
            ranges.push((al, ai, bl, bj));
        }
        if ai + best < ah && bj + best < bh {
            ranges.push((ai + best, ah, bj + best, bh));
        }
    }
    2.0 * matches as f64 / (a.len() + b.len()) as f64
}

fn jaccard(a: &[char], b: &[char]) -> f64 {
    let mut counts = HashMap::<&[char], usize>::new();
    let mut union = 0;
    let mut common = 0;
    for gram in a.windows(a.len().clamp(1, 3)) {
        *counts.entry(gram).or_default() += 1;
        union += 1;
    }
    for gram in b.windows(b.len().clamp(1, 3)) {
        if let Some(count) = counts.get_mut(gram).filter(|n| **n > 0) {
            *count -= 1;
            common += 1;
        } else {
            union += 1;
        }
    }
    common as f64 / union.max(1) as f64
}

fn classify(
    a: &Fingerprint,
    b: &Fingerprint,
    len: usize,
    score: f64,
    empty: bool,
    out: &mut Comparison,
) {
    let reasons = &mut out.reasons;
    let (probable, variant) = if len < 20 { (0.94, 0.75) } else { (0.88, 0.68) };
    if a.critical_math_hash == b.critical_math_hash {
        reasons.push("CRITICAL_MATH_MATCH");
        if score >= probable {
            out.classification = Level::Probable;
        }
    } else {
        let (left, ls) = categories(&a.critical_tokens);
        let (right, rs) = categories(&b.critical_tokens);
        let before = reasons.len();
        for (i, reason) in [
            "NUMBER_CHANGED",
            "RELATION_CHANGED",
            "QUANTIFIER_CHANGED",
            "VARIABLE_CHANGED",
            "OPERATOR_CHANGED",
        ]
        .into_iter()
        .enumerate()
        {
            if left[i] != right[i] {
                reasons.push(reason);
            }
        }
        if before == reasons.len() {
            reasons.push("MATH_STRUCTURE_CHANGED");
        }
        if score >= variant || (score >= 0.60 && !a.critical_tokens.is_empty() && ls == rs) {
            out.classification = Level::PossibleVariant;
        } else if empty && len >= 24 && score >= 0.94 {
            out.classification = Level::Probable;
        }
    }
    if out.classification == Level::None {
        reasons
            .retain(|r| matches!(*r, "TYPE_DIFF" | "OPTION_COUNT_DIFF") || r.ends_with("_CHANGED"));
        out.needs_visual_review = false;
    }
}

pub fn rank(query: &Fingerprint, candidates: &[Fingerprint], limit: usize) -> Vec<Ranked> {
    if limit == 0 {
        return Vec::new();
    }
    let mut results: Vec<_> = candidates
        .iter()
        .enumerate()
        .filter_map(|(candidate_index, item)| {
            let comparison = compare(query, item);
            (comparison.classification != Level::None).then_some(Ranked {
                candidate_index,
                comparison,
            })
        })
        .collect();
    results.sort_by(|a, b| {
        b.comparison
            .classification
            .cmp(&a.comparison.classification)
            .then_with(|| b.comparison.score.total_cmp(&a.comparison.score))
            .then_with(|| a.candidate_index.cmp(&b.candidate_index))
    });
    results.truncate(limit);
    results
}
