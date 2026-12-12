use serde_json::json;
use std::{env, fs, io::Read};

mod mtef;
mod omml;

#[cfg(feature = "mupdf")]
fn pdf() -> Result<serde_json::Value, String> {
    use sha2::{Digest, Sha256};
    extern "C" {
        fn inspect_fixture() -> i32;
    }
    // SAFETY: no caller-provided pointers. The C shim owns the document and
    // its context, and catches all MuPDF errors before returning.
    let count = unsafe { inspect_fixture() };
    if count <= 0 {
        return Err("MuPDF rejected fixture".into());
    }
    let mut pages = Vec::new();
    for i in 0..count {
        let file = fs::read(format!("page-{i}.bin")).map_err(|e| e.to_string())?;
        let header = file.split(|b| *b == b'\n').next().ok_or("missing header")?;
        let fields = std::str::from_utf8(header)
            .map_err(|_| "header")?
            .split_ascii_whitespace()
            .map(|x| x.parse::<usize>())
            .collect::<Result<Vec<_>, _>>()
            .map_err(|_| "dimensions")?;
        let [width, height, len] = fields[..] else {
            return Err("size".into());
        };
        let body = file.get(header.len() + 1..).ok_or("body")?;
        let (text, rgb) = body.split_at_checked(len).ok_or("text length")?;
        if width.checked_mul(height).and_then(|n| n.checked_mul(3)) != Some(rgb.len()) {
            return Err("RGB length".into());
        }
        pages.push(json!({"width":width,"height":height,
            "text":std::str::from_utf8(text).map_err(|_| "text")?.trim(),
            "sha256":format!("{:x}",Sha256::digest(rgb))}));
    }
    Ok(json!(pages))
}

fn main() -> Result<(), String> {
    let result = match env::args().nth(1).as_deref() {
        #[cfg(feature = "mupdf")]
        Some("pdf") => pdf()?,
        Some("docx") => {
            let input = fs::File::open("fixture.docx").map_err(|e| e.to_string())?;
            let mut archive = zip::ZipArchive::new(input).map_err(|e| e.to_string())?;
            let mut xml = String::new();
            archive
                .by_name("word/document.xml")
                .map_err(|e| e.to_string())?
                .take(1024 * 1024 + 1)
                .read_to_string(&mut xml)
                .map_err(|e| e.to_string())?;
            if xml.len() > 1024 * 1024 {
                return Err("large XML".into());
            }
            json!({"omml":omml::parse(&xml)?, "mtef":mtef::decode(
                &fs::read("fixture.mtef").map_err(|e| e.to_string())?)?})
        }
        _ => return Err("expected pdf or docx".into()),
    };
    println!("{result}");
    Ok(())
}
