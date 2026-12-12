//! Narrow OMML proof: only the supported expression tree may emit LaTeX.
use quick_xml::{events::Event, name::ResolveResult, NsReader};

const MATH: &[u8] = b"http://schemas.openxmlformats.org/officeDocument/2006/math";

#[derive(Default)]
struct Node {
    tag: String,
    text: String,
    children: Vec<(String, String)>,
}

impl Node {
    fn finish(self) -> Result<(String, String), &'static str> {
        let content = match self.tag.as_str() {
            "t" if self.children.is_empty() && !self.text.is_empty() => self.text,
            "r" | "num" | "den" | "e" | "sup" | "sub" | "oMath"
                if !self.children.is_empty() && self.text.is_empty() =>
            {
                self.children.into_iter().map(|(_, s)| s).collect()
            }
            "f" | "sSup" | "sSub" => {
                let [(a, x), (b, y)] = self.children.as_slice() else {
                    return Err("incomplete slots");
                };
                match (self.tag.as_str(), a.as_str(), b.as_str()) {
                    ("f", "num", "den") => format!("\\dfrac{{{x}}}{{{y}}}"),
                    ("sSup", "e", "sup") => format!("{{{x}}}^{{{y}}}"),
                    ("sSub", "e", "sub") => format!("{{{x}}}_{{{y}}}"),
                    _ => return Err("invalid OMML slots"),
                }
            }
            _ => return Err("unsupported or empty OMML node"),
        };
        Ok((self.tag, content))
    }
}

pub fn parse(xml: &str) -> Result<Vec<String>, &'static str> {
    let mut reader = NsReader::from_str(xml);
    let mut stack: Vec<Node> = Vec::new();
    let mut formulas = Vec::new();
    loop {
        let (ns, event) = reader.read_resolved_event().map_err(|_| "invalid XML")?;
        let math = matches!(ns, ResolveResult::Bound(ns) if ns.as_ref()==MATH);
        match event {
            Event::Start(tag)
                if math && (tag.local_name().as_ref() == b"oMath" || !stack.is_empty()) =>
            {
                if stack.len() >= 64 {
                    return Err("OMML too deep");
                }
                let name = std::str::from_utf8(tag.local_name().as_ref())
                    .map_err(|_| "tag")?
                    .to_owned();
                stack.push(Node {
                    tag: name,
                    ..Node::default()
                });
            }
            Event::End(_) if math && !stack.is_empty() => {
                let item = stack.pop().unwrap().finish()?;
                if let Some(parent) = stack.last_mut() {
                    parent.children.push(item);
                } else {
                    formulas.push(item.1);
                }
            }
            Event::Text(value) if !stack.is_empty() => {
                let s = value.decode().map_err(|_| "text")?;
                if !s.trim().is_empty() {
                    let current = stack.last_mut().unwrap();
                    if current.tag != "t"
                        || !s
                            .chars()
                            .all(|c| c.is_ascii_alphanumeric() || "+-=()".contains(c))
                    {
                        return Err("unsupported math text");
                    }
                    current.text.push_str(&s);
                }
            }
            Event::Eof => break,
            Event::DocType(_) => return Err("DTD"),
            _ if !stack.is_empty() => return Err("unsupported math markup"),
            _ => (),
        }
    }
    if !stack.is_empty() || formulas.is_empty() {
        return Err("missing or partial OMML");
    }
    Ok(formulas)
}
