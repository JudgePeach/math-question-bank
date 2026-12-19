//! Isolated, read-only Word source extraction. Source anchors are half-open UTF-8
//! byte ranges in document_xml, not host paths. No external relationship is fetched.
//! A review is deliberately visible in the preview; it is not a converted formula.
mod mtef;
mod omml;
mod symbols;
mod xml;

use base64::{engine::general_purpose::STANDARD, Engine as _};
use serde::Serialize;
use sha2::{Digest, Sha256};
use std::{
    collections::{BTreeMap, BTreeSet},
    io::{Cursor, Read},
};
use xml::{Node, Ns};
use zip::ZipArchive;

#[derive(Serialize)]
pub struct WordExtraction {
    pub status: &'static str,
    pub source_sha256: String,
    pub document_xml: String,
    pub markdown: String,
    pub blocks: Vec<Block>,
    pub assets: Vec<OriginalAsset>,
    pub reviews: Vec<Review>,
}
#[derive(Serialize)]
pub struct OriginalAsset {
    pub part: String,
    pub sha256: String,
    pub bytes: usize,
    pub data_base64: String,
}
#[derive(Serialize)]
pub struct Review {
    pub code: &'static str,
    pub detail: String,
    pub xml_range: [usize; 2],
}
#[derive(Serialize)]
#[serde(tag = "kind", rename_all = "snake_case")]
pub enum Block {
    Paragraph {
        xml_range: [usize; 2],
        spans: Vec<Span>,
    },
    Table {
        xml_range: [usize; 2],
        rows: Vec<Vec<Cell>>,
    },
    Review {
        index: usize,
    },
}
#[derive(Serialize)]
pub struct Cell {
    pub xml_range: [usize; 2],
    pub colspan: usize,
    pub vmerge: Option<String>,
    pub blocks: Vec<Block>,
}
#[derive(Serialize)]
#[serde(tag = "kind", rename_all = "snake_case")]
pub enum Span {
    Text {
        xml_range: [usize; 2],
        text: String,
    },
    Equation {
        xml_range: [usize; 2],
        source: &'static str,
        latex: String,
        original_part: Option<String>,
        preview_parts: Vec<String>,
    },
    Image {
        xml_range: [usize; 2],
        part: String,
        sha256: String,
    },
    Review {
        xml_range: [usize; 2],
        index: usize,
    },
}
struct Package<'a> {
    zip: ZipArchive<Cursor<&'a [u8]>>,
    names: BTreeSet<String>,
}
const MIB: usize = 1024 * 1024;
impl<'a> Package<'a> {
    fn open(b: &'a [u8]) -> Result<Self, String> {
        if b.len() > 32 * MIB {
            return Err("Word archive exceeds preview size limit".into());
        }
        // Reject multi-volume / ZIP64 and ambiguous directories *before* asking the
        // ZIP reader to allocate entries. DOCX need not use ZIP64 at these sizes.
        let tail = b.len().saturating_sub(65557);
        let end = b[tail..]
            .windows(4)
            .rposition(|s| s == b"PK\x05\x06")
            .map(|n| n + tail)
            .ok_or("invalid Word ZIP directory")?;
        let hdr = b.get(end..end + 22).ok_or("truncated Word ZIP directory")?;
        let count = u16::from_le_bytes([hdr[10], hdr[11]]) as usize;
        if hdr[4..8] != [0; 4]
            || hdr[8..10] != hdr[10..12]
            || count > 2048
            || count == 0
            || end + 22 + u16::from_le_bytes([hdr[20], hdr[21]]) as usize != b.len()
        {
            return Err("unsupported Word ZIP directory".into());
        }
        let mut zip = ZipArchive::new(Cursor::new(b)).map_err(|_| "invalid Word ZIP")?;
        if zip.len() != count {
            return Err("ambiguous ZIP entries".into());
        }
        let mut names = BTreeSet::new();
        let mut total = 0u64;
        for i in 0..zip.len() {
            let f = zip.by_index_raw(i).map_err(|_| "invalid Word ZIP entry")?;
            let name = f.name();
            let path = name.strip_suffix('/').unwrap_or(name);
            if path.len() > 512
                || path
                    .split('/')
                    .any(|s| s.is_empty() || s == ".." || s == ".")
                || path.contains(['\\', ':', '\0'])
                || name.chars().any(char::is_control)
                || f.is_symlink()
                || f.encrypted()
                || !names.insert(name.to_owned())
            {
                return Err("invalid or ambiguous Word package member".into());
            }
            total = total.saturating_add(f.size());
            if f.size() > 32 * MIB as u64 || total > 96 * MIB as u64 {
                return Err("Word package exceeds size limit".into());
            }
        }
        Ok(Self { zip, names })
    }
    fn read(&mut self, p: &str, limit: usize) -> Result<Vec<u8>, String> {
        let f = self
            .zip
            .by_name(p)
            .map_err(|_| "unreadable Word package member")?;
        let size = f.size();
        if size > limit as u64 {
            return Err("Word part exceeds preview limit".into());
        }
        let mut b = Vec::with_capacity(size as usize);
        f.take(limit as u64 + 1)
            .read_to_end(&mut b)
            .map_err(|_| "invalid compressed Word part")?;
        if b.len() as u64 != size {
            return Err("invalid Word member size".into());
        }
        Ok(b)
    }
}
struct Rel {
    part: Option<String>,
    kind: String,
}
fn target(t: &str) -> Option<String> {
    if t.chars().any(char::is_control)
        || t.contains(['\\', ':', '?', '#', '%'])
        || t.starts_with("//")
    {
        return None;
    }
    let mut parts = if t.starts_with('/') {
        vec![]
    } else {
        vec!["word"]
    };
    for s in t.trim_start_matches('/').split('/') {
        match s {
            "" => return None,
            "." => (),
            ".." => {
                parts.pop()?;
            }
            _ => parts.push(s),
        }
    }
    Some(parts.join("/"))
}
fn rels(pack: &mut Package<'_>) -> Result<BTreeMap<String, Rel>, String> {
    let mut m = BTreeMap::new();
    let p = "word/_rels/document.xml.rels";
    if !pack.names.contains(p) {
        return Ok(m);
    }
    let b = pack.read(p, MIB)?;
    let node = xml::parse(std::str::from_utf8(&b).map_err(|_| "invalid relationships encoding")?)?;
    if !node.is(Ns::Rel, "Relationships") {
        return Err("invalid relationships root".into());
    }
    for n in node.children {
        if !n.is(Ns::Rel, "Relationship") {
            return Err("invalid relationship entry".into());
        }
        let id = n.attr(Ns::None, "Id").ok_or("missing relationship id")?;
        let ty = n
            .attr(Ns::None, "Type")
            .ok_or("missing relationship type")?;
        let part = if n
            .attr(Ns::None, "TargetMode")
            .is_none_or(|s| s.eq_ignore_ascii_case("Internal"))
        {
            n.attr(Ns::None, "Target").and_then(target)
        } else {
            None
        };
        if m.insert(
            id.to_owned(),
            Rel {
                part,
                kind: ty
                    .strip_prefix(
                        "http://schemas.openxmlformats.org/officeDocument/2006/relationships/",
                    )
                    .unwrap_or("")
                    .to_owned(),
            },
        )
        .is_some()
        {
            return Err("duplicate relationship id".into());
        }
    }
    Ok(m)
}
type AssetConversion = (OriginalAsset, Option<Result<String, &'static str>>);
struct State {
    assets: BTreeMap<String, AssetConversion>,
    rels: BTreeMap<String, Rel>,
    reviews: Vec<Review>,
}
impl State {
    fn review(&mut self, n: &Node, c: &'static str, d: impl Into<String>) -> usize {
        let i = self.reviews.len();
        self.reviews.push(Review {
            code: c,
            detail: d.into(),
            xml_range: n.range,
        });
        i
    }
    fn mark(&mut self, n: &Node, c: &'static str, d: impl Into<String>, out: &mut Vec<Span>) {
        out.push(Span::Review {
            xml_range: n.range,
            index: self.review(n, c, d),
        })
    }
    fn asset_part(&self, id: Option<&str>, ty: &str) -> Option<&str> {
        let rel = self.rels.get(id?)?;
        if rel.kind != ty {
            return None;
        }
        let p = rel.part.as_deref()?;
        self.assets.contains_key(p).then_some(p)
    }
    fn text(n: &Node, v: impl Into<String>, out: &mut Vec<Span>) {
        out.push(Span::Text {
            xml_range: n.range,
            text: v.into(),
        })
    }
    fn image(&mut self, n: &Node, out: &mut Vec<Span>) {
        let id = if n.is(Ns::A, "blip") {
            n.attr(Ns::R, "embed")
        } else {
            n.attr(Ns::R, "id")
        };
        if let Some(p) = self.asset_part(id, "image") {
            out.push(Span::Image {
                xml_range: n.range,
                part: p.into(),
                sha256: self.assets[p].0.sha256.clone(),
            })
        } else {
            self.mark(
                n,
                "image_unavailable",
                "missing, external or unsupported image reference",
                out,
            )
        }
    }
    fn object(&mut self, n: &Node, out: &mut Vec<Span>) {
        let mut objs = Vec::new();
        let mut previews = Vec::new();
        let mut unknown = false;
        n.descendants(&mut |c| {
            if c.is(Ns::O, "OLEObject") {
                objs.push((
                    c.attr(Ns::R, "id").unwrap_or("").to_owned(),
                    c.attr(Ns::None, "ProgID")
                        .unwrap_or("")
                        .to_ascii_lowercase(),
                ));
            }
            if c.is(Ns::V, "imagedata") || c.is(Ns::A, "blip") {
                let id = c.attr(Ns::R, if c.ns == Ns::A { "embed" } else { "id" });
                if let Some(p) = self.asset_part(id, "image") {
                    previews.push((p.to_owned(), c.range))
                } else {
                    unknown = true
                }
            }
            if c.is(Ns::W, "t") || c.is(Ns::W, "txbxContent") {
                unknown = true
            }
        });
        if unknown {
            self.mark(
                n,
                "object_components",
                "object contains unavailable or additional visible content",
                out,
            )
        }
        let decoded = match objs.as_slice() {
            [(id, prog)]
                if prog.contains("equation") || prog.contains("mathtype") || prog.is_empty() =>
            {
                self.asset_part(Some(id), "oleObject")
                    .and_then(|p| self.assets[p].1.as_ref().map(|v| (p, v)))
            }
            _ => None,
        };
        if let Some((p, Ok(latex))) = decoded {
            out.push(Span::Equation {
                xml_range: n.range,
                source: "mtef",
                latex: latex.clone(),
                original_part: Some(p.into()),
                preview_parts: previews.into_iter().map(|q| q.0).collect(),
            });
        } else {
            let why = match decoded {
                Some((_, Err(e))) => *e,
                _ => "ambiguous or unsupported embedded Word object",
            };
            self.mark(n, "object_not_converted", why, out);
            for (part, xml_range) in previews {
                out.push(Span::Image {
                    xml_range,
                    sha256: self.assets[&part].0.sha256.clone(),
                    part,
                })
            }
        }
    }
    fn graphic(&mut self, n: &Node, out: &mut Vec<Span>) {
        if n.is(Ns::A, "blip") || n.is(Ns::V, "imagedata") {
            self.image(n, out);
            if !n.children.is_empty() {
                self.mark(
                    n,
                    "image_effects",
                    "image has additional effects or formats",
                    out,
                )
            }
            return;
        }
        if n.is(Ns::W, "txbxContent") {
            self.mark(
                n,
                "textbox_layout",
                "text box source layout requires review",
                out,
            );
            for c in &n.children {
                self.inline(c, out);
                Self::text(n, "\n", out)
            }
            return;
        }
        if !matches!(
            (n.ns, n.tag.as_str()),
            (Ns::W, "drawing" | "pict")
                | (
                    Ns::Wp,
                    "inline" | "extent" | "docPr" | "cNvGraphicFramePr" | "effectExtent"
                )
                | (
                    Ns::Pic,
                    "pic" | "nvPicPr" | "cNvPr" | "cNvPicPr" | "blipFill" | "spPr"
                )
                | (
                    Ns::A,
                    "graphic"
                        | "graphicData"
                        | "graphicFrameLocks"
                        | "picLocks"
                        | "stretch"
                        | "fillRect"
                        | "xfrm"
                        | "off"
                        | "ext"
                        | "prstGeom"
                        | "avLst"
                )
                | (Ns::V, "shape" | "group")
        ) {
            self.mark(
                n,
                "drawing_layout",
                format!("drawing component requires review: {}", n.tag),
                out,
            );
        } else if (n.is(Ns::A, "xfrm") && !n.attrs.is_empty())
            || (n.is(Ns::A, "prstGeom") && n.attr(Ns::None, "prst") != Some("rect"))
            || n.is(Ns::V, "shape")
            || n.is(Ns::V, "group")
        {
            self.mark(
                n,
                "drawing_transform",
                "original drawing geometry may affect its meaning",
                out,
            )
        }
        for c in &n.children {
            self.graphic(c, out)
        }
    }
    fn inline(&mut self, n: &Node, out: &mut Vec<Span>) {
        match (n.ns, n.tag.as_str()) {
            (Ns::W, "t") if n.children.is_empty() => Self::text(n, &n.text, out),
            (Ns::W, "tab") => Self::text(n, "    ", out),
            (Ns::W, "br" | "cr") => Self::text(n, "\n", out),
            (Ns::W, "noBreakHyphen") => Self::text(n, "‑", out),
            (Ns::W, "softHyphen") => Self::text(n, "\u{ad}", out),
            (Ns::W, "r") => {
                let p = n.child(Ns::W, "rPr");
                if p.is_some_and(|p| {
                    p.children.iter().any(|c| {
                        c.ns == Ns::W
                            && matches!(c.tag.as_str(), "vanish" | "webHidden")
                            && !matches!(c.attr(Ns::W, "val"), Some("0" | "false" | "off"))
                    })
                }) {
                    return;
                }
                if p.is_some_and(|p| !p.children.is_empty()) {
                    self.mark(
                        n,
                        "run_properties",
                        "explicit Word run styling needs source review",
                        out,
                    )
                }
                for c in &n.children {
                    if !c.is(Ns::W, "rPr") {
                        self.inline(c, out)
                    }
                }
            }
            (Ns::W, "p" | "ins" | "moveTo" | "customXml" | "sdtContent") => {
                for c in &n.children {
                    self.inline(c, out)
                }
            }
            (Ns::W, "hyperlink") => {
                self.mark(
                    n,
                    "hyperlink",
                    "only visible link text extracted; target not followed",
                    out,
                );
                for c in &n.children {
                    self.inline(c, out)
                }
            }
            (Ns::W, "sdt") => {
                if let Some(c) = n.child(Ns::W, "sdtContent") {
                    self.inline(c, out)
                } else {
                    self.mark(n, "content_control", "missing content control body", out)
                }
            }
            (
                Ns::W,
                "del" | "moveFrom" | "bookmarkStart" | "bookmarkEnd" | "proofErr" | "customXmlPr",
            ) => (),
            (Ns::W, "pPr") => {
                if !n.children.is_empty() {
                    self.mark(
                        n,
                        "paragraph_properties",
                        "numbering, style or paragraph layout needs source review",
                        out,
                    )
                }
            }
            (Ns::W, "drawing" | "pict") => {
                let start = out.len();
                self.graphic(n, out);
                if out.len() == start {
                    self.mark(n, "empty_drawing", "no represented drawing payload", out)
                }
            }
            (Ns::W, "object") => self.object(n, out),
            (Ns::M, "oMath" | "oMathPara") => match omml::render(n) {
                Ok(v) => out.push(Span::Equation {
                    xml_range: n.range,
                    source: "omml",
                    latex: v.trim().to_owned(),
                    original_part: None,
                    preview_parts: Vec::new(),
                }),
                Err(e) => self.mark(n, "omml_not_converted", e, out),
            },
            _ => self.mark(
                n,
                "unsupported_inline",
                format!("unconverted inline element: {}", n.tag),
                out,
            ),
        }
    }
    fn block(&mut self, n: &Node, out: &mut Vec<Block>) {
        match (n.ns, n.tag.as_str()) {
            (Ns::W, "p") | (Ns::M, "oMath" | "oMathPara") => {
                let mut spans = Vec::new();
                self.inline(n, &mut spans);
                out.push(Block::Paragraph {
                    xml_range: n.range,
                    spans,
                })
            }
            (Ns::W, "tbl") => {
                let mut rows = Vec::new();
                for row in &n.children {
                    if row.is(Ns::W, "tblPr") {
                        if row
                            .children
                            .iter()
                            .any(|p| !p.is(Ns::W, "tblW") && !p.is(Ns::W, "tblLook"))
                        {
                            out.push(Block::Review {
                                index: self.review(
                                    row,
                                    "table_properties",
                                    "table layout needs review",
                                ),
                            })
                        }
                        continue;
                    }
                    if row.is(Ns::W, "tblGrid") {
                        continue;
                    }
                    if !row.is(Ns::W, "tr") {
                        out.push(Block::Review {
                            index: self.review(
                                row,
                                "table_structure",
                                "unconverted table component",
                            ),
                        });
                        continue;
                    }
                    let mut cells = Vec::new();
                    let mut width = 0;
                    for cell in &row.children {
                        if !cell.is(Ns::W, "tc") {
                            out.push(Block::Review {
                                index: self.review(
                                    cell,
                                    "table_row_structure",
                                    "unconverted row component",
                                ),
                            });
                            continue;
                        }
                        let p = cell.child(Ns::W, "tcPr");
                        let cs = p
                            .and_then(|p| p.child(Ns::W, "gridSpan"))
                            .map(|p| {
                                p.attr(Ns::W, "val")
                                    .and_then(|s| s.parse::<usize>().ok())
                                    .filter(|x| (1..=256).contains(x))
                            })
                            .unwrap_or(Some(1));
                        let vm = p
                            .and_then(|p| p.child(Ns::W, "vMerge"))
                            .map(|v| v.attr(Ns::W, "val").unwrap_or("continue").to_owned());
                        let mut blocks = Vec::new();
                        if cs.is_none()
                            || vm.is_some()
                            || p.is_some_and(|p| {
                                p.children.iter().any(|c| {
                                    c.ns != Ns::W
                                        || !matches!(c.tag.as_str(), "tcW" | "gridSpan" | "vMerge")
                                })
                            })
                        {
                            blocks.push(Block::Review {
                                index: self.review(
                                    cell,
                                    "cell_layout",
                                    "cell merge or formatting needs source review",
                                ),
                            })
                        }
                        let colspan = cs.unwrap_or(1);
                        width += colspan;
                        if width > 256 {
                            out.push(Block::Review {
                                index: self.review(n, "table_width", "table exceeds preview width"),
                            });
                            return;
                        }
                        for c in &cell.children {
                            if !c.is(Ns::W, "tcPr") {
                                self.block(c, &mut blocks)
                            }
                        }
                        cells.push(Cell {
                            xml_range: cell.range,
                            colspan,
                            vmerge: vm,
                            blocks,
                        });
                    }
                    rows.push(cells)
                }
                out.push(Block::Table {
                    xml_range: n.range,
                    rows,
                })
            }
            (Ns::W, "sdtContent" | "customXml" | "ins" | "moveTo") => {
                for c in &n.children {
                    self.block(c, out)
                }
            }
            (Ns::W, "sdt") => {
                if let Some(c) = n.child(Ns::W, "sdtContent") {
                    self.block(c, out)
                } else {
                    out.push(Block::Review {
                        index: self.review(n, "content_control", "unconverted content control"),
                    })
                }
            }
            (Ns::W, "del" | "moveFrom" | "bookmarkStart" | "bookmarkEnd" | "customXmlPr") => (),
            (Ns::W, "sectPr") => {
                if n.children.iter().any(|c| {
                    !matches!(
                        (c.ns, c.tag.as_str()),
                        (Ns::W, "pgSz" | "pgMar" | "cols" | "docGrid")
                    )
                }) {
                    out.push(Block::Review {
                        index: self.review(
                            n,
                            "section_content",
                            "section references or special layout needs source review",
                        ),
                    })
                }
            }
            _ => out.push(Block::Review {
                index: self.review(
                    n,
                    "unsupported_block",
                    format!("unconverted block: {}", n.tag),
                ),
            }),
        }
    }
}

fn literal(s: &str, table: bool) -> String {
    if !table {
        return s.to_owned();
    }
    let mut v = String::new();
    for c in s.chars() {
        match c {
            '\\' => v.push_str(r"\textbackslash{}"),
            '{' | '}' | '&' | '%' | '#' | '_' => {
                v.push('\\');
                v.push(c)
            }
            '$' => v.push_str(r"\textdollar{}"),
            '^' => v.push_str(r"\textasciicircum{}"),
            '~' => v.push_str(r"\textasciitilde{}"),
            _ => v.push(c),
        }
    }
    v
}
fn marker(i: usize) -> String {
    format!("[Word source review {}]", i + 1)
}
fn display(b: &Block, in_table: bool, path: &impl Fn(&str, &str) -> String) -> String {
    match b {
        Block::Review { index } => marker(*index),
        Block::Paragraph { spans, .. } => spans
            .iter()
            .map(|s| match s {
                Span::Text { text, .. } => literal(text, in_table),
                Span::Review { index, .. } => marker(*index),
                Span::Equation { latex, .. } => format!(" \u{24}{latex}\u{24} "),
                Span::Image { part, sha256, .. } => format!("\n![]({})\n", path(part, sha256)),
            })
            .collect::<String>()
            .trim()
            .to_owned(),
        Block::Table { rows, .. } => {
            let width = rows
                .iter()
                .map(|r| r.iter().map(|c| c.colspan).sum())
                .max()
                .unwrap_or(0usize);
            if width == 0 {
                return String::new();
            }
            let mut lines = vec![
                format!(r"\begin{{tabular}}{{|{}}}", "c|".repeat(width)),
                r"\hline".into(),
            ];
            for row in rows {
                let mut cells = Vec::new();
                let mut used = 0;
                for c in row {
                    used += c.colspan;
                    let mut v = c
                        .blocks
                        .iter()
                        .map(|b| display(b, true, path))
                        .collect::<Vec<_>>()
                        .join(" ");
                    if v.is_empty() {
                        v.push(' ')
                    }
                    if c.colspan > 1 {
                        v = format!(r"\multicolumn{{{}}}{{|c|}}{{{v}}}", c.colspan)
                    }
                    cells.push(v)
                }
                for _ in used..width {
                    cells.push(" ".into())
                }
                lines.push(format!(r"{} \\", cells.join(" & ")));
                lines.push(r"\hline".into());
            }
            lines.push(r"\end{tabular}".into());
            lines.join("\n")
        }
    }
}

/// Project only confirmed image spans to caller-owned Markdown destinations.
/// Literal text resembling a reference, OLE and equation previews are never
/// substituted. Caller must supply a verified local asset URL, not source text.
pub fn project_images(extraction: &WordExtraction, path: impl Fn(&str, &str) -> String) -> String {
    extraction
        .blocks
        .iter()
        .map(|b| display(b, false, &path))
        .filter(|v| !v.is_empty())
        .collect::<Vec<_>>()
        .join("\n\n")
}
// A paragraph with no explicit pPr can still inherit a visible list number
// or a hidden-run property from the default Word style. Do not certify a
// plain-text projection if that inherited evidence has not been interpreted.
fn default_style_review(pack: &mut Package<'_>) -> bool {
    let path = "word/styles.xml";
    if !pack.names.contains(path) {
        return false;
    }
    fn inspect(root: &Node) -> Option<bool> {
        if !root.is(Ns::W, "styles") {
            return None;
        }
        let risky = |n: &Node| {
            let mut found = false;
            n.descendants(&mut |c| {
                if c.ns == Ns::W
                    && matches!(
                        c.tag.as_str(),
                        "numPr" | "vanish" | "webHidden" | "vertAlign" | "specVanish"
                    )
                {
                    found = true
                }
            });
            found
        };
        if root.child(Ns::W, "docDefaults").is_some_and(risky) {
            return Some(true);
        }
        let styles = root
            .children
            .iter()
            .filter(|x| x.is(Ns::W, "style"))
            .collect::<Vec<_>>();
        for kind in ["paragraph", "character"] {
            let mut defaults = styles.iter().copied().filter(|p| {
                p.attr(Ns::W, "type") == Some(kind)
                    && matches!(p.attr(Ns::W, "default"), Some("1" | "true" | "on"))
            });
            let mut current = defaults.next();
            if defaults.next().is_some() {
                return None;
            }
            let mut visited = BTreeSet::new();
            while let Some(style) = current {
                if risky(style) {
                    return Some(true);
                }
                let id = style.attr(Ns::W, "styleId")?;
                if !visited.insert(id) || visited.len() > 32 {
                    return None;
                }
                current = match style.child(Ns::W, "basedOn") {
                    None => None,
                    Some(b) => {
                        let parent = b.attr(Ns::W, "val")?;
                        let mut candidates = styles
                            .iter()
                            .copied()
                            .filter(|s| s.attr(Ns::W, "styleId") == Some(parent));
                        let p = candidates.next()?;
                        if candidates.next().is_some() {
                            return None;
                        }
                        Some(p)
                    }
                };
            }
        }
        Some(false)
    }
    pack.read(path, 4 * MIB)
        .ok()
        .and_then(|b| xml::parse(std::str::from_utf8(&b).ok()?).ok())
        .and_then(|root| inspect(&root))
        .unwrap_or(true)
}

/// Never writes original media, renders OLE, starts Word, or invokes a model.
pub fn extract_docx(bytes: &[u8]) -> Result<WordExtraction, String> {
    let mut p = Package::open(bytes)?;
    let xml = String::from_utf8(p.read("word/document.xml", 4 * MIB)?)
        .map_err(|_| "unsupported document XML encoding")?;
    let root = xml::parse(&xml)?;
    if !root.is(Ns::W, "document")
        || root.children.iter().filter(|n| n.is(Ns::W, "body")).count() != 1
    {
        return Err("invalid Word document body".into());
    }
    let body = root.child(Ns::W, "body").unwrap();
    let rels = rels(&mut p)?;
    let referenced = rels
        .values()
        .filter(|r| matches!(r.kind.as_str(), "image" | "oleObject"))
        .filter_map(|r| r.part.clone())
        .collect::<BTreeSet<_>>();
    let mut s = State {
        assets: BTreeMap::new(),
        rels,
        reviews: Vec::new(),
    };
    let mut total = 0;
    for path in p.names.clone() {
        if path.ends_with('/')
            || !(path.starts_with("word/media/")
                || path.starts_with("word/embeddings/")
                || referenced.contains(&path))
        {
            continue;
        }
        let b = p.read(&path, 16 * MIB - total)?;
        total += b.len();
        let decoded = if s
            .rels
            .values()
            .any(|r| r.kind == "oleObject" && r.part.as_deref() == Some(&path))
        {
            Some(mtef::equation(&b))
        } else {
            None
        };
        s.assets.insert(
            path.clone(),
            (
                OriginalAsset {
                    part: path,
                    sha256: format!("{:x}", Sha256::digest(&b)),
                    bytes: b.len(),
                    data_base64: STANDARD.encode(b),
                },
                decoded,
            ),
        );
    }
    let mut blocks = Vec::new();
    if default_style_review(&mut p) {
        blocks.push(Block::Review{index:s.review(body,"default_style_evidence","default style may change numbering, visibility or mathematical baseline; inspect original package")});
    }
    for c in &root.children {
        if !c.is(Ns::W, "body") {
            blocks.push(Block::Review {
                index: s.review(
                    c,
                    "non_body_markup",
                    "document-level content requires review",
                ),
            })
        }
    }
    // A tiny ZIP can reuse a single long equation at thousands of positions.
    // Bound that amplification before cloning previews into their ordered spans.
    let mut formula_bytes = 0usize;
    body.descendants(&mut |n| {
        if n.is(Ns::O, "OLEObject") {
            if let Some(p) = s.asset_part(n.attr(Ns::R, "id"), "oleObject") {
                if let Some(Ok(eq)) = &s.assets[p].1 {
                    formula_bytes = formula_bytes.saturating_add(eq.len());
                }
            }
        }
    });
    if formula_bytes > 4 * MIB {
        return Err("aggregate Word equation limit".into());
    }
    for c in &body.children {
        s.block(c, &mut blocks)
    }
    let mut markdown = String::new();
    for b in &blocks {
        let v = display(b, false, &|_, hash| format!("word-asset:{hash}"));
        if v.is_empty() {
            continue;
        }
        if !markdown.is_empty() {
            markdown.push_str("\n\n")
        }
        markdown.push_str(&v);
        if markdown.len() > 8 * MIB {
            return Err("Word preview exceeds output budget".into());
        }
    }
    Ok(WordExtraction {
        status: if s.reviews.is_empty() {
            "ok"
        } else {
            "review_required"
        },
        source_sha256: format!("{:x}", Sha256::digest(bytes)),
        document_xml: xml,
        markdown,
        blocks,
        assets: s.assets.into_values().map(|(a, _)| a).collect(),
        reviews: s.reviews,
    })
}
