use super::*;
use mathbank_assets::{reader, Assets};
use mathbank_search::Input;
fn spans(s: &str) -> Vec<std::ops::Range<usize>> {
    static IMAGE: std::sync::LazyLock<regex::Regex> = std::sync::LazyLock::new(|| {
        regex::Regex::new(
        r#"(?i)(?:!\[[^\]\n]*\]\(\s*<?|\\includegraphics\*?\s*(?:\[[^\]]*\])?\s*\{|<img\b[^>]*?\bsrc\s*=\s*["']?)(/?static/uploads/[^>)}"'\s]+)"#
    ).unwrap()
    });
    if !s.contains("static/uploads/") {
        return vec![];
    }
    let masked = references::mask(s, false, false);
    IMAGE
        .captures_iter(&masked)
        .filter(|cap| !references::escaped(s, cap.get(0).unwrap().start()))
        .map(|cap| cap.get(1).unwrap().range())
        .collect()
}
fn collect_embedded(v: &Value, paths: &mut Vec<Value>) {
    for field in ["review", "content", "answer_markdown"] {
        let s = text(v, field);
        for span in spans(s) {
            paths.push(s[span].into())
        }
    }
}
type Replacements = HashMap<String, String>;
pub(super) fn layouts(value: Value, map: &Replacements) -> Result<Value> {
    let mut out = json!({});
    for (key, layout) in value.as_object().ok_or_else(invalid)? {
        let short = key
            .trim_start_matches('/')
            .trim_start_matches("static/")
            .trim_start_matches("uploads/");
        let path = format!("/static/uploads/{short}");
        out[map.get(&path).unwrap_or(key)] = layout.clone();
    }
    Ok(out)
}
pub(super) fn promote(
    v: &mut Value,
    project: &Project,
    log: &mut mathbank_assets::promotion::Promotions,
) -> Result<Replacements> {
    let assets = Assets::from(project);
    let mut map = Replacements::new();
    for path in v["image_paths"].as_array_mut().ok_or_else(invalid)? {
        let url = path.as_str().ok_or_else(invalid)?;
        if url.starts_with("/static/uploads/tmp/") {
            let dest = log
                .promote(&assets, url)
                .map_err(|_| bad("保存插图失败，请检查文件冲突和空间"))?;
            map.insert(url.to_owned(), dest.clone());
            *path = dest.into();
        }
    }
    if map.is_empty() {
        return Ok(map);
    }
    for field in ["review", "content", "answer_markdown"] {
        let mut s = text(v, field).to_owned();
        for span in spans(&s).into_iter().rev() {
            if let Some(replace) = map.get(&s[span.clone()]) {
                s.replace_range(span, replace);
            }
        }
        v[field] = s.into();
    }
    for field in ["content_tikz_assets", "answer_tikz_assets"] {
        for item in v[field].as_array_mut().ok_or_else(invalid)? {
            for key in ["image_path", "reference_image_path"] {
                if let Some(dest) = map.get(text(item, key)) {
                    item[key] = dest.clone().into()
                }
            }
        }
    }
    if let Some(dest) = map.get(text(v, "tikz_reference_image_path")) {
        v["tikz_reference_image_path"] = dest.clone().into()
    }
    Ok(map)
}

