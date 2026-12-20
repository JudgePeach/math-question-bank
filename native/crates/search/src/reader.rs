//! Parameterized, read-only question listing over an existing schema-16 bank.
//! The caller owns a query-only connection and a stable read transaction.
use rusqlite::{types::Value, Connection, OptionalExtension, Row};
use serde::{Deserialize, Serialize};
use serde_json::{Map, Number, Value as Json};
use std::{collections::HashSet, sync::OnceLock};

const SEARCH_FIELDS: &[&str] = &[
    "category_compulsory",
    "category_chapter",
    "category_knowledge",
    "content",
    "source",
    "tags",
    "answer_markdown",
    "review",
];
const RULE_FIELDS: &[&str] = &[
    "all",
    "content",
    "answer_markdown",
    "review",
    "source",
    "tags",
];
const IMAGE_FIELDS: &[&str] = &["content", "answer_markdown", "review"];
const MAX_WEB_KEYWORD_BYTES: usize = 32_768; // same ceiling as the native request URL
const MAX_SEARCH_RULES: usize = 8;
const MAX_RULE_KEYWORD: usize = 64;
const SQLITE_MAX_INTEGER: u64 = i64::MAX as u64;
const SEARCH_FN: &str = "mathbank_search_text";
static IMAGE_RE: OnceLock<regex::Regex> = OnceLock::new();
static INLINE_CODE_RE: OnceLock<regex::Regex> = OnceLock::new();
static BLOCK_RE: OnceLock<regex::Regex> = OnceLock::new();
static HTML_RE: OnceLock<regex::Regex> = OnceLock::new();
static HTML_ATTR_RE: OnceLock<regex::Regex> = OnceLock::new();

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq)]
#[serde(deny_unknown_fields)]
pub struct SearchRule {
    pub field: String,
    pub operator: String,
    pub keyword: String,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(default)]
pub struct Query {
    pub page: u32,
    pub page_size: u32,
    pub query: String,
    pub search_rules: Vec<SearchRule>,
    pub source: String,
    pub question_type: String,
    pub difficulty: String,
    pub compulsory: String,
    pub chapter: String,
    pub knowledge: String,
    pub include_sub_knowledge: bool,
    pub sub_knowledge: Vec<Json>,
    pub sub_knowledge_mode: String,
    pub version_code: String,
    pub active_version_code: String,
    pub knowledge_point_codes: Vec<String>,
    pub knowledge_query: String,
    pub knowledge_point_mode: String,
    pub knowledge_point_role: String,
    pub knowledge_point_status: String,
    pub knowledge_point_unlabeled: bool,
    pub related_to: Option<i64>,
    /// `asc`, `desc`, `id_asc`, or `id_desc`.
    pub sort: String,
}

impl Default for Query {
    fn default() -> Self {
        Self {
            page: 1,
            page_size: 20,
            query: String::new(),
            search_rules: Vec::new(),
            source: String::new(),
            question_type: String::new(),
            difficulty: String::new(),
            compulsory: String::new(),
            chapter: String::new(),
            knowledge: String::new(),
            include_sub_knowledge: false,
            sub_knowledge: Vec::new(),
            sub_knowledge_mode: "any".into(),
            version_code: String::new(),
            active_version_code: "A".into(),
            knowledge_point_codes: Vec::new(),
            knowledge_query: String::new(),
            knowledge_point_mode: "any".into(),
            knowledge_point_role: "main".into(),
            knowledge_point_status: "all".into(),
            knowledge_point_unlabeled: false,
            related_to: None,
            sort: "desc".into(),
        }
    }
}

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq)]
pub struct Page {
    pub items: Vec<Json>,
    pub total: u64,
    pub page: u32,
    pub page_size: u32,
    pub total_pages: u64,
}

fn invalid(message: &str) -> rusqlite::Error {
    rusqlite::Error::InvalidParameterName(message.into())
}

fn escaped_like(value: &str) -> String {
    format!(
        "%{}%",
        value
            .replace('\\', "\\\\")
            .replace('%', "\\%")
            .replace('_', "\\_")
    )
}

// Python str.split()/strip() also recognize these four information separators.
// Use this only at web boundaries; Agent and its CLI retain Rust's old trim.
pub(crate) fn browser_whitespace(c: char) -> bool {
    c.is_whitespace() || matches!(c, '\u{1c}'..='\u{1f}')
}

fn literal_disjunction(
    cols: &HashSet<String>,
    fields: &[&str],
    keyword: &str,
    mask_images: bool,
    params: &mut Vec<Value>,
) -> Vec<String> {
    let mut ors = Vec::new();
    let pattern = escaped_like(keyword);
    for field in fields {
        if !cols.contains(*field) {
            continue;
        }
        let raw = format!("q.{field} LIKE ? ESCAPE '\\'");
        params.push(Value::Text(pattern.clone()));
        if mask_images && IMAGE_FIELDS.contains(field) {
            ors.push(format!(
                "CASE WHEN {raw} THEN {SEARCH_FN}(q.{field}) LIKE ? ESCAPE '\\' ELSE 0 END"
            ));
            params.push(Value::Text(pattern.clone()));
        } else {
            ors.push(raw);
        }
    }
    ors
}

fn quick_web_terms(
    cols: &HashSet<String>,
    keyword: &str,
    clauses: &mut Vec<String>,
    params: &mut Vec<Value>,
) -> rusqlite::Result<()> {
    let fields = &RULE_FIELDS[1..];
    let mut seen = HashSet::new();
    let terms: Vec<_> = keyword
        .split(browser_whitespace)
        .filter(|term| !term.is_empty() && seen.insert(*term))
        .collect();
    for term in terms.iter().take(MAX_SEARCH_RULES) {
        let alternatives = literal_disjunction(cols, fields, term, true, params);
        clauses.push(if alternatives.is_empty() {
            "0=1".to_owned()
        } else {
            format!("({})", alternatives.join(" OR "))
        });
    }
    if terms.len() > MAX_SEARCH_RULES {
        let tail = serde_json::to_string(&terms[MAX_SEARCH_RULES..])
            .map_err(|_| invalid("invalid quick search terms"))?;
        params.push(Value::Text(tail));
        let mut missing = vec!["1=1".to_owned()];
        for field in fields.iter().filter(|field| cols.contains(**field)) {
            let col = if IMAGE_FIELDS.contains(field) {
                format!("{SEARCH_FN}(q.{field})")
            } else {
                format!("q.{field}")
            };
            missing.push(format!(
                "instr(lower(coalesce({col},'')), lower(tail.value)) = 0"
            ));
        }
        clauses.push(format!(
            "NOT EXISTS(SELECT 1 FROM json_each(?) AS tail WHERE {})",
            missing.join(" AND ")
        ));
    }
    Ok(())
}

fn escaped(value: &str, at: usize) -> bool {
    let bytes = value.as_bytes();
    let mut pos = at;
    let mut count = 0;
    while pos > 0 && bytes[pos - 1] == b'\\' {
        count += 1;
        pos -= 1;
    }
    count % 2 == 1
}

