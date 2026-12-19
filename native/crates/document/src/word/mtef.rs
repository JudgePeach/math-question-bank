//! Bounded structural MTEF v5 reader; do not scan damaged OLE for plausible bytes.
use super::symbols;
use std::io::{Cursor, Read};
type R<T> = Result<T, &'static str>;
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
    let nodes = r.list(0)?;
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
    fn list(&mut self, depth: usize) -> R<Vec<(u8, String)>> {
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
                        let nodes = self.list(depth + 1)?;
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
                    } else {
                        let c = char::from_u32(code.into()).ok_or("invalid MTCode")?;
                        if c.is_ascii_alphanumeric() || " .,;:=+-!()[]'<>|".contains(c) {
                            c.to_string()
                        } else {
                            return Err("unverified MTCode");
                        }
                    };
                    if op & 1 != 0 {
                        for (tag, emb) in self.list(depth + 1)? {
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
                    let slots = self.list(depth + 1)?;
                    if slots.iter().any(|(t, _)| *t != 1) {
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
                        (0..=7, 3, [a]) if !a.is_empty() => {
                            let (l, r) = [
                                (r"\langle ", r"\rangle"),
                                ("(", ")"),
                                (r"\{", r"\}"),
                                ("[", "]"),
                                ("|", "|"),
                                (r"\Vert ", r"\Vert"),
                                (r"\lfloor ", r"\rfloor"),
                                (r"\lceil ", r"\rceil"),
                            ][sel as usize];
                            format!(r"\left{l}{a}\right{r}")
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
                    let lines = self.list(depth + 1)?;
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
                    let cells = self.list(depth + 1)?;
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
            nodes.push((t, v));
        }
    }
}
