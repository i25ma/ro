//! Validation: merged document -> typed, defaulted [`PlanIr`].
//!
//! Every failure carries one of the frozen error codes `E001`..`E012`.
//! Validation runs **after** inheritance merging - merging can create illegal results
//! (e.g. a parent's `requires:[consent]` combined with a child's `init_anyway`).

use crate::error::{BuildError, Diagnostic, ErrorCode};
use crate::ir::*;
use crate::spec::SpecTables;
use serde_yaml_ng::{Mapping, Value};
use std::collections::HashSet;

// ⚠️ **取值域上界的定义只有一份** —— 它住在 `ro-plan-format` 的 `layout` 模块
//    （`ro-build` → `ro-plan-format` 是单向依赖，不会成环）。
//    这里只做**再导出**：构建端与解码端必须用**同一个**上界，
//    否则「构建端愿意写出来的」与「端上愿意读进去的」就不是同一件事。
//
//    - `MS_MAX` —— 毫秒类字段的上界（2^31-1 = 有符号 32 位能承载的最大值）。
//      超过它，同一份字节在带符号的端上读成负数、在别处读成正数 ——
//      **一份计划，两个数**。构建端直接拒写（`spec/plan-layout.md` §3.3.1）。
//    - `PRIORITY_MAX` —— `priority` 的上界。真源是
//      `spec/orchestrator.schema.json` 的 `sdks[].properties.priority.maximum`
//      （`spec/plan-layout.md` §3.3.2）。
pub use ro_plan_format::layout::{MS_MAX, PRIORITY_MAX};

pub struct Validator<'a> {
    file: String,
    tables: &'a SpecTables,
    diags: Vec<Diagnostic>,
}

impl<'a> Validator<'a> {
    pub fn new(file: impl Into<String>, tables: &'a SpecTables) -> Self {
        Validator {
            file: file.into(),
            tables,
            diags: Vec::new(),
        }
    }

    fn err(&mut self, code: ErrorCode, path: &str, message: impl Into<String>) {
        self.diags
            .push(Diagnostic::new(code, path, self.file.clone(), message));
    }

    fn err_sug(
        &mut self,
        code: ErrorCode,
        path: &str,
        message: impl Into<String>,
        actual: impl Into<String>,
        suggestion: impl Into<String>,
    ) {
        self.diags.push(
            Diagnostic::new(code, path, self.file.clone(), message)
                .with_actual(actual)
                .with_suggestion(suggestion),
        );
    }

    /// Validate and convert. Returns the first error batch.
    pub fn validate(mut self, doc: &Value) -> Result<PlanIr, BuildError> {
        let mapping = match doc {
            Value::Mapping(m) => m.clone(),
            _ => {
                self.err(ErrorCode::E001, "", "document root must be a mapping");
                return Err(BuildError::new(self.diags));
            }
        };

        // ---- version -------------------------------------------------------
        let version = match mapping.get("version") {
            Some(Value::Number(n)) => {
                let v = n.as_u64().unwrap_or(u64::MAX);
                if v != 1 {
                    self.err_sug(
                        ErrorCode::E001,
                        "version",
                        "unsupported config version",
                        v.to_string(),
                        "this build understands version: 1 only",
                    );
                }
                v as u32
            }
            Some(other) => {
                self.err_sug(
                    ErrorCode::E001,
                    "version",
                    "version must be an integer",
                    crate::parse::kind_of(other),
                    "use `version: 1`",
                );
                1
            }
            None => {
                self.err(ErrorCode::E001, "version", "version is required");
                1
            }
        };

        // ---- budgets -------------------------------------------------------
        let budgets = self.parse_budgets(mapping.get("budgets"));

        // ---- consent -------------------------------------------------------
        let consent = self.parse_consent(mapping.get("consent"));

        // ---- sdks ----------------------------------------------------------
        let sdks = self.parse_sdks(mapping.get("sdks"), &budgets);

        if !self.diags.is_empty() {
            return Err(BuildError::new(self.diags));
        }

        // ---- E011 budget conflict ------------------------------------------
        if budgets.init_budget_ms < budgets.init_timeout_ms {
            self.err_sug(
                ErrorCode::E011,
                "budgets.initBudgetMs",
                "total init budget is smaller than a single SDK timeout",
                budgets.init_budget_ms.to_string(),
                format!(
                    "initBudgetMs must be >= initTimeoutMs ({}), otherwise a single SDK could consume the whole budget",
                    budgets.init_timeout_ms
                ),
            );
        }

        if !self.diags.is_empty() {
            return Err(BuildError::new(self.diags));
        }

        Ok(PlanIr {
            version,
            budgets,
            consent,
            sdks,
        })
    }

