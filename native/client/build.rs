use std::{
    collections::BTreeSet,
    fs,
    path::{Path, PathBuf},
};

fn audit(dir: &Path, allowed: &BTreeSet<PathBuf>) {
    assert!(dir.symlink_metadata().unwrap().is_dir());
    for entry in dir.read_dir().unwrap() {
        let path = entry.unwrap().path();
        let meta = path.symlink_metadata().unwrap();
        if meta.is_dir() {
            assert!(allowed.iter().any(|p| p.starts_with(&path)));
            audit(&path, allowed);
        } else {
            assert!(
                allowed.contains(&path) && meta.is_file(),
                "unexpected desktop resource"
            );
        }
    }
}

fn main() {
    let assets = include_str!("../ui_assets.txt")
        .lines()
        .map(|l| l.split_once('\t').unwrap().1)
        .collect::<Vec<_>>();
    println!("cargo:rerun-if-changed=../ui_assets.txt");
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
        let src = Path::new("../../static").join(asset);
        let dst = target(asset);
        println!("cargo:rerun-if-changed={}", src.display());
        assert!(src.symlink_metadata().unwrap().is_file());
        fs::create_dir_all(dst.parent().unwrap()).unwrap();
        let mut data = fs::read(src).unwrap();
        if asset == "index.html" {
            data = String::from_utf8(data).unwrap().replace("</body>",
                "<script src=\"/static/js/storage-status.js\"></script><script src=\"/static/js/native-lab.js\"></script></body>").into_bytes();
        }
        if fs::read(&dst).ok().as_ref() != Some(&data) {
            fs::write(dst, data).unwrap();
        }
    }
    tauri_build::build();
}
