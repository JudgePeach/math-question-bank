use super::*;
use image::{ImageFormat, ImageReader};
use model::{Block, Document, Inline};
use std::{collections::BTreeMap, io::Cursor, path::Path};
pub struct Media {
    pub path: String,
    pub width: u32,
    pub height: u32,
}
pub struct Stage<'a> {
    pub dir: &'a Path,
    pub media: BTreeMap<String, Media>,
    pub bytes: usize,
}
pub(crate) fn visit(blocks: &mut [Block], mut f: impl FnMut(&mut Inline)) {
    for b in blocks {
        match b {
            Block::Para(v) | Block::Figure(_, v) => v.iter_mut().for_each(&mut f),
            Block::Table(rows) => rows.iter_mut().flatten().flatten().for_each(&mut f),
            _ => (),
        }
    }
}
impl Stage<'_> {
    pub fn gather(
        &mut self,
        d: &mut Document,
        load: &mut impl FnMut(&str) -> Result<Vec<u8>>,
    ) -> Result<()> {
        let mut error = None;
        let mut qid = None;
        for block in &mut d.blocks {
            if let Block::Question(id) = block {
                qid = Some(*id);
                continue;
            }
            visit(std::slice::from_mut(block), |item| {
                if error.is_some() {
                    return;
                }
                if let Inline::Image(key) = item {
                    let (width, path) = key.split_once('|').unwrap_or(("6", key));
                    match self.load(path, load) {
                        Ok(img) => *key = format!("{width}|{}", img.path),
                        Err(mut e) => {
                            e.question_id = qid;
                            error = Some(e);
                        }
                    }
                }
            });
        }
        error.map_or(Ok(()), Err)
    }
    fn load(
        &mut self,
        key: &str,
        load: &mut impl FnMut(&str) -> Result<Vec<u8>>,
    ) -> Result<&Media> {
        if !self.media.contains_key(key) {
            if self.media.len() >= 240 {
                return Err(fail("图片数量超出上限"));
            }
            let bytes = load(key)?;
            let reader = ImageReader::new(Cursor::new(&bytes)).with_guessed_format()?;
            let format = reader.format().ok_or_else(|| fail("图片格式无法识别"))?;
            let (w, h) = reader.into_dimensions().map_err(|_| fail("图像尺寸无效"))?;
            if w == 0 || h == 0 || u64::from(w) * u64::from(h) > 20_000_000 {
                return Err(fail("图像像素超出上限"));
            }
            let mut data = Vec::new();
            let ext = if matches!(format, ImageFormat::Jpeg | ImageFormat::Png) {
                // Fully decode as well: identifying a PNG header alone isn't a successful preflight.
                image::load_from_memory_with_format(&bytes, format)
                    .map_err(|_| fail("图片文件损坏"))?;
                if format == ImageFormat::Png {
                    "png"
                } else {
                    "jpg"
                }
            } else if matches!(format, ImageFormat::Gif | ImageFormat::WebP) {
                let im = image::load_from_memory_with_format(&bytes, format)
                    .map_err(|_| fail("图片文件损坏"))?;
                im.write_to(&mut Cursor::new(&mut data), ImageFormat::Png)
                    .map_err(|_| fail("图片转换失败"))?;
                "png"
            } else {
                return Err(fail("图片格式不支持"));
            };
            let data = if data.is_empty() { &bytes } else { &data };
            self.bytes += data.len();
            if self.bytes > 48 << 20 {
                return Err(fail("图片总量超出上限"));
            }
            let path = format!("images/{}.{}", &hash(data)[..32], ext);
            std::fs::create_dir_all(self.dir.join("images"))?;
            if self.dir.join(&path).is_file()
                && mathbank_core::files::read(&self.dir.join(&path), 48 << 20)? != *data
            {
                return Err(fail("图片标识冲突"));
            }
            std::fs::write(self.dir.join(&path), data)?;
            self.media.insert(
                key.to_owned(),
                Media {
                    path,
                    width: w,
                    height: h,
                },
            );
        }
        Ok(&self.media[key])
    }
}
pub fn escape(s: &str) -> String {
    let mut out = String::new();
    for c in s.chars() {
        match c {
            '★' => out.push_str(r"\ensuremath{\bigstar}"),
            '\\' => out.push_str(r"\textbackslash{}"),
            '^' => out.push_str(r"\textasciicircum{}"),
            '~' => out.push_str(r"\textasciitilde{}"),
            '&' | '#' | '$' | '_' | '{' | '}' | '%' => {
                out.push('\\');
                out.push(c);
            }
            '\n' => out.push_str("\\newline{}\n"),
            _ if c.is_control() => out.push(' '),
            _ => out.push(c),
        }
    }
    out
}
pub const MATH_PREAMBLE: &str = r"\usepackage{amsmath,graphicx,unicode-math,xfrac,siunitx,tikz}
\setmathfont{STIXTwoMath-Regular.otf}
\providecommand{\celsius}{{}^\circ\mathrm{C}}
\providecommand{\overarc}[2][1]{\overparen{#2}}
\providecommand{\perthousand}{\text{‰}}
\providecommand{\permil}{\perthousand}
";
fn tex_inline(inlines: &[Inline], table: bool) -> String {
    let mut s = String::new();
    for i in inlines {
        match i {
        Inline::Text(t)=>s+=&escape(t),Inline::Math(m,display)=>{if *display&&!table{s+=&format!("\\[{m}\\]")}else{s+=&format!("\\({m}\\)")}},
        Inline::Image(key)=>{let (width,path)=key.split_once('|').unwrap();let max=if table{"\\linewidth".into()}else{format!("{width}cm")};s+=&format!("\\includegraphics[width={max},height=6cm,keepaspectratio]{{{path}}}");},
        Inline::Tikz(code)=>s+=&format!("\\begin{{adjustbox}}{{max width=\\linewidth,max height=6cm}}{code}\\end{{adjustbox}}")
    }
    }
    s
}
pub fn latex(d: &Document, notice: &str) -> String {
    let mut s = String::from("% MathBank content sources: content_sources.json\n");
    for line in notice.lines() {
        s += "% ";
        s += &line.replace("^^", "^ ^");
        s.push('\n');
    }
    s += r"\documentclass[UTF8,fontset=fandol,10pt]{ctexart}
\usepackage[a4paper,margin=20mm]{geometry}
\usepackage{adjustbox,array,tabularx,booktabs,hyperref}
\setlength{\parindent}{0pt}
\setlength{\parskip}{4pt}
";
    s += MATH_PREAMBLE;
    s += &format!(
        "\\hypersetup{{unicode=true,pdfsubject={{{}}}}}\n",
        escape(&notice.replace(['\n', '\r'], " "))
    );
    s += "\\tracinglostchars=3\n\\begin{document}\n";
    for b in &d.blocks {
        match b {
            Block::Question(id) => s += &format!("% MathBank-Question-ID: {id}\n"),
            Block::Title(t) => {
                s += &format!(
                    "\\begin{{center}}\\LARGE\\bfseries {}\\end{{center}}\n",
                    escape(t)
                )
            }
            Block::Heading(t) => s += &format!("\\par\\vspace{{3pt}}\\noindent{{\\fontsize{{11bp}}{{16bp}}\\selectfont\\bfseries {}}}\\par\\nobreak\n", escape(t)),
            Block::Para(v) => {
                s += &tex_inline(v, false);
                s += "\\par\n";
            }
            Block::Figure(a, v) => {
                let env = match *a {
                    "left" => "flushleft",
                    "right" => "flushright",
                    _ => "center",
                };
                s += &format!("\\begin{{{env}}}{}\\end{{{env}}}\n", tex_inline(v, false));
            }
            Block::Space(cm) => {
                let mut left = *cm;
                while left > 0.001 {
                    let h = left.min(0.57785);
                    s += &format!("\\noindent\\rule{{0pt}}{{{h:.4}cm}}\\par\\nointerlineskip\n");
                    left -= h;
                }
            }
            Block::Table(rows) => {
                s += &format!(
                    "\\begin{{tabularx}}{{\\linewidth}}{{@{{}}{}@{{}}}}\\toprule\n",
                    "X".repeat(rows[0].len())
                );
                for row in rows {
                    s += &row
                        .iter()
                        .map(|c| tex_inline(c, true))
                        .collect::<Vec<_>>()
                        .join(" & ");
                    s += " \\\\\n";
                }
                s += "\\bottomrule\\end{tabularx}\\par\n";
            }
        }
    }
    s += "\\end{document}\n";
    s
}
pub fn sheet(
    title: &str,
    p: &Value,
    ordered: &[Value],
    d: &Document,
    notice: &str,
) -> Result<String> {
    let mut s = include_str!("answer_sheet.tex")
        .replace("2026年普通高等学校招生全国统一考试", &escape(title));
    s = s.replace(
        "\\begin{document}",
        &format!("\\hypersetup{{unicode=true,pdfsubject={{{}}}}}\n\\tracinglostchars=3\n\\begin{{document}}",escape(&notice.replace(['\n','\r']," "))),
    );
    let starts = [
        "15.（13分）",
        "16.（15分）",
        "17.（15分）",
        "18.（17分）",
        "19.（17分）",
    ];
    let coords = ["12,10.2", "25.2,20", "38.4,26.3", "12,26.3", "25.2,13.5"];
    let mut drawings: Vec<Vec<String>> = vec![];
    let mut written = false;
    for b in &d.blocks {
        match b {
            Block::Heading(t) => {
                written = t.starts_with("解答题");
            }
            Block::Para(v) | Block::Figure(_, v) if written => {
                if matches!(v.first(),Some(Inline::Text(t)) if t.ends_with("分）")&&t.contains(". （"))
                {
                    drawings.push(vec![]);
                }
                if let Some(g) = drawings.last_mut() {
                    for i in v {
                        match i {
                            Inline::Image(k) => {
                                if let Some((_, path)) = k.split_once('|') {
                                    g.push(format!("\\includegraphics[width=3.8cm,height=2.3cm,keepaspectratio]{{{path}}}"));
                                }
                            }
                            Inline::Tikz(code) => {
                                g.push(format!("\\resizebox{{3.8cm}}{{!}}{{{code}}}"))
                            }
                            _ => (),
                        }
                    }
                }
            }
            _ => (),
        }
    }
    for (i, (_, it)) in ordered
        .iter()
        .zip(p["questions"].as_array().unwrap())
        .filter(|(q, _)| q["question_type"] == "detailed_answer")
        .enumerate()
    {
        if i >= 5 {
            return Err(fail("答题卡最多容纳五道解答题"));
        }
        let n = it["score"]
            .as_i64()
            .or_else(|| it["score"].as_str()?.parse().ok())
            .unwrap_or(5);
        let target = format!("{} }};", starts[i]).replace(" }", "}");
        let new = format!("{}.（{n}分）}};", i + 15);
        let extra = drawings
            .get(i)
            .filter(|v| !v.is_empty())
            .map(|g| {
                format!(
                    "\n\\node[anchor=north east] at ({}) {{\\shortstack{{{}}}}};",
                    coords[i],
                    g.join(r"\\")
                )
            })
            .unwrap_or_default();
        s = s.replace(&target, &(new + &extra));
    }
    Ok(s)
}
