//! Synthetic parser and source-anchoring boundaries; no files or network access.
use mathbank_document::word::extract_docx;
use std::io::{Cursor, Write};
use zip::{write::SimpleFileOptions, ZipWriter};
const W: &str = "http://schemas.openxmlformats.org/wordprocessingml/2006/main";
const M: &str = "http://schemas.openxmlformats.org/officeDocument/2006/math";
const REL: &str = "http://schemas.openxmlformats.org/officeDocument/2006/relationships";
fn pack(parts: &[(&str, &[u8])]) -> Vec<u8> {
    let mut z = ZipWriter::new(Cursor::new(Vec::new()));
    for (p, b) in parts {
        z.start_file(*p, SimpleFileOptions::default()).unwrap();
        z.write_all(b).unwrap()
    }
    z.finish().unwrap().into_inner()
}
fn doc(s: &str) -> String {
    format!(
        r#"<d:document xmlns:d="{W}" xmlns:m="{M}" xmlns:r="{REL}" xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"><d:body>{s}</d:body></d:document>"#
    )
}
#[test]
fn preserve_text_and_visibility_without_prefix_guessing() {
    let xml = doc(
        r#"<d:p><d:r><d:t>A &amp; B &#x2264; C</d:t></d:r><d:del><d:r><d:t>old</d:t></d:r></d:del><d:r><d:rPr><d:vanish/></d:rPr><d:t>hidden</d:t></d:r><d:ins><d:r><d:t> new</d:t></d:r></d:ins></d:p>"#,
    );
    let r = extract_docx(&pack(&[("word/document.xml", xml.as_bytes())])).unwrap();
    assert_eq!(r.markdown, "A & B ≤ C new");
    assert_eq!(r.status, "ok");
}
#[test]
fn never_certify_unknown_or_malformed_math() {
    for expr in [
        "<m:r><m:t>q&#xeffe;</m:t></m:r>",
        "<m:f><m:num><m:r><m:t>x</m:t></m:r></m:num></m:f>",
        "<m:mystery/>",
        r#"<m:r><m:rPr><m:sty m:val="unknown"/></m:rPr><m:t>i</m:t></m:r>"#,
    ] {
        let xml = doc(&format!("<d:p><m:oMath>{expr}</m:oMath></d:p>"));
        let r = extract_docx(&pack(&[("word/document.xml", xml.as_bytes())])).unwrap();
        assert_eq!(r.status, "review_required");
        assert_eq!(r.reviews.len(), 1);
        assert!(!r.markdown.contains('$'));
        let [a, b] = r.reviews[0].xml_range;
        assert_eq!(&r.document_xml[a..b], format!("<m:oMath>{expr}</m:oMath>"));
    }
}
#[test]
fn word_defaults_and_explicit_empty_glyphs_do_not_create_or_move_marks() {
    let run = "<m:r><m:t>x</m:t></m:r>";
    let base = format!("<m:e>{run}</m:e>");
    for (expr, expected) in [
        (format!("<m:bar>{base}</m:bar>"), r"$\underline{x}$"),
        (
            format!("<m:groupChr>{base}</m:groupChr>"),
            r"$\underbrace{x}$",
        ),
        (
            format!("<m:groupChr><m:groupChrPr><m:chr/></m:groupChrPr>{base}</m:groupChr>"),
            "$x$",
        ),
        (
            format!("<m:d><m:dPr><m:begChr/><m:sepChr/></m:dPr>{base}{base}</m:d>"),
            r"$\left.xx\right)$",
        ),
    ] {
        let xml = doc(&format!("<d:p><m:oMath>{expr}</m:oMath></d:p>"));
        let r = extract_docx(&pack(&[("word/document.xml", xml.as_bytes())])).unwrap();
        assert_eq!(r.status, "ok", "{expr}");
        assert_eq!(r.markdown, expected);
    }
    for expr in [
        format!("<m:rad><m:radPr><m:degHide/></m:radPr><m:deg>{run}</m:deg>{base}</m:rad>"),
        format!(r#"<m:bar><m:barPr><m:pos m:val="bot" val="top"/></m:barPr>{base}</m:bar>"#),
    ] {
        let xml = doc(&format!("<d:p><m:oMath>{expr}</m:oMath></d:p>"));
        let r = extract_docx(&pack(&[("word/document.xml", xml.as_bytes())])).unwrap();
        assert_eq!(r.status, "review_required", "{expr}");
        assert!(!r.markdown.contains('$'));
        let [a, b] = r.reviews[0].xml_range;
        assert_eq!(&r.document_xml[a..b], format!("<m:oMath>{expr}</m:oMath>"));
    }
}
#[test]
fn reject_malformed_package_or_xml_and_do_not_fetch_links() {
    let body = doc("<d:p/>");
    let bad = [
        "<!DOCTYPE r><r/>".into(),
        doc("<d:p>&unresolved;</d:p>"),
        doc("<d:p>"),
        doc("<unbound:p/>"),
        doc(&("<d:p>".repeat(70) + &"</d:p>".repeat(70))),
    ];
    for xml in bad {
        assert!(extract_docx(&pack(&[("word/document.xml", xml.as_bytes())])).is_err())
    }
    assert!(extract_docx(&pack(&[
        ("word/document.xml", body.as_bytes()),
        ("../extra", b"")
    ]))
    .is_err());
    let xml = doc(r#"<d:p><d:r><d:drawing><a:blip r:embed="x"/></d:drawing></d:r></d:p>"#);
    for target in [
        r#"TargetMode="External" Target="https://invalid.example/image""#,
        r#"Target="../../outside""#,
    ] {
        let rel = format!(
            r#"<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="x" Type="{REL}/image" {target}/></Relationships>"#
        );
        let r = extract_docx(&pack(&[
            ("word/document.xml", xml.as_bytes()),
            ("word/_rels/document.xml.rels", rel.as_bytes()),
        ]))
        .unwrap();
        assert_eq!(r.status, "review_required");
        assert!(r.assets.is_empty());
        assert!(!r.markdown.contains("word-asset:"));
    }
}
#[test]
fn undeclared_table_or_section_content_is_not_a_completed_import() {
    let xml = doc("<d:altChunk/><d:sectPr><d:footerReference/></d:sectPr>");
    let r = extract_docx(&pack(&[("word/document.xml", xml.as_bytes())])).unwrap();
    assert_eq!(r.reviews.len(), 2);
    assert_eq!(r.status, "review_required");
}

#[test]
fn projection_rewrites_only_actual_image_spans_even_in_tables() {
    let xml = doc(
        r#"<d:tbl><d:tr><d:tc><d:p><d:r><d:t>literal word-asset:decoy</d:t></d:r><d:r><d:drawing><a:blip r:embed="pic"/></d:drawing></d:r></d:p></d:tc></d:tr></d:tbl>"#,
    );
    let rel = format!(
        r#"<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="pic" Type="{REL}/image" Target="media/photo.png"/></Relationships>"#
    );
    let r = extract_docx(&pack(&[
        ("word/document.xml", xml.as_bytes()),
        ("word/_rels/document.xml.rels", rel.as_bytes()),
        (
            "word/media/photo.png",
            b"synthetic original bytes, not a raster decode test",
        ),
    ]))
    .unwrap();
    let expected = r.markdown.replace(
        &format!("word-asset:{}", r.assets[0].sha256),
        "/static/uploads/tmp/verified.png",
    );
    let count = std::cell::Cell::new(0);
    let projected = mathbank_document::word::project_images(&r, |part, hash| {
        assert_eq!(part, "word/media/photo.png");
        assert_eq!(hash, r.assets[0].sha256);
        count.set(count.get() + 1);
        "/static/uploads/tmp/verified.png".into()
    });
    assert_eq!(count.get(), 1);
    assert!(projected.contains("literal word-asset:decoy"));
    assert_eq!(projected, expected)
}
#[test]
fn inherited_default_numbering_requires_visible_source_review() {
    let xml = doc("<d:p><d:r><d:t>Unnumbered text alone</d:t></d:r></d:p>");
    let styles = format!(
        r#"<w:styles xmlns:w="{W}"><w:style w:type="paragraph" w:styleId="A" w:default="1"><w:basedOn w:val="B"/></w:style><w:style w:type="paragraph" w:styleId="B"><w:pPr><w:numPr><w:numId w:val="1"/></w:numPr></w:pPr></w:style></w:styles>"#
    );
    let r = extract_docx(&pack(&[
        ("word/document.xml", xml.as_bytes()),
        ("word/styles.xml", styles.as_bytes()),
    ]))
    .unwrap();
    assert_eq!(r.status, "review_required");
    assert_eq!(r.reviews[0].code, "default_style_evidence");
    assert!(r.markdown.contains("Unnumbered text alone"))
}
