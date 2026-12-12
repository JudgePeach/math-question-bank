use std::{collections::BTreeSet, fs, path::Path};

fn main() {
    let katex = Path::new("../../static/lib/katex");
    let output = Path::new("web-dist");
    let mut assets = vec![
        (
            Path::new("probe/index.html").to_owned(),
            "index.html".to_owned(),
        ),
        (
            Path::new("probe/probe.js").to_owned(),
            "probe.js".to_owned(),
        ),
        (katex.join("katex.min.js"), "katex.min.js".to_owned()),
        (katex.join("katex.min.css"), "katex.min.css".to_owned()),
    ];
    for name in [
        "AMS-Regular",
        "Caligraphic-Bold",
        "Caligraphic-Regular",
        "Fraktur-Bold",
        "Fraktur-Regular",
        "Main-Bold",
        "Main-BoldItalic",
        "Main-Italic",
        "Main-Regular",
        "Math-BoldItalic",
        "Math-Italic",
        "SansSerif-Bold",
        "SansSerif-Italic",
        "SansSerif-Regular",
        "Script-Regular",
        "Size1-Regular",
        "Size2-Regular",
        "Size3-Regular",
        "Size4-Regular",
        "Typewriter-Regular",
    ] {
        let font = format!("fonts/KaTeX_{name}.woff2");
        assets.push((katex.join(&font), font));
    }
    for dir in [output.to_owned(), output.join("fonts")] {
        fs::create_dir_all(&dir).unwrap();
        assert!(dir.symlink_metadata().unwrap().is_dir());
    }
    let allowed: BTreeSet<_> = assets.iter().map(|(_, dst)| output.join(dst)).collect();
    for dir in [output.to_owned(), output.join("fonts")] {
        for entry in dir.read_dir().unwrap() {
            let path = entry.unwrap().path();
            if path != output.join("fonts") {
                assert!(
                    allowed.contains(&path) && path.symlink_metadata().unwrap().is_file(),
                    "unexpected render probe asset"
                );
            }
        }
    }
    for (src, name) in assets {
        println!("cargo:rerun-if-changed={}", src.display());
        assert!(src.symlink_metadata().unwrap().is_file());
        let dst = output.join(name);
        let data = fs::read(src).unwrap();
        if fs::read(&dst).ok().as_ref() != Some(&data) {
            fs::write(dst, data).unwrap();
        }
    }
    tauri_build::build();
}
