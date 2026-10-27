//! The byte-level shapes of a plan.
//!
//! These are **not** the compiler's IR. The IR (`ro_build::PlanIr`) is a
//! resolved, validated, human-meaningful view; these are the exact fields that
//! go on the wire. The mapping between them lives in `ro-build`.
//!
//! Keeping them separate is what lets this crate stay dependency-free: the
//! cloud side needs to read a plan, not to compile one.

/// The 10 leading `u32` of the static segment.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct StaticSegment {
    /// How many entries follow. `encode_static` refuses to write a segment
    /// whose `entries` length disagrees with this number — a mismatch means
    /// the caller built the two halves separately and one of them is wrong.
    pub entry_count: u32,
    /// 0 = att, 1 = cmp, 2 = manual.
    pub consent_mode: u32,
    pub consent_timeout_ms: u32,
    pub on_timeout_deny: bool,
    pub on_deny: bool,
    pub on_revoke: bool,
    pub cold_start_p95_ms: u32,
    pub init_budget_ms: u32,
    pub size_budget_kb: u32,
    pub init_timeout_ms: u32,
}

/// One SDK's static entry: the 11 physical `u32`.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Entry {
    pub sdk_id: u32,
    pub adapter_id: u32,
    pub priority: u32,
    /// 0 = consent, 1 = firstFrame, 2 = idle, 3 = manual.
    pub trigger: u32,
    /// bit0 = requires consent, bit1 = requires login.
    pub requires_mask: u32,
    pub on_main_thread: bool,
    pub timeout_ms: u32,
    pub condition_timeout_ms: u32,
    /// 0 = skip, 1 = init_anyway.
    pub on_condition_timeout: u32,
    /// bit N = depends on sdk_id N.
    pub deps_mask: u32,
    pub enabled: bool,
}

/// A dynamic-segment override: the hot-updatable scheduling knobs.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Override {
    pub sdk_id: u32,
    /// Which knobs this override carries. See the `FIELD_*` constants.
    pub field_mask: u32,
    pub trigger: u32,
    pub priority: u32,
    pub enabled: u32,
    pub condition_timeout_ms: u32,
}

impl Override {
    pub const FIELD_TRIGGER: u32 = 1 << 0;
    pub const FIELD_PRIORITY: u32 = 1 << 1;
    pub const FIELD_ENABLED: u32 = 1 << 2;
    pub const FIELD_CONDITION_TIMEOUT: u32 = 1 << 3;

    /// The **only** knobs a dynamic override may touch.
    ///
    /// The cloud may change scheduling, never attribution. A mask bit outside
    /// this set means the override is trying to rewrite a static field -
    /// `sdk_id` / `adapter_id` / `requires_mask` / `deps_mask`, or the consent
    /// and budget knobs. The device refuses such an override
    /// (`spec/plan-layout.md` §4.3); the server refuses it first, and leaves
    /// an audit trail, because the server is the side that can see who sent it.
    pub const ALLOWED_FIELD_MASK: u32 = Self::FIELD_TRIGGER
        | Self::FIELD_PRIORITY
        | Self::FIELD_ENABLED
        | Self::FIELD_CONDITION_TIMEOUT;
}

/// The set of dynamic overrides.
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct DynamicOverrides(pub Vec<Override>);

impl DynamicOverrides {
    pub fn len(&self) -> usize {
        self.0.len()
    }

    pub fn is_empty(&self) -> bool {
        self.0.is_empty()
    }

    pub fn iter(&self) -> std::slice::Iter<'_, Override> {
        self.0.iter()
    }
}
