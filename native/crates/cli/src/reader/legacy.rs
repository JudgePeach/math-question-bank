//! Compatibility with scripts.search_questions. The explicit root prevents
//! a command run in an unrelated directory from choosing a different bank.
use super::*;

#[derive(PartialEq, Eq, Clone, Copy)]
enum Action {
    Questions,
    Assets,
    Catalog,
    Capabilities,
}

pub(super) fn run(root: &Project, args: Vec<String>) -> Result<(), Error> {
    let wants_json = args.windows(2).any(|v| v == ["--format", "json"])
        || args.iter().any(|s| s == "--format=json");
    let (mut data,action,answers,formatted)=read(root,args).inspect_err(|_|{
        if wants_json {
            let _=write_json(&json!({"status":"error","error":{"type":"ValueError","message":"请检查读取参数与题库状态"}}));
        }
    })?;
    let assets = mathbank_assets::Assets::from(root);
    for item in data
        .get_mut("items")
        .and_then(Json::as_array_mut)
        .into_iter()
        .flatten()
    {
        for entry in item
            .get_mut("assets")
            .and_then(Json::as_array_mut)
            .into_iter()
            .flatten()
        {
            if let Some((path, _, _)) = entry["url"]
                .as_str()
                .and_then(|s| mathbank_assets::reader::resolve(&assets, s))
            {
                entry["local_path"] = json!(path);
            }
        }
    }
    if formatted {
        write_json(&data)
    } else {
        markdown(io::stdout().lock(), &data, action, answers).map_err(Error::from)
    }
}

fn read(root: &Project, args: Vec<String>) -> Result<(Json, Action, bool, bool), Error> {
    let mut action = Action::Questions;
    let (mut answers, mut no_seq, mut formatted) = (false, false, false);
    let (mut profile, mut limit) = (None, None);
    let mut filters = Vec::new();
    let (mut ids, mut nums) = (Vec::new(), Vec::new());
    let mut args = args.into_iter();
    while let Some(arg) = args.next() {
        let (key, inline) = arg
            .split_once('=')
            .map_or((arg.as_str(), None), |(k, v)| (k, Some(v.to_owned())));
        if inline.is_none() {
            match key {
                "--capabilities" | "--assets" | "--catalog" => {
                    if action != Action::Questions {
                        return Err(Error::Config);
                    }
                    action = match key {
                        "--capabilities" => Action::Capabilities,
                        "--catalog" => Action::Catalog,
                        _ => Action::Assets,
                    };
                    continue;
                }
                "-a" | "--with-answers" => {
                    answers = true;
                    continue;
                }
                "--no-seq-num" => {
                    no_seq = true;
                    continue;
                }
                _ => (),
            }
        }
        let value = inline.or_else(|| args.next()).ok_or(Error::Config)?;
        if value.starts_with("--") {
            return Err(Error::Config);
        }
        let name = match key {
            "--format" => {
                formatted = match value.as_str() {
                    "json" => true,
                    "markdown" => false,
                    _ => return Err(Error::Config),
                };
                continue;
            }
            "-n" | "--limit" => {
                limit = Some(value.parse::<i64>().map_err(|_| Error::Config)?);
                continue;
            }
            "--profile" => {
                profile = Some(value);
                continue;
            }
            "--ids" => {
                ids.push(value);
                continue;
            }
            "--seq-nums" => {
                nums.push(value);
                continue;
            }
            "--include" | "--exclude" => {
                let (field, keyword) = value.split_once('=').unwrap_or(("all", &value));
                filters.extend([
                    "--search-rule".into(),
                    json!({"operator":&key[2..],"field":field.trim(),"keyword":keyword})
                        .to_string(),
                ]);
                continue;
            }
            "-q" => "--query",
            "-t" => "--type",
            "-d" => "--difficulty",
            "-r" => "--related-to",
            "--knowledge-point" => "--knowledge-point-code",
            "--knowledge-mode" => "--knowledge-point-mode",
            "--knowledge-role" if matches!(value.as_str(), "main" | "all") => {
                "--knowledge-point-role"
            }
            "--version-code" => "--version",
            "--sort" if matches!(value.as_str(), "asc" | "desc") => key,
            "--query" | "--type" | "--difficulty" | "--source" | "--compulsory" | "--chapter"
            | "--knowledge" | "--knowledge-query" | "--related-to" | "--page" => key,
            _ => return Err(Error::Config),
        };
        filters.extend([name.to_owned(), value]);
    }
    let selected = !(ids.is_empty() && nums.is_empty());
    let custom = answers || profile.is_some();
    let bounded = limit.is_some();
    let count = limit.unwrap_or(if formatted { 20 } else { 50 });
    let seq = !formatted || !no_seq;
    if !ids.is_empty() && !nums.is_empty() {
        return Err(Error::Config);
    }
    if action == Action::Capabilities {
        if selected || custom || bounded || no_seq || !filters.is_empty() {
            return Err(Error::Config);
        }
        return Ok((capabilities(root)?, action, false, formatted));
    }
    let q = parse_search_args(filters, &active_version(&metadata(root))?)?;
    if q.page == 0 || !(count > 0 || count == -1 && q.page == 1) {
        return Err(Error::Config);
    }
    let search_only = !q.source.is_empty()
        || !q.question_type.is_empty()
        || !q.difficulty.is_empty()
        || !q.knowledge_point_codes.is_empty()
        || q.knowledge_point_mode != "any"
        || q.knowledge_point_role != "main"
        || q.related_to.is_some()
        || !q.search_rules.is_empty()
        || q.sort != "desc";
    if action == Action::Catalog {
        if selected || custom || no_seq || search_only || !(1..=100).contains(&count) {
            return Err(Error::Config);
        }
        let data = mathbank_search::catalog::knowledge_points(
            read_database(root)?.connection(),
            if q.knowledge_query.is_empty() {
                &q.query
            } else {
                &q.knowledge_query
            },
            if q.version_code.is_empty() {
                &q.active_version_code
            } else {
                &q.version_code
            },
            &q.compulsory,
            &q.chapter,
            &q.knowledge,
            count as u32,
            u64::from(q.page - 1) * count as u64,
        )
        .map_err(|_| Error::Config)?;
        return Ok((data, action, false, formatted));
    }
    if action == Action::Assets && (!selected || custom || !q.version_code.is_empty()) {
        return Err(Error::Config);
    }
    let show = answers || selected || matches!(profile.as_deref(), Some("teaching" | "evidence"));
    let profile = profile
        .as_deref()
        .unwrap_or(if selected || answers || !formatted {
            "teaching"
        } else {
            "candidate"
        });
    if profile == "candidate" && answers {
        return Err(Error::Config);
    }
    let data = if selected {
        if search_only
            || bounded
            || q.page != 1
            || [
                &q.query,
                &q.knowledge_query,
                &q.compulsory,
                &q.chapter,
                &q.knowledge,
            ]
            .iter()
            .any(|s| !s.is_empty())
        {
            return Err(Error::Config);
        }
        let mut options = if ids.is_empty() {
            vec!["--seq-nums".into(), nums.join(",")]
        } else {
            vec!["--ids".into(), ids.join(",")]
        };
        if action == Action::Assets {
            if seq {
                options.push("--include-seq-num".into());
            }
        } else {
            options.extend(["--profile".into(), profile.into()]);
            if !seq {
                options.push("--no-seq-num".into());
            }
            if !q.version_code.is_empty() {
                options.extend(["--version".into(), q.version_code]);
            }
        }
        get(root, options, action == Action::Assets)?
    } else {
        paged(root, q, count, profile, show, seq)?
    };
    Ok((data, action, show, formatted))
}

