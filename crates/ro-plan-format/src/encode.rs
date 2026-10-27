//! `plan.bin` encoding.
//!
//! **This module is the single place in the entire project that lays out a
//! plan.** The compiler (`ro-build`) and the cloud services both call it —
//! there is no second implementation to drift against.

use crate::layout::{
    CORE_ABI_VERSION, ENTRY_U32_COUNT, FORMAT_VERSION, HEADER_LEN, MAGIC, NS_RO,
    STATIC_HEAD_U32_COUNT,
};
use crate::types::{DynamicOverrides, Entry, Override, StaticSegment};
use sha2::{Digest, Sha256};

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
/// `seg.entry_count` must equal `entries.len()`. The two are written by
/// different code paths when a caller assembles them separately, so a
/// disagreement is a bug worth catching here rather than on the wire.
pub fn encode_static(seg: &StaticSegment, entries: &[Entry]) -> Vec<u8> {
    assert_eq!(
        seg.entry_count as usize,
        entries.len(),
        "static segment header says {} entries but {} were given",
        seg.entry_count,
        entries.len()
    );
    let mut out =
        Vec::with_capacity(STATIC_HEAD_U32_COUNT * 4 + entries.len() * ENTRY_U32_COUNT * 4);

    put_u32(&mut out, seg.entry_count);
    put_u32(&mut out, seg.consent_mode);
    put_u32(&mut out, seg.consent_timeout_ms);
    put_u32(&mut out, u32::from(seg.on_timeout_deny));
    put_u32(&mut out, u32::from(seg.on_deny));
    put_u32(&mut out, u32::from(seg.on_revoke));
    put_u32(&mut out, seg.cold_start_p95_ms);
    put_u32(&mut out, seg.init_budget_ms);
    put_u32(&mut out, seg.size_budget_kb);
    put_u32(&mut out, seg.init_timeout_ms);

    for e in entries {
        put_u32(&mut out, e.sdk_id);
        put_u32(&mut out, e.adapter_id);
        put_u32(&mut out, e.priority);
        put_u32(&mut out, e.trigger);
        put_u32(&mut out, e.requires_mask);
        put_u32(&mut out, u32::from(e.on_main_thread));
        put_u32(&mut out, e.timeout_ms);
        put_u32(&mut out, e.condition_timeout_ms);
        put_u32(&mut out, e.on_condition_timeout);
        put_u32(&mut out, e.deps_mask);
        put_u32(&mut out, u32::from(e.enabled));
    }
    out
}

/// Encode the dynamic segment.
pub fn encode_dynamic(overrides: &[Override]) -> Vec<u8> {
    let mut out = Vec::with_capacity(4 + overrides.len() * crate::layout::OVERRIDE_U32_COUNT * 4);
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

/// The SHA-256 of a static segment.
///
/// This is the value the plan header records and the value the cloud compares
/// a freshly uploaded segment against. It is a **format rule**, so it lives
/// here rather than in whichever service happens to need it - a service that
/// hashed the segment on its own would be one more place for the two sides to
/// disagree.
pub fn static_hash_of(static_bytes: &[u8]) -> [u8; 32] {
    Sha256::digest(static_bytes).into()
}

/// Derive the plan id from a static hash: `uuidv5(NS_RO, static_hash)`.
///
/// The UUID name is the **raw 32 bytes** of the hash, not its hex form
/// (`spec/plan-layout.md` §2.2). Spelling that out here is the whole point:
/// this derivation is what makes a plan id *content addressed* rather than
/// random, and a plan id that drifts from its content is a plan id that lies.
pub fn plan_id_of(static_hash: &[u8; 32]) -> [u8; 16] {
    let ns = uuid::Uuid::from_bytes(NS_RO);
    *uuid::Uuid::new_v5(&ns, static_hash).as_bytes()
}

/// The canonical string form of a plan id: lowercase, hyphenated.
///
/// The upload protocol carries `plan_id` as a string, so the byte form has to
/// be rendered somewhere. Rendering it here keeps one spelling of one id.
pub fn plan_id_string_of(static_hash: &[u8; 32]) -> String {
    uuid::Uuid::from_bytes(plan_id_of(static_hash)).to_string()
}

/// Assemble the full `plan.bin`.
pub fn assemble(seg: &StaticSegment, entries: &[Entry], overrides: &[Override]) -> EncodedPlan {
    let static_bytes = encode_static(seg, entries);
    let dynamic_bytes = encode_dynamic(overrides);

    let static_hash = static_hash_of(&static_bytes);
    let plan_id = plan_id_of(&static_hash);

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
    out.extend_from_slice(&plan_id);
    out.extend_from_slice(&static_hash);
    out.extend_from_slice(&[0u8; 20]); // reserved

    debug_assert_eq!(out.len(), HEADER_LEN);
    out.extend_from_slice(&static_bytes);
    out.extend_from_slice(&dynamic_bytes);

    EncodedPlan {
        bytes: out,
        static_hash,
        plan_id,
        static_len,
        dynamic_len,
    }
}

/// Read the header of an existing plan (for `ro-cli diff` and the cloud side).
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
        let u32at =
            |o: usize| u32::from_le_bytes([bytes[o], bytes[o + 1], bytes[o + 2], bytes[o + 3]]);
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
    ///
    /// This is the check that makes "the static segment never changes"
    /// a fact rather than a promise: the server compares the hash of what it
    /// received against the hash the publisher recorded.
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

/// Convenience re-export so callers do not have to reach into `types`.
pub type EncodedOverrides = DynamicOverrides;
