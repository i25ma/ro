//! The **gate whitelist**: which init call shapes count as *compliant*.
//!
//! This is the executable half of [`spec/gate-semantics.md`](../../../spec/gate-semantics.md) §8
//! (task **T2.3 → T2.4**). The rule table itself lives in
//! [`spec/gate-whitelist.json`](../../../spec/gate-whitelist.json) and is **embedded at
//! compile time**, so the scanner can never drift from the published spec.
//!
//! ## Why a whitelist at all
//!
//! A bypass scanner that only knows "init call outside an adapter = bypass" produces a
//! report full of false positives, and a report full of false positives gets ignored.
//! The whitelist gives the scanner a third answer: *compliant* — this call shape is a
//! sanctioned way of going through the gate.
//!
//! ## The tiers
//!
//! | tier | rule | verdict |
//! |---|---|---|
//! | R1 | the file is adapter / runtime source | `compliant` |
//! | R2 | the call site is near an **RO orchestrator** symbol | `compliant` |
//! | R3 | the call site is near a **consent state** decision | `compliant` |
//! | R4 | the call site is near a **weak** gate word | `suspect` |
//! | R5 | nothing matched | `bypass` |
//!
//! R2 / R3 are *strong* signals, R4 is not: a generic word like `gate` cannot prove the
//! call went through the gate. That asymmetry is the whole point — a false `compliant`
//! is a **missed bypass**, which is the failure mode that matters.
//!
//! ## Matching
//!
//! Tokens are matched on **whole identifiers**, never as raw substrings.
//! `AppDelegate` contains `gate`; `propagate` contains `gate`; `RoGate` contains `Gate`.
//! Treating any of those as a gate token would downgrade a real bypass to `suspect`
//! and make `--fail-on bypass` miss it.
//!
//! Qualified tokens (`RoConsent.GRANTED`, `.granted`) match as a **whole dotted path**:
//! the first segment must not be preceded by an identifier character, the last segment
//! must not be followed by one.

use serde::{Deserialize, Serialize};
use std::sync::OnceLock;

/// The raw `spec/gate-whitelist.json`, **pruned of its prose** by `build.rs`.
///
/// The source file on disk keeps its explanatory keys (so a human reading it
/// knows what each rule means); only the **data** is embedded, so the shipped
/// binary carries the rule table and nothing else.
const GATE_WHITELIST_JSON: &str = include_str!(concat!(env!("OUT_DIR"), "/gate-whitelist.json"));

/// The verdict for one init call site.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum Verdict {
    /// The call bypasses the RO gate - business code calling the SDK directly.
    Bypass,
    /// The call is in business code but a weak gate signal appears nearby.
    /// It *may* be compliant; a human must look.
    Suspect,
    /// The call goes through a sanctioned gate shape - compliant.
    Compliant,
}

impl Verdict {
    pub fn as_str(self) -> &'static str {
        match self {
            Verdict::Bypass => "bypass",
            Verdict::Suspect => "suspect",
            Verdict::Compliant => "compliant",
        }
    }

    pub fn is_problem(self) -> bool {
        matches!(self, Verdict::Bypass)
    }

    fn parse(raw: &str) -> Option<Verdict> {
        match raw {
            "bypass" => Some(Verdict::Bypass),
            "suspect" => Some(Verdict::Suspect),
            "compliant" => Some(Verdict::Compliant),
            _ => None,
        }
    }
}

/// Which part of the tree a file belongs to.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum FileRole {
    /// An adapter implementation - the layer the gate protects.
    Adapter,
    /// The RO runtime itself.
    Runtime,
    /// Game / business code.
    Business,
}

// ------------------------------------------------------------------ raw schema

#[derive(Debug, Clone, Deserialize)]
struct RawWhitelist {
    version: u32,
    lookback_lines: usize,
    role_rules: Vec<RawRoleRule>,
    token_rules: Vec<RawTokenRule>,
    fallback_verdict: String,
}

#[derive(Debug, Clone, Deserialize)]
struct RawRoleRule {
    role: String,
    path_segments: Vec<String>,
    verdict: String,
}

#[derive(Debug, Clone, Deserialize)]
struct RawTokenRule {
    id: String,
    name: String,
    verdict: String,
    tokens: Vec<String>,
}

// -------------------------------------------------------------- compiled forms

