use super::*;
use sha2::{Digest, Sha256};
use std::io::{Cursor, Write};
use zip::{write::SimpleFileOptions, ZipWriter};
const PNG:&str="iVBORw0KGgoAAAANSUhEUgAAAA0AAAANCAIAAAD9iXMrAAAAGklEQVR4nGNkYPjPQARgIkYRw6g6XGCwhx8AH4kBGS0V4qgAAAAASUVORK5CYII=";
const REL: &str = "http://schemas.openxmlformats.org/officeDocument/2006/relationships";
const PHOTO: &str = r#"<w:r><w:drawing><a:blip r:embed="r1"/></w:drawing></w:r>"#;
fn package(body: &str, raw: &[u8], orphan: bool) -> Vec<u8> {
    let doc = format!(
        r#"<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math" xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" xmlns:r="{REL}"><w:body>{body}</w:body></w:document>"#
    );
    let rel = format!(
        r#"<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="r1" Type="{REL}/image" Target="media/source.png"/></Relationships>"#
    );
    let mut zip = ZipWriter::new(Cursor::new(Vec::new()));
    for (path, data) in [
        ("word/document.xml", doc.as_bytes()),
        ("word/_rels/document.xml.rels", rel.as_bytes()),
        ("word/media/source.png", raw),
    ] {
        zip.start_file(path, SimpleFileOptions::default()).unwrap();
        zip.write_all(data).unwrap();
    }
    if orphan {
        zip.start_file("word/embeddings/unused.bin", SimpleFileOptions::default())
            .unwrap();
        zip.write_all(b"synthetic unused object").unwrap()
    }
    zip.finish().unwrap().into_inner()
}
fn send(lib: &Library, bytes: &[u8], approve: bool) -> Response {
    let fields = if approve {
        vec![
            ("prepare_review", "true"),
            ("copy_images", "true"),
            ("paper_title", "试卷原件"),
        ]
    } else {
        vec![]
    };
    multipart(
        lib,
        "/api/import/word-draft",
        vec![("file", "原卷.DOCX", bytes)],
        &fields,
    )
}
fn tmp_count(lab: &tempfile::TempDir) -> usize {
    std::fs::read_dir(
        lab.path()
            .join(".system_generated/native-validation/p5-p8-import/static/uploads/tmp"),
    )
    .map_or(0, |r| r.count())
}
#[test]
fn word_draft_rejects_changed_source_before_copying_images() {
    let (lab, lib) = setup();
    let raw = STANDARD.decode(PNG).unwrap();
    let src = format!("<w:p><w:r><w:t>1. 核对后变动的原文</w:t></w:r>{PHOTO}</w:p>");
    let file = package(&src, &raw, false);
    let send = |digest: &str| {
        multipart(
            &lib,
            "/api/import/word-draft",
            vec![("file", "原卷.docx", &file)],
            &[
                ("prepare_review", "true"),
                ("copy_images", "true"),
                ("expected_source_sha256", digest),
            ],
        )
    };
    response(send("incorrect"), 400);
    response(send(&"0".repeat(64)), 409);
    assert_eq!(tmp_count(&lab), 0);
    let result = response(send(&format!("{:x}", Sha256::digest(&file))), 200);
    assert_eq!(result["images_copied"], 1);
    assert_eq!(tmp_count(&lab), 1);
}
#[test]
fn word_draft_uses_only_structural_images_and_promotes_only_on_manual_save() {
    let (lab, lib) = setup();
    let raw = STANDARD.decode(PNG).unwrap();
    let original = format!("word-asset:{:x}", Sha256::digest(&raw));
    let src = format!(
        r#"<w:p><w:r><w:t>1. 原文标识 {original}，见图</w:t></w:r>{PHOTO}<w:r><w:t>求</w:t></w:r><m:oMath><m:r><m:t>x+1</m:t></m:r></m:oMath></w:p>
<w:p><w:r><w:t>【答案】对照</w:t></w:r>{PHOTO}<w:r><w:t>得 3。</w:t></w:r></w:p>
<w:p><w:r><w:t>2. 说明理由。</w:t></w:r></w:p>"#
    );
    let file = package(&src, &raw, false);
    response(send(&lib, &file, false), 422);
    assert_eq!(tmp_count(&lab), 0);
    let b = response(send(&lib, &file, true), 200);
    assert_eq!(b["status"], "success", "{b}");
    assert_eq!(b["images_copied"], 1);
    assert_eq!(b["model_requests"], 0);
    assert_eq!(tmp_count(&lab), 1);
    let q = &b["draft"]["questions"][0];
    let url = q["image_paths"][0].as_str().unwrap();
    assert!(url.starts_with("/static/uploads/tmp/"));
    assert!(q["content"]
        .as_str()
        .unwrap()
        .contains(&format!("原文标识 {original}，见图\n![]({url})")));
    assert!(q["content"].as_str().unwrap().contains("$x+1$"));
    assert!(q["answer_markdown"]
        .as_str()
        .unwrap()
        .contains(&format!("对照\n![]({url})")));
    assert!(q["source_review"]["source_excerpt"]
        .as_str()
        .unwrap()
        .contains(&format!("![]({original})")));
    assert_eq!(b["extraction"]["assets"][0]["data_base64"], PNG);
    assert_eq!(b["draft"]["questions"][1]["content"], "说明理由。");
    assert_eq!(
        response(lib.dispatch("GET", "/api/stats", "", vec![], None), 200)["total_count"],
        0
    );
    assert_eq!(lib.dispatch("GET", url, "", vec![], None).status, 200);
    let r=response(lib.dispatch("POST","/api/questions","application/json",json!({"expected_version_code":"A","content":q["content"],"answer_markdown":q["answer_markdown"],"image_paths":q["image_paths"].to_string(),"difficulty":"normal","question_type":"detailed_answer"}).to_string().into_bytes(),None),200);
    let q = &r["question"];
    assert!(q["content"].as_str().unwrap().contains(&original));
    assert!(!q["content"].as_str().unwrap().contains("/tmp/"));
    assert!(!q["answer_markdown"].as_str().unwrap().contains("/tmp/"));
}
#[test]
fn word_draft_incomplete_extraction_or_unbound_part_writes_no_images() {
    let (lab, lib) = setup();
    let png = STANDARD.decode(PNG).unwrap();
    let plain = format!("<w:p><w:r><w:t>1. 题目</w:t></w:r>{PHOTO}</w:p>");
    for file in [
        package(&plain, &png, true),
        package(&plain, b"not-raster", false),
        package(
            &format!("{plain}<w:p><m:oMath><m:mystery/></m:oMath></w:p>"),
            &png,
            false,
        ),
        package(
            &format!("{plain}<w:p><w:r><w:t>3. 缺失题号</w:t></w:r></w:p>"),
            &png,
            false,
        ),
        package(
            &format!("{plain}<w:p><w:r><w:t>文字里的 ![](word-asset:forged)</w:t></w:r></w:p>"),
            &png,
            false,
        ),
    ] {
        let r = response(send(&lib, &file, true), 200);
        assert_eq!(r["status"], "review_required", "{r}");
        assert_eq!(r["questions"], json!([]));
        assert_eq!(r["images_copied"], 0);
        assert!(r["extraction"]["document_xml"]
            .as_str()
            .unwrap()
            .contains("题目"));
        assert_eq!(tmp_count(&lab), 0)
    }
}

