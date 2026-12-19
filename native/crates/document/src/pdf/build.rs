use std::{env, path::PathBuf};
fn main() {
    println!("cargo:rerun-if-changed=src/pdf/bridge.c");
    println!("cargo:rerun-if-env-changed=MATHBANK_MUPDF_SDK");
    if env::var_os("CARGO_FEATURE_MUPDF").is_none() {
        return;
    }
    let sdk = PathBuf::from(
        env::var_os("MATHBANK_MUPDF_SDK")
            .expect("feature mupdf requires MATHBANK_MUPDF_SDK with include/ and lib/"),
    );
    cc::Build::new()
        .file("src/pdf/bridge.c")
        .include(sdk.join("include"))
        .std("c11")
        .compile("mathbank_pdf");
    println!(
        "cargo:rustc-link-search=native={}",
        sdk.join("lib").display()
    );
    let lib = if env::var("CARGO_CFG_TARGET_OS").as_deref() == Ok("windows") {
        "mupdfcpp64"
    } else {
        "mupdf"
    };
    println!("cargo:rustc-link-lib=dylib={lib}");
}
