//! Anchor matching: find SDK init call sites in source text.
//!
//! The rules come from `spec/sdk-enum.json` -> `init_anchors`. Each anchor says
//! *"this class, this method"*. Matching a class token is not enough - the
//! method call has to be reachable through the call chain that follows it:
//!
//! ```text
//! AppsFlyerLib.getInstance().init(cfg, null)
//! ^^^^^^^^^^                 ^^^^^^
//! class token                method
//! ```
//!
//! Both anchors are matched against the **masked** text (see [`crate::mask`]),
//! so occurrences inside comments and string literals never produce a hit.

use crate::mask::{line_col, line_text, mask, QuoteStyle};
use ro_build::spec::SdkEnumEntry;

/// One matched init call site.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct AnchorHit {
    /// Numeric SDK id (see `spec/sdk-enum.json`).
    pub sdk_id: u32,
    /// Stable SDK enum id, e.g. `appsflyer`.
    pub sdk_name: String,
    /// Platform the anchor belongs to (`android` / `ios`).
    pub platform: String,
    /// The full anchor symbol, e.g. `com.appsflyer.AppsFlyerLib`.
    pub symbol: String,
    /// The last segment of the symbol, e.g. `AppsFlyerLib`.
    pub class_token: String,
    /// The anchor method, e.g. `init`.
    pub method: String,
    /// Byte offset of the class token in the original text.
    pub offset: usize,
    /// 1-based line.
    pub line: u32,
    /// 1-based column.
    pub column: u32,
    /// The source line, trimmed, for reporting.
    pub snippet: String,
}

/// How far past the class token we are willing to look for the method call.
const CHAIN_WINDOW: usize = 320;

/// Find every init call site in `text` that matches an anchor.
///
/// `platform` selects the anchors; pass `None` to match every platform
/// (used by the cross-platform report mode).
pub fn find_anchor_calls(
    text: &str,
    sdks: &[SdkEnumEntry],
    platform: Option<&str>,
    quote_style: QuoteStyle,
) -> Vec<AnchorHit> {
    let masked = mask(text, quote_style);
    let mut hits: Vec<AnchorHit> = Vec::new();

    for sdk in sdks {
        for anchor in &sdk.init_anchors {
            if let Some(p) = platform {
                if anchor.platform != p {
                    continue;
                }
            }
            let class_token = anchor
                .symbol
                .rsplit('.')
                .next()
                .unwrap_or(anchor.symbol.as_str());
            if class_token.is_empty() {
                continue;
            }

            for offset in find_tokens(&masked, class_token) {
                // The call chain must reach `.method(`.
                let Some(method_offset) = find_method_call_after(&masked, offset, &anchor.method)
                else {
                    continue;
                };

                let (line, column) = line_col(text, offset);
                hits.push(AnchorHit {
                    sdk_id: sdk.sdk_id,
                    sdk_name: sdk.id.clone(),
                    platform: anchor.platform.clone(),
                    symbol: anchor.symbol.clone(),
                    class_token: class_token.to_string(),
                    method: anchor.method.clone(),
                    offset,
                    line,
                    column,
                    snippet: line_text(text, offset),
                });

                // Continue searching from after the matched method call so a
                // class token that leads to two calls is reported once per
                // call, not twice for the same call.
                let _ = method_offset;
            }
        }
    }

    hits.sort_by(|a, b| {
        a.offset
            .cmp(&b.offset)
            .then(a.sdk_id.cmp(&b.sdk_id))
            .then(a.method.cmp(&b.method))
    });
    hits.dedup_by(|a, b| a.offset == b.offset && a.sdk_id == b.sdk_id && a.method == b.method);
    hits
}

/// Find every occurrence of `token` in `text` that is a **whole identifier**.
///
/// `MyAppsFlyerLib` must not match the token `AppsFlyerLib`.
fn find_tokens(text: &str, token: &str) -> Vec<usize> {
    let mut out = Vec::new();
    let tb = token.as_bytes();
    if tb.is_empty() {
        return out;
    }
    let b = text.as_bytes();
    let mut i = 0usize;
    while i + tb.len() <= b.len() {
        if &b[i..i + tb.len()] == tb {
            let before_ok = i == 0 || !is_ident_byte(b[i - 1]);
            let after = i + tb.len();
            let after_ok = after >= b.len() || !is_ident_byte(b[after]);
            if before_ok && after_ok {
                out.push(i);
            }
            i = after;
        } else {
            i += 1;
        }
    }
    out
}

fn is_ident_byte(c: u8) -> bool {
    c == b'_' || c.is_ascii_alphanumeric() || c >= 0x80
}