/// One matched token.
#[derive(Debug, Clone, PartialEq, Eq)]
enum Token {
    /// A bare identifier - matched as a whole word.
    Identifier(String),
    /// A dotted path - matched as a whole path.
    Qualified {
        literal: String,
        /// `true` for a leading-dot form such as `.granted`.
        leading_dot: bool,
    },
}

#[derive(Debug, Clone)]
struct CompiledTokenRule {
    id: String,
    name: String,
    verdict: Verdict,
    tokens: Vec<Token>,
}

#[derive(Debug, Clone)]
struct CompiledRoleRule {
    role: FileRole,
    path_segments: Vec<String>,
    verdict: Verdict,
}

/// The compiled whitelist.
#[derive(Debug, Clone)]
pub struct GateWhitelist {
    version: u32,
    lookback_lines: usize,
    role_rules: Vec<CompiledRoleRule>,
    token_rules: Vec<CompiledTokenRule>,
    fallback_verdict: Verdict,
}

/// The decision for one call site.
#[derive(Debug, Clone, Copy)]
pub struct GateDecision<'a> {
    pub verdict: Verdict,
    /// Which rule fired (`R1`..`R5`).
    pub rule_id: &'a str,
    /// The human-readable name of the rule that fired.
    pub rule_name: &'a str,
    pub role: FileRole,
}

static WHITELIST: OnceLock<Result<GateWhitelist, String>> = OnceLock::new();

impl GateWhitelist {
    /// Load the embedded rule table.
    pub fn load() -> Result<Self, String> {
        let raw: RawWhitelist = serde_json::from_str(GATE_WHITELIST_JSON)
            .map_err(|e| format!("gate-whitelist.json: {e}"))?;

        let fallback_verdict = Verdict::parse(&raw.fallback_verdict).ok_or_else(|| {
            format!(
                "gate-whitelist.json: unknown fallback_verdict {:?}",
                raw.fallback_verdict
            )
        })?;

        let mut role_rules = Vec::with_capacity(raw.role_rules.len());
        for r in &raw.role_rules {
            let role = match r.role.as_str() {
                "adapter" => FileRole::Adapter,
                "runtime" => FileRole::Runtime,
                other => {
                    return Err(format!(
                        "gate-whitelist.json: unknown role {other:?} in role_rules"
                    ))
                }
            };
            let verdict = Verdict::parse(&r.verdict).ok_or_else(|| {
                format!(
                    "gate-whitelist.json: unknown verdict {:?} for role {role:?}",
                    r.verdict
                )
            })?;
            if r.path_segments.is_empty() {
                return Err(format!(
                    "gate-whitelist.json: role {role:?} has no path_segments"
                ));
            }
            role_rules.push(CompiledRoleRule {
                role,
                path_segments: r.path_segments.clone(),
                verdict,
            });
        }

        let mut token_rules = Vec::with_capacity(raw.token_rules.len());
        for r in &raw.token_rules {
            let verdict = Verdict::parse(&r.verdict).ok_or_else(|| {
                format!(
                    "gate-whitelist.json: unknown verdict {:?} for rule {}",
                    r.verdict, r.id
                )
            })?;
            let mut tokens = Vec::with_capacity(r.tokens.len());
            for t in &r.tokens {
                tokens.push(compile_token(t));
            }
            token_rules.push(CompiledTokenRule {
                id: r.id.clone(),
                name: r.name.clone(),
                verdict,
                tokens,
            });
        }

        Ok(GateWhitelist {
            version: raw.version,
            lookback_lines: raw.lookback_lines,
            role_rules,
            token_rules,
            fallback_verdict,
        })
    }

