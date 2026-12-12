//! Storage-independent fingerprint v3 and conservative duplicate review.
mod batch;
mod compare;
mod features;
mod fingerprint;
mod text;
pub use batch::{scan, Scan};
pub use compare::{compare, rank, Comparison, Level, Ranked};
pub use features::{simhash, text_bands};
pub use fingerprint::{fingerprint, Fingerprint, Input};
pub use text::{critical_tokens, normalize, strip_attribution};
pub const FINGERPRINT_VERSION: u8 = 3;
pub const DEFAULT_PAGE_SIZE: u32 = 20;