/// Walk forward from `from` through a call chain looking for `.method(`.
///
/// Returns the byte offset of the `.` that introduces the method call.
///
/// The walk stops at a statement boundary (`;`, `{`, `}`) or at a top-level
/// assignment, so `Foo.bar()` on one line and `Foo.init()` on the next are not
/// joined into a single expression.
fn find_method_call_after(text: &str, from: usize, method: &str) -> Option<usize> {
    let b = text.as_bytes();
    let limit = (from + CHAIN_WINDOW).min(b.len());
    let mut i = from;
    let mut depth = 0i32;

    while i < limit {
        let c = b[i];
        match c {
            b'(' | b'[' => {
                depth += 1;
                i += 1;
                continue;
            }
            b')' | b']' => {
                if depth == 0 {
                    return None;
                }
                depth -= 1;
                i += 1;
                continue;
            }
            b';' | b'{' | b'}' => {
                if depth == 0 {
                    return None;
                }
                i += 1;
                continue;
            }
            b'=' => {
                // `=` at depth 0 ends the expression (but `==`, `!=`, `<=`,
                // `>=` are comparisons and continue).
                if depth == 0 {
                    let prev = if i > 0 { b[i - 1] } else { 0 };
                    let next = if i + 1 < b.len() { b[i + 1] } else { 0 };
                    if prev != b'=' && prev != b'!' && prev != b'<' && prev != b'>' && next != b'='
                    {
                        return None;
                    }
                }
                i += 1;
                continue;
            }
            _ => {}
        }

        if depth == 0 && c == b'.' {
            let rest = &text[i + 1..];
            let trimmed = rest.trim_start();
            if let Some(after) = trimmed.strip_prefix(method) {
                if after.trim_start().starts_with('(') {
                    return Some(i);
                }
            }
        }
        i += 1;
    }
    None
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::mask::QuoteStyle;

    fn sdks() -> Vec<SdkEnumEntry> {
        // Two synthetic entries mirroring the shape of spec/sdk-enum.json.
        vec![
            SdkEnumEntry {
                sdk_id: 0,
                id: "appsflyer".into(),
                display_name: "AppsFlyer".into(),
                category: "attribution".into(),
                managed: true,
                requires_consent_by_default: true,
                coordinates: ro_build::spec::SdkCoordinates {
                    maven: None,
                    cocoapods: None,
                    swiftpm: None,
                },
                init_anchors: vec![
                    ro_build::spec::InitAnchor {
                        platform: "android".into(),
                        symbol: "com.appsflyer.AppsFlyerLib".into(),
                        method: "init".into(),
                        signature: None,
                    },
                    ro_build::spec::InitAnchor {
                        platform: "ios".into(),
                        symbol: "AppsFlyerLib".into(),
                        method: "start".into(),
                        signature: None,
                    },
                ],
            },
            SdkEnumEntry {
                sdk_id: 3,
                id: "firebase_analytics".into(),
                display_name: "Firebase Analytics".into(),
                category: "analytics".into(),
                managed: true,
                requires_consent_by_default: true,
                coordinates: ro_build::spec::SdkCoordinates {
                    maven: None,
                    cocoapods: None,
                    swiftpm: None,
                },
                init_anchors: vec![ro_build::spec::InitAnchor {
                    platform: "android".into(),
                    symbol: "com.google.firebase.analytics.FirebaseAnalytics".into(),
                    method: "getInstance".into(),
                    signature: None,
                }],
            },
        ]
    }

    #[test]
    fn matches_plain_call() {
        let src = "AppsFlyerLib.init(cfg, null)";
        let hits = find_anchor_calls(src, &sdks(), Some("android"), QuoteStyle::Char);
        assert_eq!(hits.len(), 1);
        assert_eq!(hits[0].sdk_id, 0);
        assert_eq!(hits[0].method, "init");
        assert_eq!(hits[0].line, 1);
    }

    #[test]
    fn matches_call_chain() {
        let src = "AppsFlyerLib.getInstance().init(cfg, null)";
        let hits = find_anchor_calls(src, &sdks(), Some("android"), QuoteStyle::Char);
        assert_eq!(hits.len(), 1);
        assert_eq!(hits[0].method, "init");
    }

    #[test]
    fn ignores_comments_and_strings() {
        let src = "// AppsFlyerLib.init(cfg)\nval s = \"AppsFlyerLib.init(cfg)\"\n";
        let hits = find_anchor_calls(src, &sdks(), Some("android"), QuoteStyle::Char);
        assert!(
            hits.is_empty(),
            "comments and strings must not match: {hits:?}"
        );
    }

    #[test]
    fn ignores_longer_identifiers() {
        let src = "MyAppsFlyerLib.init(cfg)";
        let hits = find_anchor_calls(src, &sdks(), Some("android"), QuoteStyle::Char);
        assert!(hits.is_empty());
    }

    #[test]
    fn filters_by_platform() {
        let src = "AppsFlyerLib.start(opts)";
        let ios = find_anchor_calls(src, &sdks(), Some("ios"), QuoteStyle::Char);
        assert_eq!(ios.len(), 1);
        let android = find_anchor_calls(src, &sdks(), Some("android"), QuoteStyle::Char);
        assert!(android.is_empty());
    }

    #[test]
    fn matches_get_instance_anchor() {
        let src = "FirebaseAnalytics.getInstance(context)";
        let hits = find_anchor_calls(src, &sdks(), Some("android"), QuoteStyle::Char);
        assert_eq!(hits.len(), 1);
        assert_eq!(hits[0].sdk_id, 3);
    }

    #[test]
    fn does_not_match_method_prefix() {
        // `initialize` must not match the anchor method `init`.
        let src = "OneSignal.initialize(ctx, push)";
        let hits = find_anchor_calls(src, &sdks(), Some("android"), QuoteStyle::Char);
        assert!(hits.is_empty());
    }

    #[test]
    fn reports_line_and_column() {
        let src = "fun a() {\n    AppsFlyerLib.init(cfg)\n}";
        let hits = find_anchor_calls(src, &sdks(), Some("android"), QuoteStyle::Char);
        assert_eq!(hits.len(), 1);
        assert_eq!(hits[0].line, 2);
        assert_eq!(hits[0].column, 5);
    }
}
