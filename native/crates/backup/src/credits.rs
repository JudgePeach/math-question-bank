//! Derive the plain-text and JSON notices from a single validated snapshot.
use super::*;
use serde::Deserialize;
use std::collections::HashSet;
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct License {
    name: String,
    url: String,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Upstream {
    name: String,
    url: String,
    license: License,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Source {
    id: String,
    name: String,
    authors: Vec<String>,
    url: String,
    #[serde(default)]
    revision: String,
    scope: String,
    license: License,
    #[serde(default)]
    upstream: Vec<Upstream>,
    changes: String,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Catalog {
    schema_version: u32,
    title: String,
    scope_notice: String,
    sources: Vec<Source>,
}
fn text(s: &str) -> Result<()> {
    ensure(!s.trim().is_empty() && s.chars().count() <= 10000)
}
fn link(s: &str) -> Result<()> {
    text(s)?;
    let url = url::Url::parse(s).map_err(|_| Failure::Invalid)?;
    ensure(
        url.scheme() == "https"
            && url.has_host()
            && url.username().is_empty()
            && url.password().is_none(),
    )
}
pub(crate) fn check(data: &Value) -> Result<()> {
    validate(data).map(|_| ())
}
fn validate(data: &Value) -> Result<Catalog> {
    let cat: Catalog = serde_json::from_value(data.clone())?;
    ensure(
        cat.schema_version == 1
            && cat.sources.len() <= 100
            && serde_json::to_vec(data)?.len() <= 256 << 10,
    )?;
    text(&cat.title)?;
    text(&cat.scope_notice)?;
    let mut ids = HashSet::new();
    for item in &cat.sources {
        for s in [
            &item.id,
            &item.name,
            &item.scope,
            &item.license.name,
            &item.changes,
        ] {
            text(s)?
        }
        if !item.revision.is_empty() {
            text(&item.revision)?
        }
        ensure(
            ids.insert(&item.id)
                && (1..=100).contains(&item.authors.len())
                && item.upstream.len() <= 100,
        )?;
        for author in &item.authors {
            text(author)?
        }
        link(&item.url)?;
        link(&item.license.url)?;
        for parent in &item.upstream {
            text(&parent.name)?;
            text(&parent.license.name)?;
            link(&parent.url)?;
            link(&parent.license.url)?
        }
    }
    Ok(cat)
}
pub const JSON: &str = "content_sources.json";
pub const NOTICE: &str = "CONTENT_SOURCES.txt";
pub fn snapshot(project: &Project) -> Result<[(&'static str, Vec<u8>); 2]> {
    let mut data: Value = serde_json::from_slice(include_bytes!(
        "../../../../mathbank/resources/content_sources.json"
    ))?;
    let path = BackupPaths::from(project).local_sources;
    match files::read(&path, 256 << 10) {
        Ok(bytes) => {
            let mut local: Value = serde_json::from_slice(&bytes)?;
            validate(&local)?;
            data["sources"]
                .as_array_mut()
                .ok_or(Failure::Invalid)?
                .append(local["sources"].as_array_mut().ok_or(Failure::Invalid)?);
        }
        Err(e) if e.kind() == io::ErrorKind::NotFound => (),
        Err(e) => return Err(e.into()),
    }
    let cat = validate(&data)?;
    let mut lines = vec![cat.title, String::new(), cat.scope_notice];
    for entry in cat.sources {
        lines.extend([
            String::new(),
            entry.name,
            format!("作者：{}", entry.authors.join("、")),
            format!("来源：{}", entry.url),
            format!("适用资料：{}", entry.scope),
            format!("许可：{} {}", entry.license.name, entry.license.url),
        ]);
        if !entry.revision.is_empty() {
            lines.push(format!("导入依据版本：{}", entry.revision))
        }
        for parent in entry.upstream {
            lines.push(format!("上游来源：{} {}", parent.name, parent.url));
            lines.push(format!(
                "上游许可：{} {}",
                parent.license.name, parent.license.url
            ));
        }
        lines.push(format!("本地整理与修改：{}", entry.changes));
    }
    let mut bytes = serde_json::to_vec_pretty(&data)?;
    bytes.push(b'\n');
    Ok([
        (JSON, bytes),
        (NOTICE, (lines.join("\n") + "\n").into_bytes()),
    ])
}
