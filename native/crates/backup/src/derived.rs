//! Regenerate the four historical derived files from one pinned SQLite snapshot.
//! The Markdown spool contains no answers, reviews or classification evidence.
use super::*;
use mathbank_search::web;
use mathbank_storage::readonly::ReadOnlyDatabase;
use regex::{Captures, Regex};
use serde_json::json;
use std::{
    collections::BTreeMap,
    fs,
    io::{BufWriter, Read, Seek, SeekFrom, Write},
    sync::LazyLock,
};

fn text<'a>(v: &'a Value, k: &str) -> &'a str {
    v[k].as_str().unwrap_or_default()
}
fn array<'a>(v: &'a Value, k: &str) -> &'a [Value] {
    v[k].as_array().map_or(&[], Vec::as_slice)
}
fn clean(s: &str) -> String {
    static CHOICES: LazyLock<Regex> =
        LazyLock::new(|| Regex::new(r"(?s)\\begin\{choices\}(.*?)\\end\{choices\}").unwrap());
    static RULES: LazyLock<Vec<(Regex, &str)>> = LazyLock::new(|| {
        [
            (r"\\(?:begin|end)\{(?:itemize|enumerate|center)\}", "\n"),
            (r"\\item\s*\[([A-Za-z0-9.()\s一-龥]+)\]", "- $1 "),
            (r"\\item", "- "),
            (
                r"\\underline\s*\{(?:\\hspace\s*\{[^{}]*\}|[^{}])*\}",
                "_______",
            ),
            (r"\\underline", "_______"),
            (r"_______\}", "_______"),
            (r"\\\\+", "\n"),
            (r"(?m)\\$", ""),
            (r"\n{3,}", "\n\n"),
        ]
        .into_iter()
        .map(|(re, x)| (Regex::new(re).unwrap(), x))
        .collect()
    });
    let mut out = CHOICES
        .replace_all(s, |cap: &Captures| {
            let mut result = String::from("\n");
            for (i, item) in cap[1]
                .split("\\item")
                .map(str::trim)
                .filter(|v| !v.is_empty())
                .enumerate()
            {
                let key = if i < 8 {
                    ((b'A' + i as u8) as char).to_string()
                } else {
                    (i + 1).to_string()
                };
                result.push_str(&format!("- {key}. {item}\n"));
            }
            result
        })
        .into_owned();
    for (re, replacement) in RULES.iter() {
        if let std::borrow::Cow::Owned(next) = re.replace_all(&out, *replacement) {
            out = next
        }
    }
    out.trim().to_owned()
}
fn label<'a>(meta: &'a Value, kind: &str, key: &'a str) -> &'a str {
    if let Some(v) = array(meta, kind).iter().find(|r| r["value"] == key) {
        return text(v, "label");
    }
    let custom = meta["question_types"].is_array() && meta["difficulties"].is_array();
    match (kind, key) {
        ("difficulties", "easy") => "🟢 容易",
        ("difficulties", "medium") => "🟡 中等",
        ("difficulties", "hard") => "🔴 较难",
        _ if custom => key,
        ("difficulties", "easy_error") => "🟠 易错题",
        ("difficulties", "challenge") => "🔥 压轴挑战题",
        ("difficulties", "qiangji") => "🎓 强基/竞赛题",
        ("question_types", "single_choice") => "单选题",
        ("question_types", "multi_choice") => "多选题",
        ("question_types", "fill_in_blank") => "填空题",
        ("question_types", "detailed_answer") => "解答题",
        _ => key,
    }
}
fn card(f: &mut fs::File, q: &Value, seq: usize, meta: &Value) -> io::Result<()> {
    writeln!(f, "#### 📌 题目 #{seq} (数据库 ID: {})", q["id"])?;
    writeln!(
        f,
        "- **题型**：\x60{}\x60",
        label(meta, "question_types", text(q, "question_type"))
    )?;
    writeln!(
        f,
        "- **难度级别**：{}",
        label(meta, "difficulties", text(q, "difficulty"))
    )?;
    for (k, name) in [
        ("source", "题目来源"),
        ("association_group_id", "关联题目组 ID"),
        ("tags", "标签"),
    ] {
        let v = text(q, k);
        if !v.is_empty() {
            writeln!(f, "- **{name}**：\x60{v}\x60")?
        }
    }
    for (role, title) in [("main", "主要考查知识点"), ("auxiliary", "辅助涉及知识点")]
    {
        let labels = array(q, "knowledge_points")
            .iter()
            .filter(|p| p["role"] == role)
            .map(|p| format!("{} (\x60{}\x60)", text(p, "name"), text(p, "code")))
            .collect::<Vec<_>>();
        if !labels.is_empty() {
            writeln!(f, "- **{title}**：{}", labels.join("；"))?
        }
    }
    let sub = array(q, "sub_knowledge")
        .iter()
        .map(|p| {
            ["compulsory", "chapter", "knowledge"]
                .map(|k| text(p, k))
                .join(" / ")
        })
        .collect::<Vec<_>>();
    if !sub.is_empty() {
        writeln!(f, "- **细分知识点**：{}", sub.join("；"))?
    }
    writeln!(f, "\n**【题干内容】**\n\n{}\n", clean(text(q, "content")))?;
    let pictures = array(q, "image_paths");
    if !pictures.is_empty() {
        writeln!(f, "**【题目插图】**\n")?;
        for v in pictures {
            writeln!(
                f,
                "![题库插图](../{})\n",
                v.as_str().unwrap_or_default().trim_start_matches('/')
            )?;
        }
    }
    let mut snippets = array(q, "content_tikz_assets")
        .iter()
        .map(|p| text(p, "tikz_code").trim())
        .filter(|s| !s.is_empty())
        .collect::<Vec<_>>();
    if snippets.is_empty() && !text(q, "tikz_code").trim().is_empty() {
        snippets.push(text(q, "tikz_code").trim());
    }
    for (index, code) in snippets.iter().enumerate() {
        let suffix = if snippets.len() > 1 {
            format!(" {}", index + 1)
        } else {
            String::new()
        };
        writeln!(
            f,
            "**【TikZ 几何绘图源码{suffix}】**\n\n\x60\x60\x60latex\n{code}\n\x60\x60\x60\n"
        )?;
    }
    writeln!(f, "---\n")
}
type Groups = BTreeMap<[String; 3], Vec<(u64, u64)>>;
fn markdown(
    f: &mut impl Write,
    notice: &[u8],
    count: usize,
    groups: &Groups,
    spool: &mut fs::File,
) -> io::Result<()> {
    f.write_all(
        include_str!("markdown_header.txt")
            .replace("\r\n", "\n")
            .as_bytes(),
    )?;
    writeln!(f)?;
    f.write_all(notice)?;
    writeln!(
        f,
        "\n## 📊 题库运行数据概览\n- 📈 **总入库题目数量**: {count} 题"
    )?;
    writeln!(
        f,
        "- 🕒 **最新同步时间**: {}",
        chrono::Local::now().format("%Y-%m-%d %H:%M:%S")
    )?;
    writeln!(f,"- 📂 **本地图片存放目录**: \x60static/uploads/\x60 (在 Git 提交时请包含此目录)\n\n## 🗂 目录与知识大纲树")?;
    if groups.is_empty() {
        writeln!(f, "*暂无题目数据*")?;
    }
    for outline in [true, false] {
        if !outline {
            writeln!(f, "\n---\n\n## 📝 题目详细列表\n")?;
            if groups.is_empty() {
                writeln!(f, "*题库空空如也，请先在系统网页端录入题目。*")?;
            }
        }
        let mut prev: Option<&[String; 3]> = None;
        for (key, items) in groups {
            let [book, chapter, topic] = key;
            let new_book = prev.is_none_or(|p| p[0] != *book);
            let new_chapter = new_book || prev.is_none_or(|p| p[1] != *chapter);
            if outline {
                if new_book {
                    writeln!(f, "- **{book}**")?
                }
                if new_chapter {
                    writeln!(f, "  - 📂 *{chapter}*")?
                }
                writeln!(f, "    - 📍 {topic} ({} 题)", items.len())?;
            } else {
                if new_book {
                    writeln!(f, "# 【{book}】\n")?
                }
                if new_chapter {
                    writeln!(f, "## 📁 {chapter}\n")?
                }
                writeln!(f, "### 📍 知识点：{topic}\n")?;
                for &(start, size) in items {
                    spool.seek(SeekFrom::Start(start))?;
                    if io::copy(&mut spool.take(size), f)? != size {
                        return Err(files::invalid());
                    }
                }
            }
            prev = Some(key);
        }
    }
    Ok(())
}

