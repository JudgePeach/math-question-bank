//! Bounded structural MTEF v5 reader; do not scan damaged OLE for plausible bytes.
use super::symbols;
use std::io::{Cursor, Read};
type R<T> = Result<T, &'static str>;
// A plain, undecorated CHAR has a code point in addition to its rendering.
// Template marks must match that evidence, not merely a similar-looking string.
type Record = (u8, String, Option<u16>);
const LIMIT: usize = 1024 * 1024;
pub(super) fn equation(data: &[u8]) -> R<String> {
    if data.starts_with(&[0xd0, 0xcf, 0x11, 0xe0, 0xa1, 0xb1, 0x1a, 0xe1]) {
        let mut f = cfb::CompoundFile::open_strict(Cursor::new(data))
            .map_err(|_| "invalid OLE compound file")?;
        let mut stream = f
            .open_stream("/Equation Native")
            .map_err(|_| "missing Equation Native stream")?;
        if stream.len() > LIMIT as u64 + 28 {
            return Err("oversized Equation Native stream");
        }
        let mut b = Vec::new();
        stream
            .read_to_end(&mut b)
            .map_err(|_| "unreadable Equation Native stream")?;
        native(&b)
    } else {
        native(data)
    }
}
fn native(mut b: &[u8]) -> R<String> {
    if b.first() != Some(&5) && b.len() >= 28 {
        let hdr = u16::from_le_bytes([b[0], b[1]]) as usize;
        let n = u32::from_le_bytes(b[8..12].try_into().unwrap()) as usize;
        if hdr != 28 || n == 0 || n > LIMIT {
            return Err("unverified Equation Native header");
        }
        b = b
            .get(hdr..hdr + n)
            .ok_or("incomplete Equation Native payload")?;
    }
    if b.len() > LIMIT {
        return Err("oversized MTEF");
    }
    let mut r = Reader { b, records: 0 };
    if r.byte()? != 5 || r.byte()? > 1 || r.byte()? > 1 || !(4..=20).contains(&r.byte()?) {
        return Err("unverified MTEF version");
    }
    r.byte()?;
    r.string()?;
    if r.byte()? > 1 {
        return Err("unverified equation options");
    }
    let nodes = r.list(0, false)?;
    if nodes.iter().any(|v| v.0 != 1) {
        return Err("unverified MTEF root structure");
    }
    let value = join(nodes.iter().map(|v| v.1.as_str()));
    if value.is_empty() || value.len() > 65536 || r.b.iter().any(|x| *x != 0) {
        return Err("empty, oversized or incomplete MTEF");
    }
    Ok(value)
}
fn join<'a>(it: impl Iterator<Item = &'a str>) -> String {
    let mut out = String::new();
    let mut command = false;
    for s in it {
        if s.is_empty() {
            continue;
        }
        if command && s.starts_with(|c: char| c.is_ascii_alphabetic()) {
            out.push(' ')
        }
        out.push_str(s);
        command = s.rsplit_once('\\').is_some_and(|(_, tail)| {
            !tail.is_empty() && tail.bytes().all(|b| b.is_ascii_alphabetic())
        });
    }
    out
}

