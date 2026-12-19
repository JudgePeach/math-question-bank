//! Opt-in, server-owned PDF evidence. Local inspection has zero model calls. Optional approved visual stages use a caller-supplied server transport.
pub const AVAILABLE: bool = cfg!(feature = "mupdf");
#[cfg(feature = "mupdf")]
mod engine;
#[cfg(feature = "mupdf")]
mod evidence;
#[cfg(feature = "mupdf")]
mod ffi;
#[cfg(feature = "mupdf")]
pub use engine::dispatch;

#[cfg(not(feature = "mupdf"))]
pub fn dispatch(_: &serde_json::Value, _: &std::path::Path) -> Result<serde_json::Value, String> {
    Err("MUPDF_UNAVAILABLE: native PDF support is not enabled in this build".into())
}

#[cfg(feature = "mupdf")]
mod review;
#[cfg(feature = "mupdf")]
pub use review::{review_status, review_with};
#[cfg(not(feature = "mupdf"))]
pub fn review_with(
    _: &serde_json::Value,
    _: &std::path::Path,
    _: &str,
    _: impl FnOnce(&serde_json::Value) -> Result<String, String>,
) -> Result<serde_json::Value, String> {
    Err("MUPDF_UNAVAILABLE: native PDF support is not enabled in this build".into())
}

#[cfg(not(feature = "mupdf"))]
pub fn review_status(
    _: &serde_json::Value,
    _: &std::path::Path,
    _: &str,
) -> Result<serde_json::Value, String> {
    Err("MUPDF_UNAVAILABLE: native PDF support is not enabled in this build".into())
}
