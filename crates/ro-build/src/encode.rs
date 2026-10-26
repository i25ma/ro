//! `plan.bin` encoding.
//!
//! Byte layout is frozen in `spec/plan-layout.md`. This module is the single place
//! that writes bytes - nothing else in the crate is allowed to lay out a plan.

use crate::ir::PlanIr;
use sha2::{Digest, Sha256};

pub const MAGIC: &[u8; 4] = b"ROPL";
pub const FORMAT_VERSION: u16 = 1;
pub const CORE_ABI_VERSION: u16 = 3;
pub const HEADER_LEN: usize = 96;

/// Namespace for the deterministic `plan_id` (uuidv5).
/// Frozen in `spec/plan-layout.md` - changing it changes every plan id.
pub const NS_RO: [u8; 16] = [
    0x6b, 0x61, 0x9d, 0xe0, 0x8f, 0x3a, 0x4c, 0x2b, 0x9d, 0x6e, 0x1a, 0x7f, 0x4c, 0x5d, 0x8e, 0x3a,
];

pub const ENTRY_U32_COUNT: usize = 11;
pub const OVERRIDE_U32_COUNT: usize = 6;

/// The number of leading u32 in the static segment, before the entries.
pub const STATIC_HEAD_U32_COUNT: usize = 10;

/// The Core ABI version, grouped so callers never hardcode a number.
pub struct CoreAbiVersion;

impl CoreAbiVersion {
    /// ABI v3 - `RoState` gained `skipped_mask` and `triggered_mask`.
    pub const CURRENT: u16 = 3;
}

/// The decoded shape of the static segment's leading header.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct StaticSegment {
    pub entry_count: u32,
    /// 0=att 1=cmp 2=manual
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

/// The decoded dynamic segment.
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

/// A dynamic-segment override (hot-updatable scheduling knobs).
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Override {
    pub sdk_id: u32,
    /// bit0=trigger bit1=priority bit2=enabled bit3=condition_timeout_ms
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
}

/// The encoded plan: bytes plus the values that describe them.
#[derive(Debug, Clone)]
pub struct EncodedPlan {
    pub bytes: Vec<u8>,
    pub static_hash: [u8; 32],
    pub plan_id: [u8; 16],
    pub static_len: u32,
    pub dynamic_len: u32,
}

fn put_u32(out: &mut Vec<u8>, v: u32) {
    out.extend_from_slice(&v.to_le_bytes());
}

/// Encode the static segment.
///
/// The entries must already be in topological order (see `topo::topological_sort`).
pub fn encode_static(plan: &PlanIr) -> Vec<u8> {
    let mut out = Vec::with_capacity(40 + plan.sdks.len() * ENTRY_U32_COUNT * 4);

    put_u32(&mut out, plan.sdks.len() as u32);
    put_u32(&mut out, plan.consent.mode.numeric());
    put_u32(&mut out, plan.consent.timeout_ms);
    put_u32(&mut out, u32::from(plan.consent.on_timeout_deny));
    put_u32(&mut out, u32::from(plan.consent.on_deny));
    put_u32(&mut out, u32::from(plan.consent.on_revoke));
    put_u32(&mut out, plan.budgets.cold_start_p95_ms);
    put_u32(&mut out, plan.budgets.init_budget_ms);
    put_u32(&mut out, plan.budgets.size_budget_kb);
    put_u32(&mut out, plan.budgets.init_timeout_ms);

    let resolve = |id: &str| plan.sdk_id_of(id);
    for e in &plan.sdks {
        put_u32(&mut out, e.sdk_id);
        put_u32(&mut out, e.adapter_id);
        put_u32(&mut out, e.priority);
        put_u32(&mut out, e.trigger.numeric());
        put_u32(&mut out, e.requires_mask());
        put_u32(&mut out, u32::from(e.on_main_thread));
        put_u32(&mut out, e.timeout_ms);
        put_u32(&mut out, e.condition_timeout_ms);
        put_u32(&mut out, e.on_condition_timeout.numeric());
        put_u32(&mut out, e.deps_mask(&resolve));
        put_u32(&mut out, u32::from(e.enabled));
    }
    out
}

