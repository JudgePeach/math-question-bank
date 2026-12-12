fn main() {
    println!("cargo:rerun-if-changed=pages.c");
    println!("cargo:rerun-if-env-changed=MATHBANK_MUPDF_SDK");
    if std::env::var_os("CARGO_FEATURE_MUPDF").is_some() {
        let root = std::path::PathBuf::from(
            std::env::var_os("MATHBANK_MUPDF_SDK").expect("provide the MuPDF SDK root"),
        );
        cc::Build::new()
            .file("pages.c")
            .include(root.join("include"))
            .compile("pages");
        println!(
            "cargo:rustc-link-search=native={}",
            root.join("lib").display()
        );
        let library = if std::env::var("CARGO_CFG_TARGET_OS").unwrap() == "windows" {
            "mupdfcpp64"
        } else {
            "mupdf"
        };
        println!("cargo:rustc-link-lib=dylib={library}");
    }
}