fn paged(
    root: &Project,
    mut q: Query,
    limit: i64,
    profile: &str,
    answers: bool,
    seq: bool,
) -> Result<Json, Error> {
    let db = read_database(root)?;
    let fetch = |q: &Query| {
        reader::agent_search(db.connection(), q, profile, answers, seq).map_err(|_| Error::Config)
    };
    let requested = q.page;
    q.page_size = if (1..=100).contains(&limit) {
        limit as u32
    } else {
        q.page = 1;
        100
    };
    let mut result = fetch(&q)?;
    if !(1..=100).contains(&limit) {
        let total = result["total"].as_u64().ok_or(Error::Config)?;
        let width = if limit == -1 {
            total.max(1)
        } else {
            limit as u64
        };
        let pages = total.div_ceil(width).max(1);
        let page = u64::from(requested).min(pages);
        let start = (page - 1) * width;
        let end = (start + width).min(total);
        let mut items = Vec::new();
        for offset in ((start / 100 * 100)..end).step_by(100) {
            q.page = u32::try_from(offset / 100 + 1).map_err(|_| Error::Config)?;
            let mut chunk = if offset == 0 {
                result["items"].take()
            } else {
                fetch(&q)?["items"].take()
            };
            let batch = chunk.as_array_mut().ok_or(Error::Config)?;
            let upper = batch.len().min((end - offset) as usize);
            items.extend(batch.drain((start.saturating_sub(offset) as usize)..upper));
        }
        result["items"] = items.into();
        result["page"] = page.into();
        result["page_size"] = limit.into();
        result["total_pages"] = pages.into();
        result["next_page"] = json!((page < pages).then_some(page + 1));
        result["truncated"] = json!(end - start < total);
    }
    mathbank_search::details::resolve_assets(&mut result, &root.into());
    Ok(result)
}

fn text<'a>(v: &'a Json, key: &str) -> &'a str {
    v[key].as_str().unwrap_or_default()
}
fn array<'a>(v: &'a Json, key: &str) -> &'a [Json] {
    v[key].as_array().map_or(&[], Vec::as_slice)
}
fn assets(out: &mut impl Write, rows: &[&Json]) -> io::Result<()> {
    for row in rows {
        let path = row["local_path"]
            .as_str()
            .or_else(|| row["url"].as_str())
            .unwrap_or("未知路径");
        let roles = array(row, "roles")
            .iter()
            .map(|v| format!("'{}'", v.as_str().unwrap_or("")))
            .collect::<Vec<_>>()
            .join(", ");
        writeln!(
            out,
            "- {path}；用途：[{roles}]；状态：{}",
            text(row, "status")
        )?;
    }
    Ok(())
}

