//! `plan.bin` encoding — the **adapter** between the compiler's IR and bytes.
//!
//! The byte layout itself lives in [`ro_plan_format`], which is the single
//! implementation shared with the cloud services. This module only maps
//! [`PlanIr`] onto the byte-level structures; it does not lay out a plan.
//!
//! Before the format crate existed, this file *was* the layout, and the cloud
//! side had its own copy in another language. Two copies of one binary format
//! drift — see the crate docs for the mutation that proved it.

use crate::ir::PlanIr;
use ro_plan_format as fmt;

pub use ro_plan_format::encode::{EncodedPlan, PlanHeader};
pub use ro_plan_format::types::{DynamicOverrides, Override, StaticSegment};

pub const MAGIC: &[u8; 4] = fmt::layout::MAGIC;
pub const FORMAT_VERSION: u16 = fmt::layout::FORMAT_VERSION;
pub const CORE_ABI_VERSION: u16 = fmt::layout::CORE_ABI_VERSION;
pub const HEADER_LEN: usize = fmt::layout::HEADER_LEN;
pub const NS_RO: [u8; 16] = fmt::layout::NS_RO;
pub const ENTRY_U32_COUNT: usize = fmt::layout::ENTRY_U32_COUNT;
pub const OVERRIDE_U32_COUNT: usize = fmt::layout::OVERRIDE_U32_COUNT;
pub const STATIC_HEAD_U32_COUNT: usize = fmt::layout::STATIC_HEAD_U32_COUNT;

/// The Core ABI version, grouped so callers never hardcode a number.
pub struct CoreAbiVersion;

impl CoreAbiVersion {
    /// ABI v3 - `RoState` gained `skipped_mask` and `triggered_mask`.
    pub const CURRENT: u16 = fmt::layout::CORE_ABI_VERSION;
}

/// Map the IR's consent + budget section onto the static segment header.
fn static_segment_of(plan: &PlanIr) -> StaticSegment {
    StaticSegment {
        entry_count: plan.sdks.len() as u32,
        consent_mode: plan.consent.mode.numeric(),
        consent_timeout_ms: plan.consent.timeout_ms,
        on_timeout_deny: plan.consent.on_timeout_deny,
        on_deny: plan.consent.on_deny,
        on_revoke: plan.consent.on_revoke,
        cold_start_p95_ms: plan.budgets.cold_start_p95_ms,
        init_budget_ms: plan.budgets.init_budget_ms,
        size_budget_kb: plan.budgets.size_budget_kb,
        init_timeout_ms: plan.budgets.init_timeout_ms,
    }
}

/// Map the IR's SDK list onto the byte-level entries.
fn entries_of(plan: &PlanIr) -> Vec<fmt::Entry> {
    let resolve = |id: &str| plan.sdk_id_of(id);
    plan.sdks
        .iter()
        .map(|e| fmt::Entry {
            sdk_id: e.sdk_id,
            adapter_id: e.adapter_id,
            priority: e.priority,
            trigger: e.trigger.numeric(),
            requires_mask: e.requires_mask(),
            on_main_thread: e.on_main_thread,
            timeout_ms: e.timeout_ms,
            condition_timeout_ms: e.condition_timeout_ms,
            on_condition_timeout: e.on_condition_timeout.numeric(),
            deps_mask: e.deps_mask(&resolve),
            enabled: e.enabled,
        })
        .collect()
}

/// Encode the static segment.
pub fn encode_static(plan: &PlanIr) -> Vec<u8> {
    fmt::encode_static(&static_segment_of(plan), &entries_of(plan))
}

/// Encode the dynamic segment.
pub fn encode_dynamic(overrides: &[Override]) -> Vec<u8> {
    fmt::encode_dynamic(overrides)
}

/// Assemble the full `plan.bin`.
pub fn assemble(plan: &PlanIr, overrides: &[Override]) -> EncodedPlan {
    fmt::assemble(&static_segment_of(plan), &entries_of(plan), overrides)
}
