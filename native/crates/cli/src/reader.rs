//! Read-only CLI commands for inspecting and searching an existing bank.
use mathbank_core::{paths::Project, Error};
use mathbank_search::reader::{self, Query, SearchRule};
use mathbank_storage::readonly::ReadOnlyDatabase;
use serde_json::json;
use serde_json::Value as Json;
pub(crate) mod legacy;
use std::{
    collections::{BTreeMap, BTreeSet},
    io::{self, Write},
};

fn write_json(value: &impl serde::Serialize) -> Result<(), Error> {
    serde_json::to_writer(io::stdout().lock(), value).map_err(|_| Error::Config)?;
    io::stdout().lock().write_all(b"\n").map_err(Error::from)
}

fn read_database(root: &Project) -> Result<ReadOnlyDatabase, Error> {
    ReadOnlyDatabase::open(root.database()).map_err(|_| Error::InvalidPath)
}

fn parse_u32(value: &str) -> Result<u32, Error> {
    value.parse().map_err(|_| Error::Config)
}

fn normalize_version(value: &str) -> Result<String, Error> {
    let value = value.trim().to_ascii_uppercase();
    if ["A", "B", "S", "H", "N", "X"].contains(&value.as_str()) {
        Ok(value)
    } else {
        Err(Error::Config)
    }
}

pub(super) fn metadata(root: &Project) -> serde_json::Value {
    std::fs::File::open(root.custom_metadata())
        .ok()
        .and_then(|f| serde_json::from_reader(io::BufReader::new(f)).ok())
        .unwrap_or_default()
}

pub(super) fn active_version(data: &serde_json::Value) -> Result<String, Error> {
    if let Some(version) = data.get("curriculum_version") {
        return normalize_version(version.as_str().ok_or(Error::Config)?);
    }
    let chapters = data["curriculum"]
        .as_object()
        .into_iter()
        .flat_map(|books| books.values())
        .filter_map(|v| v.as_object())
        .flat_map(|b| b.keys())
        .map(String::as_str)
        .collect::<Vec<_>>()
        .join(" ");
    Ok(if chapters.contains("第一章") {
        "B"
    } else if [
        "第 1 章 集合与逻辑",
        "数学建模活动案例",
        "第 2 章 等式与不等式",
        "第 3 章 幂、指数与对数",
    ]
    .iter()
    .any(|s| chapters.contains(s))
    {
        "H"
    } else if chapters.contains("第1章") {
        "S"
    } else {
        "A"
    }
    .into())
}