    // ---------------------------------------------------------------- budgets

    fn parse_budgets(&mut self, value: Option<&Value>) -> Budgets {
        let mut b = Budgets::default();
        let Some(Value::Mapping(m)) = value else {
            if let Some(other) = value {
                self.err_sug(
                    ErrorCode::E001,
                    "budgets",
                    "budgets must be a mapping",
                    crate::parse::kind_of(other),
                    "use `budgets: { coldStartP95Ms: 2000 }`",
                );
            }
            return b;
        };
        b.cold_start_p95_ms = self.u32_field(m, "budgets", "coldStartP95Ms", b.cold_start_p95_ms);
        // `initBudgetMs` reaches the Core ABI (static segment, slot 7) - it is
        // bounded like every other millisecond field. The other three budgets
        // do not enter the ABI, so they carry no range of their own
        // (`spec/plan-layout.md` §3.3.4).
        b.init_budget_ms = self.ms_field(m, "budgets", "initBudgetMs", b.init_budget_ms);
        b.size_budget_kb = self.u32_field(m, "budgets", "sizeBudgetKb", b.size_budget_kb);
        b.init_timeout_ms = self.u32_field(m, "budgets", "initTimeoutMs", b.init_timeout_ms);
        b
    }

    // --------------------------------------------------------------- consent

    fn parse_consent(&mut self, value: Option<&Value>) -> Consent {
        let mut c = Consent::default();
        let Some(Value::Mapping(m)) = value else {
            if let Some(other) = value {
                self.err_sug(
                    ErrorCode::E001,
                    "consent",
                    "consent must be a mapping",
                    crate::parse::kind_of(other),
                    "use `consent: { mode: att }`",
                );
            }
            return c;
        };

        if let Some(v) = m.get("mode") {
            match v.as_str() {
                Some("att") => c.mode = ConsentMode::Att,
                Some("cmp") => c.mode = ConsentMode::Cmp,
                Some("manual") => c.mode = ConsentMode::Manual,
                _ => {
                    self.err_sug(
                        ErrorCode::E003,
                        "consent.mode",
                        "illegal consent mode",
                        v.as_str().unwrap_or("<non-string>").to_string(),
                        "allowed values: att, cmp, manual",
                    );
                }
            }
        }

        c.timeout_ms = self.ms_field(m, "consent", "timeoutMs", c.timeout_ms);

        // The three safety defaults are LOCKED. They are not configuration.
        if let Some(v) = m.get("onTimeout") {
            if v.as_str() != Some("deny") {
                self.err_sug(
                    ErrorCode::E003,
                    "consent.onTimeout",
                    "onTimeout is a safety default and cannot be overridden",
                    v.as_str().unwrap_or("<non-string>").to_string(),
                    "remove the field: the only legal value is `deny`",
                );
            }
        }
        if let Some(v) = m.get("onDeny") {
            if v.as_str() != Some("skip") {
                self.err_sug(
                    ErrorCode::E003,
                    "consent.onDeny",
                    "onDeny is a safety default and cannot be overridden",
                    v.as_str().unwrap_or("<non-string>").to_string(),
                    "remove the field: the only legal value is `skip`",
                );
            }
        }
        if let Some(v) = m.get("onRevoke") {
            if v.as_str() != Some("skip") {
                self.err_sug(
                    ErrorCode::E003,
                    "consent.onRevoke",
                    "onRevoke is a safety default and cannot be overridden",
                    v.as_str().unwrap_or("<non-string>").to_string(),
                    "remove the field: the only legal value is `skip`",
                );
            }
        }
        c
    }

