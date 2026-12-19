//! Stdin/stdout only. Synthetic OLE fixture construction does not enter library code.
use std::io::{self, Cursor, Read, Write};
fn run() -> Result<(), Box<dyn std::error::Error>> {
    let mut b = Vec::new();
    io::stdin().take(32 * 1024 * 1024 + 1).read_to_end(&mut b)?;
    match std::env::args().nth(1).as_deref() {
        None => serde_json::to_writer(
            io::stdout().lock(),
            &mathbank_document::word::extract_docx(&b)?,
        )?,
        Some("wrap-synthetic-mtef") if b.len() <= 65536 => {
            let mut f = cfb::CompoundFile::create(Cursor::new(Vec::new()))?;
            {
                let mut out = f.create_stream("/Equation Native")?;
                let mut hdr = [0u8; 28];
                hdr[..2].copy_from_slice(&28u16.to_le_bytes());
                hdr[8..12].copy_from_slice(&(b.len() as u32).to_le_bytes());
                out.write_all(&hdr)?;
                out.write_all(&b)?;
            }
            f.flush()?;
            io::stdout().write_all(&f.into_inner().into_inner())?;
        }
        _ => return Err("unknown validation operation".into()),
    }
    Ok(())
}
fn main() {
    if let Err(e) = run() {
        eprintln!("{e}");
        std::process::exit(1)
    }
}
