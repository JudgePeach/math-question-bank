//! Write nothing for an incomplete Word extraction. Raster bytes are decoded
//! from structurally referenced package parts, never inferred from text or a URL.
use super::*;
use base64::{engine::general_purpose::STANDARD, Engine};
use mathbank_document::word::{Block, Span, WordExtraction};
use std::collections::{BTreeSet, HashMap};
use std::io::Write;

struct Picture {
    key: String,
    part: String,
    hash: String,
    url: String,
    name: String,
    bytes: Vec<u8>,
}
fn review(e: &WordExtraction, why: &str) -> Value {
    json!({"status":"review_required","message":why,"source_sha256":e.source_sha256,"extraction":e,"questions":[],"images_copied":0,"model_requests":0,"saved":false})
}
fn inspect(
    blocks: &[Block],
    parts: &mut BTreeMap<String, String>,
    equation_parts: &mut BTreeSet<String>,
) -> std::result::Result<(), String> {
    for block in blocks {
        match block {
            Block::Review { .. } => return Err("有未还原的 Word 内容块。".into()),
            Block::Table { rows, .. } => {
                for row in rows {
                    for cell in row {
                        if cell.vmerge.is_some() {
                            return Err("纵向合并表格无法安全投影为题卡。".into());
                        }
                        inspect(&cell.blocks, parts, equation_parts)?
                    }
                }
            }
            Block::Paragraph { spans, .. } => {
                for span in spans {
                    match span {
                        Span::Image { part, sha256, .. } => {
                            if let Some(prior) = parts.insert(part.clone(), sha256.clone()) {
                                if prior != *sha256 {
                                    return Err("同一 Word 媒体部件有冲突的来源证据。".into());
                                }
                            }
                        }
                        Span::Equation {
                            original_part,
                            preview_parts,
                            ..
                        } => {
                            if let Some(p) = original_part {
                                equation_parts.insert(p.clone());
                            }
                            equation_parts.extend(preview_parts.iter().cloned())
                        }
                        Span::Text { text, .. } => {
                            if text.contains('$') || text.contains(r"\(") || text.contains(r"\[") {
                                return Err(
                                    "Word 文本含手写数学分隔符，不能将普通文本默认为 OOXML 公式。"
                                        .into(),
                                );
                            }
                        }
                        Span::Review { .. } => return Err("有待核对的 Word 段落或公式。".into()),
                    }
                }
            }
        }
    }
    Ok(())
}
fn still_raster(bytes: &[u8]) -> bool {
    if bytes.starts_with(b"\xff\xd8\xff") {
        // Multi-picture JPEG must retain all views, not just its first image.
        return !bytes.windows(4).any(|w| w == b"MPF\0");
    }
    if !bytes.starts_with(b"\x89PNG\r\n\x1a\n") {
        return false;
    }
    let mut p = 8;
    while let Some(h) = bytes.get(p..p + 8) {
        let len = u32::from_be_bytes(h[..4].try_into().unwrap()) as usize;
        let Some(end) = p
            .checked_add(12)
            .and_then(|n| n.checked_add(len))
            .filter(|n| *n <= bytes.len())
        else {
            return false;
        };
        if &h[4..] == b"acTL" {
            return false;
        }
        if &h[4..] == b"IEND" {
            return end == bytes.len() && len == 0;
        }
        p = end
    }
    false
}
fn plan(
    lib: &Library,
    e: &WordExtraction,
    title: &str,
) -> std::result::Result<(Value, Vec<Picture>), String> {
    if e.status != "ok" || !e.reviews.is_empty() {
        return Err("原件含未完整还原的布局、公式或媒体；请先核对原件。".into());
    }
    let (mut parts, mut equation_parts) = (BTreeMap::new(), BTreeSet::new());
    inspect(&e.blocks, &mut parts, &mut equation_parts)?;
    if parts.len() > 20 {
        return Err("Word 可安全准备的独立配图上限为 20 张。".into());
    }
    if e.assets
        .iter()
        .any(|a| !parts.contains_key(&a.part) && !equation_parts.contains(&a.part))
    {
        return Err("存在未归属的 Word 媒体或嵌入件，未生成题卡。".into());
    }
    let nonce = uuid::Uuid::new_v4().simple().to_string();
    if e.markdown.contains(&nonce) {
        return Err("来源占位符冲突，未生成题卡。".into());
    }
    let mut pics = vec![];
    let mut total = 0usize;
    let mut map = BTreeMap::new();
    let mut names = HashMap::new();
    let mut raw_refs = BTreeMap::new();
    for (i, (part, hash)) in parts.iter().enumerate() {
        if !part.starts_with("word/media/") || equation_parts.contains(part) {
            return Err("图像与嵌入公式的角色不清，未复制为配图。".into());
        }
        let a = e
            .assets
            .iter()
            .find(|a| &a.part == part && &a.sha256 == hash)
            .ok_or("缺少可核对的 Word 图片原件。")?;
        if a.bytes > lib.policy.image_upload_bytes as usize {
            return Err("单张 Word 图片超过大小上限。".into());
        }
        let bytes = STANDARD
            .decode(&a.data_base64)
            .map_err(|_| "Word 图像编码无效。")?;
        if bytes.len() != a.bytes || super::hash(&bytes) != *hash {
            return Err("Word 原始图像校验失败。".into());
        }
        if !still_raster(&bytes) {
            return Err("配图并非单帧 PNG/JPEG；保留原件，不降级为第一帧或占位图。".into());
        }
        let raster =
            upload::normalize(&bytes, &lib.policy).map_err(|_| "Word 配图不能安全解码或定向。")?;
        total += raster.bytes.len();
        if total > 50 << 20 {
            return Err("Word 配图规范化后总量超过上限。".into());
        }
        let key = format!("mbword-{nonce}-{i}.{}", raster.extension);
        let name = format!("{}.{}", uuid::Uuid::new_v4().simple(), raster.extension);
        let url = format!("/static/uploads/tmp/{name}");
        names.insert((part.as_str(), hash.as_str()), key.clone());
        raw_refs.insert(key.clone(), format!("word-asset:{hash}"));
        map.insert(key.clone(), url.clone());
        pics.push(Picture {
            key,
            part: part.clone(),
            hash: hash.clone(),
            url,
            name,
            bytes: raster.bytes,
        })
    }
    let projected = mathbank_document::word::project_images(e, |part, hash| {
        names
            .get(&(part, hash))
            .cloned()
            .unwrap_or_else(|| "unbound-word-asset".into())
    });
    let mut draft = imports::draft(
        Format::Markdown,
        &projected,
        title,
        &map,
        lib.policy.text_source_bytes as usize,
    )?;
    for q in draft["questions"].as_array_mut().ok_or("Word 题卡无效。")? {
        let excerpt = text(&q["source_review"], "source_excerpt");
        q["source_review"]["source_excerpt"] =
            imports::restore_word_image_evidence(excerpt, &raw_refs)?.into();
        q["source_review"]["reasons"] =
            json!(["原卷 Word 的正文和图片按部件位置提取；请对照原件核对各题、公式与答案。"]);
        let refs = q["referenced_images"]
            .as_array_mut()
            .ok_or("Word 配图依据无效。")?;
        for r in refs {
            *r = json!(raw_refs
                .get(r.as_str().ok_or("Word 配图依据无效。")?)
                .ok_or("Word 配图依据不对应结构部件。")?)
        }
    }
    draft["source_format"] = "docx".into();
    draft["source"] = e.markdown.clone().into();
    draft["tex_diagnostics"]["source_format"] = "docx".into();
    draft["tex_diagnostics"]["warnings"] =
        json!(["Word 草稿基于原件提取；本次未使用混合模型核验。数学与版面仍需人工核对。"]);
    draft["tex_diagnostics"]["referenced_graphics"] =
        json!(pics.iter().map(|p| &raw_refs[&p.key]).collect::<Vec<_>>());
    draft["tex_diagnostics"]["word_assets"] = json!(pics
        .iter()
        .map(|p| json!({"source_part":p.part,"source_sha256":p.hash,"image_path":p.url}))
        .collect::<Vec<_>>());
    Ok((draft, pics))
}
fn publish(lib: &Library, pictures: &[Picture]) -> Result<()> {
    if pictures.is_empty() {
        return Ok(());
    }
    let _gate = lib.lifecycle.lock().map_err(|_| error(503, "题库忙"))?;
    let dir = Assets::from(&lib.project).uploads.join("tmp");
    let storage = |_| error(503, "Word 配图未能完整发布到试用库。");
    mathbank_core::files::descend(lib.project.root(), &dir, true).map_err(storage)?;
    let mut staged = vec![];
    for p in pictures {
        let mut t = tempfile::NamedTempFile::new_in(&dir).map_err(storage)?;
        t.write_all(&p.bytes).map_err(storage)?;
        t.as_file().sync_all().map_err(storage)?;
        staged.push((dir.join(&p.name), t))
    }
    let mut written = vec![];
    let result = (|| {
        for (dst, t) in staged {
            t.persist_noclobber(&dst)
                .map_err(|_| error(503, "Word 配图发布失败。"))?;
            written.push(dst)
        }
        mathbank_core::files::sync_directory(&dir).map_err(storage)
    })();
    if result.is_err() {
        for path in written {
            std::fs::remove_file(path)
                .map_err(|_| error(503, "未导入题卡；临时配图清理失败，请保留试用库检查。"))?
        }
    }
    result
}
pub(super) fn run(lib: &Library, form: Form) -> Result<Response> {
    let approved = |k: &str| form.data[k] == true || form.data[k] == "true";
    if !approved("prepare_review") || !approved("copy_images") {
        return Err(error(422, "准备 Word 草稿并复制所需配图前，须显式确认。"));
    }
    if form.data.as_object().is_none_or(|m| {
        m.keys().any(|k| {
            !matches!(
                k.as_str(),
                "prepare_review" | "copy_images" | "paper_title" | "expected_source_sha256"
            )
        })
    }) {
        return Err(error(422, "Word 草稿不支持此参数。"));
    }
    let title = form
        .data
        .get("paper_title")
        .map_or(Some(""), Value::as_str)
        .filter(|s| s.chars().count() <= 512 && !s.chars().any(char::is_control))
        .ok_or_else(invalid)?
        .to_owned();
    let expected_source = form
        .data
        .get("expected_source_sha256")
        .map(|value| {
            value
                .as_str()
                .filter(|s| {
                    s.len() == 64
                        && s.bytes()
                            .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b))
                })
                .map(str::to_owned)
                .ok_or_else(invalid)
        })
        .transpose()?;
    let bytes = file(form, ".docx", lib.policy.document_upload_bytes as usize)?;
    let e = mathbank_document::word::extract_docx(&bytes).map_err(|why| error(422, &why))?;
    if expected_source.is_some_and(|expected| expected != e.source_sha256) {
        return Err(error(
            409,
            "Word 原件自上次核对后已变更，请重新读取。未复制配图或生成题卡。",
        ));
    }
    let (draft, images) = match plan(lib, &e, &title) {
        Ok(p) => p,
        Err(why) => return Ok(Response::json(200, review(&e, &why))),
    };
    publish(lib, &images)?;
    Ok(Response::json(
        200,
        json!({"status":"success","source_sha256":e.source_sha256,"extraction":e,"draft":draft,"images_copied":images.len(),"model_requests":0,"saved":false}),
    ))
}
