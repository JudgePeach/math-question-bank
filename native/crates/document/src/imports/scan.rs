//! A byte-aligned view for finding structural tokens outside literal/math regions.
//! The original string is never masked in the returned card or its source receipt.
use super::*;
use std::ops::Range;
#[derive(Clone)]
pub(super) struct Image {
    pub span: Range<usize>,
    pub dest: Range<usize>,
    pub tex: bool,
}
pub(super) struct Scan {
    pub prose: String,
    pub images: Vec<Image>,
    pub issues: Vec<String>,
    pub math: Vec<Range<usize>>,
    pub comments: Vec<Range<usize>>,
    pub storage_ambiguous: bool,
}
pub(super) fn escaped(s: &str, p: usize) -> bool {
    s.as_bytes()[..p]
        .iter()
        .rev()
        .take_while(|b| **b == b'\\')
        .count()
        % 2
        == 1
}
fn hide(bytes: &mut [u8], r: Range<usize>) {
    for b in &mut bytes[r] {
        if *b != b'\n' {
            *b = 1
        }
    }
}
fn close(s: &str, from: usize, needle: &str) -> Option<usize> {
    s[from..]
        .match_indices(needle)
        .map(|(p, _)| p + from)
        .find(|p| !escaped(s, *p))
        .map(|p| p + needle.len())
}
fn bounded(s: &str, p: usize, n: usize) -> &str {
    let mut end = s.len().min(p + n);
    while !s.is_char_boundary(end) {
        end -= 1
    }
    &s[p..end]
}
fn fence_position(s: &str, start: usize) -> bool {
    let mut pos = start;
    let b = s.as_bytes();
    while pos > 0 && start - pos < 3 && b[pos - 1] == b' ' {
        pos -= 1
    }
    pos == 0 || b[pos - 1] == b'\n'
}
fn line_end(s: &str, p: usize) -> usize {
    s[p..].find('\n').map_or(s.len(), |n| p + n)
}
fn ticks(s: &str, from: usize, c: u8, n: usize) -> Option<usize> {
    let bytes = s.as_bytes();
    let mut p = from;
    while let Some(i) = s[p..].find(char::from(c)) {
        p += i;
        let k = bytes[p..].iter().take_while(|b| **b == c).count();
        p += k;
        if k == n {
            return Some(p);
        }
    }
    None
}
fn fence_end(s: &str, start: usize, marker: &str) -> usize {
    let mut p = line_end(s, start);
    if p == s.len() {
        return p;
    }
    p += 1;
    for l in s[p..].split_inclusive('\n') {
        let line = l.trim_end();
        let prefix = line.trim_start_matches(' ');
        if line.len() - prefix.len() <= 3
            && prefix.len() >= marker.len()
            && prefix.bytes().all(|c| c == marker.as_bytes()[0])
        {
            return p + l.len();
        }
        p += l.len()
    }
    s.len()
}
// Four columns after a question marker can be ordinary list continuation, not code.
// Only a fresh block (or a preceding indented code line) establishes indented code.
fn indented_lines(s: &str) -> std::collections::HashSet<usize> {
    let mut out = std::collections::HashSet::new();
    let (mut pos, mut blank, mut code, mut list_indent) = (0, true, false, None);
    for line in s.split_inclusive('\n') {
        let body = line.trim_end_matches('\n');
        let text = body.trim_start_matches([' ', '\t']);
        if text.is_empty() {
            blank = true;
            pos += line.len();
            continue;
        }
        let prefix = &body[..body.len() - text.len()];
        let columns = |p: &str| {
            p.bytes()
                .fold(0, |c, b| if b == b'\t' { c + 4 - c % 4 } else { c + 1 })
        };
        let indent = columns(prefix);
        let threshold = list_indent.map_or(4, |n: usize| n + 4);
        if let Some(m) = re!(r"^(?:[-+*]|\d{1,9}[.)])[ \t]+").find(text).filter(|_| {
            (indent < 4 || list_indent.is_some()) && !(indent >= threshold && (blank || code))
        }) {
            code = false;
            list_indent = Some(indent + columns(m.as_str()));
        } else if indent >= threshold && (blank || code) {
            out.insert(pos);
            code = true
        } else {
            code = false;
            if indent < 4 {
                list_indent = None
            }
        }
        blank = false;
        pos += line.len();
    }
    out
}
pub(super) fn inspect(s: &str, fmt: Format) -> Result<Scan, String> {
    let mut view = s.as_bytes().to_vec();
    let mut images = vec![];
    let mut math = vec![];
    let mut issues = vec![];
    let mut comments = vec![];
    let mut issue = |v: &str| {
        if !issues.iter().any(|i| i == v) {
            issues.push(v.to_owned())
        }
    };
    let mut storage_ambiguous = false;
    let indented = if fmt == Format::Markdown {
        indented_lines(s)
    } else {
        Default::default()
    };
    let mut pos = 0;
    let mut tokens = 0usize;
    let mut link_work = 0usize;
    let token_pattern = re!(
        r"(?mi)(?:https?|ftp)://[^\s<>]+|^ {0,3}(?:\x60{3,}|~{3,})|^(?: {4}|\t)|<!--|<(?:img|code|pre)\b|!?\[|\x60+|\$\$?|\\(?:[\[(]|begin\s*\{|includegraphics\b\*?|(?:verb|Verb|lstinline)\*?|(?:url|path|texttt|detokenize)\s*\{)|%"
    );
    while let Some(t) = token_pattern.find_at(s, pos) {
        tokens += 1;
        if tokens > 350_000 {
            return Err("源码标记数超过安全上限。".into());
        }
        let start = t.start();
        pos = t.end();
        let token = t.as_str();
        let md = fmt == Format::Markdown;
        if escaped(s, start) {
            continue;
        }
        let tail = &s[pos..];
        let mut end = None;
        if md
            && (token.to_ascii_lowercase().starts_with("http://")
                || token.to_ascii_lowercase().starts_with("https://")
                || token.to_ascii_lowercase().starts_with("ftp://"))
        {
            end = Some(pos)
        } else if (token == "    " || token == "\t") && md && indented.contains(&start) {
            storage_ambiguous = true;
            end = Some(line_end(s, pos))
        } else if token.trim_start().starts_with(['\x60', '~']) && md {
            let marker = token.trim_start();
            if marker.len() >= 3 && fence_position(s, start) {
                end = Some(fence_end(s, start, marker))
            } else if marker.starts_with('\x60') {
                end = ticks(s, pos, b'\x60', marker.len());
                if end.is_none() {
                    issue("存在未闭合的代码字面符，请核对原文。");
                    end = Some(s.len())
                }
            }
        } else if token == "<!--" && md {
            end = Some(tail.find("-->").map_or(s.len(), |n| pos + n + 3))
        } else if token.starts_with('<') && md {
            let tag = token.to_ascii_lowercase();
            if tag == "<img" {
                if let Some(el) = bounded(s, pos, 8192).find('>') {
                    let stop = pos + el + 1;
                    if re!(r"(?i)\s+(?:srcset|data-src)\s*=").is_match(&s[pos..stop]) {
                        issue("HTML 图片含多个来源，不能安全确定原图。")
                    }
                    if let Some(cap) = re!(r#"(?i)\s+src\s*=\s*(?:"([^"]+)"|'([^']+)'|([^\s>]+))"#)
                        .captures(&s[pos..stop])
                    {
                        let dest = cap
                            .get(1)
                            .or_else(|| cap.get(2))
                            .or_else(|| cap.get(3))
                            .unwrap();
                        images.push(Image {
                            span: start..stop,
                            dest: pos + dest.start()..pos + dest.end(),
                            tex: false,
                        })
                    } else {
                        issue("HTML 图片缺少可安全匹配的 src。")
                    }
                    end = Some(stop)
                } else {
                    issue("HTML 图片标记不完整。")
                }
            } else {
                storage_ambiguous = true;
                let m = if tag == "<code" {
                    re!(r"(?i)</code\s*>")
                } else {
                    re!(r"(?i)</pre\s*>")
                };
                end = Some(m.find_at(s, pos).map_or(s.len(), |m| m.end()))
            }
        } else if (token == "![" || token == "[") && md {
            // Bound any one candidate. Do not guess paths in reference style or broken links.
            link_work += s.len().saturating_sub(start).min(8192);
            if link_work > 128 << 20 {
                return Err("链接标记过多，无法在安全预算内预检。".into());
            }
            let local = bounded(s, start, 8192).split('\n').next().unwrap_or("");
            if let Some(c)=re!(r#"^!?\[(?:\\.|[^\]\\])*\]\([ \t]*(?:<([^>\n]+)>|([^\s<>()]+))(?:[ \t]+(?:"[^"]*"|'[^']*'|\([^()]*\)))?[ \t]*\)"#).captures(local){
                let stop=start+c.get(0).unwrap().end();
                if token=="!["{
                    let dest=c.get(1).or_else(||c.get(2)).unwrap();
                    images.push(Image{span:start..stop,dest:start+dest.start()..start+dest.end(),tex:false})
                }end=Some(stop)
            }else if token=="!["{issue("图片引用无法安全定位；请使用 ![说明](<路径>) 并核对源码。")}
        } else if token.starts_with(r"\includegraphics") {
            let bounded = bounded(s, pos, 8192);
            if let Some(c) = re!(r"^\s*(?:\[[^\]\n]*\]\s*)?\{([^{}\n]+)\}").captures(bounded) {
                let dest = c.get(1).unwrap();
                let stop = pos + c.get(0).unwrap().end();
                images.push(Image {
                    span: start..stop,
                    dest: pos + dest.start()..pos + dest.end(),
                    tex: true,
                });
                end = Some(stop)
            } else {
                issue("TeX 图片引用不完整或包含动态路径。")
            }
        } else if token.starts_with(r"\begin") {
            if let Some(n) = bounded(s, pos, 49).find('}') {
                let env = &tail[..n];
                let is_math=re!(r"^(?:equation|align|alignat|gather|multline|displaymath|math|aligned|alignedat|gathered|split|array|cases|[pbBvV]?matrix|smallmatrix)\*?$").is_match(env);
                let literal = matches!(
                    env,
                    "verbatim" | "Verbatim" | "verbatim*" | "lstlisting" | "minted" | "tikzpicture"
                );
                if literal || is_math {
                    let closed = close(s, pos + n + 1, &format!(r"\end{{{env}}}"));
                    if closed.is_none() {
                        issue("存在未闭合的公式或字面环境，请核对原文。")
                    }
                    end = Some(closed.unwrap_or(s.len()));
                    if is_math {
                        math.push(start..end.unwrap())
                    }
                    if (is_math || env == "tikzpicture")
                        && s[start..end.unwrap()].contains(r"\includegraphics")
                    {
                        issue("公式或绘图环境中有嵌套图片，不能自动绑定。")
                    }
                }
            }
        } else if token.starts_with(r"\verb")
            || token.starts_with(r"\Verb")
            || token.starts_with(r"\lstinline")
        {
            if let Some(delim) = tail
                .chars()
                .next()
                .filter(|c| !c.is_whitespace() && !c.is_ascii_alphabetic())
            {
                let after = pos + delim.len_utf8();
                end = Some(
                    s[after..line_end(s, after)]
                        .find(delim)
                        .map_or(line_end(s, after), |n| after + n + delim.len_utf8()),
                )
            }
        } else if token.starts_with('\\') && token.ends_with('{') {
            end = super::tex::group(s, pos - 1).map(|(_, e)| e)
        } else if token == "%" && !md {
            let stop = line_end(s, pos);
            comments.push(start..stop);
            end = Some(stop)
        } else if matches!(token, "$" | "$$" | r"\(" | r"\[") {
            let delim = match token {
                r"\(" => r"\)",
                r"\[" => r"\]",
                v => v,
            };
            let stop = close(s, pos, delim);
            if stop.is_none() {
                issue("数学分隔符未闭合；请核对原文。")
            }
            let stop = stop.unwrap_or(s.len());
            end = Some(stop);
            math.push(start..stop);
            if s[start..stop].contains(r"\includegraphics") || s[start..stop].contains("![") {
                issue("数学公式中有嵌套图片，不能自动绑定。")
            }
        }
        if let Some(stop) = end {
            if math.len() + images.len() + comments.len() > 100_000 {
                return Err("公式、图片或注释数超过安全上限。".into());
            }
            hide(&mut view, start..stop);
            pos = stop;
        }
    }
    Ok(Scan {
        prose: String::from_utf8(view).expect("whole Unicode scalar ranges"),
        images,
        issues,
        math,
        comments,
        storage_ambiguous,
    })
}
