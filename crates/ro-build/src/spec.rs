//! The SDK / adapter enum tables (the "fingerprint library v1").
//!
//! These tables are **embedded at compile time** from `spec/*.json`:
//!
//! * the CLI stays a single self-contained binary (no runtime file lookup),
//! * the numbers can never drift from the published spec,
//! * `plan.bin` stays reproducible - the same binary always compiles the same ids.
//!
//! The tables carry **structural facts only** (coordinates, init anchors, numeric ids).
//! Empirical judgements (init cost, suggested trigger, regional risk, maturity score)
//! must never live here - they belong to the cloud (ADR-007).

use serde::Deserialize;
use std::collections::HashMap;

/// The raw `spec/sdk-enum.json`, **pruned of its prose** by `build.rs`.
///
/// The source file on disk keeps its `$comment` (so a human reading it on
/// GitHub knows the rule); only the **data** is embedded, so the shipped binary
/// never carries a paragraph of internal rationale — nor the *names* of the
/// judgement fields that the comment has to mention. See `build.rs` for why.
const SDK_ENUM_JSON: &str = include_str!(concat!(env!("OUT_DIR"), "/sdk-enum.json"));
/// The raw `spec/adapter-enum.json`, pruned the same way.
const ADAPTER_ENUM_JSON: &str = include_str!(concat!(env!("OUT_DIR"), "/adapter-enum.json"));

#[derive(Debug, Clone, Deserialize)]
pub struct SdkEnumFile {
    pub version: u32,
    pub max_sdk_id: u32,
    pub sdks: Vec<SdkEnumEntry>,
}

#[derive(Debug, Clone, Deserialize)]
pub struct SdkEnumEntry {
    pub sdk_id: u32,
    pub id: String,
    pub display_name: String,
    pub category: String,
    #[serde(default)]
    pub managed: bool,
    #[serde(default)]
    pub requires_consent_by_default: bool,
    pub coordinates: SdkCoordinates,
    #[serde(default)]
    pub init_anchors: Vec<InitAnchor>,
}

#[derive(Debug, Clone, Deserialize)]
pub struct SdkCoordinates {
    #[serde(default)]
    pub maven: Option<String>,
    #[serde(default)]
    pub cocoapods: Option<String>,
    /// SwiftPM package URL. SwiftPM resolves by repository, not by product
    /// name, so the Pod name is usually *not* the identity SwiftPM uses.
    #[serde(default)]
    pub swiftpm: Option<String>,
}

#[derive(Debug, Clone, Deserialize)]
pub struct InitAnchor {
    pub platform: String,
    pub symbol: String,
    pub method: String,
    #[serde(default)]
    pub signature: Option<String>,
}

#[derive(Debug, Clone, Deserialize)]
pub struct AdapterEnumFile {
    pub version: u32,
    pub max_adapter_id: u32,
    pub adapters: Vec<AdapterEnumEntry>,
}

#[derive(Debug, Clone, Deserialize)]
pub struct AdapterEnumEntry {
    pub adapter_id: u32,
    pub artifact: String,
    pub sdk_id: u32,
    pub platform: String,
}

/// Compiled, indexed view of both enum tables.
#[derive(Debug, Clone)]
pub struct SpecTables {
    pub sdk_file: SdkEnumFile,
    pub adapter_file: AdapterEnumFile,
    by_sdk_id: HashMap<String, SdkEnumEntry>,
    by_adapter: HashMap<String, AdapterEnumEntry>,
    adapters_by_sdk: HashMap<u32, Vec<AdapterEnumEntry>>,
}

impl SpecTables {
    /// Load the embedded tables.
    pub fn load() -> Result<Self, String> {
        let sdk_file: SdkEnumFile =
            serde_json::from_str(SDK_ENUM_JSON).map_err(|e| format!("sdk-enum.json: {e}"))?;
        let adapter_file: AdapterEnumFile = serde_json::from_str(ADAPTER_ENUM_JSON)
            .map_err(|e| format!("adapter-enum.json: {e}"))?;

        let mut by_sdk_id = HashMap::new();
        for s in &sdk_file.sdks {
            if by_sdk_id.insert(s.id.clone(), s.clone()).is_some() {
                return Err(format!("duplicate sdk id in sdk-enum.json: {}", s.id));
            }
            if s.sdk_id > sdk_file.max_sdk_id {
                return Err(format!(
                    "sdk_id {} exceeds max_sdk_id {}",
                    s.sdk_id, sdk_file.max_sdk_id
                ));
            }
        }

        let mut by_adapter = HashMap::new();
        let mut adapters_by_sdk: HashMap<u32, Vec<AdapterEnumEntry>> = HashMap::new();
        for a in &adapter_file.adapters {
            if by_adapter.insert(a.artifact.clone(), a.clone()).is_some() {
                return Err(format!(
                    "duplicate adapter in adapter-enum.json: {}",
                    a.artifact
                ));
            }
            if a.adapter_id > adapter_file.max_adapter_id {
                return Err(format!(
                    "adapter_id {} exceeds max_adapter_id {}",
                    a.adapter_id, adapter_file.max_adapter_id
                ));
            }
            adapters_by_sdk.entry(a.sdk_id).or_default().push(a.clone());
        }

        Ok(SpecTables {
            sdk_file,
            adapter_file,
            by_sdk_id,
            by_adapter,
            adapters_by_sdk,
        })
    }

    pub fn sdk(&self, id: &str) -> Option<&SdkEnumEntry> {
        self.by_sdk_id.get(id)
    }

    pub fn adapter(&self, artifact: &str) -> Option<&AdapterEnumEntry> {
        self.by_adapter.get(artifact)
    }

    /// All known sdk ids, in enum order.
    pub fn sdk_ids(&self) -> Vec<&str> {
        self.sdk_file.sdks.iter().map(|s| s.id.as_str()).collect()
    }

    /// All known adapter artifact names, in enum order.
    pub fn adapter_names(&self) -> Vec<&str> {
        self.adapter_file
            .adapters
            .iter()
            .map(|a| a.artifact.as_str())
            .collect()
    }

    /// Adapters registered for a given sdk id.
    pub fn adapters_for_sdk(&self, sdk_id: u32) -> Vec<&AdapterEnumEntry> {
        self.adapters_by_sdk
            .get(&sdk_id)
            .map(|v| v.iter().collect())
            .unwrap_or_default()
    }

    /// The default adapter for a sdk id (first one in enum order).
    pub fn default_adapter_for_sdk(&self, sdk_id: u32) -> Option<&AdapterEnumEntry> {
        self.adapters_for_sdk(sdk_id).into_iter().next()
    }

    /// Init anchors across all sdk ids, flattened - used by the scan kernel.
    pub fn all_init_anchors(&self) -> Vec<(&SdkEnumEntry, &InitAnchor)> {
        let mut out = Vec::new();
        for s in &self.sdk_file.sdks {
            for a in &s.init_anchors {
                out.push((s, a));
            }
        }
        out
    }
}
