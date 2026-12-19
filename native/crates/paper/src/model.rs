//! Render a shared, restricted document model. No user TeX becomes a preamble,
//! filename, graphics option, process argument, or general TeX program.
use super::*;
use regex::Regex;
use std::collections::{BTreeMap, BTreeSet};
use std::sync::LazyLock;

#[derive(Clone, Debug)]
pub enum Inline {
    Text(String),
    Math(String, bool),
    Image(String),
    Tikz(String),
}
#[derive(Clone, Debug)]
pub enum Block {
    Title(String),
    Question(i64),
    Heading(String),
    Para(Vec<Inline>),
    Figure(&'static str, Vec<Inline>),
    Space(f64),
    Table(Vec<Vec<Vec<Inline>>>),
}
#[derive(Default)]
pub struct Document {
    pub blocks: Vec<Block>,
}
pub fn text(v: &Value, k: &str) -> String {
    v[k].as_str().unwrap_or("").to_owned()
}
pub fn source_text(q: &Value, field: &str) -> String {
    let original = text(q, field);
    let digest = format!("{:x}", Sha256::digest(original.as_bytes()));
    let mut spans = BTreeMap::new();
    for r in q["question_references"].as_array().into_iter().flatten() {
        if r["field"] != field || r["field_sha256"] != digest || r["status"] == "stale" {
            continue;
        }
        if let (Some(start), Some(end), Some(span)) =
            (r["start"].as_u64(), r["end"].as_u64(), r["text"].as_str())
        {
            spans
                .entry((start as usize, end as usize, span))
                .or_insert_with(Vec::new)
                .push(r);
        }
    }
    let mut result = original.clone();
    let mut at: Vec<_> = original.char_indices().map(|p| p.0).collect();
    at.push(original.len());
    let mut bound = at.len() - 1;
    for ((a, b, span), refs) in spans.into_iter().rev() {
        if a >= b || b > bound || &original[at[a]..at[b]] != span {
            continue;
        }
        let (mut numbers, mut pending) = (vec![], vec![]);
        for r in refs {
            if let Some(n) = r["seq_num"].as_i64().filter(|_| r["status"] == "resolved") {
                if !numbers.contains(&n.to_string()) {
                    numbers.push(n.to_string());
                }
            } else {
                pending.push(format!(
                    "{}{}",
                    text(r, "label_key"),
                    if r["status"] == "target_deleted" {
                        "目标已删除"
                    } else {
                        "待关联"
                    }
                ));
            }
        }
        if !numbers.is_empty() {
            result.replace_range(
                at[a]..at[b],
                &format!(
                    "题库第 {} 题（原{}{}）",
                    numbers.join("、"),
                    span,
                    if pending.is_empty() {
                        String::new()
                    } else {
                        format!("；{}", pending.join("、"))
                    }
                ),
            );
            bound = a;
        }
    }
    if let Some(after) = result.strip_prefix("<!-- MathBank source attribution:\n") {
        if let Some((body, rest)) = after.split_once("\n-->\n\n") {
            if !body.contains("<!--") && !body.contains("-->") {
                return rest.into();
            }
        }
    }
    result
}
static COMMAND: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"\\([a-zA-Z]+|.)").unwrap());
const WORDS:&str="frac dfrac tfrac cfrac sfrac sqrt binom dbinom tbinom sum prod int iint oint lim limits nolimits infty sin cos tan cot sec csc arcsin arccos arctan sinh cosh tanh log ln exp min max sup inf det gcd pm mp cdot times div circ degree ang angle measuredangle triangle parallelogram perp parallel nparallel sim simeq cong equiv approx neq ne le leq ge geq lt gt in notin ni subset subseteq supset supseteq cup cap setminus emptyset varnothing forall exists neg land lor implies iff to gets mapsto rightarrow leftarrow leftrightarrow Rightarrow Leftarrow Leftrightarrow longrightarrow because therefore ldots cdots vdots ddots dots alpha beta gamma delta epsilon varepsilon zeta eta theta vartheta iota kappa lambda mu nu xi pi varpi rho varrho sigma varsigma tau upsilon phi varphi chi psi omega Gamma Delta Theta Lambda Xi Pi Sigma Upsilon Phi Psi Omega mathrm mathbf mathbb mathcal mathsf mathit mathfrak mathnormal symbf bm boldsymbol operatorname text textrm textnormal textbf mbox underline overline bar hat widehat tilde widetilde vec overrightarrow overleftarrow overbrace underbrace overset underset overparen wideparen widearc overarc left right middle big Big bigg Bigg bigl bigr Bigl Bigr lbrace rbrace langle rangle lvert rvert lVert rVert vert Vert mid lfloor rfloor lceil rceil colon ell imath jmath hbar Re Im partial nabla prime quad qquad displaystyle textstyle scriptstyle scriptscriptstyle atop choose not iu upi eu upe du uppi celsius permil perthousand textperthousand odot overleftrightarrow square subsetneq complement mathscr leqslant geqslant propto lg Pr";
fn math(input: &str) -> Result<String> {
    if input.len() > 16_384
        || input.contains("^^")
        || input.chars().any(|c| {
            matches!(c, '$' | '\u{7f}') || (c.is_control() && !matches!(c, '\n' | '\t' | '\r'))
        })
    {
        return Err(fail("公式含不支持的字符或超出长度上限"));
    }
    let mut output = String::new();
    let mut pos = 0;
    let mut depth = 0;
    let mut env = vec![];
    while pos < input.len() {
        let rest = &input[pos..];
        let ch = rest.chars().next().unwrap();
        if ch == '\\' {
            let cap = COMMAND
                .captures(rest)
                .filter(|v| v.get(0).unwrap().start() == 0)
                .ok_or_else(|| fail("公式命令不完整"))?;
            let cmd = &cap[1];
            pos += cap[0].len();
            if cmd == "ang" && input[pos..].trim_start().starts_with('[')
                || cmd == "overarc"
                    && input[pos..].trim_start().starts_with('[')
                    && !input[pos..].trim_start().starts_with("[1]")
            {
                return Err(fail("不支持的数学宏选项"));
            }
            if cmd == "fillin" {
                output.push_str(r"\underline{\qquad\qquad}");
                continue;
            }
            if matches!(cmd, "begin" | "end") {
                let tail = &input[pos..];
                let Some((name, _)) = tail.strip_prefix('{').and_then(|s| s.split_once('}')) else {
                    return Err(fail("公式环境无效"));
                };
                if !matches!(
                    name,
                    "aligned"
                        | "matrix"
                        | "pmatrix"
                        | "bmatrix"
                        | "vmatrix"
                        | "Vmatrix"
                        | "cases"
                        | "gathered"
                        | "smallmatrix"
                ) || (cmd == "end" && env.pop() != Some(name))
                {
                    return Err(fail("公式环境不支持或不匹配"));
                }
                if cmd == "begin" {
                    env.push(name);
                }
                output.push_str(&format!("\\{cmd}{{{name}}}"));
                pos += name.len() + 2;
                continue;
            }
            if !(WORDS.split_ascii_whitespace().any(|s| s == cmd)
                || matches!(
                    cmd,
                    "," | ";" | ":" | "!" | " " | "{" | "}" | "|" | "_" | "&" | "\\" | "%" | "#"
                ))
            {
                return Err(fail("公式命令不在原生安全排版范围内"));
            }
            let fixed = match cmd {
                "iu" | "upi" => r"{\mathrm{i}}",
                "eu" | "upe" => r"{\mathrm{e}}",
                "du" => r"{\mathrm{d}}",
                "uppi" => r"\pi ",
                "parallelogram" => "▱",
                "square" => "□",
                "degree" => r"{}^\circ ",
                "widearc" | "wideparen" => r"\overparen",
                "bm" => r"\boldsymbol",
                _ => &cap[0],
            };
            output.push_str(fixed);
            continue;
        }
        match ch {
            '%' | '#' => return Err(fail("公式字符须转义")),
            '{' => {
                depth += 1;
                if depth > 128 {
                    return Err(fail("公式嵌套过深"));
                }
            }
            '}' => {
                if depth == 0 {
                    return Err(fail("公式花括号不匹配"));
                }
                depth -= 1;
            }
            '&' if env.is_empty() => return Err(fail("公式对齐环境缺失")),
            _ => (),
        }
        output.push(ch);
        pos += ch.len_utf8();
    }
    if depth != 0 || !env.is_empty() {
        Err(fail("公式未闭合"))
    } else {
        Ok(output)
    }
}
static ASSET: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(r#"!\[[^\]\n]*\]\(\s*<?([^ >)\n]+)>?(?:\s+["'][^)\n]*["'])?\s*\)|\\includegraphics\*?(?:\[[^\]\n]*\])?\{([^{}\n]+)\}|(?i:<img\s+[^>]*?src\s*=\s*["']([^"']+)["'][^>]*>)"#).unwrap()
});
static GEOM: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(r"^\s*\\(?:draw|fill|filldraw)(?:\[(?:thin|thick|dashed|dotted|red|blue|black|->|<-|<->)(?:,\s*(?:thin|thick|dashed|dotted|red|blue|black|->|<-|<->))*\])?\s*(?:(?:\(\s*-?[0-9]{1,2}(?:\.[0-9]{1,4})?\s*,\s*-?[0-9]{1,2}(?:\.[0-9]{1,4})?\s*\)|--|cycle|rectangle|circle\s*\([0-9](?:\.[0-9]{1,3})?\))\s*)+;$").unwrap()
});
pub(crate) fn diagram(s: &str) -> Result<String> {
    let s = s.trim();
    let body = s
        .strip_prefix(r"\begin{tikzpicture}")
        .and_then(|s| s.strip_suffix(r"\end{tikzpicture}"))
        .ok_or_else(|| fail("TikZ 图形不完整"))?;
    if body.len() > 8192
        || body.trim().is_empty()
        || !body
            .trim()
            .split_inclusive(';')
            .all(|p| GEOM.is_match(p.trim()))
    {
        return Err(fail(
            "原生 TikZ 仅支持静态坐标路径；请保留预览图或使用兼容导出",
        ));
    }
    Ok(s.to_owned())
}
fn picture(c: &regex::Captures<'_>) -> String {
    c.iter()
        .skip(1)
        .flatten()
        .next()
        .unwrap()
        .as_str()
        .to_owned()
}
fn inlines(s: &str) -> Result<Vec<Inline>> {
    let mut parts = vec![];
    let mut pos = 0;
    let mut plain = String::new();
    let flush = |parts: &mut Vec<Inline>, plain: &mut String| {
        if !plain.is_empty() {
            parts.push(Inline::Text(std::mem::take(plain)))
        }
    };
    while pos < s.len() {
        let r = &s[pos..];
        let ch = r.chars().next().unwrap();
        if r.starts_with("![") || r.starts_with(r"\includegraphics") || r.starts_with("<img") {
            let cap = ASSET
                .captures(r)
                .filter(|c| c.get(0).unwrap().start() == 0)
                .ok_or_else(|| fail("图片标记无效"))?;
            flush(&mut parts, &mut plain);
            parts.push(Inline::Image(picture(&cap)));
            pos += cap[0].len();
            continue;
        }
        if r.starts_with(r"\begin{tikzpicture}") {
            let ending = r"\end{tikzpicture}";
            let end = r.find(ending).ok_or_else(|| fail("TikZ 图形未闭合"))? + ending.len();
            flush(&mut parts, &mut plain);
            parts.push(Inline::Tikz(diagram(&r[..end])?));
            pos += end;
            continue;
        }
        if r.starts_with(r"\$") {
            plain.push('$');
            pos += 2;
            continue;
        }
        let token = if r.starts_with("$$") {
            Some(("$$", "$$", true))
        } else if r.starts_with('$') {
            Some(("$", "$", false))
        } else if r.starts_with(r"\(") {
            Some((r"\(", r"\)", false))
        } else if r.starts_with(r"\[") {
            Some((r"\[", r"\]", true))
        } else {
            None
        };
        if let Some((open, close, display)) = token {
            let rest = &r[open.len()..];
            let (idx, _) = rest
                .match_indices(close)
                .find(|(i, _)| {
                    rest.as_bytes()[..*i]
                        .iter()
                        .rev()
                        .take_while(|c| **c == b'\\')
                        .count()
                        % 2
                        == 0
                })
                .ok_or_else(|| fail("公式边界不完整"))?;
            flush(&mut parts, &mut plain);
            parts.push(Inline::Math(math(&rest[..idx])?, display));
            pos += open.len() + idx + close.len();
            continue;
        }
        if ch == '\\' {
            let word = r[1..]
                .split(|c: char| !c.is_ascii_alphabetic())
                .next()
                .unwrap_or("");
            let args = match word {
                "widearc" | "wideparen" | "overparen" | "overarc" | "ang" => Some(1),
                "sfrac" => Some(2),
                "parallelogram" | "degree" | "iu" | "upi" | "eu" | "upe" | "celsius"
                | "perthousand" | "textperthousand" | "permil" => Some(0),
                _ => None,
            };
            if let Some(argc) = args {
                let mut end = word.len() + 1;
                if word == "overarc" && r[end..].starts_with("[1]") {
                    end += 3;
                }
                for _ in 0..argc {
                    let trimmed = r[end..].trim_start();
                    end += r[end..].len() - trimmed.len();
                    if !trimmed.starts_with('{') {
                        return Err(fail("数学宏缺少参数"));
                    }
                    let mut depth = 0;
                    let mut escaped = false;
                    let mut finish = None;
                    for (i, c) in trimmed.char_indices() {
                        if escaped {
                            escaped = false;
                            continue;
                        }
                        match c {
                            '\\' => escaped = true,
                            '{' => depth += 1,
                            '}' => {
                                depth -= 1;
                                if depth == 0 {
                                    finish = Some(i + 1);
                                    break;
                                }
                            }
                            _ => (),
                        }
                        if depth > 128 {
                            return Err(fail("数学宏嵌套过深"));
                        }
                    }
                    end += finish.ok_or_else(|| fail("数学宏未闭合"))?;
                }
                flush(&mut parts, &mut plain);
                parts.push(Inline::Math(math(&r[..end])?, false));
                pos += end;
                continue;
            }
        }
        if r.starts_with(r"\fillin") {
            flush(&mut parts, &mut plain);
            parts.push(Inline::Text("____________".into()));
            pos += 7;
            if s[pos..].starts_with("[]") {
                pos += 2;
            }
            continue;
        }
        if ch == '\\' && r.chars().nth(1).is_some_and(|c| c.is_ascii_alphabetic()) {
            return Err(fail("题文中存在未支持的 LaTeX 命令，请使用兼容导出"));
        }
        if matches!(ch, '▱' | '△' | '∠' | '∵' | '∴' | '℃' | '‰') {
            flush(&mut parts, &mut plain);
            parts.push(Inline::Math(
                match ch {
                    '℃' => r"{}^\circ\mathrm{C}".into(),
                    '‰' => r"\text{‰}".into(),
                    _ => ch.to_string(),
                },
                false,
            ));
        } else {
            plain.push(ch);
        }
        pos += ch.len_utf8();
    }
    flush(&mut parts, &mut plain);
    Ok(parts)
}
static TABULAR: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(r"(?s)\\begin\{tabular\}\s*\{([lcr| ]+)\}(.*?)\\end\{tabular\}").unwrap()
});
fn blocks(s: &str) -> Result<Vec<Block>> {
    if s.matches(r"\begin{tabular}").take(33).count() > 32 {
        return Err(fail("单题表格数量超出上限"));
    }
    let s = s.replace("\r\n", "\n");
    if let Some(m) = TABULAR.captures(&s) {
        let whole = m.get(0).unwrap();
        let mut out = blocks(&s[..whole.start()])?;
        let n = m[1]
            .chars()
            .filter(|c| matches!(c, 'l' | 'c' | 'r'))
            .count();
        let cleaned = m[2]
            .replace(r"\hline", "")
            .replace(r"\toprule", "")
            .replace(r"\midrule", "")
            .replace(r"\bottomrule", "");
        let mut rows = vec![];
        for line in cleaned
            .split(r"\\")
            .map(str::trim)
            .filter(|s| !s.is_empty())
        {
            let cells = line
                .split('&')
                .map(|x| inlines(x.trim()))
                .collect::<Result<Vec<_>>>()?;
            if cells.len() != n || !(1..=16).contains(&n) {
                return Err(fail("表格列数不一致"));
            }
            rows.push(cells);
        }
        if rows.is_empty() || rows.len() > 100 {
            return Err(fail("表格为空或超出上限"));
        }
        out.push(Block::Table(rows));
        out.extend(blocks(&s[whole.end()..])?);
        return Ok(out);
    }
    // Preserve multiline maths and TikZ; paragraph breaks, not arbitrary lines, end a block.
    let mut out = vec![];
    let s = if s.contains(r"\begin{choices}") {
        let (stem, rest) = s.split_once(r"\begin{choices}").unwrap();
        let (options, after) = rest
            .split_once(r"\end{choices}")
            .ok_or_else(|| fail("选项环境未闭合"))?;
        let mut normalized = stem.to_string();
        for (i, option) in options.split(r"\item").skip(1).enumerate() {
            if i >= 26 {
                return Err(fail("选项过多"));
            }
            normalized += &format!("\n\n{}. {}", char::from(b'A' + i as u8), option.trim());
        }
        normalized + "\n\n" + after
    } else {
        s
    };
    for para in s.split("\n\n").map(str::trim).filter(|s| !s.is_empty()) {
        let lines: Vec<_> = para.lines().map(str::trim).collect();
        if lines.len() >= 2
            && lines[0].starts_with('|')
            && lines[1]
                .split('|')
                .all(|c| c.trim_matches([' ', ':', '-']).is_empty())
        {
            let mut rows = vec![];
            let mut n = 0;
            for (i, line) in lines.iter().enumerate().filter(|(i, _)| *i != 1) {
                let cells = line
                    .trim_matches('|')
                    .split('|')
                    .map(|c| inlines(c.trim()))
                    .collect::<Result<Vec<_>>>()?;
                if i == 0 {
                    n = cells.len();
                }
                if cells.len() != n || n > 16 {
                    return Err(fail("Markdown 表格列数不匹配"));
                }
                rows.push(cells);
            }
            out.push(Block::Table(rows));
        } else {
            out.push(Block::Para(inlines(para)?));
        }
    }
    Ok(out)
}
// exam-zh \fillin takes * and up to two bracket arguments. Never let the
// optional private answer reappear as ordinary student text. Teacher copies
// put it with the key, including when the source macro is inside dollar math.
fn blanks(source: &str) -> Result<(String, Vec<String>)> {
    let mut out = String::new();
    let mut keys = vec![];
    let mut rest = source;
    while let Some((pre, tail)) = rest.split_once(r"\fillin") {
        if tail.starts_with(|c: char| c.is_ascii_alphabetic()) {
            return Err(fail("填空命令无法识别"));
        }
        out += pre;
        out += r"\fillin";
        rest = tail.strip_prefix('*').unwrap_or(tail);
        let mut args = vec![];
        for _ in 0..2 {
            let trimmed = rest.trim_start_matches([' ', '\t']);
            if !trimmed.starts_with('[') {
                break;
            }
            let mut closing = vec![']'];
            let mut escaped = false;
            let mut end = None;
            for (i, c) in trimmed.char_indices().skip(1) {
                if escaped {
                    escaped = false;
                    continue;
                }
                if c == '\\' {
                    escaped = true;
                    continue;
                }
                if c == '{' {
                    closing.push('}');
                } else if c == '[' && closing.last() == Some(&']') {
                    closing.push(']');
                } else if closing.last() == Some(&c) {
                    closing.pop();
                    if closing.is_empty() {
                        end = Some(i);
                        break;
                    }
                }
                if closing.len() > 128 {
                    return Err(fail("填空参数嵌套过深"));
                }
            }
            let end = end.ok_or_else(|| fail("填空参数未闭合"))?;
            args.push(&trimmed[1..end]);
            rest = &trimmed[end + 1..];
        }
        if let Some(after) = rest.strip_prefix("{}") {
            rest = after;
        }
        if rest.trim_start().starts_with(['{', '[']) {
            return Err(fail("不支持的填空参数不能安全隐藏"));
        }
        if let Some(a) = args.last().filter(|a| !a.trim().is_empty()) {
            keys.push(a.to_string());
        }
    }
    out += rest;
    Ok((out, keys))
}
pub const TYPES: [&str; 4] = [
    "single_choice",
    "multi_choice",
    "fill_in_blank",
    "detailed_answer",
];
pub fn build(p: &Value, qs: &[Value], teacher: bool, sheet: bool) -> Result<Document> {
    let kind = p["paper_type"].as_str().unwrap_or("exam");
    if !matches!(kind, "exam" | "exam_19" | "quiz") {
        return Err(fail("不支持的试卷模板"));
    }
    let mut d = Document::default();
    let b = &mut d.blocks;
    let title = p["title"].as_str().unwrap_or("数学试卷");
    let subtitle = text(p, "subtitle");
    if title.trim().is_empty() || title.chars().count() > 200 || subtitle.chars().count() > 200 {
        return Err(fail("试卷标题无效"));
    }
    if p["show_secret"].as_bool().unwrap_or(true) && kind != "quiz" {
        b.push(Block::Para(vec![Inline::Text("绝密★启用前".into())]));
    }
    b.push(Block::Title(format!(
        "{title}{}",
        if sheet {
            " 答题卡"
        } else if teacher {
            "（参考答案与解析）"
        } else {
            ""
        }
    )));
    if !subtitle.is_empty() {
        b.push(Block::Para(vec![Inline::Text(subtitle)]));
    }
    let items = p["questions"]
        .as_array()
        .ok_or_else(|| fail("试卷题目无效"))?;
    if items.is_empty() || items.len() > 200 || items.len() != qs.len() {
        return Err(fail("试卷须有 1 至 200 道存在的题目"));
    }
    let mut groups = BTreeMap::<String, Vec<_>>::new();
    let mut seen = BTreeSet::new();
    let mut order = vec![];
    let mut total = 0;
    for (q, it) in qs.iter().zip(items) {
        let id = q["id"].as_i64().ok_or_else(|| fail("题目无效"))?;
        if id <= 0 || Some(id) != item_id(it) || !seen.insert(id) {
            return Err(fail("题目重复、缺失或顺序失效"));
        }
        let score = match it.get("score") {
            None => 5,
            Some(v) => v
                .as_i64()
                .or_else(|| v.as_str()?.parse().ok())
                .filter(|s| (0..=100).contains(s))
                .ok_or_else(|| fail("分值无效"))?,
        };
        total += score;
        let ty = q["question_type"].as_str().unwrap_or("detailed_answer");
        if kind == "exam_19" && !TYPES.contains(&ty) {
            return Err(fail("19 题模板不支持自定义题型"));
        }
        if !groups.contains_key(ty) {
            order.push(ty.to_string());
        }
        groups
            .entry(ty.to_string())
            .or_default()
            .push((q, it, score));
    }
    b.push(Block::Para(vec![Inline::Text(format!(
        "共 {} 题，满分 {} 分。",
        qs.len(),
        total
    ))]));
    if p["show_notice"].as_bool().unwrap_or(true) {
        b.push(Block::Para(vec![Inline::Text(
            "注意事项：请填写姓名与考号，按题号作答。".into(),
        )]));
    }
    let mut preferred = if kind != "exam_19" {
        p["section_order"]
            .as_array()
            .into_iter()
            .flatten()
            .filter_map(Value::as_str)
            .map(str::to_owned)
            .collect()
    } else {
        vec![]
    };
    preferred.extend(TYPES.iter().map(|v| v.to_string()));
    preferred.extend(order);
    let mut num = 1;
    for ty in preferred {
        let Some(group) = groups.remove(&ty) else {
            continue;
        };
        let pos = TYPES.iter().position(|&v| v == ty);
        if kind == "exam_19" {
            let k = pos.unwrap();
            num = [1, 9, 12, 15][k];
            if group.len() > [8, 3, 3, 5][k] {
                return Err(fail("题量超出 19 题固定模板的对应题型范围"));
            }
        }
        let label = pos
            .map(|i| ["单项选择题", "多项选择题", "填空题", "解答题"][i])
            .or_else(|| {
                p["question_types"]
                    .as_array()?
                    .iter()
                    .find(|v| v["value"] == ty)?["label"]
                    .as_str()
            })
            .unwrap_or(&ty);
        b.push(Block::Heading(format!(
            "{label}（{}题，共{}分）",
            group.len(),
            group.iter().map(|x| x.2).sum::<i64>()
        )));
        for (q, it, score) in group {
            let (stem, fill_keys) = blanks(&source_text(q, "content"))?;
            let mut ans = if teacher {
                source_text(q, "answer_markdown")
            } else {
                text(q, "answer_markdown")
            };
            for key in fill_keys {
                ans += &format!("\n\n填空：{key}");
            }
            if stem.len() + ans.len() > 1 << 20 {
                return Err(fail("单题内容过长"));
            }
            let id = q["id"].as_i64().unwrap();
            let local = |mut e: Failure| {
                e.question_id = Some(id);
                e
            };
            b.push(Block::Question(id));
            b.push(Block::Para(vec![Inline::Text(format!(
                "{num}. （{score}分）"
            ))]));
            num += 1;
            if !sheet {
                let mut content = blocks(&stem).map_err(local)?;
                let mut anchored: BTreeSet<_> =
                    ASSET.captures_iter(&stem).map(|c| picture(&c)).collect();
                let mut private: BTreeSet<_> =
                    ASSET.captures_iter(&ans).map(|c| picture(&c)).collect();
                for a in q["answer_tikz_assets"].as_array().into_iter().flatten() {
                    private.insert(text(a, "image_path"));
                }
                let mut has_diagram = stem.contains(r"\begin{tikzpicture}");
                for a in q["content_tikz_assets"].as_array().into_iter().flatten() {
                    let path = text(a, "image_path");
                    let code = text(a, "tikz_code");
                    if !code.trim().is_empty() {
                        has_diagram = true;
                        if let Ok(pic) = diagram(&code) {
                            if !path.is_empty() && anchored.contains(&path) {
                                replace_image(&mut content, &path, &pic);
                            } else {
                                content.push(Block::Para(vec![Inline::Tikz(pic)]));
                            }
                            anchored.insert(path);
                        } else if path.is_empty() {
                            return Err(local(fail("TikZ 超出安全范围且没有已保存预览图")));
                        } else if anchored.insert(path.clone()) {
                            content.push(Block::Para(vec![Inline::Image(path)]));
                        }
                    }
                }
                if !has_diagram && !text(q, "tikz_code").trim().is_empty() && anchored.is_empty() {
                    content.push(Block::Para(vec![Inline::Tikz(
                        diagram(&text(q, "tikz_code")).map_err(local)?,
                    )]));
                }
                for path in q["image_paths"]
                    .as_array()
                    .into_iter()
                    .flatten()
                    .filter_map(Value::as_str)
                {
                    if !private
                        .iter()
                        .any(|a| a.rsplit('/').next() == path.rsplit('/').next())
                        && anchored.insert(path.to_owned())
                    {
                        content.push(Block::Para(vec![Inline::Image(path.to_owned())]));
                    }
                }
                // Per-image overrides bind to the original upload key, not to
                // generated filenames; keep inline content and table cells anchored.
                let global = it["figure_size"]
                    .as_str()
                    .or(q["figure_size"].as_str())
                    .unwrap_or("auto");
                let align = it["figure_align"]
                    .as_str()
                    .or(q["figure_align"].as_str())
                    .unwrap_or("right");
                let canonical_align = |a: &str| match a {
                    "left" | "bottom_left" => "left",
                    "right" | "bottom_right" => "right",
                    _ => "center",
                };
                let layout = |path: &str| {
                    &q["image_layouts"][path
                        .strip_prefix("/static/uploads/")
                        .or_else(|| path.strip_prefix("static/uploads/"))
                        .unwrap_or(path)]
                };
                let size = |path: &str| match layout(path)["size"].as_str().unwrap_or(global) {
                    "small" => 5.0,
                    "medium" => 8.0,
                    "large" => 10.5,
                    _ => 5.0,
                };
                let mut arranged = vec![];
                for block in content {
                    if let Block::Para(v) = block {
                        let alone = v.len() == 1;
                        let mut run = vec![];
                        for item in v {
                            if let Inline::Image(path) = &item {
                                let l = layout(path);
                                if alone || l.is_object() {
                                    if !run.is_empty() {
                                        arranged.push(Block::Para(std::mem::take(&mut run)));
                                    }
                                    arranged.push(Block::Figure(
                                        canonical_align(l["align"].as_str().unwrap_or(align)),
                                        vec![item],
                                    ));
                                    continue;
                                }
                            }
                            run.push(item);
                        }
                        if !run.is_empty() {
                            arranged.push(Block::Para(run));
                        }
                    } else {
                        arranged.push(block);
                    }
                }
                super::render::visit(&mut arranged, |i| {
                    if let Inline::Image(path) = i {
                        *path = format!("{}|{path}", size(path));
                    }
                });
                b.extend(arranged);
                if teacher {
                    b.push(Block::Heading("参考答案与解析".into()));
                    let mut answer = blocks(&ans).map_err(local)?;
                    for a in q["answer_tikz_assets"].as_array().into_iter().flatten() {
                        let path = text(a, "image_path");
                        let code = text(a, "tikz_code");
                        let anchored = ASSET.captures_iter(&ans).any(|c| picture(&c) == path);
                        if let Ok(pic) = diagram(&code) {
                            if anchored {
                                replace_image(&mut answer, &path, &pic);
                            } else {
                                answer.push(Block::Para(vec![Inline::Tikz(pic)]));
                            }
                        } else if !anchored && !path.is_empty() {
                            answer.push(Block::Para(vec![Inline::Image(path)]));
                        } else if !code.is_empty() && path.is_empty() {
                            return Err(local(fail("答案图没有可用预览")));
                        }
                    }
                    b.extend(answer);
                }
            }
            if !teacher && (sheet || !matches!(pos, Some(0..=2))) {
                let cm = if let Some(n) = it.get("solution_space_lines").filter(|v| !v.is_null()) {
                    n.as_u64()
                        .filter(|n| *n <= 51)
                        .ok_or_else(|| local(fail("留白须为 0 至 51 行")))?
                        as f64
                        * 0.57785
                } else {
                    it["solution_space"]
                        .as_f64()
                        .or_else(|| p["solution_space_default"].as_f64())
                        .unwrap_or(if sheet {
                            2.
                        } else if kind == "exam_19" {
                            0.
                        } else {
                            7.
                        })
                        .clamp(0., 30.)
                };
                if sheet && matches!(pos, Some(0 | 1)) {
                    b.push(Block::Para(vec![Inline::Text(
                        "［A］　［B］　［C］　［D］".into(),
                    )]));
                } else {
                    b.push(Block::Space(cm));
                }
            }
        }
    }
    Ok(d)
}
fn replace_image(blocks: &mut [Block], path: &str, code: &str) {
    super::render::visit(blocks, |i| {
        if matches!(i,Inline::Image(s) if s==path) {
            *i = Inline::Tikz(code.into());
        }
    });
}
pub fn item_id(it: &Value) -> Option<i64> {
    it["id"]
        .as_i64()
        .or_else(|| it["id"].as_str()?.trim().parse().ok())
        .filter(|i| *i > 0)
}
