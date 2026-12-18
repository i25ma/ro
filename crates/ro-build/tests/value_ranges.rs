//! The builder must not write a plan the device would reject.
//!
//! `spec/plan-layout.md` §3.3 freezes the value ranges. A plan outside them
//! is rejected **whole** by the device decoders, so the builder has to refuse
//! it first: a plan that only fails on the phone is a plan the customer finds
//! out about in production.
//!
//! Every case below checks both halves of the contract:
//!
//! * the value is rejected, with a diagnostic that **names the field**;
//! * the upper bound **itself** is accepted - a range check that stopped at
//!   998 would pass every "too large" case and still be wrong.

// 辅助函数不在 `#[test]` 函数体内，clippy 的 `allow-*-in-tests` 管不到它们；
// 测试里的失败就该直接 panic。
#![allow(clippy::unwrap_used, clippy::expect_used)]

use ro_build::error::ErrorCode;
use ro_build::spec::SpecTables;
use ro_build::validate::{Validator, MS_MAX, PRIORITY_MAX};
use ro_plan_format::DEPS_MASK_MAX;
use std::path::Path;

/// Validate one YAML document the way the build pipeline does.
fn validate(yaml: &str) -> Result<ro_build::PlanIr, ro_build::BuildError> {
    let tables = SpecTables::load().expect("the enum tables must load");
    let doc = ro_build::parse::parse_str(yaml, Path::new("orchestrator.yaml"))
        .expect("the YAML must parse");
    Validator::new("orchestrator.yaml", &tables).validate(&doc)
}

/// The plan must be rejected, and the diagnostic must name the field.
fn expect_range_error(yaml: &str, path: &str, actual: &str) {
    let err = validate(yaml).expect_err("the plan must be rejected");
    let diag = err
        .diagnostics
        .iter()
        .find(|d| d.code == ErrorCode::E004)
        .unwrap_or_else(|| {
            panic!(
                "expected an E004 (out of range) diagnostic, got:\n{err}\npaths: {}",
                err.diagnostics
                    .iter()
                    .map(|d| d.path.clone())
                    .collect::<Vec<_>>()
                    .join(", ")
            )
        });

    assert_eq!(
        diag.path, path,
        "the diagnostic must name the offending field"
    );
    assert_eq!(
        diag.actual.as_deref(),
        Some(actual),
        "the diagnostic must show the offending value"
    );
    assert!(
        diag.message.contains("out of range"),
        "the diagnostic must say what is wrong, got: {}",
        diag.message
    );
}

/// Every diagnostic of a failed build, as one searchable text.
fn diagnostics_text(err: &ro_build::BuildError) -> String {
    err.diagnostics
        .iter()
        .map(|d| {
            format!(
                "{} {} {} {}",
                d.path,
                d.message,
                d.actual.clone().unwrap_or_default(),
                d.suggestion.clone().unwrap_or_default()
            )
        })
        .collect::<Vec<_>>()
        .join(" | ")
}

#[test]
fn consent_timeout_ms_above_the_maximum_is_rejected() {
    expect_range_error(
        r#"
version: 1
consent:
  timeoutMs: 2147483648
sdks:
  - id: appsflyer
"#,
        "consent.timeoutMs",
        "2147483648",
    );
}

#[test]
fn init_budget_ms_above_the_maximum_is_rejected() {
    expect_range_error(
        r#"
version: 1
budgets:
  initBudgetMs: 2147483648
sdks:
  - id: appsflyer
"#,
        "budgets.initBudgetMs",
        "2147483648",
    );
}

#[test]
fn an_entry_timeout_above_the_maximum_is_rejected() {
    expect_range_error(
        r#"
version: 1
sdks:
  - id: appsflyer
    timeoutMs: 2147483648
"#,
        "sdks[0].timeoutMs",
        "2147483648",
    );
}

#[test]
fn an_entry_condition_timeout_above_the_maximum_is_rejected() {
    expect_range_error(
        r#"
version: 1
sdks:
  - id: appsflyer
    conditionTimeoutMs: 2147483648
"#,
        "sdks[0].conditionTimeoutMs",
        "2147483648",
    );
}

#[test]
fn a_priority_above_the_maximum_is_rejected() {
    expect_range_error(
        r#"
version: 1
sdks:
  - id: appsflyer
    priority: 1000
"#,
        "sdks[0].priority",
        "1000",
    );
}

