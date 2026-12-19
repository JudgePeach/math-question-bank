use super::*;
use std::collections::{BTreeMap, HashSet};
use std::ops::Range;

type Marks = Vec<(usize, Range<usize>)>;
fn numbered(view: &str) -> Result<Marks, String> {
    let mut out = vec![];
    for c in re!(r"(?m)^ {0,3}(?:#{1,6}[ \t]+)?(?:\\noindent[ \t]*)?(?:(?:第[ \t]*)?([0-9]{1,5})[ \t]*(?:题[：:.、．]?[ \t]*|[.、．):）][ \t]*))").captures_iter(view){
        let m=c.get(0).unwrap();let n=c[1].parse().map_err(|_|"题号无法识别。")?;
        if m.as_str().ends_with('.')&&view.as_bytes().get(m.end()).is_some_and(u8::is_ascii_digit){continue}
        out.push((n,m.range()));if out.len()>2000{return Err("每次最多处理 2000 道题。".into())}
    }
    Ok(out)
}
fn slices<'a>(s: &'a str, marks: &Marks) -> Result<Vec<(usize, &'a str, &'a str)>, String> {
    let mut items = vec![];
    let mut prev = None;
    for (i, (number, r)) in marks.iter().enumerate() {
        if *number == 0 || prev.is_some_and(|v| *number != v + 1) {
            return Err("题号跳跃、重复或倒序；无法确认完整性，未生成题卡。".into());
        }
        let end = marks.get(i + 1).map_or(s.len(), |m| m.1.start);
        items.push((*number, &s[r.end..end], &s[r.start..end]));
        prev = Some(*number)
    }
    if items.is_empty() {
        return Err("未找到可确认的逐题边界；请使用连续题号或 TeX 的 \\question。".into());
    }
    Ok(items)
}
fn decode_name(s: &str) -> Option<String> {
    let bytes = s.as_bytes();
    let mut out = Vec::with_capacity(bytes.len());
    let mut i = 0;
    while i < bytes.len() {
        if bytes[i] == b'%' && i + 2 < bytes.len() {
            let high = (bytes[i + 1] as char).to_digit(16);
            let low = (bytes[i + 2] as char).to_digit(16);
            if let (Some(a), Some(b)) = (high, low) {
                out.push((a * 16 + b) as u8);
                i += 3;
                continue;
            }
        }
        out.push(bytes[i]);
        i += 1
    }
    String::from_utf8(out).ok()
}
fn mapped(reference: &str, mapping: &BTreeMap<String, String>) -> Result<String, String> {
    let reference = decode_name(reference)
        .ok_or("图片路径编码无效。")?
        .trim()
        .replace('\\', "/");
    if reference.starts_with('/')
        || reference.contains(':')
        || reference.split('/').any(|p| p == "..")
        || reference.chars().any(char::is_control)
    {
        return Err(format!("不能读取外部或绝对路径图片：{}", short(&reference)));
    }
    let reference = reference.trim_start_matches("./").to_lowercase();
    let base = |s: &str| s.rsplit('/').next().unwrap_or("").to_owned();
    let stem = |s: &str| s.rsplit_once('.').map_or(s, |p| p.0).to_owned();
    let target = base(&reference);
    for level in 0..3 {
        let matches: HashSet<_> = mapping
            .iter()
            .filter(|(k, _)| {
                let k = k
                    .trim()
                    .replace('\\', "/")
                    .trim_start_matches("./")
                    .to_lowercase();
                match level {
                    0 => k == reference,
                    1 => base(&k) == target,
                    _ => stem(&base(&k)) == stem(&target),
                }
            })
            .map(|(_, v)| v.as_str())
            .collect();
        if matches.len() == 1 {
            return Ok((*matches.iter().next().unwrap()).into());
        }
        if matches.len() > 1 {
            return Err(format!("图片名存在多个候选：{}", short(&reference)));
        }
    }
    Err(format!("未找到同名上传配图：{}", short(&reference)))
}
fn short(s: &str) -> String {
    s.chars().take(160).collect()
}
fn bind(
    s: &str,
    fmt: Format,
    mapping: &BTreeMap<String, String>,
    images: &mut Vec<String>,
    refs: &mut Vec<String>,
    math: &mut usize,
    percents: &mut usize,
) -> Result<String, String> {
    let scan = scan::inspect(s, fmt)?;
    if !scan.issues.is_empty() {
        return Err(scan.issues.join(" "));
    }
    *math += scan.math.len();
    if scan.storage_ambiguous {
        return Err(
            "存在缩进或 HTML 代码示例；请先改用围栏代码块，以免保存时误认示例中的图片或公式。"
                .into(),
        );
    }
    let mut edits = vec![];
    for img in scan.images {
        let reference = &s[img.dest.clone()];
        let path = mapped(reference, mapping)?;
        if !images.contains(&path) {
            images.push(path.clone())
        }
        refs.push(reference.to_owned());
        if img.tex {
            edits.push((img.span, format!("![插图]({path})")))
        } else {
            edits.push((img.dest, path))
        }
    }
    if fmt == Format::Markdown {
        for (p, _) in scan.prose.match_indices('%') {
            if !scan::escaped(s, p) {
                edits.push((p..p, r"\".into()));
                *percents += 1
            }
        }
    }
    edits.sort_by_key(|(r, _)| r.start);
    let mut out = String::with_capacity(s.len());
    let mut p = 0;
    for (r, v) in edits {
        out.push_str(&s[p..r.start]);
        out.push_str(&v);
        p = r.end
    }
    out.push_str(&s[p..]);
    Ok(out)
}
fn choices(s: &str) -> Result<(String, String, bool), String> {
    let scan = scan::inspect(s, Format::Tex)?;
    let mut groups =
        re!(r"(?s)\\begin\s*\{choices\}(.*?)\\end\s*\{choices\}").captures_iter(&scan.prose);
    let Some(c) = groups.next() else {
        if re!(r"\\(?:CorrectChoice|choice)\b|\\(?:begin|end)\s*\{choices\}").is_match(&scan.prose)
        {
            return Err("选项环境不完整。".into());
        }
        return Ok((s.into(), String::new(), false));
    };
    if groups.next().is_some() {
        return Err("同题包含多组选项，无法可靠确定归属。".into());
    }
    let inner = c.get(1).unwrap();
    let all = c.get(0).unwrap();
    let marks: Vec<_> = re!(r"\\(?:CorrectChoice|choice|item)\b")
        .find_iter(inner.as_str())
        .collect();
    if marks.len() < 2
        || marks.len() > 26
        || !s[inner.start()..inner.start() + marks[0].start()]
            .trim()
            .is_empty()
    {
        return Err("选项分隔不明确。".into());
    }
    let mut out = s[..all.start()].trim_end().to_owned();
    let mut keys = vec![];
    for (i, m) in marks.iter().enumerate() {
        let option = s[inner.start() + m.end()
            ..inner.start() + marks.get(i + 1).map_or(inner.len(), |m| m.start())]
            .trim();
        if option.is_empty() {
            return Err("发现空选项。".into());
        }
        let letter = char::from(b'A' + i as u8);
        out.push_str(&format!("\n\n{letter}. {option}"));
        if m.as_str() == r"\CorrectChoice" {
            keys.push(letter.to_string())
        }
    }
    out.push_str(&s[all.end()..]);
    Ok((out, keys.join("、"), true))
}
fn boundary(s: &str, fmt: Format) -> Result<(Marks, usize, usize), String> {
    let scan = scan::inspect(s, fmt)?;
    if !scan.issues.is_empty() {
        return Err(scan.issues.join(" "));
    }
    let mut left = 0;
    let mut right = s.len();
    let mut marks = vec![];
    if fmt == Format::Tex {
        let explicit: Vec<_> = re!(r"\\question\b").find_iter(&scan.prose).collect();
        if !explicit.is_empty() {
            if !numbered(&scan.prose)?.is_empty() {
                return Err("混用题号和 \\question，无法确认题界。".into());
            }
            marks = explicit
                .iter()
                .enumerate()
                .map(|(i, m)| (i + 1, m.range()))
                .collect()
        }
        let candidates = if marks.is_empty() {
            &["enumerate"][..]
        } else {
            &["questions"][..]
        };
        let trimmed = s.trim();
        let start = s.len() - s.trim_start().len();
        for env in candidates {
            let begin = format!(r"\begin{{{env}}}");
            let end = format!(r"\end{{{env}}}");
            if trimmed.starts_with(&begin) && trimmed.ends_with(&end) {
                left = start + begin.len();
                right = start + trimmed.len() - end.len();
                if *env == "enumerate" {
                    marks = tex::enum_items(&scan.prose)
                        .into_iter()
                        .enumerate()
                        .map(|(i, r)| (i + 1, r))
                        .collect();
                }
            }
        }
    }
    if marks.is_empty() {
        marks = numbered(&scan.prose)?
    }
    if marks.len() > 2000 {
        return Err("每次最多处理 2000 道题。".into());
    }
    if let Some((_, first)) = marks.first() {
        let prefix = &s[left..first.start];
        let mut allowed = prefix.trim().is_empty();
        if !allowed && fmt == Format::Markdown {
            if let Some(r) = md_title(prefix, &scan::inspect(prefix, fmt)?).1 {
                allowed = prefix[..r.start].trim().is_empty() && prefix[r.end..].trim().is_empty()
            }
        }
        if !allowed && fmt == Format::Tex {
            allowed = prefix.trim() == r"\maketitle"
        }
        if !allowed {
            return Err("首题之前有未归属的文字或配图；没有忽略这些内容，请手工确认。".into());
        }
    }
    Ok((marks, left, right))
}
// A recognized environment must enclose exactly one card. Do not treat text
// between two environments as belonging to the preceding question.
fn explicit_environments(body: String) -> Result<String, String> {
    let view = scan::inspect(&body, Format::Tex)?.prose;
    let mut tags = re!(r"\\(begin|end)\s*\{(problem|exercise|question|example|ti)\}")
        .captures_iter(&view)
        .peekable();
    if tags.peek().is_none() {
        return Ok(body);
    }
    if re!(r"\\question\b").is_match(&view) {
        return Err("混用题目环境和 question 命令，题界不明确。".into());
    }
    let mut out = String::new();
    let mut cursor = 0;
    while let Some(open) = tags.next() {
        let m = open.get(0).unwrap();
        if &open[1] != "begin" || !body[cursor..m.start()].trim().is_empty() {
            return Err("题目环境之外有未归属内容。".into());
        }
        let close = tags.next().ok_or("题目环境未闭合。")?;
        if &close[1] != "end" || open[2] != close[2] {
            return Err("题目环境嵌套或未配对。".into());
        }
        let cm = close.get(0).unwrap();
        out.push_str("\n\\question ");
        out.push_str(&body[m.end()..cm.start()]);
        cursor = cm.end()
    }
    if !body[cursor..].trim().is_empty() {
        return Err("题目环境之后仍有未归属内容。".into());
    }
    Ok(out)
}
fn solution<'a>(s: &'a str, view: &str) -> Result<Option<(&'a str, &'a str)>, String> {
    let mut tags = re!(r"\\(begin|end)\s*\{(solution|answer|proof)\}").captures_iter(view);
    let Some(open) = tags.next() else {
        return Ok(None);
    };
    let close = tags.next().ok_or("答案环境未闭合。")?;
    if tags.next().is_some() || &open[1] != "begin" || &close[1] != "end" || open[2] != close[2] {
        return Err("一题内的答案环境不唯一或未配对。".into());
    }
    let (a, b) = (open.get(0).unwrap(), close.get(0).unwrap());
    if !s[b.end()..].trim().is_empty() {
        return Err("答案环境后有未归属内容。".into());
    }
    Ok(Some((&s[..a.start()], &s[a.end()..b.start()])))
}
// Preserve human-auditable spans from the original TeX, not the expanded
// spelling shown on the card. Reject macro-generated boundaries that cannot be
// paired with a literal occurrence in the source document.
fn source_receipts(source: &str) -> Result<BTreeMap<usize, String>, String> {
    fn section(s: &str) -> Result<BTreeMap<usize, String>, String> {
        let view = scan::inspect(s, Format::Tex)?.prose;
        let mut envs = re!(r"\\(begin|end)\s*\{(problem|exercise|question|example|ti)\}")
            .captures_iter(&view)
            .peekable();
        let mut out = BTreeMap::new();
        if envs.peek().is_some() {
            while let Some(a) = envs.next() {
                let b = envs.next().ok_or("原始题目环境不完整。")?;
                if &a[1] != "begin" || &b[1] != "end" || a[2] != b[2] {
                    return Err("原始题目环境不能配对。".into());
                }
                out.insert(
                    out.len() + 1,
                    s[a.get(0).unwrap().start()..b.get(0).unwrap().end()].to_owned(),
                );
            }
        } else {
            let mut marks: Marks = re!(r"\\question\b")
                .find_iter(&view)
                .enumerate()
                .map(|(i, m)| (i + 1, m.range()))
                .collect();
            if marks.is_empty() {
                marks = numbered(&view)?
            }
            if marks.is_empty() {
                marks = tex::enum_items(&view)
                    .into_iter()
                    .enumerate()
                    .map(|(i, r)| (i + 1, r))
                    .collect()
            }
            for (number, _, excerpt) in slices(s, &marks)? {
                out.insert(number, excerpt.trim().to_owned());
            }
        }
        Ok(out)
    }
    let scan = scan::inspect(source, Format::Tex)?;
    let start = re!(r"\\begin\s*\{document\}")
        .find(&scan.prose)
        .map_or(0, |m| m.end());
    let end = re!(r"\\end\s*\{document\}")
        .find_at(&scan.prose, start)
        .map_or(source.len(), |m| m.start());
    let from = &source[start..end];
    let view = &scan.prose[start..end];
    if let Some(h)=re!(r"(?m)^ {0,3}(?:#{1,6}[ \t]+)?(?:【(?:参考答案|答案解析)】|参考答案|答案解析)[ \t]*[:：]?[ \t]*$").find(view){
        let mut result=section(&from[..h.start()])?;
        let answers=section(&from[h.end()..])?;
        if result.len()!=answers.len(){return Err("原卷的答案题号不一致。".into())}
        for (n,answer) in answers{let value=result.get_mut(&n).ok_or("原卷答案没有对应题号。")?;value.push_str("\n\n");value.push_str(h.as_str());value.push('\n');value.push_str(&answer)}
        Ok(result)
    }else{section(from)}
}
/// This route is a separate, predictable source-only mode, never a fallback for AI splitting.
pub fn draft(
    format: Format,
    source: &str,
    title: &str,
    mapping: &BTreeMap<String, String>,
    limit: usize,
) -> Result<Value, String> {
    if source.contains('\0') {
        return Err("源码中含空字符，需检查原文件编码。".into());
    }
    let original = normalize(source, format, limit)?;
    let (body, title, mut diag) = match format {
        Format::Tex => {
            let t = tex::prepare(&original, limit)?;
            if !t.blockers.is_empty() {
                return Err(t.blockers.join(" "));
            }
            (
                explicit_environments(t.body)?,
                if title.trim().is_empty() {
                    t.title
                } else {
                    title.trim().into()
                },
                t.diagnostics,
            )
        }
        Format::Markdown => {
            let scan = scan::inspect(&original, format)?;
            (
                original.clone(),
                if title.trim().is_empty() {
                    md_title(&original, &scan).0
                } else {
                    title.trim().into()
                },
                json!({"warnings":[MD_WARN],"source_format":"markdown","source_characters":original.chars().count(),"model_characters":original.chars().count()}),
            )
        }
    };
    let scan = scan::inspect(&body, format)?;
    if !scan.issues.is_empty() {
        return Err(scan.issues.join(" "));
    }
    let headings:Vec<_>=re!(r"(?m)^ {0,3}(?:#{1,6}[ \t]+)?(?:【(?:参考答案|答案解析)】|参考答案|答案解析)[ \t]*[:：]?[ \t]*$").find_iter(&scan.prose).collect();
    if headings.len() > 1 {
        return Err("发现多个独立答案区，无法可靠确定归属。".into());
    }
    let (question_text, answer_text) = if let Some(h) = headings.first() {
        (&body[..h.start()], Some(&body[h.end()..]))
    } else {
        (body.as_str(), None)
    };
    let (marks, _, end) = boundary(question_text, format)?;
    let items = slices(&question_text[..end], &marks)?;
    let mut answers = BTreeMap::new();
    if let Some(text) = answer_text {
        let (markers, _, end) = boundary(text, format)?;
        for (i, s, excerpt) in slices(&text[..end], &markers)? {
            answers.insert(i, (s, excerpt));
        }
        if answers.len() != items.len() || items.iter().any(|(i, _, _)| !answers.contains_key(i)) {
            return Err("独立答案区与原题题号不一致。".into());
        }
    }
    let raw = if format == Format::Tex {
        Some(source_receipts(&original)?)
    } else {
        None
    };
    if raw.as_ref().is_some_and(|r| r.len() != items.len()) {
        return Err("预处理之后题号发生变化，未采用题卡。".into());
    }
    let mut math = 0;
    let mut percents = 0;
    let mut questions = vec![];
    let mut used = HashSet::new();
    let mut all_refs = vec![];
    for (n, s, excerpt) in items {
        let view = scan::inspect(s, format)?.prose;
        let mut markers =
            re!(r"(?m)^[ \t]*(?:【(?:参考答案|答案|解析)】|(?:参考答案|答案|解析)[：:])[ \t]*")
                .find_iter(&view);
        let mut evidence = excerpt.to_owned();
        let answer_env = if format == Format::Tex {
            solution(s, &view)?
        } else {
            None
        };
        let (content, answer) = if let Some(segments) = answer_env {
            if markers.next().is_some() || answers.contains_key(&n) {
                return Err(format!("第 {n} 题存在多个答案来源。"));
            }
            segments
        } else if let Some(m) = markers.next() {
            if answers.contains_key(&n) {
                return Err(format!("第 {n} 题同时存在行内与分区答案，请核对。"));
            }
            (&s[..m.start()], &s[m.end()..])
        } else if let Some((answer, answer_excerpt)) = answers.get(&n) {
            evidence.push_str("\n\n参考答案：\n");
            evidence.push_str(answer_excerpt);
            (s, *answer)
        } else {
            (s, "")
        };
        if content.trim().is_empty() {
            return Err(format!("第 {n} 题正文为空。"));
        }
        let (content, key, is_choice) = if format == Format::Tex {
            choices(content)?
        } else {
            (content.to_owned(), String::new(), false)
        };
        let multiple = key.contains('、');
        let answer = if !key.is_empty() {
            if answer.trim().is_empty() {
                key
            } else {
                format!("{key}\n\n{}", answer.trim())
            }
        } else {
            answer.trim().into()
        };
        let mut images = vec![];
        let mut refs = vec![];
        let content = bind(
            content.trim(),
            format,
            mapping,
            &mut images,
            &mut refs,
            &mut math,
            &mut percents,
        )?;
        let answer = bind(
            &answer,
            format,
            mapping,
            &mut images,
            &mut refs,
            &mut math,
            &mut percents,
        )?;
        all_refs.extend(refs.iter().cloned());
        used.extend(images.iter().cloned());
        if let Some(originals) = &raw {
            evidence = originals
                .get(&n)
                .ok_or("找不到原卷题号对应的证据。")?
                .clone()
        }
        questions.push(json!({"source_number":n,"content":content,"answer_markdown":answer,"source":title,"image_paths":images,"referenced_images":unique(refs),"difficulty":"normal","question_type":if is_choice&&multiple{"multi_choice"}else if is_choice{"single_choice"}else{"detailed_answer"},"category_compulsory":"","category_chapter":"","category_knowledge":"","classification_review":{"required":true,"original":{}},"source_review":{"required":true,"source_excerpt":evidence.trim(),"reasons":["本地分题仅按原文标记提取，未调用模型；请核对题界、分类、答案和配图。"]}}))
    }
    // Re-scanning card fields must not reinterpret a list continuation, formula
    // or literal differently once the question marker has been removed.
    let mut expected: Vec<_> = scan
        .images
        .iter()
        .map(|img| body[img.dest.clone()].to_owned())
        .collect();
    let mut actual = all_refs.clone();
    expected.sort();
    actual.sort();
    if expected != actual || scan.math.len() != math {
        return Err("分题后公式或配图的数量/归属发生变化；请核对原文，未生成题卡。".into());
    }
    if mapping.values().any(|p| !used.contains(p)) {
        return Err("有已上传配图未能确定所属题目；请核对原文中的图片路径。".into());
    }
    diag["referenced_graphics"] = json!(unique(all_refs));
    diag["question_count_estimate"] = questions.len().into();
    diag["question_count_actual"] = questions.len().into();
    diag["unassigned_source_images"] = json!([]);
    diag["unmapped_images"] = json!([]);
    diag["native_math_spans_preserved"] = math.into();
    diag["markdown_storage_compatibility"] = json!({"percent_escapes":percents});
    Ok(
        json!({"status":"success","source_format":format.name(),"native_draft":true,"source":original,"questions":questions,"tex_diagnostics":diag}),
    )
}
