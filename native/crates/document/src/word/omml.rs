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
        if !p.attrs.is_empty()
            || p.children.iter().any(|c| {
                !c.children.is_empty()
                    || !c.text.trim().is_empty()
                    || c.attrs.len() > 1
                    || c.attrs
                        .iter()
                        .any(|(ns, k, _)| !matches!(ns, Ns::M | Ns::None) || k != "val")
            })
        {
            return Err("unsupported OMML property value");
        }
    }
    Ok(p)
}
fn prop<'a>(p: Option<&'a Node>, k: &str, d: &'a str) -> &'a str {
    prop_or(p, k, d, d)
}
fn prop_or<'a>(
    p: Option<&'a Node>,
    k: &str,
    missing_element: &'a str,
    missing_value: &'a str,
) -> &'a str {
    p.and_then(|p| p.child(M, k)).map_or(missing_element, |n| {
        n.attr(M, "val")
            .or_else(|| n.attr(Ns::None, "val"))
            .unwrap_or(missing_value)
    })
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
fn visible_optional_slot(n: &Node, k: &str, p: Option<&Node>, hide: &str) -> R<String> {
    let value = if let Some(node) = n.child(M, k) {
        if !node.attrs.is_empty() {
            return Err("unsupported OMML optional slot attributes");
        }
        if node.text.trim().is_empty()
            && node.children.iter().all(|c| {
                c.is(M, "r")
                    && c.attrs.is_empty()
                    && c.text.trim().is_empty()
                    && c.children.iter().all(|t| {
                        t.is(M, "t")
                            && t.attrs.is_empty()
                            && t.children.is_empty()
                            && t.text.trim().is_empty()
                    })
            })
        {
            String::new()
        } else {
            joined(node)?.trim().to_owned()
        }
    } else {
        String::new()
    };
    match prop_or(p, hide, "0", "1") {
        "0" | "false" | "off" => Ok(value),
        "1" | "true" | "on" if value.is_empty() => Ok(value),
        "1" | "true" | "on" => Err("hidden OMML slot contains source material"),
        _ => Err("unverified OMML hide property"),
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
            let d = visible_optional_slot(n, "deg", p, "degHide")?;
            let base = slot(n, "e")?;
            if d.is_empty() {
                format!(r"\sqrt{{{base}}}")
            } else {
                format!(r"\sqrt[{d}]{{{base}}}")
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
                symbols::accent(prop_or(p, k, "̂", "")).ok_or("unverified accent")?
            } else {
                // Word puts an unmarked bar below its base; the overbar specifies top.
                match prop(p, k, "bot") {
                    "top" => "overline",
                    "bot" => "underline",
                    _ => return Err("unverified bar position"),
                }
            };
            format!(r"\{cmd}{{{}}}", slot(n, "e")?)
        }
        "groupChr" => {
            allowed(n, &["groupChrPr", "e"], &[])?;
            let p = props(n, "groupChrPr", &["chr", "pos", "vertJc"])?;
            if !matches!(prop(p, "vertJc", "bot"), "top" | "bot") {
                return Err("unverified group character baseline");
            }
            let base = slot(n, "e")?;
            match (prop_or(p, "chr", "⏟", ""), prop(p, "pos", "bot")) {
                ("", "top" | "bot") => base,
                ("⏟" | "︸", "bot") => format!(r"\underbrace{{{base}}}"),
                ("⏞" | "︷", "top") => format!(r"\overbrace{{{base}}}"),
                _ => return Err("unverified group character or position"),
            }
        }
        "d" => {
            allowed(n, &["dPr", "e"], &["e"])?;
            let p = props(n, "dPr", &["begChr", "endChr", "sepChr"])?;
            let l = symbols::delimiter(prop_or(p, "begChr", "(", "")).ok_or("unverified fence")?;
            let r = symbols::delimiter(prop_or(p, "endChr", ")", "")).ok_or("unverified fence")?;
            let args = repeated(n, "e")?;
            let sep = if args.len() <= 1 {
                ""
            } else {
                let mark = prop_or(p, "sepChr", "|", "");
                match mark {
                    "|" => r"\middle|",
                    "‖" | "∥" => r"\middle\Vert ",
                    "" | "," | ";" | ":" | "+" | "-" | "=" | "/" => mark,
                    _ => {
                        let mut chars = mark.chars();
                        let char = chars
                            .next()
                            .filter(|_| chars.next().is_none())
                            .ok_or("unverified separator")?;
                        symbols::omml(char).ok_or("unverified separator")?
                    }
                }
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
                args.join(sep),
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
            let p = props(n, "naryPr", &["chr", "subHide", "supHide"])?;
            let sub = visible_optional_slot(n, "sub", p, "subHide")?;
            let sup = visible_optional_slot(n, "sup", p, "supHide")?;
            let base = slot(n, "e")?;
            let mut v = match prop_or(p, "chr", "∫", "") {
                "" if sub.is_empty() && sup.is_empty() && base.len() <= 65536 => return Ok(base),
                "" => return Err("n-ary limits have no verified operator"),
                "∫" | "integral" => r"\int",
                "∑" | "sum" => r"\sum",
                "∏" | "prod" => r"\prod",
                "⋃" => r"\bigcup",
                "⋂" => r"\bigcap",
                "∬" => r"\iint",
                "∭" => r"\iiint",
                "∮" => r"\oint",
                "∐" => r"\coprod",
                "⋀" => r"\bigwedge",
                "⋁" => r"\bigvee",
                "⨁" => r"\bigoplus",
                "⨂" => r"\bigotimes",
                _ => return Err("unverified n-ary operator"),
            }
            .to_owned();
            for (value, op) in [(sub, "_"), (sup, "^")] {
                if !value.is_empty() {
                    v.push_str(&format!("{op}{{{value}}}"))
                }
            }
            format!("{v} {base}")
        }
        _ => return Err("unsupported OMML construct"),
    };
    if s.trim().is_empty() || s.len() > 65536 {
        Err("empty or oversized math expression")
    } else {
        Ok(s)
    }
}