    /// The shared, lazily parsed whitelist.
    pub fn shared() -> Result<&'static GateWhitelist, String> {
        WHITELIST
            .get_or_init(GateWhitelist::load)
            .as_ref()
            .map_err(|e| e.clone())
    }

    /// The rule table version.
    pub fn version(&self) -> u32 {
        self.version
    }

    /// How many lines above a call site are inspected.
    pub fn lookback_lines(&self) -> usize {
        self.lookback_lines
    }

    /// Classify a file by its path (first matching path segment wins).
    pub fn classify_role(&self, rel_path: &str) -> FileRole {
        self.classify_role_with_base(rel_path, None)
    }

    /// Classify a file by its path, optionally anchored to a **base segment**.
    ///
    /// `base_segment` is the last path segment of the **scan root**. It exists
    /// so that the verdict does not depend on *where* the scanner was pointed:
    /// scanning `ro/adapters` and scanning `ro/` must classify the very same
    /// file the same way. Without it, `ro/adapters/conformance/fixtures/...`
    /// would be "business code" when the root is `ro/adapters` and "adapter
    /// code" when the root is `ro/`.
    ///
    /// Only a segment that is itself a role keyword (`adapters`, `adapter`,
    /// `core`, `runtime`) acts as a base - a customer project called `mygame`
    /// changes nothing.
    pub fn classify_role_with_base(&self, rel_path: &str, base_segment: Option<&str>) -> FileRole {
        if let Some(base) = base_segment {
            for rule in &self.role_rules {
                if rule.path_segments.iter().any(|s| s == base) {
                    return rule.role;
                }
            }
        }
        for segment in rel_path.split('/') {
            for rule in &self.role_rules {
                if rule.path_segments.iter().any(|s| s == segment) {
                    return rule.role;
                }
            }
        }
        FileRole::Business
    }

    /// Decide whether the init call at `call_offset` is compliant.
    ///
    /// `masked` must be the **masked** source text (comments and string literals
    /// blanked out, byte offsets preserved) - see [`crate::mask`].
    pub fn evaluate<'a>(
        &'a self,
        masked: &str,
        call_offset: usize,
        rel_path: &str,
    ) -> GateDecision<'a> {
        self.evaluate_with_base(masked, call_offset, rel_path, None)
    }

    /// Decide whether the init call at `call_offset` is compliant, anchoring the
    /// role classification to `base_segment` (the scan root's last segment).
    ///
    /// See [`GateWhitelist::classify_role_with_base`] for why the base matters.
    pub fn evaluate_with_base<'a>(
        &'a self,
        masked: &str,
        call_offset: usize,
        rel_path: &str,
        base_segment: Option<&str>,
    ) -> GateDecision<'a> {
        let role = self.classify_role_with_base(rel_path, base_segment);

        // R1 - role whitelist.
        for rule in &self.role_rules {
            if rule.role == role {
                return GateDecision {
                    verdict: rule.verdict,
                    rule_id: "R1",
                    rule_name: "role",
                    role,
                };
            }
        }

        // R2 / R3 / R4 - token rules, in table order, first match wins.
        //
        // The window is the partial line the call sits on plus `lookback_lines`
        // lines above it: `head` ends mid-line, so `lines()` yields the partial
        // line last, and `rev()` puts it first.
        let head = &masked[..call_offset.min(masked.len())];
        let window: Vec<&str> = head.lines().rev().take(self.lookback_lines + 1).collect();
        for rule in &self.token_rules {
            if rule
                .tokens
                .iter()
                .any(|t| window.iter().any(|line| token_matches(t, line)))
            {
                return GateDecision {
                    verdict: rule.verdict,
                    rule_id: &rule.id,
                    rule_name: &rule.name,
                    role,
                };
            }
        }

        // R5 - nothing matched.
        GateDecision {
            verdict: self.fallback_verdict,
            rule_id: "R5",
            rule_name: "fallback",
            role,
        }
    }
}

/// Compile a raw token string into a matcher.
fn compile_token(raw: &str) -> Token {
    if raw.contains('.') {
        let leading_dot = raw.starts_with('.');
        Token::Qualified {
            literal: raw.to_string(),
            leading_dot,
        }
    } else {
        Token::Identifier(raw.to_string())
    }
}

/// Does `token` occur in `text`?
fn token_matches(token: &Token, text: &str) -> bool {
    match token {
        Token::Identifier(name) => contains_identifier(text, name),
        Token::Qualified {
            literal,
            leading_dot,
        } => contains_qualified(text, literal, *leading_dot),
    }
}

/// Does `line` contain `token` as a whole identifier?
pub fn contains_identifier(line: &str, token: &str) -> bool {
    let mut from = 0usize;
    while let Some(rel) = line[from..].find(token) {
        let start = from + rel;
        let end = start + token.len();
        let before_ok = start == 0 || !is_ident_char(line.as_bytes()[start - 1]);
        let after_ok = end >= line.len() || !is_ident_char(line.as_bytes()[end]);
        if before_ok && after_ok {
            return true;
        }
        from = end;
        if from >= line.len() {
            break;
        }
    }
    false
}

