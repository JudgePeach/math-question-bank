//! A source-bounded, offline paper planner. No supplier, image restoration,
//! standards verification, usage-counter mutation or implicit AI fallback.
use super::{bad, exams, Result};
use mathbank_search::{reader, web};
use regex::Regex;
use rusqlite::{params_from_iter, types::Value as Sql, Connection};
use serde_json::{json, Map, Value};
use std::{
    collections::{BTreeMap, BTreeSet, HashSet},
    sync::OnceLock,
};

const KINDS: &[(&str, &[&str])] = &[
    ("single_choice", &["单选", "单项选择"]),
    ("multi_choice", &["多选", "多项选择"]),
    ("fill_in_blank", &["填空"]),
    ("detailed_answer", &["解答"]),
];
const TOPICS: &[(&str, &[&str])] = &[
    ("集合", &["集合"]),
    ("复数", &["复数"]),
    ("函数", &["函数"]),
    ("导数", &["导数", "导函数"]),
    ("数列", &["数列"]),
    ("三角函数", &["三角函数", "三角恒等"]),
    ("解三角形", &["解三角形", "正弦定理", "余弦定理"]),
    ("平面向量", &["平面向量", "向量"]),
    ("立体几何", &["立体几何", "空间几何", "空间向量"]),
    ("概率", &["概率"]),
    ("统计", &["统计"]),
    ("排列组合", &["排列", "组合", "计数原理"]),
    (
        "解析几何",
        &[
            "解析几何",
            "圆锥曲线",
            "椭圆",
            "双曲线",
            "抛物线",
            "直线与圆",
        ],
    ),
    ("圆锥曲线", &["圆锥曲线", "椭圆", "双曲线", "抛物线"]),
    ("不等式", &["不等式"]),
];
fn numbers() -> &'static str {
    "零一二两三四五六七八九十"
}
fn cn(s: &str) -> Option<u64> {
    if s.chars().all(|c| c.is_ascii_digit()) {
        return Some(s.parse().unwrap_or(u64::MAX));
    }
    let d = |v: &str| match v {
        "零" => Some(0),
        "一" => Some(1),
        "二" | "两" => Some(2),
        "三" => Some(3),
        "四" => Some(4),
        "五" => Some(5),
        "六" => Some(6),
        "七" => Some(7),
        "八" => Some(8),
        "九" => Some(9),
        _ => None,
    };
    match s.split_once('十') {
        Some((a, b)) => {
            Some(if a.is_empty() { 1 } else { d(a)? } * 10 + if b.is_empty() { 0 } else { d(b)? })
        }
        None => d(s),
    }
}
fn tail(s: &str, n: usize) -> &str {
    s.char_indices()
        .rev()
        .nth(n.saturating_sub(1))
        .map_or(s, |(i, _)| &s[i..])
}
fn negated(s: &str, i: usize) -> bool {
    static R: OnceLock<Regex> = OnceLock::new();
    let r = R.get_or_init(|| {
        let mut v = KINDS
            .iter()
            .flat_map(|k| k.1.iter().map(|t| format!("{t}题?")))
            .collect::<Vec<_>>();
        v.extend(TOPICS.iter().map(|t| t.0.to_owned()));
        v.extend(
            [
                "选择题",
                "旧题",
                "重做",
                "错题",
                "做过的?",
                "考过的?",
                "已抽过的?",
                "已用过的?",
            ]
            .map(str::to_owned),
        );
        Regex::new(&format!(
            r"(?:不要|不选|排除|不含|不考)(?:\s|再|已经|曾经|曾|已|任何|所有|的|{}|[、和与及或])*$",
            v.join("|")
        ))
        .unwrap()
    });
    r.is_match(tail(&s[..i], 24))
}
fn text<'a>(obj: &'a Value, key: &str) -> Result<&'a str> {
    match obj.get(key) {
        None => Ok(""),
        Some(v) => v.as_str().ok_or_else(|| bad("组卷筛选条件须为文字。")),
    }
}
fn bounded(n: Option<u64>, field: &str) -> Result<usize> {
    n.filter(|v| (1..=30).contains(v))
        .map(|n| n as usize)
        .ok_or_else(|| bad(&format!("{field}须为1至30的整数。")))
}
#[derive(Clone, Default)]
struct Plan {
    limit: usize,
    positive: Vec<String>,
    negative: Vec<String>,
    single: String,
    topics: Vec<&'static str>,
    // Keep explicitly negated topics visible; suppress positive inference as the frozen planner does.
    negative_topics: Vec<&'static str>,
    quotas: Vec<(String, usize)>,
    exclude: Vec<i64>,
    review: bool,
    whole: bool,
    no_scope: bool,
}
fn parse(v: &Value) -> Result<Plan> {
    let prompt = text(v, "prompt")?;
    if prompt.chars().count() > 4000 {
        return Err(bad("组卷要求须为不超过4000字的文字。"));
    }
    let mut p = Plan {
        limit: bounded(v.get("limit").map_or(Some(5), Value::as_u64), "题数")?,
        ..Default::default()
    };
    static N: OnceLock<Regex> = OnceLock::new();
    static PREFIX: OnceLock<Regex> = OnceLock::new();
    let prefix = PREFIX.get_or_init(|| {
        Regex::new(
            r"(?:总计|总共|合计|一共|共|抽取|选取|挑选|组(?:一份|一套)?|出(?:一份|一套)?|选)\s*$",
        )
        .unwrap()
    });
    let mut counts = Vec::new();
    for caps in N
        .get_or_init(|| Regex::new(r"([零一二两三四五六七八九十0-9]+)\s*(?:道|题)").unwrap())
        .captures_iter(prompt)
    {
        let m = caps.get(0).unwrap();
        let end = m.end();
        let start = m.start();
        if prompt[end..].starts_with(['型', '目'])
            || prompt[..start]
                .chars()
                .next_back()
                .is_some_and(|c| c == '第' || numbers().contains(c) || c.is_ascii_digit())
            || negated(prompt, start)
        {
            continue;
        }
        let overall = prefix.is_match(tail(&prompt[..start], 8));
        counts.push((overall, cn(&caps[1])));
    }
    let count = counts.iter().find(|x| x.0).or_else(|| {
        if counts.len() == 1 {
            counts.first()
        } else {
            None
        }
    });
    if let Some((_, Some(n))) = count {
        p.limit = bounded(Some(*n), "要求中的题数")?
    }
    let mut quotas = Map::new();
    if let Some(q) = v.get("type_counts").filter(|v| !v.is_null()) {
        quotas = q
            .as_object()
            .ok_or_else(|| bad("题型配额须为题型和非负整数的映射。"))?
            .clone();
        if quotas.len() > 12 {
            return Err(bad("题型配额须为题型和非负整数的映射。"));
        }
    }
    if quotas.is_empty() {
        for (kind, words) in KINDS {
            let r = Regex::new(&format!(
                r"([零一二两三四五六七八九十0-9]+)\s*(?:道|题)?\s*(?:{})(?:题)?",
                words.join("|")
            ))
            .unwrap();
            if let Some(cap) = r.captures(prompt) {
                if !negated(prompt, cap.get(0).unwrap().start()) {
                    if let Some(n) = cn(&cap[1]) {
                        quotas.insert((*kind).into(), json!(n));
                    }
                }
            }
        }
        if quotas.len() <= 1 {
            quotas.clear()
        }
    }
    for (k, v) in quotas {
        let n = v
            .as_u64()
            .filter(|v| *v <= 30)
            .ok_or_else(|| bad("题型配额须为题型和0至30的整数。"))?;
        if k.is_empty() || k.chars().count() > 50 {
            return Err(bad("题型配额须为题型和0至30的整数。"));
        }
        if n > 0 {
            p.quotas.push((k, n as usize));
        }
    }
    if !p.quotas.is_empty() {
        p.limit = bounded(
            Some(p.quotas.iter().map(|x| x.1 as u64).sum()),
            "配额总题数",
        )?
    }
    if let Some(ids) = v.get("exclude_ids").filter(|v| !v.is_null()) {
        let ids = ids
            .as_array()
            .filter(|x| x.len() <= 2000)
            .ok_or_else(|| bad("已选题目ID须为至多2000个正整数。"))?;
        let mut s = HashSet::new();
        for n in ids {
            let i = n
                .as_i64()
                .filter(|i| *i > 0)
                .ok_or_else(|| bad("已选题目ID须为至多2000个正整数。"))?;
            if s.insert(i) {
                p.exclude.push(i)
            }
        }
    }
    let (mut pos, mut neg, mut spans) = (BTreeSet::new(), BTreeSet::new(), Vec::new());
    for &(kind, words) in KINDS {
        for word in words {
            for (i, w) in prompt.match_indices(word) {
                spans.push((i, i + w.len()));
                if negated(prompt, i) {
                    neg.insert(kind);
                } else {
                    pos.insert(kind);
                }
            }
        }
    }
    for (i, _) in prompt.match_indices("选择题") {
        if spans.iter().any(|&(a, b)| a <= i && i < b) {
            continue;
        }
        let kinds = if negated(prompt, i) {
            &mut neg
        } else {
            &mut pos
        };
        kinds.extend(["single_choice", "multi_choice"]);
    }
    for &(k, _) in KINDS {
        if neg.contains(k) {
            p.negative.push(k.into())
        } else if pos.contains(k) {
            p.positive.push(k.into())
        }
    }
    p.single = text(v, "question_type")?.into();
    if p.single.is_empty() && p.positive.len() == 1 {
        p.single = p.positive[0].clone();
    }
    if !p.single.is_empty() || !p.quotas.is_empty() {
        p.positive.clear()
    }
    for &(k, _) in TOPICS {
        let (mut yes, mut no) = (false, false);
        for (i, _) in prompt.match_indices(k) {
            if k == "函数" && prompt[..i].ends_with("三角") {
                continue;
            }
            if negated(prompt, i) {
                no = true
            } else {
                yes = true
            }
        }
        if yes {
            p.topics.push(k)
        }
        if no {
            p.negative_topics.push(k)
        }
    }
    p.review = [
        "做过",
        "考过",
        "已抽过",
        "已用过",
        "用过的",
        "旧题",
        "重做",
        "错题",
        "以往用题",
    ]
    .iter()
    .any(|w| prompt.match_indices(w).any(|(i, _)| !negated(prompt, i)));
    p.whole = ["整卷", "全卷", "高考卷", "仿真卷"]
        .iter()
        .any(|k| prompt.contains(k));
    p.no_scope = p.whole || prompt.contains("其中");
    Ok(p)
}
fn terms(names: &[&str]) -> Vec<&'static str> {
    let mut seen = HashSet::new();
    TOPICS
        .iter()
        .filter(|t| names.contains(&t.0))
        .flat_map(|t| t.1.iter().copied())
        .filter(|t| seen.insert(*t))
        .collect()
}
fn in_set<T: serde::Serialize>(
    q: &mut String,
    params: &mut Vec<Sql>,
    col: &str,
    values: &[T],
    neg: bool,
) {
    if values.is_empty() {
        return;
    }
    q.push_str(&format!(
        " AND {col} {}IN (SELECT value FROM json_each(?))",
        if neg { "NOT " } else { "" }
    ));
    params.push(Sql::Text(serde_json::to_string(values).unwrap()));
}
fn topic_filter(q: &mut String, params: &mut Vec<Sql>, terms: &[&str]) {
    if terms.is_empty() {
        return;
    }
    q.push_str(" AND EXISTS(SELECT 1 FROM json_each(?) term WHERE instr(q.category_chapter,term.value)>0 OR instr(q.category_knowledge,term.value)>0 OR instr(q.tags,term.value)>0 OR instr(q.content,term.value)>0 OR EXISTS(SELECT 1 FROM question_knowledge_points links JOIN knowledge_points points ON points.code=links.point_code WHERE links.question_id=q.id AND links.role='main' AND instr(points.name,term.value)>0))");
    params.push(Sql::Text(json!(terms).to_string()));
}
fn query(v: &Value, active: &str, p: &Plan) -> Result<reader::Query> {
    let known = [
        "prompt",
        "limit",
        "type_counts",
        "exclude_ids",
        "expected_version_code",
        "paper_type",
        "reference_mode",
        "reference_key",
        "question_type",
        "keyword",
        "search_rules",
        "difficulty",
        "compulsory",
        "chapter",
        "knowledge",
        "knowledge_point_codes",
        "knowledge_point_mode",
        "knowledge_point_role",
        "knowledge_point_status",
        "knowledge_point_unlabeled",
        "include_sub_knowledge",
        "sub_knowledge",
        "sub_knowledge_mode",
    ];
    let obj = v.as_object().ok_or_else(|| bad("组卷条件须为对象。"))?;
    if obj.keys().any(|k| !known.contains(&k.as_str())) {
        return Err(bad("含本地选题尚不支持的筛选字段，未扩大范围。"));
    }
    let mut fields = Map::new();
    for key in [
        "difficulty",
        "compulsory",
        "chapter",
        "knowledge",
        "knowledge_point_mode",
        "knowledge_point_role",
        "knowledge_point_status",
        "sub_knowledge_mode",
    ] {
        if let Some(v) = v.get(key) {
            if !v.is_string() {
                return Err(bad("组卷筛选条件须为文字。"));
            }
            fields.insert(key.into(), v.clone());
        }
    }
    for key in [
        "knowledge_point_codes",
        "knowledge_point_unlabeled",
        "search_rules",
        "include_sub_knowledge",
        "sub_knowledge",
    ] {
        if let Some(v) = v.get(key) {
            fields.insert(key.into(), v.clone());
        }
    }
    fields.insert("query".into(), json!(text(v, "keyword")?));
    fields.insert("sort".into(), json!("id_desc"));
    fields.insert("question_type".into(), json!(p.single));
    fields.insert("active_version_code".into(), json!(active));
    serde_json::from_value(Value::Object(fields)).map_err(|_| bad("本地选题条件无效，未扩大范围。"))
}
fn candidates(
    c: &Connection,
    p: &Plan,
    mut sql: String,
    mut params: Vec<Sql>,
    ts: &[&str],
) -> Result<Vec<i64>> {
    in_set(&mut sql, &mut params, "q.id", &p.exclude, true);
    in_set(&mut sql, &mut params, "q.question_type", &p.positive, false);
    in_set(&mut sql, &mut params, "q.question_type", &p.negative, true);
    topic_filter(&mut sql, &mut params, ts);
    let base = format!(" FROM questions q WHERE {sql}");
    let kinds: Vec<Option<String>> = if p.quotas.is_empty() {
        let mut st = c.prepare(&format!(
            "SELECT DISTINCT q.question_type{base} ORDER BY q.question_type LIMIT 12"
        ))?;
        let rows = st
            .query_map(params_from_iter(&params), |row| row.get(0))?
            .collect::<rusqlite::Result<_>>()?;
        rows
    } else {
        p.quotas.iter().map(|x| Some(x.0.clone())).collect()
    };
    if kinds.is_empty() {
        return Ok(Vec::new());
    }
    let weights = kinds
        .iter()
        .map(|kind| {
            p.quotas
                .iter()
                .find(|q| Some(&q.0) == kind.as_ref())
                .map_or(1, |q| q.1)
        })
        .collect::<Vec<_>>();
    let sum = weights.iter().sum::<usize>();
    let mut budgets = weights.iter().map(|w| 120 * w / sum).collect::<Vec<_>>();
    let remain = 120 - budgets.iter().sum::<usize>();
    let mut ix = (0..weights.len()).collect::<Vec<_>>();
    ix.sort_by_key(|i| std::cmp::Reverse(120 * weights[*i] % sum));
    for &i in &ix[..remain] {
        budgets[i] += 1;
    }
    let order = format!(
        " ORDER BY coalesce(q.usage_count,0) {}, q.id DESC LIMIT ?",
        if p.review { "DESC" } else { "ASC" }
    );
    let mut selected = Vec::new();
    for (kind, budget) in kinds.iter().zip(budgets) {
        let mut par = params.clone();
        par.push(kind.clone().map_or(Sql::Null, Sql::Text));
        par.push(Sql::Integer(budget as i64));
        let mut st = c.prepare(&format!(
            "SELECT q.id{base} AND q.question_type IS ?{order}"
        ))?;
        selected.extend(
            st.query_map(params_from_iter(par), |r| r.get::<_, i64>(0))?
                .collect::<rusqlite::Result<Vec<_>>>()?,
        );
    }
    if selected.len() < 120 {
        let mut supplement = format!("SELECT q.id{base}");
        let mut par = params;
        in_set(&mut supplement, &mut par, "q.id", &selected, true);
        if !p.quotas.is_empty() {
            in_set(&mut supplement, &mut par, "q.question_type", &kinds, false)
        }
        par.push(Sql::Integer(120 - selected.len() as i64));
        let mut st = c.prepare(&(supplement + &order))?;
        selected.extend(
            st.query_map(params_from_iter(par), |r| r.get::<_, i64>(0))?
                .collect::<rusqlite::Result<Vec<_>>>()?,
        );
    }
    Ok(selected)
}
#[derive(Clone)]
struct Candidate {
    id: i64,
    kind: String,
    usage: i64,
    rank: usize,
    key: [u8; 32],
    main: BTreeSet<String>,
    names: BTreeSet<String>,
    aux: BTreeSet<String>,
    has_image: bool,
}
fn hydrate(c: &Connection, ids: &[i64], ts: &[&str]) -> Result<Vec<Candidate>> {
    use sha2::{Digest, Sha256};
    let ids = json!(ids).to_string();
    let mut st=c.prepare("SELECT j.question_id,j.role,j.point_code,k.name FROM question_knowledge_points j JOIN knowledge_points k ON k.code=j.point_code WHERE j.question_id IN (SELECT value FROM json_each(?)) ORDER BY j.id")?;
    let mut points = BTreeMap::<i64, Vec<(String, String, String)>>::new();
    for r in st.query_map([&ids], |r| {
        Ok((r.get::<_, i64>(0)?, (r.get(1)?, r.get(2)?, r.get(3)?)))
    })? {
        let (i, item) = r?;
        points.entry(i).or_default().push(item)
    }
    let mut st=c.prepare("SELECT id,coalesce(question_type,''),coalesce(usage_count,0),coalesce(content,''),coalesce(tags,''),coalesce(category_chapter,''),coalesce(category_knowledge,''),coalesce(image_paths,'[]'),coalesce(tikz_code,'') FROM questions WHERE id IN (SELECT value FROM json_each(?))")?;
    let mut rows = st.query([ids])?;
    let mut result = Vec::new();
    while let Some(r) = rows.next()? {
        let id = r.get(0)?;
        let content: String = r.get(3)?;
        let tags: String = r.get(4)?;
        let ch: String = r.get(5)?;
        let kg: String = r.get(6)?;
        let raw: String = r.get(7)?;
        let tikz: String = r.get(8)?;
        let (mut main, mut names, mut aux) = (BTreeSet::new(), BTreeSet::new(), BTreeSet::new());
        for (role, code, name) in points.remove(&id).unwrap_or_default() {
            if role == "main" {
                main.insert(code);
                names.insert(name);
            } else if role == "auxiliary" {
                aux.insert(name);
            }
        }
        let meta = format!("{ch} {kg} {tags}");
        let labels = names
            .iter()
            .map(String::as_str)
            .collect::<Vec<_>>()
            .join(" ");
        let rank = ts
            .iter()
            .map(|s| {
                5 * usize::from(labels.contains(s))
                    + 3 * usize::from(meta.contains(s))
                    + usize::from(content.contains(s))
            })
            .sum();
        let pics: Vec<String> =
            serde_json::from_str(&raw).map_err(|_| bad("候选图片引用异常，未自动选题。"))?;
        let stem = mathbank_search::strip_attribution(&content);
        let has_image = !pics.is_empty()
            || !tikz.trim().is_empty()
            || !reader::image_spans(stem, false).is_empty()
            || stem.contains(r"\begin{tikzpicture}")
            || ["如图", "见图", "图中", "下图", "左图", "右图"]
                .iter()
                .any(|k| stem.contains(k));
        let key: [u8; 32] = Sha256::digest(
            serde_json::to_vec(&(
                stem.chars()
                    .filter(|c| !c.is_whitespace())
                    .collect::<String>(),
                pics,
                tikz,
            ))
            .unwrap(),
        )
        .into();
        result.push(Candidate {
            id,
            kind: r.get(1)?,
            usage: r.get(2)?,
            rank,
            key,
            main,
            names,
            aux,
            has_image,
        })
    }
    Ok(result)
}
fn select(mut pool: Vec<Candidate>, p: &Plan) -> Vec<Candidate> {
    pool.sort_by(|a, b| {
        b.rank
            .cmp(&a.rank)
            .then_with(|| {
                if p.review {
                    b.usage.cmp(&a.usage)
                } else {
                    a.usage.cmp(&b.usage)
                }
            })
            .then_with(|| b.id.cmp(&a.id))
    });
    let (mut seen, mut covered, mut used) = (
        HashSet::new(),
        BTreeSet::new(),
        BTreeMap::<String, usize>::new(),
    );
    let mut out = Vec::new();
    while out.len() < p.limit {
        let mut best = None;
        let (mut relevance, mut novelty) = (0, 0);
        for (i, item) in pool.iter().enumerate() {
            if !p.quotas.is_empty()
                && used.get(&item.kind).copied().unwrap_or(0)
                    >= p.quotas
                        .iter()
                        .find(|q| q.0 == item.kind)
                        .map_or(0, |q| q.1)
            {
                continue;
            }
            if best.is_some() && item.rank < relevance {
                break;
            }
            let fresh = item.main.difference(&covered).count();
            if best.is_none() || fresh > novelty {
                best = Some(i);
                relevance = item.rank;
                novelty = fresh;
            }
        }
        let Some(idx) = best else { break };
        let item = pool.remove(idx);
        if !seen.insert(item.key) {
            continue;
        }
        covered.extend(item.main.iter().cloned());
        *used.entry(item.kind.clone()).or_default() += 1;
        out.push(item)
    }
    out
}
fn tally(items: impl Iterator<Item = String>, n: usize) -> Map<String, Value> {
    let mut counts = Map::new();
    for item in items {
        let val = counts.entry(item).or_insert(json!(0));
        *val = json!(val.as_u64().unwrap() + 1)
    }
    let mut entries = counts.into_iter().collect::<Vec<_>>();
    entries.sort_by_key(|v| std::cmp::Reverse(v.1.as_u64().unwrap_or(0)));
    entries.into_iter().take(n).collect()
}
fn prepare(c: &Connection, active: &str, v: &Value) -> Result<(Plan, Value, Vec<Candidate>)> {
    if v.get("expected_version_code").is_some_and(|s| {
        !s.is_null()
            && !s
                .as_str()
                .is_some_and(|s| s.trim().eq_ignore_ascii_case(active))
    }) {
        return Err(super::error(409, "教材版本已变化，请刷新后重试。"));
    }
    let mut p = parse(v)?;
    let q = query(v, active, &p)?;
    if !p.negative_topics.is_empty() {
        return Err(bad(
            "排除主题范围需明确：请改用排除检索规则，本次未自动选题。",
        ));
    }
    let key = match text(v, "reference_mode")? {
        "" | "recent_gaokao" => v
            .get("reference_key")
            .filter(|v| !v.is_null())
            .map(|x| x.as_str().ok_or_else(|| bad("参考卷标识无效。")))
            .transpose()?,
        "none" => Some("none"),
        _ => return Err(bad("请选择近年高考参考或不使用参考。")),
    };
    let reference = exams::reference_context(c, key)?;
    if p.whole && p.quotas.is_empty() && p.single.is_empty() && p.positive.is_empty() {
        if let Some(full) = reference["references"].as_array().and_then(|a| {
            a.iter()
                .find(|r| r["complete"] == true && r["question_count"] == p.limit)
        }) {
            if let Some(quotas) = full["type_counts"].as_object() {
                p.quotas = quotas
                    .iter()
                    .filter_map(|(k, v)| v.as_u64().map(|n| (k.clone(), n as usize)))
                    .collect();
            }
        }
    }
    let ts = if p.no_scope { vec![] } else { terms(&p.topics) };
    let (filter, binds) = reader::paper_filter(c, &q)
        .map_err(|_| bad("本地选题无法应用这些筛选条件，未扩大范围。"))?;
    let ids = candidates(c, &p, filter, binds, &ts)?;
    let pool = hydrate(c, &ids, &ts)?;
    Ok((p, reference, pool))
}
pub(super) fn local(c: &Connection, active: &str, v: &Value) -> Result<Value> {
    let (p, reference, pool) = prepare(c, active, v)?;
    let candidate_count = pool.len();
    let ts = if p.no_scope { vec![] } else { terms(&p.topics) };
    let chosen = select(pool, &p);
    let rows = web::paper_rows(c, &chosen.iter().map(|x| x.id).collect::<Vec<_>>(), active)?;
    let count = chosen.len();
    let types = tally(chosen.iter().map(|r| r.kind.clone()), usize::MAX);
    let qc: Map<String, Value> = p
        .quotas
        .iter()
        .map(|(k, n)| (k.clone(), json!(n)))
        .collect();
    let mut summary = json!({"requested":p.limit,"selected":count,"candidate_count":candidate_count,"type_counts":types,"requested_type_counts":qc,
        "main_knowledge_counts":tally(chosen.iter().flat_map(|r|r.names.iter().cloned()),24),"auxiliary_knowledge_counts":tally(chosen.iter().flat_map(|r|r.aux.iter().cloned()),16),"shortfall":p.limit-count});
    if !p.quotas.is_empty() {
        summary["type_shortfalls"] = Value::Object(
            p.quotas
                .iter()
                .filter_map(|(k, n)| {
                    let d = n
                        .saturating_sub(types.get(k).and_then(Value::as_u64).unwrap_or(0) as usize);
                    (d > 0).then(|| (k.clone(), json!(d)))
                })
                .collect(),
        )
    }
    let reading=chosen.iter().map(|r|json!({"id":r.id,"basis":"local_unreviewed","text_complete":false,"image_complete":false,"text_provided_complete":false,"image_provided_complete":false,"needs_image":r.has_image,"image_state":if r.has_image{"not_provided_or_not_reviewed"}else{"not_needed"}})).collect::<Vec<_>>();
    let mut warnings = reference["warnings"]
        .as_array()
        .cloned()
        .unwrap_or_default();
    warnings.push(json!(
        "本地规则不复核题干、图片、课程标准或高考卷来源。请教师核对。"
    ));
    if count < p.limit {
        warnings.push(json!(format!(
            "当前筛选与去重后仅选出{count}道，距目标缺{}道；未扩大筛选范围。",
            p.limit - count
        )))
    }

    Ok(
        json!({"status":"success","data":rows,"count":count,"model_used":"本地筛选","selection_engine":"local","fallback":false,
        "ai_analysis":format!("本地规则按已识别主题、主考点覆盖和使用记录选出 {count}/{} 道。未调用模型，未保存试卷。",p.limit),
        "warnings":warnings,"selection_summary":summary,"selection_reading":{"model_calls":0,"stages":[],"review_required":false,"review":{},"selected":reading},
        "selection_plan":{"topics":p.topics,"scoped_topics":ts,"excluded_question_types":p.negative,"review":p.review,"excluded_count":p.exclude.len(),"requested_count":p.limit,"type_counts":qc},"reference_profile":reference}),
    )
}

mod review;
pub(super) fn ai(lib: &super::Library, payload: &Value) -> Result<Value> {
    review::run(lib, payload)
}

mod standards;
pub(super) fn standards_catalog() -> Result<Value> {
    standards::catalog()
}
pub(super) fn standards_review(lib: &super::Library, v: &Value) -> Result<Value> {
    standards::run(lib, v)
}
