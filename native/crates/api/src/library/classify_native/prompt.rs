//! Same active textbook and conservative catalogue prompts as the source
//! application. Slots are replaced in a *single* pass, so a locally added
//! name that looks like another slot is always plain data.
use super::*;
const KNOWLEDGE: &str = include_str!(
    "../../../../../../mathbank/resources/knowledge_prompt_profiles/conservative_knowledge.v1.txt"
);
const CLASSIFY:&str=include_str!("../../../../../../mathbank/resources/knowledge_prompt_profiles/conservative_classification.v1.txt");
fn py_quote(value: &str) -> String {
    let quote = if value.contains('\'') && !value.contains('"') {
        '"'
    } else {
        '\''
    };
    let mut out = String::new();
    out.push(quote);
    for c in value.chars() {
        match c {
            '\n' => out += "\\n",
            '\r' => out += "\\r",
            '\t' => out += "\\t",
            '\\' => out += "\\\\",
            x if x == quote => {
                out.push('\\');
                out.push(c)
            }
            x if x.is_control() => out += &format!("\\x{:02x}", x as u32),
            _ => out.push(c),
        }
    }
    out.push(quote);
    out
}
fn template(source: &str, slots: &[(&str, String)]) -> String {
    let source = source.replace("\r\n", "\n");
    let mut out = String::new();
    let mut from = 0;
    static SLOT: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"<MB_[A-Z_]+>").unwrap());
    for m in SLOT.find_iter(&source) {
        out.push_str(&source[from..m.start()]);
        out.push_str(
            slots
                .iter()
                .find(|(k, _)| *k == m.as_str())
                .map_or(m.as_str(), |(_, v)| v.as_str()),
        );
        from = m.end()
    }
    out.push_str(&source[from..]);
    out
}
fn curriculum_text(s: &Snapshot) -> String {
    let mut lines = String::new();
    for (book, chapters) in s.tree.as_object().into_iter().flatten() {
        lines += &format!("- {book}:\n");
        for (chapter, sections) in chapters.as_object().into_iter().flatten() {
            let repr = sections
                .as_array()
                .into_iter()
                .flatten()
                .filter_map(Value::as_str)
                .map(py_quote)
                .collect::<Vec<_>>()
                .join(", ");
            lines += &format!("  - {chapter}: [{repr}]\n")
        }
    }
    lines
}
fn boundary_notes(s: &Snapshot) -> String {
    static DEFINITIONS: LazyLock<Value> = LazyLock::new(|| {
        serde_json::from_str(include_str!("boundaries.json")).expect("shipped scope notes")
    });
    let mut notes = vec![];
    for record in DEFINITIONS.as_array().unwrap() {
        let code = &record[0];
        let Some(row) = s
            .compact
            .as_array()
            .and_then(|a| a.iter().find(|p| p[0] == *code))
        else {
            continue;
        };
        if row.as_array().is_some_and(|r| {
            r.iter().skip(1).any(|name| {
                record[1]
                    .as_array()
                    .unwrap()
                    .iter()
                    .any(|n| n.as_str() == name.as_str().map(str::trim))
            })
        }) {
            notes.push(json!([code, record[2]]))
        }
    }
    if notes.is_empty() {
        String::new()
    } else {
        format!("【当前目录中少数易混条目的语义边界】以下说明不新增点码、不改变名称，也不预先指定本题应选的条目；仍按原文目标判断：\n{}\n",json!(notes))
    }
}
pub(super) fn prompt(s: &Snapshot, q: &Value) -> Value {
    let point = template(
        KNOWLEDGE,
        &[
            ("<MB_KNOWLEDGE_CATALOG_JSON>", s.compact.to_string()),
            ("<MB_VERIFIED_BOUNDARY_NOTES>", boundary_notes(s)),
        ],
    );
    let system = template(
        CLASSIFY,
        &[
            ("<MB_CURRICULUM_TEXT>", curriculum_text(s)),
            ("<MB_KNOWLEDGE_PROMPT>", point),
        ],
    );
    json!([{"role":"system","content":system},{"role":"user","content":q.to_string()}])
}

#[test]
fn frozen_conservative_prompt_including_label_marker_and_boundaries() {
    let f: Value = serde_json::from_str(include_str!("prompt_fixture.json")).unwrap();
    let mut compact = vec![];
    let mut labels = BTreeMap::new();
    for point in f["points"].as_array().unwrap() {
        let name = point["name"].as_str().unwrap();
        let code = point["code"].as_str().unwrap();
        labels.insert(code.to_owned(), name.to_owned());
        let mut row = vec![code, name];
        for alias in point["original_name"].as_str().into_iter().chain(
            point["aliases"]
                .as_array()
                .unwrap()
                .iter()
                .filter_map(Value::as_str),
        ) {
            if !row[1..].contains(&alias) {
                row.push(alias)
            }
        }
        compact.push(row);
    }
    let snap = Snapshot {
        version: "A".into(),
        tree: f["tree"].clone(),
        labels,
        compact: json!(compact),
        digest: "".into(),
    };
    let msg = prompt(&snap, &json!({"content":"求集合"}));
    assert_eq!(
        hash(msg[0]["content"].as_str().unwrap()),
        f["system_sha256"]
    );
}
