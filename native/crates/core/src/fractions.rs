//! Style fractions only inside unambiguous, complete math spans.
//! Byte ranges refer to the original source so unknown syntax and whitespace survive.
mod grammar;
use grammar::*;
use std::ops::Range;

fn escaped(s: &str, i: usize) -> bool {
    s[..i].bytes().rev().take_while(|b| *b == b'\\').count() % 2 == 1
}
fn command(s: &str, pos: usize) -> Option<(&str, usize)> {
    let tail = s.get(pos + 1..)?;
    let n = tail.bytes().take_while(u8::is_ascii_alphabetic).count();
    let n = if n == 0 {
        tail.chars().next().filter(|c| *c != '\n')?.len_utf8()
    } else {
        n
    };
    Some((&tail[..n], pos + 1 + n))
}
fn next(s: &str, i: usize) -> usize {
    i + s[i..].chars().next().unwrap().len_utf8()
}
fn spaces(s: &str, i: usize) -> usize {
    s.len() - s[i..].trim_start().len()
}
fn balanced(s: &str, i: usize, open: char, close: char) -> Option<usize> {
    let mut count = 0usize;
    for (p, ch) in s[i..].char_indices() {
        if ch == open && !escaped(s, i + p) {
            count += 1
        }
        if ch == close && !escaped(s, i + p) {
            count = count.checked_sub(1)?;
            if count == 0 {
                return Some(i + p + ch.len_utf8());
            }
        }
    }
    None
}
fn environment(s: &str, i: usize) -> Option<(bool, &str, usize)> {
    let (cmd, open) = command(s, i)?;
    if !matches!(cmd, "begin" | "end") || !s[open..].starts_with('{') {
        return None;
    }
    let e = open + 1 + s[open + 1..].find(['\n', '{', '}'])?;
    if s.as_bytes()[e] != b'}' {
        return None;
    }
    Some((cmd == "begin", &s[open + 1..e], e + 1))
}
fn protect(s: &str, i: usize) -> Option<usize> {
    let tail = &s[i..];
    if tail.starts_with('%') {
        return Some(i + tail.find('\n').unwrap_or(tail.len()));
    }
    if tail.starts_with('`') || tail.starts_with("~~~") {
        let marker = tail.as_bytes()[0];
        let width = tail.bytes().take_while(|b| *b == marker).count();
        let mut cur = i + width;
        while let Some(k) = s[cur..].find(marker as char) {
            cur += k;
            let n = s[cur..].bytes().take_while(|b| *b == marker).count();
            cur += n;
            if n == width {
                return Some(cur);
            }
        }
        return Some(s.len());
    }
    if tail.starts_with("![") {
        let bracket = balanced(s, i + 1, '[', ']').unwrap_or(s.len());
        return Some(if s[bracket..].starts_with('(') {
            balanced(s, bracket, '(', ')').unwrap_or(s.len())
        } else {
            bracket
        });
    }
    if tail.starts_with("<mathbank-math") {
        return Some(
            tail.find("</mathbank-math>")
                .map_or(s.len(), |n| i + n + "</mathbank-math>".len()),
        );
    }
    if tail.starts_with("[[MBM_") {
        return Some(tail.find("]]").map_or(s.len(), |n| i + n + 2));
    }
    if !tail.starts_with('\\') {
        return None;
    }
    if let Some((true, env, start)) = environment(s, i) {
        if matches!(
            env,
            "tikzpicture"
                | "pgfpicture"
                | "axis"
                | "verbatim"
                | "verbatim*"
                | "Verbatim"
                | "lstlisting"
                | "minted"
        ) {
            let end = format!("\\end{{{env}}}");
            return Some(
                s[start..]
                    .find(&end)
                    .map_or(s.len(), |n| start + n + end.len()),
            );
        }
    }
    let (name, mut k) = command(s, i)?;
    if !text_commands(name) {
        return None;
    }
    if s[k..].starts_with('*') {
        k += 1
    }
    k = spaces(s, k);
    if name == "verb" {
        let sep = s[k..].chars().next()?;
        k += sep.len_utf8();
        return Some(s[k..].find(sep).map_or(s.len(), |n| k + n + sep.len_utf8()));
    }
    s[k..]
        .starts_with('{')
        .then(|| balanced(s, k, '{', '}').unwrap_or(s.len()))
}
fn masked(s: &str) -> String {
    let mut out = s.as_bytes().to_vec();
    let mut i = 0;
    while i < s.len() {
        if let Some(end) = protect(s, i) {
            out[i..end].fill(b' ');
            if s.as_bytes()[i] != b'%' {
                out[i] = b'X'
            }
            i = end;
        } else if s.as_bytes()[i] == b'\\' {
            i = command(s, i).map_or(i + 1, |x| x.1)
        } else {
            i = next(s, i)
        }
    }
    String::from_utf8(out).expect("masked entire characters")
}

