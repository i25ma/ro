//! `plan.bin` decoding.
//!
//! The encoder lives in [`crate::encode`]; this is its inverse.
//!
//! Decoding is **strict**: any structural problem is an error, never a
//! best-effort partial read. A partially decoded plan would be worse than none
//! - it would make a corrupted artifact look fine.
//!
//! The same holds for the **value ranges**: a field outside its documented
//! range is rejected, never clamped and never silently defaulted
//! (`spec/plan-layout.md` §3.3). A plan that only some platforms can read
//! correctly is a plan that fails on exactly the devices it was meant to fix.
//!
//! Only the **static** segment is range-checked here. The dynamic segment's
//! override values are checked by the service side, which gates them by
//! `field_mask` (`spec/plan-layout.md` §3.3.3) - checking them twice, with a
//! different gate, would be a second opinion nobody asked for.
//!
//! The cloud dispatch service uses this to enforce "the static segment never
//! changes" and "the dynamic segment may only touch four knobs". Because it is
//! the *same* implementation the compiler used, those checks cannot be fooled
//! by a layout change on one side only.

use crate::encode::PlanHeader;
use crate::layout::{
    DEPS_MASK_MAX, ENTRY_U32_COUNT, HEADER_LEN, MAX_STATIC_ENTRIES, MS_MAX, OVERRIDE_U32_COUNT,
    PRIORITY_MAX, STATIC_HEAD_U32_COUNT, TRIGGER_MAX,
};
use crate::types::{DynamicOverrides, Entry, Override, StaticSegment};

/// The whole decoded plan.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct DecodedPlan {
    pub header: PlanHeader,
    pub static_segment: StaticSegment,
    pub entries: Vec<Entry>,
    pub dynamic: DynamicOverrides,
}

/// Errors from decoding.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum DecodeError {
    /// The file is shorter than the header.
    Truncated { need: usize, got: usize },
    /// The header says the segments start somewhere that does not fit.
    BadLayout(String),
    /// A field holds a value outside its documented range.
    BadValue { field: &'static str, value: u32 },
}

impl std::fmt::Display for DecodeError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            DecodeError::Truncated { need, got } => {
                write!(f, "plan is truncated: need {need} bytes, got {got}")
            }
            DecodeError::BadLayout(m) => write!(f, "invalid plan layout: {m}"),
            DecodeError::BadValue { field, value } => {
                write!(f, "field `{field}` holds out-of-range value {value}")
            }
        }
    }
}

impl std::error::Error for DecodeError {}

fn u32_at(b: &[u8], off: usize) -> u32 {
    u32::from_le_bytes([b[off], b[off + 1], b[off + 2], b[off + 3]])
}

/// Decode a whole `plan.bin`.
pub fn decode(bytes: &[u8]) -> Result<DecodedPlan, DecodeError> {
    let header = PlanHeader::parse(bytes).map_err(DecodeError::BadLayout)?;
    header
        .verify_static_hash(bytes)
        .map_err(DecodeError::BadLayout)?;

    let static_start = header.static_offset as usize;
    let static_end = static_start
        .checked_add(header.static_len as usize)
        .ok_or_else(|| DecodeError::BadLayout("static length overflows".into()))?;
    if static_end > bytes.len() {
        return Err(DecodeError::Truncated {
            need: static_end,
            got: bytes.len(),
        });
    }
    let static_bytes = &bytes[static_start..static_end];

    let dynamic_start = header.dynamic_offset as usize;
    let dynamic_end = dynamic_start
        .checked_add(header.dynamic_len as usize)
        .ok_or_else(|| DecodeError::BadLayout("dynamic length overflows".into()))?;
    if dynamic_end > bytes.len() {
        return Err(DecodeError::Truncated {
            need: dynamic_end,
            got: bytes.len(),
        });
    }
    let dynamic_bytes = &bytes[dynamic_start..dynamic_end];

    let static_segment = decode_static(static_bytes)?;
    let entries = decode_entries(static_bytes, static_segment.entry_count)?;
    let dynamic = decode_dynamic(dynamic_bytes)?;

    Ok(DecodedPlan {
        header,
        static_segment,
        entries,
        dynamic,
    })
}

