//! Explicit Word compatibility export. No Pandoc needed, no fake OMML:
//! paragraphs/tables stay editable; only validated formula/diagram PNGs rasterize.
use super::*;
use std::path::Path;

const W: &str = "http://schemas.openxmlformats.org/wordprocessingml/2006/main";
const R: &str = "http://schemas.openxmlformats.org/officeDocument/2006/relationships";
const RELS: &str = "http://schemas.openxmlformats.org/package/2006/relationships";
const XML: &str = r#"<?xml version="1.0" encoding="UTF-8" standalone="yes"?>"#;
fn escaped(s: &str) -> String {
    let mut out = String::new();
    for c in s.chars() {
        match c {
            '&' => out.push_str("&amp;"),
            '<' => out.push_str("&lt;"),
            '>' => out.push_str("&gt;"),
            '"' => out.push_str("&quot;"),
            c if !c.is_control() && c != '\u{fffe}' && c != '\u{ffff}'
                || matches!(c, '\n' | '\r' | '\t') =>
            {
                out.push(c)
            }
            _ => (),
        }
    }
    out
}
fn run(s: &str) -> String {
    format!(
        r#"<w:r><w:t xml:space="preserve">{}</w:t></w:r>"#,
        escaped(s)
    )
}
struct Package<'a> {
    dir: &'a Path,
    media: BTreeMap<String, (usize, String, Vec<u8>)>,
    drawings: usize,
    bytes: usize,
}
impl Package<'_> {
    fn image(&mut self, v: &Value) -> Result<String> {
        let img = v["c"][2][0]
            .as_str()
            .ok_or_else(|| fail("图片未完成预检"))?;
        let basename = img
            .strip_prefix("images/")
            .filter(|s| {
                s.bytes()
                    .all(|b| b.is_ascii_digit() || b.is_ascii_lowercase() || b == b'.')
            })
            .ok_or_else(|| fail("图片未完成预检"))?;
        if !self.media.contains_key(basename) {
            let ext = basename
                .rsplit_once('.')
                .map(|x| x.1)
                .filter(|x| matches!(*x, "png" | "jpg"))
                .ok_or_else(|| fail("图片格式无效"))?;
            let data = files::read(&self.dir.join("images").join(basename), 12 << 20)?;
            self.bytes += data.len();
            if self.bytes > 48 << 20 {
                return Err(fail("Word 图像总量超出上限"));
            }
            let index = self.media.len() + 1;
            self.media.insert(
                basename.into(),
                (index, format!("media/image{index}.{ext}"), data),
            );
        }
        let dimensions = |label: &str| -> Option<u32> {
            let a = v["c"][0][2].as_array()?.iter().find(|a| a[0] == label)?;
            let cm: f64 = a[1].as_str()?.strip_suffix("cm")?.parse().ok()?;
            if !cm.is_finite() || cm <= 0. || cm > 20. {
                return None;
            }
            Some((cm * 360_000.).round() as u32)
        };
        let w = dimensions("width").ok_or_else(|| fail("图片尺寸无效"))?;
        let h = dimensions("height").ok_or_else(|| fail("图片尺寸无效"))?;
        let n = self.media[basename].0;
        self.drawings += 1;
        let id = self.drawings;
        Ok(format!(
            r#"<w:r><w:drawing><wp:inline distT="0" distB="0" distL="0" distR="0"><wp:extent cx="{w}" cy="{h}"/><wp:docPr id="{id}" name="Figure {id}"/><a:graphic><a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/picture"><pic:pic><pic:nvPicPr><pic:cNvPr id="0" name="Figure {id}"/><pic:cNvPicPr/></pic:nvPicPr><pic:blipFill><a:blip r:embed="rIdImage{n}"/><a:stretch><a:fillRect/></a:stretch></pic:blipFill><pic:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="{w}" cy="{h}"/></a:xfrm><a:prstGeom prst="rect"><a:avLst/></a:prstGeom></pic:spPr></pic:pic></a:graphicData></a:graphic></wp:inline></w:drawing></w:r>"#
        ))
    }
    fn runs(&mut self, v: &Value) -> Result<String> {
        let mut out = String::new();
        for inline in v.as_array().ok_or_else(|| fail("Word 内容异常"))? {
            match inline["t"].as_str() {
                Some("Str") => out += &run(inline["c"].as_str().unwrap_or_default()),
                Some("Space") => out += &run(" "),
                Some("LineBreak") => out += r"<w:r><w:br/></w:r>",
                Some("Image") => out += &self.image(inline)?,
                _ => return Err(fail("兼容导出不能将此内容无损写入 Word")),
            }
        }
        Ok(out)
    }
    fn blocks(&mut self, v: &[Value]) -> Result<String> {
        let mut out = String::new();
        for (i, node) in v.iter().enumerate() {
            match node["t"].as_str() {
                Some("RawBlock") => {
                    out += node["c"][1].as_str().ok_or_else(|| fail("Word 留白无效"))?;
                }
                Some("Para" | "Plain") => {
                    let next_blank = v.get(i + 1).is_some_and(|next| {
                        next["t"] == "RawBlock"
                            && next["c"][1]
                                .as_str()
                                .is_some_and(|xml| xml.contains("P9Blank"))
                    });
                    out += "<w:p>";
                    if next_blank {
                        out += "<w:pPr><w:keepNext/></w:pPr>";
                    }
                    out += &self.runs(&node["c"])?;
                    out += "</w:p>";
                }
                Some("Header") => {
                    let (label, align) = if node["c"][0] == 1 {
                        ("P9Title", r#"<w:jc w:val="center"/>"#)
                    } else {
                        ("P9Section", "")
                    };
                    out += &format!(
                        r#"<w:p><w:pPr><w:pStyle w:val="{label}"/>{align}</w:pPr>{}</w:p>"#,
                        self.runs(&node["c"][2])?
                    );
                }
                Some("Div") => {
                    let style = node["c"][0][2][0][1].as_str().unwrap_or("");
                    let prop = match style {
                        "P9Number" => r#"<w:pStyle w:val="P9Number"/>"#,
                        "P9Figureleft" => r#"<w:jc w:val="left"/>"#,
                        "P9Figureright" => r#"<w:jc w:val="right"/>"#,
                        _ => r#"<w:jc w:val="center"/>"#,
                    };
                    let contents = self.runs(&node["c"][1][0]["c"])?;
                    out += &format!("<w:p><w:pPr>{prop}</w:pPr>{contents}</w:p>");
                }
                Some("Table") => {
                    let cols = node["c"][2]
                        .as_array()
                        .map(Vec::len)
                        .filter(|n| *n > 0)
                        .ok_or_else(|| fail("Word 表格列无效"))?;
                    let width = 9640 / cols;
                    out += r#"<w:tbl><w:tblPr><w:tblW w:w="5000" w:type="pct"/><w:tblBorders><w:top w:val="single" w:sz="8"/><w:bottom w:val="single" w:sz="8"/><w:insideH w:val="single" w:sz="4"/></w:tblBorders><w:tblLayout w:type="fixed"/></w:tblPr><w:tblGrid>"#;
                    out += &format!(r#"<w:gridCol w:w="{width}"/>"#).repeat(cols);
                    out += "</w:tblGrid>";
                    for row in node["c"][4][0][3].as_array().into_iter().flatten() {
                        out += r"<w:tr><w:trPr><w:cantSplit/></w:trPr>";
                        for cell in row[1].as_array().into_iter().flatten() {
                            let para = cell[4]
                                .as_array()
                                .ok_or_else(|| fail("Word 表格数据无效"))?;
                            out += &format!(
                                r#"<w:tc><w:tcPr><w:tcW w:w="{width}" w:type="dxa"/></w:tcPr>{}</w:tc>"#,
                                self.blocks(para)?
                            );
                        }
                        out += "</w:tr>";
                    }
                    out += "</w:tbl>";
                }
                _ => return Err(fail("无法写入兼容 Word 内容")),
            }
        }
        Ok(out)
    }
}
pub fn build(dir: &Path, blocks: &[Value], notice: &str) -> Result<Vec<u8>> {
    let mut p = Package {
        dir,
        media: BTreeMap::new(),
        drawings: 0,
        bytes: 0,
    };
    let body = super::word::anchored_space(&p.blocks(blocks)?);
    let main = format!(
        r#"{XML}<w:document xmlns:w="{W}" xmlns:r="{R}" xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing" xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" xmlns:pic="http://schemas.openxmlformats.org/drawingml/2006/picture"><w:body>{body}<w:sectPr><w:pgSz w:w="11906" w:h="16838"/><w:pgMar w:top="1134" w:bottom="1134" w:left="1134" w:right="1134" w:header="500" w:footer="500" w:gutter="0"/></w:sectPr></w:body></w:document>"#
    );
    let mut files = BTreeMap::new();
    files.insert("word/document.xml".into(), main.into_bytes());
    files.insert("[Content_Types].xml".into(),format!(r#"{XML}<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Default Extension="png" ContentType="image/png"/><Default Extension="jpg" ContentType="image/jpeg"/><Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/><Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/><Override PartName="/docProps/core.xml" ContentType="application/vnd.openxmlformats-package.core-properties+xml"/></Types>"#).into_bytes());
    files.insert("_rels/.rels".into(),format!(r#"{XML}<Relationships xmlns="{RELS}"><Relationship Id="rIdMain" Type="{R}/officeDocument" Target="word/document.xml"/><Relationship Id="rIdCore" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" Target="docProps/core.xml"/></Relationships>"#).into_bytes());
    files.insert("docProps/core.xml".into(),format!(r#"{XML}<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:description>{}</dc:description></cp:coreProperties>"#,escaped(notice)).into_bytes());
    let styles = format!(
        r#"{XML}<w:styles xmlns:w="{W}"><w:docDefaults><w:rPrDefault><w:rPr><w:rFonts w:ascii="Times New Roman" w:hAnsi="Times New Roman" w:eastAsia="宋体"/><w:sz w:val="21"/><w:lang w:val="en-US" w:eastAsia="zh-CN"/></w:rPr></w:rPrDefault><w:pPrDefault><w:pPr><w:spacing w:after="70" w:line="260" w:lineRule="auto"/></w:pPr></w:pPrDefault></w:docDefaults><w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/></w:style><w:style w:type="paragraph" w:styleId="P9Title"><w:name w:val="MathBank Title"/><w:basedOn w:val="Normal"/><w:pPr><w:keepNext/><w:spacing w:before="100" w:after="130"/></w:pPr><w:rPr><w:rFonts w:eastAsia="黑体"/><w:b/><w:sz w:val="36"/></w:rPr></w:style><w:style w:type="paragraph" w:styleId="P9Section"><w:name w:val="MathBank Section"/><w:basedOn w:val="Normal"/><w:pPr><w:keepNext/><w:spacing w:before="100" w:after="60"/></w:pPr><w:rPr><w:rFonts w:eastAsia="黑体"/><w:b/><w:sz w:val="23"/></w:rPr></w:style></w:styles>"#
    );
    files.insert("word/styles.xml".into(), styles.into_bytes());
    let mut rels = format!(
        r#"{XML}<Relationships xmlns="{RELS}"><Relationship Id="rIdStyles" Type="{R}/styles" Target="styles.xml"/>"#
    );
    for (_, (n, path, data)) in p.media {
        rels += &format!(r#"<Relationship Id="rIdImage{n}" Type="{R}/image" Target="{path}"/>"#);
        files.insert(format!("word/{path}"), data);
    }
    rels += "</Relationships>";
    files.insert("word/_rels/document.xml.rels".into(), rels.into_bytes());
    pack(files)
}