#[test]
fn queued_word_preserves_original_and_review_pictures_across_restart() {
    let (_lab, lib) = setup();
    let png = STANDARD.decode(PNG).unwrap();
    let xml = format!(
        r#"<w:p><w:r><w:t>1. 根据配图，求</w:t></w:r>{PHOTO}<m:oMath><m:r><m:t>x+1</m:t></m:r></m:oMath></w:p>
<w:p><w:r><w:t>【答案】由图得 3。</w:t></w:r></w:p>
<w:p><w:r><w:t>2. 说明理由。</w:t></w:r></w:p>"#
    );
    let original = package(&xml, &png, false);
    let id = "9ea4a5b4-57f8-447d-b5cb-21d9ec0af18e";
    let url = format!("/api/native-document-queue/{id}");
    let run = format!("{url}/run");
    let source = format!("{url}/source");
    let root = lib.project().root().to_owned();
    let batch = response(
        multipart(
            &lib,
            "/api/upload/batch",
            vec![("files", "prior.png", &png)],
            &[],
        ),
        200,
    );
    let prior_image = batch["mapping"]["prior.png"].as_str().unwrap();
    let prior_image_bytes = lib.dispatch("GET", prior_image, "", vec![], None).body;
    let before = json!({"expected_version_code":"A",
        "content":format!("启动队列前已存在的独立合成题\n![]({prior_image})"),
        "image_paths":json!([prior_image]).to_string(),
        "difficulty":"normal","question_type":"detailed_answer"});
    let prior = response(
        lib.dispatch(
            "POST",
            "/api/questions",
            "application/json",
            before.to_string().into_bytes(),
            None,
        ),
        200,
    );
    assert_eq!(prior["status"], "success");
    let prior_question_url = format!(
        "/api/questions/{}",
        prior["question"]["id"].as_i64().unwrap()
    );
    let prior_question = response(
        lib.dispatch("GET", &prior_question_url, "", vec![], None),
        200,
    );
    assert_eq!(
        response(
            multipart(
                &lib,
                &url,
                vec![("file", "原始试卷.docx", &original)],
                &[("paper_title", "独立 Word 卷")]
            ),
            200
        )["task_id"],
        id
    );
    assert_eq!(
        response(lib.dispatch("GET", &url, "", vec![], None), 200)["status"],
        "queued"
    );
    drop(lib);

    let lib = Library::open_lab(Project::open(&root).unwrap()).unwrap();
    let accepted = lib.dispatch("GET", &source, "", vec![], None);
    assert_eq!(accepted.status, 200);
    assert_eq!(accepted.body, original);
    let completed = response(lib.dispatch("POST", &run, "", vec![], None), 200);
    assert_eq!(completed["status"], "completed", "{completed}");
    assert_eq!(completed["data"].as_array().unwrap().len(), 2);
    assert_eq!(completed["model_requests"], 0);
    let first = &completed["data"][0];
    assert_eq!(first["source"], "独立 Word 卷");
    assert_eq!(first["import_item_id"], format!("word-{id}-1"));
    assert!(first["content"].as_str().unwrap().contains("$x+1$"));
    assert!(first["answer_markdown"]
        .as_str()
        .unwrap()
        .contains("由图得 3"));
    assert_eq!(
        first["referenced_images"][0],
        format!("word-asset:{:x}", Sha256::digest(&png))
    );
    let image = first["image_paths"][0].as_str().unwrap();
    assert!(image.starts_with(&format!("/static/uploads/tmp/mbqueue-{id}-")));
    assert_eq!(
        response(lib.dispatch("GET", "/api/stats", "", vec![], None), 200)["total_count"],
        1
    );
    let path = root.join(image.trim_start_matches('/'));
    let bytes = std::fs::read(&path).unwrap();
    std::fs::OpenOptions::new()
        .write(true)
        .open(&path)
        .unwrap()
        .set_modified(std::time::SystemTime::now() - std::time::Duration::from_secs(7200))
        .unwrap();
    drop(lib);

    let lib = Library::open_lab(Project::open(&root).unwrap()).unwrap();
    assert_eq!(lib.retain_orphans().unwrap(), 0);
    assert_eq!(
        response(lib.dispatch("GET", &url, "", vec![], None), 200),
        completed
    );
    assert_eq!(
        response(lib.dispatch("POST", &run, "", vec![], None), 200),
        completed
    );
    let preserved = lib.dispatch("GET", image, "", vec![], None);
    assert_eq!(preserved.status, 200);
    assert_eq!(preserved.body, bytes);
    let write = json!({"expected_version_code":"A","content":first["content"],
        "answer_markdown":first["answer_markdown"],"image_paths":first["image_paths"].to_string(),
        "difficulty":"normal","question_type":"detailed_answer"});
    let saved = response(
        lib.dispatch(
            "POST",
            "/api/questions",
            "application/json",
            write.to_string().into_bytes(),
            None,
        ),
        200,
    );
    let promoted = saved["asset_path_map"][image].as_str().unwrap();
    assert!(promoted.starts_with("/static/uploads/mbqueue-") && !promoted.contains("/tmp/"));
    assert_eq!(lib.dispatch("GET", promoted, "", vec![], None).body, bytes);
    assert_eq!(lib.dispatch("GET", image, "", vec![], None).body, bytes);
    assert_eq!(
        response(lib.dispatch("GET", "/api/stats", "", vec![], None), 200)["total_count"],
        2
    );
    assert_eq!(
        response(
            lib.dispatch("GET", &prior_question_url, "", vec![], None),
            200
        ),
        prior_question
    );
    assert_eq!(
        lib.dispatch("GET", prior_image, "", vec![], None).body,
        prior_image_bytes
    );
}

