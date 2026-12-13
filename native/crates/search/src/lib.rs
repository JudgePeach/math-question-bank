//! Storage-independent fingerprint v3 and conservative duplicate review.
mod batch;
pub mod catalog;
mod compare;
pub mod details;
mod features;
mod fingerprint;
pub mod reader;
mod text;
pub mod web;
pub use batch::{scan, Scan};
pub use compare::{compare, rank, Comparison, Level, Ranked};
pub use features::{simhash, text_bands};
pub use fingerprint::{fingerprint, Fingerprint, Input};
pub use text::{critical_tokens, normalize, strip_attribution};
pub const FINGERPRINT_VERSION: u8 = 3;
pub const DEFAULT_PAGE_SIZE: u32 = 20;