    // ------------------------------------------------------------------ sdks

    fn parse_sdks(&mut self, value: Option<&Value>, budgets: &Budgets) -> Vec<SdkEntryIr> {
        let mut out: Vec<SdkEntryIr> = Vec::new();
        let Some(v) = value else {
            return out;
        };
        let items = match v {
            Value::Sequence(s) => s,
            other => {
                self.err_sug(
                    ErrorCode::E001,
                    "sdks",
                    "sdks must be a sequence",
                    crate::parse::kind_of(other),
                    "use a `- id: ...` list",
                );
                return out;
            }
        };

        let mut seen_ids: HashSet<String> = HashSet::new();

        for (i, item) in items.iter().enumerate() {
            let path_base = format!("sdks[{i}]");
            let m = match item {
                Value::Mapping(m) => m,
                other => {
                    self.err_sug(
                        ErrorCode::E001,
                        &path_base,
                        "each sdk entry must be a mapping",
                        crate::parse::kind_of(other),
                        "use `- id: appsflyer`",
                    );
                    continue;
                }
            };

            // id (required)
            let id = match m.get("id") {
                Some(Value::String(s)) => s.clone(),
                Some(other) => {
                    self.err_sug(
                        ErrorCode::E001,
                        &format!("{path_base}.id"),
                        "id must be a string",
                        crate::parse::kind_of(other),
                        "use one of the predefined sdk enum ids",
                    );
                    continue;
                }
                None => {
                    self.err(
                        ErrorCode::E001,
                        &format!("{path_base}.id"),
                        "id is required",
                    );
                    continue;
                }
            };

            // E012 duplicate id
            if !seen_ids.insert(id.clone()) {
                self.err_sug(
                    ErrorCode::E012,
                    &format!("{path_base}.id"),
                    format!("duplicate sdk id `{id}`"),
                    id.clone(),
                    "remove the duplicate entry",
                );
                continue;
            }

            // E009 unknown sdk id
            let sdk_enum = match self.tables.sdk(&id) {
                Some(s) => s.clone(),
                None => {
                    self.err_sug(
                        ErrorCode::E009,
                        &format!("{path_base}.id"),
                        format!("`{id}` is not a known sdk id"),
                        id.clone(),
                        format!("known ids: {}", self.tables.sdk_ids().join(", ")),
                    );
                    continue;
                }
            };

            // adapter (optional, defaults to the first adapter registered for this sdk)
            let adapter = match m.get("adapter") {
                Some(Value::String(s)) => s.clone(),
                Some(other) => {
                    self.err_sug(
                        ErrorCode::E001,
                        &format!("{path_base}.adapter"),
                        "adapter must be a string",
                        crate::parse::kind_of(other),
                        "use an adapter artifact name",
                    );
                    String::new()
                }
                None => self
                    .tables
                    .default_adapter_for_sdk(sdk_enum.sdk_id)
                    .map(|a| a.artifact.clone())
                    .unwrap_or_default(),
            };

            let adapter_entry = self.tables.adapter(&adapter).cloned();
            let adapter_id = match &adapter_entry {
                Some(a) => a.sdk_id == sdk_enum.sdk_id,
                None => false,
            };
            if !adapter_id {
                let actual = adapter.clone();
                let suggestion = match self.tables.adapters_for_sdk(sdk_enum.sdk_id) {
                    list if !list.is_empty() => format!(
                        "adapters registered for `{id}`: {}",
                        list.iter()
                            .map(|a| a.artifact.as_str())
                            .collect::<Vec<_>>()
                            .join(", ")
                    ),
                    _ => format!("no adapter is registered for `{id}`"),
                };
                if adapter_entry.is_none() {
                    self.err_sug(
                        ErrorCode::E010,
                        &format!("{path_base}.adapter"),
                        format!("adapter `{adapter}` does not exist"),
                        actual,
                        suggestion,
                    );
                } else {
                    self.err_sug(
                        ErrorCode::E010,
                        &format!("{path_base}.adapter"),
                        format!("adapter `{adapter}` does not match sdk `{id}`"),
                        actual,
                        suggestion,
                    );
                }
            }

            let priority = self.u32_bounded(m, &path_base, "priority", 100, 0, PRIORITY_MAX);

            let trigger = match m.get("trigger") {
                Some(Value::String(s)) => match s.as_str() {
                    "consent" => Trigger::Consent,
                    "firstFrame" => Trigger::FirstFrame,
                    "idle" => Trigger::Idle,
                    "manual" => Trigger::Manual,
                    _ => {
                        self.err_sug(
                            ErrorCode::E003,
                            &format!("{path_base}.trigger"),
                            "illegal trigger",
                            s.clone(),
                            "allowed values: consent, firstFrame, idle, manual",
                        );
                        Trigger::FirstFrame
                    }
                },
                Some(other) => {
                    self.err_sug(
                        ErrorCode::E001,
                        &format!("{path_base}.trigger"),
                        "trigger must be a string",
                        crate::parse::kind_of(other),
                        "allowed values: consent, firstFrame, idle, manual",
                    );
                    Trigger::FirstFrame
                }
                None => Trigger::FirstFrame,
            };

            // requires - the STATE dimension
            let mut requires: Vec<Condition> = Vec::new();
            if let Some(v) = m.get("requires") {
                match v {
                    Value::Sequence(items) => {
                        let mut seen = HashSet::new();
                        for (j, it) in items.iter().enumerate() {
                            let p = format!("{path_base}.requires[{j}]");
                            match it.as_str() {
                                Some("consent") => {
                                    if !seen.insert("consent") {
                                        self.err_sug(
                                            ErrorCode::E005,
                                            &p,
                                            "duplicate condition `consent`",
                                            "consent",
                                            "each condition may appear only once",
                                        );
                                    }
                                    requires.push(Condition::Consent);
                                }
                                Some("login") => {
                                    if !seen.insert("login") {
                                        self.err_sug(
                                            ErrorCode::E005,
                                            &p,
                                            "duplicate condition `login`",
                                            "login",
                                            "each condition may appear only once",
                                        );
                                    }
                                    requires.push(Condition::Login);
                                }
                                _ => {
                                    self.err_sug(
                                        ErrorCode::E005,
                                        &p,
                                        "illegal condition",
                                        it.as_str().unwrap_or("<non-string>").to_string(),
                                        "allowed values: consent, login",
                                    );
                                }
                            }
                        }
                    }
                    other => {
                        self.err_sug(
                            ErrorCode::E001,
                            &format!("{path_base}.requires"),
                            "requires must be a sequence",
                            crate::parse::kind_of(other),
                            "use `requires: [consent, login]`",
                        );
                    }
                }
            }

            // dependsOn - the ORDER dimension
            let mut depends_on: Vec<String> = Vec::new();
            if let Some(v) = m.get("dependsOn") {
                match v {
                    Value::Sequence(items) => {
                        let mut seen = HashSet::new();
                        for (j, it) in items.iter().enumerate() {
                            let p = format!("{path_base}.dependsOn[{j}]");
                            let Some(dep) = it.as_str() else {
                                self.err_sug(
                                    ErrorCode::E001,
                                    &p,
                                    "dependsOn entries must be strings",
                                    crate::parse::kind_of(it),
                                    "use another sdk id",
                                );
                                continue;
                            };
                            if dep == id {
                                self.err_sug(
                                    ErrorCode::E005,
                                    &p,
                                    "an sdk cannot depend on itself",
                                    dep.to_string(),
                                    "remove the self dependency",
                                );
                                continue;
                            }
                            if !seen.insert(dep.to_string()) {
                                self.err_sug(
                                    ErrorCode::E005,
                                    &p,
                                    format!("duplicate dependency `{dep}`"),
                                    dep.to_string(),
                                    "each dependency may appear only once",
                                );
                                continue;
                            }
                            if self.tables.sdk(dep).is_none() {
                                self.err_sug(
                                    ErrorCode::E009,
                                    &p,
                                    format!("`{dep}` is not a known sdk id"),
                                    dep.to_string(),
                                    format!("known ids: {}", self.tables.sdk_ids().join(", ")),
                                );
                                continue;
                            }
                            depends_on.push(dep.to_string());
                        }
                    }
                    other => {
                        self.err_sug(
                            ErrorCode::E001,
                            &format!("{path_base}.dependsOn"),
                            "dependsOn must be a sequence",
                            crate::parse::kind_of(other),
                            "use `dependsOn: [appsflyer]`",
                        );
                    }
                }
            }

            let condition_timeout_ms = self.ms_field(m, &path_base, "conditionTimeoutMs", 0);

            let on_condition_timeout = match m.get("onConditionTimeout") {
                Some(Value::String(s)) => match s.as_str() {
                    "skip" => OnConditionTimeout::Skip,
                    "init_anyway" => OnConditionTimeout::InitAnyway,
                    _ => {
                        self.err_sug(
                            ErrorCode::E003,
                            &format!("{path_base}.onConditionTimeout"),
                            "illegal onConditionTimeout",
                            s.clone(),
                            "allowed values: skip, init_anyway",
                        );
                        OnConditionTimeout::Skip
                    }
                },
                Some(other) => {
                    self.err_sug(
                        ErrorCode::E001,
                        &format!("{path_base}.onConditionTimeout"),
                        "onConditionTimeout must be a string",
                        crate::parse::kind_of(other),
                        "allowed values: skip, init_anyway",
                    );
                    OnConditionTimeout::Skip
                }
                None => OnConditionTimeout::Skip,
            };

            // Compliance safety lock: a consent gated SDK may never use init_anyway.
            if requires.contains(&Condition::Consent)
                && on_condition_timeout == OnConditionTimeout::InitAnyway
            {
                self.err_sug(
                    ErrorCode::E005,
                    &format!("{path_base}.onConditionTimeout"),
                    "requires contains \"consent\" while onConditionTimeout is \"init_anyway\"",
                    "init_anyway",
                    "remove the field, or drop \"consent\" from requires",
                );
            }

            let on_main_thread = self.bool_field(m, &path_base, "onMainThread", false);

            // `sdks[].timeoutMs` defaults to `budgets.initTimeoutMs`, and the
            // default lands in the very same physical field. The budget
            // itself carries no range of its own (it does not enter the Core
            // ABI), but an inherited timeout above the bound never reaches the
            // bytes: `initBudgetMs` is capped at `MS_MAX`, so a larger
            // `initTimeoutMs` contradicts the budget and the build is
            // refused.
            let timeout_ms = match m.get("timeoutMs") {
                Some(_) => self.ms_field(m, &path_base, "timeoutMs", budgets.init_timeout_ms),
                None => budgets.init_timeout_ms,
            };

            let enabled = self.bool_field(m, &path_base, "enabled", true);

            out.push(SdkEntryIr {
                id,
                sdk_id: sdk_enum.sdk_id,
                adapter,
                adapter_id: adapter_entry.map(|a| a.adapter_id).unwrap_or(0),
                priority,
                trigger,
                requires,
                depends_on,
                condition_timeout_ms,
                on_condition_timeout,
                on_main_thread,
                timeout_ms,
                enabled,
            });
        }

        out
    }