/// Decode a standalone **static segment** - the bytes a client uploads as
/// `segments.static_base64`, with no 96-byte header in front of it.
///
/// The cloud side receives the two segments *separately* (`spec/upload-protocol.md`
/// §3.2), so it cannot call [`decode`], which expects a whole plan. Giving the
/// service its own byte parser would recreate the very second implementation
/// this crate exists to kill, so the segment decoders live here too.
///
/// The returned entries are the same [`Entry`] values the compiler encodes -
/// there is no separate "service view" of an entry.
pub fn decode_static_segment(bytes: &[u8]) -> Result<(StaticSegment, Vec<Entry>), DecodeError> {
    let segment = decode_static(bytes)?;
    let entries = decode_entries(bytes, segment.entry_count)?;
    Ok((segment, entries))
}

/// Decode a standalone **dynamic segment** - the bytes a client uploads as
/// `segments.dynamic_base64`.
///
/// An empty segment is legal and means "no overrides" (`spec/plan-layout.md`
/// §2.1, rule 4).
pub fn decode_dynamic_segment(bytes: &[u8]) -> Result<DynamicOverrides, DecodeError> {
    decode_dynamic(bytes)
}

/// The 10 leading u32 of the static segment.
fn decode_static(b: &[u8]) -> Result<StaticSegment, DecodeError> {
    if b.len() < STATIC_HEAD_U32_COUNT * 4 {
        return Err(DecodeError::Truncated {
            need: STATIC_HEAD_U32_COUNT * 4,
            got: b.len(),
        });
    }
    let mut o = 0usize;
    let mut next = || {
        let v = u32_at(b, o);
        o += 4;
        v
    };
    let entry_count = next();
    let consent_mode = next();
    let consent_timeout_ms = next();
    let on_timeout_deny = next();
    let on_deny = next();
    let on_revoke = next();
    let cold_start_p95_ms = next();
    let init_budget_ms = next();
    let size_budget_kb = next();
    let init_timeout_ms = next();

    if consent_mode > 2 {
        return Err(DecodeError::BadValue {
            field: "consent_mode",
            value: consent_mode,
        });
    }
    if entry_count > MAX_STATIC_ENTRIES as u32 {
        return Err(DecodeError::BadValue {
            field: "entry_count",
            value: entry_count,
        });
    }
    // Static head slot 2 - `consent_timeout_ms` (`spec/plan-layout.md` §3.3.1).
    if consent_timeout_ms > MS_MAX {
        return Err(DecodeError::BadValue {
            field: "consent_timeout_ms",
            value: consent_timeout_ms,
        });
    }
    // Static head slot 7 - `budget_init_ms` (`spec/plan-layout.md` §3.3.1).
    if init_budget_ms > MS_MAX {
        return Err(DecodeError::BadValue {
            field: "budget_init_ms",
            value: init_budget_ms,
        });
    }
    // The other three slots of the head (`budget_cold_start_p95_ms`,
    // `budget_size_kb`, `budget_init_timeout_ms`) do not enter the Core ABI,
    // so nobody consumes them and they carry no range
    // (`spec/plan-layout.md` §3.3.4).

    Ok(StaticSegment {
        entry_count,
        consent_mode,
        consent_timeout_ms,
        on_timeout_deny: on_timeout_deny != 0,
        on_deny: on_deny != 0,
        on_revoke: on_revoke != 0,
        cold_start_p95_ms,
        init_budget_ms,
        size_budget_kb,
        init_timeout_ms,
    })
}

