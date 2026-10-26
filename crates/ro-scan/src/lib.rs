//! # ro-scan
//!
//! The **source-level scan kernel** of the Runtime Orchestrator.
//!
//! One kernel, two consumers:
//!
//! | consumer | what it asks the kernel |
//! |---|---|
//! | `ro-cli init` | *"which known SDKs does this project depend on?"* ([`deps`]) |
//! | `ro-cli bypass-scan` | *"does this project call SDK init outside the RO gate?"* ([`anchors`] + [`bypass`]) |
//!
//! Having one kernel is deliberate: the master plan merged the old T2.4 into
//! T0.9 precisely to avoid maintaining two scanners that drift apart.
//!
//! ## Scope: text level only
//!
//! This crate parses **source text**. It has **no DEX, Mach-O or ELF
//! capability** (ADR-006: bytecode-level bypass detection is out of scope for
//! v1). A consequence that must not be glossed over:
//!
//! > A clean report from this scanner means **"no obvious direct init call was
//! > found"**. It does **not** mean **"the gate cannot be bypassed"**.
//! > Dynamic dispatch, reflection and indirection all defeat a text scanner.
//!
//! Every report produced from this crate carries that caveat.

pub mod anchors;
pub mod bypass;
pub mod deps;
pub mod mask;
pub mod whitelist;

pub use anchors::{find_anchor_calls, AnchorHit};
pub use bypass::{
    bypassed_sdk_ids, classify_hits, classify_role, scan_bypass, BypassFinding, BypassReport,
    FileRole, Verdict,
};
pub use deps::{scan_project, sdk_ids_in, DependencyHit, DependencyScan, Ecosystem};
pub use mask::{mask, QuoteStyle};
pub use whitelist::{GateDecision, GateWhitelist};

/// The caveat that must accompany every scan report.
pub const SCAN_CAVEAT: &str = "文本级扫描：只能发现明显的直连 init 调用，无法证明门闩不可被绕过（动态调用、反射、间接封装均可规避）。ADR-006 规定 v1 不具备字节码级能力。";

/// The caveat that must accompany every dependency scan report.
pub const DEPENDENCY_CAVEAT: &str = "依赖扫描基于构建脚本文本，只覆盖 Gradle / Version Catalog / CocoaPods / SwiftPM 四类生态；运行时动态加载的依赖无法被发现。";