fn markdown(mut out: impl Write, data: &Json, action: Action, answers: bool) -> io::Result<()> {
    if action == Action::Capabilities {
        return writeln!(out, "## 题库读取能力\n\n```json\n{data:#}\n```");
    }
    let items = array(data, "items");
    let title = if action == Action::Catalog {
        "知识点目录"
    } else {
        "题库检索结果"
    };
    let total = data["total"].as_u64().unwrap_or(items.len() as u64);
    writeln!(
        out,
        "## {title}（总命中 {total}，本次返回 {}）\n",
        items.len()
    )?;
    for (key, label, prefix) in [
        ("missing_seq_nums", "题号", "#"),
        ("missing_ids", "内部 ID", ""),
    ] {
        let missing = array(data, key);
        if !missing.is_empty() {
            writeln!(
                out,
                "未找到{label} {}\n",
                missing
                    .iter()
                    .map(|id| format!("{prefix}{id}"))
                    .collect::<Vec<_>>()
                    .join("、")
            )?;
        }
    }
    if let Some(page) = data["next_page"].as_u64() {
        writeln!(out, "下一页：--page {page}\n")?;
    }
    for item in items {
        render(&mut out, item, action, answers)?;
    }
    Ok(())
}

fn render(out: &mut impl Write, item: &Json, action: Action, answers: bool) -> io::Result<()> {
    let s = |key: &str| text(item, key);
    if action == Action::Catalog {
        writeln!(out, "- `{}` {}", s("code"), s("name"))?;
        let aliases = array(item, "aliases");
        if !aliases.is_empty() {
            writeln!(
                out,
                "  别名：{}",
                aliases
                    .iter()
                    .filter_map(Json::as_str)
                    .collect::<Vec<_>>()
                    .join("、")
            )?;
        }
        return Ok(());
    }
    writeln!(out, "### 题目 #{}", item["seq_num"])?;
    let files = array(item, "assets")
        .iter()
        .filter(|v| {
            action == Action::Assets || answers || array(v, "roles").iter().any(|r| r == "content")
        })
        .collect::<Vec<_>>();
    if action == Action::Assets {
        assets(out, &files)?;
        return writeln!(out);
    }
    let category = |k| if s(k).is_empty() { "无" } else { s(k) };
    writeln!(
        out,
        "- **分类学段**: `{}`",
        if s("category_compulsory").is_empty() {
            "未分类"
        } else {
            s("category_compulsory")
        }
    )?;
    writeln!(
        out,
        "- **章节知识点**: `{}` -> `{}`",
        category("category_chapter"),
        category("category_knowledge")
    )?;
    let kind = match s("question_type") {
        "single_choice" => "单选题",
        "multi_choice" => "多选题",
        "fill_in_blank" => "填空题",
        "detailed_answer" => "解答题",
        v => v,
    };
    let difficulty = match s("difficulty") {
        "easy" => "简单",
        "medium" => "中等",
        "hard" => "困难",
        "normal" => "常规题",
        "easy_error" => "易错题",
        "challenge" => "挑战题",
        "qiangji" => "强基题",
        v => v,
    };
    writeln!(out, "- **题型/难度**: {kind} | {difficulty}")?;
    for (k, label) in [
        ("source", "来源"),
        ("association_group_id", "关联组 ID"),
        ("tags", "自定义标签"),
    ] {
        if !s(k).is_empty() {
            writeln!(out, "- **{label}**: {}", s(k))?;
        }
    }
    let points = array(item, "knowledge_points");
    if !points.is_empty() {
        writeln!(
            out,
            "- **考查知识点**: {}",
            points
                .iter()
                .map(|p| format!(
                    "{} [{}] ({})",
                    text(p, "name"),
                    text(p, "code"),
                    text(p, "role")
                ))
                .collect::<Vec<_>>()
                .join("；")
        )?;
    }
    writeln!(
        out,
        "\n#### 【题干】\n{}\n",
        if s("content").is_empty() {
            s("content_preview")
        } else {
            s("content")
        }
    )?;
    if answers {
        for (k, title) in [("answer_markdown", "答案与解析"), ("review", "教师点评")] {
            if !s(k).is_empty() {
                writeln!(out, "#### 【{title}】\n{}\n", s(k))?;
            }
        }
    } else if item.get("content").is_some() {
        writeln!(
            out,
            "> [!NOTE]\n> *答案与详细解析已隐藏。如需查看，请添加 -a 或 --profile teaching。*\n"
        )?;
    }
    if !files.is_empty() {
        writeln!(out, "#### 【图片清单】")?;
        assets(out, &files)?;
        writeln!(out)?;
    }
    writeln!(out, "---\n")
}
