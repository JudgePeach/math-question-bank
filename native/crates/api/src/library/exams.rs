//! Bounded, read-only reference selector; local provenance is not authentication.
use super::*;
use regex::Regex;
use std::{collections::BTreeSet, sync::LazyLock};

static YEAR: LazyLock<Regex> =
    LazyLock::new(|| Regex::new(r"^(20[0-9]{2})(?:年)?[·•,，、:：-]*").unwrap());
static NUMBER: LazyLock<Regex> =
    LazyLock::new(|| Regex::new(r"[·•,，、:：-]*(?:第)?([1-9][0-9]?)(?:题|[.．])?$").unwrap());
static EXAM: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(concat!(
        r"^(?:(?:高考真题|高考|数学)[:：·•,，、-]*)?",
        r"(?P<name>(?:(?:全国|新课标|新高考)(?P<volume>[一二三123ⅠⅡⅢIVI]+)卷|",
        r"(?:北京|天津|上海|浙江|江苏|山东|海南)(?:高考)?(?:数学)?卷?))",
        r"(?P<track>[（(]?[文理](?:科)?[）)]?)?(?:数学)?(?:高考真题|高考|真题)?$"
    ))
    .unwrap()
});
static NOISE: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new("模拟|一模|二模|三模|联考|适应|预测|改编|原创|讲义|专题|复习|选编|汇编|精选|链接|练习|月考|期中|期末|押题|备考|练考|训练").unwrap()
});
#[derive(Debug)]
struct Source {
    year: i32,
    series: String,
    title: String,
    number: Option<u8>,
}
fn source(label: &str) -> Option<Source> {
    if label.chars().count() > 100 || NOISE.is_match(label) {
        return None;
    }
    let compact: String = label.chars().filter(|c| !c.is_whitespace()).collect();
    let compact = compact.trim_matches(&['（', '(', ')', '）', '[', ']', '【', '】'][..]);
    let y = YEAR.captures(compact)?;
    let year = y[1].parse().ok()?;
    let mut rest = &compact[y.get(0)?.end()..];
    let n = NUMBER.captures(rest);
    let number = n.as_ref().and_then(|n| n[1].parse().ok());
    if let Some(n) = n {
        rest = &rest[..n.get(0)?.start()];
    }
    let e = EXAM.captures(rest.trim_matches(
        &[
            '·', '•', ',', '，', '、', ':', '：', '-', '(', ')', '（', '）',
        ][..],
    ))?;
    let name = e.name("name")?.as_str();
    let mut series = if let Some(v) = e.name("volume") {
        let n = match v.as_str() {
            "一" | "1" | "Ⅰ" | "I" => 1,
            "二" | "2" | "Ⅱ" | "II" => 2,
            "三" | "3" | "Ⅲ" | "III" => 3,
            _ => return None,
        };
        format!("national_{n}")
    } else {
        name.replace("高考", "")
            .replace("数学", "")
            .replace('卷', "")
    };
    let track = e.name("track").map(|v| v.as_str()).unwrap_or("");
    if !track.is_empty() {
        series.push_str(if track.contains('文') {
            "_文"
        } else {
            "_理"
        });
    }
    Some(Source {
        year,
        series,
        title: format!("{year}年{name}{track}"),
        number,
    })
}
struct Row {
    id: i64,
    kind: String,
    difficulty: String,
    number: Option<u8>,
}
struct Group {
    src: Source,
    duplicate: bool,
    numbers: BTreeSet<u8>,
    rows: Vec<Row>,
    complete: bool,
}
fn profiles(c: &Connection) -> Result<Vec<Value>> {
    let mut groups = HashMap::<(i32, String), Group>::new();
    let mut s = c.prepare(
        "SELECT id,source,question_type,difficulty FROM questions
        WHERE source LIKE '20%' AND source LIKE '%卷%' AND length(source)<=100
        ORDER BY source DESC,id DESC LIMIT 6000",
    )?;
    let mut rows = s.query([])?;
    while let Some(r) = rows.next()? {
        let Some(src) = source(&r.get::<_, String>(1)?) else {
            continue;
        };
        let number = src.number;
        let g = groups
            .entry((src.year, src.series.clone()))
            .or_insert_with(|| Group {
                src,
                duplicate: false,
                numbers: Default::default(),
                rows: vec![],
                complete: false,
            });
        if number.is_some_and(|n| !g.numbers.insert(n)) {
            g.duplicate = true;
            continue;
        }
        let difficulty = r
            .get::<_, Option<String>>(3)?
            .filter(|x| !x.is_empty())
            .unwrap_or_else(|| "未标注".into());
        g.rows.push(Row {
            id: r.get(0)?,
            kind: r
                .get::<_, Option<String>>(2)?
                .unwrap_or_else(|| "null".into()),
            difficulty,
            number,
        });
    }
    let years: BTreeSet<_> = groups.keys().map(|(y, _)| *y).collect();
    let years: HashSet<_> = years.into_iter().rev().take(3).collect();
    let mut groups: Vec<_> = groups
        .into_values()
        .filter(|g| years.contains(&g.src.year))
        .collect();
    for g in &mut groups {
        if !g.numbers.is_empty() {
            g.rows.retain(|r| r.number.is_some());
        }
        let n = g.numbers.last().copied().unwrap_or(0);
        g.complete = matches!(n, 19 | 22 | 23)
            && usize::from(n) == g.numbers.len()
            && !g.duplicate
            && g.rows.len() == usize::from(n);
        g.rows.sort_by_key(|r| (r.number.unwrap_or(100), r.id));
    }
    groups.sort_by_key(|g| (-g.src.year, !g.complete, g.src.series.clone()));
    groups.truncate(24);
    let ids: Vec<_> = groups
        .iter()
        .flat_map(|g| g.rows.iter().map(|r| r.id))
        .collect();
    let mut labels = HashMap::<i64, Vec<(String, String)>>::new();
    for chunk in ids.chunks(500) {
        let p = std::iter::repeat_n("?", chunk.len())
            .collect::<Vec<_>>()
            .join(",");
        let sql=format!("SELECT q.question_id,k.code,k.name FROM question_knowledge_points q JOIN knowledge_points k ON k.code=q.point_code WHERE q.role='main' AND q.question_id IN ({p})");
        let mut stmt = c.prepare(&sql)?;
        let mut rows = stmt.query(rusqlite::params_from_iter(chunk))?;
        while let Some(r) = rows.next()? {
            labels
                .entry(r.get(0)?)
                .or_default()
                .push((r.get(1)?, r.get(2)?));
        }
    }
    let mut result = Vec::new();
    for g in groups {
        let mut kinds = HashMap::<String, usize>::new();
        let mut difficulties = HashMap::<String, usize>::new();
        let mut points = HashMap::<(String, String), (usize, usize)>::new();
        let mut slots = Vec::new();
        let ids: Vec<_> = g.rows.iter().map(|r| r.id).collect();
        for r in g.rows {
            *kinds.entry(r.kind.clone()).or_default() += 1;
            *difficulties.entry(r.difficulty.clone()).or_default() += 1;
            let ps = labels.get(&r.id).map(Vec::as_slice).unwrap_or_default();
            for p in ps {
                let pos = points.len();
                points.entry(p.clone()).or_insert((0, pos)).0 += 1;
            }
            slots.push(json!({"number":r.number,"question_type":if r.kind=="null" {Value::Null}else{json!(r.kind)},"difficulty_label":r.difficulty,
                "main_knowledge_points":ps.iter().take(12).map(|(code,name)|json!({"code":code,"name":name})).collect::<Vec<_>>() }));
        }
        let mut points: Vec<_> = points.into_iter().collect();
        points.sort_by_key(|(_, (n, pos))| (std::cmp::Reverse(*n), *pos));
        result.push(json!({"_ids":ids,"key":format!("{}:{}",g.src.year,g.src.series),"series":g.src.series,"year":g.src.year,
            "title":g.src.title,"question_count":slots.len(),"type_counts":kinds,"difficulty_labels":difficulties,"complete":g.complete,
            "completeness_note":if g.complete{"库内题号连续且数量符合常见整卷；来源未经外部核验。"}else{"库内仅有部分题目或题号不完整，题型比例仅供观察，不作为整卷配额。"},
            "main_knowledge_counts":points.into_iter().take(20).map(|((code,name),(n,_))|json!({"code":code,"name":name,"count":n})).collect::<Vec<_>>(),"slots":slots}));
    }
    Ok(result)
}
pub(super) fn list(c: &Connection) -> Result<Value> {
    let mut all = profiles(c)?;
    for p in &mut all {
        p.as_object_mut()
            .expect("constructed object")
            .remove("_ids");
    }
    Ok(json!({"status":"success","data":all}))
}
pub(super) fn reference_context(c: &Connection, key: Option<&str>) -> Result<Value> {
    if key == Some("none") {
        return Ok(json!({"enabled":false,"reference_key":"none","references":[],"warnings":[]}));
    }
    let all = profiles(c)?;
    let choice = match key {
        Some(k) if k.chars().count() > 100 => return Err(bad("参考卷标识无效。")),
        Some(k) if !k.is_empty() && k != "auto" => Some(
            all.iter()
                .find(|v| v["key"] == k)
                .ok_or_else(|| bad("参考卷已不存在或不在最近三年收录范围内，请刷新参考卷列表。"))?,
        ),
        _ => all
            .iter()
            .find(|v| v["complete"] == true)
            .or_else(|| all.first()),
    };
    let Some(choice) = choice else {
        return Ok(
            json!({"enabled":true,"reference_key":"auto","references":[],"warnings":["题库中未找到可识别的近年高考卷来源，本次仅按教师要求选题。"]}),
        );
    };
    let mut related = vec![choice];
    if choice["complete"] == true {
        related.extend(
            all.iter()
                .filter(|p| {
                    p["complete"] == true
                        && p["series"] == choice["series"]
                        && p["type_counts"] == choice["type_counts"]
                        && p["year"].as_i64() < choice["year"].as_i64()
                })
                .take(2),
        );
    }
    let mut out = Vec::new();
    let mut q = c.prepare("SELECT question_type,source,content FROM questions WHERE id=?")?;
    for profile in related {
        let ids = profile["_ids"].as_array().expect("constructed id array");
        let mut seen = HashSet::new();
        let mut samples = Vec::new();
        for n in 0..5 {
            let Some(id) = ids
                .get(
                    (n as f64 * (ids.len().saturating_sub(1)) as f64 / 4.0).round_ties_even()
                        as usize,
                )
                .and_then(Value::as_i64)
            else {
                continue;
            };
            if !seen.insert(id) {
                continue;
            }
            if let Some((t, s, content)) = q
                .query_row([id], |r| {
                    Ok((
                        r.get::<_, Option<String>>(0)?,
                        r.get::<_, Option<String>>(1)?,
                        r.get::<_, Option<String>>(2)?,
                    ))
                })
                .optional()?
            {
                let body = mathbank_search::strip_attribution(content.as_deref().unwrap_or(""));
                samples.push(json!({"id":id,"question_type":t,"source":s,"stem_excerpt":body.chars().take(1200).collect::<String>(),"excerpt_truncated":body.chars().nth(1200).is_some()}));
            }
        }
        let mut v = profile.clone();
        v.as_object_mut()
            .expect("constructed object")
            .remove("_ids");
        v["samples"] = samples.into();
        out.push(v);
    }
    let warnings = if out.iter().any(|p| p["complete"] != true) {
        vec!["部分参考卷收录不完整，只参考可见设问与考点，不套用其题型比例。"]
    } else {
        vec![]
    };
    Ok(json!({"enabled":true,"reference_key":choice["key"],"references":out,"warnings":warnings}))
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn profile_is_local_evidence_not_a_provenance_guess() {
        let c = Connection::open_in_memory().unwrap();
        c.execute_batch("CREATE TABLE questions(id INTEGER, source TEXT,question_type TEXT,difficulty TEXT, content TEXT DEFAULT 'fixture');
            CREATE TABLE question_knowledge_points(question_id INTEGER,role TEXT,point_code TEXT);
            CREATE TABLE knowledge_points(code TEXT,name TEXT);
            INSERT INTO knowledge_points VALUES('KP','数列'); INSERT INTO question_knowledge_points VALUES(1,'main','KP');").unwrap();
        for i in 1..=19 {
            c.execute("INSERT INTO questions(id,source,question_type,difficulty) VALUES(?,?,'single_choice','normal')",params![i,format!("2025年新高考Ⅰ卷第{i}题")]).unwrap();
        }
        for (id, name) in [
            (100, "2025年模拟新高考Ⅰ卷"),
            (101, "2025年新高考Ⅰ卷"),
            (102, "2023年北京卷第3题"),
        ] {
            c.execute(
                "INSERT INTO questions(id,source,question_type,difficulty) VALUES(?,?,NULL,'')",
                params![id, name],
            )
            .unwrap();
        }
        let p = list(&c).unwrap();
        let profiles = p["data"].as_array().unwrap();
        assert_eq!(
            reference_context(&c, None).unwrap()["references"][0]["samples"]
                .as_array()
                .unwrap()
                .len(),
            5
        );
        assert!(reference_context(&c, Some("unknown")).is_err());
        assert_eq!(
            reference_context(&c, Some("none")).unwrap()["enabled"],
            false
        );
        assert_eq!(profiles.len(), 2);
        assert_eq!(profiles[0]["complete"], true);
        assert_eq!(profiles[0]["question_count"], 19);
        assert_eq!(
            profiles[0]["slots"][0]["main_knowledge_points"][0]["code"],
            "KP"
        );
        assert_eq!(profiles[1]["difficulty_labels"]["未标注"], 1);
        c.execute("INSERT INTO questions(id,source,question_type,difficulty) VALUES(103,'2025年新高考Ⅰ卷第1题',NULL,'')",[]).unwrap();
        assert_eq!(list(&c).unwrap()["data"][0]["complete"], false);
    }
}
