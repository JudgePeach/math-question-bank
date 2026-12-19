use std::{
    collections::BTreeSet,
    fs,
    path::{Path, PathBuf},
};

fn audit(dir: &Path, allowed: &BTreeSet<PathBuf>) {
    assert!(dir.symlink_metadata().unwrap().is_dir());
    for entry in dir.read_dir().unwrap() {
        let path = entry.unwrap().path();
        if path.symlink_metadata().unwrap().is_dir() {
            assert!(allowed.iter().any(|p| p.starts_with(&path)));
            audit(&path, allowed);
        } else {
            assert!(
                allowed.contains(&path) && path.symlink_metadata().unwrap().is_file(),
                "unexpected desktop resource"
            );
        }
    }
}

fn main() {
    let mut assets = vec![
        "index.html",
        "css/app.css",
        "favicon.png",
        "favicon.ico",
        "favicon.svg",
        "apple-touch-icon.png",
        "lib/dompurify/purify.min.js",
        "lib/font-awesome/css/all.min.css",
        "lib/katex/contrib/auto-render.min.js",
        "lib/katex/katex.min.css",
        "lib/katex/katex.min.js",
        "lib/marked/marked.min.js",
        "lib/tailwind/tailwind.min.js",
        "lib/fonts/inter-latin.woff2",
        "lib/fonts/outfit-latin.woff2",
    ]
    .into_iter()
    .map(str::to_owned)
    .collect::<Vec<_>>();
    for script in [
        "api",
        "client",
        "native-lab",
        "dashboard",
        "document-import-queue",
        "document-import-session",
        "editor",
        "import",
        "ocr",
        "paper",
        "qa-data",
        "qa",
        "storage-status",
        "workspace",
    ] {
        assets.push(format!("js/{script}.js"));
    }
    for name in [
        "fa-brands-400",
        "fa-regular-400",
        "fa-solid-900",
        "fa-v4compatibility",
    ] {
        assets.push(format!("lib/font-awesome/webfonts/{name}.woff2"));
    }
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
        assets.push(format!("lib/katex/fonts/KaTeX_{name}.woff2"));
    }
    let dist = Path::new("web-dist");
    let target = |name: &str| {
        if name == "index.html" {
            dist.join(name)
        } else {
            dist.join("static").join(name)
        }
    };
    let allowed = assets.iter().map(|s| target(s)).collect();
    fs::create_dir_all(dist).unwrap();
    audit(dist, &allowed);
    for asset in assets {
        let src = Path::new("../../static").join(&asset);
        let dst = target(&asset);
        println!("cargo:rerun-if-changed={}", src.display());
        assert!(src.symlink_metadata().unwrap().is_file());
        fs::create_dir_all(dst.parent().unwrap()).unwrap();
        let mut data = fs::read(src).unwrap();
        if asset == "index.html" {
            data = String::from_utf8(data)
                .unwrap()
                .replace(
                    "</body>",
                    "<script src=\"/static/js/storage-status.js\"></script><script src=\"/static/js/native-lab.js\"></script></body>",
                )
                .into_bytes();
        }
        if fs::read(&dst).ok().as_ref() != Some(&data) {
            fs::write(dst, data).unwrap();
        }
    }
    tauri_build::build();
}