/// Does `text` contain the dotted path `literal` as a whole path?
///
/// `leading_dot` forms (`.granted`) do not constrain what precedes the dot, so
/// `status == .granted` and `foo.granted` both match.
fn contains_qualified(text: &str, literal: &str, leading_dot: bool) -> bool {
    let mut from = 0usize;
    while let Some(rel) = text[from..].find(literal) {
        let start = from + rel;
        let end = start + literal.len();
        let after_ok = end >= text.len() || !is_ident_char(text.as_bytes()[end]);
        let before_ok = leading_dot || start == 0 || !is_ident_char(text.as_bytes()[start - 1]);
        if before_ok && after_ok {
            return true;
        }
        from = end;
        if from >= text.len() {
            break;
        }
    }
    false
}

fn is_ident_char(c: u8) -> bool {
    c == b'_' || c.is_ascii_alphanumeric() || c >= 0x80
}

#[cfg(test)]
mod tests {
    use super::*;

    fn wl() -> &'static GateWhitelist {
        GateWhitelist::shared().expect("gate-whitelist.json must parse")
    }

    #[test]
    fn the_embedded_rule_table_parses() {
        let w = GateWhitelist::load().expect("gate-whitelist.json must parse");
        assert_eq!(w.version(), 1);
        assert!(w.lookback_lines() > 0);
        assert!(!w.role_rules.is_empty());
        assert!(!w.token_rules.is_empty());
    }

    #[test]
    fn role_classification_follows_the_table() {
        let w = wl();
        assert_eq!(
            w.classify_role("adapters/appsflyer/src/main/kotlin/AppsFlyerAdapter.kt"),
            FileRole::Adapter
        );
        assert_eq!(
            w.classify_role("core/kotlin/src/main/kotlin/com/ro/core/RoCore.kt"),
            FileRole::Runtime
        );
        assert_eq!(
            w.classify_role("app/src/main/java/com/game/GameActivity.kt"),
            FileRole::Business
        );
    }

    #[test]
    fn the_verdict_does_not_depend_on_where_the_scanner_is_pointed() {
        // The same file, seen from two different scan roots, must get the same
        // verdict. Without the base segment, `adapters/conformance/fixtures/...`
        // would be "business code" when the root is `ro/adapters` and
        // "adapter code" when the root is `ro/`.
        let w = wl();
        let rel = "conformance/fixtures/violating/ViolatingAdapter.kt";

        assert_eq!(
            w.classify_role(rel),
            FileRole::Business,
            "without a base the relative path alone says nothing"
        );
        assert_eq!(
            w.classify_role_with_base(rel, Some("adapters")),
            FileRole::Adapter
        );
        assert_eq!(
            w.classify_role_with_base(rel, Some("mygame")),
            FileRole::Business,
            "a customer project named anything else changes nothing"
        );

        let masked = "fun init() {\n    OneSignal.init(appContext, null)\n}";
        let offset = masked.find("OneSignal").unwrap();
        let without = w.evaluate(masked, offset, rel);
        let with = w.evaluate_with_base(masked, offset, rel, Some("adapters"));

        // Without the base the file looks like business code -> a bare init
        // call is a bypass. With the base it is adapter code -> compliant.
        // `scan_bypass` always supplies the base, so pointing the scanner at
        // `ro/adapters` and at `ro/` can no longer disagree about this file.
        assert_eq!(without.verdict, Verdict::Bypass);
        assert_eq!(without.rule_id, "R5");
        assert_eq!(with.verdict, Verdict::Compliant);
        assert_eq!(with.rule_id, "R1");
    }

    #[test]
    fn a_bare_init_call_in_business_code_is_a_bypass() {
        let w = wl();
        let masked = "override fun onCreate() {\n    AppsFlyerLib.init(cfg)\n}";
        let offset = masked.find("AppsFlyerLib").unwrap();
        let d = w.evaluate(masked, offset, "app/src/main/java/GameActivity.kt");
        assert_eq!(d.verdict, Verdict::Bypass);
        assert_eq!(d.rule_id, "R5");
    }

    #[test]
    fn the_ro_orchestrator_symbol_is_a_compliant_shape() {
        let w = wl();
        let masked =
            "RoOrchestrator.instance.install(context, planBytes)\n    AppsFlyerLib.init(cfg)";
        let offset = masked.find("AppsFlyerLib").unwrap();
        let d = w.evaluate(masked, offset, "app/src/main/java/GameActivity.kt");
        assert_eq!(d.verdict, Verdict::Compliant);
        assert_eq!(d.rule_id, "R2");
    }

    #[test]
    fn the_ios_orchestrator_spelling_is_recognised() {
        // `ROOrchestrator` is the Swift spelling. A case-sensitive whole-identifier
        // match on `RoOrchestrator` alone would NOT catch it.
        let w = wl();
        let masked =
            "ROOrchestrator.shared.install(plan: data)\n    AppsFlyerLib.start(with: options)";
        let offset = masked.find("AppsFlyerLib").unwrap();
        let d = w.evaluate(masked, offset, "app/ios/AppDelegate.swift");
        assert_eq!(d.verdict, Verdict::Compliant);
        assert_eq!(d.rule_id, "R2");
    }

    #[test]
    fn a_consent_decision_is_a_compliant_shape() {
        let w = wl();
        let masked = "if (isConsentGranted()) {\n    AppsFlyerLib.init(cfg)\n}";
        let offset = masked.find("AppsFlyerLib").unwrap();
        let d = w.evaluate(masked, offset, "app/src/main/java/GameActivity.kt");
        assert_eq!(d.verdict, Verdict::Compliant);
        assert_eq!(d.rule_id, "R3");
    }

    #[test]
    fn a_weak_gate_word_is_only_suspect() {
        let w = wl();
        let masked = "if (gate.open) {\n    AppsFlyerLib.init(cfg)\n}";
        let offset = masked.find("AppsFlyerLib").unwrap();
        let d = w.evaluate(masked, offset, "app/src/main/java/GameActivity.kt");
        assert_eq!(d.verdict, Verdict::Suspect);
        assert_eq!(d.rule_id, "R4");
    }

    #[test]
    fn app_delegate_is_not_a_gate_token() {
        let w = wl();
        let masked = "class AppDelegate: NSObject {\n    func didFinishLaunching() {\n        OneSignal.initialize(self)\n    }\n}";
        let offset = masked.find("OneSignal").unwrap();
        let d = w.evaluate(masked, offset, "app/ios/AppDelegate.swift");
        assert_eq!(
            d.verdict,
            Verdict::Bypass,
            "AppDelegate must not be mistaken for a gate"
        );
    }

    #[test]
    fn qualified_consent_tokens_match_as_whole_paths() {
        let w = wl();
        // `RoConsent.GRANTED` -> compliant.
        let masked = "if (RoConsent.GRANTED == s) {\n    AppsFlyerLib.init(cfg)\n}";
        let offset = masked.find("AppsFlyerLib").unwrap();
        assert_eq!(
            w.evaluate(masked, offset, "app/x.kt").verdict,
            Verdict::Compliant
        );

        // `MyRoConsent.GRANTED` must NOT match `RoConsent.GRANTED`.
        let masked = "if (MyRoConsent.GRANTED == s) {\n    AppsFlyerLib.init(cfg)\n}";
        let offset = masked.find("AppsFlyerLib").unwrap();
        assert_eq!(
            w.evaluate(masked, offset, "app/x.kt").verdict,
            Verdict::Bypass,
            "a longer identifier must not match a qualified token"
        );
    }

    #[test]
    fn a_denied_direction_does_not_prove_compliance() {
        let w = wl();
        // Only the *granted* direction is a compliance signal: checking for
        // `DENIED` and initialising anyway is exactly the bypass we want to catch.
        let masked = "if (RoConsent.DENIED == s) {\n    AppsFlyerLib.init(cfg)\n}";
        let offset = masked.find("AppsFlyerLib").unwrap();
        assert_eq!(
            w.evaluate(masked, offset, "app/x.kt").verdict,
            Verdict::Bypass
        );
    }

    #[test]
    fn identifier_matching_respects_word_boundaries() {
        assert!(contains_identifier("val g = gate", "gate"));
        assert!(contains_identifier("orchestrator.gate.open()", "gate"));
        assert!(!contains_identifier(
            "class AppDelegate: NSObject {",
            "gate"
        ));
        assert!(!contains_identifier("propagate(x)", "gate"));
        assert!(contains_identifier("RoGate.isConsentGranted()", "RoGate"));
        assert!(!contains_identifier("RoGate.isConsentGranted()", "gate"));
    }

    #[test]
    fn qualified_matching_respects_word_boundaries() {
        assert!(contains_qualified(
            "RoConsent.GRANTED",
            "RoConsent.GRANTED",
            false
        ));
        assert!(!contains_qualified(
            "MyRoConsent.GRANTED",
            "RoConsent.GRANTED",
            false
        ));
        assert!(contains_qualified("status == .granted", ".granted", true));
        assert!(contains_qualified("foo.granted", ".granted", true));
        assert!(!contains_qualified("granted", ".granted", true));
    }
}