/// Parse only the documented long options. Reject duplicate, missing, unknown,
/// and non-UTF-8 arguments with the CLI's generic error event.
fn parse_search_args<I>(args: I, default_active_version: &str) -> Result<Query, Error>
where
    I: IntoIterator<Item = String>,
{
    let mut query = Query {
        active_version_code: normalize_version(default_active_version)?,
        ..Default::default()
    };
    let mut seen = std::collections::BTreeSet::new();
    let mut args = args.into_iter();
    while let Some(option) = args.next() {
        if option == "--knowledge-point-unlabeled" {
            if !seen.insert(option) {
                return Err(Error::Config);
            }
            query.knowledge_point_unlabeled = true;
            continue;
        }
        if option != "--search-rule"
            && option != "--knowledge-point-code"
            && !seen.insert(option.clone())
        {
            return Err(Error::Config);
        }
        let value = args.next().ok_or(Error::Config)?;
        if option != "--search-rule" && value.starts_with("--") {
            return Err(Error::Config);
        }
        match option.as_str() {
            "--query" => query.query = value,
            "--source" => query.source = value,
            "--type" => query.question_type = value,
            "--difficulty" => query.difficulty = value,
            "--compulsory" => query.compulsory = value,
            "--chapter" => query.chapter = value,
            "--knowledge" => query.knowledge = value,
            "--knowledge-query" => query.knowledge_query = value,
            "--version" => query.version_code = normalize_version(&value)?,
            "--active-version" => query.active_version_code = normalize_version(&value)?,
            "--knowledge-point-code" => query.knowledge_point_codes.push(value),
            "--knowledge-point-mode" if ["any", "all"].contains(&value.as_str()) => {
                query.knowledge_point_mode = value
            }
            "--knowledge-point-mode" => return Err(Error::Config),
            "--knowledge-point-role" if ["main", "auxiliary", "all"].contains(&value.as_str()) => {
                query.knowledge_point_role = value
            }
            "--knowledge-point-role" => return Err(Error::Config),
            "--knowledge-point-status"
                if ["all", "confirmed", "suggested"].contains(&value.as_str()) =>
            {
                query.knowledge_point_status = value
            }
            "--knowledge-point-status" => return Err(Error::Config),
            "--related-to" => {
                let id: i64 = value.parse().map_err(|_| Error::Config)?;
                if id < 1 {
                    return Err(Error::Config);
                }
                query.related_to = Some(id);
            }
            "--page" => query.page = parse_u32(&value)?,
            "--page-size" => query.page_size = parse_u32(&value)?,
            "--sort" if ["asc", "desc", "id_asc", "id_desc"].contains(&value.as_str()) => {
                query.sort = value
            }
            "--sort" => return Err(Error::Config),
            "--search-rule" => {
                let rule: SearchRule = serde_json::from_str(&value).map_err(|_| Error::Config)?;
                query.search_rules.push(rule);
                if query.search_rules.len() > 8 {
                    return Err(Error::Config);
                }
            }
            _ => return Err(Error::Config),
        }
    }
    if query.knowledge_point_codes.len() > 64 {
        return Err(Error::Config);
    }
    if query.active_version_code.is_empty() {
        query.active_version_code = normalize_version(default_active_version)?;
    }
    Ok(query)
}

pub fn dispatch(root: &Project, command: &str, args: Vec<String>) -> Result<(), Error> {
    let result = match command {
        "agent-search" => search(root, args),
        "get" | "assets" => get(root, args, command == "assets"),
        "knowledge-points" => knowledge_points(root, args),
        "capabilities" if args.is_empty() => capabilities(root),
        _ => Err(Error::Config),
    }?;
    write_json(&result)
}

fn search(root: &Project, args: impl IntoIterator<Item = String>) -> Result<Json, Error> {
    let mut indexed = false;
    let mut profile = None;
    let mut answers = false;
    let mut seq = true;
    let mut options = Vec::new();
    let mut args = args.into_iter();
    while let Some(option) = args.next() {
        match option.as_str() {
            "--profile" if profile.is_none() => profile = Some(args.next().ok_or(Error::Config)?),
            "--include-answers" if !answers => answers = true,
            "--no-seq-num" if seq => seq = false,
            "--index" if !indexed => indexed = true,
            "--knowledge-point-unlabeled" => options.push(option),
            _ => {
                options.push(option);
                options.push(args.next().ok_or(Error::Config)?);
            }
        }
    }
    let query = parse_search_args(options, &active_version(&metadata(root))?)?;
    let database = read_database(root)?;
    let profile = profile.as_deref().unwrap_or("candidate");
    let mut page = if indexed {
        reader::IndexedReader::rebuild(database)
            .and_then(|index| index.agent_search(&query, profile, answers, seq))
    } else {
        reader::agent_search(database.connection(), &query, profile, answers, seq)
    }
    .map_err(|_| Error::Config)?;
    mathbank_search::details::resolve_assets(&mut page, &root.into());
    Ok(page)
}

fn parse_positive_csv(value: &str, maximum: usize) -> Result<Vec<i64>, Error> {
    let mut values = Vec::new();
    let mut seen = BTreeSet::new();
    for part in value.split(',') {
        let value: i64 = part.trim().parse().map_err(|_| Error::Config)?;
        if value < 1 || !seen.insert(value) {
            return Err(Error::Config);
        }
        values.push(value);
        if values.len() > maximum {
            return Err(Error::Config);
        }
    }
    if values.is_empty() {
        return Err(Error::Config);
    }
    Ok(values)
}

