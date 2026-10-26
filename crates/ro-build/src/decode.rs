//! `plan.bin` decoding.
//!
//! The encoder lives in [`crate::encode`]; this is its inverse. It exists so
//! that `ro-cli diff` and `ro-cli plan list` can show what is *inside* a plan
//! without the user having to trust the builder.
//!
//! Decoding is **strict**: any structural problem is an error, never a
//! best-effort partial read. A partially decoded plan would be worse than none
//! - it would make a corrupted artifact look fine.

use crate::encode::{
    CoreAbiVersion, DynamicOverrides, PlanHeader, StaticSegment, HEADER_LEN,
};

/// A decoded SDK entry (logical view of the 11 physical u32).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct DecodedEntry {
    pub sdk_id: u32,
    pub adapter_id: u32,
    pub priority: u32,
    /// 0=consent 1=firstFrame 2=idle 3=manual
    pub trigger: u32,
    /// bit0 = requires consent, bit1 = requires login
    pub requires_mask: u32,
    pub on_main_thread: bool,
    pub timeout_ms: u32,
    pub condition_timeout_ms: u32,
    /// 0=skip 1=init_anyway
    pub on_condition_timeout: u32,
    /// bit N = depends on sdk_id N
    pub deps_mask: u32,
    pub enabled: bool,
}

/// The whole decoded plan.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct DecodedPlan {
    pub header: PlanHeader,
    pub static_segment: StaticSegment,
    pub entries: Vec<DecodedEntry>,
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
    header.verify_static_hash(bytes).map_err(DecodeError::BadLayout)?;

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

/// The 10 leading u32 of the static segment.
fn decode_static(b: &[u8]) -> Result<StaticSegment, DecodeError> {
    const HEAD_U32: usize = 10;
    if b.len() < HEAD_U32 * 4 {
        return Err(DecodeError::Truncated {
            need: HEAD_U32 * 4,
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
    if entry_count > 32 {
        return Err(DecodeError::BadValue {
            field: "entry_count",
            value: entry_count,
        });
    }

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
fn decode_entries(b: &[u8], count: u32) -> Result<Vec<DecodedEntry>, DecodeError> {
    const ENTRY_U32: usize = 11;
    let base = 10 * 4;
    let need = base + count as usize * ENTRY_U32 * 4;
    if b.len() < need {
        return Err(DecodeError::Truncated {
            need,
            got: b.len(),
        });
    }
    let mut out = Vec::with_capacity(count as usize);
    for i in 0..count as usize {
        let o = base + i * ENTRY_U32 * 4;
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
        if trigger > 3 {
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

        out.push(DecodedEntry {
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
    const OVERRIDE_U32: usize = 6;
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
    let need = 4 + count * OVERRIDE_U32 * 4;
    if b.len() < need {
        return Err(DecodeError::Truncated {
            need,
            got: b.len(),
        });
    }
    let mut out = Vec::with_capacity(count);
    for i in 0..count {
        let o = 4 + i * OVERRIDE_U32 * 4;
        out.push(crate::encode::Override {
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

/// The Core ABI version this build produces.
pub const fn core_abi_version() -> u16 {
    CoreAbiVersion::CURRENT
}
