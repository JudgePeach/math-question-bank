use super::*;
use regex::Regex;
use std::sync::LazyLock;
use unicode_normalization::UnicodeNormalization;

type Label = (String, String);
type Binding = (Option<i64>, &'static str, &'static str);
pub(super) fn sync(c: &Connection, id: i64, v: &Value) -> Result<()> {
    let mut affected = labels(c, id)?;
    let defs = definitions(text(v, "source"))?;
    let namespace = defs.first().map_or("", |((name, _), _)| name.as_str());
    c.execute(
        "DELETE FROM question_source_labels WHERE question_id=?",
        [id],
    )?;
    for (key, original) in &defs {
        affected.insert(key.clone());
        c.execute(
            "INSERT INTO question_source_labels(question_id,book_key,label_key,original_label)
            VALUES(?,?,?,?)",
            params![id, key.0, key.1, original],
        )?;
    }
    refresh(c, affected)?;
    let mut previous: HashMap<Label, HashSet<Option<i64>>> = HashMap::new();
    let mut blocked = HashSet::new();
    let mut exact = HashMap::new();
    let mut stmt = c.prepare(
        "SELECT book_key,label_key,target_question_id,resolution_state,reason,field,text
        FROM question_references WHERE source_question_id=? ORDER BY start,id",
    )?;
    let mut rows = stmt.query([id])?;
    while let Some(r) = rows.next()? {
        let key: Label = (r.get(0)?, r.get(1)?);
        if r.get::<_, String>(3)? == "resolved" {
            let target = r.get::<_, Option<i64>>(2)?;
            exact
                .entry((key.clone(), r.get::<_, String>(5)?, r.get::<_, String>(6)?))
                .or_insert_with(std::collections::VecDeque::new)
                .push_back(target);
            previous.entry(key).or_default().insert(target);
        } else if r.get::<_, String>(4)? == "multiple_previous_reference_targets" {
            blocked.insert(key);
        }
    }
    c.execute(
        "DELETE FROM question_references WHERE source_question_id=?",
        [id],
    )?;
    for field in ["content", "answer_markdown", "review"] {
        let body = text(v, field);
        let items = extract(body, namespace)?;
        if items.is_empty() {
            continue;
        }
        let digest = hash(body);
        let offsets: Vec<_> = body
            .char_indices()
            .map(|p| p.0)
            .chain([body.len()])
            .collect();
        for item in items {
            let value = &body[item.span.clone()];
            let key = item.key;
            let preserved = exact
                .get_mut(&(key.clone(), field.to_owned(), value.to_owned()))
                .and_then(|a| a.pop_front())
                .or_else(|| {
                    previous
                        .get(&key)
                        .filter(|a| a.len() == 1)?
                        .iter()
                        .next()
                        .copied()
                });
            let (target, state, reason) = if let Some(target) = preserved {
                (
                    target,
                    "resolved",
                    if target.is_none() {
                        "target_deleted"
                    } else {
                        ""
                    },
                )
            } else if blocked.contains(&key) || previous.contains_key(&key) {
                (None, "ambiguous", "multiple_previous_reference_targets")
            } else if !item.reason.is_empty() {
                (None, "unresolved", item.reason)
            } else {
                resolve(c, &key)?
            };
            let start = offsets
                .binary_search(&item.span.start)
                .map_err(|_| invalid())?;
            let end = offsets
                .binary_search(&item.span.end)
                .map_err(|_| invalid())?;
            c.execute("INSERT INTO question_references(source_question_id,target_question_id,field,start,end,
                text,label_key,book_key,field_sha256,prefix,suffix,resolution_state,reason)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",params![id,target,field,start as i64,end as i64,value,key.1,key.0,digest,
                &body[offsets[start.saturating_sub(24)]..item.span.start],
                &body[item.span.end..offsets[(end+24).min(offsets.len()-1)]],state,reason])?;
        }
    }
    Ok(())
}
pub(super) fn labels(c: &Connection, id: i64) -> Result<HashSet<Label>> {
    let mut stmt =
        c.prepare("SELECT book_key,label_key FROM question_source_labels WHERE question_id=?")?;
    let keys = stmt
        .query_map([id], |r| Ok((r.get(0)?, r.get(1)?)))?
        .collect::<rusqlite::Result<_>>()?;
    Ok(keys)
}
fn definitions(source: &str) -> Result<Vec<(Label, String)>> {
    let Some((name, body)) = source.split_once(['|', '｜']) else {
        return Ok(vec![]);
    };
    let name = book(name);
    if name.is_empty() || name.chars().count() > 200 {
        return Ok(vec![]);
    }
    let mut seen = HashSet::new();
    let mut defs = vec![];
    for item in extract(body, &name)? {
        if item.reason.is_empty() && item.key.0 == name && seen.insert(item.key.clone()) {
            let original = &body[item.span];
            if original.chars().count() > 200 {
                return Err(invalid());
            }
            defs.push((item.key, original.to_owned()));
        }
    }
    Ok(defs)
}
fn resolve(c: &Connection, key: &Label) -> Result<Binding> {
    if key.1.is_empty() {
        return Ok((None, "unresolved", "invalid_source_number"));
    }
    if key.0.is_empty() {
        return Ok((None, "unresolved", "missing_explicit_book_source"));
    }
    let mut stmt = c.prepare_cached(
        "SELECT q.id,q.source FROM question_source_labels l JOIN questions q
        ON l.question_id=q.id WHERE book_key=? AND label_key=?",
    )?;
    let mut found = None;
    for row in stmt.query_map(params![key.0, key.1], |r| {
        Ok((r.get::<_, i64>(0)?, r.get::<_, Option<String>>(1)?))
    })? {
        let (id, source) = row?;
        if definitions(&source.unwrap_or_default())
            .is_ok_and(|defs| defs.iter().any(|(k, _)| k == key))
        {
            if found.is_some() {
                return Ok((None, "ambiguous", "multiple_source_targets"));
            }
            found = Some(id);
        }
    }
    Ok(if found.is_some() {
        (found, "resolved", "")
    } else {
        (None, "unresolved", "target_not_found")
    })
}
pub(super) fn refresh(c: &Connection, keys: HashSet<Label>) -> Result<()> {
    for key in keys {
        let mut stmt=c.prepare_cached("SELECT r.id,r.field_sha256,CASE r.field WHEN 'content' THEN q.content
            WHEN 'answer_markdown' THEN q.answer_markdown ELSE q.review END FROM question_references r
            JOIN questions q ON r.source_question_id=q.id WHERE r.book_key=? AND r.label_key=? AND
            r.resolution_state<>'resolved' AND r.reason<>'multiple_previous_reference_targets'")?;
        let ids = stmt
            .query_map(params![key.0, key.1], |r| {
                Ok((
                    r.get::<_, i64>(0)?,
                    r.get::<_, String>(1)?,
                    r.get::<_, Option<String>>(2)?,
                ))
            })?
            .collect::<rusqlite::Result<Vec<_>>>()?;
        if ids.is_empty() {
            continue;
        }
        let (target, state, reason) = resolve(c, &key)?;
        for (id, digest, body) in ids {
            if hash(body.unwrap_or_default()) == digest {
                c.execute("UPDATE question_references SET target_question_id=?,resolution_state=?,reason=? WHERE id=?",
                    params![target,state,reason,id])?;
            }
        }
    }
    Ok(())
}
fn extract(s: &str, namespace: &str) -> Result<Vec<Citation>> {
    if s.chars().count() > 500_000 {
        return Err(bad("交叉引用文本超过长度上限"));
    }
    if !s.contains(['例', '变']) {
        return Ok(vec![]);
    }
    const DIGITS: &str = r"([0-9０-９]+(?:[ \t　]*[.．·∙⋅][ \t　]*[0-9０-９]+)+)";
    static HEAD: LazyLock<Regex> =
        LazyLock::new(|| Regex::new(&format!(r"(变式题|变式|例题|例)[ \t　]*{DIGITS}")).unwrap());
    static TAIL: LazyLock<Regex> = LazyLock::new(|| {
        Regex::new(&format!(r"^[ \t　]*(以及|、|，|,|和|及|与|或|/|至|到|～|~|—|–|-)[ \t　]*(变式题|变式|例题|例)?[ \t　]*{DIGITS}")).unwrap()
    });
    static BOOK: LazyLock<Regex> = LazyLock::new(|| {
        Regex::new(
            r"《([^《》\n]{1,200})》\s*(?:(?:书)?中(?:的)?|的|内(?:的)?|一书(?:中(?:的)?)?)?\s*$",
        )
        .unwrap()
    });
    static SUSPECT: LazyLock<Regex> = LazyLock::new(|| {
        Regex::new(r"(?:变式题|变式|例题|例)[ \t　]*(?:\d+[.．·∙⋅\d \t　]*|[xX?？])").unwrap()
    });
    let view = prose(s);
    let mut result = vec![];
    let mut until = 0;
    for head in HEAD.captures_iter(&view) {
        let m = head.get(0).unwrap();
        if m.start() < until {
            continue;
        }
        let rest = &view[m.end()..];
        if rest.starts_with(['.', '．', '·', '∙', '⋅'])
            && rest
                .trim_start_matches(['.', '．', '·', '∙', '⋅', ' ', '\t', '　'])
                .starts_with(|c: char| c.is_ascii_digit())
        {
            continue;
        }
        let mut start = m.start();
        let mut end = m.end();
        let mut kind = head.get(1).unwrap().as_str();
        let mut key = label(kind, &head[2]);
        let prefix = &view[..start];
        let cutoff = prefix.char_indices().rev().nth(219).map_or(0, |x| x.0);
        let source = BOOK
            .captures(&prefix[cutoff..])
            .map_or_else(|| namespace.to_owned(), |c| book(&c[1]));
        loop {
            let mut tail = TAIL.captures(&view[end..]);
            let mut keys = vec![key.clone()];
            if let Some(t) = tail
                .as_ref()
                .filter(|t| matches!(&t[1], "至" | "到" | "～" | "~" | "—" | "–" | "-"))
            {
                kind = t.get(2).map_or(kind, |m| m.as_str());
                keys = expand(&key, &label(kind, &t[3]));
                end += t.get(0).unwrap().end();
                tail = TAIL.captures(&view[end..]);
            }
            if keys.is_empty() {
                keys.push(String::new())
            }
            for mut key in keys {
                let mut name = source.clone();
                let mut reason = if key.is_empty() {
                    "range_requires_multiple_targets"
                } else {
                    ""
                };
                if key.chars().count() > 100 {
                    key.clear();
                    reason = "source_number_too_long"
                }
                if name.chars().count() > 200 {
                    name.clear();
                    reason = "book_name_too_long"
                }
                result.push(Citation {
                    key: (name, key),
                    span: start..end,
                    reason,
                });
                if result.len() > 512 {
                    return Err(bad("单字段交叉引用超过数量上限"));
                }
            }
            until = end;
            let Some(t) = tail else { break };
            if matches!(&t[1], "至" | "到" | "～" | "~" | "—" | "–" | "-") {
                break;
            }
            kind = t.get(2).map_or(kind, |m| m.as_str());
            start = end + t.get(2).or_else(|| t.get(3)).unwrap().start();
            end += t.get(0).unwrap().end();
            key = label(kind, &t[3]);
        }
    }
    for m in SUSPECT.find_iter(&view) {
        if !result.iter().any(|r| r.span.contains(&m.start())) {
            result.push(Citation {
                key: (namespace.into(), "".into()),
                span: m.range(),
                reason: "incomplete_or_placeholder_number",
            });
            if result.len() > 512 {
                return Err(bad("单字段交叉引用超过数量上限"));
            }
        }
    }
    result.sort_by_key(|r| r.span.start);
    Ok(result)
}
struct Citation {
    key: Label,
    span: std::ops::Range<usize>,
    reason: &'static str,
}
fn book(s: &str) -> String {
    s.nfkc()
        .collect::<String>()
        .split_whitespace()
        .collect::<Vec<_>>()
        .join(" ")
}
fn label(kind: &str, s: &str) -> String {
    let prefix = if kind.starts_with("变式") {
        "变式"
    } else {
        "例"
    };
    let digits = s
        .nfkc()
        .filter(|c| !c.is_whitespace())
        .collect::<String>()
        .replace(['·', '∙', '⋅'], ".");
    let parts: Vec<_> = digits
        .split('.')
        .map(|s| {
            let d = s.trim_start_matches('0');
            if d.is_empty() {
                "0"
            } else {
                d
            }
        })
        .collect();
    format!("{}{}", prefix, parts.join("."))
}
fn expand(first: &str, last: &str) -> Vec<String> {
    let (Some((a, lo)), Some((b, hi))) = (first.rsplit_once('.'), last.rsplit_once('.')) else {
        return vec![];
    };
    let (Ok(lo), Ok(hi)) = (lo.parse::<u64>(), hi.parse::<u64>()) else {
        return vec![];
    };
    if a != b || hi < lo || hi - lo >= 50 {
        return vec![];
    }
    (lo..=hi).map(|n| format!("{a}.{n}")).collect()
}
pub(super) fn escaped(s: &str, pos: usize) -> bool {
    s.as_bytes()[..pos]
        .iter()
        .rev()
        .take_while(|b| **b == b'\\')
        .count()
        % 2
        != 0
}
fn prose(s: &str) -> String {
    mask(s, true, true)
}
pub(super) fn mask(s: &str, math: bool, links: bool) -> String {
    static OPEN: LazyLock<Regex> = LazyLock::new(|| {
        Regex::new(
        r#"(?ims)<!--.*?(?:-->|\z)|<(code|pre|mathbank-math)\b[^>]*>|<[^>\n]*>|!?\[[^\]\n]*\]\([^\n)]*\)|(?:https?|ftp)://[^\s<>"']+|`+|^~{3,}|\$\$?|\\[\[(]|\\begin\s*\{(equation\*?|align\*?|alignat\*?|gather\*?|multline\*?|displaymath|math|aligned|alignedat|gathered|split|array|cases|[pbBvV]?matrix|smallmatrix|verbatim\*?|lstlisting|minted|tikzpicture)\}|\\(?:verb|Verb|lstinline)\*?([^\s])|\\(?:url|path|detokenize|texttt)\{"#
    ).unwrap()
    });
    let mut result = s.as_bytes().to_vec();
    let mut pos = 0;
    while let Some(cap) = OPEN.captures_at(s, pos) {
        let m = cap.get(0).unwrap();
        pos = m.end();
        if escaped(s, m.start()) {
            continue;
        }
        if !links
            && (m.as_str().starts_with('!') || m.as_str().to_ascii_lowercase().starts_with("<img"))
        {
            continue;
        }
        if !math
            && (m.as_str().starts_with('$')
                || matches!(m.as_str(), r"\(" | r"\[")
                || cap.get(2).is_some_and(|env| {
                    !matches!(
                        env.as_str(),
                        "verbatim"
                            | "verbatim*"
                            | "Verbatim"
                            | "Verbatim*"
                            | "lstlisting"
                            | "minted"
                            | "tikzpicture"
                    )
                }))
        {
            continue;
        }
        let close = if let Some(tag) = cap.get(1) {
            format!("</{}>", tag.as_str())
        } else if let Some(env) = cap.get(2) {
            format!("\\end{{{}}}", env.as_str())
        } else if let Some(delim) = cap.get(3) {
            delim.as_str().into()
        } else {
            match m.as_str() {
                r"\(" => r"\)".into(),
                r"\[" => r"\]".into(),
                t if t.ends_with('{') => "}".into(),
                t if t.starts_with(['`', '~', '$']) => t.into(),
                _ => String::new(),
            }
        };
        if !close.is_empty() {
            pos = s[pos..]
                .match_indices(&close)
                .map(|(n, _)| pos + n)
                .find(|&n| !escaped(s, n))
                .map_or(s.len(), |n| n + close.len());
        }
        for b in &mut result[m.start()..pos] {
            if *b != b'\n' {
                *b = b' '
            }
        }
    }
    String::from_utf8(result).expect("masked complete characters")
}
