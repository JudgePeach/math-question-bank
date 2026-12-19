use std::{fs, path::PathBuf};

fn main() {
    let root =
        PathBuf::from(std::env::var_os("CARGO_MANIFEST_DIR").unwrap()).join("../../../static");
    let manifest = PathBuf::from(std::env::var_os("OUT_DIR").unwrap()).join("web_assets.rs");
    let mut output = String::from("&[\n");
    let assets = include_str!("../../ui_assets.txt");
    println!("cargo:rerun-if-changed=../../ui_assets.txt");
    for entry in assets.lines() {
        let (content_type, path) = entry.split_once('\t').unwrap();
        let source = root.join(path);
        assert!(source.symlink_metadata().unwrap().is_file());
        println!("cargo:rerun-if-changed={}", source.display());
        output.push_str(&format!(
            "({path:?},{content_type:?},include_bytes!({:?})),\n",
            source.to_str().unwrap()
        ));
    }
    output.push(']');
    fs::write(manifest, output).unwrap();
}
