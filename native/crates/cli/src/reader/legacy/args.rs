use super::{Action, Query, SearchRule};
use std::collections::BTreeSet;

pub(super) const USAGE: &str = r#"usage: mathbank search <绝对题库目录> [-h] [-q QUERY] [--include [FIELD=]TEXT]
       [--exclude [FIELD=]TEXT] [-t QTYPE] [-d DIFFICULTY] [-n LIMIT] [-a]
       [-r RELATED_TO] [--format {markdown,json}] [--source SOURCE]
       [--compulsory COMPULSORY] [--chapter CHAPTER] [--knowledge KNOWLEDGE]
       [--knowledge-point KNOWLEDGE_POINT] [--knowledge-query KNOWLEDGE_QUERY]
       [--knowledge-mode {any,all}] [--knowledge-role {main,all}]
       [--version-code VERSION_CODE] [--page PAGE] [--sort {asc,desc}]
       [--seq-nums SEQ_NUMS | --ids IDS] [--profile {candidate,teaching,evidence}]
       [--no-seq-num] [--capabilities | --catalog | --assets]"#;
pub(super) const HELP: &str = r#"
只读检索数学题库，按知识点找题、按网页题号取题和读取图片清单。
题库目录必须显式指定。检索不会创建、迁移或改写数据库。

  -h, --help                    显示帮助，无需打开数据库
  -q, --query QUERY             字面关键词：教材分类、正文、解析、评析、来源和标签
  --include [FIELD=]TEXT        可重复；所有包含条件必须匹配
  --exclude [FIELD=]TEXT        可重复；任何一个排除条件命中都会排除题目
                                字段：all、content、answer_markdown、review、source、tags
  -t, --type QTYPE              题型，支持自定义值；用 --capabilities 发现当前枚举
  -d, --difficulty DIFFICULTY   难度，支持自定义值
  -n, --limit LIMIT             Markdown 默认 50、JSON 默认 20；-1 显式全量，仅第 1 页
  -a, --with-answers            包含答案、解析和评析
  -r, --related-to RELATED_TO   按内部 ID 查询同组其他题目
  --format {markdown,json}      输出格式，默认 Markdown
  --source SOURCE              来源包含的文字
  --compulsory COMPULSORY       精确册名
  --chapter CHAPTER             精确章节名称
  --knowledge KNOWLEDGE         精确教材小节名称
  --knowledge-point CODE        独立知识点编码，可重复
  --knowledge-query TEXT        按名称、原名、别名或编码检索
  --knowledge-mode {any,all}    知识点匹配方式，默认 any
  --knowledge-role {main,all}   知识点角色，默认 main
  --version-code CODE           教材版本，默认当前版本；不切换题库设置
  --page PAGE                   页码，默认 1
  --sort {asc,desc}              题库顺序，默认 desc
  --seq-nums SEQ_NUMS            网页题号，如 12,34 或 '#12'；可重复
  --ids IDS                     内部 ID，可重复；不能与 --seq-nums 同用
  --profile {candidate,teaching,evidence}
                                候选、教学资料或全部标注依据
  --no-seq-num                  题目 JSON 中不返回动态网页题号
  --capabilities                读取全库能力、当前枚举和字段说明
  --catalog                     读取知识点目录；可配合 --knowledge-query 或 -q
  --assets                      读取 --seq-nums 或 --ids 指定题目的图片清单
"#;

