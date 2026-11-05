//! # ro-plan-format
//!
//! The **byte format** of `plan.bin`, and the single place where it is written
//! or read.
//!
//! ## Why this crate exists
//!
//! `plan.bin` has two very different consumers:
//!
//! * the **compiler** side (`ro-build`) *writes* it;
//! * the **cloud dispatch** side *reads* it, to enforce "the dynamic segment may
//!   only touch four knobs and the static segment must never change".
//!
//! Those two consumers live in **two different git repositories** (one public,
//! one proprietary) and, before this crate existed, in **two different
//! languages** (Rust and Go). Two implementations of one binary format is a
//! standing invitation to drift: each side can be self-consistent and still
//! disagree with the other.
//!
//! That is not hypothetical. Swapping two `u32` fields in the encoder left the
//! Rust golden test red but left **every test on the other side green**,
//! because that side was testing its decoder against bytes it had built
//! itself.
//!
//! A crate cannot be "partially shared" - a dependency is a dependency. So this
//! crate makes the format **one implementation** that both sides compile in.
//! The service side depends on this crate; it does not re-implement it.
//!
//! ## The rules this crate holds
//!
//! * **One encoder.** `encode_static` / `encode_dynamic` / `assemble` are the
//!   only functions in the whole project that lay out a plan.
//! * **One decoder.** `decode` is strict: a structural problem is an error,
//!   never a best-effort partial read. A partially decoded plan would make a
//!   corrupted artifact look fine.
//! * **One identity rule.** `static_hash_of` / `plan_id_of` decide what a
//!   plan is called. A plan id that drifts from its content is a plan id that
//!   lies, so the derivation lives here rather than in each service.
//! * **Whole plan or bare segment, same code.** The cloud receives the two
//!   segments without the 96-byte header (`spec/upload-protocol.md` §3.2), so
//!   `decode_static_segment` / `decode_dynamic_segment` are part of the crate
//!   too. The service must not grow its own byte parser.
//! * **No IR here.** This crate knows about bytes, not about YAML. Turning a
//!   `PlanIr` into these structures is `ro-build`'s job, and it is the only
//!   direction of travel - otherwise the format crate would grow a dependency
//!   on the compiler, and the cloud side would inherit it.
//!
//! The layout is frozen in `spec/plan-layout.md`. Changing a byte here changes
//! every plan id, so the golden vectors in `golden/build/` are the arbiter.

pub mod decode;
pub mod encode;
pub mod layout;
pub mod types;

pub use decode::{decode, decode_dynamic_segment, decode_static_segment, DecodeError, DecodedPlan};
pub use encode::{
    assemble, encode_dynamic, encode_static, plan_id_of, plan_id_string_of, static_hash_of,
    EncodedPlan, PlanHeader,
};
pub use layout::{
    CORE_ABI_VERSION, DEPS_MASK_MAX, ENTRY_U32_COUNT, FORMAT_VERSION, HEADER_LEN, MAGIC,
    MAX_STATIC_ENTRIES, MS_MAX, NS_RO, OVERRIDE_U32_COUNT, PRIORITY_MAX, STATIC_HEAD_U32_COUNT,
    TRIGGER_MAX,
};
pub use types::{DynamicOverrides, Entry, Override, StaticSegment};