pub fn export(project: &Project, meta: &Value, version: &str) -> Result<Value> {
    let dir = project.data_backup();
    files::descend(project.root(), &dir, true)?;
    let credits = credits::snapshot(project)?;
    let db = ReadOnlyDatabase::open(project.database()).map_err(|_| Failure::Invalid)?;
    let c = db.connection();
    let ids = c
        .prepare("SELECT id FROM questions ORDER BY COALESCE(display_order,id),id")?
        .query_map([], |r| r.get(0))?
        .collect::<rusqlite::Result<Vec<i64>>>()?;
    let mut groups = Groups::new();
    let mut spool = tempfile::tempfile_in(&dir)?;
    let mut raw = tempfile::NamedTempFile::new_in(&dir)?;
    let mut md = tempfile::NamedTempFile::new_in(&dir)?;
    let mut seq = 0;
    {
        let mut buf = BufWriter::new(raw.as_file_mut());
        for batch in ids.chunks(100) {
            for row in web::exchange_rows(c, batch, version, false)? {
                buf.write_all(if seq == 0 { b"[\n  " } else { b",\n  " })?;
                buf.write_all(
                    serde_json::to_string_pretty(&row)?
                        .replace('\n', "\n  ")
                        .as_bytes(),
                )?;
                seq += 1;
                let start = spool.stream_position()?;
                card(&mut spool, &row, seq, meta)?;
                let keys = [
                    ("category_compulsory", "未分类学段"),
                    ("category_chapter", "未分章节"),
                    ("category_knowledge", "未分知识点"),
                ]
                .map(|(k, fallback)| {
                    row[k]
                        .as_str()
                        .filter(|s| !s.is_empty())
                        .unwrap_or(fallback)
                        .to_string()
                });
                groups
                    .entry(keys)
                    .or_default()
                    .push((start, spool.stream_position()? - start));
            }
        }
        buf.write_all(if seq == 0 { b"[]" } else { b"\n]" })?;
        buf.flush()?;
    }
    drop(db);
    {
        let mut buf = BufWriter::new(md.as_file_mut());
        markdown(&mut buf, &credits[1].1, seq, &groups, &mut spool)?;
        buf.flush()?;
    }
    let mut pending = vec![("questions_backup.json", raw), ("questions_library.md", md)];
    for (name, data) in credits {
        let mut f = tempfile::NamedTempFile::new_in(&dir)?;
        f.write_all(&data)?;
        pending.push((name, f));
    }
    for (name, f) in &pending {
        f.as_file().sync_all()?;
        match dir.join(name).symlink_metadata() {
            Ok(m) => ensure(m.is_file() && !files::linked(&m))?,
            Err(e) if e.kind() == io::ErrorKind::NotFound => (),
            Err(e) => return Err(e.into()),
        }
    }
    for (name, f) in pending {
        f.persist(dir.join(name)).map_err(|e| e.error)?;
    }
    files::sync_directory(&dir)?;
    Ok(json!({"status":"success","question_count":seq}))
}
