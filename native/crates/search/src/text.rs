use regex::{Captures, Regex};
use std::sync::LazyLock;
use unicode_normalization::UnicodeNormalization;

macro_rules! re {
    ($regex:expr) => {{
        static RE: LazyLock<Regex> = LazyLock::new(|| Regex::new($regex).unwrap());
        &*RE
    }};
}

pub fn strip_attribution(value: &str) -> &str {
    if let Some((body, rest)) = value
        .strip_prefix("<!-- MathBank source attribution:\n")
        .and_then(|s| s.split_once("-->"))
    {
        if body.ends_with('\n') && !body.contains("<!--") {
            return rest.strip_prefix("\n\n").unwrap_or(value);
        }
    }
    value
}

pub(crate) fn space(c: char) -> bool {
    c.is_whitespace() || ('\x1c'..='\x1f').contains(&c)
}

fn zero_width(c: &char) -> bool {
    matches!(c, '\u{200b}'..='\u{200d}' | '\u{2060}' | '\u{feff}')
}

pub(crate) fn revision(s: &str) -> String {
    s.nfc()
        .filter(|c| !zero_width(c))
        .collect::<String>()
        .split(space)
        .filter(|s| !s.is_empty())
        .collect::<Vec<_>>()
        .join(" ")
}

fn cjk(c: char) -> bool {
    matches!(c, '\u{3400}'..='\u{4dbf}'|'\u{4e00}'..='\u{9fff}')
}

fn command(c: char) -> bool {
    c.is_ascii_alphabetic() || c == '@'
}

fn env() -> &'static Regex {
    re!(r"\\(begin|end)[\s\x1c-\x1f]*\{([^{}]+)\}")
}

fn without_label(s: &str) -> &str {
    let s = s.trim_start_matches(space);
    if !s.starts_with('[') {
        return s;
    }
    let mut depth = 0;
    let mut escaped = false;
    for (i, c) in s.char_indices() {
        if !escaped {
            if c == '[' {
                depth += 1;
            }
            if c == ']' {
                depth -= 1;
                if depth == 0 {
                    return &s[i + 1..];
                }
            }
        }
        escaped = !escaped && c == '\\';
    }
    s
}

fn items(mut s: &str) -> Vec<&str> {
    let mut result = Vec::new();
    let mut braces = 0usize;
    let mut nested = 0usize;
    let mut start: Option<&str> = None;
    let label_len = |s: &str| {
        re!(r"(?i)^\s*(?:[A-DＡ-Ｄ][.．、:：)）]|[(（][A-DＡ-Ｄ][)）])\s*")
            .find(s)
            .map_or(0, |m| m.end())
    };
    while let Some(c) = s.chars().next() {
        if c == '\\' {
            if let Some(cap) = re!(r"^\\(begin|end)[\s\x1c-\x1f]*\{[^{}]+\}").captures(s) {
                nested = if &cap[1] == "begin" {
                    nested + 1
                } else {
                    nested.saturating_sub(1)
                };
                s = &s[cap[0].len()..];
                continue;
            }
            if let Some(rest) = s
                .strip_prefix(r"\item")
                .filter(|r| braces == 0 && nested == 0 && !r.starts_with(command))
            {
                if let Some(prev) = start {
                    result.push(&prev[..prev.len() - s.len()]);
                }
                s = without_label(rest);
                start = Some(s);
                continue;
            }
            s = &s[1..];
            if s.is_empty() {
                break;
            }
        } else if c == '{' {
            braces += 1;
        } else if c == '}' {
            braces = braces.saturating_sub(1);
        }
        s = &s[s.chars().next().unwrap().len_utf8()..];
    }
    result.extend(start);
    result
        .into_iter()
        .map(|s| s[label_len(s)..].trim_matches(space))
        .filter(|s| !s.is_empty())
        .collect()
}

pub(crate) fn choices(mut s: &str) -> (String, Vec<String>) {
    let mut stem = String::new();
    let mut options = Vec::new();
    while let Some(begin) = re!(r"\\begin\s*\{\s*choices\*?\s*\}").find(s) {
        let body = &s[begin.end()..];
        let mut depth = 1;
        let Some(end) = env().captures_iter(body).find_map(|cap| {
            let name = cap[2].trim_matches(space);
            if name.eq_ignore_ascii_case("choices") || name.eq_ignore_ascii_case("choices*") {
                depth += if &cap[1] == "begin" { 1 } else { -1 };
            }
            if depth == 0 {
                cap.get(0)
            } else {
                None
            }
        }) else {
            break;
        };
        let parts = items(&body[..end.start()]);
        if parts.is_empty() {
            stem.push_str(&s[..begin.end() + end.end()]);
        } else {
            stem.push_str(&s[..begin.start()]);
            stem.push(' ');
            options.extend(parts.into_iter().map(normalize));
        }
        s = &body[end.end()..];
    }
    stem.push_str(s);
    (normalize(&stem), options)
}

pub(crate) fn lexical(s: &str) -> Vec<&str> {
    re!(r"\\[A-Za-z@]+|\d+(?:\.\d+)?|\.\d+|[A-Za-z]+|[\u0370-\u03ff]+|[^\s\x1c-\x1f]")
        .find_iter(s)
        .map(|m| m.as_str())
        .collect()
}

pub(crate) fn number(s: &str) -> bool {
    re!(r"^(?:\d+(?:\.\d+)?|\.\d+|[零〇一二两三四五六七八九十百千万亿壹贰叁肆伍陆柒捌玖拾佰仟萬億]+)$").is_match(s)
}