fn get(
    root: &Project,
    args: impl IntoIterator<Item = String>,
    assets_only: bool,
) -> Result<Json, Error> {
    let mut ids = None;
    let mut seq_nums = None;
    let mut profile = "teaching".to_owned();
    let mut version = String::new();
    let mut active_version = active_version(&metadata(root))?;
    let mut include_answers = true;
    let mut include_seq_num = !assets_only;
    let mut seen = BTreeSet::new();
    let mut args = args.into_iter();
    while let Some(option) = args.next() {
        if !seen.insert(option.clone()) {
            return Err(Error::Config);
        }
        match option.as_str() {
            "--ids" => ids = Some(parse_positive_csv(&args.next().ok_or(Error::Config)?, 100)?),
            "--seq-nums" => {
                let raw = args.next().ok_or(Error::Config)?;
                let clean = raw
                    .split(',')
                    .map(|s| s.trim().strip_prefix('#').unwrap_or(s.trim()))
                    .collect::<Vec<_>>()
                    .join(",");
                seq_nums = Some(parse_positive_csv(&clean, 100)?)
            }
            "--include-seq-num" if assets_only => include_seq_num = true,
            _ if assets_only => return Err(Error::Config),
            "--profile" => {
                profile = args.next().ok_or(Error::Config)?;
                if !["candidate", "teaching", "evidence"].contains(&profile.as_str()) {
                    return Err(Error::Config);
                }
            }
            "--version" => version = normalize_version(&args.next().ok_or(Error::Config)?)?,
            "--active-version" => {
                active_version = normalize_version(&args.next().ok_or(Error::Config)?)?
            }
            "--no-answers" => include_answers = false,
            "--no-seq-num" => include_seq_num = false,
            _ => return Err(Error::Config),
        }
    }
    if ids.is_some() == seq_nums.is_some() {
        return Err(Error::Config);
    }
    let database = read_database(root)?;
    let mut result = if let Some(ids) = ids {
        mathbank_search::details::get_questions(
            database.connection(),
            &ids,
            &profile,
            include_answers,
            &version,
            &active_version,
            include_seq_num,
        )
    } else {
        mathbank_search::details::get_questions_by_sequences(
            database.connection(),
            seq_nums.as_deref().ok_or(Error::Config)?,
            &profile,
            include_answers,
            &version,
            &active_version,
            include_seq_num,
        )
    }
    .map_err(|_| Error::Config)?;
    mathbank_search::details::resolve_assets(&mut result, &root.into());
    if assets_only {
        result.as_object_mut().unwrap().retain(|key, _| {
            key == "items" || key.starts_with("requested_") || key.starts_with("missing_")
        });
        for item in result["items"].as_array_mut().unwrap() {
            item.as_object_mut()
                .unwrap()
                .retain(|key, _| matches!(key.as_str(), "id" | "assets" | "seq_num"));
        }
    }
    Ok(result)
}

fn knowledge_points(root: &Project, args: impl IntoIterator<Item = String>) -> Result<Json, Error> {
    let mut query = String::new();
    let mut version = active_version(&metadata(root))?;
    let mut compulsory = String::new();
    let mut chapter = String::new();
    let mut knowledge = String::new();
    let mut limit = 20_u32;
    let mut offset = 0_u64;
    let mut seen = BTreeSet::new();
    let mut args = args.into_iter();
    while let Some(option) = args.next() {
        if !seen.insert(option.clone()) {
            return Err(Error::Config);
        }
        let value = args.next().ok_or(Error::Config)?;
        match option.as_str() {
            "--query" => query = value,
            "--version" => version = normalize_version(&value)?,
            "--compulsory" => compulsory = value,
            "--chapter" => chapter = value,
            "--knowledge" => knowledge = value,
            "--limit" => {
                limit = value.parse().map_err(|_| Error::Config)?;
                if !(1..=100).contains(&limit) {
                    return Err(Error::Config);
                }
            }
            "--offset" => {
                offset = value.parse().map_err(|_| Error::Config)?;
                if offset > i64::MAX as u64 {
                    return Err(Error::Config);
                }
            }
            _ => return Err(Error::Config),
        }
    }
    let database = read_database(root)?;
    let result = mathbank_search::catalog::knowledge_points(
        database.connection(),
        &query,
        &version,
        &compulsory,
        &chapter,
        &knowledge,
        limit,
        offset,
    )
    .map_err(|_| Error::Config)?;
    Ok(result)
}