#[test]
fn the_upper_bounds_themselves_are_accepted() {
    // The bounds are **inclusive**. A check written as `< 998` would pass
    // every "too large" case above and still be wrong, so the boundary value
    // is pinned here.
    let plan = validate(
        r#"
version: 1
budgets:
  initBudgetMs: 2147483647
consent:
  timeoutMs: 2147483647
sdks:
  - id: appsflyer
    priority: 999
    timeoutMs: 2147483647
    conditionTimeoutMs: 2147483647
"#,
    )
    .expect("the upper bounds are legal values");

    assert_eq!(plan.budgets.init_budget_ms, MS_MAX);
    assert_eq!(plan.consent.timeout_ms, MS_MAX);
    assert_eq!(plan.sdks[0].priority, PRIORITY_MAX);
    assert_eq!(plan.sdks[0].timeout_ms, MS_MAX);
    assert_eq!(plan.sdks[0].condition_timeout_ms, MS_MAX);
}

#[test]
fn the_plan_the_builder_writes_is_accepted_by_the_decoder() {
    // The two halves of the contract must agree: what the builder is willing
    // to write is exactly what the decoder is willing to read.
    let plan = validate(
        r#"
version: 1
budgets:
  initBudgetMs: 2147483647
consent:
  timeoutMs: 2147483647
sdks:
  - id: appsflyer
    priority: 999
    timeoutMs: 2147483647
    conditionTimeoutMs: 2147483647
"#,
    )
    .expect("the upper bounds are legal values");

    let bytes = ro_build::encode::encode_static(&plan);
    ro_plan_format::decode_static_segment(&bytes)
        .expect("the decoder must accept what the builder wrote");
}

#[test]
fn a_dependency_written_by_the_builder_never_carries_bit31() {
    // `dependsOn` -> `deps_mask` is the **only** place the builder produces that
    // field, and it takes one bit per dependency's `sdk_id`. The mask's upper
    // bound is 2^31-1, so **bit31 must be 0** (`spec/plan-layout.md` §3.3.6):
    // on a platform that carries the mask as a signed 32-bit integer that bit
    // reads as a negative number, the Core sign-extends it, the dependency can
    // never be satisfied and that SDK never initialises.
    //
    // The builder cannot produce it today: only **registered** sdk ids may be
    // depended on (an unknown id is E009), and the highest registered id is
    // far below 31. This case pins that - if the id table ever grows to 31,
    // it turns red here instead of on a device.
    let plan = validate(
        r#"
version: 1
sdks:
  - id: appsflyer
  - id: onesignal
  - id: firebase_analytics
    dependsOn: [appsflyer, onesignal]
"#,
    )
    .expect("the plan must validate");

    let bytes = ro_build::encode::encode_static(&plan);
    let (_, entries) = ro_plan_format::decode_static_segment(&bytes)
        .expect("the decoder must accept what the builder wrote");

    // appsflyer = 0, onesignal = 2 -> bit0 | bit2.
    let mask = entries
        .iter()
        .find(|e| e.sdk_id == 3)
        .expect("the dependent sdk must be in the plan")
        .deps_mask;
    assert_eq!(mask, 0b101);
    assert!(
        mask <= DEPS_MASK_MAX,
        "the builder must never write a mask above the bound"
    );
}

#[test]
fn the_budget_slots_that_do_not_enter_the_abi_are_not_bounded() {
    // `coldStartP95Ms` and `sizeBudgetKb` do not enter the Core ABI - nobody
    // consumes them, so they carry no range of their own
    // (`spec/plan-layout.md` §3.3.4). `initTimeoutMs` does not enter it
    // either, but it is the default of `sdks[].timeoutMs`, which does - so it
    // is pinned separately below.
    let plan = validate(
        r#"
version: 1
budgets:
  coldStartP95Ms: 4294967295
  sizeBudgetKb: 4294967295
sdks:
  - id: appsflyer
    timeoutMs: 200
"#,
    )
    .expect("these slots carry no range of their own");

    assert_eq!(plan.budgets.cold_start_p95_ms, u32::MAX);
    assert_eq!(plan.budgets.size_budget_kb, u32::MAX);
}

#[test]
fn an_inherited_timeout_is_never_written_above_the_bound() {
    // `sdks[].timeoutMs` defaults to `budgets.initTimeoutMs`, and the default
    // lands in the very same physical field - so an inherited value above the
    // bound must not reach the bytes either. The builder refuses the config
    // (the budget conflict names the offending timeout), so no plan with an
    // out-of-range entry timeout is ever written.
    let err = validate(
        r#"
version: 1
budgets:
  initTimeoutMs: 2147483648
sdks:
  - id: appsflyer
"#,
    )
    .expect_err("the builder must not write an entry timeout above the bound");

    assert!(
        diagnostics_text(&err).contains("initTimeoutMs"),
        "the diagnostic must name the offending timeout, got:\n{err}"
    );
}
