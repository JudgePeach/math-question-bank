use crate::text::{lexical, number, space};
use sha2::{Digest, Sha256};
use std::collections::{HashMap, HashSet};

/// Positive weights only. Counting ones avoids signed overflow and leaves ties clear.
pub fn simhash(features: &HashMap<String, u64>) -> u128 {
    let mut total = 0u128;
    let mut ones = [0u128; 128];
    for (feature, weight) in features {
        let weight = u128::from(*weight);
        total += weight;
        let digest = Sha256::digest(feature.as_bytes());
        for (lanes, byte) in ones.as_chunks_mut::<8>().0.iter_mut().zip(digest) {
            for (i, count) in lanes.iter_mut().enumerate() {
                if byte & (128 >> i) != 0 {
                    *count += weight;
                }
            }
        }
    }
    ones.into_iter()
        .fold(0, |bits, n| (bits << 1) | u128::from(n > total / 2))
}

pub(crate) fn compact(text: &str) -> Vec<char> {
    text.chars().filter(|&c| !space(c)).collect()
}

fn fragments(tokens: &[&str]) -> [String; 8] {
    let mut minima = [u16::MAX; 32];
    let skeleton: Vec<_> = tokens
        .iter()
        .map(|&t| if number(t) { "<NUM>" } else { t })
        .collect();
    for (namespace, values) in [("literal", tokens), ("skeleton", skeleton.as_slice())] {
        let mut seen = HashSet::new();
        for gram in values.windows(4) {
            if !seen.insert(gram) {
                continue;
            }
            let mut hash = Sha256::new();
            hash.update(namespace);
            for word in gram {
                hash.update([0x1f]);
                hash.update(word);
            }
            let digest = hash.finalize();
            let bin = &mut minima[usize::from(digest[0] & 31)];
            *bin = (*bin).min(u16::from_be_bytes([digest[1], digest[2]]).min(0xfffe));
        }
    }
    std::array::from_fn(|i| {
        let v = &minima[4 * i..4 * i + 4];
        format!("{:04x}{:04x}{:04x}{:04x}", v[0], v[1], v[2], v[3])
    })
}

pub fn text_bands(text: &str) -> [String; 8] {
    fragments(&lexical(text))
}

pub(crate) fn compute(text: &str, critical: &[String]) -> (u128, [String; 8], usize) {
    let tokens = lexical(text);
    let mut weights = HashMap::new();
    for t in &tokens {
        *weights.entry(format!("token:{t}")).or_default() += 1;
    }
    let chars = compact(text);
    for gram in chars.windows(chars.len().clamp(1, 3)) {
        let mut key = String::from("char:");
        key.extend(gram);
        *weights.entry(key).or_default() += 1;
    }
    for t in critical {
        *weights.entry(format!("math:{t}")).or_default() += 2;
    }
    (simhash(&weights), fragments(&tokens), tokens.len())
}
