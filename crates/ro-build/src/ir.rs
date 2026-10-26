//! The intermediate representation (IR) - the typed, validated, defaulted form of
//! `orchestrator.yaml`.
//!
//! The IR is deliberately **not** the on-device `RoPlan`: it keeps string ids so that
//! diagnostics can name them, and it is the input to canonicalization + encoding.

use serde::{Deserialize, Serialize};

/// `trigger` - the TIME dimension.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum Trigger {
    Consent,
    FirstFrame,
    Idle,
    Manual,
}

impl Trigger {
    pub fn numeric(self) -> u32 {
        match self {
            Trigger::Consent => 0,
            Trigger::FirstFrame => 1,
            Trigger::Idle => 2,
            Trigger::Manual => 3,
        }
    }

    pub fn from_numeric(v: u32) -> Option<Self> {
        match v {
            0 => Some(Trigger::Consent),
            1 => Some(Trigger::FirstFrame),
            2 => Some(Trigger::Idle),
            3 => Some(Trigger::Manual),
            _ => None,
        }
    }

    /// Bit position inside `RoState.triggered_mask`.
    pub fn trigger_bit(self) -> u32 {
        self.numeric()
    }
}

/// `requires` - the STATE dimension.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum Condition {
    Consent,
    Login,
}

impl Condition {
    pub fn bit(self) -> u32 {
        match self {
            Condition::Consent => 1 << 0,
            Condition::Login => 1 << 1,
        }
    }
}

/// `onConditionTimeout` - what to do when the state condition times out.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum OnConditionTimeout {
    Skip,
    InitAnyway,
}

impl OnConditionTimeout {
    pub fn numeric(self) -> u32 {
        match self {
            OnConditionTimeout::Skip => 0,
            OnConditionTimeout::InitAnyway => 1,
        }
    }
}

/// `consent.mode`
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum ConsentMode {
    Att,
    Cmp,
    Manual,
}

impl ConsentMode {
    pub fn numeric(self) -> u32 {
        match self {
            ConsentMode::Att => 0,
            ConsentMode::Cmp => 1,
            ConsentMode::Manual => 2,
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct Budgets {
    pub cold_start_p95_ms: u32,
    pub init_budget_ms: u32,
    pub size_budget_kb: u32,
    pub init_timeout_ms: u32,
}

impl Default for Budgets {
    fn default() -> Self {
        Budgets {
            cold_start_p95_ms: 2000,
            init_budget_ms: 350,
            size_budget_kb: 300,
            init_timeout_ms: 300,
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct Consent {
    pub mode: ConsentMode,
    pub timeout_ms: u32,
    /// Always `true` in v1 - the safe default cannot be configured away.
    pub on_timeout_deny: bool,
    /// Always `skip` in v1.
    pub on_deny: bool,
    /// Always `skip` in v1.
    pub on_revoke: bool,
}

impl Default for Consent {
    fn default() -> Self {
        Consent {
            mode: ConsentMode::Att,
            timeout_ms: 800,
            on_timeout_deny: true,
            on_deny: false,
            on_revoke: false,
        }
    }
}

/// One SDK entry, fully defaulted and resolved against the enum tables.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct SdkEntryIr {
    /// Stable enum id, e.g. `appsflyer`.
    pub id: String,
    /// Numeric id written into plan.bin.
    pub sdk_id: u32,
    /// Adapter artifact name, e.g. `ro-adapter-appsflyer-android`.
    pub adapter: String,
    /// Numeric adapter id written into plan.bin.
    pub adapter_id: u32,
    pub priority: u32,
    pub trigger: Trigger,
    pub requires: Vec<Condition>,
    /// Other sdk ids that must be initialized first (ORDER dimension).
    pub depends_on: Vec<String>,
    pub condition_timeout_ms: u32,
    pub on_condition_timeout: OnConditionTimeout,
    pub on_main_thread: bool,
    pub timeout_ms: u32,
    pub enabled: bool,
}

impl SdkEntryIr {
    pub fn requires_consent(&self) -> bool {
        self.requires.contains(&Condition::Consent)
    }

    pub fn requires_login(&self) -> bool {
        self.requires.contains(&Condition::Login)
    }

    /// `requires_mask` as written into plan.bin.
    pub fn requires_mask(&self) -> u32 {
        self.requires.iter().fold(0u32, |acc, c| acc | c.bit())
    }

    /// `deps_mask` as written into plan.bin (bit N = sdk_id N).
    pub fn deps_mask(&self, resolve: &dyn Fn(&str) -> Option<u32>) -> u32 {
        self.depends_on
            .iter()
            .filter_map(|d| resolve(d))
            .fold(0u32, |acc, id| acc | (1u32 << id))
    }
}

/// The whole plan, after inheritance, validation and defaulting.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct PlanIr {
    pub version: u32,
    pub budgets: Budgets,
    pub consent: Consent,
    pub sdks: Vec<SdkEntryIr>,
}

impl PlanIr {
    pub fn sdk_id_of(&self, id: &str) -> Option<u32> {
        self.sdks.iter().find(|s| s.id == id).map(|s| s.sdk_id)
    }
}