    // ------------------------------------------------------------- primitives

    fn u32_field(&mut self, m: &Mapping, path_base: &str, key: &str, default: u32) -> u32 {
        let path = format!("{path_base}.{key}");
        match m.get(key) {
            None => default,
            Some(Value::Number(n)) => match n.as_u64() {
                Some(v) if v <= u32::MAX as u64 => v as u32,
                _ => {
                    self.err_sug(
                        ErrorCode::E004,
                        &path,
                        "value out of range",
                        n.to_string(),
                        "must be a non-negative integer that fits in u32",
                    );
                    default
                }
            },
            Some(other) => {
                self.err_sug(
                    ErrorCode::E001,
                    &path,
                    "value must be an integer",
                    crate::parse::kind_of(other),
                    "use a non-negative integer",
                );
                default
            }
        }
    }

    fn u32_bounded(
        &mut self,
        m: &Mapping,
        path_base: &str,
        key: &str,
        default: u32,
        min: u32,
        max: u32,
    ) -> u32 {
        let path = format!("{path_base}.{key}");
        match m.get(key) {
            None => default,
            Some(Value::Number(n)) => {
                let v = n.as_u64().unwrap_or(u64::MAX);
                if v < min as u64 || v > max as u64 {
                    self.err_sug(
                        ErrorCode::E004,
                        &path,
                        format!("value out of range [{min}, {max}]"),
                        v.to_string(),
                        format!("must be between {min} and {max}"),
                    );
                    default
                } else {
                    v as u32
                }
            }
            Some(other) => {
                self.err_sug(
                    ErrorCode::E001,
                    &path,
                    "value must be an integer",
                    crate::parse::kind_of(other),
                    format!("must be between {min} and {max}"),
                );
                default
            }
        }
    }