fn capabilities(root: &Project) -> Result<Json, Error> {
    capabilities_in(root, &read_database(root)?)
}

fn capabilities_in(root: &Project, database: &ReadOnlyDatabase) -> Result<Json, Error> {
    let data = metadata(root);
    let connection = database.connection();
    let question_count: i64 = connection
        .query_row("SELECT COUNT(*) FROM questions", [], |row| row.get(0))
        .map_err(|_| Error::InvalidPath)?;
    let enum_values = |column: &str,
                       defaults: &[(&str, &str)]|
     -> Result<Vec<serde_json::Value>, Error> {
        let mut counts = BTreeMap::<String, i64>::new();
        let mut statement = connection
            .prepare(&format!(
                "SELECT {column},COUNT(*) FROM questions GROUP BY {column}"
            ))
            .map_err(|_| Error::InvalidPath)?;
        let rows = statement
            .query_map([], |row| {
                Ok((row.get::<_, Option<String>>(0)?, row.get::<_, i64>(1)?))
            })
            .map_err(|_| Error::InvalidPath)?;
        for row in rows {
            let (value, count) = row.map_err(|_| Error::InvalidPath)?;
            if let Some(value) = value {
                counts.insert(value, count);
            }
        }
        let mut values = defaults
            .iter()
            .map(|(value, label)| ((*value).to_owned(), (*label).to_owned()))
            .collect::<Vec<_>>();
        let key = if column == "question_type" {
            "question_types"
        } else {
            "difficulties"
        };
        for entry in data[key].as_array().into_iter().flatten() {
            let Some(value) = entry["value"].as_str() else {
                continue;
            };
            let Some(label) = entry.get("label").unwrap_or(&entry["value"]).as_str() else {
                continue;
            };
            if let Some((_, existing)) = values.iter_mut().find(|(v, _)| v == value) {
                *existing = label.to_owned();
            } else {
                values.push((value.to_owned(), label.to_owned()));
            }
        }
        let default_values = values
            .iter()
            .map(|(v, _)| v.clone())
            .collect::<BTreeSet<_>>();
        values.extend(
            counts
                .keys()
                .filter(|value| !default_values.contains(*value))
                .map(|value| (value.clone(), value.clone())),
        );
        Ok(values
            .into_iter()
            .map(|(value, label)| {
                json!({"value": value, "label": label, "count": counts.get(&value).copied().unwrap_or(0)})
            })
            .collect())
    };
    let question_types = enum_values(
        "question_type",
        &[
            ("single_choice", "单选题"),
            ("multi_choice", "多选题"),
            ("fill_in_blank", "填空题"),
            ("detailed_answer", "解答题"),
        ],
    )?;
    let difficulties = enum_values(
        "difficulty",
        &[
            ("easy_error", "易错题"),
            ("normal", "常规题"),
            ("challenge", "挑战题"),
            ("qiangji", "强基题"),
        ],
    )?;

    Ok(json!({
        "read_only": database.is_read_only_snapshot().map_err(|_| Error::InvalidPath)?,
        "schema_version": database.schema_version(),
        "total_questions": question_count,
        "active_version_code": active_version(&data)?,
        "curriculum_versions": [
            {"value": "A", "label": "人教A版"},
            {"value": "B", "label": "人教B版"},
            {"value": "S", "label": "苏教版"},
            {"value": "H", "label": "沪教版"},
            {"value": "N", "label": "北师大版"},
            {"value": "X", "label": "湘教版"}
        ],
        "question_types": question_types,
        "difficulties": difficulties,
        "profiles": ["candidate", "teaching", "evidence"],
        "default_page_size": 20,
        "max_page_size": 100,
        "max_batch_size": 100,
        "knowledge_points_available": database.tables().contains("knowledge_points")
            && database.tables().contains("question_knowledge_points"),
        "curriculum_mappings_available": database.tables().contains("question_curriculums"),
        "query_is_literal": true,
        "identity_note": "向用户报告网页题号时使用 seq_num。题号可随增删或排序变化，id 用于库内稳定引用。",
        "quality_note": "has_answer 仅表示有答案；知识点标注状态不证明题文或答案已核验",
        "content_sources_note": "逐题 source 保留具体出处；公共资料来源声明见 mathbank/resources/content_sources.json",
    }))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn argument_parser_rejects_malformed_and_unknown_options() {
        assert!(parse_search_args(["--query".to_owned()], "A").is_err());
        assert!(parse_search_args(["--unknown".to_owned(), "x".to_owned()], "A").is_err());
        assert!(parse_search_args(["--page".to_owned(), "zero".to_owned()], "A").is_err());
        assert!(parse_search_args(["--sort".to_owned(), "arbitrary-sql".to_owned()], "A").is_err());
        assert!(parse_search_args(
            [
                "--query".to_owned(),
                "x".to_owned(),
                "--query".to_owned(),
                "y".to_owned()
            ],
            "A"
        )
        .is_err());
    }

    #[test]
    fn argument_parser_accepts_search_rules_and_pagination() {
        let query = parse_search_args(
            [
                "--page".to_owned(),
                "2".to_owned(),
                "--page-size".to_owned(),
                "10".to_owned(),
                "--search-rule".to_owned(),
                r#"{"field":"all","operator":"include","keyword":"linear"}"#.to_owned(),
            ],
            "A",
        )
        .unwrap();
        assert_eq!((query.page, query.page_size), (2, 10));
        assert_eq!(query.search_rules.len(), 1);
        assert_eq!(query.search_rules[0].keyword, "linear");
    }

    #[test]
    fn argument_parser_exposes_curriculum_and_point_filters() {
        let query = parse_search_args(
            [
                "--compulsory".to_owned(),
                "必修一".to_owned(),
                "--chapter".to_owned(),
                "函数".to_owned(),
                "--knowledge".to_owned(),
                "函数概念".to_owned(),
                "--version".to_owned(),
                "B".to_owned(),
                "--active-version".to_owned(),
                "A".to_owned(),
                "--knowledge-point-code".to_owned(),
                "kp1".to_owned(),
                "--knowledge-point-code".to_owned(),
                "kp2".to_owned(),
                "--knowledge-point-role".to_owned(),
                "auxiliary".to_owned(),
                "--knowledge-point-status".to_owned(),
                "suggested".to_owned(),
                "--knowledge-point-mode".to_owned(),
                "all".to_owned(),
                "--related-to".to_owned(),
                "7".to_owned(),
            ],
            "A",
        )
        .unwrap();
        assert_eq!(query.compulsory, "必修一");
        assert_eq!(query.version_code, "B");
        assert_eq!(query.knowledge_point_codes, ["kp1", "kp2"]);
        assert_eq!(query.knowledge_point_role, "auxiliary");
        assert_eq!(query.knowledge_point_status, "suggested");
        assert_eq!(query.related_to, Some(7));
        assert_eq!(
            parse_search_args(Vec::<String>::new(), "b")
                .unwrap()
                .active_version_code,
            "B"
        );
        assert!(
            parse_search_args(["--knowledge-point-unlabeled".to_owned()], "A")
                .unwrap()
                .knowledge_point_unlabeled
        );
    }

    #[test]
    fn csv_lookup_arguments_reject_bad_ids() {
        assert!(parse_positive_csv("1,0", 100).is_err());
        assert!(parse_positive_csv("1,1", 100).is_err());
        assert!(parse_positive_csv("1,2", 1).is_err());
    }
}
