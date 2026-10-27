//! The segment decoders must agree with the whole-plan decoder.
//!
//! These are not duplicate tests for their own sake. The compiler reads whole
//! plans; the cloud reads bare segments. If those two paths ever disagreed
//! about what a byte means, the server would validate one artifact and ship
//! another - which is the exact failure the shared format crate exists to
//! prevent. Test `the_segment_path_and_the_whole_plan_path_agree` is the
//! guard for that.

use ro_plan_format::{
    assemble, decode, decode_dynamic_segment, decode_static_segment, encode_dynamic, encode_static,
    plan_id_of, plan_id_string_of, static_hash_of, DynamicOverrides, Entry, Override,
    StaticSegment,
};

/// A static segment with two SDKs and a non-trivial set of masks.
///
/// The masks are deliberately *not* symmetric: `requires_mask` uses bit 1
/// (`requires login`) and `deps_mask` uses bit 0. A decoder that read the two
/// fields in the wrong order would still pass on a symmetric fixture.
fn sample_static() -> (StaticSegment, Vec<Entry>) {
    let seg = StaticSegment {
        entry_count: 2,
        consent_mode: 1,
        consent_timeout_ms: 3_000,
        on_timeout_deny: true,
        on_deny: false,
        on_revoke: true,
        cold_start_p95_ms: 320,
        init_budget_ms: 1_500,
        size_budget_kb: 120,
        init_timeout_ms: 250,
    };
    let entries = vec![
        Entry {
            sdk_id: 0,
            adapter_id: 0,
            priority: 10,
            trigger: 1,
            requires_mask: 0b10,
            on_main_thread: true,
            timeout_ms: 100,
            condition_timeout_ms: 200,
            on_condition_timeout: 1,
            deps_mask: 0b01,
            enabled: true,
        },
        Entry {
            sdk_id: 3,
            adapter_id: 1,
            priority: 20,
            trigger: 2,
            requires_mask: 0b11,
            on_main_thread: false,
            timeout_ms: 300,
            condition_timeout_ms: 0,
            on_condition_timeout: 0,
            deps_mask: 0b10,
            enabled: false,
        },
    ];
    (seg, entries)
}

fn sample_overrides() -> Vec<Override> {
    vec![
        Override {
            sdk_id: 3,
            field_mask: Override::FIELD_ENABLED | Override::FIELD_TRIGGER,
            trigger: 3,
            priority: 99,
            enabled: 0,
            condition_timeout_ms: 1_234,
        },
        Override {
            sdk_id: 0,
            field_mask: Override::FIELD_PRIORITY,
            trigger: 0,
            priority: 5,
            enabled: 1,
            condition_timeout_ms: 0,
        },
    ]
}

#[test]
fn the_static_segment_round_trips_through_the_segment_decoder() {
    let (seg, entries) = sample_static();
    let bytes = encode_static(&seg, &entries);

    let (decoded_seg, decoded_entries) = decode_static_segment(&bytes).expect("segment decodes");

    assert_eq!(decoded_seg, seg);
    assert_eq!(decoded_entries, entries);
}

#[test]
fn the_dynamic_segment_round_trips_through_the_segment_decoder() {
    let overrides = sample_overrides();
    let bytes = encode_dynamic(&overrides);

    let decoded = decode_dynamic_segment(&bytes).expect("segment decodes");

    assert_eq!(decoded, DynamicOverrides(overrides));
}

#[test]
fn the_segment_path_and_the_whole_plan_path_agree() {
    let (seg, entries) = sample_static();
    let overrides = sample_overrides();
    let plan = assemble(&seg, &entries, &overrides);

    // The compiler's view: the whole plan.
    let whole = decode(&plan.bytes).expect("whole plan decodes");

    // The cloud's view: the two segments, exactly as they arrive on the wire
    // (`spec/upload-protocol.md` §3.2 - no header in front of them).
    //
    // The header is a fixed 96 bytes and the static segment follows it, so the
    // slice boundaries are the format's, not the caller's guess.
    let static_start = ro_plan_format::HEADER_LEN;
    let static_bytes = &plan.bytes[static_start..static_start + plan.static_len as usize];
    let dynamic_start = static_start + plan.static_len as usize;
    let dynamic_bytes = &plan.bytes[dynamic_start..dynamic_start + plan.dynamic_len as usize];

    let (seg_seg, seg_entries) =
        decode_static_segment(static_bytes).expect("static segment decodes");
    let seg_dynamic = decode_dynamic_segment(dynamic_bytes).expect("dynamic segment decodes");

    assert_eq!(seg_seg, whole.static_segment);
    assert_eq!(seg_entries, whole.entries);
    assert_eq!(seg_dynamic, whole.dynamic);
}

#[test]
fn the_plan_id_is_derived_from_the_static_hash() {
    let (seg, entries) = sample_static();
    let plan = assemble(&seg, &entries, &[]);

    let static_bytes = &plan.bytes
        [ro_plan_format::HEADER_LEN..ro_plan_format::HEADER_LEN + plan.static_len as usize];
    let hash = static_hash_of(static_bytes);

    assert_eq!(hash, plan.static_hash);
    assert_eq!(plan_id_of(&hash), plan.plan_id);
    assert_eq!(
        plan_id_string_of(&hash),
        uuid_string(plan.plan_id),
        "the string form must be the same id, not a second spelling of it"
    );
}

#[test]
fn a_static_segment_with_trailing_bytes_is_rejected() {
    let (seg, entries) = sample_static();
    let mut bytes = encode_static(&seg, &entries);
    bytes.push(0);

    let err = decode_static_segment(&bytes).expect_err("trailing bytes must be rejected");
    assert!(
        format!("{err}").contains("trailing"),
        "the error must say what is wrong, got: {err}"
    );
}

#[test]
fn a_dynamic_segment_with_trailing_bytes_is_rejected() {
    let mut bytes = encode_dynamic(&sample_overrides());
    bytes.extend_from_slice(&[0, 0, 0, 0]);

    let err = decode_dynamic_segment(&bytes).expect_err("trailing bytes must be rejected");
    assert!(
        format!("{err}").contains("trailing"),
        "the error must say what is wrong, got: {err}"
    );
}

#[test]
fn an_empty_dynamic_segment_means_no_overrides() {
    let decoded = decode_dynamic_segment(&[]).expect("an empty segment is legal");
    assert!(decoded.is_empty());
}

#[test]
fn a_truncated_static_segment_is_rejected() {
    let (seg, entries) = sample_static();
    let bytes = encode_static(&seg, &entries);

    let err =
        decode_static_segment(&bytes[..bytes.len() - 1]).expect_err("truncation must be rejected");
    assert!(format!("{err}").contains("truncated"), "got: {err}");
}

/// Render 16 raw UUID bytes the way the upload protocol spells a plan id.
fn uuid_string(bytes: [u8; 16]) -> String {
    let mut s = String::with_capacity(36);
    for (i, b) in bytes.iter().enumerate() {
        if matches!(i, 4 | 6 | 8 | 10) {
            s.push('-');
        }
        s.push_str(&format!("{b:02x}"));
    }
    s
}
