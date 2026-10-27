//! Frozen constants of the `plan.bin` layout.
//!
//! Every number here is part of the public byte contract. See
//! `spec/plan-layout.md` §2–§4.

/// The four magic bytes at the start of every plan.
pub const MAGIC: &[u8; 4] = b"ROPL";

/// The physical format version of `plan.bin`.
///
/// Bumped only when the **bytes** change in a way older readers cannot
/// survive. The logical contract version is [`CORE_ABI_VERSION`].
pub const FORMAT_VERSION: u16 = 1;

/// The Core ABI version, grouped so callers never hardcode a number.
///
/// ABI v3 - `RoState` gained `skipped_mask` and `triggered_mask`.
pub const CORE_ABI_VERSION: u16 = 3;

/// Size of the fixed header in bytes (magic + versions + offsets + ids + hash).
pub const HEADER_LEN: usize = 96;

/// The number of `u32` in one static-segment entry.
pub const ENTRY_U32_COUNT: usize = 11;

/// The number of `u32` in one dynamic-segment override.
pub const OVERRIDE_U32_COUNT: usize = 6;

/// The number of leading `u32` in the static segment, before the entries.
pub const STATIC_HEAD_U32_COUNT: usize = 10;

/// Namespace for the deterministic `plan_id` (uuidv5).
///
/// Frozen in `spec/plan-layout.md` §2.2 - changing it changes every plan id.
pub const NS_RO: [u8; 16] = [
    0x6b, 0x61, 0x9d, 0xe0, 0x8f, 0x3a, 0x4c, 0x2b, 0x9d, 0x6e, 0x1a, 0x7f, 0x4c, 0x5d, 0x8e, 0x3a,
];

/// The maximum number of SDKs a plan may contain (`sdk_id` lives in `[0, 31]`).
pub const MAX_STATIC_ENTRIES: usize = 32;