    /// Read a millisecond field, refusing anything a signed 32-bit integer
    /// cannot carry.
    ///
    /// The physical field is a `u32`, but the Core ABI reads these fields
    /// through a **signed** 32-bit value on some platforms: above 2^31-1 the
    /// same bytes are a negative number there and a positive one elsewhere -
    /// one plan, two numbers. So the builder refuses to write such a value
    /// instead of shipping a plan the device reads differently than the
    /// compiler meant it.
    ///
    /// Only the fields that actually reach the Core ABI are read this way:
    /// `budgets.coldStartP95Ms`, `budgets.sizeBudgetKb` and
    /// `budgets.initTimeoutMs` do not enter it and therefore carry no range
    /// of their own (`spec/plan-layout.md` §3.3.4).
    fn ms_field(&mut self, m: &Mapping, path_base: &str, key: &str, default: u32) -> u32 {
        let path = format!("{path_base}.{key}");
        match m.get(key) {
            None => default,
            Some(Value::Number(n)) => {
                let v = n.as_u64().unwrap_or(u64::MAX);
                if v > MS_MAX as u64 {
                    self.err_sug(
                        ErrorCode::E004,
                        &path,
                        format!("value out of range [0, {MS_MAX}]"),
                        n.to_string(),
                        format!("must be between 0 and {MS_MAX}"),
                    );
                    default
                } else {
                    v as u32
                }
            }
            Some(other) => {
                self.err_sug(
                    ErrorCode::E001,
                    &path,
                    "value must be an integer",
                    crate::parse::kind_of(other),
                    "use a non-negative integer",
                );
                default
            }
        }
    }

    fn bool_field(&mut self, m: &Mapping, path_base: &str, key: &str, default: bool) -> bool {
        let path = format!("{path_base}.{key}");
        match m.get(key) {
            None => default,
            Some(Value::Bool(b)) => *b,
            Some(other) => {
                self.err_sug(
                    ErrorCode::E001,
                    &path,
                    "value must be a boolean",
                    crate::parse::kind_of(other),
                    "use true or false",
                );
                default
            }
        }
    }
}
