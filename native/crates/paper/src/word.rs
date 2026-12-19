use super::*;
use base64::Engine as _;
use model::{Block, Document, Inline};
use render::Stage;
use std::{
    collections::{BTreeMap, BTreeSet},
    fs,
    io::{Cursor, Read},
    path::Path,
};
const DOCX_CT: &str = "application/vnd.openxmlformats-officedocument.wordprocessingml.document";
pub fn mime() -> &'static str {
    DOCX_CT
}
fn attr() -> Value {
    json!(["", [], []])
}
fn ast(blocks: Vec<Value>, notice: &str) -> Value {
    json!({"pandoc-api-version":[1,23,1,1],"meta":{"lang":{"t":"MetaString","c":"zh-CN"},"subject":{"t":"MetaString","c":notice}},"blocks":blocks})
}
fn convert(dir: &Path, mut data: Value) -> Result<Vec<u8>> {
    // Pandoc --sandbox intentionally cannot read resource-path files. Supply
    // only approved stage images as data URIs, never disable sandbox or consult a URL.
    fn embed(dir: &Path, node: &mut Value, total: &mut usize) -> Result<()> {
        if node.get("t").is_some_and(|t| t == "Image") {
            let url = node["c"][2][0]
                .as_str()
                .ok_or_else(|| fail("图片未完成预检"))?;
            let name = url
                .strip_prefix("images/")
                .filter(|s| {
                    s.bytes()
                        .all(|b| b.is_ascii_hexdigit() || b.is_ascii_lowercase() || b == b'.')
                })
                .ok_or_else(|| fail("图片未完成预检"))?;
            let mime = if name.ends_with(".png") {
                "image/png"
            } else if name.ends_with(".jpg") {
                "image/jpeg"
            } else {
                return Err(fail("图片格式无效"));
            };
            let bytes = mathbank_core::files::read(&dir.join("images").join(name), 12 << 20)?;
            *total += bytes.len();
            if *total > 48 << 20 {
                return Err(fail("Word 图像总量超出上限"));
            }
            node["c"][2][0] = format!(
                "data:{mime};base64,{}",
                base64::engine::general_purpose::STANDARD.encode(bytes)
            )
            .into();
            return Ok(());
        }
        match node {
            Value::Array(a) => {
                for child in a {
                    embed(dir, child, total)?;
                }
            }
            Value::Object(o) => {
                for child in o.values_mut() {
                    embed(dir, child, total)?;
                }
            }
            _ => (),
        }
        Ok(())
    }
    embed(dir, &mut data, &mut 0)?;
    fs::write(dir.join("document.json"), data.to_string())?;
    engine::run(
        dir,
        "pandoc",
        &[
            "--from=json",
            "--to=docx",
            "--sandbox",
            "--resource-path=.",
            "-o",
            "document.docx",
            "document.json",
        ],
        WORD_CONVERSION,
    )?;
    Ok(mathbank_core::files::read(
        &dir.join("document.docx"),
        48 << 20,
    )?)
}
fn docxml(bytes: &[u8]) -> Result<String> {
    let mut zip = zip::ZipArchive::new(Cursor::new(bytes))?;
    let file = zip.by_name("word/document.xml")?;
    if file.size() > 20 << 20 {
        return Err(fail("Word 正文过长"));
    }
    let mut s = String::new();
    file.take(20 << 20).read_to_string(&mut s)?;
    Ok(s)
}
fn normalize(m: &str) -> String {
    // Pandoc natively supports \ang and \overparen, but not the package-only
    // diagonal fraction; superscript + slash + subscript retains its shape.
    fn group(s: &str) -> Option<(&str, &str)> {
        let s = s.trim_start().strip_prefix('{')?;
        let mut d = 1;
        let mut esc = false;
        for (i, c) in s.char_indices() {
            if esc {
                esc = false;
                continue;
            }
            match c {
                '\\' => esc = true,
                '{' => d += 1,
                '}' => {
                    d -= 1;
                    if d == 0 {
                        return Some((&s[..i], &s[i + 1..]));
                    }
                }
                _ => (),
            }
        }
        None
    }
    let mut s = m;
    let mut out = String::new();
    while let Some((pre, tail)) = s.split_once(r"\sfrac") {
        out += pre;
        if let Some(((a, _), (b, end))) = group(tail).and_then(|a| Some((a, group(a.1)?))) {
            out += &format!(r"{{}}^{{{}}}\!/\!_{{{}}}", normalize(a), normalize(b));
            s = end;
        } else {
            out += r"\sfrac";
            s = tail;
        }
    }
    out += s;
    out.replace(r"\overarc[1]", r"\overparen")
        .replace(r"\overarc", r"\overparen")
        .replace(r"\celsius", r"{}^\circ\mathrm{C}")
        .replace(r"\permil", r"\text{‰}")
        .replace(r"\perthousand", r"\text{‰}")
}
fn math_inline(m: &str, display: bool) -> Value {
    json!({"t":"Math","c":[{"t":if display{"DisplayMath"}else{"InlineMath"}},normalize(m)]})
}
fn para(v: Vec<Value>) -> Value {
    json!({"t":"Para","c":v})
}
fn raw(xml: &str) -> Value {
    json!({"t":"RawBlock","c":["openxml",xml]})
}
fn picture(path: &str, width: f64, height: f64) -> Value {
    json!({"t":"Image","c":[["",[],[["width",format!("{:.4}cm",width)],["height",format!("{:.4}cm",height)]]],[],[path,""]]})
}
struct Builder<'a> {
    dir: &'a Path,
    native: BTreeSet<String>,
    images: BTreeMap<String, (String, f64, f64)>,
    ratio: BTreeMap<String, f64>,
    n: usize,
    f: usize,
    pictures: usize,
}
impl Builder<'_> {
    fn run(&mut self, inline: &Inline, cell: bool, columns: usize) -> Result<Vec<Value>> {
        let mut values = vec![];
        match inline {
            Inline::Text(s) => {
                for (i, line) in s.lines().enumerate() {
                    if i > 0 {
                        values.push(json!({"t":"LineBreak"}));
                    }
                    for (k, part) in line.split(' ').enumerate() {
                        if k > 0 {
                            values.push(json!({"t":"Space"}));
                        }
                        if !part.is_empty() {
                            values.push(json!({"t":"Str","c":part}));
                        }
                    }
                }
            }
            Inline::Math(m, display) if self.native.contains(m) => {
                self.n += 1;
                values.push(math_inline(m, *display));
            }
            Inline::Math(s, _) | Inline::Tikz(s) => {
                let eq = matches!(inline, Inline::Math(..));
                if eq {
                    self.f += 1;
                }
                if !self.images.contains_key(s) {
                    if self.images.len() >= 64 {
                        return Err(fail("需要的回退图片过多"));
                    }
                    self.images
                        .insert(s.clone(), engine::raster(self.dir, s, eq)?);
                }
                let (p, w, h) = &self.images[s];
                let scale = (if cell { 14. / columns as f64 } else { 15. } / w)
                    .min(6. / h)
                    .min(1.);
                self.pictures += 1;
                values.push(picture(p, w * scale, h * scale));
            }
            Inline::Image(key) => {
                let (width, path) = key.split_once('|').ok_or_else(|| fail("图片未完成预检"))?;
                let ar = self.ratio.get(path).ok_or_else(|| fail("图片未完成预检"))?;
                let w = width
                    .parse::<f64>()
                    .unwrap_or(6.)
                    .min(if cell { 14. / columns as f64 } else { 15. })
                    .min(6. * ar);
                self.pictures += 1;
                values.push(picture(path, w, w / ar));
            }
        }
        Ok(values)
    }
    fn items(&mut self, items: &[Inline], cell: bool, n: usize) -> Result<Vec<Value>> {
        let mut out = vec![];
        for i in items {
            out.extend(self.run(i, cell, n)?);
        }
        Ok(out)
    }
}
/// Word will paginate a chain of empty space-only paragraphs onto a wholly
/// blank page. Link bounded runs with the preceding actual content (and its
/// question label). Long explicitly requested spaces may still span pages.
pub(super) fn anchored_space(xml: &str) -> String {
    let re = regex::Regex::new(r"(?s)<w:p(?:\s[^>]*)?>.*?</w:p>").unwrap();
    let spans: Vec<_> = re.find_iter(xml).collect();
    let mut out = String::with_capacity(xml.len());
    let blank = |s: &str| s.contains("w:val=\"P9Blank\"");
    let mut cursor = 0;
    let mut consecutive = 0;
    for (idx, m) in spans.iter().enumerate() {
        let s = m.as_str();
        out.push_str(&xml[cursor..m.start()]);
        let mut s = s
            .replace(r#"<w:pStyle w:val="P9Blank"/>"#, "")
            .replace(r#"<w:pStyle w:val="P9Blank" />"#, "");
        let num = s.contains("w:val=\"P9Number\"");
        if num {
            s = s
                .replace(r#"<w:pStyle w:val="P9Number" />"#, "")
                .replace(r#"<w:pStyle w:val="P9Number"/>"#, "");
        }
        let b = blank(m.as_str());
        if !b {
            consecutive = 0;
        } else {
            consecutive += 1;
        }
        if num || spans.get(idx + 1).is_some_and(|n| blank(n.as_str())) && consecutive < 19 {
            if s.contains("<w:pPr>") {
                s = s.replacen("<w:pPr>", "<w:pPr><w:keepNext/>", 1);
            } else if let Some(end) = s.find('>') {
                s.insert_str(end + 1, "<w:pPr><w:keepNext/></w:pPr>");
            }
        } else if consecutive >= 19 {
            consecutive = 0;
        }
        out.push_str(&s);
        cursor = m.end();
    }
    out.push_str(&xml[cursor..]);
    out
}
pub fn document(
    stage: &Stage<'_>,
    doc: &Document,
    notice: &str,
    raster: bool,
) -> Result<(Vec<u8>, usize, usize)> {
    let mut formulas = BTreeSet::new();
    for block in &doc.blocks {
        let mut take = |v: &[Inline]| {
            for i in v {
                if let Inline::Math(m, _) = i {
                    formulas.insert(m.clone());
                }
            }
        };
        match block {
            Block::Para(v) | Block::Figure(_, v) => take(v),
            Block::Table(rows) => rows.iter().flatten().for_each(|v| take(v)),
            _ => (),
        }
    }
    if formulas.len() > 2000 {
        return Err(fail("不同公式数量超出上限"));
    }
    let mut native = BTreeSet::new();
    if !formulas.is_empty() && !raster {
        // A real Pandoc probe, not success status: unsupported formulas otherwise
        // produce silent italic TeX. Map paragraphs back to their exact input.
        let data = ast(
            formulas
                .iter()
                .map(|m| para(vec![math_inline(m, false)]))
                .collect(),
            "",
        );
        let xml = docxml(&convert(stage.dir, data)?)?;
        let mut reader = quick_xml::Reader::from_str(&xml);
        let mut p = None;
        let mut count = 0;
        loop {
            use quick_xml::events::Event;
            match reader
                .read_event()
                .map_err(|_| fail("Pandoc 公式 XML 无效"))?
            {
                Event::Start(t) if t.name().as_ref() == b"w:p" => p = Some(false),
                Event::Start(t) if t.name().as_ref() == b"m:oMath" => p = Some(true),
                Event::End(t) if t.name().as_ref() == b"w:p" => {
                    if p == Some(true) {
                        if let Some(m) = formulas.iter().nth(count) {
                            native.insert(m.clone());
                        }
                    }
                    p = None;
                    count += 1;
                }
                Event::Eof => break,
                _ => (),
            }
        }
        if count != formulas.len() {
            return Err(fail("Pandoc 公式段落与原稿不匹配"));
        }
    }
    let mut b = Builder {
        dir: stage.dir,
        native,
        images: BTreeMap::new(),
        ratio: stage
            .media
            .values()
            .map(|m| (m.path.clone(), m.width as f64 / f64::from(m.height)))
            .collect(),
        n: 0,
        f: 0,
        pictures: 0,
    };
    let mut blocks = vec![];
    let mut number = false;
    for block in &doc.blocks {
        blocks.push(match block{
            Block::Question(_)=>{number=true;continue;},
            Block::Title(s)|Block::Heading(s)=>json!({"t":"Header","c":[if matches!(block,Block::Title(_)){1}else{2},attr(),[{"t":"Str","c":s}]]}),
            Block::Para(items)=>{let p=para(b.items(items,false,1)?);if std::mem::take(&mut number){json!({"t":"Div","c":[["",[],[["custom-style","P9Number"]]],[p]]})}else{p}},
            Block::Figure(a,v)=>json!({"t":"Div","c":[["",[],[["custom-style",format!("P9Figure{a}")]]],[para(b.items(v,false,1)?)]]}),
            Block::Space(cm)=>{let mut rest=*cm;while rest>0.001{let h=rest.min(0.57785);blocks.push(raw(&format!(r#"<w:p><w:pPr><w:pStyle w:val="P9Blank"/><w:spacing w:line="{}" w:lineRule="exact" w:before="0" w:after="0"/></w:pPr><w:r><w:t> </w:t></w:r></w:p>"#,(h*1440./2.54).round() as usize)));rest-=h;}continue;},
            Block::Table(rows)=>{let n=rows[0].len();let mut out=vec![];for row in rows{let mut cells=vec![];
                for items in row{cells.push(json!([attr(),{"t":"AlignDefault"},1,1,[{"t":"Plain","c":b.items(items,true,n)?}]]));}
                out.push(json!([attr(),cells]));}
                json!({"t":"Table","c":[attr(),[null,[]],(0..n).map(|_|json!([{"t":"AlignDefault"},{"t":"ColWidthDefault"}])).collect::<Vec<_>>(),[attr(),[]],[[attr(),0,[],out]],[attr(),[]]]})}
        });
    }
    if raster {
        return Ok((
            super::portable_word::build(stage.dir, &blocks, notice)?,
            b.n,
            b.f,
        ));
    }
    let bytes = convert(stage.dir, ast(blocks, notice))?;
    let xml = docxml(&bytes)?;
    if xml.matches("<m:oMath>").count() != b.n {
        return Err(fail("导出后的原生公式数与原稿不一致"));
    }
    if xml.matches("<w:drawing>").count() != b.pictures {
        return Err(fail("Word 图片未嵌入"));
    }
    let mut old = zip::ZipArchive::new(Cursor::new(&bytes))?;
    let mut members = BTreeMap::new();
    let size = regex::Regex::new(r"<w:pgSz\b[^>]*/>").unwrap();
    let margin = regex::Regex::new(r"<w:pgMar\b[^>]*/>").unwrap();
    let fonts = regex::Regex::new(r#"\sw:eastAsia(?:Theme)?="[^"]*""#).unwrap();
    let page = r#"<w:pgSz w:w="11906" w:h="16838"/><w:pgMar w:top="1134" w:bottom="1134" w:left="1134" w:right="1134" w:header="500" w:footer="500" w:gutter="0"/>"#;
    for i in 0..old.len() {
        let mut f = old.by_index(i)?;
        if f.size() > 48 << 20 {
            return Err(fail("Word 部件过大"));
        }
        let mut data = vec![];
        f.read_to_end(&mut data)?;
        match f.name() {
            "word/document.xml" => {
                let borders = r#"<w:tblBorders><w:top w:val="single" w:sz="8" w:color="555555"/><w:bottom w:val="single" w:sz="8" w:color="555555"/><w:insideH w:val="single" w:sz="4" w:color="BBBBBB"/></w:tblBorders>"#;
                let mut xml = xml
                    .replace(
                        r#"<w:tblW w:type="auto" w:w="0" />"#,
                        &format!(r#"<w:tblW w:type="pct" w:w="5000" />{borders}"#),
                    )
                    .replace(
                        r#"<w:pStyle w:val="Heading1" />"#,
                        r#"<w:pStyle w:val="P9Title" /><w:jc w:val="center"/>"#,
                    )
                    .replace(
                        r#"<w:pStyle w:val="Heading2" />"#,
                        r#"<w:pStyle w:val="P9Section" />"#,
                    );
                for a in ["left", "center", "right"] {
                    xml = xml.replace(
                        &format!(r#"<w:pStyle w:val="P9Figure{a}" />"#),
                        &format!(r#"<w:jc w:val="{a}"/>"#),
                    );
                }
                let xml = anchored_space(&xml);
                let x = size.replace_all(&xml, "");
                let x = margin.replace_all(&x, "");
                if !x.contains("</w:sectPr>") {
                    return Err(fail("Word 页面设置不完整"));
                }
                data = x
                    .replacen("</w:sectPr>", &format!("{page}</w:sectPr>"), 1)
                    .into_bytes();
            }
            "docProps/core.xml" => {
                let xml = String::from_utf8(data).map_err(|_| fail("Word 资料来源无效"))?;
                let note = notice
                    .replace('&', "&amp;")
                    .replace('<', "&lt;")
                    .replace('>', "&gt;");
                data = xml
                    .replace(
                        "</cp:coreProperties>",
                        &format!("<dc:description>{note}</dc:description></cp:coreProperties>"),
                    )
                    .into_bytes();
            }
            "word/styles.xml" => {
                let s = String::from_utf8(data).map_err(|_| fail("Word 样式无效"))?;
                // Explicit East Asian font for Word; remove the conflicting theme alias.
                data = fonts
                    .replace_all(&s, "")
                    .replace("<w:rFonts ", r#"<w:rFonts w:eastAsia="宋体" "#)
                    .replace("</w:styles>",r#"<w:style w:type="paragraph" w:styleId="P9Title"><w:name w:val="MathBank Title"/><w:basedOn w:val="Normal"/><w:pPr><w:keepNext/><w:spacing w:before="100" w:after="130"/></w:pPr><w:rPr><w:rFonts w:eastAsia="黑体" w:ascii="Times New Roman"/><w:b/><w:color w:val="000000"/><w:sz w:val="36"/></w:rPr></w:style><w:style w:type="paragraph" w:styleId="P9Section"><w:name w:val="MathBank Section"/><w:basedOn w:val="Normal"/><w:pPr><w:keepNext/><w:spacing w:before="100" w:after="60"/></w:pPr><w:rPr><w:rFonts w:eastAsia="黑体" w:ascii="Times New Roman"/><w:b/><w:color w:val="000000"/><w:sz w:val="23"/></w:rPr></w:style></w:styles>"#)
                    .into_bytes();
            }
            _ => (),
        }
        members.insert(f.name().to_string(), data);
    }
    Ok((pack(members)?, b.n, b.f))
}
