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

/// The largest value a millisecond field may hold.
///
/// The physical field is a `u32`, but the Core ABI carries these fields as
/// **signed** 32-bit values on some platforms: above 2^31-1 the very same
/// bytes read as a negative number there and as a positive one elsewhere -
/// one plan, two numbers. A plan outside the range is rejected, never clamped
/// and never silently defaulted (`spec/plan-layout.md` §3.3.1).
///
/// ⚠️ **This is the single definition.** The builder (`ro-build`) refuses to
///    write a value above it, the decoder below refuses to read one, and the
///    service side (which depends on this crate) gates its override values on
///    it. Three copies of this number would be three chances to disagree.
pub const MS_MAX: u32 = 2_147_483_647;

/// The largest value a `priority` may hold.
///
/// The source of truth is `spec/orchestrator.schema.json` -
/// `sdks[].properties.priority.maximum`. `spec/plan-layout.md` §3.3.2.
///
/// ⚠️ **This is the single definition** (same reason as [`MS_MAX`]).
pub const PRIORITY_MAX: u32 = 999;

/// The largest value a `trigger` may hold
/// (0 = consent, 1 = firstFrame, 2 = idle, 3 = manual).
///
/// The number of distinct triggers is `TRIGGER_MAX + 1` - it is the count of
/// the `trigger` enum in `spec/orchestrator.schema.json`.
/// `spec/plan-layout.md` §3.2.
///
/// ⚠️ **This is the single definition** (same reason as [`MS_MAX`]).
pub const TRIGGER_MAX: u32 = 3;

/// The largest value a `deps_mask` may hold.
///
/// Same disease as [`MS_MAX`], on a field that is worse: the physical field is
/// a `u32`, but the Core ABI carries it as a **signed** 32-bit value on some
/// platforms (Kotlin's `RoSdkEntry.depsMask` is an `Int`) - above 2^31-1 the
/// very same bytes read as a negative number there and as a positive one
/// elsewhere. It also lands on the **dependency check** of the Core:
/// `deps.toLong()` sign-extends that negative number, the dependency can
/// never be satisfied, and **that SDK never initialises at all**.
///
/// 2^31-1 therefore means **bit31 must be 0**. The price: `sdk_id 31` can no
/// longer be depended on (harmless today - the enum only registers 0-10; it
/// has to be reopened when `max_sdk_id` grows to 31).
/// `spec/plan-layout.md` §3.3.6.
///
/// ⚠️ **This is the single definition** (same reason as [`MS_MAX`]).
pub const DEPS_MASK_MAX: u32 = 2_147_483_647;
