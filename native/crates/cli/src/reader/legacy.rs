//! Compatibility with scripts.search_questions. The explicit root prevents
//! a command run in an unrelated directory from choosing the wrong bank.
use super::*;
use std::path::Path;
mod args;
use args::{Failure, Params, HELP, USAGE};

#[derive(PartialEq, Eq, Clone, Copy)]
enum Action {
    Questions,
    Assets,
    Catalog,
    Capabilities,
}
pub(crate) fn run(root: Option<&Path>, argv: Vec<String>) -> std::process::ExitCode {
    let wants_json = argv.windows(2).any(|v| v == ["--format", "json"])
        || argv.iter().any(|s| s == "--format=json");
    let mut output = io::stdout().lock();
    let result = (|| {
        let options = Params::parse(&argv).map_err(|e| (e, wants_json))?;
        if options.help {
            return writeln!(output, "{USAGE}\n{HELP}")
                .map_err(|_| (Failure::value("无法写入检索输出"), false));
        }
        let formatted = options.formatted;
        let fail = |e| (e, formatted);
        let root = root.ok_or_else(|| {
            fail(Failure::argument(
                "需要显式题库目录；请查看 mathbank search --help",
            ))
        })?;
        let root = Project::open(root)
            .map_err(|_| fail(Failure::argument("题库目录必须为可访问的绝对路径")))?;
        let (data, action, answers) = read(&root, options).map_err(fail)?;
        if formatted {
            serde_json::to_writer(&mut output, &data)
                .map_err(|_| fail(Failure::value("无法写入检索输出")))?;
            output
                .write_all(b"\n")
                .map_err(|_| fail(Failure::value("无法写入检索输出")))
        } else {
            markdown(&mut output, &data, action, answers)
                .map_err(|_| fail(Failure::value("无法写入检索输出")))
        }
    })();
    if let Err((e, formatted)) = result {
        if formatted {
            let _ = writeln!(
                output,
                "{}",
                json!({"status":"error","error":{"type":e.kind,"message":e.msg}})
            );
        } else if e.kind == "ArgumentError" {
            eprintln!("{USAGE}\nmathbank search: error: {}", e.msg);
        } else {
            eprintln!("Error: {}", e.msg)
        }
        return std::process::ExitCode::from(2);
    }
    std::process::ExitCode::SUCCESS
}
type ResultCli<T> = Result<T, Failure>;
fn read(root: &Project, a: Params) -> ResultCli<(Json, Action, bool)> {
    use mathbank_storage::readonly::ReadOnlyError::*;
    let invalid_database = |msg: &str| Failure {
        kind: "AgentReadError",
        msg: msg.into(),
    };
    if !root.database().is_file() {
        return Err(Failure {
            kind: "FileNotFoundError",
            msg: "题库数据库不存在；只读查询不会创建数据库".into(),
        });
    }
    let database = ReadOnlyDatabase::open(root.database()).map_err(|e| match e {
        UnsupportedSchema { .. } | MissingColumn { .. } => {
            invalid_database("题库结构不兼容；只读查询不会迁移数据库")
        }
        MissingTable("questions") => {
            invalid_database("当前文件不是可读取的题库：缺少 questions 表")
        }
        _ => invalid_database("题库数据库无法只读打开"),
    })?;
    let conn = database.connection();
    let selected = !a.ids.is_empty() || !a.nums.is_empty();
    let (ids, nums) = (args::numbers(&a.ids, false)?, args::numbers(&a.nums, true)?);
    let mut q = a.query;
    let search_only = !q.source.is_empty()
        || !q.knowledge_point_codes.is_empty()
        || !q.question_type.is_empty()
        || !q.difficulty.is_empty()
        || a.related.is_some()
        || !q.search_rules.is_empty()
        || q.knowledge_point_mode != "any"
        || q.knowledge_point_role != "main"
        || q.sort != "desc";
    let search_filters = search_only
        || !q.query.is_empty()
        || !q.compulsory.is_empty()
        || !q.chapter.is_empty()
        || !q.knowledge.is_empty()
        || !q.knowledge_query.is_empty()
        || a.page != 1
        || a.limit.is_some();
    let count = a.limit.unwrap_or(if a.formatted { 20 } else { 50 });
    if a.page < 1 {
        return Err(Failure::value("页码必须为正整数"));
    }
    if a.action == Action::Capabilities {
        if search_filters
            || selected
            || a.profile.is_some()
            || a.answers
            || !q.version_code.is_empty()
            || a.no_seq
        {
            return Err(Failure::value(
                "--capabilities 读取全库能力，不能同时使用题目筛选、分层或分页参数",
            ));
        }
        return Ok((
            capabilities_in(root, &database).map_err(|_| invalid_database("题库能力读取失败"))?,
            a.action,
            false,
        ));
    }
    let active = active_version(&metadata(root)).map_err(|_| Failure::value("活跃教材版本无效"))?;
    q.active_version_code = active.clone();
    if a.action == Action::Catalog {
        if selected || search_only || a.profile.is_some() || a.answers || a.no_seq {
            return Err(Failure::value(
                "--catalog 查询知识点目录，不支持题目选取、题目筛选或详情参数",
            ));
        }
        if !(1..=100).contains(&count) {
            return Err(Failure::value("知识点目录每页数量必须在1到100之间"));
        }
        let version = version(&q.version_code, &active)?;
        let query = if q.knowledge_query.is_empty() {
            &q.query
        } else {
            &q.knowledge_query
        };
        valid_text(query, "知识点搜索", 200)?;
        for (k, v) in [
            ("compulsory", &q.compulsory),
            ("chapter", &q.chapter),
            ("knowledge", &q.knowledge),
        ] {
            valid_text(v, k, 100)?
        }
        let offset = (a.page - 1)
            .checked_mul(count)
            .ok_or_else(|| Failure::value(format!("目录偏移 必须在 0 至 {} 之间", i64::MAX)))?;
        let r = mathbank_search::catalog::knowledge_points(
            conn,
            query,
            &version,
            &q.compulsory,
            &q.chapter,
            &q.knowledge,
            count as u32,
            offset as u64,
        )
        .map_err(|_| invalid_database("知识点目录读取失败"))?;
        return Ok((r, a.action, false));
    }
    let seq = !a.formatted || !a.no_seq;
    if a.action == Action::Assets {
        if !selected {
            return Err(Failure::value("--assets 需要 --seq-nums 或 --ids 指定题目"));
        }
        if search_filters || a.profile.is_some() || a.answers || !q.version_code.is_empty() {
            return Err(Failure::value(
                "--assets 读取所选题目的图片清单，不能同时使用搜索、分层或分页参数",
            ));
        }
    }
    let show =
        a.answers || selected || matches!(a.profile.as_deref(), Some("teaching" | "evidence"));
    let profile = a
        .profile
        .as_deref()
        .unwrap_or(if selected || a.answers || !a.formatted {
            "teaching"
        } else {
            "candidate"
        });
    if profile == "candidate" && a.answers {
        return Err(Failure::value(
            "candidate仅返回候选摘要；需要答案时请使用 teaching 或 evidence",
        ));
    }
    let mut data = if selected {
        if search_filters {
            return Err(Failure::value(
                "--seq-nums 和 --ids 读取指定题目，不能同时使用搜索筛选条件",
            ));
        }
        let ver = version(&q.version_code, &active)?;
        let mut rows = if !ids.is_empty() {
            mathbank_search::details::get_questions(conn, &ids, profile, show, &ver, &active, seq)
        } else {
            mathbank_search::details::get_questions_by_sequences(
                conn, &nums, profile, show, &ver, &active, seq,
            )
        }
        .map_err(|_| invalid_database("指定题目读取失败"))?;
        if a.action == Action::Assets {
            rows.as_object_mut().unwrap().retain(|key, _| {
                key == "items" || key.starts_with("missing_") || key.starts_with("requested_")
            });
            for row in rows["items"].as_array_mut().unwrap() {
                row.as_object_mut()
                    .unwrap()
                    .retain(|k, _| matches!(k.as_str(), "id" | "seq_num" | "assets"));
            }
        }
        rows
    } else {
        if count != -1 && count < 1 {
            return Err(Failure::value(
                "返回数量必须为正整数；兼容旧调用时可显式使用 -1",
            ));
        }
        if count == -1 && a.page != 1 {
            return Err(Failure::value("不限量读取只支持第1页"));
        }
        if (1..=100).contains(&count) && (a.page - 1).checked_mul(count).is_none() {
            return Err(Failure {
                kind: "OverflowError",
                msg: "Python int too large to convert to SQLite INTEGER".into(),
            });
        }
        q.version_code = version(&q.version_code, &active)?;
        for (v, k, m) in [
            (&q.query, "关键词", 500),
            (&q.source, "来源", 500),
            (&q.knowledge_query, "知识点名称", 200),
            (&q.question_type, "question_type", 100),
            (&q.difficulty, "difficulty", 100),
            (&q.compulsory, "compulsory", 100),
            (&q.chapter, "chapter", 100),
            (&q.knowledge, "knowledge", 100),
        ] {
            valid_text(v, k, m)?
        }
        if q.knowledge_point_codes.len() > 64 {
            return Err(Failure::value("知识点编码必须是不超过64项的数组"));
        }
        for code in &q.knowledge_point_codes {
            if code.trim().is_empty() {
                return Err(Failure::value("知识点编码必须是非空文本"));
            }
            valid_text(code, "知识点编码", 100)?;
        }
        valid_rules(&q.search_rules)?;
        if a.related.is_some_and(|id| id <= 0) {
            return Err(Failure::value(format!(
                "关联题目 ID 必须在 1 至 {} 之间",
                i64::MAX
            )));
        }
        q.related_to = a.related;
        paged(&database, q, a.page as u64, count, profile, show, seq)?
    };
    let assets = mathbank_assets::Assets::from(root);
    mathbank_search::details::resolve_assets(&mut data, &assets);
    for item in data["items"].as_array_mut().into_iter().flatten() {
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
    if a.action == Action::Assets {
        for item in data["items"].as_array_mut().into_iter().flatten() {
            item.as_object_mut().unwrap().remove("image_paths");
        }
    }
    Ok((data, a.action, show))
}
fn version(raw: &str, active: &str) -> ResultCli<String> {
    if raw.is_empty() {
        return Ok(active.to_owned());
    }
    normalize_version(raw).map_err(|_| Failure::value(format!("不支持的教材大纲版本: {raw}")))
}
fn valid_text(s: &str, label: &str, max: usize) -> ResultCli<()> {
    if s.chars().count() > max || s.contains('\0') {
        return Err(Failure::value(format!(
            "{label} 必须是不超过 {max} 字符的文本"
        )));
    }
    Ok(())
}
fn valid_rules(rules: &[SearchRule]) -> ResultCli<()> {
    if rules.len() > 8 {
        return Err(Failure::value("最多可添加 8 条关键词条件"));
    }
    for r in rules {
        if !matches!(
            r.field.as_str(),
            "all" | "content" | "answer_markdown" | "review" | "source" | "tags"
        ) {
            return Err(Failure::value("关键词条件的字段或匹配方式无效"));
        }
        if !(1..=64).contains(&r.keyword.trim().chars().count()) {
            return Err(Failure::value("每条关键词条件需输入 1 至 64 个字符"));
        }
        if r.keyword.contains('\0') {
            return Err(Failure::value("关键词包含无效字符"));
        }
    }
    Ok(())
}
fn paged(
    database: &ReadOnlyDatabase,
    mut q: Query,
    requested: u64,
    limit: i64,
    profile: &str,
    answers: bool,
    seq: bool,
) -> ResultCli<Json> {
    let fetch = |q: &Query| {
        reader::agent_search(database.connection(), q, profile, answers, seq)
            .map_err(|_| Failure::value("无法按当前参数查询题库"))
    };
    let small = (1..=100).contains(&limit);
    q.page = if small {
        u32::try_from(requested).unwrap_or(1)
    } else {
        1
    };
    q.page_size = if small { limit as u32 } else { 100 };
    let mut result = fetch(&q)?;
    let total = result["total"]
        .as_u64()
        .ok_or_else(|| Failure::value("题库总数读取失败"))?;
    if small {
        if requested > u64::from(u32::MAX) {
            if requested <= total.div_ceil(limit as u64) {
                return Err(Failure::value("页码超出可查询范围"));
            }
            result["page"] = requested.into();
            result["items"] = json!([]);
            result["next_page"] = Json::Null;
            result["truncated"] = false.into();
        }
        return Ok(result);
    }
    let width = if limit == -1 {
        total.max(1)
    } else {
        limit as u64
    };
    let pages = total.div_ceil(width).max(1);
    let page = requested.min(pages);
    let start = (page - 1) * width;
    let end = start.saturating_add(width).min(total);
    let mut items = Vec::new();
    for offset in ((start / 100 * 100)..end).step_by(100) {
        q.page =
            u32::try_from(offset / 100 + 1).map_err(|_| Failure::value("页码超出可查询范围"))?;
        let mut chunk = if offset == 0 {
            result["items"].take()
        } else {
            fetch(&q)?["items"].take()
        };
        let batch = chunk
            .as_array_mut()
            .ok_or_else(|| Failure::value("题库读取结果无效"))?;
        let upper = batch.len().min((end - offset) as usize);
        let lower = (start.saturating_sub(offset) as usize).min(upper);
        items.extend(batch.drain(lower..upper));
    }
    result["items"] = items.into();
    result["page"] = page.into();
    result["page_size"] = limit.into();
    result["total_pages"] = pages.into();
    result["next_page"] = json!((page < pages).then_some(page + 1));
    result["truncated"] = (end - start < total).into();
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