type Change = (Range<usize>, &'static str);
struct Math<'a> {
    s: &'a str,
    pos: usize,
    changes: Vec<Change>,
    left: usize,
    env: Vec<&'a str>,
}
impl Math<'_> {
    fn atom(&mut self, small: bool, depth: usize) -> Option<()> {
        if depth > 100 {
            return None;
        }
        self.pos = spaces(self.s, self.pos);
        match *self.s.as_bytes().get(self.pos)? {
            b'{' => {
                self.pos += 1;
                self.sequence(Some(b'}'), small, depth + 1)?;
            }
            b'\\' => self.control(small, depth + 1, true)?,
            b'}' | b'^' | b'_' | b'$' | b'&' => return None,
            _ => self.pos = next(self.s, self.pos),
        }
        Some(())
    }
    fn control(&mut self, small: bool, depth: usize, argument: bool) -> Option<()> {
        if depth > 100 {
            return None;
        }
        let start = self.pos;
        let (name, end) = command(self.s, start)?;
        self.pos = end;
        match name {
            "frac" | "dfrac" | "tfrac" | "cfrac" => {
                if matches!(name, "frac" | "dfrac") {
                    self.changes
                        .push((start..end, if small { r"\frac" } else { r"\dfrac" }))
                }
                let p = spaces(self.s, end);
                if name == "cfrac" && self.s[p..].starts_with('[') {
                    let k = p + 1 + self.s[p + 1..].find(']')?;
                    if !matches!(self.s[p + 1..k].trim(), "l" | "r") {
                        return None;
                    }
                    self.pos = k + 1
                }
                self.atom(true, depth + 1)?;
                return self.atom(true, depth + 1);
            }
            "sqrt" => {
                let k = spaces(self.s, end);
                if self.s[k..].starts_with('[') {
                    self.pos = k + 1;
                    self.sequence(Some(b']'), true, depth + 1)?;
                }
                return self.atom(small, depth + 1);
            }
            "left" => self.left += 1,
            "right" => self.left = self.left.checked_sub(1)?,
            "middle" if self.left == 0 => return None,
            "begin" | "end" => {
                let (opening, env, end) = environment(self.s, start)?;
                if env == "smallmatrix"
                    || !(standalone_math_environments(env) || inner_math_environments(env))
                {
                    return None;
                }
                if opening {
                    self.env.push(env)
                } else if self.env.pop() != Some(env) {
                    return None;
                }
                self.pos = end;
                return Some(());
            }
            _ if examzh_constants(name) => return Some(()),
            _ if unary_commands(name) => return self.atom(small, depth + 1),
            _ if name.chars().all(char::is_alphabetic) && !ordinary_commands(name) => return None,
            _ => (),
        }
        if argument && self.s[end..].trim_start().starts_with('{') {
            return None;
        }
        Some(())
    }
    fn sequence(&mut self, closing: Option<u8>, small: bool, depth: usize) -> Option<()> {
        if depth > 100 {
            return None;
        }
        while let Some(&b) = self.s.as_bytes().get(self.pos) {
            if Some(b) == closing {
                self.pos += 1;
                return Some(());
            }
            match b {
                b'^' | b'_' => {
                    self.pos += 1;
                    self.atom(true, depth + 1)?
                }
                b'{' => self.atom(small, depth + 1)?,
                b'}' | b'$' => return None,
                b'\\' => self.control(small, depth + 1, false)?,
                _ => self.pos = next(self.s, self.pos),
            }
        }
        closing.is_none().then_some(())
    }
}

pub fn normalize(source: &str) -> String {
    if !source.contains(r"\frac") && !source.contains(r"\dfrac") {
        return source.to_owned();
    }
    let scan = masked(source);
    let mut i = 0;
    let mut out = String::new();
    let mut copied = 0;
    while i < scan.len() {
        let tail = &scan[i..];
        let delimiter = [("$$", "$$"), ("$", "$"), (r"\(", r"\)"), (r"\[", r"\]")]
            .into_iter()
            .find(|(left, _)| tail.starts_with(left));
        let (start, end, after) = if let Some((left, right)) = delimiter {
            let start = i + left.len();
            let Some(end) = scan[start..]
                .match_indices(right)
                .map(|(p, _)| start + p)
                .find(|&p| !escaped(&scan, p))
            else {
                i = start;
                continue;
            };
            (start, end, end + right.len())
        } else if tail.starts_with('\\') {
            if let Some((true, name, start)) =
                environment(&scan, i).filter(|(_, name, _)| standalone_math_environments(name))
            {
                let close = format!("\\end{{{name}}}");
                let Some(end) = scan[start..].find(&close).map(|p| p + start + close.len()) else {
                    break;
                };
                (i, end, end)
            } else {
                i = command(&scan, i).map_or(i + 1, |x| x.1);
                continue;
            }
        } else {
            i = next(&scan, i);
            continue;
        };
        let mut parser = Math {
            s: &scan[start..end],
            pos: 0,
            changes: Vec::new(),
            left: 0,
            env: vec![],
        };
        if parser.sequence(None, false, 0).is_some() && parser.left == 0 && parser.env.is_empty() {
            for (range, new) in parser.changes {
                out.push_str(&source[copied..start + range.start]);
                out.push_str(new);
                copied = start + range.end;
            }
        }
        i = after;
    }
    out.push_str(&source[copied..]);
    out
}

#[test]
fn edits_are_local_and_uncertain_spans_are_verbatim() {
    let original =
        r"示例 `$\frac34$` $\foo\frac12$ $\sqrt[\dfrac12]{\frac34}+\frac{1+\dfrac12}{3}$";
    let expected =
        r"示例 `$\frac34$` $\foo\frac12$ $\sqrt[\frac12]{\dfrac34}+\dfrac{1+\frac12}{3}$";
    assert_eq!(normalize(original), expected);
    assert_eq!(normalize(expected), expected);
}