#[test]
fn queued_word_with_unassigned_object_keeps_the_source_but_no_cards_or_images() {
    let (lab, lib) = setup();
    let png = STANDARD.decode(PNG).unwrap();
    let doc = package(
        &format!("<w:p><w:r><w:t>1. 等待核对。</w:t></w:r>{PHOTO}</w:p>"),
        &png,
        true,
    );
    let url = "/api/native-document-queue/9ea4a5b4-57f8-447d-b5cb-21d9ec0af18e";
    response(
        multipart(&lib, url, vec![("file", "待核对.docx", &doc)], &[]),
        200,
    );
    let result = response(
        lib.dispatch("POST", &format!("{url}/run"), "", vec![], None),
        200,
    );
    assert_eq!(result["status"], "error", "{result}");
    assert_eq!(result["data"], json!([]));
    assert_eq!(result["diagnostics"]["native_word_review_required"], true);
    assert!(result["error"]
        .as_str()
        .is_some_and(|error| !error.is_empty()));
    assert_eq!(
        lib.dispatch("GET", &format!("{url}/source"), "", vec![], None)
            .body,
        doc
    );
    assert_eq!(tmp_count(&lab), 0);
    assert_eq!(
        response(lib.dispatch("GET", "/api/stats", "", vec![], None), 200)["total_count"],
        0
    );
}
