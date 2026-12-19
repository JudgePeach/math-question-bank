//! Structural conversion. An unproven property, glyph or slot rejects the *whole*
//! equation; the caller retains the original source instead of emitting partial TeX.
use super::{
    symbols,
    xml::{Node, Ns},
};
use Ns::M;
type R<T> = Result<T, &'static str>;
fn allowed(n: &Node, keys: &[&str], repeat: &[&str]) -> R<()> {
    if !n.text.trim().is_empty() {
        return Err("unexpected math text");
    }
    for (i, c) in n.children.iter().enumerate() {
        if c.ns != M || !keys.contains(&c.tag.as_str()) {
            return Err("unsupported OMML element/property");
        }
        if !repeat.contains(&c.tag.as_str()) && n.children[..i].iter().any(|p| p.tag == c.tag) {
            return Err("ambiguous OMML slot");
        }
    }
    Ok(())
}
fn props<'a>(n: &'a Node, name: &str, keys: &[&str]) -> R<Option<&'a Node>> {
    let p = n.child(M, name);
    if let Some(p) = p {
        allowed(p, keys, &[])?;
        if p.children.iter().any(|c| {
            !c.children.is_empty()
                || !c.text.trim().is_empty()
                || c.attrs.iter().any(|(ns, k, _)| *ns != M || k != "val")
        }) {
            return Err("unsupported OMML property value");
        }
    }
    Ok(p)
}
fn prop<'a>(p: Option<&'a Node>, k: &str, d: &'a str) -> &'a str {
    p.and_then(|p| p.child(M, k))
        .and_then(|n| n.attr(M, "val"))
        .unwrap_or(d)
}
fn joined(n: &Node) -> R<String> {
    if !n.text.trim().is_empty() {
        return Err("unexpected math text");
    }
    let mut s = String::new();
    for c in &n.children {
        s.push_str(&render(c)?);
    }
    Ok(s)
}
fn slot(n: &Node, k: &str) -> R<String> {
    let s = joined(n.child(M, k).ok_or("missing OMML slot")?)?
        .trim()
        .to_owned();
    if s.is_empty() {
        Err("empty OMML slot")
    } else {
        Ok(s)
    }
}
fn mathtext(t: &str) -> R<String> {
    let mut s = String::new();
    for c in t.chars() {
        if let Some(v) = symbols::omml(c) {
            s.push_str(v)
        } else if c == '\u{ec07}' || c == '\u{ec08}' {
            s.push('|')
        } else if c.is_ascii_alphanumeric() || " .,;:+-=!?()[]|'".contains(c) {
            s.push(c)
        } else {
            return Err("unverified mathematical glyph or linear markup");
        }
    }
    Ok(s)
}
fn repeated(n: &Node, k: &str) -> R<Vec<String>> {
    let values = n
        .children
        .iter()
        .filter(|c| c.is(M, k))
        .map(joined)
        .collect::<R<Vec<_>>>()?;
    if values.is_empty() || values.iter().any(|v| v.trim().is_empty()) {
        return Err("empty math row or slot");
    }
    Ok(values)
}
fn func(text: String) -> String {
    let candidate = text
        .strip_prefix(r"\mathrm{")
        .and_then(|s| s.strip_suffix('}'))
        .unwrap_or(&text);
    match candidate {
        "sin" | "cos" | "tan" | "cot" | "log" | "ln" | "lim" | "max" | "min" | "exp" => {
            format!(r"\{candidate}")
        }
        _ => text,
    }
}
pub(super) fn render(n: &Node) -> R<String> {
    if n.ns != M {
        return Err("foreign math markup");
    }
    if n.tag != "t" && !n.attrs.is_empty() {
        return Err("unverified math attributes");
    }
    let s = match n.tag.as_str() {
        "oMath" => joined(n)?,
        "oMathPara" => {
            allowed(n, &["oMath"], &["oMath"])?;
            joined(n)?
        }
        "r" => {
            allowed(n, &["rPr", "t"], &["t"])?;
            let mut text = String::new();
            for c in &n.children {
                if c.is(M, "t") {
                    if !c.children.is_empty() {
                        return Err("nested math text");
                    }
                    text.push_str(&mathtext(&c.text)?);
                }
            }
            if text.is_empty() {
                return Err("empty math run");
            }
            let p = props(n, "rPr", &["sty", "scr"])?;
            let style = prop(p, "sty", "");
            let script = prop(p, "scr", "roman");
            let cmd = match (script, style) {
                ("roman", "") => "",
                ("roman", "p")
                    if text
                        .chars()
                        .all(|c| c.is_ascii_digit() || "+-=.,".contains(c)) =>
                {
                    ""
                }
                ("roman", "p") => "mathrm",
                ("roman", "i") => "mathit",
                ("roman", "b") => "mathbf",
                ("roman", "bi") => "boldsymbol",
                ("double-struck", "" | "p") => "mathbb",
                ("fraktur", "" | "p") => "mathfrak",
                ("script", "" | "p") => "mathcal",
                ("sans-serif", "" | "p") => "mathsf",
                ("monospace", "" | "p") => "mathtt",
                _ => return Err("unverified math alphabet"),
            };
            if cmd.is_empty() {
                text
            } else {
                format!(r"\{cmd}{{{text}}}")
            }
        }
        "f" => {
            allowed(n, &["fPr", "num", "den"], &[])?;
            let a = slot(n, "num")?;
            let b = slot(n, "den")?;
            match prop(props(n, "fPr", &["type"])?, "type", "bar") {
                "bar" => format!(r"\dfrac{{{a}}}{{{b}}}"),
                "skw" => format!(r"\sfrac{{{a}}}{{{b}}}"),
                "lin" => format!("{{{a}}}/{{{b}}}"),
                "noBar" => format!(r"\genfrac{{}}{{}}{{0pt}}{{}}{{{a}}}{{{b}}}"),
                _ => return Err("unverified fraction type"),
            }
        }
        "sSup" | "sSub" | "sSubSup" => {
            let keys: &[&str] = match n.tag.as_str() {
                "sSub" => &["e", "sub"],
                "sSup" => &["e", "sup"],
                _ => &["e", "sub", "sup"],
            };
            allowed(n, keys, &[])?;
            let mut s = format!("{{{}}}", slot(n, "e")?);
            for k in &keys[1..] {
                s.push(if *k == "sub" { '_' } else { '^' });
                s.push_str(&format!("{{{}}}", slot(n, k)?))
            }
            s
        }
        "rad" => {
            allowed(n, &["radPr", "deg", "e"], &[])?;
            let p = props(n, "radPr", &["degHide"])?;
            let d = n
                .child(M, "deg")
                .map(joined)
                .transpose()?
                .unwrap_or_default();
            let base = slot(n, "e")?;
            match (prop(p, "degHide", "0"), d.trim()) {
                ("0" | "false", "") | ("1" | "true", "") => format!(r"\sqrt{{{base}}}"),
                ("0" | "false", v) => format!(r"\sqrt[{v}]{{{base}}}"),
                _ => return Err("unverified radical degree"),
            }
        }
        "acc" | "bar" => {
            let (pk, k) = if n.tag == "acc" {
                ("accPr", "chr")
            } else {
                ("barPr", "pos")
            };
            allowed(n, &[pk, "e"], &[])?;
            let p = props(n, pk, &[k])?;
            let cmd = if n.tag == "acc" {
                symbols::accent(prop(p, k, "̂")).ok_or("unverified accent")?
            } else {
                match prop(p, k, "top") {
                    "top" => "overline",
                    "bot" => "underline",
                    _ => return Err("unverified bar position"),
                }
            };
            format!(r"\{cmd}{{{}}}", slot(n, "e")?)
        }
        "d" => {
            allowed(n, &["dPr", "e"], &["e"])?;
            let p = props(n, "dPr", &["begChr", "endChr", "sepChr"])?;
            let l = symbols::delimiter(prop(p, "begChr", "(")).ok_or("unverified fence")?;
            let r = symbols::delimiter(prop(p, "endChr", ")")).ok_or("unverified fence")?;
            let sep = match prop(p, "sepChr", "|") {
                "|" => r"\middle|",
                "," => ",",
                ";" => ";",
                _ => return Err("unverified separator"),
            };
            let spacer = |s: &str| {
                if s.ends_with(|c: char| c.is_ascii_alphabetic()) {
                    " "
                } else {
                    ""
                }
            };
            format!(
                r"\left{l}{}{}\right{r}{}",
                spacer(l),
                repeated(n, "e")?.join(sep),
                spacer(r)
            )
        }
        "m" => {
            allowed(n, &["mr"], &["mr"])?;
            let mut rows = Vec::new();
            let mut cols = None;
            for row in &n.children {
                allowed(row, &["e"], &["e"])?;
                let cells = repeated(row, "e")?;
                if cols.replace(cells.len()).is_some_and(|x| x != cells.len()) {
                    return Err("unequal matrix rows");
                }
                rows.push(cells.join(" & "));
            }
            if rows.is_empty() {
                return Err("empty matrix");
            }
            format!(r"\begin{{matrix}} {} \end{{matrix}}", rows.join(r" \\ "))
        }
        "eqArr" => {
            allowed(n, &["e"], &["e"])?;
            format!(
                r"\begin{{aligned}} {} \end{{aligned}}",
                repeated(n, "e")?.join(r" \\ ")
            )
        }
        "func" => {
            allowed(n, &["fName", "e"], &[])?;
            format!("{} {}", func(slot(n, "fName")?), slot(n, "e")?)
        }
        "limLow" | "limUpp" => {
            allowed(n, &["lim", "e"], &[])?;
            format!(
                "{}{}{{{}}}",
                func(slot(n, "e")?),
                if n.tag == "limLow" { '_' } else { '^' },
                slot(n, "lim")?
            )
        }
        "nary" => {
            allowed(n, &["naryPr", "e", "sub", "sup"], &[])?;
            let p = props(n, "naryPr", &["chr"])?;
            let mut v = match prop(p, "chr", "∫") {
                "∫" => r"\int",
                "∑" => r"\sum",
                "∏" => r"\prod",
                "⋃" => r"\bigcup",
                "⋂" => r"\bigcap",
                _ => return Err("unverified n-ary operator"),
            }
            .to_owned();
            for (k, op) in [("sub", "_"), ("sup", "^")] {
                if let Some(c) = n.child(M, k) {
                    let t = joined(c)?;
                    if !t.trim().is_empty() {
                        v.push_str(&format!("{op}{{{}}}", t.trim()))
                    }
                }
            }
            format!("{v} {}", slot(n, "e")?)
        }
        _ => return Err("unsupported OMML construct"),
    };
    if s.trim().is_empty() || s.len() > 65536 {
        Err("empty or oversized math expression")
    } else {
        Ok(s)
    }
}