#[derive(Debug)]
pub(super) struct Failure {
    pub(super) kind: &'static str,
    pub(super) msg: String,
}
impl Failure {
    pub(super) fn value(msg: impl Into<String>) -> Self {
        Self {
            kind: "ValueError",
            msg: msg.into(),
        }
    }
    pub(super) fn argument(msg: impl Into<String>) -> Self {
        Self {
            kind: "ArgumentError",
            msg: msg.into(),
        }
    }
}
#[derive(Clone, Copy, PartialEq, Eq)]
enum Key {
    Help,
    Query,
    Include,
    Exclude,
    Type,
    Difficulty,
    Limit,
    Answers,
    Related,
    Format,
    Source,
    Compulsory,
    Chapter,
    Knowledge,
    KnowledgePoint,
    KnowledgeQuery,
    KnowledgeMode,
    KnowledgeRole,
    Version,
    Page,
    Sort,
    Sequences,
    Ids,
    Profile,
    NoSeq,
    Capabilities,
    Catalog,
    Assets,
}
use Key::*;
#[derive(Clone, Copy)]
struct OptionSpec(Key, &'static str, Option<char>);
const OPTS: &[OptionSpec] = &[
    OptionSpec(Help, "--help", Some('h')),
    OptionSpec(Query, "--query", Some('q')),
    OptionSpec(Include, "--include", None),
    OptionSpec(Exclude, "--exclude", None),
    OptionSpec(Type, "--type", Some('t')),
    OptionSpec(Difficulty, "--difficulty", Some('d')),
    OptionSpec(Limit, "--limit", Some('n')),
    OptionSpec(Answers, "--with-answers", Some('a')),
    OptionSpec(Related, "--related-to", Some('r')),
    OptionSpec(Format, "--format", None),
    OptionSpec(Source, "--source", None),
    OptionSpec(Compulsory, "--compulsory", None),
    OptionSpec(Chapter, "--chapter", None),
    OptionSpec(Knowledge, "--knowledge", None),
    OptionSpec(KnowledgePoint, "--knowledge-point", None),
    OptionSpec(KnowledgeQuery, "--knowledge-query", None),
    OptionSpec(KnowledgeMode, "--knowledge-mode", None),
    OptionSpec(KnowledgeRole, "--knowledge-role", None),
    OptionSpec(Version, "--version-code", None),
    OptionSpec(Page, "--page", None),
    OptionSpec(Sort, "--sort", None),
    OptionSpec(Sequences, "--seq-nums", None),
    OptionSpec(Ids, "--ids", None),
    OptionSpec(Profile, "--profile", None),
    OptionSpec(NoSeq, "--no-seq-num", None),
    OptionSpec(Capabilities, "--capabilities", None),
    OptionSpec(Catalog, "--catalog", None),
    OptionSpec(Assets, "--assets", None),
];
impl OptionSpec {
    fn display(self) -> String {
        self.2
            .map_or_else(|| self.1.into(), |c| format!("-{c}/{}", self.1))
    }
    fn flag(self) -> bool {
        matches!(
            self.0,
            Help | Answers | NoSeq | Capabilities | Catalog | Assets
        )
    }
    fn failure(self, msg: impl AsRef<str>) -> Failure {
        Failure::argument(format!("argument {}: {}", self.display(), msg.as_ref()))
    }
}
pub(super) struct Params {
    pub(super) query: Query,
    pub(super) page: i64,
    pub(super) limit: Option<i64>,
    pub(super) related: Option<i64>,
    pub(super) ids: Vec<String>,
    pub(super) nums: Vec<String>,
    pub(super) action: Action,
    pub(super) help: bool,
    pub(super) answers: bool,
    pub(super) no_seq: bool,
    pub(super) formatted: bool,
    pub(super) profile: Option<String>,
    inclusions: Vec<String>,
    exclusions: Vec<String>,
}
impl Default for Params {
    fn default() -> Self {
        Self {
            query: Query::default(),
            page: 1,
            limit: None,
            related: None,
            ids: vec![],
            nums: vec![],
            action: Action::Questions,
            help: false,
            answers: false,
            no_seq: false,
            formatted: false,
            profile: None,
            inclusions: vec![],
            exclusions: vec![],
        }
    }
}
fn py_repr(s: &str) -> String {
    let q = if s.contains('\'') && !s.contains('"') {
        '"'
    } else {
        '\''
    };
    let mut out = String::from(q);
    for c in s.chars() {
        match c {
            '\\' => out.push_str(r"\\"),
            '\n' => out.push_str(r"\n"),
            '\r' => out.push_str(r"\r"),
            '\t' => out.push_str(r"\t"),
            c if c == q => {
                out.push('\\');
                out.push(c)
            }
            c if c.is_control() => out.push_str(&format!(r"\x{:02x}", u32::from(c))),
            c => out.push(c),
        }
    }
    out.push(q);
    out
}
// Unicode 14.0 Nd decimal-digit blocks; unlike generic numeric characters,
// these are the same digits Python int recognizes in the frozen interpreter.
fn digit(c: char) -> Option<u8> {
    const BLOCKS: &[u32] = &[
        0x30, 0x660, 0x6f0, 0x7c0, 0x966, 0x9e6, 0xa66, 0xae6, 0xb66, 0xbe6, 0xc66, 0xce6, 0xd66,
        0xde6, 0xe50, 0xed0, 0xf20, 0x1040, 0x1090, 0x17e0, 0x1810, 0x1946, 0x19d0, 0x1a80, 0x1a90,
        0x1b50, 0x1bb0, 0x1c40, 0x1c50, 0xa620, 0xa8d0, 0xa900, 0xa9d0, 0xa9f0, 0xaa50, 0xabf0,
        0xff10, 0x104a0, 0x10d30, 0x11066, 0x110f0, 0x11136, 0x111d0, 0x112f0, 0x11450, 0x114d0,
        0x11650, 0x116c0, 0x11730, 0x118e0, 0x11950, 0x11c50, 0x11d50, 0x11da0, 0x16a60, 0x16ac0,
        0x16b50, 0x1d7ce, 0x1d7d8, 0x1d7e2, 0x1d7ec, 0x1d7f6, 0x1e140, 0x1e2f0, 0x1e950, 0x1fbf0,
    ];
    let n = u32::from(c);
    let pos = BLOCKS.partition_point(|b| *b <= n).checked_sub(1)?;
    let offset = n - BLOCKS[pos];
    (offset < 10).then_some(offset as u8)
}
fn flag_or_number(s: &str) -> bool {
    let Some(t) = s.strip_prefix('-') else {
        return false;
    };
    if t.is_empty() {
        return false;
    }
    let is_number = t
        .strip_prefix('.')
        .unwrap_or(t)
        .chars()
        .all(|c| digit(c).is_some())
        || t.split_once('.').is_some_and(|(a, b)| {
            a.chars().all(|c| digit(c).is_some())
                && !b.is_empty()
                && b.chars().all(|c| digit(c).is_some())
        });
    // Negative numbers are consumed as option values, not short flags.
    !is_number
}
fn resolve_long(k: &str) -> Result<Option<OptionSpec>, Failure> {
    if let Some(o) = OPTS.iter().find(|o| o.1 == k) {
        return Ok(Some(*o));
    }
    let matching = OPTS
        .iter()
        .filter(|o| o.1.starts_with(k))
        .copied()
        .collect::<Vec<_>>();
    match matching.as_slice() {
        [] => Ok(None),
        [o] => Ok(Some(*o)),
        _ => Err(Failure::argument(format!(
            "ambiguous option: {k} could match {}",
            matching.iter().map(|o| o.1).collect::<Vec<_>>().join(", ")
        ))),
    }
}
fn parse_numeric(o: OptionSpec, value: &str) -> Result<i64, Failure> {
    let trimmed = value.trim();
    let n = trimmed.strip_prefix(['+', '-']).unwrap_or(trimmed);
    if n.is_empty()
        || n.split('_')
            .any(|s| s.is_empty() || !s.chars().all(|c| digit(c).is_some()))
    {
        return Err(o.failure(format!("invalid int value: {}", py_repr(value))));
    }
    let mut normalized = String::new();
    if trimmed.starts_with('-') {
        normalized.push('-')
    }
    normalized.extend(n.chars().filter_map(digit).map(|n| char::from(b'0' + n)));
    match normalized.parse::<i64>() {
        Ok(n) => Ok(n),
        Err(_) if o.0 == Related => Err(Failure::value(format!(
            "关联题目 ID 必须在 1 至 {} 之间",
            i64::MAX
        ))),
        Err(_) if o.0 == Page => Err(Failure::value(format!(
            "页码 必须在 1 至 {} 之间",
            i64::MAX
        ))),
        Err(_) => Err(Failure::value("返回数量超出本机支持的范围")),
    }
}
fn choice(o: OptionSpec, s: &str, choices: &[&str]) -> Result<(), Failure> {
    if choices.contains(&s) {
        return Ok(());
    }
    Err(o.failure(format!(
        "invalid choice: {} (choose from {})",
        py_repr(s),
        choices
            .iter()
            .map(|s| py_repr(s))
            .collect::<Vec<_>>()
            .join(", ")
    )))
}
impl Params {
    pub(super) fn parse(args: &[String]) -> Result<Self, Failure> {
        let mut a = Self::default();
        let mut extra = Vec::new();
        let mut pos = 0;
        let mut action_spec = None;
        let mut selection_spec: Option<OptionSpec> = None;
        while let Some(token) = args.get(pos) {
            pos += 1;
            if token == "--" {
                extra.push(token.clone());
                extra.extend_from_slice(&args[pos..]);
                break;
            }
            if !flag_or_number(token) {
                extra.push(token.clone());
                continue;
            }
            let mut rest = None;
            let o = if token.starts_with("--") {
                let (k, val) = token
                    .split_once('=')
                    .map_or((token.as_str(), None), |(k, v)| (k, Some(v)));
                rest = val;
                resolve_long(k)?
            } else {
                short(&token[1..], &mut rest)
            };
            let Some(mut o) = o else {
                extra.push(token.clone());
                continue;
            };
            loop {
                let val = if o.flag() {
                    if let Some(rem) = rest.filter(|s| !s.is_empty()) {
                        if !token.starts_with("--") && !rem.starts_with('=') {
                            let next = short(rem, &mut rest).ok_or_else(|| {
                                o.failure(format!("ignored explicit argument {}", py_repr(rem)))
                            })?;
                            a.flag(o, &mut action_spec)?;
                            if a.help {
                                return Ok(a);
                            }
                            o = next;
                            continue;
                        }
                        return Err(o.failure(format!(
                            "ignored explicit argument {}",
                            py_repr(rem.strip_prefix('=').unwrap_or(rem))
                        )));
                    }
                    if token.starts_with("--") && rest == Some("") {
                        return Err(o.failure("ignored explicit argument ''"));
                    }
                    a.flag(o, &mut action_spec)?;
                    if a.help {
                        return Ok(a);
                    }
                    break;
                } else if let Some(v) = rest {
                    v.strip_prefix('=')
                        .filter(|_| !token.starts_with("--"))
                        .unwrap_or(v)
                } else {
                    let v = args
                        .get(pos)
                        .filter(|s| !flag_or_number(s))
                        .ok_or_else(|| o.failure("expected one argument"))?;
                    pos += 1;
                    v
                };
                if matches!(o.0, Ids | Sequences) {
                    if let Some(prev) = selection_spec.filter(|x| x.0 != o.0) {
                        return Err(
                            o.failure(format!("not allowed with argument {}", prev.display()))
                        );
                    }
                    selection_spec = Some(o);
                }
                a.value(o, val)?;
                break;
            }
        }
        if !extra.is_empty() {
            return Err(Failure::argument(format!(
                "unrecognized arguments: {}",
                extra.join(" ")
            )));
        }
        a.query.search_rules = a
            .inclusions
            .iter()
            .map(|s| (s, "include"))
            .chain(a.exclusions.iter().map(|s| (s, "exclude")))
            .map(|(s, op)| {
                let (f, k) = s.split_once('=').unwrap_or(("all", s));
                SearchRule {
                    field: f.trim().into(),
                    operator: op.into(),
                    keyword: k.to_owned(),
                }
            })
            .collect();
        Ok(a)
    }
    fn flag(&mut self, o: OptionSpec, spec: &mut Option<OptionSpec>) -> Result<(), Failure> {
        match o.0 {
            Help => self.help = true,
            Answers => self.answers = true,
            NoSeq => self.no_seq = true,
            Capabilities | Catalog | Assets => {
                if let Some(prev) = spec.filter(|x| x.0 != o.0) {
                    return Err(o.failure(format!("not allowed with argument {}", prev.display())));
                }
                *spec = Some(o);
                self.action = match o.0 {
                    Capabilities => Action::Capabilities,
                    Catalog => Action::Catalog,
                    _ => Action::Assets,
                };
            }
            _ => unreachable!(),
        }
        Ok(())
    }
    fn value(&mut self, o: OptionSpec, val: &str) -> Result<(), Failure> {
        let q = &mut self.query;
        match o.0 {
            Query => q.query = val.into(),
            Include => self.inclusions.push(val.into()),
            Exclude => self.exclusions.push(val.into()),
            Type => q.question_type = val.into(),
            Difficulty => q.difficulty = val.into(),
            Limit => self.limit = Some(parse_numeric(o, val)?),
            Related => self.related = Some(parse_numeric(o, val)?),
            Format => {
                choice(o, val, &["markdown", "json"])?;
                self.formatted = val == "json";
            }
            Source => q.source = val.into(),
            Compulsory => q.compulsory = val.into(),
            Chapter => q.chapter = val.into(),
            Knowledge => q.knowledge = val.into(),
            KnowledgePoint => q.knowledge_point_codes.push(val.into()),
            KnowledgeQuery => q.knowledge_query = val.into(),
            KnowledgeMode => {
                choice(o, val, &["any", "all"])?;
                q.knowledge_point_mode = val.into();
            }
            KnowledgeRole => {
                choice(o, val, &["main", "all"])?;
                q.knowledge_point_role = val.into();
            }
            Version => q.version_code = val.into(),
            Page => self.page = parse_numeric(o, val)?,
            Sort => {
                choice(o, val, &["asc", "desc"])?;
                q.sort = val.into();
            }
            Sequences => self.nums.push(val.into()),
            Ids => self.ids.push(val.into()),
            Profile => {
                choice(o, val, &["candidate", "teaching", "evidence"])?;
                self.profile = Some(val.into());
            }
            _ => unreachable!(),
        }
        Ok(())
    }
}
fn short<'s>(s: &'s str, rest: &mut Option<&'s str>) -> Option<OptionSpec> {
    let ch = s.chars().next()?;
    let remaining = &s[ch.len_utf8()..];
    *rest = (!remaining.is_empty()).then_some(remaining);
    OPTS.iter().find(|o| o.2 == Some(ch)).copied()
}
pub(super) fn numbers(values: &[String], seq: bool) -> Result<Vec<i64>, Failure> {
    let input = if seq { "题库题号" } else { "内部 ID" };
    let label = if seq { "题库题号" } else { "题目 ID" };
    let mut all = Vec::new();
    for value in values {
        for t in value.split(',') {
            let t = t.trim();
            let t = if seq {
                t.strip_prefix('#').unwrap_or(t)
            } else {
                t
            };
            let d = t.trim_start_matches('0');
            if !(1..=19).contains(&d.len()) || !d.bytes().all(|b| b.is_ascii_digit()) {
                return Err(Failure::value(format!("{input}必须为逗号分隔的正整数")));
            }
            all.push(d);
        }
    }
    if all.len() > 100 {
        return Err(Failure::value(format!("{label} 必须是 1 至 100 项的数组")));
    }
    let mut seen = BTreeSet::new();
    all.into_iter()
        .map(|d| {
            let i = d
                .parse::<i64>()
                .map_err(|_| Failure::value(format!("{label} 必须在 1 至 {} 之间", i64::MAX)))?;
            if !seen.insert(i) {
                return Err(Failure::value(format!("{label} 不能重复")));
            }
            Ok(i)
        })
        .collect()
}