fn fence_mark(code: u16) -> Option<&'static str> {
    symbols::delimiter(char::from_u32(code.into())?.encode_utf8(&mut [0; 4]))
}
fn plain_line(record: &Record) -> Option<&str> {
    (record.0 == 1).then_some(record.1.as_str())
}
fn fence(sel: u8, var: u8, slots: &[Record]) -> R<String> {
    let (body, marks) = slots.split_first().ok_or("missing MathType fence body")?;
    let value = plain_line(body)
        .filter(|v| !v.is_empty())
        .ok_or("missing MathType fence body")?;
    let defaults = [
        (r"\langle", r"\rangle"),
        ("(", ")"),
        (r"\{", r"\}"),
        ("[", "]"),
        ("|", "|"),
        (r"\Vert", r"\Vert"),
        (r"\lfloor", r"\rfloor"),
        (r"\lceil", r"\rceil"),
    ][sel as usize];
    let glyph = |record: &Record| {
        record
            .2
            .and_then(fence_mark)
            .ok_or("unverified MathType fence glyph")
    };
    let (left, right) = match (var, marks) {
        (1, []) => (defaults.0, "."),
        (1, [l]) => (glyph(l)?, "."),
        (2, []) => (".", defaults.1),
        (2, [r]) => (".", glyph(r)?),
        (2, [l, r]) if plain_line(l) == Some("") => (".", glyph(r)?),
        (3, []) => defaults,
        (3, [l]) => (glyph(l)?, defaults.1),
        (3, [l, r]) => (glyph(l)?, glyph(r)?),
        _ => return Err("unverified MathType fence variation or slots"),
    };
    let gap = if left.starts_with('\\')
        && left.ends_with(|c: char| c.is_ascii_alphabetic())
        && value.starts_with(|c: char| c.is_ascii_alphabetic())
    {
        " "
    } else {
        ""
    };
    Ok(format!(r"\left{left}{gap}{value}\right{right}"))
}
fn expanding_arrow(var: u8, slots: &[Record]) -> R<String> {
    let (code, command, below) = match var {
        0x14 => (0x2190, "xleftarrow", false),
        0x18 => (0x2190, "xleftarrow", true),
        0x24 => (0x2192, "xrightarrow", false),
        0x28 => (0x2192, "xrightarrow", true),
        _ => return Err("unverified MathType expanding arrow variation"),
    };
    let [label, mark] = slots else {
        return Err("unverified MathType expanding arrow slots");
    };
    if mark.2 != Some(code) {
        return Err("MathType expanding arrow conflicts with source glyph");
    }
    let label = plain_line(label)
        .filter(|x| !x.is_empty())
        .ok_or("missing MathType arrow annotation")?;
    Ok(if below {
        format!(r"\{command}[{{{label}}}]{{}}")
    } else {
        format!(r"\{command}{{{label}}}")
    })
}
fn brace(var: u8, slots: &[Record]) -> R<String> {
    let (command, index) = match var {
        0 => ("underbrace", '_'),
        1 => ("overbrace", '^'),
        _ => return Err("unverified MathType brace variation"),
    };
    let (base, tail) = slots.split_first().ok_or("missing MathType brace body")?;
    let body = plain_line(base)
        .filter(|x| !x.is_empty())
        .ok_or("missing MathType brace body")?;
    let label = match tail {
        [] => "",
        [label] => plain_line(label).ok_or("unverified MathType brace annotation")?,
        [label, mark] => {
            if !matches!(
                (var, mark.2),
                (0, Some(0x23df | 0xfe38)) | (1, Some(0x23de | 0xfe37))
            ) {
                return Err("MathType brace conflicts with source glyph");
            }
            plain_line(label).ok_or("unverified MathType brace annotation")?
        }
        _ => return Err("unverified MathType brace slots"),
    };
    let mut output = format!(r"\{command}{{{body}}}");
    if !label.is_empty() {
        output.push_str(&format!("{index}{{{label}}}"));
    }
    Ok(output)
}
struct Reader<'a> {
    b: &'a [u8],
    records: u32,
}
impl Reader<'_> {
    fn byte(&mut self) -> R<u8> {
        let (v, t) = self.b.split_first().ok_or("truncated MTEF")?;
        self.b = t;
        Ok(*v)
    }
    fn word(&mut self) -> R<u16> {
        Ok(u16::from_le_bytes([self.byte()?, self.byte()?]))
    }
    fn num(&mut self) -> R<u16> {
        match self.byte()? {
            255 => self.word(),
            n => Ok(n.into()),
        }
    }
    fn string(&mut self) -> R<()> {
        for _ in 0..4096 {
            if self.byte()? == 0 {
                return Ok(());
            }
        }
        Err("unterminated MTEF string")
    }
    fn dims(&mut self) -> R<()> {
        let mut n = self.byte()?;
        while n > 0 {
            let b = self.byte()?;
            if b >> 4 == 15 {
                n -= 1
            }
            if n > 0 && b & 15 == 15 {
                n -= 1
            }
        }
        Ok(())
    }
    fn ruler(&mut self) -> R<()> {
        for _ in 0..self.byte()? {
            if self.byte()? > 4 {
                return Err("invalid MTEF tab");
            }
            self.word()?;
        }
        Ok(())
    }
    fn options(&mut self, supported: u8) -> R<u8> {
        let op = self.byte()?;
        if op & !supported != 0 {
            return Err("unsupported MTEF options");
        }
        Ok(op)
    }
    fn list(&mut self, depth: usize, template_marks: bool) -> R<Vec<Record>> {
        if depth >= 48 {
            return Err("MTEF depth limit");
        }
        let mut nodes = Vec::new();
        let mut size = 0;
        loop {
            let t = self.byte()?;
            if t == 0 {
                return Ok(nodes);
            }
            self.records += 1;
            if self.records > 40000 {
                return Err("MTEF record limit");
            }
            let mut raw_glyph = None;
            let v = match t {
                1 => {
                    let op = self.options(7)?;
                    if op & 4 != 0 {
                        self.word()?;
                    }
                    if op & 2 != 0 {
                        self.ruler()?;
                    }
                    if op & 1 != 0 {
                        String::new()
                    } else {
                        let nodes = self.list(depth + 1, false)?;
                        if nodes.iter().any(|v| v.0 == 6) {
                            return Err("orphan MTEF embellishment");
                        }
                        join(nodes.iter().map(|x| x.1.as_str()))
                    }
                }
                2 => {
                    let op = self.options(0x15)?;
                    let face = self.num()?;
                    let code = self.word()?;
                    if op == 0 && template_marks {
                        raw_glyph = Some(code);
                    }
                    if op & 4 != 0 {
                        self.byte()?;
                    }
                    if op & 16 != 0 {
                        self.word()?;
                    }
                    if face == 130 {
                        return Err("unverified MathType function run");
                    }
                    let mut s = if let Some(v) = symbols::mtcode(code) {
                        v.to_owned()
                    } else if code == 0xe98f {
                        r"\centerdot".into()
                    } else if raw_glyph.is_some()
                        && (fence_mark(code).is_some()
                            || matches!(code, 0x23de | 0x23df | 0xfe37 | 0xfe38))
                    {
                        // Only the structural template handlers can consume these marks.
                        String::new()
                    } else {
                        let c = char::from_u32(code.into()).ok_or("invalid MTCode")?;
                        if c.is_ascii_alphanumeric() || " .,;:=+-!()[]'<>|".contains(c) {
                            c.to_string()
                        } else {
                            return Err("unverified MTCode");
                        }
                    };
                    if op & 1 != 0 {
                        for (tag, emb, _) in self.list(depth + 1, false)? {
                            if tag != 6 {
                                return Err("unverified embellishment sequence");
                            }
                            s = format!(r"\{emb}{{{s}}}")
                        }
                    }
                    s
                }
                3 => {
                    self.options(0)?;
                    let sel = self.byte()?;
                    let var = self.byte()?;
                    self.options(0)?;
                    let mark_slots = matches!(sel, 0..=7 | 14 | 24);
                    let slots = self.list(depth + 1, mark_slots)?;
                    if !mark_slots && slots.iter().any(|(t, _, _)| *t != 1) {
                        return Err("non-line MathType template slot");
                    }
                    let p = slots.iter().map(|s| s.1.as_str()).collect::<Vec<_>>();
                    match (sel, var, p.as_slice()) {
                        (11, 0, [a, b]) if !a.is_empty() && !b.is_empty() => {
                            format!(r"\dfrac{{{a}}}{{{b}}}")
                        }
                        (11, 2, [a, b]) if !a.is_empty() && !b.is_empty() => {
                            format!("{{{a}}}/{{{b}}}")
                        }
                        (10, 0, [a] | [a, ""]) if !a.is_empty() => format!(r"\sqrt{{{a}}}"),
                        (10, 1, [a, b]) if !a.is_empty() && !b.is_empty() => {
                            format!(r"\sqrt[{b}]{{{a}}}")
                        }
                        (12 | 13 | 32..=35 | 37, 0, [a]) if !a.is_empty() => {
                            let cmd = match sel {
                                12 => "underline",
                                13 | 35 => "overline",
                                32 => "widetilde",
                                33 => "widehat",
                                34 => "wideparen",
                                _ => "boxed",
                            };
                            format!(r"\{cmd}{{{a}}}")
                        }
                        (0..=7, _, _) => fence(sel, var, &slots)?,
                        (14, _, _) => expanding_arrow(var, &slots)?,
                        (24, _, _) => brace(var, &slots)?,
                        (31, 1..=3 | 5..=7, [a]) if !a.is_empty() => {
                            let command = match var {
                                1 => "overleftarrow",
                                2 => "vec",
                                3 => "overleftrightarrow",
                                5 => "underleftarrow",
                                6 => "underrightarrow",
                                7 => "underleftrightarrow",
                                _ => unreachable!(),
                            };
                            format!(r"\{command}{{{a}}}")
                        }
                        (27, 0, [a, ""]) if !a.is_empty() => format!("_{{{a}}}"),
                        (28, 0, ["", b]) if !b.is_empty() => format!("^{{{b}}}"),
                        (29, 0, [a, b]) if !a.is_empty() && !b.is_empty() => {
                            format!("_{{{a}}}^{{{b}}}")
                        }
                        _ => return Err("unverified MathType template/variation/slot"),
                    }
                }
                4 => {
                    let op = self.options(2)?;
                    let h = self.byte()?;
                    let v = self.byte()?;
                    if h > 2 || v > 4 {
                        return Err("unverified pile alignment");
                    }
                    if op & 2 != 0 {
                        self.ruler()?;
                    }
                    let lines = self.list(depth + 1, false)?;
                    if lines.is_empty() || lines.iter().any(|x| x.0 != 1) {
                        return Err("invalid pile rows");
                    }
                    format!(
                        r"\begin{{gathered}}{}\end{{gathered}}",
                        lines
                            .into_iter()
                            .map(|x| x.1)
                            .collect::<Vec<_>>()
                            .join(r" \\ ")
                    )
                }
                5 => {
                    self.options(0)?;
                    for _ in 0..3 {
                        self.byte()?;
                    }
                    let rows = self.byte()? as usize;
                    let cols = self.byte()? as usize;
                    if rows == 0 || cols == 0 || rows * cols > 4096 {
                        return Err("invalid matrix dimensions");
                    }
                    for _ in 0..(rows + 1).div_ceil(4) + (cols + 1).div_ceil(4) {
                        if self.byte()? != 0 {
                            return Err("unverified matrix partitions");
                        }
                    }
                    let cells = self.list(depth + 1, false)?;
                    if cells.len() != rows * cols || cells.iter().any(|x| x.0 != 1) {
                        return Err("invalid matrix slots");
                    }
                    let lines = cells
                        .chunks(cols)
                        .map(|r| {
                            r.iter()
                                .map(|x| x.1.as_str())
                                .collect::<Vec<_>>()
                                .join(" & ")
                        })
                        .collect::<Vec<_>>();
                    format!(r"\begin{{matrix}}{}\end{{matrix}}", lines.join(r" \\ "))
                }
                6 => {
                    self.options(0)?;
                    match self.byte()? {
                        2 => "dot",
                        3 => "ddot",
                        8 => "widetilde",
                        9 => "widehat",
                        11 => "overrightarrow",
                        12 => "overleftarrow",
                        13 => "overleftrightarrow",
                        17 => "overline",
                        29 => "underline",
                        _ => return Err("unverified character embellishment"),
                    }
                    .into()
                }
                7 => {
                    self.ruler()?;
                    continue;
                }
                8 => {
                    self.num()?;
                    self.byte()?;
                    continue;
                }
                9 => {
                    match self.byte()? {
                        101 => {
                            self.word()?;
                        }
                        100 => {
                            self.byte()?;
                            self.word()?;
                        }
                        _ => {
                            self.byte()?;
                        }
                    }
                    continue;
                }
                10..=14 => continue,
                15 => {
                    self.num()?;
                    continue;
                }
                16 => {
                    let op = self.options(7)?;
                    for _ in 0..if op & 1 != 0 { 4 } else { 3 } {
                        self.word()?;
                    }
                    if op & 4 != 0 {
                        self.string()?;
                    }
                    continue;
                }
                17 => {
                    self.num()?;
                    self.string()?;
                    continue;
                }
                18 => {
                    self.options(0)?;
                    self.dims()?;
                    self.dims()?;
                    for _ in 0..self.byte()? {
                        if self.num()? != 0 {
                            self.byte()?;
                        }
                    }
                    continue;
                }
                19 => {
                    self.string()?;
                    continue;
                }
                _ => return Err("unverified MathType record"),
            };
            size += v.len();
            if size > 65536 {
                return Err("MathType output limit");
            }
            nodes.push((t, v, raw_glyph));
        }
    }
}
