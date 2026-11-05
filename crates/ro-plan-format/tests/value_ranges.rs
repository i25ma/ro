//! The static segment's value ranges are part of the byte contract.
//!
//! `spec/plan-layout.md` §3.3 freezes the ranges: a field outside its range is
//! rejected - never clamped, never silently defaulted. The device decoders
//! reject the same bytes, so the decoder here has to reject them too: a plan
//! the service accepts but the device refuses would fail on exactly the
//! devices it was meant to fix.
//!
//! Two paths read the same bytes - the whole-plan decoder (the compiler and
//! the CLI) and the bare-segment decoder (the service side receives the two
//! segments without the 96-byte header in front of them). They must agree on
//! every rejection, so each case below is checked on both paths.
//!
//! The dynamic segment is deliberately **not** covered here: its override
//! values are gated by `field_mask` and validated by the service side
//! (`spec/plan-layout.md` §3.3.3), so a range check in this crate would be a
//! second opinion with a different gate.

use ro_plan_format::{
    assemble, decode, decode_static_segment, encode_static, DecodeError, Entry, StaticSegment,
    DEPS_MASK_MAX, MS_MAX, PRIORITY_MAX,
};

/// A static segment head holding legal values.
fn head() -> StaticSegment {
    StaticSegment {
        entry_count: 1,
        consent_mode: 0,
        consent_timeout_ms: 800,
        on_timeout_deny: true,
        on_deny: false,
        on_revoke: false,
        cold_start_p95_ms: 2_000,
        init_budget_ms: 350,
        size_budget_kb: 300,
        init_timeout_ms: 300,
    }
}

/// One entry holding legal values.
fn entry() -> Entry {
    Entry {
        sdk_id: 0,
        adapter_id: 0,
        priority: 100,
        trigger: 1,
        requires_mask: 0,
        on_main_thread: false,
        timeout_ms: 200,
        condition_timeout_ms: 0,
        on_condition_timeout: 0,
        deps_mask: 0,
        enabled: true,
    }
}

/// Both read paths must reject the same bytes, for the same reason.
///
/// The segment path is the one the service side uses, the whole-plan path is
/// the one the compiler and the CLI use. A disagreement between them would
/// mean one side validates an artifact the other side ships.
fn expect_rejected(head: StaticSegment, entries: Vec<Entry>, field: &'static str, value: u32) {
    let bytes = encode_static(&head, &entries);
    let err = decode_static_segment(&bytes).expect_err("the static segment must be rejected");
    assert_eq!(
        err,
        DecodeError::BadValue { field, value },
        "the segment decoder must name the offending field"
    );

    let plan = assemble(&head, &entries, &[]);
    let err = decode(&plan.bytes).expect_err("the whole plan must be rejected");
    assert_eq!(
        err,
        DecodeError::BadValue { field, value },
        "the whole-plan decoder must reject what the segment decoder rejects"
    );
}

#[test]
fn a_priority_above_the_maximum_is_rejected() {
    let mut e = entry();
    e.priority = PRIORITY_MAX + 1;
    expect_rejected(head(), vec![e], "priority", PRIORITY_MAX + 1);
}

#[test]
fn a_consent_timeout_above_the_maximum_is_rejected() {
    let mut h = head();
    h.consent_timeout_ms = MS_MAX + 1;
    expect_rejected(h, vec![entry()], "consent_timeout_ms", MS_MAX + 1);
}

#[test]
fn an_init_budget_above_the_maximum_is_rejected() {
    let mut h = head();
    h.init_budget_ms = MS_MAX + 1;
    expect_rejected(h, vec![entry()], "budget_init_ms", MS_MAX + 1);
}

#[test]
fn an_entry_timeout_above_the_maximum_is_rejected() {
    let mut e = entry();
    e.timeout_ms = MS_MAX + 1;
    expect_rejected(head(), vec![e], "timeout_ms", MS_MAX + 1);
}

#[test]
fn an_entry_condition_timeout_above_the_maximum_is_rejected() {
    let mut e = entry();
    e.condition_timeout_ms = MS_MAX + 1;
    expect_rejected(head(), vec![e], "condition_timeout_ms", MS_MAX + 1);
}

#[test]
fn a_deps_mask_above_the_maximum_is_rejected() {
    // `deps_mask` carries the same disease as the millisecond fields, but it
    // lands on the Core's dependency check: on a platform that carries the
    // mask as a signed 32-bit integer the negative value is sign-extended,
    // the dependency can never be satisfied and that SDK never initialises.
    // `spec/plan-layout.md` §3.3.6.
    let mut e = entry();
    e.deps_mask = DEPS_MASK_MAX + 1;
    expect_rejected(head(), vec![e], "deps_mask", DEPS_MASK_MAX + 1);
}

#[test]
fn the_upper_bounds_themselves_are_accepted() {
    // The bounds are **inclusive**. A check written as `> 998` would pass
    // every "too large" case above and still be wrong, so the boundary value
    // is pinned here.
    let mut h = head();
    h.consent_timeout_ms = MS_MAX;
    h.init_budget_ms = MS_MAX;
    let mut e = entry();
    e.priority = PRIORITY_MAX;
    e.timeout_ms = MS_MAX;
    e.condition_timeout_ms = MS_MAX;
    e.deps_mask = DEPS_MASK_MAX;

    let bytes = encode_static(&h, &[e]);
    let (decoded_head, decoded_entries) =
        decode_static_segment(&bytes).expect("the upper bounds are legal values");

    assert_eq!(decoded_head.consent_timeout_ms, MS_MAX);
    assert_eq!(decoded_head.init_budget_ms, MS_MAX);
    assert_eq!(decoded_entries[0].priority, PRIORITY_MAX);
    assert_eq!(decoded_entries[0].timeout_ms, MS_MAX);
    assert_eq!(decoded_entries[0].condition_timeout_ms, MS_MAX);
    assert_eq!(decoded_entries[0].deps_mask, DEPS_MASK_MAX);
}

#[test]
fn the_budget_slots_that_do_not_enter_the_abi_are_not_range_checked() {
    // `budget_cold_start_p95_ms`, `budget_size_kb` and `budget_init_timeout_ms`
    // do not enter the Core ABI - nobody consumes them, so they carry no
    // range of their own (`spec/plan-layout.md` §3.3.4). Rejecting them here
    // would invent a rejection the device never makes.
    let mut h = head();
    h.cold_start_p95_ms = u32::MAX;
    h.size_budget_kb = u32::MAX;
    h.init_timeout_ms = u32::MAX;

    let bytes = encode_static(&h, &[entry()]);
    let (decoded_head, _) =
        decode_static_segment(&bytes).expect("these slots carry no range of their own");

    assert_eq!(decoded_head.cold_start_p95_ms, u32::MAX);
    assert_eq!(decoded_head.size_budget_kb, u32::MAX);
    assert_eq!(decoded_head.init_timeout_ms, u32::MAX);
}
