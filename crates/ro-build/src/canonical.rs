//! Canonicalization - the step that makes the output reproducible.
//!
//! The 8 canonicalization rules from `spec/plan-layout.md` are not a single function
//! here; they are spread over the pipeline, because each rule belongs where the data
//! is shaped:
//!
//! | # | rule | where it is enforced |
//! |---|------|---------------------|
//! | 1 | topological order, `(priority, sdk_id)` within a layer | [`crate::topo::topological_sort`] |
//! | 2 | enums -> fixed numbers | [`crate::encode`] |
//! | 3 | strings -> numeric ids | [`crate::encode`] (`sdk_id`, `adapter_id`) |
//! | 4 | unspecified fields -> canonical defaults | [`crate::validate`] |
//! | 5 | booleans -> 0/1 | [`crate::encode`] |
//! | 6 | no comments / whitespace / key order | the IR has no place to store them |
//! | 7 | no paths / timestamps / machine info / random values | the IR has no place to store them |
//! | 8 | integers only, never floats | enforced by the Rust types |
//!
//! This module owns the remaining piece: **list normalization**. `requires` and
//! `dependsOn` are order-insensitive in the encoding (both become bit masks), but they
//! are normalized anyway so that the IR itself is stable and diffable.

use crate::ir::{Condition, PlanIr, SdkEntryIr};
use std::collections::HashMap;

/// Apply the canonical form to a validated plan.
pub fn canonicalize(plan: &mut PlanIr) {
    // Owned map: the loop below mutates `plan.sdks`, so the lookup table must not
    // borrow from it.
    let id_to_sdk_id: HashMap<String, u32> =
        plan.sdks.iter().map(|s| (s.id.clone(), s.sdk_id)).collect();

    for e in &mut plan.sdks {
        // `requires` is a bit mask in the encoding - sort by bit so the IR is stable.
        e.requires.sort_by_key(|c| match c {
            Condition::Consent => 0,
            Condition::Login => 1,
        });
        e.requires.dedup();

        // `dependsOn` becomes a bit mask too - sort by the dependency's sdk_id.
        let mut deps = std::mem::take(&mut e.depends_on);
        deps.sort_by(|a, b| {
            let ka = id_to_sdk_id.get(a.as_str()).copied().unwrap_or(u32::MAX);
            let kb = id_to_sdk_id.get(b.as_str()).copied().unwrap_or(u32::MAX);
            ka.cmp(&kb).then_with(|| a.cmp(b))
        });
        e.depends_on = deps;
    }
}

/// Entry order used for the encoding: topological, then `(priority, sdk_id)`.
///
/// Exposed separately so `ro-cli diff` can render two plans in a comparable order.
pub fn display_order(plan: &PlanIr) -> Vec<&SdkEntryIr> {
    plan.sdks.iter().collect()
}
