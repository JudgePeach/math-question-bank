use super::references::{escaped, mask};
use regex::Regex;
use std::sync::LazyLock;
pub(super) fn normalize(s: &str) -> String {
    if !s.contains('_') && !s.contains(r"\fillin") && !s.contains(r"\underline") {
        return s.into();
    }
    let s = blanks(s);
    if !s.contains(r"\fillin") {
        return s;
    }
    let s = unwrap(&s);
    if !s.contains('▲') {
        return s;
    }
    let scan = mask(&s, true, true);
    static CLUSTER: LazyLock<Regex> = LazyLock::new(|| {
        Regex::new(r"\\fillin(?:\s*\\fillin)*\s*(?:\\underline\s*\{\s*▲\s*\}\s*\\fillin(?:\s*\\fillin)*\s*)+").unwrap()
    });
    let mut output = String::new();
    let mut cursor = 0;
    for m in CLUSTER.find_iter(&scan) {
        let end = m.start() + m.as_str().trim_end().len();
        let groups = scan[..m.start()].chars().fold(0, |depth, c| match c {
            '{' | '[' => depth + 1,
            '}' | ']' => depth - 1,
            _ => depth,
        });
        if groups != 0
            || escaped(&s, m.start())
            || s[end..].starts_with(|c: char| c.is_ascii_alphabetic())
            || s[end..].trim_start().starts_with(['*', '[', '{', ']', '}'])
        {
            continue;
        }
        output.push_str(&s[cursor..m.start()]);
        output.push_str(r"\fillin");
        cursor = end;
    }
    output.push_str(&s[cursor..]);
    output
}
fn unwrap(s: &str) -> String {
    static EDGE: LazyLock<Regex> =
        LazyLock::new(|| Regex::new(r"\$+|\\[\[\]()]|\\fillin\*?").unwrap());
    let scan = mask(s, false, true);
    let mut opening = None;
    let mut output = String::new();
    let mut copied = 0;
    let mut through = 0;
    let mut bare = false;
    let mut only = false;
    for m in EDGE.find_iter(&scan) {
        if m.start() < through || escaped(s, m.start()) {
            continue;
        }
        let edge = m.as_str();
        if edge.starts_with(r"\fillin") {
            if s[m.end()..].starts_with(|c: char| c.is_ascii_alphabetic()) {
                continue;
            }
            only &= s[through..m.start()].trim().is_empty();
            through = arguments(s, m.end(), true);
            bare = through == m.end();
        } else if let Some((start, inner, close)) = opening.take() {
            if edge != close {
                break;
            }
            let after = &s[m.end()..];
            if only
                && through > inner
                && s[through..m.start()].trim().is_empty()
                && !after.trim_start().starts_with(['[', '*', '%'])
                && !(bare && through == m.start() && after.starts_with(char::is_alphabetic))
            {
                output.push_str(&s[copied..start]);
                output.push_str(&s[inner..m.start()]);
                copied = m.end();
            }
        } else {
            let close = match edge {
                r"\(" => r"\)",
                r"\[" => r"\]",
                "$" | "$$" => edge,
                _ => break,
            };
            opening = Some((m.start(), m.end(), close));
            through = m.end();
            only = true;
        }
    }
    output.push_str(&s[copied..]);
    output
}

fn group(s: &str, start: usize) -> Option<usize> {
    let mut stack = vec![];
    for (i, c) in s[start..].char_indices() {
        if escaped(s, start + i) {
            continue;
        }
        match c {
            '{' => stack.push('}'),
            '[' => stack.push(']'),
            '}' | ']' => {
                if stack.pop() != Some(c) {
                    return None;
                }
                if stack.is_empty() {
                    return Some(start + i + 1);
                }
            }
            _ => (),
        }
    }
    None
}
fn arguments(s: &str, mut pos: usize, optional: bool) -> usize {
    let mut n = 0;
    loop {
        let tail = s[pos..].trim_start();
        if optional && (n >= 2 || !tail.starts_with('[')) || !tail.starts_with(['[', '{']) {
            return pos;
        }
        pos = group(s, s.len() - tail.len()).unwrap_or(s.len());
        n += 1;
    }
}
fn blanks(s: &str) -> String {
    static TOKEN: LazyLock<Regex> = LazyLock::new(|| {
        Regex::new(r"\\(?:fillin|includegraphics|underline)\*?|_\{|(?:\\_)+|_{3,}").unwrap()
    });
    static EMPTY: LazyLock<Regex> = LazyLock::new(|| {
        Regex::new(r"^\\underline\s*\{(?:\s|_|\\_|~|\\(?:quad|qquad|strut)|\\hspace\{[0-9.]+(?:cm|mm|pt|em|ex|in)\})*\}$").unwrap()
    });
    let scan = mask(s, false, true);
    let mut result = String::new();
    let mut cursor = 0;
    for token in TOKEN.find_iter(&scan) {
        let (start, end) = (token.start(), token.end());
        if start < cursor || escaped(s, start) {
            continue;
        }
        let value = token.as_str();
        if value == "_{" {
            let stop = group(s, start + 1).unwrap_or(s.len());
            result.push_str(&s[cursor..stop]);
            cursor = stop;
            continue;
        }
        if !value.ends_with('_') {
            if s[end..].starts_with(|c: char| c.is_ascii_alphabetic()) {
                continue;
            }
            let stop = arguments(s, end, false);
            result.push_str(&s[cursor..start]);
            result.push_str(if EMPTY.is_match(&s[start..stop]) {
                r"\fillin"
            } else {
                &s[start..stop]
            });
            cursor = stop;
            continue;
        }
        let word =
            |c: char| c.is_ascii_alphanumeric() || matches!(c, '_' | '\u{0370}'..='\u{03ff}');
        if s[..start].ends_with(word) || s[end..].starts_with(word) {
            continue;
        }
        if value.starts_with('\\') && value.len() < 6 {
            let left = s[..start].trim_end();
            let right = s[end..].trim_start();
            if !["=", "为", "是", "等于", "填写"]
                .iter()
                .any(|a| left.ends_with(a))
                || !(right.is_empty()
                    || right.starts_with(|c: char| "$。，,；;.!?！？".contains(c))
                    || right.starts_with(r"\)")
                    || right.starts_with(r"\]"))
            {
                continue;
            }
        }
        result.push_str(&s[cursor..start]);
        result.push_str(r"\fillin");
        cursor = end;
    }
    result.push_str(&s[cursor..]);
    result
}
