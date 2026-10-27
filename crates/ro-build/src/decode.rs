//! `plan.bin` decoding — a **re-export** of the shared format crate.
//!
//! Decoding used to live here, in the compiler, and the cloud services had
//! their own copy. It now lives in [`ro_plan_format`], so the compiler and
//! the cloud read a plan with **the same code**.
//!
//! Decoding is **strict**: any structural problem is an error, never a
//! best-effort partial read. A partially decoded plan would be worse than none
//! - it would make a corrupted artifact look fine.

pub use ro_plan_format::decode::{decode, header_len, DecodeError, DecodedPlan};
pub use ro_plan_format::types::Entry as DecodedEntry;

/// The Core ABI version this build produces.
pub const fn core_abi_version() -> u16 {
    ro_plan_format::layout::CORE_ABI_VERSION
}