/// Encode the dynamic segment.
pub fn encode_dynamic(overrides: &[Override]) -> Vec<u8> {
    let mut out = Vec::with_capacity(4 + overrides.len() * OVERRIDE_U32_COUNT * 4);
    put_u32(&mut out, overrides.len() as u32);
    for o in overrides {
        put_u32(&mut out, o.sdk_id);
        put_u32(&mut out, o.field_mask);
        put_u32(&mut out, o.trigger);
        put_u32(&mut out, o.priority);
        put_u32(&mut out, o.enabled);
        put_u32(&mut out, o.condition_timeout_ms);
    }
    out
}

/// Assemble the full `plan.bin`.
pub fn assemble(plan: &PlanIr, overrides: &[Override]) -> EncodedPlan {
    let static_bytes = encode_static(plan);
    let dynamic_bytes = encode_dynamic(overrides);

    let static_hash: [u8; 32] = Sha256::digest(&static_bytes).into();
    let plan_id = uuid::Uuid::new_v5(&uuid::Uuid::from_bytes(NS_RO), &static_hash);

    let static_len = static_bytes.len() as u32;
    let dynamic_len = dynamic_bytes.len() as u32;

    let mut out = Vec::with_capacity(HEADER_LEN + static_bytes.len() + dynamic_bytes.len());
    out.extend_from_slice(MAGIC);
    out.extend_from_slice(&FORMAT_VERSION.to_le_bytes());
    out.extend_from_slice(&CORE_ABI_VERSION.to_le_bytes());
    out.extend_from_slice(&0u32.to_le_bytes()); // flags
    out.extend_from_slice(&(HEADER_LEN as u32).to_le_bytes()); // static_offset
    out.extend_from_slice(&static_len.to_le_bytes());
    out.extend_from_slice(&((HEADER_LEN as u32) + static_len).to_le_bytes()); // dynamic_offset
    out.extend_from_slice(&dynamic_len.to_le_bytes());
    out.extend_from_slice(plan_id.as_bytes());
    out.extend_from_slice(&static_hash);
    out.extend_from_slice(&[0u8; 20]); // reserved

    debug_assert_eq!(out.len(), HEADER_LEN);
    out.extend_from_slice(&static_bytes);
    out.extend_from_slice(&dynamic_bytes);

    EncodedPlan {
        bytes: out,
        static_hash,
        plan_id: *plan_id.as_bytes(),
        static_len,
        dynamic_len,
    }
}

/// Read the header of an existing plan (for `ro-cli diff`).
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct PlanHeader {
    pub format_version: u16,
    pub core_abi_version: u16,
    pub flags: u32,
    pub static_offset: u32,
    pub static_len: u32,
    pub dynamic_offset: u32,
    pub dynamic_len: u32,
    pub plan_id: [u8; 16],
    pub static_hash: [u8; 32],
}

impl PlanHeader {
    pub fn parse(bytes: &[u8]) -> Result<PlanHeader, String> {
        if bytes.len() < HEADER_LEN {
            return Err("file is shorter than the 96-byte header".to_string());
        }
        if &bytes[0..4] != MAGIC {
            return Err("bad magic (expected \"ROPL\")".to_string());
        }
        let u16at = |o: usize| u16::from_le_bytes([bytes[o], bytes[o + 1]]);
        let u32at = |o: usize| u32::from_le_bytes([bytes[o], bytes[o + 1], bytes[o + 2], bytes[o + 3]]);
        let mut plan_id = [0u8; 16];
        plan_id.copy_from_slice(&bytes[28..44]);
        let mut static_hash = [0u8; 32];
        static_hash.copy_from_slice(&bytes[44..76]);
        Ok(PlanHeader {
            format_version: u16at(4),
            core_abi_version: u16at(6),
            flags: u32at(8),
            static_offset: u32at(12),
            static_len: u32at(16),
            dynamic_offset: u32at(20),
            dynamic_len: u32at(24),
            plan_id,
            static_hash,
        })
    }

    /// Verify that the static segment matches the hash recorded in the header.
    pub fn verify_static_hash(&self, bytes: &[u8]) -> Result<(), String> {
        let start = self.static_offset as usize;
        let end = start + self.static_len as usize;
        if end > bytes.len() {
            return Err("static segment extends past the end of the file".to_string());
        }
        let actual: [u8; 32] = Sha256::digest(&bytes[start..end]).into();
        if actual != self.static_hash {
            return Err("static_hash does not match the static segment".to_string());
        }
        Ok(())
    }
}