pub(super) fn tikz(s: &str) -> Option<String> {
    let source = s
        .split(['\n', '\r'])
        .flat_map(|line| {
            let end = line
                .match_indices('%')
                .find(|(i, _)| {
                    line[..*i].bytes().rev().take_while(|b| *b == b'\\').count() % 2 == 0
                })
                .map(|(i, _)| i)
                .unwrap_or(line.len());
            line[..end].split_whitespace()
        })
        .collect::<Vec<_>>()
        .join(" ");
    (!source.is_empty()).then(|| hash(source))
}
fn list(v: &Value, k: &str) -> Result<Vec<Value>> {
    let Some(s) = v.get(k) else { return Ok(vec![]) };
    let data = decode(s)?;
    Ok(array(&data, 200)?.clone())
}
fn structured(v: &Value, k: &str, assets: &Assets) -> Result<Vec<Value>> {
    static START: std::sync::LazyLock<regex::Regex> =
        std::sync::LazyLock::new(|| regex::Regex::new(r"\\begin\s*\{\s*tikzpicture\s*\}").unwrap());
    static END: std::sync::LazyLock<regex::Regex> =
        std::sync::LazyLock::new(|| regex::Regex::new(r"\\end\s*\{\s*tikzpicture\s*\}").unwrap());
    let mut out = vec![];
    let mut ids = HashSet::new();
    let canonical = |path: &str| {
        reader::resolve(assets, path)
            .map(|a| a.1)
            .ok_or_else(invalid)
    };
    for item in list(v, k)? {
        let id = text(&item, "id").trim();
        let code = text(&item, "tikz_code").trim();
        let instruction = text(&item, "instruction").trim();
        if out.len() >= 20
            || !(1..=64).contains(&id.len())
            || !id
                .bytes()
                .all(|b| b.is_ascii_alphanumeric() || b"_-".contains(&b))
            || !ids.insert(id.to_owned())
            || code.chars().count() > 200_000
            || !START.is_match(code)
            || !END.is_match(code)
            || instruction.chars().count() > 4000
        {
            return Err(bad("TikZ 插图记录无效或重复"));
        }
        let mut asset = json!({"id":id,"tikz_code":code,"instruction":instruction,"image_path":canonical(text(&item,"image_path"))?});
        let src = text(&item, "reference_image_path").trim();
        if !src.is_empty() {
            asset["reference_image_path"] = canonical(src)?.into()
        }
        out.push(asset);
    }
    Ok(out)
}
pub(super) fn prepare(v: &mut Value, project: &Project, pixels: u64) -> Result<Input> {
    let mut paths = list(v, "image_paths")?;
    let mut hidden = HashSet::new();
    let mut answer_images = HashSet::new();
    let assets = Assets::from(project);
    let mut input = Input {
        content: text(v, "content").to_owned(),
        answer_markdown: text(v, "answer_markdown").to_owned(),
        question_type: text(v, "question_type").to_owned(),
        ..Default::default()
    };
    let mut answer_tikz = vec![];
    let mut legacy = text(v, "tikz_code").trim().to_owned();
    let mut reference = text(v, "tikz_reference_image_path").trim().to_owned();
    for k in ["content_tikz_assets", "answer_tikz_assets"] {
        let items = structured(v, k, &assets)?;
        let answer = k == "answer_tikz_assets";
        if !answer && v.get(k).is_some() {
            legacy = items
                .first()
                .map(|x| text(x, "tikz_code"))
                .unwrap_or("")
                .to_owned();
            reference = items
                .first()
                .map(|x| text(x, "reference_image_path"))
                .unwrap_or("")
                .to_owned();
        }
        for item in &items {
            let path = text(item, "image_path");
            let code = text(item, "tikz_code");
            let src = text(item, "reference_image_path");
            if path.is_empty() || code.trim().is_empty() {
                return Err(bad("TikZ 插图记录不完整"));
            }
            paths.push(path.into());
            if !src.is_empty() {
                paths.push(src.into());
                hidden.insert(src.to_owned());
            }
            if answer {
                answer_images.insert(path.to_owned());
                answer_tikz.extend(tikz(code));
            } else {
                input.tikz_signatures.extend(tikz(code))
            }
        }
        v[k] = items.into();
    }
    if !reference.is_empty() {
        paths.push(reference.clone().into());
        hidden.insert(reference.clone());
    }
    if input.tikz_signatures.is_empty() {
        input.tikz_signatures.extend(tikz(&legacy))
    }
    v["tikz_code"] = legacy.into();
    v["tikz_reference_image_path"] = reference.into();
    collect_embedded(v, &mut paths);
    let mut normalized = vec![];
    for path in paths {
        let path = path.as_str().ok_or_else(invalid)?;
        if normalized.iter().any(|s| s == path) {
            continue;
        }
        let (url, signature) = reader::signature(&assets, path, pixels)
            .ok_or_else(|| bad("题目所引用的图片缺失或无法读取"))?;
        if normalized.contains(&url) {
            continue;
        }
        let answer = input.answer_markdown.contains(&url);
        if !hidden.contains(&url)
            && !answer
            && (!text(v, "review").contains(&url) || input.content.contains(&url))
        {
            input.visible_image_signatures.push(signature.clone());
        }
        if answer || answer_images.contains(&url) {
            input.answer_asset_signatures.push(signature)
        }
        normalized.push(url);
    }
    input.answer_asset_signatures.extend(answer_tikz);
    v["image_paths"] = normalized.into();
    Ok(input)
}
