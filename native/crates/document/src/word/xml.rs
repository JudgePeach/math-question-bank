//! Bounded namespace-aware XML tree, with offsets into the untouched XML part.
use quick_xml::{events::Event, name::ResolveResult, reader::NsReader};

#[derive(PartialEq, Eq, Clone, Copy)]
pub(super) enum Ns {
    W,
    M,
    A,
    R,
    O,
    V,
    Pic,
    Wp,
    Rel,
    Mc,
    Other,
    None,
}
fn namespace(value: ResolveResult<'_>) -> Result<Ns, String> {
    Ok(match value {
        ResolveResult::Unbound => Ns::None,
        ResolveResult::Unknown(_) => return Err("unbound XML prefix".into()),
        ResolveResult::Bound(n) => match n.as_ref() {
            b"http://schemas.openxmlformats.org/wordprocessingml/2006/main" => Ns::W,
            b"http://schemas.openxmlformats.org/officeDocument/2006/math" => Ns::M,
            b"http://schemas.openxmlformats.org/officeDocument/2006/relationships" => Ns::R,
            b"http://schemas.openxmlformats.org/drawingml/2006/main" => Ns::A,
            b"http://schemas.openxmlformats.org/drawingml/2006/picture" => Ns::Pic,
            b"http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing" => Ns::Wp,
            b"urn:schemas-microsoft-com:office:office" => Ns::O,
            b"urn:schemas-microsoft-com:vml" => Ns::V,
            b"http://schemas.openxmlformats.org/package/2006/relationships" => Ns::Rel,
            b"http://schemas.openxmlformats.org/markup-compatibility/2006" => Ns::Mc,
            _ => Ns::Other,
        },
    })
}

pub(super) struct Node {
    pub ns: Ns,
    pub tag: String,
    pub text: String,
    pub attrs: Vec<(Ns, String, String)>,
    pub children: Vec<Node>,
    pub range: [usize; 2],
}

impl Node {
    pub fn is(&self, n: Ns, t: &str) -> bool {
        self.ns == n && self.tag == t
    }
    pub fn attr(&self, n: Ns, t: &str) -> Option<&str> {
        self.attrs
            .iter()
            .find(|(ns, k, _)| *ns == n && k == t)
            .map(|a| a.2.as_str())
    }
    pub fn child(&self, n: Ns, t: &str) -> Option<&Node> {
        self.children.iter().find(|x| x.is(n, t))
    }
    pub fn descendants(&self, f: &mut impl FnMut(&Node)) {
        for c in &self.children {
            f(c);
            c.descendants(f);
        }
    }
}

pub(super) fn parse(xml: &str) -> Result<Node, String> {
    fn bad(_: impl std::fmt::Display) -> String {
        "invalid Word XML".into()
    }
    let mut r = NsReader::from_str(xml);
    let mut stack: Vec<Node> = Vec::new();
    let mut root = None;
    let mut count = 0;
    let mut entries = 0;
    loop {
        let start = r.buffer_position() as usize;
        let e = r.read_event().map_err(bad)?;
        let end = r.buffer_position() as usize;
        let attach = |node, stack: &mut Vec<Node>, root: &mut Option<Node>| -> Result<(), String> {
            if let Some(parent) = stack.last_mut() {
                parent.children.push(node)
            } else if root.replace(node).is_some() {
                return Err("multiple XML roots".into());
            }
            Ok(())
        };
        match e {
            Event::Start(ref tag) | Event::Empty(ref tag) => {
                count += 1;
                if count > 100_000 || stack.len() >= 64 {
                    return Err("Word XML complexity limit".into());
                }
                let (ns, local) = r.resolve_element(tag.name());
                let name = std::str::from_utf8(local.as_ref()).map_err(bad)?;
                if name.len() > 256 {
                    return Err("oversized XML name".into());
                }
                let mut node = Node {
                    ns: namespace(ns)?,
                    tag: name.into(),
                    text: String::new(),
                    attrs: Vec::new(),
                    children: Vec::new(),
                    range: [start, end],
                };
                for a in tag.attributes() {
                    let a = a.map_err(bad)?;
                    entries += 1;
                    if entries > 200_000 || node.attrs.len() > 128 {
                        return Err("Word XML attribute limit".into());
                    }
                    if a.key.as_ref() == b"xmlns" || a.key.as_ref().starts_with(b"xmlns:") {
                        continue;
                    }
                    let (ns, key) = r.resolve_attribute(a.key);
                    let key = std::str::from_utf8(key.as_ref()).map_err(bad)?.to_owned();
                    node.attrs.push((
                        namespace(ns)?,
                        key,
                        a.decode_and_unescape_value(r.decoder())
                            .map_err(bad)?
                            .into_owned(),
                    ));
                }
                if matches!(e, Event::Empty(_)) {
                    attach(node, &mut stack, &mut root)?
                } else {
                    stack.push(node)
                }
            }
            Event::End(_) => {
                let mut n = stack.pop().ok_or("mismatched XML close")?;
                n.range[1] = end;
                attach(n, &mut stack, &mut root)?
            }
            Event::Text(t) => {
                let s = t.xml_content().map_err(bad)?;
                if let Some(n) = stack.last_mut() {
                    n.text.push_str(&s)
                } else if !s.trim().is_empty() {
                    return Err("text outside XML root".into());
                }
            }
            Event::CData(t) => stack
                .last_mut()
                .ok_or("CDATA outside root")?
                .text
                .push_str(&t.xml_content().map_err(bad)?),
            Event::GeneralRef(t) => {
                let ch = match t.resolve_char_ref().map_err(bad)? {
                    Some(c) => c,
                    None => match t.as_ref() {
                        b"lt" => '<',
                        b"gt" => '>',
                        b"amp" => '&',
                        b"quot" => '"',
                        b"apos" => '\'',
                        _ => return Err("unknown XML entity".into()),
                    },
                };
                stack
                    .last_mut()
                    .ok_or("reference outside root")?
                    .text
                    .push(ch)
            }
            Event::DocType(_) | Event::PI(_) => {
                return Err("unsupported XML declaration or processing instruction".into())
            }
            Event::Decl(d) => {
                if d.encoding().is_some_and(|v| {
                    v.map_or(true, |x| {
                        !x.eq_ignore_ascii_case(b"utf-8") && !x.eq_ignore_ascii_case(b"us-ascii")
                    })
                }) {
                    return Err("unsupported XML encoding".into());
                }
            }
            Event::Comment(_) => (),
            Event::Eof => break,
        }
    }
    if !stack.is_empty() {
        return Err("truncated Word XML".into());
    }
    root.ok_or_else(|| "missing XML root".into())
}