/// The entries, each 11 u32.
fn decode_entries(b: &[u8], count: u32) -> Result<Vec<Entry>, DecodeError> {
    let base = STATIC_HEAD_U32_COUNT * 4;
    let need = base + count as usize * ENTRY_U32_COUNT * 4;
    if b.len() < need {
        return Err(DecodeError::Truncated { need, got: b.len() });
    }
    // Trailing bytes are an error, not padding.
    //
    // The header's `static_hash` covers the whole static segment, so extra
    // bytes hash cleanly and slip past a "does the hash match" check. A server
    // that validates 200 bytes and ships 240 would be validating something the
    // device never sees - the device would parse a different artifact than the
    // one that was checked. Exact length is the only shape both sides agree on.
    if b.len() > need {
        return Err(DecodeError::BadLayout(format!(
            "static segment carries {} trailing bytes after {need} bytes of entries",
            b.len() - need
        )));
    }
    let mut out = Vec::with_capacity(count as usize);
    for i in 0..count as usize {
        let o = base + i * ENTRY_U32_COUNT * 4;
        let sdk_id = u32_at(b, o);
        let adapter_id = u32_at(b, o + 4);
        let priority = u32_at(b, o + 8);
        let trigger = u32_at(b, o + 12);
        let requires_mask = u32_at(b, o + 16);
        let on_main_thread = u32_at(b, o + 20);
        let timeout_ms = u32_at(b, o + 24);
        let condition_timeout_ms = u32_at(b, o + 28);
        let on_condition_timeout = u32_at(b, o + 32);
        let deps_mask = u32_at(b, o + 36);
        let enabled = u32_at(b, o + 40);

        if sdk_id > 31 {
            return Err(DecodeError::BadValue {
                field: "sdk_id",
                value: sdk_id,
            });
        }
        if trigger > TRIGGER_MAX {
            return Err(DecodeError::BadValue {
                field: "trigger",
                value: trigger,
            });
        }
        if on_condition_timeout > 1 {
            return Err(DecodeError::BadValue {
                field: "on_condition_timeout",
                value: on_condition_timeout,
            });
        }
        if requires_mask & !0b11 != 0 {
            return Err(DecodeError::BadValue {
                field: "requires_mask",
                value: requires_mask,
            });
        }
        // Entry slot 2 - `priority` (`spec/plan-layout.md` §3.3.2).
        if priority > PRIORITY_MAX {
            return Err(DecodeError::BadValue {
                field: "priority",
                value: priority,
            });
        }
        // Entry slot 6 - `timeout_ms` (`spec/plan-layout.md` §3.3.1).
        if timeout_ms > MS_MAX {
            return Err(DecodeError::BadValue {
                field: "timeout_ms",
                value: timeout_ms,
            });
        }
        // Entry slot 7 - `condition_timeout_ms` (`spec/plan-layout.md` §3.3.1).
        if condition_timeout_ms > MS_MAX {
            return Err(DecodeError::BadValue {
                field: "condition_timeout_ms",
                value: condition_timeout_ms,
            });
        }
        // Entry slot 9 - `deps_mask` (`spec/plan-layout.md` §3.3.6).
        //
        // ⚠️ Same disease as the millisecond fields, but worse: the Core
        //    sign-extends this mask on platforms that carry it as a signed
        //    32-bit integer -> the dependency can never be satisfied -> that
        //    SDK never initialises.
        if deps_mask > DEPS_MASK_MAX {
            return Err(DecodeError::BadValue {
                field: "deps_mask",
                value: deps_mask,
            });
        }

        out.push(Entry {
            sdk_id,
            adapter_id,
            priority,
            trigger,
            requires_mask,
            on_main_thread: on_main_thread != 0,
            timeout_ms,
            condition_timeout_ms,
            on_condition_timeout,
            deps_mask,
            enabled: enabled != 0,
        });
    }
    Ok(out)
}

/// The dynamic segment: a count followed by 6 u32 per override.
fn decode_dynamic(b: &[u8]) -> Result<DynamicOverrides, DecodeError> {
    if b.is_empty() {
        return Ok(DynamicOverrides::default());
    }
    if b.len() < 4 {
        return Err(DecodeError::Truncated {
            need: 4,
            got: b.len(),
        });
    }
    let count = u32_at(b, 0) as usize;
    let need = 4 + count * OVERRIDE_U32_COUNT * 4;
    if b.len() < need {
        return Err(DecodeError::Truncated { need, got: b.len() });
    }
    // Same rule as the static segment: an override count that does not account
    // for every byte is a malformed segment, not an invitation to ignore the
    // leftovers.
    if b.len() > need {
        return Err(DecodeError::BadLayout(format!(
            "dynamic segment carries {} trailing bytes after {need} bytes of overrides",
            b.len() - need
        )));
    }
    let mut out = Vec::with_capacity(count);
    for i in 0..count {
        let o = 4 + i * OVERRIDE_U32_COUNT * 4;
        out.push(Override {
            sdk_id: u32_at(b, o),
            field_mask: u32_at(b, o + 4),
            trigger: u32_at(b, o + 8),
            priority: u32_at(b, o + 12),
            enabled: u32_at(b, o + 16),
            condition_timeout_ms: u32_at(b, o + 20),
        });
    }
    Ok(DynamicOverrides(out))
}

/// The header length, re-exported for convenience.
pub const fn header_len() -> usize {
    HEADER_LEN
}