#[cfg(test)]
mod tests {
    use super::*;
    fn parse(items: &[&str]) -> Result<Params, Failure> {
        Params::parse(&items.iter().map(|s| s.to_string()).collect::<Vec<_>>())
    }
    #[test]
    fn old_spellings_short_clusters_and_last_override() {
        let a = parse(&[
            "-an2",
            "-q函数",
            "--lim=３",
            "--query",
            "几何",
            "--page",
            "２",
            "--ids=001",
            "--ids",
            "3,9",
        ])
        .unwrap();
        assert_eq!(
            (a.answers, a.limit, a.page, a.query.query),
            (true, Some(3), 2, "几何".into())
        );
        assert_eq!(numbers(&a.ids, false).unwrap(), [1, 3, 9]);
    }
    #[test]
    fn argument_group_errors_stay_different_from_value_errors() {
        let err = parse(&["--catalog", "--assets"]).err().unwrap();
        assert_eq!(err.kind, "ArgumentError");
        assert_eq!(
            err.msg,
            "argument --assets: not allowed with argument --catalog"
        );
        let e = numbers(&["#1,#1".into()], true).unwrap_err();
        assert_eq!(
            (e.kind, e.msg.as_str()),
            ("ValueError", "题库题号 不能重复")
        );
        let e = parse(&["--related-to", "9223372036854775808"])
            .err()
            .unwrap();
        assert_eq!(e.kind, "ValueError");
    }
    #[test]
    fn image_and_json_flags_are_never_accidentally_interpreted_as_values() {
        let e = parse(&["-q", "--assets"]).err().unwrap();
        assert_eq!(e.msg, "argument -q/--query: expected one argument");
        assert_eq!(
            parse(&["--query=--assets"]).unwrap().query.query,
            "--assets"
        );
        assert!(parse(&["-h", "--unknown"]).unwrap().help);
    }
}
