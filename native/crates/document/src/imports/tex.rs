use super::*;
pub(super) fn group(s: &str, start: usize) -> Option<(&str, usize)> {
    if s.as_bytes().get(start) != Some(&b'{') {
        return None;
    }
    let mut depth = 0usize;
    for (i, &b) in s.as_bytes()[start..].iter().enumerate() {
        if b != b'{' && b != b'}' {
            continue;
        }
        let p = start + i;
        if scan::escaped(s, p) {
            continue;
        }
        if b == b'{' {
            depth += 1
        } else {
            depth -= 1;
            if depth == 0 {
                return Some((&s[start + 1..p], p + 1));
            }
        }
    }
    None
}
fn skip_ws(s: &str, p: usize) -> usize {
    s.len() - s[p..].trim_start().len()
}
fn title(s: &str) -> String {
    for name in [r"\title", r"\chead", r"\lhead", r"\rhead"] {
        if let Some((value, _)) = s
            .match_indices(name)
            .filter(|(i, _)| !scan::escaped(s, *i))
            .find_map(|(i, _)| group(s, skip_ws(s, i + name.len())))
        {
            let v = clean_title(value);
            if !v.is_empty() && !v.contains("绝密") && !v.contains('页') {
                return v;
            }
        }
    }
    re!(r"(?s)\\begin\s*\{center\}(.*?)\\end\s*\{center\}")
        .captures(s)
        .map_or_else(String::new, |c| clean_title(&c[1]))
}
fn clean_title(s: &str) -> String {
    let x=re!(r"\\(?:textbf|textit|textrm|textsf|heiti|kaishu|songti|fangsong|tiny|scriptsize|footnotesize|small|normalsize|large|Large|LARGE|huge|Huge|bfseries|itshape|centering)\b").replace_all(s,"");
    x.replace('~', " ")
        .replace(r"\\", "\n")
        .replace(['{', '}'], "")
        .lines()
        .map(|l| l.split_whitespace().collect::<Vec<_>>().join(" "))
        .find(|l| !l.is_empty())
        .unwrap_or_default()
        .chars()
        .take(100)
        .collect()
}
struct Macro {
    name: String,
    arity: usize,
    replacement: String,
    safe: bool,
    original: String,
    span: std::ops::Range<usize>,
}
fn macros(s: &str) -> Result<(Vec<Macro>, Vec<String>), String> {
    let mut out = vec![];
    let mut issues = vec![];
    let mut prev = 0;
    let definitions = re!(
        r"\\(?:(?:newcommand|renewcommand|providecommand)\*?\s*(?:\{\s*\\([A-Za-z@]+)\s*\}|\\([A-Za-z@]+))\s*(?:\[(\d+)\]\s*)?|def\s*\\([A-Za-z@]+)((?:\s*#\d)*)\s*)"
    );
    for c in definitions.captures_iter(s) {
        let m = c.get(0).unwrap();
        if m.start() < prev || scan::escaped(s, m.start()) {
            continue;
        }
        if out.len() >= 100 {
            return Err("自定义宏数量超过上限。".into());
        }
        let name = c
            .get(1)
            .or_else(|| c.get(2))
            .or_else(|| c.get(4))
            .unwrap()
            .as_str()
            .to_owned();
        let arity = c.get(3).map_or_else(
            || c.get(5).map_or(0, |m| m.as_str().matches('#').count()),
            |n| n.as_str().parse().unwrap_or(99),
        );
        let Some((body, end)) = group(s, m.end()) else {
            issues.push(format!(r"\{name} 含不支持的参数或不完整的定义，未展开。"));
            continue;
        };
        prev = end;
        let safe = arity <= 1
            && !matches!(
                name.as_str(),
                "begin"
                    | "end"
                    | "documentclass"
                    | "usepackage"
                    | "title"
                    | "author"
                    | "date"
                    | "item"
                    | "frac"
                    | "dfrac"
                    | "tfrac"
                    | "sqrt"
                    | "left"
                    | "right"
                    | "text"
                    | "textbf"
                    | "mathrm"
                    | "mathbf"
                    | "mathbb"
                    | "mathcal"
                    | "operatorname"
                    | "includegraphics"
                    | "question"
                    | "input"
                    | "include"
            )
            && !body.contains("##")
            && !body.contains("#2")
            && !body.contains(&format!(r"\{name}"));
        out.push(Macro {
            name,
            arity,
            replacement: body.to_owned(),
            safe,
            original: s[m.start()..end].to_owned(),
            span: m.start()..end,
        })
    }
    Ok((out, issues))
}
// The draft omits the preamble from question bodies only when every piece
// is a recognized declaration. A custom package or dynamic alias can change
// arbitrary formulas; keep it visible in preflight but never declare a safe split.
fn safe_preamble(s: &str, defs: &[Macro]) -> bool {
    let mut mask = s.as_bytes().to_vec();
    for m in defs {
        mask[m.span.clone()].fill(b' ')
    }
    let view = std::str::from_utf8(&mask).unwrap();
    let mut p = 0;
    while p < view.len() {
        p = skip_ws(view, p);
        if p == view.len() {
            break;
        }
        let Some(c)=re!(r"^\\(documentclass|usepackage|title|date|author|lhead|rhead|chead)\b\s*(?:\[[^\]\n]*\]\s*)?").captures(&view[p..])else{return false};
        let Some((value, end)) = group(view, p + c.get(0).unwrap().end()) else {
            return false;
        };
        if &c[1] == "documentclass"
            && !matches!(
                value.trim(),
                "exam" | "article" | "report" | "book" | "ctexart" | "ctexbook" | "ctexrep"
            )
        {
            return false;
        }
        if &c[1] == "usepackage"
            && !value.split(',').all(|name| {
                matches!(
                    name.trim(),
                    "amsmath"
                        | "amsfonts"
                        | "amssymb"
                        | "mathtools"
                        | "tikz"
                        | "graphicx"
                        | "ctex"
                        | "fontspec"
                        | "geometry"
                        | "enumitem"
                        | "booktabs"
                        | "array"
                        | "xcolor"
                        | "hyperref"
                        | "inputenc"
                        | "fontenc"
                )
            })
        {
            return false;
        }
        p = end
    }
    true
}
fn expand(source: &str, defs: &[Macro], limit: usize) -> Result<(String, usize), String> {
    let table: std::collections::HashMap<_, _> = defs
        .iter()
        .filter(|d| d.safe)
        .map(|d| (d.name.as_str(), d))
        .collect();
    let mut source = source.to_owned();
    let mut total = 0;
    if table.is_empty() {
        return Ok((source, 0));
    }
    for _ in 0..4 {
        let scan = scan::inspect(&source, Format::Tex)?;
        // Expansion is valid in math but not in comments/code/literal environments.
        let mut view = scan.prose.into_bytes();
        for range in scan.math {
            view[range.clone()].copy_from_slice(&source.as_bytes()[range])
        }
        let view = std::str::from_utf8(&view).unwrap();
        let mut out = String::new();
        let mut last = 0;
        let mut count = 0;
        for m in re!(r"\\[A-Za-z@]+").find_iter(view) {
            if m.start() < last || scan::escaped(&source, m.start()) {
                continue;
            }
            let Some(def) = table.get(&m.as_str()[1..]) else {
                continue;
            };
            let (arg, end) = if def.arity == 1 {
                let Some(g) = group(&source, skip_ws(&source, m.end())) else {
                    continue;
                };
                g
            } else {
                ("", m.end())
            };
            let n = if def.arity == 1 {
                def.replacement.matches("#1").count()
            } else {
                0
            };
            let need = def
                .replacement
                .len()
                .saturating_sub(n * 2)
                .saturating_add(arg.len().saturating_mul(n));
            if out
                .len()
                .saturating_add(m.start() - last)
                .saturating_add(need)
                > limit
            {
                return Err("展开后的 TeX 源码超过上限。".into());
            }
            out.push_str(&source[last..m.start()]);
            if def.arity == 1 {
                out.push_str(&def.replacement.replace("#1", arg))
            } else {
                out.push_str(&def.replacement)
            }
            last = end;
            count += 1;
        }
        if count == 0 {
            break;
        }
        if out.len() + source.len() - last > limit {
            return Err("展开后的 TeX 源码超过上限。".into());
        }
        out.push_str(&source[last..]);
        source = out;
        total += count
    }
    Ok((source, total))
}
pub(super) struct Prepared {
    pub title: String,
    pub body: String,
    pub diagnostics: Value,
    pub blockers: Vec<String>,
}
pub(super) fn prepare(s: &str, limit: usize) -> Result<Prepared, String> {
    let scan = scan::inspect(s, Format::Tex)?;
    let mut bare = String::with_capacity(s.len());
    let mut p = 0;
    for r in &scan.comments {
        bare.push_str(s[p..r.start].trim_end_matches([' ', '\t']));
        p = r.end
    }
    bare.push_str(&s[p..]);
    let view = scan::inspect(&bare, Format::Tex)?.prose;
    let begins: Vec<_> = re!(r"\\begin\s*\{document\}")
        .find_iter(&view)
        .take(2)
        .collect();
    let ends: Vec<_> = re!(r"\\end\s*\{document\}")
        .find_iter(&view)
        .take(2)
        .collect();
    let extracted = begins.len() == 1 && ends.len() == 1 && begins[0].end() <= ends[0].start();
    let (preamble, body) = if extracted {
        (
            &bare[..begins[0].start()],
            &bare[begins[0].end()..ends[0].start()],
        )
    } else {
        ("", bare.as_str())
    };
    let mut blockers = scan.issues;
    if (!begins.is_empty() || !ends.is_empty()) && !extracted {
        blockers.push("document 环境数量或边界不明确。".into())
    }
    if extracted && !bare[ends[0].end()..].trim().is_empty() {
        blockers.push("document 结束后仍有未归属内容。".into())
    }
    let (defs, mut warnings) = macros(preamble)?;
    if !safe_preamble(preamble, &defs) {
        blockers.push("导言区包含未支持的配置、宏或正文。仅提供预检，未忽略其数学含义。".into())
    }
    if !warnings.is_empty() {
        blockers.extend(warnings.clone())
    }
    let unsupported: Vec<_> = defs
        .iter()
        .filter(|d| !d.safe)
        .map(|d| format!(r"\{}", d.name))
        .collect();
    if !unsupported.is_empty() {
        let msg = format!("以下自定义宏未能安全自动展开：{}", unsupported.join("、"));
        blockers.push(msg.clone());
        warnings.push(msg)
    }
    let (body, expanded) = expand(body, &defs, limit)?;
    let bscan = scan::inspect(&body, Format::Tex)?;
    let names: std::collections::HashSet<_> = defs.iter().map(|m| m.name.as_str()).collect();
    if re!(r"\\[A-Za-z@]+")
        .find_iter(&body)
        .any(|t| names.contains(&t.as_str()[1..]))
    {
        blockers.push("部分自定义宏仍未展开，无法确认公式保真。".into())
    }
    if re!(r"\\(?:def|let|gdef|edef|newcommand|renewcommand|providecommand|DeclareMathOperator|catcode|csname|input|include|usepackage)\b").is_match(&bscan.prose){
        blockers.push("正文包含外部引用或动态定义，不能安全自动分题。".into())
    }
    let graphics = bscan
        .images
        .iter()
        .map(|im| body[im.dest.clone()].to_owned())
        .collect::<Vec<_>>();
    let inputs = re!(r"\\(?:input|include)\s*\{([^}]+)\}")
        .captures_iter(&view)
        .map(|c| c[1].to_owned())
        .collect::<Vec<_>>();
    if !inputs.is_empty() {
        let msg = format!(
            "单文件模式无法读取外部子文件：{}",
            inputs
                .iter()
                .take(8)
                .cloned()
                .collect::<Vec<_>>()
                .join("、")
        );
        warnings.push(msg.clone());
        blockers.push(msg)
    }
    if !graphics.is_empty() {
        warnings.push(format!(
            "检测到配图引用，请在配图区上传同名图片：{}",
            graphics
                .iter()
                .take(8)
                .cloned()
                .collect::<Vec<_>>()
                .join("、")
        ))
    }
    let table_count = re!(r"\\begin\s*\{(?:tabular|tabularx|longtable|array)\}")
        .find_iter(&body)
        .count();
    let tikz = re!(r"\\begin\s*\{tikzpicture\}").find_iter(&body).count();
    if tikz > 0 {
        warnings.push(format!(
            "检测到 {tikz} 个 TikZ 绘图环境；系统会保留源码，拆分后请核对图形预览。"
        ))
    }
    if !extracted {
        warnings.push("未找到完整的 document 环境，已按正文片段处理".into())
    }
    let explicit = re!(r"\\question\b").find_iter(&bscan.prose).count();
    let envs = re!(r"(?i)\\begin\s*\{(?:problem|exercise|question|example|ti)\}")
        .find_iter(&bscan.prose)
        .count();
    let numbered = re!(r"(?m)^[ \t]*(?:\\noindent\s*)?\d{1,3}[ \t]*[.、．]")
        .find_iter(&bscan.prose)
        .count();
    let estimate = if explicit.max(envs) > 0 {
        explicit.max(envs)
    } else if numbered > 0 {
        numbered
    } else {
        enum_items(&bscan.prose).len()
    };
    let mut converted = 0;
    let mut model = String::new();
    let mut cursor = 0;
    for c in re!(r"(?s)\\begin\s*\{choices\}(.*?)\\end\s*\{choices\}").captures_iter(&bscan.prose) {
        let m = c.get(0).unwrap();
        let inner = c.get(1).unwrap();
        model.push_str(&body[cursor..m.start()]);
        model.push_str(r"\begin{choices}");
        cursor = inner.start();
        for mark in re!(r"\\(?:choice|CorrectChoice)\b").find_iter(inner.as_str()) {
            let left = inner.start() + mark.start();
            model.push_str(&body[cursor..left]);
            model.push_str(if mark.as_str() == r"\CorrectChoice" {
                r"\item [MATHBANK_ORIGINAL_CORRECT] "
            } else {
                r"\item "
            });
            converted += 1;
            cursor = inner.start() + mark.end();
        }
        model.push_str(&body[cursor..inner.end()]);
        model.push_str(r"\end{choices}");
        cursor = m.end();
    }
    model.push_str(&body[cursor..]);
    let mut model_chars = model.trim().chars().count();
    if !unsupported.is_empty() {
        let context = defs
            .iter()
            .filter(|d| !d.safe)
            .take(20)
            .map(|d| d.original.as_str())
            .collect::<Vec<_>>()
            .join("\n");
        model_chars += format!(
            "[MATHBANK_TEX_MACRO_CONTEXT_BEGIN]\n{context}\n[MATHBANK_TEX_MACRO_CONTEXT_END]\n\n"
        )
        .chars()
        .count();
    }
    if body.chars().count() > 120000 {
        warnings.push("TeX 正文较长，可能接近模型上下文上限，请拆分后重点核对题目数量".into())
    }
    warnings.extend(bscan.issues.clone());
    blockers.extend(bscan.issues);
    let diagnostics = json!({"document_body_extracted":extracted,"comments_removed":scan.comments.len(),"macros_found":defs.len(),"macros_expanded":expanded,"unsupported_macros":unsupported,"choice_commands_converted":converted,"question_count_estimate":estimate,"external_inputs":inputs,"referenced_graphics":graphics,"tikz_environment_count":tikz,"table_environment_count":table_count,"warnings":warnings,"source_characters":s.chars().count(),"model_characters":model_chars});
    Ok(Prepared {
        title: title(&bare),
        body,
        diagnostics,
        blockers,
    })
}
pub(super) fn enum_items(view: &str) -> Vec<std::ops::Range<usize>> {
    let mut stack: Vec<&str> = vec![];
    let mut out = vec![];
    let mut best = None;
    for c in re!(r"\\(begin|end)\s*\{([^}]+)\}|\\item\b").captures_iter(view) {
        if let Some(env) = c.get(2) {
            if &c[1] == "begin" {
                stack.push(env.as_str())
            } else if stack.last() == Some(&env.as_str()) {
                stack.pop();
            }
        } else if stack.last() == Some(&"enumerate")
            && !stack
                .iter()
                .any(|s| matches!(*s, "choices" | "tasks" | "itemize"))
        {
            if best.is_none_or(|v| stack.len() < v) {
                out.clear();
                best = Some(stack.len())
            }
            if best == Some(stack.len()) {
                out.push(c.get(0).unwrap().range())
            }
        }
    }
    out
}