pub(crate) fn subquestions(s: &str) -> usize {
    re!(r"(?:^|[\s\x1c-\x1f])(?:[(（](?:[1-9]|10|[ivxIVX]+)[)）]|[①②③④⑤⑥⑦⑧⑨⑩])")
        .find_iter(s)
        .count()
}

pub(crate) fn images(s: &str) -> (String, usize) {
    let mut count = 0;
    let mut replace = |_: &Captures| {
        count += 1;
        format!(" [[image:{count}]] ")
    };
    let md = re!(r#"(?i)!\[[^\]\n]*\]\([\s\x1c-\x1f]*(?:<[^>\n]*>|[^\s\x1c-\x1f)]+)(?:[\s\x1c-\x1f]+(?:"[^"\n]*"|'[^'\n]*'))?[\s\x1c-\x1f]*\)"#)
        .replace_all(s, &mut replace);
    let html = re!(r"(?i)<img\b[^>]*>").replace_all(&md, replace);
    (html.into_owned(), count)
}

pub fn critical_tokens(stem: &str, choices: &[String]) -> Vec<String> {
    let mut tokens = vec![];
    let pattern = re!(concat!(
        r"\\[A-Za-z@]+|单调递增|单调递减|大于等于|小于等于|有且仅有|至少一个|至多一个|",
        "不存在|不超过|不少于|不大于|不小于|不等于|正数|负数|非正|非负|为正|为负|",
        "任意|任一|所有|每个|存在|至少|至多|递增|递减|增加|减少|上升|下降|",
        "大于|小于|等于|最大|最小|奇数|偶数|[零〇一二两三四五六七八九十百千万亿壹贰叁肆伍陆柒捌玖拾佰仟萬億]+|",
        r"\d+(?:\.\d+)?|\.\d+|[A-Za-z]+|[\u0370-\u03ff]+|<=>|<->|=>|->|<=|>=|!=|==|",
        r"[≤≥≠≈≡∈∉∋⊂⊆⊄⊊⊃⊇⊅⊋∪∩∀∃∄⇒⇔→←↔∥⊥+\-×÷*/^_=<>|()\[\]{}（）【】,，;；:]"
    ));
    for (i, text) in std::iter::once(stem)
        .chain(choices.iter().map(String::as_str))
        .enumerate()
    {
        if i > 0 {
            tokens.push(format!("<choice:{i}>"));
        }
        let s = re!(r"\[\[image:\d+\]\]").replace_all(text, " ");
        for m in pattern.find_iter(&s) {
            if !matches!(
                m.as_str().strip_prefix('\\'),
                Some(
                    "displaystyle"
                        | "textstyle"
                        | "scriptstyle"
                        | "scriptscriptstyle"
                        | "limits"
                        | "nolimits"
                        | "text"
                        | "textrm"
                        | "textnormal"
                        | "mathrm"
                        | "operatorname"
                )
            ) {
                tokens.push(m.as_str().to_owned());
            }
        }
    }
    tokens
}

pub fn normalize(value: &str) -> String {
    let mut raw = String::with_capacity(value.len());
    for c in value.nfc().filter(|c| !zero_width(c)) {
        let c = match c {
            '！'..='～' => char::from_u32(c as u32 - 0xfee0).unwrap(),
            '　' => ' ',
            _ => c,
        };
        raw.push(c);
    }
    let raw = raw.replace("\\%", "%");
    let mut chars = raw.chars().peekable();
    let mut converted = String::with_capacity(raw.len());
    while let Some(c) = chars.next() {
        let replacement = match c {
            '≤' => r"\le ",
            '≥' => r"\ge ",
            '≠' => r"\neq ",
            '∈' => r"\in ",
            '∉' => r"\notin ",
            '∀' => r"\forall ",
            '∃' => r"\exists ",
            '∄' => r"\nexists ",
            '∅' => r"\emptyset ",
            '∞' => r"\infty ",
            '×' => r"\times ",
            '÷' => r"\div ",
            '±' => r"\pm ",
            '∥' => r"\parallel ",
            '⊥' => r"\perp ",
            '$' | '~' => " ",
            '\\' if chars.peek().is_some_and(|c| command(*c)) => {
                let mut word = String::new();
                while let Some(c) = chars.next_if(|c| command(*c)) {
                    word.push(c);
                }
                match word.as_str() {
                    "dfrac" | "tfrac" => r"\frac",
                    "leqslant" | "leq" => r"\le",
                    "geqslant" | "geq" => r"\ge",
                    "ne" => r"\neq",
                    "varnothing" => r"\emptyset",
                    "left" | "right" | "displaystyle" | "textstyle" | "scriptstyle"
                    | "scriptscriptstyle" => "",
                    "quad" | "qquad" | "enspace" | "thinspace" | "medspace" | "thickspace" => " ",
                    _ => {
                        converted.push('\\');
                        converted.push_str(&word);
                        continue;
                    }
                }
            }
            _ => {
                converted.push(c);
                continue;
            }
        };
        converted.push_str(replacement);
    }
    let converted = re!(r"\\[,;:!()\[\]]").replace_all(&converted, " ");
    let mut result = String::with_capacity(converted.len());
    let mut previous = ' ';
    let mut pending = false;
    let structural = |c| "{}[](),;:+*/^_=<>|".contains(c);
    for c in converted.chars() {
        if space(c) {
            pending = true;
            continue;
        }
        if pending
            && !result.is_empty()
            && !structural(previous)
            && !structural(c)
            && !(cjk(c) && cjk(previous))
        {
            result.push(' ');
        }
        result.push(c);
        previous = c;
        pending = false;
    }
    result
}