fn mask_ranges(value: &str, search: bool) -> Vec<(usize, usize)> {
    let mut ranges = Vec::new();
    let block = BLOCK_RE.get_or_init(|| {
        regex::Regex::new(r"(?is)<!--.*?(?:-->|$)|<(pre|code)\b[^>]*>.*?(?:</(pre|code)\s*>|$)")
            .unwrap()
    });
    ranges.extend(block.find_iter(value).map(|m| (m.start(), m.end())));
    static TEX: OnceLock<regex::Regex> = OnceLock::new();
    let tex_blocks = TEX.get_or_init(|| {
        regex::Regex::new(
            r"\\begin\s*\{(?P<kind>verbatim\*?|Verbatim\*?|lstlisting|minted|tikzpicture)\}",
        )
        .unwrap()
    });
    for start in tex_blocks.captures_iter(value) {
        let whole = start.get(0).unwrap();
        if literal_at(&ranges, whole.start()) {
            continue;
        }
        let kind = start.name("kind").unwrap().as_str();
        let close = format!(r"\end{{{kind}}}");
        let end = value[whole.end()..]
            .find(&close)
            .map(|pos| whole.end() + pos + close.len())
            .unwrap_or(value.len());
        ranges.push((whole.start(), end));
    }
    static FENCES: OnceLock<regex::Regex> = OnceLock::new();
    let fences = FENCES
        .get_or_init(|| regex::Regex::new(r"(?m)^ {0,3}(`{3,}|~{3,})[^\r\n]*(?:\r?\n|$)").unwrap());
    let mut opened: Option<(usize, u8, usize)> = None;
    for m in fences.captures_iter(value) {
        let whole = m.get(0).unwrap();
        if ranges
            .iter()
            .any(|(a, b)| *a <= whole.start() && whole.start() < *b)
        {
            continue;
        }
        let mark = m.get(1).unwrap().as_str().as_bytes();
        match opened {
            None => opened = Some((whole.start(), mark[0], mark.len())),
            Some((start, ch, width))
                if mark[0] == ch
                    && mark.len() >= width
                    && whole.as_str().trim().len() == mark.len() =>
            {
                ranges.push((start, whole.end()));
                opened = None;
            }
            _ => {}
        }
    }
    if let Some((start, _, _)) = opened {
        ranges.push((start, value.len()));
    }
    let inline = INLINE_CODE_RE.get_or_init(|| regex::Regex::new(r"`+").unwrap());
    let mut ticks = Vec::<(usize, usize)>::new();
    let marks = inline.find_iter(value).collect::<Vec<_>>();
    let mut i = 0;
    while i < marks.len() {
        let start = marks[i];
        i += 1;
        if ranges
            .iter()
            .any(|(a, b)| *a <= start.start() && start.start() < *b)
            || escaped(value, start.start())
        {
            continue;
        }
        let width = start.end() - start.start();
        if let Some(end) = marks[i..].iter().find(|m| m.end() - m.start() == width) {
            ticks.push((start.start(), end.end()));
            while i < marks.len() && marks[i].start() < end.end() {
                i += 1;
            }
        }
    }
    ranges.extend(ticks);
    static VERB: OnceLock<regex::Regex> = OnceLock::new();
    let verb = VERB.get_or_init(|| {
        regex::Regex::new(r"\\(verb|Verb|lstinline|mintinline|detokenize|url|path)\b\*?[ \t]*")
            .unwrap()
    });
    for token in verb.captures_iter(value) {
        let m = token.get(0).unwrap();
        if literal_at(&ranges, m.start()) || escaped(value, m.start()) {
            continue;
        }
        let mut rest = &value[m.end()..];
        if matches!(&token[1], "Verb" | "lstinline" | "mintinline") && rest.starts_with('[') {
            rest = rest.split_once(']').map_or("", |(_, r)| r.trim_start());
        }
        if &token[1] == "mintinline" && rest.starts_with('{') {
            rest = rest.split_once('}').map_or("", |(_, r)| r.trim_start());
        }
        let Some(ch) = rest.chars().next() else {
            continue;
        };
        if ch.is_alphanumeric() || ch.is_whitespace() {
            continue;
        }
        let end = if ch == '{' && !matches!(&token[1], "verb" | "Verb") {
            let mut depth = 0;
            rest.char_indices()
                .find_map(|(i, c)| {
                    if !escaped(rest, i) {
                        if c == '{' {
                            depth += 1;
                        }
                        if c == '}' {
                            depth -= 1;
                            if depth == 0 {
                                return Some(i + 1);
                            }
                        }
                    }
                    None
                })
                .unwrap_or(rest.len())
        } else {
            rest.char_indices()
                .skip(1)
                .find_map(|(i, c)| (c == ch || c == '\n').then_some(i + c.len_utf8()))
                .unwrap_or(rest.len())
        };
        ranges.push((m.start(), value.len() - rest.len() + end));
    }
    let mut blank = true;
    let mut code = false;
    let mut list_indent = 0;
    static LIST: OnceLock<regex::Regex> = OnceLock::new();
    let list = LIST.get_or_init(|| regex::Regex::new(r"^(?:[-+*]|\d{1,9}[.)])[ \t]+").unwrap());
    for (offset, line) in value.split_inclusive('\n').scan(0usize, |offset, line| {
        let start = *offset;
        *offset += line.len();
        Some((start, line))
    }) {
        if search {
            if line.trim().is_empty() {
                blank = true;
                continue;
            }
            let indent = line
                .chars()
                .take_while(|c| matches!(c, ' ' | '\t'))
                .fold(0, |n, c| if c == '\t' { n + 4 - n % 4 } else { n + 1 });
            code = indent >= list_indent + 4 && (blank || code);
            if code {
                ranges.push((offset, offset + line.len()));
            } else if let Some(marker) = list.find(line.trim_start()) {
                list_indent = indent + marker.end();
            } else if indent < 4 {
                list_indent = 0;
            }
            blank = false;
        } else if let Some((percent, _)) = line
            .match_indices('%')
            .find(|(i, _)| !escaped(line, *i) && !literal_at(&ranges, offset + *i))
        {
            ranges.push((offset + percent, offset + line.len()));
        }
    }
    ranges.sort_unstable();
    ranges
}

fn literal_at(ranges: &[(usize, usize)], pos: usize) -> bool {
    ranges.iter().any(|(a, b)| *a <= pos && pos < *b)
}

/// Blank only real image URI attributes/destinations while retaining Markdown
/// alt text, HTML text, and code samples for literal keyword matching.
fn searchable_text(value: &str) -> String {
    let mut result = value.to_owned();
    for (start, end) in image_spans(value, true).into_iter().rev() {
        result.replace_range(start..end, &" ".repeat(value[start..end].chars().count()));
    }
    result
}

