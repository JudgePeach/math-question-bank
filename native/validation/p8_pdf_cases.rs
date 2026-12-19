use base64::{engine::general_purpose::STANDARD, Engine};
use serde_json::{json, Value};
pub fn fixture() -> Vec<u8> {
    fixture_with(false)
}
pub fn visual_fixture() -> Vec<u8> {
    fixture_with(true)
}
fn fixture_with(with_figure: bool) -> Vec<u8> {
    let stream=b"BT /F1 12 Tf 10 160 Td (1. Solve x + 1 = 2.) Tj 0 -20 Td (A. one) Tj 0 -20 Td (2. Find y.) Tj ET";
    let mut stream = stream.to_vec();
    if with_figure {
        stream.extend_from_slice(
            b"
0 0 1 RG 120 130 m 154 130 l 137 154 l h S",
        );
    }
    let objects=[
            "<< /Type /Catalog /Pages 2 0 R >>".into(),
            "<< /Type /Pages /Count 1 /Kids [3 0 R] >>".into(),
            "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 180] /Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>".into(),
            format!("<< /Length {} >>\nstream\n{}\nendstream",stream.len(),std::str::from_utf8(&stream).unwrap()),
            "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>".into()
        ];
    encode(&objects)
}
fn encode(objects: &[String]) -> Vec<u8> {
    let mut data = "%PDF-1.4\n".to_owned();
    let mut offsets = vec![0];
    for (i, o) in objects.iter().enumerate() {
        offsets.push(data.len());
        data += &format!("{} 0 obj\n{o}\nendobj\n", i + 1);
    }
    let xref = data.len();
    data += &format!("xref\n0 {}\n0000000000 65535 f \n", offsets.len());
    for &pos in &offsets[1..] {
        data += &format!("{pos:010} 00000 n \n");
    }
    data += &format!(
        "trailer << /Size {} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n",
        offsets.len()
    );
    data.into_bytes()
}

pub fn visual_reply(messages: &Value, accept: bool) -> String {
    use sha2::{Digest, Sha256};
    let sha = |bytes: &[u8]| format!("{:x}", Sha256::digest(bytes));
    let parts = messages[1]["content"].as_array().unwrap();
    let images: Vec<_> = parts
        .iter()
        .filter(|p| p["type"] == "image_url")
        .map(|p| {
            let url = p["image_url"]["url"]
                .as_str()
                .unwrap()
                .strip_prefix("data:image/png;base64,")
                .unwrap();
            let data = STANDARD.decode(url).unwrap();
            assert!(data.starts_with(b"\x89PNG"));
            data
        })
        .collect();
    let page_sha = sha(&images[0]);
    if images.len() == 1 {
        json!({"page_sha256":page_sha,"page_index":0,"questions":[{"number":1,"content":"1. Solve x + 1 = 2.\nA. one","figure_boxes":[[590,110,800,315]]},{"number":2,"content":"2. Find y.","figure_boxes":[]}],"unassigned_text":""}).to_string()
    } else {
        let facts: Value = serde_json::from_str(parts[1]["text"].as_str().unwrap()).unwrap();
        let digest = sha(&serde_json::to_vec(&facts["draft"]).unwrap());
        let f = &facts["crops"][0];
        assert_eq!(f["png_sha256"], sha(&images[1]));
        json!({"page_sha256":page_sha,"transcript_sha256":digest,
                "all_source_content_accounted":true,"numbers_and_order_match":true,"text_and_math_match":true,
                "options_answers_tables_match":true,"all_figures_accounted":true,"figures":[{"id":f["id"],"png_sha256":f["png_sha256"],
                   "ownership":accept,"labels_complete":true,"edges_complete":true,"no_neighbor_text_or_figure":true}]}).to_string()
    }
}

#[allow(dead_code)]
pub fn multipage_review_fixture() -> Vec<u8> {
    let physical = [
        ("1. Find x.", "A. first choice", 320),
        ("1. continued: second choice.", "2. Find y.", 320),
        ("3. Transcription outcome unknown.", "No receipt.", 320),
        (
            "4. Verification response malformed.",
            "C. third choice.",
            320,
        ),
        ("5. Not sent.", "Awaiting action.", 320),
        ("6. Transcription response malformed.", "Not approved.", 320),
        ("7. Oversized test.", "Cannot rasterize.", 40000),
        ("8. After all the failures.", "Answer: A.", 320),
    ];
    let kids = (0..physical.len())
        .map(|i| format!("{} 0 R", 4 + 2 * i))
        .collect::<Vec<_>>()
        .join(" ");
    let mut objects = vec![
        "<< /Type /Catalog /Pages 2 0 R >>".into(),
        format!(
            "<< /Type /Pages /Count {} /Kids [{kids}] >>",
            physical.len()
        ),
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>".into(),
    ];
    for (i, (one, two, width)) in physical.iter().enumerate() {
        let contents = 5 + 2 * i;
        let stream = format!("BT /F1 12 Tf 10 160 Td ({one}) Tj 0 -20 Td ({two}) Tj ET");
        objects.push(format!("<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {width} 180] /Resources << /Font << /F1 3 0 R >> >> /Contents {contents} 0 R >>"));
        objects.push(format!(
            "<< /Length {} >>\nstream\n{stream}\nendstream",
            stream.len()
        ));
    }
    encode(&objects)
}
