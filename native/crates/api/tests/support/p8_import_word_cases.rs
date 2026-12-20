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