pub fn image_spans(value: &str, search: bool) -> Vec<(usize, usize)> {
    let mut spans = Vec::new();
    if !value.contains("![") && !value.contains('\\') && !value.contains('<') {
        return spans;
    }
    let literals = mask_ranges(value, search);
    let image = IMAGE_RE.get_or_init(|| regex::Regex::new(
        r#"(?is)!\[(?:\\.|[^\]\\])*\]\(\s*(?:<(?P<angle>[^>\n]+)>|(?P<markdown>[^\s)]+))(?:[ \t]+[^)\n]*)?\s*\)|\\includegraphics\*?\s*(?:\[[^\]]*\]\s*)?\{(?P<latex>[^{}]+)\}|<img\b[^>]*?\bsrc\s*=\s*(?:"(?P<hd>[^"]+)"|'(?P<hs>[^']+)'|(?P<hb>[^\s>]+))[^>]*>"#,
    ).unwrap());
    for m in image.captures_iter(value) {
        let whole = m.get(0).unwrap();
        if literal_at(&literals, whole.start()) || escaped(value, whole.start()) {
            continue;
        }
        let target = ["angle", "markdown", "latex", "hd", "hs", "hb"]
            .iter()
            .find_map(|name| m.name(name));
        if let Some(target) = target {
            if search
                && (whole.as_str().starts_with('<')
                    || m.name("markdown").is_some_and(|t| t.as_str().contains('(')))
            {
                continue;
            }
            let path = target.as_str();
            if !path.trim().is_empty() {
                spans.push((
                    target.start() + path.len() - path.trim_start().len(),
                    target.start() + path.trim_end().len(),
                ));
            }
        }
    }
    if !search {
        return spans;
    }
    // Also mask srcset values, including srcset-only tags. Keep this narrow so
    // attributes such as alt/title remain searchable.
    let html = HTML_RE
        .get_or_init(|| regex::Regex::new(r#"(?is)<img\b(?:[^>"']|"[^"]*"|'[^']*')*>"#).unwrap());
    let attr = HTML_ATTR_RE.get_or_init(|| {
        regex::Regex::new(
        r#"(?is)(?P<name>[^\s=/>]+)(?:\s*=\s*(?:"(?P<d>[^"]*)"|'(?P<s>[^']*)'|(?P<b>[^\s>]+)))?"#,
    ).unwrap()
    });
    for tag in html.find_iter(value) {
        if literal_at(&literals, tag.start()) || escaped(value, tag.start()) {
            continue;
        }
        let tag_text = tag.as_str();
        for cap in attr.captures_iter(&tag_text[4..tag_text.len() - 1]) {
            if cap.name("name").is_some_and(|name| {
                name.as_str().eq_ignore_ascii_case("srcset")
                    || name.as_str().eq_ignore_ascii_case("src")
            }) {
                if let Some(target) = ["d", "s", "b"].iter().find_map(|name| cap.name(name)) {
                    let base = tag.start() + 4;
                    let start = base + target.start();
                    let end = base + target.end();
                    spans.push((start, end));
                }
            }
        }
    }
    spans.sort_unstable();
    let mut last = 0;
    spans.retain(|&(start, end)| {
        if start < last {
            return false;
        }
        last = end;
        true
    });
    spans
}

fn register_search_function(conn: &Connection) -> rusqlite::Result<()> {
    conn.create_scalar_function(
        SEARCH_FN,
        1,
        rusqlite::functions::FunctionFlags::SQLITE_DETERMINISTIC
            | rusqlite::functions::FunctionFlags::SQLITE_UTF8,
        |ctx| {
            let value = ctx.get::<Option<String>>(0)?;
            Ok(value.map(|s| searchable_text(&s)))
        },
    )
}

fn schema(conn: &Connection) -> rusqlite::Result<(HashSet<String>, HashSet<String>)> {
    let tables = {
        let mut stmt = conn.prepare("SELECT name FROM sqlite_master WHERE type='table'")?;
        let rows = stmt.query_map([], |r| r.get::<_, String>(0))?;
        rows.collect::<Result<HashSet<_>, _>>()?
    };
    let cols = {
        let mut stmt = conn.prepare("PRAGMA table_info(questions)")?;
        let rows = stmt.query_map([], |r| r.get::<_, String>(1))?;
        rows.collect::<Result<HashSet<_>, _>>()?
    };
    if !tables.contains("questions") || !cols.contains("id") || !cols.contains("content") {
        return Err(invalid("incompatible question schema"));
    }
    Ok((tables, cols))
}

fn push(clauses: &mut Vec<String>, params: &mut Vec<Value>, sql: String, value: impl Into<Value>) {
    clauses.push(sql);
    params.push(value.into());
}

fn build(
    conn: &Connection,
    q: &Query,
    agent: bool,
    resolved: &[Json],
) -> rusqlite::Result<(String, Vec<Value>, String)> {
    if q.page == 0 || q.page_size == 0 || q.page_size > 100 {
        return Err(invalid("page must be 1.., page_size must be 1..100"));
    }
    validate_search_rules(&q.search_rules)?;
    if q.include_sub_knowledge
        || !q.sub_knowledge.is_empty()
        || !matches!(q.sub_knowledge_mode.as_str(), "any" | "all")
    {
        return Err(invalid("sub-knowledge is historical evidence only"));
    }
    if q.knowledge_point_codes.len() > 64
        || !["any", "all"].contains(&q.knowledge_point_mode.as_str())
        || !["main", "auxiliary", "all"].contains(&q.knowledge_point_role.as_str())
        || !["all", "confirmed", "suggested"].contains(&q.knowledge_point_status.as_str())
        || (!agent
            && q.knowledge_point_codes.iter().any(|code| {
                code.trim_matches(browser_whitespace).is_empty()
                    || code.chars().count() > 100
                    || code.contains('\0')
            }))
    {
        return Err(invalid("invalid knowledge point filter"));
    }
    let (_, cols) = schema(conn)?;
    let mut clauses = Vec::new();
    let mut params = Vec::<Value>::new();
    let keyword = if agent {
        q.query.trim()
    } else {
        if q.query.len() > MAX_WEB_KEYWORD_BYTES {
            return Err(invalid("quick search exceeds request ceiling"));
        }
        q.query.trim_matches(browser_whitespace)
    };
    if !keyword.is_empty() {
        let sequence = if agent { None } else { parse_sequence(keyword) };
        if let Some((number, true)) = sequence {
            if let Some(id) = sequence_target(conn, cols.contains("display_order"), number)? {
                push(&mut clauses, &mut params, "q.id=?".into(), id);
            } else {
                clauses.push("0=1".into());
            }
        } else if !agent && sequence.is_none() {
            quick_web_terms(&cols, keyword, &mut clauses, &mut params)?;
        } else {
            let mut ors = literal_disjunction(
                &cols,
                if agent {
                    SEARCH_FIELDS
                } else {
                    &RULE_FIELDS[1..]
                },
                keyword,
                !agent,
                &mut params,
            );
            if let Some((number, false)) = sequence {
                if let Some(id) = sequence_target(conn, cols.contains("display_order"), number)? {
                    ors.push("q.id=?".into());
                    params.push(Value::Integer(id));
                }
            }
            if !ors.is_empty() {
                clauses.push(format!("({})", ors.join(" OR ")));
            }
        }
    }
    let mut needs_search_function = false;
    for rule in &q.search_rules {
        let fields = if rule.field == "all" {
            &RULE_FIELDS[1..]
        } else {
            &[rule.field.as_str()]
        };
        needs_search_function |= fields
            .iter()
            .any(|field| IMAGE_FIELDS.contains(field) && cols.contains(*field));
        let ors = literal_disjunction(&cols, fields, rule.keyword.trim(), true, &mut params);
        let matched = if ors.is_empty() {
            "0".to_owned()
        } else {
            format!("({})", ors.join(" OR "))
        };
        clauses.push(if rule.operator == "exclude" {
            format!("NOT COALESCE({matched},0)")
        } else {
            format!("COALESCE({matched},0)")
        });
    }
    if !agent
        && !keyword.is_empty()
        && !parse_sequence(keyword).is_some_and(|(_, exact)| exact)
        && IMAGE_FIELDS.iter().any(|field| cols.contains(*field))
    {
        needs_search_function = true;
    }
    if needs_search_function {
        register_search_function(conn)?;
    }
    for (field, value) in [
        ("source", q.source.trim()),
        ("question_type", q.question_type.trim()),
        ("difficulty", q.difficulty.trim()),
    ] {
        if !value.is_empty() && cols.contains(field) {
            if field == "source" {
                push(
                    &mut clauses,
                    &mut params,
                    if agent {
                        format!("q.{field} LIKE ? ESCAPE '\\'")
                    } else {
                        format!("q.{field} LIKE ?")
                    },
                    if agent {
                        escaped_like(value)
                    } else {
                        format!("%{value}%")
                    },
                );
            } else {
                push(
                    &mut clauses,
                    &mut params,
                    format!("q.{field}=?"),
                    value.to_owned(),
                );
            }
        }
    }
    let curriculum = [
        ("compulsory", q.compulsory.trim()),
        ("chapter", q.chapter.trim()),
        ("knowledge", q.knowledge.trim()),
    ]
    .into_iter()
    .filter(|(_, v)| !v.is_empty())
    .collect::<Vec<_>>();
    let version = if q.version_code.trim().is_empty() {
        q.active_version_code.trim()
    } else {
        q.version_code.trim()
    };
    if !curriculum.is_empty()
        && !version.is_empty()
        && version.eq_ignore_ascii_case(q.active_version_code.trim())
    {
        for (field, value) in &curriculum {
            let col = format!("category_{field}");
            if cols.contains(&col) {
                push(
                    &mut clauses,
                    &mut params,
                    format!("q.{col}=?"),
                    (*value).to_owned(),
                );
            }
        }
    } else if !curriculum.is_empty() {
        if conn
            .query_row(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='question_curriculums'",
                [],
                |r| r.get::<_, i64>(0),
            )
            .optional()?
            .is_none()
        {
            return Err(invalid("requested curriculum mapping is unavailable"));
        }
        let mut parts = vec!["c.question_id=q.id".to_owned()];
        push(
            &mut parts,
            &mut params,
            "c.version_code=?".into(),
            version.to_owned(),
        );
        for (field, value) in curriculum {
            push(
                &mut parts,
                &mut params,
                format!("c.{field}=?"),
                value.to_owned(),
            );
        }
        clauses.push(format!(
            "EXISTS(SELECT 1 FROM question_curriculums c WHERE {})",
            parts.join(" AND ")
        ));
    }
    if !q.knowledge_point_codes.is_empty() || q.knowledge_point_unlabeled {
        if q.knowledge_point_unlabeled && !q.knowledge_point_codes.is_empty() {
            return Err(invalid(
                "unlabeled and explicit knowledge point filters cannot be combined",
            ));
        }
        if q.knowledge_point_unlabeled {
            let status = if q.knowledge_point_status == "confirmed" {
                " AND status='confirmed'"
            } else if q.knowledge_point_status == "suggested" {
                " AND status='suggested'"
            } else {
                ""
            };
            clauses.push(format!("NOT EXISTS(SELECT 1 FROM question_knowledge_points r WHERE r.question_id=q.id{status})"));
        } else if !agent {
            // This matches the upstream indexed relation query: trim and
            // deduplicate literal codes before counting DISTINCT hits in ALL.
            let mut seen = HashSet::new();
            let codes: Vec<_> = q
                .knowledge_point_codes
                .iter()
                .map(|code| code.trim_matches(browser_whitespace))
                .filter(|code| seen.insert(*code))
                .collect();
            let marks = std::iter::repeat_n("?", codes.len())
                .collect::<Vec<_>>()
                .join(",");
            let mut restrictions = vec![format!("r.point_code IN ({marks})")];
            params.extend(codes.iter().map(|code| Value::Text((*code).to_owned())));
            for (column, scope) in [
                ("role", &q.knowledge_point_role),
                ("status", &q.knowledge_point_status),
            ] {
                if scope != "all" {
                    restrictions.push(format!("r.{column}=?"));
                    params.push(Value::Text(scope.clone()));
                }
            }
            let group = if q.knowledge_point_mode == "all" {
                params.push(Value::Integer(codes.len() as i64));
                " GROUP BY r.question_id HAVING count(DISTINCT r.point_code)=?"
            } else {
                ""
            };
            clauses.push(format!(
                "q.id IN (SELECT r.question_id FROM question_knowledge_points r WHERE {}{group})",
                restrictions.join(" AND ")
            ));
        } else {
            let mut restrictions = vec![];
            for code in &q.knowledge_point_codes {
                let mut p = vec!["r.question_id=q.id".to_owned(), "r.point_code=?".into()];
                params.push(Value::Text(crate::catalog::canonical_code(code.trim())));
                if q.knowledge_point_role != "all" {
                    p.push("r.role=?".into());
                    params.push(Value::Text(q.knowledge_point_role.clone()));
                }
                if q.knowledge_point_status != "all" {
                    p.push("r.status=?".into());
                    params.push(Value::Text(q.knowledge_point_status.clone()));
                }
                restrictions.push(format!(
                    "EXISTS(SELECT 1 FROM question_knowledge_points r WHERE {})",
                    p.join(" AND ")
                ));
            }
            clauses.push(if q.knowledge_point_mode == "all" {
                restrictions.join(" AND ")
            } else {
                format!("({})", restrictions.join(" OR "))
            });
        }
    }
    if !q.knowledge_query.trim().is_empty() {
        if resolved.is_empty() {
            clauses.push("0=1".into());
        } else {
            let marks = std::iter::repeat_n("?", resolved.len())
                .collect::<Vec<_>>()
                .join(",");
            let mut terms = vec![format!("r.point_code IN ({marks})")];
            for point in resolved {
                params.push(Value::Text(
                    point["code"]
                        .as_str()
                        .ok_or_else(|| invalid("invalid point"))?
                        .to_owned(),
                ));
            }
            for (field, value) in [
                ("role", &q.knowledge_point_role),
                ("status", &q.knowledge_point_status),
            ] {
                if value != "all" {
                    terms.push(format!("r.{field}=?"));
                    params.push(Value::Text(value.clone()));
                }
            }
            clauses.push(format!(
                "EXISTS(SELECT 1 FROM question_knowledge_points r WHERE r.question_id=q.id AND {})",
                terms.join(" AND ")
            ));
        }
    }
    if let Some(id) = q.related_to {
        if id < 1 {
            return Err(invalid("related_to must be positive"));
        }
        let group: Option<String> = conn
            .query_row(
                "SELECT association_group_id FROM questions WHERE id=?",
                [id],
                |r| r.get(0),
            )
            .optional()?
            .flatten();
        if let Some(group) = group.map(|g| g.trim().to_owned()).filter(|s| !s.is_empty()) {
            push(
                &mut clauses,
                &mut params,
                "q.association_group_id=?".into(),
                group,
            );
            clauses.push("q.id!=?".into());
            params.push(Value::Integer(id));
        } else {
            clauses.push("0=1".into());
        }
    }
    let where_sql = if clauses.is_empty() {
        "1=1".into()
    } else {
        clauses.join(" AND ")
    };
    let order = match q.sort.as_str() {
        "asc" | "desc" => {
            let dir = if q.sort == "asc" { "ASC" } else { "DESC" };
            if cols.contains("display_order")
                && conn
                    .query_row(
                        "SELECT 1 FROM questions WHERE display_order IS NOT NULL LIMIT 1",
                        [],
                        |_| Ok(()),
                    )
                    .optional()?
                    .is_some()
            {
                if conn.query_row(
                    "SELECT EXISTS(SELECT 1 FROM questions WHERE display_order IS NULL)",
                    [],
                    |r| r.get::<_, bool>(0),
                )? {
                    format!("COALESCE(q.display_order,q.id) {dir},q.id {dir}")
                } else {
                    format!("q.display_order {dir},q.id {dir}")
                }
            } else if cols.contains("created_at") {
                format!("q.created_at {dir},q.id {dir}")
            } else {
                format!("q.id {dir}")
            }
        }
        "id_asc" => "q.id ASC".into(),
        "id_desc" => "q.id DESC".into(),
        _ => return Err(invalid("unsupported sort")),
    };
    Ok((where_sql, params, order))
}

fn validate_search_rules(rules: &[SearchRule]) -> rusqlite::Result<()> {
    if rules.len() > MAX_SEARCH_RULES {
        return Err(invalid("at most 8 search rules are supported"));
    }
    for rule in rules {
        let keyword = rule.keyword.trim();
        if !RULE_FIELDS.contains(&rule.field.as_str())
            || !["include", "exclude"].contains(&rule.operator.as_str())
            || keyword.chars().count() == 0
            || keyword.chars().count() > MAX_RULE_KEYWORD
            || keyword.contains('\0')
        {
            return Err(invalid("invalid search rule"));
        }
    }
    Ok(())
}

fn parse_sequence(value: &str) -> Option<(u64, bool)> {
    let (exact, digits) = if let Some(digits) = value.strip_prefix('#') {
        (true, digits)
    } else {
        (false, value)
    };
    if digits.is_empty() || !digits.bytes().all(|b| b.is_ascii_digit()) {
        return None;
    }
    let significant = digits.trim_start_matches('0');
    let number = if significant.is_empty() {
        0
    } else if significant.len() <= 19 {
        significant.parse::<u64>().ok()?
    } else {
        0
    };
    Some((number, exact))
}

fn sequence_target(
    conn: &Connection,
    custom_order: bool,
    number: u64,
) -> rusqlite::Result<Option<i64>> {
    if number == 0 || number > SQLITE_MAX_INTEGER {
        return Ok(None);
    }
    let order = if custom_order
        && conn
            .query_row(
                "SELECT 1 FROM questions WHERE display_order IS NOT NULL LIMIT 1",
                [],
                |_| Ok(()),
            )
            .optional()?
            .is_some()
    {
        "COALESCE(display_order,id),id"
    } else {
        "id"
    };
    conn.query_row(
        &format!("SELECT id FROM questions ORDER BY {order} LIMIT 1 OFFSET ?"),
        [i64::try_from(number - 1).unwrap_or(i64::MAX)],
        |row| row.get(0),
    )
    .optional()
}

/// Reuse the web reader's parameterized predicates before stratified paper sampling.
/// Identifiers are fixed here, and user inputs remain separate SQLite parameters.
pub fn paper_filter(conn: &Connection, query: &Query) -> rusqlite::Result<(String, Vec<Value>)> {
    let resolved = resolve_points(conn, query)?;
    let (sql, params, _) = build(conn, query, false, &resolved)?;
    Ok((sql, params))
}

pub fn list(conn: &Connection, query: &Query) -> rusqlite::Result<Page> {
    let resolved = resolve_points(conn, query)?;
    page(conn, query, false, &resolved, None)
}

/// Secondary database is private to a single pinned read transaction. Dropping
/// this object discards its contentless index. The primary DB stays query-only.
pub struct IndexedReader {
    bank: mathbank_storage::readonly::ReadOnlyDatabase,
    index: Connection,
}

impl IndexedReader {
    pub fn rebuild(bank: mathbank_storage::readonly::ReadOnlyDatabase) -> rusqlite::Result<Self> {
        let mut index = Connection::open_in_memory()?;
        index.execute_batch(
            "CREATE VIRTUAL TABLE candidates USING fts5(body,content='',tokenize='trigram')",
        )?;
        let tx = index.transaction()?;
        {
            let mut insert = tx.prepare("INSERT INTO candidates(rowid,body) VALUES(?,?)")?;
            let projection = SEARCH_FIELDS
                .iter()
                .map(|field| format!("coalesce({field},'')"))
                .collect::<Vec<_>>()
                .join(" || char(10) || ");
            let mut read = bank
                .connection()
                .prepare(&format!("SELECT id,{projection} FROM questions"))?;
            let mut rows = read.query([])?;
            while let Some(row) = rows.next()? {
                let text = row.get::<_, String>(1)?;
                if text.contains('\0') {
                    return Err(invalid("cannot index embedded NUL"));
                }
                insert.execute(rusqlite::params![row.get::<_, i64>(0)?, text])?;
            }
        }
        tx.commit()?;
        index.pragma_update(None, "query_only", true)?;
        Ok(Self { bank, index })
    }

    fn candidates(&self, q: &Query) -> rusqlite::Result<Option<String>> {
        let term = q.query.trim();
        if !(3..=128).contains(&term.chars().count())
            || !term.chars().all(char::is_alphanumeric)
            || parse_sequence(term).is_some()
        {
            return Ok(None);
        }
        let mut find = self
            .index
            .prepare("SELECT rowid FROM candidates WHERE candidates MATCH ? LIMIT 8193")?;
        let ids = find
            .query_map([format!("\"{term}\"")], |r| r.get::<_, i64>(0))?
            .collect::<Result<Vec<_>, _>>()?;
        if ids.len() > 8192 {
            return Ok(None);
        }
        Ok(Some(
            serde_json::to_string(&ids).map_err(|_| invalid("candidate ids"))?,
        ))
    }

    pub fn list(&self, q: &Query) -> rusqlite::Result<Page> {
        let c = self.bank.connection();
        let resolved = resolve_points(c, q)?;
        page(c, q, false, &resolved, self.candidates(q).unwrap_or(None))
    }

    pub fn agent_search(
        &self,
        q: &Query,
        profile: &str,
        answers: bool,
        seq: bool,
    ) -> rusqlite::Result<Json> {
        project_agent(
            self.bank.connection(),
            q,
            profile,
            answers,
            seq,
            self.candidates(q).unwrap_or(None),
        )
    }
}

fn resolve_points(conn: &Connection, q: &Query) -> rusqlite::Result<Vec<Json>> {
    if q.knowledge_query.trim().is_empty() {
        return Ok(Vec::new());
    }
    let result = crate::catalog::knowledge_points(
        conn,
        &q.knowledge_query,
        &q.active_version_code,
        "",
        "",
        "",
        65,
        0,
    )?;
    if result["total"].as_u64().unwrap_or_default() > 64 {
        return Err(invalid("more than 64 points match the query"));
    }
    Ok(result["items"]
        .as_array()
        .unwrap()
        .iter()
        .map(|p| serde_json::json!({"code":p["code"], "name":p["name"]}))
        .collect())
}

fn page(
    conn: &Connection,
    query: &Query,
    agent: bool,
    resolved: &[Json],
    candidates: Option<String>,
) -> rusqlite::Result<Page> {
    let (mut where_sql, mut params, order) = build(conn, query, agent, resolved)?;
    if let Some(ids) = candidates {
        where_sql.push_str(" AND q.id IN (SELECT value FROM json_each(?))");
        params.push(Value::Text(ids));
    }
    let total: u64 = conn.query_row(
        &format!("SELECT COUNT(*) FROM questions q WHERE {where_sql}"),
        rusqlite::params_from_iter(params.iter()),
        |r| r.get::<_, i64>(0).map(|count| count as u64),
    )?;
    let total_pages = total.div_ceil(u64::from(query.page_size)).max(1);
    let current = if agent {
        query.page
    } else {
        u64::from(query.page).min(total_pages) as u32
    };
    let mut stmt = conn.prepare(&format!(
        "SELECT q.* FROM questions q WHERE {where_sql} ORDER BY {order} LIMIT ? OFFSET ?"
    ))?;
    let mut page_params = params;
    page_params.push(Value::Integer(i64::from(query.page_size)));
    page_params.push(Value::Integer(
        i64::from(current - 1) * i64::from(query.page_size),
    ));
    let items = stmt
        .query_map(rusqlite::params_from_iter(page_params.iter()), row_json)?
        .collect::<Result<Vec<_>, _>>()?;
    Ok(Page {
        items,
        total,
        page: current,
        page_size: query.page_size,
        total_pages,
    })
}

/// AgentReader's free-text filter is literal, including numeric queries and
/// image URLs. Its explicit search rules use the same masking as the web UI.
pub fn agent_search(
    conn: &Connection,
    q: &Query,
    profile: &str,
    answers: bool,
    seq: bool,
) -> rusqlite::Result<Json> {
    project_agent(conn, q, profile, answers, seq, None)
}

fn project_agent(
    conn: &Connection,
    q: &Query,
    profile: &str,
    answers: bool,
    seq: bool,
    candidates: Option<String>,
) -> rusqlite::Result<Json> {
    use serde_json::json;
    if !["candidate", "teaching", "evidence"].contains(&profile) {
        return Err(invalid("invalid profile"));
    }
    for (value, max) in [
        (&q.query, 500),
        (&q.source, 500),
        (&q.question_type, 100),
        (&q.difficulty, 100),
        (&q.compulsory, 100),
        (&q.chapter, 100),
        (&q.knowledge, 100),
        (&q.knowledge_query, 200),
    ] {
        if value.chars().count() > max || value.contains('\0') {
            return Err(invalid("invalid filter"));
        }
    }
    if q.knowledge_point_codes
        .iter()
        .any(|s| s.trim().is_empty() || s.chars().count() > 100 || s.contains('\0'))
    {
        return Err(invalid("invalid knowledge point code"));
    }
    let resolved = resolve_points(conn, q)?;
    let raw = page(conn, q, true, &resolved, candidates)?;
    let ids: Vec<_> = raw
        .items
        .iter()
        .map(|row| row["id"].as_i64().ok_or_else(|| invalid("bad id")))
        .collect::<Result<_, _>>()?;
    let version = if q.version_code.is_empty() {
        &q.active_version_code
    } else {
        &q.version_code
    };
    let mut items = if ids.is_empty() {
        json!([])
    } else {
        crate::details::get_questions(
            conn,
            &ids,
            profile,
            answers,
            version,
            &q.active_version_code,
            seq,
        )?["items"]
            .take()
    };
    let mut codes: HashSet<_> = q
        .knowledge_point_codes
        .iter()
        .map(|s| crate::catalog::canonical_code(s.trim()))
        .collect();
    codes.extend(
        resolved
            .iter()
            .filter_map(|p| p["code"].as_str().map(str::to_owned)),
    );
    let keyword = q.query.trim().to_lowercase();
    for (item, row) in items.as_array_mut().unwrap().iter_mut().zip(raw.items) {
        let mut reasons = Vec::new();
        if !keyword.is_empty() {
            for field in SEARCH_FIELDS {
                if row[*field]
                    .as_str()
                    .is_some_and(|s| s.to_lowercase().contains(&keyword))
                {
                    reasons.push(json!({"field":field,"query":q.query.trim()}));
                }
            }
        }
        if !q.source.trim().is_empty() {
            reasons.push(json!({"field":"source","query":q.source.trim()}));
        }
        for point in item["knowledge_points"].as_array().into_iter().flatten() {
            if point["code"].as_str().is_some_and(|s| codes.contains(s)) {
                reasons.push(
                    json!({"field":"knowledge_points","code":point["code"],"name":point["name"]}),
                );
            }
        }
        item["match_reasons"] = Json::Array(reasons);
    }
    let truncated = u64::from(raw.page) * u64::from(raw.page_size) < raw.total;
    let mut response = json!({"items":items,"total":raw.total,"page":raw.page,"page_size":raw.page_size,
        "total_pages":raw.total_pages,"next_page":truncated.then_some(u64::from(raw.page)+1),"truncated":truncated,
        "profile":profile, "version_code":version,"active_version_code":q.active_version_code,
        "resolved_knowledge_points":resolved});
    if let Some(id) = q.related_to {
        let group = conn
            .query_row(
                "SELECT association_group_id FROM questions WHERE id=?",
                [id],
                |r| r.get::<_, Option<String>>(0),
            )
            .optional()?;
        response["related_to"] = id.into();
        response["related_status"] = match group {
            None => "not_found",
            Some(Some(group)) if !group.trim().is_empty() => "found",
            _ => "no_group",
        }
        .into();
    }
    Ok(response)
}

fn row_json(row: &Row<'_>) -> rusqlite::Result<Json> {
    let mut map = Map::new();
    for i in 0..row.as_ref().column_count() {
        let name = row.as_ref().column_name(i)?.to_owned();
        let value = match row.get_ref(i)? {
            rusqlite::types::ValueRef::Null => Json::Null,
            rusqlite::types::ValueRef::Integer(v) => Json::Number(Number::from(v)),
            rusqlite::types::ValueRef::Real(v) => {
                Number::from_f64(v).map_or(Json::Null, Json::Number)
            }
            rusqlite::types::ValueRef::Text(v) => {
                Json::String(String::from_utf8_lossy(v).into_owned())
            }
            rusqlite::types::ValueRef::Blob(v) => {
                Json::Array(v.iter().map(|b| Json::Number(Number::from(*b))).collect())
            }
        };
        map.insert(name, value);
    }
    Ok(Json::Object(map))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn db() -> Connection {
        let c = Connection::open_in_memory().unwrap();
        c.execute_batch("CREATE TABLE questions(
            id INTEGER PRIMARY KEY, display_order INTEGER, content TEXT NOT NULL,
            question_type TEXT, category_compulsory TEXT, category_chapter TEXT,
            category_knowledge TEXT, difficulty TEXT, source TEXT, answer_markdown TEXT,
            review TEXT, tags TEXT, association_group_id TEXT, created_at TEXT);
            CREATE TABLE question_curriculums(
              id INTEGER PRIMARY KEY,question_id INTEGER,version_code TEXT,
              compulsory TEXT,chapter TEXT,knowledge TEXT);
            CREATE TABLE question_knowledge_points(
              question_id INTEGER,point_code TEXT,role TEXT,status TEXT);
            INSERT INTO questions VALUES
              (1,30,'求函数 $x_y$。','choice','A册','A章','小节','easy','100%卷','答案一','','','g','2026-01-03'),
              (2,10,'证明 xay','essay','A册','B章','小节','hard','卷二','','','','g','2026-01-02'),
              (3,10,'研究概率：甲乙','essay','A册','A章','另一节','easy','卷三','','','','','2026-01-01');
            INSERT INTO question_curriculums VALUES(1,2,'B','B册','B章','跨版小节');
            INSERT INTO question_knowledge_points VALUES(1,'kp1','main','confirmed');
            INSERT INTO question_knowledge_points VALUES(2,'kp1','auxiliary','suggested');
            INSERT INTO question_knowledge_points VALUES(2,'kp2','main','confirmed');").unwrap();
        c
    }

    #[test]
    fn rebuilt_index_is_scoped_to_one_snapshot() {
        use mathbank_storage::{readonly::ReadOnlyDatabase, schema::DDL};
        let tmp = tempfile::tempdir().unwrap();
        let path = tmp.path().join("bank.db");
        let writer = Connection::open(&path).unwrap();
        writer
            .execute_batch("PRAGMA journal_mode=WAL; PRAGMA user_version=16;")
            .unwrap();
        writer.execute_batch(DDL).unwrap();
        writer.execute_batch(r"INSERT INTO questions (id,content) VALUES (1,'二次函数 $\frac{1}{2}$'),(2,'![函数](hidden.png)'),(3,'ABCdef');").unwrap();
        let index = IndexedReader::rebuild(ReadOnlyDatabase::open(&path).unwrap()).unwrap();
        writer
            .execute("INSERT INTO questions(id,content) VALUES(4,'二次函数')", [])
            .unwrap();
        for term in [
            "二次函数",
            "函数",
            "hidden",
            r"\frac",
            "abc",
            "1",
            "#1",
            "%",
        ] {
            let q = Query {
                query: term.into(),
                ..Default::default()
            };
            assert_eq!(
                index.list(&q).unwrap(),
                list(index.bank.connection(), &q).unwrap()
            );
        }
        let q = Query {
            query: "二次函数".into(),
            ..Default::default()
        };
        assert_eq!(index.candidates(&q).unwrap().as_deref(), Some("[1]"));
        assert_eq!(index.list(&q).unwrap().total, 1);
        drop(index);
        let index = IndexedReader::rebuild(ReadOnlyDatabase::open(&path).unwrap()).unwrap();
        assert_eq!(index.list(&q).unwrap().total, 2);
    }

    #[test]
    fn filenames_in_examples_and_percentages_are_not_confused() {
        let content =
            r#"50% ![例图](隐藏.png) <img alt="src=注释" src="real.png"> \verb|![图](code.png)|"#;
        let visible = searchable_text(content);
        assert!(!visible.contains("隐藏.png") && !visible.contains("real.png"));
        assert!(visible.contains("src=注释") && visible.contains("code.png"));
        assert_eq!(visible.chars().count(), content.chars().count());
        assert!(searchable_text("    ![代码](code.png)").contains("code.png"));
    }

    #[test]
    fn literal_search_page_order_and_escaped_like() {
        let c = db();
        let mut q = Query {
            query: "x_y".into(),
            ..Default::default()
        };
        let page = list(&c, &q).unwrap();
        assert_eq!(page.total, 1);
        assert_eq!(page.items[0]["id"], 1);
        q.query = "100%".into();
        assert_eq!(list(&c, &q).unwrap().items[0]["id"], 1);
        q.query = "甲乙".into();
        assert_eq!(list(&c, &q).unwrap().items[0]["id"], 3);
        q.query = r"\$x_y".into();
        assert_eq!(list(&c, &q).unwrap().total, 0);
        q = Query {
            page_size: 1,
            sort: "id_asc".into(),
            ..Default::default()
        };
        let first = list(&c, &q).unwrap();
        assert_eq!(first.total, 3);
        assert_eq!(first.total_pages, 3);
        assert_eq!(first.items[0]["id"], 1);
        q.page = 2;
        assert_eq!(list(&c, &q).unwrap().items[0]["id"], 2);
        q.query = "  ".into();
        q.sort = "asc".into();
        assert_eq!(list(&c, &q).unwrap().items[0]["id"], 3); // page two of [2,3,1]
    }

    #[test]
    fn category_alternate_curriculum_and_knowledge_filters() {
        let c = db();
        let q = Query {
            compulsory: "A册".into(),
            chapter: "A章".into(),
            ..Default::default()
        };
        let p = list(&c, &q).unwrap();
        assert_eq!(p.total, 2);
        let q = Query {
            version_code: "B".into(),
            active_version_code: "A".into(),
            compulsory: "B册".into(),
            ..Default::default()
        };
        assert_eq!(list(&c, &q).unwrap().items[0]["id"], 2);
        let q = Query {
            knowledge_point_codes: vec!["kp1".into()],
            ..Default::default()
        };
        assert_eq!(
            list(&c, &q)
                .unwrap()
                .items
                .iter()
                .map(|i| i["id"].as_i64().unwrap())
                .collect::<Vec<_>>(),
            vec![1]
        );
        let q = Query {
            knowledge_point_codes: vec!["kp1".into()],
            knowledge_point_role: "all".into(),
            knowledge_point_status: "all".into(),
            ..Default::default()
        };
        assert_eq!(list(&c, &q).unwrap().total, 2);
        let q = Query {
            knowledge_point_codes: vec!["kp1".into(), "kp2".into()],
            knowledge_point_mode: "all".into(),
            knowledge_point_role: "all".into(),
            ..Default::default()
        };
        assert_eq!(list(&c, &q).unwrap().items[0]["id"], 2);
        let q = Query {
            knowledge_point_codes: vec!["kp1".into()],
            knowledge_point_role: "auxiliary".into(),
            knowledge_point_status: "suggested".into(),
            sort: "id_asc".into(),
            ..Default::default()
        };
        assert_eq!(list(&c, &q).unwrap().items[0]["id"], 2);
        let q = Query {
            knowledge_point_unlabeled: true,
            ..Default::default()
        };
        assert_eq!(list(&c, &q).unwrap().items[0]["id"], 3);
    }

    #[test]
    fn query_validation_and_group_lookup() {
        let c = db();
        assert!(list(
            &c,
            &Query {
                page: 0,
                ..Default::default()
            }
        )
        .is_err());
        assert!(list(
            &c,
            &Query {
                page_size: 101,
                ..Default::default()
            }
        )
        .is_err());
        assert!(list(
            &c,
            &Query {
                sort: "user_input".into(),
                ..Default::default()
            }
        )
        .is_err());
        let q = Query {
            related_to: Some(1),
            sort: "id_asc".into(),
            ..Default::default()
        };
        assert_eq!(list(&c, &q).unwrap().items[0]["id"], 2);
        let q = Query {
            related_to: Some(3),
            ..Default::default()
        };
        assert_eq!(list(&c, &q).unwrap().total, 0);
    }

    #[test]
    fn sequence_lookup_and_plain_number_search_follow_display_sequence() {
        let c = db();
        let strict = Query {
            query: "#1".into(),
            sort: "id_asc".into(),
            ..Default::default()
        };
        assert_eq!(list(&c, &strict).unwrap().items[0]["id"], 2);
        assert_eq!(
            list(
                &c,
                &Query {
                    query: "#3".into(),
                    ..Default::default()
                }
            )
            .unwrap()
            .items[0]["id"],
            1
        );
        assert_eq!(
            list(
                &c,
                &Query {
                    query: "#4".into(),
                    ..Default::default()
                }
            )
            .unwrap()
            .total,
            0
        );
        // Plain numbers match the corresponding display sequence and text.
        assert_eq!(
            list(
                &c,
                &Query {
                    query: "1".into(),
                    sort: "asc".into(),
                    ..Default::default()
                }
            )
            .unwrap()
            .items[0]["id"],
            2
        );
    }

    #[test]
    fn search_rules_validate_and_keep_nulls_under_exclusion() {
        let c = db();
        let exclude_answer = SearchRule {
            field: "answer_markdown".into(),
            operator: "exclude".into(),
            keyword: "答案".into(),
        };
        let p = list(
            &c,
            &Query {
                search_rules: vec![exclude_answer],
                sort: "id_asc".into(),
                ..Default::default()
            },
        )
        .unwrap();
        assert_eq!(p.total, 2); // NULL answers are non-matches and remain included.
        let rules = vec![
            SearchRule {
                field: "content".into(),
                operator: "include".into(),
                keyword: "求函数".into(),
            },
            SearchRule {
                field: "source".into(),
                operator: "exclude".into(),
                keyword: "卷一".into(),
            },
        ];
        assert_eq!(
            list(
                &c,
                &Query {
                    search_rules: rules,
                    ..Default::default()
                }
            )
            .unwrap()
            .total,
            1
        );
        for invalid_rule in [
            SearchRule {
                field: "id".into(),
                operator: "include".into(),
                keyword: "1".into(),
            },
            SearchRule {
                field: "all".into(),
                operator: "regex".into(),
                keyword: "x".into(),
            },
            SearchRule {
                field: "content".into(),
                operator: "include".into(),
                keyword: " ".into(),
            },
            SearchRule {
                field: "content".into(),
                operator: "include".into(),
                keyword: "x".repeat(65),
            },
        ] {
            assert!(list(
                &c,
                &Query {
                    search_rules: vec![invalid_rule],
                    ..Default::default()
                }
            )
            .is_err());
        }
    }

    #[test]
    fn image_destinations_are_hidden_but_alt_code_and_visible_text_match() {
        let c = db();
        c.execute(
            "UPDATE questions SET content=? WHERE id=1",
            [r#"前文 ![公式别名 $x$](static/uploads/secret-formula.png "公式标题") 尾文"#],
        )
        .unwrap();
        c.execute(
            "UPDATE questions SET answer_markdown=? WHERE id=2",
            [r#"\includegraphics[width=2cm]{static/uploads/answer-secret.png} \![转义图片](static/uploads/escaped-visible.png) `![代码图片](static/uploads/code-visible.png)`"#],
        )
        .unwrap();
        c.execute(
            "UPDATE questions SET review=? WHERE id=3",
            [r#"<img alt="图注别名" src="static/uploads/html-secret.png" srcset="static/uploads/srcset-secret.png 2x"> 文后"#],
        )
        .unwrap();
        for hidden in [
            "secret-formula.png",
            "answer-secret.png",
            "html-secret.png",
            "srcset-secret.png",
        ] {
            assert_eq!(
                list(
                    &c,
                    &Query {
                        query: hidden.into(),
                        ..Default::default()
                    }
                )
                .unwrap()
                .total,
                0,
                "{hidden}"
            );
        }
        for visible in [
            "公式别名",
            "公式标题",
            "尾文",
            "escaped-visible.png",
            "code-visible.png",
            "图注别名",
            "文后",
        ] {
            assert!(
                list(
                    &c,
                    &Query {
                        query: visible.into(),
                        ..Default::default()
                    }
                )
                .unwrap()
                .total
                    > 0,
                "{visible}"
            );
        }
        c.execute(
            "UPDATE questions SET content=? WHERE id=1",
            [r#"![未闭合](static/uploads/incomplete-visible.png"#],
        )
        .unwrap();
        assert_eq!(
            list(
                &c,
                &Query {
                    query: "incomplete-visible.png".into(),
                    ..Default::default()
                }
            )
            .unwrap()
            .total,
            1
        );
        let alt_rule = SearchRule {
            field: "all".into(),
            operator: "include".into(),
            keyword: "图注别名".into(),
        };
        assert_eq!(
            list(
                &c,
                &Query {
                    search_rules: vec![alt_rule],
                    ..Default::default()
                }
            )
            .unwrap()
            .total,
            1
        );
    }
}
